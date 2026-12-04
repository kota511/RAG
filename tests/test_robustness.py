"""Tests for SPEC.md criterion 13 (13.1 to 13.10)."""
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import openai
import pypdf.errors
import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.answers import AnswerSource
from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
from app.vector_store import COLLECTION_NAME, EMBEDDING_SIZE
from benchmarks.hotpotqa_dataset import BenchmarkDocument, HotpotQACase
from benchmarks.quiz_grading import GradingCase, summarize_grading

AUTH = ("user", "test-password")
FIXTURES = Path(__file__).parent / "fixtures"
PUBLIC_IP = "93.184.216.34"
PDF_SENTENCES = (
    "Photosynthesis converts sunlight into chemical energy.",
    "Mitochondria produce most cellular ATP.",
)

client = TestClient(app)


def onehot_embeddings(texts: list[str]) -> list[list[float]]:
    """Vector position = the number written at the start of the text ("S0007 ..." -> 7)."""
    vectors = []
    for text in texts:
        position = int(text[1:5]) if text.startswith("S") and text[1:5].isdigit() else 0
        vector = [0.0] * EMBEDDING_SIZE
        vector[position] = 1.0
        vectors.append(vector)
    return vectors


class EmbeddingRecorder:
    def __init__(self) -> None:
        self.sizes: list[int] = []
        self.texts: list[str] = []

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.sizes.append(len(texts))
        self.texts.extend(texts)
        return onehot_embeddings(texts)


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[QdrantClient]:
    monkeypatch.setenv("APP_PASSWORD", "test-password")
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", EmbeddingRecorder())
    store = QdrantClient(":memory:")
    monkeypatch.setattr("app.main.qdrant_client", store)
    with client:
        yield store


@pytest.fixture
def embeddings(monkeypatch: pytest.MonkeyPatch) -> EmbeddingRecorder:
    recorder = EmbeddingRecorder()
    monkeypatch.setattr("app.main.create_embeddings", recorder)
    return recorder


def numbered_text(count: int) -> str:
    """`count` sentences of about 600 characters: exactly one sentence per chunk."""
    return " ".join(f"S{i:04d} " + "a" * 590 + "." for i in range(count))


def upload(name: str, data: bytes | str, content_type: str):
    return client.post(
        "/documents", files={"file": (name, data, content_type)}, auth=AUTH
    )


def upload_chunks(count: int) -> dict[str, Any]:
    response = upload("notes.txt", numbered_text(count), "text/plain")
    assert response.status_code == 200
    assert response.json()["chunk_count"] == count
    return response.json()


REQUEST = httpx.Request("POST", "https://api.openai.com/v1/x")


def openai_errors() -> list[Exception]:
    return [
        openai.APITimeoutError(request=REQUEST),
        openai.APIConnectionError(request=REQUEST),
        openai.RateLimitError(
            "slow down", response=httpx.Response(429, request=REQUEST), body=None
        ),
        openai.InternalServerError(
            "boom", response=httpx.Response(500, request=REQUEST), body=None
        ),
    ]


def raiser(error: Exception):
    def fail(*args: object, **kwargs: object) -> None:
        raise error

    return fail


def attempts_are_empty() -> None:
    assert client.get("/review", auth=AUTH).json() == []
    assert client.get("/progress", auth=AUTH).json() == []


# ---------- 13.1: embedding batches ----------


@pytest.mark.parametrize(
    ("chunks", "sizes"),
    [(100, [100]), (101, [100, 1]), (250, [100, 100, 50]), (1, [1])],
)
def test_embeddings_are_requested_in_batches_of_100(
    embeddings: EmbeddingRecorder, chunks: int, sizes: list[int]
) -> None:
    upload_chunks(chunks)

    assert embeddings.sizes == sizes


def test_batched_embeddings_keep_chunk_order_and_vectors(
    embeddings: EmbeddingRecorder, base_env: QdrantClient
) -> None:
    body = upload_chunks(250)

    assert embeddings.texts == [chunk["text"] for chunk in body["chunks"]]
    stored = client.get(f"/documents/{body['document_id']}", auth=AUTH).json()
    assert [c["chunk_index"] for c in stored["chunks"]] == list(range(250))
    assert [c["text"][:5] for c in stored["chunks"]] == [f"S{i:04d}" for i in range(250)]
    points, _ = base_env.scroll(COLLECTION_NAME, limit=1000, with_vectors=True)
    assert len(points) == 250
    for point in points:
        assert point.vector[point.payload["chunk_index"]] == 1.0


