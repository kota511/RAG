"""Tests for SPEC.md 24.11, 24.12, 24.13, 24.14 and 24.18 (a made quiz is stored under an id)."""
import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)
TWO_PAGES = (Path(__file__).parent / "fixtures" / "two_pages.pdf").read_bytes()
QUIZ_ID = r"[A-Za-z0-9_-]{8,}"


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)
    # The model makes one question per chunk, in order.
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
def qdrant(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    return store


@pytest.fixture
def client(qdrant: QdrantClient) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, who=ALICE, text: str = "Some study text.") -> dict:
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    chunk_id = response.json()["chunks"][0]["chunk_id"]
    return {"document_id": chunk_id.split(":")[0], "chunk_id": chunk_id}


def make_quiz(client: TestClient, document_ids: list[str], who=ALICE) -> dict:
    response = client.post("/quiz", json={"document_ids": document_ids, "count": None}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()


def grade(client, monkeypatch, question, chunk_id, quiz_id=None, score=1, answer="a", who=ALICE, **extra):
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda *args: GradeResult(score=score, feedback=f"fb{score}", missing_points=[f"m{score}"]),
    )
    body = {"question": question, "chunk_id": chunk_id, "answer": answer, **extra}
    if quiz_id is not None:
        body["quiz_id"] = quiz_id
    return client.post("/quiz/grade", json=body, auth=who)


def stored(client: TestClient, quiz_id: str, who=ALICE):
    return client.get(f"/quiz/{quiz_id}", auth=who)


