"""Tests for SPEC.md 25.11, 25.12, 25.13, the exam-date part of 25.9 (with 25.8), and the database part of 25.16.

A module is a label for sources. Only the OpenAI calls are faked, as in the other tests.
"""
import sqlite3
import uuid
from collections.abc import Iterator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app import learning
from app.answers import GeneratedAnswer
from app.main import app
from app.quiz import GradeResult
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)


def same_vector(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", same_vector)


@pytest.fixture
def qdrant(monkeypatch: pytest.MonkeyPatch) -> QdrantClient:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    return store


@pytest.fixture
def client(qdrant: QdrantClient) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


# ------------------------------------------------------------------ helpers


def upload(client, who=ALICE, text: str | None = None) -> dict:
    text = text or f"Study text {uuid.uuid4().hex}."
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    chunk_id = response.json()["chunks"][0]["chunk_id"]
    return {"document_id": chunk_id.split(":")[0], "chunk_id": chunk_id}


def make_module(client, name: str, who=ALICE, **extra) -> str:
    response = client.post("/modules", json={"name": name, **extra}, auth=who)
    assert response.status_code in (200, 201), response.text
    return response.json()["module_id"]


def put_module(client, document_id: str, module_id: str | None, who=ALICE):
    return client.put(f"/documents/{document_id}/module", json={"module_id": module_id}, auth=who)


def in_module(client, module_id: str | None, who=ALICE, text: str | None = None) -> dict:
    doc = upload(client, who, text)
    if module_id is not None:
        assert put_module(client, doc["document_id"], module_id, who).status_code in (200, 204)
    return doc


def grade(client, monkeypatch, chunk_id, score=0, question="Q?", who=ALICE, **extra):
    monkeypatch.setattr(
        "app.main.grade_answer", lambda *args: GradeResult(score=score, feedback="fb", missing_points=[])
    )
    response = client.post(
        "/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "a", **extra}, auth=who
    )
    assert response.status_code == 200, response.text
    return response


def modules(client, who=ALICE) -> list[dict]:
    response = client.get("/modules", auth=who)
    assert response.status_code == 200, response.text
    return response.json()


def get_module(client, module_id: str, who=ALICE) -> dict:
    [found] = [m for m in modules(client, who) if m["module_id"] == module_id]
    return found


def rows(tmp_path: Path, sql: str) -> list[tuple]:
    with sqlite3.connect(tmp_path / "study.db") as db:
        return db.execute(sql).fetchall()


def due(client, now: datetime, monkeypatch, **params) -> dict:
    monkeypatch.setattr("app.main.utc_now", lambda: now)
    response = client.get("/due", params=params, auth=ALICE)
    assert response.status_code == 200, response.text
    return response.json()


def doc_ids(items: list[dict]) -> set[str]:
    return {item["document_id"] for item in items}


def today() -> date:
    return datetime.now(timezone.utc).date()


# ------------------------------------------------------------------ 25.11 create and list


def test_new_module_comes_back_with_its_name_and_no_date(client) -> None:
    response = client.post("/modules", json={"name": "System Design"}, auth=ALICE)
    assert response.status_code in (200, 201)
    body = response.json()
    assert body["name"] == "System Design" and body["exam_date"] is None
    assert body["module_id"]


def test_new_module_keeps_its_exam_date_as_year_month_day(client) -> None:
    response = client.post("/modules", json={"name": "Maths", "exam_date": "2027-03-09"}, auth=ALICE)
    assert response.status_code in (200, 201)
    assert response.json()["exam_date"] == "2027-03-09"
    assert get_module(client, response.json()["module_id"])["exam_date"] == "2027-03-09"


def test_modules_are_listed_by_name_with_their_source_counts(client) -> None:
    for name in ("Chemistry", "Algebra", "Biology"):
        make_module(client, name)
    biology = next(m for m in modules(client) if m["name"] == "Biology")["module_id"]
    in_module(client, biology)
    in_module(client, biology)
    listed = modules(client)
    assert [m["name"] for m in listed] == ["Algebra", "Biology", "Chemistry"]
    assert [m["document_count"] for m in listed] == [0, 2, 0]
    assert set(listed[0]) >= {"module_id", "name", "exam_date", "document_count"}


def test_no_modules_gives_an_empty_list(client) -> None:
    assert modules(client) == []


@pytest.mark.parametrize("raw, saved", [("  Maths  ", "Maths"), ("\tPhysics\n", "Physics")])
def test_name_is_trimmed(client, raw: str, saved: str) -> None:
    response = client.post("/modules", json={"name": raw}, auth=ALICE)
    assert response.status_code in (200, 201)
    assert response.json()["name"] == saved


@pytest.mark.parametrize("length", [1, 60])
def test_name_of_1_to_60_characters_is_accepted(client, length: int) -> None:
    response = client.post("/modules", json={"name": "n" * length}, auth=ALICE)
    assert response.status_code in (200, 201)
    assert response.json()["name"] == "n" * length


@pytest.mark.parametrize("name", ["", "   ", "n" * 61, " " + "n" * 61])
def test_empty_or_too_long_name_is_refused(client, name: str) -> None:
    # SPEC 25.11 does not give the status; 400 or 422 are both a refusal.
    assert client.post("/modules", json={"name": name}, auth=ALICE).status_code in (400, 422)
    assert modules(client) == []


def test_name_with_surrounding_spaces_counts_after_trimming(client) -> None:
    # 60 characters plus spaces is still 60 after trimming.
    response = client.post("/modules", json={"name": "  " + "n" * 60 + "  "}, auth=ALICE)
    assert response.status_code in (200, 201)


@pytest.mark.parametrize("other", ["System Design", "system design", "SYSTEM DESIGN", "  System Design "])
def test_same_name_again_is_409_in_any_case(client, other: str) -> None:
    make_module(client, "System Design")
    assert client.post("/modules", json={"name": other}, auth=ALICE).status_code == 409
    assert len(modules(client)) == 1


def test_another_user_may_use_the_same_name(client) -> None:
    make_module(client, "System Design", ALICE)
    make_module(client, "System Design", BOB)
    assert [m["name"] for m in modules(client, BOB)] == ["System Design"]


def test_the_21st_module_is_400_and_20_are_fine(client) -> None:
    for i in range(20):
        make_module(client, f"Module {i}")
    response = client.post("/modules", json={"name": "One more"}, auth=ALICE)
    assert response.status_code == 400
    assert len(modules(client)) == 20
    # The limit is for each user.
    make_module(client, "Mine", BOB)


def test_deleting_a_module_makes_room_for_a_new_one(client) -> None:
    ids = [make_module(client, f"Module {i}") for i in range(20)]
    assert client.delete(f"/modules/{ids[0]}", auth=ALICE).status_code in (200, 204)
    make_module(client, "Fresh")
    assert len(modules(client)) == 20


@pytest.mark.parametrize("bad", ["2027-13-01", "2027-02-30", "tomorrow", "09/03/2027", "2027-3-9", "", 20270309])
def test_bad_exam_date_is_422(client, bad) -> None:
    response = client.post("/modules", json={"name": "Maths", "exam_date": bad}, auth=ALICE)
    assert response.status_code == 422
    assert modules(client) == []


# ------------------------------------------------------------------ 25.11 rename, date, delete


def test_patch_renames_and_keeps_the_date(client) -> None:
    module_id = make_module(client, "Maths", exam_date="2027-03-09")
    response = client.patch(f"/modules/{module_id}", json={"name": "  Algebra "}, auth=ALICE)
    assert response.status_code == 200, response.text
    assert get_module(client, module_id)["name"] == "Algebra"
    assert get_module(client, module_id)["exam_date"] == "2027-03-09"


def test_patch_sets_changes_and_clears_the_date(client) -> None:
    module_id = make_module(client, "Maths")
    for sent, expected in [("2027-05-01", "2027-05-01"), ("2027-06-02", "2027-06-02"), (None, None)]:
        response = client.patch(f"/modules/{module_id}", json={"exam_date": sent}, auth=ALICE)
        assert response.status_code == 200, response.text
        assert get_module(client, module_id)["exam_date"] == expected
        assert get_module(client, module_id)["name"] == "Maths"


def test_patch_can_change_name_and_date_together(client) -> None:
    module_id = make_module(client, "Maths")
    client.patch(f"/modules/{module_id}", json={"name": "Calculus", "exam_date": "2027-05-01"}, auth=ALICE)
    assert get_module(client, module_id)["name"] == "Calculus"
    assert get_module(client, module_id)["exam_date"] == "2027-05-01"


def test_patch_with_a_bad_date_is_422_and_changes_nothing(client) -> None:
    module_id = make_module(client, "Maths", exam_date="2027-03-09")
    response = client.patch(f"/modules/{module_id}", json={"exam_date": "soon"}, auth=ALICE)
    assert response.status_code == 422
    assert get_module(client, module_id)["exam_date"] == "2027-03-09"


@pytest.mark.parametrize("name", ["Physics", "physics", " PHYSICS "])
def test_rename_to_the_name_of_another_module_is_409(client, name: str) -> None:
    make_module(client, "Physics")
    module_id = make_module(client, "Maths")
    assert client.patch(f"/modules/{module_id}", json={"name": name}, auth=ALICE).status_code == 409
    assert get_module(client, module_id)["name"] == "Maths"


def test_rename_to_the_name_another_user_has_is_fine(client) -> None:
    make_module(client, "Physics", BOB)
    module_id = make_module(client, "Maths", ALICE)
    assert client.patch(f"/modules/{module_id}", json={"name": "Physics"}, auth=ALICE).status_code == 200


def test_deleting_a_module_keeps_its_sources_with_no_module(client, tmp_path) -> None:
    module_id = make_module(client, "Maths")
    first, second = in_module(client, module_id), in_module(client, module_id)
    assert client.delete(f"/modules/{module_id}", auth=ALICE).status_code in (200, 204)
    assert modules(client) == []
    listed = {d["document_id"]: d for d in client.get("/documents", auth=ALICE).json()}
    assert set(listed) == {first["document_id"], second["document_id"]}
    assert all(d["module_id"] is None for d in listed.values())
    assert rows(tmp_path, "SELECT * FROM document_modules") == []


def test_deleting_one_module_leaves_the_other_modules_sources(client) -> None:
    gone, kept = make_module(client, "Gone"), make_module(client, "Kept")
    in_module(client, gone)
    doc = in_module(client, kept)
    client.delete(f"/modules/{gone}", auth=ALICE)
    assert client.get(f"/documents/{doc['document_id']}", auth=ALICE).json()["module_id"] == kept
    assert get_module(client, kept)["document_count"] == 1


def test_a_deleted_module_is_404_afterwards(client) -> None:
    module_id = make_module(client, "Maths")
    client.delete(f"/modules/{module_id}", auth=ALICE)
    assert client.patch(f"/modules/{module_id}", json={"name": "X"}, auth=ALICE).status_code == 404
    assert client.get("/due", params={"module_id": module_id}, auth=ALICE).status_code == 404


# ------------------------------------------------------------------ 25.12 put a source in a module


def test_source_without_a_module_has_module_id_null(client) -> None:
    doc = upload(client)
    assert client.get(f"/documents/{doc['document_id']}", auth=ALICE).json()["module_id"] is None
    [item] = client.get("/documents", auth=ALICE).json()
    assert "module_id" in item and item["module_id"] is None


def test_put_sets_module_id_on_both_document_routes(client) -> None:
    module_id = make_module(client, "Maths")
    doc = upload(client)
    other = upload(client)
    assert put_module(client, doc["document_id"], module_id).status_code in (200, 204)
    assert client.get(f"/documents/{doc['document_id']}", auth=ALICE).json()["module_id"] == module_id
    listed = {d["document_id"]: d["module_id"] for d in client.get("/documents", auth=ALICE).json()}
    assert listed == {doc["document_id"]: module_id, other["document_id"]: None}
    assert get_module(client, module_id)["document_count"] == 1


def test_put_null_takes_the_source_out(client, tmp_path) -> None:
    module_id = make_module(client, "Maths")
    doc = in_module(client, module_id)
    assert put_module(client, doc["document_id"], None).status_code in (200, 204)
    assert client.get(f"/documents/{doc['document_id']}", auth=ALICE).json()["module_id"] is None
    assert get_module(client, module_id)["document_count"] == 0
    assert rows(tmp_path, "SELECT * FROM document_modules") == []


def test_moving_a_source_changes_its_module_and_both_counts(client, tmp_path) -> None:
    first, second = make_module(client, "First"), make_module(client, "Second")
    doc = in_module(client, first)
    assert put_module(client, doc["document_id"], second).status_code in (200, 204)
    assert client.get(f"/documents/{doc['document_id']}", auth=ALICE).json()["module_id"] == second
    assert get_module(client, first)["document_count"] == 0
    assert get_module(client, second)["document_count"] == 1
    # A source has at most one module: one row.
    assert len(rows(tmp_path, "SELECT * FROM document_modules")) == 1


def test_putting_a_source_in_the_same_module_twice_keeps_one_row(client, tmp_path) -> None:
    module_id = make_module(client, "Maths")
    doc = in_module(client, module_id)
    assert put_module(client, doc["document_id"], module_id).status_code in (200, 204)
    assert len(rows(tmp_path, "SELECT * FROM document_modules")) == 1
    assert get_module(client, module_id)["document_count"] == 1


def test_a_module_holds_many_sources_and_a_source_stays_out_of_the_others(client) -> None:
    first, second = make_module(client, "First"), make_module(client, "Second")
    in_module(client, first), in_module(client, first), in_module(client, second)
    assert get_module(client, first)["document_count"] == 2
    assert get_module(client, second)["document_count"] == 1


def test_put_to_an_unknown_module_or_source_is_404(client) -> None:
    module_id = make_module(client, "Maths")
    doc = upload(client)
    assert put_module(client, doc["document_id"], str(uuid.uuid4())).status_code == 404
    assert put_module(client, "0" * 32, module_id).status_code == 404
    assert client.get(f"/documents/{doc['document_id']}", auth=ALICE).json()["module_id"] is None


def test_deleting_a_source_removes_its_row_and_count(client, tmp_path) -> None:
    module_id = make_module(client, "Maths")
    gone, kept = in_module(client, module_id), in_module(client, module_id)
    assert client.delete(f"/documents/{gone['document_id']}", auth=ALICE).status_code == 204
    assert rows(tmp_path, "SELECT document_id FROM document_modules") == [(kept["document_id"],)]
    assert get_module(client, module_id)["document_count"] == 1


def test_deleting_the_account_removes_its_modules_and_keeps_the_others(client, tmp_path) -> None:
    alice_module, bob_module = make_module(client, "Maths", ALICE), make_module(client, "Maths", BOB)
    in_module(client, alice_module, ALICE)
    in_module(client, bob_module, BOB)
    assert client.delete("/account", auth=ALICE).status_code == 204
    for table in ("modules", "document_modules"):
        found = dict(rows(tmp_path, f"SELECT user_id, COUNT(*) FROM {table} GROUP BY user_id"))
        assert "alice" not in found and found["bob"] == 1, table
    assert [m["module_id"] for m in modules(client, BOB)] == [bob_module]


def test_tables_have_the_columns_of_the_spec(client, tmp_path) -> None:
    modules_columns = {row[1] for row in rows(tmp_path, "PRAGMA table_info(modules)")}
    assert {"id", "user_id", "name", "exam_date", "created_at"} <= modules_columns
    link_columns = {row[1] for row in rows(tmp_path, "PRAGMA table_info(document_modules)")}
    assert {"document_id", "user_id", "module_id"} <= link_columns


# ------------------------------------------------------------------ users stay apart


def test_a_user_sees_only_their_own_modules(client) -> None:
    make_module(client, "Alice only", ALICE)
    assert modules(client, BOB) == []


def test_another_users_module_and_source_are_404_on_every_route(client) -> None:
    bobs_module = make_module(client, "Bob module", BOB, exam_date="2027-03-09")
    bobs_doc = in_module(client, bobs_module, BOB)
    alices_module = make_module(client, "Alice module", ALICE)
    alices_doc = upload(client, ALICE)
    mid = {"module_id": bobs_module}

    assert client.patch(f"/modules/{bobs_module}", json={"name": "Taken"}, auth=ALICE).status_code == 404
    assert client.delete(f"/modules/{bobs_module}", auth=ALICE).status_code == 404
    # Alice's source into Bob's module, and Bob's source into Alice's module.
    assert put_module(client, alices_doc["document_id"], bobs_module, ALICE).status_code == 404
    assert put_module(client, bobs_doc["document_id"], alices_module, ALICE).status_code == 404
    assert put_module(client, bobs_doc["document_id"], None, ALICE).status_code == 404
    for path in ("/due", "/history", "/review", "/progress", "/calibration"):
        assert client.get(path, params=mid, auth=ALICE).status_code == 404, path
    assert client.post("/answers", json={"question": "q?", **mid}, auth=ALICE).status_code == 404

    # Nothing of Bob's changed.
    assert get_module(client, bobs_module, BOB)["name"] == "Bob module"
    assert client.get(f"/documents/{bobs_doc['document_id']}", auth=BOB).json()["module_id"] == bobs_module
    assert client.get(f"/documents/{alices_doc['document_id']}", auth=ALICE).json()["module_id"] is None


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("get", "/modules", None),
        ("post", "/modules", {"name": "X"}),
        ("patch", "/modules/abc", {"name": "X"}),
        ("delete", "/modules/abc", None),
        ("put", "/documents/abc/module", {"module_id": None}),
        ("get", "/due?module_id=abc", None),
        ("get", "/history?module_id=abc", None),
        ("get", "/review?module_id=abc", None),
        ("get", "/progress?module_id=abc", None),
        ("get", "/calibration?module_id=abc", None),
        ("post", "/answers", {"question": "q?", "module_id": "abc"}),
    ],
)
def test_without_sign_in_every_module_route_is_401(client, method: str, path: str, body) -> None:
    kwargs = {"json": body} if body is not None else {}
    assert getattr(client, method)(path, **kwargs).status_code == 401