# ---------- 13.2: quiz sends at most 20 chunks, spread evenly ----------

# Agreed definition of "spread evenly": round(i * (n - 1) / 19) for i in 0..19.
EXPECTED_50 = [0, 3, 5, 8, 10, 13, 15, 18, 21, 23, 26, 28, 31, 34, 36, 39, 41, 44, 46, 49]


class QuizRecorder:
    def __init__(self) -> None:
        self.calls: list[tuple[list[AnswerSource], int]] = []

    def __call__(self, sources: list[AnswerSource], count: int, depth: str = "mixed") -> GeneratedQuiz:
        self.calls.append((sources, count))
        return GeneratedQuiz(
            questions=[
                QuizQuestion(question=f"Q{i}?", chunk_id=sources[0].chunk_id)
                for i in range(count)
            ]
        )


@pytest.fixture
def quiz_recorder(monkeypatch: pytest.MonkeyPatch) -> QuizRecorder:
    recorder = QuizRecorder()
    monkeypatch.setattr("app.main.generate_quiz", recorder)
    return recorder


def make_quiz(document_id: str, count: int = 3):
    return client.post(f"/documents/{document_id}/quiz", json={"count": count}, auth=AUTH)


def test_quiz_of_50_chunks_sends_20_spread_evenly(quiz_recorder: QuizRecorder) -> None:
    body = upload_chunks(50)

    assert make_quiz(body["document_id"]).status_code == 200

    sources = quiz_recorder.calls[0][0]
    assert len(sources) == 20
    ids = [s.chunk_id for s in sources]
    assert ids == [f"{body['document_id']}:{i}" for i in EXPECTED_50]
    assert len(set(ids)) == 20


def test_quiz_chunk_choice_matches_formula_for_other_sizes(
    quiz_recorder: QuizRecorder,
) -> None:
    for n in (21, 37, 100):
        body = upload_chunks(n)
        assert make_quiz(body["document_id"]).status_code == 200
        ids = [s.chunk_id for s in quiz_recorder.calls[-1][0]]
        expected = [round(i * (n - 1) / 19) for i in range(20)]
        assert ids == [f"{body['document_id']}:{i}" for i in expected]
        assert ids[0].endswith(":0") and ids[-1].endswith(f":{n - 1}")


def test_quiz_picks_only_from_the_requested_document(quiz_recorder: QuizRecorder) -> None:
    other = upload_chunks(30)
    body = upload_chunks(50)

    make_quiz(body["document_id"])

    sources = quiz_recorder.calls[0][0]
    assert all(s.chunk_id.startswith(body["document_id"] + ":") for s in sources)
    assert other["document_id"] not in {s.chunk_id.split(":")[0] for s in sources}


@pytest.mark.parametrize("chunks", [1, 5, 19, 20])
def test_quiz_with_20_or_fewer_chunks_sends_all_in_order(
    quiz_recorder: QuizRecorder, chunks: int
) -> None:
    body = upload_chunks(chunks)

    assert make_quiz(body["document_id"], count=1).status_code == 200

    ids = [s.chunk_id for s in quiz_recorder.calls[0][0]]
    assert ids == [f"{body['document_id']}:{i}" for i in range(chunks)]


# ---------- 13.3: OpenAI errors give 502 and save nothing ----------


