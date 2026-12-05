from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request
from xml.etree import ElementTree as ET

from hn_digest.db import connect, list_stories, save_story, story_exists
from hn_digest.pipeline import fetch_article, run
from hn_digest.render import ATOM_NS, render


def sample_story(
    story_id: int = 1, title: str = "Example", url: str = "https://example.com"
) -> dict:
    return {
        "id": story_id,
        "title": title,
        "url": url,
        "hn_url": f"https://news.ycombinator.com/item?id={story_id}",
        "author": "reader",
        "score": 42,
        "published_at": "2026-01-02T03:04:05+00:00",
        "fetched_at": "2026-01-02T03:05:00+00:00",
        "article": "Article body",
        "summary": "A technical summary.",
        "takeaways": ["First point", "Second point", "Third point"],
        "tags": ["systems"],
    }


class DigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.db_path = self.root / "digest.db"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_database_deduplicates_by_story_id_and_url_and_indexes_fts(self) -> None:
        connection = connect(self.db_path)
        try:
            save_story(connection, sample_story())
            connection.commit()
            self.assertTrue(story_exists(connection, 1))
            self.assertTrue(
                story_exists(connection, 9, "https://example.com")
            )
            with self.assertRaises(sqlite3.IntegrityError):
                save_story(connection, sample_story(story_id=9))
            result = connection.execute(
                "SELECT rowid FROM stories_fts WHERE stories_fts MATCH 'technical'"
            ).fetchone()
            self.assertIsNotNone(result)
        finally:
            connection.close()

    def test_run_skips_existing_url_and_stores_highest_ranked_unseen_story(self) -> None:
        connection = connect(self.db_path)
        save_story(
            connection,
            sample_story(story_id=99, url="https://already.example/article"),
        )
        connection.commit()
        connection.close()

        model_response = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "summary": "Three sentences. About the change. And its impact.",
                                "takeaways": ["A", "B", "C"],
                                "tags": ["databases"],
                            }
                        )
                    }
                }
            ]
        }
        replies = [
            json.dumps([101, 102, 103]).encode(),
            json.dumps(
                {
                    "id": 101,
                    "type": "story",
                    "title": "Already seen",
                    "url": "https://already.example/article",
                }
            ).encode(),
            json.dumps(
                {
                    "id": 102,
                    "type": "story",
                    "title": "Fresh article",
                    "url": "https://fresh.example/article",
                    "by": "alice",
                    "score": 18,
                    "time": 1767323045,
                }
            ).encode(),
            b"# Clean article\n\nTechnical content.",
            json.dumps(model_response).encode(),
        ]
        calls: list[Request] = []

        def fake_urlopen(request: Request, timeout: int = 20) -> io.BytesIO:
            calls.append(request)
            return io.BytesIO(replies.pop(0))

        with (
            patch.dict("os.environ", {"GITHUB_TOKEN": "test-token"}),
            patch("hn_digest.pipeline.urlopen", side_effect=fake_urlopen),
        ):
            story = run(self.db_path)

        self.assertEqual(story["id"], 102)
        self.assertEqual(len(replies), 0)
        self.assertEqual(len(calls), 5)
        self.assertIn("models.github.ai", calls[-1].full_url)
        connection = connect(self.db_path)
        try:
            stored = list_stories(connection)
            self.assertEqual({row["id"] for row in stored}, {99, 102})
            self.assertEqual(stored[0]["tags"], ["databases"])
        finally:
            connection.close()

    def test_jina_timeout_falls_back_to_clean_hacker_news_text(self) -> None:
        item = {"title": "A &amp; B", "text": "<p>Use &lt;code&gt; wisely.</p>"}
        with patch("hn_digest.pipeline.urlopen", side_effect=TimeoutError):
            article = fetch_article("https://example.com", item)
        self.assertEqual(article, "# A & B\n\nUse <code> wisely.")

    def test_render_escapes_html_and_writes_valid_atom_with_latest_25(self) -> None:
        connection = connect(self.db_path)
        for story_id in range(1, 28):
            story = sample_story(
                story_id,
                '<img src=x onerror="alert(1)">' if story_id == 27 else f"Story {story_id}",
                f"https://example.com/{story_id}",
            )
            save_story(connection, story)
        connection.commit()
        connection.close()

        docs_path = self.root / "docs"
        render(self.db_path, docs_path)
        page = (docs_path / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('<img src=x onerror="alert(1)">', page)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", page)
        self.assertIn("prefers-color-scheme", page)

        feed = ET.parse(docs_path / "feed.xml").getroot()
        self.assertEqual(feed.tag, f"{{{ATOM_NS}}}feed")
        entries = feed.findall(f"{{{ATOM_NS}}}entry")
        self.assertEqual(len(entries), 25)
        self.assertEqual(
            entries[0].findtext(f"{{{ATOM_NS}}}id"),
            "tag:news.ycombinator.com,2020:27",
        )


if __name__ == "__main__":
    unittest.main()
