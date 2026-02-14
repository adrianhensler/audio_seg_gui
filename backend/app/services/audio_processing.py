"""
Audio processing via ffmpeg.

Replicates mixing from /home/adrian/code/audio_seg/generate-audio.sh lines 183-197.
"""

import json
import logging
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)


def mix_audio_files(
    input_files: list[dict],
    output_path: str,
    target_duration: int = 15,
    sample_rate: int = 44100,
) -> str:
    """
    Mix multiple audio files with individual volume controls.

    input_files: [{"path": str, "volume": float}, ...]
    """
    if not input_files:
        raise ValueError("No input files provided")
    if len(input_files) > 10:
        raise ValueError("Maximum 10 input files supported")

    cmd = ["ffmpeg", "-y"]

    for f in input_files:
        cmd.extend(["-i", f["path"]])

    # Build filter_complex
    filter_parts = []
    for idx, f in enumerate(input_files):
        vol = f.get("volume", 1.0)
        filter_parts.append(
            f"[{idx}:a]aresample={sample_rate},"
            f"aformat=sample_fmts=fltp,"
            f"apad=whole_dur={target_duration},"
            f"atrim=0:{target_duration},"
            f"volume={vol}[a{idx}]"
        )

    labels = "".join(f"[a{i}]" for i in range(len(input_files)))
    filter_parts.append(
        f"{labels}amix=inputs={len(input_files)}:duration=longest:normalize=0[out]"
    )

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", "[out]",
        "-ar", str(sample_rate),
        "-ac", "1",
        output_path,
    ])

    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stderr}")

    out = Path(output_path)
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("ffmpeg produced empty output")

    return output_path


def get_audio_info(file_path: str) -> dict:
    """Get audio file metadata using ffprobe."""
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        file_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        logger.warning("ffprobe failed for %s: %s", file_path, result.stderr)
        return {}

    data = json.loads(result.stdout)
    audio_stream = next(
        (s for s in data.get("streams", []) if s.get("codec_type") == "audio"),
        None,
    )
    return {
        "duration": float(data.get("format", {}).get("duration", 0)),
        "size": int(data.get("format", {}).get("size", 0)),
        "sample_rate": int(audio_stream.get("sample_rate", 0)) if audio_stream else 0,
        "channels": int(audio_stream.get("channels", 0)) if audio_stream else 0,
        "codec": audio_stream.get("codec_name") if audio_stream else None,
    }
