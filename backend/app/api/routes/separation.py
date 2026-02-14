"""Audio separation routes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.user import User
from app.models.file import AudioFile
from app.models.job import Job
from app.schemas.job import SeparationRequest, JobResponse
from app.api.deps import get_current_user
from app.tasks.separation import separate_audio
from app.tasks.sam_audio import sam_audio_separate

router = APIRouter(prefix="/api/v1/separation", tags=["separation"])
settings = get_settings()


@router.post("/start", response_model=JobResponse, status_code=202)
async def start_separation(
    req: SeparationRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Validate SAM Audio availability
    if req.engine == "sam_audio" and not settings.MODAL_SAM_AUDIO_URL:
        raise HTTPException(status_code=400, detail="SAM Audio is not configured")

    # Validate SAM Audio params
    if req.engine == "sam_audio":
        if req.mode == "text" and not req.text_prompt:
            raise HTTPException(status_code=400, detail="text_prompt is required for text mode")
        if req.mode == "span" and (req.span_start is None or req.span_end is None):
            raise HTTPException(status_code=400, detail="span_start and span_end are required for span mode")

    # Verify file exists and belongs to user
    result = await db.execute(
        select(AudioFile).where(AudioFile.id == req.file_id, AudioFile.user_id == user.id)
    )
    audio_file = result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")

    # Build input_data
    input_data = {"file_id": req.file_id, "engine": req.engine}

    if req.engine == "sam_audio":
        input_data.update({
            "mode": req.mode,
            "text_prompt": req.text_prompt,
            "span_start": req.span_start,
            "span_end": req.span_end,
        })
    else:
        input_data.update({
            "model_name": req.model_name,
            "output_format": req.output_format,
            "shifts": req.shifts,
            "overlap": req.overlap,
        })

    # Create job record
    job = Job(
        user_id=user.id,
        job_type="separation",
        status="pending",
        input_data=input_data,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    # Dispatch to appropriate Celery task
    if req.engine == "sam_audio":
        task = sam_audio_separate.delay(
            job_id=job.id,
            user_id=user.id,
            file_path=audio_file.file_path,
            source_filename=audio_file.original_filename,
            params={
                "mode": req.mode,
                "text_prompt": req.text_prompt,
                "span_start": req.span_start,
                "span_end": req.span_end,
            },
        )
    else:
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


@router.get("/config")
async def get_separation_config(user: User = Depends(get_current_user)):
    """Return available separation engines (used by frontend to show/hide SAM Audio)."""
    engines = ["demucs"]
    if settings.MODAL_SAM_AUDIO_URL:
        engines.append("sam_audio")
    return {"engines": engines}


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
