"""Turn outside change into a few brand decisions worth making."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from enum import StrEnum
from pathlib import Path
from typing import Annotated, NoReturn

import typer
import yaml
from pydantic import ValidationError

from brand_os import jev, report, sense
from brand_os.judge import Rejected, judge
from brand_os.models import Brand, Read, load_brand, now
from brand_os.store import Store, StoreError
from brand_os.treg import TregError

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


def _claim(move) -> str:
    belief = _brand(move.brand).beliefs.get(move.belief)
    return belief.claim if belief else move.belief


@app.command()
def scan(brand: BrandName) -> None:
    """Find news and triage it. Costs about two cents."""
    config, store = _brand(brand), _store()
    found, errors, cost = sense.collect(config)
    for error in errors:
        typer.echo(f"Search failed: {error}", err=True)
    if len(errors) == len(config.searches):
        _fail("Every search failed, so this is not a quiet week.")
    new = store.unseen(brand, found)
    labelled, errors, price = jev.triage(config, new)
    for error in errors:
        typer.echo(f"Triage failed: {error}", err=True)
    if new and not labelled:
        _fail("Every triage failed. Nothing was saved, so the next scan will look again.")
    store.add_signals(brand, labelled)
    kept = sum(map(jev.worth_reading, labelled))
    typer.echo(f"{len(labelled)} new signals, {kept} worth reading. ${(cost + price) / 1e6:.4f}")


@app.command()
def brief(brand: BrandName) -> None:
    """Print, as JSON, everything a writer needs to form a judgment."""
    config, store, as_of = _brand(brand), _store(), now()
    unread = store.unread(brand, as_of)
    kept = [s for s in unread if jev.worth_reading(s)]
    room = store.room(brand, config.max_moves_per_week)
    packet = report.brief(
        config,
        store.beliefs(brand, config),
        kept,
        len(unread) - len(kept),
        store.moves(brand),
        store.belief_log(brand),
        room,
        as_of.isoformat(),
    )
    typer.echo(json.dumps(packet, indent=1, ensure_ascii=False))


@app.command()
def schema() -> None:
    """Print the JSON shape that submit accepts."""
    typer.echo(json.dumps(Read.model_json_schema(), indent=1))


@app.command()
def submit(
    brand: BrandName,
    file: Annotated[typer.FileText, typer.Argument(help="Read as JSON, or - for stdin")],
) -> None:
    """Check a Read, weigh its moves and save it. Nothing is saved if a rule is broken."""
    config, store = _brand(brand), _store()
    try:
        read = Read.model_validate_json(file.read())
    except ValidationError as error:
        _fail(str(error))
    signals = [s for s in store.unread(brand, read.as_of) if jev.worth_reading(s)]
    if not signals:
        _fail("There is nothing unread as of that brief. Run 'brandos brief' again.")
    before = store.beliefs(brand, config)
    room = store.room(brand, config.max_moves_per_week)
    try:
        moves, cost = judge(read, brand, config, before, signals, room)
    except Rejected as error:
        _fail(f"Not saved. Fix these and submit again:\n{error}")
    except TregError as error:
        _fail(f"Not saved. Jev could not be reached: {error}")
    store.add_read(brand, read, moves)
    typer.echo(report.render_read(read, before) + "\n")
    for move in moves:
        typer.echo(report.render(move, store.evidence(move), before[move.belief].claim) + "\n")
    typer.echo(f"Saved. Checks cost ${cost / 1e6:.4f}.", err=True)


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
        move = store.move(move_id)
    except StoreError as error:
        _fail(str(error))
    typer.echo(report.render(move, store.evidence(move), _claim(move)))


@app.command()
def decide(
    move_id: MoveId,
    verdict: Annotated[Verdict, typer.Argument(help="yes, no, or edit if you changed it")],
    why: Annotated[str, typer.Option(help="Your reason. Later judgments learn from it")],
    known: Annotated[bool, typer.Option("--known", help="You already knew this")] = False,
) -> None:
    """Record a person's decision."""
    try:
        move = _store().decide(move_id, STATUS[verdict], why, known)
    except StoreError as error:
        _fail(str(error))
    typer.echo(f"{move.status.capitalize()}. Review on {move.review_on}.")
    if verdict is Verdict.yes:
        typer.echo(f"\nHand this to {move.owner}:\n{move.handoff}")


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
    """Show whether moves are changing decisions."""
    for name, value in report.scorecard(_store().moves(brand)).items():
        typer.echo(f"{name.replace('_', ' '):<15} {'none yet' if value is None else value}")


@app.command()
def backup(
    target: Annotated[str, typer.Argument(help="A folder, or host:folder over SSH")],
) -> None:
    """Copy brand files and the database somewhere else, dated by day."""
    with tempfile.TemporaryDirectory() as folder:
        day = Path(folder) / f"{now():%Y-%m-%d}"
        shutil.copytree(_home() / "brands", day / "brands")
        _store().snapshot(day / "brandos.db")
        command = ["rsync", "-a", "-e", "ssh -o BatchMode=yes -o ClearAllForwardings=yes"]
        done = subprocess.run([*command, str(day), target])
    if done.returncode:
        _fail(f"Backup to {target} failed.")
    typer.echo(f"Backed up to {target}/{day.name}")
