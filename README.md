# RAG

[![CI](https://github.com/kota511/RAG/actions/workflows/ci.yml/badge.svg)](https://github.com/kota511/RAG/actions/workflows/ci.yml)

Shu: a small retrieval-augmented generation study assistant. It takes in text
files, PDFs, web pages, and YouTube transcripts, finds relevant passages,
generates grounded answers with validated citations, and makes and grades
quizzes.

The project is an evaluated prototype, deployed on one AWS server. It demonstrates the RAG pipeline
directly with FastAPI, OpenAI, and Qdrant rather than hiding it behind a
framework.

## Architecture

```text
text, PDF (page by page), web page, or YouTube transcript
  -> sentence-aware chunks with overlap (+ page, + topic)
  -> dense vectors (OpenAI embeddings)  +  keyword vectors (BM25 with IDF)
question -> (follow-up rewritten with the chat) -> dense search + keyword search
  -> reciprocal rank fusion -> OpenAI Responses API -> citation validation
```

Documents are packed into complete sentences up to 1,000 characters. A sentence
is split on words only when it exceeds that limit. This keeps passages coherent
without extra semantic-chunking model calls. Chunks are sent to the embedding
API in batches of 100, in order, so a 10 MiB document stays under OpenAI's
per-call input limits.

Retrieval details:

- **Page-aware chunks.** A PDF is read page by page, and every chunk, quiz
  question and citation knows the page where its chunk starts. A chunk ends at
  a page break once it has at least 500 characters; a shorter one (often the
  last lines of a page) goes on into the next page, so there are no tiny chunks.
- **Overlap.** The last whole sentences of a chunk (at most 150 characters)
  also start the next chunk, so an idea cut at a border is still whole once.
- **Hybrid search.** Meaning search (dense vectors) misses exact names and
  rare terms; keyword search (BM25 sparse vectors in a second Qdrant
  collection, with Qdrant's IDF) misses paraphrases. Each returns 4 × the
  wanted results, and reciprocal rank fusion (`1 / (60 + rank)`, summed over
  both lists) merges them by rank, because their scores are not comparable.
  The fusion is plain Python in `app/hybrid.py`.
- **Re-ranking.** A small cross-encoder (`app/rerank.py`, runs on the CPU)
  reads the question with each of the best 20 fused parts and orders them;
  that order is a third vote in the same fusion. The Docker build puts the
  model (80 MB) in the image.
- **Follow-up questions.** With chat history on (the web page always sends
  it), a question like "explain that more simply" is first rewritten into a
  full question using the last 3 chat messages, then searched.
- **Topics.** A PDF with bookmarks uses its chapters. Otherwise the model
  names 2 to 12 topics once at upload. Progress and quizzes use them.

## Run locally

Requirements:

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/)
- Node.js 22 or newer (to build the web page)
- Docker
- an OpenAI API key

```powershell
Copy-Item .env.example .env
uv sync --group dev --group benchmark
npm --prefix frontend ci
npm --prefix frontend run build
docker compose up -d qdrant
uv run --env-file .env uvicorn app.main:app --reload
```

The build writes the page to `app/static/dist/` (not in git). To work on the
page with instant reload, keep the API running and start the Vite dev server
with `npm --prefix frontend run dev`; it sends API calls to port 8765 (set
`API_URL` to change it).

Set `OPENAI_API_KEY`, `SESSION_SECRET`, `GOOGLE_CLIENT_ID` and
`GOOGLE_CLIENT_SECRET` in `.env`; the application does not start without the
last three. The Google OAuth client needs the redirect URI
`http://localhost:8000/auth/callback` (see [DEPLOY.md](DEPLOY.md)). Set
`SUPADATA_API_KEY` only if you want to add YouTube links. Leave
`QDRANT_API_KEY` empty locally. Open <http://localhost:8000/> and sign in with
Google; after that the interactive API documentation at
<http://localhost:8000/docs> works in the same browser.

`compose.yaml` reads `.env`, so create it before any `docker compose` command.
Qdrant is published only on `127.0.0.1:6333`.

Example:

```powershell
curl.exe -u user:YOUR_PASSWORD -F "file=@notes.txt;type=text/plain" http://127.0.0.1:8000/documents
curl.exe -u user:YOUR_PASSWORD -F "file=@notes.pdf;type=application/pdf" http://127.0.0.1:8000/documents
curl.exe -u user:YOUR_PASSWORD -H "Content-Type: application/json" -d '{\"url\": \"https://example.com\"}' http://127.0.0.1:8000/documents/url

$body = @{
    question = "What do the uploaded notes say?"
    limit = 5
} | ConvertTo-Json

$auth = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("user:YOUR_PASSWORD"))

Invoke-RestMethod `
    -Method Post `
    -Uri http://127.0.0.1:8000/answers `
    -Headers @{ Authorization = "Basic $auth" } `
    -ContentType application/json `
    -Body $body
```

## Retrieval measurements

Saved reports are in `benchmark_results/`.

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

Retrieval numbers say if the right text was found. This part measures the
answer itself. Report: `benchmark_results/answer_quality.json` (every question,
answer and judge decision is in it). Run of 2026-12-06:
`uv run --env-file .env python -m benchmarks.answer_quality` (paid: 260 answer
calls and 218 judge calls).

Questions: QASPER validation split (pinned revision), seed 0. 200 questions
that every annotator answered, and all 60 questions that every annotator
marked "unanswerable". Questions that need a table or a figure are left out.
The run uses the app's own path: its chunking with headers, hybrid search with
the re-rank vote, 8 parts, and the app's answer prompt.

| Measure | Result | 95% interval | n |
|---|---|---|---|
| Answerable: judged correct | 75.0% | 68.6% to 80.5% | 200 |
| Answerable: refused by mistake | 6.0% | 3.5% to 10.2% | 200 |
| Unanswerable: refused (correct behaviour) | 50.0% | 37.7% to 62.3% | 60 |
| Faithfulness: claims that the given parts support | 96.5% | – | 653 claims in 218 answers |
| Answer F1 (token overlap with the gold answer) | 0.285 | – | 200 |

- Answer model: `gpt-5.4-mini-2026-03-17`. Judge model: `gpt-5.4-2026-03-05`.
  The judge sees the question, the gold answers and the answer (for
  "correct"), and the answer and the retrieved parts (for faithfulness).
- Intervals are Wilson 95% intervals. A refusal counts as not correct.
- "Refused" means the answer came back with `has_sufficient_context` false.
  This number needs no judge.
- Answer F1 is low by design of the measure: the gold answers are short
  phrases, and the app writes full sentences with citations. It is here only
  to compare with published QASPER numbers.
- The weak number is the refusal rate: the app answered 30 of the 60
  "unanswerable" questions. In those 30 answers the judge found 99 of 102
  claims supported by the retrieved text. So these answers are not invented
  text; the app found related text and answered from it, where the annotator
  said that the paper has no answer. Which side is right in each case is not
  checked by hand.
- Judge agreement with hand marks: **not measured yet**. The file
  `benchmark_results/answer_quality_labels.csv` holds 60 judge decisions (half
  judged correct, half judged wrong, verdict hidden). After the marks are
  filled in, `--labels benchmark_results/answer_quality_labels.csv` prints the
  agreement.

Not measured: if each citation number points to the part that supports its
sentence; questions that need tables or figures; a judge from another company
(the judge and the answer model are both from OpenAI, so they can share
blind spots); other subjects than NLP research papers.

## Review schedule simulation

The review schedule gives each question its own difficulty ("ease"), worked
out from the answers to that question. A simulation compares it with the old
fixed ladder (3, 7, 14, 30 days): `uv run python -m benchmarks.schedule_sim`
(free, no API calls; report in `benchmark_results/schedule_sim.json`).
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

## API

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/` | Web page (see below) |
| `GET` | `/health` | Health check |
| `GET` | `/auth/login`, `/auth/callback` | Sign in with Google (OpenID Connect) |
| `POST` | `/auth/logout` | Sign out |
| `GET` | `/account` | The signed-in user's profile: email, name, picture, join date, AI requests today, source count, and the limits |
| `DELETE` | `/account` | Delete the account and all its data |
| `GET` | `/privacy`, `/terms` | Privacy policy and terms of use |
| `POST` | `/documents` | Upload and index a UTF-8 text file or a PDF |
| `POST` | `/documents/url` | Fetch a link (`{"url": ...}`): an HTML page, a plain-text file, or a PDF, and index its text |
| `POST` | `/documents/youtube` | Get a YouTube transcript (`{"url": ...}`) and index it |
| `GET` | `/documents` | List uploaded documents |
| `GET` | `/documents/{id}` | Fetch a document and its chunks |
| `GET` | `/documents/{id}/file` | The original PDF (for the in-page viewer); `Cache-Control: private, no-cache` with an `ETag`, so the browser asks each time and an unchanged file costs one short `304` answer |
| `GET` | `/chunks/{chunk_id}` | One chunk with its page and topic |
| `DELETE` | `/documents/{id}` | Delete a document and its vectors |
| `GET` | `/search` | Lexical chunk search |
| `GET` | `/semantic-search` | Embedding-based chunk search |
| `GET`, `POST` | `/modules` | List the user's modules (name, exam date, source count); make one (at most 20, names differ ignoring case) |
| `PATCH`, `DELETE` | `/modules/{id}` | Rename a module or set / clear its exam date; delete it (its sources stay) |
| `PUT` | `/documents/{id}/module` | Put a source into one module (`{"module_id": ...}`, `null` = no module) |
| `POST` | `/answers` | Grounded answer with citations (hybrid search; `use_chat_history` rewrites follow-ups; optional `module_id` searches only that module's sources) |
| `POST` | `/quiz` | Write a quiz over one or more sources (`document_ids`, `count`: 1 to 30 or `null` = one per part, `mode`: `spread`, `new`, `weak`, `deep`, `topic` + `topic` (one source only), `depth`: `mixed`, `facts`, `why`, `apply`, `explain` = explain the idea in your own words), each question with its source, a checked quote, page and topic. The quiz is saved and gets a `quiz_id` |
| `POST` | `/documents/{id}/quiz` | The same quiz for one source |
| `GET` | `/quiz/{quiz_id}` | A saved quiz with its questions and, for each graded one, the latest result (so a quiz link survives a reload) |
| `POST` | `/quiz/grade` | Grade an answer (`question`, `chunk_id`, `answer`, optional `key_points` and `quiz_id` from the quiz, optional `confidence`: 1 guess, 2 fairly sure, 3 sure) against the stored chunk: score 0, 1 or 2, feedback, missing points |
| `GET` | `/review` | Questions to study again (`limit` 1 to 100, default 20) |
| `GET` | `/history` | Past answers, newest first |
| `GET` | `/due` | Spaced repetition: questions due now (each with its `ease`), and when the next one is due |
| `GET` | `/calibration` | Confidence against results: for each level how many answers were correct, partly right or wrong, and the latest "sure, but wrong" answers |
| `GET` | `/progress` | Per document: coverage, mastery, and the same per topic |
| `GET` | `/chat` | Saved chat, latest messages oldest first (`limit` 1 to 200, default 50) |
| `DELETE` | `/chat` | Delete the whole chat (quiz attempts are kept) |

`/review`, `/history`, `/due`, `/calibration` and `/progress` take an optional
`module_id` and then count only that module's sources. An unknown module, or
a module of another user, returns 404.

Review schedule: each question has an ease (start 2.5, between 1.3 and 3.0)
that goes up after a correct answer and down after a wrong or partly right
one. A wrong answer is due at once, a partly right one after 1 day, the first
correct one after 3 days, the second after 7, and then the last interval
times the ease (at most 180 days). A correct answer that was marked as a
guess counts as partly right. When the source's module has an exam date, an
interval is at most half of the days that are left.

Front and back matter (foreword, preface, contents, index, references and
the like, and a topic that only repeats the file name) is not a study topic:
no quiz question, and not in topics or progress.

A quiz sends at most 20 chunks to the model. A longer document gives 20
chunks spread evenly from the first to the last, so questions cover the whole
document but not every chunk. Coverage in Progress shows how much has been
quizzed, and the `new` and `deep` modes ask about the parts not quizzed yet.
A quiz over several sources shares the 20 chunks between them, and every
source gets at least one.

Each question comes with a `quote`: the exact words of its chunk that hold
the answer. The server keeps the quote only if it really is in the chunk, so
a made-up quote is never shown. A question that contains an internal ID is
refused (502).

If an OpenAI call fails (timeout, rate limit, connection or server error), the
API returns 502 and saves nothing.

A question (`/answers`, `/quiz/grade`) and a quiz answer are at most 4,000
characters (about one page); longer input returns 422. This stops huge pastes
that cost money. The AI's answers have no length cap.

## Accounts and data separation

- Sign in with Google (OpenID Connect, scopes `openid email profile`, Authlib).
  The first sign-in makes the account; only a verified email is accepted.
- The session is a signed cookie (HttpOnly, Secure, SameSite=Lax, 14 days)
  that holds only the user ID. Each request checks that the account still
  exists, so a deleted account's cookie stops working on every device.
- Every saved row (quiz answers, chat) and every vector (dense and keyword)
  has a `user_id`. Every read, search and delete filters by it, and a PDF file
  is served only to its owner. A test signs in as two users and checks that
  the second gets none of the first user's sources, chunks, files, answers or
  chat through any endpoint.
- Deleting the account removes its sources, PDF files, vectors, quiz answers,
  chat and usage counts.
- Data saved before accounts existed has no owner and is hidden;
  `python -m app.claim_data <email>` gives it to one account once.

## Web page

`GET /` serves one page, **Shu** (習, "to learn by practice"): a React 19 +
TypeScript app in `frontend/`, styled with Tailwind CSS 4 and built by Vite
into `app/static/dist/` (the Dockerfile and CI build it first). The design
(dark, one cyan accent) was made on a Superdesign canvas first. A visitor who
is not signed in sees a sign-in screen ("Sign in with Google"). The top bar
has Workspace, Review (with the number of questions due) and Progress, today's
AI requests, and the profile (name, email, join date, usage, sign out, delete
account, and the privacy and terms pages).

- Knowledge base (left): add text files or PDFs (several at once, one after
  the other), a website link or a YouTube link; search by file or topic name;
  click a PDF to open it; delete a source; mastery per source. "Practice
  quiz" opens the quiz setup.
- Modules: a source can be in one module (for example one course). The
  module picker limits the sources list, the chat, the quiz setup, Review and
  Progress to that module, and the choice is kept in the browser. A module
  can have an exam date, which shortens the review intervals before it.
- Workspace: the chat. Each answer shows numbered source passages. The chat
  is saved on the server, so it is still there after a reload or on another
  device. "Clear chat" deletes it. A running quiz takes the chat's place
  until it ends.
- Quiz: over one or more sources (whole source, new material, weak spots, one
  topic, or a deep pass in reading order; key facts, why and how, apply it,
  explain it back, or mixed; 5, 10 or one question per part), with an optional
  "How sure are you?" rating for each answer, graded "Wrong", "Partly right" or
  "Correct" with the missing points and the quote and page it came from; after
  a quiz, every answer with its grade and source, and any question (or the
  whole quiz) can be tried again. A quiz has its own link (`#/quiz/<id>`), so
  a reload or Back and Forward keep it.
- Review (spaced repetition) and Progress (coverage and mastery per source
  and per topic, and a "Confidence" part: how often the answers you were sure
  of were correct, and the ones that were "sure, but wrong").
- PDF viewer: a quote or a citation of a PDF opens the PDF inside the page at
  that page, with the quote highlighted (Mozilla PDF.js 3.11.174, Apache 2.0,
  pinned with an integrity hash, loaded only when a PDF is opened). The pages
  scroll with the wheel, only the pages near the view are drawn, the page
  number box jumps to a page, the text can be selected and copied, and a
  click beside the viewer closes it.

The page loads nothing from other sites: PDF.js and the fonts (Manrope and
Schibsted Grotesk, SIL Open Font License) are kept in
`frontend/public/assets/` and served from `/assets/`, so no font or script host gets the visitor's IP address.

Below 1024 px wide (phones and tablets) it shows one view at a time with a
bottom tab bar (Sources, Workspace, Review, Progress).

