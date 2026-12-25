from typing import Optional
from sqlalchemy.orm import Session, aliased
from sqlalchemy import and_, func, literal, or_, select
from .base import BaseRepository
from app.models.post import Post

def manual_fingerprint(workspace_id: str, fingerprint: str) -> str:
    """Never equal to the fingerprint of a collected post, or of another workspace's post."""
    return f"manual:{workspace_id}:{fingerprint}"


def visible_posts(workspace_id: Optional[str]):
    """Condition for every query that shows, counts or compares posts.

    A workspace sees all collected posts and those it added by hand, except the ones that
    were collected as well by now. Without a workspace only collected posts are visible.
    """
    if workspace_id is None:
        return Post.workspace_id.is_(None)
    public = aliased(Post)
    collected_too = (
        select(public.id)
        .where(
            public.business_id == Post.business_id,
            public.workspace_id.is_(None),
            or_(
                literal(manual_fingerprint(workspace_id, "")) + public.fingerprint == Post.fingerprint,
                func.lower(public.text_content) == func.lower(Post.text_content),
            ),
        )
        .correlate(Post)
        .exists()
    )
    return or_(Post.workspace_id.is_(None), and_(Post.workspace_id == workspace_id, ~collected_too))


class PostRepository(BaseRepository[Post]):
    def __init__(self, session: Session):
        super().__init__(Post, session)

    def get_by_fingerprint(self, fingerprint: str) -> Optional[Post]:
        stmt = select(Post).where(Post.fingerprint == fingerprint, visible_posts(None))
        return self.session.scalar(stmt)
