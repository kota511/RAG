# How to measure answer quality for Shu (research notes)

Date: 2026-12-06. No code was changed. Every claim has a URL next to it.
How the sources were read: each page was fetched and summarised by a small
tool model. Numbers below are what that tool reported from the page. Check
a number against the paper before you print it in the README.

## Summary and Recommendation

The field splits "answer quality" into separate parts. Do not use one score.

1. Faithfulness: is each claim in the answer supported by the retrieved text?
   RAGAS, ALCE, FActScore and ARES all use the same idea. Split the answer
   into claims. Check each claim against the text. Report the supported share.
2. Correctness: does the answer match a gold answer? QASPER has its own
   official metric (token F1). RAGAS adds an LLM claim-match version.
3. Refusal: does the system say "not in the sources" when the question is
   unanswerable? QASPER marks about 10% of questions as unanswerable. RGB
   measures this as a "rejection rate".
4. Citation correctness: does the cited text really support the claim? ALCE
   defines citation recall and precision with an NLI model.

Every automatic judge has known bias. The sources agree on one defence: check
the judge against a small set of human labels, and report the agreement.

Recommended plan for about $1-3:

- Dataset: QASPER validation split (already pinned in `benchmarks/`).
  The current loader drops unanswerable questions, table-only evidence and the
  gold answer text. A new loader must keep them.
- Sample: 200 answerable + 100 unanswerable questions, drawn at random with a
  fixed seed. Each question uses its own paper, as the retrieval benchmark does.
- Run the real app path: retrieval, then the answer model, 8 parts sent.
- Metrics, one number each, each with a 95% interval:
  1. Refusal on unanswerable (100 questions): no judge needed. Read the
     `has_sufficient_context` flag. Also report false refusals on the 200
     answerable ones.
  2. Correctness on answerable (200): an LLM judge compares answer and gold
     answer (correct / not). Report the official QASPER Answer-F1 beside it.
  3. Faithfulness on answers that were not refused: RAGAS-style claim check,
     supported claims / all claims.
  4. Citation support: for each cited part, does it support the answer? One
     judge call per answer. Keep it as a second, smaller number.
- Judge check: label 60 judge decisions by hand (mix of both outcomes). Report
  the agreement rate with its interval. Judge model: use a different, larger
  model than the answer model. Both are OpenAI, so say that "same family"
  bias is not removed.
- Interval arithmetic: with n = 300 and p = 0.80, the Wilson 95% interval is
  0.751 to 0.841 (about +/- 4.5 points). With n = 100 it is 0.711 to 0.867
  (about +/- 8 points). Details in section 7.
- Report: the number, the interval, n, the judge model name, the judge-human
  agreement, and what was not measured (section 8).

Headline for the README: "Of 100 unanswerable QASPER questions, Shu refused
X (95% interval a to b). Of 200 answerable ones, an LLM judge marked Y% correct
(judge agreed with my hand labels on Z of 60)."

---

## 1. RAGAS (Es et al., 2023) and the RAGAS docs

### Faithfulness (paper)
- Source: https://arxiv.org/abs/2309.15217 (full text: https://arxiv.org/html/2309.15217v2)
- Definition: an answer is faithful if its claims can be inferred from the
  retrieved context.
- Computation, 3 steps: (1) an LLM splits the answer into statements;
  (2) an LLM gives a Yes/No verdict per statement against the context;
  (3) F = |V| / |S|, supported statements over all statements.
- Human agreement (WikiEval, accuracy vs human labels): Ragas faithfulness
  0.95; "GPT Score" baseline 0.72; "GPT Ranking" baseline 0.54. Answer
  relevance 0.78 and context relevance 0.70.
  URL: https://arxiv.org/html/2309.15217v2 (Table 1)
- WikiEval: 50 Wikipedia pages from after 2022. ChatGPT wrote one question per
  page and answered it. Two annotators labelled. Their agreement was about 95%
  for faithfulness. Same URL.
- Weaknesses (from the same page): the test set is small (50 pages); the
  questions and answers come from ChatGPT; all prompts ran on
  gpt-3.5-turbo-16k; the faithfulness test used answers that were deliberately
  degraded, which is easier than real mixed answers. The last point is my
  reading of the construction, not a quote.

### Faithfulness (current docs)
- Source: https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/faithfulness/
- Formula: supported claims in the response / total claims in the response.
  Range 0 to 1. Same three steps as the paper.
- An optional variant replaces the LLM check with Vectara's HHEM-2.1-Open
  classifier. Same page.
- Prompts (from the source code): "Break down each sentence into one or more
  fully understandable statements. Ensure that no pronouns are used in any
  statement." And "return verdict as 1 if the statement can be directly
  inferred based on the context or 0 if ... can not be directly inferred".
  URL: https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/faithfulness/util.py

