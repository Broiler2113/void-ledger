"""Jobs — the contract board + NPC contact offers (VOID LEDGER §9).

A `Contract` is a plain delivery/objective with a *fixed* payout (no dynamic
clauses in v1, §9.2). Seven types span the design (§9.1): cargo hauling, courier,
bounty, salvage, smuggling, prospecting, espionage. Discovery is twofold (§9.3):

  * the **station board** holds `board_size_per_station` open postings, refreshed
    weekly and aged out after `job_ttl_days`;
  * **named NPC contacts** send exclusive offers that pay 20-40% above board
    rates and bypass the board entirely.

Payouts scale with the live MARKET macro layer (§8): a recession depresses pay,
a boom lifts it, via the central bank's measured output gap. Everything here is
deterministic given the supplied RNG, reads `GameWorld` for routes/stations, and
mutates only the pilot/ship — never `ui/`, never the MARKET sim's own state.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum


class JobType(str, Enum):
    CARGO_HAULING = "cargo_hauling"
    COURIER = "courier"
    BOUNTY = "bounty"
    SALVAGE = "salvage"
    SMUGGLING = "smuggling"
    PROSPECTING = "prospecting"
    ESPIONAGE = "espionage"


class JobStatus(str, Enum):
    OPEN = "open"            # posted, not yet accepted
    ACCEPTED = "accepted"    # in the pilot's manifest
    COMPLETED = "completed"
    EXPIRED = "expired"      # aged out / accepted-but-missed deadline
    FAILED = "failed"        # cargo lost (e.g. impounded) before delivery


# job types that load a physical cargo lot into the hold on accept and require
# delivering it to complete. Others (bounty/salvage/prospect/espionage) are
# objective hops that complete on arrival at the destination.
CARGO_JOBS = (JobType.CARGO_HAULING, JobType.SMUGGLING, JobType.COURIER)
# job types whose cargo is always contraband
CONTRABAND_JOBS = (JobType.SMUGGLING,)
# commodity label per job type (flavour; cargo jobs name a good for the manifest)
_CARGO_LABEL = {
    JobType.CARGO_HAULING: "Industrial Components",
    JobType.SMUGGLING: "Sealed Contraband",
    JobType.COURIER: "Sealed Package",
}


@dataclass
class Contract:
    id: int
    jtype: JobType
    employer_faction_id: int
    origin_station_id: int
    dest_station_id: int
    payout: float
    posted_day: int
    expires_day: int
    route_ticks: int
    cargo_good: str | None = None
    cargo_units: float = 0.0
    contraband: bool = False
    risk_flag: str = "None"
    status: JobStatus = JobStatus.OPEN
    source: str = "board"           # "board" | "contact"
    contact_npc_id: int | None = None

    @property
    def is_cargo(self) -> bool:
        return self.jtype in CARGO_JOBS

    def display(self, gw) -> str:
        """The plain-text JOBS entry (§9.2)."""
        stn = gw.universe.stations
        fac = gw.universe.factions.get(self.employer_faction_id)
        emp = fac.name if fac else "Independent"
        cargo = (f"{self.cargo_good} ({self.cargo_units:.0f}t)"
                 if self.is_cargo else "—")
        return (
            f"[JOB-{self.id:04d}]  {self.jtype.value.replace('_', ' ').upper()}\n"
            f"Employer:   {emp}\n"
            f"Route:      {stn[self.origin_station_id].name} -> "
            f"{stn[self.dest_station_id].name}\n"
            f"Cargo:      {cargo}\n"
            f"Payout:     {self.payout:,.0f} cr on delivery\n"
            f"Expires:    Day {self.expires_day}\n"
            f"Risk flag:  {self.risk_flag}"
        )


# --------------------------------------------------------------- pay scaling
def macro_pay_multiplier(market, cfg) -> float:
    """Pay multiplier from the sim's measured output gap (§8): boom lifts pay,
    recession depresses it. clamp(1 + gap*coef, lo, hi)."""
    jc = cfg.jobs
    gap = getattr(market.macro, "output_gap", 0.0)
    mult = 1.0 + gap * jc.macro_gap_coef
    return max(jc.macro_mult_lo, min(jc.macro_mult_hi, mult))


def _job_type_for_station(stype: str, rng) -> JobType:
    """Bias the kind of work a station posts by its type."""
    bias: dict[str, tuple[JobType, ...]] = {
        "industrial":   (JobType.CARGO_HAULING, JobType.CARGO_HAULING,
                         JobType.COURIER, JobType.SALVAGE),
        "agricultural": (JobType.CARGO_HAULING, JobType.COURIER,
                         JobType.PROSPECTING),
        "mining":       (JobType.PROSPECTING, JobType.PROSPECTING,
                         JobType.CARGO_HAULING, JobType.SALVAGE),
        "trade_hub":    (JobType.CARGO_HAULING, JobType.COURIER,
                         JobType.BOUNTY, JobType.ESPIONAGE),
        "military":     (JobType.BOUNTY, JobType.BOUNTY,
                         JobType.ESPIONAGE, JobType.COURIER),
        "black_market": (JobType.SMUGGLING, JobType.SMUGGLING,
                         JobType.BOUNTY, JobType.COURIER),
    }.get(stype, (JobType.CARGO_HAULING, JobType.COURIER))
    return rng.choice(bias)


def _pick_destination(gw, origin: int, rng) -> tuple[int, int]:
    """Choose a reachable destination and its shortest-path tick cost.
    Returns (dest_station_id, route_ticks). Falls back to a neighbour."""
    graph = gw.universe.graph
    neighbours = [r.other(origin) for r in graph.neighbors(origin)]
    # prefer a 2-4 hop destination for a meaningful payout; sample a few
    # candidates from the whole map and keep the first that is reachable.
    all_ids = [sid for sid in gw.universe.stations if sid != origin]
    rng.shuffle(all_ids)
    for dest in all_ids[:12]:
        path, cost = graph.shortest_path(origin, dest, by="ticks")
        if path and len(path) >= 2:
            return dest, max(1, int(round(cost)))
    if neighbours:
        dest = rng.choice(neighbours)
        _, cost = graph.shortest_path(origin, dest, by="ticks")
        return dest, max(1, int(round(cost)))
    return origin, 1


def generate_contract(gw, station, job_id: int, rng, *,
                      source: str = "board",
                      contact_npc_id: int | None = None,
                      jtype: JobType | None = None) -> Contract:
    """Build one contract posted at `station`. Deterministic given `rng`."""
    cfg = gw.cfg
    jc = cfg.jobs
    day = gw.market.clock.calendar.day
    if jtype is None:
        jtype = _job_type_for_station(station.type, rng)
    dest, ticks = _pick_destination(gw, station.id, rng)

    base = jc.base_payout.get(jtype.value, 4_000.0)
    macro = macro_pay_multiplier(gw.market, cfg)
    payout = (base + jc.payout_per_tick * ticks) * macro
    if source == "contact":
        lo, hi = jc.contact_premium
        payout *= 1.0 + rng.uniform(lo, hi)

    cargo_good = None
    cargo_units = 0.0
    contraband = False
    risk = "None"
    if jtype in CARGO_JOBS:
        cargo_good = _CARGO_LABEL[jtype]
        if jtype == JobType.COURIER:
            cargo_units = float(rng.randint(1, 5))      # sealed package
            contraband = rng.random() < jc.courier_contraband_frac
            if contraband:
                risk = "Possible contraband"
        elif jtype == JobType.SMUGGLING:
            cargo_units = round(rng.uniform(*jc.cargo_units_range), 1)
            contraband = True
            risk = "Contraband — security scans"
        else:  # cargo hauling
            cargo_units = round(rng.uniform(*jc.cargo_units_range), 1)
    elif jtype == JobType.BOUNTY:
        risk = "Target may be in hostile space"
    elif jtype == JobType.ESPIONAGE:
        risk = "Detection drops faction rep hard"
    elif jtype == JobType.SALVAGE:
        risk = "Hazard roll, rival salvagers"
    elif jtype == JobType.PROSPECTING:
        risk = "Fuel cost, ore price volatility"

    return Contract(
        id=job_id,
        jtype=jtype,
        employer_faction_id=station.faction_id,
        origin_station_id=station.id,
        dest_station_id=dest,
        payout=round(payout, 2),
        posted_day=day,
        expires_day=day + jc.job_ttl_days,
        route_ticks=ticks,
        cargo_good=cargo_good,
        cargo_units=round(cargo_units, 1),
        contraband=contraband,
        risk_flag=risk,
        source=source,
        contact_npc_id=contact_npc_id,
    )


# --------------------------------------------------------------- board mgmt
def fill_board(gw, station, rng) -> list[Contract]:
    """(Re)fill a station's board up to `board_size_per_station`, returning the
    full list of open postings for that station."""
    jc = gw.cfg.jobs
    board = gw.jobs.setdefault(station.id, [])
    # drop non-open postings from the board view (accepted ones live on the pilot)
    board[:] = [c for c in board if c.status == JobStatus.OPEN]
    while len(board) < jc.board_size_per_station:
        board.append(generate_contract(gw, station, gw.next_job_id(), rng))
    return board


def refresh_boards(gw, rng) -> None:
    """Weekly board refresh across all stations (called on cadence)."""
    for st in gw.universe.stations.values():
        fill_board(gw, st, rng)


def expire_jobs(gw) -> list[Contract]:
    """Age out open postings past TTL and accepted contracts whose deadline
    passed. Accepted-but-expired jobs cost the pilot employer rep. Returns the
    contracts that expired."""
    day = gw.market.clock.calendar.day
    expired: list[Contract] = []
    for board in gw.jobs.values():
        keep = []
        for c in board:
            if c.status == JobStatus.OPEN and day > c.expires_day:
                c.status = JobStatus.EXPIRED
                expired.append(c)
            else:
                keep.append(c)
        board[:] = keep
    if gw.pilot is not None:
        still = []
        for c in gw.pilot.active_contracts:
            if day > c.expires_day:
                c.status = JobStatus.EXPIRED
                gw.pilot.adjust_rep(c.employer_faction_id,
                                    -gw.cfg.jobs.rep_penalty_fail)
                _drop_cargo(gw.pilot, c)
                expired.append(c)
            else:
                still.append(c)
        gw.pilot.active_contracts = still
    return expired


# --------------------------------------------------------------- acceptance
def accept_job(gw, pilot, contract: Contract) -> tuple[bool, str]:
    """Accept a posting. Gates on rep (board jobs need >= neutral rep with the
    employer), cargo room, and a smuggling bay for smuggling jobs. On success,
    loads any cargo lot into the hold and moves the contract to the manifest."""
    cfg = gw.cfg
    if not pilot.alive:
        return False, "pilot is dead"
    if contract.status != JobStatus.OPEN:
        return False, "job is no longer open"
    if pilot.current_station_id != contract.origin_station_id:
        return False, "must be docked at the posting station to accept"
    # rep gate: §5.3 — no board access below neutral rep with the employer
    if contract.source == "board":
        if pilot.get_rep(contract.employer_faction_id) < cfg.faction.rep_neutral:
            return False, "rep too low for this faction's board"
    if contract.jtype == JobType.SMUGGLING and pilot.ship.tier("smuggling_bay") <= 0:
        return False, "smuggling jobs need a smuggling bay"
    # certificate gates (§15): bounty/prospecting/bulk-cargo tiers need a licence
    from game import certificates as certs
    req = certs.job_cert_requirement(gw, contract)
    if req is not None and not certs.has_certificate(pilot, req):
        return False, f"requires {certs.CERT_DEFS[req].title}"
    if contract.is_cargo:
        if pilot.ship.cargo_free(cfg.ship) < contract.cargo_units - 1e-9:
            return False, "not enough cargo space"
        from game.ship import CargoLot
        pilot.ship.cargo.append(CargoLot(
            good=contract.cargo_good,
            units=contract.cargo_units,
            unit_cost=0.0,                # supplied by employer
            contraband=contract.contraband,
            contract_id=contract.id,
        ))
    contract.status = JobStatus.ACCEPTED
    pilot.active_contracts.append(contract)
    # remove from the origin board if present
    board = gw.jobs.get(contract.origin_station_id)
    if board and contract in board:
        board.remove(contract)
    return True, f"accepted JOB-{contract.id:04d}: {contract.jtype.value}"


def _drop_cargo(pilot, contract: Contract) -> None:
    """Remove a contract's cargo lot from the hold (delivery / loss)."""
    pilot.ship.cargo = [lot for lot in pilot.ship.cargo
                        if lot.contract_id != contract.id]


