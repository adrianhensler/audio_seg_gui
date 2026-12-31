"""File library management routes."""

import os
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.user import User
from app.models.file import AudioFile, FileTag, file_tag_association
from app.schemas.file import AudioFileResponse, AudioFileUpdate, FileTagCreate, FileTagResponse
from app.api.deps import get_current_user
from app.services.file_storage import delete_file
from app.utils.security import decode_access_token

router = APIRouter(prefix="/api/v1/library", tags=["library"])


@router.get("/files", response_model=list[AudioFileResponse])
async def list_files(
    file_type: str | None = None,
    category: str | None = None,
    search: str | None = None,
    tag_id: int | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = select(AudioFile).where(AudioFile.user_id == user.id)

    if file_type:
        query = query.where(AudioFile.file_type == file_type)
    if category:
        query = query.where(AudioFile.file_category == category)
    if search:
        query = query.where(AudioFile.original_filename.ilike(f"%{search}%"))
    if tag_id:
        query = query.join(file_tag_association).where(file_tag_association.c.tag_id == tag_id)

    query = query.order_by(AudioFile.created_at.desc()).offset(offset).limit(limit)
    result = await db.execute(query)
    return result.scalars().all()


@router.get("/files/{file_id}", response_model=AudioFileResponse)
async def get_file(
    file_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id, AudioFile.user_id == user.id)
    )
    audio_file = result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")
    return audio_file


@router.get("/files/{file_id}/download")
async def download_file(
    file_id: int,
    request: Request,
    token: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
):
    """Download a file. Accepts auth via Authorization header or ?token= query param."""
    user = None
    # Try query param token
    auth_token = token
    # Fall back to Authorization header
    if not auth_token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            auth_token = auth_header[7:]

    if auth_token:
        payload = decode_access_token(auth_token)
        if payload and payload.get("username"):
            result = await db.execute(select(User).where(User.username == payload["username"]))
            user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")

    result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id, AudioFile.user_id == user.id)
    )
    audio_file = result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")

    file_path = audio_file.file_path
    file_size = os.path.getsize(file_path)

    # Check if client requests a range (for audio seeking/streaming)
    range_header = request.headers.get("range")

    if range_header:
        # Parse range header per RFC 7233
        # Supports: bytes=start-end, bytes=start-, bytes=-suffix
        # Does NOT support multi-range (bytes=0-100,200-300) - falls back to full file
        try:
            if not range_header.startswith("bytes="):
                raise ValueError("Invalid range unit")

            range_spec = range_header[6:]  # Remove "bytes="

            # Reject multi-range requests (not commonly used for audio)
            if "," in range_spec:
                # Fall back to full file for multi-range requests
                range_header = None
            else:
                parts = range_spec.split("-", 1)

                if parts[0] and parts[1]:
                    # bytes=start-end
                    start = int(parts[0])
                    end = int(parts[1])
                elif parts[0] and not parts[1]:
                    # bytes=start- (from start to end of file)
                    start = int(parts[0])
                    end = file_size - 1
                elif not parts[0] and parts[1]:
                    # bytes=-suffix (last N bytes)
                    suffix_length = int(parts[1])
                    start = max(0, file_size - suffix_length)
                    end = file_size - 1
                else:
                    raise ValueError("Invalid range format")

                # Validate range bounds per RFC 7233
                if start < 0 or end < 0:
                    raise ValueError("Negative range values")
                if start >= file_size:
                    # Range not satisfiable
                    raise HTTPException(
                        status_code=416,
                        headers={
                            "Content-Range": f"bytes */{file_size}",
                        },
                    )

                # Clamp end to file size
                end = min(end, file_size - 1)

                # Ensure valid range
                if start > end:
                    raise ValueError("Invalid range: start > end")

                chunk_size = end - start + 1
        except (ValueError, IndexError) as e:
            # Invalid range header - ignore and return full file
            range_header = None

    # If we have a valid range, stream it
    if range_header:
        # Stream the requested range
        def iter_file_range():
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = chunk_size
                while remaining > 0:
                    chunk = f.read(min(8192, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(chunk_size),
            "Content-Disposition": f'inline; filename="{audio_file.original_filename}"',
        }

        return StreamingResponse(
            iter_file_range(),
            status_code=206,  # Partial Content
            headers=headers,
            media_type=audio_file.mime_type or "audio/mpeg",
        )

    # No range request - return full file with range support headers
    return FileResponse(
        file_path,
        filename=audio_file.original_filename,
        media_type=audio_file.mime_type or "audio/mpeg",
        headers={
            "Accept-Ranges": "bytes",
            "Cache-Control": "public, max-age=3600",
        },
    )


@router.put("/files/{file_id}", response_model=AudioFileResponse)
async def update_file(
    file_id: int,
    data: AudioFileUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id, AudioFile.user_id == user.id)
    )
    audio_file = result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")

    if data.original_filename is not None:
        audio_file.original_filename = data.original_filename
    if data.metadata_json is not None:
        audio_file.metadata_json = data.metadata_json

    await db.commit()
    await db.refresh(audio_file)
    return audio_file


@router.delete("/files/{file_id}", status_code=204)
async def delete_file_endpoint(
    file_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id, AudioFile.user_id == user.id)
    )
    audio_file = result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")

    delete_file(audio_file.file_path)
    await db.delete(audio_file)
    await db.commit()


# ── Tags ─────────────────────────────────────────────────────────────

@router.post("/tags", response_model=FileTagResponse, status_code=201)
async def create_tag(
    data: FileTagCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    tag = FileTag(user_id=user.id, name=data.name, color=data.color)
    db.add(tag)
    await db.commit()
    await db.refresh(tag)
    return tag


@router.get("/tags", response_model=list[FileTagResponse])
async def list_tags(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    result = await db.execute(select(FileTag).where(FileTag.user_id == user.id))
    return result.scalars().all()


@router.post("/files/{file_id}/tags/{tag_id}", status_code=204)
async def add_tag_to_file(
    file_id: int,
    tag_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    file_result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id, AudioFile.user_id == user.id)
    )
    audio_file = file_result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")

    tag_result = await db.execute(
        select(FileTag).where(FileTag.id == tag_id, FileTag.user_id == user.id)
    )
    tag = tag_result.scalar_one_or_none()
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")

    audio_file.tags.append(tag)
    await db.commit()


@router.delete("/files/{file_id}/tags/{tag_id}", status_code=204)
async def remove_tag_from_file(
    file_id: int,
    tag_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    file_result = await db.execute(
        select(AudioFile).where(AudioFile.id == file_id, AudioFile.user_id == user.id)
    )
    audio_file = file_result.scalar_one_or_none()
    if not audio_file:
        raise HTTPException(status_code=404, detail="File not found")

    tag_result = await db.execute(
        select(FileTag).where(FileTag.id == tag_id, FileTag.user_id == user.id)
    )
    tag = tag_result.scalar_one_or_none()
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")

    if tag in audio_file.tags:
        audio_file.tags.remove(tag)
        await db.commit()
