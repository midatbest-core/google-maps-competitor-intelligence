# Deployment Guide

This guide explains how to deploy the Google Maps Competitor Intelligence Tool into a production environment.

## Architecture Topology

The application is composed of 4 main services:
1. **Frontend**: React SPA built with Vite (serves static assets).
2. **API Backend**: FastAPI application serving REST endpoints.
3. **Database**: PostgreSQL (requires `pgvector` extension) for relational data and embeddings.
4. **Queue/Worker**: Redis + ARQ for background scraping, intelligence analysis, and content generation.

## Prerequisites
- Docker & Docker Compose
- Or: Node.js 18+, Python 3.11+, PostgreSQL 15+ with pgvector, Redis 7+

## Environment Variables

Copy `.env.example` to `.env` and fill in the production values:

```env
APP_ENV=production
LOG_LEVEL=INFO
DATABASE_URL=postgresql://user:password@db:5432/comp_intel
# Local Redis uses redis://. Upstash must use its TLS rediss:// connection URL.
REDIS_URL=rediss://default:password@your-upstash-host:6379/0

# Storage
LOCAL_STORAGE_DIR=/app/media

# AI Providers
AI_PROVIDER=gemini
GEMINI_API_KEY=your_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_TIMEOUT_SECONDS=30
EMBEDDING_PROVIDER=auto
GOOGLE_PLACES_API_KEY=your_google_places_api_key_here
GOOGLE_PLACES_TIMEOUT_SECONDS=20
GOOGLE_PLACES_MAX_SEARCH_PAGES=3

# Data sources
POST_SOURCE=google_maps_browser
REVIEW_SOURCE=none

# Security
SECRET_KEY=generate_a_secure_random_key
CORS_ORIGINS=["https://your-frontend-domain.com"]
```

## Running via Docker Compose

```bash
docker compose up -d --build
```

This will spin up:
- `db`: PostgreSQL with pgvector.
- `redis`: Redis server.
- `api`: Uvicorn serving FastAPI on port 8000.
- `worker`: ARQ worker running scheduled tasks and background jobs.

## Migrations

Before the application is fully usable, run the database migrations:

```bash
docker compose exec api alembic upgrade head
```

## Frontend Deployment

Build the frontend static assets:

```bash
cd frontend
npm install
npm run build
```

Serve the contents of the `frontend/dist` folder using a CDN, Nginx, or any static file host. Ensure `VITE_API_URL` is configured to point to your deployed FastAPI backend during build.

## Upgrading to this version

- The API migrates the database when it starts. The worker waits for that, so both can be deployed together. The migrations only add columns and an index.
- Earlier versions stored placeholder embeddings. They are ignored now. Use "Analyse now" on the Posts page or `POST /projects/{id}/analysis` for posts that were never analysed.
- `AI_PROVIDER=openai` was never implemented and has been removed.
- Keep one worker unless you need more. A worker opens one browser at a time and runs up to five jobs.

## Going back to the version before

Render's rollback alone does not work: the older release stops at start with "Can't locate revision", because it does not know the newer database. Render then keeps the current version running.

1. Turn off Auto-Deploy for the API, the worker and the website, and suspend the worker.
2. Back up the database.
3. Run [`rollback.sql`](rollback.sql) in the database console. It keeps all collected data and sets posts added by hand aside in `posts_added_by_hand`.
4. Roll back the API, the worker and the website to the older release, then resume the worker.

Do not use `alembic downgrade` for this. It also works, but deletes the added columns and the posts added by hand.

To return later, deploy the newer release again. Its migrations accept the columns that are already there. Then restore the posts with `INSERT INTO posts SELECT * FROM posts_added_by_hand; DROP TABLE posts_added_by_hand;` and analyse them again.

## Checks on GitHub

`.github/workflows/checks.yml` runs all tests against PostgreSQL and Redis, builds the image and starts it with Docker Compose. It uses no real keys and cannot reach Google. In Render, set Auto-Deploy to "After CI checks pass" so that a failing version is not deployed.

## Scalability notes
- **Storage**: images are not downloaded. The interface shows them from Google's addresses, so no persistent disk is needed. Files saved by earlier versions stay where they are.
- **Collection**: more workers mean more requests to Google Maps and more blocks. When Google asks for verification or limits requests, the run pauses and can be resumed later. Do not try to get around such blocks.