# ------------------------------------------------------------------ 25.13 filters


@pytest.fixture
def world(client, monkeypatch) -> dict:
    """Two modules and a source in none; each source has one wrong answer (confidence 3)."""
    first, second = make_module(client, "First"), make_module(client, "Second")
    docs = {"first": in_module(client, first), "second": in_module(client, second), "none": in_module(client, None)}
    for name, doc in docs.items():
        grade(client, monkeypatch, doc["chunk_id"], 0, question=f"Question {name}?", confidence=3)
    return {"first": first, "second": second, "docs": docs}


def ids_of(world: dict, *names: str) -> set[str]:
    return {world["docs"][name]["document_id"] for name in names}


def test_due_without_a_filter_still_lists_every_source(client, monkeypatch, world) -> None:
    body = due(client, datetime.now(timezone.utc) + timedelta(days=1), monkeypatch)
    assert doc_ids(body["items"]) == ids_of(world, "first", "second", "none")
    assert body["due_count"] == 3


@pytest.mark.parametrize("name", ["first", "second"])
def test_due_with_a_module_lists_only_its_sources(client, monkeypatch, world, name: str) -> None:
    body = due(client, datetime.now(timezone.utc) + timedelta(days=1), monkeypatch, module_id=world[name])
    assert doc_ids(body["items"]) == ids_of(world, name)
    assert body["due_count"] == 1


