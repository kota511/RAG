from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.answers import AnswerSource
from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
from app.vector_store import EMBEDDING_SIZE

client = TestClient(app)
AUTH = ("user", "test-password")


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def reset_application_state(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[QdrantClient]:
    monkeypatch.setenv("APP_PASSWORD", "test-password")
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)
    test_qdrant_client = QdrantClient(":memory:")
    monkeypatch.setattr("app.main.qdrant_client", test_qdrant_client)

    with client:
        yield test_qdrant_client



def long_text(topic: str) -> str:
    # 80 sentences of about 50 characters: about 4,000 characters,
    # so the document has at least 4 chunks.
    return " ".join(
        f"Sentence number {number} is about the topic {topic} here."
        for number in range(80)
    )


def upload(text: str, name: str = "notes.txt") -> dict[str, Any]:
    response = client.post(
        "/documents",
        files={"file": (name, text, "text/plain")},
        auth=AUTH,
    )
    assert response.status_code == 200
    return response.json()


class QuizRecorder:
    def __init__(self, result: GeneratedQuiz | None) -> None:
        self.result = result
        self.calls: list[tuple[list[AnswerSource], int]] = []

    def __call__(
        self, sources: list[AnswerSource], count: int, depth: str = "mixed"
    ) -> GeneratedQuiz | None:
        self.calls.append((sources, count))
        return self.result


class GradeRecorder:
    def __init__(self, result: GradeResult | None) -> None:
        self.result = result
        self.calls: list[tuple[str, str, str]] = []
        self.key_points: list[list[str]] = []

    def __call__(
        self, question: str, source_text: str, answer: str, key_points: list[str]
    ) -> GradeResult | None:
        self.calls.append((question, source_text, answer))
        self.key_points.append(key_points)
        return self.result


def install_generator(
    monkeypatch: pytest.MonkeyPatch, result: GeneratedQuiz | None
) -> QuizRecorder:
    recorder = QuizRecorder(result)
    monkeypatch.setattr("app.main.generate_quiz", recorder)
    return recorder


def install_grader(
    monkeypatch: pytest.MonkeyPatch, result: GradeResult | None
) -> GradeRecorder:
    recorder = GradeRecorder(result)
    monkeypatch.setattr("app.main.grade_answer", recorder)
    return recorder


def make_quiz(chunk_ids: list[str]) -> GeneratedQuiz:
    return GeneratedQuiz(
        questions=[
            QuizQuestion(question=f"Question {index}?", chunk_id=chunk_id)
            for index, chunk_id in enumerate(chunk_ids)
        ]
    )


def post_quiz(document_id: str, body: dict[str, Any]) -> Any:
    return client.post(f"/documents/{document_id}/quiz", json=body, auth=AUTH)


# Criterion 5.1: quiz questions tied to chunks of the document.


# Quiz items also carry a checked quote, the page and the topic (SPEC 18).
NO_QUOTE = {"quote": None, "key_points": [], "page": None, "topic": "Whole source"}


def test_quiz_returns_generated_questions_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    chunk_ids = [chunk["chunk_id"] for chunk in document["chunks"]]
    assert len(chunk_ids) >= 3
    quiz = make_quiz([chunk_ids[2], chunk_ids[0], chunk_ids[1]])
    install_generator(monkeypatch, quiz)

    response = post_quiz(document["document_id"], {"count": 3})

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"quiz_id", "questions"}
    assert isinstance(body["quiz_id"], str) and body["quiz_id"]
    assert body["questions"] == [
        {"question": "Question 0?", "chunk_id": chunk_ids[2], "document_id": document["document_id"], **NO_QUOTE},
        {"question": "Question 1?", "chunk_id": chunk_ids[0], "document_id": document["document_id"], **NO_QUOTE},
        {"question": "Question 2?", "chunk_id": chunk_ids[1], "document_id": document["document_id"], **NO_QUOTE},
    ]


def test_quiz_gives_generator_all_chunks_and_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    chunks = document["chunks"]
    recorder = install_generator(
        monkeypatch, make_quiz([chunks[0]["chunk_id"]] * 2)
    )

    response = post_quiz(document["document_id"], {"count": 2})

    assert response.status_code == 200
    assert len(recorder.calls) == 1
    sources, count = recorder.calls[0]
    assert count == 2
    assert [(s.chunk_id, s.text) for s in sources] == [
        (chunk["chunk_id"], chunk["text"]) for chunk in chunks
    ]


def test_quiz_gives_generator_only_chunks_of_this_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = upload(long_text("alpha"), "a.txt")
    second = upload(long_text("beta"), "b.txt")
    recorder = install_generator(
        monkeypatch, make_quiz([second["chunks"][0]["chunk_id"]])
    )

    response = post_quiz(second["document_id"], {"count": 1})

    assert response.status_code == 200
    sources, _ = recorder.calls[0]
    given_ids = {source.chunk_id for source in sources}
    assert given_ids == {chunk["chunk_id"] for chunk in second["chunks"]}
    assert given_ids.isdisjoint(
        chunk["chunk_id"] for chunk in first["chunks"]
    )
    assert all("beta" in source.text for source in sources)
    assert not any("alpha" in source.text for source in sources)


