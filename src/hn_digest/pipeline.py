from __future__ import annotations

import html
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from hn_digest.db import connect, save_story, story_exists


HN_API = "https://hacker-news.firebaseio.com/v0"
JINA_READER = "https://r.jina.ai/"
HTTP_TIMEOUT = 20
MAX_ARTICLE_CHARS = 30_000
SUMMARY_SENTENCES = 3
MAX_TAGS = 5

_STOP_WORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because been
    before being below between both but by can could did do does doing down during
    each few for from further had has have having he her here hers herself him
    himself his how i if in into is it its itself just me more most my myself no
    nor not of off on once only or other our ours ourselves out over own same she
    should so some such than that the their theirs them themselves then there
    these they this those through to too under until up very was we were what when
    where which while who whom why will with would you your yours yourself
    yourselves also using use used uses one two three may might must need new
    like make made get gets got via based article articles clean content
    technical text summary unrelated navigation links implementation allows
    """.split()
)
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9+#.-]*|\d+(?:\.\d+)*")
_SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9“\"'(])")


def _read_url(request: Request, timeout: int = HTTP_TIMEOUT) -> str:
    with urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8")


def fetch_json(url: str) -> Any:
    request = Request(url, headers={"User-Agent": "hn-digest/0.1"})
    try:
        return json.loads(_read_url(request))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Unable to fetch Hacker News data from {url}: {exc}") from exc


def _valid_article_url(value: Any) -> bool:
    if not isinstance(value, str) or any(character.isspace() for character in value):
        return False
    try:
        parsed = urlsplit(value)
        return (
            parsed.scheme.lower() in {"http", "https"}
            and bool(parsed.hostname)
            and not parsed.path.lower().endswith(".pdf")
        )
    except ValueError:
        return False


def _fallback_article(item: dict[str, Any]) -> str:
    title = item.get("title", "Untitled")
    text = item.get("text", "")
    if isinstance(text, str):
        text = re.sub(r"<[^>]*>", " ", text)
        text = " ".join(html.unescape(text).split())
    title = html.unescape(str(title))
    return f"# {title}\n\n{text}".strip()


def fetch_article(url: str, item: dict[str, Any]) -> str:
    reader_url = JINA_READER + quote(url, safe=":/?=&%+;,@!$'()*~-._")
    request = Request(
        reader_url,
        headers={"User-Agent": "hn-digest/0.1", "Accept": "text/plain"},
    )
    try:
        article = _read_url(request, timeout=12).strip()
        if article:
            return article[:MAX_ARTICLE_CHARS]
    except (HTTPError, URLError, TimeoutError, UnicodeDecodeError):
        pass
    return _fallback_article(item)


def _clean_markdown(markdown: str) -> str:
    text = re.sub(r"(?s)```.*?```|~~~.*?~~~", " ", markdown)
    text = re.sub(r"(?m)^[ \t]*#{1,6}[ \t]+.*$", " ", text)
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\[[^\]]*\]", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(
        r"(?m)^[ \t]*(?:#{1,6}[ \t]*|>[ \t]*|[-*+][ \t]+|\d+[.)][ \t]+)",
        "",
        text,
    )
    text = re.sub(r"(?m)^[ \t]*(?:[-|: ]{3,})[ \t]*$", " ", text)
    text = re.sub(
        r"(?im)^[ \t]*(?:title|url source|published time|markdown content):[ \t]*.*$",
        " ",
        text,
    )
    text = re.sub(r"[*_~]{1,3}", "", text)
    return " ".join(html.unescape(text).split())


def _words(text: str) -> list[str]:
    return [
        word.lower().strip(".")
        for word in _WORD_RE.findall(text)
        if word.lower().strip(".") not in _STOP_WORDS
    ]


def _sentence_candidates(markdown: str) -> list[str]:
    cleaned = _clean_markdown(markdown)
    sentences = []
    seen = set()
    for candidate in _SENTENCE_BREAK_RE.split(cleaned):
        sentence = candidate.strip(" \t\r\n-")
        words = _WORD_RE.findall(sentence)
        normalized = sentence.casefold()
        if len(words) >= 3 and normalized not in seen:
            sentences.append(sentence)
            seen.add(normalized)
    if not sentences and cleaned:
        sentences.append(cleaned)
    return sentences


def _sentence_keywords(sentence: str) -> set[str]:
    return set(_words(sentence))


def _sentence_score(
    sentence: str,
    index: int,
    total_sentences: int,
    frequencies: dict[str, int],
    title_words: set[str],
) -> float:
    words = _words(sentence)
    if not words:
        return 0.0
    count = max(1, sum(frequencies.values()))
    lexical_score = sum(
        1 + math.log((count + 1) / (frequencies[word] + 1))
        for word in set(words)
    )
    title_score = 1.5 * len(set(words) & title_words)
    technical_score = 0.5 * bool(re.search(r"\d|[A-Z]{2,}", sentence))
    position_score = 0.25 * (1 - index / max(1, total_sentences))
    return (
        (lexical_score + title_score + technical_score) / math.sqrt(len(words))
        + position_score
    )


def summarize(article: str, title: str) -> dict[str, Any]:
    sentences = _sentence_candidates(article)
    if not sentences:
        sentences = [title.strip() or "No article text was available."]

    frequencies: dict[str, int] = {}
    first_occurrence: dict[str, int] = {}
    for index, word in enumerate(_words(" ".join(sentences))):
        frequencies[word] = frequencies.get(word, 0) + 1
        first_occurrence.setdefault(word, index)
    title_words = set(_words(title))
    scores = [
        _sentence_score(sentence, index, len(sentences), frequencies, title_words)
        for index, sentence in enumerate(sentences)
    ]

    ranked = sorted(
        range(len(sentences)), key=lambda index: scores[index], reverse=True
    )
    selected: list[int] = []
    selected_keywords: list[set[str]] = []
    for index in ranked:
        keywords = _sentence_keywords(sentences[index])
        if any(
            len(keywords & previous) / max(1, len(keywords | previous)) > 0.65
            for previous in selected_keywords
        ):
            continue
        selected.append(index)
        selected_keywords.append(keywords)
        if len(selected) == SUMMARY_SENTENCES:
            break
    if len(selected) < SUMMARY_SENTENCES:
        selected.extend(
            index for index in ranked if index not in selected
        )
        selected = selected[:SUMMARY_SENTENCES]

    summary = " ".join(sentences[index] for index in sorted(selected))
    tag_candidates = [
        word
        for word in dict.fromkeys(_words(title))
        if word in frequencies
    ]
    tag_candidates.extend(
        word
        for word in sorted(
            frequencies,
            key=lambda word: (-frequencies[word], first_occurrence.get(word, 0)),
        )
        if word not in tag_candidates
    )
    tags = tag_candidates[:MAX_TAGS]
    return {
        "summary": summary,
        "takeaways": [sentences[index] for index in selected],
        "tags": tags,
    }


def _timestamp(value: Any) -> str:
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return datetime.now(timezone.utc).isoformat()


def run(db_path: str | Path = "digest.db") -> dict[str, Any] | None:
    connection = connect(db_path)
    try:
        story_ids = fetch_json(f"{HN_API}/topstories.json")
        if not isinstance(story_ids, list):
            raise RuntimeError("Hacker News returned an invalid top stories list.")
        for story_id in story_ids:
            if not isinstance(story_id, int) or story_exists(connection, story_id):
                continue
            item = fetch_json(f"{HN_API}/item/{story_id}.json")
            if (
                not isinstance(item, dict)
                or item.get("type") != "story"
                or item.get("dead")
                or item.get("deleted")
                or not _valid_article_url(item.get("url"))
            ):
                continue
            if story_exists(connection, story_id, item["url"]):
                continue
            title = str(item.get("title") or "Untitled")
            article = fetch_article(item["url"], item)
            summary = summarize(article, title)
            story = {
                "id": story_id,
                "title": title,
                "url": item["url"],
                "hn_url": f"https://news.ycombinator.com/item?id={story_id}",
                "author": str(item.get("by") or ""),
                "score": int(item.get("score") or 0),
                "published_at": _timestamp(item.get("time")),
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "article": article,
                **summary,
            }
            save_story(connection, story)
            connection.commit()
            return story
        return None
    finally:
        connection.close()
