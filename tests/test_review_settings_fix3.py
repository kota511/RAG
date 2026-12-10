"""Tests for SPEC.md 27.8: a body with very deep JSON nesting gives 422, not 500.

Python raises RecursionError for such a body. Nothing is saved after a refused PUT
(a non-default set is saved first).
"""
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)

SAVED = {"pace": "less", "partly_days": 2, "first_days": 4, "second_days": 9, "start_ease": 2.1,
         "max_days": 120}

DEEP_BODIES = {
    "arrays": "[" * 100000,
    "objects": '{"a":' * 50000,
}


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    # A 500 must show as a status code, not as a raised exception.
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def saved(client) -> TestClient:
    """The client, after a non-default set of settings was saved."""
    response = client.put("/review-settings", json=SAVED, auth=ALICE)
    assert response.status_code == 200, response.text
    return client


@pytest.mark.parametrize("text", list(DEEP_BODIES.values()), ids=list(DEEP_BODIES))
def test_deeply_nested_body_is_422_and_nothing_is_saved(saved, text) -> None:
    response = saved.put("/review-settings", content=text, headers={"Content-Type": "application/json"},
                         auth=ALICE)
    assert response.status_code == 422, response.text
    assert isinstance(response.json()["detail"], str)
    assert saved.get("/review-settings", auth=ALICE).json()["settings"] == SAVED
