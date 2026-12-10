"""Tests for SPEC.md section 27, part A (27.1 to 27.9): review settings the user can change.

Intervals are measured as (due time - time of the latest attempt). Default numbers: partly 1, first 3,
second 7, start ease 2.5, max 180. Pace changes only the final interval (x0.7 / x1.0 / x1.4, Python round,
kept within 1 and max_days); the run of plain intervals that later ones grow from is not changed.
Ease steps are +0.10 / -0.15 / -0.30, kept within 1.3 and 3.0 and rounded to 2 decimals.
"""
import sqlite3
import uuid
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
ALICE = ("alice", PASSWORD)
BOB = ("bob", PASSWORD)

START = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)  # midnight: days left are exact

DEFAULTS = {"pace": "normal", "partly_days": 1, "first_days": 3, "second_days": 7, "start_ease": 2.5,
            "max_days": 180}
LIMITS = {
    "partly_days": [1, 7], "first_days": [1, 30], "second_days": [1, 60], "start_ease": [1.3, 3.0],
    "max_days": [30, 365], "pace": ["more", "normal", "less"],
}


# ------------------------------------------------------------ helpers and fixtures


def settings_with(**changes):
    from app.learning import DEFAULT_REVIEW_SETTINGS

    return DEFAULT_REVIEW_SETTINGS._replace(**changes)


def attempts_from(spec):
    """spec: scores, or (score, confidence) pairs; one attempt a day from START."""
    out = []
    for i, item in enumerate(spec):
        score, confidence = item if isinstance(item, tuple) else (item, None)
        out.append((score, confidence, (START + timedelta(days=i)).isoformat()))
    return out


def state(spec, settings=None, exam_date=None):
    from app.learning import review_state

    if settings is None:
        return review_state(attempts_from(spec), exam_date)
    return review_state(attempts_from(spec), exam_date, settings)


def interval(spec, **changes) -> int:
    """Whole days between the latest attempt and the due time."""
    result = state(spec, settings_with(**changes))
    delta = result.due_at - (START + timedelta(days=len(spec) - 1))
    assert delta % timedelta(days=1) == timedelta(0)
    return delta.days


def interval_with_deadline(spec, days_left, **changes) -> int:
    last = START + timedelta(days=len(spec) - 1)
    result = state(spec, settings_with(**changes), last.date() + timedelta(days=days_left))
    return (result.due_at - last).days


def fake_embeddings(texts: list[str]) -> list[list[float]]:
    return [[1.0] + [0.0] * (EMBEDDING_SIZE - 1) for _ in texts]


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


def body(**changes) -> dict:
    return {**DEFAULTS, **changes}


def put(client, payload, who=ALICE):
    return client.put("/review-settings", json=payload, auth=who)


def get(client, who=ALICE):
    return client.get("/review-settings", auth=who)


def upload_text(client, who=ALICE) -> str:
    text = f"Study text {uuid.uuid4().hex}."
    response = client.post("/documents", files={"file": ("n.txt", text, "text/plain")}, auth=who)
    assert response.status_code == 200, response.text
    return response.json()["chunks"][0]["chunk_id"]


def grade(client, monkeypatch, chunk_id, score, who=ALICE, question="Q?") -> None:
    monkeypatch.setattr(
        "app.main.grade_answer", lambda *a: GradeResult(score=score, feedback="fb", missing_points=[])
    )
    response = client.post(
        "/quiz/grade", json={"question": question, "chunk_id": chunk_id, "answer": "a"}, auth=who
    )
    assert response.status_code == 200, response.text


def due(client, now, monkeypatch, who=ALICE) -> dict:
    monkeypatch.setattr("app.main.utc_now", lambda: now)
    response = client.get("/due", auth=who)
    assert response.status_code == 200
    return response.json()


def close(text: str, expected: datetime) -> bool:
    return abs(datetime.fromisoformat(text) - expected) < timedelta(minutes=2)


