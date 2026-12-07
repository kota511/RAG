"""Tests for SPEC.md sections 18 to 22 (study redesign)."""
import io
import json
import sqlite3
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from qdrant_client import QdrantClient, models

from app.answers import GeneratedAnswer
from app.documents import chunk_pages, chunk_text
from app.hybrid import fuse_with_rerank, reciprocal_rank_fusion, term_id
from app.claim_data import claim
from app.main import app, share_parts
from app.quiz import QUIZ_INSTRUCTIONS, GeneratedQuiz, GradeResult, QuizQuestion, TopicPlan, TopicStart, generate_quiz
from app.vector_store import COLLECTION_NAME, EMBEDDING_SIZE, KEYWORD_COLLECTION, generate_point_id

PASSWORD = "test-password"
AUTH = ("user", PASSWORD)
FIXTURES = Path(__file__).parent / "fixtures"
TWO_PAGES = (FIXTURES / "two_pages.pdf").read_bytes()  # page 1: photosynthesis, page 2: mitochondria


def unit_vector(position: int) -> list[float]:
    vector = [0.0] * EMBEDDING_SIZE
    vector[position] = 1.0
    return vector


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [unit_vector(0) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    store = QdrantClient(":memory:")
    store.close = lambda: None  # shared by every app start in a test
    monkeypatch.setattr("app.main.qdrant_client", store)
    return store


@pytest.fixture
def client(qdrant: QdrantClient) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


def upload_text(client: TestClient, text: str, name: str = "notes.txt") -> dict:
    response = client.post("/documents", files={"file": (name, text, "text/plain")}, auth=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def upload_pdf(client: TestClient, data: bytes = TWO_PAGES, name: str = "book.pdf") -> dict:
    response = client.post("/documents", files={"file": (name, data, "application/pdf")}, auth=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def chunk(client: TestClient, chunk_id: str) -> dict:
    response = client.get(f"/chunks/{chunk_id}", auth=AUTH)
    assert response.status_code == 200
    return response.json()


def sentences(count: int, word: str = "word") -> str:
    # Each sentence is about 300 characters, so 4 sentences make 2+ chunks.
    return " ".join(f"{word}{i} " + "x " * 140 + "end." for i in range(count))


def pdf_with_outline(entries: list[tuple[str, int]], parent: str | None = None) -> bytes:
    writer = PdfWriter()
    for page in PdfReader(io.BytesIO(TWO_PAGES)).pages:
        writer.add_page(page)
    top = writer.add_outline_item(title=parent, page_number=0) if parent else None
    for title, page_index in entries:
        writer.add_outline_item(title=title, page_number=page_index, parent=top)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


class FakeQuizModel:
    """Asks one question per supplied chunk (cycling) with a chosen quote."""

    def __init__(self) -> None:
        self.seen_chunk_ids: list[str] = []
        self.quote: str | None = None
        self.question_text = "What does the text say?"

    def __call__(self, sources, count, depth="mixed"):
        self.depth = depth
        self.seen_chunk_ids = [source.chunk_id for source in sources]
        return GeneratedQuiz(questions=[
            QuizQuestion(
                question=self.question_text,
                chunk_id=sources[i % len(sources)].chunk_id,
                quote=self.quote if self.quote is not None else sources[i % len(sources)].text[:30],
            )
            for i in range(count)
        ])


@pytest.fixture
def quiz_model(monkeypatch: pytest.MonkeyPatch) -> FakeQuizModel:
    fake = FakeQuizModel()
    monkeypatch.setattr("app.main.generate_quiz", fake)
    return fake


def grade(client: TestClient, chunk_id: str, score: int, monkeypatch, question: str = "Q?",
          missing: list[str] | None = None):
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda q, s, a, k: GradeResult(score=score, feedback="fb", missing_points=missing or []),
    )
    response = client.post(
        "/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "a"}, auth=AUTH
    )
    assert response.status_code == 200, response.text


def quiz(client: TestClient, document_id: str, **body):
    return client.post(f"/documents/{document_id}/quiz", json={"count": 1, **body}, auth=AUTH)


# ------------------------------------------------------------ 18.1 pages


def test_pdf_chunks_carry_their_page(client) -> None:
    document = upload_pdf(client)
    pages = [chunk(client, c["chunk_id"])["page"] for c in document["chunks"]]
    assert pages == [1, 2]


def test_text_chunks_have_no_page(client) -> None:
    document = upload_text(client, "Just text.")
    assert chunk(client, document["chunks"][0]["chunk_id"])["page"] is None


def test_short_page_end_goes_on_into_the_next_page() -> None:
    # 16 characters is less than half of 40, so the chunk is not cut at the page break.
    assert chunk_pages(["Aaaa aaaa. Bbbb.", "Cccc cccc."], chunk_size=40) == [
        ("Aaaa aaaa. Bbbb. Cccc cccc.", 1),
    ]


def test_short_page_end_stops_where_a_chapter_starts() -> None:
    assert chunk_pages(["Aaaa aaaa. Bbbb.", "Cccc cccc."], chunk_size=40, breaks={2}) == [
        ("Aaaa aaaa. Bbbb.", 1), ("Cccc cccc.", 2),
    ]


def test_a_short_last_page_of_a_chapter_stays_in_its_chapter(client, monkeypatch) -> None:
    monkeypatch.setattr("app.main.extract_pdf_pages", lambda contents: ["End of plants.", "Cells are small. " * 5])
    document = upload_pdf(client, pdf_with_outline([("Plants", 0), ("Cells", 1)]))
    topics = [chunk(client, c["chunk_id"])["topic"] for c in document["chunks"]]
    assert topics == ["Plants", "Cells"]


def test_chunk_of_half_size_ends_at_the_page_break() -> None:
    # 21 characters is at least half of 40, so the next page starts a new chunk.
    assert chunk_pages(["Aaaa aaaa. Bbbb bbbb.", "Cccc cccc."], chunk_size=40) == [
        ("Aaaa aaaa. Bbbb bbbb.", 1), ("Cccc cccc.", 2),
    ]


def test_chunk_of_exactly_half_size_ends_at_the_page_break() -> None:
    # 20 characters is exactly half of 40: the boundary is "at least", so the chunk ends here.
    assert chunk_pages(["Aaaa aaaa. Bbbb bbb.", "Cccc cccc."], chunk_size=40) == [
        ("Aaaa aaaa. Bbbb bbb.", 1), ("Cccc cccc.", 2),
    ]


def test_chunk_keeps_the_page_where_it_starts() -> None:
    # The first chunk goes on into page 2 and is then cut. The overlap ("Bbbb.") is from
    # page 1, so it is not repeated: the second chunk is all page 2 and says page 2.
    assert chunk_pages(["Aaaa aaaa. Bbbb.", "Cccc cccc cccc cccc."], chunk_size=34, overlap=10) == [
        ("Aaaa aaaa. Bbbb.", 1), ("Cccc cccc cccc cccc.", 2),
    ]


def test_empty_pages_still_count() -> None:
    assert chunk_pages(["", "Only text."]) == [("Only text.", 2)]


# ------------------------------------------------------------ 18.2 overlap


def test_overlap_repeats_last_sentences_in_next_chunk() -> None:
    text = "Aaaa aaaa. Bbbb bbbb. Cccc cccc. Dddd dddd."
    assert chunk_text(text, chunk_size=21) == ["Aaaa aaaa. Bbbb bbbb.", "Cccc cccc. Dddd dddd."]
    assert chunk_text(text, chunk_size=21, overlap=10) == [
        "Aaaa aaaa. Bbbb bbbb.", "Bbbb bbbb. Cccc cccc.", "Cccc cccc. Dddd dddd.",
    ]


def test_overlap_never_repeats_more_than_allowed() -> None:
    # The second sentence is longer than the overlap, so nothing is repeated.
    assert chunk_text("Short one. A much longer sentence here.", chunk_size=30, overlap=5) == [
        "Short one.", "A much longer sentence here.",
    ]


@pytest.mark.parametrize("overlap", [-1, 30])
def test_overlap_must_be_smaller_than_chunk_size(overlap: int) -> None:
    with pytest.raises(ValueError):
        chunk_text("some text", chunk_size=30, overlap=overlap)


# ------------------------------------------------------------ 18.3 / 18.4 quiz quotes


def test_question_with_internal_id_is_refused(client, quiz_model) -> None:
    document = upload_text(client, "Some text.")
    quiz_model.question_text = f"What is in chunk {document['document_id']}:0?"
    response = quiz(client, document["document_id"])
    assert response.status_code == 502
    assert response.json()["detail"] == "Quiz was invalid"


def test_quote_is_kept_when_it_is_in_the_chunk(client, quiz_model) -> None:
    document = upload_pdf(client)
    quiz_model.quote = "converts   sunlight\ninto chemical"  # spaces may differ
    [item] = quiz(client, document["document_id"]).json()["questions"]
    assert item["quote"] == "converts sunlight into chemical"
    assert item["page"] == 1
    assert item["topic"] == "Whole source"


@pytest.mark.parametrize("quote", ["Photosynthesis needs moonlight.", "x" * 401, ""])
def test_made_up_or_too_long_quote_is_dropped(client, quiz_model, quote: str) -> None:
    document = upload_text(client, "x" * 500)
    quiz_model.quote = quote
    [item] = quiz(client, document["document_id"]).json()["questions"]
    assert item["quote"] is None


# ------------------------------------------------------------ 18.5 missing points


def test_missing_points_are_saved_with_the_attempt(client, monkeypatch) -> None:
    document = upload_text(client, "Some text.")
    grade(client, document["chunks"][0]["chunk_id"], 1, monkeypatch, missing=["The date"])
    [item] = client.get("/review", auth=AUTH).json()
    assert item["missing_points"] == ["The date"]


def test_old_database_gets_the_missing_points_column(qdrant, tmp_path: Path) -> None:
    db = tmp_path / "study.db"
    with sqlite3.connect(db) as old:
        old.execute(
            "CREATE TABLE attempts (id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,"
            " chunk_id TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,"
            " score INTEGER NOT NULL, feedback TEXT NOT NULL, attempted_at TEXT NOT NULL)"
        )
        old.execute(
            "INSERT INTO attempts (document_id, chunk_id, question, answer, score, feedback,"
            " attempted_at) VALUES ('d', 'd:0', 'Q?', 'a', 0, 'fb', '2026-12-01T10:00:00+00:00')"
        )
    with TestClient(app) as started:
        # Rows from before accounts belong to nobody until they are claimed.
        assert started.get("/review", auth=AUTH).json() == []
        claim(str(db), qdrant, AUTH[0])
        [item] = started.get("/review", auth=AUTH).json()
    assert item["missing_points"] == []


# ------------------------------------------------------------ 18.6 PDF file


def test_pdf_file_is_served_and_deleted_with_the_document(client, tmp_path: Path) -> None:
    document = upload_pdf(client)
    url = f"/documents/{document['document_id']}/file"
    response = client.get(url, auth=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == TWO_PAGES
    assert client.get(url).status_code == 401

    assert client.delete(f"/documents/{document['document_id']}", auth=AUTH).status_code == 204
    assert client.get(url, auth=AUTH).status_code == 404
    assert list((tmp_path / "files").iterdir()) == []


@pytest.mark.parametrize("document_id", ["not-a-uuid", "..%2Fstudy.db", "3b844828-326f-4a64-b009-d699b3187a26"])
def test_no_file_for_unknown_ids(client, document_id: str) -> None:
    assert client.get(f"/documents/{document_id}/file", auth=AUTH).status_code == 404


def test_text_source_has_no_file(client) -> None:
    document = upload_text(client, "Some text.")
    assert client.get(f"/documents/{document['document_id']}/file", auth=AUTH).status_code == 404
    [summary] = client.get("/documents", auth=AUTH).json()
    assert summary["has_file"] is False


# ------------------------------------------------------------ 18.7 chunks


def test_unknown_chunk_is_404(client) -> None:
    assert client.get("/chunks/nope:0", auth=AUTH).status_code == 404


# ------------------------------------------------------------ 19.1 topics


def test_topics_come_from_the_pdf_bookmarks(client) -> None:
    document = upload_pdf(client, pdf_with_outline([("Plants", 0), ("Cells", 1)]))
    topics = [chunk(client, c["chunk_id"])["topic"] for c in document["chunks"]]
    assert topics == ["Plants", "Cells"]
    [summary] = client.get("/documents", auth=AUTH).json()
    assert summary["topics"] == ["Plants", "Cells"]


def test_pdf_part_vectors_start_with_the_book_and_chapter(client, qdrant, monkeypatch) -> None:
    embedded: list[str] = []
    monkeypatch.setattr("app.main.create_embeddings", lambda texts: embedded.extend(texts) or fake_embeddings(texts))
    document = upload_pdf(client, pdf_with_outline([("Plants", 0), ("Cells", 1)]), name="Biology Notes.pdf")

    assert [text.splitlines()[0] for text in embedded] == ["Biology Notes – Plants", "Biology Notes – Cells"]
    assert embedded[0].endswith(document["chunks"][0]["text"])
    # The stored text has no header: quotes and the PDF highlight match against it.
    assert chunk(client, document["chunks"][0]["chunk_id"])["text"].startswith("Photosynthesis")
    # The keyword index also gets the header words ("biology" is only in the file name).
    [point] = qdrant.retrieve(KEYWORD_COLLECTION, [generate_point_id(document["chunks"][0]["chunk_id"])], with_vectors=True)
    assert term_id("biology") in point.vector["bm25"].indices


def test_a_pdf_from_a_link_is_titled_with_its_file_name(client, monkeypatch) -> None:
    embedded: list[str] = []
    monkeypatch.setattr("app.main.create_embeddings", lambda texts: embedded.extend(texts) or fake_embeddings(texts))
    monkeypatch.setattr("app.main.fetch_page", lambda url: (pdf_with_outline([("Plants", 0)]), "application/pdf"))
    response = client.post("/documents/url", json={"url": "https://arxiv.org/pdf/2105.03011?v=2"}, auth=AUTH)
    assert response.status_code == 200, response.text
    assert embedded[0].splitlines()[0] == "2105.03011 – Plants"


def test_the_reranker_reads_the_pdf_part_header(client, monkeypatch) -> None:
    # The re-ranker reads the same text that was embedded, as in the QASPER measurement.
    upload_pdf(client, pdf_with_outline([("Plants", 0), ("Cells", 1)]), name="Biology Notes.pdf")
    scored: list[str] = []
    monkeypatch.setattr("app.main.rerank_scores", lambda query, texts: scored.extend(texts) or [0.0] * len(texts))
    monkeypatch.setattr("app.main.generate_answer", lambda question, sources: GeneratedAnswer(
        answer="ok", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id]))
    answer = client.post("/answers", json={"question": "photosynthesis", "limit": 2}, auth=AUTH).json()

    assert sorted(text.splitlines()[0] for text in scored) == ["Biology Notes – Cells", "Biology Notes – Plants"]
    assert "header" not in answer["citations"][0]  # the header is for search only


def test_text_part_vectors_have_no_header(client, monkeypatch) -> None:
    embedded: list[str] = []
    monkeypatch.setattr("app.main.create_embeddings", lambda texts: embedded.extend(texts) or fake_embeddings(texts))
    upload_text(client, "Just text.")
    assert embedded == ["Just text."]


def test_chunks_before_the_first_chapter_are_front_matter(client) -> None:
    document = upload_pdf(client, pdf_with_outline([("Cells", 1)]))
    topics = [chunk(client, c["chunk_id"])["topic"] for c in document["chunks"]]
    assert topics == ["Front matter", "Cells"]


def test_a_single_top_bookmark_uses_its_children(client) -> None:
    document = upload_pdf(client, pdf_with_outline([("Plants", 0), ("Cells", 1)], parent="The Book"))
    topics = [chunk(client, c["chunk_id"])["topic"] for c in document["chunks"]]
    assert topics == ["Plants", "Cells"]


def test_model_names_topics_without_bookmarks(client, monkeypatch) -> None:
    seen = []

    def fake_topics(chunk_starts):
        seen.extend(chunk_starts)
        # Out of order and a start that is not 0: the server sorts and fixes it.
        return TopicPlan(topics=[TopicStart(title="Later", first_chunk_index=2),
                                 TopicStart(title="Start", first_chunk_index=1)])

    monkeypatch.setattr("app.main.generate_topics", fake_topics)
    document = upload_text(client, sentences(14))
    topics = [chunk(client, c["chunk_id"])["topic"] for c in document["chunks"]]
    assert len(topics) >= 4
    assert topics[:3] == ["Start", "Start", "Later"]
    assert seen[0]["chunk_index"] == 0 and len(seen[0]["start"]) <= 200


@pytest.mark.parametrize("plan", [None, TopicPlan(topics=[TopicStart(title=" ", first_chunk_index=0),
                                                         TopicStart(title="X", first_chunk_index=99)])])
def test_bad_model_topics_give_one_topic(client, monkeypatch, plan) -> None:
    monkeypatch.setattr("app.main.generate_topics", lambda starts: plan)
    document = upload_text(client, sentences(14))
    assert {chunk(client, c["chunk_id"])["topic"] for c in document["chunks"]} == {"Whole source"}


def test_small_source_does_not_ask_the_model(client, monkeypatch) -> None:
    def must_not_run(starts):
        raise AssertionError("model called")

    monkeypatch.setattr("app.main.generate_topics", must_not_run)
    upload_text(client, "One short text.")


# ------------------------------------------------------------ 19.2 progress


def test_progress_shows_coverage_and_mastery_per_topic(client, monkeypatch) -> None:
    document = upload_pdf(client, pdf_with_outline([("Plants", 0), ("Cells", 1)]))
    plants, cells = (c["chunk_id"] for c in document["chunks"])
    grade(client, plants, 0, monkeypatch, question="A?")
    grade(client, plants, 1, monkeypatch, question="B?")  # latest for this chunk: 1

    [item] = client.get("/progress", auth=AUTH).json()
    assert item["attempt_count"] == 2  # the 12.4 fields stay
    assert (item["chunk_count"], item["covered_chunks"]) == (2, 1)
    assert item["coverage"] == pytest.approx(0.5)
    assert item["mastery"] == pytest.approx(1 / 4)  # (1 + 0) / (2 * 2 chunks)
    assert (item["questions_mastered"], item["questions_to_review"]) == (0, 2)
    assert item["topics"] == [
        {"title": "Plants", "chunk_count": 1, "covered_chunks": 1, "mastery": 0.5},
        {"title": "Cells", "chunk_count": 1, "covered_chunks": 0, "mastery": 0.0},
    ]


# ------------------------------------------------------------ 20 quiz modes


@pytest.fixture
def four_chunks(client) -> dict:
    document = upload_pdf(client, pdf_with_outline([("Plants", 0), ("Cells", 1)]))
    more = upload_text(client, sentences(4))  # a second source must never leak in
    assert len(more["chunks"]) >= 2
    return document


def test_thirty_questions_are_allowed(client, quiz_model) -> None:
    document = upload_text(client, "Some text.")
    assert len(quiz(client, document["document_id"], count=30).json()["questions"]) == 30


def test_new_mode_skips_answered_chunks(client, quiz_model, four_chunks, monkeypatch) -> None:
    plants, cells = (c["chunk_id"] for c in four_chunks["chunks"])
    grade(client, plants, 2, monkeypatch)
    assert quiz(client, four_chunks["document_id"], mode="new").status_code == 200
    assert quiz_model.seen_chunk_ids == [cells]

    grade(client, cells, 0, monkeypatch)
    response = quiz(client, four_chunks["document_id"], mode="new")
    assert response.status_code == 400
    assert "weak spots" in response.json()["detail"]


def test_weak_mode_uses_only_wrong_or_partly_right_chunks(client, quiz_model, four_chunks, monkeypatch) -> None:
    plants, cells = (c["chunk_id"] for c in four_chunks["chunks"])
    assert quiz(client, four_chunks["document_id"], mode="weak").status_code == 400
    grade(client, plants, 2, monkeypatch)
    grade(client, cells, 1, monkeypatch)
    assert quiz(client, four_chunks["document_id"], mode="weak").status_code == 200
    assert quiz_model.seen_chunk_ids == [cells]


def test_topic_mode(client, quiz_model, four_chunks) -> None:
    cells = four_chunks["chunks"][1]["chunk_id"]
    assert quiz(client, four_chunks["document_id"], mode="topic", topic="Cells").status_code == 200
    assert quiz_model.seen_chunk_ids == [cells]
    assert quiz(client, four_chunks["document_id"], mode="topic").status_code == 422
    assert quiz(client, four_chunks["document_id"], mode="topic", topic="Stars").status_code == 400


def test_deep_mode_takes_the_next_unanswered_chunks_in_order(client, quiz_model, monkeypatch) -> None:
    document = upload_text(client, sentences(90))
    ids = [c["chunk_id"] for c in document["chunks"]]
    assert len(ids) > 25
    grade(client, ids[0], 2, monkeypatch)
    assert quiz(client, document["document_id"], mode="deep").status_code == 200
    assert quiz_model.seen_chunk_ids == ids[1:21]


# ------------------------------------------------------------ 21 spaced repetition


def due(client, now: datetime, monkeypatch) -> dict:
    monkeypatch.setattr("app.main.utc_now", lambda: now)
    response = client.get("/due", auth=AUTH)
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize(("scores", "days"), [
    ([0], 0), ([1], 1), ([2], 3), ([2, 2], 7), ([2, 2, 2], 20), ([2, 2, 2, 2], 58),
    ([2, 2, 2, 2, 2], 174), ([2, 0], 0), ([0, 2], 3), ([2, 1], 1),
])
def test_next_review_time_follows_the_latest_answers(client, monkeypatch, scores, days) -> None:
    document = upload_text(client, "Some text.")
    for score in scores:
        grade(client, document["chunks"][0]["chunk_id"], score, monkeypatch, missing=["m"])
    now = datetime.now(timezone.utc)

    before = due(client, now + timedelta(days=days) - timedelta(minutes=1), monkeypatch)
    after = due(client, now + timedelta(days=days, minutes=1), monkeypatch)

    if days:
        assert before["items"] == [] and before["due_count"] == 0
        assert before["next_due_at"] is not None
    [item] = after["items"]
    assert after["due_count"] == 1 and after["next_due_at"] is None
    assert item["attempt_count"] == len(scores)
    assert item["missing_points"] == ["m"]


def test_due_list_is_most_overdue_first_and_limited(client, monkeypatch) -> None:
    document = upload_text(client, "Some text.")
    chunk_id = document["chunks"][0]["chunk_id"]
    grade(client, chunk_id, 1, monkeypatch, question="Older partly right")
    grade(client, chunk_id, 0, monkeypatch, question="Newer wrong")
    body = due(client, datetime.now(timezone.utc) + timedelta(days=2), monkeypatch)
    # Wrong is due at once; partly right one day later, so it is less overdue.
    assert [item["question"] for item in body["items"]] == ["Newer wrong", "Older partly right"]
    monkeypatch.setattr("app.main.utc_now", lambda: datetime.now(timezone.utc) + timedelta(days=2))
    assert len(client.get("/due", params={"limit": 1}, auth=AUTH).json()["items"]) == 1
    assert client.get("/due", params={"limit": 0}, auth=AUTH).status_code == 422


# ------------------------------------------------------------ 22.1 hybrid search


def test_rrf_adds_one_over_60_plus_rank() -> None:
    fused = reciprocal_rank_fusion([["a", "b"], ["b", "c"]])
    assert list(fused) == ["b", "a", "c"]
    assert fused["b"] == pytest.approx(1 / 62 + 1 / 61)
    assert fused["a"] == pytest.approx(1 / 61)


def test_rerank_vote_can_keep_a_part_the_reranker_scores_low() -> None:
    rankings = [["a", "b", "c"], ["a", "b", "c"]]
    scores = {"a": -9.0, "b": 5.0, "c": -9.0}  # re-ranker order: b, a, c
    # a: 1/61 + 1/61 + 1/62 beats b: 1/62 + 1/62 + 1/61, so a stays first even with a low score.
    assert [key for key, _ in fuse_with_rerank(rankings, scores, limit=3)] == ["a", "b", "c"]
    assert [key for key, _ in fuse_with_rerank(rankings, scores, limit=2)] == ["a", "b"]


def test_rerank_vote_ignores_keys_the_reranker_never_read() -> None:
    # "ghost": a keyword hit whose main record is gone (for example a delete in progress).
    rankings = [["a", "b"], ["ghost", "a"]]
    assert [key for key, _ in fuse_with_rerank(rankings, {"a": 1.0, "b": 0.5}, limit=3)] == ["a", "b"]


def test_keyword_search_finds_a_rare_term_that_meaning_search_ranks_low(client, monkeypatch) -> None:
    # Meaning search: the query looks like "caching" texts, not like the Memcached one.
    def embeddings(texts):
        return [unit_vector(1) if "get and set" in text else unit_vector(0) for text in texts]

    monkeypatch.setattr("app.main.create_embeddings", embeddings)
    for i in range(5):
        upload_text(client, f"Caching note {i} about general cache ideas.", name=f"n{i}.txt")
    rare = upload_text(client, "Memcached offers a simple get and set API.", name="rare.txt")
    seen = []

    def answer(question, sources):
        seen.extend(source.chunk_id for source in sources)
        return GeneratedAnswer(answer="ok", has_sufficient_context=True,
                               cited_chunk_ids=[sources[0].chunk_id])

    monkeypatch.setattr("app.main.generate_answer", answer)

    question = "What does Memcached offer?"
    meaning_only = client.get("/semantic-search", params={"query": question, "limit": 2}, auth=AUTH).json()
    # limit 2: each search fetches 8 candidates, so the rare chunk is in both
    # lists (meaning rank 6, keyword rank 1) and beats the top meaning-only
    # chunk: 1/66 + 1/61 > 1/61 + 0.
    response = client.post("/answers", json={"question": question, "limit": 2}, auth=AUTH)

    assert rare["document_id"] not in {result["document_id"] for result in meaning_only}
    assert seen[0] == rare["chunks"][0]["chunk_id"]
    # The test re-ranker keeps the fused order, so its vote adds 1 / 61 to the first chunk.
    assert response.json()["citations"][0]["score"] == pytest.approx(1 / 61 + 1 / 66 + 1 / 61)


def test_reranker_vote_breaks_a_tie_between_the_two_searches(client, monkeypatch) -> None:
    question = "cache note"
    # Meaning search ranks "idea" first; keyword search ranks "note" first (both words, twice): a tie.
    monkeypatch.setattr("app.main.create_embeddings", lambda texts: [
        unit_vector(0) if "idea" in text or text == question else unit_vector(1) for text in texts
    ])
    upload_text(client, "A cache idea.", name="idea.txt")
    note = upload_text(client, "Cache note, cache note.", name="note.txt")
    scored: list[list[str]] = []

    def scores(query, texts):
        scored.append(texts)
        return [9.0 if "note" in text else 1.0 for text in texts]

    sources_seen = []

    def answer(question, sources):
        sources_seen.extend(source.chunk_id for source in sources)
        return GeneratedAnswer(answer="ok", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id])

    monkeypatch.setattr("app.main.rerank_scores", scores)
    monkeypatch.setattr("app.main.generate_answer", answer)
    client.post("/answers", json={"question": question, "limit": 1}, auth=AUTH)

    assert sorted(scored[0]) == ["A cache idea.", "Cache note, cache note."]  # all candidates, not only `limit`
    assert sources_seen == [note["chunks"][0]["chunk_id"]]


def test_keyword_hit_without_a_main_point_is_skipped(client, qdrant, monkeypatch) -> None:
    gone = upload_text(client, "Memcached offers a simple get and set API.", name="gone.txt")
    kept = upload_text(client, "Other cache text.", name="kept.txt")
    # The keyword index still has the part, but the main collection lost it.
    qdrant.delete(COLLECTION_NAME, points_selector=[generate_point_id(gone["chunks"][0]["chunk_id"])], wait=True)
    seen = []

    def answer(question, sources):
        seen.extend(source.chunk_id for source in sources)
        return GeneratedAnswer(answer="ok", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id])

    monkeypatch.setattr("app.main.generate_answer", answer)
    response = client.post("/answers", json={"question": "Memcached"}, auth=AUTH)

    assert response.status_code == 200
    assert seen == [kept["chunks"][0]["chunk_id"]]


