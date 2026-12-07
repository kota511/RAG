import pytest

from benchmarks import schedule_sim as sim


@pytest.mark.parametrize("scores", [[2], [2, 2], [2, 2, 2], [2, 2, 0], [0, 2, 1]])
def test_wrapper_gives_the_same_days_as_new_rule_days(scores):
    attempts = [(s, None, f"2026-01-{i + 1:02d}T10:00:00+00:00") for i, s in enumerate(scores)]
    assert sim.new_rule_days_from_scores(scores) == sim.new_rule_days(attempts)
