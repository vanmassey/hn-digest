from __future__ import annotations

import html
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

from hn_digest.db import connect, list_stories


ATOM_NS = "http://www.w3.org/2005/Atom"
ET.register_namespace("", ATOM_NS)


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


def _page(stories: list[dict]) -> str:
    cards = []
    for story in stories:
        tags = " ".join(
            f'<span class="tag">{_e(tag)}</span>' for tag in story["tags"]
        )
        takeaways = "".join(f"<li>{_e(item)}</li>" for item in story["takeaways"])
        date = _e(story["published_at"][:10])
        cards.append(
            f"""
      <article class="story">
        <p class="meta">{date} | {_e(story["score"])} points | {_e(story["author"])}</p>
        <h2><a href="{_e(story["url"])}">{_e(story["title"])}</a></h2>
        <p class="tags">{tags}</p>
        <p>{_e(story["summary"])}</p>
        <ul>{takeaways}</ul>
        <p class="discussion"><a href="{_e(story["hn_url"])}">Discuss on Hacker News -&gt;</a></p>
      </article>"""
        )
    content = "\n".join(cards) or '<p class="empty">No stories yet. Check back after the next run.</p>'
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="A concise, automated digest of technical stories from Hacker News.">
  <title>HN Digest</title>
  <style>
    :root {{ color-scheme: light dark; --bg: #fff; --fg: #222; --muted: #666; --line: #ddd; --tag: #eef2ff; --link: #0756a5; }}
    @media (prefers-color-scheme: dark) {{ :root {{ --bg: #17191c; --fg: #e6e6e6; --muted: #aaa; --line: #383b40; --tag: #252e45; --link: #8ab4f8; }} }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.65 system-ui, sans-serif; }}
    main {{ max-width: 760px; margin: 0 auto; padding: 2rem 1.25rem 4rem; }}
    header {{ border-bottom: 1px solid var(--line); margin-bottom: 2rem; padding-bottom: 1rem; }}
    h1 {{ font-size: 2rem; margin: 0; }}
    h2 {{ font-size: 1.3rem; line-height: 1.35; margin: .25rem 0; }}
    a {{ color: var(--link); }}
    .notice, .meta, .discussion {{ color: var(--muted); font-size: .9rem; }}
    .notice {{ margin: .3rem 0; }}
    .story {{ border-bottom: 1px solid var(--line); padding: 1rem 0 1.5rem; }}
    .meta, .tags {{ margin: 0; }}
    .tag {{ background: var(--tag); border-radius: 999px; display: inline-block; font-size: .8rem; margin: .25rem .25rem .25rem 0; padding: .05rem .6rem; }}
    ul {{ padding-left: 1.4rem; }}
    .empty {{ color: var(--muted); }}
  </style>
</head>
<body>
  <main>
    <header>
      <h1>HN Digest</h1>
      <p class="notice">An automated digest experiment. Summaries extract sentences from each source; read the original.</p>
      <p><a href="feed.xml">Atom feed</a></p>
    </header>
{content}
  </main>
</body>
</html>
"""


def _atom(stories: list[dict]) -> bytes:
    now = datetime.now(timezone.utc).isoformat()
    feed = ET.Element(f"{{{ATOM_NS}}}feed")
    ET.SubElement(feed, f"{{{ATOM_NS}}}id").text = "urn:hn-digest:feed"
    ET.SubElement(feed, f"{{{ATOM_NS}}}title").text = "HN Digest"
    ET.SubElement(feed, f"{{{ATOM_NS}}}updated").text = (
        stories[0]["published_at"] if stories else now
    )
    ET.SubElement(feed, f"{{{ATOM_NS}}}link", href="index.html")
    for story in stories:
        entry = ET.SubElement(feed, f"{{{ATOM_NS}}}entry")
        ET.SubElement(entry, f"{{{ATOM_NS}}}id").text = (
            f"tag:news.ycombinator.com,2020:{story['id']}"
        )
        ET.SubElement(entry, f"{{{ATOM_NS}}}title").text = story["title"]
        ET.SubElement(entry, f"{{{ATOM_NS}}}link", href=story["url"])
        ET.SubElement(entry, f"{{{ATOM_NS}}}updated").text = story["published_at"]
        ET.SubElement(entry, f"{{{ATOM_NS}}}published").text = story["published_at"]
        ET.SubElement(entry, f"{{{ATOM_NS}}}summary").text = story["summary"]
        details = story["summary"] + "\n\n" + "\n".join(
            f"- {item}" for item in story["takeaways"]
        )
        ET.SubElement(entry, f"{{{ATOM_NS}}}content", type="text").text = details
        ET.SubElement(
            entry,
            f"{{{ATOM_NS}}}link",
            href=story["hn_url"],
            rel="related",
            title="Hacker News discussion",
        )
        for tag in story["tags"]:
            ET.SubElement(entry, f"{{{ATOM_NS}}}category", term=tag)
    return ET.tostring(feed, encoding="utf-8", xml_declaration=True)


def render(db_path: str | Path = "digest.db", docs_path: str | Path = "docs") -> None:
    connection: sqlite3.Connection = connect(db_path)
    try:
        stories = list_stories(connection)
    finally:
        connection.close()
    output = Path(docs_path)
    output.mkdir(parents=True, exist_ok=True)
    (output / "index.html").write_text(_page(stories), encoding="utf-8")
    (output / "feed.xml").write_bytes(_atom(stories[:25]))
