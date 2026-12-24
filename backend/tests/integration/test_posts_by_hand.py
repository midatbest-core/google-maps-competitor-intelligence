"""Posts a workspace adds itself: only that workspace may ever notice them."""
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.models import Post
from app.services.analysis_service import AnalysisService
from app.services.similarity_service import SimilarityService

from .conftest import BACKEND, sign_in
from .helpers import ScriptedPosts, make_project, run_worker
from .test_intelligence_workflow import google  # noqa: F401  (a fixture)

pytestmark = pytest.mark.asyncio
SECRET = "Secret tasting menu for our winter guests"


async def add(api, project_id, words=SECRET, **fields):
    business_id = (await api.get(f"/projects/{project_id}/competitors")).json()[0]["business_id"]
    return await api.post(f"/projects/{project_id}/posts", json={"business_id": business_id, "text": words, **fields})


async def listed(api, project_id):
    return [p["text_content"] for p in (await api.get(f"/projects/{project_id}/posts")).json()["items"]]


async def test_add_analyse_and_delete(api, pg, google, monkeypatch):  # noqa: F811
    monkeypatch.setattr(google, "AIAnalysisResult", lambda prompt: {"topic": "Winter menu", "keywords": ["winter"]})
    project_id = await make_project(api, 1)
    response = await add(api, project_id, f"  {SECRET}  ", published_date=date.today().isoformat())
    assert response.status_code == 201, response.text
    post = response.json()
    assert (post["text_content"], post["added_by_hand"], post["published_precision"]) == (SECRET, True, "day")
    assert datetime.fromisoformat(post["published_date"]) <= datetime.now(timezone.utc)
    await run_worker()

    summary = (await api.get(f"/projects/{project_id}/analytics/summary")).json()
    assert summary["topics"][0]["topic"] == "Winter menu"
    # It was not collected, and nobody knows how many other posts there are.
    assert summary["coverage"]["last_collected_at"] is None
    [activity] = summary["publishing_patterns"]["posts_per_competitor"]
    assert (activity["partial"], activity["posts_per_week"], activity["count"]) == (True, None, 1)
    assert "added by hand" in " ".join(summary["coverage"]["warnings"])

    again = await add(api, project_id, SECRET.upper())
    assert again.status_code == 409 and "already added" in again.json()["detail"]
    assert (await api.delete(f"/projects/{project_id}/posts/{post['id']}")).status_code == 204
    assert await listed(api, project_id) == [] and pg.query(Post).count() == 0


@pytest.mark.parametrize("fields", [
    {"words": "   "}, {"words": "x" * 3001}, {"words": "a\x00b"},
    {"published_date": (date.today() + timedelta(days=3)).isoformat()},
])
async def test_bad_posts_are_refused(api, fields):
    project_id = await make_project(api, 1)
    assert (await add(api, project_id, **fields)).status_code == 422


async def test_only_businesses_of_the_project_get_posts(api, pg):
    project_id = await make_project(api, 1)
    other = await make_project(api, 2)
    business_id = (await api.get(f"/projects/{other}/competitors")).json()[0]["business_id"]
    response = await api.post(f"/projects/{project_id}/posts", json={"business_id": business_id, "text": SECRET})
    assert response.status_code == 404 and pg.query(Post).count() == 0


