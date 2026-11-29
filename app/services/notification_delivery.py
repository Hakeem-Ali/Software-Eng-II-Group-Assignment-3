"""Email transports and worker for queued notifications."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Protocol

import httpx
from sqlmodel import Session

from app.config import Settings, get_settings
from app.database import engine
from app.repositories.notification import NotificationRepository
from app.repositories.unit_of_work import SqlModelUnitOfWork, UnitOfWork
from app.repositories.user import UserRepository

logger = logging.getLogger(__name__)


def _http_error_summary(exc: httpx.HTTPStatusError) -> str:
    response = exc.response
    try:
        payload = response.json()
    except ValueError:
        payload = None

    code = payload.get("code") if isinstance(payload, dict) else None
    if not isinstance(code, str) or not code or len(code) > 40 or not all(
        char.isascii() and (char.isalnum() or char in "_-") for char in code
    ):
        code = None

    message = payload.get("message") if isinstance(payload, dict) else None
    category = None
    if isinstance(message, str):
        normalized = message.casefold()
        if "ip" in normalized and any(
            term in normalized
            for term in ("not authorized", "not allowed", "blocked", "unauthorized")
        ):
            category = "ip_rejected"
        elif any(
            term in normalized
            for term in ("key not found", "invalid api key", "api key invalid")
        ):
            category = "api_key_rejected"
        elif "permission" in normalized or "access denied" in normalized:
            category = "permission_denied"

    details = [value for value in (code, category) if value]
    suffix = f" ({'; '.join(details)})" if details else ""
    return f"HTTP {response.status_code}{suffix}"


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


class BrevoEmailTransport:
    _API_URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(self, settings: Settings):
        self.settings = settings

    def send(self, recipient: str, subject: str, body: str) -> None:
        settings = self.settings
        api_key = settings.brevo_api_key.get_secret_value()
        if not settings.email_from_email or not api_key:
            raise RuntimeError(
                "EMAIL_FROM_EMAIL and BREVO_API_KEY must be configured"
            )

        response = httpx.post(
            self._API_URL,
            headers={"api-key": api_key, "accept": "application/json"},
            json={
                "sender": {"email": settings.email_from_email},
                "to": [{"email": recipient}],
                "subject": subject,
                "textContent": body,
            },
            timeout=settings.email_api_timeout_seconds,
        )
        response.raise_for_status()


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
                error_type = (
                    _http_error_summary(exc)
                    if isinstance(exc, httpx.HTTPStatusError)
                    else type(exc).__name__
                )
                self.notifications.mark_email_failed(
                    notification_id, error_type
                )
                self.unit_of_work.commit()
                logger.error(
                    "Email delivery failed for notification %s (%s)",
                    notification_id,
                    error_type,
                )
                failed += 1
            else:
                self.notifications.mark_email_delivered(notification_id)
                self.unit_of_work.commit()
                sent += 1
        return {"claimed": claimed, "sent": sent, "failed": failed}


def deliver_queued_notifications(*, limit: int = 100) -> dict[str, int]:
    """Run one outbox batch using the configured email provider."""
    settings = get_settings()
    if not settings.email_delivery_enabled:
        logger.info("Email delivery is disabled until provider settings are configured")
        return {"claimed": 0, "sent": 0, "failed": 0}

    with Session(engine) as session:
        notifications = NotificationRepository(session)
        retried = notifications.retry_failed_email_deliveries()
        if retried:
            session.commit()
        transport: EmailTransport
        if settings.email_provider == "brevo":
            transport = BrevoEmailTransport(settings)
        else:
            transport = SMTPEmailTransport(settings)
        worker = NotificationDeliveryWorker(
            notifications=notifications,
            users=UserRepository(session),
            unit_of_work=SqlModelUnitOfWork(session),
            transport=transport,
        )
        return worker.deliver_pending(limit=limit)