@pytest.mark.parametrize("error", openai_errors(), ids=lambda e: type(e).__name__)
def test_upload_openai_error_returns_502(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr("app.main.create_embeddings", raiser(error))

    response = upload("notes.txt", numbered_text(3), "text/plain")

    assert response.status_code == 502
    assert isinstance(response.json()["detail"], str)
    assert client.get("/documents", auth=AUTH).json() == []


@pytest.mark.parametrize("error", openai_errors(), ids=lambda e: type(e).__name__)
def test_answers_openai_error_returns_502(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    upload_chunks(3)
    monkeypatch.setattr("app.main.generate_answer", raiser(error))

    response = client.post("/answers", json={"question": "what?"}, auth=AUTH)

    assert response.status_code == 502
    assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize("error", openai_errors(), ids=lambda e: type(e).__name__)
def test_answers_embedding_error_returns_502(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    upload_chunks(3)
    monkeypatch.setattr("app.main.create_embeddings", raiser(error))

    response = client.post("/answers", json={"question": "what?"}, auth=AUTH)

    assert response.status_code == 502
    assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize("error", openai_errors(), ids=lambda e: type(e).__name__)
def test_quiz_openai_error_returns_502(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    body = upload_chunks(3)
    monkeypatch.setattr("app.main.generate_quiz", raiser(error))

    response = make_quiz(body["document_id"])

    assert response.status_code == 502
    assert isinstance(response.json()["detail"], str)


@pytest.mark.parametrize("error", openai_errors(), ids=lambda e: type(e).__name__)
def test_grade_openai_error_returns_502_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    body = upload_chunks(3)
    monkeypatch.setattr("app.main.grade_answer", raiser(error))

    response = client.post(
        "/quiz/grade",
        json={"question": "q?", "chunk_id": body["chunks"][0]["chunk_id"], "answer": "a"},
        auth=AUTH,
    )

    assert response.status_code == 502
    assert isinstance(response.json()["detail"], str)
    attempts_are_empty()


# ---------- 13.4: any PDF reading error is a 400 ----------


def broken_reader(error: Exception):
    class BrokenReader:
        def __init__(self, *args: object, **kwargs: object) -> None:
            raise error

    return BrokenReader


@pytest.mark.parametrize(
    "error",
    [
        NotImplementedError("filter"),
        AttributeError("x"),
        ValueError("x"),
        TypeError("x"),
        pypdf.errors.DependencyError("cryptography"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_pdf_reader_error_returns_400(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr("app.documents.PdfReader", broken_reader(error))

    response = upload("a.pdf", b"%PDF-1.4 anything", "application/pdf")

    assert response.status_code == 400
    assert response.json()["detail"] == "File is not a readable PDF"


def test_pdf_with_unknown_filter_returns_400() -> None:
    data = (FIXTURES / "two_pages.pdf").read_bytes()
    assert b"/FlateDecode" in data
    data = data.replace(b"/FlateDecode", b"/lateDecode")

    response = upload("a.pdf", data, "application/pdf")

    assert response.status_code == 400
    assert response.json()["detail"] == "File is not a readable PDF"


# ---------- 13.5: whitespace only ----------


@pytest.mark.parametrize("data", [b"   \n\t ", b" ", b"\n\n\n", b"\r\n  \r\n"])
def test_whitespace_only_text_upload_returns_400(data: bytes) -> None:
    response = upload("blank.txt", data, "text/plain")

    assert response.status_code == 400
    assert client.get("/documents", auth=AUTH).json() == []


# ---------- website helpers ----------


class FakeHttp:
    def __init__(self, response: object) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, str] | None]] = []

    def __call__(self, url: str, headers: dict[str, str] | None = None) -> object:
        self.calls.append((url, headers))
        return self.response


def reply(
    body: bytes = b"<p>Hello world.</p>",
    content_type: str | None = "text/html; charset=utf-8",
    extra: dict[str, str] | None = None,
) -> types.SimpleNamespace:
    headers = dict(extra or {})
    if content_type is not None:
        headers["content-type"] = content_type
    return types.SimpleNamespace(status_code=200, headers=headers, content=body)


def install(
    monkeypatch: pytest.MonkeyPatch,
    response: object,
    hosts: dict[str, list[str]] | None = None,
) -> FakeHttp:
    fake = FakeHttp(response)
    table = hosts or {}
    monkeypatch.setattr("app.sources.http_get", fake)
    monkeypatch.setattr(
        "app.sources.resolve_host", lambda host: table.get(host, [PUBLIC_IP])
    )
    return fake


def add_page(url: str = "http://example.com/page"):
    return client.post("/documents/url", json={"url": url}, auth=AUTH)


@pytest.mark.parametrize(
    "html", [b"<p>   </p>", b"<html><body>\n \t\n</body></html>", b"   "]
)
def test_whitespace_only_page_returns_400(
    monkeypatch: pytest.MonkeyPatch, html: bytes
) -> None:
    # Guards behaviour that must not change (may already pass).
    install(monkeypatch, reply(html))

    assert add_page().status_code == 400
    assert client.get("/documents", auth=AUTH).json() == []


# ---------- 13.6: content types ----------


def test_website_pdf_is_read_as_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    data = (FIXTURES / "two_pages.pdf").read_bytes()
    install(monkeypatch, reply(data, "application/pdf"))

    response = add_page()

    assert response.status_code == 200
    for sentence in PDF_SENTENCES:
        assert sentence in response.json()["text"]


def test_website_pdf_that_cannot_be_read_returns_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch, reply(b"not a pdf at all", "application/pdf"))

    assert add_page().status_code == 400


@pytest.mark.parametrize(
    "content_type", ["text/plain", "text/plain; charset=utf-8", "TEXT/PLAIN"]
)
def test_website_plain_text_is_read_as_text(
    monkeypatch: pytest.MonkeyPatch, content_type: str
) -> None:
    install(monkeypatch, reply(b"Plain <b>words</b> here.", content_type))

    response = add_page()

    assert response.status_code == 200
    assert response.json()["text"] == "Plain <b>words</b> here."


@pytest.mark.parametrize("content_type", ["text/html; charset=utf-8", "text/html", None])
def test_website_html_or_missing_type_is_read_as_html(
    monkeypatch: pytest.MonkeyPatch, content_type: str | None
) -> None:
    # Guards behaviour that must not change (may already pass).
    install(monkeypatch, reply(b"<html><body><p>Visible words.</p></body></html>", content_type))

    response = add_page()

    assert response.status_code == 200
    assert response.json()["text"] == "Visible words."


@pytest.mark.parametrize(
    "content_type", ["image/png", "application/octet-stream", "application/json", "video/mp4"]
)
def test_website_other_content_type_returns_415(
    monkeypatch: pytest.MonkeyPatch, content_type: str
) -> None:
    install(monkeypatch, reply(b"\x89PNG....", content_type))

    assert add_page().status_code == 415
    assert client.get("/documents", auth=AUTH).json() == []


# ---------- 13.7: encoding ----------


def test_website_request_asks_for_identity_encoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = install(monkeypatch, reply())

    assert add_page().status_code == 200

    headers = fake.calls[0][1] or {}
    assert {k.lower(): v for k, v in headers.items()}.get("accept-encoding") == "identity"


@pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "GZIP"])
def test_compressed_website_response_returns_502(
    monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    install(monkeypatch, reply(extra={"content-encoding": encoding}))

    assert add_page().status_code == 502
    assert client.get("/documents", auth=AUTH).json() == []


@pytest.mark.parametrize("extra", [{"content-encoding": "identity"}, {}])
def test_identity_or_missing_encoding_is_accepted(
    monkeypatch: pytest.MonkeyPatch, extra: dict[str, str]
) -> None:
    # Guards behaviour that must not change (may already pass).
    install(monkeypatch, reply(extra=extra))

    assert add_page().status_code == 200


# ---------- 13.8: IPv6 with IPv4 inside ----------


@pytest.mark.parametrize(
    "url",
    [
        "http://[64:ff9b::a9fe:a9fe]/",
        "http://[64:ff9b::808:808]/",
        "http://[::127.0.0.1]/",
        "http://[::a00:1]/",
    ],
)
def test_ipv6_with_embedded_ipv4_is_refused(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    fake = install(monkeypatch, reply())

    assert add_page(url).status_code == 400
    assert fake.calls == []


def test_host_name_resolving_to_nat64_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install(monkeypatch, reply(), hosts={"evil.example.com": ["64:ff9b::a00:1"]})

    assert add_page("http://evil.example.com/").status_code == 400
    assert fake.calls == []


# ---------- 13.9: delete while grading ----------


def test_grade_of_document_deleted_during_grading_returns_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = upload_chunks(2)

    def grade_and_delete(question: str, source_text: str, answer: str, key_points: list[str]) -> GradeResult:
        assert client.delete(f"/documents/{body['document_id']}", auth=AUTH).status_code == 204
        return GradeResult(score=2, feedback="ok", missing_points=[])

    monkeypatch.setattr("app.main.grade_answer", grade_and_delete)

    response = client.post(
        "/quiz/grade",
        json={"question": "q?", "chunk_id": body["chunks"][0]["chunk_id"], "answer": "a"},
        auth=AUTH,
    )

    assert response.status_code == 404
    attempts_are_empty()


def test_grade_of_existing_document_still_saves_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Guards behaviour that must not change.
    body = upload_chunks(2)
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda q, s, a, k: GradeResult(score=1, feedback="fb", missing_points=[]),
    )

    response = client.post(
        "/quiz/grade",
        json={"question": "q?", "chunk_id": body["chunks"][0]["chunk_id"], "answer": "a"},
        auth=AUTH,
    )

    assert response.status_code == 200
    assert len(client.get("/review", auth=AUTH).json()) == 1


# ---------- 13.10: benchmark ----------
# Interfaces the builder must add to benchmarks/quiz_grading.py (defined by these tests):
#   run_grading(cases: list[GradingCase], grade) -> tuple[list[int | None], int]
#       `grade(case) -> GradeResult | None` is passed in. Returns (scores, error_count).
#       `scores` has one entry per case, in order; None for a case whose grade returned
#       None or raised an exception. The run continues after a failure.
#   build_report(hotpot_cases, grading_cases, scores, error_count) -> dict
#       Has keys "hotpotqa_case_count" (len of hotpot_cases), "grading_case_count"
#       (len of grading_cases) and "error_count".


def grading_case(expected: int, name: str = "x") -> GradingCase:
    return GradingCase(
        dataset_id=name, question="q", source_text="s", answer="a", expected_score=expected
    )


def test_summary_with_no_wrong_answer_cases_reports_none() -> None:
    summary = summarize_grading([grading_case(2), grading_case(2)], [2, 1])

    assert summary["wrong_answer_accuracy"] is None
    assert summary["correct_answer_accuracy"] == 0.5
    assert summary["overall_accuracy"] == 0.5


def test_summary_with_no_correct_answer_cases_reports_none() -> None:
    summary = summarize_grading([grading_case(0), grading_case(0)], [0, 0])

    assert summary["correct_answer_accuracy"] is None
    assert summary["wrong_answer_accuracy"] == 1.0


def test_run_grading_counts_failed_grades_and_continues() -> None:
    from benchmarks.quiz_grading import run_grading

    cases = [grading_case(2, "a"), grading_case(0, "b"), grading_case(2, "c"), grading_case(0, "d")]
    seen: list[str] = []

    def grade(case: GradingCase) -> GradeResult | None:
        seen.append(case.dataset_id)
        if case.dataset_id == "b":
            return None
        if case.dataset_id == "c":
            raise openai.APITimeoutError(request=REQUEST)
        return GradeResult(score=case.expected_score, feedback="", missing_points=[])

    scores, errors = run_grading(cases, grade)

    assert seen == ["a", "b", "c", "d"]
    assert scores == [2, None, None, 0]
    assert errors == 2


def test_run_grading_with_no_failures_has_zero_errors() -> None:
    from benchmarks.quiz_grading import run_grading

    scores, errors = run_grading(
        [grading_case(2)], lambda case: GradeResult(score=2, feedback="", missing_points=[])
    )

    assert (scores, errors) == ([2], 0)


def test_report_names_hotpotqa_cases_and_grading_cases_separately() -> None:
    from benchmarks.quiz_grading import build_report

    hotpot = [
        HotpotQACase(
            dataset_id=f"id{n}",
            question="q",
            answer="a",
            documents=(BenchmarkDocument("T", ("s.",)),),
            supporting_document_titles=("T",),
        )
        for n in range(2)
    ]
    grading = [grading_case(2), grading_case(0), grading_case(2)]

    report = build_report(hotpot, grading, [2, 0, None], 1)

    assert report["hotpotqa_case_count"] == 2
    assert report["grading_case_count"] == 3
    assert report["error_count"] == 1
