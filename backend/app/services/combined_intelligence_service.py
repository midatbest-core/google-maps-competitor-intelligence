"""Strategy reports written by AI and checked against the database.

The AI only sees numbered posts and reviews and must cite those numbers. Whatever
it says without a valid citation is dropped, the quoted evidence comes from the
database instead of the AI, and all figures are calculated here.
"""
import json
import logging
from collections import Counter
from datetime import datetime, timezone
from typing import List, Optional

from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.models.analysis import IntelligenceReport
from app.models.auth import Workspace
from app.models.project import Project
from app.models.review import Review
from app.prompts.intelligence_v2 import INTELLIGENCE_PROMPT
from app.providers.ai.base import AIProvider
from app.repositories.analysis_repo import IntelligenceReportRepository
from app.services import insights
from app.services.business_matching import normalize_text
from app.services.insights import ProjectData

logger = logging.getLogger(__name__)

MAX_POSTS, MAX_REVIEWS = 120, 120
EXCERPT_LENGTH = 280


class Evidence:
    """The numbered posts and reviews that one report may cite."""

    def __init__(self):
        self.items: dict[str, dict] = {}

    def add(self, prefix: str, **details) -> str:
        ref = f"{prefix}{sum(1 for r in self.items if r.startswith(prefix)) + 1}"
        self.items[ref] = {"ref": ref, **details}
        return ref

    def resolve(self, refs: List[str]) -> List[dict]:
        cleaned = [str(ref).strip().strip("[]").upper() for ref in refs or []]
        return [self.items[ref] for ref in dict.fromkeys(cleaned) if ref in self.items]


