"""Guard tests: SPEC 7 (account deletion), 24.11-24.14 (quiz results), 24.19-24.22 (topic filter),
24.23-24.30 (answer-quality benchmark rows)."""
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
from app.topics import study_topics
from app.vector_store import EMBEDDING_SIZE
from benchmarks.answer_quality import Answered, EvalQuestion, Judged, answer_f1, run_eval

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
    # One question per chunk, in order; the question text is built from the first 12 letters of the chunk.
    monkeypatch.setattr(
        "app.main.generate_quiz",
        lambda sources, count, depth="mixed": GeneratedQuiz(
            questions=[
                QuizQuestion(question=f"Question about {s.text[:12]}?", chunk_id=s.chunk_id, key_points=["kp"])
                for s in sources[:count]
            ]
        ),
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, text: str, who=ALICE) -> dict:
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    chunk_id = response.json()["chunks"][0]["chunk_id"]
    return {"document_id": chunk_id.split(":")[0], "chunk_id": chunk_id}


def make_quiz(client: TestClient, document_ids: list[str], who=ALICE) -> dict:
    response = client.post("/quiz", json={"document_ids": document_ids, "count": None}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------- SPEC 7: account deletion keeps no quizzes


def test_deleting_an_account_removes_its_quizzes_and_keeps_other_users_quizzes(client, tmp_path: Path) -> None:
    for who in (ALICE, BOB):
        make_quiz(client, [upload(client, f"Text of {who[0]} to study.", who)["document_id"]], who)
        make_quiz(client, [upload(client, f"More text of {who[0]}.", who)["document_id"]], who)

    def quizzes_per_user() -> dict[str, int]:
        with sqlite3.connect(tmp_path / "study.db") as db:
            return dict(db.execute("SELECT user_id, COUNT(*) FROM quizzes GROUP BY user_id").fetchall())

    assert quizzes_per_user() == {"alice": 2, "bob": 2}
    assert client.delete("/account", auth=ALICE).status_code == 204
    assert quizzes_per_user() == {"bob": 2}


# ------------------------------------- SPEC 24.11-24.14: a result belongs to its own question


@pytest.mark.parametrize("graded_index", [0, 1])
def test_a_result_is_shown_only_on_the_question_of_its_own_chunk_when_question_texts_are_equal(
    client, monkeypatch, graded_index: int
) -> None:
    first = upload(client, "Same opening, first text.")
    second = upload(client, "Same opening, second text.")
    made = make_quiz(client, [first["document_id"], second["document_id"]])
    texts = [q["question"] for q in made["questions"]]
    assert texts[0] == texts[1]  # the case under test: same text, two chunks
    assert {q["chunk_id"] for q in made["questions"]} == {first["chunk_id"], second["chunk_id"]}

    monkeypatch.setattr(
        "app.main.grade_answer", lambda *a: GradeResult(score=2, feedback="fb", missing_points=[])
    )
    graded, other = [(first, second), (second, first)][graded_index]
    body = {"question": texts[0], "chunk_id": graded["chunk_id"], "answer": "mine", "quiz_id": made["quiz_id"]}
    assert client.post("/quiz/grade", json=body, auth=ALICE).status_code == 200

    shown = {
        q["chunk_id"]: q["result"] for q in client.get(f"/quiz/{made['quiz_id']}", auth=ALICE).json()["questions"]
    }
    assert shown[graded["chunk_id"]]["answer"] == "mine"
    assert shown[other["chunk_id"]] is None


# ------------------------------------------ SPEC 24.19-24.22: prefix words match whole words only


@pytest.mark.parametrize("title", [
    "Prefaces in old books", "Dedicational writing", "Copyrighted works and fair use", "Forewords compared",
    "Afterwords and Epilogues",
])
def test_a_title_that_only_starts_with_a_prefix_word_is_kept(title: str) -> None:
    assert study_topics(["Plants", title], "book.pdf") == ["Plants", title]


@pytest.mark.parametrize("title", [
    "Preface to the second edition", "Copyright 2020 by the Authors", "Dedication: to my family", "Foreword",
])
def test_a_title_that_starts_with_a_prefix_word_as_a_whole_word_is_dropped(title: str) -> None:
    assert study_topics(["Plants", title], "book.pdf") == ["Plants"]


# ------------------------------------------ SPEC 24.23-24.30: answer F1 and judge verdict rows

# Prediction "cat sat on mat" (4 words):
#   gold "cat sat on mat"     -> F1 1.0
#   gold "cat sat on mat now" -> P 1, R 4/5 -> F1 8/9
#   gold "cat"                -> P 1/4, R 1  -> F1 0.4
#   gold "dog"                -> F1 0.0
@pytest.mark.parametrize("golds, expected", [
    (["cat sat on mat", "dog", "cat"], 1.0),                 # best is the first
    (["dog", "cat sat on mat", "cat"], 1.0),                 # best is the middle
    (["cat sat on mat now", "cat", "dog"], 8 / 9),           # best is the first, weaker ones follow
    (["cat", "cat sat on mat now", "dog"], 8 / 9),           # best is the middle
])
def test_f1_is_the_best_over_all_gold_answers_not_the_last(golds: list[str], expected: float) -> None:
    assert answer_f1("cat sat on mat", golds) == pytest.approx(expected)


def run_one(q: EvalQuestion, answered: Answered, verdict: Judged) -> dict:
    [row] = run_eval([q], lambda _: answered, lambda *_: verdict)
    return row


@pytest.mark.parametrize("has_context", [True, False])
@pytest.mark.parametrize("verdict", [Judged(True, 2, 1), Judged(False, 3, 0)])
def test_an_unanswerable_question_never_has_a_judge_verdict_whether_or_not_it_was_refused(
    has_context: bool, verdict: Judged
) -> None:
    q = EvalQuestion("p", "q1", "Why?", False, ())
    row = run_one(q, Answered("Some answer.", has_context, ("s",)), verdict)
    assert row["judge_correct"] is None


def test_an_answerable_question_keeps_its_judge_verdict() -> None:
    q = EvalQuestion("p", "q1", "Why?", True, ("gold",))
    assert run_one(q, Answered("gold", True, ("s",)), Judged(True, 1, 1))["judge_correct"] is True
    assert run_one(q, Answered("nope", True, ("s",)), Judged(False, 1, 0))["judge_correct"] is False
