import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.concurrency import run_in_threadpool
from app.core.arq import get_redis_pool
from app.api.dependencies import get_analytics_service, get_analysis_service
from app.services.analytics_service import AnalyticsService
from app.services.analysis_service import AnalysisService

logger = logging.getLogger(__name__)

analytics_router = APIRouter(prefix="/projects", tags=["analytics"])

@analytics_router.get("/{project_id}/analytics/topics")
def get_topics(project_id: str, service: AnalyticsService = Depends(get_analytics_service)):
    return service.get_topic_frequency(project_id)

@analytics_router.get("/{project_id}/analytics/competitors")
def get_competitor_coverage(project_id: str, service: AnalyticsService = Depends(get_analytics_service)):
    return service.get_competitor_coverage(project_id)

@analytics_router.get("/{project_id}/analytics/keywords")
def get_keywords(project_id: str, service: AnalyticsService = Depends(get_analytics_service)):
    return service.get_keyword_frequency(project_id)

@analytics_router.get("/{project_id}/analytics/publishing")
def get_publishing(project_id: str, service: AnalyticsService = Depends(get_analytics_service)):
    return service.get_publishing_patterns(project_id)

@analytics_router.get("/{project_id}/analytics/gaps")
def get_gaps(project_id: str, service: AnalyticsService = Depends(get_analytics_service)):
    return service.get_content_gaps(project_id)

@analytics_router.post("/{project_id}/analysis", status_code=202)
async def analyze_remaining_posts(project_id: str, service: AnalyticsService = Depends(get_analytics_service)):
    """Queue every collected post that has no analysis yet, for example after an AI outage."""
    post_ids = await run_in_threadpool(service.unanalyzed_post_ids, project_id)
    if post_ids:
        try:
            pool = await get_redis_pool()
            try:
                for post_id in post_ids:
                    await pool.enqueue_job("intelligence_job", post_id)
            finally:
                await pool.close()
        except Exception as exc:
            logger.error(f"Could not queue post analysis for project {project_id}: {exc}")
            raise HTTPException(status_code=503, detail="The job queue is unavailable. Please try again later.")
    return {"queued": len(post_ids)}

intelligence_router = APIRouter(prefix="/posts", tags=["intelligence"])

@intelligence_router.post("/{post_id}/analyze")
async def trigger_analysis(post_id: str, service: AnalysisService = Depends(get_analysis_service)):
    analysis = await service.analyze_post(post_id, raise_errors=True)
    if not analysis:
        raise HTTPException(status_code=404, detail="Post not found, or it has no text")
    return {"status": "success", "analysis_id": analysis.id}

@intelligence_router.post("/{post_id}/embed")
async def trigger_embed(post_id: str, service: AnalysisService = Depends(get_analysis_service)):
    if service.embedding is None:
        raise HTTPException(status_code=503, detail="No embedding provider is configured")
    embed = await service.embed_post(post_id, raise_errors=True)
    if not embed:
        raise HTTPException(status_code=404, detail="Post not found, or it has no text")
    return {"status": "success", "embed_id": embed.id}