class CombinedIntelligenceService:
    def __init__(
        self,
        db: Session,
        ai_provider: AIProvider,
        workspace: Optional[Workspace] = None,
        report_repo: Optional[IntelligenceReportRepository] = None,
    ):
        self.db = db
        self.ai_provider = ai_provider
        self.workspace = workspace
        self.report_repo = report_repo or IntelligenceReportRepository(db)

    def _verify_project(self, project_id: str) -> Project:
        project = self.db.query(Project).filter_by(id=project_id).first()
        if not project:
            raise NotFoundError("Project not found")
        if self.workspace and project.workspace_id != self.workspace.id:
            raise NotFoundError("Not authorized to access this project")
        return project

    def get_latest_report(self, project_id: str) -> Optional[IntelligenceReport]:
        self._verify_project(project_id)
        return self.report_repo.get_latest_report(project_id)

    def list_reports(self, project_id: str, limit: int = 10) -> List[IntelligenceReport]:
        self._verify_project(project_id)
        return self.report_repo.list_reports(project_id, limit=limit)

    async def generate_report(self, project_id: str) -> IntelligenceReport:
        data = insights.load_project_data(self.db, self._verify_project(project_id))
        reviews = self._reviews(data)
        if not data.posts and not reviews:
            raise ConflictError("There is nothing to analyse yet. Collect competitor posts first.")

        evidence = Evidence()
        prompt = self._build_prompt(data, reviews, evidence)
        cited = list(evidence.items.values())
        report = IntelligenceReport(
            project_id=project_id,
            # Only what the AI was really shown counts as analysed.
            posts_analyzed=sum(1 for item in cited if item["source_type"] == "post"),
            reviews_analyzed=sum(1 for item in cited if item["source_type"] == "review"),
            competitors_analyzed=len({i["business_id"] for i in cited} - {data.own_id}),
            provider=self.ai_provider.provider_name,
            model_name=self.ai_provider.model_name,
        )
        # Do not hold a database transaction open while waiting for the AI.
        self.db.commit()
        try:
            output, _ = await self.ai_provider.generate_combined_intelligence(prompt)
        except Exception as e:
            logger.exception(f"Failed to generate combined intelligence via AI provider: {e}")
            report.status = "FAILED"
            report.error_message = str(e)
            self.report_repo.create_report(report)
            raise

        sections, dropped = self._verify_output(output.model_dump(), data, reviews, evidence)
        for name, value in sections.items():
            setattr(report, name, value)
        report.marketing_intelligence = self._marketing_facts(data)
        coverage = insights.coverage(data)
        if not reviews:
            coverage["warnings"].append("No customer reviews were available, so nothing is said about customer opinion.")
        if dropped:
            coverage["warnings"].append(
                f"Statements by the AI that were removed because they did not point to a real post or review: {dropped}."
            )
        coverage["reviews"] = len(reviews)
        coverage["statements_removed"] = dropped
        coverage["last_collected_at"] = coverage["last_collected_at"] and coverage["last_collected_at"].isoformat()
        report.coverage = coverage
        report.status = "COMPLETED"
        return self.report_repo.create_report(report)

    def _reviews(self, data: ProjectData) -> List[Review]:
        return (
            self.db.query(Review)
            .filter(Review.business_id.in_(list(data.names)), Review.text.isnot(None), Review.text != "")
            .order_by(Review.published_at.desc().nulls_last(), Review.created_at.desc())
            .all()
        )

    # --- input ------------------------------------------------------------

    def _build_prompt(self, data: ProjectData, reviews: List[Review], evidence: Evidence) -> str:
        """Every business gets the same room, so a busy one cannot crowd out the rest.

        What a quiet business leaves unused goes to the others.
        """
        business_ids = data.competitor_ids + ([data.own_id] if data.own_id else [])
        post_room = fair_split({b: len(data.by_business.get(b, [])) for b in business_ids}, MAX_POSTS)
        written = Counter(r.business_id for r in reviews)
        review_room = fair_split({b: written[b] for b in business_ids}, MAX_REVIEWS)
        lines = []
        for business_id in business_ids:
            name = data.names.get(business_id, "Unknown")
            role = "OUR BUSINESS" if business_id == data.own_id else "COMPETITOR"
            posts = data.by_business.get(business_id, [])
            theirs = [r for r in reviews if r.business_id == business_id]
            known = f"{len(posts)} posts and {len(theirs)} reviews on file"
            if business_id in data.unchecked:
                known += "; its posts could not be checked last time, so do not say that it does not post"
            elif business_id in data.incomplete:
                known += "; only some of its posts could be seen, so say nothing about how often it posts"
            lines.append(f"\n## {role}: {_one_line(name)} ({known})")
            for post in posts[:post_room[business_id]]:
                facts = post.analysis
                ref = evidence.add(
                    "P", source_type="post", source_id=post.id, business_id=business_id, business_name=name,
                    quote_or_summary=_one_line(post.text)[:EXCERPT_LENGTH], url=post.url,
                    date=post.published.date().isoformat() if post.published else None,
                )
                lines.append(_line(
                    ref, name, date=evidence.items[ref]["date"], text=evidence.items[ref]["quote_or_summary"],
                    topic=facts and facts.topic, offer=facts and facts.offer_or_promotion,
                ))
            for review in _varied(theirs, review_room[business_id]):
                ref = evidence.add(
                    "R", source_type="review", source_id=review.id, business_id=business_id, business_name=name,
                    quote_or_summary=_one_line(review.text)[:EXCERPT_LENGTH], url=None, rating=review.rating,
                    date=review.published_at.date().isoformat() if review.published_at else None,
                )
                lines.append(_line(
                    ref, name, date=evidence.items[ref]["date"], rating=review.rating,
                    text=evidence.items[ref]["quote_or_summary"],
                ))

        gaps = insights.gaps(insights.compare(data, insights.topic_labels))[:8]
        if data.own_id and gaps:
            what = "share of posts" if data.share_reliable else "number of posts, too few for percentages"
            lines.append(f"\n## CALCULATED TOPIC GAPS ({what}, competitors against us)")
            for g in gaps:
                figures = f"{g['competitor_share']}% against {g['own_share'] or 0}%" if g["share_reliable"] else insights.describe_share(g)
                lines.append(f"- {g['label']}: {figures} ({g['confidence']} evidence)")
        own = data.project.own_business
        return INTELLIGENCE_PROMPT.format(
            business=_one_line(own.business_name) if own else "not set",
            category=(own.category if own else None) or "unknown",
            description=_one_line(data.project.description) or "none",
            data="\n".join(lines),
        )

    # --- output -----------------------------------------------------------

    def _verify_output(self, output: dict, data: ProjectData, reviews: List[Review], evidence: Evidence):
        """Keep what is supported; count what is not."""
        competitors = {normalize_text(data.names[c]): c for c in data.competitor_ids if c in data.names}
        dropped = 0

        def supported(item: dict) -> Optional[dict]:
            found = evidence.resolve(item.pop("evidence", []))
            name = item.get("competitor_name")
            if name is not None:
                business_id = competitors.get(normalize_text(name))
                if business_id is None:
                    return None
                item["competitor_name"] = data.names[business_id]
                item["business_id"] = business_id
                found = [e for e in found if e["business_id"] == business_id]
            if not found:
                return None
            item["supporting_evidence"] = found
            return item

        sections = {}
        for section in (
            "competitor_insights", "strategic_disconnects", "business_opportunities",
            "actionable_recommendations", "content_ideas",
        ):
            kept = [item for item in map(supported, output[section]) if item]
            if section == "strategic_disconnects":
                # Comparing a promise with reality takes one of each.
                kept = [
                    item for item in kept
                    if {"post", "review"} <= {e["source_type"] for e in item["supporting_evidence"]}
                ]
            dropped += len(output[section]) - len(kept)
            sections[section] = kept

        for item in sections["competitor_insights"]:
            theirs = [r for r in reviews if r.business_id == item["business_id"]]
            item["customer_sentiment"] = _sentiment_fact(theirs)
            if not theirs:
                dropped += len(item["recurring_complaints"])
                item["recurring_complaints"] = []
        return sections, dropped

    @staticmethod
    def _marketing_facts(data: ProjectData) -> dict:
        def common(labels_of) -> List[str]:
            used = [i for i in insights.compare(data, labels_of) if i["competitor_frequency"]]
            used.sort(key=lambda i: (-i["competitor_count"], -i["competitor_frequency"]))
            return [
                f"{i['label']} ({i['competitor_count']} of {i['competitors_compared']} competitors)" for i in used[:6]
            ]

        rates = [a["posts_per_week"] for a in insights.activity(data) if not a["is_own"] and a["posts_per_week"]]
        return {
            "frequently_promoted_topics": common(insights.topic_labels),
            "common_offers": common(insights.offer_labels),
            "content_formats": common(insights.content_type_labels),
            "effective_ctas": common(insights.cta_labels),
            "posting_frequency": (
                f"{min(rates)} to {max(rates)} posts per week across {len(rates)} competitors"
                if rates else "Not enough dated posts to tell"
            ),
        }