def test_keyword_hit_whose_main_part_is_another_users_never_reaches_the_answer(client, qdrant, monkeypatch) -> None:
    upload_text(client, "Our cache text.", name="mine.txt")
    foreign = client.post("/documents", files={"file": ("theirs.txt", "Memcached secret of the other user.", "text/plain")},
                          auth=("other", PASSWORD)).json()
    foreign_id = foreign["chunks"][0]["chunk_id"]
    # Break the keyword copy only: it now says "user" while the main part still says "other".
    qdrant.set_payload(
        KEYWORD_COLLECTION, {"user_id": "user"},
        points=models.Filter(must=[models.FieldCondition(key="chunk_id", match=models.MatchValue(value=foreign_id))]),
        wait=True,
    )
    seen = []

    def answer(question, sources):
        seen.extend(source.chunk_id for source in sources)
        return GeneratedAnswer(answer="ok", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id])

    monkeypatch.setattr("app.main.generate_answer", answer)
    response = client.post("/answers", json={"question": "Memcached"}, auth=AUTH)

    assert response.status_code == 200
    assert seen and foreign_id not in seen


def test_delete_removes_keyword_vectors(client, qdrant) -> None:
    document = upload_text(client, "Unique keyword text.")
    assert qdrant.count(KEYWORD_COLLECTION).count == 1
    client.delete(f"/documents/{document['document_id']}", auth=AUTH)
    assert qdrant.count(KEYWORD_COLLECTION).count == 0


