"""SPEC 28 (server items): fixes from the full audit (2026-12-12).

Only the outside world is faked: Google's token step, the paid AI calls, the transcript
service, DNS and the network (a local test server stands in for every website). The
vector store is a real in-memory Qdrant and the database a real SQLite file.
"""
import datetime as dt
import hashlib
import inspect
import io
import ipaddress
import json
import re
import socket
import sqlite3
import ssl
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pypdf
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from qdrant_client import QdrantClient, models

from app import auth, documents, learning, main, preview_cleanup, sources
from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
from app.vector_store import COLLECTION_NAME, EMBEDDING_SIZE, KEYWORD_COLLECTION
from mcp_helpers import add_users, call_tool, connect, ok, register, tool_error

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)
TWO_PAGES = (Path(__file__).parent / "fixtures" / "two_pages.pdf").read_bytes()
GOOGLE_USER = {
    "sub": "google-deleted-1", "email": "student@example.com", "email_verified": True,
    "name": "Sam Example", "picture": "https://lh3.googleusercontent.com/a/sam-photo",
}
NOTES = "Photosynthesis turns light into sugar in the leaves of green plants."


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


class Spy:
    """A fake outside call that records its calls."""

    def __init__(self, reply=None) -> None:
        self.reply = reply
        self.calls: list[tuple] = []

    def __call__(self, *args, **kwargs):
        self.calls.append(args)
        return self.reply(*args, **kwargs) if callable(self.reply) else self.reply


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "study.db"


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    store = QdrantClient(":memory:")
    monkeypatch.setattr("app.main.qdrant_client", store)
    return store


@pytest.fixture
def client(qdrant: QdrantClient) -> Iterator[TestClient]:
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client


@pytest.fixture
def real_sign_in(monkeypatch: pytest.MonkeyPatch) -> dict:
    """The real session check, with Google's token step faked (as in test_accounts.py)."""
    monkeypatch.setattr("app.main.session_user_id", auth.session_user_id)
    info = dict(GOOGLE_USER)

    async def fake_token(request):
        return {"userinfo": dict(info)}

    monkeypatch.setattr(auth.oauth.google, "authorize_access_token", fake_token)
    return info


def sign_in(client: TestClient):
    return client.get("/auth/callback", follow_redirects=False)


def upload_text(client: TestClient, who, text: str = NOTES, filename: str = "notes.txt"):
    return client.post("/documents", files={"file": (filename, text, "text/plain")}, auth=who)


def upload_pdf(client: TestClient, who, contents: bytes = TWO_PAGES, filename: str = "book.pdf"):
    return client.post("/documents", files={"file": (filename, contents, "application/pdf")}, auth=who)


def rows(db_path: Path, sql: str, args: tuple = ()) -> list[tuple]:
    with sqlite3.connect(db_path) as db:
        result = db.execute(sql, args).fetchall()
    db.close()
    return result


def user_points(qdrant: QdrantClient, collection: str, user_id: str) -> int:
    only = models.Filter(must=[models.FieldCondition(key="user_id", match=models.MatchValue(value=user_id))])
    return qdrant.count(collection, count_filter=only, exact=True).count


def text_pdf(page_texts: list[str]) -> bytes:
    """A PDF with one text line per page. Pages with the same text share one content stream."""
    unique = list(dict.fromkeys(page_texts))
    objects: list[bytes] = [b"", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    stream_numbers = {}
    for text in unique:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 10 Tf 20 700 Td ({escaped}) Tj ET".encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        stream_numbers[text] = len(objects)
    first_page = len(objects) + 1
    for text in page_texts:
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % stream_numbers[text]
        )
    kids = b" ".join(b"%d 0 R" % n for n in range(first_page, first_page + len(page_texts)))
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % len(page_texts)
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


def with_outline(pdf: bytes, entries: list[tuple[str, int]]) -> bytes:
    writer = PdfWriter(clone_from=io.BytesIO(pdf))
    for title, page_index in entries:
        writer.add_outline_item(title=title, page_number=page_index)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.fixture
def pdf_reads(monkeypatch: pytest.MonkeyPatch) -> Spy:
    """Counts every PDF the app opens (pypdf is the outside library that reads it)."""
    spy = Spy()
    original = PdfReader.__init__

    def counting_init(self, *args, **kwargs):
        spy.calls.append(args)
        original(self, *args, **kwargs)

    monkeypatch.setattr(PdfReader, "__init__", counting_init)
    return spy


@pytest.fixture
def page_extractions(monkeypatch: pytest.MonkeyPatch) -> Spy:
    """Counts the PDF pages whose text is extracted."""
    spy = Spy()
    original = pypdf.PageObject.extract_text

    def counting_extract(self, *args, **kwargs):
        spy.calls.append(args)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(pypdf.PageObject, "extract_text", counting_extract)
    return spy


# ------------------------------------------------------------ 28.2 deleted Google account waits 30 days


