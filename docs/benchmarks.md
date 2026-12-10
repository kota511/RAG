# Benchmarks

Every measured number of the project, with its method and its limits. Saved
reports are in `benchmark_results/`. The README shows only the main numbers.

## Retrieval

**HotpotQA** (200 pinned questions, each with 10 short Wikipedia documents, of
which 2 are needed; top 5 results; `text-embedding-3-small`):

| Retrieval | Recall of needed documents | Both found | MRR@5 |
|---|---|---|---|
| Dense only | 0.865 | 0.76 | 0.912 |
| Hybrid: dense + BM25, RRF | 0.885 | 0.78 | 0.950 |
| Hybrid, then a cross-encoder re-orders the top 20 | 0.858 | 0.725 | 0.947 |
| Hybrid with the cross-encoder order as a third RRF vote (the app) | 0.877 | 0.76 | 0.968 |

The cross-encoder is `Xenova/ms-marco-MiniLM-L-6-v2` (ONNX, through
`fastembed`, run on the CPU; code in `app/rerank.py`, benchmark flag
`--hybrid --rerank`). The app uses it as a third vote, because of QASPER below:

- As a replacement order it made results worse. Each HotpotQA question needs
  two documents, and the second one (for example the city, for "Which Georgia
  city has the Blazers teams?") does not look like an answer on its own. The
  cross-encoder pushed it out for parts that share words with the question.
- As a third vote it put the first right document higher (MRR 0.950 -> 0.968:
  9 questions better, 3 worse), but found both documents a little less often
  (4 questions). The answer model reads every part it gets, so "both found" matters
  most here.
- It costs about 200 MB more memory and about 1 s per question (measured on a
  desktop CPU with 2 threads, one pair at a time); the server has 1 GB.

Limits: 200 questions, so a difference of 3–4 questions is about noise.
HotpotQA questions all need two steps, and each searches only 10 short texts.

**QASPER** (`uv run --group benchmark --env-file .env python -m
benchmarks.qasper_retrieval`; [allenai/qasper](https://huggingface.co/datasets/allenai/qasper),
CC BY 4.0, validation split pinned): real questions that readers wrote about
276 NLP papers; other experts answered them and marked the evidence
paragraphs. Each paper is cut with the app's chunking (1000 characters, 150
overlap; median 26 parts per paper) and searched on its own, as in the app
with one source. A part "holds evidence" when it contains a whole evidence
sentence of 30+ characters. 892 questions (unanswerable and table-only ones
are left out); top 5 parts:

| Retrieval | Evidence in top 5 | MRR@5 | Evidence recall@5 |
|---|---|---|---|
| Dense only | 0.806 | 0.554 | 0.752 |
| Hybrid: dense + BM25, RRF | 0.796 | 0.533 | 0.733 |
| Hybrid with the cross-encoder order as a third RRF vote (the app) | 0.812 | 0.559 | 0.751 |

- The re-rank vote beats hybrid search without it: the first evidence part
  ranks higher in 183 questions and lower in 110 (sign test p < 0.001).
- Hybrid vs dense (hybrid better in 199, worse in 211) and the vote vs dense
  (230 vs 214) are not real differences. Inside one paper, BM25 adds little: every part
  shares the paper's words, and readers ask with other words than the paper.
- Limits: the papers are extracted text, not PDFs (no page breaks); 4% of
  evidence paragraphs cannot be matched by the sentence rule (very short
  sentences), so about 1 in 25 questions is a miss for every method.

More parts, chapter headers and score floors (QASPER, the re-rank vote):

| Change | Evidence in top parts | MRR | Evidence recall | Parts sent |
|---|---|---|---|---|
| Top 5 | 0.812 | 0.559 | 0.751 | 5 |
| Top 8 | 0.895 | 0.571 | 0.846 | 8 |
| Top 8, "title – section" before each part (the app) | 0.898 | 0.595 | 0.857 | 8 |
| Top 8, drop parts with a cross-encoder score under −8 | 0.812 | 0.551 | 0.761 | 5.7 |
| Top 8, drop parts with a score under 0 | 0.546 | 0.457 | 0.490 | 2.4 |

- The web page now asks for 8 parts. The answer model reads them all, so
  more parts that hold evidence matter more than the rank of the first one.
- Headers: the first evidence part ranks higher in 256 questions and lower in
  202 (sign test p ≈ 0.013). In this run the paper is also cut by section, as
  the app cuts a PDF by page, so the gain is from both changes together. In the
  app, a PDF part's vector, keyword index and re-ranker text get "file name –
  chapter"; the stored text, quotes and highlights have no header. A part never
  goes on across a page where a chapter starts. Sources added before this
  change keep their old vectors.
- Not measured: in the benchmark a short section still goes on into the next
  one, and a cut part may repeat overlap from the section before. The app now
  stops a part at a chapter start and repeats no overlap across a page.
- Score floor rows: `benchmark_results/qasper_min_scores.json` (without
  headers; a run with headers gave the same picture).
- Every score floor lost evidence, so the app has none. The cross-encoder was
  trained on web search, not papers, and often scores real evidence low. As a
  vote, a low score only moves a part down.

Embedding model (QASPER with headers, `--embedding-model text-embedding-3-large`,
shortened to 1536 numbers so Qdrant needs no change;
`benchmark_results/qasper_headers_large.json`):

| Embedding model | Evidence in top 8 | MRR | Evidence recall | Dense only, MRR@5 |
|---|---|---|---|---|
| `text-embedding-3-small` (the app) | 0.898 | 0.595 | 0.857 | 0.568 |
| `text-embedding-3-large` | 0.905 | 0.620 | 0.861 | 0.636 |

- The large model ranks the first evidence part higher (178 questions better,
  121 worse, p ≈ 0.001), but the 8 parts hold evidence about as often (the
  0.7-point gain is too small to tell from noise). It costs 6.5 times more per
  token, and a switch must make every stored vector again.
- With the large model, dense search alone ranks best (MRR@5 0.636 vs 0.609
  for the vote): BM25 and the re-ranker then pull good results down.

**PDF chunks** (`uv run python -m benchmarks.pdf_chunks book.pdf`, free, no
API calls; a 269-page technical book):

| PDF chunking | Chunks | Shortest | 10th percentile | Median | Under 300 chars | Keyword MRR@5 |
|---|---|---|---|---|---|---|
| Never cross a page | 434 | 99 | 243 | 811 | 69 | 0.981 |
| Go on past a page end under 500 chars | 354 | 505 | 603 | 949 | 0 | 0.973 |

115 of the 354 chunks (32%) start on one page and end on the next; their
citation shows the first page. The keyword check uses 300 sentences from the
book as queries (seed 7) and asks if the chunk that holds the sentence ranks
first with BM25. It is a rough check: the queries are copied text, not real
questions, and BM25 prefers short chunks. HotpotQA cannot show this change,
because its texts have no pages (their chunks are the same as before).

## Answer quality

Measures the answer, not only the search. QASPER validation split (pinned),
seed 0: 200 answerable questions and all 60 marked unanswerable (no table or
figure questions). Same path as the app: header chunks, hybrid search with the
re-rank vote, 8 parts. Paid run of 2026-12-06:
`uv run --env-file .env python -m benchmarks.answer_quality` (260 answer and
218 judge calls). Report: `benchmark_results/answer_quality.json`.

| Measure | Result | 95% interval | n |
|---|---|---|---|
| Answerable: judged correct | 75.0% | 68.6% to 80.5% | 200 |
| Answerable: refused by mistake | 6.0% | 3.5% to 10.2% | 200 |
| Unanswerable: refused (correct behaviour) | 50.0% | 37.7% to 62.3% | 60 |
| Faithfulness: claims the given parts support | 96.5% | – | 653 claims in 218 answers |
| Answer F1 (token overlap with the gold answer) | 0.285 | – | 200 |
| Judge agrees with blind hand marks | 88.3% | 77.8% to 94.2% | 60 |

Answer model `gpt-5.4-mini-2026-03-17`, judge `gpt-5.4-2026-03-05`. Wilson
intervals. A refusal counts as wrong; "refused" means `has_sufficient_context`
is false (no judge needed).

- **The judge is strict.** In 6 of its 7 disagreements with the hand marks,
  the judge said wrong and the hand mark said correct (for example, a list
  with one item missing). So 75% is more likely low than high. Re-check, free:
  `--labels benchmark_results/answer_quality_labels.csv`.
- **Many of the 50 failures are not app errors.** A second reading against the
  paper text (not blind; rows in
  [research/failure_review.md](research/failure_review.md)): 20 answers are
  right or supported by the paper (the gold answer is narrow or comes from
  another part of the paper), 8 are refusals where the paper is silent, 6 need
  a table that the dataset text does not have, 14 are clear app errors (list
  with items missing, wrong number, wrong refusal), 2 are not clear. QASPER
  reports a human answer F1 of 60.9 (Dasigi et al., 2021): its own markers
  often disagree.
- **Search is not the main cause.** In 36 of the 50 failures the 8 parts held
  the evidence (10 did not; 4 have no search data, from `qasper_headers.json`).
- **Unanswerable questions:** the app answered 30 of 60, but 99 of 102 claims
  in those answers are in the retrieved text. It answers from related text; it
  does not invent.
- F1 is low because gold answers are short phrases and the app writes full
  sentences. It is here only to compare with published QASPER numbers.

**Prompt tests (2026-12-07).** Three changes to the answer prompt were tried
on the same 260 questions: (A) two rules, "answer every part, give every list
item" and "use the exact names and numbers"; (B) the rules plus four made-up
examples of a question with its right answer (few-shot); (C) quote first: the
model copies the evidence sentences word for word, then decides if the
sources are sufficient, then answers from the quotes.

| Measure | Old prompt (the app) | A: rules | B: rules + examples | C: quote first |
|---|---|---|---|---|
| Answerable: judged correct | 75.0% (150) | 75.0% (150) | 74.5% (149) | 71.0% (142) |
| Answers better / worse than old | – | 8 / 8 | 10 / 11 | 5 / 13 |
| Answer F1 | 0.285 | 0.317 | 0.313 | 0.318 |
| Faithfulness | 96.5% (630 of 653) | 95.6% (614 of 642) | 97.7% (639 of 654) | 95.9% (542 of 565) |
| Answerable: refused by mistake | 6.0% (12) | 6.5% (13) | 5.5% (11) | 5.5% (11) |
| Unanswerable: refused | 50.0% (30) | 53.3% (32) | 55.0% (33) | 48.3% (29) |

- No change raised the judged-correct rate, so the app keeps the old prompt.
  The rule set before the runs: keep a change only if 8 or more answers get
  better, net (8 is the number that changes between two runs with no cause).
- C made answers shorter (132 characters on average, 183 before). It fixed
  three incomplete lists, but other answers lost a second item, and the
  refusals did not improve.
- F1 went up in both (B against old: 101 questions up, 58 down, sign test
  p < 0.001): the answers use more of the gold wording. The other differences
  are inside the noise.
- Limits: one run each; the rules were written after reading failures from
  this same set. Reports: `benchmark_results/answer_quality_v2.json` (A),
  `_v3.json` (B) and `_v4.json` (C). The tested prompts:
  `docs/research/answer_prompt_test.patch` (A, B) and
  `docs/research/answer_quote_first_test.patch` (C).

**More parts test (2026-12-07).** Does the model get more evidence with more
parts, or with the parts next to each found part? Search only, 892 questions:

| Parts for the model | Mean parts | Questions with all the evidence |
|---|---|---|
| Top 8 (the app) | 8.0 | 81.3% |
| Top 12 | 11.9 | 88.5% |
| Top 8, each with the next part | 12.2 | 87.1% |
| Top 16 | 15.6 | 92.4% |
| Top 8, each with the part before and after | 15.3 | 90.6% |

- More parts by rank beat neighbour parts at the same size.
- Answers with 16 parts, same 260 questions: judged correct 77.5% (155; 15
  better, 10 worse than 8 parts, sign test p = 0.42), faithfulness 94.2% (619
  of 657), unanswerable refused 48.3% (29), refused by mistake 6.0% (12).
- The gain is inside the noise, faithfulness falls, and each answer reads
  twice the text. The rule set before the run asked for 8 or more answers
  better and faithfulness of 95% or more, so the app keeps 8 parts.
- Limit: these papers are short, so 16 parts is a large share of one paper.
  Reports: `benchmark_results/qasper_more_parts.json` and
  `answer_quality_v5.json`.

**"Each statement" rule test (2026-12-07).** Three more prompt lines: each
statement must be stated in the sources, no fact from the model's own
knowledge, no conclusion that goes further than the sources. Same 260
questions, with 8 parts and with 16 parts:

| Measure | 8 parts (the app) | 16 parts | 8 parts + rule | 16 parts + rule |
|---|---|---|---|---|
| Judged correct (of 200) | 150 | 155 | 152 | 157 |
| Faithfulness | 96.5% | 94.2% | 97.2% | 96.4% |
| Unsupported statements | 23 of 653 | 38 of 657 | 18 of 647 | 26 of 726 |
| Unanswerable refused (of 60) | 30 | 29 | 36 | 31 |
| Refused by mistake (of 200) | 12 | 12 | 15 | 10 |

- The rule points the right way in each column, but no change is larger
  than the noise (best sign test: p = 0.07 for the refusals with 8 parts,
  p = 0.17 for judged correct with 16 parts and the rule).
- The rules set before the runs were not met. With 8 parts the rule had to
  halve the unsupported statements or add 8 refusals (it gave 18 and 6
  more). With 16 parts it had to reach 158 correct (it gave 157).
- The app keeps the old prompt and 8 parts. The rule is saved as
  `docs/research/answer_each_statement_rule.patch`.
- Limit: these were tests 7 and 8 on the same 260 questions, so a small
  gain can be luck. A fair next test needs new questions.
  Reports: `answer_quality_v6.json` and `answer_quality_v7.json`.

Not measured: if each citation points to the part that supports it; tables
and figures; a judge from another company (both models are OpenAI); subjects
other than NLP papers.

## Review schedule simulation

The review schedule gives each question its own difficulty ("ease"), worked
out from the answers to that question. A simulation compares it with the old
fixed ladder (3, 7, 14, 30 days): `uv run python -m benchmarks.schedule_sim`
(free, no API calls; report in `benchmark_results/schedule_sim.json`).
The numbers use the default settings; users can change the pace and the
numbers.
2000 simulated questions, 180 days, seed 0:

| Rule | Reviews per question | Mean chance of recall at review time |
|---|---|---|
| Old ladder | 31.5 | 0.563 |
| New rule (ease per question) | 29.1 | 0.551 |

The new rule needs about 8% fewer reviews at about the same recall. It does
not make recall better in this model. Limits: the memory model is a guess,
not real data (a half-life for each question that grows after a correct
answer and goes back to its start after a wrong one; the first answer is
correct with a chance of 0.6; the numbers are in the
report); answers are only correct or wrong; the confidence rating and the
exam date are not in the simulation; one seed, no interval.
