import pytest


@pytest.fixture(autouse=True)
def no_real_topic_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Uploads with 4+ chunks ask the model for topics; tests must never call it.

    None means "the model gave nothing", so the source gets one topic. Tests
    about topics set their own fake after this one.
    """
    monkeypatch.setattr("app.main.generate_topics", lambda chunk_starts: None)
