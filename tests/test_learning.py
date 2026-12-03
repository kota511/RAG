from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.quiz import GradeResult
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
AUTH = ("user", PASSWORD)

FIRST_SENTENCE = ("alpha " * 100).strip() + "."
SECOND_SENTENCE = ("beta " * 120).strip() + "."
TWO_CHUNK_TEXT = f"{FIRST_SENTENCE} {SECOND_SENTENCE}"


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


class FakeGrader:
    """Returns the queued results one by one; None means a failed grade."""

    def __init__(self) -> None:
        self.queue: list[GradeResult | None] = []
        self.calls = 0

    def push(self, score: int, feedback: str = "fb") -> None:
        self.queue.append(GradeResult(score=score, feedback=feedback, missing_points=[]))

    def __call__(self, question: str, source_text: str, answer: str):
        self.calls += 1
        return self.queue.pop(0)


@pytest.fixture
def grader(monkeypatch: pytest.MonkeyPatch) -> FakeGrader:
    fake = FakeGrader()
    monkeypatch.setattr("app.main.grade_answer", fake)
    return fake


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, name: str, text: str) -> dict:
    response = client.post(
        "/documents", files={"file": (name, text, "text/plain")}, auth=AUTH
    )
    assert response.status_code == 200
    return response.json()


def grade(client: TestClient, question: str, chunk_id: str, answer: str = "my answer"):
    return client.post(
        "/quiz/grade",
        json={"question": question, "chunk_id": chunk_id, "answer": answer},
        auth=AUTH,
    )


def review(client: TestClient, **params) -> list[dict]:
    response = client.get("/review", params=params, auth=AUTH)
    assert response.status_code == 200
    return response.json()


def progress(client: TestClient) -> list[dict]:
    response = client.get("/progress", auth=AUTH)
    assert response.status_code == 200
    return response.json()


def parse_utc(value: str) -> datetime:
    assert value.endswith("Z") or value.endswith("+00:00")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    assert parsed.utcoffset() == timedelta(0)
    return parsed


def one_chunk_doc(client: TestClient, name: str = "a.txt", text: str = "hello world"):
    document = upload(client, name, text)
    return document, document["chunks"][0]["chunk_id"]


# ------------------------------------------------------------ 12.1 saving


def test_graded_answer_is_saved_and_shows_in_review(
    client: TestClient, grader: FakeGrader
) -> None:
    document, chunk_id = one_chunk_doc(client)
    grader.push(1, "needs more")

    assert grade(client, "What is it?", chunk_id, "a guess").status_code == 200

    items = review(client)
    assert len(items) == 1
    item = items[0]
    assert item["question"] == "What is it?"
    assert item["chunk_id"] == chunk_id
    assert item["document_id"] == document["document_id"]
    assert item["score"] == 1
    assert item["answer"] == "a guess"
    assert item["feedback"] == "needs more"
    assert item["attempt_count"] == 1
    attempted = parse_utc(item["attempted_at"])
    assert abs(datetime.now(timezone.utc) - attempted) < timedelta(minutes=5)


def test_graded_answer_is_saved_in_progress(
    client: TestClient, grader: FakeGrader
) -> None:
    document, chunk_id = one_chunk_doc(client)
    grader.push(2)

    grade(client, "Q?", chunk_id)

    items = progress(client)
    assert len(items) == 1
    assert items[0]["document_id"] == document["document_id"]
    assert items[0]["attempt_count"] == 1
    assert items[0]["average_score"] == 2.0
    parse_utc(items[0]["latest_attempt_at"])


