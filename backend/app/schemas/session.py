from datetime import datetime
from pydantic import BaseModel


class SessionCreate(BaseModel):
    name: str
    description: str | None = None


class SessionUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    job_ids: list[int] | None = None
    file_ids: list[int] | None = None


class SessionResponse(BaseModel):
    id: int
    user_id: int
    name: str
    description: str | None = None
    job_ids: list | None = None
    file_ids: list | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
