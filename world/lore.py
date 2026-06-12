"""Procedural names + flavour (VOID LEDGER §4.x).

Pure, deterministic helpers: every name comes from a supplied `random.Random`,
so the same seed reproduces the same universe. Nothing here touches global RNG
state or imports `ui/`.
"""
from __future__ import annotations
import random

# --- station name parts, biased loosely by type
_STATION_PREFIX = [
    "Kepler", "Tycho", "Vega", "Orion", "Cygnus", "Draco", "Lyra", "Hydra",
    "Sol", "Rigel", "Altair", "Cassi", "Perseus", "Maia", "Nyx", "Eos",
    "Tartarus", "Helios", "Borealis", "Caldera", "Meridian", "Erebus",
    "Halcyon", "Aurora", "Pallas", "Ceres", "Janus", "Triton", "Io", "Styx",
]
_STATION_SUFFIX = {
    "industrial":   ["Forge", "Works", "Foundry", "Yards", "Refinery"],
    "agricultural": ["Fields", "Croft", "Garden", "Harvest", "Greens"],
    "mining":       ["Dig", "Lode", "Quarry", "Shaft", "Seam"],
    "trade_hub":    ["Exchange", "Bazaar", "Crossing", "Gate", "Emporium"],
    "military":     ["Bastion", "Citadel", "Garrison", "Redoubt", "Watch"],
    "black_market": ["Hollow", "Shadow", "Den", "Warren", "Underdock"],
}
_ROMAN = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
          "XI", "XII", "XIII", "XIV", "XV"]

# --- faction decoration: an archetype title may get an honorific / sigil
_FACTION_EPITHET = [
    "Ascendant", "Sovereign", "United", "Greater", "Old", "Reformed",
    "Eternal", "Sovereign", "Outer", "Inner", "Free", "Grand",
]


def station_name(rng: random.Random, stype: str, used: set[str]) -> str:
    suffixes = _STATION_SUFFIX.get(stype, ["Station"])
    for _ in range(64):
        pre = rng.choice(_STATION_PREFIX)
        suf = rng.choice(suffixes)
        num = rng.choice(_ROMAN)
        name = f"{pre} {suf} {num}"
        if name not in used:
            used.add(name)
            return name
    # exhausted: fall back to a numbered unique
    n = len(used)
    name = f"{rng.choice(_STATION_PREFIX)} Depot {n}"
    used.add(name)
    return name


# --- person names for NPCs
_FIRST = [
    "Mara", "Kael", "Silas", "Vesper", "Doran", "Lyssa", "Cyrus", "Nadia",
    "Bram", "Orla", "Thane", "Iris", "Garrick", "Senna", "Roan", "Dax",
    "Vona", "Joss", "Petra", "Edda", "Calla", "Renn", "Tamsin", "Oryx",
]
_LAST = [
    "Vance", "Okonkwo", "Reyes", "Holt", "Saito", "Brandt", "Mercer",
    "Volkov", "Nakamura", "Dunne", "Castellan", "Pryor", "Achebe", "Sorel",
    "Ironwood", "Maddox", "Calderon", "Wexler", "Tovar", "Greaves",
]


def person_name(rng: random.Random, used: set[str] | None = None) -> str:
    for _ in range(64):
        name = f"{rng.choice(_FIRST)} {rng.choice(_LAST)}"
        if used is None or name not in used:
            if used is not None:
                used.add(name)
            return name
    return f"{rng.choice(_FIRST)} {rng.choice(_LAST)} {len(used or [])}"


def faction_name(rng: random.Random, base_title: str, used: set[str]) -> str:
    # ~40% of factions get an epithet prefix for variety
    if rng.random() < 0.4:
        candidate = f"{rng.choice(_FACTION_EPITHET)} {base_title}"
    else:
        candidate = base_title
    if candidate in used:
        candidate = f"{candidate} ({_ROMAN[len(used) % len(_ROMAN)]})"
    used.add(candidate)
    return candidate
