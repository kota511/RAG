import types
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.vector_store import EMBEDDING_SIZE

client = TestClient(app)
AUTH = ("user", "test-password")
FIXTURES = Path(__file__).parent / "fixtures"
PUBLIC_IP = "93.184.216.34"
SUPADATA_KEY = "sk-test-supadata-key-12345"
UPLOAD_LIMIT = 10 * 1024 * 1024


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def reset_application_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("APP_PASSWORD", "test-password")
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with client:
        yield


class FakeHttp:
    """Records calls to app.sources.http_get and returns queued responses."""

    def __init__(self, responses: dict[str, object] | None = None) -> None:
        self.responses = responses or {}
        self.calls: list[tuple[str, dict[str, str] | None]] = []

    def __call__(self, url: str, headers: dict[str, str] | None = None) -> object:
        self.calls.append((url, headers))
        result = self.responses[url]
        if isinstance(result, Exception):
            raise result
        return result

    @property
    def urls(self) -> list[str]:
        return [url for url, _ in self.calls]


def reply(
    status: int = 200,
    body: bytes = b"",
    content_type: str = "text/html; charset=utf-8",
    location: str | None = None,
) -> types.SimpleNamespace:
    headers = {"content-type": content_type}
    if location is not None:
        headers["location"] = location
    return types.SimpleNamespace(status_code=status, headers=headers, content=body)


def install(
    monkeypatch: pytest.MonkeyPatch,
    responses: dict[str, object] | None = None,
    hosts: dict[str, list[str]] | None = None,
) -> FakeHttp:
    fake = FakeHttp(responses)
    table = hosts or {}
    monkeypatch.setattr("app.sources.http_get", fake)
    monkeypatch.setattr(
        "app.sources.resolve_host", lambda host: table.get(host, [PUBLIC_IP])
    )
    return fake


def post(path: str, json: object) -> object:
    return client.post(path, json=json, auth=AUTH)


def get_document(document_id: str) -> dict:
    response = client.get(f"/documents/{document_id}", auth=AUTH)
    assert response.status_code == 200
    return response.json()


HTML_PAGE = (
    b"<html><head><title>T</title>"
    b"<style>.hidden { color: red; }</style>"
    b"<script>var secretScript = 1;</script></head>"
    b"<body><nav>Menu</nav><p>Octopuses have three hearts.</p>"
    b"<p>Their blood is blue.</p>"
    b"<script>alert('trackerCode')</script></body></html>"
)


# ---------- 2.1, 2.2, 2.4: PDF upload ----------


def upload(name: str, data: bytes, content_type: str) -> object:
    return client.post(
        "/documents", files={"file": (name, data, content_type)}, auth=AUTH
    )


def test_pdf_upload_indexes_text_from_all_pages() -> None:
    data = (FIXTURES / "two_pages.pdf").read_bytes()

    response = upload("notes.pdf", data, "application/pdf")

    assert response.status_code == 200
    body = response.json()
    assert body["filename"] == "notes.pdf"
    assert "Photosynthesis converts sunlight into chemical energy." in body["text"]
    assert "Mitochondria produce most cellular ATP." in body["text"]
    stored = get_document(body["document_id"])
    assert "Mitochondria produce most cellular ATP." in stored["text"]
    assert stored["chunks"]


def test_pdf_upload_keeps_page_order() -> None:
    data = (FIXTURES / "two_pages.pdf").read_bytes()

    text = upload("notes.pdf", data, "application/pdf").json()["text"]

    assert text.index("Photosynthesis") < text.index("Mitochondria")


def test_pdf_without_text_returns_400_with_message() -> None:
    data = (FIXTURES / "blank.pdf").read_bytes()

    response = upload("scan.pdf", data, "application/pdf")

    assert response.status_code == 400
    assert response.json()["detail"]


def test_pdf_that_is_not_a_real_pdf_returns_400() -> None:
    response = upload("fake.pdf", b"this is not a pdf at all", "application/pdf")

    assert response.status_code == 400


