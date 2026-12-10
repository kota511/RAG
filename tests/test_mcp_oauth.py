"""SPEC 26: the OAuth 2.1 server for the remote MCP endpoint.

Discovery, client registration, /authorize, the consent page, /token, refresh,
revocation, bearer checks at /mcp and the profile API for connected apps. The
flow is never faked: only Google's token step and the paid AI calls are.
"""
import re
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app import auth
from app.answers import GeneratedAnswer
from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
from app.vector_store import EMBEDDING_SIZE
from mcp_helpers import (
    ALICE, BOB, EMAILS, ISSUER, PASSWORD, REDIRECT_URI, RESOURCE, RESOURCE_METADATA, RFC_CHALLENGE,
    RFC_VERIFIER, add_users, authorize_params, call_tool, connect, consent, exchange, get_code,
    mcp_post, ok, pkce_pair, query_of, refresh, register, start, token_hash,
)

GOOGLE_USER = {"sub": "google-777", "email": "student@example.com", "email_verified": True, "name": "Sam"}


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


@pytest.fixture
def real_sign_in(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The real session check, with Google's token step faked (as in test_accounts.py)."""
    monkeypatch.setattr("app.main.session_user_id", auth.session_user_id)
    info = dict(GOOGLE_USER)

    async def fake_token(request):
        return {"userinfo": info}

    monkeypatch.setattr(auth.oauth.google, "authorize_access_token", fake_token)
    return info


def upload(client: TestClient, who: tuple[str, str], filename: str, text: str) -> dict:
    response = client.post("/documents", files={"file": (filename, text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()


def source_names(client: TestClient, access_token: str) -> list[str]:
    return [source["filename"] for source in ok(call_tool(client, access_token, "list_sources"))["sources"]]


def rows(db_path: Path, sql: str, args: tuple = ()) -> list[tuple]:
    with sqlite3.connect(db_path) as db:
        result = db.execute(sql, args).fetchall()
    db.close()
    return result


def total_rows(db_path: Path) -> int:
    """Rows in every table: shows that a refused request saved nothing anywhere."""
    tables = [name for (name,) in rows(db_path, "SELECT name FROM sqlite_master WHERE type = 'table'")]
    return sum(rows(db_path, f'SELECT COUNT(*) FROM "{table}"')[0][0] for table in tables)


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


def assert_no_code_issued(response) -> None:
    """Refused at /authorize: no consent page, no code. A redirect may only carry an error."""
    location = response.headers.get("location", "")
    assert not location.startswith(f"{ISSUER}/oauth/consent"), location
    if location:
        assert location.startswith(REDIRECT_URI) and "error" in query_of(location), location
        assert "code" not in query_of(location)
    else:
        assert response.status_code == 400, response.text


def assert_error_page_without_redirect(response) -> None:
    assert response.status_code == 400, response.text
    assert "location" not in response.headers


# ------------------------------------------------------------ 26.1-26.4 settings and discovery


@pytest.mark.parametrize("path", [
    "/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-protected-resource",
])
def test_protected_resource_metadata_names_the_mcp_resource_and_the_issuer(client: TestClient, path: str) -> None:
    response = client.get(path)  # no sign-in

    assert response.status_code == 200
    metadata = response.json()
    assert metadata["resource"] == "https://testserver/mcp"
    assert metadata["authorization_servers"] == ["https://testserver"]
    assert metadata["scopes_supported"] == ["study"]


def test_authorization_server_metadata_lists_the_endpoints_and_rules(client: TestClient) -> None:
    response = client.get("/.well-known/oauth-authorization-server")  # no sign-in

    assert response.status_code == 200
    metadata = response.json()
    assert metadata["issuer"] == "https://testserver"
    assert metadata["authorization_endpoint"] == "https://testserver/authorize"
    assert metadata["token_endpoint"] == "https://testserver/token"
    assert metadata["registration_endpoint"] == "https://testserver/register"
    assert metadata["revocation_endpoint"] == "https://testserver/revoke"
    assert metadata["code_challenge_methods_supported"] == ["S256"]
    assert metadata["token_endpoint_auth_methods_supported"] == ["none"]
    assert sorted(metadata["grant_types_supported"]) == ["authorization_code", "refresh_token"]
    assert metadata["response_types_supported"] == ["code"]
    assert metadata["scopes_supported"] == ["study"]  # only study (26.2): no offline_access
    assert metadata["authorization_response_iss_parameter_supported"] is True


@pytest.mark.parametrize(("site_address", "expected"), [
    ("study.example.org", "https://study.example.org"),
    (None, "https://localhost"),
])
def test_without_public_url_the_issuer_comes_from_site_address_then_localhost(
    monkeypatch: pytest.MonkeyPatch, site_address: str | None, expected: str
) -> None:
    # The settings are read when the app starts (like STUDY_DB_PATH), not when it is imported.
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    if site_address is None:
        monkeypatch.delenv("SITE_ADDRESS", raising=False)
    else:
        monkeypatch.setenv("SITE_ADDRESS", site_address)
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with TestClient(app, base_url="https://testserver") as other_client:
        server = other_client.get("/.well-known/oauth-authorization-server").json()
        resource = other_client.get("/.well-known/oauth-protected-resource/mcp").json()

    assert server["issuer"] == expected
    assert server["token_endpoint"] == f"{expected}/token"
    assert resource["resource"] == f"{expected}/mcp"


# ------------------------------------------------------------ 26.5-26.6 registration


@pytest.mark.parametrize("redirect_uri", [
    "https://client.example/callback",
    "http://localhost:3000/callback",
    "http://127.0.0.1:8080/callback",
    "http://[::1]:9000/callback",
    "http://localhost/callback",  # no port
])
def test_registration_accepts_https_and_loopback_http_redirect_uris(client: TestClient, redirect_uri: str) -> None:
    client_id = register(client, redirect_uris=[redirect_uri])

    # The URI is really registered: /authorize accepts it.
    response = client.get("/authorize", params=authorize_params(client_id, redirect_uri=redirect_uri),
                          follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"].startswith(f"{ISSUER}/oauth/consent?")


@pytest.mark.parametrize("redirect_uris", [
    ["http://client.example/callback"],  # plain http off the loopback
    ["http://localhost.evil.example/callback"],  # looks like localhost, is not
    ["http://127.0.0.2/callback"],
    ["ftp://client.example/callback"],
    ["javascript:alert(1)"],
    ["not a url"],
    ["https://client.example/callback", "http://client.example/other"],  # one bad URI spoils the request
])
def test_registration_refuses_other_redirect_uris_and_saves_nothing(
    client: TestClient, db_path: Path, redirect_uris: list[str]
) -> None:
    before = total_rows(db_path)

    response = client.post("/register", json={"client_name": "Bad", "redirect_uris": redirect_uris})

    assert token_error(response) == "invalid_redirect_uri"
    assert "client_id" not in response.json()
    assert total_rows(db_path) == before


@pytest.mark.parametrize("body", [{"client_name": "No URIs"}, {"client_name": "Empty", "redirect_uris": []}])
def test_registration_without_redirect_uris_is_refused(client: TestClient, db_path: Path, body: dict) -> None:
    before = total_rows(db_path)
    response = client.post("/register", json=body)
    assert response.status_code == 400
    assert total_rows(db_path) == before


@pytest.mark.parametrize("asked_method", ["none", "client_secret_post", "client_secret_basic"])
def test_every_client_is_public_even_when_it_asks_for_a_secret(client: TestClient, asked_method: str) -> None:
    response = client.post("/register", json={
        "client_name": "Test app", "redirect_uris": [REDIRECT_URI], "token_endpoint_auth_method": asked_method,
    })

    assert response.status_code == 201, response.text
    reply = response.json()
    assert reply["token_endpoint_auth_method"] == "none"
    assert "client_secret" not in reply
    assert reply["client_id"]


def test_each_registration_gets_its_own_client_id(client: TestClient) -> None:
    assert register(client, "One") != register(client, "Two")


@pytest.mark.parametrize("scope", ["admin", "study admin", "offline_access"])
def test_registration_refuses_a_scope_other_than_study(client: TestClient, db_path: Path, scope: str) -> None:
    before = total_rows(db_path)
    response = client.post("/register", json={"client_name": "Greedy", "redirect_uris": [REDIRECT_URI],
                                              "scope": scope})
    assert response.status_code == 400
    assert total_rows(db_path) == before


@pytest.mark.parametrize("extra", [{"scope": "study"}, {}])
def test_registration_with_study_scope_or_none_is_accepted(client: TestClient, extra: dict) -> None:
    assert register(client, **extra)


# ------------------------------------------------------------ 26.7-26.9 /authorize


def test_valid_authorization_request_redirects_to_a_new_consent_request(client: TestClient) -> None:
    client_id = register(client)

    first = client.get("/authorize", params=authorize_params(client_id), follow_redirects=False)
    second = client.get("/authorize", params=authorize_params(client_id), follow_redirects=False)

    assert first.status_code == 302 and second.status_code == 302
    for response in (first, second):
        location = urlsplit(response.headers["location"])
        assert (location.scheme, location.netloc, location.path) == ("https", "testserver", "/oauth/consent")
        assert list(query_of(response.headers["location"])) == ["request"]
    assert query_of(first.headers["location"])["request"] != query_of(second.headers["location"])["request"]


@pytest.mark.parametrize("changes", [
    {"code_challenge": None},  # no PKCE
    {"code_challenge": None, "code_challenge_method": None},
    {"code_challenge_method": "plain"},
    {"code_challenge_method": "plain", "code_challenge": RFC_VERIFIER},
    {"code_challenge_method": "S512"},
    {"response_type": "token"},
    {"response_type": None},
])
def test_no_code_is_issued_without_response_type_code_and_an_s256_challenge(
    client: TestClient, changes: dict
) -> None:
    client_id = register(client)
    response = client.get("/authorize", params=authorize_params(client_id, **changes), follow_redirects=False)
    assert_no_code_issued(response)


@pytest.mark.parametrize("client_id", ["no-such-client", ""])
def test_unknown_client_gets_an_error_page_and_never_a_redirect(client: TestClient, client_id: str) -> None:
    response = client.get("/authorize", params=authorize_params(client_id), follow_redirects=False)
    assert_error_page_without_redirect(response)


@pytest.mark.parametrize("redirect_uri", [
    "https://evil.example/callback",
    "https://client.example/callback/extra",  # registered URI as a prefix only
    "https://client.example/callback?next=https://evil.example",
    "http://client.example/callback",
    "https://client.example.evil.example/callback",
])
def test_unregistered_redirect_uri_gets_an_error_page_and_never_a_redirect(
    client: TestClient, redirect_uri: str
) -> None:
    client_id = register(client)
    response = client.get("/authorize", params=authorize_params(client_id, redirect_uri=redirect_uri),
                          follow_redirects=False)
    assert_error_page_without_redirect(response)


def test_redirect_uri_may_be_left_out_only_when_the_client_has_exactly_one(client: TestClient) -> None:
    one = register(client, "One")
    two = register(client, "Two", redirect_uris=[REDIRECT_URI, "https://client.example/other"])

    assert start(client, one, redirect_uri=None)
    response = client.get("/authorize", params=authorize_params(two, redirect_uri=None), follow_redirects=False)
    assert_error_page_without_redirect(response)


def test_registered_second_redirect_uri_is_accepted(client: TestClient) -> None:
    client_id = register(client, redirect_uris=[REDIRECT_URI, "https://client.example/other"])
    assert start(client, client_id, redirect_uri="https://client.example/other")


def test_missing_challenge_method_means_s256(client: TestClient) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id, code_challenge_method=None)

    response = exchange(client, code, client_id, RFC_VERIFIER)

    assert response.status_code == 200, response.text


@pytest.mark.parametrize("resource", ["https://testserver/mcp", "https://testserver/mcp/"])
def test_resource_must_be_the_mcp_resource_a_trailing_slash_is_ignored(client: TestClient, resource: str) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id, resource=resource)
    assert exchange(client, code, client_id, resource=resource).status_code == 200


@pytest.mark.parametrize("resource", [
    "https://other.example/mcp", "https://testserver/", "https://testserver/mcp/extra", "https://testserver",
])
def test_other_resource_gets_invalid_target_at_the_redirect_uri(client: TestClient, resource: str) -> None:
    client_id = register(client)

    response = client.get("/authorize", params=authorize_params(client_id, resource=resource),
                          follow_redirects=False)

    location = response.headers["location"]
    assert response.status_code in (302, 303)
    assert location.startswith(REDIRECT_URI)
    assert query_of(location)["error"] == "invalid_target"
    assert "code" not in query_of(location)


def test_token_is_bound_to_the_mcp_resource_when_no_resource_was_sent(client: TestClient, db_path: Path) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id, resource=None)

    tokens = exchange(client, code, client_id, resource=None).json()

    for token in (tokens["access_token"], tokens["refresh_token"]):
        assert rows(db_path, "SELECT resource FROM mcp_tokens WHERE token_hash = ?",
                    (token_hash(token),)) == [("https://testserver/mcp",)]
    assert mcp_works(client, tokens["access_token"])


# ------------------------------------------------------------ 26.10-26.12 consent page


def test_consent_needs_sign_in_and_google_sign_in_returns_to_it(client: TestClient, real_sign_in: dict) -> None:
    client_id = register(client)
    request_id = start(client, client_id)
    consent_path = f"/oauth/consent?request={request_id}"

    response = client.get(consent_path, follow_redirects=False)
    assert response.status_code == 303
    assert urlsplit(response.headers["location"]).path == "/auth/login"

    response = client.get("/auth/callback", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == consent_path

    page = client.get(consent_path)
    assert page.status_code == 200
    assert "student@example.com" in page.text

    # Allow with the Google session; the token then works at /mcp.
    response = consent(client, request_id, None)
    assert response.status_code == 303, response.text
    tokens = exchange(client, query_of(response.headers["location"])["code"], client_id).json()
    assert ok(call_tool(client, tokens["access_token"], "list_sources"))["sources"] == []


def test_only_a_consent_address_is_kept_for_after_sign_in(client: TestClient, real_sign_in: dict) -> None:
    # "/oauth/consent" without "?" does not start with "/oauth/consent?", so it is not kept.
    client.get("/oauth/consent", follow_redirects=False)

    response = client.get("/auth/callback", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/"


@pytest.mark.parametrize(("who", "name", "redirect_uri", "host"), [
    (ALICE, "Notes helper", "https://notes.example/oauth/cb", "notes.example"),
    (BOB, "Flash card maker", "http://localhost:5173/cb", "localhost"),
])
def test_consent_page_shows_the_client_its_host_the_user_and_two_buttons(
    client: TestClient, who: tuple[str, str], name: str, redirect_uri: str, host: str
) -> None:
    client_id = register(client, name, redirect_uris=[redirect_uri])
    request_id = start(client, client_id, redirect_uri=redirect_uri)

    page = client.get("/oauth/consent", params={"request": request_id}, auth=who)

    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert name in page.text
    assert host in page.text
    assert EMAILS[who[0]] in page.text
    assert "Allow" in page.text and "Deny" in page.text
    # The two buttons send decision=allow and decision=deny.
    assert re.search(r"value=[\"']?allow\b", page.text) and re.search(r"value=[\"']?deny\b", page.text)
    assert page.headers["x-frame-options"] == "DENY"
    assert "no-store" in page.headers["cache-control"]


def test_consent_page_escapes_the_client_name(client: TestClient) -> None:
    client_id = register(client, "<script>alert(1)</script> & Co")
    request_id = start(client, client_id)

    page = client.get("/oauth/consent", params={"request": request_id}, auth=ALICE)

    assert "<script>alert(1)</script>" not in page.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; Co" in page.text


def test_client_without_a_name_is_shown_as_an_app_with_no_name(client: TestClient) -> None:
    client_id = register(client, name=None)
    page = client.get("/oauth/consent", params={"request": start(client, client_id)}, auth=ALICE)
    assert "An app with no name" in page.text


def test_unknown_consent_request_says_to_start_again(client: TestClient) -> None:
    for request_id in ("no-such-request", ""):
        page = client.get("/oauth/consent", params={"request": request_id}, auth=ALICE)
        assert page.status_code == 400
        assert "start again" in page.text.lower()


def test_consent_request_is_used_once(client: TestClient) -> None:
    client_id = register(client)
    request_id = start(client, client_id)
    assert consent(client, request_id, ALICE).status_code == 303

    page = client.get("/oauth/consent", params={"request": request_id}, auth=ALICE)
    assert page.status_code == 400
    assert "start again" in page.text.lower()
    again = consent(client, request_id, ALICE)
    assert again.status_code == 400
    assert "code" not in query_of(again.headers.get("location", ""))


def test_denied_consent_request_cannot_be_allowed_afterwards(client: TestClient) -> None:
    request_id = start(client, register(client))
    assert consent(client, request_id, ALICE, "deny").status_code == 303
    again = consent(client, request_id, ALICE, "allow")
    assert again.status_code == 400
    assert "code" not in query_of(again.headers.get("location", ""))


def test_consent_post_needs_a_signed_in_user(client: TestClient) -> None:
    request_id = start(client, register(client))

    response = consent(client, request_id, None)

    assert response.status_code == 401
    assert "location" not in response.headers


def test_consent_post_keeps_the_cross_site_check(client: TestClient) -> None:
    request_id = start(client, register(client))

    response = consent(client, request_id, ALICE, headers={"Origin": "https://evil.example"})

    assert response.status_code == 403
    assert "location" not in response.headers


@pytest.mark.parametrize("state", ["state-123", "xyz-789"])
def test_allow_redirects_with_code_state_and_issuer(client: TestClient, state: str) -> None:
    request_id = start(client, register(client), state=state)

    response = consent(client, request_id, ALICE, "allow")

    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith(REDIRECT_URI + "?")
    params = query_of(location)
    assert params["code"]
    assert params["state"] == state
    assert params["iss"] == "https://testserver"


def test_allow_without_state_sends_no_state(client: TestClient) -> None:
    request_id = start(client, register(client), state=None)
    params = query_of(consent(client, request_id, ALICE).headers["location"])
    assert params["code"] and "state" not in params


def test_deny_redirects_with_access_denied_and_no_code(client: TestClient) -> None:
    request_id = start(client, register(client), state="s-1")

    response = consent(client, request_id, ALICE, "deny")

    assert response.status_code == 303
    location = response.headers["location"]
    assert location.startswith(REDIRECT_URI + "?")
    params = query_of(location)
    assert (params["error"], params["state"], params["iss"]) == ("access_denied", "s-1", "https://testserver")
    assert "code" not in params


@pytest.mark.parametrize(("who", "own_file", "other_file"), [
    (BOB, "bob.txt", "alice.txt"), (ALICE, "alice.txt", "bob.txt"),
])
def test_the_code_belongs_to_the_user_who_pressed_allow(
    client: TestClient, db_path: Path, who: tuple[str, str], own_file: str, other_file: str
) -> None:
    upload(client, ALICE, "alice.txt", "Photosynthesis turns light into sugar.")
    upload(client, BOB, "bob.txt", "Mitochondria release energy in cells.")
    client_id = register(client)
    # The /authorize request carries no user; the user is whoever presses Allow.
    tokens = connect(client, who, client_id)

    assert source_names(client, tokens["access_token"]) == [own_file]
    rows_user = rows(db_path, "SELECT user_id FROM mcp_tokens WHERE token_hash = ?",
                     (token_hash(tokens["access_token"]),))
    assert rows_user == [(who[0],)]
    assert other_file not in source_names(client, tokens["access_token"])


# ------------------------------------------------------------ 26.13-26.14 /token


def test_full_flow_gives_bearer_tokens_for_the_study_scope(client: TestClient) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id)

    response = exchange(client, code, client_id, RFC_VERIFIER)

    assert response.status_code == 200, response.text
    tokens = response.json()
    assert tokens["token_type"] == "Bearer"
    assert tokens["expires_in"] == 3600
    assert tokens["scope"] == "study"
    assert tokens["access_token"] and tokens["refresh_token"]
    assert tokens["access_token"] != tokens["refresh_token"]
    assert mcp_works(client, tokens["access_token"])


def test_two_flows_give_different_tokens(client: TestClient) -> None:
    client_id = register(client)
    first, second = connect(client, ALICE, client_id), connect(client, ALICE, client_id)
    assert first["access_token"] != second["access_token"]
    assert first["refresh_token"] != second["refresh_token"]


def test_code_lasts_5_minutes_access_1_hour_refresh_30_days(client: TestClient, db_path: Path) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id)
    now = time.time()
    code_expiry = rows(db_path, "SELECT kind, expires_at FROM mcp_tokens WHERE token_hash = ?", (token_hash(code),))

    tokens = exchange(client, code, client_id).json()

    assert code_expiry[0][0] == "code"
    assert abs(code_expiry[0][1] - (now + 300)) <= 10
    for token, kind, seconds in ((tokens["access_token"], "access", 3600),
                                 (tokens["refresh_token"], "refresh", 30 * 24 * 3600)):
        [(stored_kind, expires_at)] = rows(db_path, "SELECT kind, expires_at FROM mcp_tokens WHERE token_hash = ?",
                                           (token_hash(token),))
        assert stored_kind == kind
        assert abs(expires_at - (now + seconds)) <= 10


def test_code_works_only_once(client: TestClient) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id)

    assert exchange(client, code, client_id).status_code == 200
    assert token_error(exchange(client, code, client_id)) == "invalid_grant"


def test_code_works_only_for_the_client_it_was_given_to(client: TestClient) -> None:
    client_id, other_id = register(client, "Mine"), register(client, "Other")
    code = get_code(client, ALICE, client_id)

    assert token_error(exchange(client, code, other_id)) == "invalid_grant"


def test_code_works_only_with_the_same_redirect_uri(client: TestClient) -> None:
    other_uri = "https://client.example/other"
    client_id = register(client, redirect_uris=[REDIRECT_URI, other_uri])
    code = get_code(client, ALICE, client_id)

    assert token_error(exchange(client, code, client_id, redirect_uri=other_uri)) == "invalid_grant"


@pytest.mark.parametrize("verifier", [
    pkce_pair()[0],  # a verifier of another challenge
    RFC_CHALLENGE,  # the challenge itself ("plain" PKCE)
    RFC_VERIFIER + "x",
])
def test_code_needs_the_verifier_whose_s256_hash_is_the_challenge(client: TestClient, verifier: str) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id, RFC_CHALLENGE)

    assert token_error(exchange(client, code, client_id, verifier)) == "invalid_grant"


