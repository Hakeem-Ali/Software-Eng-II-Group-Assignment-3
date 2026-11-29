"""Browser-view tests for authenticated job-board workflows."""

import json
from datetime import datetime, timezone
from io import BytesIO
from zipfile import ZipFile

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.database import engine
from app.main import app
from app.models.application import Application, ApplicationHistory
from app.models.application_attachment import ApplicationAttachment
from app.models.listing import Listing
from app.seed import seed

ADMIN = ("admin", "admin-dev")
GRADUATE = ("grad.dcit", "grad-dev")
EMPLOYER = ("employer", "employer-dev")
OTHER_EMPLOYER = ("employer2", "employer-dev")


def new_client() -> TestClient:
    return TestClient(app)


def login(client: TestClient, credentials: tuple[str, str]) -> None:
    response = client.post(
        "/login",
        data={"username": credentials[0], "password": credentials[1]},
        follow_redirects=False,
    )
    assert response.status_code == 303


def setup_function() -> None:
    seed(reset=True)


def application_files(
    cover_letter: bytes = b"%PDF-1.7\ncover letter",
    resume: bytes = b"%PDF-1.7\nresume",
):
    return {
        "cover_letter": ("cover letter.pdf", cover_letter, "application/pdf"),
        "resume": ("resume.pdf", resume, "application/pdf"),
    }


def test_graduate_job_board_shows_only_live_published_listings():
    client = new_client()
    login(client, GRADUATE)

    response = client.get("/jobs")

    assert response.status_code == 200
    assert "Junior Software Engineer" in response.text
    assert "Data Analyst" in response.text
    assert "Graduate Web Developer" in response.text
    assert "QA Intern" not in response.text
    assert "Expired Analyst Role" not in response.text
    assert "Notification settings" in response.text


def test_unavailable_job_detail_renders_helpful_not_found_page():
    client = new_client()
    login(client, GRADUATE)

    response = client.get("/jobs/999")

    assert response.status_code == 404
    assert "This opportunity is no longer available" in response.text


def test_admin_dashboard_shows_listing_summaries_and_review_tables():
    admin = new_client()
    login(admin, ADMIN)

    dashboard = admin.get("/admin")

    assert dashboard.status_code == 200
    assert "All listings" in dashboard.text
    assert "Awaiting Review" in dashboard.text
    assert "Published" in dashboard.text
    assert "QA Intern" in dashboard.text
    assert "Recently Published" in dashboard.text
    assert "Junior Software Engineer" in dashboard.text
    assert "Listing Title" in dashboard.text
    assert "Apply Mode" in dashboard.text


def test_graduate_can_submit_and_view_application():
    client = new_client()
    login(client, GRADUATE)

    submitted = client.post(
        "/jobs/1/apply",
        files=application_files(
            b"%PDF-1.7\nI am interested.",
            b"%PDF-1.7\nMy resume",
        ),
        follow_redirects=False,
    )
    assert submitted.status_code == 303
    assert submitted.headers["location"] == "/applications"

    applications = client.get("/applications")
    assert applications.status_code == 200
    assert "Junior Software Engineer" in applications.text
    assert "Submitted" in applications.text

    my_applications = client.get(
        "/api/graduates/applications", params={"actor_id": 2}
    ).json()["applications"]
    application_id = next(
        item["id"]
        for item in my_applications
        if item["listing_id"] == 1
    )

    details = client.get(f"/applications/{application_id}")
    assert details.status_code == 200
    assert "Download cover letter.pdf" in details.text
    assert "Download resume.pdf" in details.text

    cover_letter = client.get(
        f"/applications/{application_id}/attachments/cover_letter"
    )
    assert cover_letter.status_code == 200
    assert cover_letter.content == b"%PDF-1.7\nI am interested."
    assert cover_letter.headers["content-disposition"].endswith(
        "filename*=UTF-8''cover%20letter.pdf"
    )
    with Session(engine) as session:
        attachments = session.exec(
            select(ApplicationAttachment).where(
                ApplicationAttachment.application_id == application_id
            )
        ).all()
    assert {attachment.attachment_type for attachment in attachments} == {
        "cover_letter",
        "resume",
    }
    assert all(
        attachment.size_bytes == len(attachment.data)
        for attachment in attachments
    )


