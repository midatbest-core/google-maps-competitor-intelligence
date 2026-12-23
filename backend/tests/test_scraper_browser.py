"""Drives the real collector and a real Chromium against local copies of the pages
Google can return. Nothing here contacts Google."""
import os

import pytest
import pytest_asyncio
from playwright.async_api import async_playwright

from app.core.config import settings
from app.scraper.google_maps.adapter import GoogleMapsAdapter
from app.scraper.google_maps.browser import BrowserManager
from app.scraper.schemas import CollectionReason

URL = "https://maps.google.com/?cid=42"


def place(body: str = "", tabs: str = "") -> str:
    return f'<html><body><div role="main"><h1>Bean There</h1><div role="tablist">{tabs}</div>{body}</div></body></html>'


def post(n: int, text: str | None = None) -> str:
    text = text or f"Update number {n}: fresh roast is on the shelf from today."
    return (
        f'<div class="localPostExpanded" data-sharing-url="https://maps.google.com/?cid=42&lpsid=P{n}">'
        f'<div class="TrG26d">{text}</div><span class="TW2TI">{n + 1} days ago</span></div>'
    )


UPDATES_TAB = '<button role="tab" onclick="openUpdates()">Updates</button>'

FULL_LIST = place(
    # The overview shows one shortened preview. The tab holds 25 posts, loaded 10 at a time.
    '<div id="overview"><div class="SBD2Rc"><div class="taHin">Update number 0: fresh roast is…</div></div></div>'
    '<div id="list" style="height:300px;overflow-y:auto"></div>'
    "<script>const posts=" + str([post(i) for i in range(25)]) + ";let shown=0;"
    "const list=document.getElementById('list');"
    "function more(){list.insertAdjacentHTML('beforeend',posts.slice(shown,shown+10).join(''));shown+=10}"
    "function openUpdates(){document.getElementById('overview').remove();setTimeout(more,400)}"
    "list.addEventListener('scroll',()=>setTimeout(()=>shown<posts.length&&more(),200))</script>",
    UPDATES_TAB,
)

PAGES = {
    "no_posts": place("<p>Coffee shop</p>", '<button role="tab">Overview</button><button role="tab">Reviews</button>'),
    "stated_empty": place('<div id="x"></div><script>function openUpdates(){x.innerHTML="No updates yet"}</script>', UPDATES_TAB),
    "changed_layout": place('<div id="x"></div><script>function openUpdates(){x.innerHTML="<article>Big sale</article>"}</script>', UPDATES_TAB),
    "consent": '<html><body><h1>Before you continue to Google</h1><form action="https://consent.google.com/save"><button>Reject all</button></form></body></html>',
    "captcha": '<html><body><p>Our systems have detected unusual traffic from your computer network.</p><form id="captcha-form"></form></body></html>',
    "limited": place("<p>You're seeing a limited view of Google Maps. Sign in</p>"),
    "results": '<html><body><div role="main"><h1>Results</h1><div role="feed">'
    '<div><a href="https://www.google.com/maps/place/A">Other Cafe, a place that is not ours</a></div>'
    '<div><a href="https://www.google.com/maps/place/B">Another Cafe, also not ours at all</a></div></div></div></body></html>',
    "reviews_feed": place('<div role="feed"><div>A review with plenty of words in it, long enough to look like a post.</div></div>'),
    "unreadable_posts": place('<div data-post-id="1"></div><div data-post-id="2"></div>'),
    "some_unreadable": place(post(1) + '<div class="localPostExpanded"></div>'),
}


class LocalPages(BrowserManager):
    def __init__(self, html="", status=200, abort=False):
        super().__init__()
        self.html, self.http_status, self.abort = html, status, abort
        self.requested = []

    async def new_page(self):
        page = await super().new_page()
        page.set_default_timeout(3000)

        async def answer(route):
            self.requested.append(route.request.url)
            if self.abort:
                await route.abort("connectionrefused")
            else:
                await route.fulfill(status=self.http_status, content_type="text/html", body=self.html)

        await page.route("**/*", answer)
        return page


