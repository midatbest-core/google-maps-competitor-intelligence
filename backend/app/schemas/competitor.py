from pydantic import BaseModel, ConfigDict, StringConstraints
from datetime import datetime
from typing import Annotated, Optional

class BusinessProfileBase(BaseModel):
    business_name: str
    google_maps_url: Optional[str] = None

class CompetitorCreate(BusinessProfileBase):
    business_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]

class BusinessProfileResponse(BaseModel):
    id: str
    business_name: str
    google_maps_url: Optional[str] = None
    canonical_source_id: Optional[str] = None
    address: Optional[str] = None
    category: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    rating: Optional[float] = None
    review_count: Optional[int] = None
    phone: Optional[str] = None
    website: Optional[str] = None
    details_fetched_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)

class CompetitorResponse(BaseModel):
    id: str
    project_id: str
    business_id: str
    is_active: bool
    business: Optional[BusinessProfileResponse] = None

    model_config = ConfigDict(from_attributes=True)