def rows(tmp_path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(tmp_path / "study.db") as db:
        return db.execute(sql).fetchall()


# ------------------------------------------------ 24.11 a made quiz is stored


def test_quiz_returns_a_url_safe_quiz_id_next_to_the_questions(client) -> None:
    doc = upload(client)
    body = make_quiz(client, [doc["document_id"]])
    assert isinstance(body["quiz_id"], str)
    assert re.fullmatch(QUIZ_ID, body["quiz_id"])
    assert [q["chunk_id"] for q in body["questions"]] == [doc["chunk_id"]]


def test_each_quiz_gets_its_own_id(client) -> None:
    doc = upload(client)
    ids = {make_quiz(client, [doc["document_id"]])["quiz_id"] for _ in range(3)}
    assert len(ids) == 3


def test_the_one_source_quiz_route_also_returns_a_quiz_id(client) -> None:
    doc = upload(client)
    response = client.post(f"/documents/{doc['document_id']}/quiz", json={"count": 1}, auth=ALICE)
    assert response.status_code == 200, response.text
    quiz_id = response.json()["quiz_id"]
    assert re.fullmatch(QUIZ_ID, quiz_id)
    got = stored(client, quiz_id).json()
    assert got["document_ids"] == [doc["document_id"]]
    assert got["questions"][0]["question"] == response.json()["questions"][0]["question"]


def test_the_stored_quiz_holds_the_questions_that_were_sent(client) -> None:
    first, second = upload(client, text="Alpha study text."), upload(client, text="Beta study text.")
    made = make_quiz(client, [first["document_id"], second["document_id"]])
    got = stored(client, made["quiz_id"]).json()
    assert got["document_ids"] == [first["document_id"], second["document_id"]]
    assert len(got["questions"]) == 2
    for sent, kept in zip(made["questions"], got["questions"]):
        assert {key: kept[key] for key in sent} == sent


def test_quizzes_table_has_one_row_per_made_quiz(client, tmp_path) -> None:
    doc = upload(client)
    ids = [make_quiz(client, [doc["document_id"]])["quiz_id"] for _ in range(2)]
    stored_ids = [row[0] for row in rows(tmp_path, "SELECT id FROM quizzes")]
    assert sorted(stored_ids) == sorted(ids)
    columns = {row[1] for row in rows(tmp_path, "PRAGMA table_info(quizzes)")}
    assert {"id", "user_id", "created_at", "document_ids", "questions"} <= columns


def test_a_failed_quiz_stores_nothing(client, monkeypatch, tmp_path) -> None:
    doc = upload(client)
    monkeypatch.setattr("app.main.generate_quiz", lambda *args, **kwargs: None)
    response = client.post("/quiz", json={"document_ids": [doc["document_id"]], "count": None}, auth=ALICE)
    assert response.status_code == 502
    assert rows(tmp_path, "SELECT id FROM quizzes") == []


def test_a_refused_quiz_stores_nothing(client, tmp_path) -> None:
    response = client.post("/quiz", json={"document_ids": [], "count": 1}, auth=ALICE)
    assert response.status_code == 422
    assert rows(tmp_path, "SELECT id FROM quizzes") == []


# ------------------------------------------------ 24.12 grade links to the quiz


def test_a_graded_answer_stores_the_quiz_id(client, monkeypatch, tmp_path) -> None:
    doc = upload(client)
    made = make_quiz(client, [doc["document_id"]])
    question = made["questions"][0]["question"]
    response = grade(client, monkeypatch, question, doc["chunk_id"], made["quiz_id"], score=2)
    assert response.status_code == 200
    assert response.json() == {"score": 2, "feedback": "fb2", "missing_points": ["m2"]}
    assert rows(tmp_path, "SELECT quiz_id, question FROM attempts") == [(made["quiz_id"], question)]


def test_each_attempt_keeps_the_quiz_id_it_was_made_with(client, monkeypatch, tmp_path) -> None:
    doc = upload(client)
    one, two = make_quiz(client, [doc["document_id"]]), make_quiz(client, [doc["document_id"]])
    question = one["questions"][0]["question"]
    grade(client, monkeypatch, question, doc["chunk_id"], one["quiz_id"])
    grade(client, monkeypatch, question, doc["chunk_id"], two["quiz_id"])
    grade(client, monkeypatch, question, doc["chunk_id"], None)
    ids = [row[0] for row in rows(tmp_path, "SELECT quiz_id FROM attempts ORDER BY id")]
    assert ids == [one["quiz_id"], two["quiz_id"], None]


def test_grading_without_a_quiz_id_still_works(client, monkeypatch) -> None:
    # Guards old behaviour: the page before this change sends no quiz_id.
    doc = upload(client)
    response = grade(client, monkeypatch, "Q?", doc["chunk_id"])
    assert response.status_code == 200
    assert response.json()["score"] == 1
    [item] = client.get("/history", auth=ALICE).json()
    assert item["question"] == "Q?"


@pytest.mark.parametrize("quiz_id", ["no-such-quiz", "AAAAAAAAAAAAAAAA", "x"])
def test_an_unknown_quiz_id_is_404_and_saves_nothing(client, monkeypatch, tmp_path, quiz_id) -> None:
    doc = upload(client)
    response = grade(client, monkeypatch, "Q?", doc["chunk_id"], quiz_id)
    assert response.status_code == 404
    assert rows(tmp_path, "SELECT * FROM attempts") == []
    assert client.get("/history", auth=ALICE).json() == []


def test_another_users_quiz_id_is_404_and_saves_nothing(client, monkeypatch, tmp_path) -> None:
    alice_doc, bob_doc = upload(client, ALICE, "Alice text."), upload(client, BOB, "Bob text.")
    alice_quiz = make_quiz(client, [alice_doc["document_id"]], ALICE)
    response = grade(client, monkeypatch, "Q?", bob_doc["chunk_id"], alice_quiz["quiz_id"], who=BOB)
    assert response.status_code == 404
    assert rows(tmp_path, "SELECT * FROM attempts") == []
    # And the other way round.
    bob_quiz = make_quiz(client, [bob_doc["document_id"]], BOB)
    response = grade(client, monkeypatch, "Q?", alice_doc["chunk_id"], bob_quiz["quiz_id"], who=ALICE)
    assert response.status_code == 404
    assert rows(tmp_path, "SELECT * FROM attempts") == []


def test_a_failed_grade_saves_nothing_even_with_a_quiz_id(client, monkeypatch, tmp_path) -> None:
    doc = upload(client)
    made = make_quiz(client, [doc["document_id"]])
    monkeypatch.setattr("app.main.grade_answer", lambda *args: None)
    response = client.post(
        "/quiz/grade",
        json={"question": made["questions"][0]["question"], "chunk_id": doc["chunk_id"],
              "answer": "a", "quiz_id": made["quiz_id"]},
        auth=ALICE,
    )
    assert response.status_code == 502
    assert rows(tmp_path, "SELECT * FROM attempts") == []
    assert stored(client, made["quiz_id"]).json()["questions"][0]["result"] is None


# ------------------------------------------------ 24.13 GET /quiz/{quiz_id}


def test_get_quiz_has_the_agreed_shape(client) -> None:
    doc = upload(client)
    made = make_quiz(client, [doc["document_id"]])
    response = stored(client, made["quiz_id"])
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"quiz_id", "created_at", "document_ids", "questions"}
    assert body["quiz_id"] == made["quiz_id"]
    assert body["created_at"]
    assert body["document_ids"] == [doc["document_id"]]
    [question] = body["questions"]
    for field in ("question", "chunk_id", "document_id", "quote", "key_points", "page", "topic", "result"):
        assert field in question, field
    assert question["document_id"] == doc["document_id"]
    assert question["key_points"] == ["kp"]


