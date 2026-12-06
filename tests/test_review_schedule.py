"""Tests for SPEC.md section 25, part C (25.7 to 25.9): review schedule with an ease for each question.

Times are stored as ISO text with a UTC offset, as the app stores them.
Ease starts at 2.5 and moves +0.10 / -0.15 / -0.30 for score 2 / 1 / 0, kept within 1.3 and 3.0.
Readings of the spec: the exam date limit applies to the due time of the latest attempt only (it does not
change the intervals that later answers build on); "days left" is the calendar days from the date of the
latest attempt to the exam date.
"""
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from qdrant_client import QdrantClient

from app.main import app
from app.quiz import GradeResult
from app.vector_store import EMBEDDING_SIZE

PASSWORD = "test-password"
AUTH = ("user", PASSWORD)

START = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)
MIDNIGHT = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)  # exam tests: days left are then exact


# ------------------------------------------------------------ helpers and fixtures


def attempts_from(spec, start):
    """spec: scores, or (score, confidence) pairs; one attempt a day from start."""
    out = []
    for i, item in enumerate(spec):
        score, confidence = item if isinstance(item, tuple) else (item, None)
        out.append((score, confidence, (start + timedelta(days=i)).isoformat()))
    return out


def state(spec, exam_date=None, start=START):
    from app.learning import review_state

    return review_state(attempts_from(spec, start), exam_date)


def last_time(spec, start=START):
    return start + timedelta(days=len(spec) - 1)


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    vector = [0.0] * EMBEDDING_SIZE
    vector[0] = 1.0
    return [list(vector) for _ in texts]


@pytest.fixture(autouse=True)
def base_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("STUDY_DB_PATH", str(tmp_path / "study.db"))
    monkeypatch.setattr("app.main.create_embeddings", fake_embeddings)


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    store = QdrantClient(":memory:")
    store.close = lambda: None
    monkeypatch.setattr("app.main.qdrant_client", store)
    with TestClient(app) as test_client:
        yield test_client


