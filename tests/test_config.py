import pytest

from app.config import load_settings

URL = "postgresql+asyncpg://user:pass@db:5432/app"
SECRET = "x" * 64


def test_reads_both_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("JWT_SECRET", SECRET)

    settings = load_settings()

    assert settings.database_url == URL
    assert settings.jwt_secret == SECRET


@pytest.mark.parametrize("missing", ["DATABASE_URL", "JWT_SECRET"])
def test_a_missing_setting_names_itself(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.delenv(missing)

    with pytest.raises(RuntimeError, match=missing):
        load_settings()


def test_a_short_jwt_secret_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("JWT_SECRET", "x" * 63)

    with pytest.raises(RuntimeError, match="at least 64"):
        load_settings()
