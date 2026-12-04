from benchmarks.pdf_chunks import keyword_mrr, pick_sentences, size_summary


def test_size_summary_counts_short_parts() -> None:
    summary = size_summary(["x" * 100, "x" * 500, "x" * 900])
    assert summary["parts"] == 3
    assert summary["median"] == 500
    assert summary["shortest"] == 100
    assert summary["under_300"] == 1


def test_sentences_are_picked_from_the_pages_with_a_fixed_seed() -> None:
    pages = ["Short. " + "A sentence that is long enough to be a query here.", "Another one that is long enough, too."]
    first = pick_sentences(pages, count=2, seed=1)
    assert first == pick_sentences(pages, count=2, seed=1)
    assert "Short." not in first  # under 30 characters: too short to be a clear query


def test_keyword_mrr_is_one_when_the_part_with_the_sentence_ranks_first() -> None:
    chunks = ["Cells make energy in mitochondria.", "Plants use sunlight for photosynthesis."]
    assert keyword_mrr(chunks, ["Plants use sunlight for photosynthesis."]) == 1.0