def test_code_without_a_verifier_is_an_invalid_request(client: TestClient) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id)

    assert token_error(exchange(client, code, client_id, verifier=None)) == "invalid_request"


def test_expired_code_is_refused(client: TestClient, db_path: Path) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id)
    set_expiry(db_path, code, int(time.time()) - 1)

    assert token_error(exchange(client, code, client_id)) == "invalid_grant"


def test_made_up_code_is_refused(client: TestClient) -> None:
    client_id = register(client)
    assert token_error(exchange(client, "made-up-code", client_id)) == "invalid_grant"


def test_token_errors_are_json_with_a_description(client: TestClient) -> None:
    client_id = register(client)
    response = exchange(client, "made-up-code", client_id)
    body = response.json()
    assert body["error"] == "invalid_grant"
    assert isinstance(body["error_description"], str)


# ------------------------------------------------------------ 26.15 refresh


def test_refresh_gives_new_tokens_and_the_old_refresh_token_then_fails(client: TestClient) -> None:
    upload(client, ALICE, "alice.txt", "Photosynthesis turns light into sugar.")
    tokens = connect(client, ALICE)

    response = refresh(client, tokens["refresh_token"], tokens["client_id"])

    assert response.status_code == 200, response.text
    new = response.json()
    assert new["access_token"] != tokens["access_token"]
    assert new["refresh_token"] != tokens["refresh_token"]
    assert new["token_type"] == "Bearer" and new["expires_in"] == 3600 and new["scope"] == "study"
    # The new refresh token works once.
    assert refresh(client, new["refresh_token"], tokens["client_id"]).status_code == 200
    # Used again, it fails (26.29 then removes the user's tokens for this client).
    assert token_error(refresh(client, new["refresh_token"], tokens["client_id"])) == "invalid_grant"
    # The old refresh token still fails.
    assert token_error(refresh(client, tokens["refresh_token"], tokens["client_id"])) == "invalid_grant"


