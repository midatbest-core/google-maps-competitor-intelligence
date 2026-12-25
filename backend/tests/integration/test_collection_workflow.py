import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from arq.worker import func

from app.models import Post, ScrapeObservation, ScrapeRun, ScrapeRunCompetitor

from app.workers import main as worker_module

from .conftest import sign_in
from .helpers import ScriptedPosts, make_project, run_worker

pytestmark = pytest.mark.asyncio


async def start(api, project_id):
    response = await api.post(f"/projects/{project_id}/scrape")
    assert response.status_code == 202, response.text
    return response.json()["id"]


async def get_run(api, run_id):
    return (await api.get(f"/scrape-runs/{run_id}")).json()


async def test_collect_store_and_collect_again(api, pg):
    project_id = await make_project(api, 1, 2)
    source = ScriptedPosts(c2="empty")
    run_id = await start(api, project_id)
    await run_worker(source)

    run = await get_run(api, run_id)
    assert run["status"] == "SUCCESS"
    assert [(c["status"], c["posts_discovered"], c["new_posts"]) for c in run["competitor_runs"]] == [
        ("SUCCESS", 2, 2), ("NO_DATA", 0, 0),
    ]
    second = await start(api, project_id)
    await run_worker(source)
    run = await get_run(api, second)
    assert [(c["new_posts"], c["duplicates_skipped"]) for c in run["competitor_runs"]] == [(0, 2), (0, 0)]
    assert pg.query(Post).count() == 2
    assert pg.query(ScrapeObservation).count() == 4


async def test_captcha_pauses_the_run_and_resume_finishes_it(api):
    project_id = await make_project(api, 1, 2, 3)
    source = ScriptedPosts(c2=["captcha", "ok"])
    run_id = await start(api, project_id)
    await run_worker(source)
    run = await get_run(api, run_id)
    assert run["status"] == "PAUSED_MANUAL_INTERVENTION"
    assert source.calls == ["1", "2"]

    response = await api.post(f"/scrape-runs/{run_id}/resume")
    assert response.status_code == 200
    await run_worker(source)
    run = await get_run(api, run_id)
    assert run["status"] == "SUCCESS", run
    assert source.calls == ["1", "2", "2", "3"]


async def test_failures_are_visible_and_do_not_stop_others(api):
    project_id = await make_project(api, 1, 2)
    run_id = await start(api, project_id)
    await run_worker(ScriptedPosts(c1="broken"))
    run = await get_run(api, run_id)
    assert run["status"] == "PARTIAL_SUCCESS"
    assert (run["competitors_succeeded"], run["competitors_failed"]) == (1, 1)
    first = run["competitor_runs"][0]
    assert (first["status"], first["reason_code"], first["error_message"]) == ("ERROR", "LAYOUT_CHANGED", "Changed")


async def test_the_limited_view_is_partial_and_never_stops_or_empties_a_run(api, pg, monkeypatch):
    async def refuse(*args, **kwargs):
        raise AssertionError("Images must not be downloaded")

    monkeypatch.setattr("app.services.media_downloader.SimpleMediaDownloader.download", refuse)
    project_id = await make_project(api, 1, 2, 3)
    source = ScriptedPosts(c1="glimpse", c2="limited", c3="captcha")
    run_id = await start(api, project_id)
    await run_worker(source)
    run = await get_run(api, run_id)
    assert source.calls == ["1", "2", "3"]
    assert run["status"] == "PAUSED_MANUAL_INTERVENTION"  # because of the CAPTCHA only
    assert [(c["status"], c["reason_code"], c["new_posts"]) for c in run["competitor_runs"]] == [
        ("SUCCESS", "LIMITED_VIEW", 1), ("NOT_CHECKED", "LIMITED_VIEW", 0), ("VERIFICATION_REQUIRED", "CAPTCHA", 0),
    ]

    source.answers["c3"] = "limited"
    assert (await api.post(f"/scrape-runs/{run_id}/resume")).status_code == 200
    await run_worker(source)
    run = await get_run(api, run_id)
    assert (run["status"], run["competitors_succeeded"], run["competitors_failed"], run["competitors_completed"]) == (
        "PARTIAL_SUCCESS", 1, 0, 3)

    second = await start(api, project_id)
    await run_worker(source)
    assert (await get_run(api, second))["competitor_runs"][0]["duplicates_skipped"] == 1
    # The same post, although Google gave its image a new address.
    [post] = pg.query(Post)
    assert [m.media_url for m in post.media] == ["https://lh3.googleusercontent.com/6"]

    coverage = (await api.get(f"/projects/{project_id}/analytics/summary")).json()["coverage"]
    assert (coverage["competitors_limited"], coverage["competitors_not_checked"]) == (1, 2)
    warnings = " ".join(coverage["warnings"])
    assert "2 of 3 competitors could not be checked" in warnings and "have no posts" not in warnings


