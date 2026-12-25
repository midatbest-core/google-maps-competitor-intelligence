"""record what reports and review summaries rest on

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-24 01:00:00.000000

"""
from alembic import op

revision = "b8c9d0e1f2a3"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE intelligence_reports ADD COLUMN IF NOT EXISTS coverage JSON;")
    op.execute("ALTER TABLE review_intelligence ADD COLUMN IF NOT EXISTS evidence JSON;")


def downgrade() -> None:
    op.execute("ALTER TABLE review_intelligence DROP COLUMN IF EXISTS evidence;")
    op.execute("ALTER TABLE intelligence_reports DROP COLUMN IF EXISTS coverage;")
