from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import BUILT_PAGE_DIR, INDEX_PAGE, app

# These tests need the built React page. CI builds it first; locally run: cd frontend; npm run build
needs_build = pytest.mark.skipif(not INDEX_PAGE.exists(), reason="build the page first: cd frontend && npm run build")

PASSWORD = "page-test-password"


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with TestClient(app) as client:
        yield client


@needs_build
def test_page_opens_signed_out_but_its_data_does_not(client: TestClient) -> None:
    # The page shows its own sign-in screen; every API call still needs a session.
    assert client.get("/").status_code == 200
    assert client.get("/documents").status_code == 401


@needs_build
def test_page_is_served_with_password(client: TestClient) -> None:
    response = client.get("/", auth=("any-user", PASSWORD))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "<title>Shu</title>" in response.text


@needs_build
@pytest.mark.parametrize(
    "path", ["/assets/fonts/manrope-latin.woff2", "/assets/fonts/OFL-Manrope.txt", "/assets/pdfjs/pdf.min.js"]
)
def test_fonts_and_pdf_viewer_are_served_without_signing_in(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 200


def test_assets_cannot_reach_other_files(client: TestClient) -> None:
    for path in ("/assets/../main.py", "/assets/%2e%2e/main.py", "/assets/..%2fmain.py"):
        response = client.get(path)
        assert response.status_code != 200 and "FastAPI" not in response.text, path


@needs_build
def test_pages_load_nothing_from_other_sites(client: TestClient) -> None:
    # No third-party font or script host gets the visitor's IP address.
    built = [f"/assets/{file.name}" for file in (BUILT_PAGE_DIR / "assets").glob("*.*") if file.suffix in (".js", ".css")]
    assert built, "the build has no code or style files"
    for path in ("/", "/privacy", "/terms", *built):
        page = client.get(path).text
        for host in ("googleapis.com", "gstatic.com", "cdnjs", "jsdelivr", "unpkg"):
            assert host not in page, (path, host)


@needs_build
@pytest.mark.parametrize(
    ("path", "content_type"), [("/favicon.ico", "image/"), ("/apple-touch-icon.png", "image/png")]
)
def test_site_icons_open_without_signing_in(client: TestClient, path: str, content_type: str) -> None:
    # Browsers, bookmarks and connector lists ask for these fixed addresses, signed out.
    response = client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(content_type)


@needs_build
def test_page_names_every_site_icon(client: TestClient) -> None:
    page = client.get("/").text
    for link in ('href="/favicon.ico"', 'href="/apple-touch-icon.png"', 'href="/assets/shu.svg?v=2"'):
        assert link in page, link
