# RAG

[![CI](https://github.com/kota511/RAG/actions/workflows/ci.yml/badge.svg)](https://github.com/kota511/RAG/actions/workflows/ci.yml)

A small retrieval-augmented generation study assistant. It takes in text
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

- **Page-aware chunks.** A PDF is read page by page and chunks never cross a
  page, so every chunk, quiz question and citation knows its page.
- **Overlap.** The last whole sentences of a chunk (at most 150 characters)
  also start the next chunk, so an idea cut at a border is still whole once.
- **Hybrid search.** Meaning search (dense vectors) misses exact names and
  rare terms; keyword search (BM25 sparse vectors in a second Qdrant
  collection, with Qdrant's IDF) misses paraphrases. Each returns 4 × the
  wanted results, and reciprocal rank fusion (`1 / (60 + rank)`, summed over
  both lists) merges them by rank, because their scores are not comparable.
  The fusion is plain Python in `app/hybrid.py`.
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
| `GET` | `/documents/{id}/file` | The original PDF (for the in-page viewer) |
| `GET` | `/chunks/{chunk_id}` | One chunk with its page and topic |
| `DELETE` | `/documents/{id}` | Delete a document and its vectors |
| `GET` | `/search` | Lexical chunk search |
| `GET` | `/semantic-search` | Embedding-based chunk search |
| `POST` | `/answers` | Grounded answer with citations (hybrid search; `use_chat_history` rewrites follow-ups) |
| `POST` | `/documents/{id}/quiz` | Write 1 to 30 questions (`count`, `mode`: `spread`, `new`, `weak`, `deep`, `topic` + `topic`), each with a checked quote, page and topic |
| `POST` | `/quiz/grade` | Grade an answer (`question`, `chunk_id`, `answer`, optional `key_points` from the quiz) against the stored chunk: score 0, 1 or 2, feedback, missing points |
| `GET` | `/review` | Questions to study again (`limit` 1 to 100, default 20) |
| `GET` | `/due` | Spaced repetition: questions due now, and when the next one is due |
| `GET` | `/progress` | Per document: coverage, mastery, and the same per topic |
| `GET` | `/chat` | Saved chat, latest messages oldest first (`limit` 1 to 200, default 50) |
| `DELETE` | `/chat` | Delete the whole chat (quiz attempts are kept) |

A quiz sends at most 20 chunks to the model. A longer document gives 20
chunks spread evenly from the first to the last, so questions cover the whole
document but not every chunk. Coverage in Progress shows how much has been
quizzed, and the `new` and `deep` modes ask about the parts not quizzed yet.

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

`GET /` serves one page: a React 19 + TypeScript app in `frontend/`, built by
Vite into `app/static/dist/` (the Dockerfile and CI build it first). A visitor who is not signed in sees a sign-in
screen ("Sign in with Google"). The profile (picture, top right) shows the
name, email, join date, today's AI requests and the source count, with sign
out, delete account, and the privacy and terms pages. A button switches light
and dark mode. The page has three panels:

- Sources: add a text file, PDF, website link or YouTube link; click a PDF to
  open it; delete a source.
- Chat: ask questions; each answer shows numbered source passages. The chat
  is saved on the server, so it is still there after a reload or on another
  device. "Clear chat" deletes it.
- Study: quizzes (whole source, new material, weak spots, one topic, or a
  deep pass in reading order; 1 to 30 questions), graded "Wrong", "Partly
  right" or "Correct" with the missing points and the quote and page it came
  from; after a quiz, every answer with its grade and source, and any
  question (or the whole quiz) can be tried again; Review (spaced
  repetition); Progress (coverage and mastery per source and per topic).
- PDF viewer: a quote or a citation of a PDF opens the PDF inside the page at
  that page, with the quote highlighted (Mozilla PDF.js 3.11.174, Apache 2.0,
  pinned with an integrity hash, loaded only when a PDF is opened).

The page loads nothing from other sites: PDF.js and the fonts (Bricolage
Grotesque and Geist, SIL Open Font License) are kept in
`frontend/public/assets/` and served from `/assets/`, so no font or script host gets the visitor's IP address.

Below 1024 px wide (phones and tablets) it shows one panel at a time with a bottom tab
bar.

There is one chat, not many. The sources are the context; the chat history is
used only to rewrite a follow-up question before the search.

## Deploy

`Dockerfile`, `compose.yaml` and `Caddyfile` run the app, Qdrant and Caddy
(HTTPS) on one server. [DEPLOY.md](DEPLOY.md) gives the steps for one EC2
server in `eu-north-1`. The EC2 server, its disk and its public IP address cost
money while they exist. The template `infra/rag.yaml` creates the server.
The deployment was tested end to end on 2026-12-02 on a `t3.micro` server:
HTTPS, the password (a missing or wrong one gets 401), PDF upload, chat with
a follow-up, quiz modes, the PDF viewer, Review, Progress, and a phone. After
a server restart (`sudo reboot`), the counts of quiz attempts, chat messages
and stored chunks were the same as before.

## Rough monthly cost

These are rough numbers for one owner, not a quote. Prices were read on
2026-12-01.

| Item | Price | Per month | Source |
|---|---|---|---|
| EC2 `t3.small` (recommended) | $0.0216 per hour | about $15.77 (730 hours) | AWS Price List API, `eu-north-1`, on-demand, 2026-12-01 |
| EC2 `t3.micro` (alternative) | $0.0108 per hour | about $7.88 | same |
| Disk, 20 GB gp3 | $0.0836 per GB-month | about $1.67 | same |
| Public IPv4 address | $0.005 per hour, in use or idle | about $3.65 | same |
| **Server total** (`t3.small`) | | **about $21** | sum of the three lines above |
| OpenAI, per question | see below | about $0.003 to $0.007 | <https://developers.openai.com/api/docs/pricing>, 2026-12-01 |
| OpenAI, per quiz | see below | about $0.008 | same |
| OpenAI, per graded answer | see below | about $0.002 | same |
| Supadata, YouTube transcript | 1 credit per transcript | free: 100 credits per month; Basic: $5 per month for 300 credits (about $0.017 each), billed yearly ($60 per year) | <https://supadata.ai/pricing>, 2026-12-01 |

The AWS Free plan has a $100 credit (source: the account's Free plan state,
read 2026-12-01). The Free plan ends after six months (2027-05-30) or when the
credit is used up, whichever comes first. With `t3.small` ($21.09 per month),
the credit lasts about 4.7 months (until about 2027-04-23). With `t3.micro`
($13.20 per month), it lasts about 7.6 months, so the six-month end comes
first. When the Free plan ends, the account closes and AWS keeps your content
for 90 days. To keep the account, upgrade to the Paid plan. Unused credit then
carries over to future bills. Source: AWS docs, Free plan page
(<https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/free-tier-plans.html>).
The 730 hours per month is an assumption (the server runs all the time).

OpenAI prices used (per 1 million tokens): the app calls
`gpt-5.4-mini-2026-03-17`. The pricing page lists `gpt-5.4-mini` at $0.75 for
input and $4.50 for output. I assume the dated name costs the same. Embeddings
use `text-embedding-3-small` at $0.02 for input.

Token counts are my estimates from the code, not measurements. I assume 4
characters per token, which fits English text. Other scripts cost more tokens. A chunk is at most 1,000 characters, so about 250 tokens,
and about 280 with its ID and JSON wrapper. The instructions are about 100
tokens. Reasoning tokens are billed as output.

- Question (default 5 passages): input 100 + 5 x 280 = about 1,500 tokens, so
  1,500 x $0.75 / 1M = $0.0011. Output (answer plus reasoning, assumed 500
  tokens): 500 x $4.50 / 1M = $0.0023. Total about $0.0034. With the most
  passages (20): input about 5,700 tokens = $0.0043, so about $0.0066 in total.
  Embedding the question (about 30 tokens) costs less than $0.00001.
- Quiz (at most 20 passages): input 100 + 20 x 280 = about 5,700 tokens =
  $0.0043. Output (10 questions plus reasoning, assumed 800 tokens) =
  $0.0036. Total about $0.008.
- Graded answer: input about 100 + 250 + 100 = 450 tokens = $0.0003. Output
  (assumed 300 tokens) = $0.0014. Total about $0.0017.
- Adding a document: a 100 KB text is about 25,000 tokens, so about $0.0005 at
  $0.02 per 1M. A 10 MiB upload (the limit) is about 2.6M tokens, so about $0.05.
  A source without PDF bookmarks and with 4+ chunks also makes one topic call
  (at most 150 × 200 characters in, about 10,000 tokens: about $0.01).
- A follow-up question (any question after the first in the chat) makes one
  extra small rewrite call before the answer: about $0.001.

**Each user has limits:** 150 AI requests per UTC day (uploads, answers,
quizzes, grades, semantic searches; a YouTube link counts twice because the
transcript service is paid) and 25 sources. Requests refused before the AI
call (for example an unknown chunk) do not count. The total for all users is
not capped: set a monthly spend limit in your OpenAI account.

## HotpotQA retrieval evaluation

The benchmark uses the application chunker, OpenAI
`text-embedding-3-small`, and an in-memory Qdrant collection. It selects the
same 200 cases with seed `5114` from the pinned HotpotQA validation data:

- repository: `hotpotqa/hotpot_qa`
- revision: `1908d6afbbead072334abe2965f91bd2709910ab`
- file: `distractor/validation-00000-of-00001.parquet`

The reports contain text derived from [HotpotQA](https://hotpotqa.github.io/),
which is licensed under CC BY-SA 4.0.

It measures supporting-document Recall@5, complete supporting-document
retrieval, and MRR@5.

| Metric | 100-character overlapping chunks | Sentence-aware chunks | Change |
|---|---:|---:|---:|
| Supporting-document Recall@5 | 78.5% | 86.5% | +8.0 pp |
| Complete supporting retrieval@5 | 60.0% | 76.0% | +16.0 pp |
| MRR@5 | 0.877 | 0.912 | +0.035 |
| Cases with duplicate document titles | 78.0% | 10.5% | -67.5 pp |

The sentence-aware strategy improved recall in 43 cases, reduced it in 12, and
left 145 unchanged. The largest gain was retrieving both documents needed by a
multi-hop question. It does not evaluate final answer quality.

A one-case smoke test limits accidental API cost:

```powershell
uv run --group benchmark --env-file .env python -m benchmarks.hotpotqa_retrieval --count 1
```

The comparison run consumes OpenAI embedding credits:

```powershell
uv run --group benchmark --env-file .env python -m benchmarks.hotpotqa_retrieval --count 200 --output benchmark_results/hotpotqa_sentence_chunks.json
```

The 200-case sample has a conservative worst-case approximate 95% margin of
error of ±6.9 percentage points for a single bounded rate. The detailed reports
are stored in `benchmark_results/`.

Analyze either report offline without OpenAI or Docker:

```powershell
uv run python -m benchmarks.hotpotqa_failures --input benchmark_results/hotpotqa_sentence_chunks.json
```

The benchmark can also measure sentence overlap and hybrid search, with the
same cases and the same fusion as the app:

```powershell
uv run --group benchmark --env-file .env python -m benchmarks.hotpotqa_retrieval --count 200 --hybrid --output benchmark_results/hotpotqa_hybrid_1000.json
uv run --group benchmark --env-file .env python -m benchmarks.hotpotqa_retrieval --count 200 --chunk-size 300 --overlap 60 --output benchmark_results/hotpotqa_overlap_300.json
```

Most HotpotQA documents are one short paragraph (one chunk at 1,000
characters), so overlap is measured at a smaller chunk size.

Results (same 200 cases, 2026-12-02):

| Metric | Dense, 1,000 | Hybrid, 1,000 | Dense, 300 | Dense, 300 + 60 overlap |
|---|---:|---:|---:|---:|
| Supporting-document Recall@5 | 86.5% | 88.5% | 84.0% | 83.5% |
| Complete supporting retrieval@5 | 76.0% | 78.0% | 70.0% | 69.0% |
| MRR@5 | 0.912 | 0.950 | 0.922 | 0.918 |

- Hybrid search improved recall in 20 cases, reduced it in 13, and left 167
  unchanged. The largest gain is MRR (+0.039): the right document comes first
  more often (better in 22 cases, worse in 4; a sign test gives p < 0.001).
  The recall gain (+2.0 pp) is inside the margin of error.
- Overlap changed recall in only 4 cases (1 better, 3 worse). On HotpotQA it
  gives no gain. Its purpose in the app is to keep a sentence pair that spans
  two chunks of a long PDF together; this benchmark does not test that.

## Quiz grader evaluation

The benchmark grades HotpotQA gold answers with the real grader. For each case,
the gold answer should score 2, and the gold answer of the next case should
score 0. It prints and saves accuracy for correct answers, for wrong answers,
and overall. Each case makes one or two paid OpenAI calls.

```powershell
uv run --group benchmark --env-file .env python -m benchmarks.quiz_grading --count 50
```

Grader accuracy: not measured yet.

## Quiz question evaluation

A stronger model (`gpt-5.5-2026-04-23`) judges the questions the app writes;
the quiz model (`gpt-5.4-mini`) does not grade itself. Each of 12 HotpotQA
cases gives 10 Wikipedia paragraphs as chunks and one 5-question quiz, so 60
questions per run. The judge sees each question with its chunk, not the prompt.
A question is good when it stands alone, the chunk answers it, it has one
clear answer, and it does not repeat an earlier question. Free checks: the
quote is really in the chunk, the chunk ID is real, the questions use
different chunks. Each run makes 24 paid calls (about $0.25).

```powershell
uv run --group benchmark --env-file .env python -m benchmarks.quiz_questions --seed 2026 --label heldout_after
```

The prompt was tuned on one set of cases (seed 5114) by reading the failed
questions: lists with many right answers, minor details, vague "What is notable
about X?" questions, and no "why" or "how" questions. The result below is from
a held-out set (seed 2026, no shared cases), old prompt against new prompt,
2026-12-03:

| Metric (60 questions) | Old prompt | New prompt |
|---|---:|---:|
| Good questions | 57 (95.0%) | 57 (95.0%) |
| Ask why or how, or relate ideas | 0 (0%) | 19 (31.7%) |
| Test a key idea (judge) | 57 (95.0%) | 60 (100%) |
| Answerable from the chunk | 58 (96.7%) | 59 (98.3%) |
| Quote found in the chunk | 58 (96.7%) | 57 (95.0%) |

- The clear gain is depth: the old prompt asked only for copied facts; with
  the new one, about a third of the questions ask "why" or "how". Basic
  quality stayed the same.
- The tuning set moved between runs (good: 85% old, 88% to 95% new), so
  differences of a few points are noise at 60 questions. Results:
  `benchmark_results/quiz_questions_*.json` (`tuning_after` is an earlier
  version of the new prompt).
- The judge is a model too. HotpotQA paragraphs are short facts, so study
  notes, which explain more, should allow more "why" questions.

## Study progress

Every successful `POST /quiz/grade` saves the attempt in SQLite. The file is set
by `STUDY_DB_PATH` (default `data/study.db`).

- `GET /review?limit=20` lists questions to study again: the latest attempt of
  the question scored below 2. Oldest first. `limit` is 1 to 100.
- `GET /due` is spaced repetition, worked out from the saved attempts (no
  extra table): after a wrong answer a question is due at once, after a
  partly right one in 1 day, and after 1, 2, 3, 4+ correct answers in a row in
  3, 7, 14 and 30 days. The web page's Review tab uses it.
- `GET /progress` lists each document with attempts: attempt count, average
  score (0 to 2), the time of the latest attempt, and coverage (chunks with at
  least one answer) and mastery (the latest score of every chunk, 0 if never
  answered, as a share of the best possible), also per topic.
- Each attempt also keeps its missing points.

Deleting a document also deletes its attempts.

Every successful `POST /answers` also saves the question, the answer and its
cited passages in the same SQLite file (the chat). Deleting a document does not
change the chat: the passages stay as they were shown.

## Tests

The test suite uses mocked OpenAI calls and in-memory Qdrant, so it consumes no
API credits and does not require Docker:

```powershell
uv run pytest --cov=app --cov-report=term-missing
```

The page tests in `tests/test_page.py` need the built page; they are skipped
when `app/static/dist/` is missing. The front end has its own tests (Vitest,
jsdom, Testing Library, with a fake server instead of the API):

```powershell
npm --prefix frontend test
```

## Limitations

- Documents are stored in Qdrant and survive restarts.
- Uploads are limited to UTF-8 `text/plain` files and PDFs of at most 10 MiB.
- PDFs need a text layer. Scanned pages without text are refused (no OCR).
- Web links: only `http` and `https`. Links to private, loopback, link-local
  (including the AWS metadata address), multicast, or reserved addresses are
  refused, also IPv6 addresses that carry an IPv4 address (NAT64 and
  IPv4-compatible), and also after each redirect (at most 5). The page must
  answer within 10 seconds per network step and be at most 10 MiB. The
  response content type decides how it is read: HTML (or no type) as a page,
  with page clutter dropped (scripts, styles, menus, footers, sidebars,
  cookie banners, language lists, reference lists; see
  `VisibleTextParser.should_hide`; if that would leave under 10% of the text,
  only scripts, styles and `<nav>` are dropped). Preview what a link keeps
  with `uv run --env-file .env python -m app.preview_cleanup <link>`;
  `text/plain` as text;
  `application/pdf` as a PDF (same rules as a PDF upload). Other types return
  415. Plain text is read as UTF-8. A web page uses the charset in its
  `Content-Type` header, or UTF-8 if there is none. The app asks for an uncompressed response and
  refuses a compressed one with 502.
- Known gap: the address check and the real request each look up the host
  name, so a host that changes its DNS answer between the two (DNS
  rebinding) can still reach a private address. This is accepted for a
  one-owner app. The deployment reduces the harm: the EC2 server requires
  IMDSv2, Qdrant needs an API key, and Caddy refuses request bodies over
  11 MB (see [DEPLOY.md](DEPLOY.md)).
- YouTube links use the paid Supadata API and need `SUPADATA_API_KEY`. Only
  existing subtitles are read (`mode=native`). If there is no transcript or
  the call fails, the API returns 502: upload the transcript as a text file.
- The character set of a web page comes only from the `Content-Type` header.
  A charset set inside the HTML is ignored.
- `GET` requests, for example `/semantic-search` (which calls OpenAI), are not
  checked for cross-site use.
- The 30 s limit for website links is checked between pieces of data, so a link can take up to about 40 s. DNS lookups and a server that sends its headers very slowly are not covered.
- Sign-in is Google only. The deployment is one server with no automatic
  backups (see [DEPLOY.md](DEPLOY.md)).
- Anyone with a Google account can sign up, so cost and storage are limited
  per user, not in total.
- Live application and benchmark runs use paid OpenAI APIs.
- Documents added before page numbers, topics and keyword vectors existed
  have none of them: upload them again.
- The PDF highlight matches the quote against the PDF's own text pieces and
  marks whole pieces (often whole lines). If the PDF's text differs too much
  from the extracted text, the page opens without a highlight.
- The PDF viewer loads PDF.js from cdnjs, so it needs that site to be reachable.
- The benchmark evaluates retrieval rather than generated-answer quality.

The project should therefore be described as an evaluated local RAG prototype,
not a production-ready service.