def test_next_due_at_counts_only_the_module(client, monkeypatch, world) -> None:
    # A partly right answer in "second" is due a day later; "first" has none that is waiting.
    grade(client, monkeypatch, world["docs"]["second"]["chunk_id"], 1, question="Later?")
    now = datetime.now(timezone.utc) + timedelta(hours=1)
    assert due(client, now, monkeypatch, module_id=world["first"])["next_due_at"] is None
    assert due(client, now, monkeypatch, module_id=world["second"])["next_due_at"] is not None


@pytest.mark.parametrize("path", ["/history", "/review"])
@pytest.mark.parametrize("name", ["first", "second"])
def test_history_and_review_with_a_module_list_only_its_sources(client, world, path: str, name: str) -> None:
    unfiltered = client.get(path, auth=ALICE).json()
    assert doc_ids(unfiltered) == ids_of(world, "first", "second", "none")
    response = client.get(path, params={"module_id": world[name]}, auth=ALICE)
    assert response.status_code == 200, response.text
    assert doc_ids(response.json()) == ids_of(world, name)


def test_progress_with_a_module_lists_only_its_sources(client, world) -> None:
    assert doc_ids(client.get("/progress", auth=ALICE).json()) == ids_of(world, "first", "second", "none")
    for name in ("first", "second"):
        response = client.get("/progress", params={"module_id": world[name]}, auth=ALICE)
        assert response.status_code == 200, response.text
        assert doc_ids(response.json()) == ids_of(world, name)


