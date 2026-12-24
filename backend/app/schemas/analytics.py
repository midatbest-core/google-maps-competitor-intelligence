from datetime import datetime
from typing import Dict, List, Optional

from pydantic import BaseModel


class Comparison(BaseModel):
    """One subject compared between the competitors and the own business."""
    competitor_frequency: int  # posts
    project_frequency: int  # posts
    competitor_count: int  # competitors that use it
    competitors_compared: int  # competitors with analysed posts
    competitor_names: List[str]
    competitor_share: float  # average percentage of a competitor's posts
    own_share: Optional[float]  # None when none of the own posts were analysed
    gap_score: float  # competitor_share minus own_share, in percentage points
    share_reliable: bool = True  # False when a compared business has too few posts for percentages
    confidence: str  # strong, moderate or weak
    evidence_post_ids: List[str]


class LabelledComparison(Comparison):
    label: str


class DetailedTopicGap(Comparison):
    topic: str


class DetailedKeywordGap(Comparison):
    keyword: str


class DetailedContentTypeGap(Comparison):
    content_type: str


class TopicFrequency(BaseModel):
    topic: str
    count: int
    percentage: Optional[float] = None


class CompetitorTopicCoverage(BaseModel):
    topic: str
    competitor_count: int
    competitor_names: List[str] = []


class KeywordFrequency(BaseModel):
    keyword: str
    count: int


class BusinessActivity(BaseModel):
    business_id: str
    business_name: str
    is_own: bool
    partial: bool = False  # only some of its posts could be seen
    count: int
    analyzed: int
    undated: int
    first_post_at: Optional[datetime]
    last_post_at: Optional[datetime]
    days_since_last_post: Optional[int]
    posts_per_week: Optional[float]
    weekdays: Dict[str, int]


class PublishingPatterns(BaseModel):
    posts_per_competitor: List[BusinessActivity]


class TimelinePeriod(BaseModel):
    start: str
    counts: Dict[str, int]


class Timeline(BaseModel):
    unit: str
    periods: List[TimelinePeriod]
    too_vague: int  # posts whose date is not exact enough to be placed


class ContentGaps(BaseModel):
    topic_gaps: List[str]
    keyword_gaps: List[str]


class Coverage(BaseModel):
    days: Optional[int]
    posts: int
    posts_analyzed: int
    posts_image_only: int = 0
    own_posts: int
    own_posts_analyzed: int
    competitors: int
    competitors_with_posts: int
    competitors_limited: int = 0  # Google showed only their latest post
    competitors_not_checked: int = 0
    last_collected_at: Optional[datetime]
    warnings: List[str]


class MatrixRow(BaseModel):
    business_id: str
    business_name: str
    is_own: bool
    analyzed: int
    shares: List[Optional[float]]
    counts: List[int]


class TopicMatrix(BaseModel):
    topics: List[str]
    rows: List[MatrixRow]
    share_reliable: bool = True


class BusinessChange(BaseModel):
    business_id: str
    business_name: str
    is_own: bool
    comparable: bool  # False when the earlier period was not fully collected
    before: Optional[int]
    after: int


class TopicChange(BaseModel):
    topic: str
    before: int
    after: int
    before_share: float
    after_share: float
    change: float
    evidence_post_ids: List[str]


class ChangesResponse(BaseModel):
    days: int
    businesses: List[BusinessChange]
    topics: List[TopicChange]
    posts_before: int
    posts_after: int
    enough_data: bool


class AnalyticsSummaryResponse(BaseModel):
    coverage: Coverage
    topics: List[TopicFrequency]
    competitor_coverage: List[CompetitorTopicCoverage]
    keywords: List[KeywordFrequency]
    publishing_patterns: PublishingPatterns
    timeline: Timeline
    matrix: TopicMatrix
    content_gaps: ContentGaps
    detailed_topic_gaps: List[DetailedTopicGap]
    detailed_keyword_gaps: List[DetailedKeywordGap]
    detailed_content_type_gaps: List[DetailedContentTypeGap]
    calls_to_action: List[LabelledComparison]
    offers: List[LabelledComparison]