# ------------------------------------------------------------ 22.3 follow-up questions


@pytest.fixture
def answer_model(monkeypatch) -> list[str]:
    questions: list[str] = []

    def answer(question, sources):
        questions.append(question)
        return GeneratedAnswer(answer=f"About {question}", has_sufficient_context=True,
                               cited_chunk_ids=[sources[0].chunk_id])

    monkeypatch.setattr("app.main.generate_answer", answer)
    return questions


def test_follow_up_is_rewritten_with_the_chat(client, answer_model, monkeypatch) -> None:
    upload_text(client, "Read-through cache text.")
    calls = []

    def rewrite(question, history):
        calls.append((question, history))
        return "Explain read-through caching simply"

    monkeypatch.setattr("app.main.rewrite_question", rewrite)
    first = {"question": "What is a read-through cache?", "use_chat_history": True}
    client.post("/answers", json=first, auth=AUTH)  # no chat yet: not rewritten
    client.post("/answers", json={"question": "Explain that simply", "use_chat_history": True}, auth=AUTH)

    assert answer_model == ["What is a read-through cache?", "Explain read-through caching simply"]
    [(question, history)] = calls
    assert question == "Explain that simply"
    assert history[0]["question"] == "What is a read-through cache?"
    saved = [m["question"] for m in client.get("/chat", auth=AUTH).json()]
    assert saved == ["What is a read-through cache?", "Explain that simply"]


