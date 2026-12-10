"""Shared steps for the MCP tests: sign a user in, run the OAuth flow, call a tool.

The flow is the one a real MCP client runs: register -> /authorize -> consent
page -> /token. Nothing in it is faked.
"""
import base64
import hashlib
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)
EMAILS = {"alice": "alice@example.com", "bob": "bob@example.com"}

ISSUER = "https://testserver"
RESOURCE = "https://testserver/mcp"
RESOURCE_METADATA = "https://testserver/.well-known/oauth-protected-resource/mcp"
REDIRECT_URI = "https://client.example/callback"

# RFC 7636, appendix B: a known verifier and its S256 challenge.
RFC_VERIFIER = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
RFC_CHALLENGE = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"

MCP_HEADERS = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25"}


def add_users(db_path: Path, *user_ids: str) -> None:
    """Account rows for the Basic-auth test users, as a Google sign-in would make them.

    The consent page shows the user's email, and a deleted account must lose its tokens.
    """
    with sqlite3.connect(db_path) as db:
        for user_id in user_ids:
            db.execute(
                "INSERT INTO users (id, google_sub, email, name, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, f"google-{user_id}", EMAILS[user_id], user_id.title(),
                 datetime.now(timezone.utc).isoformat()),
            )
    db.close()


def pkce_pair() -> tuple[str, str]:
    """A new (verifier, S256 challenge) pair."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def query_of(location: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(location).query).items()}


def register(client: TestClient, name: str | None = "Test app",
             redirect_uris: list[str] | None = None, **extra) -> str:
    body = {
        "redirect_uris": redirect_uris or [REDIRECT_URI],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        **extra,
    }
    if name is not None:
        body["client_name"] = name
    response = client.post("/register", json=body)
    assert response.status_code == 201, response.text
    return response.json()["client_id"]


def authorize_params(client_id: str, challenge: str = RFC_CHALLENGE, **changes) -> dict:
    """A valid /authorize query. A change set to None leaves that field out."""
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "state-123",
        "scope": "study",
        "resource": RESOURCE,
        **changes,
    }
    return {key: value for key, value in params.items() if value is not None}


def start(client: TestClient, client_id: str, challenge: str = RFC_CHALLENGE, **changes) -> str:
    """Runs /authorize and returns the consent request id."""
    response = client.get("/authorize", params=authorize_params(client_id, challenge, **changes),
                          follow_redirects=False)
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith(f"{ISSUER}/oauth/consent?"), location
    return query_of(location)["request"]


def consent(client: TestClient, request_id: str, who: tuple[str, str] | None, decision: str = "allow", **kwargs):
    return client.post("/oauth/consent", data={"request": request_id, "decision": decision},
                       auth=who, follow_redirects=False, **kwargs)


def get_code(client: TestClient, who: tuple[str, str] | None, client_id: str,
             challenge: str = RFC_CHALLENGE, **changes) -> str:
    response = consent(client, start(client, client_id, challenge, **changes), who)
    assert response.status_code == 303, response.text
    return query_of(response.headers["location"])["code"]


def exchange(client: TestClient, code: str, client_id: str, verifier: str | None = RFC_VERIFIER,
             redirect_uri: str | None = REDIRECT_URI, resource: str | None = RESOURCE):
    form = {"grant_type": "authorization_code", "code": code, "client_id": client_id,
            "code_verifier": verifier, "redirect_uri": redirect_uri, "resource": resource}
    return client.post("/token", data={key: value for key, value in form.items() if value is not None})


def refresh(client: TestClient, refresh_token: str, client_id: str):
    return client.post("/token", data={"grant_type": "refresh_token", "refresh_token": refresh_token,
                                       "client_id": client_id})


def connect(client: TestClient, who: tuple[str, str] | None, client_id: str | None = None) -> dict:
    """The whole flow for one user. Returns the /token reply plus the client_id."""
    client_id = client_id or register(client)
    verifier, challenge = pkce_pair()
    response = exchange(client, get_code(client, who, client_id, challenge), client_id, verifier)
    assert response.status_code == 200, response.text
    return {**response.json(), "client_id": client_id}


def mcp_post(client: TestClient, access_token: str | None, body: dict, **headers):
    all_headers = {**MCP_HEADERS, **headers}
    if access_token is not None:
        all_headers["Authorization"] = f"Bearer {access_token}"
    return client.post("/mcp", json=body, headers=all_headers)


def call_tool(client: TestClient, access_token: str, name: str, arguments: dict | None = None) -> dict:
    """The JSON-RPC `result` of one tools/call."""
    response = mcp_post(client, access_token, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments or {}},
    })
    assert response.status_code == 200, response.text
    reply = response.json()
    assert "result" in reply, reply
    return reply["result"]


def list_tools(client: TestClient, access_token: str) -> list[dict]:
    response = mcp_post(client, access_token, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert response.status_code == 200, response.text
    return response.json()["result"]["tools"]


def tool_error(result: dict) -> str:
    """The message of a tool error (fails if the call did not fail)."""
    assert result.get("isError") is True, result
    return result["content"][0]["text"]


def ok(result: dict) -> dict:
    """The structured result of a tool call that worked."""
    assert not result.get("isError", False), result
    return result["structuredContent"]
