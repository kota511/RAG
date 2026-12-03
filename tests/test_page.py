from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app

PASSWORD = "page-test-password"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with TestClient(app) as client:
        yield client


def test_page_opens_signed_out_but_its_data_does_not(client: TestClient) -> None:
    # The page shows its own sign-in screen; every API call still needs a session.
    assert client.get("/").status_code == 200
    assert client.get("/documents").status_code == 401


def test_page_is_served_with_password(client: TestClient) -> None:
    response = client.get("/", auth=("any-user", PASSWORD))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>Study assistant</title>" in response.text


@pytest.mark.parametrize(
    "path", ["/assets/fonts/geist-latin.woff2", "/assets/fonts/OFL-Geist.txt", "/assets/pdfjs/pdf.min.js"]
)
def test_fonts_and_pdf_viewer_are_served_without_signing_in(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 200


def test_assets_cannot_reach_other_files(client: TestClient) -> None:
    for path in ("/assets/../main.py", "/assets/%2e%2e/main.py", "/assets/..%2fmain.py"):
        response = client.get(path)
        assert response.status_code != 200 and "FastAPI" not in response.text, path


def test_pages_load_nothing_from_other_sites(client: TestClient) -> None:
    # No third-party font or script host gets the visitor's IP address.
    for path in ("/", "/privacy", "/terms"):
        page = client.get(path).text
        for host in ("googleapis.com", "gstatic.com", "cdnjs", "jsdelivr", "unpkg"):
            assert host not in page, (path, host)
