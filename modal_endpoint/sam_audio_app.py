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

MODEL_ID = "facebook/sam-audio-small"
MODEL_DIR = "/models/sam-audio"


def download_model():
    """Download model weights at image build time."""
    import os
    os.environ["HF_HOME"] = MODEL_DIR
    os.environ["TRANSFORMERS_CACHE"] = MODEL_DIR
    from sam_audio import SAMAudio, SAMAudioProcessor
    SAMAudio.from_pretrained(MODEL_ID, cache_dir=MODEL_DIR, span_predictor=None)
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
    gpu="A100-80GB",
    secrets=[hf_secret],
    scaledown_window=900,
    timeout=600,
    memory=49152,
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

        self.model = SAMAudio.from_pretrained(MODEL_ID, cache_dir=MODEL_DIR, span_predictor=None)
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
        audio = tensor.cpu().float()

        if audio.ndim == 3:
            audio = audio.squeeze(0)

        audio_np = audio.numpy()

        if audio_np.ndim == 2 and audio_np.shape[0] <= 2:
            audio_np = audio_np.T

        sf.write(buf, audio_np, self.sample_rate, format="WAV")
        return base64.b64encode(buf.getvalue()).decode("ascii")

    def _separate_chunked(self, audio_path: str, description: str, anchors=None):
        """
        Separate audio with chunking for long files to avoid OOM.

        For audio <= 45s, processes directly. For longer audio, splits into
        30s chunks with 5s overlap and crossfades the results.

        Returns (target_tensor, residual_tensor) on CPU.
        """
        import contextlib
        import torch
        import torchaudio

        amp_ctx = torch.autocast("cuda", dtype=torch.float16) if self.device == "cuda" else contextlib.nullcontext()

        CHUNK_SEC = 30
        OVERLAP_SEC = 5
        MAX_DIRECT_SEC = 45

        def ensure_2d(t):
            """Normalize tensor to (channels, samples) shape."""
            if isinstance(t, list):
                t = t[0]
            t = t.cpu()
            if t.ndim == 3:
                t = t.squeeze(0)  # (1, C, S) -> (C, S)
            if t.ndim == 1:
                t = t.unsqueeze(0)  # (S,) -> (1, S)
            return t

        waveform, orig_sr = torchaudio.load(audio_path)
        if orig_sr != self.sample_rate:
            waveform = torchaudio.functional.resample(waveform, orig_sr, self.sample_rate)

        total_samples = waveform.shape[-1]
        total_sec = total_samples / self.sample_rate

        # Short audio: process directly (existing path)
        if total_sec <= MAX_DIRECT_SEC:
            if anchors is not None:
                batch = self.processor(
                    audios=[audio_path],
                    descriptions=[description],
                    anchors=anchors,
                ).to(self.device)
            else:
                batch = self.processor(
                    audios=[audio_path],
                    descriptions=[description],
                ).to(self.device)

            with torch.inference_mode(), amp_ctx:
                result = self.model.separate(batch, predict_spans=False, reranking_candidates=1)

            target = ensure_2d(result.target)
            residual = ensure_2d(result.residual)
            del batch, result
            torch.cuda.empty_cache()
            return target, residual

        # Long audio: chunk and crossfade
        logger.info("Chunking %.1fs audio into %ds chunks with %ds overlap", total_sec, CHUNK_SEC, OVERLAP_SEC)

        chunk_samples = CHUNK_SEC * self.sample_rate
        overlap_samples = OVERLAP_SEC * self.sample_rate
        step_samples = chunk_samples - overlap_samples

        # Collect chunk results
        target_chunks = []
        residual_chunks = []
        offset = 0

        while offset < total_samples:
            end = min(offset + chunk_samples, total_samples)
            chunk_waveform = waveform[:, offset:end]

            # For anchor-based separation, check if any anchors overlap this chunk
            if anchors is not None:
                chunk_start_sec = offset / self.sample_rate
                chunk_end_sec = end / self.sample_rate
                adjusted_anchors = []
                for anchor_group in anchors:
                    adjusted_group = []
                    for sign, a_start, a_end in anchor_group:
                        rel_start = max(0.0, a_start - chunk_start_sec)
                        rel_end = min(chunk_end_sec - chunk_start_sec, a_end - chunk_start_sec)
                        if rel_end > rel_start:
                            adjusted_group.append([sign, rel_start, rel_end])
                    if adjusted_group:
                        adjusted_anchors.append(adjusted_group)

                if not adjusted_anchors:
                    # No anchors overlap this chunk — pass through as
                    # silent target + original audio as residual
                    target_chunks.append(torch.zeros_like(chunk_waveform))
                    residual_chunks.append(chunk_waveform)
                    if end >= total_samples:
                        break
                    offset += step_samples
                    continue

            # Save chunk to temp WAV for the processor
            chunk_tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
            torchaudio.save(chunk_tmp.name, chunk_waveform, self.sample_rate)
            chunk_tmp.close()

            try:
                if anchors is not None:
                    batch = self.processor(
                        audios=[chunk_tmp.name],
                        descriptions=[description],
                        anchors=adjusted_anchors,
                    ).to(self.device)
                else:
                    batch = self.processor(
                        audios=[chunk_tmp.name],
                        descriptions=[description],
                    ).to(self.device)

                with torch.inference_mode(), amp_ctx:
                    result = self.model.separate(batch, predict_spans=False, reranking_candidates=1)

                target_chunks.append(ensure_2d(result.target))
                residual_chunks.append(ensure_2d(result.residual))

                del batch, result
                torch.cuda.empty_cache()

            finally:
                Path(chunk_tmp.name).unlink(missing_ok=True)

            # Advance by step (chunk minus overlap), unless we hit the end
            if end >= total_samples:
                break
            offset += step_samples

        # Crossfade and concatenate chunks
        def crossfade_concat(chunks):
            if len(chunks) == 1:
                return chunks[0]

            # Build linear crossfade ramps
            fade = torch.linspace(0.0, 1.0, overlap_samples)

            result = chunks[0]
            for i in range(1, len(chunks)):
                chunk = chunks[i]
                # The overlap region: end of result, start of chunk
                result_overlap = result[:, -overlap_samples:]
                chunk_overlap = chunk[:, :overlap_samples]

                # Crossfade
                blended = result_overlap * (1.0 - fade) + chunk_overlap * fade

                # Concatenate: result without overlap tail + blended + chunk without overlap head
                result = torch.cat([result[:, :-overlap_samples], blended, chunk[:, overlap_samples:]], dim=-1)

            return result

        target = crossfade_concat(target_chunks)
        residual = crossfade_concat(residual_chunks)

        logger.info("Chunked separation complete: %d chunks, output %d samples", len(target_chunks), target.shape[-1])
        return target, residual

    @modal.fastapi_endpoint(method="POST", label="separate-text")
    def separate_text(self, item: dict) -> dict:
        """
        Text-prompted separation.
        Input: {"audio_url": "...", "prompt": "acoustic guitar"}
        Output: {"target": "<base64 wav>", "residual": "<base64 wav>"}
        """
        audio_path = self._download_audio(item["audio_url"])
        try:
            target, residual = self._separate_chunked(audio_path, item["prompt"])
            return {
                "target": self._tensor_to_base64(target),
                "residual": self._tensor_to_base64(residual),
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
                target, _ = self._separate_chunked(audio_path, description)
                stems[stem_name] = self._tensor_to_base64(target)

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
        audio_path = self._download_audio(item["audio_url"])
        start_sec = float(item["start_sec"])
        end_sec = float(item["end_sec"])
        try:
            target, residual = self._separate_chunked(
                audio_path, "target sound",
                anchors=[[["+", start_sec, end_sec]]],
            )
            return {
                "target": self._tensor_to_base64(target),
                "residual": self._tensor_to_base64(residual),
            }
        finally:
            Path(audio_path).unlink(missing_ok=True)

    @modal.fastapi_endpoint(method="GET", label="health")
    def health(self) -> dict:
        """Health check endpoint."""
        return {"status": "ok", "model": MODEL_ID, "sample_rate": self.sample_rate}
