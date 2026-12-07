"""Tests for SPEC.md 24.19 to 24.22: front and back matter are not study topics."""
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.answers import GeneratedAnswer
from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion, TopicPlan, TopicStart
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
AUTH = ("user", PASSWORD)


# ------------------------------------------------------------ 24.19 the pure rule


@pytest.fixture
def study_topics() -> Callable[[list[str], str], list[str]]:
    # Imported here so the endpoint tests still run before app/topics.py exists.
    from app.topics import study_topics as function

    return function


EXACT_ONLY = {"contents", "index", "cover", "bibliography", "references"}  # 24.19: nothing may follow these


def spellings(word: str) -> list[str]:
    plain = [word, word.upper(), word.lower(), f"1. {word}", f"12 - {word}", f"  ({word})  "]
    if word.lower() in EXACT_ONLY:
        return plain
    return plain + [f"{word}: Notes", f"{word} to the Second Edition"]


FRONT_BACK_WORDS = [
    "Foreword", "Preface", "Afterword", "Acknowledgements", "Acknowledgments", "Contents",
    "Table of Contents", "Index", "Copyright", "About the Author", "About the Authors",
    "Dedication", "Title Page", "Cover", "Bibliography", "References", "Praise for", "Also by",
]


@pytest.mark.parametrize("word", FRONT_BACK_WORDS)
def test_every_listed_word_is_dropped_in_every_spelling(study_topics, word: str) -> None:
    for title in spellings(word):
        assert study_topics(["Plants", title, "Cells"], "book.pdf") == ["Plants", "Cells"], title


@pytest.mark.parametrize("title", ["Front matter", "front matter", "FRONT MATTER", "3. Front matter"])
def test_front_matter_is_dropped(study_topics, title: str) -> None:
    assert study_topics(["Plants", title], "book.pdf") == ["Plants"]


@pytest.mark.parametrize("title", [
    "Introduction", "INTRODUCTION", "Appendix A", "Appendix", "Glossary", "Database Index Design",
    "The Cover Story of X", "A Preface to Logic", "Chapter 1: Indexes", "Plants", "Notes on References",
    "Front matter of the Mind",
])
def test_study_titles_stay(study_topics, title: str) -> None:
    assert study_topics([title, "Foreword"], "book.pdf") == [title]


def test_the_order_is_kept(study_topics) -> None:
    topics = ["Foreword", "Zebras", "Appendix A", "Index", "Apples", "Glossary", "Afterword", "Mangoes"]
    assert study_topics(topics, "book.pdf") == ["Zebras", "Appendix A", "Apples", "Glossary", "Mangoes"]


def test_a_title_equal_to_the_file_name_without_extension_is_dropped(study_topics) -> None:
    topics = ["System Design Interview: An Insider's Guide", "Scaling", "Caching"]
    assert study_topics(topics, "System Design Interview An Insider's Guide.pdf") == ["Scaling", "Caching"]


def test_the_file_name_match_uses_letters_and_digits_only(study_topics) -> None:
    assert study_topics(["Deep-Learning (2nd ed)!", "Layers"], "Deep Learning 2nd ed.pdf") == ["Layers"]
    assert study_topics(["Deep Learning 3rd ed", "Layers"], "Deep Learning 2nd ed.pdf") == [
        "Deep Learning 3rd ed", "Layers"]


def test_a_file_name_without_an_extension_works(study_topics) -> None:
    assert study_topics(["Rust Handbook", "Ownership"], "Rust Handbook") == ["Ownership"]
    assert study_topics(["Rust Handbook", "Ownership"], "Go Handbook") == ["Rust Handbook", "Ownership"]


def test_a_title_that_only_contains_the_file_name_stays(study_topics) -> None:
    assert study_topics(["Rust Handbook Revisited", "Ownership"], "Rust Handbook.pdf") == [
        "Rust Handbook Revisited", "Ownership"]


def test_when_every_title_would_be_dropped_the_input_comes_back_unchanged(study_topics) -> None:
    topics = ["Foreword", "1. Preface", "AFTERWORD", "Index"]
    assert study_topics(topics, "book.pdf") == topics
    assert study_topics(["Front matter"], "book.pdf") == ["Front matter"]
    assert study_topics(["Rust Handbook"], "Rust Handbook.pdf") == ["Rust Handbook"]


