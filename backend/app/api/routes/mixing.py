"""Audio mixing routes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.models.file import AudioFile
from app.models.job import Job
from app.schemas.job import MixRequest, JobResponse
from app.api.deps import get_current_user
from app.tasks.mixing import mix_audio

router = APIRouter(prefix="/api/v1/mixing", tags=["mixing"])


@router.post("/start", response_model=JobResponse, status_code=202)
async def start_mix(
    req: MixRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Verify all files belong to user
    for item in req.files:
        result = await db.execute(
            select(AudioFile).where(AudioFile.id == item["file_id"], AudioFile.user_id == user.id)
        )
        if not result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail=f"File {item['file_id']} not found")

    job = Job(
        user_id=user.id,
        job_type="mixing",
        status="pending",
        input_data={"files": req.files, "output_duration": req.output_duration},
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    task = mix_audio.delay(
        job_id=job.id,
        user_id=user.id,
        params={"files": req.files, "output_duration": req.output_duration},
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job
