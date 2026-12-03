"""Tests for SPEC.md review round 3: 14.2, 14.8, 14.10, 14.11 and 15.1 (image pinning)."""
import http.server
import re
import shlex
import shutil
import subprocess
import threading
import time
import types
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app import sources
from app.main import app
from app.vector_store import EMBEDDING_SIZE

ROOT = Path(__file__).parent.parent
AUTH = ("user", "test-password")
PUBLIC_IP = "93.184.216.34"
SUPADATA_KEY = "sk-test-supadata-key-12345"
YOUTUBE_LINK = "https://www.youtube.com/watch?v=abc123"
FETCH_ERROR = "Could not fetch the page"
# Drip test (spec 14.2): limit 1.5 s, per-step timeout 1.0 s, one byte at 1.4 s (just before the limit),
# then the next at 2.3 s (0.9 s later, just under the step timeout). The spec lets the link stop at the
# next piece of body data or the next step timeout, so up to limit + step timeout; the margin is for slow machines.
DRIP_LIMIT = 1.5
STEP_TIMEOUT = 1.0
MARGIN = 0.5
STOP_BOUND = DRIP_LIMIT + STEP_TIMEOUT + MARGIN

client = TestClient(app)


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.setenv("APP_PASSWORD", "test-password")
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with client:
        yield


# ---------- helpers: real local HTTP server ----------


class LocalServer:
    def __init__(self, route: Callable[[http.server.BaseHTTPRequestHandler, "LocalServer"], None]):
        self.stop = threading.Event()
        self.hits = 0
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.hits += 1
                try:
                    route(self, outer)
                except (OSError, ValueError):
                    pass  # the client hung up

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., LocalServer]]:
    monkeypatch.setattr("app.sources.check_public_url", lambda url: None)
    servers: list[LocalServer] = []

    def start(route: Callable) -> LocalServer:
        server = LocalServer(route)
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.close()


def send(handler: http.server.BaseHTTPRequestHandler, status: int, body: bytes,
         headers: dict[str, str] | None = None) -> None:
    handler.send_response(status)
    for name, value in (headers or {}).items():
        handler.send_header(name, value)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.write(body)


def drip(handler: http.server.BaseHTTPRequestHandler, server: LocalServer, gap: float) -> None:
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html")
    handler.send_header("Content-Length", "1000")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.wfile.flush()
    for _ in range(1000):
        if server.stop.wait(gap):
            return
        handler.wfile.write(b"x")
        handler.wfile.flush()


def timed_drip(start: list[float]) -> Callable:
    """Headers at once, then 1 byte at 0.7 s and 1.4 s after `start[0]`, then every 0.9 s.

    The times are absolute (from when the test started the link), so the slow first request of
    httpx on some machines does not move them. Every wait is under the 1.0 s step timeout.
    """
    def route(handler: http.server.BaseHTTPRequestHandler, server: LocalServer) -> None:
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html")
        handler.send_header("Content-Length", "1000")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.flush()
        for offset in [0.7, 1.4] + [1.4 + 0.9 * k for k in range(1, 200)]:
            if server.stop.wait(max(start[0] + offset - time.monotonic(), 0.0)):
                return
            handler.wfile.write(b"x")
            handler.wfile.flush()
    return route


# ---------- 14.2: total limit (stop within one step timeout after it) ----------


def test_one_byte_just_before_the_step_timeout_stops_within_limit_plus_step_timeout(
    serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "TOTAL_TIMEOUT_SECONDS", DRIP_LIMIT)
    monkeypatch.setattr(sources, "TIMEOUT_SECONDS", STEP_TIMEOUT)
    start = [0.0]
    server = serve(timed_drip(start))

    started = start[0] = time.monotonic()
    with pytest.raises(HTTPException) as error:
        sources.fetch_page(server.base + "/")
    elapsed = time.monotonic() - started

    assert error.value.status_code == 502
    assert error.value.detail == FETCH_ERROR
    assert elapsed < STOP_BOUND


def test_one_byte_just_before_the_step_timeout_gives_502_through_the_api(
    serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "TOTAL_TIMEOUT_SECONDS", DRIP_LIMIT)
    monkeypatch.setattr(sources, "TIMEOUT_SECONDS", STEP_TIMEOUT)
    start = [0.0]
    server = serve(timed_drip(start))

    started = start[0] = time.monotonic()
    response = client.post("/documents/url", json={"url": server.base + "/"}, auth=AUTH)
    elapsed = time.monotonic() - started

    assert response.status_code == 502
    assert response.json()["detail"] == FETCH_ERROR
    assert elapsed < STOP_BOUND


