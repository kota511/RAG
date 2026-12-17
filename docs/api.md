# Shu: API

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