@pytest.mark.parametrize("text", ["Plain notes about cells.", "Second text file."])
def test_text_upload_still_works(text: str) -> None:
    response = upload("notes.txt", text.encode(), "text/plain")

    assert response.status_code == 200
    body = response.json()
    assert body["text"] == text
    assert get_document(body["document_id"])["text"] == text


# ---------- 3.1: website text extraction ----------


def test_website_text_is_indexed_without_script_and_style(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, {"https://example.com/page": reply(body=HTML_PAGE)})

    response = post("/documents/url", {"url": "https://example.com/page"})

    assert response.status_code == 200
    body = response.json()
    assert "Octopuses have three hearts." in body["text"]
    assert "Their blood is blue." in body["text"]
    for hidden in ("secretScript", "trackerCode", "color: red", "<p>"):
        assert hidden not in body["text"]
    stored = get_document(body["document_id"])
    assert "Octopuses have three hearts." in stored["text"]
    assert "secretScript" not in stored["text"]
    assert stored["chunks"]
    assert fake.urls == ["https://example.com/page"]


def test_website_follows_public_redirect_including_relative_location(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(
        monkeypatch,
        {
            "https://example.com/old": reply(302, location="/new"),
            "https://example.com/new": reply(body=HTML_PAGE),
        },
    )

    response = post("/documents/url", {"url": "https://example.com/old"})

    assert response.status_code == 200
    assert "Octopuses have three hearts." in response.json()["text"]
    assert fake.urls == ["https://example.com/old", "https://example.com/new"]


# ---------- 3.2: private addresses refused ----------


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/",
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://172.16.0.5/",
        "http://[::1]/",
        "http://localhost:8000/documents",
    ],
)
def test_private_address_is_refused_without_fetching(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    fake = install(monkeypatch, hosts={"localhost": ["127.0.0.1", "::1"]})

    response = post("/documents/url", {"url": url})

    assert response.status_code == 400
    assert fake.calls == []


def test_host_name_resolving_to_loopback_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, hosts={"evil.example.com": ["127.0.0.1"]})

    response = post("/documents/url", {"url": "http://evil.example.com/"})

    assert response.status_code == 400
    assert fake.calls == []


def test_host_name_resolving_to_private_ipv6_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, hosts={"evil.example.com": ["fd00::1"]})

    response = post("/documents/url", {"url": "https://evil.example.com/"})

    assert response.status_code == 400
    assert fake.calls == []


def test_host_name_resolving_to_public_and_private_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, hosts={"mixed.example.com": [PUBLIC_IP, "10.0.0.7"]})

    response = post("/documents/url", {"url": "http://mixed.example.com/"})

    assert response.status_code == 400
    assert fake.calls == []