def test_no_rewrite_without_the_flag(client, answer_model, monkeypatch) -> None:
    upload_text(client, "Some text.")
    monkeypatch.setattr("app.main.rewrite_question", lambda q, h: pytest.fail("rewritten"))
    client.post("/answers", json={"question": "first"}, auth=AUTH)
    client.post("/answers", json={"question": "second"}, auth=AUTH)
    assert answer_model == ["first", "second"]


def test_saved_attempt_rows_keep_missing_points_as_json(client, monkeypatch, tmp_path) -> None:
    document = upload_text(client, "Some text.")
    grade(client, document["chunks"][0]["chunk_id"], 0, monkeypatch, missing=["A", "B"])
    with sqlite3.connect(tmp_path / "study.db") as db:
        [(stored,)] = db.execute("SELECT missing_points FROM attempts").fetchall()
    assert json.loads(stored) == ["A", "B"]


# ------------------------------------------------------------ 22.4 benchmark options


def test_benchmark_hybrid_option_uses_keywords(tmp_path: Path) -> None:
    from benchmarks.hotpotqa_dataset import BenchmarkDocument, HotpotQACase
    from benchmarks.hotpotqa_retrieval import create_report, evaluate_retrieval_case

    case = HotpotQACase(
        dataset_id="c1",
        question="Who founded Zorblax?",
        answer="x",
        documents=(
            BenchmarkDocument(title="Other", sentences=("A company history.",)),
            BenchmarkDocument(title="Zorblax", sentences=("Zorblax was founded in 1990.",)),
        ),
        supporting_document_titles=("Zorblax",),
    )

    def embeddings(texts):  # meaning search prefers "Other"
        return [unit_vector(1) if "1990" in text else unit_vector(0) for text in texts]

    dense = evaluate_retrieval_case(case, limit=1, embedding_function=embeddings)
    hybrid = evaluate_retrieval_case(case, limit=1, embedding_function=embeddings, hybrid=True)

    assert dense.retrieved_chunks[0].document_title == "Other"
    assert hybrid.retrieved_chunks[0].document_title == "Zorblax"
    assert hybrid.retrieved_chunks[0].score == pytest.approx(1 / 61 + 1 / 62)
    config = create_report([hybrid], chunk_size=300, overlap=60, hybrid=True)["config"]
    assert (config["chunk_size"], config["chunk_overlap"]) == (300, 60)
    assert config["retrieval"].startswith("hybrid")


