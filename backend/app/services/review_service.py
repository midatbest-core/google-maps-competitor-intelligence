import logging
from collections import Counter
from sqlalchemy.orm import Session
from app.core.errors import DomainError, NotFoundError
from app.models.review import ReviewIntelligence
from app.models.project import Project
from app.models.profile import BusinessProfile
from app.core.config import settings
from datetime import datetime, timezone
from app.services.business_matching import normalize_text
from app.services.review_ingestion_service import sentiment_from_rating
from app.providers.places import GooglePlacesClient, PlacesReviewResult

logger = logging.getLogger(__name__)

REVIEW_PROMPT = (
    "Analyze the following business reviews and provide a structured JSON response. "
    "Each review starts with its reference, such as [R1]. In theme_evidence, list the references "
    "behind every theme you name. A theme without a reference is deleted."
)
# Statements about what customers said, which therefore need a review behind them.
OBSERVATIONS = (
    "praise_themes", "complaint_themes", "pain_points", "customer_needs",
    "frequently_mentioned_services", "strengths", "weaknesses",
)


def _clean_ref(ref: str) -> str:
    return str(ref).strip().strip("[]").upper()


def _overall(ratings: list[float]) -> str | None:
    if not ratings:
        return None
    average = sum(ratings) / len(ratings)
    return "positive" if average >= 4 else "negative" if average < 3 else "neutral"


