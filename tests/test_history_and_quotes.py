"""Tests for SPEC.md sections 23.7 and 23.9 (quote and key points saved; the history list)."""
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.claim_data import claim
from app.main import app
from app.quiz import GradeResult
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    store = QdrantClient(":memory:")
    store.close = lambda: None  # shared by every app start in a test
    monkeypatch.setattr("app.main.qdrant_client", store)
    return store


@pytest.fixture
def client(qdrant: QdrantClient) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, who: tuple[str, str] = ALICE, text: str = "Some study text.") -> str:
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()["chunks"][0]["chunk_id"]


def grade(client, chunk_id, score, monkeypatch, question="Q?", who=ALICE, **extra):
    """Posts one graded answer; the model is faked to give `score`."""
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda *args: GradeResult(score=score, feedback="fb", missing_points=[]),
    )
    return client.post(
        "/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "a", **extra}, auth=who
    )


def history(client, who=ALICE, **params):
    return client.get("/history", params=params, auth=who)


def listed(client, who=ALICE, **params):
    response = history(client, who, **params)
    assert response.status_code == 200, response.text
    return response.json()


# ------------------------------------------------ 23.7 quote and key points are saved


def test_quote_and_key_points_come_back_in_due(client, monkeypatch) -> None:
    chunk_id = upload(client)
    response = grade(client, chunk_id, 0, monkeypatch, quote="Some study", key_points=["alpha", "beta"])
    assert response.status_code == 200, response.text
    [item] = client.get("/due", auth=ALICE).json()["items"]
    assert item["quote"] == "Some study"
    assert item["key_points"] == ["alpha", "beta"]


def test_a_different_quote_and_key_points_are_saved_as_given(client, monkeypatch) -> None:
    chunk_id = upload(client)
    grade(client, chunk_id, 1, monkeypatch, question="Other?", quote="study text.", key_points=["only one"])
    [item] = listed(client)
    assert item["quote"] == "study text."
    assert item["key_points"] == ["only one"]


def test_attempt_without_quote_reads_back_null_and_empty_list(client, monkeypatch) -> None:
    chunk_id = upload(client)
    assert grade(client, chunk_id, 0, monkeypatch).status_code == 200
    [item] = client.get("/due", auth=ALICE).json()["items"]
    assert item["quote"] is None
    assert item["key_points"] == []
    [item] = listed(client)
    assert item["quote"] is None
    assert item["key_points"] == []


def test_each_attempt_keeps_its_own_quote(client, monkeypatch, tmp_path: Path) -> None:
    chunk_id = upload(client)
    grade(client, chunk_id, 0, monkeypatch, quote="first quote", key_points=["a"])
    grade(client, chunk_id, 0, monkeypatch, quote="second quote", key_points=["b", "c"])
    with sqlite3.connect(tmp_path / "study.db") as db:
        rows = db.execute("SELECT quote, key_points FROM attempts ORDER BY id").fetchall()
    assert [row[0] for row in rows] == ["first quote", "second quote"]
    # The latest attempt is the one the lists show.
    [item] = listed(client)
    assert item["quote"] == "second quote" and item["key_points"] == ["b", "c"]


@pytest.mark.parametrize("length", [1, 999, 1000])
def test_quote_up_to_1000_characters_is_accepted(client, monkeypatch, length: int) -> None:
    chunk_id = upload(client)
    assert grade(client, chunk_id, 0, monkeypatch, quote="q" * length).status_code == 200
    [item] = listed(client)
    assert item["quote"] == "q" * length


@pytest.mark.parametrize("length", [1001, 2000])
def test_quote_over_1000_characters_is_refused(client, monkeypatch, length: int) -> None:
    chunk_id = upload(client)
    assert grade(client, chunk_id, 0, monkeypatch, quote="q" * length).status_code == 422
    assert history(client).status_code == 200
    assert listed(client) == []


def test_old_database_rows_read_as_null_quote_and_empty_key_points(qdrant, tmp_path: Path) -> None:
    db = tmp_path / "study.db"
    with sqlite3.connect(db) as old:
        old.execute(
            "CREATE TABLE attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,"
            " chunk_id TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,"
            " score INTEGER NOT NULL, feedback TEXT NOT NULL, attempted_at TEXT NOT NULL,"
            " missing_points TEXT NOT NULL DEFAULT '[]')"
        )
        for question in ("Q1?", "Q2?"):
            old.execute(
                "INSERT INTO attempts (document_id, chunk_id, question, answer, score, feedback,"
                " attempted_at) VALUES ('d', 'd:0', ?, 'a', 0, 'fb', '2026-12-01T10:00:00+00:00')",
                (question,),
            )
    with TestClient(app) as started:
        claim(str(db), qdrant, ALICE[0])
        due_items = started.get("/due", auth=ALICE).json()["items"]
        history_items = started.get("/history", auth=ALICE).json()
    assert len(due_items) == 2 and len(history_items) == 2
    for item in due_items + history_items:
        assert item["quote"] is None
        assert item["key_points"] == []


# ------------------------------------------------ 23.9 GET /history


