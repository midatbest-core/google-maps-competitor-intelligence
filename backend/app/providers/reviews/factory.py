from typing import Optional

from app.core.config import settings
from app.providers.reviews.base import ReviewSource


def get_review_source() -> Optional[ReviewSource]:
    """The configured review source, or None when review collection is off.

    Reviews are only taken from the official API. Reading them from Google Maps
    pages is not offered here, because Google's terms do not allow it.
    """
    name = settings.REVIEW_SOURCE.lower()
    if name == "none":
        return None
    if name == "google_places":
        from app.providers.reviews.google_places import GooglePlacesReviewSource

        return GooglePlacesReviewSource()
    raise ValueError(f"Unknown REVIEW_SOURCE '{name}'")