def test_time_used_up_before_a_redirect_hop_stops_before_the_next_request(
    serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = serve(lambda handler, srv: send(handler, 200, b"<p>hello</p>", {"Content-Type": "text/html"}))
    monkeypatch.setattr(sources, "TOTAL_TIMEOUT_SECONDS", 0.5)
    real_get = sources.http_get
    calls: list[str] = []

    def slow_first_hop(url: str, headers: dict[str, str] | None = None) -> object:
        calls.append(url)
        if len(calls) == 1:
            time.sleep(0.8)  # the total limit is now used up
            return types.SimpleNamespace(
                status_code=302, headers={"location": target.base + "/next"}, content=b""
            )
        return real_get(url, headers)

    monkeypatch.setattr("app.sources.http_get", slow_first_hop)

    started = time.monotonic()
    with pytest.raises(HTTPException) as error:
        sources.fetch_page("http://127.0.0.1:1/start")
    elapsed = time.monotonic() - started

    assert error.value.status_code == 502
    assert error.value.detail == FETCH_ERROR
    assert target.hits == 0
    assert elapsed < 2.0


@pytest.mark.parametrize("outcome", ["page", "error status", "total limit"])
def test_the_limit_does_not_carry_over_to_a_later_youtube_call(
    serve, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    def route(handler: http.server.BaseHTTPRequestHandler, server: LocalServer) -> None:
        if handler.path.startswith("/api"):
            send(handler, 200, b'{"content": "the transcript text"}', {"Content-Type": "application/json"})
        elif handler.path == "/slow":
            drip(handler, server, 0.1)
        elif handler.path == "/missing":
            send(handler, 404, b"no", {"Content-Type": "text/html"})
        else:
            send(handler, 200, b"<p>hi</p>", {"Content-Type": "text/html"})

    server = serve(route)
    monkeypatch.setattr(sources, "SUPADATA_URL", server.base + "/api")
    monkeypatch.setattr(sources, "TOTAL_TIMEOUT_SECONDS", 0.4)
    path = {"page": "/ok", "error status": "/missing", "total limit": "/slow"}[outcome]
    try:
        sources.fetch_page(server.base + path)
    except HTTPException:
        pass
    time.sleep(0.6)  # past the first link's limit

    assert sources.fetch_youtube_transcript(YOUTUBE_LINK) == "the transcript text"


def test_total_limit_is_still_30_seconds() -> None:
    assert sources.TOTAL_TIMEOUT_SECONDS == 30


# ---------- 14.10: charset names Python cannot use ----------


@pytest.mark.parametrize("name", ["utf\x008", "utf8\x00", "\x00"])
def test_charset_python_cannot_use_falls_back_to_utf8(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    with pytest.raises(ValueError):  # the test data really raises ValueError, not LookupError
        b"x".decode(name)
    page = "<html><body><p>naïve résumé 日本語</p></body></html>".encode()
    reply = types.SimpleNamespace(
        status_code=200, headers={"content-type": f'text/html; charset="{name}"'}, content=page
    )
    monkeypatch.setattr("app.sources.http_get", lambda url, headers=None: reply)
    monkeypatch.setattr("app.sources.resolve_host", lambda host: [PUBLIC_IP])

    response = client.post("/documents/url", json={"url": "http://example.com/"}, auth=AUTH)

    assert response.status_code == 200
    assert "naïve résumé 日本語" in response.json()["text"]


# ---------- 14.8: Origin edge cases ----------


def upload_note() -> dict:
    response = client.post(
        "/documents", files={"file": ("a.txt", "Cells divide. Plants grow.", "text/plain")}, auth=AUTH
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("origin", ["null", "", "NULL"])
def test_null_or_empty_origin_post_is_refused_and_stores_nothing(origin: str) -> None:
    response = client.post(
        "/documents", files={"file": ("a.txt", "hello world", "text/plain")},
        auth=AUTH, headers={"Origin": origin},
    )

    assert response.status_code == 403
    assert client.get("/documents", auth=AUTH).json() == []


@pytest.mark.parametrize("origin", ["null", ""])
def test_null_or_empty_origin_delete_is_refused_and_keeps_the_document(origin: str) -> None:
    document_id = upload_note()["document_id"]

    response = client.delete(f"/documents/{document_id}", auth=AUTH, headers={"Origin": origin})

    assert response.status_code == 403
    assert len(client.get("/documents", auth=AUTH).json()) == 1


@pytest.mark.parametrize("origin", ["null", ""])
def test_null_or_empty_origin_url_request_does_nothing(
    monkeypatch: pytest.MonkeyPatch, origin: str
) -> None:
    calls: list[str] = []
    monkeypatch.setattr("app.sources.http_get", lambda url, headers=None: calls.append(url))

    response = client.post(
        "/documents/url", json={"url": "http://example.com/"}, auth=AUTH, headers={"Origin": origin}
    )

    assert response.status_code == 403
    assert calls == []


def test_origin_with_other_letter_case_than_the_host_is_not_refused() -> None:
    response = client.post(
        "/documents", files={"file": ("a.txt", "hello world", "text/plain")},
        auth=AUTH, headers={"Origin": "http://TestServer"},
    )

    assert response.status_code == 200
    assert len(client.get("/documents", auth=AUTH).json()) == 1


def test_host_with_other_letter_case_than_the_origin_is_not_refused() -> None:
    response = client.post(
        "/documents", files={"file": ("a.txt", "hello world", "text/plain")},
        auth=AUTH, headers={"Host": "TestServer", "Origin": "http://testserver"},
    )

    assert response.status_code == 200
    assert len(client.get("/documents", auth=AUTH).json()) == 1


def test_delete_with_other_letter_case_is_not_refused() -> None:
    document_id = upload_note()["document_id"]

    response = client.delete(
        f"/documents/{document_id}", auth=AUTH, headers={"Origin": "http://TESTSERVER"}
    )

    assert response.status_code == 204


def test_mixed_case_origin_with_other_host_is_still_refused() -> None:
    response = client.post(
        "/documents", files={"file": ("a.txt", "hello world", "text/plain")},
        auth=AUTH, headers={"Origin": "http://Evil.Example.com"},
    )

    assert response.status_code == 403


# ---------- 14.11: deploy files ----------


def is_ignored_by_vcs(path: str) -> bool:
    tool = shutil.which("git")
    assert tool, "git is needed for this test"
    result = subprocess.run([tool, "check-ignore", "-q", path], cwd=ROOT)
    assert result.returncode in (0, 1), "check-ignore failed"
    return result.returncode == 0


@pytest.mark.parametrize(
    "path",
    [".env", "data/x", "data/sub/y.db", "key.pem", "deploy/server.pem", "app.tar.gz",
     "out/app.tar.gz", "app.tgz", "out/app.tgz"],
)
def test_ignore_file_covers_secrets_data_and_archives(path: str) -> None:
    assert is_ignored_by_vcs(path)


def test_ignore_file_does_not_cover_normal_files() -> None:
    assert not is_ignored_by_vcs("app/main.py")
    assert not is_ignored_by_vcs("Caddyfile")


def test_dockerignore_ignores_tgz_files() -> None:
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    assert "*.tgz" in [line.strip() for line in lines]


def caddy_header_lines() -> list[list[str]]:
    """Tokens of each line inside the `header { ... }` block directly inside the site block."""
    depth = 0
    in_header = False
    found: list[list[str]] = []
    for raw in (ROOT / "Caddyfile").read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        plain = re.sub(r"\{[^{}\s]*\}", "", line)  # drop placeholders like {$SITE_ADDRESS}
        if depth == 1 and plain == "header {":
            in_header = True
            depth += 1
            continue
        depth += plain.count("{") - plain.count("}")
        if in_header:
            if depth < 2:
                in_header = False
            else:
                found.append(shlex.split(line))
    return found


def caddy_header(name: str) -> list[str]:
    matches = [tokens[1:] for tokens in caddy_header_lines() if tokens[0].lower() == name.lower()]
    assert len(matches) == 1, f"expected one {name} line inside the header block"
    return matches[0]


def test_caddy_header_block_exists_in_the_site_block() -> None:
    assert caddy_header_lines()


def test_caddy_sends_hsts_for_at_least_one_year() -> None:
    value = " ".join(caddy_header("Strict-Transport-Security"))
    match = re.search(r"max-age=(\d+)", value, re.IGNORECASE)
    assert match, "HSTS has no max-age"
    assert int(match.group(1)) >= 31536000


def test_caddy_sends_x_frame_options_deny() -> None:
    assert caddy_header("X-Frame-Options") == ["DENY"]


def test_caddy_sends_x_content_type_options_nosniff() -> None:
    assert caddy_header("X-Content-Type-Options") == ["nosniff"]


def test_caddy_sends_referrer_policy_same_origin() -> None:
    assert caddy_header("Referrer-Policy") == ["same-origin"]
