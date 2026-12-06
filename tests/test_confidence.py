"""Tests for SPEC.md 25.3 and 25.5 (server): confidence on graded answers and GET /calibration."""
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app import learning
from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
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
    monkeypatch.setattr(
        "app.main.generate_quiz",
        lambda sources, count, depth="mixed": GeneratedQuiz(
            questions=[QuizQuestion(question="Q about it?", chunk_id=s.chunk_id, key_points=["kp"]) for s in sources[:count]]
        ),
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, who=ALICE, text: str = "Some study text.") -> dict:
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    chunk_id = response.json()["chunks"][0]["chunk_id"]
    return {"document_id": chunk_id.split(":")[0], "chunk_id": chunk_id}


def grade(client, monkeypatch, doc, score=0, confidence=None, question="Q?", answer="a", who=ALICE, quiz_id=None, omit=False):
    monkeypatch.setattr(
        "app.main.grade_answer", lambda *a: GradeResult(score=score, feedback="fb", missing_points=[])
    )
    body = {"question": question, "chunk_id": doc["chunk_id"], "answer": answer}
    if not omit:
        body["confidence"] = confidence
    if quiz_id:
        body["quiz_id"] = quiz_id
    return client.post("/quiz/grade", json=body, auth=who)


def stored_confidence(tmp_path: Path) -> list[tuple]:
    # Reads the column the spec names (25.3), the one thing the API does not show directly.
    with sqlite3.connect(tmp_path / "study.db") as db:
        return db.execute("SELECT confidence FROM attempts ORDER BY id").fetchall()


def attempt_count(tmp_path: Path) -> int:
    with sqlite3.connect(tmp_path / "study.db") as db:
        return db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]


def levels(client, who=ALICE) -> dict[int, dict]:
    response = client.get("/calibration", auth=who)
    assert response.status_code == 200, response.text
    return {level["confidence"]: level for level in response.json()["levels"]}


# ------------------------------------------------ 25.3 grade takes confidence


@pytest.mark.parametrize("confidence", [1, 2, 3])
def test_a_valid_confidence_is_stored_on_the_attempt(client, monkeypatch, tmp_path, confidence) -> None:
    doc = upload(client)
    response = grade(client, monkeypatch, doc, confidence=confidence)
    assert response.status_code == 200, response.text
    assert stored_confidence(tmp_path) == [(confidence,)]


@pytest.mark.parametrize("confidence", [0, 4, -1, "sure", 2.5, "2", [], {}])
def test_a_bad_confidence_is_422_and_nothing_is_saved(client, monkeypatch, tmp_path, confidence) -> None:
    doc = upload(client)
    response = grade(client, monkeypatch, doc, confidence=confidence)
    assert response.status_code == 422
    assert attempt_count(tmp_path) == 0
    assert client.get("/history", auth=ALICE).json() == []


@pytest.mark.parametrize("how", ["omitted", "null"])
def test_old_clients_without_confidence_still_work_and_store_null(client, monkeypatch, tmp_path, how) -> None:
    doc = upload(client)
    response = grade(client, monkeypatch, doc, confidence=None, omit=(how == "omitted"), score=2)
    assert response.status_code == 200, response.text
    assert response.json()["score"] == 2
    assert attempt_count(tmp_path) == 1
    items = client.get("/history", auth=ALICE).json()
    assert items[0]["confidence"] is None


def test_the_grade_response_itself_is_unchanged(client, monkeypatch) -> None:
    doc = upload(client)
    body = grade(client, monkeypatch, doc, confidence=3, score=1).json()
    assert body == {"score": 1, "feedback": "fb", "missing_points": []}


def test_history_returns_the_confidence_or_null(client, monkeypatch) -> None:
    doc = upload(client)
    grade(client, monkeypatch, doc, confidence=2, question="rated?")
    grade(client, monkeypatch, doc, omit=True, question="unrated?")
    grade(client, monkeypatch, doc, confidence=3, question="sure?")
    items = {i["question"]: i for i in client.get("/history", auth=ALICE).json()}
    assert items["rated?"]["confidence"] == 2
    assert items["unrated?"]["confidence"] is None
    assert items["sure?"]["confidence"] == 3


