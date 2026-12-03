"""Tests for SPEC.md section 17 (chat memory)."""
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.answers import GeneratedAnswer
from app.main import app
from app.quiz import GradeResult
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
AUTH = ("user", PASSWORD)


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


class FakeAnswerer:
    """Answers "A: <question>" citing the first source; None means a failed answer."""

    def __init__(self) -> None:
        self.fail = False
        self.questions: list[str] = []

    def __call__(self, question, sources):
        self.questions.append(question)
        if self.fail:
            return None
        return GeneratedAnswer(
            answer=f"A: {question}",
            has_sufficient_context=True,
            cited_chunk_ids=[sources[0].chunk_id],
        )


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)


@pytest.fixture
def answerer(monkeypatch: pytest.MonkeyPatch) -> FakeAnswerer:
    fake = FakeAnswerer()
    monkeypatch.setattr("app.main.generate_answer", fake)
    return fake


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    # One in-memory Qdrant shared by every app start in a test (restart test).
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    return store


@pytest.fixture
def client(qdrant: QdrantClient) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def upload(client: TestClient, name: str = "a.txt", text: str = "hello world") -> dict:
    response = client.post("/documents", files={"file": (name, text, "text/plain")}, auth=AUTH)
    assert response.status_code == 200
    return response.json()


def ask(client: TestClient, question: str, **headers):
    return client.post("/answers", json={"question": question}, auth=AUTH, headers=headers)


def chat(client: TestClient, **params) -> list[dict]:
    response = client.get("/chat", params=params, auth=AUTH)
    assert response.status_code == 200
    return response.json()


# ------------------------------------------------------------ 17.1 saving


def test_successful_answer_is_saved_with_its_citations(client, answerer) -> None:
    upload(client)
    response = ask(client, "What is it?")
    assert response.status_code == 200

    messages = chat(client)
    assert len(messages) == 1
    message = messages[0]
    assert message["question"] == "What is it?"
    assert message["answer"] == response.json()["answer"]
    assert message["insufficient_context"] is False
    # The page draws source chips from these, so they must match what was shown.
    assert message["citations"] == response.json()["citations"]
    asked_at = datetime.fromisoformat(message["asked_at"].replace("Z", "+00:00"))
    assert asked_at.utcoffset() == timedelta(0)


def test_insufficient_context_answer_is_saved(client, answerer) -> None:
    # No documents: the app answers "not enough information" without the model.
    response = ask(client, "Anything?")
    assert response.status_code == 200
    assert response.json()["insufficient_context"] is True

    [message] = chat(client)
    assert message["question"] == "Anything?"
    assert message["insufficient_context"] is True
    assert message["citations"] == []


def test_failed_answers_save_nothing(client, answerer) -> None:
    upload(client)
    answerer.fail = True
    assert ask(client, "Model fails").status_code == 502
    assert client.post("/answers", json={"question": ""}, auth=AUTH).status_code == 422
    assert client.post("/answers", json={"question": "No password"}).status_code == 401
    assert ask(client, "Foreign", Origin="https://evil.example").status_code == 403

    assert chat(client) == []


# ------------------------------------------------------------ 17.2 restart


def test_chat_survives_an_app_restart(qdrant, answerer) -> None:
    with TestClient(app) as first:
        upload(first)
        ask(first, "Before restart")
    with TestClient(app) as second:
        assert [m["question"] for m in chat(second)] == ["Before restart"]


# ------------------------------------------------------------ 17.3 listing


def test_latest_messages_are_returned_oldest_first(client, answerer) -> None:
    upload(client)
    for question in ["one", "two", "three"]:
        ask(client, question)

    assert [m["question"] for m in chat(client)] == ["one", "two", "three"]
    assert [m["question"] for m in chat(client, limit=2)] == ["two", "three"]


def test_default_limit_is_50(client, answerer) -> None:
    upload(client)
    for number in range(51):
        ask(client, f"q{number}")

    questions = [m["question"] for m in chat(client)]
    assert len(questions) == 50
    assert questions[0] == "q1" and questions[-1] == "q50"


@pytest.mark.parametrize("limit", [0, 201])
def test_limit_outside_1_to_200_is_refused(client, limit) -> None:
    assert client.get("/chat", params={"limit": limit}, auth=AUTH).status_code == 422


def test_chat_needs_the_password(client) -> None:
    assert client.get("/chat").status_code == 401
    assert client.delete("/chat").status_code == 401


# ------------------------------------------------------------ 17.4 clearing


def test_clear_chat_deletes_messages_but_not_attempts(client, answerer, monkeypatch) -> None:
    document = upload(client)
    ask(client, "Keep attempts?")
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda *args: GradeResult(score=1, feedback="fb", missing_points=[]),
    )
    chunk_id = document["chunks"][0]["chunk_id"]
    grade = {"question": "Q", "chunk_id": chunk_id, "answer": "a"}
    assert client.post("/quiz/grade", json=grade, auth=AUTH).status_code == 200

    assert client.delete("/chat", auth=AUTH).status_code == 204

    assert chat(client) == []
    assert len(client.get("/review", auth=AUTH).json()) == 1


def test_clear_chat_from_a_foreign_site_is_refused(client, answerer) -> None:
    upload(client)
    ask(client, "Stay")
    response = client.delete("/chat", auth=AUTH, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert len(chat(client)) == 1


def test_deleting_a_document_keeps_the_chat(client, answerer) -> None:
    document = upload(client)
    ask(client, "Cites the document")
    before = chat(client)

    assert client.delete(f"/documents/{document['document_id']}", auth=AUTH).status_code == 204

    assert chat(client) == before


# ------------------------------------------------------------ 17.5 no history to the model


def test_model_gets_only_the_current_question(client, answerer) -> None:
    upload(client)
    ask(client, "first")
    ask(client, "second")
    assert answerer.questions == ["first", "second"]
