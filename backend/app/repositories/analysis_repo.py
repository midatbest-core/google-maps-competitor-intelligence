from sqlalchemy import select
from sqlalchemy.orm import Session, aliased
from app.models.post import Post
from app.models.analysis import AIAnalysis, PostEmbedding, IntelligenceReport
from app.schemas.analysis import AIAnalysisResult
from typing import Optional, List

class AnalysisRepository:
    def __init__(self, db: Session):
        self.db = db
        
    def get_analysis(self, post_id: str, provider: str, model_name: str, version: str) -> Optional[AIAnalysis]:
        return self.db.query(AIAnalysis).filter_by(
            post_id=post_id,
            provider=provider,
            model_name=model_name,
            analysis_version=version
        ).first()
        
    def create_analysis(self, analysis: AIAnalysis) -> AIAnalysis:
        from app.core.database import assert_ai_write_safety
        assert_ai_write_safety(analysis.provider, self.db)
        self.db.add(analysis)
        self.db.commit()
        return analysis

def latest_analysis():
    """Join condition for the newest analysis of a post. Joining all of them repeats the post."""
    newest = aliased(AIAnalysis)
    return AIAnalysis.id == (
        select(newest.id)
        .where(newest.post_id == Post.id)
        .order_by(newest.analyzed_at.desc(), newest.id.desc())
        .limit(1)
        .correlate(Post)
        .scalar_subquery()
    )

class EmbeddingRepository:
    def __init__(self, db: Session):
        self.db = db
        
    def get_embedding(self, post_id: str, model_name: str, version: str) -> Optional[PostEmbedding]:
        return self.db.query(PostEmbedding).filter_by(
            post_id=post_id,
            embedding_model=model_name,
            embedding_version=version
        ).first()
        
    def create_embedding(self, embedding: PostEmbedding) -> PostEmbedding:
        self.db.add(embedding)
        self.db.commit()
        return embedding

class IntelligenceReportRepository:
    def __init__(self, db: Session):
        self.db = db

    def get_latest_report(self, project_id: str) -> Optional[IntelligenceReport]:
        return self.db.query(IntelligenceReport).filter_by(
            project_id=project_id,
            status="COMPLETED"
        ).order_by(IntelligenceReport.created_at.desc()).first()

    def list_reports(self, project_id: str, limit: int = 10) -> List[IntelligenceReport]:
        return self.db.query(IntelligenceReport).filter_by(
            project_id=project_id
        ).order_by(IntelligenceReport.created_at.desc()).limit(limit).all()

    def create_report(self, report: IntelligenceReport) -> IntelligenceReport:
        self.db.add(report)
        self.db.commit()
        self.db.refresh(report)
        return report
