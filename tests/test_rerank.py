import time
from concurrent.futures import ThreadPoolExecutor

from app import rerank


def test_questions_at_the_same_time_load_the_model_once(monkeypatch) -> None:
    built = []

    def slow_model(*args, **kwargs):
        time.sleep(0.2)  # loading takes a while, so the requests overlap
        built.append(1)
        return object()

    monkeypatch.setattr(rerank, "TextCrossEncoder", slow_model)
    rerank.load_model.cache_clear()
    try:
        with ThreadPoolExecutor(4) as pool:
            models = list(pool.map(lambda _: rerank.cross_encoder(), range(4)))
    finally:
        rerank.load_model.cache_clear()

    assert len(built) == 1
    assert all(model is models[0] for model in models)


def test_no_candidates_do_not_load_the_model(monkeypatch) -> None:
    def no_model(*args, **kwargs):
        raise AssertionError("the model was loaded")

    monkeypatch.setattr(rerank, "TextCrossEncoder", no_model)
    rerank.load_model.cache_clear()
    assert rerank.rerank_scores("a question", []) == []
