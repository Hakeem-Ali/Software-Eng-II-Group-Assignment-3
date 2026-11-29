from sqlmodel import Session, SQLModel, create_engine, select
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
import app.seed as seed_module
from app.models.application import Application
from app.models.application_attachment import ApplicationAttachment
from app.models.listing import Listing
from app.models.subscription import Subscription
from app.models.user import User
from app.utilities.security import verify_password


def test_seed_fills_partial_database_without_duplicate_data(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    monkeypatch.setattr(seed_module, "engine", engine)
    monkeypatch.setattr(
        seed_module,
        "ensure_db_and_tables",
        lambda: SQLModel.metadata.create_all(engine),
    )
    monkeypatch.setattr(
        seed_module,
        "drop_all",
        lambda: SQLModel.metadata.drop_all(engine),
    )

    with Session(engine) as session:
        session.add(
            User(
                username="existing",
                email="existing@example.com",
                password="unused",
                role="graduate",
            )
        )
        session.commit()

    seed_module.seed()
    seed_module.seed()

    with Session(engine) as session:
        users = session.exec(select(User)).all()
        accounts = {user.email: user for user in users}
        assert len(users) == 7
        expected_passwords = {
            "admin@example.com": "admin-dev",
            "grad.dcit@example.com": "grad-dev",
            "grad.other@example.com": "grad-dev",
            "employer@example.com": "employer-dev",
            "employer2@example.com": "employer-dev",
            "nathan.gomez@my.uwi.edu": "grad-dev",
        }
        for email, password in expected_passwords.items():
            assert verify_password(password, accounts[email].password)
        seeded_graduate = accounts["nathan.gomez@my.uwi.edu"]
        assert seeded_graduate.username == "nathan.gomez"
        assert seeded_graduate.role == "graduate"
        assert seeded_graduate.programme == "DCIT"
        listings = session.exec(select(Listing)).all()
        assert len(listings) == 5
        live_published_titles = {
            listing.title
            for listing in listings
            if listing.status == "published" and listing.deadline > "2099-01-01"
        }
        assert live_published_titles == {
            "Junior Software Engineer",
            "Data Analyst",
            "Graduate Web Developer",
        }
        assert len(session.exec(select(Subscription)).all()) == 1
        applications = session.exec(select(Application)).all()
        assert len(applications) == 2
        assert {application.listing_id for application in applications} == {
            next(
                listing.id
                for listing in listings
                if listing.title == "Graduate Web Developer"
            )
        }
        attachments = session.exec(select(ApplicationAttachment)).all()
        assert len(attachments) == 4
