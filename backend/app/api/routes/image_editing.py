"""Image editing routes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.user import User
from app.models.file import AudioFile
from app.models.job import Job
from app.schemas.image_editing import (
    BgRemovalRequest,
    UpscaleRequest,
    ColorizeRequest,
    FaceRestoreRequest,
    PersonRemovalRequest,
)
from app.schemas.job import JobResponse
from app.api.deps import get_current_user
from app.tasks.image_editing import (
    run_bg_removal,
    run_upscale,
    run_colorize,
    run_face_restore,
    run_person_removal,
)

router = APIRouter(prefix="/api/v1/image-editing", tags=["image-editing"])
settings = get_settings()


async def _get_image_file(file_id: int, user_id: int, db: AsyncSession) -> AudioFile:
    """Verify file exists, belongs to user, and has file_category='image'."""
    result = await db.execute(
        select(AudioFile).where(
            AudioFile.id == file_id,
            AudioFile.user_id == user_id,
            AudioFile.file_category == "image",
        )
    )
    img_file = result.scalar_one_or_none()
    if not img_file:
        raise HTTPException(status_code=404, detail="Image file not found")
    return img_file


async def _create_job(db: AsyncSession, user_id: int, input_data: dict) -> Job:
    """Create a pending image_editing job record."""
    job = Job(
        user_id=user_id,
        job_type="image_editing",
        status="pending",
        input_data=input_data,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return job


@router.get("/config")
async def get_image_editing_config(user: User = Depends(get_current_user)):
    """Return available operations and their parameter options."""
    return {
        "operations": ["bg_removal", "upscale", "colorize", "face_restore", "person_removal"],
        "upscale_scales": [2, 4],
        "face_restore_scales": [1, 2, 4],
        "colorize_render_factor": {"min": 7, "max": 40, "default": 35},
        "person_removal_modes": ["all", "click", "text"],
    }


@router.post("/bg-removal/start", response_model=JobResponse, status_code=202)
async def start_bg_removal(
    req: BgRemovalRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _get_image_file(req.file_id, user.id, db)
    job = await _create_job(db, user.id, {"operation": "bg_removal", "file_id": req.file_id})
    task = run_bg_removal.delay(job_id=job.id, user_id=user.id, file_id=req.file_id)
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job


@router.post("/upscale/start", response_model=JobResponse, status_code=202)
async def start_upscale(
    req: UpscaleRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _get_image_file(req.file_id, user.id, db)
    job = await _create_job(db, user.id, {
        "operation": "upscale",
        "file_id": req.file_id,
        "scale": req.scale,
        "face_enhance": req.face_enhance,
    })
    task = run_upscale.delay(
        job_id=job.id,
        user_id=user.id,
        file_id=req.file_id,
        scale=req.scale,
        face_enhance=req.face_enhance,
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job


@router.post("/colorize/start", response_model=JobResponse, status_code=202)
async def start_colorize(
    req: ColorizeRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _get_image_file(req.file_id, user.id, db)
    job = await _create_job(db, user.id, {
        "operation": "colorize",
        "file_id": req.file_id,
        "render_factor": req.render_factor,
    })
    task = run_colorize.delay(
        job_id=job.id,
        user_id=user.id,
        file_id=req.file_id,
        render_factor=req.render_factor,
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job


@router.post("/face-restore/start", response_model=JobResponse, status_code=202)
async def start_face_restore(
    req: FaceRestoreRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    await _get_image_file(req.file_id, user.id, db)
    job = await _create_job(db, user.id, {
        "operation": "face_restore",
        "file_id": req.file_id,
        "scale": req.scale,
    })
    task = run_face_restore.delay(
        job_id=job.id,
        user_id=user.id,
        file_id=req.file_id,
        scale=req.scale,
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job


@router.post("/person-removal/start", response_model=JobResponse, status_code=202)
async def start_person_removal(
    req: PersonRemovalRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if req.mode == "click" and (req.click_x is None or req.click_y is None):
        raise HTTPException(status_code=400, detail="click_x and click_y required for click mode")
    if req.mode == "text" and not req.subject_description:
        raise HTTPException(status_code=400, detail="subject_description required for text mode")

    await _get_image_file(req.file_id, user.id, db)
    job = await _create_job(db, user.id, {
        "operation": "person_removal",
        "file_id": req.file_id,
        "mode": req.mode,
        "click_x": req.click_x,
        "click_y": req.click_y,
        "subject_description": req.subject_description,
    })
    task = run_person_removal.delay(
        job_id=job.id,
        user_id=user.id,
        file_id=req.file_id,
        mode=req.mode,
        click_x=req.click_x,
        click_y=req.click_y,
        subject_description=req.subject_description,
    )
    job.celery_task_id = task.id
    await db.commit()
    await db.refresh(job)
    return job
