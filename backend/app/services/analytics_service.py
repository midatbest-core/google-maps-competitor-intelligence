from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.errors import NotFoundError
from app.models.auth import Workspace
from app.models.project import Project
from app.services import insights
from app.services.insights import SYNTHETIC_EXCLUDED_KEYWORDS, ProjectData, is_synthetic_keyword  # noqa: F401


class AnalyticsService:
    """Project comparisons for the API. The arithmetic lives in insights.py."""

    def __init__(self, db: Session, workspace: Workspace = None):
        self.db = db
        self.workspace = workspace

    def _verify_project(self, project_id: str) -> Project:
        project = self.db.query(Project).filter_by(id=project_id).first()
        if not project or (self.workspace and project.workspace_id != self.workspace.id):
            raise NotFoundError("Not authorized to access this project")
        return project

    def load(self, project_id: str, days: Optional[int] = None) -> ProjectData:
        return insights.load_project_data(self.db, self._verify_project(project_id), days)

    def get_summary(self, project_id: str, days: Optional[int] = None) -> Dict[str, Any]:
        data = self.load(project_id, days)
        topics = insights.compare(data, insights.topic_labels)
        keywords = insights.compare(data, insights.keyword_labels)
        types = insights.compare(data, insights.content_type_labels)
        analysed = sum(1 for p in data.posts if p.analysis)
        topic_gaps, keyword_gaps = insights.gaps(topics), insights.gaps(keywords)
        return {
            "coverage": insights.coverage(data),
            "topics": self._frequencies(topics, analysed),
            "competitor_coverage": self._coverage(topics),
            "keywords": self._keywords(keywords),
            "publishing_patterns": {"posts_per_competitor": insights.activity(data)},
            "timeline": insights.timeline(data),
            "matrix": insights.matrix(data, topics),
            "content_gaps": self._gap_names(topics, keywords),
            "detailed_topic_gaps": self._named(topic_gaps, "topic")[:10],
            "detailed_keyword_gaps": self._named(keyword_gaps, "keyword")[:20],
            "detailed_content_type_gaps": self._named(insights.gaps(types), "content_type"),
            "calls_to_action": insights.compare(data, insights.cta_labels),
            "offers": insights.compare(data, insights.offer_labels),
        }

    def get_changes(self, project_id: str, days: int) -> Dict[str, Any]:
        return insights.changes(self.load(project_id), days)

    def unanalyzed_post_ids(self, project_id: str, limit: int = 500) -> List[str]:
        return [p.id for p in self.load(project_id).posts if not p.analysis and p.text.strip()][:limit]

    @staticmethod
    def _named(items: List[dict], name: str) -> List[dict]:
        return [{name: item["label"], **{k: v for k, v in item.items() if k != "label"}} for item in items]

    @staticmethod
    def _frequencies(items: List[dict], analysed: int) -> List[dict]:
        counted = [(i["label"], i["competitor_frequency"] + i["project_frequency"]) for i in items]
        return [{"topic": t, "count": n, "percentage": n / analysed * 100.0} for t, n in counted]

    @staticmethod
    def _coverage(items: List[dict]) -> List[dict]:
        rows = [
            {"topic": i["label"], "competitor_count": i["competitor_count"], "competitor_names": i["competitor_names"]}
            for i in items
        ]
        return sorted(rows, key=lambda r: -r["competitor_count"])

    @staticmethod
    def _keywords(items: List[dict]) -> List[dict]:
        return [
            {"keyword": i["label"], "count": i["competitor_frequency"] + i["project_frequency"]} for i in items[:50]
        ]

    @staticmethod
    def _gap_names(topics: List[dict], keywords: List[dict]) -> Dict[str, List[str]]:
        """Only what the own business never mentions."""
        def missing(items):
            return [i["label"] for i in insights.gaps(items) if not i["project_frequency"]]

        return {"topic_gaps": missing(topics), "keyword_gaps": missing(keywords)}

    def _compare(self, project_id: str, labels, days: Optional[int] = None) -> List[dict]:
        return insights.compare(self.load(project_id, days), labels)

    def get_topic_frequency(self, project_id: str) -> List[Dict[str, Any]]:
        return [{"topic": t["topic"], "count": t["count"]} for t in self.get_topic_percentage(project_id)]

    def get_topic_percentage(self, project_id: str) -> List[Dict[str, Any]]:
        data = self.load(project_id)
        return self._frequencies(insights.compare(data, insights.topic_labels), sum(1 for p in data.posts if p.analysis))

    def get_competitor_coverage(self, project_id: str) -> List[Dict[str, Any]]:
        return self._coverage(self._compare(project_id, insights.topic_labels))

    def get_keyword_frequency(self, project_id: str) -> List[Dict[str, Any]]:
        return self._keywords(self._compare(project_id, insights.keyword_labels))

    def get_publishing_patterns(self, project_id: str) -> Dict[str, Any]:
        return {"posts_per_competitor": insights.activity(self.load(project_id))}

    def get_content_gaps(self, project_id: str) -> Dict[str, Any]:
        data = self.load(project_id)
        return self._gap_names(
            insights.compare(data, insights.topic_labels), insights.compare(data, insights.keyword_labels)
        )

    def get_detailed_topic_gaps(self, project_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        return self._named(insights.gaps(self._compare(project_id, insights.topic_labels)), "topic")[:limit]

    def get_detailed_keyword_gaps(self, project_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        return self._named(insights.gaps(self._compare(project_id, insights.keyword_labels)), "keyword")[:limit]

    def get_content_type_gaps(self, project_id: str) -> List[Dict[str, Any]]:
        return self._named(insights.gaps(self._compare(project_id, insights.content_type_labels)), "content_type")
