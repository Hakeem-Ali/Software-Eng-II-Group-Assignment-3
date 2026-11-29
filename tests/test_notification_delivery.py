from email.message import EmailMessage

import httpx
import pytest
from sqlmodel import select

from app.config import Settings
from app.models.notification import (
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryStatus,
)
from app.models.user import User
from app.repositories.notification import NotificationRepository
from app.repositories.unit_of_work import SqlModelUnitOfWork
from app.repositories.user import UserRepository
from app.services.notification_delivery import (
    BrevoEmailTransport,
    NotificationDeliveryWorker,
    SMTPEmailTransport,
)
from app.utilities.security import encrypt_password


def _notification_repository(test_session):
    user = User(
        username="graduate",
        email="graduate@example.com",
        password=encrypt_password("secret"),
        role="graduate",
        programme="DCIT",
    )
    test_session.add(user)
    test_session.flush()
    notification = Notification(user_id=user.id, text="A new job is available")
    repository = NotificationRepository(test_session)
    repository.add(notification)
    test_session.commit()
    return repository, user, notification


def test_email_notifications_are_persisted_and_delivered(test_session):
    repository, user, notification = _notification_repository(test_session)

    class CapturingTransport:
        def __init__(self):
            self.messages = []

        def send(self, recipient, subject, body):
            self.messages.append((recipient, subject, body))

    transport = CapturingTransport()
    worker = NotificationDeliveryWorker(
        notifications=repository,
        users=UserRepository(test_session),
        unit_of_work=SqlModelUnitOfWork(test_session),
        transport=transport,
    )

    assert worker.deliver_pending() == {"claimed": 1, "sent": 1, "failed": 0}
    delivery = test_session.get(NotificationDelivery, notification.id)
    assert delivery.status == NotificationDeliveryStatus.SENT
    assert delivery.attempts == 1
    assert transport.messages == [
        (user.email, "HireBoard notification", notification.text)
    ]
    assert worker.deliver_pending() == {"claimed": 0, "sent": 0, "failed": 0}


def test_failed_email_is_recorded_and_can_be_retried(test_session):
    repository, _, notification = _notification_repository(test_session)

    class FlakyTransport:
        should_fail = True

        def send(self, recipient, subject, body):
            if self.should_fail:
                raise OSError("relay error for recipient@example.com")

    transport = FlakyTransport()
    worker = NotificationDeliveryWorker(
        notifications=repository,
        users=UserRepository(test_session),
        unit_of_work=SqlModelUnitOfWork(test_session),
        transport=transport,
    )

    assert worker.deliver_pending() == {"claimed": 1, "sent": 0, "failed": 1}
    failed = test_session.get(NotificationDelivery, notification.id)
    assert failed.status == NotificationDeliveryStatus.FAILED
    assert failed.last_error == "OSError"
    assert "recipient@example.com" not in failed.last_error

    assert repository.retry_failed_email_deliveries() == 1
    test_session.commit()
    transport.should_fail = False
    assert worker.deliver_pending() == {"claimed": 1, "sent": 1, "failed": 0}
    delivered = test_session.get(NotificationDelivery, notification.id)
    assert delivered.status == NotificationDeliveryStatus.SENT
    assert delivered.attempts == 2


@pytest.mark.parametrize(
    ("message", "expected_category"),
    [
        ("Invalid API key xkeysib-sensitive-value", "api_key_rejected"),
        ("IP address not authorized", "ip_rejected"),
    ],
)
def test_http_email_error_records_only_safe_details(
    test_session, message, expected_category
):
    repository, _, notification = _notification_repository(test_session)
    request = httpx.Request("POST", "https://api.brevo.com/v3/smtp/email")
    response = httpx.Response(
        401,
        request=request,
        json={"code": "unauthorized", "message": message},
    )

    class UnauthorizedTransport:
        def send(self, recipient, subject, body):
            raise httpx.HTTPStatusError(
                message, request=request, response=response
            )

    worker = NotificationDeliveryWorker(
        notifications=repository,
        users=UserRepository(test_session),
        unit_of_work=SqlModelUnitOfWork(test_session),
        transport=UnauthorizedTransport(),
    )

    assert worker.deliver_pending() == {"claimed": 1, "sent": 0, "failed": 1}
    delivery = test_session.get(NotificationDelivery, notification.id)
    assert delivery.status == NotificationDeliveryStatus.FAILED
    assert delivery.last_error == f"HTTP 401 (unauthorized; {expected_category})"
    assert message not in delivery.last_error
    assert "xkeysib-sensitive-value" not in delivery.last_error


