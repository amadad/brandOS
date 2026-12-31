"""Reasoning and writing, done by Claude Code with every tool switched off."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from importlib.resources import files
from typing import TypeVar

from pydantic import BaseModel, Field, ValidationError

from brand_os.models import Brand, Draft, Effect, Reaction, Strict

THINKER = os.getenv("BRANDOS_THINKER", "opus")
WORKER = os.getenv("BRANDOS_WORKER", "sonnet")
Shape = TypeVar("Shape", bound=BaseModel)


class ThinkError(RuntimeError):
    pass


def guide() -> str:
    return files("brand_os").joinpath("thinking.md").read_text()


def ask(
    system: str, prompt: str, shape: type[Shape], *, model: str, dollars: float
) -> tuple[Shape, int]:
    """Return a typed answer and its list price in micro-dollars.

    The prompt holds text from strangers, so the model gets no tools, files or settings.
    """
    command = ["claude", "-p", "--model", model, "--tools", "", "--safe-mode"]
    command += ["--strict-mcp-config", "--no-session-persistence", "--output-format", "json"]
    command += ["--system-prompt", system, "--json-schema", json.dumps(shape.model_json_schema())]
    command += ["--max-budget-usd", f"{max(dollars, 0.01):.2f}"]
    try:
        with tempfile.TemporaryDirectory() as empty:
            done = subprocess.run(
                command, input=prompt, capture_output=True, text=True, timeout=600, cwd=empty
            )
    except FileNotFoundError as error:
        raise ThinkError("Claude Code is not installed") from error
    except subprocess.TimeoutExpired as error:
        raise ThinkError(f"{model} timed out") from error
    try:
        answer = json.loads(done.stdout)
        if answer.get("is_error") or "structured_output" not in answer:
            why = answer.get("result") or answer.get("subtype") or "no answer"
            raise ThinkError(f"{model}: {str(why)[:300]}")
        micro = round(answer["total_cost_usd"] * 1e6)
        return shape.model_validate(answer["structured_output"]), micro
    except (json.JSONDecodeError, KeyError) as error:
        raise ThinkError((done.stderr or done.stdout).strip()[:300] or "no answer") from error
    except ValidationError as error:
        raise ThinkError(f"{model} gave an answer that does not fit: {error}") from error


class Response(Strict):
    move: int = Field(ge=0, description="Zero-based position in moves")
    effect: Effect
    says: str = Field(description="One or two plain sentences, in this person's voice")


class Responses(Strict):
    responses: list[Response]


def react(brand: Brand, moves: list[Draft]) -> tuple[list[list[Reaction]], int]:
    """Let each simulated customer respond to each move's recommended option."""
    found: list[list[Reaction]] = [[] for _ in moves]
    if not moves or not brand.people:
        return found, 0
    shown = [
        {"move": i, "what the brand would do": m.options[m.recommended].action}
        for i, m in enumerate(moves)
    ]

    def one(who: str) -> tuple[Responses, int]:
        system = (
            f"You are {who}: {brand.people[who]} You know only what a customer would know. "
            f"{brand.name} may do the things below. Say honestly how each would affect you. If "
            "you would never notice, you are unmoved. Do not be polite. Respond once to each."
        )
        return ask(system, json.dumps(shown), Responses, model=WORKER, dollars=0.25)

    total = 0
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(one, brand.people))
    for who, (answer, micro) in zip(brand.people, answers, strict=True):
        total += micro
        for item in answer.responses:
            if item.move < len(moves) and who not in [r.who for r in found[item.move]]:
                found[item.move].append(Reaction(who=who, effect=item.effect, says=item.says))
    if any(len(reactions) != len(brand.people) for reactions in found):
        raise ThinkError("a simulated customer skipped a move")
    return found, total
