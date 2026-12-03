import json
import sqlite3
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


def query(path: str, sql: str, params: tuple = ()) -> list[dict]:
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params)]


def save_attempt(
    path: str, document_id: str, chunk_id: str, question: str,
    answer: str, score: int, feedback: str, missing_points: list[str] = (),
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO attempts (document_id, chunk_id, question, answer, score,"
            " feedback, attempted_at, missing_points) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (document_id, chunk_id, question, answer, score, feedback, now,
             json.dumps(list(missing_points))),
        )


def delete_document_attempts(path: str, document_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM attempts WHERE document_id = ?", (document_id,))


def save_chat_message(
    path: str, question: str, answer: str, insufficient_context: bool, citations: list[dict],
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO chat_messages (question, answer, insufficient_context, citations,"
            " asked_at) VALUES (?, ?, ?, ?, ?)",
            (question, answer, insufficient_context, json.dumps(citations), now),
        )


def chat_messages(path: str, limit: int) -> list[dict]:
    # Newest `limit` rows (inner query), shown oldest first (outer query).
    rows = query(
        path,
        """SELECT question, answer, insufficient_context, citations, asked_at
           FROM (SELECT * FROM chat_messages ORDER BY id DESC LIMIT ?)
           ORDER BY id""",
        (limit,),
    )
    for row in rows:
        row["insufficient_context"] = bool(row["insufficient_context"])
        row["citations"] = json.loads(row["citations"])
    return rows


def clear_chat(path: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM chat_messages")


def review_items(path: str, limit: int) -> list[dict]:
    # Latest attempt = highest id of each (chunk_id, question) group.
    rows = query(
        path,
        """SELECT a.question, a.chunk_id, a.document_id, a.score, a.answer,
                  a.feedback, a.attempted_at, a.missing_points, g.attempt_count
           FROM attempts a
           JOIN (SELECT MAX(id) AS id, COUNT(*) AS attempt_count
                 FROM attempts GROUP BY chunk_id, question) g ON a.id = g.id
           WHERE a.score < 2
           ORDER BY a.id LIMIT ?""",
        (limit,),
    )
    for row in rows:
        row["missing_points"] = json.loads(row["missing_points"])
    return rows


def latest_score_per_chunk(path: str, document_id: str) -> dict[str, int]:
    """The score of the newest answer for each chunk of a document that was quizzed."""
    rows = query(
        path,
        """SELECT a.chunk_id, a.score FROM attempts a
           JOIN (SELECT MAX(id) AS id FROM attempts WHERE document_id = ?
                 GROUP BY chunk_id) g ON a.id = g.id""",
        (document_id,),
    )
    return {row["chunk_id"]: row["score"] for row in rows}


def question_counts(path: str, document_id: str) -> dict[str, int]:
    """Distinct questions of a document whose latest answer is correct, or not yet."""
    rows = query(
        path,
        """SELECT SUM(a.score = 2) AS mastered, SUM(a.score < 2) AS to_review
           FROM attempts a
           JOIN (SELECT MAX(id) AS id FROM attempts WHERE document_id = ?
                 GROUP BY chunk_id, question) g ON a.id = g.id""",
        (document_id,),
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


def schedule(path: str) -> list[dict]:
    """Every distinct question with its latest attempt and its next due time."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in query(path, "SELECT * FROM attempts ORDER BY id"):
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
            "attempted_at": latest["attempted_at"],
            "attempt_count": len(attempts),
            "due_at": due_at([a["score"] for a in attempts], latest["attempted_at"]),
        })
    return sorted(items, key=lambda item: item["due_at"])


def progress_items(path: str) -> list[dict]:
    return query(
        path,
        """SELECT document_id, COUNT(*) AS attempt_count,
                  AVG(score) AS average_score, MAX(attempted_at) AS latest_attempt_at
           FROM attempts GROUP BY document_id""",
    )