def test_history_lists_the_latest_attempt_of_each_question_newest_first(client, monkeypatch) -> None:
    chunk_id = upload(client)
    grade(client, chunk_id, 1, monkeypatch, question="Q2?")
    grade(client, chunk_id, 0, monkeypatch, question="Q1?")
    grade(client, chunk_id, 2, monkeypatch, question="Q1?")
    items = listed(client)
    assert [(item["question"], item["score"]) for item in items] == [("Q1?", 2), ("Q2?", 1)]
    assert items[0]["attempt_count"] == 2 and items[1]["attempt_count"] == 1


def test_history_order_follows_the_newest_attempt(client, monkeypatch) -> None:
    chunk_id = upload(client)
    grade(client, chunk_id, 0, monkeypatch, question="Q1?")
    grade(client, chunk_id, 1, monkeypatch, question="Q2?")
    grade(client, chunk_id, 0, monkeypatch, question="Q1?")  # Q1 answered again: now newest
    assert [item["question"] for item in listed(client)] == ["Q1?", "Q2?"]


def test_history_has_the_review_fields(client, monkeypatch) -> None:
    chunk_id = upload(client)
    document_id = chunk_id.split(":")[0]
    grade(client, chunk_id, 2, monkeypatch, quote="Some", key_points=["k"])
    [item] = listed(client)
    assert item["question"] == "Q?" and item["chunk_id"] == chunk_id
    assert item["document_id"] == document_id
    assert item["score"] == 2 and item["answer"] == "a" and item["feedback"] == "fb"
    assert item["missing_points"] == [] and item["attempt_count"] == 1
    assert item["attempted_at"]
    assert item["quote"] == "Some" and item["key_points"] == ["k"]


def test_the_same_question_on_another_chunk_is_another_item(client, monkeypatch) -> None:
    first = upload(client, text="First text.")
    second = upload(client, text="Second text.")
    grade(client, first, 0, monkeypatch)
    grade(client, second, 0, monkeypatch)
    assert {item["chunk_id"] for item in listed(client)} == {first, second}


def test_history_includes_correct_answers_that_are_not_due(client, monkeypatch) -> None:
    chunk_id = upload(client)
    grade(client, chunk_id, 2, monkeypatch)
    assert client.get("/due", auth=ALICE).json()["items"] == []
    assert len(listed(client)) == 1


def test_empty_history_is_an_empty_list(client) -> None:
    response = history(client)
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("score, expected", [(0, []), (1, ["Q2?"]), (2, ["Q1?"])])
def test_history_score_filter_uses_the_latest_score(client, monkeypatch, score, expected) -> None:
    chunk_id = upload(client)
    grade(client, chunk_id, 0, monkeypatch, question="Q1?")
    grade(client, chunk_id, 1, monkeypatch, question="Q2?")
    grade(client, chunk_id, 2, monkeypatch, question="Q1?")
    response = history(client, score=score)
    assert response.status_code == 200
    assert [item["question"] for item in response.json()] == expected
    assert len(listed(client)) == 2


@pytest.mark.parametrize("score", [3, -1, "x"])
def test_unknown_score_is_refused(client, score) -> None:
    assert history(client, score=score).status_code == 422


def test_history_limit_and_bounds(client, monkeypatch) -> None:
    chunk_id = upload(client)
    for number in range(3):
        grade(client, chunk_id, 0, monkeypatch, question=f"Q{number}?")
    assert [item["question"] for item in listed(client, limit=2)] == ["Q2?", "Q1?"]
    assert len(listed(client, limit=1)) == 1
    assert len(listed(client, limit=200)) == 3
    assert len(listed(client)) == 3
    for bad in (0, 201, -5):
        assert history(client, limit=bad).status_code == 422, bad


def test_default_limit_is_100(client, monkeypatch, tmp_path: Path) -> None:
    chunk_id = upload(client)
    grade(client, chunk_id, 0, monkeypatch, question="seed")
    with sqlite3.connect(tmp_path / "study.db") as db:
        user_id, document_id = db.execute("SELECT user_id, document_id FROM attempts").fetchone()
        for number in range(130):
            db.execute(
                "INSERT INTO attempts (user_id, document_id, chunk_id, question, answer, score,"
                " feedback, attempted_at) VALUES (?, ?, ?, ?, 'a', 0, 'fb', '2026-12-01T10:00:00+00:00')",
                (user_id, document_id, chunk_id, f"bulk {number}"),
            )
    assert len(listed(client)) == 100
    assert len(listed(client, limit=200)) == 131


def test_history_never_lists_another_users_attempts(client, monkeypatch) -> None:
    alice_chunk = upload(client, ALICE, "Alice text.")
    bob_chunk = upload(client, BOB, "Bob text.")
    grade(client, alice_chunk, 0, monkeypatch, question="Alice question?", who=ALICE)
    grade(client, bob_chunk, 1, monkeypatch, question="Bob question?", who=BOB)
    assert [item["question"] for item in listed(client, ALICE)] == ["Alice question?"]
    assert [item["question"] for item in listed(client, BOB)] == ["Bob question?"]
    assert listed(client, ALICE, score=1) == []
    assert listed(client, BOB, score=0) == []


def test_user_without_attempts_sees_empty_history_while_others_have_some(client, monkeypatch) -> None:
    grade(client, upload(client, ALICE), 0, monkeypatch, who=ALICE)
    assert listed(client, BOB) == []
