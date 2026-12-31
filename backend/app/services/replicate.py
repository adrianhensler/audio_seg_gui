"""
Replicate API client.

Follows patterns from /home/adrian/code/audio_seg/generate-audio.sh:
- Lines 31-100: run_prediction() with polling
- Lines 50-54: Prefer: wait=60 header
- Lines 207-217: File upload to /v1/files API
"""

import asyncio
import base64
import logging
from pathlib import Path

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

API_BASE = "https://api.replicate.com/v1"


class ReplicateService:
    def __init__(self, api_token: str | None = None):
        self.api_token = api_token or settings.REPLICATE_API_TOKEN
        self.headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json",
        }

    async def validate_token(self) -> str:
        """Validate the API token and return the username."""
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{API_BASE}/account",
                headers={"Authorization": f"Bearer {self.api_token}"},
            )
            resp.raise_for_status()
            data = resp.json()
            username = data.get("username")
            if not username:
                raise ValueError("Invalid REPLICATE_API_TOKEN")
            return username

    async def upload_file(self, file_path: str, mime_type: str | None = None) -> str:
        """
        Upload a file to Replicate's file hosting.
        Falls back to base64 data URI if the API doesn't return a URL.
        mime_type is auto-detected from the file extension if not provided.
        """
        path = Path(file_path)
        if mime_type is None:
            suffix = path.suffix.lower().lstrip(".")
            _image_types = {
                "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
                "webp": "image/webp", "gif": "image/gif", "bmp": "image/bmp",
            }
            _audio_types = {
                "wav": "audio/wav", "mp3": "audio/mpeg", "flac": "audio/flac",
                "ogg": "audio/ogg", "m4a": "audio/mp4",
            }
            mime_type = _image_types.get(suffix) or _audio_types.get(suffix) or "audio/wav"

        try:
            async with httpx.AsyncClient(timeout=120.0) as client:
                with open(path, "rb") as f:
                    resp = await client.post(
                        f"{API_BASE}/files",
                        headers={"Authorization": f"Bearer {self.api_token}"},
                        files={"content": (path.name, f, mime_type)},
                    )
                    resp.raise_for_status()
                    data = resp.json()

                file_url = data.get("urls", {}).get("get") or data.get("url")
                if file_url:
                    logger.info("Uploaded file to Replicate: %s", file_url)
                    return file_url
        except Exception as e:
            logger.warning("Replicate file upload failed, using data URI: %s", e)

        # Fallback: base64 data URI
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        return f"data:{mime_type};base64,{b64}"

    async def run_prediction(
        self,
        model_or_version: str,
        input_data: dict,
        poll_interval: int = 5,
        max_attempts: int = 60,
    ) -> dict:
        """
        Run a Replicate prediction.

        Supports both formats:
          - "owner/model" → POST /v1/models/{owner}/{model}/predictions
          - version hash   → POST /v1/predictions  with {"version": ...}
        """
        if "/" in model_or_version and len(model_or_version) < 100:
            # owner/model format
            body = {"input": input_data}
            endpoint = f"{API_BASE}/models/{model_or_version}/predictions"
        else:
            # version hash
            body = {"version": model_or_version, "input": input_data}
            endpoint = f"{API_BASE}/predictions"

        async with httpx.AsyncClient(timeout=120.0) as client:
            # Initial request with Prefer: wait header
            resp = await client.post(
                endpoint,
                json=body,
                headers={**self.headers, "Prefer": "wait=60"},
            )
            resp.raise_for_status()
            result = resp.json()

            status = result.get("status")
            if status == "succeeded":
                return result
            if status in ("failed", "canceled"):
                raise RuntimeError(f"Prediction {status}: {result.get('error')}")

            # Poll for completion
            prediction_id = result.get("id")
            if not prediction_id:
                raise RuntimeError("No prediction ID in response")

            return await self._poll(client, prediction_id, poll_interval, max_attempts)

    async def _poll(
        self, client: httpx.AsyncClient, prediction_id: str, interval: int, max_attempts: int
    ) -> dict:
        for attempt in range(max_attempts):
            await asyncio.sleep(interval)
            resp = await client.get(
                f"{API_BASE}/predictions/{prediction_id}",
                headers=self.headers,
            )
            resp.raise_for_status()
            result = resp.json()

            status = result.get("status")
            if status == "succeeded":
                return result
            if status in ("failed", "canceled"):
                raise RuntimeError(f"Prediction {status}: {result.get('error')}")

            logger.info("Poll %d/%d – status: %s", attempt + 1, max_attempts, status)

        raise TimeoutError(f"Prediction timed out after {max_attempts * interval}s")

    # ── Convenience wrappers ────────────────────────────────────────────

    async def separate_audio(self, file_url: str, **kwargs) -> dict:
        """Run Demucs audio separation."""
        input_data = {
            "audio": file_url,
            "model_name": kwargs.get("model_name", "htdemucs"),
            "output_format": kwargs.get("output_format", "mp3"),
            "shifts": kwargs.get("shifts", 2),
            "overlap": kwargs.get("overlap", 0.25),
        }
        return await self.run_prediction(settings.DEMUCS_VERSION, input_data)

    async def generate_tts(self, text: str, **kwargs) -> dict:
        """Generate speech using MiniMax TTS."""
        input_data = {
            "text": text,
            "voice_id": kwargs.get("voice_id", "Deep_Voice_Man"),
            "emotion": kwargs.get("emotion", "calm"),
            "speed": kwargs.get("speed", 1.0),
            "sample_rate": 44100,
        }
        return await self.run_prediction(settings.TTS_MODEL, input_data)

    async def generate_audio(self, prompt: str, **kwargs) -> dict:
        """Generate audio using Stable Audio."""
        input_data = {
            "prompt": prompt,
            "seconds_total": kwargs.get("seconds_total", 10),
            "steps": kwargs.get("steps", 100),
            "cfg_scale": kwargs.get("cfg_scale", 7),
        }
        return await self.run_prediction(settings.STABLE_AUDIO_VERSION, input_data)

    async def transcribe(self, file_url: str, **kwargs) -> dict:
        """Transcribe audio using OpenAI Whisper."""
        input_data = {
            "audio": file_url,
            "transcription": kwargs.get("format", "plain text"),
        }
        language = kwargs.get("language")
        if language:
            input_data["language"] = language
        return await self.run_prediction(settings.WHISPER_VERSION, input_data)
