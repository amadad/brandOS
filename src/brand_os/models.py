"""The nouns: Brand, Belief, Signal, Read, Move, Work."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import uuid4

import yaml
from pydantic import BaseModel, ConfigDict, Field

Status = Literal["proposed", "accepted", "edited", "declined"]
Outcome = Literal["worked", "mixed", "failed", "unclear"]
Channel = Literal["news", "talk", "reviews", "ads", "demand", "prices"]
Kind = Literal["document", "design", "vendors"]
Effect = Literal["helped", "unmoved", "put off"]
Probability = Field(ge=0.02, le=0.98)


def now() -> datetime:
    return datetime.now(UTC)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Belief(Strict):
    """Something the brand is betting on that the world could prove wrong."""

    claim: str
    confidence: float = Probability
    if_wrong: str  # What the brand would have to change


class Watch(Strict):
    """What to listen to."""

    news: list[str] = Field(min_length=1)  # Search terms
    talk: dict[str, str] = Field(default_factory=dict)  # Subreddit -> search terms
    ads: list[str] = Field(default_factory=list)  # Facebook and Instagram ad search terms
    # Name -> trustpilot:www.example.com or appstore:123456
    reviews: dict[str, str] = Field(default_factory=dict)
    demand: list[str] = Field(default_factory=list)  # Google search terms
    prices: dict[str, str] = Field(default_factory=dict)  # Name -> US stock or fund symbol


class Brand(Strict):
    """The criteria for judgment, and where to look."""

    name: str
    promise: str
    audience: str
    stands_for: list[str] = Field(min_length=1)
    never: list[str] = Field(default_factory=list)
    priorities: list[str] = Field(min_length=1)
    beliefs: dict[str, Belief] = Field(min_length=1)
    owners: dict[str, str] = Field(min_length=1)  # name -> what they decide
    watch: Watch
    journey: dict[str, str] = Field(default_factory=dict)  # touchpoint -> what happens there
    people: dict[str, str] = Field(default_factory=dict)  # simulated customer -> who they are
    facts: list[str] = Field(default_factory=list)  # Costs, suppliers, limits
    country: str = "US"
    language: str = "en"
    max_moves_per_week: int = Field(default=3, ge=1)
    lookback_days: int = Field(default=14, ge=1)
    live: bool = False  # When false, messages are written but never sent
    daily_budget: float = Field(default=1.0, gt=0)  # Dollars, for unattended runs

    def criteria(self) -> dict:
        """What a judge needs to know, without the machinery."""
        keep = {"name", "promise", "audience", "stands_for", "never", "priorities"}
        return self.model_dump(include=keep)


def load_brand(path: Path) -> Brand:
    return Brand.model_validate(yaml.safe_load(path.read_text()))


class Triage(BaseModel):
    """What Jev made of a signal."""

    kind: str
    standing: str  # confirmed, alleged, proposed or opinion
    fresh: float
    fit: float
    beliefs: dict[str, str] = Field(default_factory=dict)  # belief id -> supports or weakens
    touchpoint: str | None = None  # From the brand's journey, or "gap" for one it misses


class Signal(BaseModel):
    """Something that happened outside the brand."""

    id: str
    channel: Channel = "news"
    title: str
    text: str
    url: str
    source: str
    published: datetime | None = None  # From the page itself; None means unconfirmed
    full_text: bool = False
    triage: Triage | None = None


class Citation(Strict):
    signal_id: str
    quote: str = Field(description="Copied word for word from the signal")


class Shift(Strict):
    """A change of mind."""

    belief: str
    to: float = Field(ge=0.02, le=0.98, description="New confidence")
    why: str
    citations: list[Citation] = Field(min_length=1)


class Option(Strict):
    action: str
    if_right: str = Field(description="What follows if the belief holds, gains and costs")
    if_wrong: str = Field(description="What follows if the belief fails, gains and costs")
    is_wait: bool = False


class Forecast(Strict):
    claim: str = Field(
        description="An outside event anyone could check, true or false whatever the brand does"
    )
    probability: float = Probability
    check_in_days: int = Field(gt=0)


class Draft(Strict):
    """A move as the writer proposes it."""

    title: str = Field(description="The decision, as a short imperative")
    belief: str = Field(description="Id of the belief this move bets on")
    change: str = Field(description="What happened, using only the cited signals")
    stakes: str = Field(description="Why it matters to this brand in particular")
    citations: list[Citation] = Field(min_length=1)
    options: list[Option] = Field(min_length=2, max_length=4)
    recommended: int = Field(ge=0, description="Zero-based index into options")
    why: str = Field(description="Why this option beats the others, including waiting")
    against: str = Field(description="The best case that this move is a mistake")
    handoff: str = Field(description="A prompt or draft the owner can use at once after saying yes")
    work: Kind = Field(
        default="document",
        description="What the handoff asks for: a document of any sort, visual design concepts, "
        "or a shortlist of vendors",
    )
    owner: str
    decide_in_days: int = Field(gt=0)
    forecast: Forecast


class Read(Strict):
    """One sitting's judgment about everything new."""

    as_of: datetime = Field(description="Copied from the brief")
    pattern: str = Field(description="What the signals add up to that no single one shows")
    blind_spot: str = Field(description="What they suggest the current beliefs do not cover")
    overlooked: str = Field(
        default="", description="A moment in the customer's journey nobody is watching, if any"
    )
    shifts: list[Shift] = Field(default_factory=list)
    moves: list[Draft] = Field(default_factory=list)
    passed_over: str = Field(description="What was left out, and why")


class Weight(BaseModel):
    """An option's outcomes on a scale from -2 (serious setback) to 2 (major progress)."""

    if_right: float
    if_wrong: float

    def on_balance(self, confidence: float) -> float:
        return confidence * self.if_right + (1 - confidence) * self.if_wrong

    @property
    def worst(self) -> float:
        return min(self.if_right, self.if_wrong)


class Reaction(Strict):
    """How a simulated customer takes a move. Imagined, never research."""

    who: str
    effect: Effect
    says: str


class Move(Draft):
    """A proposed move, how it weighed up, and what people did about it."""

    id: str = Field(default_factory=lambda: uuid4().hex[:8])
    brand: str
    created_at: datetime = Field(default_factory=now)
    confidence: float  # In the belief, when the move was weighed
    weights: list[Weight]
    flags: list[str] = Field(default_factory=list)
    reactions: list[Reaction] = Field(default_factory=list)
    status: Status = "proposed"
    decided_at: datetime | None = None
    reason: str | None = None
    already_known: bool = False
    outcome: Outcome | None = None
    happened: str | None = None
    forecast_came_true: bool | None = None
    reviewed_at: datetime | None = None

    @property
    def decide_by(self) -> date:
        return (self.created_at + timedelta(days=self.decide_in_days)).date()

    @property
    def review_on(self) -> date:
        return (self.created_at + timedelta(days=self.forecast.check_in_days)).date()

    @property
    def best(self) -> int:
        """The option that weighs best at the current level of confidence."""
        scores = [w.on_balance(self.confidence) for w in self.weights]
        return scores.index(max(scores))


class Job(BaseModel):
    """Work queued by an approved move."""

    move_id: str
    brand: str
    owner: str
    kind: Kind
    status: Literal["queued", "ready", "used", "dropped"] = "queued"
    path: str | None = None


class Message(BaseModel):
    """Something to tell an owner. The key stops it being said twice."""

    key: str
    owner: str
    text: str
    sent: bool = False
