"""Database-backed application document attachments."""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import LargeBinary
from sqlmodel import Field, SQLModel


class ApplicationAttachment(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    application_id: int = Field(foreign_key="application.id", index=True)
    attachment_type: str = Field(index=True)
    filename: str
    content_type: str
    size_bytes: int
    data: bytes = Field(sa_type=LargeBinary)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
