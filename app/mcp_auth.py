"""OAuth 2.1 for the remote MCP endpoint (SPEC 26): clients, codes, tokens and the consent page.

The MCP SDK runs the protocol (/authorize, /token, PKCE, bearer checks); this module stores
its data in the study database and adds what the SDK does not do the way the spec needs.
Tokens, codes and consent request ids are random and stored only as their SHA-256 hash.
"""
import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from mcp.server.auth.handlers.metadata import MetadataHandler, ProtectedResourceMetadataHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.token import TokenErrorResponse, TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError, RefreshToken, TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import _cors, build_metadata, cors_middleware
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken, ProtectedResourceMetadata
from starlette.routing import Route, request_response

from app import learning

SCOPE = "study"
REQUEST_SECONDS = 10 * 60
CODE_SECONDS = 5 * 60
ACCESS_SECONDS = 3600
REFRESH_SECONDS = 30 * 24 * 3600
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
REGISTER_BYTES = 16 * 1024


def hash_of(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def execute(path: str, sql: str, params: tuple = ()) -> int:
    """Runs one change; returns the number of rows it changed."""
    with closing(sqlite3.connect(path)) as db, db:
        return db.execute(sql, params).rowcount


class Provider:
    """The SDK's OAuthAuthorizationServerProvider, kept in the study database."""

    def __init__(self, db_path: str, public_url: str) -> None:
        self.db_path = db_path
        self.issuer = public_url
        self.resource = public_url + "/mcp"

    def save(self, kind: str, user_id: str | None, client_id: str, scopes: list[str], resource: str,
             seconds: int, details: dict | None = None, created_at: str | None = None) -> str:
        """A new random token of this kind. Only its hash is stored. created_at defaults to now."""
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        execute(self.db_path, "DELETE FROM mcp_tokens WHERE expires_at <= ?", (now,))  # tidy up expired rows
        execute(
            self.db_path,
            "INSERT INTO mcp_tokens (token_hash, kind, user_id, client_id, scopes, resource, expires_at,"
            " created_at, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (hash_of(token), kind, user_id, client_id, " ".join(scopes), resource, now + seconds,
             created_at or datetime.now(timezone.utc).isoformat(), json.dumps(details or {})),
        )
        return token

    def load(self, token: str, kind: str) -> dict | None:
        """The live (not expired) row of this token, or None."""
        rows = learning.query(
            self.db_path, "SELECT * FROM mcp_tokens WHERE token_hash = ? AND kind = ? AND expires_at > ?",
            (hash_of(token), kind, int(time.time())),
        )
        return rows[0] if rows else None

    def change(self, sql: str, token: str) -> dict | None:
        """Runs one change (with RETURNING *) on the token's row; its row, or None if nothing changed."""
        with closing(sqlite3.connect(self.db_path)) as db, db:
            db.row_factory = sqlite3.Row
            row = db.execute(sql, (hash_of(token),)).fetchone()
        return dict(row) if row else None

    def take(self, token: str) -> dict | None:
        """Deletes the token; its row, or None if it was already gone (so each one works once)."""
        return self.change("DELETE FROM mcp_tokens WHERE token_hash = ? RETURNING *", token)

    def issue(self, user_id: str, client_id: str, scopes: list[str], resource: str, connected_at: str) -> OAuthToken:
        # connected_at is when the user pressed Allow; every later token keeps it (SPEC 26.30).
        access = self.save("access", user_id, client_id, scopes, resource, ACCESS_SECONDS, created_at=connected_at)
        refresh = self.save("refresh", user_id, client_id, scopes, resource, REFRESH_SECONDS, created_at=connected_at)
        return OAuthToken(access_token=access, expires_in=ACCESS_SECONDS, scope=" ".join(scopes),
                          refresh_token=refresh)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        rows = learning.query(self.db_path, "SELECT client_info FROM mcp_clients WHERE client_id = ?", (client_id,))
        return OAuthClientInformationFull.model_validate_json(rows[0]["client_info"]) if rows else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # Every client is public (RFC 7591 lets the server replace what the client asked for).
        client_info.token_endpoint_auth_method = "none"
        client_info.client_secret = None
        client_info.client_secret_expires_at = None
        # Clean-up (SPEC 26.27): clients that got no code within 24 hours, and their pending requests.
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        stale = "SELECT client_id FROM mcp_clients WHERE got_code = 0 AND created_at < ?"
        execute(self.db_path, f"DELETE FROM mcp_tokens WHERE client_id IN ({stale})", (cutoff,))
        execute(self.db_path, "DELETE FROM mcp_clients WHERE got_code = 0 AND created_at < ?", (cutoff,))
        execute(self.db_path, "INSERT INTO mcp_clients (client_id, client_info, created_at) VALUES (?, ?, ?)",
                (client_info.client_id, client_info.model_dump_json(exclude_none=True),
                 datetime.now(timezone.utc).isoformat()))

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource is not None and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_target", f"resource must be {self.resource}")
        if not 43 <= len(params.code_challenge) <= 128:  # RFC 7636 4.2
            raise AuthorizeError("invalid_request", "code_challenge must be 43 to 128 characters")
        if params.state is not None and len(params.state) > 500:
            raise AuthorizeError("invalid_request", "state must be at most 500 characters")
        details = params.model_dump(
            mode="json", include={"state", "code_challenge", "redirect_uri", "redirect_uri_provided_explicitly"})
        request_id = self.save("request", None, client.client_id, params.scopes or [SCOPE], self.resource,
                               REQUEST_SECONDS, details)
        return f"{self.issuer}/oauth/consent?request={request_id}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str):
        row = self.load(authorization_code, "code")
        if row is None:
            return None
        return AuthorizationCode(code=authorization_code, client_id=row["client_id"], subject=row["user_id"],
                                 scopes=row["scopes"].split(), resource=row["resource"],
                                 expires_at=row["expires_at"], **json.loads(row["details"]))

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        code = self.take(authorization_code.code)
        if code is None:
            raise TokenError("invalid_grant", "authorization code was already used")
        return self.issue(authorization_code.subject, client.client_id, authorization_code.scopes,
                          authorization_code.resource, code["created_at"])

    async def load_refresh_token(self, client: OAuthClientInformationFull | None, refresh_token: str):
        row = self.load(refresh_token, "refresh")
        if row is None:
            # Replay of a rotated refresh token (SPEC 26.29): it may be stolen, so the connection ends.
            used = self.load(refresh_token, "used")
            if used is not None:
                disconnect(self.db_path, used["user_id"], used["client_id"])
            return None
        return RefreshToken(token=refresh_token, client_id=row["client_id"], subject=row["user_id"],
                            scopes=row["scopes"].split(), resource=row["resource"], expires_at=row["expires_at"])

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        # Rotation: the old refresh token becomes a "used" mark until it would have expired,
        # so a second use gets invalid_grant and ends the connection.
        old = self.change("UPDATE mcp_tokens SET kind = 'used' WHERE token_hash = ? AND kind = 'refresh' RETURNING *",
                          refresh_token.token)
        if old is None:
            raise TokenError("invalid_grant", "refresh token was already used")
        return self.issue(refresh_token.subject, client.client_id, scopes, refresh_token.resource, old["created_at"])

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self.load(token, "access")
        if row is None:
            return None
        return AccessToken(token=token, client_id=row["client_id"], subject=row["user_id"],
                           scopes=row["scopes"].split(), resource=row["resource"], expires_at=row["expires_at"])

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        # Revoking one token ends the whole connection for this user and client, on purpose (SPEC 26.17).
        disconnect(self.db_path, token.subject, token.client_id)


