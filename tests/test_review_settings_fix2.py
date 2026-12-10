"""Tests for SPEC.md 27.17: NaN, Infinity and -Infinity in ANY review-settings field give 422, not 500.

Nothing is saved after a refused PUT (a non-default set is saved first).
"""
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)

DEFAULTS = {"pace": "normal", "partly_days": 1, "first_days": 3, "second_days": 7, "start_ease": 2.5,
            "max_days": 180}
SAVED = {"pace": "less", "partly_days": 2, "first_days": 4, "second_days": 9, "start_ease": 2.1,
         "max_days": 120}

FIELDS = ["pace", "partly_days", "first_days", "second_days", "max_days"]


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


@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_value_in_any_field_is_422_and_nothing_is_saved(saved, field, token) -> None:
    parts = {name: json.dumps(value) for name, value in DEFAULTS.items()}
    parts[field] = token
    text = "{" + ", ".join(f'"{name}": {value}' for name, value in parts.items()) + "}"
    response = saved.put("/review-settings", content=text, headers={"Content-Type": "application/json"},
                         auth=ALICE)
    assert response.status_code == 422, response.text
    assert "detail" in response.json()
    assert saved.get("/review-settings", auth=ALICE).json()["settings"] == SAVED
