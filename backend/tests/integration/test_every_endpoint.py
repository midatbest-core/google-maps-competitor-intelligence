"""Rules that hold for every endpoint, checked on whatever the API offers."""
import pytest

from app.main import app

from .conftest import sign_in
from .helpers import ScriptedPosts, make_project, run_worker

pytestmark = pytest.mark.asyncio

# Signing out only discards the token in the browser, so it needs none here.
PUBLIC = {"/health", "/health/worker", "/ready", "/", "/auth/login", "/auth/logout", "/auth/register", "/auth/demo-login",
          "/auth/demo-status"}
BODIES = {
    ("post", "/projects"): {"name": "X"},
    ("post", "/projects/{project_id}/competitors"): {"business_name": "X"},
    ("post", "/projects/{project_id}/competitors/direct"): {"business_name": "X"},
    ("post", "/projects/{project_id}/discovery"): {"query": "cafe"},
    ("post", "/projects/{project_id}/content/generate"): {"generation_type": "FULL"},
    ("post", "/projects/{project_id}/content/{content_id}/regenerate"): {},
    ("patch", "/projects/{project_id}"): {"name": "Taken over"},
    ("post", "/projects/{project_id}/posts"): {"business_id": "x", "text": "X"},
}


def endpoints():
    for path, operations in app.openapi()["paths"].items():
        for method in operations:
            if path not in PUBLIC:
                yield method, path


def request(api, method, path, ids):
    body = BODIES.get((method, path))
    if "bulk-" in path:
        body = {"candidate_ids": [ids.get("candidate_id", "x")]}
    return api.request(method.upper(), path.format_map(ids), json=body)


class Any(dict):
    def __missing__(self, key):
        return "does-not-exist"


async def test_nothing_works_without_signing_in(api):
    del api.headers["Authorization"]
    checked = 0
    for method, path in endpoints():
        response = await request(api, method, path, Any())
        assert response.status_code == 401, f"{method} {path}: {response.status_code}"
        checked += 1
    assert checked >= 40


async def test_unknown_ids_are_not_found_and_never_crash(api):
    project_id = await make_project(api, 1)
    for ids in (Any(), Any(project_id=project_id)):
        for method, path in endpoints():
            if "{" not in path or (path.count("{") == 1 and "{project_id}" in path and "project_id" in ids):
                continue
            response = await request(api, method, path, ids)
            assert response.status_code == 404, f"{method} {path}: {response.status_code} {response.text}"


async def test_another_customer_cannot_reach_anything(api, pg):
    project_id = await make_project(api, 1)
    run_id = (await api.post(f"/projects/{project_id}/scrape")).json()["id"]
    await run_worker(ScriptedPosts())
    post_id = (await api.get(f"/projects/{project_id}/posts")).json()["items"][0]["id"]
    [draft] = (await api.post(f"/projects/{project_id}/content/generate", json={"generation_type": "FULL"})).json()
    competitor = (await api.get(f"/projects/{project_id}/competitors")).json()[0]
    before = (await api.get(f"/projects/{project_id}/summary")).json()

    owner = api.headers["Authorization"]
    await sign_in(api, "stranger@example.com")
    ids = Any(project_id=project_id, run_id=run_id, post_id=post_id, content_id=draft["id"],
              competitor_id=competitor["id"])
    for method, path in endpoints():
        if "{" in path:
            response = await request(api, method, path, ids)
            assert response.status_code == 404, f"{method} {path}: {response.status_code} {response.text}"
    assert (await api.get("/projects")).json() == []

    # A business from someone else's roster cannot be claimed either.
    own = (await api.post("/projects", json={"name": "Mine"})).json()
    response = await api.patch(f"/projects/{own['id']}", json={"own_business_id": competitor["business_id"]})
    assert response.status_code == 422

    api.headers["Authorization"] = owner
    assert (await api.get(f"/projects/{project_id}/summary")).json() == before


@pytest.mark.parametrize("method,path,body", [
    ("post", "/projects", {"name": "  "}),
    ("patch", "/projects/{id}", {"name": None}),
    ("post", "/projects/{id}/competitors", {"business_name": "X", "google_maps_url": "http://169.254.169.254/latest"}),
    ("post", "/projects/{id}/competitors/direct", {"business_name": "X", "source_url": "https://evil.example/maps"}),
    ("post", "/projects/{id}/discovery", {"query": "cafe", "radius": 9000}),
    ("post", "/projects/{id}/content/generate", {"generation_type": "FULL", "context_type": "nonsense"}),
    ("post", "/projects/{id}/content/generate", {"generation_type": "POEM"}),
    ("get", "/projects/{id}/posts?page=0", None),
    ("get", "/projects/{id}/posts?date_from=yesterday", None),
    ("get", "/projects/{id}/analytics/summary?days=1", None),
])
async def test_bad_input_is_refused_with_a_reason(api, method, path, body):
    project_id = await make_project(api)
    response = await api.request(method.upper(), path.format(id=project_id), json=body)
    assert response.status_code == 422, response.text
    assert response.json()["detail"]


async def test_adding_the_same_competitor_twice_keeps_one(api):
    project_id = await make_project(api, 1, 1)
    link = {"business_name": "Another name", "google_maps_url": "https://www.google.com/maps?cid=1"}
    assert (await api.post(f"/projects/{project_id}/competitors", json=link)).status_code == 201
    assert len((await api.get(f"/projects/{project_id}/competitors")).json()) == 1


async def test_health_and_readiness(api, monkeypatch):
    from app.core.config import settings

    assert (await api.get("/ready")).json() == {"status": "ready"}
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:1/0")
    assert (await api.get("/ready")).status_code == 503
    assert (await api.get("/health")).status_code == 200


async def test_deleting_a_project_keeps_what_others_use(api, pg):
    first, second = await make_project(api, 1), await make_project(api, 1)
    for project_id in (first, second):
        assert (await api.post(f"/projects/{project_id}/scrape")).status_code == 202
        assert (await api.delete(f"/projects/{project_id}")).status_code == 409  # still waiting
        await run_worker(ScriptedPosts())
    await api.post(f"/projects/{first}/content/generate", json={"generation_type": "FULL"})
    assert (await api.delete(f"/projects/{first}")).status_code == 204
    assert (await api.get(f"/projects/{first}")).status_code == 404
    assert (await api.get(f"/projects/{second}/posts")).json()["total"] == 2
    await run_worker()  # the draft's job finds nothing and must not crash the worker
