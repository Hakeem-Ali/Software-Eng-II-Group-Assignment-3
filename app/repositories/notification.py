"""Persistence operations for notifications and their email outbox."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, update
from sqlmodel import Session, select

from app.models.notification import (
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryStatus,
)


class NotificationRepository:
    def __init__(self, db: Session):
        self.db = db

    def add(self, notification: Notification) -> Notification:
        return self.add_many([notification])[0]

    def add_many(self, notifications: list[Notification]) -> list[Notification]:
        if not notifications:
            return notifications
        self.db.add_all(notifications)
        self.db.flush()
        deliveries = [
            NotificationDelivery(notification_id=notification.id)
            for notification in notifications
            if notification.channel == NotificationChannel.EMAIL
        ]
        if deliveries:
            self.db.add_all(deliveries)
            self.db.flush()
        return notifications

    def claim_email_deliveries(
        self,
        limit: int,
        *,
        now: datetime | None = None,
        stale_after: timedelta = timedelta(minutes=10),
    ) -> list[tuple[NotificationDelivery, Notification]]:
        if limit < 1:
            raise ValueError("limit must be positive")
        claimed_at = now or datetime.now(timezone.utc)
        eligible = or_(
            NotificationDelivery.status == NotificationDeliveryStatus.PENDING,
            (
                (NotificationDelivery.status == NotificationDeliveryStatus.SENDING)
                & (
                    NotificationDelivery.updated_at
                    < claimed_at - stale_after
                )
            ),
        )
        candidates = (
            select(NotificationDelivery.notification_id)
            .where(eligible)
            .order_by(NotificationDelivery.notification_id)
            .limit(limit)
        )
        statement = (
            update(NotificationDelivery)
            .where(
                NotificationDelivery.notification_id.in_(candidates),
                eligible,
            )
            .values(
                status=NotificationDeliveryStatus.SENDING,
                attempts=NotificationDelivery.attempts + 1,
                last_error=None,
                updated_at=claimed_at,
            )
            .returning(NotificationDelivery.notification_id)
        )
        claimed_ids = self.db.execute(statement).scalars().all()
        if not claimed_ids:
            return []
        return self.db.exec(
            select(NotificationDelivery, Notification)
            .join(
                Notification,
                Notification.id == NotificationDelivery.notification_id,
            )
            .where(NotificationDelivery.notification_id.in_(claimed_ids))
            .order_by(NotificationDelivery.notification_id)
        ).all()

    def mark_email_delivered(
        self, notification_id: int, *, now: datetime | None = None
    ) -> None:
        delivery = self.db.get(NotificationDelivery, notification_id)
        if delivery is None:
            raise LookupError(f"delivery for notification {notification_id} not found")
        delivery.status = NotificationDeliveryStatus.SENT
        delivery.updated_at = now or datetime.now(timezone.utc)
        delivery.last_error = None
        self.db.add(delivery)
        self.db.flush()

    def mark_email_failed(
        self,
        notification_id: int,
        error_type: str,
        *,
        now: datetime | None = None,
    ) -> None:
        delivery = self.db.get(NotificationDelivery, notification_id)
        if delivery is None:
            raise LookupError(f"delivery for notification {notification_id} not found")
        delivery.status = NotificationDeliveryStatus.FAILED
        delivery.updated_at = now or datetime.now(timezone.utc)
        delivery.last_error = error_type[:120]
        self.db.add(delivery)
        self.db.flush()

    def retry_failed_email_deliveries(self) -> int:
        statement = (
            update(NotificationDelivery)
            .where(
                NotificationDelivery.status == NotificationDeliveryStatus.FAILED
            )
            .values(
                status=NotificationDeliveryStatus.PENDING,
                last_error=None,
            )
        )
        result = self.db.execute(statement)
        self.db.flush()
        return result.rowcount or 0

    def list_for_user(self, user_id: int) -> list[Notification]:
        return self.db.exec(
            select(Notification)
            .where(Notification.user_id == user_id)
            .order_by(Notification.id)
        ).all()
