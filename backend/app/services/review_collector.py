import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from app.models.profile import BusinessProfile
from app.providers.reviews.base import ReviewSource
from app.scraper.schemas import ReviewScrapeResult
from app.services.review_ingestion_service import ReviewIngestionService

logger = logging.getLogger(__name__)


class ReviewCollectionSummary:
    def __init__(self):
        self.reviews_discovered = 0
        self.new_reviews = 0
        self.duplicates_skipped = 0
        self.failed = 0
        self.status = "SUCCESS"  # SUCCESS, NO_DATA, VERIFICATION_REQUIRED or ERROR
        self.error_message: Optional[str] = None


class ReviewCollectorService:
    """Fetches reviews from one source and stores them."""

    def __init__(
        self,
        db: Session,
        source: Optional[ReviewSource] = None,
        review_scraper=None,
        ingestion_service: Optional[ReviewIngestionService] = None,
    ):
        """review_scraper is any object with scrape_reviews(url, max_reviews=...)."""
        if source is None and review_scraper is None:
            raise ValueError("A review source is required")
        self.db = db
        self.source = source
        self.review_scraper = review_scraper
        self.ingestion_service = ingestion_service or ReviewIngestionService(db)

    async def _fetch(self, business: BusinessProfile, limit: int) -> ReviewScrapeResult:
        if self.source is not None:
            return await self.source.collect(business)
        if not business.google_maps_url:
            return ReviewScrapeResult(status="ERROR", error_message="The business has no Google Maps link")
        return await self.review_scraper.scrape_reviews(business.google_maps_url, max_reviews=limit)

    async def collect_reviews_for_business(
        self, business: BusinessProfile, max_browser_reviews: int = 50
    ) -> ReviewCollectionSummary:
        summary = ReviewCollectionSummary()
        try:
            result = await self._fetch(business, max_browser_reviews)
        except Exception as exc:
            logger.exception("Review collection failed for business %s", business.id)
            summary.status = "ERROR"
            summary.error_message = f"Reviews could not be collected ({type(exc).__name__})."
            return summary

        summary.status = result.status
        summary.error_message = result.error_message
        summary.reviews_discovered = len(result.reviews)
        if result.status not in ("SUCCESS", "NO_DATA"):
            return summary

        self._update_place(business, result)
        for review in result.reviews:
            outcome = self.ingestion_service.ingest_review(business.id, review).status
            if outcome == "NEW_REVIEW":
                summary.new_reviews += 1
            elif outcome == "FAILED":
                summary.failed += 1
            else:
                summary.duplicates_skipped += 1
        if summary.failed:
            summary.status = "ERROR"
            summary.error_message = f"{summary.failed} of {len(result.reviews)} reviews could not be saved."
        return summary

    def _update_place(self, business: BusinessProfile, result: ReviewScrapeResult) -> None:
        if result.average_rating is not None or result.total_review_count is not None:
            business.rating = result.average_rating
            business.review_count = result.total_review_count
            business.details_fetched_at = datetime.now(timezone.utc)
        if result.place_id and result.place_id != business.canonical_source_id:
            taken = (
                self.db.query(BusinessProfile.id)
                .filter(
                    BusinessProfile.canonical_source_id == result.place_id,
                    BusinessProfile.id != business.id,
                )
                .first()
            )
            if taken:
                logger.warning("Place %s already belongs to business %s", result.place_id, taken.id)
            else:
                business.canonical_source_id = result.place_id
        self.db.commit()

    # Alias for compatibility with worker callers
    collect_for_business = collect_reviews_for_business
