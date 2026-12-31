"""What people and agents read."""

from __future__ import annotations

import json
from collections import Counter
from importlib.resources import files
from typing import TYPE_CHECKING

from brand_os.models import Belief, Brand, Move, Read, Signal, Weight

if TYPE_CHECKING:
    from brand_os.rehearse import Rehearsal

HISTORY = 20
MOST_SIGNALS = 30  # In one brief; the strongest come first


def _day(value) -> str:
    return f"{value:%b} {value.day}"


def _words(score: float) -> str:
    """Scores are rough, so show them as words."""
    for floor, words in ((1.25, "major gain"), (0.4, "some gain"), (-0.4, "little change")):
        if score >= floor:
            return words
    return "some loss" if score >= -1.25 else "serious loss"


def _source(signal: Signal, quote: str) -> str:
    dated = _day(signal.published) if signal.published else "date unconfirmed"
    standing = f", {signal.triage.standing}" if signal.triage else ""
    return f"- [{signal.title}]({signal.url}) ({signal.source}, {dated}{standing})\n  > {quote}"


def _row(i: int, move: Move, weight: Weight) -> str:
    pick = " **(recommended)**" if i == move.recommended else ""
    return (
        f"| {i + 1}. {move.options[i].action}{pick} | {_words(weight.if_right)} "
        f"| {_words(weight.if_wrong)} | {weight.on_balance(move.confidence):+.1f} |"
    )


def _reactions(move: Move) -> list[str]:
    if not move.reactions:
        return []
    lines = [f"- {r.who} ({r.effect}): {r.says}" for r in move.reactions]
    return ["**Simulated customers.** Imagined, not research.", *lines, ""]


def render(move: Move, evidence: dict[str, Signal], claim: str) -> str:
    lines = [
        f"## {move.title}",
        f"`{move.id}` · {move.owner} decides by {_day(move.decide_by)} · {move.status}",
        *[f"> **Check:** {flag}" for flag in move.flags],
        "",
        f"**What changed.** {move.change}",
        "",
        f"**Why it matters.** {move.stakes}",
        "",
        f"**The bet.** {claim} ({move.confidence:.0%} confident)",
        "",
        "| Option | If the bet is right | If it is wrong | On balance |",
        "| --- | --- | --- | --- |",
        *[_row(i, move, w) for i, w in enumerate(move.weights)],
        "",
    ]
    for i, option in enumerate(move.options):
        lines.append(f"{i + 1}. Right: {option.if_right} Wrong: {option.if_wrong}")
    lines += [
        "",
        f"**Why this one.** {move.why}",
        "",
        f"**The case against.** {move.against}",
        "",
        *_reactions(move),
        f"**Forecast.** {move.forecast.probability:.0%} by {_day(move.review_on)}: "
        f"{move.forecast.claim}",
        "",
        f"**If yes, {move.owner} gets a draft {move.work}.** {move.handoff}",
        "",
        "**Sources**",
        *[_source(evidence[c.signal_id], c.quote) for c in move.citations],
    ]
    if move.reason:
        lines += ["", f"**Decision.** {move.status.capitalize()}: {move.reason}"]
    if move.outcome:
        came = "came true" if move.forecast_came_true else "did not come true"
        lines += ["", f"**Result.** {move.outcome.capitalize()}, forecast {came}: {move.happened}"]
    return "\n".join(lines)


def render_read(read: Read, before: dict[str, Belief]) -> str:
    lines = [f"**The pattern.** {read.pattern}", "", f"**Blind spot.** {read.blind_spot}"]
    if read.overlooked:
        lines += ["", f"**Overlooked moment.** {read.overlooked}"]
    if read.shifts:
        lines += ["", "**Changed our mind**"]
        for shift in read.shifts:
            old = before[shift.belief]
            lines.append(f"- {old.claim} {old.confidence:.0%} → {shift.to:.0%}. {shift.why}")
    return "\n".join([*lines, "", f"**Passed over.** {read.passed_over}"])


