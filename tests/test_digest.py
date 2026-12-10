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
from hn_digest.pipeline import fetch_article, run, summarize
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

    def test_secret_like_story_text_is_redacted_on_insert_and_existing_database_open(self) -> None:
        from hn_digest.redact import redact_text

        secret = "AKID" + "A" * 32
        self.assertNotIn(secret, redact_text(f"example {secret} remains private"))
        self.assertIn("[redacted credential]", redact_text(f"example {secret}"))

        connection = connect(self.db_path)
        story = sample_story()
        story["article"] = f"article includes {secret}"
        story["summary"] = f"summary includes {secret}"
        save_story(connection, story)
        connection.commit()
        self.assertNotIn(secret, connection.execute("SELECT article FROM stories").fetchone()[0])
        connection.close()

        # Simulate an older database row written before the sanitizer existed.
        raw = sqlite3.connect(self.db_path)
        raw.execute("UPDATE stories SET article = ? WHERE id = ?", (f"old text {secret}", story["id"]))
        raw.commit()
        raw.close()
        migrated = connect(self.db_path)
        self.assertNotIn(secret, migrated.execute("SELECT article FROM stories").fetchone()[0])
        self.assertIn("[redacted credential]", migrated.execute("SELECT article FROM stories").fetchone()[0])
        migrated.close()
        self.assertNotIn(secret.encode(), self.db_path.read_bytes())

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
            (
                b"# SQLite storage\n\nSQLite databases use B-tree indexes to store rows. "
                b"Query planners select indexes based on predicates. "
                b"SQLite write-ahead logs allow readers to continue during writes."
            ),
        ]
        calls: list[Request] = []

        def fake_urlopen(request: Request, timeout: int = 20) -> io.BytesIO:
            calls.append(request)
            return io.BytesIO(replies.pop(0))

        with patch("hn_digest.pipeline.urlopen", side_effect=fake_urlopen):
            story = run(self.db_path)

        self.assertEqual(story["id"], 102)
        self.assertEqual(len(replies), 0)
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(call.data is None for call in calls))
        connection = connect(self.db_path)
        try:
            stored = list_stories(connection)
            self.assertEqual({row["id"] for row in stored}, {99, 102})
            self.assertIn("sqlite", stored[0]["tags"])
        finally:
            connection.close()

    def test_jina_timeout_falls_back_to_clean_hacker_news_text(self) -> None:
        item = {"title": "A &amp; B", "text": "<p>Use &lt;code&gt; wisely.</p>"}
        with patch("hn_digest.pipeline.urlopen", side_effect=TimeoutError):
            article = fetch_article("https://example.com", item)
        self.assertEqual(article, "# A & B\n\nUse <code> wisely.")

    def test_summarize_extracts_ranked_sentences_and_tags_from_markdown(self) -> None:
        article = """Title: SQLite Internals
URL Source: https://example.com/article
Published Time: 2026-12-05T12:00:00Z
Markdown Content:

# SQLite Internals

![Promotional banner](https://example.com/banner.png)
Sign up
Need support, got feedback, or want to contribute? Reach out to us!
Cookie settings
- Subscribe
*   ## Slack

SQLite stores each database in a single portable [file](https://example.com/file).
Its write-ahead log allows readers to continue while a transaction writes changes.
The checkpoint [process](https://example.com/checkpoint)merges committed pages
back into the main database file.

The implementation uses Python 3.12 and carefully bounds concurrent writers.
Unrelated navigation links should not become part of the summary.
"""
        with patch(
            "hn_digest.pipeline.urlopen",
            side_effect=AssertionError("summarize must not make network calls"),
        ):
            summary = summarize(article, "SQLite write-ahead logging")

        self.assertEqual(len(summary["takeaways"]), 3)
        extracted = f"{summary['summary']} {' '.join(summary['takeaways'])}"
        self.assertIn(
            "SQLite stores each database in a single portable file.",
            extracted,
        )
        self.assertIn(
            "The checkpoint process merges committed pages back into the main "
            "database file.",
            extracted,
        )
        self.assertNotIn("URL Source", extracted)
        self.assertNotIn("Title:", extracted)
        self.assertNotIn("Published Time", extracted)
        self.assertNotIn("Promotional banner", extracted)
        self.assertNotIn("banner.png", extracted)
        self.assertNotIn("Sign up", extracted)
        self.assertNotIn("Reach out", extracted)
        self.assertNotIn("Cookie settings", extracted)
        self.assertNotIn("Subscribe", extracted)
        self.assertNotIn("Slack", extracted)
        self.assertNotIn("SQLite Internals", extracted)
        self.assertTrue(
            all(
                takeaway not in summary["summary"]
                for takeaway in summary["takeaways"]
            )
        )
        self.assertIn("sqlite", summary["tags"])
        self.assertIn("database", summary["tags"])
        self.assertTrue(all(tag == tag.lower() for tag in summary["tags"]))

    def test_summarize_handles_short_text_without_inventing_sentences(self) -> None:
        summary = summarize("A small technical note.", "Short note")
        self.assertEqual(summary["summary"], "A small technical note.")
        self.assertEqual(summary["takeaways"], [])

        four_sentences = summarize(
            "The first sentence describes storage. The second explains reads. "
            "The third covers writes. The fourth discusses recovery.",
            "Storage notes",
        )
        self.assertEqual(four_sentences["takeaways"], [])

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


    def test_redacts_all_supported_credential_families(self) -> None:
        from hn_digest.redact import redact_text

        credentials = (
            "AKID" + "A" * 32,
            "AKIA" + "B" * 16,
            "ASIA" + "C" * 16,
            "ghp_" + "D" * 24,
            "gho_" + "E" * 24,
            "ghu_" + "F" * 24,
            "ghs_" + "G" * 24,
            "ghr_" + "H" * 24,
            "github_pat_" + "I" * 24,
            "AIza" + "J" * 35,
        )
        for credential in credentials:
            with self.subTest(prefix=credential[:8]):
                cleaned = redact_text(f"before {credential} after")
                self.assertNotIn(credential, cleaned)
                self.assertIn("[redacted credential]", cleaned)
        self.assertEqual(
            redact_text("ordinary text and a short AKIA123 value"),
            "ordinary text and a short AKIA123 value",
        )

    def test_redacts_nested_values_without_changing_non_string_values(self) -> None:
        from hn_digest.redact import redact_value

        secret = "ghp_" + "K" * 24
        value = {
            "summary": f"contains {secret}",
            "items": [f"nested {secret}", 17, None],
            "pair": (f"tuple {secret}", True),
        }
        cleaned = redact_value(value)
        self.assertNotIn(secret, repr(cleaned))
        self.assertEqual(cleaned["items"][1:], [17, None])
        self.assertEqual(cleaned["pair"][1], True)
        self.assertIsInstance(cleaned["pair"], tuple)

    def test_redacted_story_fields_never_reach_generated_public_outputs(self) -> None:
        secret = "AIza" + "L" * 35
        story = sample_story(
            title=f"Headline {secret}",
            url=f"https://example.com/article?key={secret}",
        )
        story["author"] = f"author-{secret}"
        story["article"] = f"Article body mentions {secret}"
        story["summary"] = f"Summary mentions {secret}"
        story["takeaways"] = [f"Takeaway mentions {secret}"]
        story["tags"] = [f"tag-{secret}"]

        connection = connect(self.db_path)
        try:
            save_story(connection, story)
            connection.commit()
            stored = list_stories(connection)[0]
            for field in ("title", "url", "author", "article", "summary"):
                self.assertNotIn(secret, stored[field])
                self.assertIn("[redacted credential]", stored[field])
            self.assertNotIn(secret, repr(stored["takeaways"]))
            self.assertNotIn(secret, repr(stored["tags"]))
        finally:
            connection.close()

        docs_path = self.root / "public"
        render(self.db_path, docs_path)
        for filename in ("index.html", "feed.xml"):
            output = (docs_path / filename).read_text(encoding="utf-8")
            self.assertNotIn(secret, output)
            self.assertIn("[redacted credential]", output)



if __name__ == "__main__":
    unittest.main()
