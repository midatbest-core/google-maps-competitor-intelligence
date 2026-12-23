from datetime import datetime
from typing import Any, Optional

from app.core.config import settings
from app.models.profile import BusinessProfile
from app.providers.places.google import (
    GooglePlacesAPIError,
    GooglePlacesClient,
    GooglePlacesConfigurationError,
    GooglePlacesResolutionError,
    PlacesReviewResult,
)
from app.providers.reviews.base import ReviewSource
from app.scraper.schemas import ExtractedReview, ReviewScrapeResult


def _parse_time(value: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def to_reviews(result: PlacesReviewResult) -> list[ExtractedReview]:
    return [
        ExtractedReview(
            source_id=review.get("source_id"),
            author_name=review.get("author_name"),
            author_photo_url=review.get("author_photo_url"),
            rating=review.get("rating"),
            text=review.get("text"),
            language=review.get("language"),
            published_at=_parse_time(review.get("publish_time")),
            relative_time_description=review.get("relative_publish_time"),
            source="google_places_api",
        )
        for review in result.reviews
    ]


class GooglePlacesReviewSource(ReviewSource):
    """Official Places API. Google returns at most five reviews for a business."""

    def __init__(self, client: Optional[GooglePlacesClient] = None):
        self.client = client or GooglePlacesClient(
            settings.GOOGLE_PLACES_API_KEY,
            timeout_seconds=settings.GOOGLE_PLACES_TIMEOUT_SECONDS,
        )

    @property
    def source_name(self) -> str:
        return "google_places_api"

    async def collect(self, business: BusinessProfile) -> ReviewScrapeResult:
        try:
            result = await self.client.fetch_reviews(
                business_name=business.business_name,
                address=business.address,
                canonical_source_id=business.canonical_source_id,
                google_maps_url=business.google_maps_url,
            )
        except (GooglePlacesAPIError, GooglePlacesConfigurationError, GooglePlacesResolutionError) as exc:
            return ReviewScrapeResult(status="ERROR", error_message=str(exc))
        reviews = to_reviews(result)
        return ReviewScrapeResult(
            status="SUCCESS" if reviews else "NO_DATA",
            reviews=reviews,
            place_id=result.place_id,
            average_rating=result.average_rating,
            total_review_count=result.user_rating_count,
        )
