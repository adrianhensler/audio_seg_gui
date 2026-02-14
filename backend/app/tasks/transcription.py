"""Background task for speech-to-text transcription via OpenAI Whisper."""

import asyncio
import logging
from datetime import datetime

from app.tasks.celery_app import celery_app
from app.config import get_settings
from app.services.replicate import ReplicateService

logger = logging.getLogger(__name__)
settings = get_settings()


def _run_async(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _update_job(job_id: int, **kwargs):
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


@celery_app.task(bind=True, name="tasks.transcribe_audio")
def transcribe_audio(self, job_id: int, user_id: int, file_path: str, params: dict):
    """Transcribe audio using OpenAI Whisper via Replicate."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(),
                    progress_percent=10)

        replicate = ReplicateService()

        # Upload file to Replicate
        _update_job(job_id, progress_percent=20)
        file_url = _run_async(replicate.upload_file(file_path))

        # Run Whisper
        _update_job(job_id, progress_percent=40)
        result = _run_async(replicate.transcribe(
            file_url,
            language=params.get("language"),
            format=params.get("format", "plain text"),
        ))

        _update_job(job_id, replicate_prediction_id=result.get("id"),
                    progress_percent=80)

        # Extract transcription from output
        output = result.get("output", {})
        transcription = output.get("transcription", "") if isinstance(output, dict) else str(output)
        detected_language = output.get("detected_language", "") if isinstance(output, dict) else ""

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={
                "transcription": transcription,
                "detected_language": detected_language,
                "format": params.get("format", "plain text"),
            },
        )
        return {"status": "completed", "transcription": transcription}

    except Exception as e:
        logger.exception("Transcription job %d failed", job_id)
        _update_job(
            job_id,
            status="failed",
            completed_at=datetime.utcnow(),
            error_message=str(e),
        )
        raise
