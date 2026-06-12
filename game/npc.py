"""NPC cast — named story contacts + procedural crowd (VOID LEDGER §11).

Two populations:

  * **Named contacts** (~8): generated once at world start, tied to a faction and
    a home station, each with a role archetype (rival / mentor / informant /
    loan shark). They send COMMS messages, offer above-board contact jobs, and
    react to *faction* reputation only — never to individual actions (§11.1).
  * **Procedural crowd**: every station has a small roster of minor NPCs (dock
    clerks, traders, factors, patrol captains). They post the station's board
    jobs and add flavour. Computed deterministically from the station id, so the
    same universe always shows the same faces without storing them all (§11.2).

Pure + deterministic: every name/role comes from a seeded `random.Random`.
Nothing here imports `ui/` or touches the MARKET sim.
"""
from __future__ import annotations
import random
from dataclasses import dataclass, field
from enum import Enum

from world import lore


class NpcArchetype(str, Enum):
    RIVAL = "rival"            # competes for board contracts; hire or enemy
    MENTOR = "mentor"          # market/route tips; unlocks at neutral rep
    INFORMANT = "informant"    # sells faction intel for credits
    LOAN_SHARK = "loan_shark"  # brutal credit, no checks; default = consequences


# the four named archetypes, in canonical order; n_named NPCs are drawn by
# cycling through these so every archetype is represented.
_NAMED_ORDER = (NpcArchetype.RIVAL, NpcArchetype.MENTOR,
                NpcArchetype.INFORMANT, NpcArchetype.LOAN_SHARK)

# procedural-crowd roles
CROWD_ROLES = ("dock_clerk", "trader", "factor", "patrol_captain")

# tiny ASCII portrait per archetype (§11.1 "portraits (ASCII art block)")
_PORTRAIT = {
    NpcArchetype.RIVAL: (
        r" .--. ",
        r"(>  <)",
        r" \__/ ",
    ),
    NpcArchetype.MENTOR: (
        r" .--. ",
        r"(o..o)",
        r" `==' ",
    ),
    NpcArchetype.INFORMANT: (
        r" .--. ",
        r"(-..-)",
        r" |==| ",
    ),
    NpcArchetype.LOAN_SHARK: (
        r" .--. ",
        r"($_$)",
        r" \~~/ ",
    ),
}

_BLURB = {
    NpcArchetype.RIVAL: "Freelancer working the same lanes you are.",
    NpcArchetype.MENTOR: "Old hand who shares hard-won route lore.",
    NpcArchetype.INFORMANT: "Sells faction secrets — accurate, for a price.",
    NpcArchetype.LOAN_SHARK: "Lends to anyone. Collects from everyone.",
}


@dataclass
class NamedNpc:
    id: int
    name: str
    archetype: NpcArchetype
    faction_id: int
    home_station_id: int
    rep_gate: float                 # min faction rep to unlock offers
    blurb: str = ""
    portrait: tuple[str, ...] = ()

    def unlocked(self, pilot) -> bool:
        """The named NPC engages once the pilot's rep with its faction clears
        the archetype's gate. Loan sharks / rivals have a -1000 gate (always)."""
        return pilot.get_rep(self.faction_id) >= self.rep_gate


@dataclass
class CrowdNpc:
    name: str
    role: str
    faction_id: int
    station_id: int


def _rep_gate(cfg, archetype: NpcArchetype) -> float:
    return {
        NpcArchetype.RIVAL: cfg.npc.rival_rep_gate,
        NpcArchetype.MENTOR: cfg.npc.mentor_rep_gate,
        NpcArchetype.INFORMANT: cfg.npc.informant_rep_gate,
        NpcArchetype.LOAN_SHARK: cfg.npc.loan_shark_rep_gate,
    }[archetype]


def generate_named_npcs(universe, cfg, rng: random.Random) -> dict[int, NamedNpc]:
    """Build the fixed cast of ~`cfg.npc.n_named` story contacts, tied to a
    spread of factions and home stations. Deterministic given `rng`."""
    used: set[str] = set()
    fids = sorted(universe.factions)
    npcs: dict[int, NamedNpc] = {}
    # stations grouped by faction, so a contact lives in territory it aligns to
    by_faction: dict[int, list[int]] = {fid: [] for fid in fids}
    for sid, st in universe.stations.items():
        if st.faction_id in by_faction:
            by_faction[st.faction_id].append(sid)
    for fid in by_faction:
        by_faction[fid].sort()

    n = cfg.npc.n_named
    for i in range(n):
        archetype = _NAMED_ORDER[i % len(_NAMED_ORDER)]
        fid = fids[i % len(fids)]
        homes = by_faction.get(fid) or sorted(universe.stations)
        home = homes[rng.randrange(len(homes))]
        npcs[i] = NamedNpc(
            id=i,
            name=lore.person_name(rng, used),
            archetype=archetype,
            faction_id=fid,
            home_station_id=home,
            rep_gate=_rep_gate(cfg, archetype),
            blurb=_BLURB[archetype],
            portrait=_PORTRAIT[archetype],
        )
    return npcs


def crowd_for_station(station, cfg) -> list[CrowdNpc]:
    """Deterministic minor-NPC roster for a station, derived from its id so the
    same station always shows the same faces (no global storage needed)."""
    rng = random.Random((station.id << 8) ^ 0xC0FFEE)
    lo, hi = cfg.npc.crowd_per_station
    count = rng.randint(lo, hi)
    used: set[str] = set()
    crowd: list[CrowdNpc] = []
    for _ in range(count):
        crowd.append(CrowdNpc(
            name=lore.person_name(rng, used),
            role=rng.choice(CROWD_ROLES),
            faction_id=station.faction_id,
            station_id=station.id,
        ))
    return crowd