# ------------------------------------------------------------ review fixes


def test_old_chunks_get_keyword_vectors_at_start_up(qdrant, monkeypatch) -> None:
    from qdrant_client import models

    from app.vector_store import COLLECTION_NAME, ensure_collection, generate_point_id

    # A chunk stored by the previous version: no page, no topic, no keyword vector.
    ensure_collection(qdrant)
    qdrant.upsert(COLLECTION_NAME, points=[models.PointStruct(
        id=generate_point_id("old:0"), vector=unit_vector(1),
        payload={"document_id": "old", "chunk_id": "old:0", "chunk_index": 0, "text": "Memcached old notes."},
    )])
    with TestClient(app) as started:
        assert qdrant.count(KEYWORD_COLLECTION).count == 1
        assert started.get("/search", params={"query": "memcached"}, auth=AUTH).json() == []
        claim(app.state.db_path, qdrant, AUTH[0])
        hits = started.get("/search", params={"query": "memcached"}, auth=AUTH).json()
    assert hits[0]["chunk_id"] == "old:0"


def test_lexical_search_results_carry_the_page(client) -> None:
    upload_pdf(client)
    [hit] = client.get("/search", params={"query": "mitochondria"}, auth=AUTH).json()
    assert hit["page"] == 2


def test_page_is_checked_for_a_new_version_each_time(client) -> None:
    response = client.get("/", auth=AUTH)
    assert response.headers["cache-control"] == "no-cache"
    assert "etag" in response.headers


