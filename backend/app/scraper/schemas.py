from pydantic import BaseModel
from typing import Optional, List
from datetime import datetime
from enum import StrEnum

class CollectionReason(StrEnum):
    """Why a collection ended the way it did. Stored in reason_code."""

    NO_POSTS = "NO_POSTS"  # the business page loaded and shows no posts
    PARTIAL = "PARTIAL"
    CAPTCHA = "CAPTCHA"
    CONSENT_REQUIRED = "CONSENT_REQUIRED"
    LIMITED_VIEW = "LIMITED_VIEW"  # the signed-out page, which shows the latest post at most
    RATE_LIMITED = "RATE_LIMITED"
    PAGE_UNAVAILABLE = "PAGE_UNAVAILABLE"
    NOT_A_PLACE = "NOT_A_PLACE"
    LAYOUT_CHANGED = "LAYOUT_CHANGED"
    TIMEOUT = "TIMEOUT"
    NETWORK = "NETWORK"
    INVALID_LINK = "INVALID_LINK"
    INTERNAL = "INTERNAL"

# These affect every business, so a run stops instead of repeating the request.
BLOCKING_REASONS = frozenset({
    CollectionReason.CAPTCHA,
    CollectionReason.CONSENT_REQUIRED,
    CollectionReason.RATE_LIMITED,
})
# These often succeed on a second try.
TRANSIENT_REASONS = frozenset({CollectionReason.TIMEOUT, CollectionReason.NETWORK})

class NormalizedPost(BaseModel):
    source_id: Optional[str] = None
    source_url: Optional[str] = None
    text_content: Optional[str] = None
    text_truncated: bool = False
    published_date: Optional[datetime] = None
    published_precision: Optional[str] = None
    cta_text: Optional[str] = None
    cta_url: Optional[str] = None
    media_urls: List[str] = []
    
    # Generated fingerprint after normalization
    fingerprint: Optional[str] = None

class ExtractionFailure(BaseModel):
    reason: str
    raw_content_preview: Optional[str] = None

class ScrapeResult(BaseModel):
    posts: List[NormalizedPost] = []
    failures: List[ExtractionFailure] = []
    # NO_DATA is a claim that the business has no posts. NOT_CHECKED means the page opened but
    # does not tell. Anything else uncertain is ERROR.
    status: str = "SUCCESS" # SUCCESS, VERIFICATION_REQUIRED, NO_DATA, NOT_CHECKED, ERROR
    reason_code: Optional[CollectionReason] = None
    error_message: Optional[str] = None
    page_title: Optional[str] = None

class ExtractedReview(BaseModel):
    source_id: Optional[str] = None
    author_name: Optional[str] = None
    author_photo_url: Optional[str] = None
    rating: Optional[float] = None
    text: Optional[str] = None
    language: Optional[str] = None
    published_at: Optional[datetime] = None
    relative_time_description: Optional[str] = None
    response_text: Optional[str] = None
    response_date: Optional[datetime] = None
    sentiment: Optional[str] = None
    aspects: List[str] = []
    source: str = "browser_scraper"
    fingerprint: Optional[str] = None

class ReviewScrapeResult(BaseModel):
    place_id: Optional[str] = None
    average_rating: Optional[float] = None
    total_review_count: Optional[int] = None
    reviews: List[ExtractedReview] = []
    failures: List[ExtractionFailure] = []
    status: str = "SUCCESS" # SUCCESS, VERIFICATION_REQUIRED, NO_DATA, ERROR
    error_message: Optional[str] = None
