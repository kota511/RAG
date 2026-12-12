from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient, models

from app.answers import AnswerSource, GeneratedAnswer
from app.main import app
from app.vector_store import COLLECTION_NAME, EMBEDDING_SIZE, ensure_collection

PASSWORD = "pa:ss w0rd-Ünï"
AUTH = ("any-user", PASSWORD)
MAX_UPLOAD_BYTES = 10 * 1024 * 1024

FIRST_SENTENCE = ("alpha " * 100).strip() + "."
SECOND_SENTENCE = ("beta " * 120).strip() + "."
DOCUMENT_ONE_TEXT = f"{FIRST_SENTENCE} {SECOND_SENTENCE}"
DOCUMENT_TWO_TEXT = "gamma delta epsilon."
DOCUMENT_THREE_TEXT = "naïve café"


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    vector = [1.0] + [0.0] * (EMBEDDING_SIZE - 1)
    return [vector for _ in texts]


@pytest.fixture(autouse=True)
def fake_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)


def authed(client: TestClient) -> TestClient:
    client.auth = AUTH
    return client


def upload(client: TestClient, name: str, text: str) -> dict:
    response = client.post(
        "/documents",
        files={"file": (name, text, "text/plain")},
    )
    assert response.status_code == 200
    return response.json()


# ---------------------------------------------------------------- 7.1 auth


PROTECTED_REQUESTS = [
    ("GET", "/documents", {}),
    ("POST", "/documents", {"files": {"file": ("a.txt", "hello", "text/plain")}}),
    ("GET", "/documents/some-id", {}),
    ("DELETE", "/documents/some-id", {}),
    ("GET", "/search", {"params": {"query": "hello"}}),
    ("GET", "/semantic-search", {"params": {"query": "hello"}}),
    ("POST", "/answers", {"json": {"question": "What is hello?"}}),
]


@pytest.fixture
def plain_client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize(("method", "path", "kwargs"), PROTECTED_REQUESTS)
def test_missing_password_returns_401(
    plain_client: TestClient, method: str, path: str, kwargs: dict
) -> None:
    response = plain_client.request(method, path, **kwargs)

    assert response.status_code == 401


@pytest.mark.parametrize(("method", "path", "kwargs"), PROTECTED_REQUESTS)
@pytest.mark.parametrize(
    "wrong_password",
    [
        "wrong",
        "",
        PASSWORD[:-1],
        PASSWORD + "x",
        PASSWORD.upper(),
    ],
)
def test_wrong_password_returns_401(
    plain_client: TestClient,
    method: str,
    path: str,
    kwargs: dict,
    wrong_password: str,
) -> None:
    response = plain_client.request(
        method, path, auth=("any-user", wrong_password), **kwargs
    )

    assert response.status_code == 401


@pytest.mark.parametrize("user_name", ["any-user", "admin", "x", ""])
def test_correct_password_works_with_any_user_name(
    plain_client: TestClient, user_name: str
) -> None:
    response = plain_client.get("/documents", auth=(user_name, PASSWORD))

    assert response.status_code == 200
    assert response.json() == []


def test_correct_password_works_on_every_protected_endpoint(
    plain_client: TestClient,
) -> None:
    uploaded = plain_client.post(
        "/documents",
        files={"file": ("a.txt", "hello world", "text/plain")},
        auth=AUTH,
    )
    document_id = uploaded.json()["document_id"]

    assert uploaded.status_code == 200
    assert plain_client.get(f"/documents/{document_id}", auth=AUTH).status_code == 200
    assert (
        plain_client.get("/search", params={"query": "hello"}, auth=AUTH).status_code
        == 200
    )
    assert (
        plain_client.get(
            "/semantic-search", params={"query": "hello"}, auth=AUTH
        ).status_code
        == 200
    )
    assert plain_client.delete(f"/documents/{document_id}", auth=AUTH).status_code == 204


def test_health_needs_no_password(plain_client: TestClient) -> None:
    response = plain_client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_ignores_a_wrong_password(plain_client: TestClient) -> None:
    response = plain_client.get("/health", auth=("any-user", "wrong"))

    assert response.status_code == 200


