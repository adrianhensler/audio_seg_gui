"""File upload routes."""

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.models.file import AudioFile
from app.schemas.file import AudioFileResponse
from app.api.deps import get_current_user
from app.config import get_settings
from app.services.file_storage import save_upload
from app.services.audio_processing import get_audio_info

settings = get_settings()
router = APIRouter(prefix="/api/v1/upload", tags=["upload"])


@router.post("/file", response_model=AudioFileResponse, status_code=201)
async def upload_file(
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Validate file type
    if file.filename:
        ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
        if ext not in settings.ALLOWED_AUDIO_FORMATS:
            raise HTTPException(status_code=400, detail=f"Unsupported format: {ext}")

    # Read and check size
    content = await file.read()
    size_mb = len(content) / (1024 * 1024)
    if size_mb > settings.MAX_UPLOAD_SIZE_MB:
        raise HTTPException(status_code=400, detail=f"File too large ({size_mb:.1f}MB > {settings.MAX_UPLOAD_SIZE_MB}MB)")

    # Save to storage
    filename, file_path = save_upload(content, file.filename or "audio.wav", user.id)

    # Get audio metadata
    info = get_audio_info(file_path)

    audio_file = AudioFile(
        user_id=user.id,
        filename=filename,
        original_filename=file.filename or "audio.wav",
        file_path=file_path,
        file_size=len(content),
        duration_seconds=info.get("duration"),
        file_type="upload",
        mime_type=file.content_type,
        metadata_json=info if info else None,
    )
    db.add(audio_file)
    await db.commit()
    await db.refresh(audio_file)
    return audio_file
