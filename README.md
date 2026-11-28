# COMP 3613 Job Board (Phase 2 starter)

Flawed baseline **0.2.0** built on [uwidcit/faststart](https://github.com/uwidcit/faststart) (`96ccfce`).

FastStart provides the SSR shell, JWT cookie auth, SQLModel, `manage.py`, and Render/Docker wiring. The job-board scenario adds domain models/services and a JSON API under `/api` (see `/docs`).

## Quick start

```text
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # Windows: Copy-Item .env.example .env
python manage.py init
python manage.py run
```

Open http://127.0.0.1:5000 — SSR auth shell; scenario JSON under `/api` and OpenAPI at `/docs`.

## Seeded API accounts

| Email | Password | Role |
| --- | --- | --- |
| `admin@example.com` | `admin-dev` | admin |
| `grad.dcit@example.com` | `grad-dev` | graduate (DCIT) |
| `grad.other@example.com` | `grad-dev` | graduate (OTHER) |
| `employer@example.com` | `employer-dev` | employer |
| `employer2@example.com` | `employer-dev` | employer |
| `nathan.gomez@my.uwi.edu` | `grad-dev` | graduate (DCIT; username `nathan.gomez`) |

JSON login: `POST /api/auth/login` with `{"email","password"}`.

## Notification email delivery

Email notifications are written to a persistent outbox when a notification is
created. The web service checks the outbox every 60 seconds and sends queued
email without a separate worker. On Render Free this poller runs only while the
web service is awake; queued emails wait while the service is spun down and are
sent after it wakes. For guaranteed, timely delivery, use an always-on worker or
a scheduled job instead.

The deployed Render Free service's Gmail SMTP attempts failed with
connection-level errors. For Render Free, use Brevo's HTTPS API: create an API
key, verify the sender address with Brevo, and set these web-service
environment variables:

```text
EMAIL_PROVIDER=brevo
BREVO_API_KEY=<Brevo API key>
EMAIL_FROM_EMAIL=<verified sender address>
EMAIL_API_TIMEOUT_SECONDS=10
```

For deployments that permit outbound SMTP, set `EMAIL_PROVIDER=smtp` and
configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_STARTTLS`, `SMTP_USERNAME`,
`SMTP_PASSWORD`, and `SMTP_FROM_EMAIL`. For Gmail, use `smtp.gmail.com`, port
587, STARTTLS, and a Google App Password. Do not commit credentials.

Delivery failures are retried by the next poll. Delivery is at-least-once if a
process exits after sending but before recording success, so a rare duplicate
email is possible. You can also run `python manage.py deliver-notifications`
manually to process the outbox.

## Student brief

See [`ASSIGNMENT.md`](ASSIGNMENT.md) and [`docs/ACCEPTANCE.md`](docs/ACCEPTANCE.md).

## Tests

```bash
python -m pytest tests -q
```
