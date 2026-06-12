"""Pilot entity (VOID LEDGER §15 — minimal in VL-M3).

The pilot is the player: credits, current location, a ship, faction reputation,
and an alive/dead flag. Certificates and full progression arrive in VL-M7; for
now the pilot carries just enough state for travel, hazard, and death. All
runtime state is transient and reset on permadeath (VL-M9) — nothing here is
intended to survive a death except the death-screen stats.
"""
from __future__ import annotations
from dataclasses import dataclass, field

from game.ship import Ship, starter_ship


@dataclass
class Pilot:
    name: str
    credits: float
    current_station_id: int
    ship: Ship
    alive: bool = True
    death_reason: str | None = None
    death_day: int | None = None
    # faction id -> reputation (-1000..+1000); formalized in VL-M7
    rep: dict[int, float] = field(default_factory=dict)
    # in-transit voyage (game.travel.Voyage) or None when docked
    voyage: object | None = None
    # accepted, not-yet-completed contracts (game.jobs.Contract)
    active_contracts: list = field(default_factory=list)
    # banking + insurance (VL-M5). credit_score 0..1000, starts neutral.
    credit_score: float = 500.0
    loans: list = field(default_factory=list)        # game.banking.Loan
    policies: list = field(default_factory=list)     # game.insurance.Policy
    bounties: list = field(default_factory=list)      # debt-enforcement bounties
    # grey economy + intel (VL-M6)
    intel: list = field(default_factory=list)         # game.intelligence.IntelReport
    flagged_for_interdiction: bool = False            # set by a detected hack
    # certificates (VL-M7) — game.certificates.Certificate; lost on permadeath
    certificates: list = field(default_factory=list)
    # lifetime tallies for the death screen
    stats: dict = field(default_factory=lambda: {
        "days_survived": 0,
        "jobs_completed": 0,
        "credits_earned": 0.0,
        "distance_ticks": 0,
        "hazards_survived": 0,
        "stations_visited": 1,
    })

    @property
    def in_transit(self) -> bool:
        return self.voyage is not None

    @property
    def docked(self) -> bool:
        return self.voyage is None and self.alive

    def get_rep(self, faction_id: int) -> float:
        return self.rep.get(faction_id, 0.0)

    def adjust_rep(self, faction_id: int, delta: float,
                   lo: float = -1000.0, hi: float = 1000.0) -> None:
        self.rep[faction_id] = max(lo, min(hi, self.get_rep(faction_id) + delta))

    def die(self, reason: str, day: int) -> None:
        self.alive = False
        self.death_reason = reason
        self.death_day = day


def new_pilot(cfg, start_station_id: int, name: str = "Pilot") -> Pilot:
    """Create a fresh pilot docked at `start_station_id` with a starter ship.

    Every pilot is certified at creation with the Commercial Pilot Licence
    (VOID LEDGER §15) — the baseline permit to fly a civilian hull."""
    from game.certificates import grant_starting_cert
    pilot = Pilot(
        name=name,
        credits=cfg.ship.pilot_start_credits,
        current_station_id=start_station_id,
        ship=starter_ship(cfg.ship),
    )
    grant_starting_cert(pilot)
    return pilot
