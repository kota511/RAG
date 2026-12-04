"""Accounts: Google sign-in, each user's data kept apart, daily limit, account deletion."""
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from authlib.integrations.starlette_client import OAuthError
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient, models

from app import auth
from app.answers import GeneratedAnswer
from app.main import app
from app.quiz import GradeResult
from app.vector_store import COLLECTION_NAME, EMBEDDING_SIZE, KEYWORD_COLLECTION

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)
TWO_PAGES = (Path(__file__).parent / "fixtures" / "two_pages.pdf").read_bytes()
GOOGLE_USER = {"sub": "google-123", "email": "student@example.com", "email_verified": True, "name": "Sam"}


def same_vector(texts: list[str]) -> list[list[float]]:
    # Every text gets the same vector, so a search would find any chunk it is allowed to see.
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    store = QdrantClient(":memory:")
    monkeypatch.setattr("app.main.qdrant_client", store)
    return store


@pytest.fixture
def client(qdrant: QdrantClient) -> Iterator[TestClient]:
    # https: the session cookie is Secure, so it is only sent back over HTTPS.
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


@pytest.fixture
def real_sign_in(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The real session check, with Google's token step faked. Returns the fake's user info."""
    monkeypatch.setattr("app.main.session_user_id", auth.session_user_id)
    info = dict(GOOGLE_USER)

    async def fake_token(request):
        return {"userinfo": info}

    monkeypatch.setattr(auth.oauth.google, "authorize_access_token", fake_token)
    return info


def upload_pdf(client: TestClient, who: tuple[str, str]) -> dict:
    response = client.post("/documents", files={"file": ("book.pdf", TWO_PAGES, "application/pdf")}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------------------ sign-in


def test_sign_in_makes_an_account_and_a_session(client: TestClient, real_sign_in: dict) -> None:
    assert client.get("/documents").status_code == 401

    response = client.get("/auth/callback", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "secure" in cookie and "samesite=lax" in cookie

    account = client.get("/account").json()
    assert (account["email"], account["name"]) == ("student@example.com", "Sam")
    assert client.get("/documents").status_code == 200


def test_profile_shows_picture_join_date_usage_and_sources(client: TestClient, real_sign_in: dict) -> None:
    real_sign_in["picture"] = "https://lh3.googleusercontent.com/a/photo"
    client.get("/auth/callback", follow_redirects=False)
    response = client.post("/documents", files={"file": ("book.pdf", TWO_PAGES, "application/pdf")})
    assert response.status_code == 200, response.text

    account = client.get("/account").json()

    assert account["picture"] == "https://lh3.googleusercontent.com/a/photo"
    assert account["member_since"][:4].isdigit()
    assert account["ai_requests_today"] == 1  # the upload
    assert account["sources"] == 1
    assert account["daily_ai_limit"] > 0 and account["max_sources"] == 25


def test_signing_in_again_keeps_the_same_account(client: TestClient, real_sign_in: dict, tmp_path: Path) -> None:
    client.get("/auth/callback", follow_redirects=False)
    real_sign_in["email"] = "new-address@example.com"
    client.get("/auth/callback", follow_redirects=False)

    with sqlite3.connect(tmp_path / "study.db") as db:
        assert db.execute("SELECT email FROM users").fetchall() == [("new-address@example.com",)]


def test_sign_out_ends_the_session(client: TestClient, real_sign_in: dict) -> None:
    client.get("/auth/callback", follow_redirects=False)
    assert client.post("/auth/logout").status_code == 204
    assert client.get("/documents").status_code == 401


@pytest.mark.parametrize("change", [{"email_verified": False}, {"email": ""}, {"sub": ""}])
def test_unverified_or_incomplete_google_account_is_refused(
    client: TestClient, real_sign_in: dict, change: dict
) -> None:
    real_sign_in.update(change)
    response = client.get("/auth/callback", follow_redirects=False)
    assert response.headers["location"] == "/?signin=failed"
    assert client.get("/documents").status_code == 401


def test_failed_google_step_is_refused(client: TestClient, real_sign_in: dict, monkeypatch) -> None:
    async def failing(request):
        raise OAuthError(error="mismatching_state")

    monkeypatch.setattr(auth.oauth.google, "authorize_access_token", failing)
    response = client.get("/auth/callback", follow_redirects=False)
    assert response.headers["location"] == "/?signin=failed"
    assert client.get("/documents").status_code == 401


def test_forged_cookie_is_refused(client: TestClient, real_sign_in: dict) -> None:
    client.cookies.set("session", "eyJ1c2VyX2lkIjogIngifQ==.forged.signature")
    assert client.get("/documents").status_code == 401


def test_login_sends_the_user_to_google(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(auth.oauth.google, "server_metadata", {
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth", "_loaded_at": 1,
    })
    response = client.get("/auth/login", follow_redirects=False)
    location = urlsplit(response.headers["location"])
    params = parse_qs(location.query)
    assert location.netloc == "accounts.google.com"
    assert params["redirect_uri"] == ["https://testserver/auth/callback"]
    assert params["scope"] == ["openid email profile"]
    assert params["state"]


@pytest.mark.parametrize("path", ["/", "/privacy", "/terms", "/health"])
def test_public_pages_open_without_signing_in(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 200


# ------------------------------------------------------- data kept apart


def test_one_user_never_gets_another_users_data(client: TestClient, monkeypatch) -> None:
    document = upload_pdf(client, ALICE)
    document_id = document["document_id"]
    chunk_id = document["chunks"][0]["chunk_id"]
    monkeypatch.setattr("app.main.grade_answer", lambda *args: GradeResult(score=1, feedback="fb", missing_points=["x"]))
    monkeypatch.setattr("app.main.generate_answer", lambda question, sources: GeneratedAnswer(
        answer="A.", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id]))
    grade = {"question": "Q?", "chunk_id": chunk_id, "answer": "a"}
    assert client.post("/quiz/grade", json=grade, auth=ALICE).status_code == 200
    assert client.post("/answers", json={"question": "photosynthesis?"}, auth=ALICE).status_code == 200

    # Bob sees nothing of Alice's, and cannot reach it by ID.
    for path in ("/documents", "/review", "/progress", "/chat"):
        assert client.get(path, auth=BOB).json() == [], path
    assert client.get("/due", auth=BOB).json()["due_count"] == 0
    assert client.get("/search", params={"query": "photosynthesis"}, auth=BOB).json() == []
    assert client.get("/semantic-search", params={"query": "photosynthesis"}, auth=BOB).json() == []
    for path in (f"/documents/{document_id}", f"/documents/{document_id}/file", f"/chunks/{chunk_id}"):
        assert client.get(path, auth=BOB).status_code == 404, path
    assert client.post(f"/documents/{document_id}/quiz", json={"count": 1}, auth=BOB).status_code == 404
    assert client.post("/quiz/grade", json=grade, auth=BOB).status_code == 404
    assert client.delete(f"/documents/{document_id}", auth=BOB).status_code == 404
    answer = client.post("/answers", json={"question": "photosynthesis?"}, auth=BOB).json()
    assert answer["insufficient_context"] is True and answer["citations"] == []

    # Alice still has all of it.
    assert len(client.get("/documents", auth=ALICE).json()) == 1
    assert client.get(f"/documents/{document_id}/file", auth=ALICE).status_code == 200
    assert len(client.get("/review", auth=ALICE).json()) == 1
    assert len(client.get("/chat", auth=ALICE).json()) == 1


def test_clearing_chat_clears_only_your_own(client: TestClient, monkeypatch) -> None:
    upload_pdf(client, ALICE)
    upload_pdf(client, BOB)
    monkeypatch.setattr("app.main.generate_answer", lambda question, sources: GeneratedAnswer(
        answer="A.", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id]))
    for who in (ALICE, BOB):
        client.post("/answers", json={"question": "cells?"}, auth=who)
    assert client.delete("/chat", auth=ALICE).status_code == 204
    assert client.get("/chat", auth=ALICE).json() == []
    assert len(client.get("/chat", auth=BOB).json()) == 1


# ------------------------------------------------------------ limits


def test_daily_ai_limit_refuses_the_next_request(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 2)
    for _ in range(2):
        assert client.get("/semantic-search", params={"query": "x"}, auth=ALICE).status_code == 200
    response = client.get("/semantic-search", params={"query": "x"}, auth=ALICE)
    assert response.status_code == 429
    assert "Daily limit" in response.json()["detail"]
    # The limit is per user.
    assert client.get("/semantic-search", params={"query": "x"}, auth=BOB).status_code == 200


def test_requests_refused_before_the_ai_call_do_not_count(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 1)
    for _ in range(3):
        assert client.post("/quiz/grade", json={"question": "Q?", "chunk_id": "none", "answer": "a"},
                           auth=ALICE).status_code == 404
    assert client.get("/semantic-search", params={"query": "x"}, auth=ALICE).status_code == 200


def test_source_limit_per_user(client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr("app.main.MAX_SOURCES_PER_USER", 1)
    upload_pdf(client, ALICE)
    response = client.post("/documents", files={"file": ("b.txt", "More notes.", "text/plain")}, auth=ALICE)
    assert response.status_code == 400
    assert "Delete one" in response.json()["detail"]
    upload_pdf(client, BOB)


# --------------------------------------------------------- delete account


def user_points(qdrant: QdrantClient, collection: str, user_id: str) -> int:
    only = models.Filter(must=[models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id))])
    return qdrant.count(collection, count_filter=only, exact=True).count


def test_delete_account_removes_everything_of_that_user_only(
    client: TestClient, qdrant: QdrantClient, monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("app.main.grade_answer", lambda *args: GradeResult(score=0, feedback="fb", missing_points=[]))
    monkeypatch.setattr("app.main.generate_answer", lambda question, sources: GeneratedAnswer(
        answer="A.", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id]))
    for who in (ALICE, BOB):
        document = upload_pdf(client, who)
        client.post("/quiz/grade", json={"question": "Q?", "chunk_id": document["chunks"][0]["chunk_id"],
                                         "answer": "a"}, auth=who)
        client.post("/answers", json={"question": "cells?"}, auth=who)

    assert client.delete("/account", auth=ALICE).status_code == 204

    for collection in (COLLECTION_NAME, KEYWORD_COLLECTION):
        assert user_points(qdrant, collection, "alice") == 0
        assert user_points(qdrant, collection, "bob") > 0
    with sqlite3.connect(tmp_path / "study.db") as db:
        for table in ("attempts", "chat_messages", "ai_usage"):
            rows = dict(db.execute(f"SELECT user_id, COUNT(*) FROM {table} GROUP BY user_id").fetchall())
            assert "alice" not in rows and rows["bob"] >= 1, table
    assert len(list((tmp_path / "files").iterdir())) == 1  # Bob's PDF only
    assert len(client.get("/documents", auth=BOB).json()) == 1


def test_deleted_account_cookie_no_longer_works(client: TestClient, real_sign_in: dict) -> None:
    client.get("/auth/callback", follow_redirects=False)
    saved_cookie = client.cookies.get("session")
    assert client.delete("/account").status_code == 204
    assert client.get("/documents").status_code == 401
    # A copy of the old cookie (another device) is refused too: the account is gone.
    client.cookies.set("session", saved_cookie)
    assert client.get("/documents").status_code == 401


def test_accounts_made_before_pictures_still_load(tmp_path: Path) -> None:
    from app import learning

    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE users (id TEXT PRIMARY KEY, google_sub TEXT NOT NULL UNIQUE,"
            " email TEXT NOT NULL, name TEXT, created_at TEXT NOT NULL)"
        )
        db.execute("INSERT INTO users VALUES ('u1', 'g1', 'old@example.com', 'Old', '2026-12-01')")
    db.close()

    learning.init_db(path)

    assert learning.get_user(path, "u1")["picture"] is None
