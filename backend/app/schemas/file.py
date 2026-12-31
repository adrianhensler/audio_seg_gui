from datetime import datetime
from pydantic import BaseModel


class AudioFileResponse(BaseModel):
    id: int
    user_id: int
    filename: str
    original_filename: str
    file_size: int
    duration_seconds: float | None = None
    file_type: str
    file_category: str = "audio"
    mime_type: str | None = None
    metadata_json: dict | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class AudioFileUpdate(BaseModel):
    original_filename: str | None = None
    metadata_json: dict | None = None


class FileTagCreate(BaseModel):
    name: str
    color: str | None = None


class FileTagResponse(BaseModel):
    id: int
    name: str
    color: str | None = None

    model_config = {"from_attributes": True}
