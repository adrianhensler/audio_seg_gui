"""Speech-to-text transcription routes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.models.file import AudioFile
from app.models.job import Job
from app.schemas.job import TranscribeRequest, JobResponse
from app.api.deps import get_current_user
from app.tasks.transcription import transcribe_audio

router = APIRouter(prefix="/api/v1/transcription", tags=["transcription"])


@router.post("/start", response_model=JobResponse, status_code=202)
async def start_transcription(
    req: TranscribeRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Verify file exists and belongs to user
    result = await db.execute(
        select(AudioFile).where(AudioFile.id == req.file_id, AudioFile.user_id == user.id)
    )
    audio_file = result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")

    job = Job(
        user_id=user.id,
        job_type="transcription",
        status="pending",
        input_data={
            "file_id": req.file_id,
            "language": req.language,
            "format": req.format,
        },
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    task = transcribe_audio.delay(
        job_id=job.id,
        user_id=user.id,
        file_path=audio_file.file_path,
        params={
            "language": req.language,
            "format": req.format,
        },
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job
