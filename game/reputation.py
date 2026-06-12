"""Reputation — the faction standing tracker + access control (VOID LEDGER §5.3).

Faction reputation runs −1000..+1000 and sorts into five tiers (LOCKED, HOSTILE,
NEUTRAL, FRIENDLY, ALLIED). The tier decides everything a faction lets the pilot
do at its stations:

  * **LOCKED** (< rep_lock): hard docking lock — refused entry.
  * **HOSTILE** (< neutral): docking allowed, punitive prices, no job board.
  * **NEUTRAL**: standard access and prices.
  * **FRIENDLY** (400+): discounted services, exclusive jobs.
  * **ALLIED** (800+): intel-network + certificate-school access.

This module is the single source of truth for those gates so jobs, banking,
intel, certificates, and (later) the UI all agree. Pure reads over the pilot's
rep dict (which lives on the pilot and is wiped on permadeath). No `ui/`.
"""
from __future__ import annotations

from sim.faction import RepTier, rep_tier


def tier(gw, pilot, faction_id: int) -> RepTier:
    return rep_tier(pilot.get_rep(faction_id), gw.cfg.faction)


def can_dock(gw, pilot, faction_id: int) -> bool:
    """Docking is refused only below the hard lock threshold (§5.3)."""
    return tier(gw, pilot, faction_id) != RepTier.LOCKED


def can_use_job_board(gw, pilot, faction_id: int) -> bool:
    """Hostile/locked standing means no job-board access (§5.3)."""
    return tier(gw, pilot, faction_id) in (
        RepTier.NEUTRAL, RepTier.FRIENDLY, RepTier.ALLIED)


def can_access_intel_network(gw, pilot, faction_id: int) -> bool:
    """Allied standing exposes the intel network legitimately (§5.3 / §13.2)."""
    return tier(gw, pilot, faction_id) == RepTier.ALLIED


def has_exclusive_jobs(gw, pilot, faction_id: int) -> bool:
    return tier(gw, pilot, faction_id) in (RepTier.FRIENDLY, RepTier.ALLIED)


def price_multiplier(gw, pilot, faction_id: int) -> float:
    """Service / commodity price multiplier for the pilot's standing (§5.3)."""
    rc = gw.cfg.reputation
    return {
        RepTier.LOCKED:   rc.price_hostile,
        RepTier.HOSTILE:  rc.price_hostile,
        RepTier.NEUTRAL:  rc.price_neutral,
        RepTier.FRIENDLY: rc.price_friendly,
        RepTier.ALLIED:   rc.price_allied,
    }[tier(gw, pilot, faction_id)]


def interdiction_multiplier(gw, pilot, faction_id: int) -> float:
    """How standing scales interdiction risk in a faction's space."""
    rc = gw.cfg.reputation
    t = tier(gw, pilot, faction_id)
    if t in (RepTier.LOCKED, RepTier.HOSTILE):
        return rc.interdict_hostile
    if t == RepTier.FRIENDLY:
        return rc.interdict_friendly
    if t == RepTier.ALLIED:
        return rc.interdict_allied
    return 1.0
