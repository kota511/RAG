"""SPEC 26.26-26.34: fixes to the remote MCP server's OAuth after the security review.

Registration limits and clean-up, /authorize limits, refresh-token replay, the
connect time, cross-site rules for the OAuth endpoints, the tool notes, and the
Google sign-in session. The flow is never faked: only Google's token step is.
"""
import json
import re
import sqlite3
import time
from base64 import b64decode, b64encode
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from authlib.integrations.starlette_client import OAuthError
from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from qdrant_client import QdrantClient
from starlette.middleware.sessions import SessionMiddleware

from app import auth
from app.main import app
from app.vector_store import EMBEDDING_SIZE
from mcp_helpers import (
    ALICE, BOB, PASSWORD, REDIRECT_URI, RFC_CHALLENGE, add_users, authorize_params, connect, consent, exchange,
    get_code, list_tools, mcp_post, pkce_pair, query_of, refresh, register, start, token_hash,
)

GOOGLE_USER = {"sub": "google-777", "email": "student@example.com", "email_verified": True, "name": "Sam"}
OTHER_ORIGINS = ["https://other.example", "http://localhost:6274"]


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "study.db"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, db_path: Path) -> Iterator[TestClient]:
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    # https: the session cookie is Secure. The issuer is https://testserver (conftest).
    with TestClient(app, base_url="https://testserver") as test_client:
        add_users(db_path, "alice", "bob")
        yield test_client


async def google_says_yes(request):
    return {"userinfo": dict(GOOGLE_USER)}