def disconnect(db_path: str, user_id: str, client_id: str) -> bool:
    """Removes all of the user's tokens and codes for the client. False if there were none."""
    return execute(db_path, "DELETE FROM mcp_tokens WHERE user_id = ? AND client_id = ?", (user_id, client_id)) > 0


def connected_clients(db_path: str, user_id: str) -> list[dict]:
    """The clients that hold a live token of the user, oldest first."""
    return learning.query(
        db_path,
        "SELECT t.client_id, json_extract(c.client_info, '$.client_name') AS client_name,"
        " MIN(t.created_at) AS connected_at FROM mcp_tokens t JOIN mcp_clients c ON c.client_id = t.client_id"
        " WHERE t.user_id = ? AND t.kind IN ('access', 'refresh') AND t.expires_at > ?"
        " GROUP BY t.client_id ORDER BY connected_at",
        (user_id, int(time.time())),
    )


# ------------------------------------------------------------ routes that replace the SDK's


def allowed_redirect_uri(uri: object) -> bool:
    """https with a host, or http on the loopback (any port)."""
    # A backslash is not valid in a URL, and the SDK reads it as "/", so its host would differ from urlsplit's.
    if not isinstance(uri, str) or "\\" in uri:
        return False
    try:
        parts = urlsplit(uri)
        host = parts.hostname
    except ValueError:
        return False
    return bool(host) and (parts.scheme == "https" or (parts.scheme == "http" and host in LOOPBACK_HOSTS))


