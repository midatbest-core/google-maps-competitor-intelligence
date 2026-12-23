from pydantic import BaseModel, Field, ConfigDict, field_validator, model_validator
from typing import Optional, List
from datetime import datetime

class DiscoveryCandidateSchema(BaseModel):
    source_identifier: Optional[str] = None
    source_url: Optional[str] = None
    business_name: str
    category: Optional[str] = None
    address: Optional[str] = None
    locality: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    rating: Optional[float] = None
    review_count: Optional[int] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    temporarily_closed: bool = False

class DiscoveryRunCreate(BaseModel):
    query: Optional[str] = Field(default=None, max_length=500)
    location: Optional[str] = Field(default=None, max_length=500)
    latitude: Optional[float] = Field(default=None, ge=-90, le=90)
    longitude: Optional[float] = Field(default=None, ge=-180, le=180)
    radius: int = Field(default=10, ge=1, le=50, description="Kilometres")
    category: Optional[str] = Field(default=None, max_length=255)
    # Each 20 results is one more billed Places request.
    max_results: int = Field(default=20, ge=1, le=60)

    @field_validator("query", "location", "category")
    @classmethod
    def blank_is_missing(cls, value: Optional[str]) -> Optional[str]:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def check_search(self):
        if not self.query and not self.category:
            raise ValueError("Enter a business type or name to search for")
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Give both latitude and longitude, or neither")
        return self

class DiscoveryRunResponse(BaseModel):
    id: str
    project_id: str
    query: Optional[str] = None
    location: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    radius: Optional[int] = None
    category: Optional[str] = None
    status: str
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    total_candidates: int
    duplicates_skipped: int
    outside_radius: int = 0
    closed_skipped: int = 0
    max_results: Optional[int] = None
    more_available: bool = False
    provider: Optional[str] = None
    error_message: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

class DiscoveryCandidateResponse(BaseModel):
    id: str
    discovery_run_id: str
    source_identifier: Optional[str] = None
    source_url: Optional[str] = None
    business_name: str
    category: Optional[str] = None
    address: Optional[str] = None
    locality: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    rating: Optional[float] = None
    review_count: Optional[int] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    status: str
    relevance_score: Optional[float] = None
    distance_km: Optional[float] = None

    model_config = ConfigDict(from_attributes=True)

class DirectCompetitorCreate(BaseModel):
    source_identifier: Optional[str] = Field(default=None, max_length=255)
    source_url: Optional[str] = Field(default=None, max_length=1024)
    business_name: str = Field(min_length=1, max_length=255)
    category: Optional[str] = None
    address: Optional[str] = None
    locality: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    rating: Optional[float] = None
    review_count: Optional[int] = None
    phone: Optional[str] = None
    website: Optional[str] = None