def _one_line(text: Optional[str]) -> str:
    return " ".join((text or "").split())


def _line(ref: str, business: str, **facts) -> str:
    known = {k: v for k, v in facts.items() if v not in (None, "")}
    return f"[{ref}] {json.dumps({'business': business, **known}, ensure_ascii=False, default=str)}"


def fair_split(wanted: dict[str, int], room: int) -> dict[str, int]:
    """Divide the room equally, and pass on what somebody does not need."""
    given = dict.fromkeys(wanted, 0)
    while room > 0 and (hungry := [k for k in wanted if given[k] < wanted[k]]):
        share = max(1, room // len(hungry))
        for key in hungry[:room]:
            more = min(share, wanted[key] - given[key])
            given[key] += more
            room -= more
    return given


def _varied(reviews: List[Review], limit: int) -> List[Review]:
    """Newest reviews, with half the room kept for critical ones if there are any."""
    critical = [r for r in reviews if r.rating is not None and r.rating <= 3][: limit // 2]
    rest = [r for r in reviews if r not in critical]
    return (critical + rest)[:limit]


def _sentiment_fact(reviews: List[Review]) -> str:
    ratings = [r.rating for r in reviews if r.rating is not None]
    if not ratings:
        return "No rated reviews collected"
    moods = Counter("negative" if r <= 2 else "neutral" if r < 4 else "positive" for r in ratings)
    return (
        f"Average {sum(ratings) / len(ratings):.1f} from {len(ratings)} collected reviews "
        f"({moods['positive']} positive, {moods['neutral']} neutral, {moods['negative']} negative)"
    )
