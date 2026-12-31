"""The loop: listen, filter, think, check, ask, and prepare the work."""

from __future__ import annotations

import fcntl
import json
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

from brand_os import jev, reach, report, sense, think, work
from brand_os.judge import Rejected, judge
from brand_os.models import Brand, Move, Read, now
from brand_os.store import Store
from brand_os.treg import TregError

TRIES = 3
FAILURES = (TregError, think.ThinkError, Rejected, reach.AnswerError)
Tell = Callable[[str], None]


class Stopped(RuntimeError):
    """The run cannot go on. The message says why."""


def _spent(store: Store, name: str) -> float:
    """What counts toward the daily limit. A person starts a rehearsal, so it does not."""
    return store.spent(name, leave_out="rehearse")


def scan(name: str, brand: Brand, store: Store, tell: Tell) -> int:
    """Hear what is new and label it. Return how many signals are worth reading."""
    found, errors, cost = sense.collect(brand)
    store.spend(name, "listen", cost)
    new = store.unseen(name, found)
    labelled, missed, price = jev.triage(brand, new)
    store.spend(name, "filter", price)
    for error in errors + missed:
        tell(f"Failed: {error}")
    if new and not labelled:
        raise TregError("Every label failed. Nothing was saved, so the next scan looks again.")
    store.add_signals(name, [jev.forget_strangers(s) for s in labelled])
    kept = sum(map(jev.worth_reading, labelled))
    tell(f"{len(labelled)} new signals, {kept} worth reading. ${(cost + price) / 1e6:.4f}")
    return kept


def brief(name: str, brand: Brand, store: Store) -> dict:
    as_of = now()
    unread = store.unread(name, as_of)
    kept = [s for s in unread if jev.worth_reading(s)]
    return report.brief(
        brand,
        store.beliefs(name, brand),
        kept,
        len(unread) - len(kept),
        store.moves(name),
        store.belief_log(name),
        store.room(name, brand.max_moves_per_week),
        as_of.isoformat(),
    )


def submit(name: str, brand: Brand, store: Store, read: Read) -> list[Move]:
    """Check, weigh and react to a judgment, then save it. Save nothing if it fails."""
    signals = [s for s in store.unread(name, read.as_of) if jev.worth_reading(s)]
    if not signals:
        raise Rejected("There is nothing unread as of that brief.")
    room = store.room(name, brand.max_moves_per_week)
    moves, cost = judge(read, name, brand, store.beliefs(name, brand), signals, room)
    store.spend(name, "check", cost)
    reactions, cost = think.react(brand, read.moves)
    store.spend(name, "react", cost)
    for move, said in zip(moves, reactions, strict=True):
        move.reactions = said
        if put_off := [r.who for r in said if r.effect == "put off"]:
            move.flags.append(f"Would put off, in simulation: {', '.join(put_off)}")
    store.add_read(name, read, moves)
    return moves


def reason(name: str, brand: Brand, store: Store, tell: Tell) -> tuple[Read, list[Move]]:
    """Think about everything unread. Rejected work goes back with the reasons."""
    packet = brief(name, brand, store)
    prompt = json.dumps(packet, ensure_ascii=False)
    notes = ""
    for attempt in range(1, TRIES + 1):
        left = brand.daily_budget - _spent(store, name)
        if left <= 0:
            raise Stopped("The daily budget ran out while thinking.")
        read, cost = think.ask(
            think.guide(), prompt + notes, Read, model=think.THINKER, dollars=left
        )
        store.spend(name, "think", cost)
        read = Read.model_validate(read.model_dump() | {"as_of": packet["as_of"]})
        try:
            return read, submit(name, brand, store, read)
        except Rejected as error:
            tell(f"Attempt {attempt} was sent back:\n{error}")
            if attempt == TRIES:
                raise
            notes = (
                f"\n\nYour last answer:\n{read.model_dump_json()}\n\nIt was refused:\n{error}\n\n"
                "Fix the reasoning, cite better evidence, or drop the item. Do not reword to pass."
            )
    raise AssertionError("unreachable")


def prepare(name: str, brand: Brand, store: Store, home: Path, tell: Tell) -> None:
    """Draft everything approved. One failure does not hold up the rest."""
    failed = []
    for job in store.jobs(name):
        if job.status != "queued":
            continue
        try:
            folder = home / "work" / name / job.move_id
            path, cost = work.make(brand, store.move(job.move_id), folder)
        except (TregError, think.ThinkError, OSError) as error:
            failed.append(f"{job.move_id}: {error}")
            continue
        store.spend(name, "draft", cost)
        store.save_job(job.model_copy(update={"status": "ready", "path": str(path)}))
        tell(f"Draft ready: {path}")
    if failed:
        raise think.ThinkError("Some drafts failed and will be tried again. " + "; ".join(failed))


def _watch_and_think(name: str, brand: Brand, store: Store, tell: Tell) -> None:
    scan(name, brand, store, tell)
    if any(map(jev.worth_reading, store.unread(name, now()))):
        before = store.beliefs(name, brand)
        read, _ = reason(name, brand, store, tell)
        tell(report.render_read(read, before))


@contextmanager
def _alone(home: Path, name: str):
    """Two runs at once would ask and pay twice."""
    with (home / f"{name}.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise Stopped("Another run is in progress.") from error
        yield


def run(name: str, brand: Brand, store: Store, home: Path, tell: Tell) -> None:
    """One heartbeat. Quiet unless something matters, and never quiet about a failure."""
    with _alone(home, name):
        if (spent := _spent(store, name)) >= brand.daily_budget:
            raise Stopped(f"${spent:.2f} spent in a day; the limit is ${brand.daily_budget:.2f}.")
        failed = []
        for step in (
            lambda: prepare(name, brand, store, home, tell),
            lambda: _watch_and_think(name, brand, store, tell),
        ):
            try:
                step()
            except (*FAILURES, Stopped) as error:
                failed.append(str(error))
        if failed:
            text = f"Brand OS could not finish today's run for {brand.name}: {'; '.join(failed)}"
            store.say(name, f"failed:{now():%Y-%m-%d}", next(iter(brand.owners)), text[:600])
        reach.queue_messages(name, store)
        reach.deliver(name, brand, store)
        if failed:
            raise Stopped("\n".join(failed))