@pytest.mark.parametrize("answers, status", [
    (dict(c1="limited", c2="limited"), "PARTIAL_SUCCESS"),
    (dict(c1="limited", c2="broken"), "PARTIAL_SUCCESS"),
    (dict(c1="broken", c2="broken"), "FAILED"),
])
async def test_a_run_fails_only_when_every_business_failed(api, answers, status):
    project_id = await make_project(api, 1, 2)
    run_id = await start(api, project_id)
    await run_worker(ScriptedPosts(**answers))
    assert (await get_run(api, run_id))["status"] == status


async def test_two_workers_never_collect_the_same_run(api, redis):
    project_id = await make_project(api, 1)
    release = asyncio.Event()

    async def slow():
        await asyncio.wait_for(release.wait(), 10)
        return await ScriptedPosts().scrape("cid=1")

    source = ScriptedPosts(c1=slow)
    run_id = await start(api, project_id)
    first = asyncio.create_task(run_worker(source))
    while not source.calls:
        await asyncio.sleep(0.05)
    await redis.enqueue_job("scrape_job", run_id, _job_id="a-second-delivery")
    second = asyncio.create_task(run_worker(source))
    await asyncio.sleep(1)
    release.set()
    await asyncio.gather(first, second)
    assert source.calls == ["1"]
    assert (await get_run(api, run_id))["status"] == "SUCCESS"


async def test_concurrent_starts_create_one_run(api, pg):
    project_id = await make_project(api, 1)
    responses = await asyncio.gather(*(api.post(f"/projects/{project_id}/scrape") for _ in range(6)))
    assert sorted(r.status_code for r in responses) == [202, 409, 409, 409, 409, 409]
    assert pg.query(ScrapeRun).count() == 1


async def test_another_customer_sees_nothing(api):
    project_id = await make_project(api, 1)
    run_id = await start(api, project_id)
    await sign_in(api, "stranger@example.com")
    for method, path in [
        ("GET", f"/scrape-runs/{run_id}"),
        ("POST", f"/scrape-runs/{run_id}/resume"),
        ("DELETE", f"/projects/{project_id}/scrape-runs/{run_id}"),
        ("GET", f"/projects/{project_id}/scrape-runs"),
        ("GET", f"/projects/{project_id}/discovery-candidates"),
        ("GET", f"/projects/{project_id}/posts"),
        ("GET", f"/projects/{project_id}/reviews"),
        ("GET", f"/projects/{project_id}/analytics/summary"),
    ]:
        assert (await api.request(method, path)).status_code == 404, path


async def test_worker_shutdown_hands_the_run_back(api, pg):
    project_id = await make_project(api, 1, 2)
    started = asyncio.Event()

    async def hang():
        started.set()
        await asyncio.sleep(60)

    run_id = await start(api, project_id)
    task = asyncio.create_task(run_worker(ScriptedPosts(c2=hang)))
    await asyncio.wait_for(started.wait(), 10)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0.3)

    run = pg.get(ScrapeRun, run_id)
    statuses = [c.status for c in pg.query(ScrapeRunCompetitor).order_by(ScrapeRunCompetitor.created_at)]
    assert (run.status, statuses) == ("QUEUED", ["SUCCESS", "PENDING"])


