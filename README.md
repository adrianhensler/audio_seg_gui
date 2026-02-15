# Audio Segmentation Web GUI

A full-stack web application for AI-powered audio separation, generation, mixing, and transcription. Built with FastAPI, Celery, PostgreSQL, Redis, and vanilla JavaScript.

![Audio Segmentation GUI Screenshot](screenshot.png)

## Features

### Audio Separation
- **Demucs (Replicate)** — Extract 4 stems: vocals, bass, drums, other
- **SAM Audio (Modal)** — Meta's Segment Anything in Audio with three modes:
  - **Stems** — Fixed 4-stem separation (like Demucs, higher quality)
  - **Text prompting** — Describe what to extract (e.g., "acoustic guitar", "dog barking")
  - **Span prompting** — Mark a time range as reference, extract that sound throughout
  - Automatic chunking for long audio files (>45s) with crossfade to avoid OOM

### Audio Generation
- **Text-to-Speech** — MiniMax TTS on Replicate with voice/emotion control
- **Stable Audio** — Generate music from text prompts via Replicate

### Audio Mixing
- Multi-track mixer with independent volume controls
- ffmpeg-based mixing with configurable output duration

### Speech-to-Text
- **Whisper** — OpenAI's speech recognition via Replicate
- Auto-detected or manual language selection
- Output formats: plain text, SRT, VTT

### File Management
- User authentication with JWT
- Upload & organize audio files
- Tag files for categorization
- Search and filter by file type
- Audio preview with in-browser playback

### Job Queue & Monitoring
- Background processing with Celery
- Real-time job progress via WebSocket
- Inline progress cards with status messages in the current view
- Button loading states with spinner while jobs are running
- Cold start awareness for SAM Audio (pulsing progress bar)
- Job history with cancel/retry
- Session management for organizing projects

## Tech Stack

### Backend
- **FastAPI** — Async API framework
- **SQLAlchemy 2.0** — Async ORM with PostgreSQL
- **Celery + Redis** — Background task queue
- **bcrypt** — Password hashing (direct, not passlib)
- **python-jose** — JWT token generation
- **httpx** — Async HTTP client for Replicate/Modal APIs

### Frontend
- **Vanilla JavaScript** — No framework dependencies
- **WebSockets** — Real-time job updates
- Dark theme with CSS custom properties

### Infrastructure
- **PostgreSQL 15** — Database
- **Redis 7** — Celery broker and cache
- **Docker Compose** — Multi-container orchestration
- **Cloudflare Tunnels + Caddy** — Reverse proxy setup

### AI Services
- **Replicate API** — Demucs, Stable Audio, TTS, Whisper
- **Modal** — Serverless GPU for SAM Audio (scale-to-zero)

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      Cloudflare Tunnel                       │
│                   (audio.hensler.work)                       │
└──────────────────────────┬──────────────────────────────────┘
                           │
                           ▼
                    ┌──────────────┐
                    │     Caddy    │
                    │  Reverse Proxy│
                    └──────┬───────┘
                           │
         ┌─────────────────┼─────────────────┐
         │                 │                 │
         ▼                 ▼                 ▼
┌─────────────────┐ ┌─────────────┐ ┌──────────────┐
│  FastAPI Backend│ │   Frontend  │ │  WebSocket   │
│   (uvicorn)     │ │ (static)    │ │  Endpoint    │
└────────┬────────┘ └─────────────┘ └──────────────┘
         │
         ├─────► PostgreSQL (metadata, jobs, users)
         ├─────► Redis (Celery broker, cache)
         │
         ▼
┌─────────────────┐
│ Celery Workers  │ ───► Replicate API (Demucs, TTS, Whisper, etc.)
│                 │ ───► Modal GPU (SAM Audio)
│  4 task queues: │ ───► ffmpeg (mixing)
│  - separation   │ ───► Local storage (/storage)
│  - generation   │
│  - mixing       │
│  - transcription│
└─────────────────┘
```

## Setup

### Prerequisites
- Docker & Docker Compose
- Replicate API token ([replicate.com](https://replicate.com))
- Modal account (optional, for SAM Audio) ([modal.com](https://modal.com))

### Quick Start

1. **Clone the repository**
   ```bash
   git clone https://github.com/adrianhensler/audio_seg_gui.git
   cd audio_seg_gui
   ```

2. **Configure environment**
   ```bash
   cp .env.example .env
   # Edit .env and set:
   # - REPLICATE_API_TOKEN=your-replicate-token
   # - SECRET_KEY=generate-a-random-secret
   # - MODAL_SAM_AUDIO_URL=https://your-workspace (optional)
   ```

3. **Start services**
   ```bash
   docker compose up -d
   ```

4. **Access the app**
   - Local: http://localhost:8000
   - API docs: http://localhost:8000/api/docs

### Modal SAM Audio Setup (Optional)

SAM Audio runs on Modal's serverless GPU infrastructure (A100-80GB, scales to $0 when idle).

1. **Install Modal CLI**
   ```bash
   pip install modal
   modal setup  # Authenticate with your Modal account
   ```

2. **Create HuggingFace secret**
   ```bash
   modal secret create huggingface-token HF_TOKEN=your-hf-token
   ```
   Get a token at https://huggingface.co/settings/tokens (read access is sufficient).

3. **Deploy the endpoint**
   ```bash
   modal deploy modal_endpoint/sam_audio_app.py
   ```
   This creates 4 endpoints:
   - `https://{workspace}--separate-stems.modal.run`
   - `https://{workspace}--separate-text.modal.run`
   - `https://{workspace}--separate-span.modal.run`
   - `https://{workspace}--health.modal.run`

