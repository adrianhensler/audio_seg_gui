"""Background task for audio mixing."""

import logging
import os
from datetime import datetime

from app.tasks.celery_app import celery_app
from app.tasks.separation import _update_job, _create_audio_file
from app.config import get_settings
from app.services.audio_processing import mix_audio_files
from app.services.file_storage import get_mixed_path

logger = logging.getLogger(__name__)
settings = get_settings()


def _get_file_path(file_id: int) -> str:
    """Look up a file path by ID."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker as sync_sessionmaker
    from app.models.file import AudioFile

    sync_url = settings.DATABASE_URL.replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url)
    Session = sync_sessionmaker(bind=engine)
    with Session() as session:
        audio_file = session.query(AudioFile).filter(AudioFile.id == file_id).first()
        if not audio_file:
            raise ValueError(f"File {file_id} not found")
        path = audio_file.file_path
    engine.dispose()
    return path


@celery_app.task(bind=True, name="tasks.mix_audio")
def mix_audio(self, job_id: int, user_id: int, params: dict):
    """Mix multiple audio files with volume controls."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)

        # Resolve file IDs to paths
        input_files = []
        for item in params["files"]:
            path = _get_file_path(item["file_id"])
            input_files.append({"path": path, "volume": item.get("volume", 1.0)})

        _update_job(job_id, progress_percent=30)

        output_path = get_mixed_path(job_id)
        mix_audio_files(
            input_files=input_files,
            output_path=output_path,
            target_duration=params.get("output_duration", 15),
        )

        _update_job(job_id, progress_percent=80)

        file_size = os.path.getsize(output_path)
        file_id = _create_audio_file(
            user_id=user_id,
            filename=f"mix_{job_id}.wav",
            original_filename="mixed.wav",
            file_path=output_path,
            file_size=file_size,
            file_type="mixed",
            metadata_json={"params": params},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"file_id": file_id},
        )
        return {"status": "completed", "file_id": file_id}

    except Exception as e:
        logger.exception("Mixing job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise
