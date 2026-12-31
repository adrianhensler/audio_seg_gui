from datetime import datetime
from sqlalchemy import String, Integer, Float, DateTime, ForeignKey, Table, Column, JSON
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

file_tag_association = Table(
    "file_tag_associations",
    Base.metadata,
    Column("file_id", Integer, ForeignKey("audio_files.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", Integer, ForeignKey("file_tags.id", ondelete="CASCADE"), primary_key=True),
)


class AudioFile(Base):
    __tablename__ = "audio_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    original_filename: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str] = mapped_column(String(500))
    file_size: Mapped[int] = mapped_column(Integer)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    file_type: Mapped[str] = mapped_column(String(50), index=True)  # upload, generated, mixed, stem, image_processed
    file_category: Mapped[str] = mapped_column(String(20), default="audio", server_default="audio", nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column("metadata", JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    user = relationship("User", back_populates="files")
    tags = relationship("FileTag", secondary=file_tag_association, back_populates="files")


class FileTag(Base):
    __tablename__ = "file_tags"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    color: Mapped[str | None] = mapped_column(String(7), nullable=True)

    user = relationship("User", back_populates="tags")
    files = relationship("AudioFile", secondary=file_tag_association, back_populates="tags")
