from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.answers import AnswerSource
from app.main import app
from app.quiz import DEPTH_INSTRUCTIONS, QUIZ_INSTRUCTIONS, GeneratedQuiz, QuizDepth, QuizQuestion, generate_quiz
from app.vector_store import EMBEDDING_SIZE

client = TestClient(app)
AUTH = ("user", "test-password")

# The prompt text is the spec: copied by hand from app/quiz.py.
FACTS_TEXT = "Depth: ask only about key facts, terms and definitions. Do not ask why or how."
WHY_TEXT = (
    "Depth: ask why or how questions: causes, reasons, steps of a process and links "
    "between ideas. When a chunk gives no reason or process, ask about its main idea."
)
APPLY_TEXT = (
    "Depth: ask the student to apply an idea from the chunk to a short new example "
    "that you describe in the question. The answer must still follow from the chunk. "
    "The key points are the ideas from the chunk that the answer must use."
)
EXPECTED = {"facts": FACTS_TEXT, "why": WHY_TEXT, "apply": APPLY_TEXT}


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def reset_application_state(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_PASSWORD", "test-password")
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with client:
        yield


def long_text(topic: str) -> str:
    return " ".join(f"Sentence number {n} is about the topic {topic} here." for n in range(80))


def upload(topic: str) -> dict[str, Any]:
    response = client.post(
        "/documents", files={"file": (f"{topic}.txt", long_text(topic), "text/plain")}, auth=AUTH
    )
    assert response.status_code == 200
    return response.json()


def chunk_ids(document: dict[str, Any]) -> list[str]:
    return [chunk["chunk_id"] for chunk in document["chunks"]]


class OneQuestionPerSource:
    """Fake generator: one question for each source it receives."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[AnswerSource], int, str]] = []

    def __call__(self, sources: list[AnswerSource], count: int, depth: str = "mixed") -> GeneratedQuiz:
        self.calls.append((sources, count, depth))
        return GeneratedQuiz(
            questions=[QuizQuestion(question=f"Q{i}?", chunk_id=s.chunk_id) for i, s in enumerate(sources[:count])]
        )


def post_quiz(body: dict[str, Any]) -> Any:
    return client.post("/quiz", json=body, auth=AUTH)


# T1: duplicate ids are merged; order of first appearance is kept.


def test_duplicate_ids_use_the_source_once(monkeypatch: pytest.MonkeyPatch) -> None:
    a = upload("alpha")
    fake = OneQuestionPerSource()
    monkeypatch.setattr("app.main.generate_quiz", fake)

    response = post_quiz({"document_ids": [a["document_id"], a["document_id"]], "count": None})

    assert response.status_code == 200
    sources, count, _ = fake.calls[0]
    assert [s.chunk_id for s in sources] == chunk_ids(a)
    assert count == len(chunk_ids(a))
    assert [q["chunk_id"] for q in response.json()["questions"]] == chunk_ids(a)


def test_three_ids_with_one_repeated_keep_first_appearance_order(monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = upload("alpha"), upload("beta")
    fake = OneQuestionPerSource()
    monkeypatch.setattr("app.main.generate_quiz", fake)

    response = post_quiz({"document_ids": [b["document_id"], a["document_id"], b["document_id"]], "count": None})

    assert response.status_code == 200
    expected = chunk_ids(b) + chunk_ids(a)
    assert [s.chunk_id for s in fake.calls[0][0]] == expected
    assert fake.calls[0][1] == len(expected)
    assert [q["chunk_id"] for q in response.json()["questions"]] == expected


# T3: between 1 and 20 ids.


def test_21_real_ids_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.main.generate_quiz", OneQuestionPerSource())
    ids = [upload(f"topic{i}")["document_id"] for i in range(21)]
    response = post_quiz({"document_ids": ids, "count": 1})
    assert response.status_code == 422


def test_26_ids_are_refused() -> None:
    response = post_quiz({"document_ids": [f"id-{i}" for i in range(26)], "count": 1})
    assert response.status_code == 422


def test_empty_id_list_is_refused() -> None:
    assert post_quiz({"document_ids": [], "count": 1}).status_code == 422


def test_20_ids_are_not_refused_by_the_size_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.main.generate_quiz", OneQuestionPerSource())
    ids = [upload(f"topic{i}")["document_id"] for i in range(20)]
    response = post_quiz({"document_ids": ids, "count": 1})
    assert response.status_code != 422


# T4: every allowed depth has an instruction and works end to end.


def test_every_allowed_depth_has_an_instruction() -> None:
    assert set(get_args(QuizDepth)) == set(DEPTH_INSTRUCTIONS)
    assert set(get_args(QuizDepth)) >= {"mixed", "facts", "why", "apply"}


@pytest.mark.parametrize("depth", list(get_args(QuizDepth)))
def test_each_allowed_depth_works_through_the_endpoint(
    monkeypatch: pytest.MonkeyPatch, depth: str
) -> None:
    a = upload("alpha")
    prompts: list[str] = []

    def fake_parse(instructions: str, data: dict, text_format: Any, *args: Any, **kwargs: Any) -> GeneratedQuiz:
        prompts.append(instructions)
        return GeneratedQuiz(
            questions=[QuizQuestion(question="Why?", chunk_id=data["sources"][0]["chunk_id"])]
        )

    monkeypatch.setattr("app.quiz.parse_structured", fake_parse)

    response = post_quiz({"document_ids": [a["document_id"]], "count": 1, "depth": depth})

    assert response.status_code == 200
    assert len(prompts) == 1


# T5: exact depth text reaches the prompt.


def capture_prompt(monkeypatch: pytest.MonkeyPatch, depth: str) -> str:
    prompts: list[str] = []

    def fake_parse(instructions: str, data: dict, text_format: Any, *args: Any, **kwargs: Any) -> None:
        prompts.append(instructions)
        return None

    monkeypatch.setattr("app.quiz.parse_structured", fake_parse)
    generate_quiz([AnswerSource(chunk_id="c1", text="Some text.")], 1, depth)
    return prompts[0]


@pytest.mark.parametrize("depth", ["facts", "why", "apply"])
def test_prompt_contains_exact_depth_text(monkeypatch: pytest.MonkeyPatch, depth: str) -> None:
    prompt = capture_prompt(monkeypatch, depth)
    assert EXPECTED[depth] in prompt
    assert prompt.endswith(EXPECTED[depth])
    for other, text in EXPECTED.items():
        if other != depth:
            assert text not in prompt


def test_mixed_adds_no_instruction(monkeypatch: pytest.MonkeyPatch) -> None:
    prompt = capture_prompt(monkeypatch, "mixed")
    assert prompt == QUIZ_INSTRUCTIONS
    assert "Depth:" not in prompt


def test_depth_text_also_reaches_prompt_through_the_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    a = upload("alpha")
    prompts: list[str] = []

    def fake_parse(instructions: str, data: dict, text_format: Any, *args: Any, **kwargs: Any) -> GeneratedQuiz:
        prompts.append(instructions)
        return GeneratedQuiz(questions=[QuizQuestion(question="Q?", chunk_id=data["sources"][0]["chunk_id"])])

    monkeypatch.setattr("app.quiz.parse_structured", fake_parse)
    for depth in ("facts", "why", "apply"):
        assert post_quiz({"document_ids": [a["document_id"]], "count": 1, "depth": depth}).status_code == 200
    assert [EXPECTED[d] in p for d, p in zip(("facts", "why", "apply"), prompts)] == [True, True, True]
