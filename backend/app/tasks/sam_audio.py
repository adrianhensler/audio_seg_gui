"""
Background task for audio separation via Meta SAM Audio (Modal endpoint).

Supports three modes: text-prompted, span-prompted, and fixed-stem separation.
"""

import asyncio
import logging
from datetime import datetime

from app.tasks.celery_app import celery_app
from app.config import get_settings
from app.services.sam_audio import SAMAudioService
from app.services.file_storage import get_stem_path

logger = logging.getLogger(__name__)
settings = get_settings()


def _run_async(coro):
    """Run an async coroutine from a sync Celery task."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _update_job(job_id: int, **kwargs):
    """Update job in database (sync helper for Celery tasks)."""
    from sqlalchemy import create_engine, update
    from sqlalchemy.orm import sessionmaker as sync_sessionmaker
    from app.models.job import Job

    sync_url = settings.DATABASE_URL.replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url)
    Session = sync_sessionmaker(bind=engine)
    with Session() as session:
        session.execute(update(Job).where(Job.id == job_id).values(**kwargs))
        session.commit()
    engine.dispose()


def _create_audio_file(user_id: int, filename: str, original_filename: str,
                       file_path: str, file_size: int, file_type: str,
                       metadata_json: dict | None = None) -> int:
    """Create an AudioFile record and return its ID."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker as sync_sessionmaker
    from app.models.file import AudioFile

    sync_url = settings.DATABASE_URL.replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url)
    Session = sync_sessionmaker(bind=engine)
    with Session() as session:
        audio_file = AudioFile(
            user_id=user_id,
            filename=filename,
            original_filename=original_filename,
            file_path=file_path,
            file_size=file_size,
            file_type=file_type,
            mime_type="audio/wav",
            metadata_json=metadata_json,
        )
        session.add(audio_file)
        session.commit()
        file_id = audio_file.id
    engine.dispose()
    return file_id


def _save_audio_bytes(audio_bytes: bytes, job_id: int, name: str) -> str:
    """Save raw audio bytes to the separated storage dir, return path."""
    path = get_stem_path(job_id, name, ext="wav")
    with open(path, "wb") as f:
        f.write(audio_bytes)
    return path


@celery_app.task(bind=True, name="tasks.sam_audio_separate")
def sam_audio_separate(self, job_id: int, user_id: int, file_path: str,
                       params: dict, source_filename: str = "audio"):
    """
    Run SAM Audio separation via Modal endpoint.

    params["mode"]: "stems" | "text" | "span"
    params["text_prompt"]: str  (for text mode)
    params["span_start"]: float (for span mode)
    params["span_end"]: float   (for span mode)
    """
    mode = params.get("mode", "stems")
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(),
                    progress_percent=10)

        # Encode audio as base64 data URI (avoids Replicate auth issues)
        import base64
        from pathlib import Path
        _update_job(job_id, progress_percent=20)
        audio_path = Path(file_path)
        suffix = audio_path.suffix.lstrip(".") or "wav"
        mime = f"audio/{suffix}"
        with open(audio_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        file_url = f"data:{mime};base64,{b64}"

        # Call Modal SAM Audio endpoint
        sam = SAMAudioService()
        _update_job(job_id, progress_percent=30)

        if mode == "text":
            result = _run_async(sam.separate_text(file_url, params["text_prompt"]))
            _save_text_or_span_results(job_id, user_id, source_filename, result, params)

        elif mode == "span":
            result = _run_async(sam.separate_span(
                file_url, params["span_start"], params["span_end"],
            ))
            _save_text_or_span_results(job_id, user_id, source_filename, result, params)

        else:  # stems
            result = _run_async(sam.separate_stems(file_url))
            _save_stem_results(job_id, user_id, source_filename, result)

    except Exception as e:
        logger.exception("SAM Audio job %d failed", job_id)
        _update_job(
            job_id,
            status="failed",
            completed_at=datetime.utcnow(),
            error_message=str(e),
        )
        raise


def _save_stem_results(job_id: int, user_id: int, source_filename: str,
                       result: dict):
    """Save 4-stem separation results (like Demucs)."""
    _update_job(job_id, progress_percent=70)

    base_name = source_filename.rsplit(".", 1)[0] if "." in source_filename else source_filename
    stems = []

    for stem_name, audio_bytes in result.items():
        path = _save_audio_bytes(audio_bytes, job_id, stem_name)
        file_id = _create_audio_file(
            user_id=user_id,
            filename=f"{job_id}_{stem_name}.wav",
            original_filename=f"{base_name}_{stem_name}.wav",
            file_path=path,
            file_size=len(audio_bytes),
            file_type="stem",
            metadata_json={"stem_type": stem_name, "parent_job_id": job_id,
                           "engine": "sam_audio"},
        )
        stems.append({"stem_name": stem_name, "file_id": file_id})

    _update_job(
        job_id,
        status="completed",
        completed_at=datetime.utcnow(),
        progress_percent=100,
        output_data={"stems": stems},
    )


def _save_text_or_span_results(job_id: int, user_id: int,
                                source_filename: str, result: dict,
                                params: dict):
    """Save target + residual results from text or span mode."""
    _update_job(job_id, progress_percent=70)

    base_name = source_filename.rsplit(".", 1)[0] if "." in source_filename else source_filename
    mode = params.get("mode", "text")
    outputs = []

    for part_name in ("target", "residual"):
        audio_bytes = result[part_name]
        path = _save_audio_bytes(audio_bytes, job_id, part_name)

        label = params.get("text_prompt", part_name) if part_name == "target" and mode == "text" else part_name
        file_id = _create_audio_file(
            user_id=user_id,
            filename=f"{job_id}_{part_name}.wav",
            original_filename=f"{base_name}_{part_name}.wav",
            file_path=path,
            file_size=len(audio_bytes),
            file_type="stem",
            metadata_json={
                "stem_type": part_name,
                "parent_job_id": job_id,
                "engine": "sam_audio",
                "mode": mode,
                "label": label,
            },
        )
        outputs.append({"stem_name": part_name, "file_id": file_id, "label": label})

    _update_job(
        job_id,
        status="completed",
        completed_at=datetime.utcnow(),
        progress_percent=100,
        output_data={"stems": outputs, "mode": mode},
    )
