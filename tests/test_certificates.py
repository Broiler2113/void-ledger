"""VOID LEDGER VL-M7 — certificates (the pilot's licence book) and the
reputation tier gates.

Covers: the starting Commercial Pilot Licence, rep-gated faction issuance,
faction-type (law/mining) gates, cert-gated job tiers (bulk cargo, bounty,
prospecting), the Hazardous Materials Handler legal-carry wave-through, the
Black Market Broker detection cut + tier-3 tool unlock, the Intelligence
Analyst legitimizing INTEL access, forged-cert purchase and revocation, and the
reputation price/interdiction multipliers.
"""
from config import VOID_DEFAULT
from game.ship import Component, CargoLot
from game.world import GameWorld
from game import certificates as certs, reputation, jobs as jobs_mod
from game.certificates import CertType
from game.travel import _patrol, Voyage


def _gw(seed=0):
    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    gw.attach_pilot("Tester")
    return gw


def _station_of_type(gw, stype):
    return next(st for st in gw.universe.stations.values() if st.type == stype)


def _black_market(gw):
    return _station_of_type(gw, "black_market")


# --------------------------------------------------------------- starting cert
def test_pilot_starts_with_commercial_licence():
    gw = _gw()
    p = gw.pilot
    assert certs.has_certificate(p, CertType.COMMERCIAL_PILOT)
    assert len(p.certificates) == 1
    assert p.certificates[0].quality == "faction"


def test_certificates_are_transient_list_on_pilot():
    # certs live on the pilot (wiped on permadeath); fresh pilot per world
    gw = _gw()
    assert isinstance(gw.pilot.certificates, list)


# --------------------------------------------------------------- rep gate
def test_faction_cert_requires_rep_gate():
    gw = _gw()
    p = gw.pilot
    fid = gw.universe.stations[p.current_station_id].faction_id
    p.rep[fid] = 0.0                                   # neutral
    ok, msg = certs.issue_certificate(gw, p, CertType.HAZMAT_HANDLER)
    assert not ok and "friendly" in msg
    p.rep[fid] = gw.cfg.faction.rep_friendly           # friendly
    ok, _ = certs.issue_certificate(gw, p, CertType.HAZMAT_HANDLER)
    assert ok and certs.has_certificate(p, CertType.HAZMAT_HANDLER)


def test_cannot_double_issue():
    gw = _gw()
    p = gw.pilot
    fid = gw.universe.stations[p.current_station_id].faction_id
    p.rep[fid] = gw.cfg.faction.rep_friendly
    certs.issue_certificate(gw, p, CertType.HAZMAT_HANDLER)
    ok, msg = certs.issue_certificate(gw, p, CertType.HAZMAT_HANDLER)
    assert not ok and "already certified" in msg


# --------------------------------------------------------------- faction type
def test_law_and_mining_faction_type_gates():
    gw = _gw()
    p = gw.pilot
    mil = _station_of_type(gw, "military")
    p.current_station_id = mil.id
    p.rep[mil.faction_id] = gw.cfg.faction.rep_friendly
    # a faction controlling a military station can issue the Bounty Hunter Licence
    ok, _ = certs.issue_certificate(gw, p, CertType.BOUNTY_HUNTER)
    assert ok and certs.has_certificate(p, CertType.BOUNTY_HUNTER)

    mine = _station_of_type(gw, "mining")
    p.current_station_id = mine.id
    p.rep[mine.faction_id] = gw.cfg.faction.rep_friendly
    ok, _ = certs.issue_certificate(gw, p, CertType.PROSPECTING_PERMIT)
    assert ok and certs.has_certificate(p, CertType.PROSPECTING_PERMIT)


