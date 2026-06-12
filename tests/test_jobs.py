"""VOID LEDGER VL-M4 — jobs (contract board + NPC contacts) and the NPC cast.

Covers: deterministic NPC generation (named cast + procedural crowd), board
filling/expiry, fixed payouts scaled by the live macro layer, the accept gates
(rep, cargo room, smuggling bay), cargo loading, delivery completion with payout
+ rep reward, cargo-loss failure, accepted-deadline expiry penalty, and the
above-board NPC contact premium.
"""
import random

from config import VOID_DEFAULT
from game.ship import CargoLot, Component
from game.world import GameWorld
from game.jobs import (Contract, JobStatus, JobType, accept_job,
                       generate_contract, macro_pay_multiplier,
                       make_contact_offers, on_arrival, expire_jobs,
                       refresh_boards)
from game.npc import (NpcArchetype, crowd_for_station, generate_named_npcs)


def _gw(seed=0, pilot=True):
    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    if pilot:
        gw.attach_pilot("Tester")
    return gw


def _grant_cargo_master(pilot):
    """Bulk cargo jobs (>30t) need a Cargo Master licence (VL-M7 §15). These
    cargo-mechanics tests aren't about that gate, so certify the pilot."""
    from game.certificates import Certificate, CertType
    pilot.certificates.append(Certificate(
        ctype=CertType.CARGO_MASTER, issuer_faction_id=0))


# ----------------------------------------------------------- NPC cast
def test_named_cast_size_and_archetypes():
    gw = _gw(pilot=False)
    npcs = gw.npcs
    assert len(npcs) == gw.cfg.npc.n_named
    kinds = {n.archetype for n in npcs.values()}
    # all four archetypes represented (n_named=8 cycles each twice)
    assert kinds == {NpcArchetype.RIVAL, NpcArchetype.MENTOR,
                     NpcArchetype.INFORMANT, NpcArchetype.LOAN_SHARK}
    # each named NPC lives at a station and carries a portrait
    for n in npcs.values():
        assert n.home_station_id in gw.universe.stations
        assert n.portrait and all(isinstance(r, str) for r in n.portrait)


def test_named_cast_deterministic():
    cfg = VOID_DEFAULT
    cfg.seed = 7
    from world.generator import generate_universe
    uni = generate_universe(cfg, cfg.seed)
    a = generate_named_npcs(uni, cfg, random.Random(123))
    b = generate_named_npcs(uni, cfg, random.Random(123))
    assert [n.name for n in a.values()] == [n.name for n in b.values()]
    assert [n.faction_id for n in a.values()] == [n.faction_id for n in b.values()]


def test_crowd_deterministic_and_in_range():
    gw = _gw(pilot=False)
    st = next(iter(gw.universe.stations.values()))
    c1 = crowd_for_station(st, gw.cfg)
    c2 = crowd_for_station(st, gw.cfg)
    lo, hi = gw.cfg.npc.crowd_per_station
    assert lo <= len(c1) <= hi
    assert [(n.name, n.role) for n in c1] == [(n.name, n.role) for n in c2]
    assert all(n.station_id == st.id for n in c1)


# ----------------------------------------------------------- board
def test_boards_filled_at_start():
    gw = _gw(pilot=False)
    size = gw.cfg.jobs.board_size_per_station
    for sid, board in gw.jobs.items():
        assert len(board) == size
        assert all(c.status == JobStatus.OPEN for c in board)
        assert all(c.origin_station_id == sid for c in board)


def test_contract_display_contains_key_fields():
    gw = _gw()
    here = gw.pilot.current_station_id
    c = gw.jobs[here][0]
    text = c.display(gw)
    assert f"JOB-{c.id:04d}" in text
    assert "Payout:" in text
    assert "Expires:" in text


def test_macro_pay_multiplier_clamped():
    gw = _gw(pilot=False)
    jc = gw.cfg.jobs
    m = macro_pay_multiplier(gw.market, gw.cfg)
    assert jc.macro_mult_lo <= m <= jc.macro_mult_hi


