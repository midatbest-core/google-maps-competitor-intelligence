-- Prepares the database for the release before PR 1 (revision f5a6b7c8d9e0).
-- Run it before that release is deployed again. See "Going back" in deployment.md.
-- The added columns stay: the old release ignores them and nothing is lost.
BEGIN;
-- The old release would show these private posts to every workspace, so they are set aside.
CREATE TABLE posts_added_by_hand AS SELECT * FROM posts WHERE workspace_id IS NOT NULL;
DELETE FROM posts WHERE workspace_id IS NOT NULL;
UPDATE alembic_version SET version_num = 'f5a6b7c8d9e0' WHERE version_num = 'c9d0e1f2a3b4';
COMMIT;