@pytest.mark.parametrize(("who", "filename"), [(ALICE, "alice.txt"), (BOB, "bob.txt")])
def test_refreshed_tokens_keep_the_user_client_and_resource(
    client: TestClient, db_path: Path, who: tuple[str, str], filename: str
) -> None:
    upload(client, ALICE, "alice.txt", "Photosynthesis turns light into sugar.")
    upload(client, BOB, "bob.txt", "Mitochondria release energy in cells.")
    tokens = connect(client, who)

    new = refresh(client, tokens["refresh_token"], tokens["client_id"]).json()

    for token in (new["access_token"], new["refresh_token"]):
        assert rows(db_path, "SELECT user_id, client_id, resource FROM mcp_tokens WHERE token_hash = ?",
                    (token_hash(token),)) == [(who[0], tokens["client_id"], RESOURCE)]
    assert source_names(client, new["access_token"]) == [filename]


def test_refresh_token_works_only_for_its_own_client(client: TestClient) -> None:
    tokens = connect(client, ALICE)
    other_id = register(client, "Other")

    assert token_error(refresh(client, tokens["refresh_token"], other_id)) == "invalid_grant"


def test_expired_refresh_token_is_refused(client: TestClient, db_path: Path) -> None:
    tokens = connect(client, ALICE)
    set_expiry(db_path, tokens["refresh_token"], int(time.time()) - 1)

    assert token_error(refresh(client, tokens["refresh_token"], tokens["client_id"])) == "invalid_grant"