def rows(sql: str, params: tuple = ()) -> list[tuple]:
    import os

    db = sqlite3.connect(os.environ["STUDY_DB_PATH"])
    try:
        return db.execute(sql, params).fetchall()
    finally:
        db.close()


# ------------------------------------------------------------ 27.1 the settings type


def test_defaults_are_the_agreed_numbers() -> None:
    from app.learning import DEFAULT_REVIEW_SETTINGS, ReviewSettings

    assert DEFAULT_REVIEW_SETTINGS == ReviewSettings("normal", 1, 3, 7, 2.5, 180)
    assert DEFAULT_REVIEW_SETTINGS._fields == (
        "pace", "partly_days", "first_days", "second_days", "start_ease", "max_days")


def test_default_settings_give_the_old_intervals() -> None:
    # same numbers as the existing 25.7 tests: 3, 7, 20, 58, 174, cap 180
    assert [interval([2] * n) for n in (1, 2, 3, 4, 5, 6)] == [3, 7, 20, 58, 174, 180]
    assert interval([1]) == 1 and interval([0]) == 0


def test_review_state_without_settings_equals_default_settings() -> None:
    from app.learning import DEFAULT_REVIEW_SETTINGS

    for spec in ([2, 2, 2], [0, 2, 2, 2], [1, 2], [(2, 1), 2]):
        assert state(spec) == state(spec, DEFAULT_REVIEW_SETTINGS)


# ------------------------------------------------------------ 27.3, 27.4 pace


@pytest.mark.parametrize(("pace", "spec", "days"), [
    # the examples of 27.4
    ("more", [2], 2),            # 3*0.7=2.1 -> 2
    ("more", [2, 2], 5),         # 7*0.7=4.9 -> 5
    ("less", [2], 4),            # 3*1.4=4.2 -> 4
    ("less", [2, 2], 10),        # 7*1.4=9.8 -> 10
    ("less", [1], 1),            # 1*1.4=1.4 -> 1
    ("more", [1], 1),            # 1*0.7=0.7 -> 1 (kept at least 1)
    ("normal", [1], 1),
    ("normal", [2], 3),
    ("normal", [2, 2], 7),
    # longer runs: the plain chain is 20, 58, 174 (not the paced numbers)
    ("more", [2, 2, 2], 14),     # plain 20 -> 14
    ("less", [2, 2, 2], 28),     # plain 20 -> 28
    ("more", [2, 2, 2, 2], 41),  # plain 58 -> 40.6 -> 41
    ("less", [2, 2, 2, 2], 81),  # plain 58 -> 81.2 -> 81
    ("more", [2] * 5, 122),      # plain 174 -> 121.8 -> 122
    ("less", [2] * 5, 180),      # plain 174 -> 243.6, kept at 180
])
def test_pace_changes_the_final_interval(pace, spec, days) -> None:
    assert interval(spec, pace=pace) == days


@pytest.mark.parametrize("pace", ["more", "normal", "less"])
def test_score_zero_is_due_at_once_with_every_pace(pace) -> None:
    assert interval([0], pace=pace) == 0
    assert interval([2, 2, 0], pace=pace) == 0
    assert interval([(0, 1)], pace=pace) == 0
    assert interval([0], pace=pace, partly_days=7, start_ease=3.0, max_days=30) == 0


@pytest.mark.parametrize(("pace", "partly", "days"), [
    ("more", 1, 1),     # 0.7 -> 1, kept at least 1
    ("less", 1, 1),     # 1.4 -> 1
    ("more", 7, 5),     # 4.9 -> 5
    ("less", 7, 10),    # 9.8 -> 10
    ("normal", 7, 7),
    ("more", 4, 3),     # 2.8 -> 3
    ("less", 4, 6),     # 5.6 -> 6
    ("more", 2, 1),     # 1.4 -> 1
    ("less", 2, 3),     # 2.8 -> 3
])
def test_pace_on_a_score_one_answer(pace, partly, days) -> None:
    assert interval([1], pace=pace, partly_days=partly) == days
    assert interval([2, 2, 1], pace=pace, partly_days=partly) == days  # a run before it changes nothing


