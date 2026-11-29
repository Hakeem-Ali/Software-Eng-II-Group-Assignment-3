from argparse import Namespace
from types import SimpleNamespace

from app import cli


def test_init_redacts_database_password(monkeypatch, capsys):
    settings = SimpleNamespace(
        database_uri="postgresql://deploy_user:top-secret@db.example/app"
    )
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr("app.database.ensure_db_and_tables", lambda: None)

    cli.cmd_init(Namespace(drop=False, seed=False))

    output = capsys.readouterr().out
    assert "top-secret" not in output
    assert "deploy_user:****@db.example" in output