def test_calibration_with_a_module_counts_only_its_sources(client, world) -> None:
    everything = client.get("/calibration", auth=ALICE).json()
    sure = next(level for level in everything["levels"] if level["confidence"] == 3)
    assert sure["count"] == 3 and sure["wrong"] == 3
    for name in ("first", "second"):
        response = client.get("/calibration", params={"module_id": world[name]}, auth=ALICE)
        assert response.status_code == 200, response.text
        body = response.json()
        sure = next(level for level in body["levels"] if level["confidence"] == 3)
        assert sure["count"] == 1 and sure["wrong"] == 1
        assert doc_ids(body["sure_but_wrong"]) == ids_of(world, name)


def test_a_source_moved_to_another_module_takes_its_answers_along(client, monkeypatch, world) -> None:
    doc = world["docs"]["first"]
    assert put_module(client, doc["document_id"], world["second"]).status_code in (200, 204)
    now = datetime.now(timezone.utc) + timedelta(days=1)
    assert due(client, now, monkeypatch, module_id=world["first"])["items"] == []
    assert doc_ids(due(client, now, monkeypatch, module_id=world["second"])["items"]) == ids_of(world, "first", "second")
    assert client.get("/history", params={"module_id": world["first"]}, auth=ALICE).json() == []
    assert client.get("/progress", params={"module_id": world["first"]}, auth=ALICE).json() == []