def test_pace_does_not_change_the_chain_later_intervals_grow_from() -> None:
    # Ease after three correct answers is 2.8. The third plain interval is 7*2.8 = 19.6 -> 20.
    # `less` makes the second answer 10, but the third must still grow from 7: 20 * 1.4 = 28.
    # Growing from 10 would give plain 28 and then 39.
    assert interval([2, 2, 2], pace="less") == 28
    assert interval([2, 2, 2], pace="more") == 14
    assert interval([2, 2, 2], pace="normal") == 20
    # four correct: plain 58 whatever the pace
    assert interval([2] * 4, pace="less", max_days=365) == 81
    assert interval([2] * 4, pace="more", max_days=365) == 41


def test_pace_does_not_change_ease() -> None:
    for pace in ("more", "normal", "less"):
        assert state([2, 2, 1, 2], settings_with(pace=pace)).ease == pytest.approx(2.65)


def test_pace_after_a_break_in_the_run() -> None:
    # [2,2,0,2,2,2]: eases 2.6, 2.7, 2.4, 2.5, 2.6, 2.7; plain 3, 7, 7*2.7=18.9 -> 19
    assert interval([2, 2, 0, 2, 2, 2], pace="normal") == 19
    assert interval([2, 2, 0, 2, 2, 2], pace="less") == 27   # 26.6
    assert interval([2, 2, 0, 2, 2, 2], pace="more") == 13   # 13.3


@pytest.mark.parametrize(("pace", "spec", "max_days", "days"), [
    ("less", [2] * 5, 180, 180),     # plain 174 -> 243.6, kept at 180
    ("less", [2] * 6, 180, 180),     # plain 180 -> 252, kept at 180
    ("less", [2] * 4, 30, 30),       # plain 58 capped to 30 -> 42, kept at 30
    ("less", [2, 2, 2], 30, 28),     # plain 20 -> 28 is below 30
    ("more", [2] * 4, 30, 21),       # plain 58 capped to 30 -> 21
    ("normal", [2] * 4, 30, 30),
    ("less", [2] * 5, 365, 244),     # plain 174 -> 243.6 -> 244
    ("more", [2] * 5, 365, 122),
    ("less", [2] * 6, 365, 365),     # plain 522 capped to 365 -> 511, kept at 365
])
def test_max_days_caps_the_interval_after_pace(pace, spec, max_days, days) -> None:
    assert interval(spec, pace=pace, max_days=max_days) == days


def test_max_days_caps_the_plain_chain_too() -> None:
    # max 30: plain 3, 7, 20, then 20*2.9=58 -> 30; the next grows from 30, not from 58
    # ease 2.9 -> 3.0: 30*3.0 = 90 -> 30
    assert [interval([2] * n, max_days=30) for n in (3, 4, 5)] == [20, 30, 30]


# ------------------------------------------------------------ 27.3 numbers


