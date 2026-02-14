"""
HTTP client for the Modal-hosted SAM Audio endpoint.

Calls the serverless GPU endpoint for text-prompted, span-prompted,
and fixed-stem audio separation.

Modal creates individual URLs per endpoint:
  https://{workspace}--separate-text.modal.run
  https://{workspace}--separate-stems.modal.run
  https://{workspace}--separate-span.modal.run
"""

import base64
import logging

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()


class SAMAudioService:
    def __init__(self, base_url: str | None = None):
        # base_url should be the workspace prefix, e.g. "https://adrianhensler"
        self.base_url = (base_url or settings.MODAL_SAM_AUDIO_URL).rstrip("/")

    def _endpoint_url(self, label: str) -> str:
        """Build Modal endpoint URL from label."""
        return f"{self.base_url}--{label}.modal.run"

    async def separate_text(self, audio_url: str, prompt: str) -> dict:
        """
        Text-prompted separation.
        Returns {"target": <bytes>, "residual": <bytes>}.
        """
        async with httpx.AsyncClient(timeout=300.0, follow_redirects=True) as client:
            resp = await client.post(
                self._endpoint_url("separate-text"),
                json={"audio_url": audio_url, "prompt": prompt},
            )
            resp.raise_for_status()
            data = resp.json()

        return {
            "target": base64.b64decode(data["target"]),
            "residual": base64.b64decode(data["residual"]),
        }

    async def separate_stems(self, audio_url: str) -> dict:
        """
        Fixed 4-stem separation.
        Returns {"vocals": <bytes>, "bass": <bytes>, "drums": <bytes>, "other": <bytes>}.
        """
        async with httpx.AsyncClient(timeout=300.0, follow_redirects=True) as client:
            resp = await client.post(
                self._endpoint_url("separate-stems"),
                json={"audio_url": audio_url},
            )
            resp.raise_for_status()
            data = resp.json()

        return {
            stem_name: base64.b64decode(audio_b64)
            for stem_name, audio_b64 in data.items()
        }

    async def separate_span(
        self, audio_url: str, start_sec: float, end_sec: float
    ) -> dict:
        """
        Span-prompted separation.
        Returns {"target": <bytes>, "residual": <bytes>}.
        """
        async with httpx.AsyncClient(timeout=300.0, follow_redirects=True) as client:
            resp = await client.post(
                self._endpoint_url("separate-span"),
                json={
                    "audio_url": audio_url,
                    "start_sec": start_sec,
                    "end_sec": end_sec,
                },
            )
            resp.raise_for_status()
            data = resp.json()

        return {
            "target": base64.b64decode(data["target"]),
            "residual": base64.b64decode(data["residual"]),
        }