def test_a_source_taken_out_of_its_module_leaves_the_filter(client, monkeypatch, world) -> None:
    put_module(client, world["docs"]["first"]["document_id"], None)
    assert client.get("/history", params={"module_id": world["first"]}, auth=ALICE).json() == []
    assert len(client.get("/history", auth=ALICE).json()) == 3


def test_an_empty_module_gives_empty_lists_not_an_error(client, monkeypatch) -> None:
    empty = make_module(client, "Empty")
    other = in_module(client, None)
    grade(client, monkeypatch, other["chunk_id"], 0, confidence=3)
    params = {"module_id": empty}
    body = due(client, datetime.now(timezone.utc) + timedelta(days=1), monkeypatch, **params)
    assert body["items"] == [] and body["due_count"] == 0 and body["next_due_at"] is None
    for path in ("/history", "/review", "/progress"):
        response = client.get(path, params=params, auth=ALICE)
        assert response.status_code == 200 and response.json() == [], path
    calibration = client.get("/calibration", params=params, auth=ALICE)
    assert calibration.status_code == 200, calibration.text
    assert [level["count"] for level in calibration.json()["levels"]] == [0, 0, 0]
    assert calibration.json()["sure_but_wrong"] == []


@pytest.mark.parametrize("path", ["/due", "/history", "/review", "/progress", "/calibration"])
def test_an_unknown_module_is_404_on_every_filter(client, path: str) -> None:
    assert client.get(path, params={"module_id": str(uuid.uuid4())}, auth=ALICE).status_code == 404


