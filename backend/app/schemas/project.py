from datetime import datetime
from pydantic import BaseModel, ConfigDict, StringConstraints
from typing import Annotated, Optional

ProjectName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]

class ProjectBase(BaseModel):
    name: str
    description: Optional[str] = None
    own_business_id: Optional[str] = None

class ProjectCreate(ProjectBase):
    name: ProjectName

class ProjectUpdate(BaseModel):
    name: ProjectName = ""  # Leaving it out keeps the name; null is refused
    description: Optional[str] = None
    own_business_id: Optional[str] = None

class ProjectResponse(ProjectBase):
    id: str

    model_config = ConfigDict(from_attributes=True)

class ProjectSummaryResponse(BaseModel):
    project: ProjectResponse
    competitor_count: int
    post_count: int
    review_count: int = 0
    generated_content_count: int
    intelligence_count: int = 0
    latest_scrape: Optional[str] = None
    latest_scrape_status: Optional[str] = None
    latest_scrape_at: Optional[datetime] = None
    discovery_count: int