### Factual correctness and answer correctness (current docs)
- Factual correctness: https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/factual_correctness/
  An LLM splits response and reference into claims. An NLI step labels each
  claim. TP = response claims the reference supports. FP = response claims it
  does not. FN = reference claims the response misses. Precision = TP/(TP+FP).
  Recall = TP/(TP+FN). Default mode is F1.
- Answer correctness: https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/answer_correctness/
  Weighted average of factual F1 and semantic similarity (embedding cosine).
  The docs page does not give the weights. The source code does: 0.75 factual,
  0.25 similarity.
  URL: https://raw.githubusercontent.com/explodinggradients/ragas/main/src/ragas/metrics/collections/answer_correctness/metric.py
- Note: the docs say the old API is deprecated in version 0.4 and removed in
  1.0 (same answer-correctness page).
- Weakness: a gold answer that is short ("Yes", a span) gives few claims, so
  the claim-F1 is coarse. This is my inference. It is not stated in the docs.

## 2. ARES (Saad-Falcon et al., 2023)
- Source: https://arxiv.org/abs/2311.09476 (full text https://arxiv.org/html/2311.09476)
- Scores context relevance, answer faithfulness and answer relevance. It
  fine-tunes small judge models on synthetic data.
- It uses prediction-powered inference (PPI): a small human-labelled set
  corrects the judge's errors and gives a 95% confidence interval.
- Annotation need: about 150 labelled points or more; the paper says that
  below about 100-150 it cannot separate systems reliably. Main experiments
  used 300 labels.
- Judge accuracy against humans for faithfulness is given only on AIS data:
  62.5% (WoW) and 84.0% (CNN/DM).
- Weaknesses: judges failed under big domain shift (cross-lingual tau 0.33,
  text-to-code 0.28); each new domain needs its own human validation set;
  English only. The summary tool found a 59.9 vs 59.3 number mismatch in the
  paper text, so quote ARES numbers with care.
- Use for Shu: the idea (judge + small human set + interval) is the useful
  part. Training judges is too big for this budget.

## 3. FActScore (Min et al., 2023)
- Source: https://arxiv.org/abs/2305.14251 (full text https://arxiv.org/html/2305.14251)
- Definition: share of atomic facts in a text that a knowledge source supports.
  The model-level score averages over prompts the model did not abstain on.
- Estimator: retrieve passages, then ask an LM if each fact is supported.
  Error rate against human scores is under 2% at model level (best variant
  1.4% and 0.4% in Table 3). Single judgments still err.
- Human agreement: two freelancers labelled 10% of data. Agreement 96%
  (InstructGPT), 90% (ChatGPT), 88% (PerplexityAI).
- Weaknesses (authors): only biographies from Wikipedia; assumes support is
  not debatable; precision only (no recall; abstaining is not penalised);
  poor fit for open-ended text.
- Cost: human scoring of 6,500 generations was estimated at about $26K.
- Use for Shu: same claim-split idea as RAGAS. It confirms that "abstain
  freely" can inflate a precision metric. So report refusal separately.

## 4. ALCE (Gao et al., 2023): citations
- Source: https://arxiv.org/abs/2305.14627 (full text https://arxiv.org/html/2305.14627)
- Three axes: fluency, correctness, citation quality.
- Citation recall: per statement, 1 only if the statement has a citation and
  an NLI model says the concatenated cited passages entail it. NLI model is
  TRUE, a T5-11B model.
- Citation precision: per citation. A citation is irrelevant if it alone does
  not entail the statement and removing it leaves the rest still entailing.
- Correctness: ASQA uses exact-match recall of gold short answers; ELI5 uses
  claim recall checked by NLI.
- Human check (100 examples each from ASQA and ELI5): Cohen's kappa between
  human and automatic = 0.698 (recall) and 0.525 (precision). Accuracy vs
  human labels 85.1% (recall) and 77.6% (precision). System rankings agree.
- Weakness (authors): NLI cannot see partial support, so automatic precision
  is lower than human precision. NLI quality limits the metric.
- Use for Shu: Shu cites whole parts (chunk IDs), not sentences. A simple
  version is: "does at least one cited part support the answer?" Use an LLM
  judge instead of T5-11B. This is an adaptation, so say so.

## 5. NLI-based faithfulness: TRUE (Honovich et al., 2022)
- Source: https://arxiv.org/abs/2204.04991 (full text https://arxiv.org/html/2204.04991)
- Compared 12 metrics on 11 human-labelled datasets. Best: NLI with a T5-11B
  model trained on ANLI (average ROC AUC 81.5), SummaC-ZS (81.4), and Q2
  (80.7). The next best, BARTScore, scored 72.2.