# --------------------------------------------------------------- job gates
def test_bulk_cargo_job_needs_cargo_master():
    gw = _gw()
    p = gw.pilot
    st = gw.universe.stations[p.current_station_id]
    job = jobs_mod.generate_contract(gw, st, gw.next_job_id(), gw._jobs_rng,
                                     jtype=jobs_mod.JobType.CARGO_HAULING)
    job.dest_station_id = st.id           # keep it self-contained
    job.cargo_units = gw.cfg.cert.bulk_cargo_threshold + 5.0
    ok, msg = jobs_mod.accept_job(gw, p, job)
    assert not ok and "Cargo Master" in msg
    fid = st.faction_id
    p.rep[fid] = gw.cfg.faction.rep_neutral
    certs.issue_certificate(gw, p, CertType.CARGO_MASTER)
    job.status = jobs_mod.JobStatus.OPEN
    ok, _ = jobs_mod.accept_job(gw, p, job)
    assert ok


def test_small_cargo_job_needs_no_cert():
    gw = _gw()
    p = gw.pilot
    st = gw.universe.stations[p.current_station_id]
    job = jobs_mod.generate_contract(gw, st, gw.next_job_id(), gw._jobs_rng,
                                     jtype=jobs_mod.JobType.CARGO_HAULING)
    job.cargo_units = gw.cfg.cert.bulk_cargo_threshold - 5.0
    assert certs.job_cert_requirement(gw, job) is None


def test_bounty_and_prospecting_jobs_need_licences():
    gw = _gw()
    p = gw.pilot
    st = gw.universe.stations[p.current_station_id]
    bounty = jobs_mod.generate_contract(gw, st, gw.next_job_id(), gw._jobs_rng,
                                        jtype=jobs_mod.JobType.BOUNTY)
    ok, msg = jobs_mod.accept_job(gw, p, bounty)
    assert not ok and "Bounty Hunter Licence" in msg
    prospect = jobs_mod.generate_contract(gw, st, gw.next_job_id(), gw._jobs_rng,
                                          jtype=jobs_mod.JobType.PROSPECTING)
    ok, msg = jobs_mod.accept_job(gw, p, prospect)
    assert not ok and "Prospecting Permit" in msg


# --------------------------------------------------------------- hazmat
def test_hazmat_handler_makes_contraband_carry_legal():
    gw = _gw()
    p = gw.pilot
    dest = _station_of_type(gw, "military")
    p.ship.cargo.append(CargoLot(good="Weapons", units=5, unit_cost=260.0,
                                 contraband=True))
    v = Voyage(origin=p.current_station_id, destination=dest.id, route=None,
               use_express=False, fuel_burned=0.0, ticks_total=1,
               ticks_remaining=1)

    class R:
        def random(self): return 0.0      # would otherwise be caught

    ev = _patrol(gw, p, v, R())
    assert ev["outcome"] == "caught"       # no licence → impounded
    assert not p.ship.has_contraband()

    # re-stock and add the handler licence → waved through
    p.ship.cargo.append(CargoLot(good="Weapons", units=5, unit_cost=260.0,
                                 contraband=True))
    fid = gw.universe.stations[p.current_station_id].faction_id
    p.rep[fid] = gw.cfg.faction.rep_friendly
    certs.issue_certificate(gw, p, CertType.HAZMAT_HANDLER)
    ev = _patrol(gw, p, v, R())
    assert ev["outcome"] == "licensed"
    assert p.ship.has_contraband()         # still aboard, legally


# --------------------------------------------------------------- broker
def test_black_market_broker_forged_only_at_black_market():
    gw = _gw()
    p = gw.pilot
    p.credits = 100_000.0
    ok, msg = certs.buy_black_market_cert(gw, p, CertType.BLACK_MARKET_BROKER)
    assert not ok and "black-market" in msg
    p.current_station_id = _black_market(gw).id
    ok, _ = certs.buy_black_market_cert(gw, p, CertType.BLACK_MARKET_BROKER)
    assert ok
    cert = certs.get_certificate(p, CertType.BLACK_MARKET_BROKER)
    assert cert.quality == "forged" and cert.forged


