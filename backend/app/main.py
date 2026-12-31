"""Audio Segmentation API – FastAPI application."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.api.routes import auth, upload, separation, generation, mixing, library, jobs, sessions, websocket, transcription, image_editing

settings = get_settings()

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)

# CORS – allow frontend origin
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health():
    return {"status": "ok", "version": settings.APP_VERSION}


# API routes
app.include_router(auth.router)
app.include_router(upload.router)
app.include_router(separation.router)
app.include_router(generation.router)
app.include_router(mixing.router)
app.include_router(library.router)
app.include_router(jobs.router)
app.include_router(sessions.router)
app.include_router(transcription.router)
app.include_router(image_editing.router)
app.include_router(websocket.router)

# Serve frontend as static files – MUST be last (catch-all)
# In Docker: mounted at /frontend; locally: relative to backend/
frontend_dir = Path("/frontend")
if not frontend_dir.exists():
    frontend_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
