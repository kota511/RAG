import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import uuid
from collections.abc import Collection, Mapping, Sequence
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple


class ReviewSettings(NamedTuple):
    pace: str
    partly_days: int
    first_days: int
    second_days: int
    start_ease: float
    max_days: int


DEFAULT_REVIEW_SETTINGS = ReviewSettings("normal", 1, 3, 7, 2.5, 180)
PACE_FACTORS = {"more": 0.7, "normal": 1.0, "less": 1.4}
# Inclusive [min, max] per number (SPEC 27.2); used to check input and sent to the page.
REVIEW_LIMITS = {
    "partly_days": [1, 7], "first_days": [1, 30], "second_days": [1, 60], "start_ease": [1.3, 3.0],
    "max_days": [30, 365],
}
# A deleted account's Google ID cannot make a new account for this long (SPEC 28.2).
DELETION_WAIT_SECONDS = 30 * 24 * 3600


def init_db(path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id TEXT NOT NULL,
                chunk_id TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                score INTEGER NOT NULL,
                feedback TEXT NOT NULL,
                attempted_at TEXT NOT NULL
            )"""
        )
        # Databases made before missing points were saved get the column here.
        columns = {row[1] for row in db.execute("PRAGMA table_info(attempts)")}
        if "missing_points" not in columns:
            db.execute("ALTER TABLE attempts ADD COLUMN missing_points TEXT NOT NULL DEFAULT '[]'")
        # Databases made before the quote and key points were saved get the columns here.
        if "quote" not in columns:
            db.execute("ALTER TABLE attempts ADD COLUMN quote TEXT")
        if "key_points" not in columns:
            db.execute("ALTER TABLE attempts ADD COLUMN key_points TEXT NOT NULL DEFAULT '[]'")
        db.execute(
            """CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                insufficient_context INTEGER NOT NULL,
                citations TEXT NOT NULL,
                asked_at TEXT NOT NULL
            )"""
        )
        # Rows saved before accounts existed have no user_id; nobody sees them
        # until `python -m app.claim_data` gives them to the owner.
        for table in ("attempts", "chat_messages"):
            if "user_id" not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
                db.execute(f"ALTER TABLE {table} ADD COLUMN user_id TEXT")
            db.execute(f"CREATE INDEX IF NOT EXISTS {table}_user ON {table} (user_id)")
        db.execute(
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                google_sub TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL,
                name TEXT,
                created_at TEXT NOT NULL
            )"""
        )
        # Accounts made before the profile view have no picture column.
        if "picture" not in {row[1] for row in db.execute("PRAGMA table_info(users)")}:
            db.execute("ALTER TABLE users ADD COLUMN picture TEXT")
        # Sign out adds 1, which ends every session cookie of the user (SPEC 28.7).
        if "session_version" not in {row[1] for row in db.execute("PRAGMA table_info(users)")}:
            db.execute("ALTER TABLE users ADD COLUMN session_version INTEGER NOT NULL DEFAULT 0")
        # A deleted account: only a keyed hash of its Google ID and the time (SPEC 28.2).
        db.execute(
            """CREATE TABLE IF NOT EXISTS deleted_accounts (
                google_sub_hash TEXT PRIMARY KEY,
                deleted_at REAL NOT NULL
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS quizzes (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                document_ids TEXT NOT NULL,
                questions TEXT NOT NULL
            )"""
        )
        # Attempts saved before quizzes had IDs keep a null quiz_id.
        if "quiz_id" not in {row[1] for row in db.execute("PRAGMA table_info(attempts)")}:
            db.execute("ALTER TABLE attempts ADD COLUMN quiz_id TEXT")
        # Attempts saved before the confidence rating keep a null confidence.
        if "confidence" not in {row[1] for row in db.execute("PRAGMA table_info(attempts)")}:
            db.execute("ALTER TABLE attempts ADD COLUMN confidence INTEGER")
        db.execute(
            """CREATE TABLE IF NOT EXISTS ai_usage (
                user_id TEXT NOT NULL,
                day TEXT NOT NULL,
                count INTEGER NOT NULL,
                PRIMARY KEY (user_id, day)
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS modules (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                exam_date TEXT,
                created_at TEXT NOT NULL
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS document_modules (
                document_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                module_id TEXT NOT NULL,
                PRIMARY KEY (user_id, document_id)
            )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS review_settings (
                user_id TEXT PRIMARY KEY,
                pace TEXT NOT NULL,
                partly_days INTEGER NOT NULL,
                first_days INTEGER NOT NULL,
                second_days INTEGER NOT NULL,
                start_ease REAL NOT NULL,
                max_days INTEGER NOT NULL
            )"""
        )
        # MCP OAuth (SPEC 26). Tokens, codes and consent request ids are kept only as their
        # SHA-256 hex hash. kind: request (user_id is null until Allow), code, access, refresh.
        db.execute(
            """CREATE TABLE IF NOT EXISTS mcp_tokens (
                token_hash TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                user_id TEXT,
                client_id TEXT NOT NULL,
                scopes TEXT NOT NULL,
                resource TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                details TEXT NOT NULL DEFAULT '{}'
            )"""
        )
        db.execute("CREATE INDEX IF NOT EXISTS mcp_tokens_user ON mcp_tokens (user_id, client_id)")
        db.execute(
            """CREATE TABLE IF NOT EXISTS mcp_clients (
                client_id TEXT PRIMARY KEY,
                client_info TEXT NOT NULL,
                created_at TEXT NOT NULL,
                got_code INTEGER NOT NULL DEFAULT 0
            )"""
        )