4. **Configure backend**
   ```bash
   # In .env, set:
   MODAL_SAM_AUDIO_URL=https://your-workspace

   # Restart:
   docker compose up -d
   ```

   The SAM Audio option will now appear in the separation UI.

## API Endpoints

### Authentication
- `POST /api/v1/auth/register` — Create account
- `POST /api/v1/auth/login` — Login (returns JWT)
- `GET /api/v1/auth/me` — Get current user

### Upload
- `POST /api/v1/upload/file` — Upload audio file

### Separation
- `POST /api/v1/separation/start` — Start separation job
  - `engine`: `"demucs"` or `"sam_audio"`
  - `mode`: `"stems"`, `"text"`, or `"span"` (SAM Audio only)
  - `text_prompt`: string (text mode)
  - `span_start`, `span_end`: floats (span mode)
- `GET /api/v1/separation/{job_id}` — Get job status
- `GET /api/v1/separation/config` — Get available engines

### Generation
- `POST /api/v1/generation/tts` — Text-to-speech
- `POST /api/v1/generation/stable-audio` — Generate music from text

### Transcription
- `POST /api/v1/transcription/start` — Transcribe audio to text

### Mixing
- `POST /api/v1/mixing/start` — Mix multiple audio files

### Library
- `GET /api/v1/library/files` — List files (with search/filter)
- `GET /api/v1/library/files/{id}` — Get file metadata
- `GET /api/v1/library/files/{id}/download` — Download file
- `DELETE /api/v1/library/files/{id}` — Delete file
- `POST /api/v1/library/tags` — Create tag
- `GET /api/v1/library/tags` — List tags

### Jobs
- `GET /api/v1/jobs/list` — List jobs
- `GET /api/v1/jobs/{id}` — Get job details
- `POST /api/v1/jobs/{id}/cancel` — Cancel job

### WebSocket
- `WS /ws/jobs?token=...` — Real-time job updates

## File Structure

```
audio_seg_gui/
├── backend/
│   ├── app/
│   │   ├── api/routes/      # FastAPI routes
│   │   ├── models/          # SQLAlchemy models
│   │   ├── schemas/         # Pydantic schemas
│   │   ├── services/        # Business logic (Replicate, SAM Audio, etc.)
│   │   ├── tasks/           # Celery background tasks
│   │   ├── utils/           # Security, helpers
│   │   ├── config.py        # Settings (Pydantic)
│   │   ├── database.py      # SQLAlchemy setup
│   │   └── main.py          # FastAPI app
│   ├── alembic/             # Database migrations
│   ├── Dockerfile
│   ├── entrypoint.sh
│   └── requirements.txt
├── frontend/
│   ├── css/main.css         # Dark theme styles
│   ├── js/
│   │   ├── api.js           # API client with JWT
│   │   └── app.js           # Main app logic
│   ├── index.html           # SPA
│   └── login.html           # Auth page
├── modal_endpoint/
│   ├── sam_audio_app.py     # Modal serverless endpoint
│   └── requirements.txt
├── storage/                 # File storage (Docker volume)
│   ├── uploads/
│   ├── generated/
│   ├── mixed/
│   └── separated/
├── docker-compose.yml
├── .env.example
└── README.md
```

## Development

### Local Development (without Docker)

1. **Start PostgreSQL and Redis**
   ```bash
   docker compose up postgres redis -d
   ```