def test_an_empty_list_gives_an_empty_list(study_topics) -> None:
    assert study_topics([], "book.pdf") == []


def test_the_input_list_is_not_changed(study_topics) -> None:
    topics = ["Foreword", "Plants"]
    study_topics(topics, "book.pdf")
    assert topics == ["Foreword", "Plants"]


# ------------------------------------------------------------ endpoints


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    with TestClient(app) as test_client:
        yield test_client


class FakeQuizModel:
    def __init__(self) -> None:
        self.seen_chunk_ids: list[str] = []

    def __call__(self, sources, count, depth="mixed"):
        self.seen_chunk_ids = [source.chunk_id for source in sources]
        return GeneratedQuiz(questions=[
            QuizQuestion(question="What?", chunk_id=sources[i % len(sources)].chunk_id,
                         quote=sources[i % len(sources)].text[:30])
            for i in range(count)
        ])


@pytest.fixture
def quiz_model(monkeypatch: pytest.MonkeyPatch) -> FakeQuizModel:
    fake = FakeQuizModel()
    monkeypatch.setattr("app.main.generate_quiz", fake)
    return fake


def sentences(count: int) -> str:
    return " ".join(f"word{i} " + "x " * 140 + "end." for i in range(count))


def upload_book(client: TestClient, monkeypatch, titles: list[str], name: str = "book.txt") -> dict:
    """Upload a text of 5 parts. Part k gets titles[k]; the last title also covers the rest."""
    monkeypatch.setattr("app.main.generate_topics", lambda starts: TopicPlan(
        topics=[TopicStart(title=title, first_chunk_index=index) for index, title in enumerate(titles)]))
    response = client.post("/documents", files={"file": (name, sentences(14), "text/plain")}, auth=AUTH)
    assert response.status_code == 200, response.text
    document = response.json()
    assert len(document["chunks"]) == 5
    document["topic_of"] = {
        c["chunk_id"]: client.get(f"/chunks/{c['chunk_id']}", auth=AUTH).json()["topic"] for c in document["chunks"]
    }
    return document


MIXED = ["Foreword", "Plants", "Cells", "AFTERWORD", "Index"]
STUDY = ["Plants", "Cells"]


def chunk_ids(document: dict, *titles: str) -> list[str]:
    return [c["chunk_id"] for c in document["chunks"] if document["topic_of"][c["chunk_id"]] in titles]


