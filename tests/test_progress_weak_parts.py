"""F1: GET /progress gives `weak_parts`, the same rule as the weak quiz mode."""
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.quiz import GradeResult
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)

FIRST_SENTENCE = ("alpha " * 100).strip() + "."
SECOND_SENTENCE = ("beta " * 120).strip() + "."
TWO_CHUNK_TEXT = f"{FIRST_SENTENCE} {SECOND_SENTENCE}"


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, who=ALICE, text: str = TWO_CHUNK_TEXT) -> list[str]:
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    chunk_ids = [chunk["chunk_id"] for chunk in response.json()["chunks"]]
    assert len(chunk_ids) == 2
    return chunk_ids


def grade(client, chunk_id, score, monkeypatch, question, who=ALICE):
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda *args: GradeResult(score=score, feedback="fb", missing_points=[]),
    )
    response = client.post(
        "/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "a"}, auth=who
    )
    assert response.status_code == 200, response.text


def row(client, who=ALICE) -> dict:
    response = client.get("/progress", auth=who)
    assert response.status_code == 200, response.text
    [item] = response.json()
    return item


def test_a_part_whose_latest_answer_is_correct_is_not_weak_even_with_an_old_wrong_question(client, monkeypatch) -> None:
    [first, _second] = upload(client)
    grade(client, first, 0, monkeypatch, "Old question?")
    grade(client, first, 2, monkeypatch, "New question?")
    item = row(client)
    assert item["questions_to_review"] == 1  # the old question is still not mastered
    assert item["weak_parts"] == 0


@pytest.mark.parametrize("score", [0, 1])
def test_a_part_whose_latest_answer_is_below_2_is_weak(client, monkeypatch, score: int) -> None:
    [first, _second] = upload(client)
    grade(client, first, score, monkeypatch, "Q?")
    assert row(client)["weak_parts"] == 1


def test_a_part_with_an_old_correct_and_a_new_partly_right_answer_is_weak(client, monkeypatch) -> None:
    [first, _second] = upload(client)
    grade(client, first, 2, monkeypatch, "Q1?")
    grade(client, first, 1, monkeypatch, "Q2?")
    assert row(client)["weak_parts"] == 1


def test_weak_parts_counts_parts_not_questions(client, monkeypatch) -> None:
    [first, second] = upload(client)
    grade(client, first, 0, monkeypatch, "Q1?")
    grade(client, first, 0, monkeypatch, "Q2?")  # same part, newest score 0
    grade(client, second, 1, monkeypatch, "Q3?")
    item = row(client)
    assert item["questions_to_review"] == 3
    assert item["weak_parts"] == 2


def test_the_two_example_parts_together(client, monkeypatch) -> None:
    [first, second] = upload(client)
    grade(client, first, 0, monkeypatch, "Old question?")
    grade(client, first, 2, monkeypatch, "New question?")
    grade(client, second, 1, monkeypatch, "Other?")
    assert row(client)["weak_parts"] == 1


def test_all_parts_correct_gives_zero(client, monkeypatch) -> None:
    [first, second] = upload(client)
    grade(client, first, 2, monkeypatch, "Q1?")
    grade(client, second, 2, monkeypatch, "Q2?")
    assert row(client)["weak_parts"] == 0


def test_weak_parts_zero_agrees_with_the_weak_quiz_mode_refusing(client, monkeypatch) -> None:
    [first, _second] = upload(client)
    grade(client, first, 0, monkeypatch, "Old question?")
    grade(client, first, 2, monkeypatch, "New question?")
    assert row(client)["weak_parts"] == 0
    document_id = first.split(":")[0]
    response = client.post("/quiz", json={"document_ids": [document_id], "count": 5, "mode": "weak"}, auth=ALICE)
    assert response.status_code == 400


def test_weak_parts_is_per_user(client, monkeypatch) -> None:
    [alice_first, _] = upload(client, ALICE)
    [bob_first, _] = upload(client, BOB)
    grade(client, alice_first, 0, monkeypatch, "Q?", who=ALICE)
    grade(client, bob_first, 2, monkeypatch, "Q?", who=BOB)
    assert row(client, ALICE)["weak_parts"] == 1
    assert row(client, BOB)["weak_parts"] == 0
