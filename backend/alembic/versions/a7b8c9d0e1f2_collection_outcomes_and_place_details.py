"""record collection outcomes, place details and discovery accounting

Revision ID: a7b8c9d0e1f2
Revises: f5a6b7c8d9e0
Create Date: 2026-12-23 19:00:00.000000

"""
from alembic import op

revision = "a7b8c9d0e1f2"
down_revision = "f5a6b7c8d9e0"
branch_labels = None
depends_on = None

COLUMNS = {
    "business_profiles": [
        ("latitude", "DOUBLE PRECISION"),
        ("longitude", "DOUBLE PRECISION"),
        ("rating", "DOUBLE PRECISION"),
        ("review_count", "INTEGER"),
        ("phone", "VARCHAR(50)"),
        ("website", "VARCHAR(1024)"),
        ("details_fetched_at", "TIMESTAMP WITH TIME ZONE"),
    ],
    "posts": [("published_precision", "VARCHAR(10)")],
    "scrape_run_competitors": [
        ("posts_failed", "INTEGER NOT NULL DEFAULT 0"),
        ("reason_code", "VARCHAR(50)"),
        ("review_status", "VARCHAR(50)"),
        ("reviews_discovered", "INTEGER NOT NULL DEFAULT 0"),
        ("new_reviews", "INTEGER NOT NULL DEFAULT 0"),
        ("review_error", "TEXT"),
        ("started_at", "TIMESTAMP WITH TIME ZONE"),
        ("completed_at", "TIMESTAMP WITH TIME ZONE"),
    ],
    "scrape_runs": [("recoveries", "INTEGER NOT NULL DEFAULT 0")],
    "discovery_runs": [
        ("outside_radius", "INTEGER NOT NULL DEFAULT 0"),
        ("closed_skipped", "INTEGER NOT NULL DEFAULT 0"),
        ("max_results", "INTEGER"),
        ("more_available", "BOOLEAN NOT NULL DEFAULT false"),
        ("provider", "VARCHAR(50)"),
    ],
}


def upgrade() -> None:
    for table, columns in COLUMNS.items():
        for name, definition in columns:
            op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {name} {definition};")


def downgrade() -> None:
    for table, columns in COLUMNS.items():
        for name, _ in reversed(columns):
            op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {name};")
