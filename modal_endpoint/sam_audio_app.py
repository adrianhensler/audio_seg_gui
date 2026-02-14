"""
Modal serverless endpoint for Meta SAM Audio.

Deploys a GPU-backed web service that scales to zero when idle.

Deploy:
    modal deploy modal_endpoint/sam_audio_app.py

Test:
    curl -X POST https://<workspace>--sam-audio-endpoint.modal.run/separate-stems \
        -H "Content-Type: application/json" \
        -d '{"audio_url": "https://example.com/audio.wav"}'
"""

import base64
import io
import logging
import tempfile
from pathlib import Path

import modal

logger = logging.getLogger(__name__)

# ── Modal app setup ──────────────────────────────────────────────────

app = modal.App("sam-audio-endpoint")

# Volume for caching model weights (persists across cold starts)
model_volume = modal.Volume.from_name("sam-audio-weights", create_if_missing=True)

# HuggingFace token for gated model access
hf_secret = modal.Secret.from_name("huggingface-token")

# Container image with dependencies
image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install(
        "fastapi[standard]",
        "sam-audio-infer",
        "torch>=2.1",
        "torchaudio>=2.1",
        "soundfile",
        "httpx",
        "numpy",
    )
)

MODEL_ID = "facebook/sam-audio-base"
MODEL_CACHE_DIR = "/cache/sam-audio"
SAMPLE_RATE = 44100


# ── SAM Audio inference class ────────────────────────────────────────

@app.cls(
    image=image,
    gpu="T4",
    volumes={MODEL_CACHE_DIR: model_volume},
    secrets=[hf_secret],
    scaledown_window=900,  # 15 min idle before scale-to-zero
    timeout=600,
    memory=16384,
    enable_memory_snapshot=True,
)
class SAMAudioInference:
    """GPU-backed SAM Audio inference with web endpoints."""

    @modal.enter()
    def load_model(self):
        """Load SAM Audio model into GPU memory on container start."""
        import os
        import torch
        from sam_audio_infer import SAMAudioModel

        os.environ["HF_HOME"] = MODEL_CACHE_DIR

        logger.info("Loading SAM Audio model: %s", MODEL_ID)
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = SAMAudioModel.from_pretrained(
            MODEL_ID,
            cache_dir=MODEL_CACHE_DIR,
            device=self.device,
        )
        model_volume.commit()
        logger.info("SAM Audio model loaded on %s", self.device)

    def _download_audio(self, audio_url: str) -> str:
        """Download audio from URL to a temp file, return path."""
        import httpx

        resp = httpx.get(audio_url, timeout=120.0, follow_redirects=True)
        resp.raise_for_status()

        suffix = Path(audio_url.split("?")[0]).suffix or ".wav"
        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        tmp.write(resp.content)
        tmp.close()
        return tmp.name

    def _audio_to_base64(self, waveform, sample_rate: int = SAMPLE_RATE) -> str:
        """Convert a waveform tensor to base64-encoded WAV."""
        import soundfile as sf
        import numpy as np

        buf = io.BytesIO()
        if hasattr(waveform, "numpy"):
            audio_np = waveform.cpu().numpy()
        else:
            audio_np = np.array(waveform)

        # Ensure shape is (samples,) or (samples, channels)
        if audio_np.ndim == 3:
            audio_np = audio_np.squeeze(0)
        if audio_np.ndim == 2 and audio_np.shape[0] <= 2:
            audio_np = audio_np.T  # (channels, samples) -> (samples, channels)

        sf.write(buf, audio_np, sample_rate, format="WAV")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    @modal.fastapi_endpoint(method="POST", label="separate-text")
    def separate_text(self, item: dict) -> dict:
        """
        Text-prompted separation.
        Input: {"audio_url": "...", "prompt": "acoustic guitar"}
        Output: {"target": "<base64 wav>", "residual": "<base64 wav>"}
        """
        audio_url = item["audio_url"]
        prompt = item["prompt"]

        audio_path = self._download_audio(audio_url)
        try:
            result = self.model.separate_by_text(
                audio_path=audio_path,
                text_prompt=prompt,
            )
            return {
                "target": self._audio_to_base64(result["target"]),
                "residual": self._audio_to_base64(result["residual"]),
            }
        finally:
            Path(audio_path).unlink(missing_ok=True)

    @modal.fastapi_endpoint(method="POST", label="separate-stems")
    def separate_stems(self, item: dict) -> dict:
        """
        Fixed 4-stem separation (like Demucs).
        Input: {"audio_url": "..."}
        Output: {"vocals": "<base64>", "bass": "<base64>", "drums": "<base64>", "other": "<base64>"}
        """
        audio_url = item["audio_url"]

        audio_path = self._download_audio(audio_url)
        try:
            result = self.model.separate_stems(audio_path=audio_path)
            return {
                stem_name: self._audio_to_base64(waveform)
                for stem_name, waveform in result.items()
            }
        finally:
            Path(audio_path).unlink(missing_ok=True)

    @modal.fastapi_endpoint(method="POST", label="separate-span")
    def separate_span(self, item: dict) -> dict:
        """
        Span-prompted separation.
        Input: {"audio_url": "...", "start_sec": 2.0, "end_sec": 4.5}
        Output: {"target": "<base64 wav>", "residual": "<base64 wav>"}
        """
        audio_url = item["audio_url"]
        start_sec = float(item["start_sec"])
        end_sec = float(item["end_sec"])

        audio_path = self._download_audio(audio_url)
        try:
            result = self.model.separate_by_span(
                audio_path=audio_path,
                start_sec=start_sec,
                end_sec=end_sec,
            )
            return {
                "target": self._audio_to_base64(result["target"]),
                "residual": self._audio_to_base64(result["residual"]),
            }
        finally:
            Path(audio_path).unlink(missing_ok=True)

    @modal.fastapi_endpoint(method="GET", label="health")
    def health(self) -> dict:
        """Health check endpoint."""
        return {"status": "ok", "model": MODEL_ID}
