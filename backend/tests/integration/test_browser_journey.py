"""The built interface in a real browser, against the real API, worker, PostgreSQL and queue.

Only the answers of Google Places, Google Maps and Gemini are canned. Needs Node and
`npm ci` in frontend/. The interface is built here with a local API address, because the
normal build talks to production. Set E2E_SCREENSHOTS to a folder to keep pictures.
"""
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import uvicorn
from playwright.async_api import async_playwright, expect

from app.providers.ai import gemini
from app.scraper.schemas import NormalizedPost, ScrapeResult

from .helpers import ScriptedPosts, run_worker
from .test_intelligence_workflow import Gemini

pytestmark = pytest.mark.asyncio
FRONTEND = Path(__file__).resolve().parents[3] / "frontend"
TOPICS = {
    1001: ["Fresh bread", "Fresh bread", "Birthday cakes"],
    1002: ["Coffee specials", "Birthday cakes", "Coffee specials", "Weekend brunch"],
    1003: ["Weekend brunch"],
}


class Maps(ScriptedPosts):
    """Dated posts, several per business."""

    async def scrape(self, url):
        result = await super().scrape(url)
        if result.status != "SUCCESS" or result.reason_code:
            return result
        cid = int(url.split("cid=")[1])
        topics, amount = TOPICS[cid], {1001: 6, 1002: 16, 1003: 3}[cid]
        return ScrapeResult(posts=[
            NormalizedPost(
                source_id=f"{cid}-{n}", fingerprint=f"{cid}-{n}", source_url=f"https://www.google.com/maps?post={cid}{n}",
                text_content=f"{topics[n % len(topics)]} at our place, number {n}. Come and visit us this week!",
                published_date=datetime.now(timezone.utc) - timedelta(days=3 + n * (5 if cid == 1002 else 9)),
                published_precision="day",
            )
            for n in range(amount)
        ])


class Assistant(Gemini):
    def AIAnalysisResult(self, prompt):
        post = prompt.split("<post>")[-1]
        topic = next((t for ts in TOPICS.values() for t in ts if t in post), "Other")
        return {"topic": topic, "keywords": topic.lower().split(), "content_type": "Update", "cta_type": "visit", "summary": "s"}

    def CombinedIntelligenceOutput(self, prompt):
        refs = re.findall(r'^\[(P\d+)\] \{"business": "Cafe 2"', prompt, re.M)
        return {
            "competitor_insights": [], "strategic_disconnects": [],
            "business_opportunities": [{"opportunity": "Invented", "evidence": ["P999"]}],
            "actionable_recommendations": [{
                "title": "Show your coffee", "description": "Post about it weekly.", "category": "marketing",
                "rationale": "Cafe 2 does so often.", "priority": "HIGH", "evidence": refs[:2]}],
            "content_ideas": [],
        }


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(url):
    for _ in range(100):
        try:
            if httpx.get(url, trust_env=False).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise RuntimeError(f"{url} did not start")


@pytest.fixture
def outside(monkeypatch):
    """Canned Google Places and Gemini."""
    from app.core.config import settings
    from app.providers.discovery import factory
    from app.providers.discovery.google_places import GooglePlacesDiscoveryProvider

    from tests.test_discovery_accuracy import Google, make_place

    for name, value in (
        ("APP_ENV", "development"), ("AI_PROVIDER", "gemini"), ("GEMINI_API_KEY", "test-key"), ("EMBEDDING_PROVIDER", "auto"),
        ("GOOGLE_PLACES_API_KEY", "test-key"), ("DISCOVERY_PROVIDER", "google_places"),
    ):
        monkeypatch.setattr(settings, name, value)
    places, assistant, real = Google({"places": [make_place(1), make_place(2), make_place(3)]}), Assistant(), httpx.AsyncClient
    monkeypatch.setattr(factory, "GooglePlacesDiscoveryProvider", lambda: GooglePlacesDiscoveryProvider(
        "test-key", http_client=real(transport=httpx.MockTransport(places))
    ))

    class Client(real):
        def __init__(self, **kwargs):
            super().__init__(**{"transport": httpx.MockTransport(assistant), **kwargs})

    monkeypatch.setattr(gemini.httpx, "AsyncClient", Client)
    monkeypatch.setattr(gemini, "RETRY_BASE_SECONDS", 0)
    return assistant


@pytest.fixture(scope="session")
def bundle(tmp_path_factory):
    node, vite = shutil.which("node"), FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"
    if not node or not vite.exists():
        pytest.skip("Run npm ci in frontend/ first")
    folder = tmp_path_factory.mktemp("web")
    subprocess.run(
        [node, vite, "build", "--outDir", folder, "--emptyOutDir"], cwd=FRONTEND, check=True, capture_output=True,
        env={**os.environ, "VITE_API_URL": "/api", "VITE_API_BASE_URL": "/api"},
    )
    return [node, vite, "preview", "--outDir", folder, "--host", "127.0.0.1", "--strictPort", "--port"]


