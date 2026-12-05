from __future__ import annotations

import argparse
from pathlib import Path

from hn_digest.pipeline import run
from hn_digest.render import render


def main() -> None:
    parser = argparse.ArgumentParser(description="Build an automated Hacker News digest.")
    parser.add_argument("command", choices=("run", "render"))
    parser.add_argument("--db", type=Path, default=Path("digest.db"))
    parser.add_argument("--docs", type=Path, default=Path("docs"))
    args = parser.parse_args()

    if args.command == "run":
        story = run(args.db)
        if story:
            print(f"Added: {story['title']}")
        else:
            print("No unseen eligible Hacker News stories found.")
    render(args.db, args.docs)
    if args.command == "render":
        print(f"Rendered digest to {args.docs}")


if __name__ == "__main__":
    main()
