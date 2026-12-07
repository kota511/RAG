# Second reading of the 50 failed answers (2026-12-07)

The benchmark judge marked 50 of 200 answerable QASPER questions as wrong (old prompt,
`benchmark_results/answer_quality.json`). This note checks each of the 50 against the
**paper text**, not only against the gold answer.

Limits: the reader knew that these rows had failed (not blind), read the gold evidence
and the paragraphs that hold the answer's key terms (not every full paper), and did not
re-check the 150 answers that the judge marked correct. Use this as a diagnosis, not as
a new score.

## Result

| Group | Count | Whose fault |
|---|---|---|
| A. Answer is right or defensible; the gold answer is narrow, odd or contradicts itself | 13 | Benchmark |
| B. Answer is supported by the paper, but from a different part than the gold answer | 7 | Vague question |
| C. App refused; the paper is silent and the gold answer is a guess from silence | 8 | Benchmark (refusal is the grounded behaviour) |
| D. The answer is only in a table or a section that the dataset text does not have | 6 | Data |
| E. Partly right: list not complete, or one wrong extra item | 6 | App |
| F. Wrong | 6 | App |
| G. App refused, but the paper has the answer | 2 | App |
| H. Not clear | 2 | – |

Clear app errors: 14 of 200 (E + F + G). Right or supported: 20. Benchmark and data limits: 14.

## Rows

| Question | Group | Why |
|---|---|---|
| What is the core component for KBQA? | A | Paper: relation detection "plays a key role". Gold 1 is a definition of KBQA. |
| How many samples before the initial model labels? | A | Paper: base model trained on 190 hours. Gold 2 is a broken span. |
| How are meaningful chains in the graph selected? | A | Paper: random walks, node2vec, p and q. Gold 1 is "No" for a "how" question. |
| How does car-speak pertain to physical attributes? | A | Answer repeats the paper. Gold is "we do not know exactly". |
| Which shallow approaches? | A | Has the gold answer (BoW + linear SVM) plus a CNN. |
| What manual Pyramid scores are used? | A | Paper: semi-manual Pyramid scores, TAC 2014. Gold is a loose span. |
| What are the sizes of both datasets? | A | 89,042 and 296,402 match gold 1. |
| What is the state of the art described? | A | Paper names RNN, memory networks as "most recent state of the art". Gold lists ELIZA etc. |
| What objective function is used in the GAN? | A | Paper: creativity reward in the GAN phase. Gold is the fine-tuning objective. |
| Benchmark dataset, and is its quality high? | A | The two gold answers contradict ("yes" and "not of high quality"). |
| What phenomena are hard to capture? | A | Paper: VP ellipsis is "the hardest". Gold lists all four test phenomena. |
| What language do they explore? | A | 7 languages match gold 2; English is missing. |
| How does PolyResponse architecture look? | A | Full correct description. Gold is two names. |
| How long of dialog history is captured? | B | Paper tests turn sizes 3 and 5. Gold answers disagree (2 turns, 160). |
| What are the modules in Macaw? | B | Answer gives the top-level modules; gold gives the parts of one module. |
| Limits of Vietnamese word segmentation systems? | B | Inconsistent corpora and need for large corpora are in the paper. |
| Which models did they experiment with? | B | Answer gives the tested variants; gold gives section titles. |
| What are the existing approaches? | B | Answer gives related work; gold gives the baselines. |
| By how much did NUS outperform ABUS? | B | 3.4 points is in the text (human test); gold 2.6 is from another table. |
| What issues do they tackle? | B | Answer quotes the paper's goals; gold is other spans. |
| Do they evaluate only on English datasets? | C | Paper never states the language. |
| Do they train from a checkpoint? | C | Paper is silent. |
| Do they train a Naive Bayes classifier? | C | Paper is silent; gold has no evidence. |
| Do they use pretrained models? | C | Paper is silent; gold has no evidence. |
| Is the dataset available for commercial use? | C | Paper is silent; gold answers are "No" and "Yes". |
| Do answered questions measure usefulness? | C | Paper is silent; gold has no evidence. |
| Do they study numerical properties of vectors? | C | Paper is silent; gold has no evidence. |
| Was PolyResponse evaluated against a baseline? | C | Paper is silent (demo paper). |
| Performance on emotion detection? | D | Gold: "content missing (Table 3)". |
| What were the scores of their system? | D | Gold: "column Ens Test in Table". App refused. |
| What type of evaluation is proposed? | D | Gold: "content missing". |
| What baseline system is proposed? | D | Gold: "content missing". App refused. |
| What quantitative analysis is done? | D | Gold: "content missing". |
| Difference between proposed model and baselines? | D | Numbers are only in a table. |
| Which parallel corpora are used? | E | Europarl is right, but the same sentence of the paper also names the CoNLL 2009 corpus. The answer left it out. |
| What are the other algorithms tested? | E | Has the rule baseline; CRF and spaCy are missing. |
| Which existing models are evaluated? | E | Has LRCN1u; Show&Tell is missing. |
| What are the 18 propaganda techniques? | E | 17 right; "Reductio ad Hitlerum" missing, one item split in two. |
| How Arabic speakers use offensive language? | E | 3 of 8 groups. |
| What are the baselines? | E | Has Transformer; adds the paper's own model as a baseline. |
| What results do they achieve? | F | Missed the totals (88%, 53%); gave per-class range. |
| Size of the real-life dataset? | F | 2000 is the labelled sample; the corpus has 26972. |
| Did they collect the two datasets? | F | "Yes" is not supported; CreateDebate is a public dataset. |
| Is the lexicon the same for all languages? | F | Paper: one lexicon "built over all the data". |
| Up to how many samples? | F | Read "samples" as the method's two-sample input. |
| How much higher quality is the annotated data? | F | Missed 3.5 F1; gave other numbers. |
| What dataset was used? | G | Paper states it; app refused. |
| Which languages do they use? | G | Paper says "English Wikipedia"; app refused. |
| Which SVM approach was best? | H | Gold "Target-1" is not an approach; the answer's "best overall" is only partly supported. |
| Are the answers double annotated? | H | Paper: one expert for training, three for test. Gold "Yes" and answer "No" are both arguable. |