async def test_cancel_stops_before_the_next_business(api):
    project_id = await make_project(api, 1, 2)
    source = ScriptedPosts()

    async def cancel_midway():
        assert (await api.post(f"/scrape-runs/{run_id}/cancel")).status_code == 200
        return await ScriptedPosts().scrape("cid=1")

    source.answers["c1"] = [cancel_midway, "ok"]
    run_id = await start(api, project_id)
    await run_worker(source)
    run = await get_run(api, run_id)
    assert (run["status"], source.calls) == ("CANCELLED", ["1"])
    assert [c["status"] for c in run["competitor_runs"]] == ["SUCCESS", "PENDING"]
    assert (await api.post(f"/scrape-runs/{run_id}/cancel")).status_code == 409

    # Work that was not done can still be picked up later, and nothing is collected twice.
    assert (await api.post(f"/scrape-runs/{run_id}/resume")).status_code == 200
    await run_worker(source)
    assert (await get_run(api, run_id))["status"] == "SUCCESS"
    assert source.calls == ["1", "2"]


async def test_a_crashed_worker_is_recovered_by_the_scheduler(api, pg, redis):
    project_id = await make_project(api, 1, 2)
    run_id = await start(api, project_id)
    # A killed process leaves the database and the queue exactly like this.
    run = pg.get(ScrapeRun, run_id)
    run.status, run.heartbeat_at = "RUNNING", datetime.now(timezone.utc) - timedelta(minutes=3)
    run.competitor_runs[0].status = "RUNNING"
    pg.commit()
    await redis.zrem("arq:queue", f"scrape_{run_id}")

    await worker_module.scheduler_tick({"redis": redis})
    source = ScriptedPosts()
    await run_worker(source)
    assert source.calls == ["1", "2"]
    assert (await get_run(api, run_id))["status"] == "SUCCESS"


async def test_a_run_that_keeps_crashing_is_ended(api, pg, redis):
    run_id = await start(api, await make_project(api, 1))
    run = pg.get(ScrapeRun, run_id)
    for expected in ("QUEUED", "QUEUED", "FAILED"):
        run.status, run.heartbeat_at = "RUNNING", datetime.now(timezone.utc) - timedelta(minutes=3)
        pg.commit()
        await worker_module.scheduler_tick({"redis": redis})
        pg.refresh(run)
        assert run.status == expected


async def test_other_jobs_run_during_a_collection_and_a_second_collection_waits(api, pg, redis, monkeypatch):
    monkeypatch.setattr(worker_module, "BROWSER_BUSY_RETRY_SECONDS", 0.2)
    first = await make_project(api, 1)
    second = await make_project(api, 2)
    active, most, ticks = 0, 0, []

    async def slow():
        nonlocal active, most
        active += 1
        most = max(most, active)
        for _ in range(100):  # The other jobs must finish while this one is still busy.
            if ticks:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.5)
        active -= 1
        return await ScriptedPosts().scrape("cid=9")

    async def other_job(ctx):
        ticks.append(active)

    runs = [await start(api, first), await start(api, second)]
    await redis.enqueue_job("other_job")
    await run_worker(ScriptedPosts(c1=slow, c2=slow), functions=[*worker_module.WorkerSettings.functions, func(other_job, name="other_job")])
    assert [(await get_run(api, r))["status"] for r in runs] == ["SUCCESS", "SUCCESS"]
    assert most == 1
    assert ticks


async def test_queue_down_is_reported_and_leaves_no_waiting_run(api, monkeypatch):
    from app.core.config import settings

    project_id = await make_project(api, 1)
    working = settings.REDIS_URL
    monkeypatch.setattr(settings, "REDIS_URL", "redis://127.0.0.1:1/0")
    assert (await api.post(f"/projects/{project_id}/scrape")).status_code == 503
    monkeypatch.setattr(settings, "REDIS_URL", working)
    runs = (await api.get(f"/projects/{project_id}/scrape-runs")).json()
    assert [r["status"] for r in runs] == ["FAILED"]
    await start(api, project_id)


