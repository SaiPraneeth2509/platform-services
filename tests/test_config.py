import pytest

from app.config import load_settings

URL = "postgresql+asyncpg://user:pass@db:5432/app"
SECRET = "x" * 64
REDIS = "redis://cache:6379/0"


def test_reads_every_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("REDIS_URL", REDIS)

    settings = load_settings()

    assert settings.database_url == URL
    assert settings.jwt_secret == SECRET
    assert settings.redis_url == REDIS


@pytest.mark.parametrize("missing", ["DATABASE_URL", "JWT_SECRET", "REDIS_URL"])
def test_a_missing_setting_names_itself(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("JWT_SECRET", SECRET)
    monkeypatch.setenv("REDIS_URL", REDIS)
    monkeypatch.delenv(missing)

    with pytest.raises(RuntimeError, match=missing):
        load_settings()


def test_a_short_jwt_secret_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("JWT_SECRET", "x" * 63)
    monkeypatch.setenv("REDIS_URL", REDIS)

    with pytest.raises(RuntimeError, match="at least 64"):
        load_settings()
