"""Single local position snapshot with optimistic concurrency."""
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from moomoo import currency_totals


class APIError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Portfolio:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS broker_snapshot (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    revision INTEGER NOT NULL,
                    imported_at TEXT NOT NULL,
                    positions TEXT NOT NULL
                );
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def read_snapshot(db: sqlite3.Connection) -> dict:
        row = db.execute("SELECT * FROM broker_snapshot WHERE id = 1").fetchone()
        positions = json.loads(row["positions"]) if row else []
        return {
            "revision": row["revision"] if row else 0,
            "imported_at": row["imported_at"] if row else None,
            "positions": positions,
            "totals": currency_totals(positions),
        }

    def snapshot(self) -> dict:
        with self.connection() as db:
            return self.read_snapshot(db)

    def replace_snapshot(self, expected: int, positions: list[dict]) -> dict:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = self.read_snapshot(db)
            if previous["revision"] != expected:
                raise APIError(409, "Holdings changed since this preview. Preview the CSV again.")
            if previous["positions"] == positions and previous["revision"]:
                return previous
            db.execute("""
                INSERT INTO broker_snapshot (id, revision, imported_at, positions)
                VALUES (1, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), ?)
                ON CONFLICT(id) DO UPDATE SET revision = excluded.revision,
                    imported_at = excluded.imported_at, positions = excluded.positions
            """, (expected + 1, json.dumps(positions, ensure_ascii=True)))
            return self.read_snapshot(db)
