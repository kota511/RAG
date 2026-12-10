"""Property tests for SPEC.md section 27 (P1 and P2 of the owner's plan).

P1: with the default settings, review_state gives exactly what the 25.7/25.8 rule gave before section 27.
P2: for any valid settings, the interval never goes over max_days, never over half the days left
    (at least 1) when there is a deadline after the latest attempt, and a latest score 0 is due at once.
"""
from datetime import date, datetime, timedelta, timezone

from hypothesis import given, settings
from hypothesis import strategies as st

BASE = datetime(2026, 1, 1, 8, 30, tzinfo=timezone.utc)
OLD_MAX_INTERVAL_DAYS = 180


def old_review_state(attempts, exam_date=None):
    """A copy of review_state as it was before section 27 (25.7 and 25.8). Returns (ease, due_at)."""
    ease, run, interval = 2.5, 0, 0
    for score, confidence, _ in attempts:
        if score == 2 and confidence == 1:
            score = 1
        ease = round(min(3.0, max(1.3, ease + {2: 0.10, 1: -0.15, 0: -0.30}[score])), 2)
        if score == 2:
            run += 1
            interval = 3 if run == 1 else 7 if run == 2 else min(OLD_MAX_INTERVAL_DAYS, round(interval * ease))
        else:
            run, interval = 0, (1 if score == 1 else 0)
    last = datetime.fromisoformat(attempts[-1][2])
    days_left = (exam_date - last.date()).days if exam_date else 0
    if days_left >= 1 and interval >= 1:
        interval = min(interval, max(1, days_left // 2))
    return ease, last + timedelta(days=interval)


# score, confidence (or none), minutes since the attempt before
step = st.tuples(st.integers(0, 2), st.sampled_from([None, 1, 2, 3]), st.integers(0, 4 * 24 * 60))


@st.composite
def histories(draw):
    steps = draw(st.lists(step, min_size=1, max_size=14))
    moment, out = BASE, []
    for score, confidence, minutes in steps:
        moment += timedelta(minutes=minutes)
        out.append((score, confidence, moment.isoformat()))
    return out


@st.composite
def exam_dates(draw, attempts):
    """None, or a date from 3 days before to 400 days after the latest attempt."""
    if draw(st.booleans()):
        return None
    last = datetime.fromisoformat(attempts[-1][2]).date()
    return last + timedelta(days=draw(st.integers(-3, 400)))


@st.composite
def valid_settings(draw):
    from app.learning import ReviewSettings

    first = draw(st.integers(1, 30))
    second = draw(st.integers(first, 60))
    return ReviewSettings(
        pace=draw(st.sampled_from(["more", "normal", "less"])),
        partly_days=draw(st.integers(1, 7)),
        first_days=first,
        second_days=second,
        start_ease=draw(st.floats(1.3, 3.0, allow_nan=False)),
        max_days=draw(st.integers(max(30, second), 365)),
    )


@settings(max_examples=200, deadline=None)
@given(data=st.data())
def test_p1_default_settings_give_the_old_result(data) -> None:
    from app.learning import DEFAULT_REVIEW_SETTINGS, review_state

    attempts = data.draw(histories())
    exam = data.draw(exam_dates(attempts))
    expected_ease, expected_due = old_review_state(attempts, exam)

    for result in (review_state(attempts, exam), review_state(attempts, exam, DEFAULT_REVIEW_SETTINGS)):
        assert result.ease == expected_ease
        assert result.due_at == expected_due


@settings(max_examples=200, deadline=None)
@given(data=st.data(), chosen=valid_settings())
def test_p2_the_interval_keeps_to_the_limits(data, chosen) -> None:
    from app.learning import review_state

    attempts = data.draw(histories())
    exam = data.draw(exam_dates(attempts))
    result = review_state(attempts, exam, chosen)

    last = datetime.fromisoformat(attempts[-1][2])
    days = (result.due_at - last) / timedelta(days=1)
    assert days == int(days) and days >= 0                      # whole days, never before the attempt
    assert days <= chosen.max_days
    assert 1.3 <= result.ease <= 3.0

    days_left = (exam - last.date()).days if exam else 0
    if days_left >= 1 and days >= 1:
        assert days <= max(1, days_left // 2)

    score, confidence, _ = attempts[-1]
    if score == 0:
        assert days == 0
    else:
        assert days >= 1                                        # not wrong: due later, at least a day


@settings(max_examples=200, deadline=None)
@given(data=st.data(), chosen=valid_settings())
def test_p2_a_latest_score_zero_is_due_at_once_for_every_pace(data, chosen) -> None:
    from app.learning import review_state

    attempts = data.draw(histories())
    when = datetime.fromisoformat(attempts[-1][2]) + timedelta(hours=1)
    attempts = attempts + [(0, data.draw(st.sampled_from([None, 1, 2, 3])), when.isoformat())]
    exam = data.draw(exam_dates(attempts))
    assert review_state(attempts, exam, chosen).due_at == when
