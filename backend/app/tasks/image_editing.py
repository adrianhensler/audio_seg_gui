"""Background tasks for image editing operations via Replicate."""

import asyncio
import base64
import io
import logging
from datetime import datetime

import httpx

from app.tasks.celery_app import celery_app
from app.config import get_settings
from app.services.replicate import ReplicateService
from app.services.file_storage import get_image_path

logger = logging.getLogger(__name__)
settings = get_settings()


# ── Shared helpers (same pattern as tasks/separation.py) ─────────────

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


def _create_image_file(
    user_id: int,
    filename: str,
    original_filename: str,
    file_path: str,
    file_size: int,
    file_type: str,
    mime_type: str = "image/png",
    metadata_json: dict | None = None,
) -> int:
    """Create an AudioFile record with file_category='image' and return its ID."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker as sync_sessionmaker
    from app.models.file import AudioFile

    sync_url = settings.DATABASE_URL.replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url)
    Session = sync_sessionmaker(bind=engine)
    with Session() as session:
        img_record = AudioFile(
            user_id=user_id,
            filename=filename,
            original_filename=original_filename,
            file_path=file_path,
            file_size=file_size,
            file_type=file_type,
            file_category="image",
            mime_type=mime_type,
            metadata_json=metadata_json,
        )
        session.add(img_record)
        session.commit()
        file_id = img_record.id
    engine.dispose()
    return file_id


def _get_source_file(user_id: int, file_id: int) -> tuple[str, str]:
    """Return (file_path, original_filename) for a user's file."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker as sync_sessionmaker
    from app.models.file import AudioFile

    sync_url = settings.DATABASE_URL.replace("+asyncpg", "+psycopg2")
    engine = create_engine(sync_url)
    Session = sync_sessionmaker(bind=engine)
    with Session() as session:
        record = session.get(AudioFile, file_id)
        if not record or record.user_id != user_id:
            raise ValueError(f"File {file_id} not found for user {user_id}")
        file_path = record.file_path
        original_filename = record.original_filename
    engine.dispose()
    return file_path, original_filename


def _get_output_url(result: dict) -> str:
    """Extract the output URL from a Replicate prediction result dict."""
    output = result.get("output")
    if isinstance(output, list):
        output = output[0]
    if not output or not isinstance(output, str):
        raise RuntimeError(f"Unexpected Replicate output format: {output!r}")
    return output


def _download_save(url: str, dest_path: str) -> int:
    """Download a URL to a local file and return the number of bytes written."""
    resp = httpx.get(url, timeout=120.0)
    resp.raise_for_status()
    with open(dest_path, "wb") as f:
        f.write(resp.content)
    return len(resp.content)


def _invert_mask_url(mask_url: str) -> str:
    """Download a grayscale mask image, invert it, and return as a PNG data URI.

    Used for person-removal "click" and "text" modes: SAM2/Grounded-SAM returns
    a mask of the SUBJECT TO KEEP; inverting it gives the mask of areas to inpaint.
    """
    from PIL import Image, ImageOps

    resp = httpx.get(mask_url, timeout=60.0)
    resp.raise_for_status()
    img = Image.open(io.BytesIO(resp.content)).convert("L")
    inverted = ImageOps.invert(img)
    buf = io.BytesIO()
    inverted.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    return f"data:image/png;base64,{b64}"


def _stem(original_filename: str) -> str:
    """Return filename without extension."""
    return original_filename.rsplit(".", 1)[0] if "." in original_filename else original_filename


# ── Tasks ─────────────────────────────────────────────────────────────

