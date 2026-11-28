"""Persistence operations for application file attachments."""

from sqlmodel import Session, select

from app.models.application_attachment import ApplicationAttachment


class ApplicationAttachmentRepository:
    def __init__(self, db: Session):
        self.db = db

    def for_application(self, application_id: int) -> list[ApplicationAttachment]:
        return self.db.exec(
            select(ApplicationAttachment)
            .where(ApplicationAttachment.application_id == application_id)
            .order_by(ApplicationAttachment.id)
        ).all()

    def get_for_application(
        self, application_id: int, attachment_type: str
    ) -> ApplicationAttachment | None:
        return self.db.exec(
            select(ApplicationAttachment).where(
                ApplicationAttachment.application_id == application_id,
                ApplicationAttachment.attachment_type == attachment_type,
            )
        ).one_or_none()

    def add_many(
        self, attachments: list[ApplicationAttachment]
    ) -> list[ApplicationAttachment]:
        self.db.add_all(attachments)
        self.db.flush()
        return attachments
