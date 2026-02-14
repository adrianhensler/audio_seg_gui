"""
Background task for audio separation via Demucs.

Follows the workflow from /home/adrian/code/audio_seg/generate-audio.sh lines 220-244.
"""

import asyncio
import logging
from datetime import datetime

import httpx

from app.tasks.celery_app import celery_app
from app.config import get_settings
from app.services.replicate import ReplicateService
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
            mime_type="audio/mpeg",
            metadata_json=metadata_json,
        )
        session.add(audio_file)
        session.commit()
        file_id = audio_file.id
    engine.dispose()
    return file_id


@celery_app.task(bind=True, name="tasks.separate_audio")
def separate_audio(self, job_id: int, user_id: int, file_path: str, params: dict, source_filename: str = "audio"):
    """Run Demucs audio separation."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)

        replicate = ReplicateService()

        # Upload file to Replicate
        _update_job(job_id, progress_percent=20)
        file_url = _run_async(replicate.upload_file(file_path))

        # Run Demucs
        _update_job(job_id, progress_percent=30)
        result = _run_async(replicate.separate_audio(
            file_url,
            model_name=params.get("model_name", "htdemucs"),
            output_format=params.get("output_format", "mp3"),
            shifts=params.get("shifts", 2),
            overlap=params.get("overlap", 0.25),
        ))

        prediction_id = result.get("id")
        _update_job(job_id, replicate_prediction_id=prediction_id, progress_percent=70)

        # Download stems
        output = result.get("output", {})
        stems = []

        for stem_name in ("vocals", "bass", "drums", "other"):
            stem_url = output.get(stem_name)
            if not stem_url:
                continue

            stem_path = get_stem_path(job_id, stem_name, params.get("output_format", "mp3"))

            resp = httpx.get(stem_url, timeout=120.0)
            resp.raise_for_status()
            with open(stem_path, "wb") as f:
                f.write(resp.content)

            # Name stems after the source file, e.g. "mysong_vocals.mp3"
            base_name = source_filename.rsplit(".", 1)[0] if "." in source_filename else source_filename
            ext = params.get("output_format", "mp3")

            stem_file_id = _create_audio_file(
                user_id=user_id,
                filename=f"{job_id}_{stem_name}.{ext}",
                original_filename=f"{base_name}_{stem_name}.{ext}",
                file_path=stem_path,
                file_size=len(resp.content),
                file_type="stem",
                metadata_json={"stem_type": stem_name, "parent_job_id": job_id},
            )
            stems.append({"stem_name": stem_name, "file_id": stem_file_id})

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"stems": stems},
        )
        return {"status": "completed", "stems": stems}

    except Exception as e:
        logger.exception("Separation job %d failed", job_id)
        _update_job(
            job_id,
            status="failed",
            completed_at=datetime.utcnow(),
            error_message=str(e),
        )
        raise
