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

## Code Quality Improvements (Planned)

### 1. Structured Logging with Request IDs

**Problem:** Logs are simple strings with no way to trace requests through async API → Celery → completion.

**Solution:** Create `backend/app/utils/logging.py` with:
- JSON formatter: `{"time": "...", "level": "...", "request_id": "...", "user_id": "...", "message": "..."}`
- ContextVar-based request_id tracking (thread-safe for async)
- Middleware to inject UUID per request, add X-Request-ID header
- Celery tasks set `request_id_ctx.set(f"job-{job_id}")` for correlation

**Implementation:**
```python
# backend/app/utils/logging.py
import logging
import uuid
from contextvars import ContextVar

request_id_ctx: ContextVar[str] = ContextVar('request_id', default=None)
user_id_ctx: ContextVar[str] = ContextVar('user_id', default=None)

class RequestIdFilter(logging.Filter):
    def filter(self, record):
        record.request_id = request_id_ctx.get() or "no-request"
        record.user_id = user_id_ctx.get() or "no-user"
        return True

def setup_logging():
    handler = logging.StreamHandler()
    formatter = logging.Formatter(
        '{"time": "%(asctime)s", "level": "%(levelname)s", "request_id": "%(request_id)s", '
        '"user_id": "%(user_id)s", "module": "%(name)s", "message": "%(message)s"}'
    )
    handler.setFormatter(formatter)
    handler.addFilter(RequestIdFilter())
    logging.root.addHandler(handler)

# In main.py:
@app.middleware("http")
async def add_request_id(request: Request, call_next):
    req_id = str(uuid.uuid4())
    request_id_ctx.set(req_id)
    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response

# In Celery tasks:
request_id_ctx.set(f"job-{job_id}")
```

**Result:** Searchable logs - `grep request_id=abc123` traces full lifecycle

### 2. Refactor Shared Utilities

**Problem:** `_run_async()`, `_update_job()`, DB URL swap duplicated across separation.py, transcription.py, generation.py (~100 lines).

**Solution:** Create `backend/app/tasks/common.py`:
```python
import asyncio
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Shared sync engine for Celery tasks
SYNC_DATABASE_URL = settings.DATABASE_URL.replace("+asyncpg", "+psycopg2")
sync_engine = create_engine(SYNC_DATABASE_URL, echo=settings.DEBUG)
SyncSessionLocal = sessionmaker(bind=sync_engine)

def run_async(coro):
    """Execute async coroutine in sync context"""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()

def update_job(job_id: int, **updates):
    """Update job record with any fields"""
    from app.models.job import Job
    with SyncSessionLocal() as session:
        job = session.query(Job).filter(Job.id == job_id).first()
        if not job:
            raise ValueError(f"Job {job_id} not found")
        for key, value in updates.items():
            if hasattr(job, key):
                setattr(job, key, value)
        session.commit()
        session.refresh(job)
        return job
```

**Files to change:** All task files import from `tasks.common`
**Result:** ~100 lines removed, single source of truth

### 3. Sanitize Error Messages

**Problem:** Tasks send `error_message=str(e)` to users, exposing API keys (`r8_...`), paths, stack traces.

**Solution:** Create `backend/app/utils/errors.py`:
```python
import re

def sanitize_error(e: Exception) -> str:
    """Convert exception to safe user-facing message"""
    error_str = str(e)

    # Redact API keys (r8_..., sk_..., etc.)
    error_str = re.sub(r'\b(r8|sk|pk)_[a-zA-Z0-9]{20,}', '[REDACTED]', error_str)

    # Redact file paths
    error_str = re.sub(r'/home/\w+/[^\s]+', '[PATH]', error_str)

    # Map known exceptions
    friendly_messages = {
        "HTTPError: 401": "Authentication failed. Check API credentials.",
        "HTTPError: 429": "Rate limit exceeded. Try again later.",
        "HTTPError: 500": "External service error. Try again.",
        "TimeoutError": "Request timed out.",
        "ConnectionError": "Could not connect to service.",
    }

    for pattern, message in friendly_messages.items():
        if pattern in error_str:
            return message

    return "An error occurred. Please try again."
```

**Update tasks:**
```python
from app.utils.errors import sanitize_error

except Exception as e:
    logger.exception("Job %d failed", job_id, extra={"error": str(e)})
    update_job(job_id, status="failed", error_message=sanitize_error(e))
```

**Result:** Users see "Authentication failed", admins see full details in logs only

### 4. Fix File Upload Memory Issue

**Problem:** `content = await file.read()` loads 100MB into RAM before size check. Multiple uploads = OOM.

**Solution:** Stream to disk with size enforcement:
```python
import aiofiles

async def save_upload_streaming(file: UploadFile, dest_path: str, max_size_mb: int) -> int:
    """Stream upload to disk with size limit. Returns bytes written."""
    max_bytes = max_size_mb * 1024 * 1024
    total_bytes = 0

    async with aiofiles.open(dest_path, "wb") as f:
        while chunk := await file.read(8192):  # 8KB chunks
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                await f.close()
                os.remove(dest_path)
                raise HTTPException(413, f"File exceeds {max_size_mb}MB")
            await f.write(chunk)

    return total_bytes

# In upload endpoint:
file_size = await save_upload_streaming(file, file_path, settings.MAX_UPLOAD_SIZE_MB)
```

**Result:** Memory stays flat (~8KB) regardless of file size

### 5. Optimize Database Queries

**Problem:** N+1 query in mixer - fetches each file individually:
```python
for item in params["files"]:
    path = _get_file_path(item["file_id"])  # Separate query!
```

**Solution:** Batch fetch:
```python
def _get_file_paths(file_ids: list[int], user_id: int) -> dict[int, str]:
    with SyncSessionLocal() as session:
        files = session.query(AudioFile).filter(
            AudioFile.id.in_(file_ids),
            AudioFile.user_id == user_id
        ).all()
        return {f.id: f.file_path for f in files}

# In task:
file_ids = [item["file_id"] for item in params["files"]]
file_paths = _get_file_paths(file_ids, params["user_id"])
```

**Add indexes:**
```python
# In models/file.py:
__table_args__ = (
    Index('idx_user_file_type', 'user_id', 'file_type'),
)

# In models/job.py:
__table_args__ = (
    Index('idx_user_status', 'user_id', 'status'),
)
```

**Result:** Mixer queries O(n)→O(1), search 10-100x faster

### Summary

| Improvement | Files | LOC | Impact |
|-------------|-------|-----|--------|
| Structured logging | utils/logging.py, main.py | +80 | Debuggability +++ |
| Shared utilities | tasks/common.py, all tasks | -100, +50 | Maintainability +++ |
| Sanitize errors | utils/errors.py, all tasks | +60 | Security ++, UX ++ |
| Streaming upload | upload.py | ~30 | Memory -80% |
| Query optimization | mixing.py, models | ~40 | DB load -50%+ |
| **Total** | 6-8 files | ~260 lines | Foundation for scaling |
