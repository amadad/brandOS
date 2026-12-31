"""An agent that watches the world for a brand and lines up what to do next."""

from __future__ import annotations

import json
import os
from collections import Counter
from enum import StrEnum
from pathlib import Path
from typing import Annotated, NoReturn

import typer
import yaml
from pydantic import ValidationError

from brand_os import brain, reach, rehearse, report, think
from brand_os.models import Brand, Read, load_brand, now
from brand_os.store import Store, StoreError

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)

BrandName = Annotated[str, typer.Argument(help="Brand file name, without .yml")]
MoveId = Annotated[str, typer.Argument(help="Move id")]


class Verdict(StrEnum):
    yes = "yes"
    edit = "edit"
    no = "no"


class Result(StrEnum):
    worked = "worked"
    mixed = "mixed"
    failed = "failed"
    unclear = "unclear"


STATUS = {Verdict.yes: "accepted", Verdict.edit: "edited", Verdict.no: "declined"}


def _fail(message: str) -> NoReturn:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(1)


def _note(message: str) -> None:
    typer.echo(message, err=True)


def _home() -> Path:
    return Path(os.getenv("BRANDOS_HOME", "~/.brand-os")).expanduser()


def _store() -> Store:
    return Store(_home() / "brandos.db")


def _brand(name: str) -> Brand:
    path = _home() / "brands" / f"{name}.yml"
    if not path.is_file():
        _fail(f"No brand file at {path}. Start from examples/brand.yml.")
    try:
        return load_brand(path)
    except (ValidationError, yaml.YAMLError) as error:
        _fail(f"{path} is not valid.\n{error}")


def _show(store: Store, move) -> str:
    belief = _brand(move.brand).beliefs.get(move.belief)
    claim = belief.claim if belief else move.belief
    return report.render(move, store.evidence(move), claim)


# The loop


@app.command()
def run(brand: BrandName) -> None:
    """Listen, think, ask and draft, once. Messages wait in the outbox unless live."""
    config, store = _brand(brand), _store()
    try:
        brain.run(brand, config, store, _home(), typer.echo)
    except (*brain.FAILURES, brain.Stopped) as error:
        _fail(str(error))


@app.command()
def outbox(brand: BrandName) -> None:
    """Show messages that have not been sent."""
    waiting = [m for m in _store().messages(brand) if not m.sent]
    for message in waiting:
        typer.echo(f"To {message.owner}:\n{message.text}\n{'-' * 40}")
    if not waiting:
        typer.echo("Nothing waiting.")


@app.command()
def answer(
    brand: BrandName,
    text: Annotated[str, typer.Argument(help="For example: 'yes' or 'no, wrong quarter'")],
) -> None:
    """Record a plain reply to a message."""
    _brand(brand)
    try:
        typer.echo(reach.answer(brand, _store(), text))
    except reach.AnswerError as error:
        _fail(str(error))


@app.command()
def work(brand: BrandName) -> None:
    """Draft whatever has been approved, and list all work."""
    config, store = _brand(brand), _store()
    try:
        brain.prepare(brand, config, store, _home(), _note)
    except brain.FAILURES as error:
        _fail(str(error))
    for job in store.jobs(brand):
        typer.echo(f"{job.move_id}  {job.status:<8} {job.kind:<9} {job.owner}  {job.path or ''}")


# Before a big decision


@app.command("rehearse")
def rehearse_move(
    move_id: MoveId,
    option: Annotated[int | None, typer.Option(help="Option number, if not the pick")] = None,
    rounds: Annotated[int, typer.Option(help="How many periods to act out")] = 4,
    horizon: Annotated[str, typer.Option(help="How far ahead to look")] = "1 year",
    event: Annotated[str | None, typer.Option(help="Replay the last one with this added")] = None,
    at: Annotated[int, typer.Option(help="The round the event lands in")] = 2,
) -> None:
    """Act a move out with invented players. Takes minutes, and changes no belief."""
    store = _store()
    try:
        move = store.move(move_id)
        config = _brand(move.brand)
        if event:
            show = rehearse.rewind(rehearse.load(move_id, _home()), at)
        else:
            chosen = move.recommended if option is None else option - 1
            _note("Casting the players...")
            show = rehearse.cast(move.brand, config, move, chosen, rounds, horizon)
        try:
            rehearse.play(show, config, move, _note, event)
        finally:
            store.spend(move.brand, "rehearse", show.micro)
    except (StoreError, rehearse.RehearsalError, think.ThinkError) as error:
        _fail(str(error))
    page = rehearse.save(show, _home())
    typer.echo(report.render_rehearsal(show))
    _note(f"\nReplay: {page}\nPlayers: {'; '.join(f'{p.id} {p.name}' for p in show.players)}")
    _note(f"Cost: ${show.micro / 1e6:.2f} at list price")


@app.command()
def question(
    move_id: MoveId,
    player: Annotated[str, typer.Argument(help="Player id or part of a name")],
    text: Annotated[str, typer.Argument(help="For example: 'Why did you walk away?'")],
    number: Annotated[int | None, typer.Option(help="Which rehearsal, if not the last")] = None,
) -> None:
    """Ask a player in a rehearsal what they did and why."""
    store = _store()
    try:
        move = store.move(move_id)
        show = rehearse.load(move_id, _home(), number)
        found = rehearse.question(show, player, text, _brand(move.brand), move)
    except (StoreError, rehearse.RehearsalError, think.ThinkError) as error:
        _fail(str(error))
    who, reply, micro = found
    store.spend(move.brand, "rehearse", micro)
    typer.echo(f"{who.name} (invented): {reply.answer}\n")
    typer.echo(f"What would have changed it: {reply.would_change_my_mind}")


