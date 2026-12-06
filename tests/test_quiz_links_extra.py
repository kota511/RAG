"""A database made by the code before quiz IDs opens with the new code and keeps its rows."""
import sqlite3

from app import learning


def test_old_database_keeps_its_rows_and_gets_the_new_parts(tmp_path) -> None:
    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as db:
        db.execute(
            """CREATE TABLE attempts (
                id INTEGER PRIMARY KEY AUTOINCREMENT, document_id TEXT NOT NULL,
                chunk_id TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
                score INTEGER NOT NULL, feedback TEXT NOT NULL, attempted_at TEXT NOT NULL,
                missing_points TEXT NOT NULL DEFAULT '[]', quote TEXT,
                key_points TEXT NOT NULL DEFAULT '[]', user_id TEXT)"""
        )
        db.execute(
            "INSERT INTO attempts (document_id, chunk_id, question, answer, score, feedback,"
            " attempted_at, user_id) VALUES ('d', 'd:0', 'Q?', 'A', 2, 'ok', 't', 'u')"
        )
    learning.init_db(path)
    learning.init_db(path)  # a second start changes nothing
    assert learning.query(path, "SELECT question, score, quiz_id FROM attempts") == [
        {"question": "Q?", "score": 2, "quiz_id": None}
    ]
    quiz_id = learning.save_quiz(path, "u", ["d"], [{"question": "Q?", "chunk_id": "d:0"}])
    assert learning.get_quiz(path, "u", quiz_id)["questions"][0]["result"] is None