@pytest.mark.parametrize("count", [1, 5, 10])
def test_quiz_accepts_counts_in_range(
    monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    document = upload(long_text("alpha"))
    chunk_id = document["chunks"][0]["chunk_id"]
    recorder = install_generator(monkeypatch, make_quiz([chunk_id] * count))

    response = post_quiz(document["document_id"], {"count": count})

    assert response.status_code == 200
    assert len(response.json()["questions"]) == count
    assert recorder.calls[0][1] == count


@pytest.mark.parametrize(
    "body",
    [
        {"count": 0},
        {"count": 31},  # the limit was 10 until SPEC 20 raised it to 30
        {"count": -1},
        {},
        {"count": "three"},
        {"count": 2.5},
    ],
)
def test_quiz_rejects_invalid_count(
    monkeypatch: pytest.MonkeyPatch, body: dict[str, Any]
) -> None:
    document = upload(long_text("alpha"))
    recorder = install_generator(
        monkeypatch, make_quiz([document["chunks"][0]["chunk_id"]])
    )

    response = post_quiz(document["document_id"], body)

    assert response.status_code == 422
    assert recorder.calls == []


def test_quiz_returns_502_when_generator_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    install_generator(monkeypatch, None)

    response = post_quiz(document["document_id"], {"count": 2})

    assert response.status_code == 502


def test_quiz_returns_502_for_unknown_chunk_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    good = document["chunks"][0]["chunk_id"]
    install_generator(monkeypatch, make_quiz([good, "not-a-real-chunk"]))

    response = post_quiz(document["document_id"], {"count": 2})

    assert response.status_code == 502


def test_quiz_returns_502_for_chunk_id_of_another_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = upload(long_text("alpha"), "a.txt")
    second = upload(long_text("beta"), "b.txt")
    other_chunk = second["chunks"][0]["chunk_id"]
    own_chunk = first["chunks"][0]["chunk_id"]
    install_generator(monkeypatch, make_quiz([own_chunk, other_chunk]))

    response = post_quiz(first["document_id"], {"count": 2})

    assert response.status_code == 502


@pytest.mark.parametrize("returned,asked", [(2, 3), (4, 3), (0, 1)])
def test_quiz_returns_502_when_question_count_is_wrong(
    monkeypatch: pytest.MonkeyPatch, returned: int, asked: int
) -> None:
    document = upload(long_text("alpha"))
    chunk_id = document["chunks"][0]["chunk_id"]
    install_generator(monkeypatch, make_quiz([chunk_id] * returned))

    response = post_quiz(document["document_id"], {"count": asked})

    assert response.status_code == 502


# Criterion 5.2: unknown document.


@pytest.mark.parametrize(
    "document_id", ["missing", "00000000-0000-0000-0000-000000000000"]
)
def test_quiz_returns_404_for_unknown_document(
    monkeypatch: pytest.MonkeyPatch, document_id: str
) -> None:
    upload(long_text("alpha"))
    recorder = install_generator(monkeypatch, make_quiz(["x"]))

    response = post_quiz(document_id, {"count": 1})

    assert response.status_code == 404
    assert recorder.calls == []


def test_quiz_requires_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    document = upload(long_text("alpha"))
    recorder = install_generator(
        monkeypatch, make_quiz([document["chunks"][0]["chunk_id"]])
    )

    response = client.post(
        f"/documents/{document['document_id']}/quiz", json={"count": 1}
    )

    assert response.status_code == 401
    assert recorder.calls == []


# Criterion 6.1: grading against the source chunk.

GRADE = GradeResult(
    score=1,
    feedback="Partly right.",
    missing_points=["The date", "The place"],
)


def post_grade(body: dict[str, Any]) -> Any:
    return client.post("/quiz/grade", json=body, auth=AUTH)


def test_grade_uses_stored_chunk_text_and_returns_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    chunk = document["chunks"][1]
    recorder = install_grader(monkeypatch, GRADE)

    response = post_grade(
        {
            "question": "What is it about?",
            "chunk_id": chunk["chunk_id"],
            "answer": "It is about alpha.",
        }
    )

    assert response.status_code == 200
    assert response.json() == {
        "score": 1,
        "feedback": "Partly right.",
        "missing_points": ["The date", "The place"],
    }
    assert recorder.calls == [
        ("What is it about?", chunk["text"], "It is about alpha.")
    ]


def test_grade_ignores_source_text_sent_in_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    chunk = document["chunks"][0]
    recorder = install_grader(monkeypatch, GRADE)

    response = post_grade(
        {
            "question": "Q?",
            "chunk_id": chunk["chunk_id"],
            "answer": "A",
            "source_text": "FAKE SOURCE FROM THE CLIENT",
        }
    )

    assert response.status_code == 200
    assert recorder.calls[0][1] == chunk["text"]


@pytest.mark.parametrize(
    "result",
    [
        GradeResult(score=0, feedback="Wrong.", missing_points=["All of it"]),
        GradeResult(score=2, feedback="Perfect.", missing_points=[]),
    ],
)
def test_grade_returns_each_score_unchanged(
    monkeypatch: pytest.MonkeyPatch, result: GradeResult
) -> None:
    document = upload(long_text("alpha"))
    install_grader(monkeypatch, result)

    response = post_grade(
        {
            "question": "Q?",
            "chunk_id": document["chunks"][0]["chunk_id"],
            "answer": "A",
        }
    )

    assert response.status_code == 200
    assert response.json() == {
        "score": result.score,
        "feedback": result.feedback,
        "missing_points": result.missing_points,
    }


@pytest.mark.parametrize(
    "overrides",
    [{"question": ""}, {"answer": ""}, {"question": "", "answer": ""}],
)
def test_grade_rejects_empty_question_or_answer(
    monkeypatch: pytest.MonkeyPatch, overrides: dict[str, str]
) -> None:
    document = upload(long_text("alpha"))
    recorder = install_grader(monkeypatch, GRADE)
    body = {
        "question": "Q?",
        "chunk_id": document["chunks"][0]["chunk_id"],
        "answer": "A",
    } | overrides

    response = post_grade(body)

    assert response.status_code == 422
    assert recorder.calls == []


def test_grade_returns_502_when_grader_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    install_grader(monkeypatch, None)

    response = post_grade(
        {
            "question": "Q?",
            "chunk_id": document["chunks"][0]["chunk_id"],
            "answer": "A",
        }
    )

    assert response.status_code == 502


# Criterion 6.2: unknown chunk.


@pytest.mark.parametrize("chunk_id", ["missing", "no-document:7"])
def test_grade_returns_404_for_unknown_chunk(
    monkeypatch: pytest.MonkeyPatch, chunk_id: str
) -> None:
    upload(long_text("alpha"))
    recorder = install_grader(monkeypatch, GRADE)

    response = post_grade(
        {"question": "Q?", "chunk_id": chunk_id, "answer": "A"}
    )

    assert response.status_code == 404
    assert recorder.calls == []


def test_grade_requires_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    document = upload(long_text("alpha"))
    recorder = install_grader(monkeypatch, GRADE)

    response = client.post(
        "/quiz/grade",
        json={
            "question": "Q?",
            "chunk_id": document["chunks"][0]["chunk_id"],
            "answer": "A",
        },
    )

    assert response.status_code == 401
    assert recorder.calls == []


def test_quiz_returns_key_points_and_grader_gets_them_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    chunk_id = document["chunks"][0]["chunk_id"]
    quiz = GeneratedQuiz(questions=[QuizQuestion(question="Q?", chunk_id=chunk_id, key_points=["first", "second"])])
    install_generator(monkeypatch, quiz)
    item = post_quiz(document["document_id"], {"count": 1}).json()["questions"][0]
    assert item["key_points"] == ["first", "second"]

    recorder = install_grader(monkeypatch, GRADE)
    response = post_grade({"question": "Q?", "chunk_id": chunk_id, "answer": "a", "key_points": item["key_points"]})

    assert response.status_code == 200
    assert recorder.key_points == [["first", "second"]]


def test_grade_without_key_points_still_works_and_long_points_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = upload(long_text("alpha"))
    chunk_id = document["chunks"][0]["chunk_id"]
    recorder = install_grader(monkeypatch, GRADE)

    assert post_grade({"question": "Q?", "chunk_id": chunk_id, "answer": "a"}).status_code == 200
    assert recorder.key_points == [[]]
    too_long = post_grade({"question": "Q?", "chunk_id": chunk_id, "answer": "a", "key_points": ["x" * 301]})
    too_many = post_grade({"question": "Q?", "chunk_id": chunk_id, "answer": "a", "key_points": ["x"] * 6})
    assert too_long.status_code == too_many.status_code == 422


def test_grader_reasons_first_and_hides_the_reasoning(monkeypatch: pytest.MonkeyPatch) -> None:
    from app import quiz as quiz_module

    seen = {}

    def fake_parse(instructions, data, text_format):
        seen["fields"] = list(text_format.model_fields)
        seen["data"] = data
        return text_format(reasoning="Key point 1 is there.", score=2, feedback="Right.", missing_points=[])

    monkeypatch.setattr(quiz_module, "parse_structured", fake_parse)
    result = quiz_module.grade_answer("Q?", "source", "answer", ["point"])

    assert seen["fields"][0] == "reasoning"
    assert seen["data"]["key_points"] == ["point"]
    assert result == GradeResult(score=2, feedback="Right.", missing_points=[])
