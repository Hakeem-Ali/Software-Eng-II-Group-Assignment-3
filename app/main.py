import asyncio
import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, HTTPException, Request, status
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import JSONResponse, RedirectResponse

from app.config import get_settings
from app.routers import api_router, router, static_files, templates

logger = logging.getLogger(__name__)
_NOTIFICATION_POLL_INTERVAL_SECONDS = 60


async def _notification_delivery_loop() -> None:
    from sqlmodel import Session

    from app.config import get_settings
    from app.database import engine
    from app.repositories.notification import NotificationRepository
    from app.repositories.unit_of_work import SqlModelUnitOfWork
    from app.repositories.user import UserRepository
    from app.services.notification_delivery import (
        BrevoEmailTransport,
        NotificationDeliveryWorker,
        SMTPEmailTransport,
    )

    settings = get_settings()

    def deliver_batch() -> dict[str, int]:
        if not settings.email_delivery_enabled:
            logger.info(
                "Email delivery is disabled until provider settings are configured"
            )
            return {"claimed": 0, "sent": 0, "failed": 0}
        with Session(engine) as session:
            notifications = NotificationRepository(session)
            retried = notifications.retry_failed_email_deliveries()
            if retried:
                session.commit()
            transport = (
                BrevoEmailTransport(settings)
                if settings.email_provider == "brevo"
                else SMTPEmailTransport(settings)
            )
            worker = NotificationDeliveryWorker(
                notifications=notifications,
                users=UserRepository(session),
                unit_of_work=SqlModelUnitOfWork(session),
                transport=transport,
            )
            return worker.deliver_pending()

    while True:
        try:
            result = await asyncio.to_thread(deliver_batch)
            if result["sent"] or result["failed"]:
                logger.info(
                    "Notification delivery batch: sent=%s failed=%s",
                    result["sent"],
                    result["failed"],
                )
        except Exception as exc:  # noqa: BLE001 - keep the web app alive
            logger.error(
                "Notification delivery poll failed (%s)", type(exc).__name__
            )
        await asyncio.sleep(_NOTIFICATION_POLL_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.seed import seed

    # First boot on Render often races the free Postgres instance.
    seed(reset=False)
    settings = get_settings()
    delivery_task = None
    if settings.email_delivery_enabled:
        delivery_task = asyncio.create_task(_notification_delivery_loop())
    else:
        logger.info(
            "Notification delivery poller not started; configure email provider settings"
        )

    try:
        yield
    finally:
        if delivery_task is not None:
            delivery_task.cancel()
            try:
                await delivery_task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    middleware=[
        Middleware(SessionMiddleware, secret_key=get_settings().secret_key)
    ],
    lifespan=lifespan,
)

app.include_router(router)
app.include_router(api_router)
app.mount("/static", static_files, name="static")


@app.middleware("http")
async def recover_uninitialized_db(request: Request, call_next):
    """If a request hits a missing schema, create tables once and retry."""
    from app.database import recover_if_uninitialized

    try:
        return await call_next(request)
    except Exception as exc:
        if not recover_if_uninitialized(exc):
            raise
        logger.info("Retrying %s after database init", request.url.path)
        try:
            return await call_next(request)
        except Exception:
            # Schema exists now but the prior response may still need a refresh.
            if request.method.upper() == "GET":
                return RedirectResponse(url=str(request.url), status_code=303)
            raise


@app.get("/health")
async def health():
    return {"ok": True, "status": "ok", "scenario": "job-board", "version": "0.2.0"}


@app.exception_handler(status.HTTP_401_UNAUTHORIZED)
async def unauthorized_redirect_handler(request: Request, exc: Exception):
    if request.url.path.startswith("/api"):
        return JSONResponse(
            {"detail": getattr(exc, "detail", "unauthorized")},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )
    return templates.TemplateResponse(
        request=request,
        name="401.html",
        status_code=status.HTTP_401_UNAUTHORIZED,
       )


@app.exception_handler(status.HTTP_403_FORBIDDEN)
async def forbidden_access_handler(request: Request, exc: HTTPException):
    if request.url.path.startswith("/api"):
        return JSONResponse(
            {"detail": exc.detail},
            status_code=status.HTTP_403_FORBIDDEN,
        )
    return templates.TemplateResponse(
        request=request,
        name="403.html",
        context={"user": request.state.user},
        status_code=status.HTTP_403_FORBIDDEN,
    )


if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host=get_settings().app_host,
        port=get_settings().app_port,
        reload=get_settings().env.lower() != "production",
    )
