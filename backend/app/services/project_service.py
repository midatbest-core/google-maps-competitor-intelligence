from sqlalchemy.orm import Session
from app.core.errors import ConflictError, InvalidInputError, NotFoundError
from app.repositories.project_repo import ProjectRepository
from app.repositories.business_repo import BusinessProfileRepository
from app.schemas.project import ProjectCreate
from app.schemas.competitor import CompetitorCreate
from app.models.project import Project
from app.models.profile import BusinessProfile
from app.models.competitor import ProjectCompetitor
from app.models.auth import Workspace
from app.models.scrape import ScrapeRun
from app.models.discovery import DiscoveryRun, DiscoveryCandidate
from app.models.analysis import GeneratedContent
from app.repositories.post_repo import visible_posts
from app.models.post import Post
from app.schemas.project import ProjectCreate, ProjectUpdate, ProjectSummaryResponse
from sqlalchemy import delete, select, func, desc
import logging
from app.services.scrape_service import ACTIVE_STATUSES

logger = logging.getLogger(__name__)

class ProjectService:
    def __init__(self, db: Session, workspace: Workspace = None):
        self.db = db
        self.workspace = workspace
        self.project_repo = ProjectRepository(db)
        self.business_repo = BusinessProfileRepository(db)

    def _verify_project(self, project_id: str) -> Project:
        project = self.project_repo.get(project_id)
        if not project:
            raise NotFoundError("Project not found")
        if self.workspace and project.workspace_id != self.workspace.id:
            raise NotFoundError("Not authorized to access this project")
        return project

    def _verify_own_business(self, business_id: str | None) -> None:
        """Profiles are shared, so only one this workspace already works with may be chosen."""
        if business_id is None:
            return
        known = select(BusinessProfile.id).where(BusinessProfile.id == business_id)
        if self.workspace:
            known = known.where(
                select(ProjectCompetitor.id)
                .join(Project, Project.id == ProjectCompetitor.project_id)
                .where(
                    Project.workspace_id == self.workspace.id,
                    ProjectCompetitor.business_id == BusinessProfile.id,
                )
                .exists()
            )
        if self.db.scalar(known) is None:
            raise InvalidInputError("Add your business to the project before marking it as your own")

    def create_project(self, project_in: ProjectCreate) -> Project:
        logger.info(f"Creating project {project_in.name}")
        data = project_in.model_dump()
        self._verify_own_business(data.get("own_business_id"))
        if self.workspace:
            data["workspace_id"] = self.workspace.id
        return self.project_repo.create(data)

    def update_project(self, project_id: str, project_in: ProjectUpdate) -> Project:
        project = self._verify_project(project_id)
        data = project_in.model_dump(exclude_unset=True)
        if data.get("own_business_id") != project.own_business_id:
            self._verify_own_business(data.get("own_business_id"))
        for key, value in data.items():
            setattr(project, key, value)
        self.db.commit()
        self.db.refresh(project)
        return project

    def delete_project(self, project_id: str) -> None:
        """Removes the project with its runs, reports and drafts.

        Businesses and their posts stay, because other projects may follow them too.
        """
        project = self._verify_project(project_id)
        active = self.db.scalar(select(func.count(ScrapeRun.id)).where(
            ScrapeRun.project_id == project_id, ScrapeRun.status.in_(ACTIVE_STATUSES)
        ))
        if active:
            raise ConflictError("A collection is still running. Cancel it before deleting the project.")
        self.db.execute(delete(Project).where(Project.id == project.id))
        self.db.commit()

    def get_project_summary(self, project_id: str) -> ProjectSummaryResponse:
        project = self._verify_project(project_id)

        # competitor count
        competitor_count = self.db.scalar(
            select(func.count(ProjectCompetitor.id)).where(ProjectCompetitor.project_id == project_id)
        ) or 0

        # business ids for post count
        business_ids = self.db.scalars(
            select(ProjectCompetitor.business_id).where(ProjectCompetitor.project_id == project_id)
        ).all()

        post_count = 0
        review_count = 0
        if business_ids:
            post_count = self.db.scalar(
                select(func.count(Post.id)).where(Post.business_id.in_(business_ids), visible_posts(project.workspace_id))
            ) or 0
            from app.models.review import Review
            review_count = self.db.scalar(
                select(func.count(Review.id)).where(Review.business_id.in_(business_ids))
            ) or 0

        gc_count = self.db.scalar(
            select(func.count(GeneratedContent.id)).where(GeneratedContent.project_id == project_id)
        ) or 0

        from app.models.analysis import IntelligenceReport
        intel_count = self.db.scalar(
            select(func.count(IntelligenceReport.id)).where(IntelligenceReport.project_id == project_id)
        ) or 0

        latest_scrape = self.db.scalar(
            select(ScrapeRun).where(ScrapeRun.project_id == project_id).order_by(desc(ScrapeRun.created_at)).limit(1)
        )

        discovery_count = self.db.scalar(
            select(func.count(DiscoveryRun.id)).where(DiscoveryRun.project_id == project_id)
        ) or 0

        return ProjectSummaryResponse(
            project=project,
            competitor_count=competitor_count,
            post_count=post_count,
            review_count=review_count,
            generated_content_count=gc_count,
            intelligence_count=intel_count,
            latest_scrape=latest_scrape.id if latest_scrape else None,
            latest_scrape_status=latest_scrape.status if latest_scrape else None,
            latest_scrape_at=(latest_scrape.end_time or latest_scrape.start_time) if latest_scrape else None,
            discovery_count=discovery_count
        )

    def get_project(self, project_id: str) -> Project | None:
        return self._verify_project(project_id)

    def get_projects(self, skip: int = 0, limit: int = 100) -> list[Project]:
        if self.workspace:
            stmt = select(Project).where(
                Project.workspace_id == self.workspace.id
            ).order_by(Project.created_at.desc(), Project.id).offset(skip).limit(limit)
            return list(self.db.scalars(stmt))
        return self.project_repo.get_all(skip=skip, limit=limit)

    def add_competitor(self, project_id: str, competitor_in: CompetitorCreate) -> ProjectCompetitor:
        from app.schemas.discovery import DirectCompetitorCreate
        from app.services.discovery_service import DiscoveryService

        return DiscoveryService(self.db, workspace=self.workspace).add_direct_competitor(
            project_id,
            DirectCompetitorCreate(
                business_name=competitor_in.business_name, source_url=competitor_in.google_maps_url
            ),
        )

    def get_competitors(self, project_id: str) -> list[ProjectCompetitor]:
        self._verify_project(project_id)
        return self.project_repo.get_competitors(project_id)

    def remove_competitor(self, project_id: str, competitor_id: str) -> bool:
        self._verify_project(project_id)
        comp = self.db.query(ProjectCompetitor).filter(
            ProjectCompetitor.project_id == project_id,
            (ProjectCompetitor.id == competitor_id) | (ProjectCompetitor.business_id == competitor_id)
        ).first()
        if not comp:
            raise NotFoundError("Competitor not found in this project")

        business_id = comp.business_id
        bp = self.db.query(BusinessProfile).filter_by(id=business_id).first()

        # If project's own_business_id is this business, clear it
        project = self.db.query(Project).filter_by(id=project_id).first()
        if project and project.own_business_id == business_id:
            project.own_business_id = None

        self.db.delete(comp)

        # Reset any matching discovery candidates back to NEW
        if bp:
            cands = self.db.query(DiscoveryCandidate).join(DiscoveryRun).filter(
                DiscoveryRun.project_id == project_id,
                (
                    ((DiscoveryCandidate.source_identifier != None) & (DiscoveryCandidate.source_identifier == bp.canonical_source_id))
                    | ((DiscoveryCandidate.source_url != None) & (DiscoveryCandidate.source_url == bp.google_maps_url))
                )
            ).all()
            for cand in cands:
                if cand.status in ("ALREADY_COMPETITOR", "SELECTED"):
                    cand.status = "NEW"

        self.db.commit()
        return True