@pytest.mark.parametrize(("changes", "spec", "days"), [
    ({"partly_days": 3}, [1], 3),
    ({"partly_days": 7}, [1], 7),
    ({"partly_days": 3}, [2, 2, 1], 3),
    ({"partly_days": 3}, [(2, 1)], 3),            # a guess counts as score 1
    ({"partly_days": 5}, [(2, 1)], 5),
    ({"partly_days": 3}, [2], 3),                 # does not touch first_days (default 3)
    ({"partly_days": 5}, [2], 3),
    ({"first_days": 5}, [2], 5),
    ({"first_days": 1}, [2], 1),
    ({"first_days": 30, "second_days": 30}, [2], 30),
    ({"first_days": 5}, [2, 2], 7),               # does not touch second_days
    ({"second_days": 10}, [2, 2], 10),
    ({"first_days": 1, "second_days": 1}, [2, 2], 1),
    ({"second_days": 60}, [2, 2], 60),
    ({"first_days": 5, "second_days": 10}, [2, 2, 2], 28),   # 10*2.8
    ({"second_days": 60}, [2, 2, 2], 168),                   # 60*2.8
    ({"second_days": 3, "first_days": 3}, [2, 2, 2], 8),     # 3*2.8=8.4 -> 8
    ({"max_days": 30}, [2, 2, 2, 2], 30),
    ({"max_days": 365}, [2] * 6, 365),                       # 174*3.0=522 -> 365
    ({"partly_days": 4}, [0, 1], 4),
])
def test_custom_numbers(changes, spec, days) -> None:
    assert interval(spec, **changes) == days


def test_a_run_broken_by_score_one_starts_again_at_first_days() -> None:
    assert interval([2, 2, 1, 2], first_days=5, partly_days=2) == 5
    assert interval([2, 2, 1, 2, 2], first_days=5, second_days=9, partly_days=2) == 9


@pytest.mark.parametrize(("start_ease", "spec", "ease", "days"), [
    (3.0, [2], 3.0, 3),            # 3.1 held at 3.0
    (3.0, [0], 2.7, 0),
    (3.0, [1], 2.85, 1),
    (1.3, [2], 1.4, 3),
    (1.3, [0], 1.3, 0),            # 1.0 held at 1.3
    (1.3, [1], 1.3, 1),
    (2.0, [2], 2.1, 3),
    (2.0, [(2, 1)], 1.85, 1),      # a guess: -0.15
    (3.0, [2, 2, 2], 3.0, 21),     # 7*3.0 = 21 (default start gives 20)
    (2.0, [2, 2, 2], 2.3, 16),     # 2.1, 2.2, 2.3; 7*2.3 = 16.1 -> 16
    (1.3, [2, 2, 2], 1.6, 11),     # 1.4, 1.5, 1.6; 7*1.6 = 11.2 -> 11
    (2.5, [2, 2, 2], 2.8, 20),
])
def test_start_ease_changes_ease_and_later_intervals(start_ease, spec, ease, days) -> None:
    result = state(spec, settings_with(start_ease=start_ease))
    assert result.ease == pytest.approx(ease, abs=1e-6)
    assert interval(spec, start_ease=start_ease) == days


# ------------------------------------------------------------ 27.3 guess and score zero


@pytest.mark.parametrize("changes", [
    {}, {"pace": "less"}, {"pace": "more"}, {"partly_days": 4}, {"start_ease": 2.0, "pace": "less"},
])
def test_a_guess_counts_as_score_one_with_any_settings(changes) -> None:
    for before in ([], [2, 2], [0]):
        guess = state(before + [(2, 1)], settings_with(**changes))
        partly = state(before + [1], settings_with(**changes))
        assert guess.ease == pytest.approx(partly.ease)
        assert guess.due_at == partly.due_at


@pytest.mark.parametrize("changes", [
    {}, {"pace": "less"}, {"pace": "more"}, {"partly_days": 7, "first_days": 30, "pace": "less"},
    {"max_days": 30}, {"start_ease": 1.3},
])
def test_score_zero_is_always_due_at_once(changes) -> None:
    for before in ([], [2], [2, 2, 2], [1]):
        assert interval(before + [0], **changes) == 0
        assert interval(before + [(0, 1)], **changes) == 0
        assert interval(before + [(0, 3)], **changes) == 0


# ------------------------------------------------------------ 27.4 deadline rule after pace


