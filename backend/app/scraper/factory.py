from typing import Optional

from app.core.config import settings
from app.scraper.base import SourceAdapter


def get_post_source() -> Optional[SourceAdapter]:
    """The configured source of competitor posts, or None when collection is off.

    To replace the source, implement SourceAdapter and add it here.
    """
    name = settings.POST_SOURCE.lower()
    if name == "none":
        return None
    if name == "google_maps_browser":
        from app.scraper.google_maps.adapter import GoogleMapsAdapter

        return GoogleMapsAdapter()
    raise ValueError(f"Unknown POST_SOURCE '{name}'")
