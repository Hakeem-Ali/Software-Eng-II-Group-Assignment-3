"""SMTP transport and worker for queued email notifications."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

from sqlmodel import Session

from app.config import Settings, get_settings
from app.database import engine
from app.repositories.notification import NotificationRepository
from app.repositories.unit_of_work import SqlModelUnitOfWork, UnitOfWork
from app.repositories.user import UserRepository

logger = logging.getLogger(__name__)


class EmailTransport(Protocol):
    def send(self, recipient: str, subject: str, body: str) -> None: ...


class SMTPEmailTransport:
    def __init__(self, settings: Settings):
        self.settings = settings

    def send(self, recipient: str, subject: str, body: str) -> None:
        settings = self.settings
        if not settings.smtp_host or not settings.smtp_from_email:
            raise RuntimeError("SMTP_HOST and SMTP_FROM_EMAIL must be configured")
        password = settings.smtp_password.get_secret_value()
        if settings.smtp_username and not password:
            raise RuntimeError("SMTP_PASSWORD is required when SMTP_USERNAME is set")

        message = EmailMessage()
        message["From"] = settings.smtp_from_email
        message["To"] = recipient
        message["Subject"] = subject
        message.set_content(body)

        with smtplib.SMTP(
            settings.smtp_host,
            settings.smtp_port,
            timeout=settings.smtp_timeout_seconds,
        ) as client:
            client.ehlo()
            if settings.smtp_starttls:
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
            if settings.smtp_username:
                client.login(settings.smtp_username, password)
            client.send_message(message)


class NotificationDeliveryWorker:
    def __init__(
        self,
        notifications: NotificationRepository,
        users: UserRepository,
        unit_of_work: UnitOfWork,
        transport: EmailTransport,
    ):
        self.notifications = notifications
        self.users = users
        self.unit_of_work = unit_of_work
        self.transport = transport

    def deliver_pending(self, *, limit: int = 100) -> dict[str, int]:
        if limit < 1:
            raise ValueError("limit must be positive")
        claimed = sent = failed = 0
        while claimed < limit:
            deliveries = self.notifications.claim_email_deliveries(1)
            if not deliveries:
                break
            delivery, notification = deliveries[0]
            notification_id = delivery.notification_id
            self.unit_of_work.commit()
            claimed += 1
            try:
                recipient = self.users.get_by_id(notification.user_id)
                if recipient is None:
                    raise LookupError("notification recipient not found")
                self.transport.send(
                    str(recipient.email),
                    "HireBoard notification",
                    notification.text,
                )
            except Exception as exc:  # noqa: BLE001 - persist transport failures
                self.notifications.mark_email_failed(
                    notification_id, type(exc).__name__
                )
                self.unit_of_work.commit()
                logger.error(
                    "Email delivery failed for notification %s (%s)",
                    notification_id,
                    type(exc).__name__,
                )
                failed += 1
            else:
                self.notifications.mark_email_delivered(notification_id)
                self.unit_of_work.commit()
                sent += 1
        return {"claimed": claimed, "sent": sent, "failed": failed}


def deliver_queued_notifications(*, limit: int = 100) -> dict[str, int]:
    """Run one outbox batch using the app database and configured SMTP relay."""
    settings = get_settings()
    if not settings.smtp_host or not settings.smtp_from_email:
        logger.info("Email delivery is disabled until SMTP settings are configured")
        return {"claimed": 0, "sent": 0, "failed": 0}

    with Session(engine) as session:
        notifications = NotificationRepository(session)
        retried = notifications.retry_failed_email_deliveries()
        if retried:
            session.commit()
        worker = NotificationDeliveryWorker(
            notifications=notifications,
            users=UserRepository(session),
            unit_of_work=SqlModelUnitOfWork(session),
            transport=SMTPEmailTransport(settings),
        )
        return worker.deliver_pending(limit=limit)