class ReviewService:
    def __init__(
        self,
        db: Session,
        ai_provider,
        places_client: GooglePlacesClient | None = None,
        workspace=None,
    ):
        self.db = db
        self.ai_provider = ai_provider
        self.workspace = workspace
        self.places_client = places_client or GooglePlacesClient(
            settings.GOOGLE_PLACES_API_KEY,
            timeout_seconds=settings.GOOGLE_PLACES_TIMEOUT_SECONDS,
            max_search_pages=settings.GOOGLE_PLACES_MAX_SEARCH_PAGES,
        )

    async def fetch_google_reviews(self, business: BusinessProfile) -> PlacesReviewResult:
        result = await self.places_client.fetch_reviews(
            business_name=business.business_name,
            address=business.address,
            canonical_source_id=business.canonical_source_id,
            google_maps_url=business.google_maps_url,
        )

        if business.canonical_source_id != result.place_id:
            duplicate = self.db.query(BusinessProfile).filter(
                BusinessProfile.canonical_source_id == result.place_id,
                BusinessProfile.id != business.id,
            ).first()
            if duplicate:
                raise DomainError(
                    "Resolved Google Place ID is already assigned to another business"
                )
            business.canonical_source_id = result.place_id
            self.db.commit()
            self.db.refresh(business)
        return result

    async def analyze_project_reviews(self, project_id: str) -> ReviewIntelligence:
        project = self.db.query(Project).filter(Project.id == project_id).first()
        if not project or (
            self.workspace and project.workspace_id != self.workspace.id
        ):
            raise NotFoundError("Project not found")

        business_id = project.own_business_id
        if not business_id:
            raise DomainError("Project has no own business configured")

        business = self.db.query(BusinessProfile).filter(BusinessProfile.id == business_id).first()
        if not business:
            raise DomainError("Project's own business could not be found")

        review_result = await self.fetch_google_reviews(business)
        # Reviews can be a rating without words. They count for the figures, not for the themes.
        written = [r for r in review_result.reviews if (r.get("text") or "").strip()]
        if not written:
            raise DomainError(
                "Google Places returned no review text for this business. "
                "Place Details currently returns at most five reviews."
            )
        numbered = {f"R{n}": review for n, review in enumerate(written, 1)}
        reviews_text = "\n---\n".join(
            f"[{ref}] Rating: {r['rating']} - {r['text']}" for ref, r in numbered.items()
        )
        parsed, _ = await self.ai_provider.analyze_reviews(REVIEW_PROMPT, reviews_text)

        ratings = [r["rating"] for r in review_result.reviews if r.get("rating") is not None]
        moods = Counter(sentiment_from_rating(rating) for rating in ratings)
        average = review_result.average_rating
        if average is None and ratings:
            average = sum(ratings) / len(ratings)

        def share(mood: str) -> float | None:
            return round(moods[mood] / len(ratings) * 100, 1) if ratings else None

        support = {
            normalize_text(t.theme): [ref for ref in map(_clean_ref, t.reviews) if ref in numbered]
            for t in parsed.theme_evidence
        }

        def shown(themes: list[str]) -> list[str]:
            return [theme for theme in themes if support.get(normalize_text(theme))]

        observed = {name: shown(getattr(parsed, name)) for name in OBSERVATIONS}
        intel = ReviewIntelligence(
            project_id=project_id,
            business_id=business_id,
            reviews_analyzed_count=len(written),
            overall_sentiment=_overall(ratings) or parsed.overall_sentiment,
            positive_percentage=share("POSITIVE"),
            neutral_percentage=share("NEUTRAL"),
            negative_percentage=share("NEGATIVE"),
            average_rating=average,
            **observed,
            business_opportunities=parsed.business_opportunities,
            recommended_actions=parsed.recommended_actions,
            evidence={
                "reviews": [
                    {"ref": ref, "source_id": r.get("source_id"), "rating": r.get("rating"),
                     "when": r.get("relative_time_description")}
                    for ref, r in numbered.items()
                ],
                "themes": {theme: support[normalize_text(theme)] for themes in observed.values() for theme in themes},
                "total_on_google": review_result.user_rating_count,
                "themes_removed": sum(len(getattr(parsed, n)) - len(observed[n]) for n in OBSERVATIONS),
            },
            analysis_provider=self.ai_provider.provider_name,
            model_version=self.ai_provider.model_name,
            analyzed_at=datetime.now(timezone.utc)
        )
        # One transaction: the previous result stays if saving the new one fails.
        self.db.query(ReviewIntelligence).filter_by(project_id=project_id, business_id=business_id).delete()
        self.db.add(intel)
        self.db.commit()
        self.db.refresh(intel)
        return intel

    def get_review_intelligence(self, project_id: str) -> ReviewIntelligence:
        project = self.db.query(Project).filter_by(id=project_id).first()
        if not project or (self.workspace and project.workspace_id != self.workspace.id):
            raise NotFoundError("Project not found")
        return (
            self.db.query(ReviewIntelligence)
            .filter_by(project_id=project_id, business_id=project.own_business_id)
            .order_by(ReviewIntelligence.analyzed_at.desc())
            .first()
        )

    def get_project_reviews(
        self,
        project_id: str,
        page: int = 1,
        page_size: int = 20,
        competitor_id: str | None = None,
        sentiment: str | None = None,
        source: str | None = None,
    ):
        project = self.db.query(Project).filter_by(id=project_id).first()
        if not project or (self.workspace and project.workspace_id != self.workspace.id):
            raise NotFoundError("Project not found")

        from app.models.competitor import ProjectCompetitor
        from app.models.review import Review
        from app.schemas.review import ReviewResponse, ReviewListResponse
        from sqlalchemy import desc

        if competitor_id:
            comp = self.db.query(ProjectCompetitor).filter_by(project_id=project_id, business_id=competitor_id).first()
            if not comp and project.own_business_id != competitor_id:
                raise NotFoundError("Competitor not found in project")
            business_ids = [competitor_id]
        else:
            comp_ids = [c.business_id for c in self.db.query(ProjectCompetitor).filter_by(project_id=project_id, is_active=True).all()]
            business_ids = comp_ids
            if project.own_business_id and project.own_business_id not in business_ids:
                business_ids.append(project.own_business_id)

        if not business_ids:
            return ReviewListResponse(items=[], total=0, page=page, page_size=page_size, pages=0)

        query = self.db.query(Review).filter(Review.business_id.in_(business_ids))
        if sentiment:
            query = query.filter(Review.sentiment == sentiment.upper())
        if source:
            query = query.filter(Review.source == source)

        total = query.count()
        offset = max(0, (page - 1) * page_size)
        reviews = query.order_by(Review.published_at.desc().nulls_last(), Review.created_at.desc()).offset(offset).limit(page_size).all()

        biz_map = {b.id: b.business_name for b in self.db.query(BusinessProfile).filter(BusinessProfile.id.in_(business_ids)).all()}

        items = []
        for r in reviews:
            resp = ReviewResponse.model_validate(r)
            resp.business_name = biz_map.get(r.business_id, "Unknown")
            items.append(resp)

        pages = (total + page_size - 1) // page_size if total > 0 else 0
        return ReviewListResponse(items=items, total=total, page=page, page_size=page_size, pages=pages)