@pytest.mark.parametrize(("pace", "spec", "days_left", "days"), [
    ("less", [2, 2], 14, 7),       # paced 10; half of 14 = 7
    ("less", [2, 2], 30, 10),      # paced 10; half of 30 = 15 is more
    ("less", [2, 2], 7, 3),        # paced 10; half of 7 = 3
    ("more", [2, 2], 6, 3),        # paced 5; half of 6 = 3
    ("more", [2, 2], 20, 5),       # paced 5; half is 10
    ("less", [2], 5, 2),           # paced 4; half of 5 = 2
    ("less", [2], 1, 1),           # paced 4; half of 1 -> 0, at least 1
    ("more", [2, 2, 2], 10, 5),    # paced 14; half of 10 = 5
    ("less", [2, 2, 2], 100, 28),  # paced 28; half is 50
    ("less", [2] * 6, 100, 50),    # paced and capped 180; half of 100 = 50
    ("more", [1], 1, 1),           # paced 1; stays 1
    ("less", [0], 10, 0),          # score 0 stays 0
])
def test_deadline_rule_applies_after_pace(pace, spec, days_left, days) -> None:
    assert interval_with_deadline(spec, days_left, pace=pace) == days


def test_deadline_on_or_before_the_latest_attempt_does_not_shorten_a_paced_interval() -> None:
    for days_left in (0, -1, -30):
        assert interval_with_deadline([2, 2], days_left, pace="less") == 10


# ------------------------------------------------------------ 27.6 saving and reading


@pytest.fixture
def db(tmp_path: Path) -> str:
    from app.learning import init_db

    path = str(tmp_path / "direct.db")
    init_db(path)
    return path


def new_user(path: str, sub: str = "g1") -> str:
    from app.learning import get_or_create_user

    return get_or_create_user(path, sub, f"{sub}@example.com", sub)


def test_get_review_settings_returns_defaults_when_nothing_is_saved(db) -> None:
    from app.learning import DEFAULT_REVIEW_SETTINGS, get_review_settings

    assert get_review_settings(db, new_user(db)) == DEFAULT_REVIEW_SETTINGS
    assert get_review_settings(db, "nobody") == DEFAULT_REVIEW_SETTINGS


@pytest.mark.parametrize("saved", [
    ("less", 3, 5, 10, 2.0, 90),
    ("more", 7, 30, 60, 1.3, 365),
    ("normal", 1, 1, 1, 3.0, 30),
])
def test_saved_settings_are_read_back(db, saved) -> None:
    from app.learning import ReviewSettings, get_review_settings, save_review_settings

    user = new_user(db)
    save_review_settings(db, user, ReviewSettings(*saved))
    result = get_review_settings(db, user)
    assert result == ReviewSettings(*saved)
    assert isinstance(result.start_ease, float) and isinstance(result.max_days, int)


def test_saving_again_replaces_the_row_of_the_user(db) -> None:
    from app.learning import ReviewSettings, get_review_settings, save_review_settings

    user = new_user(db)
    save_review_settings(db, user, ReviewSettings("less", 2, 4, 8, 2.0, 100))
    save_review_settings(db, user, ReviewSettings("more", 3, 5, 9, 2.2, 120))
    assert get_review_settings(db, user) == ReviewSettings("more", 3, 5, 9, 2.2, 120)
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM review_settings WHERE user_id = ?", (user,)).fetchone() == (1,)


def test_one_users_settings_do_not_change_another_user(db) -> None:
    from app.learning import DEFAULT_REVIEW_SETTINGS, ReviewSettings, get_review_settings, save_review_settings

    a, b = new_user(db, "a"), new_user(db, "b")
    save_review_settings(db, a, ReviewSettings("less", 2, 4, 8, 2.0, 100))
    assert get_review_settings(db, b) == DEFAULT_REVIEW_SETTINGS
    save_review_settings(db, b, ReviewSettings("more", 5, 6, 9, 2.9, 200))
    assert get_review_settings(db, a) == ReviewSettings("less", 2, 4, 8, 2.0, 100)