@pytest.fixture
def site(sessions, redis, bundle):
    """The API and the built interface on two local ports."""
    from app.core.database import get_db
    from app.main import app

    def session():
        with sessions() as db:
            yield db

    saved = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = session
    api_port, web_port = free_port(), free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=api_port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    web = subprocess.Popen(
        [*bundle, str(web_port)], cwd=FRONTEND, env={**os.environ, "API_PROXY_TARGET": f"http://127.0.0.1:{api_port}"},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        wait_for(f"http://127.0.0.1:{api_port}/health")
        wait_for(f"http://127.0.0.1:{web_port}/")
        yield f"http://127.0.0.1:{web_port}"
    finally:
        web.kill()
        web.wait()
        server.should_exit = True
        thread.join(10)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(saved)


@pytest_asyncio.fixture
async def page(site):
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch()
        page = await browser.new_page(base_url=site, viewport={"width": 1280, "height": 860})
        # Nothing outside this machine is contacted.
        page.faults = []

        async def refuse(route):
            if "fonts.g" not in route.request.url:
                page.faults.append(f"Tried to contact {route.request.url}")
            await route.abort()

        await page.route(lambda url: not url.startswith(site), refuse)
        page.on("pageerror", lambda error: page.faults.append(str(error)))
        yield page
        await browser.close()
        assert not page.faults


async def picture(page, name):
    folder = os.environ.get("E2E_SCREENSHOTS")
    if folder:
        await page.wait_for_timeout(300)
        await page.screenshot(path=f"{folder}/{name}.png", full_page=True)


async def register(page):
    await page.goto("/login")
    await page.get_by_text("Sign up").click()
    await page.get_by_placeholder("John Doe").fill("Owner")
    await page.get_by_placeholder("you@example.com").fill("browser@example.com")
    await page.get_by_placeholder("••••••••").fill("local-Test-pass-1")
    await page.get_by_role("button", name="Register").click()
    await page.wait_for_url("**/dashboard")


async def go(page, section):
    await page.get_by_role("navigation", name="Main").get_by_role("link", name=section, exact=True).click()


async def button(page, name, **options):
    await page.get_by_role("button", name=name, **options).click()


async def send(page, name, **options):
    """Press a button and wait until the server has taken the request."""
    async with page.expect_response(lambda r: r.request.method == "POST"):
        await button(page, name, **options)


async def project_with_competitors(page):
    await register(page)
    await page.get_by_role("link", name="New project").first.click()
    await page.get_by_label("Name").fill("My cafe")
    await button(page, "Create and find competitors")
    await page.get_by_label("Type of business").fill("cafe")
    await page.get_by_label("Near").fill("Pune")
    await send(page, "Search", exact=True)
    await expect(page.get_by_text("Searching for")).to_be_visible()
    await run_worker()
    await expect(page.get_by_role("link", name="Cafe 3")).to_be_visible(timeout=10_000)
    await page.get_by_label("Select all").check()
    await picture(page, "find")
    await button(page, "Follow", exact=True)
    await expect(page.get_by_text("You have been through every result.")).to_be_visible()


async def test_from_registration_to_a_draft(page, outside):
    await project_with_competitors(page)

    await go(page, "Competitors")
    await page.get_by_role("row", name="Cafe 1").get_by_role("button", name="This is mine").click()
    await expect(page.get_by_text("You", exact=True)).to_be_visible()
    await picture(page, "competitors")

    await go(page, "Collection")
    await button(page, "Collect posts now")
    await expect(page.get_by_text("Waiting to start").first).to_be_visible()
    maps = Maps(c1003="captcha")
    await run_worker(maps)
    # A block is shown as a pause, never as "no posts".
    await expect(page.get_by_text("Paused by Google").first).to_be_visible(timeout=10_000)
    await expect(page.get_by_role("row", name="Cafe 3")).to_contain_text("Blocked by Google")
    await picture(page, "collection-paused")
    maps.answers.clear()
    await send(page, "Resume with the unfinished businesses")
    await run_worker(maps)
    await expect(page.get_by_text("Finished", exact=True).first).to_be_visible(timeout=10_000)
    assert maps.calls == ["1001", "1002", "1003", "1003"]
    await picture(page, "collection-done")

    await go(page, "Posts")
    await expect(page.get_by_text("25 posts", exact=True)).to_be_visible()
    await page.get_by_label("Search").fill("Weekend brunch")
    await expect(page.get_by_text("7 posts", exact=True)).to_be_visible()
    await page.reload()
    await expect(page.get_by_text("7 posts", exact=True)).to_be_visible()
    await picture(page, "posts")
    await button(page.locator("article").first, "Details")
    await expect(page.get_by_role("dialog")).to_contain_text("Similar posts")
    await picture(page, "post-dialog")
    await page.keyboard.press("Escape")
    await expect(page.get_by_role("dialog")).to_have_count(0)

    await go(page, "Compare")
    bar = page.get_by_role("listitem").filter(has_text="Coffee specials")
    await expect(bar).to_contain_text("1 of 2 competitors")
    await picture(page, "compare")
    await button(bar, "See posts")
    await expect(page.get_by_role("dialog").locator("blockquote").first).to_contain_text("Coffee specials at our place")
    await button(page, "Close")
    async with page.expect_download() as download:
        await button(page, "CSV")
    assert "Coffee specials" in Path(await (await download.value).path()).read_text(encoding="utf-8")

    await go(page, "Overview")
    await expect(page.get_by_text("Create your first report")).to_be_visible()
    await picture(page, "overview")

    await go(page, "Reports")
    await button(page, "Create a report")
    await expect(page.get_by_role("heading", name="Show your coffee")).to_be_visible(timeout=10_000)
    await expect(page.get_by_text("did not point to a real post or review: 1.")).to_be_visible()
    await expect(page.get_by_text("Invented")).to_have_count(0)
    await page.get_by_text("2 sources").click()
    await expect(page.locator("blockquote").first).to_contain_text("at our place")
    await picture(page, "report")

    await go(page, "Compare")
    await page.get_by_role("listitem").filter(has_text="Coffee specials").get_by_role("link", name="Write about this").click()
    outside.draft = "Our coffee is now 20% off, and every guest gets a free cookie."
    await button(page, "Write a draft")
    await expect(page.get_by_text("Waiting", exact=True)).to_be_visible()
    await run_worker()
    await expect(page.get_by_text("Check before you publish")).to_be_visible(timeout=10_000)
    await expect(page.get_by_text("20%, free")).to_be_visible()
    outside.draft = "Come by for a quiet hour and a slice of cake."
    await button(page, "Change it")
    await page.get_by_label("What should be different?").fill("No offers")
    await button(page, "Write a new version")
    await expect(page.get_by_role("dialog")).to_have_count(0)
    await run_worker()
    await expect(page.get_by_text("a quiet hour")).to_be_visible(timeout=10_000)
    await picture(page, "content")

    await go(page, "Reviews")
    await expect(page.get_by_text("off by default")).to_be_visible()
    await picture(page, "reviews")

    await check_small_screen(page)

    await go_overview_and_delete(page)


async def check_small_screen(page):
    await page.set_viewport_size({"width": 375, "height": 740})
    project = re.search(r"/projects/[^/]+", page.url).group()
    for path in ("", "/competitors", "/competitors/find", "/scraping", "/posts", "/reviews", "/strategy", "/intelligence", "/generate"):
        await page.goto(project + path)
        await expect(page.locator("h1")).to_be_visible()
        await expect(page.locator(".skeleton")).to_have_count(0)
        # Phones differ in their system font, so there must be room for a wide one.
        font = await page.add_style_tag(content="* { font-family: Verdana, 'DejaVu Sans', sans-serif !important }")
        wide = await page.evaluate("document.documentElement.scrollWidth - innerWidth")
        assert wide <= 0, f"{path} is {wide}px wider than the screen"
        await font.evaluate("e => e.remove()")
        unnamed = await page.evaluate("""[...document.querySelectorAll('button, a, input, select, textarea')].filter(e =>
            e.checkVisibility({visibilityProperty: true}) && !(e.innerText?.trim() || e.ariaLabel || e.title || e.labels?.length)).map(e => e.outerHTML)""")
        assert unnamed == [], path
        await picture(page, f"phone{path.replace('/', '-')}")
    await button(page, "Menu", exact=True)
    await go(page, "Posts")
    await expect(page.locator("h1")).to_have_text("Posts")
    await page.set_viewport_size({"width": 1280, "height": 860})


async def go_overview_and_delete(page):
    await go(page, "Overview")
    await button(page, "Delete project")
    await button(page.get_by_role("dialog"), "Delete project")
    await expect(page.get_by_text("No projects yet")).to_be_visible()


async def test_partial_data_is_labelled(page, outside):
    shown = []

    async def image(route):
        shown.append(route.request.url)
        await route.fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg"/>')

    # Images are not stored, so the page shows them from Google's own address.
    await page.route("https://lh3.googleusercontent.com/**", image)
    await project_with_competitors(page)
    await go(page, "Collection")
    await button(page, "Collect posts now")
    await expect(page.get_by_text("Waiting to start").first).to_be_visible()
    await run_worker(Maps(c1002="glimpse", c1003="limited"))
    await expect(page.get_by_text("Finished with gaps").first).to_be_visible(timeout=10_000)
    await expect(page.get_by_role("row", name="Cafe 2")).to_contain_text("Latest visible post only")
    row = page.get_by_role("row", name="Cafe 3")
    await expect(row).to_contain_text("Could not check")
    await expect(row.locator("td").nth(1)).to_have_text("–")
    await picture(page, "partial-collection")

    await go(page, "Compare")
    await expect(page.get_by_role("listitem").filter(has_text="Birthday cakes")).to_contain_text("2 competitor posts, none of yours analysed")
    await expect(page.get_by_text("so numbers of posts are shown instead of percentages")).to_be_visible()
    await expect(page.locator("main")).not_to_contain_text("%")
    await expect(page.get_by_text("Only some posts seen").first).to_be_visible()
    await picture(page, "partial-compare")
    async with page.expect_download() as download:
        await button(page, "CSV")
    text = Path(await (await download.value).path()).read_text(encoding="utf-8")
    assert '"Birthday cakes","1","2","","",""' in text
    await check_small_screen(page)
    assert shown


async def test_a_post_is_added_by_hand_and_deleted(page, outside):
    await project_with_competitors(page)
    await go(page, "Posts")
    await button(page, "Add a post")
    dialog = page.get_by_role("dialog")
    await dialog.get_by_label("Published by").select_option(label="Cafe 2")
    await dialog.get_by_label("Text of the post").fill("Weekend brunch from now on, every Sunday from nine.")
    await dialog.get_by_label("Date").fill((datetime.now() - timedelta(days=1)).date().isoformat())
    await picture(page, "add-post")
    await page.set_viewport_size({"width": 375, "height": 760})
    await picture(page, "phone-add-post")
    await page.set_viewport_size({"width": 1280, "height": 860})
    await send(page, "Add post", exact=True)
    post = page.locator("article")
    await expect(post).to_contain_text("Added by hand")
    await run_worker()
    await page.reload()
    await expect(post).to_contain_text("Weekend brunch")
    await picture(page, "posts-by-hand")
    await check_small_screen(page)
    await go(page, "Posts")

    await button(page, "Add a post")
    await dialog.get_by_label("Published by").select_option(label="Cafe 2")
    await dialog.get_by_label("Text of the post").fill("weekend brunch from now on, every sunday from nine.")
    await send(page, "Add post", exact=True)
    await expect(dialog).to_contain_text("You have already added this post")
    await page.keyboard.press("Escape")

    await button(post, "Details")
    await picture(page, "post-by-hand-dialog")
    await button(dialog, "Delete")
    await expect(dialog).to_contain_text("This cannot be undone")
    await button(dialog, "Delete")
    await expect(page.get_by_text("No posts yet")).to_be_visible()


async def test_failures_are_explained(page, outside):
    outside.down = True
    await project_with_competitors(page)
    await go(page, "Collection")
    await button(page, "Collect posts now")
    await expect(page.get_by_role("button", name="Collection is running")).to_be_disabled()
    await button(page, "Cancel", exact=True)
    await expect(page.get_by_text("Cancelled").first).to_be_visible()
    await send(page, "Resume with the unfinished businesses")
    await run_worker(Maps(c1001="broken", c1002="empty"), max_tries=1)
    await expect(page.get_by_text("Finished with gaps").first).to_be_visible(timeout=10_000)
    await expect(page.get_by_role("row", name="Cafe 1")).to_contain_text("Google changed its page")
    await expect(page.get_by_role("row", name="Cafe 2")).to_contain_text("Has no posts")

    await go(page, "Reports")
    await button(page, "Create a report")
    await expect(page.get_by_text("The report could not be written")).to_be_visible(timeout=10_000)
    await expect(page.get_by_text("No report yet")).to_be_visible()

    await go(page, "Content")
    await send(page, "Write a draft")
    await run_worker()
    await expect(page.get_by_text("Failed", exact=True)).to_be_visible(timeout=10_000)
    outside.down = False
    await send(page, "Try again")
    await run_worker()
    await expect(page.get_by_text("Ready", exact=True)).to_be_visible(timeout=10_000)

    # The server goes away while a page is open.
    await page.route("**/api/**", lambda route: route.abort())
    await go(page, "Posts")
    await expect(page.get_by_text("The server cannot be reached").first).to_be_visible()
    await page.unroute("**/api/**")
    await button(page.get_by_role("alert").first, "Try again")
    await expect(page.locator("article")).to_have_count(3)