# ------------------------------------------------------------------ 25.13 answers inside one module


@pytest.fixture
def answer_world(client, monkeypatch) -> dict:
    first, second = make_module(client, "First"), make_module(client, "Second")
    docs = {
        "first": in_module(client, first, text="Alpha cache note one."),
        "second": in_module(client, second, text="Alpha cache note two."),
        "none": in_module(client, None, text="Alpha cache note three."),
    }
    seen: list[list[str]] = []

    def fake_answer(question, sources):
        seen.append([source.chunk_id for source in sources])
        return GeneratedAnswer(answer="ok", has_sufficient_context=True, cited_chunk_ids=[sources[0].chunk_id])

    monkeypatch.setattr("app.main.generate_answer", fake_answer)
    return {"first": first, "second": second, "docs": docs, "seen": seen}


def test_answer_without_a_module_searches_every_source(client, answer_world) -> None:
    response = client.post("/answers", json={"question": "alpha cache note?"}, auth=ALICE)
    assert response.status_code == 200, response.text
    assert set(answer_world["seen"][0]) == {d["chunk_id"] for d in answer_world["docs"].values()}


@pytest.mark.parametrize("name", ["first", "second"])
def test_answer_with_a_module_uses_only_its_sources(client, answer_world, name: str) -> None:
    mine = answer_world["docs"][name]
    response = client.post("/answers", json={"question": "alpha cache note?", "module_id": answer_world[name]}, auth=ALICE)
    assert response.status_code == 200, response.text
    body = response.json()
    assert answer_world["seen"] == [[mine["chunk_id"]]]
    assert [c["chunk_id"] for c in body["citations"]] == [mine["chunk_id"]]
    assert body["insufficient_context"] is False


