"""Shared paths, book identity and safety checks for the new-novel commands."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
IDENTITY = ("title", "author", "source_title")


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def parser(description, *, write=False):
    cli = argparse.ArgumentParser(description=description)
    cli.add_argument("book_id", type=int)
    if write:
        cli.add_argument(
            "--apply", action="store_true", help="write after review (default: preview)"
        )
        cli.add_argument(
            "--expect-title", help="exact English title if no identity.json exists"
        )
    return cli


def read(path):
    return path.read_text(encoding="utf-8").strip()


def load(path):
    return json.loads(read(path))


def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def database():
    from config import TranslationConfig
    from db import DatabaseManager
    from logger import Logger

    config = TranslationConfig()
    return DatabaseManager(config, Logger(config))


def identity(book):
    return {key: book.get(key) for key in IDENTITY}


class Workup:
    def __init__(self, args, db=None, root=ROOT):
        self.id = args.book_id
        require(self.id > 0, "Expected a positive book ID")
        self.path = root / "logs" / f"b{self.id}"
        self.db = db or database()
        self.book = self.db.get_book(self.id)
        require(self.book, f"Unknown book {self.id}")
        self.identity = identity(self.book)
        print(f"#{self.id}", self.identity)
        self.manifest = self.path / "identity.json"
        expected = getattr(args, "expect_title", None)
        if expected:
            require(expected == self.book["title"], "Wrong English title")
        if self.manifest.exists():
            require(
                load(self.manifest) == self.record(),
                "Book identity changed. Review identity.json.",
            )
        elif getattr(args, "apply", False):
            require(expected, "Run book_state.py BID --init or supply --expect-title")

    def record(self):
        return {"id": self.id, **self.identity}

    def refresh(self):
        book = self.db.get_book(self.id)
        require(book and identity(book) == self.identity, "Book identity changed")
        return book

    def file(self, name):
        path = Path(name)
        return path if path.is_absolute() else self.path / path

    def scrape(self):
        return self.db.get_book_scrape(self.id, include_toc=True) or {}

    def tasks(self):
        return self.db.list_scrape_tasks(book_id=self.id, limit=None)

    def check_idle(self):
        from translation_status import fetch_status, IDLE_STATUSES
        from t9_client import DEFAULT_URL

        status = fetch_status(DEFAULT_URL, None)
        require(status, "Translation state unknown")
        jobs = status.get("jobs") or {}
        job = jobs.get(str(self.id)) or jobs.get(self.id)
        if job or not jobs:
            current = job or status
            require(
                not current.get("is_running")
                and current.get("status") in IDLE_STATUSES,
                "Translation active or unknown",
            )
        require(
            not any(t["status"] in ("running", "queued") for t in self.tasks()),
            "Wait for the scraper to finish",
        )
