# Google Maps Competitor Intelligence & Studio

An AI-native SaaS platform for scouting, scraping, analyzing, and outperforming local business competitors on Google Maps.

---

## ⚡ Quick Start: Running the Project Locally

You will need **Python 3.11+**, **Node.js 20.19+**, **PostgreSQL with pgvector** and **Redis**.

### 1. Start the Backend (Terminal 1)

#### On Windows (PowerShell):
```powershell
# From the project root
.\venv\Scripts\activate
$env:APP_ENV="development"
$env:PYTHONPATH="backend"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

#### On macOS / Linux (Bash):
```bash
# From the project root
source venv/bin/activate
export APP_ENV="development"
export PYTHONPATH="backend"
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

> The API will be live at: **`http://127.0.0.1:8000`**  
> Interactive API Docs (Swagger): **`http://127.0.0.1:8000/docs`**

Before the first start, create the tables with `alembic upgrade head` in `backend/`.

Collections, analysis and drafts run in a **worker**, which needs its own terminal with the same environment:

```bash
arq app.workers.main.WorkerSettings
```

---

### 2. Start the Frontend (Terminal 3)

```bash
# Navigate to frontend
cd frontend

# Install dependencies (first time only)
npm install

# Start Vite development server
npm run dev
```

> The Web App will be live at: **`http://127.0.0.1:5173`**  
> (Vite automatically proxies `/api/*` requests to port `8000`).

---

### 3. Sign in

Register an account on the login page. To offer a demo account instead, set `ENABLE_DEMO_LOGIN=true`
and choose your own `DEMO_ADMIN_PASSWORD` in the environment. Never write a password into this file.

---

## 🚀 Running with Docker Compose (Full Stack)

To run the entire stack (PostgreSQL + pgvector, Redis, API, and background workers):

```bash
docker-compose up --build
```

---

## 🧭 How it works

1. **Discovery** searches the official Google Places API (New) around a location and checks distance, duplicates and closed businesses.
2. **Competitors** are chosen from the results or added by Google Maps link. One business can be marked as your own.
3. **Collection** reads the public updates of the chosen businesses, one at a time. A blocked or unreadable page is reported as a failure, never as "no posts". Without signing in, Google often shows only the latest post of a business; that post is kept and the result is marked as partial. Posts you copied yourself can be added by hand; only your workspace sees them. Runs can be paused, resumed and cancelled, and continue after a crash.
4. **Intelligence** compares the share of posts per topic, so a busy competitor does not distort the picture. When a business has fewer than three analysed posts, numbers of posts are shown instead of percentages, and no posting rate is given for businesses that were only partly visible. Reports must cite collected posts or reviews. Statements without a valid source are removed.
5. **Content** drafts use these findings. Prices, discounts and promises you did not provide are pointed out before you publish.

### Limits worth knowing

- Google offers no official way to read the updates of businesses you do not manage. Collection opens public Maps pages in a browser, which Google's terms restrict and which Google can block at any time. Set `POST_SOURCE=none` to switch it off.
- Reviews are off by default. `REVIEW_SOURCE=google_places` uses the official API, which returns at most five reviews per business and is billed. Check Google's storage rules first.
- Views, clicks and sales of competitors are not available, so the app never estimates them.

### Replacing a data source

| Data | Setting | Interface |
| --- | --- | --- |
| Businesses | `DISCOVERY_PROVIDER` | `backend/app/providers/discovery/` |
| Posts | `POST_SOURCE` | `backend/app/scraper/base.py`, `factory.py` |
| Reviews | `REVIEW_SOURCE` | `backend/app/providers/reviews/` |
| AI text | `AI_PROVIDER` | `backend/app/providers/ai/` |
| Embeddings | `EMBEDDING_PROVIDER` | `backend/app/providers/embedding/` |

---

## 🛠️ Testing & Verification

```bash
cd backend
python -m pytest tests                       # integration tests are skipped without the variables below
```

The integration tests **empty their database**, so give them one of their own. Only servers on this machine are accepted:

```bash
TEST_DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/itest \
TEST_REDIS_URL=redis://localhost:6379/1 python -m pytest tests/integration
```

`tests/integration/test_browser_journey.py` drives the interface in Chromium against the real API, worker, database and queue. It needs Node and `npm ci` in `frontend/`. Only the answers of Google and Gemini are canned.

Build the production frontend bundle:

```bash
cd frontend
npm run build
```

---

## 📁 Environment variables

`.env.example` lists the variables you are most likely to set. These have no usable default:

| Variable | Needed for |
| --- | --- |
| `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY` | Starting the app |
| `GOOGLE_PLACES_API_KEY` | Discovery (enable "Places API (New)" and billing) |
| `GEMINI_API_KEY` | Post analysis, reports, drafts and similar posts |
| `CORS_ORIGINS` | Production, when the frontend has its own address |