def test_answer_follows_a_source_that_was_moved(client, answer_world) -> None:
    moved = answer_world["docs"]["none"]
    put_module(client, moved["document_id"], answer_world["first"])
    client.post("/answers", json={"question": "alpha cache note?", "module_id": answer_world["first"]}, auth=ALICE)
    assert set(answer_world["seen"][0]) == {answer_world["docs"]["first"]["chunk_id"], moved["chunk_id"]}


def test_answer_in_an_empty_module_finds_nothing_and_does_not_ask_the_model(client, answer_world) -> None:
    empty = make_module(client, "Empty")
    response = client.post("/answers", json={"question": "alpha cache note?", "module_id": empty}, auth=ALICE)
    assert response.status_code == 200, response.text
    assert response.json()["insufficient_context"] is True
    assert response.json()["citations"] == []
    assert answer_world["seen"] == []


def test_answer_never_reads_another_users_sources_through_a_module(client, answer_world) -> None:
    bobs_module = make_module(client, "First", BOB)
    in_module(client, bobs_module, BOB, text="Alpha cache note of Bob.")
    client.post("/answers", json={"question": "alpha cache note?", "module_id": answer_world["first"]}, auth=ALICE)
    assert answer_world["seen"] == [[answer_world["docs"]["first"]["chunk_id"]]]


def test_answer_with_an_unknown_module_is_404_and_does_not_ask_the_model(client, answer_world) -> None:
    response = client.post("/answers", json={"question": "q?", "module_id": str(uuid.uuid4())}, auth=ALICE)
    assert response.status_code == 404
    assert answer_world["seen"] == []


# ------------------------------------------------------------------ 25.9 with 25.8: the exam date comes from the module


def three_correct(client, monkeypatch, doc: dict) -> None:
    for _ in range(3):
        grade(client, monkeypatch, doc["chunk_id"], 2)


def is_due(client, monkeypatch, doc: dict, days: float) -> bool:
    now = datetime.now(timezone.utc) + timedelta(days=days)
    return doc["document_id"] in doc_ids(due(client, now, monkeypatch)["items"])


def test_exam_date_in_the_module_pulls_the_review_earlier(client, monkeypatch) -> None:
    plain = in_module(client, make_module(client, "No date"))
    dated = in_module(client, make_module(client, "Exam", exam_date=(today() + timedelta(days=11)).isoformat()))
    three_correct(client, monkeypatch, plain)
    three_correct(client, monkeypatch, dated)
    # Plain interval: 3, 7, then 7 x 2.8 = 20 days. With the exam 10 days away: half of that, 5 days.
    assert not is_due(client, monkeypatch, plain, 5.1)
    assert not is_due(client, monkeypatch, plain, 19.5)
    assert is_due(client, monkeypatch, plain, 20.5)
    assert not is_due(client, monkeypatch, dated, 4.5)
    assert is_due(client, monkeypatch, dated, 5.5)


def test_a_source_in_no_module_has_no_exam_date(client, monkeypatch) -> None:
    doc = in_module(client, None)
    three_correct(client, monkeypatch, doc)
    assert not is_due(client, monkeypatch, doc, 19.5)
    assert is_due(client, monkeypatch, doc, 20.5)


def test_a_module_date_that_has_passed_has_no_effect(client, monkeypatch) -> None:
    doc = in_module(client, make_module(client, "Over", exam_date=(today() - timedelta(days=3)).isoformat()))
    three_correct(client, monkeypatch, doc)
    assert not is_due(client, monkeypatch, doc, 19.5)
    assert is_due(client, monkeypatch, doc, 20.5)


def test_an_exam_the_day_after_tomorrow_gives_a_one_day_interval(client, monkeypatch) -> None:
    # Half of the days left rounds down below 1; the interval stays at least 1 day (25.8).
    doc = in_module(client, make_module(client, "Soon", exam_date=(today() + timedelta(days=2)).isoformat()))
    three_correct(client, monkeypatch, doc)
    assert not is_due(client, monkeypatch, doc, 0.5)
    assert is_due(client, monkeypatch, doc, 1.5)


