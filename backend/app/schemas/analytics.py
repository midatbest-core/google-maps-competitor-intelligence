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
    own_posts: int
    own_posts_analyzed: int
    competitors: int
    competitors_with_posts: int
    last_collected_at: Optional[datetime]
    warnings: List[str]


class AnalyticsSummaryResponse(BaseModel):
    coverage: Coverage
    topics: List[TopicFrequency]
    competitor_coverage: List[CompetitorTopicCoverage]
    keywords: List[KeywordFrequency]
    publishing_patterns: PublishingPatterns
    timeline: Timeline
    content_gaps: ContentGaps
    detailed_topic_gaps: List[DetailedTopicGap]
    detailed_keyword_gaps: List[DetailedKeywordGap]
    detailed_content_type_gaps: List[DetailedContentTypeGap]
    calls_to_action: List[LabelledComparison]
    offers: List[LabelledComparison]