- Weaknesses: worse for grounding text longer than about 200 tokens; subtle
  errors are missed; English only; some "errors" were annotation errors.
- Use for Shu: the 200-token limit matters. Shu sends 8 parts of about 1000
  characters. A local NLI model is a worse fit than an LLM judge here.

## 6. QASPER (Dasigi et al., 2021)
- Source: https://arxiv.org/abs/2105.03011 (full text https://arxiv.org/html/2105.03011)
- Size: 5,049 questions over 1,585 NLP papers.
- Answer types: extractive 51.8%, abstractive 24.2%, yes/no 13.9%,
  unanswerable 10.2%.
- Annotators agreed on answerability 90% of the time. In a manual check of 100
  multi-annotated questions, 75.8% of answers were correct, and 98% of
  questions had at least one correct answer. So the gold labels are noisy.
- Dataset card (fields: `unanswerable`, `extractive_spans`, `free_form_answer`,
  `yes_no`, `evidence`, `highlighted_evidence`; CC BY 4.0):
  https://huggingface.co/datasets/allenai/qasper
  Its split table shows train 888 papers / 2,593 questions and valid 281
  papers / 1,005 questions. The README says 276 papers are used, so some
  papers have no kept questions. Not checked further.
- Official Answer-F1: from the official evaluator code
  (https://raw.githubusercontent.com/allenai/qasper-led-baseline/main/scripts/evaluator.py):
  lower-case, remove punctuation and articles; token-overlap F1; extractive
  spans are joined with ", "; yes/no become "Yes"/"No"; unanswerable becomes
  the string "Unanswerable"; the score is the max over annotators; the mean is
  taken over questions. A missing prediction scores 0.
- Human level (test): Answer-F1 60.9; best baseline in the paper 33.63. Same
  paper URL.
- Weakness for Shu (my inference): Shu writes long, formatted answers. Token F1
  against a short gold span is low even for a right answer. So token F1 is a
  poor headline for Shu. Report it only as a side number. Shu has no
  "Unanswerable" string. It uses a boolean flag, so map flag false to
  "Unanswerable" before using the official scorer.
- What the current loader keeps: `benchmarks/qasper_retrieval.py` keeps
  question text and evidence paragraphs only. It skips annotations with
  `unanswerable` true. It skips evidence that starts with "FLOAT SELECTED"
  (tables, figures). It keeps no gold answer. It uses the validation split at
  a pinned revision. For answer-quality work, keep: unanswerable flag,
  `extractive_spans`, `free_form_answer`, `yes_no`. Also drop questions whose
  only evidence is a table or figure from the answerable set, since the text
  chunks cannot hold it. Treat annotator disagreement as a rule: use a
  question as "unanswerable" only if every annotator marks it so.

## 7. LLM-as-judge validity
- "Judging LLM-as-a-Judge" (Zheng et al., 2023): https://arxiv.org/abs/2306.05685
  GPT-4 judges reach over 80% agreement with human preferences, about the same
  as humans with each other. Listed biases: position, verbosity,
  self-enhancement, limited reasoning. This is for chat preference, not for
  claim checking, so it is only indirect support.
- G-Eval (Liu et al., 2023): https://arxiv.org/abs/2303.16634
  Spearman 0.514 with humans for summarisation with GPT-4. The authors warn
  that LLM judges may favour LLM-written text.
- Self-preference: https://arxiv.org/abs/2404.13076
  Models can recognise their own output. Recognition ability tracks
  self-preference. This is the reason to avoid judging a model's answers with
  the same model.
- OpenAI graders guide: https://developers.openai.com/api/docs/guides/graders
  Grader types: string check, text similarity, score model, Python. Advice:
  build a grader eval with known grades; check the grader ranks like experts;
  balance the dataset so guessing the common label does not win. The page
  says hosted Evals graders shut down on November 30, 2026, and points to
  Promptfoo. That date is already past (today is 2026-12-06), so use the plain
  API with your own script.
- Negative rejection in RGB (Chen et al., 2023): https://arxiv.org/abs/2309.01431
  (details: https://arxiv.org/html/2309.01431). Two measures: exact match on a
  fixed refusal sentence (ChatGPT 24.67% English) and a ChatGPT judge (45.00%).
  The gap shows models do not always use the instructed wording. The paper
  reports no human check of this metric. Shu avoids this: it has a boolean flag
  `has_sufficient_context` (in `app/answers.py`). Count the flag, but also
  scan the 100 unanswerable answers by hand for answers that guess while the
  flag is true.

### Interval arithmetic (my own calculation, Python, checked)
Use the Wilson score interval, 95% (z = 1.96). It behaves better than the
simple +/- formula near 0 or 1 and for small n.
Wilson: centre = (p + z^2/2n) / (1 + z^2/n);
half-width = z * sqrt(p(1-p)/n + z^2/4n^2) / (1 + z^2/n).

| Case | n | p | Wilson 95% | Simple +/- |
|---|---|---|---|---|
| Worst case p = 0.5 | 100 | 0.50 | width +/- 0.098 | |
| Worst case | 200 | 0.50 | +/- 0.069 | |
| Worst case | 300 | 0.50 | +/- 0.057 | |
| Answerable correct | 200 | 0.80 | 0.739 - 0.850 | +/- 0.055 |
| Answerable correct | 300 | 0.80 | 0.751 - 0.841 | +/- 0.045 |
| Refusal on unanswerable | 100 | 0.80 | 0.711 - 0.867 | +/- 0.078 |
| Refusal, high | 100 | 0.90 | 0.826 - 0.945 | +/- 0.059 |
| Judge agreement | 60 | 0.833 (50/60) | 0.720 - 0.907 | +/- 0.094 |
| Judge agreement | 150 | 0.90 (135/150) | 0.842 - 0.938 | +/- 0.048 |

Reading: 100 questions give about +/- 8 points. That is enough to say "about
80%". It is not enough to say that a change of 3 points is real. For a before
vs after comparison, use a paired test on the same questions (sign test, as
the README already does for retrieval).
A 60-label judge check gives about +/- 9 points on the agreement rate. That
is weak. ARES says about 150 labels are needed to separate systems (see
section 2). At this budget, 60 is the minimum I would defend. 100 is better
if the owner has the time.

Rough cost (not verified): one answer call is about 3-4K input tokens (8
parts of about 1000 characters) and one judge call about 4-5K. For 300
questions with 2-3 judge calls each, that is about 3-5M tokens. I did not
open the OpenAI price page, so I give no dollar number. Look up the current
price of the answer model and the judge model before you run. If the cost is
too high, drop to 150 answerable + 100 unanswerable.

## 8. How to report honestly
Print these with the number:
- n, the sampling rule and the seed; the interval (Wilson 95%).
- The answer model name and the judge model name. Say if both are OpenAI.
- The judge-human agreement on the hand-labelled set, with n.
- The retrieval setting (top 8, headers on, re-rank vote) and that each
  question searches only its own paper (as in the app with one source).
- Not measured: multi-document questions (QASPER is one paper per question);
  long chat history; PDFs with page breaks (text is extracted, not a PDF);
  answer completeness (recall of gold content); answer style; user-written
  questions; non-English text; claims about human-level quality.
- Known label noise: QASPER annotators agree on answerability 90% of the
  time, and 75.8% of sampled single answers were correct (section 6).
- Do not call the faithfulness number "hallucination rate". It is a judge
  estimate.

---

## Not verified
- All pages were read through a summary tool, not by hand. Quote numbers only
  after checking them in the paper.
- The exact RAGAS paper prompts. The prompts quoted above come from the
  current RAGAS source, not from the paper.
- The RAGAS answer-correctness default weights come from the main-branch
  source file. The docs page does not state them. An installed version may
  differ.
- ARES: the tool saw a 59.9 vs 59.3 inconsistency in the text. I did not
  check which is right. The ARES AIS accuracy numbers (62.5%, 84.0%) are
  unverified by hand.
- FActScore Table 3 numbers (1.4%, 0.4%). Only the abstract and one summary
  were seen.
- The QASPER "Answer-F1 is span-level" wording: one summary said "span-level",
  but the official code shows token-level F1 after normalisation. I trust the
  code. The yes/no and unanswerable scoring comes from the code only.
- QASPER dataset card split counts look incomplete (card total is 5,049
  questions, table shows only train and valid).
- Whether the RAGAS faithfulness check has high agreement on real RAG answers
  (not degraded ones). The paper's 0.95 is on WikiEval. I found no primary
  source for agreement on QASPER-style scientific text.
- Any evidence that LLM judges of the same family score higher on faithfulness
  checks than other judges. Self-preference is shown for other tasks
  (section 7). The effect on claim checking is not verified.
- OpenAI token prices and the dollar cost of the plan (not opened).
- The ALCE appendix (the final 27K characters of the page were not read).
- The statement that WikiEval faithfulness used deliberately degraded answers
  is from the summary of the construction. Check Section 4 of the paper.
- The Wilson formula is standard, but I did not open a primary source for it.
  I computed the numbers with Python and show the arithmetic.
