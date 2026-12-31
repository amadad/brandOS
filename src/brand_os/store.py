"""The record: what was seen, believed, proposed, decided and learned."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from brand_os.models import (
    Belief,
    Brand,
    Job,
    Message,
    Move,
    Outcome,
    Read,
    Signal,
    Status,
    now,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    brand TEXT NOT NULL, id TEXT NOT NULL, seen_at TEXT NOT NULL, read_at TEXT,
    data TEXT NOT NULL, PRIMARY KEY (brand, id)
);
CREATE TABLE IF NOT EXISTS beliefs (
    brand TEXT NOT NULL, belief TEXT NOT NULL, at TEXT NOT NULL,
    confidence REAL NOT NULL, why TEXT NOT NULL, by TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reads (
    brand TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS moves (
    id TEXT PRIMARY KEY, brand TEXT NOT NULL, created_at TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    move_id TEXT PRIMARY KEY, brand TEXT NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    brand TEXT NOT NULL, key TEXT NOT NULL, at TEXT NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY (brand, key)
);
CREATE TABLE IF NOT EXISTS costs (
    brand TEXT NOT NULL, at TEXT NOT NULL, what TEXT NOT NULL, micro INTEGER NOT NULL
);
"""


class StoreError(RuntimeError):
    pass


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def _rows(self, sql: str, *args) -> list[tuple]:
        with closing(self._connect()) as db:
            return db.execute(sql, args).fetchall()

    # Signals

    def unseen(self, brand: str, signals: list[Signal]) -> list[Signal]:
        seen = {row[0] for row in self._rows("SELECT id FROM signals WHERE brand = ?", brand)}
        return [s for s in signals if s.id not in seen]

    def add_signals(self, brand: str, signals: list[Signal]) -> None:
        at = now().isoformat()
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO signals VALUES (?, ?, ?, NULL, ?)",
                [(brand, s.id, at, s.model_dump_json()) for s in signals],
            )

    def unread(self, brand: str, as_of: datetime) -> list[Signal]:
        rows = self._rows(
            "SELECT data FROM signals WHERE brand = ? AND read_at IS NULL AND seen_at <= ?",
            brand,
            as_of.isoformat(),
        )
        return [Signal.model_validate_json(row[0]) for row in rows]

    def evidence(self, move: Move) -> dict[str, Signal]:
        rows = self._rows("SELECT data FROM signals WHERE brand = ?", move.brand)
        found = [Signal.model_validate_json(row[0]) for row in rows]
        cited = {c.signal_id for c in move.citations}
        return {s.id: s for s in found if s.id in cited}

    # Beliefs

    def beliefs(self, name: str, brand: Brand) -> dict[str, Belief]:
        """The brand file's beliefs, at their latest recorded confidence."""
        latest = dict(
            self._rows(
                "SELECT belief, confidence FROM beliefs WHERE brand = ? ORDER BY rowid", name
            )
        )
        return {
            i: b.model_copy(update={"confidence": latest.get(i, b.confidence)})
            for i, b in brand.beliefs.items()
        }

    def belief_log(self, brand: str) -> list[dict]:
        rows = self._rows(
            "SELECT belief, at, confidence, why, by FROM beliefs WHERE brand = ? ORDER BY rowid",
            brand,
        )
        names = ("belief", "at", "confidence", "why", "by")
        return [dict(zip(names, row, strict=True)) for row in rows]

    def believe(self, brand: str, belief: str, confidence: float, why: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO beliefs VALUES (?, ?, ?, ?, ?, 'owner')",
                (brand, belief, now().isoformat(), confidence, why),
            )

    # Reads and moves

    def add_read(self, brand: str, read: Read, moves: list[Move]) -> None:
        """Save a judgment whole or not at all, so a failure never hides signals."""
        at = now().isoformat()
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO reads VALUES (?, ?, ?)", (brand, at, read.model_dump_json()))
            db.executemany(
                "INSERT INTO beliefs VALUES (?, ?, ?, ?, ?, 'read')",
                [(brand, s.belief, at, s.to, s.why) for s in read.shifts],
            )
            db.executemany(
                "INSERT INTO moves VALUES (?, ?, ?, ?)",
                [(m.id, brand, m.created_at.isoformat(), m.model_dump_json()) for m in moves],
            )
            db.execute(
                "UPDATE signals SET read_at = ? "
                "WHERE brand = ? AND read_at IS NULL AND seen_at <= ?",
                (at, brand, read.as_of.isoformat()),
            )

    def last_read(self, brand: str) -> Read | None:
        rows = self._rows(
            "SELECT data FROM reads WHERE brand = ? ORDER BY rowid DESC LIMIT 1", brand
        )
        return Read.model_validate_json(rows[0][0]) if rows else None

    def moves(self, brand: str) -> list[Move]:
        """Newest first."""
        rows = self._rows("SELECT data FROM moves WHERE brand = ? ORDER BY created_at DESC", brand)
        return [Move.model_validate_json(row[0]) for row in rows]

    def move(self, move_id: str) -> Move:
        rows = self._rows("SELECT data FROM moves WHERE id = ?", move_id)
        if not rows:
            raise StoreError(f"No move {move_id}. Run 'brandos moves BRAND --all' to list them.")
        return Move.model_validate_json(rows[0][0])

    def room(self, brand: str, limit: int) -> int:
        """How many more moves this week allows."""
        since = now() - timedelta(days=7)
        return max(0, limit - sum(m.created_at > since for m in self.moves(brand)))

    def _save(self, move: Move) -> Move:
        with closing(self._connect()) as db, db:
            db.execute("UPDATE moves SET data = ? WHERE id = ?", (move.model_dump_json(), move.id))
        return move

    def decide(self, move_id: str, status: Status, reason: str, already_known: bool) -> Move:
        move = self.move(move_id)
        if move.status != "proposed":
            raise StoreError(f"Move {move_id} was already {move.status}.")
        move.status, move.reason, move.already_known = status, reason, already_known
        move.decided_at = now()
        job = Job(move_id=move.id, brand=move.brand, owner=move.owner, kind=move.work)
        wanted = status != "declined" and not move.options[move.recommended].is_wait
        with closing(self._connect()) as db, db:
            db.execute("UPDATE moves SET data = ? WHERE id = ?", (move.model_dump_json(), move.id))
            if wanted:
                values = (job.move_id, job.brand, job.model_dump_json())
                db.execute("INSERT INTO jobs VALUES (?, ?, ?)", values)
        return move

    def review(self, move_id: str, outcome: Outcome, came_true: bool, happened: str) -> Move:
        move = self.move(move_id)
        if move.status == "proposed":
            raise StoreError(f"Move {move_id} has no decision to review yet.")
        move.outcome, move.forecast_came_true, move.happened = outcome, came_true, happened
        move.reviewed_at = now()
        return self._save(move)

    # Work

    def jobs(self, brand: str) -> list[Job]:
        rows = self._rows("SELECT data FROM jobs WHERE brand = ? ORDER BY rowid", brand)
        return [Job.model_validate_json(row[0]) for row in rows]

    def save_job(self, job: Job) -> None:
        with closing(self._connect()) as db, db:
            values = (job.model_dump_json(), job.move_id)
            db.execute("UPDATE jobs SET data = ? WHERE move_id = ?", values)

    # Messages

    def say(self, brand: str, key: str, owner: str, text: str) -> None:
        """Queue a message once. Saying it again changes nothing."""
        message = Message(key=key, owner=owner, text=text)
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO messages VALUES (?, ?, ?, ?)",
                (brand, key, now().isoformat(), message.model_dump_json()),
            )

    def messages(self, brand: str) -> list[Message]:
        rows = self._rows("SELECT data FROM messages WHERE brand = ? ORDER BY rowid", brand)
        return [Message.model_validate_json(row[0]) for row in rows]

    def mark_sent(self, brand: str, message: Message) -> None:
        done = message.model_copy(update={"sent": True})
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE messages SET data = ? WHERE brand = ? AND key = ?",
                (done.model_dump_json(), brand, message.key),
            )

    # Costs

    def spend(self, brand: str, what: str, micro: int) -> None:
        with closing(self._connect()) as db, db:
            values = (brand, now().isoformat(), what, micro)
            db.execute("INSERT INTO costs VALUES (?, ?, ?, ?)", values)

    def spent(self, brand: str, days: int = 1, leave_out: str = "") -> float:
        """Dollars spent recently, leaving out one kind of cost if asked."""
        since = (now() - timedelta(days=days)).isoformat()
        sql = "SELECT COALESCE(SUM(micro), 0) FROM costs WHERE brand = ? AND at > ? AND what != ?"
        return self._rows(sql, brand, since, leave_out)[0][0] / 1e6
