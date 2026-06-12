"""GameWorld — the bridge between the procedural universe and the MARKET sim
(VOID LEDGER §8, roadmap item 3).

The MARKET sim runs underneath the whole game and stays completely unaware of
factions, stations, or routes — it is the same standalone sim MARKET ships. The
*game layer* owns the coupling:

  - every MARKET company is bound to a faction whose economic specialty matches
    the company's sector (§4.3);
  - faction military strength is recomputed each tick from the summed market cap
    of its bound companies (§8) — a stock-market crash weakens a faction;
  - each station maps to a MARKET sector, so its commodity / fuel prices are the
    sim's live supply/demand output at that node, not a separate system;
  - faction wars are evaluated on a fixed cadence using the sim's calendar.

`GameWorld.step()` is the single game tick: advance the sim, rebind any newly
founded companies, refresh military strength, and run war evaluation on cadence.
Deterministic given (cfg, seed).
"""
from __future__ import annotations
import random
from dataclasses import dataclass, field

from sim.faction import evaluate_wars, recompute_strength
from sim.model import Market
from world.generator import Universe, generate_universe

# station type → the MARKET sector names whose economy that station trades in.
# A faction's "specialty" is the union of sectors across its station types.
STATION_TYPE_SECTORS: dict[str, tuple[str, ...]] = {
    "industrial":   ("Materials", "Consumer Goods", "Tech"),
    "agricultural": ("Agriculture",),
    "mining":       ("Mining", "Energy"),
    "trade_hub":    ("Finance", "Consumer Goods"),
    "military":     ("Tech", "Materials"),
    "black_market": (),                       # no legitimate sector
}

# the sector a station prices its primary commodity against (for trade/jobs)
_PRIMARY_SECTOR_BY_TYPE = {
    "industrial":   "Materials",
    "agricultural": "Agriculture",
    "mining":       "Mining",
    "trade_hub":    "Consumer Goods",
    "military":     "Tech",
    "black_market": "Consumer Goods",
}
_FUEL_SECTOR = "Energy"          # fuel price tracks the Energy sector everywhere