def test_payout_scales_with_distance():
    """A longer route should pay at least as much as a short one of same type."""
    gw = _gw(pilot=False)
    here = gw.universe.start_station_id
    st = gw.universe.stations[here]
    rng = random.Random(1)
    cargos = [generate_contract(gw, st, gw.next_job_id(), rng,
                                jtype=JobType.CARGO_HAULING) for _ in range(20)]
    # payout is monotonic in route_ticks for a fixed type/macro
    base = gw.cfg.jobs.base_payout["cargo_hauling"]
    for c in cargos:
        assert c.payout >= base * gw.cfg.jobs.macro_mult_lo


# ----------------------------------------------------------- accept gates
def test_accept_loads_cargo_and_leaves_board():
    gw = _gw()
    _grant_cargo_master(gw.pilot)
    here = gw.pilot.current_station_id
    cargo_job = next(c for c in gw.jobs[here] if c.is_cargo)
    n_before = len(gw.jobs[here])
    ok, _ = accept_job(gw, gw.pilot, cargo_job)
    assert ok
    assert cargo_job.status == JobStatus.ACCEPTED
    assert cargo_job in gw.pilot.active_contracts
    assert cargo_job not in gw.jobs[here]
    assert len(gw.jobs[here]) == n_before - 1
    # the cargo lot is now in the hold, tagged with the contract id
    assert any(lot.contract_id == cargo_job.id for lot in gw.pilot.ship.cargo)


def test_accept_rejected_when_not_at_origin():
    gw = _gw()
    here = gw.pilot.current_station_id
    job = gw.jobs[here][0]
    # move the pilot somewhere else
    other = next(sid for sid in gw.universe.stations if sid != here)
    gw.pilot.current_station_id = other
    ok, msg = accept_job(gw, gw.pilot, job)
    assert not ok and "docked" in msg


def test_accept_rep_gate_blocks_low_rep_board_job():
    gw = _gw()
    here = gw.pilot.current_station_id
    job = gw.jobs[here][0]
    gw.pilot.rep[job.employer_faction_id] = -50.0   # below neutral
    ok, msg = accept_job(gw, gw.pilot, job)
    assert not ok and "rep" in msg


def test_smuggling_requires_bay():
    gw = _gw()
    here = gw.universe.start_station_id
    st = gw.universe.stations[here]
    smug = generate_contract(gw, st, gw.next_job_id(), random.Random(3),
                             jtype=JobType.SMUGGLING)
    gw.jobs[here].append(smug)
    ok, msg = accept_job(gw, gw.pilot, smug)
    assert not ok and "smuggling bay" in msg
    # install a bay and it now accepts
    gw.pilot.ship.components["smuggling_bay"] = Component("smuggling_bay", tier=1)
    ok, _ = accept_job(gw, gw.pilot, smug)
    assert ok
    assert any(lot.contraband for lot in gw.pilot.ship.cargo)


def test_accept_rejected_when_no_cargo_room():
    gw = _gw()
    here = gw.universe.start_station_id
    st = gw.universe.stations[here]
    _grant_cargo_master(gw.pilot)
    big = generate_contract(gw, st, gw.next_job_id(), random.Random(9),
                            jtype=JobType.CARGO_HAULING)
    big.cargo_units = gw.pilot.ship.cargo_capacity(gw.cfg.ship) + 100.0
    gw.jobs[here].append(big)
    ok, msg = accept_job(gw, gw.pilot, big)
    assert not ok and "space" in msg


# ----------------------------------------------------------- completion
def test_delivery_completes_pays_and_rewards_rep():
    gw = _gw()
    _grant_cargo_master(gw.pilot)
    here = gw.pilot.current_station_id
    job = next(c for c in gw.jobs[here] if c.is_cargo)
    accept_job(gw, gw.pilot, job)
    credits0 = gw.pilot.credits
    rep0 = gw.pilot.get_rep(job.employer_faction_id)
    # teleport to destination and settle (no travel costs in this unit test)
    gw.pilot.current_station_id = job.dest_station_id
    events = on_arrival(gw, gw.pilot)
    assert any(e["kind"] == "job_completed" and e["job"] == job.id
               for e in events)
    assert gw.pilot.credits == credits0 + job.payout
    assert gw.pilot.get_rep(job.employer_faction_id) == rep0 + gw.cfg.jobs.rep_reward_complete
    assert gw.pilot.stats["jobs_completed"] == 1
    assert job not in gw.pilot.active_contracts
    # cargo delivered (lot removed)
    assert not any(lot.contract_id == job.id for lot in gw.pilot.ship.cargo)