def test_each_grade_call_saves_one_attempt(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    for score in (0, 0, 1):
        grader.push(score)
        grade(client, "Q?", chunk_id)

    assert progress(client)[0]["attempt_count"] == 3
    assert review(client)[0]["attempt_count"] == 3


def test_unknown_chunk_saves_nothing(client: TestClient, grader: FakeGrader) -> None:
    one_chunk_doc(client)
    grader.push(0)

    response = grade(client, "Q?", "no-such-chunk")

    assert response.status_code == 404
    assert review(client) == []
    assert progress(client) == []


def test_grader_failure_saves_nothing(client: TestClient, grader: FakeGrader) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.queue.append(None)

    response = grade(client, "Q?", chunk_id)

    assert response.status_code == 502
    assert review(client) == []
    assert progress(client) == []


@pytest.mark.parametrize(
    "body",
    [
        {"question": "", "answer": "x"},
        {"question": "Q?", "answer": ""},
        {"question": "", "answer": ""},
        {"question": "Q?", "answer": "x" * 4001},  # longer than MAX_INPUT_CHARS
    ],
)
def test_invalid_request_saves_nothing(
    client: TestClient, grader: FakeGrader, body: dict
) -> None:
    _, chunk_id = one_chunk_doc(client)
    body = {**body, "chunk_id": chunk_id}
    grader.push(0)

    response = client.post("/quiz/grade", json=body, auth=AUTH)

    assert response.status_code == 422
    assert review(client) == []
    assert progress(client) == []


@pytest.mark.parametrize("auth", [None, ("user", "wrong")])
def test_unauthenticated_grade_saves_nothing(
    client: TestClient, grader: FakeGrader, auth
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(0)

    response = client.post(
        "/quiz/grade",
        json={"question": "Q?", "chunk_id": chunk_id, "answer": "x"},
        auth=auth,
    )

    assert response.status_code == 401
    assert review(client) == []
    assert progress(client) == []


def test_failure_after_success_keeps_only_the_success(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(1)
    grade(client, "Q?", chunk_id)
    grader.queue.append(None)
    assert grade(client, "Q?", chunk_id).status_code == 502
    assert grade(client, "", chunk_id).status_code == 422
    assert grade(client, "Q?", "no-such-chunk").status_code == 404

    assert review(client)[0]["attempt_count"] == 1
    assert progress(client)[0]["attempt_count"] == 1


# --------------------------------------------------------------- 12.2 SQLite


def test_database_file_exists_after_grade(
    client: TestClient, grader: FakeGrader, tmp_path: Path
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(1)

    grade(client, "Q?", chunk_id)

    assert (tmp_path / "study.db").is_file()


@contextmanager
def running_app(monkeypatch: pytest.MonkeyPatch, qdrant_path: Path):
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(path=str(qdrant_path)))
    with TestClient(app) as run:
        yield run


def test_attempts_survive_restart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, grader: FakeGrader
) -> None:
    qdrant_path = tmp_path / "qdrant"
    with running_app(monkeypatch, qdrant_path) as first:
        document_a, chunk_a = one_chunk_doc(first, "a.txt", "alpha text")
        document_b, chunk_b = one_chunk_doc(first, "b.txt", "beta text")
        for question, chunk, score in [
            ("Q1?", chunk_a, 0),
            ("Q2?", chunk_b, 1),
            ("Q1?", chunk_a, 1),
        ]:
            grader.push(score, f"fb-{question}-{score}")
            grade(first, question, chunk)
        review_before = review(first)
        progress_before = progress(first)

    assert len(review_before) == 2
    assert len(progress_before) == 2

    with running_app(monkeypatch, qdrant_path) as second:
        assert review(second) == review_before
        assert progress(second) == progress_before
        grader.push(2)
        grade(second, "Q2?", chunk_b)
        assert [item["question"] for item in review(second)] == ["Q1?"]
        counts = {p["document_id"]: p["attempt_count"] for p in progress(second)}
        assert counts == {document_a["document_id"]: 2, document_b["document_id"]: 2}


# ------------------------------------------------------------ 12.3 review


def test_review_empty_when_nothing_graded(client: TestClient) -> None:
    assert review(client) == []


def test_score_two_is_not_listed(client: TestClient, grader: FakeGrader) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(2)

    grade(client, "Q?", chunk_id)

    assert review(client) == []


@pytest.mark.parametrize("score", [0, 1])
def test_scores_below_two_are_listed(
    client: TestClient, grader: FakeGrader, score: int
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(score)

    grade(client, "Q?", chunk_id)

    assert [item["score"] for item in review(client)] == [score]


def test_latest_attempt_wins_when_it_improves(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    for score in (0, 2):
        grader.push(score)
        grade(client, "Q?", chunk_id)

    assert review(client) == []


def test_latest_attempt_wins_when_it_gets_worse(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(2, "first feedback")
    grade(client, "Q?", chunk_id, "first answer")
    grader.push(1, "second feedback")
    grade(client, "Q?", chunk_id, "second answer")

    items = review(client)

    assert len(items) == 1
    assert items[0]["score"] == 1
    assert items[0]["answer"] == "second answer"
    assert items[0]["feedback"] == "second feedback"
    assert items[0]["attempt_count"] == 2


def test_same_text_on_different_chunks_is_different_question(
    client: TestClient, grader: FakeGrader
) -> None:
    document = upload(client, "two.txt", TWO_CHUNK_TEXT)
    chunk_one = document["chunks"][0]["chunk_id"]
    chunk_two = document["chunks"][1]["chunk_id"]
    assert chunk_one != chunk_two
    grader.push(0)
    grade(client, "Same?", chunk_one)
    grader.push(1)
    grade(client, "Same?", chunk_two)

    items = review(client)

    assert [(i["chunk_id"], i["score"], i["attempt_count"]) for i in items] == [
        (chunk_one, 0, 1),
        (chunk_two, 1, 1),
    ]


def test_different_text_on_same_chunk_is_different_question(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(1)
    grade(client, "First?", chunk_id)
    grader.push(0)
    grade(client, "Second?", chunk_id)

    items = review(client)

    assert [(i["question"], i["score"], i["attempt_count"]) for i in items] == [
        ("First?", 1, 1),
        ("Second?", 0, 1),
    ]


def test_improving_one_question_does_not_hide_another(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    for question, score in [("A?", 0), ("B?", 0), ("A?", 2)]:
        grader.push(score)
        grade(client, question, chunk_id)

    assert [i["question"] for i in review(client)] == ["B?"]


def test_oldest_first_by_latest_attempt(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    for question, score in [("Q1?", 0), ("Q2?", 0), ("Q1?", 1)]:
        grader.push(score)
        grade(client, question, chunk_id)

    items = review(client)

    assert [i["question"] for i in items] == ["Q2?", "Q1?"]
    assert [i["attempt_count"] for i in items] == [1, 2]
    times = [parse_utc(i["attempted_at"]) for i in items]
    assert times[0] <= times[1]


def test_oldest_first_across_several_questions(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    sequence = [("A?", 0), ("B?", 1), ("C?", 0), ("D?", 1), ("B?", 0), ("A?", 1)]
    for question, score in sequence:
        grader.push(score)
        grade(client, question, chunk_id)

    # latest attempt order: C (3rd), D (4th), B (5th), A (6th)
    assert [i["question"] for i in review(client)] == ["C?", "D?", "B?", "A?"]


def test_limit_cuts_the_list_keeping_oldest(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    for number in range(1, 6):
        grader.push(0)
        grade(client, f"Q{number}?", chunk_id)

    assert [i["question"] for i in review(client, limit=2)] == ["Q1?", "Q2?"]
    assert [i["question"] for i in review(client, limit=1)] == ["Q1?"]
    assert len(review(client, limit=5)) == 5
    assert len(review(client, limit=100)) == 5


def test_default_limit_is_20(client: TestClient, grader: FakeGrader) -> None:
    _, chunk_id = one_chunk_doc(client)
    for number in range(1, 26):
        grader.push(0)
        grade(client, f"Q{number:02d}?", chunk_id)

    items = review(client)

    assert len(items) == 20
    assert items[0]["question"] == "Q01?"
    assert items[-1]["question"] == "Q20?"


@pytest.mark.parametrize("limit", ["0", "101", "-1", "abc", "1.5", ""])
def test_bad_limit_returns_422(client: TestClient, limit: str) -> None:
    response = client.get("/review", params={"limit": limit}, auth=AUTH)

    assert response.status_code == 422


def test_review_item_has_the_listed_keys(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(0)
    grade(client, "Q?", chunk_id)

    assert set(review(client)[0]) >= {
        "question",
        "chunk_id",
        "document_id",
        "score",
        "answer",
        "feedback",
        "attempted_at",
        "attempt_count",
    }


# ----------------------------------------------------------- 12.4 progress


def test_progress_empty_when_nothing_graded(client: TestClient) -> None:
    assert progress(client) == []


def test_progress_two_documents(client: TestClient, grader: FakeGrader) -> None:
    doc_a, chunk_a = one_chunk_doc(client, "first.txt", "alpha text")
    doc_b, chunk_b = one_chunk_doc(client, "second.txt", "beta text")
    for chunk, score in [
        (chunk_a, 0),
        (chunk_b, 2),
        (chunk_a, 1),
        (chunk_b, 1),
        (chunk_a, 2),
    ]:
        grader.push(score)
        grade(client, "Q?", chunk)

    items = {item["document_id"]: item for item in progress(client)}

    assert len(items) == 2
    # first.txt: scores 0, 1, 2 -> 3 attempts, average 1.0
    assert items[doc_a["document_id"]]["filename"] == "first.txt"
    assert items[doc_a["document_id"]]["attempt_count"] == 3
    assert items[doc_a["document_id"]]["average_score"] == pytest.approx(1.0)
    # second.txt: scores 2, 1 -> 2 attempts, average 1.5
    assert items[doc_b["document_id"]]["filename"] == "second.txt"
    assert items[doc_b["document_id"]]["attempt_count"] == 2
    assert items[doc_b["document_id"]]["average_score"] == pytest.approx(1.5)


def test_progress_counts_every_attempt_not_distinct_questions(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    for score in (0, 0, 0, 2):
        grader.push(score)
        grade(client, "Q?", chunk_id)

    item = progress(client)[0]

    assert item["attempt_count"] == 4
    assert item["average_score"] == pytest.approx(0.5)


def test_progress_sums_chunks_of_one_document(
    client: TestClient, grader: FakeGrader
) -> None:
    document = upload(client, "two.txt", TWO_CHUNK_TEXT)
    for chunk, score in zip(document["chunks"], (2, 1)):
        grader.push(score)
        grade(client, "Q?", chunk["chunk_id"])

    items = progress(client)

    assert len(items) == 1
    assert items[0]["attempt_count"] == 2
    assert items[0]["average_score"] == pytest.approx(1.5)


def test_document_without_attempts_is_not_listed(
    client: TestClient, grader: FakeGrader
) -> None:
    doc_a, chunk_a = one_chunk_doc(client, "graded.txt", "alpha text")
    one_chunk_doc(client, "untouched.txt", "beta text")
    grader.push(1)
    grade(client, "Q?", chunk_a)

    items = progress(client)

    assert [i["document_id"] for i in items] == [doc_a["document_id"]]


def test_progress_latest_attempt_time(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(0)
    grade(client, "Q1?", chunk_id)
    grader.push(1)
    grade(client, "Q2?", chunk_id)

    latest = parse_utc(progress(client)[0]["latest_attempt_at"])
    review_times = [parse_utc(i["attempted_at"]) for i in review(client)]

    assert latest == max(review_times)


# ------------------------------------------------------------ 12.5 delete


def test_delete_removes_attempts_of_that_document_only(
    client: TestClient, grader: FakeGrader
) -> None:
    doc_a, chunk_a = one_chunk_doc(client, "a.txt", "alpha text")
    doc_b, chunk_b = one_chunk_doc(client, "b.txt", "beta text")
    for question, chunk, score in [
        ("QA?", chunk_a, 0),
        ("QB?", chunk_b, 1),
        ("QA2?", chunk_a, 1),
    ]:
        grader.push(score)
        grade(client, question, chunk)

    response = client.delete(f"/documents/{doc_a['document_id']}", auth=AUTH)

    assert response.status_code == 204
    assert [i["question"] for i in review(client)] == ["QB?"]
    remaining = progress(client)
    assert [p["document_id"] for p in remaining] == [doc_b["document_id"]]
    assert remaining[0]["attempt_count"] == 1
    assert remaining[0]["average_score"] == pytest.approx(1.0)


def test_delete_of_last_document_empties_both_lists(
    client: TestClient, grader: FakeGrader
) -> None:
    document, chunk_id = one_chunk_doc(client)
    grader.push(0)
    grade(client, "Q?", chunk_id)

    client.delete(f"/documents/{document['document_id']}", auth=AUTH)

    assert review(client) == []
    assert progress(client) == []


def test_delete_of_unknown_document_keeps_attempts(
    client: TestClient, grader: FakeGrader
) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(0)
    grade(client, "Q?", chunk_id)

    assert client.delete("/documents/nonexistent", auth=AUTH).status_code == 404

    assert len(review(client)) == 1
    assert progress(client)[0]["attempt_count"] == 1


def test_deleted_attempts_stay_gone_after_restart(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, grader: FakeGrader
) -> None:
    qdrant_path = tmp_path / "qdrant"
    with running_app(monkeypatch, qdrant_path) as first:
        doc_a, chunk_a = one_chunk_doc(first, "a.txt", "alpha text")
        _, chunk_b = one_chunk_doc(first, "b.txt", "beta text")
        grader.push(0)
        grade(first, "QA?", chunk_a)
        grader.push(0)
        grade(first, "QB?", chunk_b)
        first.delete(f"/documents/{doc_a['document_id']}", auth=AUTH)

    with running_app(monkeypatch, qdrant_path) as second:
        assert [i["question"] for i in review(second)] == ["QB?"]
        assert len(progress(second)) == 1


# -------------------------------------------------------------------- auth


@pytest.mark.parametrize("path", ["/review", "/progress"])
@pytest.mark.parametrize("auth", [None, ("user", "wrong")])
def test_new_endpoints_need_password(client: TestClient, path: str, auth) -> None:
    response = client.get(path, auth=auth)

    assert response.status_code == 401
    assert response.headers["www-authenticate"].startswith("Basic")


def test_long_answer_up_to_the_limit_is_graded(client: TestClient, grader: FakeGrader) -> None:
    _, chunk_id = one_chunk_doc(client)
    grader.push(2)

    body = {"question": "Q?", "chunk_id": chunk_id, "answer": "x" * 4000}
    assert client.post("/quiz/grade", json=body, auth=AUTH).status_code == 200
