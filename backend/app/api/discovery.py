import logging
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, Query, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.api.dependencies import get_discovery_service
from app.core.arq import get_redis_pool
from app.schemas.competitor import CompetitorResponse
from app.schemas.discovery import (
    DirectCompetitorCreate,
    DiscoveryCandidateResponse,
    DiscoveryRunCreate,
    DiscoveryRunResponse,
)
from app.services.discovery_service import DiscoveryService
from app.workers.main import discovery_job

logger = logging.getLogger(__name__)

# Services raise DomainError subclasses, which main.py turns into 404, 409 or 422.
discovery_router = APIRouter(prefix="/projects/{project_id}", tags=["discovery"])


class BulkCandidateAction(BaseModel):
    candidate_ids: List[str] = Field(min_length=1, max_length=500)


async def _start(run_id: str, background_tasks: BackgroundTasks) -> None:
    """Queue the search, or run it in this process when the queue is down.

    A search is one or two short API calls, so running it here is safe, and
    execute_discovery claims the run so it can never be searched twice.
    """
    try:
        pool = await get_redis_pool()
        try:
            await pool.enqueue_job("discovery_job", run_id)
        finally:
            await pool.close()
    except Exception as exc:
        logger.warning("Queue unavailable, running discovery %s in the API process: %s", run_id, exc)
        background_tasks.add_task(discovery_job, None, run_id)


@discovery_router.post("/discovery", response_model=DiscoveryRunResponse, status_code=status.HTTP_201_CREATED)
async def start_discovery(
    project_id: str,
    payload: DiscoveryRunCreate,
    background_tasks: BackgroundTasks,
    service: DiscoveryService = Depends(get_discovery_service),
):
    run = await run_in_threadpool(service.create_discovery_run, project_id, payload)
    await _start(run.id, background_tasks)
    return run


@discovery_router.get("/discovery-runs", response_model=List[DiscoveryRunResponse])
def list_discovery_runs(project_id: str, service: DiscoveryService = Depends(get_discovery_service)):
    return service.get_runs_for_project(project_id)


@discovery_router.get("/discovery-runs/{run_id}", response_model=DiscoveryRunResponse)
def get_discovery_run(project_id: str, run_id: str, service: DiscoveryService = Depends(get_discovery_service)):
    return service.get_run(project_id, run_id)


@discovery_router.post("/discovery-runs/{run_id}/resume", response_model=DiscoveryRunResponse)
async def resume_discovery(
    project_id: str,
    run_id: str,
    background_tasks: BackgroundTasks,
    service: DiscoveryService = Depends(get_discovery_service),
):
    run = await run_in_threadpool(service.resume_discovery, project_id, run_id)
    await _start(run.id, background_tasks)
    return run


@discovery_router.get("/discovery-candidates", response_model=List[DiscoveryCandidateResponse])
def list_candidates(
    project_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    run_id: Optional[str] = None,
    service: DiscoveryService = Depends(get_discovery_service),
):
    return service.get_candidates(project_id, skip=skip, limit=limit, run_id=run_id)


@discovery_router.post("/discovery-candidates/bulk-select", response_model=List[CompetitorResponse])
def bulk_select_candidates(
    project_id: str, payload: BulkCandidateAction, service: DiscoveryService = Depends(get_discovery_service)
):
    return service.bulk_select_candidates(project_id, payload.candidate_ids)


@discovery_router.post("/discovery-candidates/bulk-reject", response_model=List[DiscoveryCandidateResponse])
def bulk_reject_candidates(
    project_id: str, payload: BulkCandidateAction, service: DiscoveryService = Depends(get_discovery_service)
):
    return service.bulk_reject_candidates(project_id, payload.candidate_ids)


@discovery_router.post("/discovery-candidates/bulk-delete")
def bulk_delete_candidates(
    project_id: str, payload: BulkCandidateAction, service: DiscoveryService = Depends(get_discovery_service)
):
    return {"deleted": service.bulk_delete_candidates(project_id, payload.candidate_ids)}


@discovery_router.post("/discovery-candidates/{candidate_id}/select", response_model=CompetitorResponse)
def select_candidate(project_id: str, candidate_id: str, service: DiscoveryService = Depends(get_discovery_service)):
    return service.select_candidate(project_id, candidate_id)


@discovery_router.post("/discovery-candidates/{candidate_id}/reject", response_model=DiscoveryCandidateResponse)
def reject_candidate(project_id: str, candidate_id: str, service: DiscoveryService = Depends(get_discovery_service)):
    return service.reject_candidate(project_id, candidate_id)


@discovery_router.post("/discovery-candidates/{candidate_id}/unselect", response_model=DiscoveryCandidateResponse)
def unselect_candidate(project_id: str, candidate_id: str, service: DiscoveryService = Depends(get_discovery_service)):
    return service.unselect_candidate(project_id, candidate_id)


@discovery_router.delete("/discovery-candidates/{candidate_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_candidate(project_id: str, candidate_id: str, service: DiscoveryService = Depends(get_discovery_service)):
    service.delete_candidate(project_id, candidate_id)


@discovery_router.post("/competitors/direct", response_model=CompetitorResponse)
def add_direct_competitor(
    project_id: str, payload: DirectCompetitorCreate, service: DiscoveryService = Depends(get_discovery_service)
):
    return service.add_direct_competitor(project_id, payload)