def upload_text(client: TestClient, text: str = "Some text.") -> dict:
    response = client.post("/documents", files={"file": ("notes.txt", text, "text/plain")}, auth=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def grade(client, chunk_id, score, monkeypatch, question="Q?") -> None:
    monkeypatch.setattr(
        "app.main.grade_answer",
        lambda q, s, a, k: GradeResult(score=score, feedback="fb", missing_points=[]),
    )
    response = client.post(
        "/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "a"}, auth=AUTH
    )
    assert response.status_code == 200, response.text


def due(client, now, monkeypatch) -> dict:
    monkeypatch.setattr("app.main.utc_now", lambda: now)
    response = client.get("/due", auth=AUTH)
    assert response.status_code == 200
    return response.json()


# ------------------------------------------------------------ 25.7 ease and interval

# (attempts, ease after the last one, interval in days after the last one); the arithmetic is on each line.
RULE_CASES = [
    # one attempt
    ([0], 2.2, 0),                    # 2.5-0.3
    ([1], 2.35, 1),                   # 2.5-0.15
    ([2], 2.6, 3),                    # 2.5+0.1; first correct -> 3
    # plain runs of correct answers
    ([2, 2], 2.7, 7),                 # second correct -> 7
    ([2, 2, 2], 2.8, 20),             # 7*2.8=19.6 -> 20
    ([2, 2, 2, 2], 2.9, 58),          # 20*2.9=58
    ([2, 2, 2, 2, 2], 3.0, 174),      # 58*3.0=174
    ([2] * 6, 3.0, 180),              # 174*3.0=522 -> cap 180
    ([2] * 8, 3.0, 180),              # 180*3.0=540 -> cap 180
    # after a wrong answer
    ([0, 2], 2.3, 3),                 # 2.5-0.3+0.1=2.3; run starts again -> 3
    ([0, 2, 2], 2.4, 7),              # 2.4
    ([0, 2, 2, 2], 2.5, 18),          # 7*2.5=17.5 -> 18 (Python round, half to even)
    ([0, 2, 2, 2, 2], 2.6, 47),       # 18*2.6=46.8 -> 47
    ([2, 2, 0], 2.4, 0),              # 2.6, 2.7, 2.7-0.3=2.4
    ([2, 2, 2, 0], 2.5, 0),           # 2.6, 2.7, 2.8, 2.8-0.3=2.5
    ([2, 2, 0, 2], 2.5, 3),           # 2.4+0.1; run broken -> 3
    ([2, 2, 0, 2, 2, 2], 2.7, 19),    # 2.6, 2.7, 2.4, 2.5, 2.6, 2.7; 3, 7, 7*2.7=18.9 -> 19
    ([0, 0, 2, 2, 2], 2.2, 15),       # 2.2, 1.9, 2.0, 2.1, 2.2; 3, 7, 7*2.2=15.4 -> 15
    # after a partly right answer
    ([2, 2, 1], 2.55, 1),             # 2.7-0.15
    ([2, 2, 1, 2], 2.65, 3),          # 2.55+0.1; run broken -> 3
    ([2, 1, 2, 2, 2], 2.75, 19),      # 2.6, 2.45, 2.55, 2.65, 2.75; 3, 7, 7*2.75=19.25 -> 19
    ([1, 1], 2.2, 1),                 # 2.35-0.15
    ([1, 0, 2], 2.15, 3),             # 2.35, 2.05, 2.15
    # a guess (confidence 1) with score 2 counts as score 1 everywhere
    ([(2, 1)], 2.35, 1),              # 2.5-0.15, 1 day
    ([(2, 1), 2], 2.45, 3),           # 2.35+0.1; the guess did not start a run -> 3
    ([2, 2, (2, 1)], 2.55, 1),        # 2.6, 2.7, 2.7-0.15; run broken
    ([2, 2, (2, 1), 2], 2.65, 3),     # 2.55+0.1
    ([2, 2, 2, (2, 1), 2, 2, 2], 2.95, 21),  # 2.6,2.7,2.8,2.65,2.75,2.85,2.95; 3, 7, 7*2.95=20.65 -> 21
    # confidence 2 and 3 change nothing; a guess with score 1 or 0 is the same as without
    ([(2, 3), (2, 2), (2, 3)], 2.8, 20),
    ([(2, 2), (2, 3), (2, 2), (2, 3)], 2.9, 58),
    ([(1, 1)], 2.35, 1),
    ([(0, 1)], 2.2, 0),
    ([(0, 3), (2, 3)], 2.3, 3),
    ([(1, 2), (2, 2)], 2.45, 3),      # 2.35+0.1
]


@pytest.mark.parametrize(("spec", "ease", "days"), RULE_CASES)
def test_ease_and_interval_follow_the_attempts(spec, ease, days) -> None:
    result = state(spec)
    assert result.ease == pytest.approx(ease, abs=1e-6)
    assert result.due_at == last_time(spec) + timedelta(days=days)


def test_due_at_is_the_time_of_the_latest_attempt_plus_the_interval() -> None:
    odd = datetime(2026, 5, 17, 8, 41, 5, 123456, tzinfo=timezone.utc)
    # attempts on day 0 and day 1; second correct -> 7 days after the second attempt
    assert state([2, 2], start=odd).due_at == odd + timedelta(days=1) + timedelta(days=7)


def test_ease_never_leaves_its_limits_at_the_bottom() -> None:
    # 2.2, 1.9, 1.6, 1.3, then it stays at 1.3 (5 steps of -0.3 would give 1.0)
    assert [state([0] * n).ease for n in (1, 2, 3, 4, 5, 8)] == pytest.approx([2.2, 1.9, 1.6, 1.3, 1.3, 1.3])
    # the limit holds at each step: 1.3 + 0.1 = 1.4 (not 1.0 + 0.1)
    assert state([0] * 5 + [2]).ease == pytest.approx(1.4)
    assert state([0] * 5 + [1]).ease == pytest.approx(1.3)  # 1.3 - 0.15 -> held at 1.3


def test_ease_never_leaves_its_limits_at_the_top() -> None:
    assert [state([2] * n).ease for n in (5, 6, 7, 10)] == pytest.approx([3.0, 3.0, 3.0, 3.0])
    # 3.0 - 0.3 = 2.7 (not 3.2 - 0.3 = 2.9, which a limit applied only at the end would give)
    assert state([2] * 7 + [0]).ease == pytest.approx(2.7)
    assert state([2] * 7 + [1]).ease == pytest.approx(2.85)  # 3.0 - 0.15


def test_the_interval_depends_on_the_past_not_on_a_fixed_ladder() -> None:
    # Both end on the fifth correct answer in the same shape, but the ease differs.
    assert state([2] * 5).due_at - last_time([2] * 5) == timedelta(days=174)          # 58*3.0
    assert state([0, 0, 2, 2, 2]).due_at - last_time([0] * 5) == timedelta(days=15)  # 7*2.2=15.4


def test_result_is_an_ease_and_a_time_with_a_zone() -> None:
    result = state([2])
    ease, due_at = result
    assert (ease, due_at) == (result.ease, result.due_at)
    assert due_at.tzinfo is not None


# ------------------------------------------------------------ 25.8 exam date


def exam_state(spec, days_left):
    exam = (MIDNIGHT + timedelta(days=len(spec) - 1)).date() + timedelta(days=days_left)
    return state(spec, exam, start=MIDNIGHT)


@pytest.mark.parametrize(("spec", "days_left", "interval"), [
    ([2, 2, 2], 10, 5),       # plain 20; half of 10 = 5
    ([2], 1, 1),              # plain 3; half of 1 = 0.5 -> 0, at least 1 -> 1
    ([2], 2, 1),              # plain 3; half of 2 = 1
    ([2], 3, 1),              # plain 3; half of 3 = 1.5 -> 1
    ([2], 5, 2),              # plain 3; half of 5 = 2.5 -> 2
    ([2], 6, 3),              # plain 3; half of 6 = 3, same as plain
    ([2, 2], 7, 3),           # plain 7; half of 7 = 3.5 -> 3
    ([2, 2], 14, 7),          # plain 7; half of 14 = 7
    ([2, 2], 30, 7),          # plain 7; half of 30 = 15 is more, plain stays
    ([2, 2, 2], 100, 20),     # plain 20; half of 100 = 50 is more
    ([2, 2, 2, 2], 40, 20),   # plain 58; half of 40 = 20
    ([1], 1, 1),              # plain 1; half of 1 -> 0, at least 1 -> 1
    ([1], 10, 1),             # plain 1; half of 10 = 5 is more
    ([0], 10, 0),             # plain 0 stays 0
    ([0], 1, 0),
])
def test_exam_date_shortens_the_interval(spec, days_left, interval) -> None:
    assert exam_state(spec, days_left).due_at == MIDNIGHT + timedelta(days=len(spec) - 1 + interval)


def test_exam_date_does_not_change_the_ease() -> None:
    assert exam_state([2, 2, 2], 10).ease == pytest.approx(2.8)


@pytest.mark.parametrize("offset", [0, -1, -30])
def test_exam_date_on_or_before_the_day_of_the_latest_attempt_has_no_effect(offset) -> None:
    # the latest attempt is on day 2; plain interval 20
    exam = (MIDNIGHT + timedelta(days=2)).date() + timedelta(days=offset)
    assert state([2, 2, 2], exam, start=MIDNIGHT).due_at == MIDNIGHT + timedelta(days=2 + 20)


def test_no_exam_date_is_the_plain_rule() -> None:
    assert state([2, 2, 2], None).due_at == last_time([2, 2, 2]) + timedelta(days=20)


def test_exam_days_left_count_from_the_latest_attempt_not_the_first() -> None:
    # attempts on day 0, 1, 2; exam on day 12 -> 10 days left -> 5 days
    result = state([2, 2, 2], MIDNIGHT.date() + timedelta(days=12), start=MIDNIGHT)
    assert result.due_at == MIDNIGHT + timedelta(days=2 + 5)


# ------------------------------------------------------------ 25.9 GET /due


def close(a: str, b: datetime) -> bool:
    return abs(datetime.fromisoformat(a) - b) < timedelta(minutes=2)


@pytest.mark.parametrize(("scores", "days", "ease"), [
    ([2, 2, 2], 20, 2.8),             # 7*2.8=19.6 -> 20
    ([2, 2, 2, 2], 58, 2.9),          # 20*2.9=58
    ([2, 2, 2, 2, 2], 174, 3.0),      # 58*3.0=174
    ([2, 2, 2, 2, 2, 2], 180, 3.0),   # 174*3.0=522 -> cap 180
    ([0, 2, 2, 2], 18, 2.5),          # 7*2.5=17.5 -> 18
    ([2, 2, 0, 2], 3, 2.5),           # run broken -> 3
    ([2, 2, 1], 1, 2.55),             # 2.7-0.15; 1 day
    ([0], 0, 2.2),                    # due at once
])
def test_due_follows_the_new_rule(client, monkeypatch, scores, days, ease) -> None:
    chunk_id = upload_text(client)["chunks"][0]["chunk_id"]
    for score in scores:
        grade(client, chunk_id, score, monkeypatch)
    now = datetime.now(timezone.utc)

    before = due(client, now + timedelta(days=days) - timedelta(minutes=2), monkeypatch)
    after = due(client, now + timedelta(days=days, minutes=2), monkeypatch)

    if days:
        assert before["items"] == [] and before["due_count"] == 0
        assert close(before["next_due_at"], now + timedelta(days=days))
    [item] = after["items"]
    assert after["due_count"] == 1 and after["next_due_at"] is None
    assert item["ease"] == pytest.approx(ease, abs=1e-6)


def test_the_old_ladder_is_gone(client, monkeypatch) -> None:
    chunk_id = upload_text(client)["chunks"][0]["chunk_id"]
    for _ in range(3):
        grade(client, chunk_id, 2, monkeypatch)
    # old rule: third correct answer came back after 14 days; new rule: 20 days
    body = due(client, datetime.now(timezone.utc) + timedelta(days=15), monkeypatch)
    assert body["items"] == [] and body["due_count"] == 0


def test_each_question_has_its_own_ease(client, monkeypatch) -> None:
    chunk_id = upload_text(client)["chunks"][0]["chunk_id"]
    for _ in range(2):
        grade(client, chunk_id, 0, monkeypatch, question="Hard one")  # 2.2, 1.9; due at once
    for _ in range(2):
        grade(client, chunk_id, 2, monkeypatch, question="Easy one")  # 2.6, 2.7; due in 7 days
    body = due(client, datetime.now(timezone.utc) + timedelta(days=8), monkeypatch)
    assert {item["question"]: item["ease"] for item in body["items"]} == {
        "Hard one": pytest.approx(1.9),
        "Easy one": pytest.approx(2.7),
    }


def test_next_due_at_is_the_earliest_question_not_yet_due(client, monkeypatch) -> None:
    chunk_id = upload_text(client)["chunks"][0]["chunk_id"]
    grade(client, chunk_id, 2, monkeypatch, question="Once")  # 3 days
    for _ in range(3):
        grade(client, chunk_id, 2, monkeypatch, question="Thrice")  # 20 days
    now = datetime.now(timezone.utc)

    body = due(client, now + timedelta(days=1), monkeypatch)
    assert body["items"] == [] and body["due_count"] == 0
    assert close(body["next_due_at"], now + timedelta(days=3))

    body = due(client, now + timedelta(days=4), monkeypatch)
    assert [item["question"] for item in body["items"]] == ["Once"] and body["due_count"] == 1
    assert close(body["next_due_at"], now + timedelta(days=20))
