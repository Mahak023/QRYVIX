# QRYVIX — Deployment Guide

QRYVIX uses a **split architecture** designed specifically for reliability and persistence:
- **Frontend (`web/`):** Next.js 15 + React 19 + Tailwind CSS deployed on **Vercel**.
- **Backend (`src/qryvix/api.py`):** FastAPI + DuckDB + LangGraph + SQLite Auth/Chat Store deployed on a **persistent container platform** (**Render** or **Railway** via Docker).

> **Why not Vercel Serverless Functions for the backend?**
> DuckDB analytical warehouses, LangGraph SQLite checkpointers, and user-isolated conversation/auth SQLite databases require **persistent writable disk storage** and predictable long-lived memory. Serverless ephemeral filesystems reset on cold starts and would lose user accounts and chat history.

---

## Option A — Local Full-Stack with Docker Compose

```bash
# 1. Copy environment template and optionally add GROQ_API_KEY
cp .env.example .env

# 2. Generate a strong JWT secret
python -c "import secrets; print(secrets.token_urlsafe(48))"

# 3. Start FastAPI backend + Next.js frontend with persistent volume
docker compose -f deploy/docker-compose.yml up --build
```

- Frontend: `http://localhost:3000`
- FastAPI OpenAPI docs: `http://localhost:8000/docs`
- Health check: `http://localhost:8000/api/v1/health`

---

## Option B — Public Deployment (Render Backend + Vercel Frontend)

### Step 1: Deploy FastAPI Backend on Render
1. Push this repository to GitHub.
2. In Render, click **New → Web Service** and select this repository:
   - **Runtime:** Docker
   - **Dockerfile Path:** `./deploy/Dockerfile`
   - **Docker Build Context Directory:** `.`
   - **Health Check Path:** `/api/v1/health`
   - **Persistent Disk:** Mount **1 GB** at `/app/data/runtime` (stores `auth.db`, `datasets.db`, `conversations.db`, `agent_memory.db`, and isolated `dataset.duckdb` workspaces).
   - *(Note: Render only auto-detects Blueprint `render.yaml` at repo root; [render.yaml](../deploy/render.yaml) is kept in `deploy/` as a reference spec so root stays uncluttered.)*
3. Set environment variables in Render Dashboard:
   - `QRYVIX_ENV=production`
   - `QRYVIX_LLM_MODE=auto`
   - `QRYVIX_LOG_FORMAT=json`
   - `QRYVIX_JWT_SECRET`: strong random secret (`python -c "import secrets; print(secrets.token_urlsafe(48))"`)
   - `GROQ_API_KEY`: your Groq API key (leave empty for deterministic offline mode)
   - `QRYVIX_CORS_ORIGINS`: your Vercel production URL (e.g., `https://qryvix-bi.vercel.app`)
   - `QRYVIX_STATE_DIR=/app/data/runtime`
   - `QRYVIX_AUTH_DB_PATH=/app/data/runtime/auth.db`
   - `QRYVIX_MAX_DATASETS_PER_USER=20` *(optional upload cap)*
   - `QRYVIX_MAX_USER_STORAGE_MB=200` *(optional per-user storage cap)*
4. Verify deployment:
   ```bash
   curl https://<your-render-url>/api/v1/health
   curl https://<your-render-url>/api/v1/readiness
   ```

*(Alternative: [railway.json](../deploy/railway.json) is also included if you prefer Railway — mount a persistent volume at `/app/data/runtime` and set the same environment variables.)*

### Step 2: Deploy Next.js Frontend on Vercel
1. In Vercel, click **Add New → Project** and import your GitHub repository.
2. Configure:
   - **Root Directory:** `web`
   - **Framework Preset:** Next.js
   - **Environment Variables:**
     - `NEXT_PUBLIC_API_URL=https://<your-render-url>`
     - `NEXT_PUBLIC_SITE_URL=https://<your-app>.vercel.app`
3. Click **Deploy**.
4. Copy the resulting `https://<your-app>.vercel.app` URL back into Render's `QRYVIX_CORS_ORIGINS` environment variable and redeploy the backend once so CORS allows requests strictly from your frontend domain.

### Step 3: Post-Deployment Smoke Checks
1. Visit `https://<your-app>.vercel.app` on desktop and mobile.
2. Confirm real KPI cards load (`5,508` delivered orders).
3. Click **Start Session → Start Isolated Guest Demo**.
4. Ask: `"Why did revenue drop in June compared to May?"` and verify `275,727.93 → 254,356.02` plus SQL Inspector.
5. Ask: `"DROP TABLE orders"` and verify **Blocked by SQL Guard** badge appears.
6. Confirm **Executive Overview** charts and **Data Quality** panel render cleanly.
