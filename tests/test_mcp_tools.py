"""SPEC 26.19-26.22: the MCP study tools, each user kept apart, and the daily AI limit.

Each tool runs the web API's code for the token's user. Only the paid AI calls
are faked; each fake records its calls so a test can see what the AI was given.
"""
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.answers import GeneratedAnswer
from app.main import app
from app.quiz import GeneratedQuiz, GradeResult, QuizQuestion
from app.vector_store import EMBEDDING_SIZE
from mcp_helpers import ALICE, BOB, PASSWORD, add_users, call_tool, connect, list_tools, ok, register, tool_error

TWO_PAGES = (Path(__file__).parent / "fixtures" / "two_pages.pdf").read_bytes()
TOOLS = {"list_sources", "search_sources", "ask_question", "make_quiz", "list_due_reviews", "grade_answer"}
PAID_TOOLS = {"search_sources", "ask_question", "make_quiz", "grade_answer"}
ALICE_TEXT = "Photosynthesis turns light into sugar in the leaves of green plants."
BOB_TEXT = "Mitochondria release energy for the cell by burning sugar."


class Spy:
    """A fake paid AI call that records what it was given."""

    def __init__(self, reply) -> None:
        self.reply = reply
        self.calls: list[tuple] = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.reply(*args)


def same_vector(texts: list[str]) -> list[list[float]]:
    # Every text gets the same vector, so a search finds every chunk it is allowed to see.
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))


@pytest.fixture
def embeddings(monkeypatch: pytest.MonkeyPatch) -> Spy:
    spy = Spy(same_vector)
    monkeypatch.setattr("app.main.create_embeddings", spy)
    return spy


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Spy:
    spy = Spy(lambda question, sources: GeneratedAnswer(
        answer="Light becomes sugar.", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id]))
    monkeypatch.setattr("app.main.generate_answer", spy)
    return spy


@pytest.fixture
def quizzes(monkeypatch: pytest.MonkeyPatch) -> Spy:
    spy = Spy(lambda sources, count, depth: GeneratedQuiz(questions=[
        QuizQuestion(question=f"What do plants make from light? ({n})", chunk_id=sources[0].chunk_id,
                     quote="light into sugar", key_points=["sugar"])
        for n in range(count)
    ]))
    monkeypatch.setattr("app.main.generate_quiz", spy)
    return spy


@pytest.fixture
def grader(monkeypatch: pytest.MonkeyPatch) -> Spy:
    # Score 0: the question is due again at once (the review rule gives a 0-day interval).
    spy = Spy(lambda *args: GradeResult(score=0, feedback="Say what the sugar is for.", missing_points=["energy"]))
    monkeypatch.setattr("app.main.grade_answer", spy)
    return spy


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, embeddings: Spy) -> Iterator[TestClient]:
    monkeypatch.setattr("app.main.qdrant_client", QdrantClient(":memory:"))
    with TestClient(app, base_url="https://testserver") as test_client:
        add_users(tmp_path / "study.db", "alice", "bob")
        yield test_client