def test_a_question_without_an_attempt_has_a_null_result(client) -> None:
    doc = upload(client)
    made = make_quiz(client, [doc["document_id"]])
    assert stored(client, made["quiz_id"]).json()["questions"][0]["result"] is None


def test_a_graded_question_shows_its_result(client, monkeypatch) -> None:
    doc = upload(client)
    made = make_quiz(client, [doc["document_id"]])
    question = made["questions"][0]["question"]
    grade(client, monkeypatch, question, doc["chunk_id"], made["quiz_id"], score=2, answer="my answer")
    result = stored(client, made["quiz_id"]).json()["questions"][0]["result"]
    assert result == {"answer": "my answer", "score": 2, "feedback": "fb2", "missing_points": ["m2"], "confidence": None}


def test_the_latest_of_two_attempts_is_the_result(client, monkeypatch) -> None:
    doc = upload(client)
    made = make_quiz(client, [doc["document_id"]])
    question = made["questions"][0]["question"]
    grade(client, monkeypatch, question, doc["chunk_id"], made["quiz_id"], score=0, answer="first")
    grade(client, monkeypatch, question, doc["chunk_id"], made["quiz_id"], score=1, answer="second")
    result = stored(client, made["quiz_id"]).json()["questions"][0]["result"]
    assert (result["answer"], result["score"], result["feedback"]) == ("second", 1, "fb1")
    grade(client, monkeypatch, question, doc["chunk_id"], made["quiz_id"], score=2, answer="third")
    result = stored(client, made["quiz_id"]).json()["questions"][0]["result"]
    assert (result["answer"], result["score"]) == ("third", 2)


def test_results_match_each_chunk_and_question_separately(client, monkeypatch) -> None:
    first, second = upload(client, text="Alpha study text."), upload(client, text="Beta study text.")
    made = make_quiz(client, [first["document_id"], second["document_id"]])
    q1, q2 = made["questions"]
    grade(client, monkeypatch, q2["question"], q2["chunk_id"], made["quiz_id"], score=2, answer="for second")
    questions = stored(client, made["quiz_id"]).json()["questions"]
    assert questions[0]["result"] is None
    assert questions[1]["result"]["answer"] == "for second"
    grade(client, monkeypatch, q1["question"], q1["chunk_id"], made["quiz_id"], score=0, answer="for first")
    questions = stored(client, made["quiz_id"]).json()["questions"]
    assert (questions[0]["result"]["answer"], questions[1]["result"]["answer"]) == ("for first", "for second")


def test_attempts_made_without_this_quiz_id_are_not_its_result(client, monkeypatch) -> None:
    doc = upload(client)
    one, two = make_quiz(client, [doc["document_id"]]), make_quiz(client, [doc["document_id"]])
    question = one["questions"][0]["question"]
    grade(client, monkeypatch, question, doc["chunk_id"], None, answer="no link")
    grade(client, monkeypatch, question, doc["chunk_id"], two["quiz_id"], answer="other quiz")
    assert stored(client, one["quiz_id"]).json()["questions"][0]["result"] is None
    assert stored(client, two["quiz_id"]).json()["questions"][0]["result"]["answer"] == "other quiz"


@pytest.mark.parametrize("quiz_id", ["no-such-quiz", "AAAAAAAAAAAAAAAA"])
def test_unknown_quiz_is_404(client, quiz_id) -> None:
    assert stored(client, quiz_id).status_code == 404


def test_another_users_quiz_is_404_with_the_same_answer_as_an_unknown_one(client) -> None:
    doc = upload(client, ALICE)
    made = make_quiz(client, [doc["document_id"]], ALICE)
    other = stored(client, made["quiz_id"], BOB)
    unknown = stored(client, "no-such-quiz", BOB)
    assert other.status_code == 404
    assert (other.status_code, other.json()) == (unknown.status_code, unknown.json())
    assert stored(client, made["quiz_id"], ALICE).status_code == 200