def test_history_shows_the_confidence_of_the_latest_attempt(client, monkeypatch) -> None:
    doc = upload(client)
    grade(client, monkeypatch, doc, confidence=1)
    grade(client, monkeypatch, doc, confidence=3)
    items = client.get("/history", auth=ALICE).json()
    assert len(items) == 1
    assert items[0]["confidence"] == 3


def test_due_returns_the_confidence_or_null(client, monkeypatch) -> None:
    doc = upload(client)
    # Score 0 is due at once.
    grade(client, monkeypatch, doc, score=0, confidence=1, question="guessed?")
    grade(client, monkeypatch, doc, score=0, omit=True, question="plain?")
    items = {i["question"]: i for i in client.get("/due", auth=ALICE).json()["items"]}
    assert items["guessed?"]["confidence"] == 1
    assert items["plain?"]["confidence"] is None


def test_the_stored_quiz_result_returns_the_confidence_or_null(client, monkeypatch) -> None:
    doc = upload(client)
    made = client.post("/quiz", json={"document_ids": [doc["document_id"]], "count": None}, auth=ALICE).json()
    question = made["questions"][0]["question"]
    assert client.get(f"/quiz/{made['quiz_id']}", auth=ALICE).json()["questions"][0]["result"] is None

    grade(client, monkeypatch, doc, question=question, confidence=2, quiz_id=made["quiz_id"])
    result = client.get(f"/quiz/{made['quiz_id']}", auth=ALICE).json()["questions"][0]["result"]
    assert result["confidence"] == 2

    grade(client, monkeypatch, doc, question=question, omit=True, quiz_id=made["quiz_id"])
    result = client.get(f"/quiz/{made['quiz_id']}", auth=ALICE).json()["questions"][0]["result"]
    assert result["confidence"] is None
    assert {"answer", "score", "feedback", "missing_points"} <= set(result)


def test_an_old_database_without_the_column_opens_and_keeps_its_rows(tmp_path) -> None:
    db_file = str(tmp_path / "old.db")
    learning.init_db(db_file)
    with sqlite3.connect(db_file) as db:
        if "confidence" in {r[1] for r in db.execute("PRAGMA table_info(attempts)")}:
            db.execute("ALTER TABLE attempts DROP COLUMN confidence")
        db.execute(
            "INSERT INTO attempts (user_id, document_id, chunk_id, question, answer, score, feedback, attempted_at)"
            " VALUES ('u', 'd', 'd:0', 'old q', 'old a', 1, 'f', '2026-01-01T00:00:00+00:00')"
        )
    learning.init_db(db_file)
    with sqlite3.connect(db_file) as db:
        assert db.execute("SELECT question, confidence FROM attempts").fetchall() == [("old q", None)]


# ------------------------------------------------ 25.5 GET /calibration


def test_calibration_needs_sign_in(client) -> None:
    assert client.get("/calibration").status_code == 401


def test_a_new_user_gets_three_empty_levels_in_order(client) -> None:
    body = client.get("/calibration", auth=ALICE).json()
    assert body["levels"] == [
        {"confidence": c, "count": 0, "correct": 0, "partly": 0, "wrong": 0} for c in (1, 2, 3)
    ]
    assert body["sure_but_wrong"] == []


def test_counts_split_by_level_and_score(client, monkeypatch) -> None:
    doc = upload(client)
    plan = [(3, 2), (3, 2), (3, 2), (3, 1), (3, 0), (2, 1), (2, 1), (2, 0), (1, 0), (1, 2)]
    for n, (confidence, score) in enumerate(plan):
        grade(client, monkeypatch, doc, confidence=confidence, score=score, question=f"Q{n}?")
    got = levels(client)
    assert got[3] == {"confidence": 3, "count": 5, "correct": 3, "partly": 1, "wrong": 1}
    assert got[2] == {"confidence": 2, "count": 3, "correct": 0, "partly": 2, "wrong": 1}
    assert got[1] == {"confidence": 1, "count": 2, "correct": 1, "partly": 0, "wrong": 1}
    assert [l["confidence"] for l in client.get("/calibration", auth=ALICE).json()["levels"]] == [1, 2, 3]