class Clock:
    """Moves the app's clock forward: time.time() and datetime.now() in the app's modules."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.offset = dt.timedelta(0)
        real_time = time.time
        clock = self

        class ShiftedDatetime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return dt.datetime.now(tz) + clock.offset

            @classmethod
            def utcnow(cls):
                return dt.datetime.utcnow() + clock.offset

        monkeypatch.setattr(time, "time", lambda: real_time() + self.offset.total_seconds())
        for module in (learning, auth, main):
            monkeypatch.setattr(module, "datetime", ShiftedDatetime, raising=False)

    def forward(self, **amount) -> None:
        self.offset += dt.timedelta(**amount)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


def user_count(db_path: Path) -> int:
    return rows(db_path, "SELECT COUNT(*) FROM users")[0][0]


def db_inserts(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as db:
        lines = {line for line in db.iterdump() if line.startswith("INSERT")}
    db.close()
    return lines


def delete_and_get_record(client: TestClient, db_path: Path) -> set[str]:
    """Deletes the signed-in account; returns the database rows the deletion added (the record)."""
    before = db_inserts(db_path)
    assert client.delete("/account").status_code == 204
    record = db_inserts(db_path) - before
    assert record, "deleting the account kept no record"
    return record


@pytest.mark.parametrize("wait", [dt.timedelta(0), dt.timedelta(days=1), dt.timedelta(days=29, hours=23)])
def test_deleted_google_account_cannot_make_a_new_account_for_30_days(
    client: TestClient, real_sign_in: dict, clock: Clock, db_path: Path, wait: dt.timedelta
) -> None:
    assert sign_in(client).headers["location"] == "/"
    assert client.delete("/account").status_code == 204
    clock.forward(seconds=wait.total_seconds())

    response = sign_in(client)

    assert response.status_code == 303
    assert response.headers["location"] == "/?signin=wait"
    assert client.get("/documents").status_code == 401
    assert user_count(db_path) == 0


@pytest.mark.parametrize("wait", [dt.timedelta(days=30, minutes=1), dt.timedelta(days=90)])
def test_deleted_google_account_can_make_a_new_account_after_30_days(
    client: TestClient, real_sign_in: dict, clock: Clock, wait: dt.timedelta
) -> None:
    sign_in(client)
    assert client.delete("/account").status_code == 204
    clock.forward(seconds=wait.total_seconds())

    response = sign_in(client)

    assert response.headers["location"] == "/"
    account = client.get("/account")
    assert account.status_code == 200
    assert account.json()["email"] == GOOGLE_USER["email"]


def test_another_google_account_is_not_blocked_by_a_deletion(client: TestClient, real_sign_in: dict) -> None:
    sign_in(client)
    assert client.delete("/account").status_code == 204
    real_sign_in.update(sub="google-other-2", email="other@example.com")

    assert sign_in(client).headers["location"] == "/"
    assert client.get("/account").status_code == 200


def test_deletion_record_keeps_no_personal_data(client: TestClient, real_sign_in: dict, db_path: Path) -> None:
    sign_in(client)
    user_id = rows(db_path, "SELECT id FROM users")[0][0]
    record = delete_and_get_record(client, db_path)

    with sqlite3.connect(db_path) as db:
        everything = "\n".join(db.iterdump())
    db.close()
    sub = GOOGLE_USER["sub"].encode()
    unkeyed = [hashlib.new(name, sub).hexdigest() for name in ("md5", "sha1", "sha256", "sha512")]
    for secret in [GOOGLE_USER["sub"], GOOGLE_USER["email"], GOOGLE_USER["name"], GOOGLE_USER["picture"],
                   user_id, *unkeyed]:
        assert secret not in everything, secret
    assert len(record) == 1, record  # one record: the keyed hash and the deletion time


def test_old_deletion_records_are_removed_at_sign_in(
    client: TestClient, real_sign_in: dict, clock: Clock, db_path: Path
) -> None:
    sign_in(client)
    record = delete_and_get_record(client, db_path)
    clock.forward(days=31)

    real_sign_in.update(sub="google-other-2", email="other@example.com")
    assert sign_in(client).headers["location"] == "/"

    assert not record & db_inserts(db_path)


def test_old_deletion_records_are_removed_at_account_deletion(
    client: TestClient, real_sign_in: dict, clock: Clock, db_path: Path
) -> None:
    sign_in(client)
    record = delete_and_get_record(client, db_path)
    # A second user signs in while the first record is still fresh (nothing to clean yet) ...
    clock.forward(days=29)
    real_sign_in.update(sub="google-other-2", email="other@example.com")
    assert sign_in(client).headers["location"] == "/"
    assert record <= db_inserts(db_path)
    # ... and deletes their account after the first record is 31 days old.
    clock.forward(days=2)
    assert client.delete("/account").status_code == 204

    assert not record & db_inserts(db_path)


def test_privacy_page_names_the_deletion_record(client: TestClient) -> None:
    page = client.get("/privacy").text
    blocks = re.split(r"<(?:p|li|tr|h\d)\b", page)
    assert any("30 days" in block and re.search(r"Google account", block, re.I) for block in blocks)


# ------------------------------------------------------------ 28.3 refused AI requests do not count


@pytest.mark.parametrize("limit", [0, 1, 3])
def test_refused_ai_requests_do_not_add_to_the_daily_count(db_path: Path, limit: int) -> None:
    learning.init_db(str(db_path))

    results = [learning.use_ai_request(str(db_path), "alice", limit) for _ in range(limit + 4)]

    assert results == [True] * limit + [False] * 4
    assert learning.ai_requests_today(str(db_path), "alice") == limit


def test_count_shown_in_the_profile_never_goes_above_the_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, db_path: Path
) -> None:
    add_users(db_path, "alice")
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 1)
    statuses = [client.get("/semantic-search", params={"query": "x"}, auth=ALICE).status_code for _ in range(3)]

    assert statuses == [200, 429, 429]
    assert client.get("/account", auth=ALICE).json()["ai_requests_today"] == 1


# ------------------------------------------------------------ 28.4 YouTube counts once; refusals fetch nothing


def ai_count(db_path: Path, user_id: str = "alice") -> int:
    return learning.ai_requests_today(str(db_path), user_id)


def test_adding_a_youtube_video_counts_one_ai_request(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, db_path: Path
) -> None:
    monkeypatch.setattr("app.main.fetch_youtube_transcript", lambda url: NOTES)
    before = ai_count(db_path)

    response = client.post("/documents/youtube", json={"url": "https://youtu.be/abc123"}, auth=ALICE)

    assert response.status_code == 200, response.text
    assert ai_count(db_path) == before + 1


LINK_ROUTES = [
    ("/documents/youtube", "app.main.fetch_youtube_transcript", NOTES, "https://youtu.be/abc123"),
    ("/documents/url", "app.main.fetch_page", (NOTES.encode(), "text/plain"), "https://example.test/notes"),
]


@pytest.mark.parametrize(("path", "fetcher", "reply", "url"), LINK_ROUTES, ids=["youtube", "web link"])
def test_full_source_list_refuses_a_link_before_any_fetch(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, db_path: Path, path, fetcher, reply, url
) -> None:
    monkeypatch.setattr("app.main.MAX_SOURCES_PER_USER", 1)
    assert upload_text(client, ALICE).status_code == 200
    fetch = Spy(lambda *args: reply)
    monkeypatch.setattr(fetcher, fetch)
    before = ai_count(db_path)

    response = client.post(path, json={"url": url}, auth=ALICE)

    assert response.status_code == 400
    assert "Delete one" in response.json()["detail"]
    assert fetch.calls == []
    assert ai_count(db_path) == before


@pytest.mark.parametrize(("path", "fetcher", "reply", "url"), LINK_ROUTES, ids=["youtube", "web link"])
def test_daily_limit_refuses_a_link_before_any_fetch(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path, fetcher, reply, url
) -> None:
    # Guard for YouTube (already checked before the transcript); new for web links.
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 0)
    fetch = Spy(lambda *args: reply)
    monkeypatch.setattr(fetcher, fetch)

    response = client.post(path, json={"url": url}, auth=ALICE)

    assert response.status_code == 429
    assert fetch.calls == []


# ------------------------------------------------------------ 28.5 two uploads at once stay under the cap


def test_two_uploads_at_the_same_time_cannot_pass_the_source_cap(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.main.MAX_SOURCES_PER_USER", 1)
    inside = threading.Barrier(2)

    def slow_embeddings(texts):
        # Waits (at most 2 s) for the other upload to reach the same step, as two slow uploads would.
        try:
            inside.wait(timeout=2)
        except threading.BrokenBarrierError:
            pass
        return same_vector(texts)

    monkeypatch.setattr("app.main.create_embeddings", slow_embeddings)
    statuses: list[int] = []

    def add(name: str) -> None:
        statuses.append(upload_text(client, ALICE, NOTES, name).status_code)

    threads = [threading.Thread(target=add, args=(f"notes{n}.txt",)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert sorted(statuses) == [200, 400]
    assert len(client.get("/documents", auth=ALICE).json()) == 1


# ------------------------------------------------------------ 28.6 a link fetch connects only to the checked address

PUBLIC_A = "93.184.216.34"
PUBLIC_B = "93.184.216.35"
PRIVATE = "10.1.2.3"


class Site:
    """A local web server that stands in for one website. Records each request it gets."""

    def __init__(self, routes: dict[str, tuple[int, dict, bytes]], tls: ssl.SSLContext | None = None) -> None:
        self.requests: list[tuple[str, str]] = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                site.requests.append((self.path, self.headers.get("Host", "")))
                status, headers, body = routes.get(self.path, (404, {}, b"not found"))
                self.send_response(status)
                for name, value in {"Content-Type": "text/plain", **headers}.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if tls is not None:
            self.server.socket = tls.wrap_socket(self.server.socket, server_side=True)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class FakeNetwork:
    """Fake DNS and routing: no real host is ever looked up or contacted.

    `dns[host]` lists the answers to successive lookups (the last one repeats).
    `routes[address]` is the local Site that answers a connection to that address.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dns: dict[str, list[str]] = {}
        self.routes: dict[str, Site] = {}
        self.lookups: list[tuple[str, str]] = []
        self.connections: list[str] = []
        self.sites: list[Site] = []
        real_connect = socket.socket.connect

        def getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
            host = host.decode() if isinstance(host, bytes) else host
            try:
                address = str(ipaddress.ip_address(host))
            except ValueError:
                if host not in self.dns:
                    raise socket.gaierror(socket.EAI_NONAME, f"test network: unknown host {host}")
                answers = self.dns[host]
                address = answers.pop(0) if len(answers) > 1 else answers[0]
                self.lookups.append((host, address))
            return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, port or 0))]

        def connect(sock, address):
            self.connections.append(address[0])
            if address[0] not in self.routes:
                raise ConnectionRefusedError(f"test network: no route to {address[0]}")
            return real_connect(sock, ("127.0.0.1", self.routes[address[0]].port))

        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr(socket.socket, "connect", connect)

    def site(self, address: str, routes: dict, tls: ssl.SSLContext | None = None) -> Site:
        site = Site(routes, tls)
        self.sites.append(site)
        self.routes[address] = site
        return site


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeNetwork]:
    fake = FakeNetwork(monkeypatch)
    yield fake
    for site in fake.sites:
        site.close()


