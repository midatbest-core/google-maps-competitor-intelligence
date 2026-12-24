import asyncio
import logging
import re
from typing import Optional

from playwright.async_api import Locator, Page

from app.core.config import settings

logger = logging.getLogger(__name__)

# Only markers that belong to a post. A generic role="feed" is deliberately absent:
# search results and reviews use it too, and would be stored as posts. So is ".waIsr",
# which the category buttons above the map share with posts.
POST_SELECTOR = ", ".join(
    [
        "[data-post-id]",
        "[data-update-id]",
        "[data-sharing-url]",
        ".localPostExpanded",
        ".TrG26d",
        ".SBD2Rc",
        ".ODSEW-BN9H-post",
    ]
)
# The page has settled once any of these exists: a place, a result list or a block.
SETTLED_SELECTOR = (
    '[role="main"] h1, [role="feed"] a[href*="/maps/place/"], '
    '#captcha-form, .g-recaptcha, form[action*="consent."]'
)
_UPDATES_NAME = re.compile(r"^(updates|posts)\b", re.I)
_LOCAL_POSTS_NAME = re.compile(r"(see|view)( all)? (local )?(posts|updates)", re.I)

_COUNT_JS = """
(selector) => [...document.querySelectorAll(selector)].filter(e => !e.parentElement?.closest(selector)).length
"""

_SCROLL_JS = """
(selector) => {
  const posts = document.querySelectorAll(selector);
  const main = document.querySelector('[role="main"]');
  const scrolls = e => /(auto|scroll)/.test(getComputedStyle(e).overflowY) && e.scrollHeight > e.clientHeight + 4;
  // Without a post to start from, take the largest scrolling panel inside the business page.
  let el = posts.length ? posts[posts.length - 1]
    : [...(main?.querySelectorAll('*') ?? [])].filter(scrolls).sort((a, b) => b.scrollHeight - a.scrollHeight)[0] ?? main;
  while (el && el !== document.documentElement) {
    if (scrolls(el)) {
      el.scrollTop = el.scrollHeight;
      return true;
    }
    el = el.parentElement;
  }
  window.scrollTo(0, document.body.scrollHeight);
  return false;
}
"""


class ProfileNavigator:
    """Moves around a business page. It never decides what the page means."""

    def __init__(self, page: Page):
        self.page = page

    async def open(self, url: str) -> Optional[int]:
        """Open the page and wait for it to settle. Returns the HTTP status."""
        response = await self.page.goto(url, wait_until="domcontentloaded")
        status = response.status if response else None
        if status is None or status < 400:  # an error page never settles into a business page
            await self.page.wait_for_selector(SETTLED_SELECTOR, state="attached", timeout=15_000)
        return status

    async def post_count(self) -> int:
        """Posts on the page. One post can carry several markers, inside one another."""
        return await self.page.evaluate(_COUNT_JS, POST_SELECTOR)

    async def open_updates(self) -> bool:
        """Open the full list of posts. Returns False when the page offers none."""
        main = self.page.locator('[role="main"]')
        for candidate in (
            main.get_by_role("tab", name=_UPDATES_NAME),
            main.get_by_role("button", name=_LOCAL_POSTS_NAME),
            main.get_by_role("button", name=_UPDATES_NAME),
        ):
            if await self._click_first(candidate):
                await self._wait_for_posts()
                return True
        return False

    @staticmethod
    async def _click_first(locator: Locator) -> bool:
        for index in range(min(await locator.count(), 3)):
            item = locator.nth(index)
            if await item.is_visible():
                await item.click(timeout=5_000)
                return True
        return False

    async def look_for_latest_post(self) -> None:
        """The limited view holds one post at most, so one scroll and a short wait are enough."""
        await self.page.evaluate(_SCROLL_JS, POST_SELECTOR)
        await self._wait_for_posts(2.0)

    async def _wait_for_posts(self, seconds: float = 8.0) -> None:
        for _ in range(int(seconds / 0.25)):
            if await self.post_count():
                return
            await asyncio.sleep(0.25)

    async def scroll_for_inline_posts(self) -> None:
        """Scroll the overview, where some businesses show posts without a tab."""
        for _ in range(8):
            if await self.post_count():
                return
            await self.page.evaluate(_SCROLL_JS, POST_SELECTOR)
            await asyncio.sleep(0.4)

    async def load_all_posts(self) -> None:
        """Keep scrolling until no more posts appear or the limit is reached."""
        seen, stalls = await self.post_count(), 0
        while seen < settings.SCRAPER_MAX_POSTS and stalls < 3:
            await self.page.evaluate(_SCROLL_JS, POST_SELECTOR)
            await asyncio.sleep(0.8)
            count = await self.post_count()
            stalls = stalls + 1 if count <= seen else 0
            seen = max(seen, count)

    async def expand_long_posts(self) -> None:
        more = self.page.locator(POST_SELECTOR).get_by_role(
            "button", name=re.compile(r"^(see |read |show )?more$", re.I)
        )
        for index in reversed(range(min(await more.count(), settings.SCRAPER_MAX_POSTS))):
            try:
                await more.nth(index).click(timeout=1_000)
            except Exception as exc:
                logger.debug("Could not expand a post: %s", exc)