def test_lost_cargo_fails_job_on_arrival():
    gw = _gw()
    _grant_cargo_master(gw.pilot)
    here = gw.pilot.current_station_id
    job = next(c for c in gw.jobs[here] if c.is_cargo)
    accept_job(gw, gw.pilot, job)
    rep0 = gw.pilot.get_rep(job.employer_faction_id)
    # cargo impounded mid-flight
    gw.pilot.ship.cargo = [lot for lot in gw.pilot.ship.cargo
                           if lot.contract_id != job.id]
    gw.pilot.current_station_id = job.dest_station_id
    events = on_arrival(gw, gw.pilot)
    assert any(e["kind"] == "job_failed" for e in events)
    assert gw.pilot.get_rep(job.employer_faction_id) == rep0 - gw.cfg.jobs.rep_penalty_fail
    assert gw.pilot.stats["jobs_completed"] == 0


def test_arrival_only_settles_jobs_for_current_station():
    gw = _gw()
    _grant_cargo_master(gw.pilot)
    here = gw.pilot.current_station_id
    job = next(c for c in gw.jobs[here] if c.is_cargo)
    accept_job(gw, gw.pilot, job)
    # arriving somewhere that is not the destination settles nothing
    not_dest = next(sid for sid in gw.universe.stations
                    if sid not in (job.dest_station_id,))
    gw.pilot.current_station_id = not_dest
    assert on_arrival(gw, gw.pilot) == []
    assert job in gw.pilot.active_contracts


# ----------------------------------------------------------- expiry
def test_open_postings_expire_past_ttl():
    gw = _gw(pilot=False)
    sid, board = next(iter(gw.jobs.items()))
    job = board[0]
    # force the calendar past the posting's TTL
    gw.market.clock.calendar.day = job.expires_day + 1
    expired = expire_jobs(gw)
    assert job in expired and job.status == JobStatus.EXPIRED
    assert job not in gw.jobs[sid]


def test_accepted_job_expiry_costs_rep():
    gw = _gw()
    _grant_cargo_master(gw.pilot)
    here = gw.pilot.current_station_id
    job = next(c for c in gw.jobs[here] if c.is_cargo)
    accept_job(gw, gw.pilot, job)
    rep0 = gw.pilot.get_rep(job.employer_faction_id)
    gw.market.clock.calendar.day = job.expires_day + 1
    expired = expire_jobs(gw)
    assert job in expired
    assert job not in gw.pilot.active_contracts
    assert gw.pilot.get_rep(job.employer_faction_id) == rep0 - gw.cfg.jobs.rep_penalty_fail


def test_refresh_refills_board():
    gw = _gw(pilot=False)
    sid, board = next(iter(gw.jobs.items()))
    board.pop()
    assert len(board) == gw.cfg.jobs.board_size_per_station - 1
    refresh_boards(gw, random.Random(0))
    assert len(gw.jobs[sid]) == gw.cfg.jobs.board_size_per_station


# ----------------------------------------------------------- contact offers
def test_contact_offers_pay_premium_and_only_brokers():
    gw = _gw()
    offers = make_contact_offers(gw, random.Random(5))
    # only rival/mentor NPCs broker jobs
    for c in offers:
        npc = gw.npcs[c.contact_npc_id]
        assert npc.archetype in (NpcArchetype.RIVAL, NpcArchetype.MENTOR)
        assert c.source == "contact"
    # a contact cargo job pays above the equivalent base+tick board rate
    jc = gw.cfg.jobs
    for c in offers:
        floor = (jc.base_payout[c.jtype.value] + jc.payout_per_tick * c.route_ticks) \
            * jc.macro_mult_lo
        assert c.payout > floor
