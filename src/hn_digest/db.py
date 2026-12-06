from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from hn_digest.redact import redact_text, redact_value


SCHEMA = """
CREATE TABLE IF NOT EXISTS stories (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    url TEXT NOT NULL UNIQUE,
    hn_url TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT '',
    score INTEGER NOT NULL DEFAULT 0,
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    article TEXT NOT NULL,
    summary TEXT NOT NULL,
    takeaways TEXT NOT NULL,
    tags TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS stories_fts USING fts5(
    title, summary, takeaways, content='stories', content_rowid='id'
);
CREATE TRIGGER IF NOT EXISTS stories_ai AFTER INSERT ON stories BEGIN
    INSERT INTO stories_fts(rowid, title, summary, takeaways)
    VALUES (new.id, new.title, new.summary, new.takeaways);
END;
CREATE TRIGGER IF NOT EXISTS stories_ad AFTER DELETE ON stories BEGIN
    INSERT INTO stories_fts(stories_fts, rowid, title, summary, takeaways)
    VALUES ('delete', old.id, old.title, old.summary, old.takeaways);
END;
CREATE TRIGGER IF NOT EXISTS stories_au AFTER UPDATE ON stories BEGIN
    INSERT INTO stories_fts(stories_fts, rowid, title, summary, takeaways)
    VALUES ('delete', old.id, old.title, old.summary, old.takeaways);
    INSERT INTO stories_fts(rowid, title, summary, takeaways)
    VALUES (new.id, new.title, new.summary, new.takeaways);
END;
"""


def connect(path: str | Path) -> sqlite3.Connection:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    columns = ("title", "url", "hn_url", "author", "published_at", "fetched_at", "article", "summary", "takeaways", "tags")
    changed = False
    for row in connection.execute("SELECT id, " + ", ".join(columns) + " FROM stories"):
        values = [redact_text(value) if isinstance(value, str) else value for value in row[1:]]
        if tuple(values) != tuple(row[1:]):
            assignments = ", ".join(f"{column} = ?" for column in columns)
            connection.execute(f"UPDATE stories SET {assignments} WHERE id = ?", (*values, row[0]))
            changed = True
    if changed:
        connection.commit()
        connection.execute("VACUUM")
    return connection


def story_exists(
    connection: sqlite3.Connection, story_id: int, url: str | None = None
) -> bool:
    if url is None:
        row = connection.execute(
            "SELECT 1 FROM stories WHERE id = ?", (story_id,)
        ).fetchone()
    else:
        row = connection.execute(
            "SELECT 1 FROM stories WHERE id = ? OR url = ?", (story_id, url)
        ).fetchone()
    return row is not None


def save_story(connection: sqlite3.Connection, story: dict[str, Any]) -> None:
    story = redact_value(story)
    connection.execute(
        """
        INSERT INTO stories (
            id, title, url, hn_url, author, score, published_at, fetched_at,
            article, summary, takeaways, tags
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            story["id"],
            story["title"],
            story["url"],
            story["hn_url"],
            story["author"],
            story["score"],
            story["published_at"],
            story["fetched_at"],
            story["article"],
            story["summary"],
            json.dumps(story["takeaways"], ensure_ascii=False),
            json.dumps(story["tags"], ensure_ascii=False),
        ),
    )


def list_stories(
    connection: sqlite3.Connection, limit: int | None = None
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM stories ORDER BY published_at DESC, id DESC"
    parameters: tuple[int, ...] = ()
    if limit is not None:
        sql += " LIMIT ?"
        parameters = (limit,)
    result = []
    for row in connection.execute(sql, parameters):
        story = dict(row)
        story["takeaways"] = json.loads(story["takeaways"])
        story["tags"] = json.loads(story["tags"])
        result.append(story)
    return result