# By hand, for an agent that does the thinking itself


@app.command()
def scan(brand: BrandName) -> None:
    """Listen and filter, without thinking."""
    config, store = _brand(brand), _store()
    try:
        brain.scan(brand, config, store, typer.echo)
    except brain.FAILURES as error:
        _fail(str(error))


@app.command()
def brief(brand: BrandName) -> None:
    """Print, as JSON, everything needed to form a judgment."""
    typer.echo(json.dumps(brain.brief(brand, _brand(brand), _store()), indent=1))


@app.command()
def guide() -> None:
    """Print how to think, and the JSON shape that submit accepts."""
    typer.echo(f"{think.guide()}\n{json.dumps(Read.model_json_schema())}")


@app.command()
def submit(
    brand: BrandName,
    file: Annotated[typer.FileText, typer.Argument(help="Read as JSON, or - for stdin")],
) -> None:
    """Check and save a judgment. Nothing is saved if a rule is broken."""
    config, store = _brand(brand), _store()
    try:
        read = Read.model_validate_json(file.read())
        before = store.beliefs(brand, config)
        moves = brain.submit(brand, config, store, read)
    except ValidationError as error:
        _fail(str(error))
    except brain.FAILURES as error:
        _fail(f"Not saved.\n{error}")
    typer.echo(report.render_read(read, before))
    for move in moves:
        typer.echo("\n" + _show(store, move))


# Decisions


@app.command()
def moves(
    brand: BrandName,
    all_: Annotated[bool, typer.Option("--all", help="Include reviewed moves")] = False,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """List moves waiting for a decision or a review."""
    found = [m for m in _store().moves(brand) if all_ or m.outcome is None]
    if as_json:
        typer.echo(json.dumps([m.model_dump(mode="json") for m in found], indent=2))
        return
    if not found:
        typer.echo("No moves waiting.")
    today = now().date()
    for move in found:
        if move.outcome:
            state = move.outcome
        else:
            undecided = move.status == "proposed"
            day = move.decide_by if undecided else move.review_on
            late = " (overdue)" if day < today else ""
            state = f"{'decide by' if undecided else 'review on'} {day}{late}"
        typer.echo(f"{move.id}  {move.status:<9} {state}  {move.owner}: {move.title}")


@app.command()
def show(move_id: MoveId) -> None:
    """Show one move in full."""
    store = _store()
    try:
        typer.echo(_show(store, store.move(move_id)))
    except StoreError as error:
        _fail(str(error))


@app.command()
def decide(
    move_id: MoveId,
    verdict: Annotated[Verdict, typer.Argument(help="yes, no, or edit if you changed it")],
    why: Annotated[str, typer.Option(help="Your reason, or what to change")],
    known: Annotated[bool, typer.Option("--known", help="You already knew this")] = False,
) -> None:
    """Record a person's decision. A yes or edit queues the work."""
    try:
        move = _store().decide(move_id, STATUS[verdict], why, known)
    except StoreError as error:
        _fail(str(error))
    typer.echo(f"{move.status.capitalize()}. Review on {move.review_on}.")


@app.command()
def review(
    move_id: MoveId,
    result: Result,
    came_true: Annotated[bool, typer.Option("--came-true/--did-not", help="The forecast")],
    happened: Annotated[str, typer.Option(help="What actually happened")],
) -> None:
    """Record how a decision and its forecast turned out, even if you passed."""
    try:
        move = _store().review(move_id, result.value, came_true, happened)
    except StoreError as error:
        _fail(str(error))
    typer.echo(f"Recorded: {move.outcome}.")


@app.command()
def beliefs(brand: BrandName) -> None:
    """Show what the brand is betting on, and how that has changed."""
    config, store = _brand(brand), _store()
    log = store.belief_log(brand)
    for name, belief in store.beliefs(brand, config).items():
        typer.echo(f"{belief.confidence:.0%}  {name}: {belief.claim}")
        for entry in (e for e in log if e["belief"] == name):
            typer.echo(
                f"      {entry['at'][:10]} {entry['confidence']:.0%} ({entry['by']}) {entry['why']}"
            )


@app.command()
def believe(
    brand: BrandName,
    belief: Annotated[str, typer.Argument(help="Belief id")],
    confidence: Annotated[float, typer.Argument(min=0.02, max=0.98)],
    why: Annotated[str, typer.Option(help="Your reason")],
) -> None:
    """Overrule a belief's confidence."""
    if belief not in (known := _brand(brand).beliefs):
        _fail(f"Belief must be one of {', '.join(known)}")
    _store().believe(brand, belief, confidence, why)
    typer.echo(f"{belief} is now {confidence:.0%}.")


@app.command()
def stats(brand: BrandName) -> None:
    """Show whether this is changing decisions, and what it costs."""
    store = _store()
    for name, value in report.scorecard(store.moves(brand)).items():
        typer.echo(f"{name.replace('_', ' '):<15} {'none yet' if value is None else value}")
    drafts = Counter(job.status for job in store.jobs(brand))
    typer.echo(f"{'drafts used':<15} {drafts['used']} of {drafts['used'] + drafts['dropped']}")
    typer.echo(f"{'cost, 30 days':<15} ${store.spent(brand, 30):.2f}")
