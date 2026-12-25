"""let a workspace keep posts of its own next to the collected ones

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-12-25 01:00:00.000000

"""
from alembic import op

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Empty means collected and shared, which is what every existing post is.
    op.execute(
        "ALTER TABLE posts ADD COLUMN IF NOT EXISTS workspace_id VARCHAR "
        "CONSTRAINT posts_workspace_id_fkey REFERENCES workspaces (id) ON DELETE CASCADE;"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_posts_workspace_id ON posts (workspace_id);")


def downgrade() -> None:
    # Without the column nothing would keep these posts private.
    op.execute("DELETE FROM posts WHERE workspace_id IS NOT NULL;")
    op.execute("DROP INDEX IF EXISTS ix_posts_workspace_id;")
    op.execute("ALTER TABLE posts DROP COLUMN IF EXISTS workspace_id;")