@dataclass
class GameWorld:
    cfg: object
    market: Market
    universe: Universe
    # game-layer event log (faction wars etc.). MARKET keeps its own event bus
    # untouched; these are surfaced by COMMS later (VL-M8).
    events: list[tuple[int, str, dict]] = field(default_factory=list)
    pilot: object | None = None        # game.pilot.Pilot, attached for a game
    # named NPC cast (id -> NamedNpc) and live job state
    npcs: dict[int, object] = field(default_factory=dict)
    jobs: dict[int, list] = field(default_factory=dict)   # station_id -> board
    contact_offers: list = field(default_factory=list)     # exclusive NPC offers
    _war_rng: random.Random = field(default_factory=lambda: random.Random(0))
    _travel_rng: random.Random = field(default_factory=lambda: random.Random(0))
    _jobs_rng: random.Random = field(default_factory=lambda: random.Random(0))
    _next_job_id: int = 1000
    _next_loan_id: int = 1
    _next_policy_id: int = 1
    _sector_id_by_name: dict[str, int] = field(default_factory=dict)
    _bound_company_ids: set[int] = field(default_factory=set)

    # ----------------------------------------------------- construction
    @classmethod
    def new(cls, cfg, *, attach_player: bool = False) -> "GameWorld":
        market = Market(cfg.market)
        if attach_player:
            market.attach_player()
        universe = generate_universe(cfg, cfg.seed)
        gw = cls(cfg=cfg, market=market, universe=universe,
                 _war_rng=random.Random(cfg.seed ^ 0x5EED),
                 _travel_rng=random.Random(cfg.seed ^ 0x7A11),
                 _jobs_rng=random.Random(cfg.seed ^ 0x10B5))
        gw._index_sectors()
        gw._assign_station_sectors()
        gw._bind_companies()
        gw.refresh_military()
        gw._populate_npcs_and_jobs()
        return gw

    def next_job_id(self) -> int:
        jid = self._next_job_id
        self._next_job_id += 1
        return jid

    def next_loan_id(self) -> int:
        lid = self._next_loan_id
        self._next_loan_id += 1
        return lid

    def next_policy_id(self) -> int:
        pid = self._next_policy_id
        self._next_policy_id += 1
        return pid

    def _populate_npcs_and_jobs(self) -> None:
        """Build the named NPC cast once and seed every station's board."""
        from game.npc import generate_named_npcs
        from game.jobs import refresh_boards
        self.npcs = generate_named_npcs(self.universe, self.cfg, self._jobs_rng)
        refresh_boards(self, self._jobs_rng)

    def attach_pilot(self, name: str = "Pilot") -> object:
        """Create a fresh pilot docked at a neutral starting station."""
        from game.pilot import new_pilot
        from game.jobs import make_contact_offers
        self.pilot = new_pilot(self.cfg, self.universe.start_station_id, name)
        self.contact_offers = make_contact_offers(self, self._jobs_rng)
        return self.pilot

    def _index_sectors(self) -> None:
        self._sector_id_by_name = {
            s.name: s.id for s in self.market.world.sectors}

    def _sector_id(self, name: str) -> int | None:
        # refresh lazily — niche sectors are born at runtime
        if name not in self._sector_id_by_name:
            self._index_sectors()
        return self._sector_id_by_name.get(name)

    # ----------------------------------------------------- bindings
    def _assign_station_sectors(self) -> None:
        for st in self.universe.stations.values():
            name = _PRIMARY_SECTOR_BY_TYPE.get(st.type, "Consumer Goods")
            st.sector_id = self._sector_id(name)

    def faction_specialty_sectors(self, fid: int) -> set[int]:
        """MARKET sector ids a faction's economy specializes in."""
        f = self.universe.factions[fid]
        names: set[str] = set()
        # specialty follows the station types the faction actually controls
        for sid in f.controlled_stations:
            st = self.universe.stations[sid]
            names.update(STATION_TYPE_SECTORS.get(st.type, ()))
        out = set()
        for n in names:
            sid = self._sector_id(n)
            if sid is not None:
                out.add(sid)
        return out

    def _bind_companies(self) -> None:
        """Assign every unbound MARKET company to a faction whose specialty
        covers the company's sector. Uses greedy least-loaded balancing among
        eligible factions (tie broken by lowest id) so power spreads evenly and
        no specializing faction is starved. Deterministic."""
        fids = sorted(self.universe.factions)
        specialty = {fid: self.faction_specialty_sectors(fid) for fid in fids}
        load = {fid: len(self.universe.factions[fid].company_ids) for fid in fids}
        for cid, c in sorted(self.market.companies.items()):
            if cid in self._bound_company_ids:
                continue
            sec = c.primary_sector
            eligible = [fid for fid in fids if sec in specialty[fid]]
            if not eligible:
                # no faction specializes here (e.g. a runtime niche sector):
                # spread across every faction instead
                eligible = fids
            # fewest companies wins; ties → lowest faction id (eligible is sorted)
            fid = min(eligible, key=lambda f: (load[f], f))
            c.faction_id = fid
            self.universe.factions[fid].company_ids.append(cid)
            self._bound_company_ids.add(cid)
            load[fid] += 1

    # ----------------------------------------------------- economy reads
    def faction_company_cap(self, fid: int) -> float:
        f = self.universe.factions[fid]
        total = 0.0
        for cid in f.company_ids:
            c = self.market.companies.get(cid)
            if c is not None and c.lifecycle.value != "dead":
                total += c.market_cap
        return total

    def refresh_military(self) -> None:
        for fid, f in self.universe.factions.items():
            recompute_strength(f, self.cfg.faction,
                               company_cap_total=self.faction_company_cap(fid))

    def station_commodity_price(self, station_id: int) -> float:
        """Live MARKET price of the station's primary commodity sector."""
        st = self.universe.stations[station_id]
        if st.sector_id is None:
            return 0.0
        try:
            return self.market.world.sector(st.sector_id).avg_unit_price
        except KeyError:
            return 0.0

    def station_fuel_price(self, station_id: int) -> float:
        """Fuel price = Energy-sector price, modulated by local conditions.

        Refineries/industrial nodes sell cheaper; remote/black-market nodes
        charge a premium. The base level moves with the live sim."""
        sid = self._sector_id(_FUEL_SECTOR)
        base = 1.0
        if sid is not None:
            try:
                base = self.market.world.sector(sid).avg_unit_price
            except KeyError:
                base = 1.0
        st = self.universe.stations[station_id]
        mult = {
            "industrial": 0.9, "mining": 0.95, "trade_hub": 1.0,
            "agricultural": 1.1, "military": 1.05, "black_market": 1.3,
        }.get(st.type, 1.0)
        return base * mult

    # ----------------------------------------------------- tick
    def step(self) -> list[dict]:
        """One game tick. Returns travel/hazard events for the active pilot
        (empty when no pilot or docked)."""
        self.market.step()
        self._bind_companies()          # bind any newly founded companies
        self.refresh_military()
        cadence = self.cfg.faction.war_eval_cadence_days
        day = self.market.clock.calendar.day
        if day % cadence == 0:
            evaluate_wars(self.universe.factions, self.universe.graph,
                          self.cfg.faction, self._war_rng,
                          on_event=self._on_war_event)

        # jobs: age out expired postings/contracts; refill boards weekly and
        # refresh NPC contact offers (gated on the pilot's current rep).
        from game import jobs as jobs_mod
        for c in jobs_mod.expire_jobs(self):
            self.events.append((day, "job_expired", {"job": c.id}))
        if day % self.cfg.jobs.refresh_cadence_days == 0:
            jobs_mod.refresh_boards(self, self._jobs_rng)
            if self.pilot is not None:
                self.contact_offers = jobs_mod.make_contact_offers(
                    self, self._jobs_rng)

        pilot_events: list[dict] = []
        if self.pilot is not None and self.pilot.alive:
            if self.pilot.in_transit:
                from game.travel import advance_travel
                pilot_events = advance_travel(self, self.pilot, self._travel_rng)
                # on arrival, settle any contracts bound for this station
                if any(ev.get("kind") == "arrival" for ev in pilot_events):
                    pilot_events.extend(jobs_mod.on_arrival(self, self.pilot))
            if self.pilot.alive:
                # debt service + insurance renewals run every tick (§12)
                from game import banking, insurance, intelligence
                pilot_events.extend(banking.accrue_and_bill(self, self.pilot))
                pilot_events.extend(insurance.tick_policies(self, self.pilot))
                intelligence.prune_stale(self, self.pilot)
                self.pilot.stats["days_survived"] += 1
                if self.pilot.ship.maintenance_due > 0:
                    self.pilot.ship.maintenance_due -= 1
        return pilot_events

    def _on_war_event(self, kind: str, **payload) -> None:
        self.events.append((self.market.clock.calendar.day, kind, payload))