def test_exam_date_does_not_make_a_wrong_answer_wait(client, monkeypatch) -> None:
    doc = in_module(client, make_module(client, "Exam", exam_date=(today() + timedelta(days=11)).isoformat()))
    grade(client, monkeypatch, doc["chunk_id"], 0)
    assert is_due(client, monkeypatch, doc, 0.01)


def test_moving_a_source_into_a_dated_module_changes_its_schedule(client, monkeypatch) -> None:
    dated = make_module(client, "Exam", exam_date=(today() + timedelta(days=11)).isoformat())
    doc = in_module(client, None)
    three_correct(client, monkeypatch, doc)
    assert not is_due(client, monkeypatch, doc, 6)
    put_module(client, doc["document_id"], dated)
    assert is_due(client, monkeypatch, doc, 6)
    put_module(client, doc["document_id"], None)
    assert not is_due(client, monkeypatch, doc, 6)


def test_changing_and_clearing_the_module_date_changes_the_schedule(client, monkeypatch) -> None:
    module_id = make_module(client, "Exam")
    doc = in_module(client, module_id)
    three_correct(client, monkeypatch, doc)
    assert not is_due(client, monkeypatch, doc, 6)
    client.patch(f"/modules/{module_id}", json={"exam_date": (today() + timedelta(days=11)).isoformat()}, auth=ALICE)
    assert is_due(client, monkeypatch, doc, 6)
    client.patch(f"/modules/{module_id}", json={"exam_date": None}, auth=ALICE)
    assert not is_due(client, monkeypatch, doc, 6)


def test_deleting_a_dated_module_takes_the_exam_date_away(client, monkeypatch) -> None:
    module_id = make_module(client, "Exam", exam_date=(today() + timedelta(days=11)).isoformat())
    doc = in_module(client, module_id)
    three_correct(client, monkeypatch, doc)
    client.delete(f"/modules/{module_id}", auth=ALICE)
    assert not is_due(client, monkeypatch, doc, 6)


def test_another_users_module_date_does_not_touch_my_schedule(client, monkeypatch) -> None:
    make_module(client, "Exam", BOB, exam_date=(today() + timedelta(days=3)).isoformat())
    doc = in_module(client, make_module(client, "Exam", ALICE))
    three_correct(client, monkeypatch, doc)
    assert not is_due(client, monkeypatch, doc, 19.5)


# ------------------------------------------------------------------ 25.16 an old database opens


OLD_ATTEMPTS = """CREATE TABLE attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,
    chunk_id TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
    score INTEGER NOT NULL, feedback TEXT NOT NULL, attempted_at TEXT NOT NULL,
    missing_points TEXT NOT NULL DEFAULT '[]', quote TEXT,
    key_points TEXT NOT NULL DEFAULT '[]', user_id TEXT)"""


def old_database(path: Path) -> None:
    with sqlite3.connect(path) as db:
        db.execute(OLD_ATTEMPTS)
        db.execute(
            "INSERT INTO attempts (document_id, chunk_id, question, answer, score, feedback,"
            " attempted_at, user_id) VALUES ('d', 'd:0', 'Q?', 'A', 2, 'ok', '2026-01-01T00:00:00+00:00', 'alice')"
        )


def test_old_database_keeps_its_rows_and_gets_the_module_tables(tmp_path) -> None:
    path = tmp_path / "old.db"
    old_database(path)
    learning.init_db(str(path))
    learning.init_db(str(path))  # a second start changes nothing
    assert learning.query(str(path), "SELECT question, score FROM attempts") == [{"question": "Q?", "score": 2}]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM modules").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM document_modules").fetchone() == (0,)
        columns = {row[1] for row in db.execute("PRAGMA table_info(modules)")}
    assert {"id", "user_id", "name", "exam_date", "created_at"} <= columns


def test_the_app_starts_on_an_old_database_and_modules_work(qdrant, monkeypatch, tmp_path) -> None:
    path = tmp_path / "old.db"
    old_database(path)
    monkeypatch.setenv("STUDY_DB_PATH", str(path))
    with TestClient(app) as client:
        assert modules(client) == []
        module_id = make_module(client, "Maths")
        assert [m["name"] for m in modules(client)] == ["Maths"]
        assert client.get("/history", params={"module_id": module_id}, auth=ALICE).json() == []
        assert [item["question"] for item in client.get("/history", auth=ALICE).json()] == ["Q?"]
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM attempts").fetchone() == (1,)
