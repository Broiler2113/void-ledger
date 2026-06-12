"""Procedural universe generator (VOID LEDGER §4).

`generate_universe(cfg, seed)` runs once at game start and returns a fully wired
`Universe`: 5-9 factions, 200+ stations clustered around faction cores, and a
connected route graph whose edges carry fuel cost, travel ticks, hazard, and
optional express lanes. Deterministic: the same (cfg, seed) reproduces an
identical universe byte-for-byte in its structural fields.

Pure generation — no `Market`, no `ui/`. The MARKET company↔faction binding and
station↔sector mapping are layered on in VL-M2.
"""
from __future__ import annotations
import math
import random
from dataclasses import dataclass

import numpy as np
from noise import pnoise2

from sim.faction import Faction, recompute_strength
from sim.route import Route, RouteGraph
from sim.station import (Station, default_security, services_for)
from world import faction_templates as ft
from world import lore


@dataclass
class Universe:
    factions: dict[int, Faction]
    stations: dict[int, Station]
    graph: RouteGraph
    seed: int

    @property
    def start_station_id(self) -> int:
        """A neutral-ish starting dock: the lowest-id trade hub, else id 0."""
        hubs = [s.id for s in self.stations.values() if s.type == "trade_hub"]
        return min(hubs) if hubs else min(self.stations)


# --------------------------------------------------------------- helpers
class _UnionFind:
    def __init__(self, ids):
        self.p = {i: i for i in ids}

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _weighted_choice(rng: random.Random, weights: dict[str, float]) -> str:
    keys = list(weights)
    cum, total = [], 0.0
    for k in keys:
        total += weights[k]
        cum.append(total)
    r = rng.random() * total
    for k, c in zip(keys, cum):
        if r <= c:
            return k
    return keys[-1]


# --------------------------------------------------------------- factions
def _make_factions(cfg, rng: random.Random) -> dict[int, Faction]:
    ucfg, fcfg = cfg.universe, cfg.faction
    n = rng.randint(ucfg.n_factions_min, ucfg.n_factions_max)
    n = min(n, len(ft.ARCHETYPES))
    chosen = rng.sample(ft.ARCHETYPES, n)

    used_names: set[str] = set()
    factions: dict[int, Faction] = {}
    for fid, arch in enumerate(chosen):
        # jitter the archetype personality so runs differ
        pers = {}
        for trait, base in arch.personality.items():
            jit = (rng.random() - 0.5) * 0.2
            pers[trait] = max(0.0, min(1.0, base + jit))
        factions[fid] = Faction(
            id=fid,
            name=lore.faction_name(rng, arch.title, used_names),
            color=arch.color,
            archetype=arch.key,
            personality=pers,
            treasury=fcfg.treasury_start * (0.75 + 0.5 * rng.random()),
        )
    return factions


# --------------------------------------------------------------- stations
def _faction_core_positions(factions, rng: random.Random) -> dict[int, np.ndarray]:
    """Place faction cores on a jittered ring so clusters separate cleanly."""
    ids = sorted(factions)
    n = len(ids)
    cores = {}
    for i, fid in enumerate(ids):
        ang = 2 * math.pi * i / n + (rng.random() - 0.5) * (math.pi / n)
        radius = 0.32 + 0.05 * (rng.random() - 0.5)
        cores[fid] = np.array([0.5 + radius * math.cos(ang),
                               0.5 + radius * math.sin(ang)])
    return cores


def _make_stations(cfg, rng: random.Random, factions, cores) -> dict[int, Station]:
    ucfg = cfg.universe
    ids = sorted(factions)
    n_stations = ucfg.n_stations
    # distribute stations across factions (roughly even, mild jitter)
    base = n_stations // len(ids)
    counts = {fid: base for fid in ids}
    for _ in range(n_stations - base * len(ids)):
        counts[rng.choice(ids)] += 1

    used_names: set[str] = set()
    stations: dict[int, Station] = {}
    sid = 0
    for fid in ids:
        f = factions[fid]
        arch = next(a for a in ft.ARCHETYPES if a.key == f.archetype)
        # per-faction type weights: boost the archetype's biased types
        weights = dict(ucfg.station_type_weights)
        for biased in arch.station_bias:
            weights[biased] = weights.get(biased, 0.1) * 3.0
        core = cores[fid]
        for _ in range(counts[fid]):
            stype = _weighted_choice(rng, weights)
            pos = core + np.array([rng.gauss(0, ucfg.cluster_sigma),
                                   rng.gauss(0, ucfg.cluster_sigma)])
            pos = np.clip(pos, 0.02, 0.98)
            st = Station(
                id=sid,
                name=lore.station_name(rng, stype, used_names),
                type=stype,
                faction_id=fid,
                pos=(float(pos[0]), float(pos[1])),
                security_level=round(default_security(stype)
                                     + (rng.random() - 0.5) * 0.1, 3),
                docking_fee=round(50 + rng.random() * 450, 2),
                services=services_for(stype),
            )
            stations[sid] = st
            f.controlled_stations.add(sid)
            sid += 1
    return stations


