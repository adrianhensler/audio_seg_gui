"""
Modal serverless endpoint for Meta SAM Audio.

Model weights are baked into the container image at build time,
so cold starts only need to load from disk (no HuggingFace download).

Deploy:
    modal deploy modal_endpoint/sam_audio_app.py

Test:
    curl -L https://adrianhensler--health.modal.run
"""

import base64
import io
import logging
import tempfile
from pathlib import Path

import modal

logger = logging.getLogger(__name__)

app = modal.App("sam-audio-endpoint")

hf_secret = modal.Secret.from_name("huggingface-token")

MODEL_ID = "facebook/sam-audio-base"
MODEL_DIR = "/models/sam-audio"


def download_model():
    """Download model weights at image build time."""
    import os
    os.environ["HF_HOME"] = MODEL_DIR
    os.environ["TRANSFORMERS_CACHE"] = MODEL_DIR
    from sam_audio import SAMAudio, SAMAudioProcessor
    SAMAudio.from_pretrained(MODEL_ID, cache_dir=MODEL_DIR)
    SAMAudioProcessor.from_pretrained(MODEL_ID)


image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("git", "ffmpeg", "libsndfile1")
    .pip_install(
        "fastapi[standard]",
        "torch>=2.1",
        "torchaudio>=2.1",
        "soundfile",
        "httpx",
        "numpy",
        "huggingface_hub>=0.26,<1.0",
        "transformers>=4.40,<5.0",
    )
    .pip_install(
        "sam_audio @ git+https://github.com/facebookresearch/sam-audio.git",
    )
    .run_function(download_model, secrets=[hf_secret])
)


@app.cls(
    image=image,
    gpu="A100-40GB",
    secrets=[hf_secret],
    scaledown_window=900,
    timeout=600,
    memory=16384,
)
class SAMAudioInference:
    """GPU-backed SAM Audio inference with web endpoints."""

    @modal.enter()
    def load_model(self):
        """Load SAM Audio model from baked-in weights into GPU memory."""
        import os
        import torch

        os.environ["HF_HOME"] = MODEL_DIR
        os.environ["TRANSFORMERS_CACHE"] = MODEL_DIR
        os.environ["HF_HUB_OFFLINE"] = "1"

        from sam_audio import SAMAudio, SAMAudioProcessor

        logger.info("Loading SAM Audio model: %s", MODEL_ID)
        self.device = "cuda" if torch.cuda.is_available() else "cpu"

        self.model = SAMAudio.from_pretrained(MODEL_ID, cache_dir=MODEL_DIR)
        self.processor = SAMAudioProcessor.from_pretrained(MODEL_ID)
        self.model = self.model.eval().to(self.device)
        self.sample_rate = self.processor.audio_sampling_rate

        logger.info("SAM Audio model loaded on %s (sample_rate=%d)", self.device, self.sample_rate)

    def _download_audio(self, audio_url: str) -> str:
        """Download audio from URL or data URI to a temp file, return path."""
        if audio_url.startswith("data:"):
            # Handle base64 data URI: data:audio/wav;base64,...
            header, b64_data = audio_url.split(",", 1)
            suffix = ".wav"
            if "audio/" in header:
                ext = header.split("audio/")[1].split(";")[0]
                suffix = f".{ext}"
            content = base64.b64decode(b64_data)
        else:
            import httpx
            resp = httpx.get(
                audio_url,
                timeout=120.0,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (compatible; SAMAudio/1.0)"},
            )
            resp.raise_for_status()
            suffix = Path(audio_url.split("?")[0]).suffix or ".wav"
            content = resp.content

        tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
        tmp.write(content)
        tmp.close()
        return tmp.name

    def _tensor_to_base64(self, tensor) -> str:
        """Convert a waveform tensor to base64-encoded WAV."""
        import soundfile as sf

        buf = io.BytesIO()
        # Model returns a list for batch processing; take first element
        if isinstance(tensor, list):
            tensor = tensor[0]
        audio = tensor.cpu()

        if audio.ndim == 3:
            audio = audio.squeeze(0)

        audio_np = audio.numpy()

        if audio_np.ndim == 2 and audio_np.shape[0] <= 2:
            audio_np = audio_np.T

        sf.write(buf, audio_np, self.sample_rate, format="WAV")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    @modal.fastapi_endpoint(method="POST", label="separate-text")
    def separate_text(self, item: dict) -> dict:
        """
        Text-prompted separation.
        Input: {"audio_url": "...", "prompt": "acoustic guitar"}
        Output: {"target": "<base64 wav>", "residual": "<base64 wav>"}
        """
        import torch

        audio_path = self._download_audio(item["audio_url"])
        try:
            batch = self.processor(
                audios=[audio_path],
                descriptions=[item["prompt"]],
            ).to(self.device)

            with torch.inference_mode():
                result = self.model.separate(batch, predict_spans=False, reranking_candidates=1)

            return {
                "target": self._tensor_to_base64(result.target),
                "residual": self._tensor_to_base64(result.residual),
            }
        finally:
            Path(audio_path).unlink(missing_ok=True)

    @modal.fastapi_endpoint(method="POST", label="separate-stems")
    def separate_stems(self, item: dict) -> dict:
        """
        4-stem separation (like Demucs).
        Input: {"audio_url": "..."}
        Output: {"vocals": "<base64>", "bass": "<base64>", "drums": "<base64>", "other": "<base64>"}
        """
        import torch

        audio_path = self._download_audio(item["audio_url"])
        try:
            stems = {}
            stem_descriptions = {
                "vocals": "vocals singing voice",
                "drums": "drums percussion",
                "bass": "bass guitar bass line",
                "other": "other instruments melody",
            }
            for stem_name, description in stem_descriptions.items():
                batch = self.processor(
                    audios=[audio_path],
                    descriptions=[description],
                ).to(self.device)

                with torch.inference_mode():
                    result = self.model.separate(batch, predict_spans=False, reranking_candidates=1)

                stems[stem_name] = self._tensor_to_base64(result.target)
                del batch, result
                torch.cuda.empty_cache()

            return stems
        finally:
            Path(audio_path).unlink(missing_ok=True)

    @modal.fastapi_endpoint(method="POST", label="separate-span")
    def separate_span(self, item: dict) -> dict:
        """
        Span-prompted separation.
        Input: {"audio_url": "...", "start_sec": 2.0, "end_sec": 4.5}
        Output: {"target": "<base64 wav>", "residual": "<base64 wav>"}
        """
        import torch

        audio_path = self._download_audio(item["audio_url"])
        start_sec = float(item["start_sec"])
        end_sec = float(item["end_sec"])
        try:
            batch = self.processor(
                audios=[audio_path],
                descriptions=["target sound"],
                anchors=[[["+", start_sec, end_sec]]],
            ).to(self.device)

            with torch.inference_mode():
                result = self.model.separate(batch, predict_spans=False, reranking_candidates=1)

            return {
                "target": self._tensor_to_base64(result.target),
                "residual": self._tensor_to_base64(result.residual),
            }
        finally:
            Path(audio_path).unlink(missing_ok=True)

    @modal.fastapi_endpoint(method="GET", label="health")
    def health(self) -> dict:
        """Health check endpoint."""
        return {"status": "ok", "model": MODEL_ID, "sample_rate": self.sample_rate}
