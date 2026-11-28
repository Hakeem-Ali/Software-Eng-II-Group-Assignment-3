from datetime import datetime, timezone
from enum import StrEnum

from sqlmodel import Field, SQLModel


class NotificationChannel(StrEnum):
    EMAIL = "EMAIL"
    ON_PLATFORM = "ON_PLATFORM"


class NotificationDeliveryStatus(StrEnum):
    PENDING = "pending"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"


class Notification(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    application_id: int | None = Field(default=None, foreign_key="application.id", index=True)
    listing_id: int | None = Field(default=None, foreign_key="listing.id", index=True)
    text: str
    channel: NotificationChannel = Field(default=NotificationChannel.EMAIL)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def __init__(self, **data):
        super().__init__(**data)
        self.channel = NotificationChannel(data.get("channel", NotificationChannel.EMAIL))


class NotificationDelivery(SQLModel, table=True):
    notification_id: int = Field(
        foreign_key="notification.id", primary_key=True
    )
    status: NotificationDeliveryStatus = Field(
        default=NotificationDeliveryStatus.PENDING, index=True
    )
    attempts: int = Field(default=0)
    last_error: str | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