@pytest_asyncio.fixture(autouse=True)
async def chromium(monkeypatch):
    monkeypatch.setattr(settings, "SCRAPER_DELAY_MIN", 0)
    monkeypatch.setattr(settings, "SCRAPER_DELAY_MAX", 0)
    async with async_playwright() as playwright:
        if not os.path.exists(playwright.chromium.executable_path):
            pytest.skip("Chromium is not installed: run 'playwright install chromium'")


async def collect(url=URL, **page):
    pages = LocalPages(**page)
    adapter = GoogleMapsAdapter(pages)
    try:
        return await adapter.scrape(url), pages
    finally:
        await adapter.close()


@pytest.mark.asyncio
async def test_opens_the_full_list_and_loads_every_page_of_posts():
    result, pages = await collect(html=FULL_LIST)
    assert result.status == "SUCCESS"
    assert result.page_title == "Bean There"
    assert [p.source_id for p in result.posts] == [f"P{i}" for i in range(25)]
    assert not any(p.text_truncated for p in result.posts)
    assert result.posts[0].source_url == "https://maps.google.com/?cid=42&lpsid=P0"
    assert result.posts[0].published_precision == "day"
    assert "hl=en" in pages.requested[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("page", ["no_posts", "stated_empty", "reviews_feed"])
async def test_absence_is_reported_only_from_a_loaded_business_page(page):
    result, _ = await collect(html=PAGES[page])
    assert (result.status, result.reason_code) == ("NO_DATA", CollectionReason.NO_POSTS)
    assert result.posts == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "page, status, reason",
    [
        ("consent", "VERIFICATION_REQUIRED", CollectionReason.CONSENT_REQUIRED),
        ("captcha", "VERIFICATION_REQUIRED", CollectionReason.CAPTCHA),
        ("limited", "VERIFICATION_REQUIRED", CollectionReason.LIMITED_VIEW),
        ("results", "ERROR", CollectionReason.NOT_A_PLACE),
        ("changed_layout", "ERROR", CollectionReason.LAYOUT_CHANGED),
        ("unreadable_posts", "ERROR", CollectionReason.LAYOUT_CHANGED),
    ],
)
async def test_every_other_page_is_a_failure_with_its_reason(page, status, reason):
    result, _ = await collect(html=PAGES[page])
    assert (result.status, result.reason_code) == (status, reason)
    assert result.posts == []
    assert result.error_message


@pytest.mark.asyncio
async def test_partly_readable_page_keeps_the_good_posts_and_says_so():
    result, _ = await collect(html=PAGES["some_unreadable"])
    assert (result.status, result.reason_code) == ("SUCCESS", CollectionReason.PARTIAL)
    assert len(result.posts) == 1 and len(result.failures) == 1
    assert result.error_message == "1 of 2 posts could not be read."


@pytest.mark.asyncio
async def test_unreachable_google_is_a_failure():
    result, _ = await collect(abort=True)
    assert (result.status, result.reason_code) == ("ERROR", CollectionReason.NETWORK)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "http_status, reason", [(429, CollectionReason.RATE_LIMITED), (404, CollectionReason.PAGE_UNAVAILABLE), (503, CollectionReason.PAGE_UNAVAILABLE)]
)
async def test_http_errors(http_status, reason):
    result, _ = await collect(html="<html><body>Error</body></html>", status=http_status)
    assert result.reason_code == reason


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url", ["http://169.254.169.254/latest/meta-data", "file:///etc/passwd", "https://google.com.evil.test/maps", "https://www.google.com/search?q=x"]
)
async def test_links_outside_google_maps_are_never_opened(url):
    result, pages = await collect(url=url, html=PAGES["no_posts"])
    assert result.reason_code == CollectionReason.INVALID_LINK
    assert pages.requested == []