def _has_cargo(pilot, contract: Contract) -> bool:
    return any(lot.contract_id == contract.id for lot in pilot.ship.cargo)


def on_arrival(gw, pilot) -> list[dict]:
    """Called when the pilot docks. Completes (or fails) any accepted contract
    whose destination is the current station. Returns event dicts."""
    events: list[dict] = []
    here = pilot.current_station_id
    remaining = []
    for c in pilot.active_contracts:
        if c.dest_station_id != here:
            remaining.append(c)
            continue
        # cargo jobs require the lot to still be aboard (not impounded/lost)
        if c.is_cargo and not _has_cargo(pilot, c):
            c.status = JobStatus.FAILED
            pilot.adjust_rep(c.employer_faction_id, -gw.cfg.jobs.rep_penalty_fail)
            events.append({"kind": "job_failed", "job": c.id,
                           "reason": "cargo lost in transit",
                           "type": c.jtype.value})
            continue
        events.append(_complete(gw, pilot, c))
    pilot.active_contracts = remaining
    return events


def _complete(gw, pilot, contract: Contract) -> dict:
    contract.status = JobStatus.COMPLETED
    if contract.is_cargo:
        _drop_cargo(pilot, contract)        # delivered
    pilot.credits += contract.payout
    pilot.adjust_rep(contract.employer_faction_id, gw.cfg.jobs.rep_reward_complete)
    pilot.stats["jobs_completed"] += 1
    pilot.stats["credits_earned"] += contract.payout
    return {"kind": "job_completed", "job": contract.id,
            "type": contract.jtype.value, "payout": contract.payout,
            "employer": contract.employer_faction_id}


# --------------------------------------------------------------- contacts
def make_contact_offers(gw, rng) -> list[Contract]:
    """Each unlocked named NPC may extend one exclusive above-board offer,
    posted from the NPC's home station. Replaces the current offer set."""
    offers: list[Contract] = []
    if gw.pilot is None:
        return offers
    for npc in gw.npcs.values():
        # only rivals/mentors broker jobs; informants/loan sharks deal elsewhere
        if npc.archetype.value not in ("rival", "mentor"):
            continue
        if not npc.unlocked(gw.pilot):
            continue
        st = gw.universe.stations[npc.home_station_id]
        offers.append(generate_contract(
            gw, st, gw.next_job_id(), rng,
            source="contact", contact_npc_id=npc.id))
    return offers
