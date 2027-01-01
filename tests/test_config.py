import pytest

from app.config import load_settings

URL = "postgresql+asyncpg://user:pass@db:5432/app"
SECRET = "x" * 64
REDIS = "redis://cache:6379/0"
RABBITMQ = "amqp://user:pass@broker:5672//"
PROVIDER = "http://fake-email:8000"
EVERY = {
    "DATABASE_URL": URL,
    "JWT_SECRET": SECRET,
    "REDIS_URL": REDIS,
    "RABBITMQ_URL": RABBITMQ,
    "EMAIL_PROVIDER_URL": PROVIDER,
}


def set_every_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in EVERY.items():
        monkeypatch.setenv(name, value)


def test_reads_every_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    set_every_setting(monkeypatch)

    settings = load_settings()

    assert settings.database_url == URL
    assert settings.jwt_secret == SECRET
    assert settings.redis_url == REDIS
    assert settings.rabbitmq_url == RABBITMQ
    assert settings.email_provider_url == PROVIDER


@pytest.mark.parametrize("missing", list(EVERY))
def test_a_missing_setting_names_itself(
    monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    set_every_setting(monkeypatch)
    monkeypatch.delenv(missing)

    with pytest.raises(RuntimeError, match=missing):
        load_settings()


def test_a_short_jwt_secret_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    set_every_setting(monkeypatch)
    monkeypatch.setenv("JWT_SECRET", "x" * 63)

    with pytest.raises(RuntimeError, match="at least 64"):
        load_settings()