# --------------------------------------------------------------- routes
def _hazard_at(cfg, x: float, y: float, seed: int) -> float:
    s = cfg.universe.hazard_noise_scale
    base = seed % 256
    v = pnoise2(x * s, y * s, octaves=3, base=base)   # ~[-1, 1]
    return max(0.0, min(1.0, (v + 1.0) * 0.5))


def _build_routes(cfg, rng: random.Random, stations, seed: int) -> RouteGraph:
    ucfg = cfg.universe
    ids = sorted(stations)
    pos = np.array([stations[i].pos for i in ids])           # (N,2)
    owner = np.array([stations[i].faction_id for i in ids])
    # pairwise distances
    diff = pos[:, None, :] - pos[None, :, :]
    dmat = np.sqrt((diff ** 2).sum(-1))                       # (N,N)
    np.fill_diagonal(dmat, np.inf)

    graph = RouteGraph()
    for i in ids:
        graph.add_station(i)

    def edge(i_idx: int, j_idx: int) -> None:
        a, b = ids[i_idx], ids[j_idx]
        if a == b or graph.has_edge(a, b):
            return
        d = float(dmat[i_idx, j_idx])
        if not math.isfinite(d):
            return
        mx = (pos[i_idx, 0] + pos[j_idx, 0]) / 2
        my = (pos[i_idx, 1] + pos[j_idx, 1]) / 2
        hazard = _hazard_at(cfg, mx, my, seed)
        if owner[i_idx] != owner[j_idx]:
            hazard = min(1.0, hazard + ucfg.border_hazard_boost)
        fuel = round(d * ucfg.fuel_cost_per_unit_dist, 2)
        ticks = max(ucfg.min_ticks, int(round(d * ucfg.ticks_per_unit_dist)))
        express = rng.random() < ucfg.express_lane_frac
        graph.add_route(Route(
            a=a, b=b, fuel_cost=fuel, distance_ticks=ticks,
            hazard_level=round(hazard, 3),
            has_express_lane=express,
            express_fee=round(fuel * ucfg.express_fee_frac, 2) if express else 0.0,
        ))

    # 1. kNN intra-cluster connectivity
    k = ucfg.knn_intra
    for i_idx in range(len(ids)):
        nearest = np.argsort(dmat[i_idx])[:k]
        for j_idx in nearest:
            edge(i_idx, int(j_idx))

    # 2. sparse cross-faction border edges
    n_border = int(round(ucfg.border_edge_frac * len(ids)))
    attempts = 0
    added = 0
    while added < n_border and attempts < n_border * 20:
        attempts += 1
        i_idx = rng.randrange(len(ids))
        # nearest station of a DIFFERENT faction
        order = np.argsort(dmat[i_idx])
        for j_idx in order:
            if owner[j_idx] != owner[i_idx]:
                if not graph.has_edge(ids[i_idx], ids[int(j_idx)]):
                    edge(i_idx, int(j_idx))
                    added += 1
                break

    # 3. force global connectivity via nearest cross-component links
    uf = _UnionFind(ids)
    for r in graph.routes:
        uf.union(r.a, r.b)
    # group component representatives → member index lists
    comps: dict[int, list[int]] = {}
    for idx, sid in enumerate(ids):
        comps.setdefault(uf.find(sid), []).append(idx)
    while len(comps) > 1:
        reps = list(comps)
        c0 = comps[reps[0]]
        # find nearest pair between component 0 and any other
        best = None
        for other in reps[1:]:
            for i_idx in c0:
                sub = dmat[i_idx, comps[other]]
                j_local = int(np.argmin(sub))
                d = float(sub[j_local])
                j_idx = comps[other][j_local]
                if best is None or d < best[0]:
                    best = (d, i_idx, j_idx, other)
        _, i_idx, j_idx, other = best
        edge(i_idx, j_idx)
        comps[reps[0]] = c0 + comps.pop(other)
        # rebuild union for the merged set is unnecessary; loop recomputes comps
        merged = {reps[0]: comps[reps[0]]}
        for kk, vv in comps.items():
            if kk != reps[0]:
                merged[kk] = vv
        comps = merged

    return graph


# --------------------------------------------------------------- entry
def generate_universe(cfg, seed: int | None = None) -> Universe:
    seed = cfg.seed if seed is None else seed
    rng = random.Random(seed)

    factions = _make_factions(cfg, rng)
    cores = _faction_core_positions(factions, rng)
    stations = _make_stations(cfg, rng, factions, cores)
    graph = _build_routes(cfg, rng, stations, seed)

    for f in factions.values():
        recompute_strength(f, cfg.faction)

    return Universe(factions=factions, stations=stations, graph=graph, seed=seed)