def test_application_requires_two_valid_supported_files():
    client = new_client()
    login(client, GRADUATE)

    responses = [
        client.post(
            "/jobs/1/apply",
            files={
                "cover_letter": (
                    "letter.exe",
                    b"not a document",
                    "application/octet-stream",
                ),
                "resume": ("resume.pdf", b"%PDF-1.7\nresume", "application/pdf"),
            },
            follow_redirects=False,
        ),
        client.post(
            "/jobs/1/apply",
            files={
                "cover_letter": ("letter.pdf", b"not a PDF", "application/pdf"),
                "resume": ("resume.pdf", b"%PDF-1.7\nresume", "application/pdf"),
            },
            follow_redirects=False,
        ),
        client.post(
            "/jobs/1/apply",
            files={
                "cover_letter": (
                    "letter.pdf",
                    b"%PDF-" + b"x" * (5 * 1024 * 1024),
                    "application/pdf",
                ),
                "resume": ("resume.pdf", b"%PDF-1.7\nresume", "application/pdf"),
            },
            follow_redirects=False,
        ),
        client.post(
            "/jobs/1/apply",
            files={
                "cover_letter": ("letter.pdf", b"%PDF-1.7\nletter", "application/pdf")
            },
            follow_redirects=False,
        ),
    ]

    assert all(response.status_code == 303 for response in responses)
    applications = client.get(
        "/api/graduates/applications", params={"actor_id": 2}
    ).json()["applications"]
    assert all(application["listing_id"] != 1 for application in applications)


def test_external_link_detail_does_not_render_application_form():
    client = new_client()
    published = client.post(
        "/api/admin/listings/2/publish",
        json={"actor_id": 1},
    )
    assert published.status_code == 200

    login(client, GRADUATE)
    response = client.get("/jobs/2")

    assert response.status_code == 200
    assert "https://example.com/apply/qa" in response.text
    assert "Continue to employer" in response.text
    assert "cover_letter" not in response.text


def test_employer_dashboard_is_scoped_and_can_submit_listing():
    client = new_client()
    login(client, EMPLOYER)

    dashboard = client.get("/employer")
    assert dashboard.status_code == 200
    assert "Junior Software Engineer" in dashboard.text
    assert "Expired Analyst Role" not in dashboard.text
    assert "grad.dcit@example.com" not in dashboard.text

    submitted = client.post(
        "/employer/listings/new",
        data={
            "title": "Product Designer",
            "company": "Acme Soft",
            "description": "Design product experiences.",
            "apply_mode": "external-link",
            "deadline": "2099-12-31",
            "external_url": "https://example.com/jobs/designer",
        },
        follow_redirects=False,
    )
    assert submitted.status_code == 303
    assert submitted.headers["location"] == "/employer"
    assert "Listing submitted" in client.get("/employer").text


def test_listing_form_disables_dates_before_today():
    client = new_client()
    login(client, EMPLOYER)

    response = client.get("/employer/listings/new")

    assert response.status_code == 200
    assert 'type="date"' in response.text
    assert f'min="{datetime.now(timezone.utc).date().isoformat()}"' in response.text


