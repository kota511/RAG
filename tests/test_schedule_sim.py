import math

import pytest


def sim():
    from benchmarks import schedule_sim

    return schedule_sim


def attempts(*scores: int, confidence: int | None = None) -> list[tuple[int, int | None, str]]:
    """Attempts one day apart, in time order; `confidence` is the same for all."""
    return [(s, confidence, f"2026-01-{i + 1:02d}T10:00:00+00:00") for i, s in enumerate(scores)]


# recall

@pytest.mark.parametrize("half_life", [0.5, 1.0, 3.0, 10.0])
def test_recall_is_one_at_zero_days(half_life):
    assert sim().recall(0, half_life) == 1.0


@pytest.mark.parametrize("half_life", [0.5, 1.0, 3.0, 10.0])
def test_recall_halves_each_half_life(half_life):
    assert sim().recall(half_life, half_life) == pytest.approx(0.5)
    assert sim().recall(2 * half_life, half_life) == pytest.approx(0.25)
    assert sim().recall(3 * half_life, half_life) == pytest.approx(0.125)


def test_recall_falls_with_time_and_rises_with_half_life():
    s = sim()
    assert s.recall(5, 3) < s.recall(2, 3)
    assert s.recall(5, 6) > s.recall(5, 3)
    assert s.recall(1.5, 3) == pytest.approx(0.5 ** 0.5)


# old ladder

@pytest.mark.parametrize(
    "scores, days",
    [
        ([0], 0),
        ([1], 1),
        ([2, 2, 0], 0),
        ([2, 1], 1),
        ([2], 3),
        ([0, 2], 3),
        ([1, 2], 3),
        ([2, 2], 7),
        ([0, 2, 2], 7),
        ([2, 2, 2], 14),
        ([2, 2, 2, 2], 30),
        ([2, 2, 2, 2, 2], 30),
        ([2] * 12, 30),
        ([2, 2, 2, 1, 2, 2], 7),
    ],
)
def test_old_ladder_days(scores, days):
    assert sim().old_ladder_days(scores) == days


# new rule

@pytest.mark.parametrize(
    "scores, days",
    [
        ([0], 0),
        ([1], 1),
        ([2], 3),
        ([2, 2], 7),
        ([2, 2, 2], 20),
        ([2, 2, 2, 2], 58),
        ([2, 2, 2, 2, 2], 174),
        ([2, 2, 2, 2, 2, 2], 180),
        ([2, 2, 0], 0),
        ([2, 2, 1], 1),
        ([2, 2, 0, 2], 3),
    ],
)
def test_new_rule_days_without_confidence(scores, days):
    assert sim().new_rule_days(attempts(*scores)) == days


def test_new_rule_days_counts_a_guess_as_score_one():
    assert sim().new_rule_days([(2, 1, "2026-01-01T10:00:00+00:00")]) == 1


def test_new_rule_days_is_a_whole_number_of_days():
    result = sim().new_rule_days(attempts(2, 2, 2))
    assert isinstance(result, int)


# simulate

def always(days):
    return lambda scores: days


def test_simulate_same_seed_same_result():
    s = sim()
    a = s.simulate(always(3), questions=50, days=60, seed=7)
    b = s.simulate(always(3), questions=50, days=60, seed=7)
    assert a == b


def test_simulate_other_seed_gives_other_result():
    s = sim()
    a = s.simulate(always(3), questions=50, days=60, seed=1)
    b = s.simulate(always(3), questions=50, days=60, seed=2)
    assert a["mean_recall_at_review"] != b["mean_recall_at_review"]


def test_simulate_returns_both_keys_as_floats():
    result = sim().simulate(always(3), questions=10, days=30, seed=0)
    assert isinstance(result["reviews_per_question"], float)
    assert isinstance(result["mean_recall_at_review"], float)


@pytest.mark.parametrize("days", [1, 10, 37])
def test_daily_rule_reviews_every_day_but_not_the_first_answer(days):
    result = sim().simulate(always(1), questions=20, days=days, seed=3)
    assert result["reviews_per_question"] == float(days)


def test_zero_day_interval_means_next_day():
    result = sim().simulate(always(0), questions=20, days=10, seed=3)
    assert result["reviews_per_question"] == 10.0


@pytest.mark.parametrize("interval", [11, 50, 1000])
def test_interval_beyond_the_horizon_gives_no_reviews(interval):
    result = sim().simulate(always(interval), questions=20, days=10, seed=3)
    assert result["reviews_per_question"] == 0.0
    assert result["mean_recall_at_review"] == 0.0
    assert not math.isnan(result["mean_recall_at_review"])


def test_daily_rule_has_high_recall_at_review():
    result = sim().simulate(always(1), questions=200, days=30, seed=5)
    assert 0.5 <= result["mean_recall_at_review"] <= 1.0


def test_longer_interval_gives_fewer_reviews_and_lower_recall():
    s = sim()
    short = s.simulate(always(2), questions=200, days=180, seed=11)
    long = s.simulate(always(10), questions=200, days=180, seed=11)
    assert long["reviews_per_question"] < short["reviews_per_question"]
    assert long["mean_recall_at_review"] < short["mean_recall_at_review"]


def test_rule_gets_the_scores_so_far_one_more_each_review():
    seen = []

    def rule(scores):
        seen.append(list(scores))
        return 1

    sim().simulate(rule, questions=1, days=8, seed=4)
    assert len(seen) >= 8
    assert [len(x) for x in seen] == list(range(1, len(seen) + 1))
    assert all(set(x) <= {0, 1, 2} for x in seen)
    for before, after in zip(seen, seen[1:]):
        assert after[:-1] == before


def test_old_ladder_fits_simulate_and_gives_sane_numbers():
    result = sim().simulate(sim().old_ladder_days, questions=100, days=180, seed=9)
    assert 0 < result["reviews_per_question"] < 180
    assert 0 < result["mean_recall_at_review"] < 1
