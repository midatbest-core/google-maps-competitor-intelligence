import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, contains_eager

from app.core.errors import ConflictError, DomainError, NotFoundError
from app.core.geo import haversine_km as haversine_distance
from app.core.maps_urls import cid_from_url
from app.models.auth import Workspace
from app.models.competitor import ProjectCompetitor
from app.models.discovery import DiscoveryCandidate, DiscoveryRun
from app.models.profile import BusinessProfile
from app.models.project import Project
from app.providers.discovery.base import DiscoveryError, DiscoveryProvider, DiscoveryResult
from app.schemas.discovery import (
    DirectCompetitorCreate,
    DiscoveryCandidateSchema,
    DiscoveryRunCreate,
)
from app.services.business_matching import (
    DETAIL_FIELDS,
    find_business,
    is_duplicate_listing,
    normalize_text,
    resolve_business,
)

logger = logging.getLogger(__name__)

IN_ROSTER = ("SELECTED", "ALREADY_COMPETITOR")
STALE_AFTER = timedelta(minutes=15)
RANK_WEIGHT = 0.7


class DiscoveryService:
    def __init__(
        self,
        db: Session,
        provider: Optional[DiscoveryProvider] = None,
        *,
        workspace: Optional[Workspace] = None,
    ):
        # A workspace passed as the provider once disabled every ownership check here.
        if provider is not None and not isinstance(provider, DiscoveryProvider):
            raise TypeError("provider must be a DiscoveryProvider")
        self.db = db
        self.provider = provider
        self.workspace = workspace

    def _verify_project(self, project_id: str) -> Project:
        project = self.db.query(Project).filter_by(id=project_id).first()
        if not project or (self.workspace and project.workspace_id != self.workspace.id):
            raise NotFoundError("Project not found")
        return project

    # -- runs ---------------------------------------------------------------

    def create_discovery_run(self, project_id: str, payload: DiscoveryRunCreate) -> DiscoveryRun:
        self._verify_project(project_id)
        run = DiscoveryRun(project_id=project_id, status="QUEUED", **payload.model_dump())
        self.db.add(run)
        self.db.commit()
        return run

    def get_run(self, project_id: str, run_id: str) -> DiscoveryRun:
        self._verify_project(project_id)
        run = self.db.query(DiscoveryRun).filter_by(id=run_id, project_id=project_id).first()
        if not run:
            raise NotFoundError("Run not found")
        return run

    def get_runs_for_project(self, project_id: str) -> List[DiscoveryRun]:
        self._verify_project(project_id)
        return (
            self.db.query(DiscoveryRun)
            .filter_by(project_id=project_id)
            .order_by(DiscoveryRun.created_at.desc())
            .all()
        )

    def resume_discovery(self, project_id: str, run_id: str) -> DiscoveryRun:
        self._verify_project(project_id)
        run = self.db.query(DiscoveryRun).filter_by(id=run_id, project_id=project_id).first()
        if not run:
            raise NotFoundError("Run cannot be resumed or does not belong to project")
        if run.status not in ("PAUSED_MANUAL_INTERVENTION", "FAILED", "PARTIAL_SUCCESS"):
            raise ConflictError("Only a search that failed can be run again")
        run.status = "QUEUED"
        run.error_message = None
        run.started_at = run.completed_at = None
        run.total_candidates = run.duplicates_skipped = 0
        run.outside_radius = run.closed_skipped = 0
        self.db.commit()
        return run

    @staticmethod
    def fail_stale_runs(db: Session) -> int:
        """Close runs whose worker disappeared, so they do not show as active forever."""
        result = db.execute(
            update(DiscoveryRun)
            .where(
                DiscoveryRun.status.in_(["QUEUED", "RUNNING"]),
                DiscoveryRun.updated_at < datetime.now(timezone.utc) - STALE_AFTER,
            )
            .values(
                status="FAILED",
                completed_at=datetime.now(timezone.utc),
                error_message="The search stopped before it finished. Try again.",
            )
            .execution_options(synchronize_session=False)
        )
        db.commit()
        return result.rowcount

    async def execute_discovery(self, run_id: str) -> None:
        if not self.provider:
            raise ValueError("Provider not configured")

        # Claim the run so a job that is delivered twice only searches once.
        claimed = self.db.execute(
            update(DiscoveryRun)
            .where(DiscoveryRun.id == run_id, DiscoveryRun.status == "QUEUED")
            .values(
                status="RUNNING",
                started_at=datetime.now(timezone.utc),
                provider=self.provider.provider_name,
            )
            .execution_options(synchronize_session=False)
        )
        self.db.commit()
        if claimed.rowcount == 0:
            logger.info("Discovery run %s is not waiting to start, skipping", run_id)
            return

        run = self.db.get(DiscoveryRun, run_id, populate_existing=True)
        try:
            result = await self.provider.discover(
                query=run.query,
                location=run.location,
                latitude=run.latitude,
                longitude=run.longitude,
                radius=run.radius,
                category=run.category,
                max_results=run.max_results or 20,
            )
            self._store_results(run, result)
            run.status = "SUCCESS"
        except Exception as exc:
            logger.exception("Discovery run %s failed", run_id)
            self.db.rollback()
            run = self.db.get(DiscoveryRun, run_id, populate_existing=True)
            if run is None:
                return
            run.status = "FAILED"
            run.error_message = (
                str(exc)
                if isinstance(exc, DiscoveryError)
                else "The search failed unexpectedly. Try again."
            )
        run.completed_at = datetime.now(timezone.utc)
        self.db.commit()

    def _store_results(self, run: DiscoveryRun, result: DiscoveryResult) -> None:
        run.latitude, run.longitude = result.center_latitude, result.center_longitude
        run.closed_skipped = result.closed_skipped
        run.more_available = result.more_available
        run.total_candidates = run.duplicates_skipped = run.outside_radius = 0

        accepted: list[tuple[DiscoveryCandidateSchema, float]] = []
        for rank, found in enumerate(result.candidates):
            distance = self._distance(run, found)
            if distance is not None and run.radius and distance > run.radius:
                run.outside_radius += 1
                continue
            twin = next(
                (
                    i
                    for i, (other, _) in enumerate(accepted)
                    if other.source_identifier == found.source_identifier
                    or is_duplicate_listing(other, found)
                ),
                None,
            )
            if twin is not None:
                run.duplicates_skipped += 1
                other, score = accepted[twin]
                # Keep the listing customers actually use.
                if (found.review_count or 0) > (other.review_count or 0):
                    accepted[twin] = (found, score)
                continue
            accepted.append((found, self._score(rank, len(result.candidates), distance, run.radius)))

        known = {
            c.source_identifier: c
            for c in self.db.query(DiscoveryCandidate)
            .join(DiscoveryRun)
            .filter(
                DiscoveryRun.project_id == run.project_id,
                DiscoveryCandidate.source_identifier.in_([self._identity(f) for f, _ in accepted]),
            )
        }
        for found, score in accepted:
            identity = self._identity(found)
            candidate = known.get(identity)
            if candidate:
                run.duplicates_skipped += 1
            else:
                run.total_candidates += 1
                candidate = DiscoveryCandidate(source_identifier=identity, status="NEW")
                self.db.add(candidate)
            # A business found before moves to this search with fresh details, so its
            # distance and score describe the search on screen. Its status is kept.
            candidate.discovery_run_id = run.id
            candidate.source_url = found.source_url
            candidate.business_name = found.business_name
            for field in DETAIL_FIELDS:
                setattr(candidate, field, getattr(found, field))
            candidate.locality = found.locality
            candidate.normalized_name = normalize_text(found.business_name)
            candidate.normalized_address = normalize_text(found.address)
            candidate.discovery_query = run.query
            candidate.discovered_at = datetime.now(timezone.utc)
            candidate.relevance_score = score
        self.db.flush()

    @staticmethod
    def _identity(found: DiscoveryCandidateSchema) -> str:
        if found.source_identifier:
            return found.source_identifier
        cid = cid_from_url(found.source_url)
        if cid:
            return f"cid:{cid}"
        return f"{normalize_text(found.business_name)}::{normalize_text(found.address)}"[:255]

    @staticmethod
    def _distance(run: DiscoveryRun, found: DiscoveryCandidateSchema) -> Optional[float]:
        if None in (run.latitude, run.longitude, found.latitude, found.longitude):
            return None
        return haversine_distance(run.latitude, run.longitude, found.latitude, found.longitude)

    @staticmethod
    def _score(rank: int, total: int, distance: Optional[float], radius: Optional[int]) -> float:
        """Mostly the provider's own relevance order, with nearer businesses ahead of far ones."""
        by_rank = 1 - rank / max(total, 1)
        if distance is None or not radius:
            return round(by_rank, 4)
        by_distance = max(0.0, 1 - distance / radius)
        return round(RANK_WEIGHT * by_rank + (1 - RANK_WEIGHT) * by_distance, 4)

    # -- candidates ---------------------------------------------------------

    def get_candidates(
        self, project_id: str, skip: int = 0, limit: int = 200, run_id: Optional[str] = None
    ) -> List[DiscoveryCandidate]:
        project = self._verify_project(project_id)
        query = (
            self.db.query(DiscoveryCandidate)
            .join(DiscoveryCandidate.run)
            .options(contains_eager(DiscoveryCandidate.run))
            .filter(DiscoveryRun.project_id == project_id)
        )
        if run_id:
            query = query.filter(DiscoveryRun.id == run_id)
        candidates = (
            query.order_by(
                DiscoveryCandidate.relevance_score.desc().nulls_last(),
                DiscoveryCandidate.created_at.desc(),
            )
            .offset(skip)
            .limit(limit)
            .all()
        )
        self._sync_statuses(project, candidates)
        return candidates

    def _sync_statuses(self, project: Project, candidates: List[DiscoveryCandidate]) -> None:
        """Make candidate statuses agree with the roster, which is the source of truth."""
        roster = self._identifiers(
            self.db.query(BusinessProfile)
            .join(ProjectCompetitor, ProjectCompetitor.business_id == BusinessProfile.id)
            .filter(
                ProjectCompetitor.project_id == project.id,
                ProjectCompetitor.is_active.is_(True),
            )
            .all()
        )
        own = self._identifiers([project.own_business] if project.own_business else [])

        for candidate in candidates:
            keys = {candidate.source_identifier, cid_from_url(candidate.source_url)} - {None}
            if keys & own:
                status = "OWN_BUSINESS"
            elif keys & roster:
                status = candidate.status if candidate.status in IN_ROSTER else "ALREADY_COMPETITOR"
            elif candidate.status in IN_ROSTER + ("OWN_BUSINESS",):
                status = "NEW"
            else:
                status = candidate.status
            if candidate.status != status:
                candidate.status = status
        self.db.commit()

    @staticmethod
    def _identifiers(businesses: List[BusinessProfile]) -> set[str]:
        keys: set[str] = set()
        for business in businesses:
            keys |= {business.canonical_source_id, cid_from_url(business.google_maps_url)} - {None}
        return keys

    def _get_candidate(self, project_id: str, candidate_id: str) -> DiscoveryCandidate:
        candidate = (
            self.db.query(DiscoveryCandidate)
            .join(DiscoveryRun)
            .filter(
                DiscoveryCandidate.id == candidate_id,
                DiscoveryRun.project_id == project_id,
            )
            .first()
        )
        if not candidate:
            raise NotFoundError("Candidate not found or does not belong to project")
        return candidate

    def _add_to_roster(self, project: Project, business: BusinessProfile) -> tuple[ProjectCompetitor, bool]:
        if project.own_business_id == business.id:
            raise ConflictError("This is your own business, so it cannot be a competitor")
        lookup = self.db.query(ProjectCompetitor).filter_by(
            project_id=project.id, business_id=business.id
        )
        competitor = lookup.first()
        if competitor is None:
            try:
                with self.db.begin_nested():
                    competitor = ProjectCompetitor(
                        project_id=project.id, business_id=business.id, is_active=True
                    )
                    self.db.add(competitor)
                return competitor, True
            except IntegrityError:
                competitor = lookup.one()
        added = not competitor.is_active
        competitor.is_active = True
        return competitor, added

    def select_candidate(self, project_id: str, candidate_id: str) -> ProjectCompetitor:
        project = self._verify_project(project_id)
        candidate = self._get_candidate(project_id, candidate_id)
        business = resolve_business(
            self.db,
            name=candidate.business_name,
            place_id=self._place_id(candidate),
            url=candidate.source_url,
            details={field: getattr(candidate, field) for field in DETAIL_FIELDS},
            from_provider=True,
        )
        business.details_fetched_at = candidate.discovered_at
        competitor, added = self._add_to_roster(project, business)
        candidate.status = "SELECTED" if added else "ALREADY_COMPETITOR"
        self.db.commit()
        return competitor

    @staticmethod
    def _place_id(candidate: DiscoveryCandidate) -> Optional[str]:
        identity = candidate.source_identifier
        return None if not identity or "::" in identity or identity.startswith("cid:") else identity

    def bulk_select_candidates(self, project_id: str, candidate_ids: List[str]) -> List[ProjectCompetitor]:
        return self._for_each(project_id, candidate_ids, self.select_candidate)

    def bulk_reject_candidates(self, project_id: str, candidate_ids: List[str]) -> List[DiscoveryCandidate]:
        return self._for_each(project_id, candidate_ids, self.reject_candidate)

    def _for_each(self, project_id: str, candidate_ids: List[str], action) -> list:
        """Apply an action to each candidate, skipping any that no longer apply."""
        self._verify_project(project_id)
        results, last_error = [], None
        for candidate_id in dict.fromkeys(candidate_ids):
            try:
                results.append(action(project_id, candidate_id))
            except DomainError as exc:
                self.db.rollback()
                last_error = exc
        if last_error and not results:
            raise last_error
        return results

    def reject_candidate(self, project_id: str, candidate_id: str) -> DiscoveryCandidate:
        self._verify_project(project_id)
        candidate = self._get_candidate(project_id, candidate_id)
        candidate.status = "REJECTED"
        self.db.commit()
        return candidate

    def unselect_candidate(self, project_id: str, candidate_id: str) -> DiscoveryCandidate:
        self._verify_project(project_id)
        candidate = self._get_candidate(project_id, candidate_id)
        business = find_business(self.db, self._place_id(candidate), candidate.source_url)
        if business:
            self.db.query(ProjectCompetitor).filter_by(
                project_id=project_id, business_id=business.id
            ).delete(synchronize_session=False)
        candidate.status = "NEW"
        self.db.commit()
        self.db.refresh(candidate)
        return candidate

    def add_direct_competitor(self, project_id: str, payload: DirectCompetitorCreate) -> ProjectCompetitor:
        project = self._verify_project(project_id)
        business = resolve_business(
            self.db,
            name=payload.business_name,
            place_id=payload.source_identifier,
            url=payload.source_url,
            details=payload.model_dump(include=set(DETAIL_FIELDS)),
        )
        competitor, _ = self._add_to_roster(project, business)
        self.db.commit()
        return competitor

    def delete_candidate(self, project_id: str, candidate_id: str) -> bool:
        self._verify_project(project_id)
        self.db.delete(self._get_candidate(project_id, candidate_id))
        self.db.commit()
        return True

    def bulk_delete_candidates(self, project_id: str, candidate_ids: List[str]) -> int:
        self._verify_project(project_id)
        owned = [
            row.id
            for row in self.db.query(DiscoveryCandidate.id)
            .join(DiscoveryRun)
            .filter(
                DiscoveryRun.project_id == project_id,
                DiscoveryCandidate.id.in_(candidate_ids),
            )
        ]
        self.db.query(DiscoveryCandidate).filter(DiscoveryCandidate.id.in_(owned)).delete(
            synchronize_session=False
        )
        self.db.commit()
        return len(owned)