def test_external_listing_rejects_non_http_application_urls():
    client = new_client()
    login(client, EMPLOYER)

    response = client.post(
        "/employer/listings/new",
        data={
            "title": "Unsafe link",
            "company": "Acme Soft",
            "description": "A listing with an invalid URL.",
            "apply_mode": "external-link",
            "deadline": "2099-12-31",
            "external_url": "javascript:alert(1)",
        },
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/employer/listings/new"
    assert "Unsafe link" not in client.get("/employer").text


def test_role_restricted_views_return_forbidden():
    graduate = new_client()
    login(graduate, GRADUATE)
    forbidden = graduate.get("/employer")
    assert forbidden.status_code == 403
    assert "403" in forbidden.text
    assert "Access Denied" in forbidden.text
    assert "You do not have permission to view this page." in forbidden.text
    assert "This page is not available for your account type." in forbidden.text
    assert 'href="http://testserver/jobs">Back to Home</a>' in forbidden.text
    assert graduate.get("/admin/listings/pending").status_code == 403


def test_only_listing_owner_can_review_applicants():
    graduate = new_client()
    login(graduate, GRADUATE)
    applied = graduate.post(
        "/jobs/1/apply",
        files=application_files(b"%PDF-1.7\nCover note", b"%PDF-1.7\nResume"),
        follow_redirects=False,
    )
    assert applied.status_code == 303

    owner = new_client()
    login(owner, EMPLOYER)
    applicants = owner.get("/employer/listings/1/applicants")
    assert applicants.status_code == 200
    assert "grad.dcit@example.com" in applicants.text
    assert "Download cover letter.pdf" in applicants.text
    assert "Mark as reviewed" in applicants.text
    assert '<dialog class="review-confirm-dialog"' in applicants.text
    assert "window.confirm" not in applicants.text
    listing_applications = owner.get(
        "/api/listings/1/applicants", params={"actor_id": 4}
    ).json()["applicants"]
    application_id = next(
        item["id"]
        for item in listing_applications
        if item["graduate_id"] == 2
    )
    reviewed = owner.post(
        f"/employer/applications/{application_id}/transition",
        data={"listing_id": 1, "action": "mark_reviewed"},
        follow_redirects=False,
    )
    assert reviewed.status_code == 303
    applicants = owner.get("/employer/listings/1/applicants")
    assert 'data-dialog-title="Reject application?"' in applicants.text
    assert 'data-dialog-title="Shortlist applicant?"' in applicants.text
    assert "Add grad.dcit to your shortlist for this listing?" in applicants.text
    attachment = owner.get(f"/applications/{application_id}/attachments/resume")
    assert attachment.status_code == 200
    assert attachment.content == b"%PDF-1.7\nResume"

    transition = owner.post(
        f"/employer/applications/{application_id}/transition",
        data={"listing_id": 1, "action": "mark_reviewed"},
        follow_redirects=False,
    )
    assert transition.status_code == 303
    assert "Reviewed" in graduate.get("/applications").text

    other = new_client()
    login(other, OTHER_EMPLOYER)
    assert other.get("/employer/listings/1/applicants").status_code == 403
    other_graduate = new_client()
    login(other_graduate, ("grad.other", "grad-dev"))
    assert (
        other_graduate.get(
            f"/applications/{application_id}/attachments/resume"
        ).status_code
        == 403
    )


def test_download_applicant_package_is_disabled_when_listing_has_no_applicants():
    with Session(engine) as db:
        for model in (ApplicationAttachment, ApplicationHistory, Application):
            for record in db.exec(select(model)).all():
                db.delete(record)
        db.commit()

    admin = new_client()
    login(admin, ADMIN)
    export_page = admin.get("/admin/listings/1/export")

    assert export_page.status_code == 200
    assert (
        'type="submit" disabled>Download applicant package</button>'
        in export_page.text
    )
    assert "There are no applicants to export for this listing." in export_page.text


def test_admin_can_review_pending_and_download_audited_export():
    graduate = new_client()
    login(graduate, GRADUATE)
    assert graduate.post(
        "/jobs/1/apply",
        files=application_files(
            b"%PDF-1.7\nSensitive cover note",
            b"%PDF-1.7\nSensitive resume",
        ),
        follow_redirects=False,
    ).status_code == 303

    admin = new_client()
    login(admin, ADMIN)
    pending = admin.get("/admin/listings/pending")
    assert pending.status_code == 200
    assert "QA Intern" in pending.text
    assert "Publish listing" in pending.text
    assert "Back to admin dashboard" in pending.text
    assert '<dialog class="review-confirm-dialog"' in pending.text
    assert 'data-dialog-title="Publish this listing?"' in pending.text
    assert 'data-dialog-title="Reject this listing?"' in pending.text
    assert "window.confirm" not in pending.text

    export_page = admin.get("/admin/listings/1/export")
    assert export_page.status_code == 200
    assert "1" in export_page.text
    assert "Sensitive personal data" in export_page.text
    assert '<dialog class="review-confirm-dialog"' in export_page.text
    assert "This will download 1 applicant record(s)" in export_page.text
    assert "window.confirm" not in export_page.text
    assert (
        'type="submit" disabled>Download applicant package</button>'
        not in export_page.text
    )
    exports = admin.get("/admin/exports")
    assert exports.status_code == 200
    assert "Back to admin dashboard" in exports.text
    assert 'name="q"' in exports.text
    assert 'name="status"' in exports.text

    filtered_exports = admin.get(
        "/admin/exports", params={"q": "qa", "status": "pending"}
    )
    assert filtered_exports.status_code == 200
    assert "QA Intern" in filtered_exports.text
    assert "Junior Software Engineer" not in filtered_exports.text
    assert 'option value="pending" selected' in filtered_exports.text

    applicant_count_exports = admin.get(
        "/admin/exports", params={"q": "qa", "applicant_count": "0"}
    )
    assert applicant_count_exports.status_code == 200
    assert "QA Intern" in applicant_count_exports.text
    assert 'name="applicant_count"' in applicant_count_exports.text
    assert 'value="0"' in applicant_count_exports.text

    no_applicant_count_match = admin.get(
        "/admin/exports", params={"q": "qa", "applicant_count": "1"}
    )
    assert no_applicant_count_match.status_code == 200
    assert "QA Intern" not in no_applicant_count_match.text
    assert "No matching listings" in no_applicant_count_match.text

    no_matches = admin.get("/admin/exports", params={"q": "no such listing"})
    assert no_matches.status_code == 200
    assert "No matching listings" in no_matches.text
    assert admin.get("/admin/exports", params={"status": "invalid"}).status_code == 422
    assert admin.get("/admin/exports", params={"applicant_count": "-1"}).status_code == 422

    package = admin.post("/admin/listings/1/export")
    assert package.status_code == 200
    assert package.headers["content-type"] == "application/zip"
    assert package.headers["content-disposition"].endswith(
        'filename="listing-1-applicants.zip"'
    )
    assert package.headers["cache-control"] == "no-store"
    with ZipFile(BytesIO(package.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        applicant = manifest["applicants"][0]
        assert applicant["applicant"]["email"] == "grad.dcit@example.com"
        assert applicant["cover_letter"]["filename"] == "cover letter.pdf"
        assert applicant["resume"]["filename"] == "resume.pdf"
        assert (
            archive.read(applicant["cover_letter"]["archive_path"])
            == b"%PDF-1.7\nSensitive cover note"
        )
        assert (
            archive.read(applicant["resume"]["archive_path"])
            == b"%PDF-1.7\nSensitive resume"
        )

    api_package = admin.get(
        "/api/admin/listings/1/export",
        params={"actor_id": 1},
    )
    assert api_package.status_code == 200
    assert api_package.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(api_package.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
    assert len(manifest["applicants"]) == 1


def test_seeded_applicants_can_be_downloaded_as_export_package():
    with Session(engine) as session:
        listing = session.exec(
            select(Listing).where(
                Listing.title == "Graduate Web Developer",
                Listing.company == "Northstar Digital",
            )
        ).one()

    admin = new_client()
    login(admin, ADMIN)
    package = admin.post(f"/admin/listings/{listing.id}/export")

    assert package.status_code == 200
    assert package.headers["content-type"] == "application/zip"
    with ZipFile(BytesIO(package.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))

    assert len(manifest["applicants"]) == 2
    assert {
        applicant["applicant"]["email"]
        for applicant in manifest["applicants"]
    } == {
        "grad.dcit@example.com",
        "nathan.gomez@my.uwi.edu",
    }


def test_notification_subscription_controls_follow_graduate_eligibility():
    client = new_client()
    login(client, GRADUATE)

    subscribed = client.post(
        "/account/notifications/subscribe",
        follow_redirects=False,
    )
    assert subscribed.status_code == 303
    assert "You are subscribed" in client.get("/account/notifications").text

    unsubscribed = client.post(
        "/account/notifications/unsubscribe",
        follow_redirects=False,
    )
    assert unsubscribed.status_code == 303
    assert "Not subscribed" in client.get("/account/notifications").text

    ineligible = new_client()
    login(ineligible, ("grad.other", "grad-dev"))
    settings = ineligible.get("/account/notifications")
    assert settings.status_code == 200
    assert "Only eligible DCIT graduates" in settings.text
    assert "name=\"action\"" not in settings.text


def test_listing_submission_rejects_past_deadline():
    client = new_client()
    login(client, EMPLOYER)
    submitted = client.post(
        "/employer/listings/new",
        data={
            "title": "Expired role",
            "company": "Acme",
            "description": "Past deadline.",
            "apply_mode": "on-platform-collect",
            "deadline": "2020-01-01",
        },
        follow_redirects=False,
    )
    assert submitted.status_code == 303
    assert submitted.headers["location"] == "/employer/listings/new"
    form = client.get("/employer/listings/new")
    assert "deadline cannot be in the past" in form.text
    assert "Expired role" not in client.get("/employer").text
