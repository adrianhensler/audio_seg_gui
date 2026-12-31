"""File storage service."""

import os
import uuid
from pathlib import Path

from app.config import get_settings

settings = get_settings()


def ensure_storage_dirs():
    """Create storage directories if they don't exist."""
    for subdir in ("uploads", "generated", "mixed", "separated", "images"):
        Path(settings.STORAGE_PATH, subdir).mkdir(parents=True, exist_ok=True)


def save_upload(content: bytes, original_filename: str, user_id: int) -> tuple[str, str]:
    """
    Save an uploaded file to storage.
    Returns (filename, file_path).
    """
    ensure_storage_dirs()
    ext = Path(original_filename).suffix
    filename = f"{user_id}_{uuid.uuid4().hex}{ext}"
    file_path = os.path.join(settings.STORAGE_PATH, "uploads", filename)
    with open(file_path, "wb") as f:
        f.write(content)
    return filename, file_path


def get_stem_path(job_id: int, stem_name: str, ext: str = "mp3") -> str:
    """Get the path for a separated stem file."""
    ensure_storage_dirs()
    return os.path.join(settings.STORAGE_PATH, "separated", f"{job_id}_{stem_name}.{ext}")


def get_generated_path(user_id: int, job_type: str, ext: str = "wav") -> str:
    """Get the path for a generated audio file."""
    ensure_storage_dirs()
    filename = f"{user_id}_{uuid.uuid4().hex}.{ext}"
    return os.path.join(settings.STORAGE_PATH, "generated", filename)


def get_mixed_path(job_id: int) -> str:
    """Get the path for a mixed audio file."""
    ensure_storage_dirs()
    return os.path.join(settings.STORAGE_PATH, "mixed", f"mix_{job_id}.wav")


def get_image_path(user_id: int, operation: str, ext: str = "png") -> str:
    """Get the path for a processed image file."""
    ensure_storage_dirs()
    filename = f"{user_id}_{uuid.uuid4().hex}_{operation}.{ext}"
    return os.path.join(settings.STORAGE_PATH, "images", filename)


def delete_file(file_path: str) -> bool:
    """Delete a file from storage. Returns True if deleted."""
    try:
        os.remove(file_path)
        return True
    except OSError:
        return False
