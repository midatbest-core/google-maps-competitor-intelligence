import asyncio
import logging
import random
import time
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from app.core.config import settings
from app.core.maps_urls import is_maps_url
from app.scraper.base import SourceAdapter
from app.scraper.google_maps import page_state
from app.scraper.google_maps.browser import BrowserManager
from app.scraper.google_maps.extractor import PostExtractor
from app.scraper.google_maps.identity import IdentityGenerator
from app.scraper.google_maps.locator import PostLocator
from app.scraper.google_maps.navigator import ProfileNavigator
from app.scraper.google_maps.normalizer import Normalizer
from app.scraper.schemas import (
    BLOCKING_REASONS,
    CollectionReason,
    ExtractionFailure,
    ScrapeResult,
)

logger = logging.getLogger(__name__)


def english_url(url: str) -> str:
    """Ask for English, because tabs and dates are recognised by their English text."""
    parts = urlsplit(url)
    if "google." not in (parts.hostname or ""):
        return url
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "hl"] + [("hl", "en")]
    return urlunsplit(parts._replace(query=urlencode(query, safe=":")))


class GoogleMapsAdapter(SourceAdapter):
    """Collects a business's public posts by opening its Google Maps page.

    There is no official API for another business's posts. This adapter identifies
    itself as an ordinary automated browser, spaces out its visits, and stops when
    Google objects. It never tries to get past a CAPTCHA or consent page.
    """

    def __init__(self, browser_manager: BrowserManager | None = None):
        self.browser_manager = browser_manager or BrowserManager()
        self._last_visit: Optional[float] = None

    async def scrape(self, target_identifier: str) -> ScrapeResult:
        if not is_maps_url(target_identifier):
            return self._failed(CollectionReason.INVALID_LINK)

        await self._wait_between_visits()
        page = None
        try:
            page = await self.browser_manager.new_page()
            return await self._collect(page, english_url(target_identifier))
        except (PlaywrightTimeoutError, asyncio.TimeoutError):
            return await self._explain_timeout(page)
        except PlaywrightError as exc:
            logger.warning("Browser error for %s: %s", target_identifier, exc)
            return self._failed(CollectionReason.NETWORK)
        except Exception as exc:
            logger.exception("Unexpected error while collecting %s", target_identifier)
            return ScrapeResult(
                status="ERROR",
                reason_code=CollectionReason.INTERNAL,
                error_message=f"Collection failed unexpectedly ({type(exc).__name__}).",
            )
        finally:
            self._last_visit = time.monotonic()
            await self.browser_manager.close_page(page)

    async def _wait_between_visits(self) -> None:
        if self._last_visit is None:
            return
        pause = random.uniform(settings.SCRAPER_DELAY_MIN, max(settings.SCRAPER_DELAY_MIN, settings.SCRAPER_DELAY_MAX))
        await asyncio.sleep(max(0.0, pause - (time.monotonic() - self._last_visit)))

    async def _collect(self, page, url: str) -> ScrapeResult:
        navigator = ProfileNavigator(page)
        http_status = await navigator.open(url)
        soup = await self._soup(page)

        reason = page_state.find_block(page.url, http_status, soup)
        limited = reason == CollectionReason.LIMITED_VIEW
        if reason and not limited:
            return self._failed(reason)
        name = page_state.place_name(soup)
        if not name:
            return self._failed(
                CollectionReason.NOT_A_PLACE
                if page_state.is_result_list(soup)
                else CollectionReason.LAYOUT_CHANGED
            )

        has_updates_view = False
        if limited:
            await navigator.look_for_latest_post()
        else:
            has_updates_view = await navigator.open_updates()
            if not has_updates_view:
                await navigator.scroll_for_inline_posts()
            if await navigator.post_count():
                await navigator.load_all_posts()
                await navigator.expand_long_posts()
        soup = await self._soup(page)

        # A block can appear after the first page, so look again before trusting absence.
        reason = page_state.find_block(page.url, None, soup)
        limited = limited or reason == CollectionReason.LIMITED_VIEW
        if reason and reason != CollectionReason.LIMITED_VIEW:
            return self._failed(reason, page_title=name)

        containers = PostLocator.locate(soup)[: settings.SCRAPER_MAX_POSTS]
        if not containers:
            if limited:
                # Neither "no posts" nor a failure: this page does not say either way.
                return ScrapeResult(
                    status="NOT_CHECKED",
                    reason_code=CollectionReason.LIMITED_VIEW,
                    error_message=page_state.MESSAGES[CollectionReason.LIMITED_VIEW],
                    page_title=name,
                )
            if has_updates_view and not page_state.says_no_updates(soup):
                return self._failed(CollectionReason.LAYOUT_CHANGED, page_title=name)
            return ScrapeResult(
                status="NO_DATA", reason_code=CollectionReason.NO_POSTS, page_title=name
            )

        result = self._read_posts(containers)
        result.page_title = name
        if limited and result.posts:
            result.reason_code = CollectionReason.LIMITED_VIEW
            result.error_message = "Google showed only the latest visible post."
        return result

    @staticmethod
    def _read_posts(containers) -> ScrapeResult:
        result = ScrapeResult()
        seen: set[str] = set()
        for index, container in enumerate(containers):
            try:
                post = Normalizer.normalize(PostExtractor.extract(container))
                if not post.text_content and not post.media_urls:
                    raise ValueError("The post has no readable text or image")
                post.fingerprint = IdentityGenerator.generate_fingerprint(post)
                if post.fingerprint not in seen:
                    seen.add(post.fingerprint)
                    result.posts.append(post)
            except Exception as exc:
                logger.warning("Could not read post %s: %s", index, exc)
                result.failures.append(
                    ExtractionFailure(reason=str(exc), raw_content_preview=str(container)[:200])
                )
        if not result.posts:
            result.status = "ERROR"
            result.reason_code = CollectionReason.LAYOUT_CHANGED
            result.error_message = page_state.MESSAGES[CollectionReason.LAYOUT_CHANGED]
        elif result.failures:
            result.reason_code = CollectionReason.PARTIAL
            total = len(result.posts) + len(result.failures)
            result.error_message = f"{len(result.failures)} of {total} posts could not be read."
        return result

    async def _explain_timeout(self, page) -> ScrapeResult:
        """A page that never settled may still show a consent or CAPTCHA screen."""
        reason = None
        if page is not None:
            try:
                soup = await asyncio.wait_for(self._soup(page), timeout=5)
                reason = page_state.find_block(page.url, None, soup)
            except Exception:
                logger.debug("Could not inspect the page after a timeout", exc_info=True)
        return self._failed(reason or CollectionReason.TIMEOUT)

    @staticmethod
    async def _soup(page) -> BeautifulSoup:
        return BeautifulSoup(await page.content(), "html.parser")

    @staticmethod
    def _failed(reason: CollectionReason, page_title: Optional[str] = None) -> ScrapeResult:
        return ScrapeResult(
            status="VERIFICATION_REQUIRED" if reason in BLOCKING_REASONS else "ERROR",
            reason_code=reason,
            error_message=page_state.MESSAGES[reason],
            page_title=page_title,
        )

    async def close(self):
        await self.browser_manager.stop()