def grade(client: TestClient, chunk_id: str, score: int, monkeypatch, question: str = "Q?") -> None:
    monkeypatch.setattr("app.main.grade_answer",
                        lambda *args: GradeResult(score=score, feedback="fb", missing_points=[]))
    response = client.post("/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "a"}, auth=AUTH)
    assert response.status_code == 200, response.text


def quiz(client: TestClient, document_id: str, **body):
    return client.post(f"/documents/{document_id}/quiz", json={"count": 5, **body}, auth=AUTH)


def sources_quiz(client: TestClient, document_ids: list[str], **body):
    return client.post("/quiz", json={"count": None, "document_ids": document_ids, **body}, auth=AUTH)


# ------------------------------------------------------------ 24.20 topic lists


def test_document_lists_show_only_study_topics(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    [summary] = client.get("/documents", auth=AUTH).json()
    assert summary["topics"] == STUDY
    detail = client.get(f"/documents/{document['document_id']}", auth=AUTH).json()
    assert detail["topics"] == STUDY


def test_the_filter_uses_each_sources_own_file_name(client, monkeypatch) -> None:
    name = "System Design Interview An Insider's Guide.txt"
    titles = ["System Design Interview: An Insider's Guide", "Scaling", "Caching", "Index", "Queues"]
    upload_book(client, monkeypatch, titles, name)
    upload_book(client, monkeypatch, titles, "other.txt")
    by_name = {d["filename"]: d["topics"] for d in client.get("/documents", auth=AUTH).json()}
    assert by_name[name] == ["Scaling", "Caching", "Queues"]
    assert by_name["other.txt"] == [titles[0], "Scaling", "Caching", "Queues"]


def test_titles_are_matched_in_every_spelling_through_the_api(client, monkeypatch) -> None:
    upload_book(client, monkeypatch, ["1. Preface", "Introduction", "About the Author", "Glossary", "Table of Contents"])
    [summary] = client.get("/documents", auth=AUTH).json()
    assert summary["topics"] == ["Introduction", "Glossary"]


def test_stored_parts_keep_their_titles(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    assert [document["topic_of"][c["chunk_id"]] for c in document["chunks"]] == MIXED


# ------------------------------------------------------------ 24.21 quizzes


def test_a_spread_quiz_uses_only_study_parts(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    response = sources_quiz(client, [document["document_id"]])
    assert response.status_code == 200, response.text
    assert sorted(quiz_model.seen_chunk_ids) == sorted(chunk_ids(document, *STUDY))
    assert {q["chunk_id"] for q in response.json()["questions"]} <= set(chunk_ids(document, *STUDY))


def test_a_deep_quiz_uses_only_study_parts_in_order(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    assert quiz(client, document["document_id"], mode="deep").status_code == 200
    assert quiz_model.seen_chunk_ids == chunk_ids(document, *STUDY)


def test_a_new_quiz_skips_front_matter_and_answered_parts(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    plants = chunk_ids(document, "Plants")[0]
    grade(client, plants, 2, monkeypatch)
    assert quiz(client, document["document_id"], mode="new").status_code == 200
    assert quiz_model.seen_chunk_ids == chunk_ids(document, "Cells")


def test_a_new_quiz_is_refused_when_only_front_matter_is_left(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    for chunk_id in chunk_ids(document, *STUDY):
        grade(client, chunk_id, 2, monkeypatch)
    assert quiz(client, document["document_id"], mode="new").status_code == 400
    assert quiz(client, document["document_id"], mode="deep").status_code == 400


def test_a_weak_quiz_ignores_weak_front_matter(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    foreword = chunk_ids(document, "Foreword")[0]
    cells = chunk_ids(document, "Cells")[0]
    grade(client, foreword, 0, monkeypatch)
    assert quiz(client, document["document_id"], mode="weak").status_code == 400
    grade(client, cells, 1, monkeypatch)
    assert quiz(client, document["document_id"], mode="weak").status_code == 200
    assert quiz_model.seen_chunk_ids == [cells]


@pytest.mark.parametrize("dropped", ["Foreword", "AFTERWORD", "Index"])
def test_a_topic_quiz_on_a_dropped_topic_is_refused_like_an_unknown_topic(client, quiz_model, monkeypatch, dropped) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    refused = quiz(client, document["document_id"], mode="topic", topic=dropped)
    unknown = quiz(client, document["document_id"], mode="topic", topic="Stars")
    assert refused.status_code == unknown.status_code == 400
    assert refused.json() == unknown.json()
    assert sources_quiz(client, [document["document_id"]], mode="topic", topic=dropped).status_code in (400, 422)


def test_a_topic_quiz_on_a_study_topic_still_works(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    assert quiz(client, document["document_id"], mode="topic", topic="Cells").status_code == 200
    assert quiz_model.seen_chunk_ids == chunk_ids(document, "Cells")


def test_a_quiz_over_two_sources_uses_no_front_matter_from_either(client, quiz_model, monkeypatch) -> None:
    first = upload_book(client, monkeypatch, MIXED, "one.txt")
    second = upload_book(client, monkeypatch, ["Preface", "Atoms", "Index", "Bonds", "Contents"], "two.txt")
    response = sources_quiz(client, [first["document_id"], second["document_id"]])
    assert response.status_code == 200, response.text
    allowed = set(chunk_ids(first, *STUDY)) | set(chunk_ids(second, "Atoms", "Bonds"))
    assert set(quiz_model.seen_chunk_ids) == allowed


def test_the_file_name_part_is_not_quizzed(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, ["My Book", "Plants", "Cells", "Seeds", "Roots"], "My Book.txt")
    assert sources_quiz(client, [document["document_id"]]).status_code == 200
    assert chunk_ids(document, "My Book")[0] not in quiz_model.seen_chunk_ids
    assert len(quiz_model.seen_chunk_ids) == 4


# ------------------------------------------------------------ all topics dropped


ALL_DROPPED = ["Foreword", "Preface", "Index", "AFTERWORD", "Contents"]


def test_a_source_with_only_dropped_topics_keeps_them_in_the_lists(client, monkeypatch) -> None:
    upload_book(client, monkeypatch, ALL_DROPPED)
    [summary] = client.get("/documents", auth=AUTH).json()
    assert summary["topics"] == ALL_DROPPED


def test_a_source_with_only_dropped_topics_still_gives_quizzes(client, quiz_model, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, ALL_DROPPED)
    response = sources_quiz(client, [document["document_id"]])
    assert response.status_code == 200, response.text
    assert sorted(quiz_model.seen_chunk_ids) == sorted(c["chunk_id"] for c in document["chunks"])
    assert quiz(client, document["document_id"], mode="topic", topic="Preface").status_code == 200


def test_a_source_with_only_dropped_topics_still_shows_progress(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, ALL_DROPPED)
    grade(client, document["chunks"][0]["chunk_id"], 2, monkeypatch)
    [item] = client.get("/progress", auth=AUTH).json()
    assert (item["chunk_count"], item["covered_chunks"]) == (5, 1)
    assert item["coverage"] == pytest.approx(0.2)
    assert [t["title"] for t in item["topics"]] == ALL_DROPPED


# ------------------------------------------------------------ 24.22 progress


def test_progress_counts_only_study_parts(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    grade(client, chunk_ids(document, "Index")[0], 1, monkeypatch)  # progress lists a source once it has an answer
    [item] = client.get("/progress", auth=AUTH).json()
    assert (item["chunk_count"], item["covered_chunks"], item["coverage"]) == (2, 0, 0.0)
    assert [t["title"] for t in item["topics"]] == STUDY


def test_coverage_reaches_100_percent_when_every_study_part_is_covered(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    for chunk_id in chunk_ids(document, *STUDY):
        grade(client, chunk_id, 1, monkeypatch)
    [item] = client.get("/progress", auth=AUTH).json()
    assert (item["chunk_count"], item["covered_chunks"]) == (2, 2)
    assert item["coverage"] == pytest.approx(1.0)


def test_answering_a_front_matter_part_does_not_raise_coverage(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    grade(client, chunk_ids(document, "Foreword")[0], 2, monkeypatch)
    grade(client, chunk_ids(document, "Plants")[0], 2, monkeypatch)
    [item] = client.get("/progress", auth=AUTH).json()
    assert (item["chunk_count"], item["covered_chunks"]) == (2, 1)
    assert item["coverage"] == pytest.approx(0.5)


def test_a_study_topic_with_several_parts_counts_all_of_them(client, monkeypatch) -> None:
    for name, titles in (("a.txt", ["Foreword", "Plants", "Index"]),  # Index covers parts 2 to 4
                         ("b.txt", ["Foreword", "Index", "Plants"])):  # Plants covers parts 2 to 4
        document = upload_book(client, monkeypatch, titles, name)
        grade(client, chunk_ids(document, "Foreword")[0], 1, monkeypatch)
    items = {i["filename"]: i for i in client.get("/progress", auth=AUTH).json()}
    assert items["a.txt"]["chunk_count"] == 1
    assert items["b.txt"]["chunk_count"] == 3
    assert items["b.txt"]["topics"][0]["chunk_count"] == 3


# ------------------------------------------------------------ search and answers keep every part


def test_an_answer_can_still_cite_a_part_that_is_only_in_the_foreword(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    foreword = chunk_ids(document, "Foreword")[0]
    seen: list[str] = []

    def fake_answer(question, sources):
        seen.extend(source.chunk_id for source in sources)
        return GeneratedAnswer(answer="From the foreword.", has_sufficient_context=True, cited_chunk_ids=[foreword])

    monkeypatch.setattr("app.main.generate_answer", fake_answer)
    response = client.post("/answers", json={"question": "What does the foreword say?", "limit": 10}, auth=AUTH)
    assert response.status_code == 200, response.text
    assert foreword in seen
    assert set(seen) == {c["chunk_id"] for c in document["chunks"]}
    assert [c["chunk_id"] for c in response.json()["citations"]] == [foreword]


def test_search_still_finds_every_part(client, monkeypatch) -> None:
    document = upload_book(client, monkeypatch, MIXED)
    response = client.get("/semantic-search", params={"query": "word0", "limit": 10}, auth=AUTH)
    assert response.status_code == 200
    assert {r["chunk_id"] for r in response.json()} == {c["chunk_id"] for c in document["chunks"]}