def page(body: bytes) -> dict:
    return {"/notes": (200, {}, body)}


def test_link_fetch_never_connects_to_a_second_dns_answer(network: FakeNetwork) -> None:
    network.dns["rebind.test"] = [PUBLIC_A, PRIVATE]
    public = network.site(PUBLIC_A, page(b"public page"))
    private = network.site(PRIVATE, page(b"private page"))

    body, _ = sources.fetch_page("http://rebind.test:8080/notes")

    assert body == b"public page"
    assert private.requests == []
    assert PRIVATE not in network.connections
    assert public.requests == [("/notes", "rebind.test:8080")]  # the link's host name is still sent


def test_link_fetch_refuses_when_no_answer_was_public(network: FakeNetwork) -> None:
    # Guard (passes today): the check itself still refuses a private answer.
    network.dns["inside.test"] = [PRIVATE]
    private = network.site(PRIVATE, page(b"private page"))

    with pytest.raises(HTTPException) as refused:
        sources.fetch_page("http://inside.test:8080/notes")

    assert refused.value.status_code == 400
    assert private.requests == []


def test_redirect_target_connects_only_to_its_checked_address(network: FakeNetwork) -> None:
    network.dns["start.test"] = [PUBLIC_A]
    network.dns["hop.test"] = [PUBLIC_B, PRIVATE]
    network.site(PUBLIC_A, {"/notes": (302, {"Location": "http://hop.test:8080/notes"}, b"")})
    hop = network.site(PUBLIC_B, page(b"hop page"))
    private = network.site(PRIVATE, page(b"private page"))

    body, _ = sources.fetch_page("http://start.test:8080/notes")

    assert body == b"hop page"
    assert private.requests == []
    assert PRIVATE not in network.connections
    assert hop.requests == [("/notes", "hop.test:8080")]


