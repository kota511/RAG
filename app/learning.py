import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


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


def query(path: str, sql: str, params: tuple = ()) -> list[dict]:
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params)]


def save_attempt(
    path: str, document_id: str, chunk_id: str, question: str,
    answer: str, score: int, feedback: str,
) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "INSERT INTO attempts (document_id, chunk_id, question, answer, score,"
            " feedback, attempted_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (document_id, chunk_id, question, answer, score, feedback, now),
        )


def delete_document_attempts(path: str, document_id: str) -> None:
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("DELETE FROM attempts WHERE document_id = ?", (document_id,))


def review_items(path: str, limit: int) -> list[dict]:
    # Latest attempt = highest id of each (chunk_id, question) group.
    return query(
        path,
        """SELECT a.question, a.chunk_id, a.document_id, a.score, a.answer,
                  a.feedback, a.attempted_at, g.attempt_count
           FROM attempts a
           JOIN (SELECT MAX(id) AS id, COUNT(*) AS attempt_count
                 FROM attempts GROUP BY chunk_id, question) g ON a.id = g.id
           WHERE a.score < 2
           ORDER BY a.id LIMIT ?""",
        (limit,),
    )


def progress_items(path: str) -> list[dict]:
    return query(
        path,
        """SELECT document_id, COUNT(*) AS attempt_count,
                  AVG(score) AS average_score, MAX(attempted_at) AS latest_attempt_at
           FROM attempts GROUP BY document_id""",
    )
