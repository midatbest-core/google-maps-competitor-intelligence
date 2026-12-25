import logging
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import text
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

from app.api.dependencies import (
    get_analytics_service,
    get_combined_intelligence_service,
    get_current_workspace,
    get_post_service,
    get_project_service,
    get_scrape_service,
)
from app.core.arq import get_redis_pool
from app.services.outbox_service import OutboxDispatcher
from app.core.database import get_db
from app.providers.ai.factory import get_ai_provider
from app.schemas.analytics import AnalyticsSummaryResponse, ChangesResponse
from app.schemas.analysis import IntelligenceReportResponse
from app.schemas.competitor import CompetitorCreate, CompetitorResponse
from app.schemas.post import ManualPostCreate, PostListResponse, PostResponse, SimilarPostsResponse
from app.schemas.review import ReviewIntelligenceResponse, ReviewListResponse
from app.schemas.project import (
    ProjectCreate,
    ProjectResponse,
    ProjectSummaryResponse,
    ProjectUpdate,
)
from app.schemas.scrape import ScrapeRunResponse
from app.services.analytics_service import AnalyticsService
from app.services.combined_intelligence_service import CombinedIntelligenceService
from app.services.post_service import PostService
from app.services.project_service import ProjectService
from app.services.review_service import ReviewService
from app.services.scrape_service import ScrapeService

health_router = APIRouter()
project_router = APIRouter(prefix="/projects", tags=["projects"])
scrape_router = APIRouter(prefix="/scrape-runs", tags=["scrapes"])

def get_review_service(
    db: Session = Depends(get_db),
    workspace=Depends(get_current_workspace),
):
    return ReviewService(db, get_ai_provider(), workspace=workspace)

@health_router.get("/health")
def health_check():
    return {"status": "ok"}

@health_router.get("/ready")
async def ready_check(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as e:
        raise HTTPException(status_code=503, detail="Database not ready")

    try:
        # Check redis
        pool = await get_redis_pool()
        await pool.ping()
        await pool.close()
    except Exception as e:
        raise HTTPException(status_code=503, detail="Redis not ready")

    return {"status": "ready"}

@health_router.get("/health/worker")
async def worker_check():
    """Whether the background worker showed a sign of life in the last 90 seconds."""
    from app.workers.main import WORKER_ALIVE_KEY
    try:
        pool = await get_redis_pool()
        try:
            alive = await pool.exists(WORKER_ALIVE_KEY)
        finally:
            await pool.close()
    except Exception:
        raise HTTPException(status_code=503, detail="Redis not ready")
    return {"worker": "running" if alive else "not running"}

@project_router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(project: ProjectCreate, service: ProjectService = Depends(get_project_service)):
    return service.create_project(project)

@project_router.get("", response_model=list[ProjectResponse])
def get_projects(skip: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500), service: ProjectService = Depends(get_project_service)):
    return service.get_projects(skip=skip, limit=limit)

@project_router.get("/{project_id}", response_model=ProjectResponse)
def get_project(project_id: str, service: ProjectService = Depends(get_project_service)):
    project = service.get_project(project_id)
    return project

@project_router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(project_id: str, project_in: ProjectUpdate, service: ProjectService = Depends(get_project_service)):
    return service.update_project(project_id, project_in)

@project_router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(project_id: str, service: ProjectService = Depends(get_project_service)):
    service.delete_project(project_id)

@project_router.get("/{project_id}/summary", response_model=ProjectSummaryResponse)
def get_project_summary(project_id: str, service: ProjectService = Depends(get_project_service)):
    return service.get_project_summary(project_id)

@project_router.post("/{project_id}/competitors", response_model=CompetitorResponse, status_code=status.HTTP_201_CREATED)
def add_competitor(project_id: str, competitor: CompetitorCreate, service: ProjectService = Depends(get_project_service)):
    return service.add_competitor(project_id, competitor)

@project_router.get("/{project_id}/competitors", response_model=list[CompetitorResponse])
def get_competitors(project_id: str, service: ProjectService = Depends(get_project_service)):
    return service.get_competitors(project_id)

@project_router.delete("/{project_id}/competitors/{competitor_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_competitor(project_id: str, competitor_id: str, service: ProjectService = Depends(get_project_service)):
    service.remove_competitor(project_id, competitor_id)

async def _dispatch_run(service: ScrapeService, run) -> None:
    """Hand a saved run to the worker, or record plainly that this was impossible."""
    try:
        pool = await get_redis_pool()
        try:
            dispatched = 0
            if hasattr(service, "db") and hasattr(service.db, "scalars"):
                dispatched = await OutboxDispatcher(pool=pool).dispatch_pending(service.db, limit=10)
            if dispatched == 0:
                await pool.enqueue_job("scrape_job", run.id, _job_id=f"scrape_{run.id}")
        finally:
            await pool.close()
    except Exception as e:
        logger.error(f"Failed to enqueue scrape_job for run {run.id} to Redis ARQ: {e}")
        await run_in_threadpool(service.mark_dispatch_failed, run, str(e))
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Background scraping queue service is unavailable. Please try again later."
        )

# Starting and resuming wait for row locks. That must happen in a thread: waiting on the event
# loop stops the request that holds the lock from finishing, and the whole API freezes.
@project_router.post("/{project_id}/scrape", response_model=ScrapeRunResponse, status_code=status.HTTP_202_ACCEPTED)
async def start_scrape(project_id: str, service: ScrapeService = Depends(get_scrape_service)):
    run = await run_in_threadpool(service.create_scrape_run, project_id)
    await _dispatch_run(service, run)
    return run

