"""Audio separation routes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.models.file import AudioFile
from app.models.job import Job
from app.schemas.job import SeparationRequest, JobResponse
from app.api.deps import get_current_user
from app.tasks.separation import separate_audio

router = APIRouter(prefix="/api/v1/separation", tags=["separation"])


@router.post("/start", response_model=JobResponse, status_code=202)
async def start_separation(
    req: SeparationRequest,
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

    # Create job record
    job = Job(
        user_id=user.id,
        job_type="separation",
        status="pending",
        input_data={
            "file_id": req.file_id,
            "model_name": req.model_name,
            "output_format": req.output_format,
            "shifts": req.shifts,
            "overlap": req.overlap,
        },
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    # Dispatch to Celery
    task = separate_audio.delay(
        job_id=job.id,
        user_id=user.id,
        file_path=audio_file.file_path,
        source_filename=audio_file.original_filename,
        params={
            "model_name": req.model_name,
            "output_format": req.output_format,
            "shifts": req.shifts,
            "overlap": req.overlap,
        },
    )

    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)

    return job


@router.get("/{job_id}", response_model=JobResponse)
async def get_separation_status(
    job_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(Job).where(Job.id == job_id, Job.user_id == user.id, Job.job_type == "separation")
    )
    job = result.scalar_one_or_none()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job
