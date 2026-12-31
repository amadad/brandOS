"""Real search rows, a real database and the real command line. No network and no mocks."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from brand_os import jev
from brand_os.cli import app
from brand_os.judge import evidence_flags, structure, weighing_flags
from brand_os.models import (
    Citation,
    Draft,
    Forecast,
    Move,
    Option,
    Read,
    Shift,
    Triage,
    Weight,
    load_brand,
    now,
)
from brand_os.report import brief, render, scorecard
from brand_os.sense import to_signals
from brand_os.store import Store, StoreError

ROOT = Path(__file__).parent
ROWS = json.loads((ROOT / "data/search.json").read_text())
CUTOFF = datetime(2026, 12, 17, tzinfo=UTC)
BRAND = load_brand(ROOT.parent / "examples/brand.yml")
BELIEF = "focus-wins"


def triage(**change):
    base = {"kind": "rival", "standing": "confirmed", "fresh": 0.9, "fit": 2.0}
    return Triage(**base | change)


@pytest.fixture
def signals():
    found = to_signals(ROWS, CUTOFF)
    return [s.model_copy(update={"triage": triage()}) for s in found]


@pytest.fixture
def draft(signals):
    return Draft(
        title="Decide something",
        belief=BELIEF,
        change="A change",
        stakes="It matters",
        citations=[Citation(signal_id=signals[0].id, quote=signals[0].text[:80])],
        options=[
            Option(action="Act", if_right="r", if_wrong="w"),
            Option(action="Wait", if_right="r", if_wrong="w", is_wait=True),
        ],
        recommended=0,
        why="Because",
        against="Maybe not",
        handoff="Write the first draft",
        owner="Founder",
        decide_in_days=3,
        forecast=Forecast(claim="It happens", probability=0.7, check_in_days=30),
    )


@pytest.fixture
def shift(signals):
    quote = signals[1].text[:80]
    citation = Citation(signal_id=signals[1].id, quote=quote)
    return Shift(belief=BELIEF, to=0.7, why="Seen it", citations=[citation])


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("BRANDOS_HOME", str(tmp_path))
    (tmp_path / "brands").mkdir()
    (tmp_path / "brands/acme.yml").write_text((ROOT.parent / "examples/brand.yml").read_text())
    return Store(tmp_path / "brandos.db")


def read(moves=(), shifts=()):
    parts = {"pattern": "p", "blind_spot": "b", "passed_over": "o"}
    return Read(as_of=now(), moves=list(moves), shifts=list(shifts), **parts)


def weighed(draft, weights=((2, -1), (0, 0))):
    pairs = [Weight(if_right=r, if_wrong=w) for r, w in weights]
    return Move(**draft.model_dump(), brand="acme", confidence=0.6, weights=pairs)


def check(signals, moves=(), shifts=(), room=3):
    by_id = {s.id: s for s in signals}
    return " ".join(structure(read(moves, shifts), BRAND, BRAND.beliefs, by_id, room))


# Finding news


def test_page_date_beats_index_date(signals):
    """The index dated a May launch as December 28; it must not count as news."""
    assert ROWS["results"][0]["date"].startswith("2026-12-28")
    assert ROWS["results"][0]["url"] not in [s.url for s in signals]
    assert len(signals) == 2


def test_undated_page_is_kept_and_marked():
    row = {k: v for k, v in ROWS["results"][0].items() if k != "fetch"}
    [signal] = to_signals({"results": [row]}, CUTOFF)
    assert signal.published is None
    assert not signal.full_text
    assert signal.text == row["snippet"]


@pytest.mark.parametrize(
    ("change", "kept"),
    [
        ({}, True),
        ({"fresh": 0.1}, False),
        ({"fit": 0.5}, False),
        ({"fit": 0.5, "beliefs": {BELIEF: "weakens"}}, True),
    ],
)
def test_what_is_worth_reading(signals, change, kept):
    signal = signals[0].model_copy(update={"triage": triage(**change)})
    assert jev.worth_reading(signal) is kept


# Rules


def test_good_read_passes(draft, shift, signals):
    assert check(signals, [draft], [shift]) == ""


def test_quote_survives_spacing_and_case(draft, signals):
    draft.citations[0].quote = draft.citations[0].quote.upper().replace(" ", "\n ")
    assert check(signals, [draft]) == ""


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"citations": [Citation(signal_id="nope", quote="x" * 30)]}, "unknown signal"),
        ({"owner": "Nobody"}, "owner must be"),
        ({"belief": "nope"}, "belief must be"),
        ({"recommended": 2}, "does not exist"),
        ({"decide_in_days": 30}, "before its forecast"),
    ],
)
def test_broken_move_is_rejected(draft, signals, change, expected):
    assert expected in check(signals, [draft.model_copy(update=change)])


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"to": 0.9}, "at most 0.15"),
        ({"to": 0.6}, "does not change"),
        ({"belief": "nope"}, "belief must be"),
    ],
)
def test_broken_shift_is_rejected(shift, signals, change, expected):
    assert expected in check(signals, shifts=[shift.model_copy(update=change)])


def test_belief_cannot_be_moved_twice_to_dodge_the_limit(shift, signals):
    assert "only once" in check(signals, shifts=[shift, shift])


def test_quote_from_another_source_is_rejected(draft, signals):
    draft.citations[0].quote = signals[1].text[:80]
    assert "quote is not in signal" in check(signals, [draft])


def test_move_needs_one_wait_option(draft, signals):
    draft.options[1].is_wait = False
    assert "exactly one wait option" in check(signals, [draft])


# Weighing


def test_balance_follows_confidence(draft):
    move = weighed(draft)
    assert move.weights[0].on_balance(0.6) == pytest.approx(0.8)
    assert move.best == 0
    move.confidence = 0.1
    assert move.best == 1


def test_writer_is_overruled_in_the_open(draft):
    assert weighing_flags(weighed(draft)) == []
    assert "Option 2 weighs better" in weighing_flags(weighed(draft, ((-2, -2), (0, 0))))[0]
    assert "Too close" in weighing_flags(weighed(draft, ((0.1, 0.1), (0, 0))))[0]


def test_allegation_is_flagged(signals):
    rumour = signals[0].model_copy(update={"triage": triage(standing="alleged")})
    assert evidence_flags(signals) == []
    assert "rests only on an allegation" in evidence_flags([rumour])[0]
    assert "Rests on a single source" in evidence_flags(signals[:1])


# The record


def test_weekly_room(draft, signals, store):
    assert "room for 0" in check(signals, [draft], room=0)
    store.add_read("acme", read([draft]), [weighed(draft)])
    assert store.room("acme", 3) == 2
    assert store.room("other", 3) == 3


def test_read_moves_belief_and_marks_signals(signals, shift, store):
    store.add_signals("acme", signals)
    assert store.unseen("acme", signals) == []
    assert len(store.unread("acme", now())) == 2
    store.add_read("acme", read(shifts=[shift]), [])
    assert store.unread("acme", now()) == []
    assert store.beliefs("acme", BRAND)[BELIEF].confidence == 0.7
    assert store.belief_log("acme")[0]["why"] == "Seen it"


def test_signals_found_after_the_brief_stay_unread(signals, store):
    old = read()
    store.add_signals("acme", signals)
    store.add_read("acme", old, [])
    assert len(store.unread("acme", now())) == 2


def test_failed_save_changes_nothing(draft, signals, shift, store):
    store.add_signals("acme", signals)
    move = weighed(draft)
    with pytest.raises(Exception, match="UNIQUE"):
        store.add_read("acme", read([draft], [shift]), [move, move])
    assert len(store.unread("acme", now())) == 2
    assert store.beliefs("acme", BRAND)[BELIEF].confidence == 0.6
    assert store.moves("acme") == []


def test_lessons_reach_the_next_brief(draft, signals, store):
    move = weighed(draft)
    store.add_read("acme", read([draft]), [move])
    with pytest.raises(StoreError, match="no decision"):
        store.review(move.id, "worked", True, "x")
    store.decide(move.id, "declined", "Wrong quarter", True)
    with pytest.raises(StoreError, match="already declined"):
        store.decide(move.id, "accepted", "x", False)
    store.review(move.id, "mixed", False, "A rival did it")
    past = store.moves("acme")
    packet = json.dumps(brief(BRAND, BRAND.beliefs, signals, 0, past, [], 2, "now"))
    assert "Wrong quarter" in packet
    assert "A rival did it" in packet
    card = scorecard(past)
    assert (card["declined"], card["already_known"], card["reviewed"]) == (1, 1, 1)
    assert card["forecast_error"] == 0.49  # Said 70%, did not happen


def test_report_shows_the_evidence_and_the_doubt(draft, signals):
    text = render(weighed(draft), {s.id: s for s in signals}, "The claim")
    for part in (signals[0].url, draft.citations[0].quote, "Maybe not", "The claim"):
        assert part in text


# The command line


def test_decide_and_review(draft, signals, store):
    store.add_signals("acme", signals)
    move = weighed(draft)
    store.add_read("acme", read([draft]), [move])
    run = CliRunner().invoke
    assert move.id in run(app, ["moves", "acme"]).output
    decided = run(app, ["decide", move.id, "yes", "--why", "Now is right"])
    assert "Write the first draft" in decided.output
    done = ["review", move.id, "worked", "--came-true", "--happened", "Two calls"]
    assert run(app, done).exit_code == 0
    assert "No moves waiting" in run(app, ["moves", "acme"]).output
    shown = run(app, ["show", move.id]).output
    assert "Now is right" in shown and "Two calls" in shown
    assert run(app, ["show", "nope"]).exit_code == 1


def test_owner_can_overrule_a_belief(store):
    run = CliRunner().invoke
    assert run(app, ["believe", "acme", BELIEF, "0.3", "--why", "Lost a deal"]).exit_code == 0
    assert "30%" in run(app, ["beliefs", "acme"]).output


def test_submit_refuses_a_read_with_nothing_behind_it(store, tmp_path):
    (tmp_path / "read.json").write_text(read().model_dump_json())
    result = CliRunner().invoke(app, ["submit", "acme", str(tmp_path / "read.json")])
    assert result.exit_code == 1
    assert "nothing unread" in result.output


def test_backup_can_be_opened(signals, store, tmp_path):
    store.add_signals("acme", signals)
    (tmp_path / "copy").mkdir()
    result = CliRunner().invoke(app, ["backup", str(tmp_path / "copy")])
    assert result.exit_code == 0, result.output
    [day] = (tmp_path / "copy").iterdir()
    assert (day / "brands/acme.yml").is_file()
    assert len(Store(day / "brandos.db").unread("acme", now())) == 2


def test_scan_fails_loudly_when_every_search_fails(store, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))  # treg cannot be found
    result = CliRunner().invoke(app, ["scan", "acme"])
    assert result.exit_code == 1
    assert "not a quiet week" in result.output