# ------------------------------------------------------------ quiz over several sources, depth, size


def sources_quiz(client: TestClient, document_ids: list[str], **body):
    return client.post("/quiz", json={"count": None, "document_ids": document_ids, **body}, auth=AUTH)


@pytest.mark.parametrize("sizes", [[5], [50], [3, 4], [100, 3], [1, 1, 40], [7] * 25, [30, 30, 30]])
def test_share_parts_fits_the_limit_and_skips_no_source(sizes: list[int]) -> None:
    shares = share_parts(sizes, 20)
    assert len(shares) == len(sizes)
    assert sum(shares) == min(20, sum(sizes))  # use the whole limit when there is enough
    assert all(0 <= share <= size for share, size in zip(shares, sizes))
    if len(sizes) <= 20:
        assert all(share >= 1 for share in shares)  # a small source is never left out


def test_quiz_over_two_sources_uses_both_and_names_each_source(client, quiz_model) -> None:
    big = upload_text(client, sentences(90), "big.txt")
    small = upload_text(client, sentences(4), "small.txt")
    response = sources_quiz(client, [big["document_id"], small["document_id"]])
    assert response.status_code == 200, response.text
    small_ids = {c["chunk_id"] for c in small["chunks"]}
    assert len(quiz_model.seen_chunk_ids) == 20
    assert small_ids & set(quiz_model.seen_chunk_ids)
    owners = {c["chunk_id"]: d["document_id"] for d in (big, small) for c in d["chunks"]}
    assert all(q["document_id"] == owners[q["chunk_id"]] for q in response.json()["questions"])


