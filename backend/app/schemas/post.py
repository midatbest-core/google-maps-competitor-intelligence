from pydantic import BaseModel, ConfigDict, field_validator
from typing import List, Optional
from datetime import datetime
from app.schemas.categories import as_read

class PostAnalysis(BaseModel):
    """A stored analysis. Older ones may hold labels that are no longer on the list."""
    topic: Optional[str] = None
    subtopic: Optional[str] = None
    keywords: Optional[List[str]] = None
    content_type: Optional[str] = None
    cta_type: Optional[str] = None
    offer_or_promotion: Optional[str] = None
    sentiment: Optional[str] = None
    summary: Optional[str] = None
    confidence: Optional[float] = None

    model_config = ConfigDict(from_attributes=True)

    @field_validator("content_type", "cta_type", "offer_or_promotion")
    @classmethod
    def join_spellings(cls, value, info):
        return as_read(info.field_name, value)

class PostMediaResponse(BaseModel):
    id: str
    media_url: Optional[str]
    media_type: Optional[str]
    mime_type: Optional[str]
    width: Optional[int]
    height: Optional[int]
    file_size: Optional[int]

    model_config = ConfigDict(from_attributes=True)

class BusinessInfoResponse(BaseModel):
    id: str
    business_name: str

    model_config = ConfigDict(from_attributes=True)

class PostResponse(BaseModel):
    id: str
    business_id: str
    business: BusinessInfoResponse
    source_url: Optional[str]
    text_content: Optional[str]
    published_date: Optional[datetime]
    published_precision: Optional[str] = None
    scraped_date: datetime
    
    # We will embed one analysis if available
    analysis: Optional[PostAnalysis] = None
    media: List[PostMediaResponse] = []

    model_config = ConfigDict(from_attributes=True)

class PostListResponse(BaseModel):
    items: List[PostResponse]
    total: int
    page: int
    page_size: int
    pages: int

class SimilarPost(BaseModel):
    id: str
    business_name: str
    text_content: Optional[str] = None
    published_date: Optional[datetime] = None
    source_url: Optional[str] = None
    similarity: float

class SimilarPostsResponse(BaseModel):
    available: bool  # False when this post has no embedding
    items: List[SimilarPost]
