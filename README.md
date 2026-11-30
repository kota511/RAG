# RAG

A small retrieval-augmented generation study assistant. It takes in text
files, PDFs, web pages, and YouTube transcripts, finds relevant passages,
generates grounded answers with validated citations, and makes and grades
quizzes.

The project is an evaluated local prototype. It demonstrates the RAG pipeline
directly with FastAPI, OpenAI, and Qdrant rather than hiding it behind a
framework.

## Architecture

```text
text, PDF, web page, or YouTube transcript -> sentence-aware chunks -> OpenAI embeddings
-> Qdrant cosine search -> OpenAI Responses API -> citation validation
```

Documents are packed into complete sentences up to 1,000 characters. A sentence
is split on words only when it exceeds that limit. This keeps passages coherent
without extra semantic-chunking model calls. Chunks are sent to the embedding
API in batches of 100, in order, so a 10 MiB document stays under OpenAI's
per-call input limits.

## Run locally

Requirements:

- Python 3.11 or newer
- [uv](https://docs.astral.sh/uv/)
- Docker
- an OpenAI API key

```powershell
Copy-Item .env.example .env
uv sync --group dev --group benchmark
docker compose up -d qdrant
uv run --env-file .env uvicorn app.main:app --reload
```

Set `OPENAI_API_KEY` and `APP_PASSWORD` in `.env`. The application does not
start without `APP_PASSWORD`. Set `SUPADATA_API_KEY` only if you want to add
YouTube links. Leave `QDRANT_API_KEY` empty locally (the server sets it, see
[DEPLOY.md](DEPLOY.md)). Every endpoint except `/health` (including
`/docs`) asks for HTTP Basic authentication: use any user name and the
password. Then open the web page at <http://127.0.0.1:8000/> or the interactive API
documentation at <http://127.0.0.1:8000/docs>.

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
| `POST` | `/documents` | Upload and index a UTF-8 text file or a PDF |
| `POST` | `/documents/url` | Fetch a link (`{"url": ...}`): an HTML page, a plain-text file, or a PDF, and index its text |
| `POST` | `/documents/youtube` | Get a YouTube transcript (`{"url": ...}`) and index it |
| `GET` | `/documents` | List uploaded documents |
| `GET` | `/documents/{id}` | Fetch a document and its chunks |
| `DELETE` | `/documents/{id}` | Delete a document and its vectors |
| `GET` | `/search` | Lexical chunk search |
| `GET` | `/semantic-search` | Embedding-based chunk search |
| `POST` | `/answers` | Generate a grounded answer with citations |
| `POST` | `/documents/{id}/quiz` | Write 1 to 10 quiz questions (`{"count": n}`), each tied to a chunk ID |
| `POST` | `/quiz/grade` | Grade an answer (`question`, `chunk_id`, `answer`) against the stored chunk: score 0, 1 or 2, feedback, missing points |
| `GET` | `/review` | Questions to study again (`limit` 1 to 100, default 20) |
| `GET` | `/progress` | Attempts and average score per document |

A quiz sends at most 20 chunks to the model. A longer document gives 20
chunks spread evenly from the first to the last, so questions cover the whole
document but not every chunk.

If an OpenAI call fails (timeout, rate limit, connection or server error), the
API returns 502 and saves nothing.

## Web page

`GET /` serves one page (`app/static/index.html`, plain HTML, CSS and
JavaScript, no build step). It is behind the same password, so the browser
shows its sign-in box first. It has three panels:

- Sources: add a text file, PDF, website link or YouTube link; delete a source.
- Chat: ask questions; each answer shows numbered source passages.
- Study: quiz one question at a time with grading, review weak answers, and
  see progress per source.

On a phone (under 768 px wide) it shows one panel at a time with a bottom tab
bar. The chat lives only in the open page and is not saved.

## Deploy

`Dockerfile`, `compose.yaml` and `Caddyfile` run the app, Qdrant and Caddy
(HTTPS) on one server. [DEPLOY.md](DEPLOY.md) gives the steps for one EC2
server in `eu-north-1`. The EC2 server, its disk and its public IP address cost
money while they exist.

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

## Quiz grader evaluation

The benchmark grades HotpotQA gold answers with the real grader. For each case,
the gold answer should score 2, and the gold answer of the next case should
score 0. It prints and saves accuracy for correct answers, for wrong answers,
and overall. Each case makes one or two paid OpenAI calls.

```powershell
uv run --group benchmark --env-file .env python -m benchmarks.quiz_grading --count 50
```

Grader accuracy: not measured yet.

## Study progress

Every successful `POST /quiz/grade` saves the attempt in SQLite. The file is set
by `STUDY_DB_PATH` (default `data/study.db`).

- `GET /review?limit=20` lists questions to study again: the latest attempt of
  the question scored below 2. Oldest first. `limit` is 1 to 100.
- `GET /progress` lists each document with attempts: attempt count, average
  score (0 to 2) and the time of the latest attempt.

Deleting a document also deletes its attempts.

## Tests

The test suite uses mocked OpenAI calls and in-memory Qdrant, so it consumes no
API credits and does not require Docker:

```powershell
uv run pytest --cov=app --cov-report=term-missing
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
  with scripts, styles, and `<nav>` menus dropped; `text/plain` as text;
  `application/pdf` as a PDF (same rules as a PDF upload). Other types return
  415. Text is read as UTF-8. The app asks for an uncompressed response and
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
- Authentication is one shared password, with no limit on wrong guesses, so
  the password must be long and random. The deployment is one server with
  no automatic backups (see [DEPLOY.md](DEPLOY.md)).
- Live application and benchmark runs use paid OpenAI APIs.
- The benchmark evaluates retrieval rather than generated-answer quality.

The project should therefore be described as an evaluated local RAG prototype,
not a production-ready service.
