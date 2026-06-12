"""Append-only event log + periodic snapshots → scrub, replay, CSV export.

Stubs only — wiring lands across milestones; CSV export becomes fully usable
by M10. Dead companies compress out of the live registries into snapshots so
memory stays bounded across an endless run (TDD §10).
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Snapshot:
    day: int
    payload: dict[str, Any] = field(default_factory=dict)


class History:
    def __init__(self) -> None:
        self.snapshots: list[Snapshot] = []

    def record(self, day: int, payload: dict[str, Any]) -> None:
        self.snapshots.append(Snapshot(day=day, payload=payload))

    def to_csv(self, path: str) -> None:
        """M10 — dump price series, fundamentals, macro, portfolio."""
        raise NotImplementedError
