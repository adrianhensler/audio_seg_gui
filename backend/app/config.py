from pydantic_settings import BaseSettings
from functools import lru_cache
from pathlib import Path


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "Audio Segmentation API"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = False
    SECRET_KEY: str = "change-me"

    # JWT
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24  # 24 hours

    # Database
    DATABASE_URL: str = "postgresql+asyncpg://audio_seg:changeme@localhost:5432/audio_seg"

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Replicate
    REPLICATE_API_TOKEN: str = ""

    # Replicate model versions
    DEMUCS_VERSION: str = "25a173108cff36ef9f80f854c162d01df9e6528be175794b81158fa03836d953"
    STABLE_AUDIO_VERSION: str = "9aff84a639f96d0f7e6081cdea002d15133d0043727f849c40abdd166b7c75a8"
    TTS_MODEL: str = "minimax/speech-02-turbo"
    WHISPER_VERSION: str = "3c08daf437fe359eb158a5123c395673f0a113dd8b4bd01ddce5936850e2a981"

    # Modal SAM Audio (base workspace URL prefix, e.g. "https://adrianhensler")
    MODAL_SAM_AUDIO_URL: str = ""

    # Image editing model identifiers (owner/model format, latest version resolved by Replicate)
    IMAGE_BG_REMOVAL_MODEL: str = "lucataco/remove-bg"
    IMAGE_UPSCALE_MODEL: str = "nightmareai/real-esrgan"
    IMAGE_COLORIZE_MODEL: str = "arielreplicate/deoldify_image"
    IMAGE_FACE_RESTORE_MODEL: str = "tencentarc/gfpgan"
    IMAGE_SAM_MODEL: str = "meta/sam-2"
    IMAGE_GROUNDED_SAM_MODEL: str = "adirik/grounded-sam-2"
    IMAGE_INPAINT_MODEL: str = "stability-ai/stable-diffusion-2-inpainting"

    # File Storage
    STORAGE_PATH: str = str(Path(__file__).resolve().parent.parent.parent / "storage")
    MAX_UPLOAD_SIZE_MB: int = 100
    ALLOWED_AUDIO_FORMATS: list[str] = [
        "mp3", "wav", "flac", "ogg", "m4a", "aac", "wma", "aiff",
    ]

    # Celery
    CELERY_BROKER_URL: str = "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/0"

    model_config = {"env_file": ".env", "case_sensitive": True}


@lru_cache()
def get_settings() -> Settings:
    return Settings()
