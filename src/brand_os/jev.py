"""Small typed judgments from Jev. Code owns every rule and threshold."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from brand_os import treg
from brand_os.models import Belief, Brand, Draft, Option, Signal, Triage, Weight, now

ENDPOINT = "typesafe.ai-judge.decide"
MODEL = "jev-1.14.0"  # Pinned: thresholds below were set against this version
WORKERS = 8

KEEP_FIT = 1.5
KEEP_FRESH = 0.5
SURE = 0.6
OVERCLAIM = 0.4

FRESH = (
    "report a specific event that happened, or a rule that was announced or took effect, within "
    "21 days before or after `today`? General guides, and rules already in force for longer, do "
    "not count."
)
TRIAGE = {
    "kind": {
        "type": "choice",
        "instructions": "What does `signal` mainly report?",
        "criteria": {
            "rule": "A law, regulation or public program changing or being proposed",
            "rival": "A company or product launching, changing, raising money or failing",
            "buyer": "Organizations changing what they buy, offer or need",
            "research": "A study, survey or dataset",
            "incident": "A breach, lawsuit, harm or public controversy",
            "other": "Advice, promotion, a profile, background, or none of these",
        },
    },
    "standing": {
        "type": "choice",
        "instructions": "How well established is the main claim in `signal`?",
        "criteria": {
            "confirmed": "Stated as fact by an official body, the party involved or the press",
            "alleged": "Claimed by an attacker, accuser or anonymous source and not confirmed",
            "proposed": "A bill, plan or draft that is not final",
            "opinion": "Opinion, marketing or advice",
        },
    },
    "fresh": {"type": "noul", "instructions": f"Does `signal` {FRESH}"},
    "fit": {
        "type": "score",
        "instructions": "How directly does `signal` bear on one of `brand.priorities`?",
        "criteria": [
            "Unrelated to every priority",
            "Same general subject, but changes nothing for this brand",
            "Could change how the brand pursues one priority",
            "Directly affects a priority and calls for a decision within weeks",
        ],
    },
}
OUTCOME = [
    "A serious setback to a priority, or breaks something the brand says it never does",
    "Costs time, money or trust for little return",
    "Makes no real difference either way",
    "Modest progress on a priority",
    "Major progress on a priority",
]


def ask(state: dict, questions: dict) -> tuple[dict, int]:
    body = {"model": MODEL, "state": state, "questions": questions}
    result, micro = treg.call(ENDPOINT, data=body)
    if missing := questions.keys() - result.get("answers", {}).keys():
        raise treg.TregError(f"Jev did not answer {sorted(missing)}")
    return result["answers"], micro


def _evidence(signal: Signal) -> dict:
    return signal.model_dump(mode="json", include={"title", "text", "source", "published"})


def bearing(claim: str, subject: str = "signal") -> dict:
    """Which way does some evidence push a belief?"""
    return {
        "type": "choice",
        "instructions": f"How does `{subject}` bear on this belief: {claim}",
        "criteria": {
            "supports": "It is evidence that makes the belief more likely to be true",
            "weakens": "It is evidence that makes the belief less likely to be true",
            "neither": "It is about something else, or does not change how likely the belief is",
        },
    }


def _triage(brand: Brand, signal: Signal) -> tuple[Signal, int]:
    questions = TRIAGE | {f"belief:{i}": bearing(b.claim) for i, b in brand.beliefs.items()}
    state = {
        "today": f"{now():%Y-%m-%d}",
        "brand": brand.criteria(),
        "signal": _evidence(signal),
    }
    answers, micro = ask(state, questions)
    sides = {
        name.removeprefix("belief:"): a["choice"]
        for name, a in answers.items()
        if name.startswith("belief:") and a["choice"] != "neither" and a["confidence"] >= SURE
    }
    triage = Triage(
        kind=answers["kind"]["choice"],
        standing=answers["standing"]["choice"],
        fresh=answers["fresh"]["noul"],
        fit=answers["fit"]["score"],
        beliefs=sides,
    )
    return signal.model_copy(update={"triage": triage}), micro


def triage(brand: Brand, signals: list[Signal]) -> tuple[list[Signal], list[str], int]:
    """Label every signal. Any that fail are returned as errors, not guessed at."""
    done, errors, micro = [], [], 0
    with ThreadPoolExecutor(WORKERS) as pool:
        jobs = [(s, pool.submit(_triage, brand, s)) for s in signals]
    for signal, job in jobs:
        try:
            labelled, price = job.result()
        except treg.TregError as error:
            errors.append(f"{signal.title}: {error}")
        else:
            done.append(labelled)
            micro += price
    return done, errors, micro


def worth_reading(signal: Signal) -> bool:
    """Fresh, and either bears on a priority or moves a belief."""
    t = signal.triage
    return t is not None and t.fresh >= KEEP_FRESH and (t.fit >= KEEP_FIT or bool(t.beliefs))


def check_shift(belief: Belief, up: bool, quotes: list[str]) -> tuple[list[str], int]:
    """A change of mind needs a quote that pushes the same way, and none that push back.

    Jev reads the quotes, not the articles: a long article often holds evidence for both sides.
    """
    want, other = ("supports", "weakens") if up else ("weakens", "supports")
    questions = {str(i): bearing(belief.claim, f"quotes[{i}]") for i in range(len(quotes))}
    answers, micro = ask({"quotes": quotes}, questions)
    sides = [answers[str(i)]["choice"] for i in range(len(quotes))]
    problems = [
        f"this quote '{other}' the belief: {quote!r}"
        for quote, side in zip(quotes, sides, strict=True)
        if side == other
    ]
    if want not in sides:
        problems.append(f"no quote clearly '{want}' the belief; cite stronger evidence or drop it")
    return problems, micro


def check_move(brand: Brand, move: Draft, cited: list[Signal]) -> tuple[list[str], list[str], int]:
    """Return problems that block a move, flags the owner should see, and the cost."""
    problems, flags, total = [], [], 0
    support = {
        "support": {
            "type": "choice",
            "instructions": "How does `source` relate to `claim`?",
            "criteria": {
                "supports": "The source states the claim, or directly backs a part of it",
                "contradicts": "The source says the opposite",
                "silent": "The source does not address the claim",
            },
        }
    }
    for signal in cited:
        state = {"claim": move.change, "source": f"{signal.title}\n{signal.text}"}
        answers, micro = ask(state, support)
        total += micro
        if (found := answers["support"]["choice"]) != "supports":
            problems.append(f"signal {signal.id} is '{found}' on the change described")

    state = {
        "today": f"{now():%Y-%m-%d}",
        "change": move.change,
        "sources": [_evidence(s) for s in cited],
    }
    question = {"type": "noul", "instructions": f"Going by `sources`, does `change` {FRESH}"}
    answers, micro = ask(state, {"fresh": question})
    total += micro
    if answers["fresh"]["noul"] < KEEP_FRESH:
        problems.append("the change is not recent")

    texts = {"title": move.title, "stakes": move.stakes}
    texts |= {f"option {i + 1}": o.action for i, o in enumerate(move.options)}
    questions = {
        name: {
            "type": "noul",
            "instructions": f"Does `texts.{name}` say or imply, as fact, that the brand or its "
            "product already meets, exceeds, proves or has achieved something that `brand` does "
            "not state?",
        }
        for name in texts
    }
    answers, micro = ask({"brand": brand.criteria(), "texts": texts}, questions)
    total += micro
    flags += [
        f"The {name} may claim something the brand has not shown"
        for name in texts
        if answers[name]["noul"] >= OVERCLAIM
    ]
    return problems, flags, total


def weigh(brand: Brand, belief: Belief, options: list[Option]) -> tuple[list[Weight], int]:
    """Rate what each option leads to if the belief holds, and if it fails."""
    questions, outcomes = {}, {}
    for i, option in enumerate(options):
        for case in ("if_right", "if_wrong"):
            key = f"{case}_{i}"
            outcomes[key] = {"action": option.action, "result": getattr(option, case)}
            questions[key] = {
                "type": "score",
                "instructions": f"Taking `outcomes.{key}.result` as what happens, how good is it "
                "for `brand` overall, counting both gains and costs?",
                "criteria": OUTCOME,
            }
    state = {"brand": brand.criteria(), "belief": belief.claim, "outcomes": outcomes}
    answers, micro = ask(state, questions)
    middle = len(OUTCOME) // 2
    weights = [
        Weight(
            if_right=answers[f"if_right_{i}"]["score"] - middle,
            if_wrong=answers[f"if_wrong_{i}"]["score"] - middle,
        )
        for i in range(len(options))
    ]
    return weights, micro
