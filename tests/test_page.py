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