@project_router.get("/{project_id}/scrape-runs", response_model=list[ScrapeRunResponse])
def get_project_scrape_runs(project_id: str, service: ScrapeService = Depends(get_scrape_service)):
    return service.get_runs_for_project(project_id)

@project_router.delete("/{project_id}/scrape-runs/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project_scrape_run(project_id: str, run_id: str, service: ScrapeService = Depends(get_scrape_service)):
    service.delete_run(project_id, run_id)


@project_router.get("/{project_id}/review-intelligence", response_model=Optional[ReviewIntelligenceResponse])
def get_review_intelligence(project_id: str, service: ReviewService = Depends(get_review_service)):
    intel = service.get_review_intelligence(project_id)
    return intel

@project_router.post("/{project_id}/review-intelligence", response_model=ReviewIntelligenceResponse)
async def generate_review_intelligence(project_id: str, service: ReviewService = Depends(get_review_service)):
    return await service.analyze_project_reviews(project_id)

@project_router.get("/{project_id}/reviews", response_model=ReviewListResponse)
def get_project_reviews(
    project_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    competitor_id: Optional[str] = None,
    sentiment: Optional[str] = None,
    source: Optional[str] = None,
    service: ReviewService = Depends(get_review_service)
):
    return service.get_project_reviews(
        project_id=project_id,
        page=page,
        page_size=page_size,
        competitor_id=competitor_id,
        sentiment=sentiment,
        source=source
    )

@project_router.get("/{project_id}/intelligence", response_model=IntelligenceReportResponse)
def get_project_intelligence(
    project_id: str,
    service: CombinedIntelligenceService = Depends(get_combined_intelligence_service)
):
    report = service.get_latest_report(project_id)
    if not report:
        raise HTTPException(status_code=404, detail="No intelligence report generated yet")
    return report

@project_router.post("/{project_id}/intelligence/analyze", response_model=IntelligenceReportResponse)
async def generate_project_intelligence(
    project_id: str,
    service: CombinedIntelligenceService = Depends(get_combined_intelligence_service)
):
    return await service.generate_report(project_id)

@project_router.get("/{project_id}/intelligence/history", response_model=list[IntelligenceReportResponse])
def get_project_intelligence_history(
    project_id: str,
    limit: int = Query(10, ge=1, le=50),
    service: CombinedIntelligenceService = Depends(get_combined_intelligence_service)
):
    return service.list_reports(project_id, limit=limit)

@project_router.get("/{project_id}/posts", response_model=PostListResponse)
def get_project_posts(
    project_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = None,
    competitor_id: Optional[str] = None,
    topic: Optional[str] = None,
    content_type: Optional[str] = None,
    date_from: Optional[datetime] = None,
    date_to: Optional[datetime] = None,
    has_analysis: Optional[bool] = None,
    service: PostService = Depends(get_post_service)
):
    return service.get_posts(
        project_id=project_id,
        page=page,
        page_size=page_size,
        search=search,
        competitor_id=competitor_id,
        topic=topic,
        content_type=content_type,
        date_from=date_from,
        date_to=date_to,
        has_analysis=has_analysis
    )

@project_router.post("/{project_id}/posts", response_model=PostResponse, status_code=status.HTTP_201_CREATED)
async def add_post(project_id: str, payload: ManualPostCreate, service: PostService = Depends(get_post_service)):
    post = await run_in_threadpool(service.add_post, project_id, payload)
    try:
        pool = await get_redis_pool()
        try:
            await pool.enqueue_job("intelligence_job", post["id"])
        finally:
            await pool.close()
    except Exception as e:
        # The post is saved. It shows as not analysed yet, with a button to try again.
        logger.error(f"Could not queue the analysis of post {post['id']}: {e}")
    return post

@project_router.delete("/{project_id}/posts/{post_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_post(project_id: str, post_id: str, service: PostService = Depends(get_post_service)):
    service.delete_post(project_id, post_id)

@project_router.get("/{project_id}/posts/{post_id}", response_model=PostResponse)
def get_project_post(project_id: str, post_id: str, service: PostService = Depends(get_post_service)):
    return service.get_post_detail(project_id, post_id)

@project_router.get("/{project_id}/posts/{post_id}/similar", response_model=SimilarPostsResponse)
def get_similar_posts(project_id: str, post_id: str, service: PostService = Depends(get_post_service)):
    return service.get_similar_posts(project_id, post_id)

@project_router.get("/{project_id}/analytics/changes", response_model=ChangesResponse)
def get_analytics_changes(
    project_id: str,
    days: int = Query(30, ge=7, le=365, description="Compares this many days with the same time before"),
    service: AnalyticsService = Depends(get_analytics_service)
):
    return service.get_changes(project_id, days)

@project_router.get("/{project_id}/analytics/summary", response_model=AnalyticsSummaryResponse)
def get_analytics_summary(
    project_id: str,
    days: Optional[int] = Query(None, ge=7, le=730, description="Only posts published in this many days"),
    service: AnalyticsService = Depends(get_analytics_service)
):
    return service.get_summary(project_id, days)

@scrape_router.get("/{run_id}", response_model=ScrapeRunResponse)
def get_scrape_run(run_id: str, service: ScrapeService = Depends(get_scrape_service)):
    run = service.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Scrape run not found")
    return run

@scrape_router.post("/{run_id}/resume", response_model=ScrapeRunResponse)
async def resume_scrape_run(run_id: str, service: ScrapeService = Depends(get_scrape_service)):
    run = await run_in_threadpool(service.resume_run, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Scrape run not found")
    await _dispatch_run(service, run)
    return run

@scrape_router.post("/{run_id}/cancel", response_model=ScrapeRunResponse)
def cancel_scrape_run(run_id: str, service: ScrapeService = Depends(get_scrape_service)):
    return service.cancel_run(run_id)
