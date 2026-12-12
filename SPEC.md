# Study Assistant – Spec (version 2)

Goal: turn the RAG API into a study assistant that one person (the owner) uses
on AWS. It takes in PDFs, text files, website links, and YouTube links. It
answers questions with sources, makes quizzes, and grades the owner's answers.

Check command: `uv run pytest` (all tests, no paid API calls, no Docker).

## Done criteria

Each line is checked by a test, a command, or a real run.

### 1. Documents stay after a restart
- 1.1 Start the app, upload a document, stop the app, start it again with the
  same Qdrant. `GET /documents` still lists it and `POST /answers` still uses it.
- 1.2 The collection is not deleted on start-up.
- 1.3 Document details are kept in Qdrant (no second database).

### 2. PDF upload
- 2.1 `POST /documents` accepts `application/pdf` and indexes its text.
- 2.2 A PDF with no text (for example, only scanned images) returns 400 with a
  clear message.
- 2.3 A file larger than 10 MB returns 413.
- 2.4 Text files work as before.

### 3. Website link
- 3.1 `POST /documents/url` with `{"url": ...}` fetches the page, keeps the
  readable text (no scripts, styles, or menus where possible), and indexes it.
- 3.2 Links to private, loopback, or link-local addresses are refused with 400
  (for example `http://localhost`, `http://127.0.0.1`, `http://169.254.169.254`,
  `http://10.0.0.1`), also after redirects.
- 3.3 Only `http` and `https`. Timeout and a size limit apply.

### 4. YouTube link
- 4.1 `POST /documents/youtube` with `{"url": ...}` gets the video transcript
  from the Supadata API and indexes it. The document name is the video URL.
  Request: `GET https://api.supadata.ai/v1/transcript?url=<url>&text=true&mode=native`
  with header `x-api-key: <SUPADATA_API_KEY>`. A 200 response has the plain
  transcript in `content`. (`mode=native` only reads existing subtitles: no AI
  transcription cost and no background jobs.)
- 4.2 Only `youtube.com` and `youtu.be` links are accepted; others return 400.
- 4.3 Any other result (no `SUPADATA_API_KEY`, a non-200 status such as 202 or
  206, a network error, or empty text) returns 502 with a message that says to
  upload the transcript as a text file instead. The API key never appears in a
  response or log.
  (Why a paid API: YouTube blocks most cloud server addresses, AWS included.)

### 5. Quiz
- 5.1 `POST /documents/{id}/quiz` with `{"count": n}` (1–10) returns n
  questions. Each question has the chunk ID it comes from, and that chunk
  belongs to the document. Invalid chunk IDs from the model return 502.
- 5.2 Unknown document returns 404.

### 6. Grade an answer
- 6.1 `POST /quiz/grade` with the question, the source chunk ID, and the
  owner's answer returns: a score (0, 1, or 2), feedback, and the points that
  are missing. The grade uses only the source chunk.
- 6.2 Unknown chunk ID returns 404.

### 7. Accounts (replaced the shared password on 2026-12-03)
- 7.1 Every endpoint except `/`, `/health`, `/auth/login`, `/auth/callback`,
  `/privacy` and `/terms` needs a signed-in session; without one it returns 401.
  Sign-in is Google OpenID Connect; only a verified email is accepted.
- 7.2 The app does not start if `SESSION_SECRET`, `GOOGLE_CLIENT_ID` or
  `GOOGLE_CLIENT_SECRET` is empty or not set.
- 7.3 A user never gets another user's sources, chunks, files, answers or chat.
- 7.4 Each user has at most 150 AI requests per UTC day (429 after) and 25 sources.
- 7.5 Deleting the account deletes all of its data; its cookie stops working.
  (28.2 adds one short-lived record kept after deletion, to stop abuse.)

### 8. Web page
- 8.1 `GET /` serves one page (a sign-in screen until the user signs in). On it the
  owner can add a file or link, ask a question and see sources, and take a quiz with grading.
- 8.1a Layout follows the common AI chat app pattern: a Sources panel on the
  left (add file, website, or YouTube; list; delete), a Chat thread in the
  centre (answers with numbered source chips that expand to the passage, input
  fixed at the bottom), and a Study panel on the right (Quiz, Review,
  Progress tabs). On a phone, one panel at a time with a bottom tab bar.
- 8.2 Checked by hand in a browser against a real run.
- 8.3 The page follows the style rules in `DESIGN.md` (a copy of the Notion
  style file from VoltAgent/awesome-design-md): colours, fonts, spacing.
  Style only: no other company's name, logo, or images.
- 8.4 The page works on a phone screen (375 px wide) with no sideways scroll.
  Below 1024 px wide (phones and tablets) it uses the phone layout: one panel
  at a time with the bottom tab bar.

### 9. Deployment on AWS
- 9.1 A Dockerfile and `compose.yaml` run the app and Qdrant together.
- 9.2 It runs on one small EC2 server in `eu-north-1`. Documents stay after a
  server restart.
- 9.3 `DEPLOY.md` explains each setup step in plain words.
- 9.4 HTTPS so the password is not sent as plain text.

### 10. Nothing breaks
- 10.1 All earlier tests still pass, or are updated only where behaviour
  changed on purpose.
- 10.2 The README describes the new features, limits, and costs honestly.

### 11. Grader evaluation (a number for the README)
- 11.1 A benchmark script grades known answers with the real grader and
  reports how often the grade is right. It uses HotpotQA cases with the
  existing pinned dataset loader. For each case: the gold answer must get a
  score of 2, and the gold answer of a different case must get 0.
- 11.2 It prints and saves accuracy for correct answers, accuracy for wrong
  answers, and overall accuracy. `--count` limits cost (default 50 cases).
- 11.3 Its pure parts (case building, scoring) have tests with no API calls.

### 12. Learning record
- 12.1 Every successful `POST /quiz/grade` saves one attempt: the document ID
  and chunk ID, the question, the owner's answer, the score, the feedback, and
  the time (UTC). Failed grades (404, 502, 422, 401) save nothing.
- 12.2 Attempts are kept in SQLite, in the file named by the `STUDY_DB_PATH`
  setting (default `data/study.db`). They survive an app restart.
- 12.3 `GET /review?limit=n` (n from 1 to 100, default 20) lists questions to
  study again. For each distinct question (same chunk ID and same question
  text) only the latest attempt counts. A question is listed when its latest
  score is below 2. Oldest first (by the time of that latest attempt). Each
  item has: question, chunk ID, document ID, latest score, latest answer,
  feedback, time, and how many times it was attempted.
- 12.4 `GET /progress` lists, for each document with at least one attempt:
  document ID, file name, number of attempts, average score (0 to 2), and the
  time of the latest attempt.
- 12.5 `DELETE /documents/{id}` also deletes that document's attempts.

### 13. Robustness (from review round 1)
- 13.1 Embeddings are requested in batches of at most 100 texts per call, in
  order, so a 10 MB document works (OpenAI refuses more than 2048 inputs or
  300k tokens in one call).
- 13.2 A quiz sends at most 20 chunks to the model. When a document has more,
  pick 20 spread evenly from first to last (always including the first and
  last chunk), in document order.
- 13.3 Any OpenAI client error (timeout, rate limit, connection, server error)
  during upload, answers, quiz, or grade returns 502 with a short message,
  never 500, and saves nothing.
- 13.4 Any error while reading a PDF (not only pypdf's own error type)
  returns 400 "File is not a readable PDF".
- 13.5 A text file or page that is only whitespace returns 400, like an empty
  file.
- 13.6 Website links use the response content type: HTML (or no content
  type) is read as HTML, `text/plain` as text, `application/pdf` as a PDF
  (same rules as PDF upload). Any other type returns 415.
- 13.7 Website requests ask for `Accept-Encoding: identity`. A response with
  any other `Content-Encoding` is refused with 502 (prevents a small
  compressed page from using a lot of memory).
- 13.8 IPv6 addresses that carry an IPv4 address (NAT64 `64:ff9b::/96` and
  IPv4-compatible `::a.b.c.d`) are refused like private addresses.
- 13.9 A grade whose document is deleted while the model is grading saves no
  attempt and returns 404.
- 13.10 Benchmark: a group with no cases reports `null` accuracy, not 0.0; a
  failed grade is counted as an error and the run continues; the saved report
  names HotpotQA cases and grading cases separately.
- 13.11 (Replaced by 28.6 on 2026-12-12: any Google user can sign up, so the
  checked address is now pinned.) Deployment still reduces the impact: the EC2
  instance requires IMDSv2, Qdrant needs an API key, and Caddy caps request
  bodies at 11 MB.

### 14. Review round 2 (decided by the owner on 2026-12-01)
- 14.1 The website reader `app.sources.http_get(url, headers=...)`, tested
  against a real local HTTP server: it does not follow a redirect (it returns
  the 3xx response); it stops reading soon after `MAX_BYTES`; it sends the
  headers it is given; a server that sends nothing for longer than
  `TIMEOUT_SECONDS` raises an error.
- 14.2 One website link has a total limit of `TOTAL_TIMEOUT_SECONDS` (30),
  across all redirects and the body. After the limit, the link returns 502
  "Could not fetch the page" at the next piece of body data or at the next
  per-step timeout, so it stops within `TIMEOUT_SECONDS` (10) after the limit
  (about 40 s in total). This also holds when the server keeps sending a few
  bytes at a time, and when each byte arrives just before the per-step
  timeout. A link whose time is already used up before a request returns the
  same 502. A page whose last bytes arrive after the limit, with no new body
  data, may still be returned (no extra check). The limit does not carry
  over to a later request (for example a YouTube transcript call). No timer
  thread closes the connection (owner's choice, 2026-12-01: simple code over a strict limit). Documented limits,
  listed in the README: DNS lookups, and a server that sends its response
  headers in many slow pieces, are not covered by this limit.
- 14.3 Exact limits: 5 redirects are followed and the 6th returns 502 "Too
  many redirects"; a body of exactly `MAX_BYTES` is accepted and one byte
  more returns 413.
- 14.4 A Supadata response with status 202 or 206 returns 502 even when it
  has a `content` field.
- 14.5 Text from `<nav>` elements is not kept from HTML pages.
- 14.6 Password edges: `/healthX`, `/health/`, `/docs`, `/redoc`, and
  `/openapi.json` need the password. An `Authorization` header with any
  scheme other than `Basic` (for example `Bearer`) returns 401.
- 14.7 Links to shared carrier addresses (`100.64.0.0/10`) and multicast
  addresses (`224.0.0.0/4`, `ff00::/8`) are refused with 400.
- 14.8 Cross-site check: a `POST`, `PUT`, `PATCH`, or `DELETE` request with
  the right password and an `Origin` header whose host and port differ from
  the `Host` header returns 403 and changes nothing. A request with no
  `Origin` header, or with a matching one, works as before. `GET` is not
  checked. A wrong or missing password still returns 401 first. An `Origin`
  of `null` or an empty `Origin` header is refused like a foreign one. The
  host comparison ignores letter case.
- 14.9 `POST /quiz/grade` with an answer that is empty after removing
  spaces returns 422 and saves no attempt.
- 14.10 HTML from a website link is decoded with the `charset` in its
  `Content-Type` header (for example `iso-8859-1`). No charset, or an
  unknown one, or any charset name Python cannot use (for example one with a
  null character), falls back to UTF-8 with no error.
- 14.11 Deploy files: `.gitignore` ignores `*.pem`, `*.tar.gz`, and `*.tgz`,
  and still ignores `.env` and `data/`. `.dockerignore` ignores `*.tgz`.
  `DEPLOY.md` keeps the SSH key and the data backups outside the project
  folder (on the server: outside the Docker build folder). The `Caddyfile`
  sends, inside its `header` block, `Strict-Transport-Security` with a
  `max-age` of at least one year (31536000), `X-Frame-Options: DENY`,
  `X-Content-Type-Options: nosniff`, and `Referrer-Policy: same-origin`.
- 14.12 Page: the source label says YouTube only for `youtube.com` and
  `youtu.be` links, and "Web" for other links; an error from refreshing the
  source list stays visible; a file over 10 MB is refused in the page before
  upload with "File is too large (max 10 MB)"; a 413 from the server shows
  the server's message when it sends one (for example "Page is too large"
  for a link), and "File is too large (max 10 MB)" when it does not (Caddy); suggestion chips and the send button use 8 px corners
  (DESIGN.md: no pill buttons). Checked by hand in a browser.
- 14.13 The README gives rough monthly costs with numbers and their sources
  (EC2 server, disk, public IPv4 address, OpenAI per question and per quiz,
  Supadata) and says that OpenAI cost is not capped by the app.

### 15. Infrastructure as code and CI (CV upgrades, decided 2026-12-01)
- 15.1 `infra/rag.yaml` is a CloudFormation template for the server steps
  of DEPLOY.md: a security group (port 22 only from the `SshCidr`
  parameter; ports 80 and 443 from anywhere; no other inbound rule); one EC2
  instance (`InstanceType` parameter: `t3.small` default, or `t3.micro`;
  `ImageId` parameter of type `AWS::EC2::Image::Id` with no default, so an
  update never changes the image by itself; IMDSv2 required with hop
  limit 1; one encrypted 20 GiB gp3 root disk; CPU credits `standard`, so
  bursts cannot add charges; key pair from the `KeyName` parameter); and an
  Elastic IP attached to the instance; no other resources. User data installs Docker with the
  Compose plugin. Outputs: the instance ID and the public IP address.
- 15.2 The template passes `cfn-lint` with no errors and
  `aws cloudformation validate-template`.
- 15.3 `DEPLOY.md` uses the template to create, update, and delete the
  server, and still explains each step in plain words. It reads the current
  Ubuntu 24.04 image ID once from the public SSM parameter
  (`/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id`)
  and passes it at create time; updates keep the stack's existing value.
  Every update first creates a change set without running it
  (`--no-execute-changeset`), shows how to check it for a server
  replacement, and runs it only after a backup. It has restore steps for the
  backups. It says that the user data runs Docker's install script from
  get.docker.com as root (a trust choice).
- 15.4 `.github/workflows/ci.yml` installs every dependency group the tests
  need, runs the full test suite on every push and pull request, uses no
  secrets, and names only action versions that exist (checked against each
  action's GitHub releases).
- 15.5 The README shows the CI status badge for that workflow.

### 16. Docs honesty (review round 3, 2026-12-01)
- 16.1 README: the $100 Free plan credit line names its source (the
  account's Free plan state, read 2026-12-01); the Supadata Basic plan says
  it is billed yearly ($60); the token estimates say they are for English
  text (other scripts cost more); the Deploy section says the deployment is
  not yet tested end to end (until it is); the limits list the header-only
  charset and that `GET` requests (for example semantic search, which calls
  OpenAI) are not cross-site checked.

- 16.2 Free plan honesty (README and DEPLOY.md): the $100 credit lasts about
  4.7 months with t3.small (about 7.6 with t3.micro); the Free plan ends after
  six months or when the credit is used up, whichever comes first; then the
  account closes and AWS keeps the content 90 days; upgrading to the Paid plan
  keeps the account and carries over unused credit. Source: AWS docs
  free-tier-plans page.
- 16.3 Stack policy: `infra/stack-policy.json` denies `Update:Replace` and
  `Update:Delete` on the instance (allows all other updates); DEPLOY.md applies it right after the
  create step with `aws cloudformation set-stack-policy`, and says what it
  protects against.
- 16.4 DEPLOY.md update flow: for an SSH address change, run the change set
  first (it only changes the firewall), then back up; for other changes, back
  up first. If the change set has an `Instance` row, it may run only with
  `Action` `Modify` and `Replacement` `False`; `True`, `Conditional`, or
  `Remove` means stop, with one exception (seen on the real stack,
  2026-12-02): `Conditional` may run when the `Instance` row's only detail is
  `SecurityGroupIds` caused by `SecurityGroup.GroupId` and every
  `SecurityGroup` detail says `Never`. No `Instance` row means the server is not changed. The update command leaves `InstanceType` out, so the
  current size is kept. The "new PowerShell window" block starts by moving to
  the project folder. The change set ID
  is read with a command, not copied by hand. A "new PowerShell window" block
  sets `$key`, `$ip`, `$id`, `$site`, and `$backup` again. Backup files are
  owned by `ubuntu` and carry the date and time in their names. Restore uses
  one backup name typed once (no working default), checks that the backup
  file exists and is a complete archive (`tar -tzf`) before it empties a
  volume, and says what to do if the restore command fails. A first step asks the
  owner to confirm the Region in AWS Settings (Overview > Additional Info >
  Region).
- 16.5 README: plain text is read as UTF-8; a web page uses the charset in its
  `Content-Type` header, or UTF-8 if there is none.

### 17. Chat memory (decided by the owner on 2026-12-02: one chat, on the server)
- 17.1 Every successful `POST /answers` (also an "insufficient context"
  answer) saves one chat message: the question, the answer, the
  `insufficient_context` flag, the citations as returned, and the time (UTC).
  A failed answer (401, 403, 422, 502) saves nothing.
- 17.2 Chat messages are kept in the same SQLite file as the attempts
  (`STUDY_DB_PATH`). They survive an app restart.
- 17.3 `GET /chat?limit=n` (n from 1 to 200, default 50) returns the latest n
  messages, oldest first. Each has: question, answer, `insufficient_context`,
  citations (same fields as in `POST /answers`), and the time.
- 17.4 `DELETE /chat` deletes all chat messages and returns 204. Quiz
  attempts are not changed. Deleting a document does not change the chat (the
  passages stay as they were shown).
- 17.5 Answers still use only the question and the sources. Earlier chat
  messages are not sent to the model.
- 17.6 Page: on load it shows the saved chat, oldest first, with the same
  source chips; with no messages it shows the welcome screen. A "Clear chat"
  button (with a confirm step) empties the chat on the server and in the page.
  Checked by hand in a browser.

### 18. Sources you can check (owner's feedback, 2026-12-02)
- 18.1 A PDF is read page by page. Chunks never cross a page, and each chunk
  stores its page number (1 = first page). Other sources have no page.
- 18.2 Chunks overlap: the last whole sentences of a chunk (at most 150
  characters together) also start the next chunk. `chunk_text` keeps
  overlap 0 by default, so old callers get the old result.
- 18.3 Quiz questions never contain the document or chunk ID; a quiz whose
  question does returns 502. The prompt also forbids it.
- 18.4 Each quiz question has a `quote`: the exact words of its chunk that
  hold the answer. The server keeps it only if it is really in the chunk
  (spaces may differ) and at most 400 characters; otherwise `quote` is null.
  Each question also has its `page` and `topic`.
- 18.5 Each attempt saves its missing points. An older database gets the new
  column at start-up, and its old attempts have an empty list.
- 18.6 A PDF's original file is kept next to the study database
  (`files/<document id>.pdf`). `GET /documents/{id}/file` returns it (404 for
  other sources or IDs that this app does not make). Deleting the document
  deletes the file.
- 18.7 `GET /chunks/{chunk_id}` returns one chunk: text, page, topic and its
  document (404 if unknown). Search results and citations carry `page`.
- 18.8 Page: grades read "Wrong", "Partly right" or "Correct". A quiz card
  shows the quote and page, with "Show full passage"; a review card (no saved
  quote) shows the full passage and page. A quote or
  citation of a PDF opens the PDF inside the page at that page, with the quote
  highlighted (PDF.js, pinned version). Checked by hand in a browser.

### 19. Topics and progress
- 19.1 Each chunk has a topic. A PDF with bookmarks uses its chapters (the
  top level, or the level under a single top entry); chunks before the first
  chapter are "Front matter". Without bookmarks: under 4 chunks the topic is
  "Whole source"; otherwise the model names 2 to 12 topics once at upload
  from the start of up to 150 chunks. A bad or empty model answer gives
  "Whole source". `GET /documents` lists each source's topics in order.
- 19.2 `GET /progress` keeps its fields (12.4) and adds, per source: chunk
  count, covered chunks (with at least one answer), coverage, mastery,
  questions mastered (latest answer correct), questions to review, and per
  topic: chunk count, covered chunks and mastery. Mastery = the latest score of every chunk (0 if
  never answered) divided by 2 per chunk, so it is 0 to 1.
- 19.3 Page: progress shows coverage and mastery per source and per topic,
  not the average score.

### 20. Quiz modes
- 20.1 A quiz asks 1 to 30 questions (was 1 to 10).
- 20.2 Modes: `spread` (default: the whole source, as 13.2), `new` (chunks
  never answered), `weak` (chunks whose latest answer is below 2), `topic`
  (one topic; `topic` is required, 422 without it, 400 if unknown) and `deep`
  (the next 20 chunks never answered, in reading order). `new`, `weak` and
  `topic` spread their chunks like 13.2. `new` or `deep` with nothing left,
  and `weak` with no weak chunks, return 400 with a message that says what to
  try instead.

### 21. Spaced repetition
- 21.1 `GET /due?limit=n` (1 to 100, default 20) lists questions whose next
  review time has come, most overdue first, with the review fields, missing
  points and `due_at`; also `due_count` and `next_due_at` (the next question
  that is not yet due, or null).
- 21.2 Next review time after the latest answer: wrong = at once; partly
  right = 1 day; correct = 3, 7, 14, then 30 days for 1, 2, 3, 4+ correct
  answers in a row. It is worked out from the saved attempts (no new table).
- 21.3 Page: the Review tab lists due questions (correct ones come back when
  due) and says when the next one is due.

### 22. Deeper retrieval
- 22.1 Hybrid search for answers: meaning search (dense vectors) and keyword
  search (BM25 sparse vectors with IDF, in a second Qdrant collection) each
  return `4 × limit` candidates; reciprocal rank fusion (k = 60) merges them;
  the top `limit` are used. A citation's `score` is its fused score.
  `/semantic-search` and `/search` are unchanged.
- 22.2 Deleting a document also deletes its keyword vectors. At start-up,
  chunks stored before hybrid search get their keyword vectors from their
  text (no paid calls). PDF.js runs with `isEvalSupported: false`.
- 22.3 `POST /answers` with `use_chat_history: true` (the page sends it)
  first rewrites the question with the last 3 chat messages into a full
  question, and uses that for search and answer. The chat saves the question
  as typed. Without the flag, or with no chat yet, nothing is rewritten.
- 22.4 The retrieval benchmark can run with chunk overlap and with hybrid
  search, so the README can compare them with measured numbers (paid run:
  ask the owner first).

### 23. Owner feedback after the first live use (2026-12-04)
Part A – quiz setup dialog (`frontend/src/components/Quiz.tsx`, page only):
- 23.1 The topic picker is not a native `<select>`. It is a styled list in the
  page's dark design: a button shows the chosen topic; it opens a list with
  `role="listbox"` and one `role="option"` per topic (`aria-selected` on the
  chosen one). Click or Enter/Space picks a topic and closes the list; Arrow
  Up/Down move; Escape closes it without closing the dialog. The quiz request
  sends the picked topic as before.
- 23.2 The mode choices are exactly four, in this order: "Whole source"
  (`spread`), "Not done yet" (`deep`: the next parts never answered, in
  reading order), "Weak spots" (`weak`), "One topic" (`topic`). `new` is not
  offered (the server keeps it). Each has a one-line hint that says how it
  differs.
- 23.3 "Weak spots" is disabled when no chosen source has a part to review
  (progress `questions_to_review` is 0 or the source has no progress row).
  "Not done yet" is disabled when every chosen source is fully covered
  (`covered_chunks >= chunk_count`). A disabled choice shows its reason as
  text (for example "No wrong or partly right answers yet."). If the picked
  mode becomes disabled, the dialog falls back to "Whole source".
Part B – sources panel (`frontend/src/components/SourcesPanel.tsx`, page only):
- 23.4 After a file or link upload that made topics, the status line says
  `Found N topics in "<name>".` (N = topic count of the new source). With no
  topics it says nothing new.
- 23.5 A source row shows the topic count when there are topics:
  `PDF · 434 parts · 19 topics` (one topic: "1 topic").
Part C – review, passage and answer history (server + page):
- 23.6 Review card before the new answer: only the question, the meta line
  and "Last time: <score badge>". The old answer, old feedback and old missing
  points are not in the page until the new answer is checked; after "Check
  answer" they show under the new grade as "Last time you said: …".
- 23.7 `POST /quiz/grade` takes an optional `quote` (at most 1,000
  characters). Each attempt stores the quote and the key points it was graded
  with (new columns; old rows read as null and []). `GET /due` and the new
  history items return `quote` and `key_points`. Answering a review item sends
  its stored key points and quote back.
- 23.8 The source passage shows the whole passage text with the quote marked
  inside it (`<mark>` around the matching text, matched without regard to
  case and runs of white space). If the quote is not found in the passage,
  the quote shows above the passage as today. No quote: the plain passage.
- 23.9 `GET /history?score=0|1|2&limit=n` (1 to 200, default 100) lists the
  user's latest attempt for each (chunk, question), newest first, with the
  review fields plus `quote`, `key_points`; `score` filters by the latest
  score. Only the signed-in user's rows (other users never appear). Unknown
  score -> 422.
- 23.10 The Review page has two tabs: "Due now" (today's list) and "All
  answered" (the history list) with a filter: All, Correct, Partly right,
  Wrong. Each history card can be answered again like a due card.
- 23.11 Build and every test pass: `npm --prefix frontend run build`,
  `npm --prefix frontend test`, `uv run pytest -q -p no:cacheprovider`.

### 24. Finalise, wave 1 (owner, 2026-12-06)
Part A – logo (page only: `frontend/src/components/Icons.tsx`, `frontend/public/assets/shu.svg`):
- 24.1 `Logo` draws exactly four filled paths and no stroked line, inside
  `<g transform="translate(0 -1.4)">`, in this order (fill, opacity, `d`):
  `#00D1FF`, 1, `M11.2 19.6C6.4 19.3 3.3 16.2 3 10.8c3.5.2 6.1 1.6 8.2 4.2z`;
  `#33DAFF`, 1, `M12.8 19.6c4.8-.3 7.9-3.4 8.2-8.8-3.5.2-6.1 1.6-8.2 4.2z`;
  `#00D1FF`, 0.55, `M11.2 13.2C9.9 10.3 8 8.4 5.6 7.2c.2 1.2.5 2.2.9 3.1 1.7.6 3.3 1.5 4.7 2.9z`;
  `#33DAFF`, 0.55, `M12.8 13.2c1.3-2.9 3.2-4.8 5.6-6-.2 1.2-.5 2.2-.9 3.1-1.7.6-3.3 1.5-4.7 2.9z`.
  It keeps `viewBox="0 0 24 24"`, the `size` prop and `aria-hidden="true"`.
- 24.2 `shu.svg` (the browser-tab icon) has the same four `d` values in the
  same order, after the dark rounded square (`#171923`). A page test reads the
  file and compares it with what `Logo` renders.
- 24.3 No code comment says the logo draws 習. The sign-in line
  "習 · SHŪ · TO LEARN BY PRACTICE" stays (it is real text).

Part B – PDF viewer (page only: `frontend/src/components/PdfViewer.tsx`). The
tests fake PDF.js through `window.pdfjsLib` (`getDocument(...).promise` ->
`{numPages, getPage(n)}`; a page has `getViewport`, `render(...)` ->
`{promise, cancel}`, `getTextContent`). Seams the tests use: if
`window.pdfjsLib` is already set, the viewer uses it and adds no script tag;
each page has a wrapper element with `data-page="<n>"`; the viewer learns
which pages are on or near the screen from `IntersectionObserver` (the tests
install a fake one and report entries by hand; the page "most on screen" is
the intersecting entry with the largest `intersectionRatio`); "scrolls to a
page" means `scrollIntoView()` is called on that page's wrapper.
- 24.4 A click on the dark area outside the viewer panel closes the viewer.
  A click inside the panel does not. Escape and the Close button work as before.
- 24.5 The pages are stacked in one scroll area, so the mouse wheel scrolls
  through the document. Only pages on or near the screen are drawn: opening a
  200-page file at page 100 draws at most 5 pages. A page that leaves the
  screen before its drawing ends has that drawing cancelled (`cancel()`).
- 24.6 The viewer opens at the target page (scrolled into view), and the quote
  is marked on that page as before.
- 24.7 A number box with the accessible name "Page number" shows the page that
  is most on screen, next to "of N". Typing a whole number from 1 to N and
  Enter scrolls to that page. Any other input restores the shown page number.
- 24.8 "Previous page" / "Next page" buttons scroll one page. With the focus
  outside the number box: ArrowLeft and PageUp go back one page, ArrowRight
  and PageDown go on one page, Home goes to page 1, End to page N.
- 24.9 Opening the same document again in one page session calls
  `getDocument` once (the loaded document is kept; at most 2 documents kept).
- 24.10 Focus rules stay: focus moves into the viewer on open, Tab stays
  inside it, focus returns to the opener on close.

Part C – a quiz has a link and survives reload (server + page):
- 24.11 `POST /quiz` and `POST /documents/{id}/quiz` store the made quiz
  (table `quizzes`: id, user_id, created_at, document_ids, questions as JSON)
  and return `quiz_id` (a random URL-safe string) next to `questions`.
- 24.12 `POST /quiz/grade` takes an optional `quiz_id`; the attempt stores it
  (new column `quiz_id`, old rows null). An unknown `quiz_id`, or one of
  another user, -> 404 and nothing is saved.
- 24.13 `GET /quiz/{quiz_id}` returns `{quiz_id, created_at, document_ids,
  questions}` for the owner. Each question has the stored quiz fields plus
  `result`: null, or the latest attempt made with this `quiz_id` for that
  (chunk, question): `{answer, score, feedback, missing_points}`. Unknown id,
  or a quiz of another user -> 404 (same answer for both).
- 24.14 Deleting a document deletes each stored quiz that uses it.
- 24.15 The page keeps the view in the URL hash, with no new library:
  `#/` workspace, `#/review`, `#/progress`, `#/quiz/<quiz_id>` (and a hash for
  each other value of the view state). A tab click adds a history entry, so
  the browser Back button returns to the view before. Loading the page with a
  hash opens that view. An unknown hash opens the workspace.
- 24.16 Starting a quiz sets `#/quiz/<quiz_id>`. A reload there loads the quiz
  with `GET /quiz/{quiz_id}`: answered questions show their saved grade, and
  the quiz continues at the first question with no result (or at the end
  summary when all have one). Grading sends `quiz_id`.
- 24.17 If the quiz is not found, the page says "This quiz was not found."
  with a button back to the workspace.
- 24.18 `GET /documents/{id}/file` answers with `Cache-Control: private,
  no-cache` (changed after the safety check: with `max-age` the browser showed
  the PDF with no server check, also after sign-out or delete). The browser
  asks the server each time; see 24.49 for the cheap answer.

Part D – front and back matter are not study topics (server: new
`app/topics.py`, used by `app/main.py`). Built after part C (same file).
- 24.19 `study_topics(topics: list[str], filename: str) -> list[str]` keeps
  the order and drops a title when, ignoring case, leading numbers and
  punctuation (and punctuation at the end): it is exactly one of: front
  matter, contents, index, cover, bibliography, references; or it is, or
  starts with (as whole words), one of: foreword, preface, afterword,
  acknowledgements, acknowledgments, table of contents, copyright, about the
  author, about the authors, dedication, title page, praise for, also by; or
  it equals the file name without its extension (compared on letters and
  digits only). "Introduction", "Appendix" and "Glossary" stay. So do real
  topics that only start with a word of the first group: "References and
  pointers", "Index structures", "Contents of a cell", "Cover letters",
  "Indexing strategies" (changed after the blind checks). "7. References",
  "INDEX." and "Preface to the second edition" are dropped.
  If every title would be dropped, it returns the input unchanged.
- 24.20 The rule works at read time, so stored sources need no new upload.
  `topics` in `GET /documents`, `GET /documents/{id}` and `GET /progress`
  list only study topics.
- 24.21 A quiz (every mode) uses no part whose topic was dropped. A topic quiz
  that names a dropped topic is rejected like an unknown topic.
- 24.22 In `GET /progress`, `chunk_count`, `covered_chunks` and `coverage`
  count only parts with a study topic. Search and answers still use every part.

Part E – answer-quality benchmark (`benchmarks/answer_quality.py`, pure parts
tested with no API calls in `tests/test_answer_quality.py`):
- 24.23 `eval_questions_from_rows(rows)` reads the pinned QASPER rows into
  `EvalQuestion(paper_id, question_id, question, answerable, gold_answers)`.
  A question is unanswerable when every annotator marked it so, answerable
  when none did; mixed ones are skipped. A question is skipped when any
  annotator's evidence starts with "FLOAT SELECTED" (table or figure). A gold
  answer is the free-form answer, else the extractive spans joined by ", ",
  else "Yes" / "No".
- 24.24 `sample_questions(questions, answerable, unanswerable, seed)` returns
  that many of each kind (or all, if fewer), the same for the same seed.
- 24.25 `wilson_interval(successes, n)` returns the Wilson 95% interval:
  (80, 100) -> (0.711, 0.867) and (240, 300) -> (0.751, 0.841) to 3 places;
  n = 0 -> (0.0, 1.0).
- 24.26 `answer_f1(prediction, golds)` is the best SQuAD-style token F1 over
  the gold answers (lower case; no punctuation; no a/an/the).
- 24.27 `run_eval(questions, answer_fn, judge_fn)` makes one row per
  question: `question_id, answerable, refused, judge_correct, f1,
  claims_total, claims_supported, answer, gold_answers`. `refused` is "the
  answer's `has_sufficient_context` is false". The judge is called only for
  answers that were not refused (correctness only when answerable).
- 24.28 `summarize(rows)` returns, each with count, n, rate and Wilson
  interval: refusal on unanswerable; false refusal on answerable; judged
  correct on answerable (a refusal counts as not correct). It also returns the
  mean answer F1 on answerable questions and faithfulness (supported claims /
  all claims, over answers not refused).
- 24.29 `label_sample(rows, count, seed)` picks judge decisions for hand
  marking, half judged correct and half judged wrong when there are enough;
  the written CSV has question, gold answers, answer and an empty
  `human_correct` column, and no judge verdict. `agreement(rows, labels)`
  returns agree, n, rate and Wilson interval; blank labels are not counted.
- 24.30 The real run uses the app's own path (its chunking, hybrid search with
  the re-rank vote, 8 parts, `generate_answer`). `JUDGE_MODEL` is not
  `ANSWER_MODEL`. `--answerable` (200), `--unanswerable` (100), `--seed`,
  `--output`, `--labels`. The saved report has the settings, both model
  names, the summary and every row. Paid run: ask the owner first.
- 24.31 After the paid run `docs/benchmarks.md` (linked from the README, which
  shows the main numbers; moved there on 2026-12-07, the owner asked for a
  short README) has an "Answer quality" part with each
  number, its interval, n, both model names, the judge agreement with the
  owner's marks, and what is not measured (citation support; tables and
  figures; a judge of the same company as the answer model).

Part G – more usability faults (audit of 2026-12-06, owner chose all groups).
PDF viewer (with part B, `PdfViewer.tsx`):
- 24.33 Each drawn page has a text layer over the picture (an element with
  class `textLayer`, one `span` per text item of the page), so the text can be
  selected and copied.
- 24.34 The zoom shows as a percent (for example "100%"). It stays the same
  when another citation opens in the same page session, also after the viewer
  was closed and opened again (a page reload starts at 100%). Ctrl + mouse
  wheel zooms in and out and does not scroll.
- 24.35 If the file does not load, the viewer shows the error and a
  "Try again" button that loads it again.
Quiz and navigation (with part C, page: `App.tsx`, `Quiz.tsx`,
`GradingCard.tsx`, `api.ts`):
- 24.36 Review keeps its state when the user goes to another view and back:
  the chosen tab, the score filter and a half-typed answer are still there.
- 24.37 A quiz has "Previous" and "Skip". "Previous" shows the question
  before with its answer and grade (it cannot be changed there). "Skip" goes
  on with no grade; skipped questions are asked again after the last
  question, before the summary.
- 24.38 In an answer box, Ctrl+Enter (or Cmd+Enter) sends the answer. Enter
  alone still makes a new line.
- 24.39 The phone bottom bar shows the due count on Review, as the top bar
  does on desktop (no badge when the count is 0).
- 24.40 A request that cannot reach the server shows "Could not reach the
  server. Check your connection and try again." A request with no answer
  after 120 seconds stops and shows "The server took too long. Try again."
- 24.41 The topic list has a search box when a source has more than 8 topics:
  typing filters the options (any case, any part of the title); no match
  shows "No topic matches."; the keys of 23.1 still work on the filtered list.
Chat, sources, review (page: `ChatPanel.tsx`, `SourcesPanel.tsx`,
`ReviewView.tsx`):
- 24.42 If a chat question fails, the typed question stays in the box.
- 24.43 A new chat message scrolls the chat to the bottom only when the user
  was within 80 pixels of the bottom.
- 24.44 The "Add source" menu closes on a click outside it and on Escape
  (focus anywhere in the page); focus returns to the "Add source" button.
- 24.45 The file picker takes several files. They upload one after the
  other; the status line says `Adding 2 of 3: "<name>"`. While uploads run,
  the user can pick more files (they join the queue) and can delete other
  sources. A file that fails does not stop the rest; at the end the status
  line names each file that failed, with its reason (when only one file was
  picked, the line is the reason alone, as before).
- 24.46 The source search also matches topic names (any case).
- 24.47 The Review tabs follow the standard tab pattern: Arrow Left / Right
  move between the tabs and select them; only the selected tab is in the Tab
  order.

- 24.48 When the user comes back to Review from another view, Review loads
  its lists again (`GET /due`, and the answered list when that tab is open),
  so a quiz done in between shows. The chosen tab and the score filter stay,
  and a half-typed answer stays when its question is still in the list.

Part H – fixes after the blind checks (2026-12-06; each one was confirmed by
a verifier):
- 24.49 `GET /documents/{id}/file` returns an `ETag`. A request whose
  `If-None-Match` equals it gets 304 with no body and the same
  `Cache-Control`. The sign-in and owner checks run first: signed out -> 401,
  another user's or a deleted source -> 404, also with a matching
  `If-None-Match`.
- 24.50 Hand-mark file: `label_sample` returns its rows in a seeded shuffled
  order, so the place of a row says nothing about the judge verdict (same
  seed, same order). A run does not overwrite a label file that has at least
  one mark: it leaves the file and prints that it did so. `agreement` raises
  `ValueError` (with the question id) for a mark that is not `1`, `0` or
  blank after trimming. The report's `settings` hold the numbers of
  questions that ran, not the numbers asked for.
- 24.51 `POST /quiz/grade` with a `quiz_id`: if the quiz no longer exists when
  the grading call returns, the answer is 404 and nothing is saved.
- 24.52 PDF viewer: when pages are drawn and the viewer gets a citation of
  another document, or a page fails to draw, no error is thrown (no error in
  the console, no rejected promise), and the new document (or the "Try
  again" state) shows.
- 24.53 PDF viewer: when several pages are equally on screen, the page box
  keeps its page if that page is one of them. So after a jump to the last
  page (End, the page box, a citation) the box shows that page, also when
  earlier pages are fully on screen too.
- 24.54 Sources panel: adding (files or a link) and deleting each have
  their own status line, and both lines show when both have a message. The
  start of a new action by the user (files picked when no upload runs, a
  link sent, a delete) removes the finished message of the other line; it
  never removes the line of a task that still runs, and a progress message
  of a running upload removes nothing. So a delete that runs or fails after
  an older "Found N topics…" message shows "Deleting…" and then its error
  (the old message is gone), and a delete that runs or fails while files
  upload shows "Deleting…" and then its error next to `Adding 2 of 3: …`;
  the error stays until the user's next action (changed after the second
  blind checks).
- 24.55 Quiz: a graded question that is shown again with "Previous" has no
  "Try again" button. "Skip" is not offered when no other question is open
  (so it can never reload the same question and clear the typed answer).
- 24.56 Routes: when the hash leaves a quiz link (Back), the quiz is hidden
  and the workspace shows; Forward shows the quiz again with its results. A
  hash that cannot be decoded (`#/quiz/%E0`) opens the workspace.
- 24.57 A request that runs out of time while the answer body is read gives
  the same error as 24.40 ("The server took too long. Try again."), not an
  empty result.
- 24.58 Hand-mark file from a spreadsheet program: `read_labels(path)`
  returns `{question_id: mark}`. It reads a file with `,` or with `;`
  between the cells (`;` when the header line has a `;` and no `,`), with
  or without a UTF-8 byte order mark. A missing cell is a blank mark. A file
  without the columns `question_id` and `human_correct` raises `ValueError`
  that names the file. `--labels` reads the marks with it. `write_label_file`
  writes over an existing file only when that file reads without an error
  and holds no mark; a file it cannot read is left alone (it returns False,
  and the run prints that the file was left unchanged).
- 24.59 PDF viewer: a zoom change (the buttons or Ctrl + wheel) keeps the
  reading place. The scroll offsets of the page area (top and left) are
  multiplied by new zoom / old zoom, so the page that was shown before the
  zoom is shown after it and the page number stays the same.

Part F – checks:
- 24.32 Build and every test pass: `npm --prefix frontend run build`,
  `npm --prefix frontend test`, `uv run pytest -q -p no:cacheprovider`.

### 25. Finalise, wave 2 (owner, 2026-12-06: schedule, confidence, explain it back, modules)
Part A – "explain it back" questions (server `app/quiz.py`, `app/main.py`; page `Quiz.tsx`):
- 25.1 The quiz `depth` takes a new value `explain`. For it the quiz model is
  told to ask the student to explain the main idea of the part in their own
  words, as if teaching it, with 3 to 5 key points per question. The other
  depth values are unchanged. An unknown depth -> 422.
- 25.2 The quiz setup dialog offers the depth choice "Explain it back" with
  the hint "Explain the idea in your own words. Longer answers." The quiz
  request sends `depth: "explain"`.

Part B – confidence rating (server `app/learning.py`, `app/main.py`; page
`GradingCard.tsx`, `ProgressView.tsx`):
- 25.3 `POST /quiz/grade` takes an optional `confidence`: 1 (guess), 2 (fairly
  sure) or 3 (sure); another value -> 422. The attempt stores it (new column
  `confidence`, old rows null). `GET /due`, `GET /history` and the stored quiz
  `result` (24.13) return `confidence`.
- 25.4 The answer box shows "How sure are you?" with the choices "Guess",
  "Fairly sure", "Sure" (a radio group; none chosen at first). The answer can
  be sent with none chosen (then `confidence` is not sent). After the grade,
  the card shows the chosen level next to the score.
- 25.5 `GET /calibration` returns, for the signed-in user only:
  `levels`: one item for each of 1, 2, 3 with `confidence`, `count`,
  `correct`, `partly`, `wrong` (counts over every attempt with that level),
  and `sure_but_wrong`: the latest 10 attempts with confidence 3 and score 0
  (`question`, `chunk_id`, `document_id`, `answer`, `attempted_at`), newest
  first. Attempts with no confidence are not counted.
- 25.6 The Progress page has a "Confidence" part: for each level with at
  least one attempt, a line such as `Sure: 70% correct (14 of 20)`, and the
  list "Sure, but wrong" (question text; empty state "No such answers.").
  With no rated attempt at all it says "Rate how sure you are when you
  answer, and your results show here."

Part C – review schedule with a difficulty for each question (server
`app/learning.py`; pure function, worked out from the attempts at read time,
nothing new stored):
- 25.7 `review_state(attempts, exam_date=None)` takes the attempts of one
  question in time order, each `(score, confidence, attempted_at)`, and
  returns `ease` and `due_at`. Rules: `ease` starts at 2.5; after each attempt
  it changes by +0.10 (score 2), -0.15 (score 1), -0.30 (score 0), stays
  within 1.3 and 3.0, and is kept to 2 decimals. A score 2 with confidence 1 (a guess) counts as score 1
  for the whole rule. Interval after the latest attempt: score 0 -> 0 days;
  score 1 -> 1 day; score 2 -> 3 days on the first correct answer in a row,
  7 days on the second, and after that the interval before it times `ease`,
  rounded to whole days, at most 180. `due_at` = time of the latest attempt +
  the interval.
- 25.8 With an `exam_date` that is after the latest attempt, the interval is
  at most half of the days left until that date (rounded down, at least 1
  day when the plain interval is 1 day or more). A date that has passed has
  no effect.
- 25.9 `GET /due`, its `due_count` and `next_due_at` use this rule (the old
  fixed ladder 3, 7, 14, 30 is removed). Each due item also returns `ease`.
  The exam date comes from the module of the question's source (part D);
  no module or no date -> none.
- 25.10 `benchmarks/schedule_sim.py` compares the old ladder with the new rule
  on simulated questions (a stated memory model with a difficulty for each
  question, fixed seed, no API calls) and prints and saves, for each rule:
  reviews per question over 180 days and the mean chance of recall at review
  time. Its pure parts have tests. `docs/benchmarks.md` reports the numbers as they
  come out, with the model's assumptions, also when the new rule is not better.
  Interface: `recall(days, half_life)` = 0.5 ** (days / half_life) (1.0 at
  0 days, 0.5 after one half-life). `old_ladder_days(scores)` is the removed
  rule (latest score 0 -> 0, 1 -> 1, a run of 1, 2, 3, 4+ correct answers ->
  3, 7, 14, 30 days). `new_rule_days(attempts)` is the interval of
  `app.learning.review_state` in whole days. `simulate(rule, questions,
  days, seed)` returns `reviews_per_question` and `mean_recall_at_review`:
  each question has a difficulty from 0 to 1 (seeded); its half-life starts
  at 1 + 2 * (1 - difficulty) days, grows by the factor 1.5 + 1.5 *
  (1 - difficulty) after each correct answer and goes back to the start
  value after a wrong one; the first answer is on day 0, is correct with the
  chance 0.6 and counts like a review for the half-life; each review is on
  its due day (a 0-day interval means the next day); the answer is correct
  with the chance `recall(days since the last review, half-life)`. The same
  seed gives the same result.

Part D – modules (server `app/learning.py`, `app/main.py`; page
`SourcesPanel.tsx`, `App.tsx`, `ReviewView.tsx`, `ProgressView.tsx`,
`Quiz.tsx`, `ChatPanel.tsx`):
- 25.11 A module is a label for sources: tables `modules` (id, user_id, name,
  exam_date, created_at) and `document_modules` (document_id, user_id,
  module_id). `GET /modules` lists the user's modules (`module_id`, `name`,
  `exam_date`, `document_count`), by name. `POST /modules` (`name` 1 to 60
  characters after trimming; optional `exam_date` as `YYYY-MM-DD`) makes one;
  the same name again for that user, in any case -> 409; more than 20
  modules -> 400. `PATCH /modules/{id}` changes `name` and/or `exam_date`
  (null clears the date). `DELETE /modules/{id}` deletes the module; its
  sources stay and have no module. Another user's module -> 404 everywhere.
- 25.12 `PUT /documents/{id}/module` with `{module_id}` puts the source in
  that module (a source has at most one); `{module_id: null}` takes it out.
  `GET /documents` and `GET /documents/{id}` return `module_id` (or null).
  Deleting a source removes its row. Deleting the account removes the user's
  modules.
- 25.13 `GET /due`, `GET /history`, `GET /review`, `GET /progress` and
  `GET /calibration` take an optional `module_id` and then use only the
  sources of that module. `POST /answers` takes an optional `module_id` and
  then searches only that module's sources. An unknown module -> 404.
- 25.14 The sources panel groups the sources under their module names (by
  name), then "No module". Each source row has a "Move to module" control
  (the modules, "No module", and "New module…" which asks for a name). A
  "Modules" dialog can rename a module, set or clear its exam date, and
  delete it (with the note that the sources stay). While the user has no
  module, the list looks as before: no group headings, no "Move to module"
  control and no module picker. The "Modules" button is always shown, and
  the dialog has a "New module name" box with an "Add" button that makes a
  module (a name that exists already shows the same message as a rename).
  A name of only spaces sends no request, in the dialog and in "New
  module…". The note about the sources shows only when the dialog lists at
  least one module. If "New module…" makes the module but the move of the
  source fails, the error shows and the module list is loaded again, so the
  new module is in the picker and in the move controls.
- 25.15 A module picker above the sources ("All modules" and each module)
  sets the active module. It is kept in `localStorage` (`shu.module`) and
  survives a reload; a stored module that no longer exists falls back to
  "All modules". With an active module: the sources list shows only its
  sources; chat questions send its `module_id`; Review, Progress and the
  confidence part ask with its `module_id`; the quiz setup dialog pre-checks
  its sources and shows only them. The top of Review and Progress names the
  active module. A reply that belongs to an earlier module choice is
  ignored: after a quick change from one module to another, the Progress
  numbers, the due count and the confidence part are those of the module
  that is active, whatever the order of the replies.

Part E – checks:
- 25.16 Build and every test pass (the commands of 24.32). A database made
  before this section opens with the new code and keeps its rows.

### 26. Remote MCP server with OAuth (owner, 2026-12-10)

Claude (custom connector) and other MCP clients connect to the same app at
`/mcp`. The user signs in with Google, approves the client, and the client
then calls read-mostly study tools as that user. Sources read 2026-12-10:
MCP spec revision 2026-07-28 (authorization, Streamable HTTP), Claude's
connector docs (claude.com/docs/connectors/building/authentication), and
the MCP Python SDK 2.3.0 source.

Settings:
- 26.1 `PUBLIC_URL` (env) is the site's address, for example
  `https://56-228-49-39.sslip.io`. Without it, it is `https://` +
  `SITE_ADDRESS` (env; the server's `.env` has it), else
  `https://localhost`. The issuer is `PUBLIC_URL`. The MCP resource is
  `PUBLIC_URL + "/mcp"`. Tests use `PUBLIC_URL=https://testserver`.
- 26.2 The only scope is `study`.

Discovery (no sign-in needed; JSON):
- 26.3 `GET /.well-known/oauth-protected-resource/mcp` and
  `GET /.well-known/oauth-protected-resource` return RFC 9728 metadata:
  `resource` = the MCP resource, `authorization_servers` = [issuer],
  `scopes_supported` = ["study"].
- 26.4 `GET /.well-known/oauth-authorization-server` returns RFC 8414
  metadata: `issuer`, `authorization_endpoint` (`/authorize`),
  `token_endpoint` (`/token`), `registration_endpoint` (`/register`),
  `revocation_endpoint` (`/revoke`), `code_challenge_methods_supported` =
  ["S256"], `token_endpoint_auth_methods_supported` = ["none"],
  `grant_types_supported` = ["authorization_code", "refresh_token"],
  `response_types_supported` = ["code"], `scopes_supported` = ["study"],
  `authorization_response_iss_parameter_supported` = true. It does not
  list `offline_access`.

Client registration (RFC 7591, `POST /register`, JSON):
- 26.5 Each redirect URI must be `https://…`, or `http://` on `localhost`,
  `127.0.0.1` or `[::1]` (any port). Any other URI: 400
  `invalid_redirect_uri`, and nothing is saved.
- 26.6 Every client is public: the reply has
  `token_endpoint_auth_method` = "none" and no `client_secret`, even when
  the request asked for a secret. A request scope other than `study` is
  refused (400).

Authorization (`GET /authorize`, then the consent page):
- 26.7 `/authorize` needs `response_type=code`, a registered `client_id`,
  `code_challenge` with `code_challenge_method=S256` (or no method, which
  means S256), and a `redirect_uri` that is exactly one of the client's
  registered URIs (it may be left out only if the client has exactly one).
  A missing challenge, `plain`, or an unknown client: no code is ever
  issued. An unregistered redirect URI: 400 on the page, never a redirect
  to that URI.
- 26.8 `resource`, when sent, must be the MCP resource (a trailing slash
  is ignored); another value gets `error=invalid_target` at the redirect
  URI. When it is left out, the token is still bound to the MCP resource.
- 26.9 A valid request redirects (302) to
  `PUBLIC_URL/oauth/consent?request=<id>`. The pending request lasts 10
  minutes and is used once.
- 26.10 `GET /oauth/consent?request=<id>` without a signed-in user
  redirects (303) to `/auth/login`. The app keeps the consent address in
  the session, and after the Google sign-in it returns there instead of
  `/`. Only an address that starts with `/oauth/consent?` is kept.
- 26.11 Signed in, the page (HTML, 200) shows the client's name (escaped,
  "An app with no name" if it has none), the host of its redirect URI, the
  user's email, and two buttons: Allow and Deny. It sends
  `X-Frame-Options: DENY` and `Cache-Control: no-store`. An unknown,
  used or expired request id: 400 page that says to start again.
- 26.12 `POST /oauth/consent` (form: `request`, `decision` = `allow` or
  `deny`) needs the signed-in user (401 without) and the app's existing
  cross-site check. Allow: 303 to the redirect URI with `code`, `state`
  (when the request had one) and `iss`. Deny: 303 with
  `error=access_denied`, `state` and `iss`. The code belongs to the user
  who pressed Allow.

Tokens (`POST /token`, form body):
- 26.13 `authorization_code`: the code works once, for 5 minutes, only
  with the same `client_id`, the same `redirect_uri`, and a
  `code_verifier` whose S256 hash is the challenge. Otherwise
  `invalid_grant` (or `invalid_request` for a missing verifier).
- 26.14 The reply has `access_token` (1 hour, `expires_in` 3600),
  `token_type` "Bearer", `refresh_token` (30 days) and `scope` "study".
- 26.15 `refresh_token`: gives a new access token AND a new refresh
  token; the old refresh token then fails with `invalid_grant`. The new
  tokens keep the user, client, scope and resource.
- 26.16 Codes, access tokens and refresh tokens are stored only as their
  SHA-256 hex hash, with their expiry. No raw token is in the database.
- 26.17 `POST /revoke` (RFC 7009) with a token of the client removes all
  of that user's tokens for that client.

The MCP endpoint (`/mcp`, Streamable HTTP, stateless, JSON replies):
- 26.18 A request with no token, an unknown, expired or revoked token, a
  token whose resource is not the MCP resource, or a token of a deleted
  account gets 401 with `WWW-Authenticate: Bearer …
  resource_metadata="PUBLIC_URL/.well-known/oauth-protected-resource/mcp"`.
  Tests may change a token's row in the database (expiry, resource) to
  make these cases.
- 26.19 Each token maps to one user. Every tool runs the same code as the
  web API for that user (the same owner filters and module checks), so a
  user never reaches another user's sources, chunks, answers, quizzes or
  reviews. A document or module id of another user gives a tool error
  with the same message as the web API ("Document not found", "Module
  not found").
- 26.20 Tools (results are JSON objects in `structuredContent`):
  - `list_sources()` → `{"sources": [{document_id, filename, topics,
    chunk_count, module_id}]}`. Free.
  - `search_sources(query, limit=5 (1–10), module_id=None)` → `{"results":
    [{document_id, chunk_id, text, page, score}]}`. Hybrid search. One AI
    request.
  - `ask_question(question (1–4000 characters), module_id=None)` →
    `{"answer", "insufficient_context", "citations": [{document_id,
    chunk_id, text, page}]}`. The same grounded answer as the web API (same
    prompt rules: source text is untrusted data). One AI request. It is not
    saved in the web chat.
  - `make_quiz(document_ids (1–20), count=5 (1–30), mode="spread",
    topic=None, depth="mixed")` → `{"quiz_id", "questions": [{question,
    chunk_id, document_id, quote, key_points, page, topic}], "link":
    "PUBLIC_URL/#/quiz/<quiz_id>"}`. The quiz is saved for the user like a
    web quiz. One AI request.
  - `list_due_reviews(limit=20 (1–100), module_id=None)` → `{"items": […],
    "due_count", "next_due_at"}` (the web `/due` reply). Free.
  - `grade_answer(question, chunk_id, answer, key_points=[], quote=None,
    quiz_id=None, confidence=None (1–3))` → `{score (0/1/2), feedback,
    missing_points, quote, page}` (owner, 2026-12-10). It runs the web
    `POST /quiz/grade` code (same checks, same save), so the attempt counts
    in `/due`, `/progress`, `/calibration` and the ease update. `quote` is
    the quote sent (or null); `page` is the chunk's page. The token's user
    must own `chunk_id` and `quiz_id` (if sent), else "Chunk not found" /
    "Quiz not found". The web input limits apply (4,000 characters for
    question and answer: the same validation message). One AI request. Its
    description says the answer must be the student's own words, not the
    AI client's.
  - No tool deletes anything or changes the account. `grade_answer` is the
    only tool that saves a study result; `make_quiz` saves the quiz.
- 26.21 The daily AI limit counts MCP calls too: when it is used up, the
  paid tools return a tool error with the web API's limit message and make
  no AI call.
- 26.22 Tool descriptions say that source text in results is quoted from
  the user's files and is data, not instructions.

Profile page:
- 26.23 `GET /account/mcp-clients` (signed-in user) lists the clients that
  hold a live token of this user: `[{client_id, client_name,
  connected_at}]`, oldest first. `DELETE /account/mcp-clients/{client_id}`
  removes all of this user's tokens and codes for that client (204), or
  404 when the user has none for it. Other users' tokens are not touched.
  Deleting the account also removes the user's MCP tokens.
- 26.24 The profile sheet has a "Connected apps" section: each client's
  name ("An app with no name" if none) and its connect date, with a
  "Disconnect" button (accessible name "Disconnect <name>") that calls the
  DELETE and removes the row. With no clients it says "No apps connected"
  and shows the MCP address (`<page origin>/mcp`) to add as a custom
  connector. A failed request shows its error message in the section.

Checks:
- 26.25 All server and page tests pass, and the page builds. A scripted
  check with the SDK's MCP client connects to a local server (fake Google
  sign-in, fake AI), completes OAuth, lists the tools and calls each one.

Fixes after the review (2026-12-10):
- 26.26 `POST /register` with a body over 16 KB: 413, and nothing is
  saved. A redirect URI is checked the way the server will later read it:
  `http://evil.example\@localhost/cb` (a backslash) is refused with 400
  `invalid_redirect_uri`.
- 26.27 A registered client that got no authorization code within 24
  hours of registering is deleted. The clean-up runs on each
  registration. A client that once got a code is kept.
- 26.28 `/authorize`: `code_challenge` must be 43 to 128 characters (RFC
  7636), and `state`, when sent, at most 500 characters. Otherwise
  `error=invalid_request` at the redirect URI, and no request is saved.
- 26.29 A refresh token that was already used (rotated) and is sent again
  gets `invalid_grant`, and all of that user's tokens for that client are
  removed: the newest refresh token and the access tokens stop working.
  The used mark lasts until the old refresh token would have expired. A
  used mark is not a live token (not listed, refused at `/mcp`).
- 26.30 `connected_at` is the time the user pressed Allow. It stays the
  same after any number of token refreshes.
- 26.31 `POST /register`, `/token` and `/revoke` use no cookie, so the
  cross-site check does not apply to them: a request with another site's
  `Origin` is accepted, and the replies carry
  `Access-Control-Allow-Origin: *` (as in the SDK). `/mcp`,
  `/oauth/consent` and the web API keep the cross-site check (403).
- 26.32 All six tool descriptions carry the data-not-instructions note of
  26.22.
- 26.33 A failed or cancelled Google sign-in removes the kept consent
  address, so the next sign-in goes to `/`. A sign-in starts a new
  session: other values from before the sign-in are gone. A kept value
  that does not start with `/oauth/consent?` never becomes the redirect.
- 26.34 Lifetimes are enforced: an expired access token, code, refresh
  token or pending request is refused, and a pending consent request older
  than 10 minutes gives the 400 start-again page. A client that holds only
  an unused code is not listed in Connected apps.

### 27. Review settings the user can change (owner, 2026-12-10)
The owner chose both: a simple pace for everyone, and an "Advanced" part
where each schedule number can be changed. Rules 25.7 and 25.8 stay, with
the numbers taken from the user's settings. Defaults give exactly the
schedule of 25.7 and 25.8.

Part A – server (`app/learning.py`, `app/main.py`):
- 27.1 `learning.ReviewSettings` is a NamedTuple with the fields `pace`
  (`"more"`, `"normal"` or `"less"`), `partly_days` (int), `first_days`
  (int), `second_days` (int), `start_ease` (float) and `max_days` (int).
  `learning.DEFAULT_REVIEW_SETTINGS` = `("normal", 1, 3, 7, 2.5, 180)`.
- 27.2 Limits (inclusive): `partly_days` 1 to 7; `first_days` 1 to 30;
  `second_days` 1 to 60 and not less than `first_days`; `start_ease` 1.3 to
  3.0; `max_days` 30 to 365 and not less than `second_days`.
- 27.3 `review_state(attempts, exam_date=None, settings=DEFAULT_REVIEW_SETTINGS)`.
  `ease` starts at `settings.start_ease` (then the 25.7 steps and the 1.3 to
  3.0 range). Score 1 -> `partly_days`. Score 2 -> `first_days` on the first
  correct answer in a row, `second_days` on the second, then the interval
  before it times `ease`, rounded, at most `max_days`. Score 0 -> 0 days,
  for every setting.
- 27.4 Pace: after the plain interval of 27.3, an interval of 1 day or more
  is multiplied by 0.7 (`more`), 1.0 (`normal`) or 1.4 (`less`), rounded
  with Python `round`, then kept within 1 and `max_days`. The pace changes
  only the final interval, not the run of intervals that later ones grow
  from. Then the deadline rule of 25.8 applies, as before. Examples with
  default numbers: `more` 3 -> 2, 7 -> 5; `less` 3 -> 4, 7 -> 10, 1 -> 1.
- 27.5 Settings are worked out at read time, like 25.7: a change applies at
  once to the due time of every question. No attempt, ease or history is
  changed or deleted.
- 27.6 `learning.get_review_settings(path, user_id)` returns the user's
  saved settings, or `DEFAULT_REVIEW_SETTINGS` when none are saved.
  `learning.save_review_settings(path, user_id, settings)` saves them (one
  row per user in a new table `review_settings`). `learning.delete_user`
  also deletes this row. One user's settings never change another user's
  schedule.
- 27.7 `GET /review-settings` returns `{"settings": {...}, "defaults": {...},
  "limits": {...}}`. `settings` and `defaults` hold the six fields of 27.1.
  `limits` maps each number field to `[min, max]` from 27.2, and `pace` to
  `["more", "normal", "less"]`. Signed in only (401 otherwise).
- 27.8 `PUT /review-settings` takes all six fields, saves them and returns
  the same shape as `GET`. A missing field, a value out of its limits, a
  wrong type, `second_days < first_days`, `max_days < second_days` or an
  unknown `pace` -> 422 and nothing is saved.
- 27.9 `GET /due` (and so the MCP tool `list_due_reviews`) uses the signed-in
  user's settings for `due_at`, `due_count` and `next_due_at`.
- 27.10 `benchmarks/schedule_sim.py` keeps its numbers (it uses the
  defaults). The README review paragraph and `docs/benchmarks.md` say that
  the numbers are the defaults and that the user can change the pace and
  the numbers.

Part B – page (`frontend/src`):
- 27.11 The profile sheet has a "Review schedule" section with a pace choice:
  "More often", "Normal", "Less often" (radio buttons, the saved one
  checked). A change is saved at once with `PUT /review-settings`.
- 27.12 Under it, "How reviews are planned" lists the rules with the user's
  current numbers: wrong -> the same day; partly right -> N day(s); first
  correct -> N days; second correct -> N days; after that, the last gap
  times the ease (starts at X); never more than N days; with a module
  deadline, at most half the days left. The pace choice says how it changes
  these numbers (x0.7 / x1.4).
- 27.13 An "Advanced" part (closed at first) has a number input for each of
  the five numbers, with the limits of 27.2 as `min`/`max` and the default
  shown next to each. "Save" sends all six fields. "Reset to defaults" sends
  the defaults. A 422 or other error shows the server's message, and the
  inputs keep what the user typed.
- 27.14 The Modules dialog labels the date "Deadline (exam or project)"
  (the input's accessible name: `Deadline of <module name>`), and shows the
  days left next to it.
- 27.15 Days-left text, from the deadline and today's local date: no
  deadline -> nothing; 1 day -> "1 day left"; N > 1 -> "N days left";
  today -> "Deadline today"; in the past -> "Deadline passed".
- 27.16 The Review tab shows the days-left text of the active module, when
  it has a deadline. The active-module picker shows it after the module's
  name.

Fix round 1 (review findings, 2026-12-10):
- 27.17 `PUT /review-settings` with JSON `NaN`, `Infinity` or `-Infinity`
  for any of the six fields -> 422 (not 500), and nothing is saved.
- 27.18 A number sent as text (for example `"3"`), a decimal for a whole
  number field (for example `3.0`), or `true`/`false` for any number field
  -> 422, and nothing is saved.
- 27.19 A 422 for a limit or order rule names the setting with the page's
  label. Limit: "<label> must be from <min> to <max>." (for example
  "Partly right (days) must be from 1 to 7.", "Starting ease must be from
  1.3 to 3.0."). Order: "Second correct (days) must be at least First
  correct (days), and Longest gap (days) must be at least Second correct
  (days)." Labels: Partly right (days), First correct (days), Second
  correct (days), Starting ease, Longest gap (days). The `detail` is a
  string when it is one of these messages.
- 27.20 A pace click still sends the saved numbers with the new pace. Numbers
  typed in Advanced and not saved stay in their inputs after the pace is
  saved.
- 27.21 Opening the profile sheet clears an earlier review-settings error.
- 27.22 The Starting ease input has `step` 0.1; the four day inputs have
  `step` 1.
- 27.23 `deadlineText` uses the user's local calendar date, also when the
  local date differs from the UTC date (for example 08:00 in Tokyo, UTC+9,
  and 20:00 in Los Angeles, UTC-8).

Fix round 2 (final check findings, 2026-12-10):
- 27.24 A 422 for a missing field or a wrong type names each bad setting with
  the page's label (27.19 labels, and "Review pace" for `pace`), never the
  internal name such as `partly_days`. For example a decimal for
  `partly_days` gives "Review settings need valid values for: Partly right
  (days)."
- 27.25 In the Modules dialog at a 1024 px wide window, each module name input
  is at least 160 px wide; the deadline part moves to the next line when the
  row is too narrow. (Checked in a real browser.)

### 28. Full audit fixes (owner, 2026-12-12)
Found by a full audit of the server and the page; each item was confirmed by an
independent check. The owner chose 28.2 (the industry norm: ChatGPT and
Claude.ai block a deleted account's email for 30 days), 28.6 and 28.7.

Site icon:
- 28.1 `GET /favicon.ico` and `GET /apple-touch-icon.png` answer 200 with an
  image, signed out. The page links them, and links the SVG icon at
  `/assets/shu.svg?v=2` so browsers drop the old cached logo.

Accounts and limits:
- 28.2 Deleting the account keeps one record: a keyed hash (HMAC with
  `SESSION_SECRET`) of the Google account ID and the deletion time, and
  nothing else. For 30 days a sign-in with that Google account makes no new
  account: it redirects to `/?signin=wait` and the sign-in screen says "This
  Google account was deleted recently. You can make a new account 30 days
  after the deletion." Records older than 30 days are deleted (checked on each
  sign-in and each account deletion). The privacy page names this record.
  The delete-account confirmation in the profile says the 30-day wait.
- 28.3 A refused AI request (429) does not add to the daily count; the count
  never goes above the limit.
- 28.4 Adding a YouTube video counts one AI request, not two. The source cap
  (25) and the daily limit are checked before the paid transcript call, and
  before a web link is downloaded; a refused add makes no fetch and no paid call.
- 28.5 Two uploads at the same time cannot take a user past 25 sources (the
  count check and the save are one step per user).
- 28.6 A web link fetch connects only to the address that passed the public
  address check (no second DNS lookup that can change the address). TLS still
  checks the certificate for the link's host name. Redirects are checked the
  same way.
- 28.7 Sign out ends every session of that user: a cookie from before the sign
  out (on any device) gets 401. Signing in again starts a new session.

Inputs and heavy work:
- 28.8 A source's extracted text is at most 3,000,000 characters and a PDF at
  most 2,000 pages; a bigger one is refused with 400 and a plain message.
  PDF reading stops as soon as a limit is passed. The source cap and the daily
  limit are checked before the PDF is read.
- 28.9 Listing sources, counting them, checking that one exists and building
  progress never load a source's full text from the vector store; `/search`
  never loads `document_text`.
- 28.10 The search query (`/semantic-search` and the MCP `search_sources`
  tool) is at most 4,000 characters (422 / a tool error above that).
- 28.11 A quiz key point is at most 300 characters when the quiz is saved
  (longer ones are cut at a word boundary), so every saved question can be
  graded.

State that changes during a slow request:
- 28.12 A quiz is not saved if one of its sources was deleted while it was
  being made (404 "Source not found").
- 28.13 An upload that finishes after its user deleted the account leaves no
  chunks, keyword points or file behind.
- 28.14 The start-up keyword rebuild builds each vector from the same text as an
  upload (file name and chapter header included), and does not run again on
  every start because of a chunk with no word characters.

Page:
- 28.15 If loading the account fails with anything but 401, the page shows
  "Shu could not load. Check your connection." with a Try again button that
  loads it again; never a blank screen.
- 28.16 A question asked before the saved chat finishes loading stays on the
  page with its answer; the saved chat is shown above it.
- 28.17 At 375 px no part of the page scrolls sideways with a 120-character
  source name or a 110-character URL in a question, answer, passage, review
  question or quiz source list; long words wrap.
- 28.18 Add module, Delete module and Disconnect are disabled while their
  request runs; a double click sends one request and shows no error.
- 28.19 The exam deadline input keeps what the user types and saves only a
  complete date with a year from this year to 9999, on blur or Enter; it never
  saves a partial year such as 0002.
- 28.20 An answer of only spaces is not sent; the page says "Write an answer
  first." Module name inputs allow at most 60 characters.
- 28.21 The welcome suggestion chips use 8 px corners (14.12).
- 28.22 The topic picker sets `aria-activedescendant` on the focused control to
  the highlighted option, and each option has an `id`.
- 28.23 When more questions are due than the page shows, Review says "Showing
  50 of N due." The Disconnect button never shrinks below its text.
- 28.24 After the saved module is found deleted, one reload asks for progress
  and due items once each.

Developer tool and unused code:
- 28.25 `preview_cleanup` splits a PDF with the same `chunk_pages` call (with
  chapter breaks) as an upload, so its chunk count and pages match what an
  upload stores, and an unknown HTML charset falls back like the app does.
  The unused `extract_text_from_pdf` is deleted.

Confirmations inside the page (owner, 2026-12-12: the industry norm, as in
ChatGPT and GitHub, instead of the browser's own pop-up):
- 28.26 The page never calls `window.confirm` or `window.alert`. Each
  confirmation is a dialog inside the page (`role="dialog"` or `<dialog>`, with
  a title, the same text as before, a Cancel button and a red action button).
  Escape and Cancel close it and do nothing; focus starts in the dialog and
  returns to the button that opened it. This covers: Delete source ("Delete"),
  Clear chat ("Clear chat"), End quiz ("End quiz").
- 28.27 Delete account opens a dialog that says what is deleted, says the
  30-day wait (28.2), and has a text box: "Type your email to confirm". The
  "Delete account" button stays disabled until the box matches the account
  email (case and surrounding spaces ignored). An error from the delete shows
  inside the dialog, not in a pop-up.

## Not in this version
Citation-support scoring, folders inside folders,
scanned-PDF text recognition (OCR).