def test_access_token_is_not_a_refresh_token(client: TestClient) -> None:
    tokens = connect(client, ALICE)
    assert token_error(refresh(client, tokens["access_token"], tokens["client_id"])) == "invalid_grant"


# ------------------------------------------------------------ 26.16 hashed storage


def test_codes_and_tokens_are_stored_only_as_sha256_hashes(client: TestClient, db_path: Path) -> None:
    client_id = register(client)
    code = get_code(client, ALICE, client_id)
    assert rows(db_path, "SELECT kind FROM mcp_tokens WHERE token_hash = ?", (token_hash(code),)) == [("code",)]
    first = exchange(client, code, client_id).json()
    second = refresh(client, first["refresh_token"], client_id).json()

    for token, kind in ((second["access_token"], "access"), (second["refresh_token"], "refresh")):
        assert rows(db_path, "SELECT kind FROM mcp_tokens WHERE token_hash = ?", (token_hash(token),)) == [(kind,)]
    raw = [code, first["access_token"], first["refresh_token"], second["access_token"], second["refresh_token"]]
    # Every file of the database (also a write-ahead log, if there is one).
    stored = b"".join(path.read_bytes() for path in db_path.parent.glob("study.db*"))
    for token in raw:
        assert token.encode() not in stored


# ------------------------------------------------------------ 26.17 revocation