def test_bob_never_sees_alices_results(client, monkeypatch) -> None:
    alice_doc, bob_doc = upload(client, ALICE, "Alice text."), upload(client, BOB, "Bob text.")
    alice_quiz = make_quiz(client, [alice_doc["document_id"]], ALICE)
    bob_quiz = make_quiz(client, [bob_doc["document_id"]], BOB)
    grade(client, monkeypatch, alice_quiz["questions"][0]["question"], alice_doc["chunk_id"],
          alice_quiz["quiz_id"], answer="alice answer", who=ALICE)
    assert stored(client, bob_quiz["quiz_id"], BOB).json()["questions"][0]["result"] is None
    assert stored(client, alice_quiz["quiz_id"], ALICE).json()["questions"][0]["result"]["answer"] == "alice answer"


def test_get_quiz_needs_a_sign_in(client) -> None:
    assert client.get("/quiz/anything").status_code == 401


# ------------------------------------------------ 24.14 deleting a document deletes its quizzes


def test_deleting_a_document_deletes_the_quizzes_that_use_it(client, tmp_path) -> None:
    doc = upload(client)
    first, second = make_quiz(client, [doc["document_id"]]), make_quiz(client, [doc["document_id"]])
    assert client.delete(f"/documents/{doc['document_id']}", auth=ALICE).status_code == 204
    assert stored(client, first["quiz_id"]).status_code == 404
    assert stored(client, second["quiz_id"]).status_code == 404
    assert rows(tmp_path, "SELECT id FROM quizzes") == []


def test_a_quiz_over_two_documents_goes_when_either_is_deleted(client) -> None:
    first, second = upload(client, text="Alpha study text."), upload(client, text="Beta study text.")
    both = make_quiz(client, [first["document_id"], second["document_id"]])
    only_second = make_quiz(client, [second["document_id"]])
    client.delete(f"/documents/{first['document_id']}", auth=ALICE)
    assert stored(client, both["quiz_id"]).status_code == 404
    assert stored(client, only_second["quiz_id"]).status_code == 200


def test_quizzes_of_other_documents_and_users_stay(client) -> None:
    gone, kept = upload(client, text="Alpha study text."), upload(client, text="Beta study text.")
    bob_doc = upload(client, BOB, "Bob text.")
    kept_quiz = make_quiz(client, [kept["document_id"]])
    bob_quiz = make_quiz(client, [bob_doc["document_id"]], BOB)
    gone_quiz = make_quiz(client, [gone["document_id"]])
    client.delete(f"/documents/{gone['document_id']}", auth=ALICE)
    assert stored(client, gone_quiz["quiz_id"]).status_code == 404
    assert stored(client, kept_quiz["quiz_id"]).status_code == 200
    assert stored(client, bob_quiz["quiz_id"], BOB).status_code == 200


def test_a_refused_delete_by_another_user_keeps_the_quiz(client) -> None:
    doc = upload(client, ALICE)
    made = make_quiz(client, [doc["document_id"]])
    assert client.delete(f"/documents/{doc['document_id']}", auth=BOB).status_code == 404
    assert stored(client, made["quiz_id"]).status_code == 200


# ------------------------------------------------ 24.18 the PDF is cached by the browser


def upload_pdf(client: TestClient, name: str = "book.pdf") -> str:
    response = client.post("/documents", files={"file": (name, TWO_PAGES, "application/pdf")}, auth=ALICE)
    assert response.status_code == 200, response.text
    return response.json()["document_id"]


def test_pdf_file_has_a_private_cache_header(client) -> None:
    file = client.get(f"/documents/{upload_pdf(client)}/file", auth=ALICE)
    assert file.status_code == 200
    assert file.headers["cache-control"] == "private, max-age=3600"


def test_a_second_pdf_has_the_same_cache_header(client) -> None:
    for name in ("one.pdf", "two.pdf"):
        file = client.get(f"/documents/{upload_pdf(client, name)}/file", auth=ALICE)
        assert file.headers["cache-control"] == "private, max-age=3600"


def test_a_refused_pdf_request_is_not_cached(client) -> None:
    document_id = upload_pdf(client)
    refused = client.get(f"/documents/{document_id}/file", auth=BOB)
    assert refused.status_code == 404
    assert "max-age=3600" not in refused.headers.get("cache-control", "")
