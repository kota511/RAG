"""Tests for SPEC.md criterion 14 (14.1 to 14.10)."""
import http.server
import json
import threading
import time
import types
from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app import sources
from app.main import app
from app.quiz import GradeResult
from app.vector_store import EMBEDDING_SIZE

AUTH = ("user", "test-password")
PUBLIC_IP = "93.184.216.34"
SUPADATA_KEY = "sk-test-supadata-key-12345"
YOUTUBE_LINK = "https://www.youtube.com/watch?v=abc123"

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
        self.seen_headers: list[dict[str, str]] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.seen_headers.append({k.lower(): v for k, v in self.headers.items()})
                try:
                    route(self, outer)
                except (OSError, ValueError):
                    pass  # the client hung up

            def log_message(self, *args: object) -> None:
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self) -> None:
        self.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def serve() -> Iterator[Callable[..., LocalServer]]:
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


# ---------- 14.1: http_get against a real server ----------


def test_http_get_does_not_follow_a_redirect(serve) -> None:
    def route(handler, server):
        if handler.path == "/start":
            send(handler, 302, b"", {"Location": "/other"})
        else:
            send(handler, 200, b"final page")

    server = serve(route)

    response = sources.http_get(server.base + "/start")

    assert response.status_code == 302
    assert response.headers["location"] == "/other"
    assert response.content == b""
    assert len(server.seen_headers) == 1  # the redirect target was never requested


def test_http_get_returns_status_headers_and_body(serve) -> None:
    server = serve(lambda h, s: send(h, 200, b"hello body", {"Content-Type": "text/plain"}))

    response = sources.http_get(server.base + "/")

    assert response.status_code == 200
    assert response.content == b"hello body"
    assert response.headers["content-type"] == "text/plain"


def test_http_get_stops_reading_soon_after_max_bytes(
    serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "MAX_BYTES", 1000)

    def route(handler, server):
        handler.send_response(200)
        handler.end_headers()
        piece = b"x" * 4096
        for _ in range(1024):  # up to 4 MiB
            handler.wfile.write(piece)

    server = serve(route)

    response = sources.http_get(server.base + "/")

    assert len(response.content) > 1000  # over the cap, so the caller can see "too large"
    assert len(response.content) < 300_000  # far less than the 4 MiB the server offers


def test_http_get_sends_the_headers_it_is_given(serve) -> None:
    server = serve(lambda h, s: send(h, 200, b"ok"))

    sources.http_get(server.base + "/", headers={"X-Api-Key": "key-123", "Accept-Encoding": "identity"})
    sources.http_get(server.base + "/", headers={"X-Api-Key": "key-456"})

    assert server.seen_headers[0]["x-api-key"] == "key-123"
    assert server.seen_headers[0]["accept-encoding"] == "identity"
    assert server.seen_headers[1]["x-api-key"] == "key-456"


def test_http_get_raises_when_the_server_sends_nothing(
    serve, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "TIMEOUT_SECONDS", 0.5)
    server = serve(lambda h, s: s.stop.wait(3))

    started = time.monotonic()
    with pytest.raises(httpx.HTTPError):
        sources.http_get(server.base + "/")

    assert time.monotonic() - started < 2.5


# ---------- 14.2: total time limit for one link ----------


@pytest.fixture
def allow_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.sources.check_public_url", lambda url: None)


