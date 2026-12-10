"""Tests for SPEC.md 27.24: a 422 for a missing field or wrong type names each bad setting by its page label."""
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


LABELS = {"pace": "Review pace", "partly_days": "Partly right (days)", "first_days": "First correct (days)",
          "second_days": "Second correct (days)", "start_ease": "Starting ease", "max_days": "Longest gap (days)"}
PREFIX = "Review settings need valid values for: "


def put(client, body):
    return client.put("/review-settings", json=body, auth=ALICE)


def check_refused(saved, body, expected_labels):
    response = put(saved, body)
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str), detail
    for label in expected_labels:
        assert label in detail
    # "pace" is inside the label "Review pace", so remove the labels before looking for internal names.
    rest = detail
    for label in LABELS.values():
        rest = rest.replace(label, "")
    for name in LABELS:
        assert name not in rest, detail
    assert saved.get("/review-settings", auth=ALICE).json()["settings"] == SAVED
    return detail


@pytest.mark.parametrize("field", ["partly_days", "first_days", "second_days", "max_days"])
def test_decimal_in_whole_number_field_names_the_label(saved, field) -> None:
    detail = check_refused(saved, {**DEFAULTS, field: 2.5}, [LABELS[field]])
    assert detail == f"{PREFIX}{LABELS[field]}."


def test_text_for_start_ease_names_the_label(saved) -> None:
    detail = check_refused(saved, {**DEFAULTS, "start_ease": "2.5"}, ["Starting ease"])
    assert detail == f"{PREFIX}Starting ease."


def test_bad_pace_names_the_label(saved) -> None:
    detail = check_refused(saved, {**DEFAULTS, "pace": "fast"}, ["Review pace"])
    assert detail == f"{PREFIX}Review pace."


def test_missing_field_names_the_label(saved) -> None:
    body = {name: value for name, value in DEFAULTS.items() if name != "max_days"}
    detail = check_refused(saved, body, ["Longest gap (days)"])
    assert detail == f"{PREFIX}Longest gap (days)."


def test_two_bad_fields_name_both_labels_and_no_internal_name(saved) -> None:
    detail = check_refused(saved, {**DEFAULTS, "partly_days": 2.5, "pace": "fast"},
                           ["Partly right (days)", "Review pace"])
    assert detail.startswith(PREFIX)
