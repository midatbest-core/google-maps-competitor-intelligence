"""Drives the real collector and a real Chromium against local copies of the pages
Google can return. Nothing here contacts Google."""
import os

import pytest
import pytest_asyncio
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

from app.core.config import settings
from app.scraper.google_maps.adapter import GoogleMapsAdapter
from app.scraper.google_maps.browser import BrowserManager
from app.scraper.google_maps.locator import PostLocator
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

CATEGORY_CHIPS = '<div><div class="qnjtIb waIsr">Restaurants</div><div class="qnjtIb waIsr">Hotels</div></div>'


def limited(owner_post: str = "") -> str:
    """The page Google shows without signing in: a scrolling panel that ends in a notice.

    The post appears only after the panel was scrolled, as on a slow connection.
    """
    section = f"<div>From the owner</div>{owner_post}" if owner_post else ""
    return (
        f'<html><head><meta charset="utf-8"></head><body>{CATEGORY_CHIPS}<div role="main"><h1>Bean There</h1>'
        '<button role="tab" onclick="document.title=\'opened\'">Overview</button>'
        '<div id="panel" style="height:300px;overflow-y:auto"><div style="height:900px">Coffee shop</div><div id="owner"></div>'
        "<p>You're seeing a limited view of Google Maps. <button>See more</button></p></div></div>"
        f"<script>panel.addEventListener('scroll',()=>setTimeout(()=>{{owner.innerHTML={section!r}}},300),{{once:true}})</script>"
        "</body></html>"
    )


def owner_post(text: str, extra: str = "") -> str:
    return (
        '<div class="SBD2Rc waIsr" role="button"><div class="jQnbnc"><div class="HYLSGb">'
        f'<div class="VpMB0">{text}</div>{extra}</div><div class="lqMB">2 days ago</div>'
        '<div class="dsrqad"><a href="https://bean.example/roast">Learn more</a></div></div>'
        '<span><div style="background-image: url(https://lh3.googleusercontent.com/roast=h400);"></div></span></div>'
    )


LATEST = "Our autumn roast is back, and it is on the shelf from today until the end of the month."

PAGES = {
    "no_posts": place("<p>Coffee shop</p>", '<button role="tab">Overview</button><button role="tab">Reviews</button>'),
    "stated_empty": place('<div id="x"></div><script>function openUpdates(){x.innerHTML="No updates yet"}</script>', UPDATES_TAB),
    "changed_layout": place('<div id="x"></div><script>function openUpdates(){x.innerHTML="<article>Big sale</article>"}</script>', UPDATES_TAB),
    "consent": '<html><body><h1>Before you continue to Google</h1><form action="https://consent.google.com/save"><button>Reject all</button></form></body></html>',
    "captcha": '<html><body><p>Our systems have detected unusual traffic from your computer network.</p><form id="captcha-form"></form></body></html>',
    "limited": place("<p>You're seeing a limited view of Google Maps. Sign in</p>"),
    "limited_captcha": place("<p>You're seeing a limited view of Google Maps.</p><form id='captcha-form'></form>"),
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
        ("limited", "NOT_CHECKED", CollectionReason.LIMITED_VIEW),
        ("limited_captcha", "VERIFICATION_REQUIRED", CollectionReason.CAPTCHA),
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
async def test_the_limited_view_still_gives_its_latest_post():
    result, _ = await collect(html=limited(owner_post(LATEST)))
    assert (result.status, result.reason_code) == ("SUCCESS", CollectionReason.LIMITED_VIEW)
    [found] = result.posts
    assert (found.text_content, found.published_precision, found.text_truncated) == (LATEST, "day", False)
    assert (found.cta_url, found.media_urls) == ("https://bean.example/roast", ["https://lh3.googleusercontent.com/roast=h400"])
    again, _ = await collect(html=limited(owner_post(LATEST)))
    assert again.posts[0].fingerprint == found.fingerprint


@pytest.mark.asyncio
async def test_the_limited_view_without_a_post_is_not_called_no_posts():
    result, _ = await collect(html=limited())
    assert (result.status, result.reason_code, result.posts) == ("NOT_CHECKED", CollectionReason.LIMITED_VIEW, [])


@pytest.mark.asyncio
@pytest.mark.parametrize("text, extra", [("Our autumn roast is back, and it is…", ""), (LATEST, "<button>More</button>")])
async def test_only_a_visibly_shortened_post_counts_as_cut(text, extra):
    result, _ = await collect(html=limited(owner_post(text, extra)))
    assert result.posts[0].text_truncated


@pytest.mark.asyncio
async def test_an_error_page_is_not_mistaken_for_the_limited_view():
    result, _ = await collect(html=limited(), status=503)
    assert (result.status, result.reason_code) == ("ERROR", CollectionReason.PAGE_UNAVAILABLE)


def endless(posts_first: bool) -> str:
    """Eighty posts, ten more at each scroll to the end of the panel. Every post has two markers."""
    return f"""<body>{CATEGORY_CHIPS}<div role="main"><h1>Bean There</h1>
      <div id="f" style="height:500px;overflow-y:auto"><div style="height:1500px">overview</div></div></div><script>
      let n = 0;
      const more = () => {{ for (let i = 0; i < 10 && n < 80; i++, n++) {{
        const d = document.createElement("div");
        d.className = "localPostExpanded"; d.style.height = "150px"; d.dataset.sharingUrl = "https://x/?lpsid=P" + n;
        d.innerHTML = '<div class="TrG26d">Post number ' + n + ' with enough words</div>';
        f.append(d);
      }} }};
      {"more();" if posts_first else ""}
      f.addEventListener("scroll", () => {{ if (f.scrollTop + f.clientHeight > f.scrollHeight - 20) setTimeout(more, 100) }});
      </script></body>"""


@pytest.mark.asyncio
@pytest.mark.parametrize("posts_first", [True, False])
async def test_scrolling_counts_posts_and_not_their_markers(posts_first, monkeypatch):
    monkeypatch.setattr(settings, "SCRAPER_MAX_POSTS", 50)
    result, _ = await collect(html=endless(posts_first))
    assert (result.status, len(result.posts)) == ("SUCCESS", 50)


@pytest.mark.asyncio
async def test_images_are_not_requested_but_their_addresses_are_read():
    manager = BrowserManager()
    try:
        page = await manager.new_page()
        failed = []
        page.on("requestfailed", lambda request: failed.append(request.url))
        await page.set_content(place("From the owner" + owner_post(LATEST).replace('<div style="', '<div style="height: 9px; ')))
        await page.wait_for_timeout(300)
        assert failed == ["https://lh3.googleusercontent.com/roast=h400"]
        [post] = GoogleMapsAdapter._read_posts(PostLocator.locate(BeautifulSoup(await page.content(), "html.parser"))).posts
        assert post.media_urls == failed
    finally:
        await manager.stop()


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
