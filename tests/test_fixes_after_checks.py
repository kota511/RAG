"""Tests for SPEC.md 24.18, 24.19, 24.49, 24.50 and 24.51 (fixes after the blind checks)."""
import csv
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
from benchmarks.answer_quality import agreement, label_sample, write_label_file

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)
TWO_PAGES = (Path(__file__).parent / "fixtures" / "two_pages.pdf").read_bytes()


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
            questions=[QuizQuestion(question=f"Q {s.text[:12]}?", chunk_id=s.chunk_id, key_points=["kp"])
                       for s in sources[:count]]
        ),
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    with TestClient(app) as test_client:
        yield test_client


def upload_pdf(client: TestClient, who=ALICE, name: str = "book.pdf") -> str:
    response = client.post("/documents", files={"file": (name, TWO_PAGES, "application/pdf")}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()["document_id"]


# ------------------------------------------------ 24.18 / 24.49 the PDF file: ETag and no-cache

CACHE = "private, no-cache"


def test_pdf_file_asks_the_server_each_time_and_has_an_etag(client) -> None:
    file = client.get(f"/documents/{upload_pdf(client)}/file", auth=ALICE)
    assert file.status_code == 200
    assert file.headers["cache-control"] == CACHE
    assert file.headers["etag"]
    assert file.content == TWO_PAGES


def test_a_second_pdf_has_the_same_cache_header_and_its_own_etag(client) -> None:
    first = client.get(f"/documents/{upload_pdf(client, name='one.pdf')}/file", auth=ALICE)
    second = client.get(f"/documents/{upload_pdf(client, name='two.pdf')}/file", auth=ALICE)
    assert first.headers["cache-control"] == second.headers["cache-control"] == CACHE
    assert first.headers["etag"] and second.headers["etag"]


def test_the_same_file_has_the_same_etag_on_every_request(client) -> None:
    url = f"/documents/{upload_pdf(client)}/file"
    first = client.get(url, auth=ALICE).headers["etag"]
    assert first
    assert client.get(url, auth=ALICE).headers["etag"] == first


def test_a_matching_if_none_match_gets_304_with_no_body(client) -> None:
    url = f"/documents/{upload_pdf(client)}/file"
    etag = client.get(url, auth=ALICE).headers["etag"]
    again = client.get(url, headers={"If-None-Match": etag}, auth=ALICE)
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["cache-control"] == CACHE


def test_a_wrong_if_none_match_gets_the_file(client) -> None:
    url = f"/documents/{upload_pdf(client)}/file"
    again = client.get(url, headers={"If-None-Match": '"not-the-etag"'}, auth=ALICE)
    assert again.status_code == 200
    assert again.content == TWO_PAGES
    assert again.headers["cache-control"] == CACHE


def test_signed_out_is_401_even_with_a_matching_if_none_match(client) -> None:
    url = f"/documents/{upload_pdf(client)}/file"
    etag = client.get(url, auth=ALICE).headers["etag"]
    assert client.get(url, headers={"If-None-Match": etag}).status_code == 401
    assert client.get(url).status_code == 401


def test_another_user_gets_404_even_with_a_matching_if_none_match(client) -> None:
    url = f"/documents/{upload_pdf(client)}/file"
    etag = client.get(url, auth=ALICE).headers["etag"]
    assert client.get(url, headers={"If-None-Match": etag}, auth=BOB).status_code == 404
    assert client.get(url, auth=BOB).status_code == 404


def test_a_deleted_source_gets_404_even_with_a_matching_if_none_match(client) -> None:
    document_id = upload_pdf(client)
    url = f"/documents/{document_id}/file"
    etag = client.get(url, auth=ALICE).headers["etag"]
    assert client.delete(f"/documents/{document_id}", auth=ALICE).status_code == 204
    assert client.get(url, headers={"If-None-Match": etag}, auth=ALICE).status_code == 404


# ------------------------------------------------ 24.19 exact-only words


@pytest.mark.parametrize("title", [
    "References and pointers", "Index structures", "Contents of a cell", "Cover letters",
    "Bibliography of Python", "Indexing strategies", "Covering indexes", "Index: Notes",
    "Contents to the Second Edition",
])
def test_a_real_topic_that_starts_with_an_exact_only_word_stays(title: str) -> None:
    assert study_topics(["Plants", title], "book.pdf") == ["Plants", title]


@pytest.mark.parametrize("title", [
    "References", "7. References", "INDEX.", "Index", "Contents", "Cover", "Bibliography",
    "(Contents)", "12 - Index", "Front matter", "Preface to the second edition", "Table of Contents",
    "About the Author", "Praise for the book",
])
def test_exact_and_prefix_titles_are_still_dropped(title: str) -> None:
    assert study_topics(["Plants", title], "book.pdf") == ["Plants"]


# ------------------------------------------------ 24.50 label file


def judged(correct: int, wrong: int) -> list[dict]:
    def make(name: str, verdict: bool) -> dict:
        return {"question_id": name, "question": f"Q {name}?", "gold_answers": ["g"], "answer": "a",
                "answerable": True, "refused": False, "judge_correct": verdict}

    return [make(f"c{i}", True) for i in range(correct)] + [make(f"w{i}", False) for i in range(wrong)]


@pytest.mark.parametrize("seed", [0, 1, 2, 3, 7])
def test_the_place_of_a_row_says_nothing_about_the_verdict(seed: int) -> None:
    sample = label_sample(judged(40, 40), count=60, seed=seed)
    kinds = [r["judge_correct"] for r in sample]
    assert len(sample) == 60
    assert kinds.count(True) == kinds.count(False) == 30  # half and half still holds
    changes = sum(a != b for a, b in zip(kinds, kinds[1:]))
    assert changes > 1, "all of one kind, then all of the other"
    assert kinds[:30] not in ([True] * 30, [False] * 30)


def test_the_same_seed_gives_the_same_order_and_another_seed_another_order() -> None:
    rows = judged(40, 40)
    first = [r["question_id"] for r in label_sample(rows, count=60, seed=4)]
    assert [r["question_id"] for r in label_sample(rows, count=60, seed=4)] == first
    orders = {tuple(r["question_id"] for r in label_sample(rows, count=60, seed=s)) for s in range(5)}
    assert len(orders) > 1


@pytest.mark.parametrize("mark", ["yes", "Y", "2", "true", "no", "x"])
def test_agreement_refuses_a_mark_that_is_not_1_or_0(mark: str) -> None:
    rows = judged(2, 1)
    with pytest.raises(ValueError, match="w0"):
        agreement(rows, {"c0": "1", "c1": "1", "w0": mark})


def test_agreement_still_accepts_1_0_trimmed_and_blank_and_missing() -> None:
    rows = judged(2, 2)  # c0 c1 judged True, w0 w1 judged False
    got = agreement(rows, {"c0": " 1 ", "c1": "", "w0": "0", "w1": "1"})  # c1 blank; w1 disagrees
    assert (got["n"], got["agree"]) == (3, 2)
    assert agreement(rows, {"c0": "1"})["n"] == 1  # the other ids are missing


def read_labels(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_a_marked_label_file_is_not_overwritten(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    marked = "question_id,question,gold_answers,answer,human_correct\r\nc0,Q,g,a,1\r\nw0,Q,g,a,\r\n"
    path.write_text(marked, encoding="utf-8", newline="")
    assert write_label_file(judged(5, 5), path) is False
    assert path.read_bytes() == marked.encode("utf-8")


def test_an_unmarked_or_missing_label_file_is_written(tmp_path: Path) -> None:
    path = tmp_path / "labels.csv"
    assert write_label_file(judged(1, 1), path) is True  # no file yet
    assert write_label_file(judged(2, 2), path) is True  # a file with only blank marks
    assert [r["question_id"] for r in read_labels(path)] == ["c0", "c1", "w0", "w1"]
    path.write_text("question_id,question,gold_answers,answer,human_correct\r\nq,Q,g,a,  \r\n", encoding="utf-8")
    assert write_label_file(judged(1, 1), path) is True  # a mark of spaces does not count
    assert [r["question_id"] for r in read_labels(path)] == ["c0", "w0"]


# ------------------------------------------------ 24.51 a quiz deleted while grading


def count_attempts(tmp_path: Path) -> int:
    with sqlite3.connect(tmp_path / "study.db") as db:
        return db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]


def made_quiz(client: TestClient) -> tuple[dict, str]:
    chunk_id = client.post("/documents", files={"file": ("n.txt", "Some study text.", "text/plain")},
                           auth=ALICE).json()["chunks"][0]["chunk_id"]
    quiz = client.post("/quiz", json={"document_ids": [chunk_id.split(":")[0]], "count": None}, auth=ALICE)
    assert quiz.status_code == 200, quiz.text
    return quiz.json(), chunk_id


def test_a_quiz_deleted_during_grading_gives_404_and_saves_nothing(client, monkeypatch, tmp_path) -> None:
    quiz, chunk_id = made_quiz(client)

    def grader_that_loses_the_quiz(*args) -> GradeResult:
        with sqlite3.connect(tmp_path / "study.db") as db:  # the chunk stays; only the quiz goes
            db.execute("DELETE FROM quizzes")
        return GradeResult(score=2, feedback="fb", missing_points=[])

    monkeypatch.setattr("app.main.grade_answer", grader_that_loses_the_quiz)
    response = client.post("/quiz/grade", auth=ALICE, json={
        "question": quiz["questions"][0]["question"], "chunk_id": chunk_id, "answer": "a",
        "quiz_id": quiz["quiz_id"]})
    assert response.status_code == 404
    assert count_attempts(tmp_path) == 0


def test_a_quiz_that_stays_is_still_graded_and_saved(client, monkeypatch, tmp_path) -> None:
    quiz, chunk_id = made_quiz(client)
    monkeypatch.setattr("app.main.grade_answer",
                        lambda *args: GradeResult(score=2, feedback="fb", missing_points=[]))
    response = client.post("/quiz/grade", auth=ALICE, json={
        "question": quiz["questions"][0]["question"], "chunk_id": chunk_id, "answer": "a",
        "quiz_id": quiz["quiz_id"]})
    assert response.status_code == 200
    assert count_attempts(tmp_path) == 1
