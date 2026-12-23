"""Analysis, comparison, reports and drafts through the API, worker and PostgreSQL.

Gemini's HTTP answers are canned; everything between them is real."""
import json
import re

import httpx
import pytest

from app.models import Post, PostEmbedding
from app.providers.ai import gemini
from app.workers import main as worker_module

from .conftest import sign_in
from .helpers import ScriptedPosts, make_project, run_worker

pytestmark = pytest.mark.asyncio


class Gemini:
    """Answers like the Gemini API, according to the schema that was asked for."""

    def __init__(self):
        self.down = False
        self.draft = "Our ovens start at five every morning. Come and taste it."
        self.cta = "Visit us"
        self.requests = []

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        if self.down:
            return httpx.Response(503)
        if request.url.path.endswith(":embedContent"):
            text = body["content"]["parts"][0]["text"]
            vector = [0.0] * 768
            vector[0], vector[1 + (len(self.requests) % 700)] = 1.0, 0.3
            for position, word in ((767, "coffee"), (766, "Cakes")):
                if word in text:
                    vector[0], vector[position] = 0.0, 1.0
            return httpx.Response(200, json={"embedding": {"values": vector}})
        prompt = body["contents"][0]["parts"][0]["text"]
        title = body["generationConfig"]["responseJsonSchema"]["title"]
        return self.answer(getattr(self, title)(prompt))

    @staticmethod
    def answer(data):
        part = {"text": json.dumps(data)}
        return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [part]}}]})

    def AIAnalysisResult(self, prompt):
        return {"topic": "Fresh bread", "keywords": ["bread"], "content_type": "promotion", "summary": "Bread."}

    def AIStructuredOutput(self, prompt):
        return {"topic": "Bread", "title": "Fresh", "body": self.draft, "keywords": [], "cta": self.cta,
                "offer": "50% off", "image_concept": "Loaf", "content_type": "Update", "rationale": "r"}

    def CombinedIntelligenceOutput(self, prompt):
        refs = re.findall(r"^\[(P\d+)\]", prompt, re.M)
        return {"competitor_insights": [], "strategic_disconnects": [], "content_ideas": [],
                "actionable_recommendations": [],
                "business_opportunities": [{"opportunity": "Real", "evidence": refs[:1]},
                                           {"opportunity": "Invented", "evidence": ["P999"]}]}


@pytest.fixture
def google(monkeypatch):
    from app.core.config import settings

    for name, value in (("APP_ENV", "development"), ("AI_PROVIDER", "gemini"), ("GEMINI_API_KEY", "test-key"),
                        ("EMBEDDING_PROVIDER", "auto")):
        monkeypatch.setattr(settings, name, value)
    google, real = Gemini(), httpx.AsyncClient

    class Client(real):
        def __init__(self, **kwargs):
            super().__init__(**{"transport": httpx.MockTransport(google), **kwargs})

    monkeypatch.setattr(gemini.httpx, "AsyncClient", Client)
    monkeypatch.setattr(gemini, "RETRY_BASE_SECONDS", 0)
    yield google


async def collected(api, *cids):
    project_id = await make_project(api, *cids)
    assert (await api.post(f"/projects/{project_id}/scrape")).status_code == 202
    await run_worker(ScriptedPosts())
    return project_id


async def test_collected_posts_are_analysed_compared_and_reported(api, pg, google):
    project_id = await collected(api, 1, 2)
    summary = (await api.get(f"/projects/{project_id}/analytics/summary")).json()
    assert summary["coverage"]["posts_analyzed"] == 4
    [gap] = summary["detailed_topic_gaps"]
    assert (gap["topic"], gap["competitor_share"], gap["competitor_count"]) == ("Fresh bread", 100.0, 2)
    known = {p.id for p in pg.query(Post)}
    assert set(gap["evidence_post_ids"]) == known

    response = await api.post(f"/projects/{project_id}/intelligence/analyze")
    assert response.status_code == 200, response.text
    report = response.json()
    assert [o["opportunity"] for o in report["business_opportunities"]] == ["Real"]
    assert report["business_opportunities"][0]["supporting_evidence"][0]["source_id"] in known
    assert (await api.get(f"/projects/{project_id}/intelligence")).json()["id"] == report["id"]


