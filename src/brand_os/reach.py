"""Short messages out, plain answers back. No screen needed."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
from datetime import date

from brand_os.models import Brand, Move, now
from brand_os.store import Store, StoreError

SEND = "BRANDOS_SEND"
VERBS = {
    "yes": {"yes", "y", "ok", "okay", "approve"},
    "no": {"no", "n", "pass", "decline"},
    "edit": {"change", "edit"},
    "happened": {"happened"},
    "didnt": {"didnt", "didn't", "didn’t"},
    "used": {"used"},
    "dropped": {"dropped", "unused"},
}
OUTCOMES = {"worked", "mixed", "failed"}


class AnswerError(ValueError):
    pass


def ask_text(move: Move) -> str:
    option = move.options[move.recommended]
    warning = f"\nCheck: {move.flags[0]}." if move.flags else ""
    return (
        f"{move.title}\n\n{move.change}\n\nDo: {option.action}\nIf right: {option.if_right}\n"
        f"If wrong: {option.if_wrong}\nAgainst: {move.against}{warning}\n\n"
        f"Reply yes, no, or change and what to change, by {move.decide_by:%b} "
        f"{move.decide_by.day}. [{move.id}]"
    )


def queue_messages(name: str, store: Store, today: date | None = None) -> None:
    """Say whatever is new. Each thing is said once."""
    today = today or now().date()
    moves = {m.id: m for m in store.moves(name)}
    for move in reversed(moves.values()):
        if move.status == "proposed":
            store.say(name, f"move:{move.id}", move.owner, ask_text(move))
            if move.decide_by < today:
                text = f"Still waiting on you: {move.title}. Reply yes or no. [{move.id}]"
                store.say(name, f"late:{move.id}", move.owner, text)
        elif move.outcome is None and move.review_on <= today:
            text = (
                f"Did this happen? {move.forecast.claim}\n\nReply happened or didnt, then worked, "
                f"mixed or failed for '{move.title}', and a few words why. [{move.id}]"
            )
            store.say(name, f"due:{move.id}", move.owner, text)
    for job in store.jobs(name):
        if job.status == "ready":
            title = moves[job.move_id].title
            text = f"Draft ready: {title}\n{job.path}\n\nReply used or dropped. [{job.move_id}]"
            store.say(name, f"ready:{job.move_id}", job.owner, text)


def deliver(name: str, brand: Brand, store: Store) -> int:
    """Send waiting messages through the owner's own command. Does nothing until live."""
    if not brand.live or not (send := os.getenv(SEND)):
        return 0
    count = 0
    for message in store.messages(name):
        if message.sent:
            continue
        env = os.environ | {"BRANDOS_TO": message.owner}
        done = subprocess.run(shlex.split(send), input=message.text, text=True, env=env, timeout=60)
        if done.returncode:
            raise AnswerError(f"{SEND} failed; the message stays in the outbox")
        store.mark_sent(name, message)
        count += 1
    return count


def _waiting(name: str, store: Store, verb: str) -> list[str]:
    """Which moves could this answer be about?"""
    if verb in ("used", "dropped"):
        return [j.move_id for j in store.jobs(name) if j.status == "ready"]
    moves = store.moves(name)
    if verb in ("happened", "didnt"):
        return [m.id for m in moves if m.status != "proposed" and m.outcome is None]
    return [m.id for m in moves if m.status == "proposed"]


def answer(name: str, store: Store, text: str) -> str:
    """Record a plain reply. Refuse to guess when it is unclear."""
    ids = {m.id for m in store.moves(name)}
    named = [word for word in re.findall(r"\b[0-9a-f]{8}\b", text.lower()) if word in ids]
    rest = re.sub(r"\[?\b[0-9a-f]{8}\b\]?", " ", text, flags=re.I) if named else text
    first, _, reason = " ".join(rest.split()).partition(" ")
    word = first.lower().strip(".,:;!")
    verb = next((v for v, words in VERBS.items() if word in words), None)
    if verb is None:
        raise AnswerError("Start with yes, no, change, happened, didnt, used or dropped.")
    waiting = _waiting(name, store, verb)
    if len(set(named)) > 1 or (not named and len(waiting) != 1):
        choices = ", ".join(waiting) or "nothing is waiting"
        raise AnswerError(f"Which one? Add its id: {choices}")
    move_id = named[0] if named else waiting[0]
    reason = reason.strip(" ,:;-")
    try:
        if verb in ("yes", "no", "edit"):
            if verb == "edit" and not reason:
                raise AnswerError("Say what to change.")
            status = {"yes": "accepted", "no": "declined", "edit": "edited"}[verb]
            move = store.decide(move_id, status, reason or "No reason given", False)
            return f"{move.status.capitalize()}: {move.title}"
        if verb in ("used", "dropped"):
            job = next((j for j in store.jobs(name) if j.move_id == move_id), None)
            if job is None or job.status != "ready":
                raise AnswerError(f"No draft is ready for {move_id}.")
            store.save_job(job.model_copy(update={"status": verb}))
            return f"Noted: {verb}."
        result, _, happened = reason.partition(" ")
        result = result.lower().strip(".,:;")
        if result not in OUTCOMES:
            result, happened = "unclear", reason
        happened = happened.strip(" ,:;-") or "No detail given"
        move = store.review(move_id, result, verb == "happened", happened)
        return f"Recorded: {move.outcome}."
    except StoreError as error:
        raise AnswerError(str(error)) from error
