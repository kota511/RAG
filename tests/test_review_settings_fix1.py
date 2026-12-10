"""Tests for SPEC.md 27.17, 27.18 and 27.19: PUT /review-settings refuses bad input with clear messages.

Every refused PUT must leave the earlier saved settings in place (a non-default set is saved first).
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

DEFAULTS = {"pace": "normal", "partly_days": 1, "first_days": 3, "second_days": 7, "start_ease": 2.5,
            "max_days": 180}
SAVED = {"pace": "less", "partly_days": 2, "first_days": 4, "second_days": 9, "start_ease": 2.1,
         "max_days": 120}

LABELS = {"partly_days": "Partly right (days)", "first_days": "First correct (days)",
          "second_days": "Second correct (days)", "start_ease": "Starting ease",
          "max_days": "Longest gap (days)"}
ORDER_MESSAGE = ("Second correct (days) must be at least First correct (days), and Longest gap (days) "
                 "must be at least Second correct (days).")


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


def body(**changes) -> dict:
    return {**DEFAULTS, **changes}


@pytest.fixture
def saved(client) -> TestClient:
    """The client, after a non-default set of settings was saved."""
    response = client.put("/review-settings", json=SAVED, auth=ALICE)
    assert response.status_code == 200, response.text
    return client


def assert_refused_and_nothing_saved(client, response, message=None) -> None:
    assert response.status_code == 422, response.text
    if message is not None:
        assert response.json()["detail"] == message
    assert client.get("/review-settings", auth=ALICE).json()["settings"] == SAVED


# ------------------------------------------------------------ 27.17 NaN and Infinity


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_start_ease_is_422_and_nothing_is_saved(saved, token) -> None:
    text = ('{"pace": "normal", "partly_days": 1, "first_days": 3, "second_days": 7, '
            f'"start_ease": {token}, "max_days": 180}}')
    response = saved.put("/review-settings", content=text, headers={"Content-Type": "application/json"},
                         auth=ALICE)
    assert_refused_and_nothing_saved(saved, response)


# ------------------------------------------------------------ 27.18 strict types


# Each wrong value would be inside the limits if it were read as a number (so only the type check refuses it).
WHOLE_FIELD_VALUES = {"partly_days": 3, "first_days": 3, "second_days": 7, "max_days": 100}


@pytest.mark.parametrize("field", list(WHOLE_FIELD_VALUES))
@pytest.mark.parametrize("kind", ["text", "decimal"])
def test_text_or_decimal_for_a_whole_number_field_is_422(saved, field, kind) -> None:
    good = WHOLE_FIELD_VALUES[field]
    value = str(good) if kind == "text" else float(good)
    response = saved.put("/review-settings", json=body(**{field: value}), auth=ALICE)
    assert_refused_and_nothing_saved(saved, response)


@pytest.mark.parametrize("field", list(WHOLE_FIELD_VALUES))
@pytest.mark.parametrize("value", [True, False], ids=["true", "false"])
def test_true_or_false_for_a_whole_number_field_is_422(saved, field, value) -> None:
    response = saved.put("/review-settings", json=body(**{field: value}), auth=ALICE)
    assert_refused_and_nothing_saved(saved, response)


@pytest.mark.parametrize("value", ["2.5", True, False], ids=["text", "true", "false"])
def test_wrong_type_for_start_ease_is_422(saved, value) -> None:
    response = saved.put("/review-settings", json=body(start_ease=value), auth=ALICE)
    assert_refused_and_nothing_saved(saved, response)


# ------------------------------------------------------------ 27.19 messages

LIMIT_CASES = [
    ("partly_days", 0, "Partly right (days) must be from 1 to 7."),
    ("partly_days", 8, "Partly right (days) must be from 1 to 7."),
    ("first_days", 0, "First correct (days) must be from 1 to 30."),
    ("first_days", 31, "First correct (days) must be from 1 to 30."),
    ("second_days", 0, "Second correct (days) must be from 1 to 60."),
    ("second_days", 61, "Second correct (days) must be from 1 to 60."),
    ("start_ease", 1.2, "Starting ease must be from 1.3 to 3.0."),
    ("start_ease", 3.1, "Starting ease must be from 1.3 to 3.0."),
    ("max_days", 29, "Longest gap (days) must be from 30 to 365."),
    ("max_days", 366, "Longest gap (days) must be from 30 to 365."),
]


@pytest.mark.parametrize(
    "field, value, message", LIMIT_CASES, ids=[f"{f}={v}" for f, v, _ in LIMIT_CASES]
)
def test_a_limit_break_gives_the_label_message(saved, field, value, message) -> None:
    assert message.startswith(LABELS[field])
    response = saved.put("/review-settings", json=body(**{field: value}), auth=ALICE)
    assert_refused_and_nothing_saved(saved, response, message)


@pytest.mark.parametrize(
    "changes",
    [{"first_days": 20, "second_days": 10}, {"second_days": 60, "max_days": 50}],
    ids=["first_after_second", "second_after_max"],
)
def test_an_order_break_gives_the_order_message(saved, changes) -> None:
    response = saved.put("/review-settings", json=body(**changes), auth=ALICE)
    assert_refused_and_nothing_saved(saved, response, ORDER_MESSAGE)