def query(path: str, sql: str, params: tuple = ()) -> list[dict]:
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params)]


def get_or_create_user(
    path: str, google_sub: str, email: str, name: str | None, picture: str | None = None
) -> str:
    """The user ID for a Google account; the first sign-in makes the account."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO users (id, google_sub, email, name, picture, created_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (google_sub) DO UPDATE SET"
            " email = excluded.email, name = excluded.name, picture = excluded.picture",
            (str(uuid.uuid4()), google_sub, email, name, picture, datetime.now(timezone.utc).isoformat()),
        )
        return db.execute("SELECT id FROM users WHERE google_sub = ?", (google_sub,)).fetchone()[0]


def get_user(path: str, user_id: str) -> dict | None:
    rows = query(path, "SELECT id, email, name, picture, created_at FROM users WHERE id = ?", (user_id,))
    return rows[0] if rows else None


def find_user_by_email(path: str, email: str) -> dict | None:
    rows = query(path, "SELECT id, email, name FROM users WHERE email = ?", (email,))
    return rows[0] if rows else None


def use_ai_request(path: str, user_id: str, daily_limit: int) -> bool:
    """Counts one AI request for today (UTC). False if the limit is used up; a refusal counts nothing."""
    if daily_limit <= 0:
        return False
    day = datetime.now(timezone.utc).date().isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        # One statement, so two requests at the same time cannot both take the last one.
        return db.execute(
            "INSERT INTO ai_usage (user_id, day, count) VALUES (?, ?, 1)"
            " ON CONFLICT (user_id, day) DO UPDATE SET count = count + 1 WHERE count < ?",
            (user_id, day, daily_limit),
        ).rowcount == 1


def ai_requests_today(path: str, user_id: str) -> int:
    day = datetime.now(timezone.utc).date().isoformat()
    rows = query(path, "SELECT count FROM ai_usage WHERE user_id = ? AND day = ?", (user_id, day))
    return rows[0]["count"] if rows else 0


def session_version(path: str, user_id: str) -> int | None:
    """The user's current session number, or None if there is no such user."""
    rows = query(path, "SELECT session_version FROM users WHERE id = ?", (user_id,))
    return rows[0]["session_version"] if rows else None