def test_delete_user_removes_the_settings_row(db) -> None:
    from app.learning import (
        DEFAULT_REVIEW_SETTINGS, ReviewSettings, delete_user, get_review_settings, save_review_settings,
    )

    gone, kept = new_user(db, "gone"), new_user(db, "kept")
    save_review_settings(db, gone, ReviewSettings("less", 2, 4, 8, 2.0, 100))
    save_review_settings(db, kept, ReviewSettings("more", 3, 5, 9, 2.2, 120))

    delete_user(db, gone)

    with sqlite3.connect(db) as conn:
        left = conn.execute("SELECT user_id FROM review_settings").fetchall()
    assert left == [(kept,)]
    assert get_review_settings(db, gone) == DEFAULT_REVIEW_SETTINGS
    assert get_review_settings(db, kept) == ReviewSettings("more", 3, 5, 9, 2.2, 120)


def test_schedule_uses_the_settings_it_is_given(db) -> None:
    from app.learning import DEFAULT_REVIEW_SETTINGS, ReviewSettings, save_attempt, schedule

    user = new_user(db)
    for question in ("One", "Two"):
        save_attempt(db, user, "d", "d:0", question, "a", 2, "fb")

    def days(items):
        return {i["question"]: (i["due_at"] - datetime.fromisoformat(i["attempted_at"])).days
                for i in items}

    assert days(schedule(db, user)) == {"One": 3, "Two": 3}
    assert days(schedule(db, user, settings=DEFAULT_REVIEW_SETTINGS)) == {"One": 3, "Two": 3}
    less = ReviewSettings("less", 1, 3, 7, 2.5, 180)
    assert days(schedule(db, user, settings=less)) == {"One": 4, "Two": 4}
    custom = ReviewSettings("normal", 1, 5, 7, 2.0, 180)
    items = schedule(db, user, settings=custom)
    assert days(items) == {"One": 5, "Two": 5}
    assert items[0]["ease"] == pytest.approx(2.1)


# ------------------------------------------------------------ 27.7 GET /review-settings


def test_get_before_any_put_returns_the_defaults_and_the_limits(client) -> None:
    response = get(client)
    assert response.status_code == 200
    assert response.json() == {"settings": DEFAULTS, "defaults": DEFAULTS, "limits": LIMITS}


@pytest.mark.parametrize("method", ["get", "put"])
def test_review_settings_need_sign_in(client, method) -> None:
    kwargs = {"json": body()} if method == "put" else {}
    assert getattr(client, method)("/review-settings", **kwargs).status_code == 401
    assert getattr(client, method)("/review-settings", auth=("alice", "wrong"), **kwargs).status_code == 401
    # nothing was saved by the refused calls
    assert get(client).json()["settings"] == DEFAULTS


# ------------------------------------------------------------ 27.8 PUT /review-settings


CUSTOM = {"pace": "less", "partly_days": 3, "first_days": 4, "second_days": 9, "start_ease": 2.1,
          "max_days": 120}


@pytest.mark.parametrize("payload", [CUSTOM, body(pace="more"), body(start_ease=1.3, max_days=30)])
def test_put_saves_and_returns_the_same_shape_as_get(client, payload) -> None:
    response = put(client, payload)
    assert response.status_code == 200, response.text
    assert response.json() == {"settings": payload, "defaults": DEFAULTS, "limits": LIMITS}
    assert get(client).json() == {"settings": payload, "defaults": DEFAULTS, "limits": LIMITS}