def test_slow_dripping_server_returns_502_within_the_total_limit(
    serve, allow_local, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "TOTAL_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(sources, "TIMEOUT_SECONDS", 2)

    def route(handler, server):
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html")
        handler.end_headers()
        for _ in range(40):  # one byte every 0.1 s: 4 s in total, never silent for long
            handler.wfile.write(b"a")
            handler.wfile.flush()
            if server.stop.wait(0.1):
                return

    server = serve(route)

    started = time.monotonic()
    with pytest.raises(HTTPException) as caught:
        sources.fetch_page(server.base + "/")

    assert caught.value.status_code == 502
    assert caught.value.detail == "Could not fetch the page"
    assert time.monotonic() - started < 3


def test_slow_redirect_chain_returns_502_within_the_total_limit(
    serve, allow_local, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sources, "TOTAL_TIMEOUT_SECONDS", 1)
    monkeypatch.setattr(sources, "TIMEOUT_SECONDS", 2)

    def route(handler, server):
        step = int(handler.path.strip("/") or 0)
        server.stop.wait(0.5)  # each hop is quick enough alone; together they are too slow
        if step < 4:
            send(handler, 302, b"", {"Location": f"/{step + 1}"})
        else:
            send(handler, 200, b"<p>done</p>", {"Content-Type": "text/html"})

    server = serve(route)

    started = time.monotonic()
    with pytest.raises(HTTPException) as caught:
        sources.fetch_page(server.base + "/0")

    assert caught.value.status_code == 502
    assert caught.value.detail == "Could not fetch the page"
    assert time.monotonic() - started < 3


def test_fast_link_still_works_with_the_total_limit(
    serve, allow_local, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Guards behaviour that must not change.
    monkeypatch.setattr(sources, "TOTAL_TIMEOUT_SECONDS", 1)
    server = serve(lambda h, s: send(h, 200, b"<p>hi</p>", {"Content-Type": "text/html"}))

    body, media_type = sources.fetch_page(server.base + "/")

    assert body == b"<p>hi</p>"
    assert media_type == "text/html"


def test_total_timeout_constant_is_30_seconds() -> None:
    assert sources.TOTAL_TIMEOUT_SECONDS == 30


# ---------- fakes for fetch_page / API tests ----------


def reply(status: int = 200, body: bytes = b"", content_type: str = "text/html; charset=utf-8",
          location: str | None = None) -> types.SimpleNamespace:
    headers = {"content-type": content_type}
    if location is not None:
        headers["location"] = location
    return types.SimpleNamespace(status_code=status, headers=headers, content=body)


class FakeHttp:
    def __init__(self, handler: Callable[[str], object]) -> None:
        self.handler = handler
        self.urls: list[str] = []

    def __call__(self, url: str, headers: dict[str, str] | None = None) -> object:
        self.urls.append(url)
        return self.handler(url)


def install(monkeypatch: pytest.MonkeyPatch, handler: Callable[[str], object],
            hosts: dict[str, list[str]] | None = None) -> FakeHttp:
    fake = FakeHttp(handler)
    table = hosts or {}
    monkeypatch.setattr("app.sources.http_get", fake)
    monkeypatch.setattr("app.sources.resolve_host", lambda host: table.get(host, [PUBLIC_IP]))
    return fake


def add_page(link: str = "http://example.com/") -> httpx.Response:
    return client.post("/documents/url", json={"url": link}, auth=AUTH)


# ---------- 14.3: exact limits ----------


def redirect_chain(total_redirects: int) -> Callable[[str], object]:
    def handler(url: str) -> object:
        step = int(url.rsplit("/r", 1)[-1]) if "/r" in url else 0
        if step < total_redirects:
            return reply(302, location=f"http://example.com/r{step + 1}")
        return reply(200, b"<p>The final page.</p>")

    return handler


def test_five_redirects_are_followed(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(monkeypatch, redirect_chain(5))

    response = add_page("http://example.com/r0")

    assert response.status_code == 200
    assert "The final page." in response.json()["text"]
    assert len(fake.urls) == 6


def test_sixth_redirect_returns_502_too_many_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, redirect_chain(6))

    response = add_page("http://example.com/r0")

    assert response.status_code == 502
    assert response.json()["detail"] == "Too many redirects"


def test_endless_redirects_return_502_too_many_redirects(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(monkeypatch, lambda url: reply(301, location="http://example.com/again"))

    response = add_page()

    assert response.status_code == 502
    assert response.json()["detail"] == "Too many redirects"
    assert len(fake.urls) == 6


@pytest.mark.parametrize("limit", [100, 250])
def test_body_of_exactly_max_bytes_is_accepted(monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    monkeypatch.setattr("app.sources.MAX_BYTES", limit)
    body = b"<p>" + b"a" * (limit - 7) + b"</p>"
    assert len(body) == limit
    install(monkeypatch, lambda url: reply(200, body))

    response = add_page()

    assert response.status_code == 200
    assert response.json()["size_bytes"] == limit


@pytest.mark.parametrize("limit", [100, 250])
def test_body_one_byte_over_max_bytes_returns_413(monkeypatch: pytest.MonkeyPatch, limit: int) -> None:
    monkeypatch.setattr("app.sources.MAX_BYTES", limit)
    body = b"<p>" + b"a" * (limit - 6) + b"</p>"
    assert len(body) == limit + 1
    install(monkeypatch, lambda url: reply(200, body))

    response = add_page()

    assert response.status_code == 413


# ---------- 14.4: Supadata statuses ----------


def supadata_reply(status: int, content: object = "Transcript text here.") -> Callable[[str], object]:
    body = json.dumps({"content": content, "lang": "en"}).encode()
    return lambda url: reply(status, body, "application/json")


def add_video() -> httpx.Response:
    return client.post("/documents/youtube", json={"url": YOUTUBE_LINK}, auth=AUTH)


@pytest.mark.parametrize("status", [202, 206])
def test_supadata_202_and_206_return_502_even_with_content(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    install(monkeypatch, supadata_reply(status))

    response = add_video()

    assert response.status_code == 502
    assert client.get("/documents", auth=AUTH).json() == []


def test_supadata_200_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    # Guards behaviour that must not change.
    install(monkeypatch, supadata_reply(200))

    response = add_video()

    assert response.status_code == 200
    assert response.json()["text"] == "Transcript text here."


# ---------- 14.5: <nav> text ----------


@pytest.mark.parametrize(
    "page",
    [
        b"<body><nav>Home About Contact</nav><p>Octopuses have three hearts.</p></body>",
        b"<body><p>Octopuses have three hearts.</p><NAV><ul><li>Home About Contact</li></ul></NAV></body>",
    ],
)
def test_nav_text_is_not_kept(monkeypatch: pytest.MonkeyPatch, page: bytes) -> None:
    install(monkeypatch, lambda url: reply(200, page))

    response = add_page()

    assert response.status_code == 200
    text = response.json()["text"]
    assert "Octopuses have three hearts." in text
    assert "Home" not in text and "Contact" not in text


# ---------- 14.6: password edges ----------


@pytest.mark.parametrize(
    "path", ["/healthX", "/health/", "/docs", "/redoc", "/openapi.json", "/health/x"]
)
def test_paths_next_to_health_need_the_password(path: str) -> None:
    response = client.get(path)

    assert response.status_code == 401
    assert client.get(path, headers={"Authorization": "Basic wrong"}).status_code == 401


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_docs_paths_work_with_the_password(path: str) -> None:
    assert client.get(path, auth=AUTH).status_code == 200


def test_health_still_needs_no_password() -> None:
    # Guards behaviour that must not change.
    assert client.get("/health").status_code == 200


@pytest.mark.parametrize(
    "header",
    [
        "Bearer test-password",
        "Bearer dXNlcjp0ZXN0LXBhc3N3b3Jk",
        "Digest dXNlcjp0ZXN0LXBhc3N3b3Jk",
        "Token dXNlcjp0ZXN0LXBhc3N3b3Jk",
    ],
)
def test_non_basic_authorization_returns_401(header: str) -> None:
    # "dXNlcjp0ZXN0LXBhc3N3b3Jk" is base64 of "user:test-password": right password, wrong scheme.
    response = client.get("/documents", headers={"Authorization": header})

    assert response.status_code == 401


def test_basic_scheme_with_right_password_still_works() -> None:
    # Guards behaviour that must not change.
    response = client.get("/documents", headers={"Authorization": "Basic dXNlcjp0ZXN0LXBhc3N3b3Jk"})

    assert response.status_code == 200


# ---------- 14.7: carrier-grade NAT and multicast addresses ----------

REFUSED_ADDRESSES = [
    "100.64.0.0",
    "100.64.0.1",
    "100.100.100.100",
    "100.127.255.255",
    "224.0.0.1",
    "230.1.2.3",
    "239.255.255.255",
    "[ff00::1]",
    "[ff02::1]",
    "[ff0e::1234]",
]


@pytest.mark.parametrize("host", REFUSED_ADDRESSES)
def test_shared_and_multicast_addresses_are_refused(
    monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    fake = install(monkeypatch, lambda url: reply(200, b"<p>secret</p>"))

    response = add_page(f"http://{host}/")

    assert response.status_code == 400
    assert fake.urls == []


@pytest.mark.parametrize("address", ["100.64.0.1", "224.0.0.1", "ff02::1"])
def test_host_name_resolving_to_shared_or_multicast_address_is_refused(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    fake = install(monkeypatch, lambda url: reply(200), hosts={"evil.example.com": [address]})

    assert add_page("http://evil.example.com/").status_code == 400
    assert fake.urls == []


def test_redirect_to_shared_address_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(
        monkeypatch,
        lambda url: reply(302, location="http://100.64.0.1/") if "example.com" in url else reply(200),
    )

    assert add_page("http://example.com/").status_code == 400
    assert fake.urls == ["http://example.com/"]


@pytest.mark.parametrize("host", ["100.63.255.255", "100.128.0.1", "93.184.216.34"])
def test_addresses_next_to_the_shared_range_are_still_allowed(host: str) -> None:
    # Guards behaviour that must not change.
    sources.check_public_url(httpx.URL(f"http://{host}/"))


# ---------- 14.8: cross-site (Origin) check ----------

FOREIGN_ORIGINS = [
    "https://evil.example.com",
    "http://localhost:3000",
    "http://testserver:9999",
    "http://testserver.evil.com",
]


def upload_note() -> dict:
    response = client.post(
        "/documents", files={"file": ("a.txt", "Cells divide. Plants grow.", "text/plain")}, auth=AUTH
    )
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_foreign_origin_post_returns_403_and_stores_nothing(origin: str) -> None:
    response = client.post(
        "/documents", files={"file": ("a.txt", "hello world", "text/plain")},
        auth=AUTH, headers={"Origin": origin},
    )

    assert response.status_code == 403
    assert client.get("/documents", auth=AUTH).json() == []


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_foreign_origin_delete_returns_403_and_keeps_the_document(origin: str) -> None:
    document_id = upload_note()["document_id"]

    response = client.delete(f"/documents/{document_id}", auth=AUTH, headers={"Origin": origin})

    assert response.status_code == 403
    assert [d["document_id"] for d in client.get("/documents", auth=AUTH).json()] == [document_id]


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "POST"])
def test_every_changing_method_with_foreign_origin_returns_403(method: str) -> None:
    response = client.request(
        method, "/documents/some-id", auth=AUTH, headers={"Origin": "https://evil.example.com"}
    )

    assert response.status_code == 403


@pytest.mark.parametrize("method", ["PUT", "PATCH"])
def test_put_and_patch_with_matching_origin_are_not_blocked(method: str) -> None:
    response = client.request(
        method, "/documents/some-id", auth=AUTH, headers={"Origin": "http://testserver"}
    )

    assert response.status_code != 403


def test_foreign_origin_url_and_grade_requests_do_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(monkeypatch, lambda url: reply(200, b"<p>hi there</p>"))
    graded: list[str] = []
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda q, s, a, k: graded.append(a) or GradeResult(score=1, feedback="f", missing_points=[]),
    )
    chunk_id = upload_note()["chunks"][0]["chunk_id"]
    headers = {"Origin": "https://evil.example.com"}

    url_response = client.post("/documents/url", json={"url": "http://example.com/"}, auth=AUTH, headers=headers)
    grade_response = client.post(
        "/quiz/grade", json={"question": "q?", "chunk_id": chunk_id, "answer": "a"},
        auth=AUTH, headers=headers,
    )

    assert url_response.status_code == 403
    assert grade_response.status_code == 403
    assert fake.urls == []
    assert graded == []
    assert client.get("/review", auth=AUTH).json() == []
    assert len(client.get("/documents", auth=AUTH).json()) == 1


def test_matching_origin_works_as_before() -> None:
    # Guards behaviour that must not change.
    response = client.post(
        "/documents", files={"file": ("a.txt", "hello world", "text/plain")},
        auth=AUTH, headers={"Origin": "http://testserver"},
    )

    assert response.status_code == 200
    assert len(client.get("/documents", auth=AUTH).json()) == 1


def test_matching_origin_delete_works() -> None:
    # Guards behaviour that must not change.
    document_id = upload_note()["document_id"]

    response = client.delete(
        f"/documents/{document_id}", auth=AUTH, headers={"Origin": "http://testserver"}
    )

    assert response.status_code == 204
    assert client.get("/documents", auth=AUTH).json() == []


def test_origin_port_is_compared_with_the_host_port() -> None:
    same = {"Host": "app.example.test:8000", "Origin": "http://app.example.test:8000"}
    other_port = {"Host": "app.example.test:8000", "Origin": "http://app.example.test:9000"}
    no_port = {"Host": "app.example.test:8000", "Origin": "http://app.example.test"}
    other_host = {"Host": "app.example.test:8000", "Origin": "http://other.example.test:8000"}

    def attempt(headers: dict[str, str]) -> int:
        return client.post(
            "/documents", files={"file": ("a.txt", "hello world", "text/plain")},
            auth=AUTH, headers=headers,
        ).status_code

    assert attempt(same) == 200
    assert attempt(other_port) == 403
    assert attempt(no_port) == 403
    assert attempt(other_host) == 403
    assert len(client.get("/documents", auth=AUTH).json()) == 1


def test_request_without_origin_works_as_before() -> None:
    # Guards behaviour that must not change.
    assert upload_note()["chunk_count"] >= 1


def test_get_is_not_checked_for_origin() -> None:
    # Guards behaviour that must not change.
    upload_note()

    response = client.get("/documents", auth=AUTH, headers={"Origin": "https://evil.example.com"})

    assert response.status_code == 200
    assert len(response.json()) == 1


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_wrong_or_missing_password_returns_401_before_origin_check(origin: str) -> None:
    # Guards behaviour that must not change.
    headers = {"Origin": origin}

    missing = client.post("/documents", files={"file": ("a.txt", "hi", "text/plain")}, headers=headers)
    wrong = client.post(
        "/documents", files={"file": ("a.txt", "hi", "text/plain")},
        auth=("user", "nope"), headers=headers,
    )
    wrong_delete = client.delete("/documents/x", auth=("user", "nope"), headers=headers)

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert wrong_delete.status_code == 401


# ---------- 14.9: blank quiz answers ----------


def attempts_are_empty() -> None:
    assert client.get("/review", auth=AUTH).json() == []
    assert client.get("/progress", auth=AUTH).json() == []


@pytest.mark.parametrize("answer", ["", " ", "     ", "\t", "\n", " \t\n "])
def test_blank_answer_returns_422_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    graded: list[str] = []
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda q, s, a, k: graded.append(a) or GradeResult(score=2, feedback="ok", missing_points=[]),
    )
    chunk_id = upload_note()["chunks"][0]["chunk_id"]

    response = client.post(
        "/quiz/grade", json={"question": "q?", "chunk_id": chunk_id, "answer": answer}, auth=AUTH
    )

    assert response.status_code == 422
    assert graded == []
    attempts_are_empty()


def test_answer_with_text_around_spaces_is_still_graded(monkeypatch: pytest.MonkeyPatch) -> None:
    # Guards behaviour that must not change.
    monkeypatch.setattr(
        "app.main.grade_answer", lambda q, s, a, k: GradeResult(score=1, feedback="ok", missing_points=[])
    )
    chunk_id = upload_note()["chunks"][0]["chunk_id"]

    response = client.post(
        "/quiz/grade", json={"question": "q?", "chunk_id": chunk_id, "answer": "  cells  "}, auth=AUTH
    )

    assert response.status_code == 200
    assert len(client.get("/review", auth=AUTH).json()) == 1


# ---------- 14.10: HTML charset ----------

CHARSET_CASES = [
    ("café au lait", "iso-8859-1", "text/html; charset=iso-8859-1"),
    ("café au lait", "iso-8859-1", "text/html; charset=ISO-8859-1"),
    ("café au lait", "iso-8859-1", 'text/html; charset="iso-8859-1"'),
    ("price 5€ total", "cp1252", "text/html; charset=windows-1252"),
    ("日本語のページ", "shift_jis", "text/html; charset=shift_jis"),
    ("naïve résumé", "utf-8", "text/html; charset=utf-8"),
]


@pytest.mark.parametrize(("text", "encoding", "content_type"), CHARSET_CASES)
def test_html_is_decoded_with_the_declared_charset(
    monkeypatch: pytest.MonkeyPatch, text: str, encoding: str, content_type: str
) -> None:
    page = f"<html><body><p>{text}</p></body></html>".encode(encoding)
    install(monkeypatch, lambda url: reply(200, page, content_type))

    response = add_page()

    assert response.status_code == 200
    assert text in response.json()["text"]
    assert "�" not in response.json()["text"]


@pytest.mark.parametrize(
    "content_type", ["text/html", "text/html; charset=x-no-such-charset", "text/html; charset="]
)
def test_missing_or_unknown_charset_falls_back_to_utf8(
    monkeypatch: pytest.MonkeyPatch, content_type: str
) -> None:
    # Guards behaviour that must not change.
    page = "<p>naïve résumé 日本語</p>".encode()
    install(monkeypatch, lambda url: reply(200, page, content_type))

    response = add_page()

    assert response.status_code == 200
    assert "naïve résumé 日本語" in response.json()["text"]


def test_unknown_charset_with_invalid_utf8_bytes_gives_no_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Guards behaviour that must not change.
    page = b"<p>caf\xe9 is open</p>"
    install(monkeypatch, lambda url: reply(200, page, "text/html; charset=x-no-such-charset"))

    response = add_page()

    assert response.status_code == 200
    assert "is open" in response.json()["text"]
