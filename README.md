# HN Digest

A small, scheduled Hacker News digest. It keeps story data and summaries in a
portable SQLite database, then publishes a static page and Atom feed to GitHub
Pages. Python 3.12+ standard library only; Hacker News and Jina Reader need no
credentials. GitHub Models uses the workflow's `GITHUB_TOKEN`.

## Run it

```sh
export PYTHONPATH=src
export GITHUB_TOKEN=...
python -m hn_digest run
```

`run` selects the highest-ranked eligible unseen story, extracts its article
with Jina Reader (falling back to the Hacker News title/text), summarizes it
with GitHub Models, stores it in `digest.db`, and rebuilds `docs/`.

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
output. Allow the repository's `GITHUB_TOKEN` to access GitHub Models, or
provide a token with Models access as a repository Actions secret named
`GITHUB_TOKEN`.

The generated summaries are experimental and may be incorrect; follow the
source and Hacker News discussion links.

## Tests

The suite uses `unittest` and can also be run with pytest; HTTP calls are mocked:

```sh
PYTHONPATH=src python -m unittest discover -s tests -v
# or: PYTHONPATH=src pytest
```
