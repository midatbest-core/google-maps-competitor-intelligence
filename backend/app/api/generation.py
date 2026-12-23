from fastapi import APIRouter, Depends, HTTPException, Query, status, BackgroundTasks
from fastapi.concurrency import run_in_threadpool
from typing import List
from datetime import datetime, timezone
import logging
from uuid import uuid4

from app.schemas.generation import GenerationRequest, RegenerateRequest, GeneratedContentResponse
from app.services.generation_service import GenerationService
from app.core.arq import get_redis_pool
from app.api.dependencies import get_generation_service
from app.workers.main import generate_content_job

generation_router = APIRouter(tags=["generation"])
logger = logging.getLogger(__name__)


async def _enqueue_generation_jobs(contents, service: GenerationService, background_tasks: BackgroundTasks = None) -> None:
    enqueued = False
    now = datetime.now(timezone.utc)
    try:
        pool = await get_redis_pool()
        # Recorded before queueing: a fast worker saves its result into the same field,
        # and writing to it afterwards would erase that.
        jobs = {}
        for gc in contents:
            jobs[gc.id] = f"gen_{gc.id}_{uuid4().hex[:8]}"
            gc.source_context = {
                **(gc.source_context or {}), "job_id": jobs[gc.id], "dispatched_at": now.isoformat()
            }
        service.db.commit()
        for content_id, job_id in jobs.items():
            await pool.enqueue_job("generate_content_job", content_id, _job_id=job_id)
        await pool.close()
        enqueued = True
    except Exception as exc:
        if background_tasks is None:
            for gc in contents:
                gc.status = "FAILED"
                gc.error_message = "Failed to enqueue generation job"
            service.db.commit()
            raise HTTPException(status_code=503, detail="Generation queue is unavailable")
        logger.debug(f"Redis unavailable, falling back to background tasks: {exc}")

    if not enqueued and background_tasks is not None:
        for content in contents:
            updated_context = dict(content.source_context or {})
            updated_context["dispatched_at"] = now.isoformat()
            updated_context["dispatch_mode"] = "background_task"
            content.source_context = updated_context
            background_tasks.add_task(generate_content_job, None, content.id)
        service.db.commit()

@generation_router.post("/projects/{project_id}/content/generate", response_model=List[GeneratedContentResponse], status_code=status.HTTP_201_CREATED)
async def start_generation(
    project_id: str,
    payload: GenerationRequest,
    background_tasks: BackgroundTasks = None,
    service: GenerationService = Depends(get_generation_service)
):
    if isinstance(background_tasks, GenerationService):
        service = background_tasks
        background_tasks = None

    contents = await run_in_threadpool(service.request_generation, project_id, payload)
    await _enqueue_generation_jobs(contents, service, background_tasks)
        
    return contents

@generation_router.post("/projects/{project_id}/content/{content_id}/regenerate", response_model=GeneratedContentResponse, status_code=status.HTTP_201_CREATED)
async def regenerate_content(
    project_id: str,
    content_id: str,
    payload: RegenerateRequest,
    background_tasks: BackgroundTasks = None,
    service: GenerationService = Depends(get_generation_service)
):
    if isinstance(background_tasks, GenerationService):
        service = background_tasks
        background_tasks = None

    gc = await run_in_threadpool(service.request_regeneration, project_id, content_id, payload)
    await _enqueue_generation_jobs([gc], service, background_tasks)
        
    return gc

@generation_router.post("/projects/{project_id}/content/{content_id}/retry", response_model=GeneratedContentResponse)
async def retry_content_generation(
    project_id: str,
    content_id: str,
    background_tasks: BackgroundTasks = None,
    service: GenerationService = Depends(get_generation_service)
):
    if isinstance(background_tasks, GenerationService):
        service = background_tasks
        background_tasks = None

    gc = await run_in_threadpool(service.retry_generation, project_id, content_id)

    await _enqueue_generation_jobs([gc], service, background_tasks)

    return gc

@generation_router.get("/projects/{project_id}/content", response_model=List[GeneratedContentResponse])
def list_content(project_id: str, skip: int = Query(0, ge=0), limit: int = Query(50, ge=1), service: GenerationService = Depends(get_generation_service)):
    if limit > 100:
        limit = 100
    return service.list_generated_content(project_id, skip=skip, limit=limit)

@generation_router.get("/projects/{project_id}/content/intelligence/posts")
def list_generation_post_sources(project_id: str, limit: int = Query(50, ge=1, le=100), service: GenerationService = Depends(get_generation_service)):
    return service.list_competitor_post_sources(project_id, limit=limit)

@generation_router.get("/projects/{project_id}/content/{content_id}", response_model=GeneratedContentResponse)
def get_content(project_id: str, content_id: str, service: GenerationService = Depends(get_generation_service)):
    return service.get_generated_content(project_id, content_id)
