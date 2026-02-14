from datetime import datetime
from pydantic import BaseModel


class SeparationRequest(BaseModel):
    file_id: int
    engine: str = "demucs"  # "demucs" or "sam_audio"
    # Demucs options
    model_name: str = "htdemucs"
    output_format: str = "mp3"
    shifts: int = 2
    overlap: float = 0.25
    # SAM Audio options
    mode: str = "stems"  # "stems", "text", or "span"
    text_prompt: str | None = None
    span_start: float | None = None
    span_end: float | None = None


class TTSRequest(BaseModel):
    text: str
    voice_id: str = "Deep_Voice_Man"
    emotion: str = "calm"
    speed: float = 1.0


class StableAudioRequest(BaseModel):
    prompt: str
    seconds_total: int = 10
    steps: int = 100
    cfg_scale: float = 7.0


class TranscribeRequest(BaseModel):
    file_id: int
    language: str | None = None  # ISO code, e.g. "en", auto-detected if None
    format: str = "plain text"  # "plain text", "srt", or "vtt"


class MixRequest(BaseModel):
    files: list[dict]  # [{"file_id": int, "volume": float}]
    output_duration: int = 15


class JobResponse(BaseModel):
    id: int
    user_id: int
    job_type: str
    status: str
    progress_percent: int
    input_data: dict
    output_data: dict | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None

    model_config = {"from_attributes": True}