def make_certificates(tmp_path: Path, server_name: str) -> tuple[Path, ssl.SSLContext, list[str]]:
    """A test certificate authority and a server certificate for `server_name`.

    Returns the authority's file, the server's TLS settings, and the names clients ask for (SNI).
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    now = dt.datetime.now(dt.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Shu test authority")])
    ca_cert = (
        x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                     content_commitment=False, key_encipherment=False, data_encipherment=False,
                                     key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, server_name)]))
        .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(server_name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    ca_file = tmp_path / "test-ca.pem"
    ca_file.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    cert_file, key_file = tmp_path / "server.pem", tmp_path / "server.key"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_tls.load_cert_chain(cert_file, key_file)
    asked_names: list[str] = []
    server_tls.sni_callback = lambda sock, name, context: asked_names.append(name)
    return ca_file, server_tls, asked_names


@pytest.fixture
def trust_test_authority(monkeypatch: pytest.MonkeyPatch):
    """Clients made with ssl.create_default_context() also trust the test authority (and still check names)."""
    real = ssl.create_default_context

    def trust(ca_file: Path) -> None:
        def create_default_context(*args, **kwargs):
            context = real(*args, **kwargs)
            context.load_verify_locations(cafile=str(ca_file))
            return context

        monkeypatch.setattr(ssl, "create_default_context", create_default_context)

    return trust


def test_https_link_with_checked_address_still_verifies_the_host_name(
    network: FakeNetwork, tmp_path: Path, trust_test_authority
) -> None:
    # Guard (passes today): pinning the address must keep TLS checking the link's host name.
    ca_file, server_tls, asked_names = make_certificates(tmp_path, "secure.test")
    trust_test_authority(ca_file)
    network.dns["secure.test"] = [PUBLIC_A]
    network.site(PUBLIC_A, page(b"secure page"), tls=server_tls)

    body, _ = sources.fetch_page("https://secure.test:8443/notes")

    assert body == b"secure page"
    assert asked_names == ["secure.test"]


def test_https_link_with_a_certificate_for_another_name_is_refused(
    network: FakeNetwork, tmp_path: Path, trust_test_authority
) -> None:
    # Guard (passes today).
    ca_file, server_tls, _ = make_certificates(tmp_path, "other.test")
    trust_test_authority(ca_file)
    network.dns["secure.test"] = [PUBLIC_A]
    site = network.site(PUBLIC_A, page(b"secure page"), tls=server_tls)

    with pytest.raises(HTTPException) as refused:
        sources.fetch_page("https://secure.test:8443/notes")

    assert refused.value.status_code == 502
    assert site.requests == []


# ------------------------------------------------------------ 28.7 sign out ends every session


def test_sign_out_ends_every_session_of_that_user(client: TestClient, real_sign_in: dict) -> None:
    sign_in(client)
    laptop = client.cookies.get("session")
    client.cookies.clear()
    sign_in(client)
    phone = client.cookies.get("session")
    assert client.get("/documents").status_code == 200

    assert client.post("/auth/logout").status_code == 204

    for cookie in (laptop, phone):
        client.cookies.clear()
        client.cookies.set("session", cookie)
        assert client.get("/documents").status_code == 401


def test_signing_in_after_sign_out_starts_a_new_session(client: TestClient, real_sign_in: dict) -> None:
    sign_in(client)
    old = client.cookies.get("session")
    assert client.post("/auth/logout").status_code == 204

    client.cookies.clear()
    sign_in(client)
    assert client.get("/documents").status_code == 200

    client.cookies.clear()
    client.cookies.set("session", old)
    assert client.get("/documents").status_code == 401


def test_sign_out_does_not_end_another_users_session(client: TestClient, real_sign_in: dict) -> None:
    # Guard (passes today).
    sign_in(client)
    first = client.cookies.get("session")
    client.cookies.clear()
    real_sign_in.update(sub="google-other-2", email="other@example.com")
    sign_in(client)
    other = client.cookies.get("session")

    client.cookies.clear()
    client.cookies.set("session", first)
    assert client.post("/auth/logout").status_code == 204

    client.cookies.clear()
    client.cookies.set("session", other)
    assert client.get("/documents").status_code == 200


# ------------------------------------------------------------ 28.8 text and page limits

MAX_CHARS = 3_000_000
MAX_PAGES = 2_000


def long_text(characters: int) -> str:
    return ("Plants make sugar from light in their leaves. " * (characters // 46 + 1))[:characters]


def test_text_of_one_character_over_the_limit_is_refused(client: TestClient, db_path: Path) -> None:
    before = ai_count(db_path)

    response = upload_text(client, ALICE, long_text(MAX_CHARS + 1))

    assert response.status_code == 400
    assert isinstance(response.json()["detail"], str) and response.json()["detail"]
    assert client.get("/documents", auth=ALICE).json() == []
    assert ai_count(db_path) == before


def test_text_of_exactly_the_limit_is_accepted(client: TestClient) -> None:
    response = upload_text(client, ALICE, long_text(MAX_CHARS))

    assert response.status_code == 200, response.text[:300]
    assert response.json()["character_count"] == MAX_CHARS


@pytest.mark.parametrize(("path", "fetcher", "url", "reply"), [
    ("/documents/url", "app.main.fetch_page", "https://example.test/big",
     (long_text(MAX_CHARS + 1).encode(), "text/plain")),
    ("/documents/url", "app.main.fetch_page", "https://example.test/big.html",
     (f"<html><body><p>{long_text(MAX_CHARS + 1)}</p></body></html>".encode(), "text/html")),
    ("/documents/youtube", "app.main.fetch_youtube_transcript", "https://youtu.be/abc123",
     long_text(MAX_CHARS + 1)),
], ids=["web text", "web html", "youtube"])
def test_link_text_over_the_limit_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, path, fetcher, url, reply
) -> None:
    monkeypatch.setattr(fetcher, lambda link: reply)

    response = client.post(path, json={"url": url}, auth=ALICE)

    assert response.status_code == 400
    assert client.get("/documents", auth=ALICE).json() == []


def test_pdf_of_one_page_over_the_limit_is_refused_without_reading_every_page(
    client: TestClient, page_extractions: Spy
) -> None:
    response = upload_pdf(client, ALICE, text_pdf(["Plants make sugar from light."] * (MAX_PAGES + 1)))

    assert response.status_code == 400
    assert isinstance(response.json()["detail"], str) and response.json()["detail"]
    assert len(page_extractions.calls) <= MAX_PAGES
    assert client.get("/documents", auth=ALICE).json() == []


def test_pdf_of_exactly_the_page_limit_is_accepted(client: TestClient) -> None:
    response = upload_pdf(client, ALICE, text_pdf(["Plants make sugar from light."] * MAX_PAGES))

    assert response.status_code == 200, response.text[:300]


def test_pdf_reading_stops_once_the_text_limit_is_passed(client: TestClient, page_extractions: Spy) -> None:
    # 400 pages of 10,000 characters: the limit is passed on page 301.
    page_text = long_text(10_000)

    response = upload_pdf(client, ALICE, text_pdf([page_text] * 400))

    assert response.status_code == 400
    assert len(page_extractions.calls) <= 301


def test_full_source_list_refuses_a_pdf_before_reading_it(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, pdf_reads: Spy
) -> None:
    monkeypatch.setattr("app.main.MAX_SOURCES_PER_USER", 1)
    assert upload_text(client, ALICE).status_code == 200
    pdf_reads.calls.clear()

    response = upload_pdf(client, ALICE)

    assert response.status_code == 400
    assert "Delete one" in response.json()["detail"]
    assert pdf_reads.calls == []


@pytest.mark.parametrize("route", ["upload", "link"])
def test_daily_limit_refuses_a_pdf_before_reading_it(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, pdf_reads: Spy, route: str
) -> None:
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 0)
    monkeypatch.setattr("app.main.fetch_page", lambda link: (TWO_PAGES, "application/pdf"))

    if route == "upload":
        response = upload_pdf(client, ALICE)
    else:
        response = client.post("/documents/url", json={"url": "https://example.test/book.pdf"}, auth=ALICE)

    assert response.status_code == 429
    assert pdf_reads.calls == []


# ------------------------------------------------------------ upload size limit (added on request)


def test_file_of_exactly_the_size_limit_is_not_refused_for_size(client: TestClient) -> None:
    # Not a readable PDF, so it is refused later for that; the size is not the reason.
    contents = b"%PDF-1.4\n" + b"0" * (main.MAX_UPLOAD_BYTES - 9)
    assert len(contents) == main.MAX_UPLOAD_BYTES

    response = upload_pdf(client, ALICE, contents)

    assert response.status_code != 413
    assert "too large" not in response.text.lower()


def test_file_one_byte_over_the_size_limit_is_refused(client: TestClient) -> None:
    contents = b"%PDF-1.4\n" + b"0" * (main.MAX_UPLOAD_BYTES - 8)

    response = upload_pdf(client, ALICE, contents)

    assert response.status_code == 413
    assert response.json()["detail"] == "File is too large"


# ------------------------------------------------------------ 28.9 lists and checks never load the full text


def loads_document_text(selector) -> bool:
    if selector is True:
        return True
    if selector in (False, None):
        return False
    if isinstance(selector, models.PayloadSelectorExclude):
        return "document_text" not in selector.exclude
    if isinstance(selector, models.PayloadSelectorInclude):
        return "document_text" in selector.include
    return "document_text" in list(selector)


@pytest.fixture
def payload_reads(qdrant: QdrantClient, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, object]]:
    """Every read of the vector store: (method, collection, payload asked for)."""
    reads: list[tuple[str, str, object]] = []
    for method in ("scroll", "retrieve", "query_points"):
        original = getattr(qdrant, method)
        signature = inspect.signature(original)

        def recording(*args, _original=original, _signature=signature, _method=method, **kwargs):
            bound = _signature.bind(*args, **kwargs)
            bound.apply_defaults()
            reads.append((_method, bound.arguments.get("collection_name"), bound.arguments.get("with_payload")))
            return _original(*args, **kwargs)

        monkeypatch.setattr(qdrant, method, recording)
    return reads


@pytest.fixture
def studied_source(client: TestClient, monkeypatch: pytest.MonkeyPatch, db_path: Path) -> dict:
    add_users(db_path, "alice")
    monkeypatch.setattr("app.main.grade_answer", lambda *args: GradeResult(score=1, feedback="fb", missing_points=[]))
    document = upload_pdf(client, ALICE).json()
    grade = {"question": "Q?", "chunk_id": document["chunks"][0]["chunk_id"], "answer": "a"}
    assert client.post("/quiz/grade", json=grade, auth=ALICE).status_code == 200
    return document


def module_id(client: TestClient) -> str:
    return client.post("/modules", json={"name": "Biology"}, auth=ALICE).json()["module_id"]


ACTIONS = {
    "list sources": lambda client, doc: client.get("/documents", auth=ALICE),
    "count sources (profile)": lambda client, doc: client.get("/account", auth=ALICE),
    "count sources (upload)": lambda client, doc: upload_text(client, ALICE),
    "check exists (delete)": lambda client, doc: client.delete(f"/documents/{doc['document_id']}", auth=ALICE),
    "check exists (module)": lambda client, doc: client.put(
        f"/documents/{doc['document_id']}/module", json={"module_id": None}, auth=ALICE),
    "check exists (file)": lambda client, doc: client.get(f"/documents/{doc['document_id']}/file", auth=ALICE),
    "progress": lambda client, doc: client.get("/progress", auth=ALICE),
    "keyword search": lambda client, doc: client.get("/search", params={"query": "photosynthesis"}, auth=ALICE),
}


@pytest.mark.parametrize("action", list(ACTIONS))
def test_lists_counts_checks_and_progress_never_load_the_full_text(
    client: TestClient, studied_source: dict, payload_reads: list, action: str
) -> None:
    payload_reads.clear()

    response = ACTIONS[action](client, studied_source)

    assert response.status_code in (200, 204), response.text
    assert payload_reads, "the action read nothing from the vector store"
    assert not [read for read in payload_reads if loads_document_text(read[2])], payload_reads


def test_progress_and_lists_still_show_the_same_details(client: TestClient, studied_source: dict) -> None:
    # Guard (passes today): asking for less must not change what the page gets.
    listed = client.get("/documents", auth=ALICE).json()
    assert [(d["filename"], d["chunk_count"], d["has_file"]) for d in listed] == [
        ("book.pdf", studied_source["chunk_count"], True)]
    progress = client.get("/progress", auth=ALICE).json()
    assert [(p["filename"], p["chunk_count"], p["covered_chunks"]) for p in progress] == [
        ("book.pdf", studied_source["chunk_count"], 1)]
    assert client.get("/account", auth=ALICE).json()["sources"] == 1


# ------------------------------------------------------------ 28.10 search query at most 4,000 characters


def test_semantic_search_query_of_4001_characters_is_refused(client: TestClient, monkeypatch, db_path: Path) -> None:
    embeddings = Spy(same_vector)
    monkeypatch.setattr("app.main.create_embeddings", embeddings)
    before = ai_count(db_path)

    response = client.get("/semantic-search", params={"query": "a" * 4001}, auth=ALICE)

    assert response.status_code == 422
    assert embeddings.calls == []
    assert ai_count(db_path) == before


def test_semantic_search_query_of_4000_characters_is_accepted(client: TestClient) -> None:
    response = client.get("/semantic-search", params={"query": "a" * 4000}, auth=ALICE)
    assert response.status_code == 200


@pytest.fixture
def token(client: TestClient, db_path: Path) -> str:
    add_users(db_path, "alice")
    assert upload_text(client, ALICE).status_code == 200
    return connect(client, ALICE, register(client, "Study helper"))["access_token"]


def test_mcp_search_query_of_4001_characters_is_a_tool_error(
    client: TestClient, token: str, monkeypatch, db_path: Path
) -> None:
    embeddings = Spy(same_vector)
    monkeypatch.setattr("app.main.create_embeddings", embeddings)
    before = ai_count(db_path)

    tool_error(call_tool(client, token, "search_sources", {"query": "a" * 4001}))

    assert embeddings.calls == []
    assert ai_count(db_path) == before


def test_mcp_search_query_of_4000_characters_works(client: TestClient, token: str) -> None:
    ok(call_tool(client, token, "search_sources", {"query": "sugar " + "a" * 3994}))


# ------------------------------------------------------------ 28.11 saved key points can always be graded


def words(count: int) -> str:
    return " ".join(f"point{n % 10}x" for n in range(count))  # 7-character words


LONG_POINT = words(60)  # 479 characters
EXACT_POINT = (words(37) + " abcdefghijklmnopq")[:300]
NO_SPACES = "x" * 400


@pytest.fixture
def quiz_with_long_points(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> dict:
    document = upload_text(client, ALICE).json()
    monkeypatch.setattr("app.main.generate_quiz", lambda sources_, count, depth: GeneratedQuiz(questions=[
        QuizQuestion(question="What do plants make from light?", chunk_id=sources_[0].chunk_id,
                     quote="light into sugar", key_points=[LONG_POINT, EXACT_POINT, NO_SPACES, "sugar"])
    ]))
    monkeypatch.setattr("app.main.grade_answer", lambda *args: GradeResult(score=2, feedback="Good.", missing_points=[]))
    response = client.post("/quiz", json={"document_ids": [document["document_id"]], "count": 1}, auth=ALICE)
    assert response.status_code == 200, response.text
    return response.json()


def test_quiz_key_points_are_cut_to_300_characters_at_a_word_boundary(quiz_with_long_points: dict) -> None:
    assert len(EXACT_POINT) == 300 and len(LONG_POINT) > 300
    cut, exact, no_spaces, short = quiz_with_long_points["questions"][0]["key_points"]

    assert len(cut) <= 300 and len(cut) >= 290
    assert LONG_POINT.startswith(cut) and LONG_POINT[len(cut)] == " "
    assert exact == EXACT_POINT
    assert len(no_spaces) <= 300
    assert short == "sugar"


def test_saved_quiz_has_the_cut_key_points_and_every_question_can_be_graded(
    client: TestClient, quiz_with_long_points: dict
) -> None:
    saved = client.get(f"/quiz/{quiz_with_long_points['quiz_id']}", auth=ALICE).json()
    question = saved["questions"][0]
    assert question["key_points"] == quiz_with_long_points["questions"][0]["key_points"]

    response = client.post("/quiz/grade", auth=ALICE, json={
        "question": question["question"], "chunk_id": question["chunk_id"], "answer": "Sugar.",
        "key_points": question["key_points"], "quiz_id": quiz_with_long_points["quiz_id"],
    })

    assert response.status_code == 200, response.text


# ------------------------------------------------------------ 28.12 no quiz from a source deleted meanwhile


def quiz_count(db_path: Path) -> int:
    return rows(db_path, "SELECT COUNT(*) FROM quizzes")[0][0]


@pytest.mark.parametrize("route", ["one source", "several sources"])
def test_quiz_is_not_saved_when_its_source_was_deleted_while_it_was_made(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, db_path: Path, route: str
) -> None:
    first = upload_text(client, ALICE).json()
    second = upload_text(client, ALICE, "Mitochondria release energy for the cell.", "cells.txt").json()

    def quiz_while_source_is_deleted(sources_, count, depth):
        assert client.delete(f"/documents/{first['document_id']}", auth=ALICE).status_code == 204
        return GeneratedQuiz(questions=[
            QuizQuestion(question=f"Question {n}?", chunk_id=sources_[n % len(sources_)].chunk_id, key_points=["a"])
            for n in range(count)
        ])

    monkeypatch.setattr("app.main.generate_quiz", quiz_while_source_is_deleted)
    if route == "one source":
        response = client.post(f"/documents/{first['document_id']}/quiz", json={"count": 1}, auth=ALICE)
    else:
        response = client.post("/quiz", json={"document_ids": [first["document_id"], second["document_id"]],
                                              "count": 2}, auth=ALICE)

    assert response.status_code == 404
    assert response.json()["detail"] == "Source not found"
    assert quiz_count(db_path) == 0


# ------------------------------------------------------------ 28.13 an upload after the account is gone keeps nothing


@pytest.mark.parametrize("kind", ["pdf", "text"])
def test_upload_that_finishes_after_account_deletion_leaves_nothing(
    client: TestClient, qdrant: QdrantClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str
) -> None:
    deleted = []

    def embeddings_while_account_is_deleted(texts):
        if not deleted:
            deleted.append(client.delete("/account", auth=ALICE).status_code)
        return same_vector(texts)

    monkeypatch.setattr("app.main.create_embeddings", embeddings_while_account_is_deleted)

    if kind == "pdf":
        upload_pdf(client, ALICE)
    else:
        upload_text(client, ALICE)

    assert deleted == [204]
    for collection in (COLLECTION_NAME, KEYWORD_COLLECTION):
        assert user_points(qdrant, collection, "alice") == 0, collection
    files = tmp_path / "files"
    assert not files.exists() or list(files.iterdir()) == []


# ------------------------------------------------------------ 28.14 the start-up keyword rebuild


def keyword_vectors(qdrant: QdrantClient) -> dict:
    points, _ = qdrant.scroll(KEYWORD_COLLECTION, limit=1000, with_vectors=True, with_payload=True)
    return {
        point.id: (dict(zip(point.vector["bm25"].indices, point.vector["bm25"].values)), point.payload)
        for point in points
    }


def drop_keyword_points(qdrant: QdrantClient) -> None:
    points, _ = qdrant.scroll(KEYWORD_COLLECTION, limit=1000)
    qdrant.delete(KEYWORD_COLLECTION, points_selector=models.PointIdsList(points=[p.id for p in points]), wait=True)
    assert qdrant.count(KEYWORD_COLLECTION, exact=True).count == 0


def test_keyword_rebuild_makes_the_same_vectors_as_an_upload(client: TestClient, qdrant: QdrantClient) -> None:
    # A PDF part is searched with "file name – chapter"; "Zygote" is in the name, not the text.
    assert upload_pdf(client, ALICE, filename="Zygote.pdf").status_code == 200
    from_upload = keyword_vectors(qdrant)
    drop_keyword_points(qdrant)

    main.add_missing_keyword_vectors()

    rebuilt = keyword_vectors(qdrant)
    assert rebuilt.keys() == from_upload.keys()
    for point_id, (weights, payload) in from_upload.items():
        assert rebuilt[point_id][0] == pytest.approx(weights)
        assert rebuilt[point_id][1] == payload


def test_keyword_rebuild_does_not_run_again_because_of_a_chunk_with_no_words(
    client: TestClient, qdrant: QdrantClient, payload_reads: list
) -> None:
    text = "Plants make sugar from light. " * 30 + "\n" + "- " * 495  # the second part has no word
    document = upload_text(client, ALICE, text).json()
    assert [chunk["text"].strip("- ") for chunk in document["chunks"]][1] == ""

    main.add_missing_keyword_vectors()  # may fill a gap once
    payload_reads.clear()
    main.add_missing_keyword_vectors()  # the next start

    assert [read for read in payload_reads if read[1] == COLLECTION_NAME] == []


# ------------------------------------------------------------ 28.25 the developer preview tool


@pytest.fixture
def report_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "previews"
    monkeypatch.setattr(preview_cleanup, "REPORT_DIR", folder)
    return folder


def short_page(n: int) -> str:
    return f"Page {n} says plants make sugar from light and keep it in their roots for later use."


def test_preview_splits_a_pdf_like_an_upload(client: TestClient, report_dir: Path, tmp_path: Path) -> None:
    # Five short pages, the second chapter starting on page 3: an upload keeps a part inside one
    # chapter and joins short pages; splitting page by page would give five parts.
    pdf = with_outline(text_pdf([short_page(n) for n in range(1, 6)]), [("One", 0), ("Two", 2)])
    uploaded = upload_pdf(client, ALICE, pdf, "chapters.pdf").json()
    upload_pages = [client.get(f"/chunks/{chunk['chunk_id']}", auth=ALICE).json()["page"]
                    for chunk in uploaded["chunks"]]
    path = tmp_path / "chapters.pdf"
    path.write_bytes(pdf)

    report = preview_cleanup.report(str(path)).read_text(encoding="utf-8")

    count = int(re.search(r"^Chunks: (\d+)", report, re.M).group(1))
    preview_pages = [int(page) for page in re.findall(r"^--- chunk \d+, page (\d+),", report, re.M)]
    assert count == uploaded["chunk_count"]
    assert preview_pages == upload_pages == [1, 3]


def test_preview_falls_back_on_an_unknown_html_charset(
    monkeypatch: pytest.MonkeyPatch, report_dir: Path
) -> None:
    html = b"<html><body><nav>Menu</nav><p>Plants make sugar from light.</p></body></html>"
    monkeypatch.setattr(preview_cleanup, "fetch_page", lambda link: (html, "text/html; charset=x-no-such-charset"))

    report = preview_cleanup.report("https://example.test/page").read_text(encoding="utf-8")

    kept = report.split("REMOVED TEXT")[0]
    assert "Plants make sugar from light." in kept


def test_unused_pdf_text_function_is_deleted() -> None:
    assert not hasattr(documents, "extract_text_from_pdf")