def scorecard(moves: list[Move]) -> dict[str, int | float | None]:
    """Does this change decisions, and are its forecasts any good?"""
    status = Counter(m.status for m in moves)
    outcome = Counter(m.outcome for m in moves if m.outcome)
    scored = [
        (m.forecast.probability - m.forecast_came_true) ** 2
        for m in moves
        if m.forecast_came_true is not None
    ]
    return {
        "proposed": len(moves),
        "undecided": status["proposed"],
        "accepted": status["accepted"],
        "edited": status["edited"],
        "declined": status["declined"],
        "already_known": sum(m.already_known for m in moves),
        "reviewed": outcome.total(),
        "worked": outcome["worked"],
        "forecast_error": round(sum(scored) / len(scored), 3) if scored else None,
    }


def _past(move: Move) -> dict:
    fields = {
        *("title", "belief", "status", "reason", "already_known"),
        *("outcome", "happened", "forecast", "forecast_came_true"),
    }
    return move.model_dump(mode="json", include=fields, exclude_none=True)


def brief(
    brand: Brand,
    beliefs: dict[str, Belief],
    signals: list[Signal],
    skipped: int,
    history: list[Move],
    log: list[dict],
    room: int,
    as_of: str,
) -> dict:
    """Everything a writer needs to think with, strongest signals first."""
    pressure = {i: {"supports": [], "weakens": []} for i in beliefs}
    for signal in signals:
        for belief, side in signal.triage.beliefs.items():
            pressure[belief][side].append(signal.id)
    journey = {
        place: {"about": about, "signals": []}
        for place, about in (brand.journey | {"gap": "Fits none of these"}).items()
    }
    for signal in signals:
        if (place := signal.triage.touchpoint) in journey:
            journey[place]["signals"].append(signal.id)
    ranked = sorted(signals, key=lambda s: s.triage.fit * s.triage.fresh, reverse=True)
    return {
        "as_of": as_of,
        "brand": brand.criteria() | {"owners": brand.owners},
        "beliefs": {i: b.model_dump() | pressure[i] for i, b in beliefs.items()},
        "belief_log": log[-HISTORY:],
        "journey": journey,
        "customers": brand.people,
        "facts": brand.facts,
        "past_moves": [_past(m) for m in history[:HISTORY]],
        "track_record": scorecard(history),
        "room_for_moves": room,
        "signals": [s.model_dump(mode="json") for s in ranked[:MOST_SIGNALS]],
        "signals_filtered_out": skipped,
        "signals_not_shown": max(0, len(ranked) - MOST_SIGNALS),
    }


# Rehearsals

ORDERS = {1: "First, what happens", 2: "Second, how others respond", 3: "Third, the new normal"}


def render_rehearsal(show: Rehearsal) -> str:
    told, happened = show.lessons, {e.id: e.what for r in show.rounds for e in r.events}
    happened[show.opening.id] = show.opening.what
    lines = [
        f"## Rehearsal: {show.action}",
        "> **Invented, not evidence.** The players speak for nobody real, and this is one way it "
        "could go.",
        "",
        told.story,
        "",
    ]
    if told.turning_point:
        lines += [f"**Turning point.** {happened[told.turning_point]}", ""]
    lines += [f"**Nobody planned.** {told.surprise}", ""]
    for order, title in ORDERS.items():
        found = [e for e in told.effects if e.order == order]
        if found:
            lines += [f"**{title}**"]
            lines += [f"- {e.what} {e.because} *Watch for:* {e.first_sign}" for e in found]
            lines += [""]
    lines += [f"**Change the plan.** {told.change}", "", f"**Ask first.** {told.ask_first}"]
    if show.notes:
        lines += ["", *[f"> **Check:** {note}" for note in show.notes]]
    return "\n".join(lines)


def replay(show: Rehearsal) -> str:
    page = files("brand_os").joinpath("rehearsal.html").read_text()
    keep = {"id", "name", "wants", "fears", "secret"}
    content = {
        "move": show.action,
        "story": show.lessons.story,
        "turning": show.lessons.turning_point,
        "opening": show.opening.model_dump(),
        "rounds": [r.model_dump() for r in show.rounds],
        "players": [p.model_dump(include=keep) for p in show.players],
    }
    # "<" is escaped so nothing a model wrote can close the script tag
    return page.replace("__DATA__", json.dumps(content, ensure_ascii=False).replace("<", "\\u003c"))
