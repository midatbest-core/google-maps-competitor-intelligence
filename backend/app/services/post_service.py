from sqlalchemy.orm import Session
from sqlalchemy import select, func, or_, desc, asc, distinct
from typing import List, Dict, Any, Optional
from datetime import datetime, time, timezone

from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError, NotFoundError
from app.models.project import Project
from app.models.competitor import ProjectCompetitor
from app.models.post import Post, PostMedia
from app.models.profile import BusinessProfile
from app.models.analysis import AIAnalysis, PostEmbedding
from app.models.auth import Workspace
from app.repositories.analysis_repo import latest_analysis
from app.repositories.post_repo import manual_fingerprint, visible_posts
from app.schemas.categories import spellings
from app.schemas.post import ManualPostCreate
from app.scraper.google_maps.identity import IdentityGenerator
from app.scraper.google_maps.normalizer import Normalizer
from app.scraper.schemas import NormalizedPost

def newest_analysis(post: Post) -> Optional[AIAnalysis]:
    return max(post.ai_analyses, key=lambda a: (a.analyzed_at, a.id), default=None)

class PostService:
    def __init__(self, db: Session, workspace: Workspace = None):
        self.db = db
        self.workspace = workspace

    def _visible(self):
        return visible_posts(self.workspace.id)

    def _verify_project(self, project_id: str) -> Project:
        if not self.workspace:
            raise ValueError("Authentication required")
        project = self.db.query(Project).filter_by(id=project_id, workspace_id=self.workspace.id).first()
        if not project:
            raise NotFoundError("Project not found or not authorized")
        return project

    def _get_project_business_ids(self, project_id: str) -> List[str]:
        project = self._verify_project(project_id)
        b_ids = []
        if project.own_business_id:
            b_ids.append(project.own_business_id)
        competitors = self.db.query(ProjectCompetitor).filter_by(project_id=project_id, is_active=True).all()
        b_ids.extend([c.business_id for c in competitors])
        return b_ids

    def get_posts(
        self, 
        project_id: str, 
        page: int = 1, 
        page_size: int = 20,
        search: Optional[str] = None,
        competitor_id: Optional[str] = None, # actually business_id or project_competitor ID. We'll use business_id.
        topic: Optional[str] = None,
        content_type: Optional[str] = None,
        date_from: Optional[datetime] = None,
        date_to: Optional[datetime] = None,
        has_analysis: Optional[bool] = None
    ) -> Dict[str, Any]:
        
        b_ids = self._get_project_business_ids(project_id)
        
        # Base query
        query = self.db.query(Post).filter(Post.business_id.in_(b_ids), self._visible())
        
        # Joins for filtering
        if has_analysis is not None or topic or content_type:
            # We need to outer join analysis to filter by it
            query = query.outerjoin(AIAnalysis, latest_analysis())
            
        if competitor_id:
            query = query.filter(Post.business_id == competitor_id)
            
        if search:
            query = query.filter(Post.text_content.icontains(search, autoescape=True))
            
        if date_from:
            query = query.filter(Post.published_date >= date_from)
            
        if date_to:
            query = query.filter(Post.published_date <= date_to)
            
        if has_analysis is True:
            query = query.filter(AIAnalysis.id.isnot(None))
        elif has_analysis is False:
            query = query.filter(AIAnalysis.id.is_(None))
            
        if topic:
            query = query.filter(AIAnalysis.topic == topic)
            
        if content_type:
            query = query.filter(func.lower(AIAnalysis.content_type).in_(spellings("content_type", content_type)))

        # Count total
        total = query.with_entities(func.count(distinct(Post.id))).scalar()
        
        # Bounded page size
        page_size = max(1, min(page_size, 100))
        page = max(1, page)
        
        # Order and paginate
        query = query.order_by(Post.published_date.desc().nulls_last(), desc(Post.id))
        query = query.offset((page - 1) * page_size).limit(page_size)
        
        posts = query.all()

        if not posts:
            return {
                "items": [],
                "total": total or 0,
                "page": page,
                "page_size": page_size,
                "pages": 0
            } 
        # but since page_size <= 100, we can let SQLAlchemy lazy load or we explicitly eager load.
        # It's cleaner to eager load.
        from sqlalchemy.orm import selectinload
        
        query_eager = self.db.query(Post).filter(Post.id.in_([p.id for p in posts]))
        query_eager = query_eager.options(
            selectinload(Post.business),
            selectinload(Post.media),
            selectinload(Post.ai_analyses)
        )
        
        # re-fetch to get eager loaded relations, but keep order
        eager_posts = query_eager.all()
        eager_posts_dict = {p.id: p for p in eager_posts}
        
        ordered_posts = [eager_posts_dict[p.id] for p in posts]
        
        items = [self._as_response(p) for p in ordered_posts]
        pages = (total + page_size - 1) // page_size if total > 0 else 0
            
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages
        }

    def get_similar_posts(self, project_id: str, post_id: str, limit: int = 5) -> Dict[str, Any]:
        """Posts of this project's businesses that say something alike, by meaning."""
        business_ids = self._get_project_business_ids(project_id)
        post = self.db.query(Post).filter(Post.id == post_id, Post.business_id.in_(business_ids), self._visible()).first()
        if not post:
            raise NotFoundError("Post not found")
        source = (
            self.db.query(PostEmbedding)
            .filter(PostEmbedding.post_id == post_id, PostEmbedding.embedding_model != "fake_embedding_model")
            .order_by(PostEmbedding.created_at.desc())
            .first()
        )
        if not source:
            return {"available": False, "items": []}
        distance = PostEmbedding.embedding.cosine_distance(source.embedding)
        rows = (
            self.db.query(Post, distance)
            .join(PostEmbedding, PostEmbedding.post_id == Post.id)
            .filter(
                Post.id != post_id,
                Post.business_id.in_(business_ids),
                self._visible(),
                # Vectors of different models cannot be compared.
                PostEmbedding.embedding_model == source.embedding_model,
                PostEmbedding.embedding_version == source.embedding_version,
            )
            .order_by(distance)
            .limit(limit)
            .all()
        )
        return {
            "available": True,
            "items": [
                {
                    "id": found.id,
                    "business_name": found.business.business_name,
                    "text_content": found.text_content,
                    "published_date": found.published_date,
                    "source_url": found.source_url,
                    "similarity": round(1 - float(gap), 3),
                }
                for found, gap in rows
            ],
        }

    def get_post_detail(self, project_id: str, post_id: str) -> Dict[str, Any]:
        b_ids = self._get_project_business_ids(project_id)
        
        from sqlalchemy.orm import selectinload
        post = self.db.query(Post).filter(Post.id == post_id, Post.business_id.in_(b_ids), self._visible()).options(
            selectinload(Post.business),
            selectinload(Post.media),
            selectinload(Post.ai_analyses)
        ).first()
        
        if not post:
            raise NotFoundError("Post not found")
            
        return self._as_response(post)

    @staticmethod
    def _as_response(post: Post) -> Dict[str, Any]:
        return {
            "id": post.id,
            "business_id": post.business_id,
            "business": {
                "id": post.business.id,
                "business_name": post.business.business_name
            },
            "source_url": post.source_url,
            "text_content": post.text_content,
            "published_date": post.published_date,
            "published_precision": post.published_precision,
            "scraped_date": post.scraped_date,
            "added_by_hand": post.added_by_hand,
            "analysis": newest_analysis(post),
            "media": post.media
        }

    # -- posts added by hand -------------------------------------------------

    def add_post(self, project_id: str, payload: ManualPostCreate) -> Dict[str, Any]:
        """Keep a post that was copied from Google Maps. Only this workspace will see it."""
        if payload.business_id not in self._get_project_business_ids(project_id):
            raise NotFoundError("This business is not part of the project")
        # Prepared like a collected post, so that the same text is recognised later.
        found = Normalizer.normalize(NormalizedPost(text_content=payload.text))
        fingerprint = IdentityGenerator.generate_fingerprint(found)
        collected = self.db.query(Post.id).filter(
            Post.business_id == payload.business_id,
            visible_posts(None),
            or_(Post.fingerprint == fingerprint, func.lower(Post.text_content) == found.text_content.lower()),
        ).first()
        if collected:
            raise ConflictError("This post was already collected")
        published = None
        if payload.published_date:
            # Midday, so that the day stays the same in nearly every time zone.
            midday = datetime.combine(payload.published_date, time(12), tzinfo=timezone.utc)
            published = min(midday, datetime.now(timezone.utc))
        post = Post(
            business_id=payload.business_id,
            workspace_id=self.workspace.id,
            fingerprint=manual_fingerprint(self.workspace.id, fingerprint),
            text_content=found.text_content,
            published_date=published,
            published_precision="day" if published else None,
        )
        self.db.add(post)
        try:
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise ConflictError("You have already added this post")
        return self._as_response(post)

    def delete_post(self, project_id: str, post_id: str) -> None:
        post = self.db.query(Post).filter(
            Post.id == post_id, Post.business_id.in_(self._get_project_business_ids(project_id)), self._visible()
        ).first()
        if not post:
            raise NotFoundError("Post not found")
        if not post.added_by_hand:
            raise ConflictError("Collected posts cannot be deleted, only those added by hand")
        self.db.delete(post)
        self.db.commit()