class PublicTokenHandler(TokenHandler):
    def response(self, obj):
        # RFC 6749 5.2: a redirect_uri that does not match the code's is invalid_grant (the SDK says invalid_request).
        if isinstance(obj, TokenErrorResponse) and (obj.error_description or "").startswith("redirect_uri did not match"):
            obj = TokenErrorResponse(error="invalid_grant", error_description=obj.error_description)
        return super().response(obj)


def limited(handler, max_body_size: int = DEFAULT_MAX_REQUEST_BODY_SIZE):
    """Open to any site, as in the SDK's create_auth_routes: these endpoints use no cookie (SPEC 26.31).
    CORS is outermost, so a 413 carries its header too."""
    return _cors(RequestBodyLimitMiddleware(request_response(handler), max_body_size), ["POST", "OPTIONS"])


def routes(provider: Provider, settings: AuthSettings) -> list[Route]:
    """Routes that go before the SDK's routes of the same path."""
    metadata = build_metadata(settings.issuer_url, None, settings.client_registration_options,
                              settings.revocation_options)
    # Every client is public; the consent redirect carries iss (RFC 9207).
    metadata.token_endpoint_auth_methods_supported = ["none"]
    metadata.revocation_endpoint_auth_methods_supported = ["none"]
    metadata.authorization_response_iss_parameter_supported = True
    resource_metadata = ProtectedResourceMetadata(
        resource=settings.resource_server_url, authorization_servers=[settings.issuer_url], scopes_supported=[SCOPE])
    sdk_register = RegistrationHandler(provider, settings.client_registration_options)

    async def register(request: Request) -> Response:
        # Checked here, before the SDK parses the URIs, so a URI that is not a URL is invalid_redirect_uri too.
        try:
            uris = json.loads(await request.body()).get("redirect_uris")
        except (ValueError, AttributeError):
            uris = None
        if isinstance(uris, list) and not all(allowed_redirect_uri(uri) for uri in uris):
            return JSONResponse({"error": "invalid_redirect_uri",
                                 "error_description": "Redirect URIs must be https, or http on localhost"}, 400)
        return await sdk_register.handle(request)

    async def revoke(request: Request) -> Response:
        # RFC 7009. The SDK's handler wants a client_secret, which public clients do not have.
        form = await request.form()
        token = str(form.get("token", ""))
        found = await provider.load_access_token(token) or await provider.load_refresh_token(None, token)
        if found and found.client_id == form.get("client_id"):
            await provider.revoke_token(found)
        return Response(status_code=200, headers={"Cache-Control": "no-store"})

    return [
        Route("/.well-known/oauth-authorization-server",
              cors_middleware(MetadataHandler(metadata).handle, ["GET", "OPTIONS"]), methods=["GET", "OPTIONS"]),
        Route("/.well-known/oauth-protected-resource",
              cors_middleware(ProtectedResourceMetadataHandler(resource_metadata).handle, ["GET", "OPTIONS"]),
              methods=["GET", "OPTIONS"]),
        Route("/register", limited(register, REGISTER_BYTES), methods=["POST", "OPTIONS"]),
        Route("/token", limited(PublicTokenHandler(provider, ClientAuthenticator(provider)).handle),
              methods=["POST", "OPTIONS"]),
        Route("/revoke", limited(revoke), methods=["POST", "OPTIONS"]),
    ]


