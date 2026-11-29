"""Seed demo users and sample listings for the job-board scenario."""

from __future__ import annotations

from sqlmodel import Session, select

from app.database import drop_all, ensure_db_and_tables, engine
from app.models.application import Application, ApplicationStatus
from app.models.application_attachment import ApplicationAttachment
from app.models.listing import Listing
from app.models.subscription import Subscription
from app.models.user import User
from app.utilities.security import encrypt_password

USERS = [
    # username, email, password, role, programme, field, resume
    ("admin", "admin@example.com", "admin-dev", "admin", None, None, None),
    (
        "grad.dcit",
        "grad.dcit@example.com",
        "grad-dev",
        "graduate",
        "DCIT",
        "software",
        "DCIT graduate resume - Python, web.",
    ),
    (
        "grad.other",
        "grad.other@example.com",
        "grad-dev",
        "graduate",
        "OTHER",
        "biology",
        "Non-DCIT resume.",
    ),
    ("employer", "employer@example.com", "employer-dev", "employer", None, None, None),
    ("employer2", "employer2@example.com", "employer-dev", "employer", None, None, None),
    (
        "nathan.gomez",
        "nathan.gomez@my.uwi.edu",
        "grad-dev",
        "graduate",
        "DCIT",
        "software",
        "DCIT graduate resume - Python, web.",
    ),
]


def seed(*, reset: bool = False) -> None:
    import app.models  # noqa: F401

    if reset:
        try:
            drop_all()
        except Exception:
            pass
    ensure_db_and_tables()

    with Session(engine) as session:
        for username, email, password, role, programme, field, resume in USERS:
            existing_user = session.exec(
                select(User).where(User.email == email)
            ).first()
            if existing_user is None:
                session.add(
                    User(
                        username=username,
                        email=email,
                        password=encrypt_password(password),
                        role=role,
                        programme=programme,
                        field_preference=field,
                        resume_text=resume,
                    )
                )
        session.commit()

        employer = session.exec(
            select(User).where(User.email == "employer@example.com")
        ).one()
        employer2 = session.exec(
            select(User).where(User.email == "employer2@example.com")
        ).one()

        seed_listings = [
            Listing(
                employer_id=employer.id,
                title="Junior Software Engineer",
                company="Acme Soft",
                description="Build APIs and small UIs.",
                apply_mode="on-platform-collect",
                external_url=None,
                deadline="2099-12-31",
                status="published",
            ),
            Listing(
                employer_id=employer.id,
                title="QA Intern",
                company="Acme Soft",
                description="Manual + light automation.",
                apply_mode="external-link",
                external_url="https://example.com/apply/qa",
                deadline="2099-06-30",
                status="pending",
            ),
            Listing(
                employer_id=employer2.id,
                title="Data Analyst",
                company="XYZ Corp",
                description="Analyse and report on business data.",
                apply_mode="external-link",
                external_url="https://example.com/apply/data-analyst",
                deadline="2099-12-20",
                status="published",
            ),
            Listing(
                employer_id=employer.id,
                title="Graduate Web Developer",
                company="Northstar Digital",
                description="Build and maintain responsive web applications.",
                apply_mode="on-platform-collect",
                external_url=None,
                deadline="2099-11-30",
                status="published",
            ),
            Listing(
                employer_id=employer2.id,
                title="Expired Analyst Role",
                company="PastCo",
                description="Should not appear after deadline.",
                apply_mode="on-platform-collect",
                external_url=None,
                deadline="2020-01-01",
                status="published",
            ),
        ]
        for listing in seed_listings:
            existing_listing = session.exec(
                select(Listing).where(
                    Listing.employer_id == listing.employer_id,
                    Listing.title == listing.title,
                    Listing.company == listing.company,
                )
            ).first()
            if existing_listing is None:
                session.add(listing)
        session.commit()

        grad = session.exec(
            select(User).where(User.email == "grad.dcit@example.com")
        ).one()
        subscription = session.exec(
            select(Subscription).where(Subscription.graduate_id == grad.id)
        ).first()
        if subscription is None:
            session.add(Subscription(graduate_id=grad.id))
            session.commit()

        nathan = session.exec(
            select(User).where(User.email == "nathan.gomez@my.uwi.edu")
        ).one()
        web_listing = session.exec(
            select(Listing).where(
                Listing.title == "Graduate Web Developer",
                Listing.company == "Northstar Digital",
            )
        ).one()

        seeded_applications = (
            (
                grad,
                "cover-letter-grad-dcit.pdf",
                b"%PDF-1.7\nSeeded cover letter for grad.dcit\n",
                "resume-grad-dcit.pdf",
                b"%PDF-1.7\nSeeded resume for grad.dcit\n",
            ),
            (
                nathan,
                "cover-letter-nathan-gomez.pdf",
                b"%PDF-1.7\nSeeded cover letter for Nathan Gomez\n",
                "resume-nathan-gomez.pdf",
                b"%PDF-1.7\nSeeded resume for Nathan Gomez\n",
            ),
        )
        for (
            applicant,
            cover_filename,
            cover_data,
            resume_filename,
            resume_data,
        ) in seeded_applications:
            existing_application = session.exec(
                select(Application).where(
                    Application.graduate_id == applicant.id,
                    Application.listing_id == web_listing.id,
                )
            ).first()
            if existing_application is not None:
                continue

            application = Application(
                listing_id=web_listing.id,
                graduate_id=applicant.id,
                cover_letter=cover_filename,
                resume_text=resume_filename,
                status=ApplicationStatus.SUBMITTED,
            )
            session.add(application)
            session.flush()

            session.add_all(
                [
                    ApplicationAttachment(
                        application_id=application.id,
                        attachment_type="cover_letter",
                        filename=cover_filename,
                        content_type="application/pdf",
                        size_bytes=len(cover_data),
                        data=cover_data,
                    ),
                    ApplicationAttachment(
                        application_id=application.id,
                        attachment_type="resume",
                        filename=resume_filename,
                        content_type="application/pdf",
                        size_bytes=len(resume_data),
                        data=resume_data,
                    ),
                ]
            )
        session.commit()