@pytest.mark.parametrize(("changes", "ok"), [
    # partly_days 1 to 7
    ({"partly_days": 1}, True), ({"partly_days": 7}, True),
    ({"partly_days": 0}, False), ({"partly_days": 8}, False),
    # first_days 1 to 30 (second_days kept not less than first_days)
    ({"first_days": 1}, True), ({"first_days": 30, "second_days": 30}, True),
    ({"first_days": 0}, False), ({"first_days": 31, "second_days": 60}, False),
    # second_days 1 to 60 and not less than first_days
    ({"first_days": 1, "second_days": 1}, True), ({"second_days": 60}, True),
    ({"second_days": 0}, False), ({"first_days": 1, "second_days": 0}, False),
    ({"second_days": 61}, False),
    # start_ease 1.3 to 3.0
    ({"start_ease": 1.3}, True), ({"start_ease": 3.0}, True),
    ({"start_ease": 1.2}, False), ({"start_ease": 3.1}, False),
    ({"start_ease": 1.29}, False), ({"start_ease": 3.01}, False),
    # max_days 30 to 365 and not less than second_days
    ({"max_days": 30}, True), ({"max_days": 365}, True),
    ({"max_days": 29}, False), ({"max_days": 366}, False),
    # equal values are fine, one below is not
    ({"first_days": 7}, True), ({"first_days": 8}, False),
    ({"second_days": 40, "max_days": 40}, True), ({"second_days": 40, "max_days": 39}, False),
    ({"second_days": 60, "max_days": 60}, True), ({"second_days": 60, "max_days": 59}, False),
])
def test_limits_are_inclusive_and_checked(client, changes, ok) -> None:
    before = put(client, CUSTOM)
    assert before.status_code == 200
    response = put(client, body(**changes))
    if ok:
        assert response.status_code == 200, response.text
        assert get(client).json()["settings"] == body(**changes)
    else:
        assert response.status_code == 422, response.text
        assert get(client).json()["settings"] == CUSTOM


@pytest.mark.parametrize("payload", [
    body(pace="fast"), body(pace=""), body(pace="MORE"), body(pace=None), body(pace=5),
    body(partly_days="abc"), body(partly_days=None), body(partly_days=[1]), body(partly_days=2.5),
    body(first_days="abc"), body(first_days=None), body(first_days=3.5),
    body(second_days="abc"), body(second_days=None), body(second_days={"a": 1}),
    body(start_ease="abc"), body(start_ease=None), body(start_ease=[2.5]),
    body(max_days="abc"), body(max_days=None), body(max_days=100.5),
    {},
    {k: v for k, v in DEFAULTS.items() if k != "pace"},
    {k: v for k, v in DEFAULTS.items() if k != "partly_days"},
    {k: v for k, v in DEFAULTS.items() if k != "first_days"},
    {k: v for k, v in DEFAULTS.items() if k != "second_days"},
    {k: v for k, v in DEFAULTS.items() if k != "start_ease"},
    {k: v for k, v in DEFAULTS.items() if k != "max_days"},
    body(first_days=10, second_days=9),
    body(second_days=50, max_days=49),
])
def test_bad_input_is_422_and_nothing_is_saved(client, payload) -> None:
    assert put(client, CUSTOM).status_code == 200
    assert put(client, payload).status_code == 422
    assert get(client).json()["settings"] == CUSTOM


def test_a_refused_put_on_a_fresh_user_leaves_the_defaults(client) -> None:
    assert put(client, body(pace="fast")).status_code == 422
    assert put(client, body(max_days=10)).status_code == 422
    assert get(client).json()["settings"] == DEFAULTS


def test_a_not_json_body_is_422(client) -> None:
    response = client.put("/review-settings", content="not json", headers={"content-type": "application/json"},
                          auth=ALICE)
    assert response.status_code == 422
    assert get(client).json()["settings"] == DEFAULTS


# ------------------------------------------------------------ users stay apart


def test_one_users_put_does_not_change_the_other_users_get(client) -> None:
    assert put(client, CUSTOM, ALICE).status_code == 200
    assert get(client, BOB).json()["settings"] == DEFAULTS
    other = body(pace="more", partly_days=2)
    assert put(client, other, BOB).status_code == 200
    assert get(client, ALICE).json()["settings"] == CUSTOM
    assert get(client, BOB).json()["settings"] == other


# ------------------------------------------------------------ 27.5, 27.9 GET /due