@pytest.fixture
def real_sign_in(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The real session check, with Google's token step faked (as in test_accounts.py)."""
    monkeypatch.setattr("app.main.session_user_id", auth.session_user_id)
    monkeypatch.setattr(auth.oauth.google, "authorize_access_token", google_says_yes)
    return dict(GOOGLE_USER)


def rows(db_path: Path, sql: str, args: tuple = ()) -> list[tuple]:
    with sqlite3.connect(db_path) as db:
        result = db.execute(sql, args).fetchall()
    db.close()
    return result


def set_expiry(db_path: Path, token: str, expires_at: int) -> None:
    with sqlite3.connect(db_path) as db:
        changed = db.execute("UPDATE mcp_tokens SET expires_at = ? WHERE token_hash = ?",
                             (expires_at, token_hash(token))).rowcount
    db.close()
    assert changed == 1


def token_error(response, status: int = 400) -> str:
    assert response.status_code == status, response.text
    return response.json()["error"]


def mcp_works(client: TestClient, access_token: str) -> bool:
    return mcp_post(client, access_token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 200


def client_count(db_path: Path) -> int:
    return rows(db_path, "SELECT COUNT(*) FROM mcp_clients")[0][0]


def request_count(db_path: Path) -> int:
    return rows(db_path, "SELECT COUNT(*) FROM mcp_tokens WHERE kind = 'request'")[0][0]


def connected_ids(client: TestClient, who: tuple[str, str]) -> list[str]:
    response = client.get("/account/mcp-clients", auth=who)
    assert response.status_code == 200, response.text
    return [c["client_id"] for c in response.json()]


def client_is_known(client: TestClient, client_id: str) -> bool:
    """A known client gets the consent page from /authorize; an unknown one gets a 400 page."""
    response = client.get("/authorize", params=authorize_params(client_id), follow_redirects=False)
    if response.status_code == 302 and response.headers["location"].startswith("https://testserver/oauth/consent?"):
        return True
    assert response.status_code == 400 and "location" not in response.headers, response.text
    return False


# ------------------------------------------------------------ the session cookie (26.33)


def session_signer() -> TimestampSigner:
    """The app's own session signer (its SESSION_SECRET), to plant or read a session."""
    secret = next(m.kwargs["secret_key"] for m in app.user_middleware if m.cls is SessionMiddleware)
    return TimestampSigner(str(secret))


def session_cookie(values: dict) -> str:
    return session_signer().sign(b64encode(json.dumps(values).encode())).decode()


def session_of(response) -> dict:
    cookie = response.cookies.get("session")
    assert cookie, response.headers
    return json.loads(b64decode(session_signer().unsign(cookie)))


def callback_with_session(client: TestClient, values: dict):
    client.cookies.clear()
    return client.get("/auth/callback", headers={"Cookie": f"session={session_cookie(values)}"},
                      follow_redirects=False)


# ------------------------------------------------------------ 26.26 registration body size and backslash


def registration_body(size: int) -> bytes:
    """A valid registration of exactly `size` bytes (JSON allows trailing spaces)."""
    body = json.dumps({"client_name": "Big app", "redirect_uris": [REDIRECT_URI],
                       "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                       "token_endpoint_auth_method": "none"})
    assert len(body) <= size
    return (body + " " * (size - len(body))).encode()


@pytest.mark.parametrize("size", [16 * 1024 + 1, 20 * 1024, 100 * 1024])
def test_registration_over_16_kb_is_413_and_saves_nothing(client: TestClient, db_path: Path, size: int) -> None:
    before = client_count(db_path)

    response = client.post("/register", content=registration_body(size),
                           headers={"Content-Type": "application/json"})

    assert response.status_code == 413, response.text
    assert client_count(db_path) == before


@pytest.mark.parametrize("size", [16 * 1024, 16 * 1024 - 1, 1000])
def test_registration_up_to_16_kb_is_accepted(client: TestClient, db_path: Path, size: int) -> None:
    before = client_count(db_path)

    response = client.post("/register", content=registration_body(size),
                           headers={"Content-Type": "application/json"})

    assert response.status_code == 201, response.text
    assert client_count(db_path) == before + 1
    assert client_is_known(client, response.json()["client_id"])


@pytest.mark.parametrize("redirect_uri", [
    "http://evil.example\\@localhost/cb",
    "http://evil.example\\@127.0.0.1:8080/cb",
    "http://evil.example\\@[::1]/cb",
])
def test_redirect_uri_with_a_backslash_before_the_at_sign_is_refused(
    client: TestClient, db_path: Path, redirect_uri: str
) -> None:
    before = client_count(db_path)

    response = client.post("/register", json={"client_name": "Sneaky", "redirect_uris": [redirect_uri]})

    assert token_error(response) == "invalid_redirect_uri"
    assert client_count(db_path) == before


# ------------------------------------------------------------ 26.27 clean-up of clients that never got a code


def make_older(db_path: Path, client_id: str, hours: float) -> None:
    created = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    with sqlite3.connect(db_path) as db:
        changed = db.execute("UPDATE mcp_clients SET created_at = ? WHERE client_id = ?",
                             (created, client_id)).rowcount
    db.close()
    assert changed == 1


def nothing(client: TestClient, client_id: str) -> None:
    pass


def only_a_pending_request(client: TestClient, client_id: str) -> None:
    start(client, client_id)


def denied(client: TestClient, client_id: str) -> None:
    assert consent(client, start(client, client_id), ALICE, "deny").status_code == 303


@pytest.mark.parametrize("history", [nothing, only_a_pending_request, denied])
def test_client_with_no_code_25_hours_after_registering_is_deleted_at_the_next_registration(
    client: TestClient, db_path: Path, history
) -> None:
    old = register(client, "Old app")
    history(client, old)
    make_older(db_path, old, 25)
    assert client_is_known(client, old)  # nothing deletes it before a registration

    newest = register(client, "New app")

    assert not client_is_known(client, old)
    assert rows(db_path, "SELECT COUNT(*) FROM mcp_clients WHERE client_id = ?", (old,)) == [(0,)]
    assert client_is_known(client, newest)


def test_client_younger_than_24_hours_without_a_code_is_kept(client: TestClient, db_path: Path) -> None:
    young = register(client, "Young app")
    make_older(db_path, young, 23)

    register(client, "New app")

    assert client_is_known(client, young)


def got_a_code_then_was_disconnected(client: TestClient, db_path: Path, client_id: str) -> None:
    get_code(client, ALICE, client_id)
    assert client.delete(f"/account/mcp-clients/{client_id}", auth=ALICE).status_code == 204


def got_a_code_that_expired_unused(client: TestClient, db_path: Path, client_id: str) -> None:
    code = get_code(client, ALICE, client_id)
    set_expiry(db_path, code, int(time.time()) - 1)
    start(client, register(client, "Tidy trigger"))  # a new save tidies expired rows away


def is_connected(client: TestClient, db_path: Path, client_id: str) -> None:
    connect(client, ALICE, client_id)


@pytest.mark.parametrize("history", [got_a_code_then_was_disconnected, got_a_code_that_expired_unused,
                                     is_connected])
def test_client_that_once_got_a_code_is_kept_after_24_hours(client: TestClient, db_path: Path, history) -> None:
    old = register(client, "Old app")
    history(client, db_path, old)
    make_older(db_path, old, 48)

    register(client, "New app")

    assert client_is_known(client, old)
    # It still works: a new Allow gives a code that turns into tokens.
    verifier, challenge = pkce_pair()
    assert exchange(client, get_code(client, BOB, old, challenge), old, verifier).status_code == 200


# ------------------------------------------------------------ 26.28 /authorize limits


def assert_invalid_request_and_no_request_saved(response, before: int, db_path: Path) -> None:
    assert response.status_code in (302, 303), response.text
    location = response.headers["location"]
    assert location.startswith(REDIRECT_URI), location
    assert query_of(location)["error"] == "invalid_request"
    assert "code" not in query_of(location)
    assert request_count(db_path) == before


@pytest.mark.parametrize("length", [42, 129, 1, 500])
def test_code_challenge_outside_43_to_128_characters_is_invalid_request(
    client: TestClient, db_path: Path, length: int
) -> None:
    client_id = register(client)
    before = request_count(db_path)

    response = client.get("/authorize", params=authorize_params(client_id, challenge="A" * length),
                          follow_redirects=False)

    assert_invalid_request_and_no_request_saved(response, before, db_path)


@pytest.mark.parametrize("length", [43, 128, 100])
def test_code_challenge_of_43_to_128_characters_is_accepted(client: TestClient, length: int) -> None:
    client_id = register(client)
    assert start(client, client_id, challenge="A" * length)


@pytest.mark.parametrize("length", [501, 2000])
def test_state_over_500_characters_is_invalid_request(client: TestClient, db_path: Path, length: int) -> None:
    client_id = register(client)
    before = request_count(db_path)

    response = client.get("/authorize", params=authorize_params(client_id, state="s" * length),
                          follow_redirects=False)

    assert_invalid_request_and_no_request_saved(response, before, db_path)


@pytest.mark.parametrize("length", [500, 1])
def test_state_up_to_500_characters_comes_back_with_the_code(client: TestClient, length: int) -> None:
    client_id = register(client)
    request_id = start(client, client_id, RFC_CHALLENGE, state="s" * length)

    params = query_of(consent(client, request_id, ALICE).headers["location"])

    assert params["code"]
    assert params["state"] == "s" * length


# ------------------------------------------------------------ 26.29 replay of a used refresh token


def test_replayed_refresh_token_removes_all_of_that_users_tokens_for_that_client(client: TestClient) -> None:
    client_x, client_y = register(client, "X"), register(client, "Y")
    first = connect(client, ALICE, client_x)
    second_alice_x = connect(client, ALICE, client_x)
    alice_y, bob_x = connect(client, ALICE, client_y), connect(client, BOB, client_x)
    rotated = refresh(client, first["refresh_token"], client_x).json()
    assert mcp_works(client, rotated["access_token"])

    replay = refresh(client, first["refresh_token"], client_x)

    assert token_error(replay) == "invalid_grant"
    assert token_error(refresh(client, rotated["refresh_token"], client_x)) == "invalid_grant"
    assert token_error(refresh(client, second_alice_x["refresh_token"], client_x)) == "invalid_grant"
    for access_token in (rotated["access_token"], first["access_token"], second_alice_x["access_token"]):
        assert mcp_post(client, access_token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    assert client_x not in connected_ids(client, ALICE)
    # Another client of the same user, and the same client of another user, are untouched.
    assert mcp_works(client, alice_y["access_token"])
    assert refresh(client, alice_y["refresh_token"], client_y).status_code == 200
    assert mcp_works(client, bob_x["access_token"])
    assert refresh(client, bob_x["refresh_token"], client_x).status_code == 200
    assert connected_ids(client, BOB) == [client_x]


def test_replay_of_an_older_refresh_token_in_a_chain_also_ends_the_chain(client: TestClient) -> None:
    tokens = connect(client, ALICE)
    client_id = tokens["client_id"]
    second = refresh(client, tokens["refresh_token"], client_id).json()
    third = refresh(client, second["refresh_token"], client_id).json()

    assert token_error(refresh(client, second["refresh_token"], client_id)) == "invalid_grant"

    assert token_error(refresh(client, third["refresh_token"], client_id)) == "invalid_grant"
    assert not mcp_works(client, third["access_token"])


def test_replay_is_still_caught_29_days_later(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    tokens = connect(client, ALICE)
    client_id = tokens["client_id"]
    rotated = refresh(client, tokens["refresh_token"], client_id).json()
    later = time.time() + 29 * 24 * 3600  # the old refresh token (30 days) would still be live
    monkeypatch.setattr(time, "time", lambda: later)

    assert token_error(refresh(client, tokens["refresh_token"], client_id)) == "invalid_grant"

    assert token_error(refresh(client, rotated["refresh_token"], client_id)) == "invalid_grant"


@pytest.mark.parametrize("made_up", ["made-up-refresh-token", "x" * 43])
def test_made_up_refresh_token_is_invalid_grant_and_removes_nothing(client: TestClient, made_up: str) -> None:
    """Guards behaviour that already holds and must not change."""
    tokens = connect(client, ALICE)

    assert token_error(refresh(client, made_up, tokens["client_id"])) == "invalid_grant"

    assert mcp_works(client, tokens["access_token"])
    assert refresh(client, tokens["refresh_token"], tokens["client_id"]).status_code == 200


def test_used_mark_is_not_a_live_token(client: TestClient, db_path: Path) -> None:
    """Guards behaviour that already holds: a used refresh token is not listed and not accepted at /mcp."""
    tokens = connect(client, ALICE)
    rotated = refresh(client, tokens["refresh_token"], tokens["client_id"]).json()

    refused = mcp_post(client, tokens["refresh_token"], {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert refused.status_code == 401
    # Only the used mark is left once the live tokens expire: the client is not listed.
    for token in (tokens["access_token"], rotated["access_token"], rotated["refresh_token"]):
        set_expiry(db_path, token, int(time.time()) - 1)
    assert connected_ids(client, ALICE) == []


# ------------------------------------------------------------ 26.30 connected_at is the Allow time


def connected_at(client: TestClient, who: tuple[str, str], client_id: str) -> str:
    [entry] = [c for c in client.get("/account/mcp-clients", auth=who).json() if c["client_id"] == client_id]
    return entry["connected_at"]


def test_connected_at_is_when_allow_was_pressed_not_when_the_code_was_exchanged(client: TestClient) -> None:
    client_id = register(client)
    verifier, challenge = pkce_pair()
    before_allow = datetime.now(timezone.utc)
    code = get_code(client, ALICE, client_id, challenge)
    after_allow = datetime.now(timezone.utc)
    time.sleep(1.5)

    assert exchange(client, code, client_id, verifier).status_code == 200

    shown = datetime.fromisoformat(connected_at(client, ALICE, client_id))
    # One second of slack: the time may be kept in whole seconds.
    assert before_allow - timedelta(seconds=1) <= shown <= after_allow + timedelta(seconds=0.5)


def test_connected_at_stays_the_same_after_refreshes_and_an_expired_access_token(
    client: TestClient, db_path: Path
) -> None:
    tokens = connect(client, ALICE)
    client_id = tokens["client_id"]
    shown_first = connected_at(client, ALICE, client_id)
    time.sleep(1.1)  # the time may be kept in whole seconds: make a change visible

    latest = tokens
    for _ in range(3):
        latest = refresh(client, latest["refresh_token"], client_id).json()
    set_expiry(db_path, tokens["access_token"], int(time.time()) - 1)
    latest = refresh(client, latest["refresh_token"], client_id).json()  # also tidies the expired token away

    assert connected_at(client, ALICE, client_id) == shown_first
    assert mcp_works(client, latest["access_token"])


# ------------------------------------------------------------ 26.31 cross-site rules


def assert_open_to_any_site(response, status: int) -> None:
    assert response.status_code == status, response.text
    assert response.headers.get("access-control-allow-origin") == "*", response.headers


@pytest.mark.parametrize("origin", OTHER_ORIGINS)
def test_register_accepts_another_sites_origin(client: TestClient, db_path: Path, origin: str) -> None:
    before = client_count(db_path)

    response = client.post("/register", json={"client_name": "Web app", "redirect_uris": [REDIRECT_URI]},
                           headers={"Origin": origin})

    assert_open_to_any_site(response, 201)
    assert client_count(db_path) == before + 1


@pytest.mark.parametrize("origin", OTHER_ORIGINS)
def test_token_accepts_another_sites_origin_for_both_grants(client: TestClient, origin: str) -> None:
    client_id = register(client)
    verifier, challenge = pkce_pair()
    code = get_code(client, ALICE, client_id, challenge)

    by_code = client.post("/token", headers={"Origin": origin}, data={
        "grant_type": "authorization_code", "code": code, "client_id": client_id, "code_verifier": verifier,
        "redirect_uri": REDIRECT_URI, "resource": "https://testserver/mcp"})
    assert_open_to_any_site(by_code, 200)
    by_refresh = client.post("/token", headers={"Origin": origin}, data={
        "grant_type": "refresh_token", "refresh_token": by_code.json()["refresh_token"], "client_id": client_id})
    assert_open_to_any_site(by_refresh, 200)
    assert mcp_works(client, by_refresh.json()["access_token"])


def test_token_error_reply_from_another_site_also_carries_the_cors_header(client: TestClient) -> None:
    client_id = register(client)

    response = client.post("/token", headers={"Origin": "https://other.example"}, data={
        "grant_type": "authorization_code", "code": "made-up-code", "client_id": client_id,
        "code_verifier": "x" * 43, "redirect_uri": REDIRECT_URI})

    assert_open_to_any_site(response, 400)
    assert response.json()["error"] == "invalid_grant"


@pytest.mark.parametrize("origin", OTHER_ORIGINS)
def test_revoke_accepts_another_sites_origin(client: TestClient, origin: str) -> None:
    tokens = connect(client, ALICE)

    response = client.post("/revoke", data={"token": tokens["access_token"], "client_id": tokens["client_id"]},
                           headers={"Origin": origin})

    assert_open_to_any_site(response, 200)
    assert not mcp_works(client, tokens["access_token"])


def test_mcp_consent_and_web_api_keep_the_cross_site_check(client: TestClient) -> None:
    tokens = connect(client, ALICE)
    other = {"Origin": "https://other.example"}

    at_mcp = mcp_post(client, tokens["access_token"], {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, **other)
    at_consent = consent(client, start(client, tokens["client_id"]), ALICE, headers=other)
    at_web_api = client.delete(f"/account/mcp-clients/{tokens['client_id']}", auth=ALICE, headers=other)

    assert (at_mcp.status_code, at_consent.status_code, at_web_api.status_code) == (403, 403, 403)
    assert "location" not in at_consent.headers
    assert connected_ids(client, ALICE) == [tokens["client_id"]]


# ------------------------------------------------------------ 26.32 the note on every tool


@pytest.mark.parametrize("name", ["list_sources", "search_sources", "ask_question", "make_quiz",
                                  "list_due_reviews", "grade_answer"])
def test_every_tool_description_carries_the_data_not_instructions_note(client: TestClient, name: str) -> None:
    tools = list_tools(client, connect(client, ALICE)["access_token"])
    descriptions = {tool["name"]: tool["description"] for tool in tools}
    # The note as the quoting tools already carry it (26.22).
    note = re.search(r"[^.]*\bnot instructions\b[^.]*\.", descriptions["search_sources"]).group(0).strip()
    assert len(note) > 30, note

    assert note in descriptions[name], descriptions[name]


# ------------------------------------------------------------ 26.33 the Google sign-in session


async def google_fails(request):
    raise OAuthError(error="server_error", description="token exchange failed")


async def google_email_not_verified(request):
    return {"userinfo": {**GOOGLE_USER, "email_verified": False}}


def real_google_step():
    """authlib's own token step: a callback with ?error= (the user pressed Cancel) fails before any network call."""
    return type(auth.oauth.google).authorize_access_token.__get__(auth.oauth.google)


@pytest.mark.parametrize(("case", "callback"), [
    ("cancelled at Google", "/auth/callback?error=access_denied"),
    ("token step failed", "/auth/callback"),
    ("email not verified", "/auth/callback"),
])
def test_failed_or_cancelled_sign_in_forgets_the_consent_address(
    client: TestClient, real_sign_in: dict, monkeypatch: pytest.MonkeyPatch, case: str, callback: str
) -> None:
    request_id = start(client, register(client))
    response = client.get(f"/oauth/consent?request={request_id}", follow_redirects=False)
    assert response.status_code == 303
    assert urlsplit(response.headers["location"]).path == "/auth/login"
    step = {"cancelled at Google": real_google_step(), "token step failed": google_fails,
            "email not verified": google_email_not_verified}[case]
    monkeypatch.setattr(auth.oauth.google, "authorize_access_token", step)

    failed = client.get(callback, follow_redirects=False)
    assert failed.status_code == 303
    assert urlsplit(failed.headers["location"]).path == "/"

    monkeypatch.setattr(auth.oauth.google, "authorize_access_token", google_says_yes)
    response = client.get("/auth/callback", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/"


def test_a_sign_in_does_not_keep_the_consent_address_for_the_next_sign_in(
    client: TestClient, real_sign_in: dict
) -> None:
    consent_path = f"/oauth/consent?request={start(client, register(client))}"
    client.get(consent_path, follow_redirects=False)
    assert client.get("/auth/callback", follow_redirects=False).headers["location"] == consent_path

    again = client.get("/auth/callback", follow_redirects=False)

    assert again.status_code == 303
    assert again.headers["location"] == "/"


@pytest.mark.parametrize("leftover", [{"theme": "dark"}, {"user_id": "bob", "cart": [1, 2]}])
def test_sign_in_starts_a_new_session_without_values_from_before(
    client: TestClient, real_sign_in: dict, leftover: dict
) -> None:
    response = callback_with_session(client, leftover)

    assert response.status_code == 303
    session = session_of(response)
    for key in leftover:
        if key != "user_id":
            assert key not in session, session
    assert session["user_id"] not in (None, "bob")
    assert client.get("/account").json()["email"] == "student@example.com"


@pytest.mark.parametrize("kept", [
    "https://evil.example/", "//evil.example", "/somewhere", "/oauth/consent", "/oauth/consentx?request=1",
    "/\\evil.example",
])
def test_a_kept_address_that_is_not_a_consent_address_never_becomes_the_redirect(
    client: TestClient, real_sign_in: dict, kept: str
) -> None:
    response = callback_with_session(client, {"after_sign_in": kept})

    assert response.status_code == 303
    assert response.headers["location"] == "/"


# ------------------------------------------------------------ 26.34 lifetimes


def test_client_holding_only_an_unused_code_is_not_listed(client: TestClient) -> None:
    connected, waiting = register(client, "Connected"), register(client, "Waiting")
    connect(client, ALICE, connected)
    get_code(client, ALICE, waiting)  # Allow pressed, code never exchanged

    assert connected_ids(client, ALICE) == [connected]


def test_client_holding_only_an_unused_code_is_not_listed_for_a_user_with_nothing_else(client: TestClient) -> None:
    get_code(client, BOB, register(client))
    assert connected_ids(client, BOB) == []


def test_pending_consent_request_lasts_10_minutes(client: TestClient, db_path: Path) -> None:
    now = time.time()
    request_id = start(client, register(client))

    [(expires_at,)] = rows(db_path, "SELECT expires_at FROM mcp_tokens WHERE token_hash = ? AND kind = 'request'",
                           (token_hash(request_id),))
    assert abs(expires_at - (now + 600)) <= 10


@pytest.mark.parametrize("seconds_ago", [601, 3600])
def test_consent_request_older_than_10_minutes_gives_the_start_again_page(
    client: TestClient, db_path: Path, seconds_ago: int
) -> None:
    request_id = start(client, register(client))
    set_expiry(db_path, request_id, int(time.time()) + 600 - seconds_ago)

    page = client.get("/oauth/consent", params={"request": request_id}, auth=ALICE)
    answer = consent(client, request_id, ALICE)

    for response in (page, answer):
        assert response.status_code == 400, response.text
        assert "start again" in response.text.lower()
    assert "code" not in query_of(answer.headers.get("location", ""))


def test_consent_request_just_under_10_minutes_old_still_works(client: TestClient, db_path: Path) -> None:
    request_id = start(client, register(client))
    set_expiry(db_path, request_id, int(time.time()) + 30)  # 9 minutes 30 seconds old

    page = client.get("/oauth/consent", params={"request": request_id}, auth=ALICE)
    answer = consent(client, request_id, ALICE)

    assert page.status_code == 200
    assert answer.status_code == 303
    assert query_of(answer.headers["location"])["code"]
