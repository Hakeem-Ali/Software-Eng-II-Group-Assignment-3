"""Application creation, access, export, and lifecycle use cases."""

from __future__ import annotations

import json
from io import BytesIO
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from app.models.application import (
    Application,
    ApplicationAction,
    ApplicationHistory,
    ApplicationStatus,
)
from app.models.application_attachment import ApplicationAttachment
from app.models.export_audit import ExportAudit
from app.models.listing import ApplyMode
from app.models.notification import Notification, NotificationChannel
from app.repositories.application import ApplicationRepository
from app.repositories.application_attachment import ApplicationAttachmentRepository
from app.repositories.export_audit import ExportAuditRepository
from app.repositories.listing import ListingRepository
from app.repositories.notification import NotificationRepository
from app.repositories.unit_of_work import UnitOfWork
from app.repositories.user import UserRepository
from app.services.lifecycle import (
    ACTIONS,
    ListingOwnerPolicy,
    ReopenPolicy,
)
from app.utilities.application_attachments import AttachmentUpload


class ApplicationService:
    def __init__(
        self,
        applications: ApplicationRepository,
        listings: ListingRepository,
        users: UserRepository,
        notifications: NotificationRepository,
        export_audits: ExportAuditRepository,
        unit_of_work: UnitOfWork,
        attachments: ApplicationAttachmentRepository | None = None,
    ):
        self.applications = applications
        self.listings = listings
        self.users = users
        self.notifications = notifications
        self.export_audits = export_audits
        self.unit_of_work = unit_of_work
        self.attachments = attachments

    def _build_applicant_archive(
        self, listing: Any, applications: list[Application]
    ) -> bytes:
        manifest: dict[str, Any] = {
            "listing": {
                "id": listing.id,
                "title": listing.title,
                "company": listing.company,
                "deadline": listing.deadline,
                "apply_mode": str(listing.apply_mode),
            },
            "applicants": [],
        }
        archive_buffer = BytesIO()

        with ZipFile(archive_buffer, "w", compression=ZIP_DEFLATED) as archive:
            for application in applications:
                if application.id is None:
                    raise RuntimeError("application ID is missing from export")
                applicant = self.users.get_by_id(application.graduate_id)
                if applicant is None:
                    raise RuntimeError(
                        f"applicant for application {application.id} was not found"
                    )

                attachments = (
                    self.attachments.for_application(application.id)
                    if self.attachments is not None
                    else []
                )
                attachment_data: dict[str, dict[str, str]] = {}
                for attachment in attachments:
                    if attachment.attachment_type not in {"cover_letter", "resume"}:
                        continue
                    filename = PureWindowsPath(
                        PurePosixPath(attachment.filename).name
                    ).name
                    if not filename:
                        filename = "document"
                    archive_path = (
                        f"applicants/{application.id}/"
                        f"{attachment.attachment_type}_{filename}"
                    )
                    archive.writestr(archive_path, attachment.data)
                    attachment_data[attachment.attachment_type] = {
                        "filename": attachment.filename,
                        "content_type": attachment.content_type,
                        "size_bytes": attachment.size_bytes,
                        "archive_path": archive_path,
                    }

                manifest["applicants"].append(
                    {
                        "application_id": application.id,
                        "applicant": {
                            "username": applicant.username,
                            "email": applicant.email,
                        },
                        "status": str(application.status),
                        "submitted_at": application.created_at.isoformat(),
                        "cover_letter": attachment_data.get(
                            "cover_letter", application.cover_letter
                        ),
                        "resume": attachment_data.get(
                            "resume", application.resume_text
                        ),
                    }
                )

            archive.writestr(
                "manifest.json",
                json.dumps(manifest, indent=2, ensure_ascii=False),
            )

        return archive_buffer.getvalue()

    def _record_status_change(
        self,
        application: Application,
        old_status: ApplicationStatus,
        action: str | ApplicationAction,
        actor_id: int,
    ) -> None:
        self.applications.add_history(
            ApplicationHistory(
                application_id=application.id,
                from_status=old_status,
                to_status=application.status,
                action=ApplicationAction(action),
                actor_id=actor_id,
            )
        )
        self.notifications.add(
            Notification(
                user_id=application.graduate_id,
                application_id=application.id,
                text=f"Your application status changed to {application.status}",
                channel=NotificationChannel.EMAIL,
            )
        )

    def apply(
        self,
        graduate_id: int,
        listing_id: int,
        cover_letter: str,
        resume_text: str | None = None,
        *,
        cover_letter_attachment: AttachmentUpload | None = None,
        resume_attachment: AttachmentUpload | None = None,
    ) -> dict[str, Any]:
        if (cover_letter_attachment is None) != (resume_attachment is None):
            return {"ok": False, "error": "both application attachments are required"}
        if cover_letter_attachment is not None and self.attachments is None:
            return {"ok": False, "error": "application attachment storage unavailable"}

        graduate = self.users.get_by_id(graduate_id)
        if graduate is None or graduate.role != "graduate":
            return {"ok": False, "error": "graduates only"}
        if not graduate.is_eligible_graduate():
            return {"ok": False, "error": "only DCIT graduates may apply"}

        listing = self.listings.get(listing_id)
        if listing is None:
            return {"ok": False, "error": "listing not found"}
        if listing.status != "published" or not listing.is_published_and_live():
            return {"ok": False, "error": "listing is not open"}
        if listing.apply_mode == ApplyMode.EXTERNAL_LINK:
            return {
                "ok": False,
                "error": "external-link listings do not collect applications",
            }

        existing = self.applications.find_for_applicant_and_listing(
            graduate_id, listing_id
        )
        if existing is not None:
            return {"ok": False, "error": "application already submitted"}

        application = Application(
            listing_id=listing_id,
            graduate_id=graduate_id,
            cover_letter=(
                cover_letter_attachment.filename
                if cover_letter_attachment
                else cover_letter
            ),
            resume_text=(
                resume_attachment.filename
                if resume_attachment
                else resume_text or graduate.resume_text or ""
            ),
            status=ApplicationStatus.SUBMITTED,
        )
        self.applications.save(application)
        if cover_letter_attachment and resume_attachment:
            if application.id is None:
                raise RuntimeError(
                    "application ID was not assigned before attachment save"
                )
            self.attachments.add_many(
                [
                    ApplicationAttachment(
                        application_id=application.id,
                        attachment_type="cover_letter",
                        filename=cover_letter_attachment.filename,
                        content_type=cover_letter_attachment.content_type,
                        size_bytes=len(cover_letter_attachment.data),
                        data=cover_letter_attachment.data,
                    ),
                    ApplicationAttachment(
                        application_id=application.id,
                        attachment_type="resume",
                        filename=resume_attachment.filename,
                        content_type=resume_attachment.content_type,
                        size_bytes=len(resume_attachment.data),
                        data=resume_attachment.data,
                    ),
                ]
            )
        self.unit_of_work.commit()
        return {
            "ok": True,
            "application_id": application.id,
            "status": str(application.status),
        }

    def my_applications(self, graduate_id: int) -> list[dict[str, Any]]:
        rows = self.applications.for_applicant(graduate_id)
        return [
            row.model_dump(exclude={"cover_letter", "resume_text"})
            for row in rows
        ]

    def my_active_applications(
        self, graduate_id: int
    ) -> dict[str, Any]:
        graduate = self.users.get_by_id(graduate_id)
        if graduate is None or graduate.role != "graduate":
            return {"ok": False, "error": "graduates only"}
        rows = self.applications.active_for_applicant(graduate_id)
        return {
            "ok": True,
            "applications": [
                row.model_dump(exclude={"cover_letter", "resume_text"})
                for row in rows
            ],
        }

    def read_application(
        self, actor_id: int, application_id: int
    ) -> dict[str, Any]:
        actor = self.users.get_by_id(actor_id)
        if actor is None:
            return {"ok": False, "error": "unknown user"}
        application = self.applications.get(application_id)
        if application is None:
            return {"ok": False, "error": "application not found"}

        if actor.role == "admin":
            authorized = True
        elif actor.role == "graduate":
            authorized = actor.id == application.graduate_id
        elif actor.role == "employer":
            listing = self.listings.get(application.listing_id)
            authorized = ListingOwnerPolicy.can_read(
                {"id": actor.id, "role": actor.role}, listing
            )
        else:
            authorized = False

        if not authorized:
            return {"ok": False, "error": "forbidden"}
        return {"ok": True, "application": application.model_dump()}

    def application_history(
        self, actor_id: int, application_id: int
    ) -> dict[str, Any]:
        actor = self.users.get_by_id(actor_id)
        if actor is None:
            return {"ok": False, "error": "unknown user"}
        application = self.applications.get(application_id)
        if application is None:
            return {"ok": False, "error": "application not found"}
        listing = self.listings.get(application.listing_id)
        employer_can_read = ListingOwnerPolicy.can_read(
            {"id": actor.id, "role": actor.role}, listing
        )
        if actor.role != "admin" and not employer_can_read:
            return {"ok": False, "error": "forbidden"}
        history = self.applications.history_for_application(application_id)
        return {
            "ok": True,
            "history": [row.model_dump() for row in history],
        }

    def listing_applicants(
        self, viewer_id: int, listing_id: int
    ) -> dict[str, Any]:
        viewer = self.users.get_by_id(viewer_id)
        if viewer is None:
            return {"ok": False, "error": "unknown user"}
        listing = self.listings.get(listing_id)
        if listing is None:
            return {"ok": False, "error": "listing not found"}
        if not ListingOwnerPolicy.can_read(
            {"id": viewer.id, "role": viewer.role}, listing
        ):
            return {"ok": False, "error": "forbidden"}
        rows = self.applications.for_listing(listing_id)
        return {"ok": True, "applicants": [row.model_dump() for row in rows]}

    def export_applicants(
        self, admin_id: int, listing_id: int
    ) -> dict[str, Any]:
        admin = self.users.get_by_id(admin_id)
        if admin is None or admin.role != "admin":
            return {"ok": False, "error": "admin only"}
        listing = self.listings.get(listing_id)
        if listing is None:
            return {"ok": False, "error": "listing not found"}
        rows = self.applications.for_listing(listing_id)
        package = self._build_applicant_archive(listing, rows)
        self.export_audits.add(
            ExportAudit(
                admin_id=admin_id,
                listing_id=listing_id,
                applicant_count=len(rows),
            )
        )
        self.unit_of_work.commit()
        return {"ok": True, "format": "zip", "package": package}

    def transition_application(
        self, actor_id: int, application_id: int, action: str
    ) -> dict[str, Any]:
        actor = self.users.get_by_id(actor_id)
        if actor is None:
            return {"ok": False, "error": "unknown user"}
        if action not in ACTIONS or action == ApplicationAction.REOPEN:
            return {"ok": False, "error": "use the admin reopen operation"}

        application = self.applications.get(application_id)
        if application is None:
            return {"ok": False, "error": "application not found"}
        listing = self.listings.get(application.listing_id)
        if not ListingOwnerPolicy.can_advance(
            {"id": actor.id, "role": actor.role}, listing
        ):
            return {
                "ok": False,
                "error": "only the listing employer may advance applications",
            }

        old_status = application.status
        try:
            application.apply(action)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self.applications.save(application)
        self._record_status_change(application, old_status, action, actor_id)
        application_data = application.model_dump()
        self.unit_of_work.commit()
        return {
            "ok": True,
            "application": application_data,
            "changed": True,
        }

    def reopen_application(
        self, actor_id: int, application_id: int
    ) -> dict[str, Any]:
        actor = self.users.get_by_id(actor_id)
        if actor is None or not ReopenPolicy.can_reopen({"role": actor.role}):
            return {"ok": False, "error": "admin reopen only"}
        application = self.applications.get(application_id)
        if application is None:
            return {"ok": False, "error": "application not found"}
        old_status = application.status
        try:
            application.apply(ApplicationAction.REOPEN)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self.applications.save(application)
        self._record_status_change(
            application,
            old_status,
            ApplicationAction.REOPEN,
            actor_id,
        )
        application_data = application.model_dump()
        self.unit_of_work.commit()
        return {
            "ok": True,
            "application": application_data,
            "changed": True,
        }