def test_due_uses_the_saved_pace_at_once(client, monkeypatch) -> None:
    chunk_id = upload_text(client)
    grade(client, monkeypatch, chunk_id, 2)  # plain: due in 3 days
    now = datetime.now(timezone.utc)

    # normal: not due at 2.5 days, due at 3.5 days
    assert due(client, now + timedelta(days=2, hours=12), monkeypatch)["due_count"] == 0
    assert due(client, now + timedelta(days=3, hours=12), monkeypatch)["due_count"] == 1

    # more: 3 -> 2 days
    assert put(client, body(pace="more")).status_code == 200
    early = due(client, now + timedelta(days=1, hours=12), monkeypatch)
    assert early["due_count"] == 0 and close(early["next_due_at"], now + timedelta(days=2))
    assert due(client, now + timedelta(days=2, hours=12), monkeypatch)["due_count"] == 1

    # less: 3 -> 4 days
    assert put(client, body(pace="less")).status_code == 200
    mid = due(client, now + timedelta(days=3, hours=12), monkeypatch)
    assert mid["items"] == [] and mid["due_count"] == 0
    assert close(mid["next_due_at"], now + timedelta(days=4))
    assert due(client, now + timedelta(days=4, hours=12), monkeypatch)["due_count"] == 1

    # back to normal: 3 days again
    assert put(client, body()).status_code == 200
    assert due(client, now + timedelta(days=3, hours=12), monkeypatch)["due_count"] == 1


def test_due_uses_the_saved_numbers_and_start_ease(client, monkeypatch) -> None:
    chunk_id = upload_text(client)
    grade(client, monkeypatch, chunk_id, 2)
    grade(client, monkeypatch, chunk_id, 2)  # default: second correct -> 7 days
    now = datetime.now(timezone.utc)
    assert put(client, body(second_days=12, start_ease=3.0)).status_code == 200

    early = due(client, now + timedelta(days=11), monkeypatch)
    assert early["due_count"] == 0 and close(early["next_due_at"], now + timedelta(days=12))
    late = due(client, now + timedelta(days=13), monkeypatch)
    assert late["due_count"] == 1
    assert late["items"][0]["ease"] == pytest.approx(3.0)


def test_a_settings_change_does_not_touch_the_attempts(client, monkeypatch) -> None:
    chunk_id = upload_text(client)
    for score in (2, 1, 0, 2):
        grade(client, monkeypatch, chunk_id, score)
    before = rows("SELECT * FROM attempts ORDER BY id")
    assert len(before) == 4

    for payload in (body(pace="less"), CUSTOM, body(pace="more", partly_days=7)):
        assert put(client, payload).status_code == 200
    assert put(client, body(pace="fast")).status_code == 422

    assert rows("SELECT * FROM attempts ORDER BY id") == before


def test_users_get_their_own_schedule_from_their_own_settings(client, monkeypatch) -> None:
    alice_chunk = upload_text(client, ALICE)
    bob_chunk = upload_text(client, BOB)
    grade(client, monkeypatch, alice_chunk, 2, ALICE)
    grade(client, monkeypatch, bob_chunk, 2, BOB)
    now = datetime.now(timezone.utc)

    assert put(client, body(pace="more"), BOB).status_code == 200  # Bob: 2 days; Alice still 3

    at = now + timedelta(days=2, hours=12)
    assert due(client, at, monkeypatch, ALICE)["due_count"] == 0
    assert due(client, at, monkeypatch, BOB)["due_count"] == 1

    assert put(client, body(pace="less"), ALICE).status_code == 200  # Alice: 4 days
    at = now + timedelta(days=3, hours=12)
    assert due(client, at, monkeypatch, ALICE)["due_count"] == 0
    assert due(client, at, monkeypatch, BOB)["due_count"] == 1
    assert due(client, now + timedelta(days=4, hours=12), monkeypatch, ALICE)["due_count"] == 1