@pytest.mark.parametrize("which", ["access_token", "refresh_token"])
def test_revoking_a_token_removes_all_tokens_of_that_user_for_that_client(client: TestClient, which: str) -> None:
    client_x, client_y = register(client, "X"), register(client, "Y")
    alice_x1, alice_x2 = connect(client, ALICE, client_x), connect(client, ALICE, client_x)
    alice_y, bob_x = connect(client, ALICE, client_y), connect(client, BOB, client_x)

    response = client.post("/revoke", data={"token": alice_x1[which], "client_id": client_x})

    assert response.status_code == 200
    for tokens in (alice_x1, alice_x2):
        assert not mcp_works(client, tokens["access_token"])
        assert token_error(refresh(client, tokens["refresh_token"], client_x)) == "invalid_grant"
    for tokens, client_id in ((alice_y, client_y), (bob_x, client_x)):
        assert mcp_works(client, tokens["access_token"])
        assert refresh(client, tokens["refresh_token"], client_id).status_code == 200


def test_revoking_an_unknown_token_is_harmless(client: TestClient) -> None:
    tokens = connect(client, ALICE)

    response = client.post("/revoke", data={"token": "made-up-token", "client_id": tokens["client_id"]})

    assert response.status_code == 200
    assert mcp_works(client, tokens["access_token"])