def test_unauthenticated_upload_stores_nothing(plain_client: TestClient) -> None:
    plain_client.post(
        "/documents",
        files={"file": ("a.txt", "hello", "text/plain")},
    )
    plain_client.post(
        "/documents",
        files={"file": ("a.txt", "hello", "text/plain")},
        auth=("any-user", "wrong"),
    )

    assert plain_client.get("/documents", auth=AUTH).json() == []


def test_unauthenticated_delete_keeps_the_document(plain_client: TestClient) -> None:
    uploaded = upload(authed(plain_client), "a.txt", "hello")
    plain_client.auth = None

    response = plain_client.delete(f"/documents/{uploaded['document_id']}")

    assert response.status_code == 401
    kept = plain_client.get(f"/documents/{uploaded['document_id']}", auth=AUTH)
    assert kept.json() == {**uploaded, "topics": ["Whole source"], "module_id": None}


def test_missing_password_is_checked_before_request_validation(
    plain_client: TestClient,
) -> None:
    assert plain_client.get("/search").status_code == 401
    assert plain_client.post("/answers", json={"question": ""}).status_code == 401


def test_password_is_the_one_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_PASSWORD", "another-secret")
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))

    with TestClient(app) as client:
        assert client.get("/documents", auth=("u", PASSWORD)).status_code == 401
        assert client.get("/documents", auth=("u", "another-secret")).status_code == 200


# ----------------------------------------------------- 7.2 start-up refusal