async def test_search_choose_collect_through_http(api, monkeypatch):
    """The whole journey. Only Google's own answers are canned."""
    import httpx

    from app.core.config import settings
    from app.providers.discovery import factory
    from app.providers.discovery.google_places import GooglePlacesDiscoveryProvider

    from tests.test_discovery_accuracy import Google, make_place

    google = Google({"places": [make_place(1), make_place(2), make_place(3, lat=19.9)]})
    monkeypatch.setattr(settings, "GOOGLE_PLACES_API_KEY", "test-key")
    monkeypatch.setattr(settings, "DISCOVERY_PROVIDER", "google_places")
    monkeypatch.setattr(factory, "GooglePlacesDiscoveryProvider", lambda: GooglePlacesDiscoveryProvider(
        "test-key", http_client=httpx.AsyncClient(transport=httpx.MockTransport(google))
    ))
    project_id = (await api.post("/projects", json={"name": "Cafe"})).json()["id"]
    response = await api.post(f"/projects/{project_id}/discovery", json={"query": "cafe", "location": "Pune", "radius": 5})
    assert response.status_code == 201, response.text
    # No worker has run yet: a search must not depend on one.
    run = (await api.get(f"/projects/{project_id}/discovery-runs/{response.json()['id']}")).json()
    assert (run["status"], run["outside_radius"]) == ("SUCCESS", 1), run

    candidates = (await api.get(f"/projects/{project_id}/discovery-candidates")).json()
    assert [c["business_name"] for c in candidates] == ["Cafe 1", "Cafe 2"]
    chosen = await api.post(
        f"/projects/{project_id}/discovery-candidates/bulk-select", json={"candidate_ids": [c["id"] for c in candidates]}
    )
    assert [c["business"]["rating"] for c in chosen.json()] == [4.1, 4.1]

    source = ScriptedPosts()
    run_id = await start(api, project_id)
    await run_worker(source)
    assert source.calls == ["1001", "1002"]
    posts = (await api.get(f"/projects/{project_id}/posts")).json()
    assert posts["total"] == 4
    assert (await get_run(api, run_id))["status"] == "SUCCESS"


async def test_search_that_never_ran_is_closed_when_the_page_asks(api):
    """Without a worker nothing else would close it, and the page would say "Searching" forever."""
    from datetime import datetime, timedelta, timezone

    from app.core.database import SessionLocal
    from app.models.discovery import DiscoveryRun

    project_id = (await api.post("/projects", json={"name": "Cafe"})).json()["id"]
    with SessionLocal() as db:
        old = datetime.now(timezone.utc) - timedelta(minutes=6)
        db.add(DiscoveryRun(project_id=project_id, status="QUEUED", query="old", created_at=old, updated_at=old))
        db.add(DiscoveryRun(project_id=project_id, status="QUEUED", query="new"))
        db.commit()
    runs = (await api.get(f"/projects/{project_id}/discovery-runs")).json()
    assert {r["query"]: r["status"] for r in runs} == {"old": "FAILED", "new": "QUEUED"}


async def test_worker_health_tells_whether_a_worker_is_alive(api):
    import asyncio

    from app.core.arq import get_redis_pool
    from app.workers.main import WORKER_ALIVE_KEY, show_sign_of_life

    pool = await get_redis_pool()
    try:
        await pool.delete(WORKER_ALIVE_KEY)
        assert (await api.get("/health/worker")).json() == {"worker": "not running"}
        sign = asyncio.create_task(show_sign_of_life(pool))
        await asyncio.sleep(0.5)
        sign.cancel()
        assert (await api.get("/health/worker")).json() == {"worker": "running"}
        assert 0 < await pool.ttl(WORKER_ALIVE_KEY) <= 90
        await pool.delete(WORKER_ALIVE_KEY)
    finally:
        await pool.close()
