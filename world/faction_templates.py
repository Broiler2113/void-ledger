"""Faction lore archetypes (VOID LEDGER §4.2).

A small fixed set of archetypes. The generator samples 5-9 of these, then
instantiates each with a procedural name, colour, personality vector, and an
economic specialty that biases which station types and MARKET sectors it owns.

`personality` here is the archetype's *bias centre*; the generator jitters it
per run so two games with the same archetype still differ.
"""
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass(frozen=True)
class FactionArchetype:
    key: str
    title: str                       # base name, decorated by lore.py
    color: str                       # Rich/Textual colour
    personality: dict                # expansionism/militarism/mercantilism/xenophobia
    # station types this faction over-indexes on
    station_bias: tuple = ()
    blurb: str = ""


ARCHETYPES: tuple[FactionArchetype, ...] = (
    FactionArchetype(
        key="consortium",
        title="Interstellar Mercantile Consortium",
        color="#55ffff",
        personality={"expansionism": 0.45, "militarism": 0.35,
                     "mercantilism": 0.95, "xenophobia": 0.20},
        station_bias=("trade_hub", "industrial"),
        blurb="A cartel of trading houses; profit is the only flag.",
    ),
    FactionArchetype(
        key="mining_guilds",
        title="Autonomous Mining Guilds",
        color="#ffaa00",
        personality={"expansionism": 0.55, "militarism": 0.45,
                     "mercantilism": 0.70, "xenophobia": 0.35},
        station_bias=("mining", "industrial"),
        blurb="Independent rock-cutters bound by an iron compact.",
    ),
    FactionArchetype(
        key="imperial_remnant",
        title="Imperial Remnant",
        color="#ff5555",
        personality={"expansionism": 0.80, "militarism": 0.90,
                     "mercantilism": 0.30, "xenophobia": 0.75},
        station_bias=("military", "industrial"),
        blurb="The dying core of a fallen empire, still armed and proud.",
    ),
    FactionArchetype(
        key="frontier_collective",
        title="Free Frontier Collective",
        color="#55ff55",
        personality={"expansionism": 0.30, "militarism": 0.25,
                     "mercantilism": 0.55, "xenophobia": 0.10},
        station_bias=("agricultural", "mining"),
        blurb="Loose homesteaders who want only to be left alone.",
    ),
    FactionArchetype(
        key="syndicate",
        title="The Syndicate",
        color="#aa55ff",
        personality={"expansionism": 0.50, "militarism": 0.60,
                     "mercantilism": 0.80, "xenophobia": 0.40},
        station_bias=("black_market", "trade_hub"),
        blurb="Organised crime with a balance sheet and a body count.",
    ),
    FactionArchetype(
        key="theocracy",
        title="Luminous Concordat",
        color="#ffff55",
        personality={"expansionism": 0.65, "militarism": 0.55,
                     "mercantilism": 0.35, "xenophobia": 0.85},
        station_bias=("agricultural", "military"),
        blurb="A faith that holds the void itself to be sacred.",
    ),
    FactionArchetype(
        key="technocracy",
        title="Helix Technocracy",
        color="#55aaff",
        personality={"expansionism": 0.50, "militarism": 0.50,
                     "mercantilism": 0.60, "xenophobia": 0.45},
        station_bias=("industrial", "trade_hub"),
        blurb="Rule by engineers; every decision is an optimisation.",
    ),
    FactionArchetype(
        key="nomads",
        title="Drift Nomad Flotillas",
        color="# aaffaa".replace(" ", ""),
        personality={"expansionism": 0.35, "militarism": 0.30,
                     "mercantilism": 0.50, "xenophobia": 0.15},
        station_bias=("mining", "agricultural"),
        blurb="Stationless wanderers who claim the routes, not the rocks.",
    ),
    FactionArchetype(
        key="hegemony",
        title="Iron Hegemony",
        color="#cc4444",
        personality={"expansionism": 0.90, "militarism": 0.85,
                     "mercantilism": 0.40, "xenophobia": 0.60},
        station_bias=("military", "mining"),
        blurb="Conquest is policy; the border is wherever the fleet stops.",
    ),
)


def archetype_keys() -> list[str]:
    return [a.key for a in ARCHETYPES]
