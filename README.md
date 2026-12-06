# HN Digest

[![Tests](https://github.com/vanmassey/hn-digest/actions/workflows/digest.yml/badge.svg)](https://github.com/vanmassey/hn-digest/actions/workflows/digest.yml)

A small, scheduled Hacker News digest. It keeps story data and summaries in a
portable SQLite database, then publishes a static page and Atom feed to GitHub
Pages. Python 3.12+ standard library only; Hacker News and Jina Reader need no
credentials. Summaries are generated locally in Python; no `GITHUB_TOKEN` or
`LLM_API_KEY` is required.

## Run it

```sh
export PYTHONPATH=src
python -m hn_digest run
```

`run` selects the highest-ranked eligible unseen story, extracts its article
with Jina Reader (falling back to the Hacker News title/text), summarizes it
with extractive sentence ranking and keyword selection, stores it in
`digest.db`, and rebuilds `docs/`.

Rebuild the site and feed from the database, without any API calls:

```sh
PYTHONPATH=src python -m hn_digest render
```

The database uses SQLite FTS5 and can be opened directly with tools such as
Datasette. `--db PATH` and `--docs PATH` override the default paths.

## GitHub Pages automation

Enable **Settings -> Pages -> Build and deployment -> Deploy from a branch** and
select the default branch with `/docs` as the folder. The workflow runs on a
five-hour schedule and on demand, then commits any new `digest.db` and `docs/`
output. No model permission or secret is needed.

Secret-shaped cloud and API keys are redacted before story text is stored or published. Common cloud and API key patterns are redacted before story text is stored or published. The summaries select sentences from the source text and may omit context;
follow the source and Hacker News discussion links.

## Tests

The suite uses `unittest` and can also be run with pytest; HTTP calls are mocked:

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
# or: PYTHONPATH=src pytest
```