@pytest.mark.parametrize(
    "target",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8000/",
        "http://internal.example.com/admin",
    ],
)
def test_redirect_to_private_address_is_refused_and_not_fetched(
    monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    fake = install(
        monkeypatch,
        {"https://example.com/start": reply(302, location=target)},
        hosts={"internal.example.com": ["10.1.2.3"]},
    )

    response = post("/documents/url", {"url": "https://example.com/start"})

    assert response.status_code == 400
    assert fake.urls == ["https://example.com/start"]


def test_redirect_to_non_http_scheme_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(
        monkeypatch,
        {"https://example.com/start": reply(302, location="file:///etc/passwd")},
    )

    response = post("/documents/url", {"url": "https://example.com/start"})

    assert response.status_code == 400
    assert fake.urls == ["https://example.com/start"]


# ---------- 3.3: schemes, redirects limit, errors, size ----------


@pytest.mark.parametrize(
    "url", ["ftp://example.com/x", "file:///etc/passwd", "javascript:alert(1)"]
)
def test_non_http_scheme_is_refused(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    fake = install(monkeypatch)

    response = post("/documents/url", {"url": url})

    assert response.status_code == 400
    assert fake.calls == []


def test_redirect_loop_returns_502_and_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Choice: 502, because the remote site misbehaves (not a bad request).
    fake = install(
        monkeypatch,
        {
            "https://example.com/a": reply(302, location="https://example.com/b"),
            "https://example.com/b": reply(302, location="https://example.com/a"),
        },
    )

    response = post("/documents/url", {"url": "https://example.com/a"})

    assert response.status_code == 502
    assert len(fake.calls) <= 20


@pytest.mark.parametrize("status", [404, 500])
def test_upstream_error_status_returns_502(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    install(monkeypatch, {"https://example.com/p": reply(status, b"nope")})

    response = post("/documents/url", {"url": "https://example.com/p"})

    assert response.status_code == 502


def test_network_error_returns_502(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, {"https://example.com/p": TimeoutError("timed out")})

    response = post("/documents/url", {"url": "https://example.com/p"})

    assert response.status_code == 502


def test_page_larger_than_limit_returns_413(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Choice: 413 and a 10 MB limit, the same as the file upload limit (2.3).
    big = b"<html><body><p>" + b"a" * UPLOAD_LIMIT + b"</p></body></html>"
    install(monkeypatch, {"https://example.com/big": reply(body=big)})

    response = post("/documents/url", {"url": "https://example.com/big"})

    assert response.status_code == 413


def test_page_just_under_limit_is_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = b"<html><body><p>" + b"word " * 1000 + b"</p></body></html>"
    install(monkeypatch, {"https://example.com/ok": reply(body=body)})

    response = post("/documents/url", {"url": "https://example.com/ok"})

    assert response.status_code == 200


@pytest.mark.parametrize("payload", [{}, {"url": ""}, {"url": None}, {"link": "x"}])
def test_url_endpoint_rejects_missing_or_empty_url(
    monkeypatch: pytest.MonkeyPatch, payload: dict
) -> None:
    fake = install(monkeypatch)

    response = post("/documents/url", payload)

    assert response.status_code == 422
    assert fake.calls == []


# ---------- 4.1: YouTube transcript ----------

VIDEO = "https://www.youtube.com/watch?v=abc"
SUPADATA = "https://api.supadata.ai/v1/transcript"


def supadata_fake(
    monkeypatch: pytest.MonkeyPatch, result: object
) -> FakeHttp:
    """Fake whose answer is returned for any Supadata request."""
    fake = FakeHttp()

    def handler(url: str, headers: dict[str, str] | None = None) -> object:
        fake.calls.append((url, headers))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr("app.sources.http_get", handler)
    monkeypatch.setattr("app.sources.resolve_host", lambda host: [PUBLIC_IP])
    return fake


def json_reply(status: int, payload: str) -> types.SimpleNamespace:
    return reply(status, payload.encode(), "application/json")


def test_youtube_transcript_is_indexed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    fake = supadata_fake(
        monkeypatch,
        json_reply(200, '{"content": "Welcome to the cell biology lecture.", "lang": "en"}'),
    )

    response = post("/documents/youtube", {"url": VIDEO})

    assert response.status_code == 200
    body = response.json()
    assert "Welcome to the cell biology lecture." in body["text"]
    assert body["filename"] == VIDEO
    stored = get_document(body["document_id"])
    assert "cell biology lecture" in stored["text"]
    assert stored["chunks"]

    assert len(fake.calls) == 1
    url, headers = fake.calls[0]
    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == SUPADATA
    query = parse_qs(parsed.query)
    assert query["url"] == [VIDEO]
    assert query["text"] == ["true"]
    assert query["mode"] == ["native"]
    assert headers is not None
    assert {k.lower(): v for k, v in headers.items()}["x-api-key"] == SUPADATA_KEY


def test_youtube_video_url_is_url_encoded_in_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    fake = supadata_fake(monkeypatch, json_reply(200, '{"content": "Hello.", "lang": "en"}'))
    video = "https://www.youtube.com/watch?v=abc&t=30"

    response = post("/documents/youtube", {"url": video})

    assert response.status_code == 200
    raw_query = urlparse(fake.calls[0][0]).query
    assert "https://www.youtube.com/watch?v=abc&t=30" not in raw_query
    assert parse_qs(raw_query)["url"] == [video]


# ---------- 4.2: only YouTube hosts ----------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://youtube.com/watch?v=abc",
    ],
)
def test_youtube_hosts_are_accepted(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    supadata_fake(monkeypatch, json_reply(200, '{"content": "Some words.", "lang": "en"}'))

    response = post("/documents/youtube", {"url": url})

    assert response.status_code == 200


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/watch?v=abc",
        "https://notyoutube.com/x",
        "https://youtube.com.evil.com/watch?v=abc",
        "https://evil.com/?u=youtube.com",
        "ftp://youtube.com/watch?v=abc",
    ],
)
def test_other_hosts_are_refused_without_calling_supadata(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    fake = supadata_fake(monkeypatch, json_reply(200, '{"content": "x", "lang": "en"}'))

    response = post("/documents/youtube", {"url": url})

    assert response.status_code == 400
    assert fake.calls == []


@pytest.mark.parametrize("payload", [{}, {"url": ""}])
def test_youtube_endpoint_rejects_missing_or_empty_url(
    monkeypatch: pytest.MonkeyPatch, payload: dict
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    fake = supadata_fake(monkeypatch, json_reply(200, '{"content": "x", "lang": "en"}'))

    response = post("/documents/youtube", payload)

    assert response.status_code == 422
    assert fake.calls == []


# ---------- 4.3: every failure is 502 with upload advice ----------


def assert_upload_advice(response: object) -> None:
    assert response.status_code == 502
    detail = str(response.json()["detail"]).lower()
    assert "transcript" in detail
    assert "text file" in detail
    assert SUPADATA_KEY not in response.text


def test_missing_api_key_returns_502_without_calling_supadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SUPADATA_API_KEY", raising=False)
    fake = supadata_fake(monkeypatch, json_reply(200, '{"content": "x", "lang": "en"}'))

    response = post("/documents/youtube", {"url": VIDEO})

    assert_upload_advice(response)
    assert fake.calls == []


def test_empty_api_key_returns_502_without_calling_supadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", "")
    fake = supadata_fake(monkeypatch, json_reply(200, '{"content": "x", "lang": "en"}'))

    response = post("/documents/youtube", {"url": VIDEO})

    assert_upload_advice(response)
    assert fake.calls == []


@pytest.mark.parametrize("status", [202, 206, 401, 404, 429, 500])
def test_non_200_status_returns_502(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    supadata_fake(
        monkeypatch,
        json_reply(status, f'{{"jobId": "j1", "error": "bad {SUPADATA_KEY}"}}'),
    )

    response = post("/documents/youtube", {"url": VIDEO})

    assert_upload_advice(response)


def test_network_exception_returns_502_and_hides_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    supadata_fake(
        monkeypatch, ConnectionError(f"failed with x-api-key {SUPADATA_KEY}")
    )

    response = post("/documents/youtube", {"url": VIDEO})

    assert_upload_advice(response)


@pytest.mark.parametrize(
    "payload",
    [
        '{"content": "", "lang": "en"}',
        '{"content": "   ", "lang": "en"}',
        '{"lang": "en"}',
        "not json at all",
    ],
)
def test_empty_or_unusable_transcript_returns_502(
    monkeypatch: pytest.MonkeyPatch, payload: str
) -> None:
    monkeypatch.setenv("SUPADATA_API_KEY", SUPADATA_KEY)
    supadata_fake(monkeypatch, json_reply(200, payload))

    response = post("/documents/youtube", {"url": VIDEO})

    assert_upload_advice(response)