# ------------------------------------------------------------ the consent page

router = APIRouter(include_in_schema=False)

STYLE = (
    "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b1020;color:#fff;"
    "font:16px/1.5 -apple-system,system-ui,'Segoe UI',Helvetica,sans-serif}"
    "main{max-width:26rem;padding:2rem}h1{font-size:1.4rem;margin:0 0 1rem}p{color:#c9cede}"
    "strong{color:#fff}form{display:flex;gap:.75rem;margin-top:1.5rem}"
    "button{flex:1;padding:.7rem;border-radius:.6rem;border:1px solid #3a4260;background:transparent;"
    "color:#fff;font:inherit;cursor:pointer}button.allow{background:#5b6cff;border-color:#5b6cff}"
)


def html_page(body: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Connect an app · Shu</title><style>{STYLE}</style></head><body><main>{body}</main></body></html>",
        status_code, headers={"X-Frame-Options": "DENY", "Cache-Control": "no-store"},
    )


def start_again_page() -> HTMLResponse:
    return html_page("<h1>This request has ended</h1><p>It is unknown, used or more than 10 minutes old. "
                     "Go back to your app and start again.</p>", 400)


def provider_of(request: Request) -> Provider:
    return Provider(request.app.state.db_path, request.app.state.public_url)


@router.get("/oauth/consent")
async def consent_page(request: Request) -> HTMLResponse:
    provider = provider_of(request)
    request_id = request.query_params.get("request", "")
    pending = provider.load(request_id, "request")
    if pending is None:
        return start_again_page()
    client = await provider.get_client(pending["client_id"])
    host = urlsplit(json.loads(pending["details"])["redirect_uri"]).hostname
    email = learning.get_user(provider.db_path, request.state.user_id)["email"]
    return html_page(
        f"<h1>Connect {escape(client.client_name or 'An app with no name')} to Shu?</h1>"
        f"<p>It will read your sources and study results, and make quizzes and grade answers "
        f"as <strong>{escape(email)}</strong>.</p>"
        f"<p>After you choose, you go back to <strong>{escape(host or '')}</strong>.</p>"
        f'<form method="post" action="/oauth/consent"><input type="hidden" name="request" value="{escape(request_id)}">'
        '<button name="decision" value="deny">Deny</button>'
        '<button class="allow" name="decision" value="allow">Allow</button></form>'
    )


@router.post("/oauth/consent")
async def consent_decision(request: Request) -> Response:
    provider = provider_of(request)
    form = await request.form()
    request_id = str(form.get("request", ""))
    pending = provider.load(request_id, "request")
    # take(): a request works once, also when two answers arrive at the same time.
    if pending is None or not provider.take(request_id):
        return start_again_page()
    details = json.loads(pending["details"])
    state = details.pop("state")
    if form.get("decision") == "allow":
        code = provider.save("code", request.state.user_id, pending["client_id"], pending["scopes"].split(),
                             pending["resource"], CODE_SECONDS, details)
        # A client that once got a code is kept for good (SPEC 26.27).
        execute(provider.db_path, "UPDATE mcp_clients SET got_code = 1 WHERE client_id = ?", (pending["client_id"],))
        answer = {"code": code}
    else:
        answer = {"error": "access_denied"}
    location = construct_redirect_uri(details["redirect_uri"], **answer, state=state, iss=provider.issuer)
    return RedirectResponse(location, status_code=303, headers={"Cache-Control": "no-store"})