@pytest.mark.parametrize("setting", ["SESSION_SECRET", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"])
@pytest.mark.parametrize("value", [None, ""])
def test_app_does_not_start_without_sign_in_settings(
    monkeypatch: pytest.MonkeyPatch, setting: str, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv(setting, raising=False)
    else:
        monkeypatch.setenv(setting, value)
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))

    with pytest.raises(Exception):
        with TestClient(app):
            pass


# ------------------------------------------------------- 2.3 upload limit


def test_upload_over_10_mb_returns_413(plain_client: TestClient) -> None:
    contents = (b"abcdefghi " * 1048576) + b"x"
    assert len(contents) == MAX_UPLOAD_BYTES + 1

    response = plain_client.post(
        "/documents",
        files={"file": ("big.txt", contents, "text/plain")},
        auth=AUTH,
    )

    assert response.status_code == 413
    assert plain_client.get("/documents", auth=AUTH).json() == []


def test_upload_far_over_10_mb_returns_413(plain_client: TestClient) -> None:
    contents = b"abcdefghi " * (3 * 1048576)

    response = plain_client.post(
        "/documents",
        files={"file": ("huge.txt", contents, "text/plain")},
        auth=AUTH,
    )

    assert response.status_code == 413


def test_upload_of_exactly_10_mb_is_accepted(
    plain_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared_vector = [1.0] + [0.0] * (EMBEDDING_SIZE - 1)
    monkeypatch.setattr(
        "app.main.create_embeddings",
        lambda texts: [shared_vector] * len(texts),
    )
    # 4-byte characters keep 10 MB under the 3,000,000-character text limit (SPEC 28.8).
    contents = ("\U0001F600" * 31 + "\n" * 4).encode() * 81920
    assert len(contents) == MAX_UPLOAD_BYTES

    response = plain_client.post(
        "/documents",
        files={"file": ("limit.txt", contents, "text/plain")},
        auth=AUTH,
    )

    assert response.status_code == 200
    assert response.json()["size_bytes"] == MAX_UPLOAD_BYTES


# ------------------------------------------- 1.1 / 1.3 documents survive restart


@pytest.fixture
def restarted_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[list[dict], TestClient]]:
    store_path = str(tmp_path / "qdrant")

    client_a = QdrantClient(path=store_path)
    monkeypatch.setattr("app.main.qdrant_client", client_a)
    with TestClient(app) as first_run:
        authed(first_run)
        uploaded = [
            upload(first_run, "one.txt", DOCUMENT_ONE_TEXT),
            upload(first_run, "two.txt", DOCUMENT_TWO_TEXT),
            upload(first_run, "three.txt", DOCUMENT_THREE_TEXT),
        ]

    client_b = QdrantClient(path=store_path)
    monkeypatch.setattr("app.main.qdrant_client", client_b)
    with TestClient(app) as second_run:
        yield uploaded, authed(second_run)


def test_upload_response_shape_before_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    uploaded, _ = restarted_app

    assert [document["chunk_count"] for document in uploaded] == [2, 1, 1]
    assert [chunk["text"] for chunk in uploaded[0]["chunks"]] == [
        FIRST_SENTENCE,
        SECOND_SENTENCE,
    ]


def test_documents_are_listed_after_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    uploaded, client = restarted_app

    response = client.get("/documents")

    assert response.status_code == 200
    assert sorted(response.json(), key=lambda item: item["document_id"]) == sorted(
        [
            {
                "document_id": uploaded[0]["document_id"],
                "filename": "one.txt",
                "content_type": "text/plain",
                "size_bytes": len(DOCUMENT_ONE_TEXT),
                "character_count": len(DOCUMENT_ONE_TEXT),
                "chunk_count": 2,
                "topics": ["Whole source"],
                "module_id": None,
                "has_file": False,
            },
            {
                "document_id": uploaded[1]["document_id"],
                "filename": "two.txt",
                "content_type": "text/plain",
                "size_bytes": 20,
                "character_count": 20,
                "chunk_count": 1,
                "topics": ["Whole source"],
                "module_id": None,
                "has_file": False,
            },
            {
                "document_id": uploaded[2]["document_id"],
                "filename": "three.txt",
                "content_type": "text/plain",
                "size_bytes": 12,
                "character_count": 10,
                "chunk_count": 1,
                "topics": ["Whole source"],
                "module_id": None,
                "has_file": False,
            },
        ],
        key=lambda item: item["document_id"],
    )


def test_document_details_are_the_same_after_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    uploaded, client = restarted_app

    for document in uploaded:
        response = client.get(f"/documents/{document['document_id']}")

        assert response.status_code == 200
        assert response.json() == {**document, "topics": ["Whole source"], "module_id": None}


def test_unknown_document_is_still_404_after_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    _, client = restarted_app

    response = client.get("/documents/nonexistent-id")

    assert response.status_code == 404
    assert response.json() == {"detail": "Document not found"}


def test_lexical_search_finds_documents_after_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    uploaded, client = restarted_app

    gamma = client.get("/search", params={"query": "gamma"}).json()
    beta = client.get("/search", params={"query": "beta"}).json()
    accent = client.get("/search", params={"query": "café"}).json()

    assert gamma == [
        {
            "document_id": uploaded[1]["document_id"],
            "chunk_id": uploaded[1]["chunks"][0]["chunk_id"],
            "chunk_index": 0,
            "text": DOCUMENT_TWO_TEXT,
            "score": 1.0,
            "page": None,
        }
    ]
    assert beta == [
        {
            "document_id": uploaded[0]["document_id"],
            "chunk_id": uploaded[0]["chunks"][1]["chunk_id"],
            "chunk_index": 1,
            "text": SECOND_SENTENCE,
            "score": 1.0,
            "page": None,
        }
    ]
    assert [result["document_id"] for result in accent] == [uploaded[2]["document_id"]]


def test_semantic_search_finds_all_chunks_after_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    uploaded, client = restarted_app

    response = client.get("/semantic-search", params={"query": "anything", "limit": 20})

    assert response.status_code == 200
    expected = {
        chunk["chunk_id"] for document in uploaded for chunk in document["chunks"]
    }
    assert len(expected) == 4
    assert {result["chunk_id"] for result in response.json()} == expected


def test_answers_use_documents_after_restart(
    restarted_app: tuple[list[dict], TestClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uploaded, client = restarted_app
    seen_sources: list[AnswerSource] = []

    def fake_generate(question: str, sources: list[AnswerSource]) -> GeneratedAnswer:
        seen_sources.extend(sources)
        gamma_source = next(source for source in sources if "gamma" in source.text)
        return GeneratedAnswer(
            answer="Gamma comes with delta.",
            has_sufficient_context=True,
            cited_chunk_ids=[gamma_source.chunk_id],
        )

    monkeypatch.setattr("app.main.generate_answer", fake_generate)

    response = client.post(
        "/answers", json={"question": "What goes with gamma?", "limit": 20}
    )

    assert response.status_code == 200
    body = response.json()
    assert body["insufficient_context"] is False
    assert body["answer"] == "Gamma comes with delta."
    # Hybrid search: the score is the fused rank score. Above 1/61 means the
    # chunk was found by both the meaning search and the keyword search.
    assert body["citations"][0].pop("score") > 1 / 61
    assert body["citations"] == [
        {
            "document_id": uploaded[1]["document_id"],
            "chunk_id": uploaded[1]["chunks"][0]["chunk_id"],
            "chunk_index": 0,
            "text": DOCUMENT_TWO_TEXT,
            "page": None,
        }
    ]
    assert {source.chunk_id for source in seen_sources} == {
        chunk["chunk_id"] for document in uploaded for chunk in document["chunks"]
    }


def test_delete_works_after_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    uploaded, client = restarted_app
    document_id = uploaded[0]["document_id"]

    response = client.delete(f"/documents/{document_id}")

    assert response.status_code == 204
    assert response.content == b""
    assert client.get(f"/documents/{document_id}").status_code == 404
    assert client.delete(f"/documents/{document_id}").status_code == 404
    remaining = {item["document_id"] for item in client.get("/documents").json()}
    assert remaining == {uploaded[1]["document_id"], uploaded[2]["document_id"]}
    assert client.get("/search", params={"query": "alpha"}).json() == []
    semantic = client.get("/semantic-search", params={"query": "x", "limit": 20}).json()
    assert {result["document_id"] for result in semantic} == remaining


def test_delete_of_unknown_document_is_404_after_restart(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    _, client = restarted_app

    response = client.delete("/documents/nonexistent-id")

    assert response.status_code == 404
    assert response.json() == {"detail": "Document not found"}


def test_upload_after_restart_adds_to_existing_documents(
    restarted_app: tuple[list[dict], TestClient],
) -> None:
    uploaded, client = restarted_app

    new_document = upload(client, "four.txt", "zeta eta theta.")

    listed = {item["document_id"] for item in client.get("/documents").json()}
    assert listed == {document["document_id"] for document in uploaded} | {
        new_document["document_id"]
    }


def test_deleted_document_stays_deleted_after_second_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_path = str(tmp_path / "qdrant")
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(path=store_path))
    with TestClient(app) as run:
        authed(run)
        keep = upload(run, "keep.txt", "keep this text")
        drop = upload(run, "drop.txt", "drop this text")
        assert run.delete(f"/documents/{drop['document_id']}").status_code == 204

    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(path=store_path))
    with TestClient(app) as run:
        authed(run)
        listed = [item["document_id"] for item in run.get("/documents").json()]

    assert listed == [keep["document_id"]]


# ------------------------------------------- 1.2 collection kept on start-up


def test_startup_keeps_existing_points(monkeypatch: pytest.MonkeyPatch) -> None:
    qdrant = QdrantClient(":memory:")
    ensure_collection(qdrant)
    qdrant.upsert(
        collection_name=COLLECTION_NAME,
        points=[
            models.PointStruct(
                id=index,
                vector=[1.0] + [0.0] * (EMBEDDING_SIZE - 1),
                payload={"marker": f"point-{index}"},
            )
            for index in (1, 2, 3)
        ],
        wait=True,
    )
    monkeypatch.setattr("app.main.qdrant_client", qdrant)

    with TestClient(app):
        count = qdrant.count(collection_name=COLLECTION_NAME, exact=True).count
        payloads = {
            point.id: point.payload
            for point in qdrant.retrieve(
                collection_name=COLLECTION_NAME, ids=[1, 2, 3], with_payload=True
            )
        }

    assert count == 3
    assert payloads == {
        1: {"marker": "point-1"},
        2: {"marker": "point-2"},
        3: {"marker": "point-3"},
    }


def test_startup_creates_collection_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    qdrant = QdrantClient(":memory:")
    monkeypatch.setattr("app.main.qdrant_client", qdrant)

    with TestClient(app) as client:
        assert qdrant.collection_exists(COLLECTION_NAME)
        assert upload(authed(client), "a.txt", "hello world")["chunk_count"] == 1