@celery_app.task(bind=True, name="tasks.run_bg_removal")
def run_bg_removal(self, job_id: int, user_id: int, file_id: int):
    """Remove image background using lucataco/remove-bg."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)
        service = ReplicateService()

        file_path, orig_name = _get_source_file(user_id, file_id)

        _update_job(job_id, progress_percent=30)
        hosted_url = _run_async(service.upload_file(file_path))

        _update_job(job_id, progress_percent=50)
        result = _run_async(service.run_prediction(
            settings.IMAGE_BG_REMOVAL_MODEL,
            {"image": hosted_url},
        ))

        output_url = _get_output_url(result)
        _update_job(job_id, progress_percent=70)

        dest_path = get_image_path(user_id, "bg_removed", "png")
        file_size = _download_save(output_url, dest_path)

        result_file_id = _create_image_file(
            user_id=user_id,
            filename=dest_path.rsplit("/", 1)[-1],
            original_filename=f"{_stem(orig_name)}_no_bg.png",
            file_path=dest_path,
            file_size=file_size,
            file_type="image_processed",
            mime_type="image/png",
            metadata_json={"operation": "bg_removal", "parent_file_id": file_id},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"result_file_id": result_file_id, "operation": "bg_removal"},
        )
        return {"status": "completed"}

    except Exception as e:
        logger.exception("bg_removal job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise


@celery_app.task(bind=True, name="tasks.run_upscale")
def run_upscale(self, job_id: int, user_id: int, file_id: int, scale: int = 2, face_enhance: bool = False):
    """Upscale an image using nightmareai/real-esrgan."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)
        service = ReplicateService()

        file_path, orig_name = _get_source_file(user_id, file_id)

        _update_job(job_id, progress_percent=30)
        hosted_url = _run_async(service.upload_file(file_path))

        _update_job(job_id, progress_percent=50)
        result = _run_async(service.run_prediction(
            settings.IMAGE_UPSCALE_MODEL,
            {"image": hosted_url, "scale": scale, "face_enhance": face_enhance},
        ))

        output_url = _get_output_url(result)
        _update_job(job_id, progress_percent=70)

        dest_path = get_image_path(user_id, f"upscale_{scale}x", "png")
        file_size = _download_save(output_url, dest_path)

        result_file_id = _create_image_file(
            user_id=user_id,
            filename=dest_path.rsplit("/", 1)[-1],
            original_filename=f"{_stem(orig_name)}_upscale_{scale}x.png",
            file_path=dest_path,
            file_size=file_size,
            file_type="image_processed",
            mime_type="image/png",
            metadata_json={"operation": "upscale", "scale": scale, "parent_file_id": file_id},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"result_file_id": result_file_id, "operation": "upscale"},
        )
        return {"status": "completed"}

    except Exception as e:
        logger.exception("upscale job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise


@celery_app.task(bind=True, name="tasks.run_colorize")
def run_colorize(self, job_id: int, user_id: int, file_id: int, render_factor: int = 35):
    """Colorize a black-and-white image using arielreplicate/deoldify_image."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)
        service = ReplicateService()

        file_path, orig_name = _get_source_file(user_id, file_id)

        _update_job(job_id, progress_percent=30)
        hosted_url = _run_async(service.upload_file(file_path))

        _update_job(job_id, progress_percent=50)
        result = _run_async(service.run_prediction(
            settings.IMAGE_COLORIZE_MODEL,
            {"input_image": hosted_url, "render_factor": render_factor},
        ))

        output_url = _get_output_url(result)
        _update_job(job_id, progress_percent=70)

        dest_path = get_image_path(user_id, "colorized", "jpg")
        file_size = _download_save(output_url, dest_path)

        result_file_id = _create_image_file(
            user_id=user_id,
            filename=dest_path.rsplit("/", 1)[-1],
            original_filename=f"{_stem(orig_name)}_colorized.jpg",
            file_path=dest_path,
            file_size=file_size,
            file_type="image_processed",
            mime_type="image/jpeg",
            metadata_json={"operation": "colorize", "render_factor": render_factor, "parent_file_id": file_id},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"result_file_id": result_file_id, "operation": "colorize"},
        )
        return {"status": "completed"}

    except Exception as e:
        logger.exception("colorize job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise


@celery_app.task(bind=True, name="tasks.run_face_restore")
def run_face_restore(self, job_id: int, user_id: int, file_id: int, scale: int = 2):
    """Restore faces in an image using tencentarc/gfpgan."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)
        service = ReplicateService()

        file_path, orig_name = _get_source_file(user_id, file_id)

        _update_job(job_id, progress_percent=30)
        hosted_url = _run_async(service.upload_file(file_path))

        _update_job(job_id, progress_percent=50)
        result = _run_async(service.run_prediction(
            settings.IMAGE_FACE_RESTORE_MODEL,
            {"img": hosted_url, "scale": scale},
        ))

        output_url = _get_output_url(result)
        _update_job(job_id, progress_percent=70)

        dest_path = get_image_path(user_id, "face_restored", "png")
        file_size = _download_save(output_url, dest_path)

        result_file_id = _create_image_file(
            user_id=user_id,
            filename=dest_path.rsplit("/", 1)[-1],
            original_filename=f"{_stem(orig_name)}_face_restored.png",
            file_path=dest_path,
            file_size=file_size,
            file_type="image_processed",
            mime_type="image/png",
            metadata_json={"operation": "face_restore", "scale": scale, "parent_file_id": file_id},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"result_file_id": result_file_id, "operation": "face_restore"},
        )
        return {"status": "completed"}

    except Exception as e:
        logger.exception("face_restore job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise


@celery_app.task(bind=True, name="tasks.run_person_removal")
def run_person_removal(
    self,
    job_id: int,
    user_id: int,
    file_id: int,
    mode: str = "all",
    click_x: float | None = None,
    click_y: float | None = None,
    subject_description: str | None = None,
):
    """
    Remove people from an image using a SAM2 segmentation + SD inpainting pipeline.

    mode="all"   – detect all people via Grounded-SAM ("person" prompt) → inpaint them
    mode="click" – SAM2 segments the clicked subject (to keep) → invert mask → inpaint rest
    mode="text"  – Grounded-SAM segments described subject (to keep) → invert mask → inpaint rest
    """
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)
        service = ReplicateService()

        file_path, orig_name = _get_source_file(user_id, file_id)

        _update_job(job_id, progress_percent=25)
        hosted_url = _run_async(service.upload_file(file_path))

        # ── Step 1: Segmentation ──────────────────────────────────────
        _update_job(job_id, progress_percent=40)

        if mode == "all":
            # Detect all people using Grounded-SAM-2; output is a mask of people
            seg_result = _run_async(service.run_prediction(
                settings.IMAGE_GROUNDED_SAM_MODEL,
                {"image": hosted_url, "text_prompt": "person"},
            ))
            mask_url = _get_output_url(seg_result)
            # mask_url is already "people = white = areas to inpaint" — use directly

        elif mode == "click":
            # SAM-2 with point prompt: segments the SUBJECT AT THE CLICK (to keep)
            from PIL import Image as PILImage
            with PILImage.open(file_path) as im:
                w, h = im.size
            px = int((click_x or 0.5) * w)
            py = int((click_y or 0.5) * h)

            seg_result = _run_async(service.run_prediction(
                settings.IMAGE_SAM_MODEL,
                {"image": hosted_url, "input_points": [[px, py]], "input_labels": [1]},
            ))
            subject_mask_url = _get_output_url(seg_result)
            # subject_mask_url = white = keep; invert → white = everything else = inpaint
            mask_url = _invert_mask_url(subject_mask_url)

        else:  # mode == "text"
            # Grounded-SAM-2 segments the described SUBJECT (to keep)
            seg_result = _run_async(service.run_prediction(
                settings.IMAGE_GROUNDED_SAM_MODEL,
                {"image": hosted_url, "text_prompt": subject_description},
            ))
            subject_mask_url = _get_output_url(seg_result)
            # subject_mask_url = white = keep; invert → white = everything else = inpaint
            mask_url = _invert_mask_url(subject_mask_url)

        # ── Step 2: Inpainting ────────────────────────────────────────
        _update_job(job_id, progress_percent=65)

        inpaint_result = _run_async(service.run_prediction(
            settings.IMAGE_INPAINT_MODEL,
            {
                "image": hosted_url,
                "mask": mask_url,
                "prompt": "natural background, empty scene, no people",
                "num_inference_steps": 50,
            },
        ))

        output_url = _get_output_url(inpaint_result)
        _update_job(job_id, progress_percent=85)

        dest_path = get_image_path(user_id, f"person_removed_{mode}", "jpg")
        file_size = _download_save(output_url, dest_path)

        result_file_id = _create_image_file(
            user_id=user_id,
            filename=dest_path.rsplit("/", 1)[-1],
            original_filename=f"{_stem(orig_name)}_person_removed.jpg",
            file_path=dest_path,
            file_size=file_size,
            file_type="image_processed",
            mime_type="image/jpeg",
            metadata_json={"operation": "person_removal", "mode": mode, "parent_file_id": file_id},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"result_file_id": result_file_id, "operation": "person_removal"},
        )
        return {"status": "completed"}

    except Exception as e:
        logger.exception("person_removal job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise
