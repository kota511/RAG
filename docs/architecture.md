# Shu: how it works

## Pipeline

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
