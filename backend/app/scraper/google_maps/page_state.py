"""Recognising what Google actually returned.

"This business has no posts" is only true when the business page itself loaded.
Every other page (consent, CAPTCHA, limited view, search results) must be
reported as what it is.
"""
import re
from typing import Optional
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from app.scraper.google_maps.captcha import CaptchaDetector
from app.scraper.schemas import CollectionReason

MESSAGES = {
    CollectionReason.CAPTCHA: "Google asked for a CAPTCHA, so collection stopped. Wait before trying again.",
    CollectionReason.CONSENT_REQUIRED: "Google showed its cookie consent page instead of the business page.",
    CollectionReason.LIMITED_VIEW: "Google showed its limited view without any post, so posts could not be checked.",
    CollectionReason.RATE_LIMITED: "Google is limiting requests from this server. Wait before trying again.",
    CollectionReason.PAGE_UNAVAILABLE: "Google Maps did not return the business page.",
    CollectionReason.NOT_A_PLACE: "The saved link opens a list of results, not one business. Update the link.",
    CollectionReason.LAYOUT_CHANGED: "The page loaded, but its posts could not be read. Google may have changed the page.",
    CollectionReason.TIMEOUT: "Google Maps took too long to respond.",
    CollectionReason.NETWORK: "Google Maps could not be reached.",
    CollectionReason.INVALID_LINK: "The saved link is not a Google Maps link.",
}


def _visible_text(soup: BeautifulSoup) -> str:
    skip = {"script", "style", "noscript", "template"}
    return " ".join(
        " ".join(s for s in soup.find_all(string=True) if s.parent.name not in skip).lower().split()
    )


def find_block(url: str, http_status: Optional[int], soup: BeautifulSoup) -> Optional[CollectionReason]:
    """Return what is in the way on this page, or None when nothing is.

    LIMITED_VIEW is the only answer that still leaves something to read.
    """
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()

    if http_status == 429:
        return CollectionReason.RATE_LIMITED
    if (host.endswith("google.com") and parts.path.startswith("/sorry")) or CaptchaDetector.detect(soup):
        return CollectionReason.CAPTCHA
    if host.startswith("consent.") or soup.find(
        "form", action=re.compile(r"^https://consent\.(google|youtube)\.", re.I)
    ):
        return CollectionReason.CONSENT_REQUIRED

    text = _visible_text(soup)
    if "before you continue to google" in text:
        return CollectionReason.CONSENT_REQUIRED
    if http_status is not None and http_status >= 400:
        return CollectionReason.PAGE_UNAVAILABLE
    # Last, because it does not stop a collection: the page still shows the latest post.
    if "limited view of google maps" in text:
        return CollectionReason.LIMITED_VIEW
    return None


def place_name(soup: BeautifulSoup) -> Optional[str]:
    """The business name in the place panel, or None when no single place is open."""
    for main in soup.find_all(attrs={"role": "main"}):
        heading = main.find("h1")
        name = heading.get_text(" ", strip=True) if heading else ""
        if name and name.lower() != "results":
            return name
    return None


def is_result_list(soup: BeautifulSoup) -> bool:
    feed = soup.find(attrs={"role": "feed"})
    return bool(feed and feed.find("a", href=re.compile(r"/maps/place/")))


def says_no_updates(soup: BeautifulSoup) -> bool:
    return any(
        re.search(r"\b(no (recent )?(updates|posts)|hasn.t (posted|shared) any)\b", _visible_text(main))
        for main in soup.find_all(attrs={"role": "main"})
    )
