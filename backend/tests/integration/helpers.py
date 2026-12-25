import signal
from datetime import datetime, timedelta, timezone

from arq.worker import Worker

from app.scraper.schemas import CollectionReason, NormalizedPost, ScrapeResult
from app.workers import main as worker_module


class ScriptedPosts:
    """A post source whose answer for each business is chosen by the test."""

    def __init__(self, **answers):
        self.answers, self.calls = answers, []

    async def scrape(self, url):
        cid = url.split("cid=")[1]
        self.calls.append(cid)
        answer = self.answers.get(f"c{cid}", "ok")
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            return await answer()
        if answer == "captcha":
            return ScrapeResult(status="VERIFICATION_REQUIRED", reason_code=CollectionReason.CAPTCHA, error_message="CAPTCHA")
        if answer == "limited":
            return ScrapeResult(status="NOT_CHECKED", reason_code=CollectionReason.LIMITED_VIEW, error_message="Limited")
        if answer == "glimpse":
            text = f"The latest post of business {cid}, the only one that can be seen."
            return ScrapeResult(reason_code=CollectionReason.LIMITED_VIEW, posts=[
                NormalizedPost(fingerprint=f"{cid}-latest", text_content=text, published_precision="day",
                               published_date=datetime.now(timezone.utc) - timedelta(days=2), media_urls=[f"https://lh3.googleusercontent.com/{len(self.calls)}"]),
            ])
        if answer == "broken":
            return ScrapeResult(status="ERROR", reason_code=CollectionReason.LAYOUT_CHANGED, error_message="Changed")
        if answer == "empty":
            return ScrapeResult(status="NO_DATA", reason_code=CollectionReason.NO_POSTS)
        return ScrapeResult(posts=[
            NormalizedPost(source_id=f"{cid}-{n}", fingerprint=f"{cid}-{n}", text_content=f"Post {n} from business {cid}, fresh bread today.")
            for n in range(2)
        ])

    async def close(self):
        pass


async def run_worker(posts=None, functions=None, **options):
    """Run the real ARQ worker until its queue is empty."""
    async def startup(ctx):
        if posts:
            ctx["scraper_adapter"] = posts

    from app.core.arq import redis_settings_from_url
    from app.core.config import settings

    worker = Worker(
        functions=functions or worker_module.WorkerSettings.functions,
        redis_settings=redis_settings_from_url(settings.REDIS_URL),
        on_startup=startup, burst=True, poll_delay=0.05, handle_signals=False,
        max_jobs=worker_module.WorkerSettings.max_jobs, **options,
    )
    try:
        await worker.async_run()
    finally:
        # ARQ closes with SIGUSR1, which Windows lacks; SIGINT does the same work.
        worker.handle_sig(signal.SIGINT)
        worker._handle_signals = True
        await worker.close()
    return worker


async def make_project(api, *cids):
    project = (await api.post("/projects", json={"name": "Bakery"})).json()
    for cid in cids:
        response = await api.post(
            f"/projects/{project['id']}/competitors/direct",
            json={"business_name": f"Business {cid}", "source_url": f"https://maps.google.com/?cid={cid}"},
        )
        response.raise_for_status()
    return project["id"]
