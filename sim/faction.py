"""Faction entity + war logic (VOID LEDGER).

A faction is a political-economic bloc: it controls stations, runs a treasury,
fields military strength (a function of treasury + the market caps of its bound
MARKET companies — that binding lands in VL-M2), and periodically evaluates its
neighbours for war. Wars resolve by attrition; the loser cedes border stations.

This module is pure sim logic — no `ui/` import. War evaluation is driven from
the model tick via `evaluate_wars`, which is deterministic given the supplied
RNG so a fixed seed replays identically.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum


class RepTier(Enum):
    LOCKED = "locked"        # hard docking lock
    HOSTILE = "hostile"      # docking allowed, punitive prices, no jobs
    NEUTRAL = "neutral"      # standard access
    FRIENDLY = "friendly"    # discounts, exclusive jobs
    ALLIED = "allied"        # intel + certificate-school access


@dataclass
class Faction:
    id: int
    name: str
    color: str
    archetype: str
    # personality vector in [0,1]
    personality: dict[str, float]
    controlled_stations: set[int] = field(default_factory=set)
    treasury: float = 0.0
    military_strength: float = 0.0
    company_ids: list[int] = field(default_factory=list)   # bound in VL-M2
    at_war_with: set[int] = field(default_factory=set)

    # ----- personality shortcuts
    @property
    def expansionism(self) -> float:
        return self.personality.get("expansionism", 0.5)

    @property
    def militarism(self) -> float:
        return self.personality.get("militarism", 0.5)

    @property
    def mercantilism(self) -> float:
        return self.personality.get("mercantilism", 0.5)

    @property
    def xenophobia(self) -> float:
        return self.personality.get("xenophobia", 0.5)

    @property
    def at_war(self) -> bool:
        return bool(self.at_war_with)


def recompute_strength(f: Faction, cfg, company_cap_total: float = 0.0) -> None:
    """Military strength = base + territory + bound-company market cap.

    `company_cap_total` is the summed market cap of this faction's bound MARKET
    companies; it is 0 until VL-M2 wires the binding, so until then strength is
    driven by base + territory.
    """
    f.military_strength = (
        cfg.strength_base
        + cfg.territory_strength * len(f.controlled_stations)
        + cfg.mil_cap_coef * company_cap_total
    )


def rep_tier(rep: float, cfg) -> RepTier:
    if rep < cfg.rep_lock:
        return RepTier.LOCKED
    if rep < cfg.rep_neutral:
        return RepTier.HOSTILE
    if rep < cfg.rep_friendly:
        return RepTier.NEUTRAL
    if rep < cfg.rep_allied:
        return RepTier.FRIENDLY
    return RepTier.ALLIED


def _border_neighbors(fid: int, factions: dict[int, Faction],
                      graph) -> set[int]:
    """Faction ids that share at least one route edge with faction `fid`."""
    station_owner: dict[int, int] = {}
    for f in factions.values():
        for sid in f.controlled_stations:
            station_owner[sid] = f.id
    out: set[int] = set()
    me = factions[fid]
    for sid in me.controlled_stations:
        for r in graph.neighbors(sid):
            owner = station_owner.get(r.other(sid))
            if owner is not None and owner != fid:
                out.add(owner)
    return out


def _border_stations(loser: Faction, winner: Faction, graph) -> list[int]:
    """Loser stations that touch a winner-controlled station — capturable."""
    wins = winner.controlled_stations
    out = []
    for sid in loser.controlled_stations:
        if any(r.other(sid) in wins for r in graph.neighbors(sid)):
            out.append(sid)
    return out


def evaluate_wars(factions: dict[int, Faction], graph, cfg, rng,
                  on_event=None) -> None:
    """One war-evaluation step (called every cfg.war_eval_cadence_days).

    1. Declarations: an expansionist, stronger faction may declare on a weaker
       border neighbour.
    2. Attrition: at-war pairs burn treasury + strength; the weaker side may
       cede a border station.
    3. Peace: a random roll weighted by treasury ratio ends a war.

    `on_event(kind, **payload)` is an optional sink for narration.
    """
    def emit(kind, **kw):
        if on_event is not None:
            on_event(kind, **kw)

    ids = sorted(factions)

    # --- 1. declarations
    for fid in ids:
        f = factions[fid]
        if f.expansionism < cfg.war_expansionism_gate:
            continue
        for nb_id in sorted(_border_neighbors(fid, factions, graph)):
            if nb_id in f.at_war_with or nb_id == fid:
                continue
            nb = factions[nb_id]
            if nb.military_strength <= 0:
                continue
            ratio = f.military_strength / nb.military_strength
            # militarism raises appetite; weaker target + strength edge needed
            gate = cfg.war_strength_ratio / (0.5 + f.militarism)
            if ratio >= gate and rng.random() < f.expansionism:
                f.at_war_with.add(nb_id)
                nb.at_war_with.add(fid)
                emit("war_declared", aggressor=fid, defender=nb_id)
                break  # one new war per faction per evaluation

    # --- 2. attrition (resolve each unordered pair once)
    seen: set[tuple[int, int]] = set()
    for fid in ids:
        f = factions[fid]
        for nb_id in sorted(f.at_war_with):
            key = (min(fid, nb_id), max(fid, nb_id))
            if key in seen:
                continue
            seen.add(key)
            a, b = factions[key[0]], factions[key[1]]
            for side in (a, b):
                side.treasury *= (1.0 - cfg.war_attrition_frac)
                side.military_strength *= (1.0 - cfg.war_attrition_frac)
            # weaker side may cede one border station to the stronger
            strong, weak = (a, b) if a.military_strength >= b.military_strength else (b, a)
            cedeable = _border_stations(weak, strong, graph)
            if cedeable and rng.random() < cfg.war_attrition_frac * 2:
                sid = min(cedeable)              # deterministic pick
                weak.controlled_stations.discard(sid)
                strong.controlled_stations.add(sid)
                recompute_strength(weak, cfg)
                recompute_strength(strong, cfg)
                emit("station_captured", station=sid,
                     winner=strong.id, loser=weak.id)

    # --- 3. peace
    for fid in ids:
        f = factions[fid]
        for nb_id in sorted(f.at_war_with):
            if nb_id < fid:
                continue  # handle each pair once, from the lower id
            nb = factions[nb_id]
            tot = f.treasury + nb.treasury
            # the side losing the treasury war is likelier to sue for peace
            loser_share = (min(f.treasury, nb.treasury) / tot) if tot > 0 else 0.5
            p_peace = cfg.peace_roll_base + (0.5 - loser_share) * 0.5
            if rng.random() < p_peace:
                f.at_war_with.discard(nb_id)
                nb.at_war_with.discard(fid)
                emit("peace", a=fid, b=nb_id)