def test_a_token_sent_with_another_clients_id_is_not_revoked(client: TestClient) -> None:
    tokens = connect(client, ALICE)
    other_id = register(client, "Other")

    client.post("/revoke", data={"token": tokens["access_token"], "client_id": other_id})

    assert mcp_works(client, tokens["access_token"])
    assert refresh(client, tokens["refresh_token"], tokens["client_id"]).status_code == 200


# ------------------------------------------------------------ 26.18 bearer checks at /mcp


def make_expired(client, db_path, tokens):
    set_expiry(db_path, tokens["access_token"], int(time.time()) - 1)
    return tokens["access_token"]


def make_revoked(client, db_path, tokens):
    client.post("/revoke", data={"token": tokens["access_token"], "client_id": tokens["client_id"]})
    return tokens["access_token"]


def make_wrong_audience(client, db_path, tokens):
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE mcp_tokens SET resource = ? WHERE token_hash = ?",
                   ("https://other.example/mcp", token_hash(tokens["access_token"])))
    db.close()
    return tokens["access_token"]


def make_deleted_account(client, db_path, tokens):
    assert client.delete("/account", auth=ALICE).status_code == 204
    return tokens["access_token"]


BAD_TOKENS = {
    "no token": lambda client, db_path, tokens: None,
    "unknown token": lambda client, db_path, tokens: "made-up-token",
    "expired token": make_expired,
    "revoked token": make_revoked,
    "token for another resource": make_wrong_audience,
    "token of a deleted account": make_deleted_account,
    "refresh token used as access token": lambda client, db_path, tokens: tokens["refresh_token"],
}


