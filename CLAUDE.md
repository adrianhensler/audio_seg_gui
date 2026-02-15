# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Full-stack web app for AI-powered audio separation, generation, mixing, and transcription. FastAPI backend + Celery workers + PostgreSQL + Redis + vanilla JS frontend. SAM Audio runs on Modal serverless GPUs (separate deployment).

## Build & Run Commands

```bash
# Production (Docker)
docker compose up -d                                    # All services
docker compose build && docker compose up -d            # Rebuild after backend code changes
docker compose logs celery-worker                       # Monitor background tasks

# Local development
docker compose up postgres redis -d                     # DB services only
cd backend && source ../venv/bin/activate
uvicorn app.main:app --reload --port 8000               # API + frontend
celery -A app.tasks.celery_app worker --loglevel=info   # Worker (separate terminal)

# Modal SAM Audio (separate deployment)
modal deploy modal_endpoint/sam_audio_app.py
modal app stop sam-audio-endpoint                       # Kill old containers before redeploy

# Tests (requires deployed Modal endpoint)
python test_modal.py
```

## Architecture

### Service Boundaries
- **FastAPI** (async, asyncpg) serves API + static frontend via `app.mount("/", StaticFiles(...))`
- **Celery workers** (sync, psycopg2) run background tasks — the async/sync boundary is bridged by `_run_async()` in `tasks/separation.py` and DB URL swap: `.replace("+asyncpg", "+psycopg2")`
- **Modal endpoint** is independently deployed — backend calls it via HTTP, sending audio as base64 data URIs (not Replicate upload URLs which need auth)

### Static File Mount Must Be Last
`app.mount("/")` in `main.py` catches all unmatched routes. It MUST come after all API router includes or it shadows them. API routes use explicit sub-paths (`/list`, `/start`, `/create`) instead of `"/"` to avoid conflicts.

### Job Lifecycle
1. Route creates Job record in DB with `status="pending"` BEFORE queuing Celery task
2. Task updates: `pending` → `processing` (10%) → milestone updates (20-80%) → `completed`/`failed` (100%)
3. Frontend gets updates via WebSocket polling (DB polled every 3s) + fallback HTTP polling
4. WebSocket sends terminal states only once per connection (prevents toast spam)

### Celery Task Registration
New task modules must be added to the `include=[]` list in `tasks/celery_app.py` or they won't register. Verify registration by checking `[tasks]` section in worker startup logs.

## Critical Patterns

### Auth
- **bcrypt directly** — NOT passlib (broken with bcrypt >= 4.1)
- JWT via `Authorization: Bearer` header, BUT audio download uses `?token=` query param (for `<audio src>` elements)

### Replicate API
- Initial request uses `Prefer: wait=60` header, then polls every 5s
- Supports both `owner/model` and version hash formats
- File upload with fallback to base64 data URI

### SAM Audio (Modal)
- **GPU**: A100-80GB, 48GB container RAM — minimum for float32 model
- **Weights baked into image** via `run_function(download_model)` — no runtime HF downloads (`HF_HUB_OFFLINE=1`)
- **`span_predictor=None`** in `from_pretrained()` — skips unused model component
- **Cannot use `.half()` or `torch_dtype=float16`** — weight_norm layers break. Use `torch.autocast("cuda", dtype=torch.float16)` during inference instead
- **Tensor shapes vary**: `result.target[0]` may be 1D `(samples,)` or 2D `(channels, samples)` — always normalize with `unsqueeze(0)` if `ndim==1`
- **Audio chunking**: files >45s split into 30s chunks with 5s overlap + linear crossfade. Span mode skips non-overlapping chunks entirely
- **`scaledown_window=900`**: old containers persist 15 min after redeploy. Use `modal app stop` first
- **Modal 303 redirects**: httpx client MUST use `follow_redirects=True`

### Frontend Status Messages
`JOB_STATUS_MESSAGES` in `app.js` maps `(job_type, engine, progress_percent)` → human-readable messages. This is frontend-only — no backend status_message field. SAM Audio at 30% shows cold start warning with pulsing CSS animation.

## Environment Variables

`SECRET_KEY`, `REPLICATE_API_TOKEN`, `MODAL_SAM_AUDIO_URL` (base workspace URL), `DATABASE_URL` (asyncpg dialect), `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND`, `STORAGE_PATH`, `MAX_UPLOAD_SIZE_MB`

## Database

SQLAlchemy 2.0 Mapped syntax. Tables: `users`, `audio_files` (file_type: upload/stem/generated/mixed), `file_tags` (many-to-many), `jobs` (tracks celery_task_id, replicate_prediction_id, progress_percent, input/output JSON), `sessions`. Migrations via `Base.metadata.create_all()` in `entrypoint.sh` (not Alembic at runtime).

## File Storage

- `/storage/uploads/` — user uploads
- `/storage/separated/` — stems (`{job_id}_{stem_name}.{ext}`)
- `/storage/generated/` — TTS and Stable Audio output
- `/storage/mixed/` — mixer output
