"""Hold a Read to the rules before anyone sees it."""

from __future__ import annotations

import re

from brand_os import jev
from brand_os.models import Belief, Brand, Citation, Move, Read, Signal

MIN_QUOTE = 20
MAX_SHIFT = 0.15  # One week of news should rarely overturn a belief
MAX_SHIFT_ONE_SOURCE = 0.05
CLOSE_CALL = 0.25


class Rejected(ValueError):
    """The Read broke a rule. The message says what to fix."""


def _plain(text: str) -> str:
    """Words only, so spacing, case, markup and quote marks cannot break a match."""
    return " ".join(re.findall(r"\w+", text.lower()))


def _check_quotes(citations: list[Citation], signals: dict[str, Signal]) -> list[str]:
    found = []
    for cited in citations:
        signal = signals.get(cited.signal_id)
        quote = _plain(cited.quote)
        if signal is None:
            found.append(f"cites unknown signal {cited.signal_id}")
        elif len(quote) < MIN_QUOTE or quote not in _plain(f"{signal.title} {signal.text}"):
            found.append(f"quote is not in signal {cited.signal_id}: {cited.quote!r}")
    return found


def structure(
    read: Read, brand: Brand, beliefs: dict[str, Belief], signals: dict[str, Signal], room: int
) -> list[str]:
    """Rules that need no model."""
    found = []
    if len(read.moves) > room:
        found.append(f"{len(read.moves)} moves proposed, but there is room for {room} this week")
    if len({s.belief for s in read.shifts}) != len(read.shifts):
        found.append("a belief can shift only once in a read")
    for i, shift in enumerate(read.shifts):
        where = f"shifts[{i}]"
        found += [f"{where} {p}" for p in _check_quotes(shift.citations, signals)]
        if shift.belief not in beliefs:
            found.append(f"{where} belief must be one of {sorted(beliefs)}")
            continue
        size = abs(shift.to - beliefs[shift.belief].confidence)
        if size < 0.01:
            found.append(f"{where} does not change the belief")
        sources = {signals[c.signal_id].source for c in shift.citations if c.signal_id in signals}
        limit, basis = (
            (MAX_SHIFT, "in one read")
            if len(sources) > 1
            else (MAX_SHIFT_ONE_SOURCE, "on a single source")
        )
        if size > limit + 1e-9:
            found.append(f"{where} moves {size:.2f}; at most {limit} {basis}")
    for i, move in enumerate(read.moves):
        where = f"moves[{i}]"
        found += [f"{where} {p}" for p in _check_quotes(move.citations, signals)]
        if move.belief not in beliefs:
            found.append(f"{where} belief must be one of {sorted(beliefs)}")
        if sum(o.is_wait for o in move.options) != 1:
            found.append(f"{where} needs exactly one wait option")
        if move.recommended >= len(move.options):
            found.append(f"{where} recommends an option that does not exist")
        if move.owner not in brand.owners:
            found.append(f"{where} owner must be one of {sorted(brand.owners)}")
        if move.decide_in_days >= move.forecast.check_in_days:
            found.append(f"{where} must be decided before its forecast is checked")
    return found


def weighing_flags(move: Move) -> list[str]:
    """Say so when the arithmetic and the writer disagree."""
    scores = [w.on_balance(move.confidence) for w in move.weights]
    pick, best = scores[move.recommended], max(scores)
    if move.best != move.recommended and best - pick >= CLOSE_CALL:
        return [f"Option {move.best + 1} weighs better than the one recommended"]
    rivals = [s for i, s in enumerate(scores) if i != move.recommended]
    if abs(pick - max(rivals)) < CLOSE_CALL:
        return ["Too close to call on these outcomes"]
    return []


def evidence_flags(cited: list[Signal]) -> list[str]:
    standings = {s.triage.standing for s in cited if s.triage}
    flags = []
    if "alleged" in standings:
        only = " only" if standings == {"alleged"} else ""
        flags.append(f"Unconfirmed: rests{only} on an allegation")
    if standings and standings <= {"opinion"}:
        flags.append("Rests only on opinion or marketing")
    if len({s.source for s in cited}) == 1:
        flags.append("Rests on a single source")
    if not any(s.full_text for s in cited):
        flags.append("Judged from snippets, not full articles")
    return flags


def judge(
    read: Read,
    name: str,
    brand: Brand,
    beliefs: dict[str, Belief],
    signals: list[Signal],
    room: int,
) -> tuple[list[Move], int]:
    """Check a Read and weigh its moves. Raise Rejected with everything to fix."""
    by_id = {s.id: s for s in signals}
    if problems := structure(read, brand, beliefs, by_id, room):
        raise Rejected("\n".join(problems))

    problems, moves, total = [], [], 0
    for i, shift in enumerate(read.shifts):
        belief = beliefs[shift.belief]
        quotes = [c.quote for c in shift.citations]
        bad, micro = jev.check_shift(belief, shift.to > belief.confidence, quotes)
        total += micro
        problems += [f"shifts[{i}] {p}" for p in bad]
    after = {s.belief: s.to for s in read.shifts}
    for i, draft in enumerate(read.moves):
        cited = [by_id[c.signal_id] for c in draft.citations]
        bad, flags, micro = jev.check_move(brand, draft, cited)
        total += micro
        if bad:
            problems += [f"moves[{i}] {p}" for p in bad]
            continue
        belief = beliefs[draft.belief]
        weights, micro = jev.weigh(brand, belief, draft.options)
        total += micro
        move = Move(
            **draft.model_dump(),
            brand=name,
            confidence=after.get(draft.belief, belief.confidence),
            weights=weights,
        )
        move.flags = evidence_flags(cited) + flags + weighing_flags(move)
        moves.append(move)
    if problems:
        raise Rejected("\n".join(problems))
    return moves, total