def end_sessions(path: str, user_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE users SET session_version = session_version + 1 WHERE id = ?", (user_id,))


def google_sub_hash(google_sub: str) -> str:
    # Keyed with the server's secret: the record cannot be matched to a Google ID without it.
    return hmac.new(os.environ["SESSION_SECRET"].encode(), google_sub.encode(), hashlib.sha256).hexdigest()


def remove_old_deletions(db: sqlite3.Connection) -> None:
    db.execute("DELETE FROM deleted_accounts WHERE deleted_at <= ?", (time.time() - DELETION_WAIT_SECONDS,))


def deleted_recently(path: str, google_sub: str) -> bool:
    """True if this Google account's Shu account was deleted less than 30 days ago."""
    with closing(sqlite3.connect(path)) as db, db:
        remove_old_deletions(db)
        return db.execute(
            "SELECT 1 FROM deleted_accounts WHERE google_sub_hash = ?", (google_sub_hash(google_sub),)
        ).fetchone() is not None


def delete_user(path: str, user_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        remove_old_deletions(db)
        row = db.execute("SELECT google_sub FROM users WHERE id = ?", (user_id,)).fetchone()
        if row:
            db.execute(
                "INSERT OR REPLACE INTO deleted_accounts (google_sub_hash, deleted_at) VALUES (?, ?)",
                (google_sub_hash(row[0]), time.time()),
            )
        for table in ("attempts", "chat_messages", "ai_usage", "quizzes", "modules", "document_modules",
                      "mcp_tokens", "review_settings"):
            db.execute(f"DELETE FROM {table} WHERE user_id = ?", (user_id,))
        db.execute("DELETE FROM users WHERE id = ?", (user_id,))


def claim_unowned(path: str, user_id: str) -> dict[str, int]:
    """Gives rows saved before accounts existed to one user. Returns rows changed per table."""
    with closing(sqlite3.connect(path)) as db, db:
        return {
            table: db.execute(
                f"UPDATE {table} SET user_id = ? WHERE user_id IS NULL", (user_id,)
            ).rowcount
            for table in ("attempts", "chat_messages")
        }


def save_attempt(
    path: str, user_id: str, document_id: str, chunk_id: str, question: str,
    answer: str, score: int, feedback: str, missing_points: list[str] = (),
    quote: str | None = None, key_points: list[str] = (), quiz_id: str | None = None,
    confidence: int | None = None,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO attempts (user_id, document_id, chunk_id, question, answer, score,"
            " feedback, attempted_at, missing_points, quote, key_points, quiz_id, confidence)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, document_id, chunk_id, question, answer, score, feedback, now,
             json.dumps(list(missing_points)), quote, json.dumps(list(key_points)), quiz_id, confidence),
        )


def save_quiz(path: str, user_id: str, document_ids: list[str], questions: list[dict]) -> str:
    quiz_id = secrets.token_urlsafe(16)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO quizzes (id, user_id, created_at, document_ids, questions)"
            " VALUES (?, ?, ?, ?, ?)",
            (quiz_id, user_id, datetime.now(timezone.utc).isoformat(),
             json.dumps(document_ids), json.dumps(questions)),
        )
    return quiz_id


def get_quiz(path: str, user_id: str, quiz_id: str) -> dict | None:
    """The user's stored quiz with each question's latest result, or None."""
    rows = query(
        path, "SELECT created_at, document_ids, questions FROM quizzes WHERE id = ? AND user_id = ?",
        (quiz_id, user_id),
    )
    if not rows:
        return None
    questions = json.loads(rows[0]["questions"])
    for question in questions:
        latest = query(
            path,
            "SELECT answer, score, feedback, missing_points, confidence FROM attempts"
            " WHERE user_id = ? AND quiz_id = ? AND chunk_id = ? AND question = ?"
            " ORDER BY id DESC LIMIT 1",
            (user_id, quiz_id, question["chunk_id"], question["question"]),
        )
        question["result"] = (
            {**latest[0], "missing_points": json.loads(latest[0]["missing_points"])}
            if latest else None
        )
    return {
        "quiz_id": quiz_id, "created_at": rows[0]["created_at"],
        "document_ids": json.loads(rows[0]["document_ids"]), "questions": questions,
    }


def delete_document_quizzes(path: str, user_id: str, document_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "DELETE FROM quizzes WHERE user_id = ?"
            " AND EXISTS (SELECT 1 FROM json_each(document_ids) WHERE value = ?)",
            (user_id, document_id),
        )


def delete_document_attempts(path: str, user_id: str, document_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "DELETE FROM attempts WHERE user_id = ? AND document_id = ?", (user_id, document_id)
        )


def save_chat_message(
    path: str, user_id: str, question: str, answer: str, insufficient_context: bool,
    citations: list[dict],
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO chat_messages (user_id, question, answer, insufficient_context,"
            " citations, asked_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, question, answer, insufficient_context, json.dumps(citations), now),
        )


def chat_messages(path: str, user_id: str, limit: int) -> list[dict]:
    # Newest `limit` rows (inner query), shown oldest first (outer query).
    rows = query(
        path,
        """SELECT question, answer, insufficient_context, citations, asked_at
           FROM (SELECT * FROM chat_messages WHERE user_id = ? ORDER BY id DESC LIMIT ?)
           ORDER BY id""",
        (user_id, limit),
    )
    for row in rows:
        row["insufficient_context"] = bool(row["insufficient_context"])
        row["citations"] = json.loads(row["citations"])
    return rows


def clear_chat(path: str, user_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM chat_messages WHERE user_id = ?", (user_id,))


def list_modules(path: str, user_id: str) -> list[dict]:
    return query(
        path,
        """SELECT m.id AS module_id, m.name, m.exam_date, COUNT(d.document_id) AS document_count
           FROM modules m LEFT JOIN document_modules d ON d.module_id = m.id AND d.user_id = m.user_id
           WHERE m.user_id = ? GROUP BY m.id ORDER BY m.name COLLATE NOCASE""",
        (user_id,),
    )


def create_module(path: str, user_id: str, name: str, exam_date: str | None) -> str:
    module_id = secrets.token_urlsafe(16)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO modules (id, user_id, name, exam_date, created_at) VALUES (?, ?, ?, ?, ?)",
            (module_id, user_id, name, exam_date, datetime.now(timezone.utc).isoformat()),
        )
    return module_id


def update_module(path: str, user_id: str, module_id: str, changes: dict) -> None:
    """`changes` holds `name` and/or `exam_date` (None clears the date)."""
    with closing(sqlite3.connect(path)) as db, db:
        for column in ("name", "exam_date"):
            if column in changes:
                db.execute(
                    f"UPDATE modules SET {column} = ? WHERE id = ? AND user_id = ?",
                    (changes[column], module_id, user_id),
                )


def delete_module(path: str, user_id: str, module_id: str) -> None:
    """The module's sources stay, with no module."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM document_modules WHERE module_id = ? AND user_id = ?", (module_id, user_id))
        db.execute("DELETE FROM modules WHERE id = ? AND user_id = ?", (module_id, user_id))


def set_document_module(path: str, user_id: str, document_id: str, module_id: str | None) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "DELETE FROM document_modules WHERE user_id = ? AND document_id = ?", (user_id, document_id)
        )
        if module_id is not None:
            db.execute(
                "INSERT INTO document_modules (document_id, user_id, module_id) VALUES (?, ?, ?)",
                (document_id, user_id, module_id),
            )


def document_modules(path: str, user_id: str) -> dict[str, str]:
    """document_id -> module_id of the user's sources that are in a module."""
    rows = query(path, "SELECT document_id, module_id FROM document_modules WHERE user_id = ?", (user_id,))
    return {row["document_id"]: row["module_id"] for row in rows}


def exam_dates(path: str, user_id: str) -> dict[str, date]:
    """document_id -> exam date of its module, for sources in a module that has a date."""
    rows = query(
        path,
        """SELECT d.document_id, m.exam_date FROM document_modules d
           JOIN modules m ON m.id = d.module_id AND m.user_id = d.user_id
           WHERE d.user_id = ? AND m.exam_date IS NOT NULL""",
        (user_id,),
    )
    return {row["document_id"]: date.fromisoformat(row["exam_date"]) for row in rows}


# Keeps the rows of the given sources only; None keeps every row.
IN_DOCUMENTS = "(? IS NULL OR document_id IN (SELECT value FROM json_each(?)))"


def in_documents(document_ids: Collection[str] | None) -> tuple:
    ids = None if document_ids is None else json.dumps(list(document_ids))
    return (ids, ids)


def review_items(
    path: str, user_id: str, limit: int, document_ids: Collection[str] | None = None
) -> list[dict]:
    # Latest attempt = highest id of each (chunk_id, question) group.
    rows = query(
        path,
        f"""SELECT a.question, a.chunk_id, a.document_id, a.score, a.answer,
                  a.feedback, a.attempted_at, a.missing_points, g.attempt_count
           FROM attempts a
           JOIN (SELECT MAX(id) AS id, COUNT(*) AS attempt_count
                 FROM attempts WHERE user_id = ? AND {IN_DOCUMENTS}
                 GROUP BY chunk_id, question) g ON a.id = g.id
           WHERE a.score < 2
           ORDER BY a.id LIMIT ?""",
        (user_id, *in_documents(document_ids), limit),
    )
    for row in rows:
        row["missing_points"] = json.loads(row["missing_points"])
    return rows


def history_items(
    path: str, user_id: str, score: int | None, limit: int,
    document_ids: Collection[str] | None = None,
) -> list[dict]:
    """The latest attempt of each (chunk, question), newest first; `score` filters the latest score."""
    rows = query(
        path,
        f"""SELECT a.question, a.chunk_id, a.document_id, a.score, a.answer, a.feedback,
                  a.attempted_at, a.missing_points, a.quote, a.key_points, a.confidence, g.attempt_count
           FROM attempts a
           JOIN (SELECT MAX(id) AS id, COUNT(*) AS attempt_count
                 FROM attempts WHERE user_id = ? AND {IN_DOCUMENTS}
                 GROUP BY chunk_id, question) g ON a.id = g.id
           WHERE ? IS NULL OR a.score = ?
           ORDER BY a.id DESC LIMIT ?""",
        (user_id, *in_documents(document_ids), score, score, limit),
    )
    for row in rows:
        row["missing_points"] = json.loads(row["missing_points"])
        row["key_points"] = json.loads(row["key_points"])
    return rows


def latest_score_per_chunk(path: str, user_id: str, document_id: str) -> dict[str, int]:
    """The score of the newest answer for each chunk of a document that was quizzed."""
    rows = query(
        path,
        """SELECT a.chunk_id, a.score FROM attempts a
           JOIN (SELECT MAX(id) AS id FROM attempts WHERE user_id = ? AND document_id = ?
                 GROUP BY chunk_id) g ON a.id = g.id""",
        (user_id, document_id),
    )
    return {row["chunk_id"]: row["score"] for row in rows}


def question_counts(path: str, user_id: str, document_id: str) -> dict[str, int]:
    """Distinct questions of a document whose latest answer is correct, or not yet."""
    rows = query(
        path,
        """SELECT SUM(a.score = 2) AS mastered, SUM(a.score < 2) AS to_review
           FROM attempts a
           JOIN (SELECT MAX(id) AS id FROM attempts WHERE user_id = ? AND document_id = ?
                 GROUP BY chunk_id, question) g ON a.id = g.id""",
        (user_id, document_id),
    )
    return {key: value or 0 for key, value in rows[0].items()}


def get_review_settings(path: str, user_id: str) -> ReviewSettings:
    rows = query(path, "SELECT * FROM review_settings WHERE user_id = ?", (user_id,))
    return ReviewSettings(*(rows[0][field] for field in ReviewSettings._fields)) if rows else DEFAULT_REVIEW_SETTINGS


def save_review_settings(path: str, user_id: str, settings: ReviewSettings) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT OR REPLACE INTO review_settings (user_id, " + ", ".join(ReviewSettings._fields)
                   + ") VALUES (?, ?, ?, ?, ?, ?, ?)", (user_id, *settings))


class ReviewState(NamedTuple):
    ease: float
    due_at: datetime


def review_state(
    attempts: Sequence[tuple[int, int | None, str]], exam_date: date | None = None,
    settings: ReviewSettings = DEFAULT_REVIEW_SETTINGS,
) -> ReviewState:
    """Ease and next due time of one question, from its attempts in time order.

    Each attempt is (score, confidence, attempted_at ISO text). Ease moves +0.10 / -0.15 / -0.30
    for score 2 / 1 / 0 (a guess with score 2 counts as 1). A run of correct answers gives the
    settings' first and second days, then previous interval * ease days, at most max_days. The
    pace scales only the final interval. An exam date only shortens the final due time.
    """
    ease, run, interval = settings.start_ease, 0, 0
    for score, confidence, _ in attempts:
        if score == 2 and confidence == 1:
            score = 1
        ease = round(min(3.0, max(1.3, ease + {2: 0.10, 1: -0.15, 0: -0.30}[score])), 2)
        if score == 2:
            run += 1
            interval = min(settings.max_days, settings.first_days if run == 1 else
                           settings.second_days if run == 2 else round(interval * ease))
        else:
            run, interval = 0, (settings.partly_days if score == 1 else 0)
    last = datetime.fromisoformat(attempts[-1][2])
    if interval >= 1:
        interval = min(settings.max_days, max(1, round(interval * PACE_FACTORS[settings.pace])))
    days_left = (exam_date - last.date()).days if exam_date else 0
    if days_left >= 1 and interval >= 1:
        interval = min(interval, max(1, days_left // 2))
    return ReviewState(ease, last + timedelta(days=interval))


def schedule(
    path: str, user_id: str, exam_dates: Mapping[str, date] | None = None,
    document_ids: Collection[str] | None = None, settings: ReviewSettings = DEFAULT_REVIEW_SETTINGS,
) -> list[dict]:
    """Every distinct question with its latest attempt and its next due time.

    `exam_dates` maps document_id -> exam date; a question whose source is missing has none.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in query(
        path, f"SELECT * FROM attempts WHERE user_id = ? AND {IN_DOCUMENTS} ORDER BY id",
        (user_id, *in_documents(document_ids)),
    ):
        groups.setdefault((row["chunk_id"], row["question"]), []).append(row)
    items = []
    for attempts in groups.values():
        latest = attempts[-1]
        state = review_state(
            [(a["score"], a["confidence"], a["attempted_at"]) for a in attempts],
            (exam_dates or {}).get(latest["document_id"]),
            settings,
        )
        items.append({
            "question": latest["question"],
            "chunk_id": latest["chunk_id"],
            "document_id": latest["document_id"],
            "score": latest["score"],
            "answer": latest["answer"],
            "feedback": latest["feedback"],
            "missing_points": json.loads(latest["missing_points"]),
            "quote": latest["quote"],
            "key_points": json.loads(latest["key_points"]),
            "confidence": latest["confidence"],
            "attempted_at": latest["attempted_at"],
            "attempt_count": len(attempts),
            "ease": state.ease,
            "due_at": state.due_at,
        })
    return sorted(items, key=lambda item: item["due_at"])


def progress_items(path: str, user_id: str, document_ids: Collection[str] | None = None) -> list[dict]:
    return query(
        path,
        f"""SELECT document_id, COUNT(*) AS attempt_count,
                  AVG(score) AS average_score, MAX(attempted_at) AS latest_attempt_at
           FROM attempts WHERE user_id = ? AND {IN_DOCUMENTS} GROUP BY document_id""",
        (user_id, *in_documents(document_ids)),
    )


def calibration(path: str, user_id: str, document_ids: Collection[str] | None = None) -> dict:
    """Results by confidence level (every attempt counts) and the latest 10 sure-but-wrong answers."""
    counts = {
        row["confidence"]: row
        for row in query(
            path,
            f"""SELECT confidence, COUNT(*) AS count, SUM(score = 2) AS correct,
                      SUM(score = 1) AS partly, SUM(score = 0) AS wrong
               FROM attempts WHERE user_id = ? AND {IN_DOCUMENTS} AND confidence IN (1, 2, 3)
               GROUP BY confidence""",
            (user_id, *in_documents(document_ids)),
        )
    }
    empty = {"count": 0, "correct": 0, "partly": 0, "wrong": 0}
    return {
        "levels": [{**empty, **counts.get(level, {}), "confidence": level} for level in (1, 2, 3)],
        "sure_but_wrong": query(
            path,
            f"""SELECT question, chunk_id, document_id, answer, attempted_at FROM attempts
               WHERE user_id = ? AND {IN_DOCUMENTS} AND confidence = 3 AND score = 0
               ORDER BY id DESC LIMIT 10""",
            (user_id, *in_documents(document_ids)),
        ),
    }
