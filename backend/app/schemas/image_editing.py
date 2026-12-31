"""Request schemas for image editing operations."""

from typing import Literal, Optional
from pydantic import BaseModel


class BgRemovalRequest(BaseModel):
    file_id: int


class UpscaleRequest(BaseModel):
    file_id: int
    scale: Literal[2, 4] = 2
    face_enhance: bool = False


class ColorizeRequest(BaseModel):
    file_id: int
    render_factor: int = 35  # 7–40, controls color saturation


class FaceRestoreRequest(BaseModel):
    file_id: int
    scale: Literal[1, 2, 4] = 2


class PersonRemovalRequest(BaseModel):
    file_id: int
    mode: Literal["all", "click", "text"] = "all"
    # "click" mode: coordinates as fraction of image dimensions (0.0–1.0)
    click_x: Optional[float] = None
    click_y: Optional[float] = None
    # "text" mode: natural language description of subject to keep
    subject_description: Optional[str] = None
