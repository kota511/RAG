"""Schedule simulation: the old fixed review ladder against the new rule (app.learning.review_state).

Simulated questions only. No API call, no network, no cost. Each question has a made-up
difficulty and a memory that fades by half every `half_life` days (see SPEC 25.10).

Run: uv run python -m benchmarks.schedule_sim
"""
import argparse
import json
import random
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path

from app.learning import review_state

FIRST_ANSWER_CORRECT = 0.6  # chance that the first answer (day 0, not a review) is correct
Rule = Callable[[Sequence[int]], int]


def recall(days: float, half_life: float) -> float:
    return 0.5 ** (days / half_life)


def old_ladder_days(scores: Sequence[int]) -> int:
    if scores[-1] < 2:
        return scores[-1]
    run = 0
    for score in reversed(scores):
        if score != 2:
            break
        run += 1
    return {1: 3, 2: 7, 3: 14}.get(run, 30)


def new_rule_days(attempts: Sequence[tuple[int, int | None, str]]) -> int:
    return (review_state(attempts).due_at - datetime.fromisoformat(attempts[-1][2])).days


def new_rule_days_from_scores(scores: Sequence[int]) -> int:
    # The rule only uses the scores here (no confidence); attempt times are one day apart.
    start = datetime(2026, 1, 1)
    return new_rule_days([(s, None, (start + timedelta(days=i)).isoformat()) for i, s in enumerate(scores)])


def simulate(rule: Rule, questions: int, days: int, seed: int) -> dict[str, float]:
    rng = random.Random(seed)
    reviews, recalls = 0, 0.0
    for _ in range(questions):
        difficulty = rng.random()
        start = 1 + 2 * (1 - difficulty)
        grow = 1.5 + 1.5 * (1 - difficulty)
        correct = rng.random() < FIRST_ANSWER_CORRECT
        half_life = start * grow if correct else start
        scores = [2 if correct else 0]
        day = 0
        while True:
            due = day + max(1, rule(scores))
            if due > days:
                break
            chance = recall(due - day, half_life)
            correct = rng.random() < chance
            half_life = half_life * grow if correct else start
            scores.append(2 if correct else 0)
            reviews += 1
            recalls += chance
            day = due
    return {
        "reviews_per_question": reviews / questions,
        "mean_recall_at_review": recalls / reviews if reviews else 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--questions", type=int, default=2000)
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output", type=Path, default=Path("benchmark_results/schedule_sim.json"))
    args = parser.parse_args()

    results = {
        "old_ladder": simulate(old_ladder_days, args.questions, args.days, args.seed),
        "new_rule": simulate(new_rule_days_from_scores, args.questions, args.days, args.seed),
    }
    print(f"{'rule':<12}{'reviews/question':>18}{'mean recall at review':>24}")
    for name, r in results.items():
        print(f"{name:<12}{r['reviews_per_question']:>18.2f}{r['mean_recall_at_review']:>24.3f}")

    report = {
        "settings": {
            "questions": args.questions, "days": args.days, "seed": args.seed,
            "model": {
                "recall": "0.5 ** (days since last review / half_life)",
                "half_life_start_days": "1 + 2 * (1 - difficulty), difficulty uniform 0..1",
                "after_correct_review": "half_life * (1.5 + 1.5 * (1 - difficulty))",
                "after_wrong_review": "back to the start value",
                "first_answer": f"day 0, not a review, correct with chance {FIRST_ANSWER_CORRECT}",
                "review_outcome": "correct (score 2) with chance = recall, else wrong (score 0)",
            },
        },
        "results": results,
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
