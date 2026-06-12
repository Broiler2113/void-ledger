"""Event bus → news feed.

Append-only. The UI subscribes for the scrolling narration; `data/history.py`
persists for replay and CSV export.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class EventKind(str, Enum):
    TRADE = "trade"
    EARNINGS = "earnings"
    IPO = "ipo"
    BANKRUPTCY = "bankruptcy"
    RATE_DECISION = "rate_decision"
    NICHE_BIRTH = "niche_birth"
    NICHE_DEATH = "niche_death"
    MARGIN_CALL = "margin_call"
    # v2:
    TAKEOVER = "takeover"
    FRAUD_EXPOSED = "fraud_exposed"


@dataclass
class Event:
    day: int
    kind: EventKind
    payload: dict[str, Any] = field(default_factory=dict)
    narration: str = ""


class EventBus:
    """Append-only event log + a read API for the news feed.

    `emit` buffers; `flush` (once per tick) moves the buffer into the
    permanent log. The UI and the player read the log through `recent` /
    `by_kind` / `headlines` — none of which mutate it, so subscribers can
    poll freely without disturbing the simulation.
    """

    def __init__(self) -> None:
        self._buf: list[Event] = []
        self._all: list[Event] = []

    def emit(self, event: Event) -> None:
        self._buf.append(event)

    def flush(self) -> list[Event]:
        out, self._buf = self._buf, []
        self._all.extend(out)
        return out

    @property
    def all_events(self) -> list[Event]:
        return self._all

    # ----------------------------------------------------- news-feed reads
    def recent(self, n: int = 20, kind: "EventKind | None" = None) -> list[Event]:
        """The last `n` flushed events, newest last. Optionally filter by kind."""
        src = self._all if kind is None else [e for e in self._all if e.kind == kind]
        return src[-n:]

    def by_kind(self, kind: EventKind) -> list[Event]:
        return [e for e in self._all if e.kind == kind]

    def headlines(self, n: int = 20) -> list[str]:
        """Human-readable narration strings for the most recent events."""
        return [f"day {e.day:>5}  {e.narration}" for e in self.recent(n)
                if e.narration]
