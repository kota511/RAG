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
| `POST` | `/quiz` | Write a quiz over one or more sources (`document_ids`, `count`: 1 to 30 or `null` = one per part, `mode`: `spread`, `new`, `weak`, `deep`, `topic` + `topic` (one source only), `depth`: `mixed`, `facts`, `why`, `apply`), each question with its source, a checked quote, page and topic |
| `POST` | `/documents/{id}/quiz` | The same quiz for one source |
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

- Knowledge base (left): add a text file, PDF, website link or YouTube link;
  search; click a PDF to open it; delete a source; mastery per source.
  "Practice quiz" opens the quiz setup.
- Workspace: the chat. Each answer shows numbered source passages. The chat
  is saved on the server, so it is still there after a reload or on another
  device. "Clear chat" deletes it. A running quiz takes the chat's place
  until it ends.
- Quiz: over one or more sources (whole source, new material, weak spots, one
  topic, or a deep pass in reading order; key facts, why and how, apply it, or
  mixed; 5, 10 or one question per part), graded "Wrong", "Partly right" or
  "Correct" with the missing points and the quote and page it came from; after
  a quiz, every answer with its grade and source, and any question (or the
  whole quiz) can be tried again.
- Review (spaced repetition) and Progress (coverage and mastery per source
  and per topic).
- PDF viewer: a quote or a citation of a PDF opens the PDF inside the page at
  that page, with the quote highlighted (Mozilla PDF.js 3.11.174, Apache 2.0,
  pinned with an integrity hash, loaded only when a PDF is opened).

The page loads nothing from other sites: PDF.js and the fonts (Manrope and
Schibsted Grotesk, SIL Open Font License) are kept in
`frontend/public/assets/` and served from `/assets/`, so no font or script host gets the visitor's IP address.

Below 1024 px wide (phones and tablets) it shows one view at a time with a
bottom tab bar (Sources, Workspace, Review, Progress).

