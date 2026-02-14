"""Audio generation routes (TTS and Stable Audio)."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.models.job import Job
from app.schemas.job import TTSRequest, StableAudioRequest, JobResponse
from app.api.deps import get_current_user
from app.tasks.generation import generate_tts, generate_stable_audio

router = APIRouter(prefix="/api/v1/generation", tags=["generation"])


@router.post("/tts", response_model=JobResponse, status_code=202)
async def start_tts(
    req: TTSRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = Job(
        user_id=user.id,
        job_type="tts",
        status="pending",
        input_data=req.model_dump(),
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    task = generate_tts.delay(
        job_id=job.id,
        user_id=user.id,
        params=req.model_dump(),
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job


@router.post("/stable-audio", response_model=JobResponse, status_code=202)
async def start_stable_audio(
    req: StableAudioRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = Job(
        user_id=user.id,
        job_type="stable_audio",
        status="pending",
        input_data=req.model_dump(),
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    task = generate_stable_audio.delay(
        job_id=job.id,
        user_id=user.id,
        params=req.model_dump(),
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job
