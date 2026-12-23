"""Validation and canonicalisation of Google Maps place links.

Links arrive from users and are later opened by a browser running inside our
network, so anything that is not a Google Maps link must be refused before it is
stored and again before it is opened.
"""
import re
from urllib.parse import parse_qs, urlsplit

from app.core.errors import InvalidInputError

_GOOGLE_HOST = re.compile(r"^(?:[a-z0-9-]+\.)?google\.(?:com|[a-z]{2}|com?\.[a-z]{2})$")
_SHORT_HOSTS = {"goo.gl", "maps.app.goo.gl", "g.page", "g.co", "share.google"}
_MAPS_SUBDOMAIN = re.compile(r"^maps\.google\.")
_PLACE_ID = re.compile(r"^[A-Za-z0-9_-]{10,255}$")
_FEATURE_ID = re.compile(r"!1s(0x[0-9a-f]+:0x[0-9a-f]+)", re.I)
_PLACE_ID_IN_PATH = re.compile(r"!19s(ChIJ[A-Za-z0-9_-]+)")


class InvalidMapsUrlError(InvalidInputError):
    """The supplied link is not a Google Maps link."""


def is_maps_url(url: str | None) -> bool:
    if not url:
        return False
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme not in {"http", "https"} or port not in (None, 80, 443):
        return False
    if parts.username or parts.password:
        return False
    if host in _SHORT_HOSTS:
        return True
    if not _GOOGLE_HOST.match(host):
        return False
    return bool(_MAPS_SUBDOMAIN.match(host)) or parts.path.startswith("/maps")


def normalize_maps_url(url: str) -> str:
    """Return a canonical https link, or raise InvalidMapsUrlError.

    Two links to the same place should normalise to the same string wherever the
    link carries an identifier (CID or Place ID).
    """
    url = (url or "").strip()
    if url and "://" not in url:
        url = f"https://{url}"
    if not is_maps_url(url):
        raise InvalidMapsUrlError("Enter a Google Maps link, such as https://maps.google.com/?cid=123")

    parts = urlsplit(url)
    host = parts.hostname.lower()
    query = parse_qs(parts.query)

    if host not in _SHORT_HOSTS:
        if query.get("cid"):
            return f"https://maps.google.com/?cid={query['cid'][0]}"
        place_id = place_id_from_url(url)
        if place_id:
            return f"https://www.google.com/maps/place/?q=place_id:{place_id}"
        if query.get("q") or query.get("query"):
            # A search link has no identity beyond its query, so the query must be kept.
            return f"https://{host}{parts.path}?{parts.query}"
    return f"https://{host}{parts.path.rstrip('/')}" + (f"?{parts.query}" if host in _SHORT_HOSTS and parts.query else "")


def place_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parts = urlsplit(url)
        query = parse_qs(parts.query)
    except ValueError:
        return None
    for key in ("query_place_id", "place_id"):
        value = query.get(key, [None])[0]
        if value and _PLACE_ID.match(value):
            return value
    for value in query.get("q", []):
        if value.startswith("place_id:") and _PLACE_ID.match(value[9:]):
            return value[9:]
    match = _PLACE_ID_IN_PATH.search(parts.path)
    return match.group(1) if match else None


def cid_from_url(url: str | None) -> str | None:
    """The numeric customer ID, taken from ?cid= or from the hex feature ID in a long link."""
    if not url:
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    cid = parse_qs(parts.query).get("cid", [None])[0]
    if cid:
        return cid
    match = _FEATURE_ID.search(parts.path)
    return str(int(match.group(1).split(":")[1], 16)) if match else None