async def test_similar_posts_stay_inside_the_project(api, pg, google):
    project_id = await collected(api, 1)
    await collected(api, 3)  # another project of the same owner
    assert pg.query(PostEmbedding).count() == 4
    post_id = (await api.get(f"/projects/{project_id}/posts")).json()["items"][0]["id"]
    similar = (await api.get(f"/projects/{project_id}/posts/{post_id}/similar")).json()
    assert similar["available"] and len(similar["items"]) == 1
    assert similar["items"][0]["business_name"] == "Business 1"
    assert 0.9 < similar["items"][0]["similarity"] <= 1
    await sign_in(api, "stranger@example.com")
    assert (await api.get(f"/projects/{project_id}/posts/{post_id}/similar")).status_code == 404


async def test_ai_outage_is_visible_and_can_be_repaired(api, google, monkeypatch):
    google.down = True
    monkeypatch.setattr(worker_module, "ANALYSIS_RETRY_SECONDS", 0.05)
    project_id = await collected(api, 1)
    coverage = (await api.get(f"/projects/{project_id}/analytics/summary")).json()["coverage"]
    assert (coverage["posts"], coverage["posts_analyzed"]) == (2, 0)
    assert "2 of 2 posts have not been analysed yet." in coverage["warnings"]
    assert (await api.post(f"/projects/{project_id}/intelligence/analyze")).status_code == 502
    history = (await api.get(f"/projects/{project_id}/intelligence/history")).json()
    assert [r["status"] for r in history] == ["FAILED"]
    assert (await api.get(f"/projects/{project_id}/intelligence")).status_code == 404

    google.down = False
    assert (await api.post(f"/projects/{project_id}/analysis")).json() == {"queued": 2}
    await run_worker()
    coverage = (await api.get(f"/projects/{project_id}/analytics/summary")).json()["coverage"]
    assert coverage["posts_analyzed"] == 2
    assert (await api.post(f"/projects/{project_id}/analysis")).json() == {"queued": 0}


async def test_drafts_from_request_to_regeneration(api, google):
    project_id = await collected(api, 1)
    url = f"/projects/{project_id}/content"
    body = {"generation_type": "FULL", "workflow_mode": "CREATE_CONTENT", "topic": "Bread"}
    [draft] = (await api.post(f"{url}/generate", json=body)).json()
    await run_worker()
    draft = (await api.get(f"{url}/{draft['id']}")).json()
    assert draft["status"] == "SUCCESS", draft
    context = draft["source_context"]
    assert context["dispatched_at"] and context["evidence"]["post_ids"]
    assert context["offer"] is None  # the owner never mentioned one

    # The same text again is refused; a different one with a claim is flagged.
    [same] = (await api.post(f"{url}/generate", json=body)).json()
    await run_worker()
    assert (await api.get(f"{url}/{same['id']}")).json()["status"] == "REJECTED_DUPLICATE"
    google.draft = "This Saturday every coffee is free with our croissants, guaranteed."
    google.cta = "Get 20% off"
    again = (await api.post(f"{url}/{draft['id']}/regenerate", json={"regeneration_reason": "Mention Saturday"})).json()
    await run_worker()
    again = (await api.get(f"{url}/{again['id']}")).json()
    assert again["status"] == "SUCCESS", again
    assert again["source_context"]["check_before_publishing"] == ["20%", "free", "guarantee"]
    prompts = [r["contents"][0]["parts"][0]["text"] for r in google.requests if "contents" in r]
    assert "Mention Saturday" in prompts[-1] and "Our ovens start at five" in prompts[-1]

    google.down = True
    [failed] = (await api.post(f"{url}/generate", json={**body, "topic": "Cake"})).json()
    await run_worker()
    failed = (await api.get(f"{url}/{failed['id']}")).json()
    assert failed["status"] == "FAILED" and "unavailable" in failed["error_message"]
    google.down, google.draft = False, "Cakes for every birthday, made to order in our kitchen."
    assert (await api.post(f"{url}/{failed['id']}/retry")).status_code == 200
    await run_worker()
    assert (await api.get(f"{url}/{failed['id']}")).json()["status"] == "SUCCESS"
