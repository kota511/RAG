import json
import secrets
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Spaced repetition: days until a question is due again, by its latest result.
# Wrong is due at once, partly right tomorrow, and each correct answer in a row
# pushes it further out (3, 7, 14, then 30 days).
CORRECT_STREAK_DAYS = [3, 7, 14, 30]
PARTLY_RIGHT_DAYS = 1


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
    """Counts one AI request for today (UTC). False if the user is over the limit."""
    day = datetime.now(timezone.utc).date().isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO ai_usage (user_id, day, count) VALUES (?, ?, 1)"
            " ON CONFLICT (user_id, day) DO UPDATE SET count = count + 1",
            (user_id, day),
        )
        count = db.execute(
            "SELECT count FROM ai_usage WHERE user_id = ? AND day = ?", (user_id, day)
        ).fetchone()[0]
    return count <= daily_limit


def ai_requests_today(path: str, user_id: str) -> int:
    day = datetime.now(timezone.utc).date().isoformat()
    rows = query(path, "SELECT count FROM ai_usage WHERE user_id = ? AND day = ?", (user_id, day))
    return rows[0]["count"] if rows else 0


def delete_user(path: str, user_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        for table in ("attempts", "chat_messages", "ai_usage", "quizzes"):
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


def review_items(path: str, user_id: str, limit: int) -> list[dict]:
    # Latest attempt = highest id of each (chunk_id, question) group.
    rows = query(
        path,
        """SELECT a.question, a.chunk_id, a.document_id, a.score, a.answer,
                  a.feedback, a.attempted_at, a.missing_points, g.attempt_count
           FROM attempts a
           JOIN (SELECT MAX(id) AS id, COUNT(*) AS attempt_count
                 FROM attempts WHERE user_id = ? GROUP BY chunk_id, question) g ON a.id = g.id
           WHERE a.score < 2
           ORDER BY a.id LIMIT ?""",
        (user_id, limit),
    )
    for row in rows:
        row["missing_points"] = json.loads(row["missing_points"])
    return rows


def history_items(path: str, user_id: str, score: int | None, limit: int) -> list[dict]:
    """The latest attempt of each (chunk, question), newest first; `score` filters the latest score."""
    rows = query(
        path,
        """SELECT a.question, a.chunk_id, a.document_id, a.score, a.answer, a.feedback,
                  a.attempted_at, a.missing_points, a.quote, a.key_points, a.confidence, g.attempt_count
           FROM attempts a
           JOIN (SELECT MAX(id) AS id, COUNT(*) AS attempt_count
                 FROM attempts WHERE user_id = ? GROUP BY chunk_id, question) g ON a.id = g.id
           WHERE ? IS NULL OR a.score = ?
           ORDER BY a.id DESC LIMIT ?""",
        (user_id, score, score, limit),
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


def due_at(scores: list[int], last_time: str) -> datetime:
    """When a question is due again, from its scores in time order."""
    streak = 0
    for score in reversed(scores):
        if score != 2:
            break
        streak += 1
    if streak:
        days = CORRECT_STREAK_DAYS[min(streak, len(CORRECT_STREAK_DAYS)) - 1]
    else:
        days = PARTLY_RIGHT_DAYS if scores[-1] == 1 else 0
    return datetime.fromisoformat(last_time) + timedelta(days=days)


def schedule(path: str, user_id: str) -> list[dict]:
    """Every distinct question with its latest attempt and its next due time."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in query(path, "SELECT * FROM attempts WHERE user_id = ? ORDER BY id", (user_id,)):
        groups.setdefault((row["chunk_id"], row["question"]), []).append(row)
    items = []
    for attempts in groups.values():
        latest = attempts[-1]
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
            "due_at": due_at([a["score"] for a in attempts], latest["attempted_at"]),
        })
    return sorted(items, key=lambda item: item["due_at"])


def progress_items(path: str, user_id: str) -> list[dict]:
    return query(
        path,
        """SELECT document_id, COUNT(*) AS attempt_count,
                  AVG(score) AS average_score, MAX(attempted_at) AS latest_attempt_at
           FROM attempts WHERE user_id = ? GROUP BY document_id""",
        (user_id,),
    )


def calibration(path: str, user_id: str) -> dict:
    """Results by confidence level (every attempt counts) and the latest 10 sure-but-wrong answers."""
    counts = {
        row["confidence"]: row
        for row in query(
            path,
            """SELECT confidence, COUNT(*) AS count, SUM(score = 2) AS correct,
                      SUM(score = 1) AS partly, SUM(score = 0) AS wrong
               FROM attempts WHERE user_id = ? AND confidence IN (1, 2, 3) GROUP BY confidence""",
            (user_id,),
        )
    }
    empty = {"count": 0, "correct": 0, "partly": 0, "wrong": 0}
    return {
        "levels": [{**empty, **counts.get(level, {}), "confidence": level} for level in (1, 2, 3)],
        "sure_but_wrong": query(
            path,
            """SELECT question, chunk_id, document_id, answer, attempted_at FROM attempts
               WHERE user_id = ? AND confidence = 3 AND score = 0 ORDER BY id DESC LIMIT 10""",
            (user_id,),
        ),
    }
