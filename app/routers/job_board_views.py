"""Cookie-authenticated HTML views for the job-board workflows."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette import status
from starlette.concurrency import run_in_threadpool

from app.dependencies.auth import AuthDep
from app.dependencies.services import (
    get_application_service,
    get_listing_service,
)
from app.dependencies.session import SessionDep
from app.models.application import ApplicationStatus
from app.models.listing import ListingStatus
from app.models.user import User
from app.repositories.application import ApplicationRepository
from app.repositories.application_attachment import ApplicationAttachmentRepository
from app.repositories.listing import ListingRepository
from app.repositories.user import UserRepository
from app.routers.errors import fail
from app.services.applications import ApplicationService
from app.services.listings import ListingService
from app.utilities.application_attachments import (
    AttachmentValidationError,
    read_application_attachment,
)
from app.utilities.flash import flash

from . import router, templates


def _require_role(user: User, *roles: str) -> int:
    if user.role not in roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access this page",
        )
    if user.id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
        )
    return user.id


def _redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=status.HTTP_303_SEE_OTHER)


def _flash_failure(request: Request, result: dict[str, Any]) -> bool:
    error = result.get("error")
    if error:
        flash(request, str(error), "danger")
        return True
    return False


@router.get("/jobs", response_class=HTMLResponse, name="jobs_view")
def jobs_view(
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
    q: str = "",
):
    user_id = _require_role(user, "graduate")
    listings = service.list_jobs_for_graduates()
    query = q.strip()
    if query:
        query_lower = query.casefold()
        listings = [
            listing
            for listing in listings
            if query_lower
            in " ".join(
                (
                    listing.get("title", ""),
                    listing.get("company", ""),
                    listing.get("description", ""),
                )
            ).casefold()
        ]
    subscription = service.subscription_status(user_id)
    if not subscription.get("ok"):
        raise fail(subscription)
    return templates.TemplateResponse(
        request=request,
        name="jobs.html",
        context={
            "user": user,
            "jobs": listings,
            "query": query,
            "subscribed": subscription["subscribed"],
            "eligible": subscription["eligible"],
        },
    )


@router.get("/jobs/{listing_id}", response_class=HTMLResponse, name="job_detail_view")
def job_detail_view(
    listing_id: int,
    request: Request,
    user: AuthDep,
    db: SessionDep,
    service: ListingService = Depends(get_listing_service),
):
    user_id = _require_role(user, "graduate")
    result = service.get_job(user_id, listing_id)
    expired = False
    if result.get("ok"):
        listing = result["listing"]
    else:
        listing_model = ListingRepository(db).get(listing_id)
        if listing_model is None or listing_model.status != ListingStatus.PUBLISHED:
            return templates.TemplateResponse(
                request=request,
                name="listing-unavailable.html",
                context={"user": user},
                status_code=404,
            )
        listing = listing_model.model_dump()
        expired = True

    application = ApplicationRepository(db).find_for_applicant_and_listing(
        user_id, listing_id
    )
    return templates.TemplateResponse(
        request=request,
        name="job-detail.html",
        context={
            "user": user,
            "listing": listing,
            "expired": expired,
            "application": application,
            "eligible": user.is_eligible_graduate(),
        },
    )


@router.post("/jobs/{listing_id}/apply", name="job_apply_action")
async def job_apply_action(
    listing_id: int,
    request: Request,
    user: AuthDep,
    service: ApplicationService = Depends(get_application_service),
    cover_letter: UploadFile | None = File(default=None),
    resume: UploadFile | None = File(default=None),
):
    user_id = _require_role(user, "graduate")
    if cover_letter is None or resume is None:
        flash(request, "Attach both a cover letter and a resume.", "danger")
        return _redirect(f"/jobs/{listing_id}")
    try:
        cover_letter_attachment = await read_application_attachment(cover_letter)
        resume_attachment = await read_application_attachment(resume)
    except AttachmentValidationError as exc:
        flash(request, str(exc), "danger")
        return _redirect(f"/jobs/{listing_id}")
    finally:
        await cover_letter.close()
        await resume.close()

    result = await run_in_threadpool(
        service.apply,
        user_id,
        listing_id,
        cover_letter_attachment.filename,
        resume_attachment.filename,
        cover_letter_attachment=cover_letter_attachment,
        resume_attachment=resume_attachment,
    )
    if _flash_failure(request, result):
        return _redirect(f"/jobs/{listing_id}")
    flash(request, "Your application has been submitted.")
    return _redirect("/applications")


@router.get("/applications", response_class=HTMLResponse, name="my_applications_view")
def my_applications_view(
    request: Request,
    user: AuthDep,
    db: SessionDep,
    service: ApplicationService = Depends(get_application_service),
):
    user_id = _require_role(user, "graduate")
    rows = service.my_applications(user_id)
    listings = ListingRepository(db)
    active_statuses = {
        ApplicationStatus.SUBMITTED,
        ApplicationStatus.REVIEWED,
        ApplicationStatus.SHORTLISTED,
    }
    applications = []
    for row in rows:
        listing = listings.get(row["listing_id"])
        applications.append(
            {
                **row,
                "listing": listing,
                "is_active": row["status"] in active_statuses,
            }
        )
    active = [row for row in applications if row["is_active"]]
    history = [row for row in applications if not row["is_active"]]
    return templates.TemplateResponse(
        request=request,
        name="my-applications.html",
        context={"user": user, "active_applications": active, "history": history},
    )


@router.get(
    "/account/notifications",
    response_class=HTMLResponse,
    name="notification_settings_view",
)
def notification_settings_view(
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
):
    user_id = _require_role(user, "graduate")
    result = service.subscription_status(user_id)
    if not result.get("ok"):
        raise fail(result)
    return templates.TemplateResponse(
        request=request,
        name="notification-settings.html",
        context={"user": user, **result},
    )


@router.post(
    "/account/notifications/subscribe", name="notification_subscribe_action"
)
def notification_subscribe_action(
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
):
    user_id = _require_role(user, "graduate")
    result = service.subscribe(user_id)
    if _flash_failure(request, result):
        return _redirect("/account/notifications")
    flash(request, "You are subscribed to new on-platform job notifications.")
    return _redirect("/account/notifications")


@router.post(
    "/account/notifications/unsubscribe", name="notification_unsubscribe_action"
)
def notification_unsubscribe_action(
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
):
    user_id = _require_role(user, "graduate")
    result = service.unsubscribe(user_id)
    if _flash_failure(request, result):
        return _redirect("/account/notifications")
    flash(request, "You have unsubscribed from new job notifications.")
    return _redirect("/account/notifications")


@router.get(
    "/applications/{application_id}",
    response_class=HTMLResponse,
    name="application_detail_view",
)
def application_detail_view(
    application_id: int,
    request: Request,
    user: AuthDep,
    db: SessionDep,
    service: ApplicationService = Depends(get_application_service),
):
    user_id = _require_role(user, "graduate")
    result = service.read_application(user_id, application_id)
    if not result.get("ok"):
        raise fail(result)
    application = result["application"]
    listing = ListingRepository(db).get(application["listing_id"])
    attachments = {
        attachment.attachment_type: attachment
        for attachment in ApplicationAttachmentRepository(db).for_application(
            application_id
        )
    }
    return templates.TemplateResponse(
        request=request,
        name="application-detail.html",
        context={
            "user": user,
            "application": application,
            "listing": listing,
            "attachments": attachments,
        },
    )


@router.get(
    "/applications/{application_id}/attachments/{attachment_type}",
    name="application_attachment_download",
)
def application_attachment_download(
    application_id: int,
    attachment_type: str,
    user: AuthDep,
    db: SessionDep,
    service: ApplicationService = Depends(get_application_service),
):
    user_id = _require_role(user, "graduate", "employer", "admin")
    if attachment_type not in {"cover_letter", "resume"}:
        raise HTTPException(status_code=404, detail="attachment not found")
    result = service.read_application(user_id, application_id)
    if not result.get("ok"):
        raise fail(result)
    attachment = ApplicationAttachmentRepository(db).get_for_application(
        application_id, attachment_type
    )
    if attachment is None:
        raise HTTPException(status_code=404, detail="attachment not found")
    return Response(
        content=attachment.data,
        media_type=attachment.content_type,
        headers={
            "Content-Disposition": (
                "attachment; filename*=UTF-8''" + quote(attachment.filename, safe="")
            ),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/employer", response_class=HTMLResponse, name="employer_dashboard_view")
def employer_dashboard_view(
    request: Request,
    user: AuthDep,
    db: SessionDep,
    service: ListingService = Depends(get_listing_service),
):
    user_id = _require_role(user, "employer")
    result = service.employer_listings(user_id)
    if not result.get("ok"):
        raise fail(result)
    listings = result["listings"]
    application_repository = ApplicationRepository(db)
    for listing in listings:
        listing["applicant_count"] = len(
            application_repository.for_listing(listing["id"])
        )
    return templates.TemplateResponse(
        request=request,
        name="employer-dashboard.html",
        context={
            "user": user,
            "listings": listings,
            "total_applications": sum(item["applicant_count"] for item in listings),
            "pending_count": sum(
                item["status"] == ListingStatus.PENDING for item in listings
            ),
        },
    )


@router.get(
    "/employer/listings/new",
    response_class=HTMLResponse,
    name="listing_form_view",
)
def listing_form_view(request: Request, user: AuthDep):
    _require_role(user, "employer")
    return templates.TemplateResponse(
        request=request,
        name="listing-form.html",
        context={
            "user": user,
            "today": datetime.now(timezone.utc).date().isoformat(),
        },
    )


@router.post("/employer/listings/new", name="listing_create_action")
def listing_create_action(
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
    title: str = Form(""),
    company: str = Form(""),
    description: str = Form(""),
    apply_mode: str = Form(""),
    deadline: str = Form(""),
    external_url: str = Form(""),
):
    user_id = _require_role(user, "employer")
    if not all(value.strip() for value in (title, company, description, deadline)):
        flash(request, "Complete all required listing fields.", "danger")
        return _redirect("/employer/listings/new")
    result = service.submit_listing(
        user_id,
        title.strip(),
        company.strip(),
        description.strip(),
        apply_mode,
        deadline,
        external_url.strip() or None,
    )
    if _flash_failure(request, result):
        return _redirect("/employer/listings/new")
    flash(
        request,
        "Listing submitted until an administrator publishes it.",
    )
    return _redirect("/employer")


@router.get(
    "/employer/listings/{listing_id}/applicants",
    response_class=HTMLResponse,
    name="listing_applicants_view",
)
def listing_applicants_view(
    listing_id: int,
    request: Request,
    user: AuthDep,
    db: SessionDep,
    service: ApplicationService = Depends(get_application_service),
):
    user_id = _require_role(user, "employer")
    result = service.listing_applicants(user_id, listing_id)
    if not result.get("ok"):
        raise fail(result)
    listing = ListingRepository(db).get(listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="listing not found")
    user_repository = UserRepository(db)
    applicants = []
    for application in result["applicants"]:
        applicant = user_repository.get_by_id(application["graduate_id"])
        if applicant is None:
            raise HTTPException(status_code=404, detail="applicant not found")
        attachments = {
            attachment.attachment_type: attachment
            for attachment in ApplicationAttachmentRepository(db).for_application(
                application["id"]
            )
        }
        applicants.append(
            {
                **application,
                "username": applicant.username,
                "email": applicant.email,
                "attachments": attachments,
                "available_actions": {
                    "submitted": ["mark_reviewed"],
                    "reviewed": ["shortlist", "reject"],
                    "shortlisted": ["hire", "reject"],
                }.get(application["status"], []),
            }
        )
    return templates.TemplateResponse(
        request=request,
        name="listing-applicants.html",
        context={"user": user, "listing": listing, "applicants": applicants},
    )


@router.post(
    "/employer/applications/{application_id}/transition",
    name="application_transition_action",
)
def application_transition_action(
    application_id: int,
    request: Request,
    user: AuthDep,
    service: ApplicationService = Depends(get_application_service),
    listing_id: int = Form(),
    action: str = Form(),
):
    user_id = _require_role(user, "employer")
    result = service.transition_application(user_id, application_id, action)
    if _flash_failure(request, result):
        return _redirect(f"/employer/listings/{listing_id}/applicants")
    flash(request, "Application status updated.")
    return _redirect(f"/employer/listings/{listing_id}/applicants")


@router.get(
    "/admin/listings/pending",
    response_class=HTMLResponse,
    name="pending_listings_view",
)
def pending_listings_view(
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
):
    _require_role(user, "admin")
    return templates.TemplateResponse(
        request=request,
        name="pending-listings.html",
        context={"user": user, "listings": service.list_pending_for_admin()},
    )


@router.post(
    "/admin/listings/{listing_id}/publish", name="publish_listing_action"
)
def publish_listing_action(
    listing_id: int,
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
):
    user_id = _require_role(user, "admin")
    result = service.publish_listing(user_id, listing_id)
    if _flash_failure(request, result):
        return _redirect("/admin/listings/pending")
    flash(request, "Listing published.")
    return _redirect("/admin/listings/pending")


@router.post("/admin/listings/{listing_id}/deny", name="deny_listing_action")
def deny_listing_action(
    listing_id: int,
    request: Request,
    user: AuthDep,
    service: ListingService = Depends(get_listing_service),
):
    user_id = _require_role(user, "admin")
    result = service.deny_listing(user_id, listing_id)
    if _flash_failure(request, result):
        return _redirect("/admin/listings/pending")
    flash(request, "Listing rejected.")
    return _redirect("/admin/listings/pending")


@router.get("/admin/exports", response_class=HTMLResponse, name="admin_exports_view")
def admin_exports_view(
    request: Request,
    user: AuthDep,
    db: SessionDep,
    q: str = "",
    status: str = "all",
    applicant_count: str = "",
):
    _require_role(user, "admin")
    try:
        selected_status = None if status == "all" else ListingStatus(status)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="Invalid listing status filter."
        ) from exc

    search_query = q.strip()
    applicant_count_filter = applicant_count.strip()
    try:
        selected_applicant_count = (
            int(applicant_count_filter) if applicant_count_filter else None
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="Applicant count filter must be a non-negative integer.",
        ) from exc
    if selected_applicant_count is not None and selected_applicant_count < 0:
        raise HTTPException(
            status_code=422,
            detail="Applicant count filter must be a non-negative integer.",
        )

    matching_listings = ListingRepository(db).for_graduates()
    if selected_status is not None:
        matching_listings = [
            listing
            for listing in matching_listings
            if listing.status == selected_status
        ]
    if search_query:
        normalized_query = search_query.casefold()
        matching_listings = [
            listing
            for listing in matching_listings
            if normalized_query in listing.title.casefold()
            or normalized_query in listing.company.casefold()
        ]

    application_repository = ApplicationRepository(db)
    listings = [
        {
            **listing.model_dump(),
            "applicant_count": (
                len(application_repository.for_listing(listing.id))
                if listing.id is not None
                else 0
            ),
        }
        for listing in matching_listings
    ]
    if selected_applicant_count is not None:
        listings = [
            listing
            for listing in listings
            if listing["applicant_count"] == selected_applicant_count
        ]
    return templates.TemplateResponse(
        request=request,
        name="admin-exports.html",
        context={
            "user": user,
            "listings": listings,
            "search_query": search_query,
            "status_filter": status,
            "applicant_count_filter": applicant_count_filter,
            "status_options": [
                (listing_status.value, listing_status.value.title())
                for listing_status in ListingStatus
            ],
        },
    )


@router.get(
    "/admin/listings/{listing_id}/export",
    response_class=HTMLResponse,
    name="admin_export_view",
)
def admin_export_view(
    listing_id: int,
    request: Request,
    user: AuthDep,
    db: SessionDep,
):
    _require_role(user, "admin")
    listing = ListingRepository(db).get(listing_id)
    if listing is None:
        raise HTTPException(status_code=404, detail="listing not found")
    applicant_count = len(ApplicationRepository(db).for_listing(listing_id))
    return templates.TemplateResponse(
        request=request,
        name="admin-export.html",
        context={"user": user, "listing": listing, "applicant_count": applicant_count},
    )


@router.post(
    "/admin/listings/{listing_id}/export",
    name="admin_export_action",
)
def admin_export_action(
    listing_id: int,
    user: AuthDep,
    service: ApplicationService = Depends(get_application_service),
):
    user_id = _require_role(user, "admin")
    result = service.export_applicants(user_id, listing_id)
    if not result.get("ok"):
        raise fail(result)
    return Response(
        content=result["package"],
        media_type="application/zip",
        headers={
            "Content-Disposition": (
                f'attachment; filename="listing-{listing_id}-applicants.zip"'
            ),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