def test_broker_cuts_detection_and_unlocks_deep_tap():
    gw = _gw()
    p = gw.pilot
    bm = _black_market(gw)
    p.current_station_id = bm.id
    p.credits = 500_000.0
    assert certs.broker_detection_multiplier(gw, p) == 1.0
    assert not certs.can_buy_deep_tap(p)
    certs.buy_black_market_cert(gw, p, CertType.BLACK_MARKET_BROKER)
    assert certs.broker_detection_multiplier(gw, p) == gw.cfg.cert.broker_detect_mult
    assert certs.can_buy_deep_tap(p)
    # deep tap now purchasable without allied-level scanner hardware
    from game import grey
    ok, _ = grey.buy_hacking_tool(gw, p, "deep_tap")
    assert ok and "deep_tap" in p.ship.tools


# --------------------------------------------------------------- intel analyst
def test_intel_analyst_legitimizes_access_off_allied_node():
    gw = _gw()
    p = gw.pilot
    from game import intelligence
    p.ship.components["scanner"] = Component("scanner", tier=1)
    st = gw.universe.stations[p.current_station_id]
    # not allied, no cert → denied
    report, msg = intelligence.access_intel(gw, p, st)
    assert report is None and "allied" in msg
    # Intelligence Analyst cert legitimizes access anywhere
    fid = st.faction_id
    p.rep[fid] = gw.cfg.faction.rep_allied
    certs.issue_certificate(gw, p, CertType.INTEL_ANALYST)
    p.rep[fid] = 0.0                       # drop back below allied
    report, _ = intelligence.access_intel(gw, p, st)
    assert report is not None and report.legitimate


# --------------------------------------------------------------- forged revoke
def test_forged_certs_revoked_on_scan():
    gw = _gw()
    p = gw.pilot
    p.current_station_id = _black_market(gw).id
    p.credits = 100_000.0
    certs.buy_black_market_cert(gw, p, CertType.CARGO_MASTER)
    assert certs.has_certificate(p, CertType.CARGO_MASTER)

    class R:
        def random(self): return 0.0      # below revoke chance → revoked

    revoked = certs.scan_forged_certs(gw, p, R())
    assert CertType.CARGO_MASTER in revoked
    assert not certs.has_certificate(p, CertType.CARGO_MASTER)
    # the legitimate starting licence is untouched
    assert certs.has_certificate(p, CertType.COMMERCIAL_PILOT)


# --------------------------------------------------------------- reputation
def test_reputation_price_and_interdiction_tiers():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    rc = gw.cfg.reputation
    p.rep[fid] = -50.0                      # hostile
    assert reputation.price_multiplier(gw, p, fid) == rc.price_hostile
    assert reputation.interdiction_multiplier(gw, p, fid) == rc.interdict_hostile
    p.rep[fid] = 0.0                        # neutral
    assert reputation.price_multiplier(gw, p, fid) == rc.price_neutral
    assert reputation.interdiction_multiplier(gw, p, fid) == 1.0
    p.rep[fid] = gw.cfg.faction.rep_friendly
    assert reputation.price_multiplier(gw, p, fid) == rc.price_friendly
    assert reputation.interdiction_multiplier(gw, p, fid) == rc.interdict_friendly
    p.rep[fid] = gw.cfg.faction.rep_allied
    assert reputation.price_multiplier(gw, p, fid) == rc.price_allied
    assert reputation.interdiction_multiplier(gw, p, fid) == rc.interdict_allied


def test_reputation_gates_dock_and_board():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    p.rep[fid] = gw.cfg.faction.rep_lock - 1
    assert not reputation.can_dock(gw, p, fid)
    p.rep[fid] = -50.0                      # hostile: can dock, no board
    assert reputation.can_dock(gw, p, fid)
    assert not reputation.can_use_job_board(gw, p, fid)
    p.rep[fid] = 0.0
    assert reputation.can_use_job_board(gw, p, fid)
    p.rep[fid] = gw.cfg.faction.rep_allied
    assert reputation.can_access_intel_network(gw, p, fid)