def test_empty_count_asks_one_question_per_part(client, quiz_model, four_chunks) -> None:
    response = sources_quiz(client, [four_chunks["document_id"]])
    assert len(response.json()["questions"]) == len(four_chunks["chunks"])
    assert quiz(client, four_chunks["document_id"], count=None).status_code == 200


def test_sources_quiz_checks_its_input(client, quiz_model, four_chunks) -> None:
    other = upload_text(client, "Other text.")
    ids = [four_chunks["document_id"], other["document_id"]]
    assert sources_quiz(client, ids, mode="topic", topic="Cells").status_code == 422
    assert sources_quiz(client, []).status_code == 422
    assert sources_quiz(client, [four_chunks["document_id"], "unknown"]).status_code == 404
    assert sources_quiz(client, [four_chunks["document_id"]] * 2).status_code == 200  # repeats are merged


def test_depth_is_sent_to_the_model(client, quiz_model, four_chunks) -> None:
    sources_quiz(client, [four_chunks["document_id"]], depth="apply")
    assert quiz_model.depth == "apply"
    assert sources_quiz(client, [four_chunks["document_id"]], depth="deepest").status_code == 422


def test_mixed_depth_keeps_the_measured_prompt(monkeypatch) -> None:
    seen = []
    monkeypatch.setattr("app.quiz.parse_structured", lambda instructions, data, schema: seen.append(instructions))
    generate_quiz([], 1)
    generate_quiz([], 1, "why")
    assert seen[0] == QUIZ_INSTRUCTIONS
    assert seen[1].startswith(QUIZ_INSTRUCTIONS) and "Depth: ask why or how" in seen[1]