@pytest.mark.parametrize("case", list(BAD_TOKENS))
def test_mcp_refuses_bad_tokens_with_401_and_resource_metadata(client: TestClient, db_path: Path, case: str) -> None:
    tokens = connect(client, ALICE)
    assert mcp_works(client, tokens["access_token"])  # the token worked before the change
    bearer = BAD_TOKENS[case](client, db_path, tokens)

    response = mcp_post(client, bearer, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge.startswith("Bearer")
    assert f'resource_metadata="{RESOURCE_METADATA}"' in challenge


def test_mcp_does_not_accept_the_web_sign_in(client: TestClient) -> None:
    response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                           headers={"Accept": "application/json, text/event-stream",
                                    "MCP-Protocol-Version": "2025-11-25"}, auth=ALICE)

    assert response.status_code == 401
    assert f'resource_metadata="{RESOURCE_METADATA}"' in response.headers["www-authenticate"]


def test_mcp_keeps_the_cross_site_check(client: TestClient) -> None:
    tokens = connect(client, ALICE)

    refused = mcp_post(client, tokens["access_token"], {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                       Origin="https://evil.example")
    allowed = mcp_post(client, tokens["access_token"], {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                       Origin="https://testserver")

    assert refused.status_code == 403
    assert allowed.status_code == 200


# ------------------------------------------------------------ 26.23 connected apps on the profile


def test_connected_apps_lists_each_client_with_a_live_token_oldest_first(client: TestClient) -> None:
    first, second = register(client, "Notes helper"), register(client, "Flash card maker")
    connect(client, ALICE, first)
    time.sleep(1.1)  # connect times may be whole seconds: keep the order clear
    connect(client, ALICE, second)
    connect(client, BOB, second)

    alice = client.get("/account/mcp-clients", auth=ALICE).json()
    bob = client.get("/account/mcp-clients", auth=BOB).json()

    assert [(c["client_id"], c["client_name"]) for c in alice] == [(first, "Notes helper"),
                                                                    (second, "Flash card maker")]
    assert alice[0]["connected_at"] <= alice[1]["connected_at"]
    assert [(c["client_id"], c["client_name"]) for c in bob] == [(second, "Flash card maker")]


def test_connecting_a_client_twice_lists_it_once(client: TestClient) -> None:
    client_id = register(client, "Notes helper")
    connect(client, ALICE, client_id)
    connect(client, ALICE, client_id)

    assert [c["client_id"] for c in client.get("/account/mcp-clients", auth=ALICE).json()] == [client_id]


def test_connected_apps_is_empty_for_a_user_with_none(client: TestClient) -> None:
    connect(client, BOB)
    assert client.get("/account/mcp-clients", auth=ALICE).json() == []


def test_client_whose_tokens_all_expired_is_not_listed(client: TestClient, db_path: Path) -> None:
    tokens = connect(client, ALICE)
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE mcp_tokens SET expires_at = ? WHERE user_id = 'alice'", (int(time.time()) - 1,))
    db.close()

    assert client.get("/account/mcp-clients", auth=ALICE).json() == []
    assert not mcp_works(client, tokens["access_token"])


def test_disconnecting_removes_that_users_tokens_and_codes_for_that_client_only(client: TestClient) -> None:
    client_x, client_y = register(client, "X"), register(client, "Y")
    alice_x, alice_y, bob_x = connect(client, ALICE, client_x), connect(client, ALICE, client_y), connect(client, BOB, client_x)
    verifier, challenge = pkce_pair()
    waiting_code = get_code(client, ALICE, client_x, challenge)  # allowed, not yet exchanged

    response = client.delete(f"/account/mcp-clients/{client_x}", auth=ALICE)

    assert response.status_code == 204
    assert not mcp_works(client, alice_x["access_token"])
    assert token_error(refresh(client, alice_x["refresh_token"], client_x)) == "invalid_grant"
    assert token_error(exchange(client, waiting_code, client_x, verifier)) == "invalid_grant"
    assert [c["client_id"] for c in client.get("/account/mcp-clients", auth=ALICE).json()] == [client_y]
    assert mcp_works(client, alice_y["access_token"])
    assert mcp_works(client, bob_x["access_token"])
    assert [c["client_id"] for c in client.get("/account/mcp-clients", auth=BOB).json()] == [client_x]


def test_disconnecting_a_client_the_user_has_no_tokens_for_is_404(client: TestClient) -> None:
    bob_only = register(client, "Bob's app")
    bob_tokens = connect(client, BOB, bob_only)

    assert client.delete(f"/account/mcp-clients/{bob_only}", auth=ALICE).status_code == 404
    assert client.delete("/account/mcp-clients/no-such-client", auth=ALICE).status_code == 404
    assert mcp_works(client, bob_tokens["access_token"])


def test_deleting_the_account_removes_its_mcp_tokens_only(client: TestClient, db_path: Path) -> None:
    client_id = register(client)
    connect(client, ALICE, client_id)
    get_code(client, ALICE, client_id)
    bob_tokens = connect(client, BOB, client_id)

    assert client.delete("/account", auth=ALICE).status_code == 204

    assert rows(db_path, "SELECT COUNT(*) FROM mcp_tokens WHERE user_id = 'alice'") == [(0,)]
    assert rows(db_path, "SELECT COUNT(*) FROM mcp_tokens WHERE user_id = 'bob'")[0][0] >= 2
    assert mcp_works(client, bob_tokens["access_token"])


# ------------------------------------------------------------ 26.25 the SDK's own client


def test_the_mcp_sdk_client_completes_oauth_and_calls_every_tool(client: TestClient, monkeypatch) -> None:
    """The SDK client, in process: discovery, registration, PKCE, consent, token, then each tool."""
    import httpx2
    from mcp import Client
    from mcp.client.auth import OAuthClientProvider
    from mcp.client.streamable_http import streamable_http_client
    from mcp.shared.auth import AuthorizationCodeResult, OAuthClientInformationFull, OAuthClientMetadata, OAuthToken

    document = upload(client, ALICE, "alice.txt", "Photosynthesis turns light into sugar in the leaves.")
    chunk_id = document["chunks"][0]["chunk_id"]
    monkeypatch.setattr("app.main.generate_answer", lambda question, sources: GeneratedAnswer(
        answer="Light becomes sugar.", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id]))
    monkeypatch.setattr("app.main.generate_quiz", lambda sources, count, depth: GeneratedQuiz(questions=[
        QuizQuestion(question=f"What does photosynthesis make? ({n})", chunk_id=sources[0].chunk_id,
                     key_points=["sugar"]) for n in range(count)]))
    monkeypatch.setattr("app.main.grade_answer", lambda *args: GradeResult(score=0, feedback="fb", missing_points=[]))

    class MemoryStorage:
        def __init__(self) -> None:
            self.tokens: OAuthToken | None = None
            self.client_info: OAuthClientInformationFull | None = None

        async def get_tokens(self):
            return self.tokens

        async def set_tokens(self, tokens) -> None:
            self.tokens = tokens

        async def get_client_info(self):
            return self.client_info

        async def set_client_info(self, client_info) -> None:
            self.client_info = client_info

    calls = {
        "list_sources": {},
        "search_sources": {"query": "photosynthesis", "limit": 2},
        "ask_question": {"question": "What does photosynthesis make?"},
        "make_quiz": {"document_ids": [document["document_id"]], "count": 1},
        "grade_answer": {"question": "What does it make?", "chunk_id": chunk_id, "answer": "Sugar."},
        "list_due_reviews": {},
    }

    async def run() -> tuple[set[str], dict]:
        browser = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url=ISSUER, auth=ALICE)
        answer: dict = {}

        async def redirect_handler(authorization_url: str) -> None:
            response = await browser.get(authorization_url)
            request_id = query_of(response.headers["location"])["request"]
            response = await browser.post("/oauth/consent", data={"request": request_id, "decision": "allow"})
            params = query_of(response.headers["location"])
            answer["result"] = AuthorizationCodeResult(code=params["code"], state=params.get("state"),
                                                       iss=params.get("iss"))

        async def callback_handler() -> AuthorizationCodeResult:
            return answer["result"]

        provider = OAuthClientProvider(
            server_url=RESOURCE,
            client_metadata=OAuthClientMetadata(
                client_name="SDK check", redirect_uris=[REDIRECT_URI],
                grant_types=["authorization_code", "refresh_token"], response_types=["code"],
                token_endpoint_auth_method="none",
            ),
            storage=MemoryStorage(), redirect_handler=redirect_handler, callback_handler=callback_handler,
        )
        http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), auth=provider)
        results = {}
        async with browser, http, Client(streamable_http_client(RESOURCE, http_client=http)) as mcp_client:
            names = {tool.name for tool in (await mcp_client.list_tools()).tools}
            for name, arguments in calls.items():
                results[name] = await mcp_client.call_tool(name, arguments)
        return names, results

    # Run in the app's own event loop (the one its lifespan started in).
    names, results = client.portal.call(run)

    assert names == set(calls)
    for name, result in results.items():
        assert not result.is_error, (name, result)
    assert [s["filename"] for s in results["list_sources"].structured_content["sources"]] == ["alice.txt"]
    assert results["list_due_reviews"].structured_content["due_count"] == 1  # the score-0 answer is due now