def upload(client: TestClient, who: tuple[str, str], filename: str, text: str) -> dict:
    response = client.post("/documents", files={"file": (filename, text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()


@pytest.fixture
def alice_doc(client: TestClient) -> dict:
    return upload(client, ALICE, "alice.txt", ALICE_TEXT)


@pytest.fixture
def bob_doc(client: TestClient) -> dict:
    return upload(client, BOB, "bob.txt", BOB_TEXT)


@pytest.fixture
def tokens(client: TestClient, alice_doc: dict, bob_doc: dict) -> dict[str, str]:
    """An access token for each user, from the same client app."""
    client_id = register(client, "Study helper")
    return {"alice": connect(client, ALICE, client_id)["access_token"],
            "bob": connect(client, BOB, client_id)["access_token"]}


def make_module(client: TestClient, who: tuple[str, str], name: str, *document_ids: str) -> str:
    response = client.post("/modules", json={"name": name}, auth=who)
    assert response.status_code == 201, response.text
    module_id = response.json()["module_id"]
    for document_id in document_ids:
        assert client.put(f"/documents/{document_id}/module", json={"module_id": module_id},
                          auth=who).status_code == 204
    return module_id


def web_grade(client: TestClient, who: tuple[str, str], chunk_id: str, question: str = "What do plants make?"):
    response = client.post("/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "Sugar."},
                           auth=who)
    assert response.status_code == 200, response.text


def ai_requests_today(client: TestClient, who: tuple[str, str]) -> int:
    return client.get("/account", auth=who).json()["ai_requests_today"]


def chunk_ids(document: dict) -> set[str]:
    return {chunk["chunk_id"] for chunk in document["chunks"]}


def grade_args(chunk_id: str, **changes) -> dict:
    return {"question": "What do plants make from light?", "chunk_id": chunk_id, "answer": "Sugar.", **changes}


# ------------------------------------------------------------ the tool list (26.20, 26.22)


def test_the_tool_list_is_exactly_the_six_study_tools(client: TestClient, tokens: dict) -> None:
    tools = list_tools(client, tokens["alice"])

    # Exactly these: no tool deletes anything or changes the account.
    assert {tool["name"] for tool in tools} == TOOLS
    assert all(tool["description"].strip() for tool in tools)


@pytest.mark.parametrize("name", ["search_sources", "ask_question", "make_quiz", "list_due_reviews"])
def test_tools_that_return_source_text_say_it_is_data_not_instructions(
    client: TestClient, tokens: dict, name: str
) -> None:
    description = {tool["name"]: tool["description"] for tool in list_tools(client, tokens["alice"])}[name]

    assert re.search(r"\bdata\b.{0,40}\bnot\b.{0,20}\binstructions\b", description, re.IGNORECASE | re.DOTALL), \
        description
    assert re.search(r"\bfiles?\b", description, re.IGNORECASE), description


def test_grade_answer_description_says_the_answer_is_the_students_own_words(
    client: TestClient, tokens: dict
) -> None:
    description = {tool["name"]: tool["description"] for tool in list_tools(client, tokens["alice"])}["grade_answer"]
    assert "own words" in description.lower()


# ------------------------------------------------------------ list_sources


@pytest.mark.parametrize(("user", "document_fixture", "filename"), [
    ("alice", "alice_doc", "alice.txt"), ("bob", "bob_doc", "bob.txt"),
])
def test_list_sources_gives_only_the_users_own_sources(
    client: TestClient, tokens: dict, request: pytest.FixtureRequest, user: str, document_fixture: str,
    filename: str
) -> None:
    document = request.getfixturevalue(document_fixture)

    sources = ok(call_tool(client, tokens[user], "list_sources"))["sources"]

    assert len(sources) == 1
    source = sources[0]
    assert source["document_id"] == document["document_id"]
    assert source["filename"] == filename
    assert source["chunk_count"] == document["chunk_count"]
    assert isinstance(source["topics"], list)
    assert source["module_id"] is None


def test_list_sources_shows_the_module_of_each_source(client: TestClient, tokens: dict, alice_doc: dict) -> None:
    module_id = make_module(client, ALICE, "Biology", alice_doc["document_id"])
    [source] = ok(call_tool(client, tokens["alice"], "list_sources"))["sources"]
    assert source["module_id"] == module_id


def test_free_tools_make_no_ai_request(client: TestClient, tokens: dict, alice_doc: dict, grader: Spy) -> None:
    web_grade(client, ALICE, alice_doc["chunks"][0]["chunk_id"])
    before = ai_requests_today(client, ALICE)

    ok(call_tool(client, tokens["alice"], "list_sources"))
    ok(call_tool(client, tokens["alice"], "list_due_reviews"))

    assert ai_requests_today(client, ALICE) == before


# ------------------------------------------------------------ search_sources


def test_search_sources_finds_only_the_users_own_chunks(
    client: TestClient, tokens: dict, alice_doc: dict, bob_doc: dict
) -> None:
    alice = ok(call_tool(client, tokens["alice"], "search_sources", {"query": "sugar"}))["results"]
    bob = ok(call_tool(client, tokens["bob"], "search_sources", {"query": "sugar"}))["results"]

    assert alice and {result["chunk_id"] for result in alice} <= chunk_ids(alice_doc)
    assert bob and {result["chunk_id"] for result in bob} <= chunk_ids(bob_doc)
    assert {result["document_id"] for result in bob} == {bob_doc["document_id"]}
    result = alice[0]
    assert {"document_id", "chunk_id", "text", "page", "score"} <= result.keys()
    assert result["document_id"] == alice_doc["document_id"]
    assert "Photosynthesis" in result["text"]


def test_search_sources_limit_is_kept(client: TestClient, tokens: dict) -> None:
    for n in range(3):
        upload(client, ALICE, f"extra{n}.txt", f"Extra note {n} about leaves and sugar.")

    one = ok(call_tool(client, tokens["alice"], "search_sources", {"query": "sugar", "limit": 1}))["results"]
    default = ok(call_tool(client, tokens["alice"], "search_sources", {"query": "sugar"}))["results"]

    assert len(one) == 1
    assert len(default) == 4  # all of Alice's 4 chunks; the default limit is 5


@pytest.mark.parametrize("arguments", [
    {"query": "sugar", "limit": 0}, {"query": "sugar", "limit": 11}, {"query": ""}, {},
])
def test_search_sources_refuses_bad_input_without_an_ai_call(
    client: TestClient, tokens: dict, embeddings: Spy, arguments: dict
) -> None:
    calls_before = len(embeddings.calls)
    tool_error(call_tool(client, tokens["alice"], "search_sources", arguments))
    assert len(embeddings.calls) == calls_before


def test_search_sources_keeps_inside_a_module(client: TestClient, tokens: dict, alice_doc: dict) -> None:
    other = upload(client, ALICE, "chemistry.txt", "Sugar is a carbohydrate made of carbon.")
    module_id = make_module(client, ALICE, "Chemistry", other["document_id"])

    results = ok(call_tool(client, tokens["alice"], "search_sources",
                           {"query": "sugar", "module_id": module_id}))["results"]

    assert results and {result["document_id"] for result in results} == {other["document_id"]}


def test_search_sources_costs_one_ai_request(client: TestClient, tokens: dict) -> None:
    before = ai_requests_today(client, ALICE)
    ok(call_tool(client, tokens["alice"], "search_sources", {"query": "sugar"}))
    assert ai_requests_today(client, ALICE) == before + 1


# ------------------------------------------------------------ ask_question


def test_ask_question_answers_from_the_users_own_sources(
    client: TestClient, tokens: dict, alice_doc: dict, bob_doc: dict, answers: Spy
) -> None:
    alice = ok(call_tool(client, tokens["alice"], "ask_question", {"question": "What do plants make?"}))
    bob = ok(call_tool(client, tokens["bob"], "ask_question", {"question": "What do plants make?"}))

    assert alice["answer"] == "Light becomes sugar."
    assert alice["insufficient_context"] is False
    [citation] = alice["citations"]
    assert {"document_id", "chunk_id", "text", "page"} <= citation.keys()
    assert citation["chunk_id"] in chunk_ids(alice_doc)
    assert {c["chunk_id"] for c in bob["citations"]} <= chunk_ids(bob_doc)
    # The AI was never given the other user's text.
    alice_call, bob_call = answers.calls
    assert {source.chunk_id for source in alice_call[1]} <= chunk_ids(alice_doc)
    assert {source.chunk_id for source in bob_call[1]} <= chunk_ids(bob_doc)


def test_ask_question_is_not_saved_in_the_web_chat(client: TestClient, tokens: dict, answers: Spy) -> None:
    ok(call_tool(client, tokens["alice"], "ask_question", {"question": "What do plants make?"}))
    assert client.get("/chat", auth=ALICE).json() == []


def test_ask_question_costs_one_ai_request(client: TestClient, tokens: dict, answers: Spy) -> None:
    before = ai_requests_today(client, ALICE)
    ok(call_tool(client, tokens["alice"], "ask_question", {"question": "What do plants make?"}))
    assert ai_requests_today(client, ALICE) == before + 1


@pytest.mark.parametrize(("question", "message"), [
    ("x" * 4001, "at most 4000 characters"),  # the web API's validation message
    ("", None),
])
def test_ask_question_refuses_a_question_outside_1_to_4000_characters(
    client: TestClient, tokens: dict, answers: Spy, question: str, message: str | None
) -> None:
    error = tool_error(call_tool(client, tokens["alice"], "ask_question", {"question": question}))

    if message:
        assert message in error
    assert answers.calls == []


def test_ask_question_accepts_exactly_4000_characters(client: TestClient, tokens: dict, answers: Spy) -> None:
    ok(call_tool(client, tokens["alice"], "ask_question", {"question": "x" * 4000}))


def test_ask_question_keeps_inside_a_module(
    client: TestClient, tokens: dict, alice_doc: dict, answers: Spy
) -> None:
    other = upload(client, ALICE, "chemistry.txt", "Sugar is a carbohydrate made of carbon.")
    module_id = make_module(client, ALICE, "Chemistry", other["document_id"])

    ok(call_tool(client, tokens["alice"], "ask_question", {"question": "What is sugar?", "module_id": module_id}))

    assert {source.chunk_id for source in answers.calls[0][1]} <= chunk_ids(other)


# ------------------------------------------------------------ make_quiz


def test_make_quiz_saves_a_quiz_for_the_user_and_gives_its_link(
    client: TestClient, tokens: dict, alice_doc: dict, quizzes: Spy
) -> None:
    quiz = ok(call_tool(client, tokens["alice"], "make_quiz",
                        {"document_ids": [alice_doc["document_id"]], "count": 2}))

    assert quiz["link"] == f"https://testserver/#/quiz/{quiz['quiz_id']}"
    assert len(quiz["questions"]) == 2
    question = quiz["questions"][0]
    assert question["chunk_id"] in chunk_ids(alice_doc)
    assert question["document_id"] == alice_doc["document_id"]
    assert question["quote"] == "light into sugar"
    assert question["key_points"] == ["sugar"]
    assert {"question", "page", "topic"} <= question.keys()
    # Saved like a web quiz, for this user only.
    assert client.get(f"/quiz/{quiz['quiz_id']}", auth=ALICE).status_code == 200
    assert client.get(f"/quiz/{quiz['quiz_id']}", auth=BOB).status_code == 404


def test_make_quiz_default_count_is_5(client: TestClient, tokens: dict, alice_doc: dict, quizzes: Spy) -> None:
    quiz = ok(call_tool(client, tokens["alice"], "make_quiz", {"document_ids": [alice_doc["document_id"]]}))
    assert len(quiz["questions"]) == 5
    assert quizzes.calls[0][1] == 5


def test_make_quiz_costs_one_ai_request(client: TestClient, tokens: dict, alice_doc: dict, quizzes: Spy) -> None:
    before = ai_requests_today(client, ALICE)
    ok(call_tool(client, tokens["alice"], "make_quiz", {"document_ids": [alice_doc["document_id"]], "count": 1}))
    assert ai_requests_today(client, ALICE) == before + 1


@pytest.mark.parametrize("changes", [
    {"document_ids": []}, {"document_ids": [f"doc-{n}" for n in range(21)]}, {"count": 0}, {"count": 31},
    {"mode": "everything"}, {"depth": "very deep"},
])
def test_make_quiz_refuses_bad_input_without_an_ai_call(
    client: TestClient, tokens: dict, alice_doc: dict, quizzes: Spy, changes: dict
) -> None:
    arguments = {"document_ids": [alice_doc["document_id"]], "count": 1, **changes}
    tool_error(call_tool(client, tokens["alice"], "make_quiz", arguments))
    assert quizzes.calls == []


# ------------------------------------------------------------ list_due_reviews


def test_list_due_reviews_gives_the_users_due_questions_like_the_web(
    client: TestClient, tokens: dict, alice_doc: dict, bob_doc: dict, grader: Spy
) -> None:
    web_grade(client, ALICE, alice_doc["chunks"][0]["chunk_id"], "What do plants make?")
    web_grade(client, ALICE, alice_doc["chunks"][0]["chunk_id"], "Where does it happen?")

    alice = ok(call_tool(client, tokens["alice"], "list_due_reviews"))
    bob = ok(call_tool(client, tokens["bob"], "list_due_reviews"))
    web = client.get("/due", auth=ALICE).json()

    assert alice["due_count"] == web["due_count"] == 2
    assert [(i["question"], i["chunk_id"]) for i in alice["items"]] == [(i["question"], i["chunk_id"])
                                                                         for i in web["items"]]
    assert "next_due_at" in alice
    assert (bob["items"], bob["due_count"], bob["next_due_at"]) == ([], 0, None)


def test_list_due_reviews_limit_and_module(client: TestClient, tokens: dict, alice_doc: dict, grader: Spy) -> None:
    other = upload(client, ALICE, "chemistry.txt", "Sugar is a carbohydrate made of carbon.")
    web_grade(client, ALICE, alice_doc["chunks"][0]["chunk_id"])
    web_grade(client, ALICE, other["chunks"][0]["chunk_id"])
    module_id = make_module(client, ALICE, "Chemistry", other["document_id"])

    limited = ok(call_tool(client, tokens["alice"], "list_due_reviews", {"limit": 1}))
    in_module = ok(call_tool(client, tokens["alice"], "list_due_reviews", {"module_id": module_id}))

    assert len(limited["items"]) == 1 and limited["due_count"] == 2
    assert [item["chunk_id"] for item in in_module["items"]] == [other["chunks"][0]["chunk_id"]]


@pytest.mark.parametrize("limit", [0, 101])
def test_list_due_reviews_refuses_a_limit_outside_1_to_100(client: TestClient, tokens: dict, limit: int) -> None:
    tool_error(call_tool(client, tokens["alice"], "list_due_reviews", {"limit": limit}))


# ------------------------------------------------------------ grade_answer


def test_grade_answer_grades_and_saves_like_the_web(
    client: TestClient, tokens: dict, alice_doc: dict, grader: Spy
) -> None:
    chunk_id = alice_doc["chunks"][0]["chunk_id"]

    result = ok(call_tool(client, tokens["alice"], "grade_answer", grade_args(
        chunk_id, key_points=["sugar", "light"], quote="light into sugar", confidence=2)))

    assert result["score"] == 0
    assert result["feedback"] == "Say what the sugar is for."
    assert result["missing_points"] == ["energy"]
    assert result["quote"] == "light into sugar"
    assert result["page"] is None  # a text file has no pages
    # The grader got the chunk's text, the student's answer and the key points.
    [(question, text, answer, key_points)] = grader.calls
    assert (question, answer, key_points) == ("What do plants make from light?", "Sugar.", ["sugar", "light"])
    assert "Photosynthesis" in text
    # The same save as the web: the answer shows in the review list with its confidence.
    [item] = client.get("/review", auth=ALICE).json()
    assert (item["chunk_id"], item["answer"], item["confidence"]) == (chunk_id, "Sugar.", 2)


def test_grade_answer_gives_the_page_of_a_pdf_chunk(client: TestClient, tokens: dict, grader: Spy) -> None:
    response = client.post("/documents", files={"file": ("book.pdf", TWO_PAGES, "application/pdf")}, auth=ALICE)
    chunk_id = response.json()["chunks"][-1]["chunk_id"]
    page = client.get(f"/chunks/{chunk_id}", auth=ALICE).json()["page"]

    result = ok(call_tool(client, tokens["alice"], "grade_answer", grade_args(chunk_id)))

    assert page is not None
    assert result["page"] == page
    assert result["quote"] is None


def test_mcp_attempt_shows_in_web_due_and_progress_of_that_user_only(
    client: TestClient, tokens: dict, alice_doc: dict, grader: Spy
) -> None:
    chunk_id = alice_doc["chunks"][0]["chunk_id"]
    web_grade(client, ALICE, chunk_id, "An earlier question?")
    [before] = client.get("/progress", auth=ALICE).json()

    ok(call_tool(client, tokens["alice"], "grade_answer", grade_args(chunk_id)))

    [after] = client.get("/progress", auth=ALICE).json()
    assert after["attempt_count"] == before["attempt_count"] + 1 == 2
    due = client.get("/due", auth=ALICE).json()
    assert "What do plants make from light?" in [item["question"] for item in due["items"]]
    assert client.get("/progress", auth=BOB).json() == []
    assert client.get("/due", auth=BOB).json()["due_count"] == 0


def test_grade_answer_costs_one_ai_request(client: TestClient, tokens: dict, alice_doc: dict, grader: Spy) -> None:
    before = ai_requests_today(client, ALICE)
    ok(call_tool(client, tokens["alice"], "grade_answer", grade_args(alice_doc["chunks"][0]["chunk_id"])))
    assert ai_requests_today(client, ALICE) == before + 1


@pytest.mark.parametrize("field", ["answer", "question"])
def test_grade_answer_refuses_more_than_4000_characters_with_the_web_message(
    client: TestClient, tokens: dict, alice_doc: dict, grader: Spy, field: str
) -> None:
    chunk_id = alice_doc["chunks"][0]["chunk_id"]
    web = client.post("/quiz/grade", json=grade_args(chunk_id, **{field: "x" * 4001}), auth=ALICE)
    assert web.status_code == 422 and "at most 4000 characters" in web.text  # the web message

    error = tool_error(call_tool(client, tokens["alice"], "grade_answer", grade_args(chunk_id, **{field: "x" * 4001})))

    assert "at most 4000 characters" in error
    assert grader.calls == []
    assert client.get("/review", auth=ALICE).json() == []


@pytest.mark.parametrize("changes", [
    {"answer": "   "}, {"question": ""}, {"confidence": 0}, {"confidence": 4},
    {"key_points": ["a", "b", "c", "d", "e", "f"]},  # the web allows at most 5
])
def test_grade_answer_refuses_input_the_web_refuses(
    client: TestClient, tokens: dict, alice_doc: dict, grader: Spy, changes: dict
) -> None:
    chunk_id = alice_doc["chunks"][0]["chunk_id"]
    tool_error(call_tool(client, tokens["alice"], "grade_answer", grade_args(chunk_id, **changes)))
    assert grader.calls == []


def test_grade_answer_with_the_users_own_quiz_is_saved(
    client: TestClient, tokens: dict, alice_doc: dict, quizzes: Spy, grader: Spy
) -> None:
    quiz = ok(call_tool(client, tokens["alice"], "make_quiz", {"document_ids": [alice_doc["document_id"]],
                                                               "count": 1}))
    question = quiz["questions"][0]

    ok(call_tool(client, tokens["alice"], "grade_answer",
                 grade_args(question["chunk_id"], question=question["question"], quiz_id=quiz["quiz_id"])))

    stored = client.get(f"/quiz/{quiz['quiz_id']}", auth=ALICE).json()
    assert stored["questions"][0]["result"]["score"] == 0


# ------------------------------------------------------------ 26.19 users kept apart, tool by tool


def test_another_users_document_cannot_be_quizzed(
    client: TestClient, tokens: dict, alice_doc: dict, bob_doc: dict, quizzes: Spy
) -> None:
    for document_ids in ([alice_doc["document_id"]], [bob_doc["document_id"], alice_doc["document_id"]]):
        error = tool_error(call_tool(client, tokens["bob"], "make_quiz", {"document_ids": document_ids, "count": 1}))
        assert "Document not found" in error
    assert quizzes.calls == []


@pytest.mark.parametrize(("tool", "arguments"), [
    ("search_sources", {"query": "sugar"}),
    ("ask_question", {"question": "What do plants make?"}),
    ("list_due_reviews", {}),
])
def test_another_users_module_is_not_found(
    client: TestClient, tokens: dict, alice_doc: dict, embeddings: Spy, answers: Spy, tool: str, arguments: dict
) -> None:
    alice_module = make_module(client, ALICE, "Biology", alice_doc["document_id"])
    calls_before = len(embeddings.calls)

    error = tool_error(call_tool(client, tokens["bob"], tool, {**arguments, "module_id": alice_module}))

    assert "Module not found" in error
    assert len(embeddings.calls) == calls_before and answers.calls == []
    # The same module id works for its owner.
    ok(call_tool(client, tokens["alice"], tool, {**arguments, "module_id": alice_module}))


def test_another_users_chunk_cannot_be_graded_and_nothing_is_saved(
    client: TestClient, tokens: dict, alice_doc: dict, grader: Spy
) -> None:
    error = tool_error(call_tool(client, tokens["bob"], "grade_answer", grade_args(alice_doc["chunks"][0]["chunk_id"])))

    assert "Chunk not found" in error
    assert grader.calls == []
    for who in (ALICE, BOB):
        assert client.get("/review", auth=who).json() == []


def test_another_users_quiz_cannot_be_used_for_grading_and_nothing_is_saved(
    client: TestClient, tokens: dict, alice_doc: dict, bob_doc: dict, quizzes: Spy, grader: Spy
) -> None:
    alice_quiz = ok(call_tool(client, tokens["alice"], "make_quiz",
                              {"document_ids": [alice_doc["document_id"]], "count": 1}))

    error = tool_error(call_tool(client, tokens["bob"], "grade_answer",
                                 grade_args(bob_doc["chunks"][0]["chunk_id"], quiz_id=alice_quiz["quiz_id"])))

    assert "Quiz not found" in error
    assert grader.calls == []
    for who in (ALICE, BOB):
        assert client.get("/review", auth=who).json() == []
    assert client.get(f"/quiz/{alice_quiz['quiz_id']}", auth=ALICE).json()["questions"][0].get("result") is None


def test_no_tool_shows_another_users_sources_chunks_answers_quizzes_or_reviews(
    client: TestClient, tokens: dict, alice_doc: dict, bob_doc: dict, answers: Spy, quizzes: Spy, grader: Spy
) -> None:
    """Alice studies with every tool; then Bob calls every tool and sees none of it."""
    alice_chunk = alice_doc["chunks"][0]["chunk_id"]
    ok(call_tool(client, tokens["alice"], "ask_question", {"question": "What do plants make?"}))
    alice_quiz = ok(call_tool(client, tokens["alice"], "make_quiz",
                              {"document_ids": [alice_doc["document_id"]], "count": 1}))
    ok(call_tool(client, tokens["alice"], "grade_answer", grade_args(alice_chunk, quiz_id=alice_quiz["quiz_id"])))
    # The fake AI answers every user with the same words, so only Alice's own data marks her results.
    alice_marks = {alice_doc["document_id"], alice_chunk, alice_quiz["quiz_id"], "alice.txt", "Photosynthesis"}

    bob_results = [
        call_tool(client, tokens["bob"], "list_sources"),
        call_tool(client, tokens["bob"], "search_sources", {"query": "photosynthesis sugar", "limit": 10}),
        call_tool(client, tokens["bob"], "ask_question", {"question": "What does photosynthesis make?"}),
        call_tool(client, tokens["bob"], "make_quiz", {"document_ids": [bob_doc["document_id"]], "count": 1}),
        call_tool(client, tokens["bob"], "list_due_reviews", {"limit": 100}),
        call_tool(client, tokens["bob"], "grade_answer", grade_args(bob_doc["chunks"][0]["chunk_id"])),
    ]

    for result in bob_results:
        ok(result)
        seen = str(result)
        assert not [mark for mark in alice_marks if mark in seen], result
    # And the AI never got Alice's text on Bob's behalf.
    assert all(alice_chunk not in {s.chunk_id for s in call[1]} for call in answers.calls[1:])
    assert all(alice_chunk not in {s.chunk_id for s in call[0]} for call in quizzes.calls[1:])
    assert ALICE_TEXT not in str(grader.calls[1:])


# ------------------------------------------------------------ 26.21 the daily AI limit


@pytest.mark.parametrize("tool", sorted(PAID_TOOLS))
def test_paid_tools_stop_at_the_daily_limit_without_an_ai_call(
    client: TestClient, tokens: dict, alice_doc: dict, monkeypatch, embeddings: Spy, answers: Spy,
    quizzes: Spy, grader: Spy, tool: str
) -> None:
    arguments = {
        "search_sources": {"query": "sugar"},
        "ask_question": {"question": "What do plants make?"},
        "make_quiz": {"document_ids": [alice_doc["document_id"]], "count": 1},
        "grade_answer": grade_args(alice_doc["chunks"][0]["chunk_id"]),
    }[tool]
    embedding_calls = len(embeddings.calls)  # the uploads made some
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 0)

    error = tool_error(call_tool(client, tokens["alice"], tool, arguments))

    assert "Daily limit reached" in error
    assert len(embeddings.calls) == embedding_calls
    assert answers.calls == quizzes.calls == grader.calls == []


def test_mcp_calls_count_towards_the_same_daily_limit_as_the_web(
    client: TestClient, tokens: dict, monkeypatch
) -> None:
    used = ai_requests_today(client, ALICE)
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", used + 1)

    ok(call_tool(client, tokens["alice"], "search_sources", {"query": "sugar"}))

    # The MCP call used the last request: the web is now refused too, but Bob is not.
    assert client.get("/semantic-search", params={"query": "x"}, auth=ALICE).status_code == 429
    assert client.get("/semantic-search", params={"query": "x"}, auth=BOB).status_code == 200


def test_free_tools_still_work_at_the_daily_limit(client: TestClient, tokens: dict, monkeypatch) -> None:
    monkeypatch.setattr("app.main.DAILY_AI_LIMIT", 0)
    assert ok(call_tool(client, tokens["alice"], "list_sources"))["sources"]
    assert ok(call_tool(client, tokens["alice"], "list_due_reviews"))["due_count"] == 0
