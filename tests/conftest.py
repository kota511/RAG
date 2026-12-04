import base64
import binascii
import os
import secrets

import pytest
from fastapi import Request

# The app reads these when it is imported (the session cookie key) and at start-up.
os.environ.setdefault("SESSION_SECRET", "test-session-secret")
os.environ.setdefault("GOOGLE_CLIENT_ID", "test-client-id")
os.environ.setdefault("GOOGLE_CLIENT_SECRET", "test-client-secret")


def basic_auth_user(request: Request) -> str | None:
    """Test stand-in for the Google session: `auth=(name, APP_PASSWORD)` signs in as `name`.

    The real app accepts only the session cookie (tests/test_accounts.py tests it).
    A different name is a different user, so tests can check that users are kept apart.
    """
    try:
        scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return None
        name, _, password = base64.b64decode(encoded, validate=True).partition(b":")
    except (ValueError, binascii.Error):
        return None
    expected = os.environ.get("APP_PASSWORD", "").encode()
    if not expected or not secrets.compare_digest(password, expected):
        return None
    return name.decode()


@pytest.fixture(autouse=True)
def test_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.main.session_user_id", basic_auth_user)
    # Test files share a study database, so the daily AI limit would run out; its own test sets it.
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 1_000_000)


@pytest.fixture(autouse=True)
def no_real_topic_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uploads with 4+ chunks ask the model for topics; tests must never call it.

    None means "the model gave nothing", so the source gets one topic. Tests
    about topics set their own fake after this one.
    """
    monkeypatch.setattr("app.main.generate_topics", lambda chunk_starts: None)


@pytest.fixture(autouse=True)
def no_real_reranker(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real cross-encoder loads an 80 MB model. This fake keeps the order it is given,
    with scores high enough that no part is dropped as weak."""
    monkeypatch.setattr("app.main.rerank_scores", lambda query, texts: [100.0 - rank for rank in range(len(texts))])
