"""Tests for SPEC.md 25.1 (server): the quiz depth "explain"."""
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.quiz import QUIZ_INSTRUCTIONS, GeneratedQuiz, QuizQuestion
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
AUTH = ("alice", PASSWORD)

# The prompt text of the old depths is the spec: copied by hand, so a change to it fails here.
OLD_DEPTHS = {
    "facts": "Depth: ask only about key facts, terms and definitions. Do not ask why or how.",
    "why": (
        "Depth: ask why or how questions: causes, reasons, steps of a process and links "
        "between ideas. When a chunk gives no reason or process, ask about its main idea."
    ),
    "apply": (
        "Depth: ask the student to apply an idea from the chunk to a short new example "
        "that you describe in the question. The answer must still follow from the chunk. "
        "The key points are the ideas from the chunk that the answer must use."
    ),
}


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[TestClient]:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient) -> dict:
    text = "Photosynthesis turns light into sugar in plants."
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=AUTH)
    assert response.status_code == 200, response.text
    chunk_id = response.json()["chunks"][0]["chunk_id"]
    return {"document_id": chunk_id.split(":")[0], "chunk_id": chunk_id}


class ModelSpy:
    """Fake only the OpenAI call: records the instructions the quiz model gets."""

    def __init__(self, key_points: list[str]) -> None:
        self.key_points = key_points
        self.instructions: list[str] = []

    def __call__(self, instructions: str, data: dict, text_format: Any, *args: Any, **kwargs: Any) -> GeneratedQuiz:
        self.instructions.append(instructions)
        return GeneratedQuiz(
            questions=[
                QuizQuestion(question="Explain how plants make sugar.", chunk_id=s["chunk_id"], key_points=self.key_points)
                for s in data["sources"][: data["count"]]
            ]
        )


def spy(monkeypatch: pytest.MonkeyPatch, key_points: list[str] | None = None) -> ModelSpy:
    model = ModelSpy(key_points if key_points is not None else ["a", "b", "c"])
    monkeypatch.setattr("app.quiz.parse_structured", model)
    return model


def make(client: TestClient, doc: dict, depth: str | None, route: str = "sources") -> Any:
    body: dict[str, Any] = {"count": 1}
    if depth is not None:
        body["depth"] = depth
    if route == "sources":
        return client.post("/quiz", json={**body, "document_ids": [doc["document_id"]]}, auth=AUTH)
    return client.post(f"/documents/{doc['document_id']}/quiz", json=body, auth=AUTH)


@pytest.mark.parametrize("route", ["sources", "document"])
def test_explain_asks_the_model_for_own_words_and_3_to_5_key_points(client, monkeypatch, route) -> None:
    doc = upload(client)
    model = spy(monkeypatch)
    response = make(client, doc, "explain", route)
    assert response.status_code == 200, response.text
    assert len(model.instructions) == 1
    text = model.instructions[0]
    assert text.startswith(QUIZ_INSTRUCTIONS)
    assert "in your own words" in text
    assert "3 to 5 key points" in text


def test_explain_adds_its_own_text_after_the_base_instructions(client, monkeypatch) -> None:
    doc = upload(client)
    model = spy(monkeypatch)
    make(client, doc, "explain")
    assert len(model.instructions[0]) > len(QUIZ_INSTRUCTIONS) + 40


@pytest.mark.parametrize("route", ["sources", "document"])
@pytest.mark.parametrize("count", [3, 4, 5])
def test_a_question_with_up_to_5_key_points_is_accepted_and_returned(client, monkeypatch, route, count) -> None:
    doc = upload(client)
    points = [f"point {n}" for n in range(count)]
    spy(monkeypatch, points)
    response = make(client, doc, "explain", route)
    assert response.status_code == 200, response.text
    assert response.json()["questions"][0]["key_points"] == points


def test_the_returned_key_points_always_fit_the_grade_request(client, monkeypatch) -> None:
    # The grade request allows at most 5 key points, so the quiz must never hand out more:
    # it may cut the list to 5 or refuse the quiz (502), but not return 6.
    doc = upload(client)
    spy(monkeypatch, [f"point {n}" for n in range(6)])
    response = make(client, doc, "explain")
    if response.status_code == 200:
        assert len(response.json()["questions"][0]["key_points"]) <= 5
    else:
        assert response.status_code == 502


@pytest.mark.parametrize("depth", sorted(OLD_DEPTHS))
def test_the_other_depths_keep_their_instructions(client, monkeypatch, depth) -> None:
    # Guards behaviour that must not change: passes before and after the work.
    doc = upload(client)
    model = spy(monkeypatch)
    assert make(client, doc, depth).status_code == 200
    assert model.instructions == [f"{QUIZ_INSTRUCTIONS}\n{OLD_DEPTHS[depth]}"]


@pytest.mark.parametrize("depth", [None, "mixed"])
def test_mixed_and_no_depth_add_nothing(client, monkeypatch, depth) -> None:
    # Guards behaviour that must not change.
    doc = upload(client)
    model = spy(monkeypatch)
    assert make(client, doc, depth).status_code == 200
    assert model.instructions == [QUIZ_INSTRUCTIONS]


@pytest.mark.parametrize("depth", ["Explain", "teach", "", "explain ", None])
@pytest.mark.parametrize("route", ["sources", "document"])
def test_an_unknown_depth_is_422_and_the_model_is_not_called(client, monkeypatch, route, depth) -> None:
    # Guards behaviour that must not change.
    doc = upload(client)
    model = spy(monkeypatch)
    body: dict[str, Any] = {"count": 1, "depth": depth}
    if route == "sources":
        response = client.post("/quiz", json={**body, "document_ids": [doc["document_id"]]}, auth=AUTH)
    else:
        response = client.post(f"/documents/{doc['document_id']}/quiz", json=body, auth=AUTH)
    assert response.status_code == 422
    assert model.instructions == []