def test_web_batch_retries_failed_deliveries(monkeypatch, test_session):
    repository, _, notification = _notification_repository(test_session)
    claimed = repository.claim_email_deliveries(1)
    assert len(claimed) == 1
    test_session.commit()
    repository.mark_email_failed(notification.id, "OSError")
    test_session.commit()

    class CapturingTransport:
        def __init__(self):
            self.sent = []

        def send(self, recipient, subject, body):
            self.sent.append((recipient, subject, body))

    transport = CapturingTransport()
    settings = Settings(
        database_uri="sqlite://",
        secret_key="test-secret",
        env="test",
        smtp_host="smtp.example.com",
        smtp_from_email="noreply@example.com",
    )
    monkeypatch.setattr(
        "app.services.notification_delivery.engine", test_session.get_bind()
    )
    monkeypatch.setattr(
        "app.services.notification_delivery.get_settings", lambda: settings
    )
    monkeypatch.setattr(
        "app.services.notification_delivery.SMTPEmailTransport",
        lambda configured: transport,
    )

    from app.services.notification_delivery import deliver_queued_notifications

    assert deliver_queued_notifications() == {
        "claimed": 1,
        "sent": 1,
        "failed": 0,
    }
    delivery = test_session.get(NotificationDelivery, notification.id)
    assert delivery.status == NotificationDeliveryStatus.SENT
    assert delivery.attempts == 2
    assert transport.sent[0][2] == notification.text


def test_notification_repository_only_queues_email_channel(test_session):
    user = User(
        username="graduate",
        email="graduate@example.com",
        password=encrypt_password("secret"),
        role="graduate",
    )
    test_session.add(user)
    test_session.flush()
    repository = NotificationRepository(test_session)
    email = Notification(user_id=user.id, text="email")
    platform = Notification(
        user_id=user.id,
        text="platform",
        channel=NotificationChannel.ON_PLATFORM,
    )

    repository.add_many([email, platform])
    test_session.commit()

    deliveries = test_session.exec(select(NotificationDelivery)).all()
    assert [row.notification_id for row in deliveries] == [email.id]


def test_smtp_transport_uses_configured_starttls(monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            return False

        def ehlo(self):
            calls.append(("ehlo",))

        def starttls(self, context):
            calls.append(("starttls", context))

        def login(self, username, password):
            calls.append(("login", username, password))

        def send_message(self, message):
            assert isinstance(message, EmailMessage)
            calls.append(("message", message))

    monkeypatch.setattr(
        "app.services.notification_delivery.smtplib.SMTP", FakeSMTP
    )
    settings = Settings(
        database_uri="sqlite://",
        secret_key="test-secret",
        env="test",
        smtp_host="smtp.example.com",
        smtp_username="mailer",
        smtp_password="mailer-secret",
        smtp_from_email="noreply@example.com",
    )

    SMTPEmailTransport(settings).send(
        "graduate@example.com", "Subject", "Notification body"
    )

    assert calls[0] == ("connect", "smtp.example.com", 587, 10)
    assert [call[0] for call in calls] == [
        "connect",
        "ehlo",
        "starttls",
        "ehlo",
        "login",
        "message",
    ]
    message = calls[-1][1]
    assert message["To"] == "graduate@example.com"
    assert message["Subject"] == "Subject"
    assert message.get_content() == "Notification body\n"


def test_smtp_transport_requires_delivery_configuration():
    settings = Settings(
        database_uri="sqlite://",
        secret_key="test-secret",
        env="test",
    )

    with pytest.raises(RuntimeError, match="SMTP_HOST and SMTP_FROM_EMAIL"):
        SMTPEmailTransport(settings).send(
            "graduate@example.com", "Subject", "Notification body"
        )


def test_brevo_transport_posts_email_over_https(monkeypatch):
    calls = []

    class FakeResponse:
        def raise_for_status(self):
            calls.append(("raise_for_status",))

    def fake_post(url, *, headers, json, timeout):
        calls.append(("post", url, headers, json, timeout))
        return FakeResponse()

    monkeypatch.setattr(
        "app.services.notification_delivery.httpx.post", fake_post
    )
    settings = Settings(
        database_uri="sqlite://",
        secret_key="test-secret",
        env="test",
        email_provider="brevo",
        email_from_email="sender@example.com",
        brevo_api_key="test-api-key",
    )

    BrevoEmailTransport(settings).send(
        "graduate@example.com", "Subject", "Notification body"
    )

    assert calls == [
        (
            "post",
            "https://api.brevo.com/v3/smtp/email",
            {"api-key": "test-api-key", "accept": "application/json"},
            {
                "sender": {"email": "sender@example.com"},
                "to": [{"email": "graduate@example.com"}],
                "subject": "Subject",
                "textContent": "Notification body",
            },
            10,
        ),
        ("raise_for_status",),
    ]


def test_brevo_provider_requires_api_key():
    with pytest.raises(ValueError, match="BREVO_API_KEY"):
        Settings(
            database_uri="sqlite://",
            secret_key="test-secret",
            env="test",
            email_provider="brevo",
            email_from_email="sender@example.com",
        )
