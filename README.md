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

## Measured results

| What | Result |
|---|---|
| Answers judged correct (QASPER, 200 questions) | 75.0% (95% interval 68.6% to 80.5%) |
| Claims in answers that the retrieved text supports | 96.5% (653 claims) |
| AI judge agrees with blind hand marks | 88.3% (53 of 60) |
| Search puts evidence in the 8 parts (QASPER, 892 questions) | 89.8% |
| Rank of the first right document (HotpotQA, MRR@5) | 0.912 dense only, 0.968 hybrid + re-rank vote |
| Unanswerable questions refused (weak point) | 50% (30 of 60) |

Methods, intervals, limits and all other tables:
[docs/benchmarks.md](docs/benchmarks.md). Reports: `benchmark_results/`.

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
interval is at most half of the days that are left. These numbers are the
defaults: each user can change the pace (more often, normal, less often) and
the numbers with `PUT /review-settings`.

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


## Use Shu from Claude (MCP)

Shu is also a remote MCP server at `/mcp` (Streamable HTTP, OAuth 2.1).
Claude, or another MCP client, can then use your sources as you:

- `list_sources`, `search_sources`, `ask_question`, `make_quiz`,
  `list_due_reviews` read your data.
- `grade_answer` grades your own answer and saves it, so it counts in Review
  and Progress. No tool deletes anything.
- Paid tools count against the same daily AI limit as the web page.

To connect Claude: Settings → Connectors → Add custom connector → enter
`https://56-228-49-39.sslip.io/mcp` → Connect → sign in with Google → Allow.
The profile lists connected apps, and "Disconnect" removes one.
The design and its reasons are in [docs/mcp.md](docs/mcp.md).