2. **Install Python dependencies**
   ```bash
   cd backend
   python -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

3. **Create `.env` in `backend/`**
   ```bash
   DATABASE_URL=postgresql+asyncpg://audio_seg:changeme@localhost:5432/audio_seg
   REDIS_URL=redis://localhost:6379/0
   CELERY_BROKER_URL=redis://localhost:6379/0
   CELERY_RESULT_BACKEND=redis://localhost:6379/0
   SECRET_KEY=dev-secret-key
   REPLICATE_API_TOKEN=your-token
   STORAGE_PATH=../storage
   ```

4. **Run database migrations**
   ```bash
   # Auto-created via entrypoint.sh, or manually:
   alembic upgrade head
   ```

5. **Start backend**
   ```bash
   uvicorn app.main:app --reload --port 8000
   ```

6. **Start Celery worker**
   ```bash
   celery -A app.tasks.celery_app worker --loglevel=info
   ```

7. **Access app**
   - Frontend: http://localhost:8000
   - API docs: http://localhost:8000/api/docs

### Key Design Patterns

- **Async all the way** — FastAPI routes use `async`/`await`, SQLAlchemy uses asyncpg
- **Sync Celery tasks** — Tasks use `psycopg2` (sync) for DB access
- **JWT auth** — Token in `Authorization: Bearer ...` or `?token=` query param (for `<audio>` elements)
- **Replicate polling** — Uses `Prefer: wait=60` header, then polls every 5s
- **Modal redirects** — httpx client has `follow_redirects=True` for 303 responses
- **Static file mount last** — `app.mount("/")` must be after all API routes

## Cost Optimization

- **SAM Audio on Modal** — Free $30/month credit, A100-80GB at ~$3.00/hr, scales to $0 when idle
- **Replicate** — Pay per prediction (~$0.004-0.02 each depending on model)
- **PostgreSQL/Redis** — Self-hosted via Docker (no cost beyond VPS)

For a demo with a few requests per day, monthly costs are typically under $5 (Replicate) + $0 (Modal free tier).

## Security Notes

- Database and Redis are on internal Docker network only (not exposed to public)
- JWT tokens expire after 24 hours
- Passwords hashed with bcrypt (rounds=12)
- User file isolation enforced at DB query level
- CORS configured for production use (currently wide-open for dev)

## Reverse Proxy Configuration

When deploying behind a reverse proxy (Caddy, nginx, Traefik), specific configuration is required for proper audio streaming and WebSocket support.

### Caddy

**Critical:** Disable HTTP/3 (QUIC) to prevent `ERR_QUIC_PROTOCOL_ERROR` with audio streaming.

See `Caddyfile.example` for a complete working configuration. Key requirements:

```caddyfile
audio.example.com {
    # Disable HTTP/3 - causes issues with large file streaming
    protocols h1 h2

    # Disable compression for audio files (already compressed)
    encode {
        match {
            not path /api/v1/library/files/*/download
            not path *.mp3 *.wav *.flac *.ogg *.m4a
        }
        zstd gzip
    }

    # WebSocket support for job updates
    @websocket {
        path /ws/*
        header Connection *Upgrade*
        header Upgrade websocket
    }
    reverse_proxy @websocket backend:8000

    # All requests to backend with streaming support
    reverse_proxy backend:8000 {
        flush_interval -1  # Don't buffer large file responses
    }
}
```

### nginx

```nginx
server {
    listen 80;
    server_name audio.example.com;

    # Disable buffering for audio downloads
    proxy_buffering off;
    proxy_request_buffering off;

    # WebSocket support
    location /ws/ {
        proxy_pass http://backend:8000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
    }

    # Audio downloads - no compression
    location ~ ^/api/v1/library/files/.*/download {
        proxy_pass http://backend:8000;
        gzip off;
    }

    # All other requests
    location / {
        proxy_pass http://backend:8000;
        proxy_set_header Host $host;
    }
}
```

## Troubleshooting

### Jobs stuck in "pending"
- Check Celery worker logs: `docker compose logs celery-worker`
- Verify Redis is running: `docker compose ps redis`
- Check task registration: look for `[tasks]` section in Celery startup logs

### SAM Audio 303 errors
- Fixed in latest version — ensure `httpx.AsyncClient(follow_redirects=True)` in `sam_audio.py`

### Audio playback 401 errors
- Download endpoint requires auth token in URL: `?token=...`
- Check browser console for failed requests

### Whisper 404 errors
- Use version hash, not model path: `WHISPER_VERSION` not `WHISPER_MODEL`

### Audio streaming errors (ERR_QUIC_PROTOCOL_ERROR)
- Disable HTTP/3 in your reverse proxy (see Reverse Proxy Configuration section)
- For Caddy, add `protocols h1 h2` to force HTTP/1.1 and HTTP/2 only
- Ensure audio files are not compressed by the proxy (they're already compressed)

## License

MIT

## Acknowledgments

- Built with [FastAPI](https://fastapi.tiangolo.com)
- Audio separation via [Replicate](https://replicate.com) and [Modal](https://modal.com)
- SAM Audio by [Meta Research](https://ai.meta.com/sam2/)
- Whisper by [OpenAI](https://github.com/openai/whisper)