async def test_no_reader_shows_a_post_of_another_workspace(api, pg, google, monkeypatch):  # noqa: F811
    def analysed(prompt):
        topic = "Winter secret" if "Secret" in prompt.split("<post>")[-1] else "Fresh bread"
        return {"topic": topic, "keywords": [topic.lower()], "content_type": "promotion", "summary": topic}

    monkeypatch.setattr(google, "AIAnalysisResult", analysed)
    mine = await make_project(api, 1)
    secret = (await add(api, mine)).json()
    await run_worker()

    await sign_in(api, "neighbour@example.com")
    theirs = await make_project(api, 1)
    assert (await api.post(f"/projects/{theirs}/scrape")).status_code == 202
    await run_worker(ScriptedPosts())
    public = (await api.get(f"/projects/{theirs}/posts")).json()["items"]
    assert pg.query(Post).filter(Post.workspace_id.isnot(None)).count() == 1

    # Every address of the API that answers with something about this project.
    async def everything(project_id):
        pages = [
            "summary", "posts", "analytics/summary", "analytics/topics", "analytics/keywords", "analytics/gaps",
            "analytics/competitors", "analytics/publishing", "analytics/changes", "content/intelligence/posts",
            f"posts/{public[0]['id']}/similar",
        ]
        answers = {}
        for name in pages:
            response = await api.get(f"/projects/{project_id}/{name}")
            assert response.status_code == 200, f"{name}: {response.text}"
            answers[name] = response
        return answers

    seen = await everything(theirs)
    assert [name for name, r in seen.items() if "secret" in r.text.lower()] == []
    assert seen["summary"].json()["post_count"] == seen["posts"].json()["total"] == 2
    for method, path in (("get", ""), ("get", "/similar"), ("delete", "")):
        response = await api.request(method, f"/projects/{theirs}/posts/{secret['id']}{path}")
        assert response.status_code == 404, f"{method} {path}"
    for action in ("analyze", "embed"):
        assert (await api.post(f"/posts/{secret['id']}/{action}")).status_code == 404
    draft = {"generation_type": "FULL", "context_type": "competitor_post", "context_value": secret["id"]}
    await api.post(f"/projects/{theirs}/content/generate", json=draft)
    await run_worker()

    # What the AI is told for the neighbour, and for the shared analysis of a collected post.
    before = len(google.requests)
    assert (await api.post(f"/projects/{theirs}/intelligence/analyze")).status_code == 200
    await api.post(f"/projects/{theirs}/content/generate", json={"generation_type": "FULL"})
    await run_worker()
    assert len(google.requests) > before
    prompts = [str(r) for r in google.requests if "Fresh bread" in str(r) or "Business 1" in str(r)]
    assert prompts and not any("secret" in p.lower() for p in prompts)
    collected = pg.get(Post, public[0]["id"])
    own = pg.get(Post, secret["id"])
    topics = AnalysisService(pg, *_providers())._known_topics
    assert "Winter secret" not in topics(collected) and "Winter secret" in topics(own)
    similar = SimilarityService(pg).find_similar_posts(collected.embeddings[0].id)
    assert own.id not in {e.post_id for e, _ in similar}

    # The owner still sees both kinds everywhere, but cannot delete what is shared.
    await sign_in(api, "owner@example.com")
    seen = await everything(mine)
    hidden = [name for name, r in seen.items() if "secret" not in r.text.lower()]
    assert set(hidden) <= {"summary", "analytics/publishing", "analytics/changes"}
    assert seen["summary"].json()["post_count"] == 3
    response = await api.delete(f"/projects/{mine}/posts/{public[0]['id']}")
    assert response.status_code == 409


def _providers():
    from app.providers.ai.factory import get_ai_provider
    from app.providers.embedding.factory import get_embedding_provider

    return get_ai_provider(), get_embedding_provider()


async def test_the_same_text_in_two_workspaces_and_in_a_later_collection(api, pg):
    words = "The latest post of business 1, the only one that can be seen."
    mine = await make_project(api, 1)
    assert (await add(api, mine, words)).status_code == 201
    await sign_in(api, "neighbour@example.com")
    theirs = await make_project(api, 1)
    assert (await add(api, theirs, words)).status_code == 201
    assert await listed(api, theirs) == [words]

    # Collecting neither finds the private copies nor leaves the business without the shared post.
    assert (await api.post(f"/projects/{theirs}/scrape")).status_code == 202
    await run_worker(ScriptedPosts(c1="glimpse"))
    assert sorted((p.workspace_id is None) for p in pg.query(Post)) == [False, False, True]
    third = await make_project(api, 1)
    for project_id in (theirs, third):
        [post] = (await api.get(f"/projects/{project_id}/posts")).json()["items"]
        assert (post["text_content"], post["added_by_hand"]) == (words, False)
    assert (await api.get(f"/projects/{theirs}/analytics/summary")).json()["coverage"]["posts"] == 1
    late = await add(api, third, words)
    assert late.status_code == 409 and "already collected" in late.json()["detail"]
    await sign_in(api, "owner@example.com")
    assert await listed(api, mine) == [words]


async def test_upgrading_keeps_collected_posts_and_downgrading_exposes_nothing(api, pg, pg_engine):
    def alembic(*command):
        subprocess.run(
            [sys.executable, "-m", "alembic", *command], cwd=BACKEND, check=True, capture_output=True,
            env={**os.environ, "DATABASE_URL": os.environ["TEST_DATABASE_URL"], "PYTHONPATH": str(BACKEND)},
        )

    project_id = await make_project(api, 1)
    await api.post(f"/projects/{project_id}/scrape")
    await run_worker(ScriptedPosts())
    assert (await add(api, project_id)).status_code == 201
    public = sorted(p.id for p in pg.query(Post).filter(Post.workspace_id.is_(None)))
    pg.close()
    try:
        alembic("downgrade", "b8c9d0e1f2a3")
        with pg_engine.connect() as connection:
            assert sorted(connection.scalars(text("SELECT id FROM posts"))) == public
    finally:
        alembic("upgrade", "head")
    pg_engine.dispose()
    assert sorted(p["id"] for p in (await api.get(f"/projects/{project_id}/posts")).json()["items"]) == public
