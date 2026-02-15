"""Background tasks for AI audio generation (TTS and Stable Audio)."""

import asyncio
import logging
import os
import subprocess
import tempfile
from datetime import datetime

import httpx

from app.tasks.celery_app import celery_app
from app.tasks.separation import _run_async, _update_job, _create_audio_file
from app.config import get_settings
from app.services.replicate import ReplicateService
from app.services.file_storage import get_generated_path

logger = logging.getLogger(__name__)
settings = get_settings()


@celery_app.task(bind=True, name="tasks.generate_tts")
def generate_tts(self, job_id: int, user_id: int, params: dict):
    """Generate speech using MiniMax TTS."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)

        replicate = ReplicateService()

        _update_job(job_id, progress_percent=30)
        result = _run_async(replicate.generate_tts(
            text=params["text"],
            voice_id=params.get("voice_id", "Deep_Voice_Man"),
            emotion=params.get("emotion", "calm"),
            speed=params.get("speed", 1.0),
        ))

        _update_job(job_id, replicate_prediction_id=result.get("id"), progress_percent=70)

        # Download the generated audio
        output = result.get("output")
        if isinstance(output, list):
            output_url = output[0] if output else None
        elif isinstance(output, str):
            output_url = output
        else:
            output_url = None

        if not output_url:
            raise RuntimeError("No output URL from TTS prediction")

        file_path = get_generated_path(user_id, "tts", "wav")
        resp = httpx.get(output_url, timeout=120.0)
        resp.raise_for_status()
        with open(file_path, "wb") as f:
            f.write(resp.content)

        file_id = _create_audio_file(
            user_id=user_id,
            filename=file_path.split("/")[-1],
            original_filename=f"tts_{params.get('voice_id', 'voice')}.wav",
            file_path=file_path,
            file_size=len(resp.content),
            file_type="generated",
            metadata_json={"generation_type": "tts", "params": params},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"file_id": file_id, "url": output_url},
        )
        return {"status": "completed", "file_id": file_id}

    except Exception as e:
        logger.exception("TTS job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise


@celery_app.task(bind=True, name="tasks.generate_stable_audio")
def generate_stable_audio(self, job_id: int, user_id: int, params: dict):
    """Generate audio using Stable Audio."""
    try:
        _update_job(job_id, status="processing", started_at=datetime.utcnow(), progress_percent=10)

        replicate = ReplicateService()

        _update_job(job_id, progress_percent=30)
        result = _run_async(replicate.generate_audio(
            prompt=params["prompt"],
            seconds_total=params.get("seconds_total", 10),
            steps=params.get("steps", 100),
            cfg_scale=params.get("cfg_scale", 7),
        ))

        _update_job(job_id, replicate_prediction_id=result.get("id"), progress_percent=70)

        output = result.get("output")
        if isinstance(output, list):
            output_url = output[0] if output else None
        elif isinstance(output, str):
            output_url = output
        else:
            output_url = None

        if not output_url:
            raise RuntimeError("No output URL from Stable Audio prediction")

        file_path = get_generated_path(user_id, "stable_audio", "wav")
        resp = httpx.get(output_url, timeout=120.0)
        resp.raise_for_status()

        # Stable Audio outputs a fixed-length file (~47s); trim to requested duration
        requested_duration = params.get("seconds_total", 10)
        raw_tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        try:
            raw_tmp.write(resp.content)
            raw_tmp.close()
            subprocess.run(
                ["ffmpeg", "-y", "-i", raw_tmp.name, "-t", str(requested_duration),
                 "-c", "copy", file_path],
                capture_output=True, check=True,
            )
        finally:
            os.unlink(raw_tmp.name)

        trimmed_size = os.path.getsize(file_path)
        file_id = _create_audio_file(
            user_id=user_id,
            filename=file_path.split("/")[-1],
            original_filename=f"audio_{params['prompt'][:30]}.wav",
            file_path=file_path,
            file_size=trimmed_size,
            file_type="generated",
            metadata_json={"generation_type": "stable_audio", "params": params},
        )

        _update_job(
            job_id,
            status="completed",
            completed_at=datetime.utcnow(),
            progress_percent=100,
            output_data={"file_id": file_id, "url": output_url},
        )
        return {"status": "completed", "file_id": file_id}

    except Exception as e:
        logger.exception("Stable Audio job %d failed", job_id)
        _update_job(job_id, status="failed", completed_at=datetime.utcnow(), error_message=str(e))
        raise