def test_every_attempt_counts_even_for_the_same_question(client, monkeypatch) -> None:
    doc = upload(client)
    for score in (0, 1, 2, 2):
        grade(client, monkeypatch, doc, confidence=2, score=score, question="same?")
    assert levels(client)[2] == {"confidence": 2, "count": 4, "correct": 2, "partly": 1, "wrong": 1}


def test_attempts_without_confidence_are_not_counted(client, monkeypatch) -> None:
    doc = upload(client)
    for n in range(3):
        grade(client, monkeypatch, doc, omit=True, score=0, question=f"plain{n}?")
    grade(client, monkeypatch, doc, confidence=1, score=2, question="rated?")
    got = levels(client)
    assert got[1]["count"] == 1
    assert got[2]["count"] == 0 and got[3]["count"] == 0
    assert client.get("/calibration", auth=ALICE).json()["sure_but_wrong"] == []


def test_another_users_attempts_never_show(client, monkeypatch) -> None:
    mine, theirs = upload(client, ALICE, "Alice text."), upload(client, BOB, "Bob text.")
    grade(client, monkeypatch, mine, confidence=3, score=2, question="mine?", who=ALICE)
    for n in range(4):
        grade(client, monkeypatch, theirs, confidence=3, score=0, question=f"bob{n}?", who=BOB)
    alice = client.get("/calibration", auth=ALICE).json()
    assert {l["confidence"]: l["count"] for l in alice["levels"]} == {1: 0, 2: 0, 3: 1}
    assert alice["sure_but_wrong"] == []
    bob = client.get("/calibration", auth=BOB).json()
    assert {l["confidence"]: l["wrong"] for l in bob["levels"]} == {1: 0, 2: 0, 3: 4}
    assert len(bob["sure_but_wrong"]) == 4


def test_sure_but_wrong_lists_only_confidence_3_and_score_0_with_all_fields(client, monkeypatch) -> None:
    doc = upload(client)
    grade(client, monkeypatch, doc, confidence=3, score=1, question="partly?")
    grade(client, monkeypatch, doc, confidence=2, score=0, question="unsure?")
    grade(client, monkeypatch, doc, omit=True, score=0, question="unrated?")
    grade(client, monkeypatch, doc, confidence=3, score=2, question="right?")
    grade(client, monkeypatch, doc, confidence=3, score=0, question="the one?", answer="my wrong answer")
    items = client.get("/calibration", auth=ALICE).json()["sure_but_wrong"]
    assert len(items) == 1
    item = items[0]
    assert set(item) == {"question", "chunk_id", "document_id", "answer", "attempted_at"}
    assert item["question"] == "the one?"
    assert item["answer"] == "my wrong answer"
    assert item["chunk_id"] == doc["chunk_id"]
    assert item["document_id"] == doc["document_id"]
    assert item["attempted_at"]


def test_sure_but_wrong_is_the_latest_10_newest_first(client, monkeypatch) -> None:
    doc = upload(client)
    for n in range(13):
        grade(client, monkeypatch, doc, confidence=3, score=0, question=f"Q{n}?", answer=f"ans{n}")
    items = client.get("/calibration", auth=ALICE).json()["sure_but_wrong"]
    assert [i["question"] for i in items] == [f"Q{n}?" for n in range(12, 2, -1)]
    assert items[0]["answer"] == "ans12"
    # The counts still cover all 13 attempts.
    assert levels(client)[3]["wrong"] == 13


def test_sure_but_wrong_lists_each_attempt_of_a_repeated_question(client, monkeypatch) -> None:
    doc = upload(client)
    grade(client, monkeypatch, doc, confidence=3, score=0, question="again?", answer="first")
    grade(client, monkeypatch, doc, confidence=3, score=0, question="again?", answer="second")
    items = client.get("/calibration", auth=ALICE).json()["sure_but_wrong"]
    assert [i["answer"] for i in items] == ["second", "first"]
