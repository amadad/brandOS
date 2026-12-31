"""The rules code enforces on a rehearsal. No network, no models and no mocks."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from brand_os import brain, rehearse, report
from brand_os.cli import app
from brand_os.models import Citation, Forecast, Move, Option, Weight, load_brand
from brand_os.rehearse import (
    Action,
    Casting,
    Effect,
    Event,
    Lessons,
    Outcome,
    Player,
    Rehearsal,
    RehearsalError,
    Role,
    Round,
)
from brand_os.store import Store

EXAMPLE = Path(__file__).parent.parent / "examples/brand.yml"
BRAND = load_brand(EXAMPLE)


def role(name, **change):
    base = {
        "name": name,
        "wants": "w",
        "fears": "f",
        "cannot": "c",
        "can_do": f"{name} ability",
        "can_see": "s",
        "secret": f"{name} secret",
        "hears_at_start": True,
    }
    return Role(**base | change)


def action(player, number=1, **change):
    base = {"kind": "act", "what": f"{player} acts", "tell": [], "why": f"{player} reason"}
    base |= {"id": f"M{number}.{player}", "player": player, "remember": "note"}
    return Action(**base | change)


@pytest.fixture
def move():
    return Move(
        id="abc123",
        brand="acme",
        title="Decide something",
        belief=next(iter(BRAND.beliefs)),
        change="A public change",
        stakes="Private stakes",
        citations=[Citation(signal_id="s", quote="a quote from a real article")],
        options=[
            Option(action="Act", if_right="r", if_wrong="w"),
            Option(action="Wait", if_right="r", if_wrong="w", is_wait=True),
        ],
        recommended=0,
        why="Because",
        against="Maybe not",
        handoff="Write it",
        owner="Founder",
        decide_in_days=3,
        forecast=Forecast(claim="It happens", probability=0.7, check_in_days=30),
        confidence=0.6,
        weights=[Weight(if_right=2, if_wrong=-1), Weight(if_right=0, if_wrong=0)],
    )


@pytest.fixture
def show():
    names = ("Brand", "Buyer", "Rival")
    players = [
        Player(id=f"P{i}", is_brand=i == 1, **role(n).model_dump()) for i, n in enumerate(names, 1)
    ]
    first = Round(
        when="January",
        moves=[action("P1"), action("P2"), action("P3", kind="leave")],
        events=[Event(id="X1.1", what="Only the buyer hears", causes=["M1.P1"], seen_by=["P2"])],
    )
    second = Round(
        when="June",
        moves=[action("P1", 2)],
        events=[Event(id="X2.1", what="All hear", causes=["X1.1"], seen_by=["everyone"])],
    )
    return Rehearsal(
        move_id="abc123",
        brand="acme",
        option=0,
        action="Act",
        horizon="1 year",
        made_at="2026-12-31",
        players=players,
        calendar=["January", "June"],
        opening=Event(id="X0.1", what="Acme acts", seen_by=["P1", "P2"]),
        rounds=[first, second],
        lessons=lessons(),
        micro=2_000_000,
    )


def lessons(**change):
    effect = Effect(order=1, what="They ask", because="b", events=["X1.1"], first_sign="A notice")
    base = {"story": "It went.", "turning_point": "X1.1", "surprise": "Nothing"}
    base |= {"effects": [effect], "change": "Go slower", "ask_first": "Ask a buyer"}
    return Lessons(**base | change)


@pytest.fixture
def home(tmp_path, monkeypatch, move):
    monkeypatch.setenv("BRANDOS_HOME", str(tmp_path))
    (tmp_path / "brands").mkdir()
    (tmp_path / "brands/acme.yml").write_text(EXAMPLE.read_text())
    with Store(tmp_path / "brandos.db")._connect() as db:
        row = (move.id, "acme", move.created_at.isoformat(), move.model_dump_json())
        db.execute("INSERT INTO moves VALUES (?, ?, ?, ?)", row)
    return tmp_path


def test_players_know_only_what_reached_them(show):
    rival = json.dumps(rehearse.known_to(show, "P3"))
    assert "All hear" in rival
    for hidden in ("Acme acts", "Only the buyer hears", "P1 acts", "P2 reason"):
        assert hidden not in rival
    buyer = json.dumps(rehearse.known_to(show, "P2"))
    assert "Only the buyer hears" in buyer and "P1 reason" not in buyer


def test_only_the_brand_knows_its_strategy(show, move):
    brand, buyer = show.players[:2]
    assert "Private stakes" in json.dumps(rehearse._background(brand, BRAND, move))
    assert rehearse._background(buyer, BRAND, move) == {"in the news": "A public change"}


def test_players_are_not_told_their_own_menu_of_options(show):
    assert "ability" not in json.dumps(rehearse._self(show.players[1]))


def test_referee_sees_no_secrets_or_private_reasons(show, move):
    seen = rehearse._for_referee(show, move, show.rounds[0])
    assert "secret" not in seen and "reason" not in seen and "Buyer ability" in seen


def test_players_who_leave_stay_gone(show):
    assert [p.id for p in show.still_in()] == ["P1", "P2"]


def test_events_need_a_real_cause_and_real_witnesses(show):
    outcomes = [
        Outcome(what="Caused", causes=["M1.P1", "M9.P9"], seen_by=["P2", "P77"]),
        Outcome(what="From nowhere", causes=["X8.8"], seen_by=["everyone"]),
    ]
    kept, dropped = rehearse.settle(outcomes, 1, {"X0.1"}, show.rounds[0].moves, show.names())
    assert dropped == 1
    assert [(e.id, e.causes, e.seen_by) for e in kept] == [("X1.1", ["M1.P1"], ["P2"])]


def test_effects_must_rest_on_events(show):
    base = lessons().effects[0]
    loose = base.model_copy(update={"events": ["X9.9"]})
    kept = rehearse.tidy(lessons(effects=[loose, base], turning_point="X9.9"), show.event_ids())
    assert kept.effects == [base] and kept.turning_point == ""
    with pytest.raises(RehearsalError):
        rehearse.tidy(lessons(effects=[loose]), show.event_ids())


def test_rewind_copies_and_keeps_earlier_rounds(show):
    again = rehearse.rewind(show, 2)
    assert [r.when for r in again.rounds] == ["January"]
    assert again.lessons is None and again.micro == 0
    again.rounds[0].events.clear()
    assert show.rounds[0].events
    with pytest.raises(RehearsalError):
        rehearse.rewind(show, 3)


def test_brand_is_always_the_first_player():
    made = Casting(brand=role("Us"), others=[role(n) for n in "abcd"], calendar=["1", "2", "3"])
    players, calendar = rehearse.stage(made, 2)
    assert [p.name for p in players if p.is_brand] == ["Us"] and calendar == ["1", "2"]
    with pytest.raises(RehearsalError):
        rehearse.stage(made, 4)


def test_bad_option_or_rounds_fail_before_any_spending(move):
    for option, rounds in ((9, 4), (-1, 4), (0, 0), (0, 99)):
        with pytest.raises(RehearsalError):
            rehearse.cast("acme", BRAND, move, option, rounds, "1 year")


def test_find_player_by_id_or_part_of_a_name(show):
    assert rehearse.find(show, "p2").name == rehearse.find(show, "buy").name == "Buyer"
    with pytest.raises(RehearsalError, match="Choose one"):
        rehearse.find(show, "r")


def test_saves_are_numbered_and_load_latest(show, tmp_path):
    for n in range(1, 12):
        rehearse.save(show.model_copy(update={"action": f"take {n}"}), tmp_path)
    assert rehearse.load("abc123", tmp_path).action == "take 11"
    assert rehearse.load("abc123", tmp_path, 2).action == "take 2"
    with pytest.raises(RehearsalError):
        rehearse.load("abc123", tmp_path, 12)


def test_replay_cannot_be_broken_out_of(show):
    show.rounds[0].events[0].what = "</script><script>alert(1)</script>"
    page = report.replay(show)
    assert "</script><script>alert(1)" not in page and "__DATA__" not in page


def test_report_says_it_is_invented(show):
    text = report.render_rehearsal(show)
    assert "Invented, not evidence" in text and "Only the buyer hears" in text


def test_a_rehearsal_never_reaches_the_record_or_the_brief(home, show):
    store = Store(home / "brandos.db")
    before = (store.beliefs("acme", BRAND), store.moves("acme"), store.belief_log("acme"))
    show.rounds[0].events[0].what = "An invented scandal"
    rehearse.save(show, home)
    assert (store.beliefs("acme", BRAND), store.moves("acme"), store.belief_log("acme")) == before
    assert "invented scandal" not in json.dumps(brain.brief("acme", BRAND, store))


def test_rehearsals_show_in_costs_but_do_not_stop_the_daily_run(home):
    store = Store(home / "brandos.db")
    store.spend("acme", "rehearse", 5_000_000)
    store.spend("acme", "think", 250_000)
    assert store.spent("acme") == 5.25
    assert brain._spent(store, "acme") == 0.25


def test_commands_explain_themselves(home):
    run = CliRunner().invoke
    asked = run(app, ["question", "abc123", "buyer", "Why?"])
    assert asked.exit_code == 1 and "No rehearsal of abc123 yet" in asked.output
    assert run(app, ["rehearse", "nope"]).exit_code == 1
    assert "Option must be" in run(app, ["rehearse", "abc123", "--option", "9"]).output
