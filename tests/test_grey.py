"""VOID LEDGER VL-M6 — grey economy (contraband, war profiteering, hacking
tools) and the hackable intelligence network.

Covers: contraband pricing (black-market premium vs legal refusal), buy/sell of
contraband cargo, the docking ban, scanner-spoof detection cut, hacking-tool
purchase gates, war-profiteering opportunity surfacing, and the intel network —
legitimate allied access, hack success/detection with tool gates, sale, and
staleness.
"""
import random

from config import VOID_DEFAULT
from game.ship import Component
from game.world import GameWorld
from game import grey, intelligence


def _gw(seed=0):
    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    gw.attach_pilot("Tester")
    return gw


def _black_market(gw):
    return next(st for st in gw.universe.stations.values()
                if st.type == "black_market")


def _legal(gw):
    return next(st for st in gw.universe.stations.values()
                if st.type != "black_market")


# ----------------------------------------------------------- contraband
def test_contraband_priced_only_at_black_market():
    gw = _gw()
    good = gw.cfg.grey.contraband_goods[0]
    bm, legal = _black_market(gw), _legal(gw)
    base = gw.cfg.grey.contraband_base_price[good]
    assert grey.contraband_sell_price(gw, bm, good) == base * gw.cfg.grey.black_market_sell_mult
    assert grey.contraband_buy_price(gw, legal, good) is None      # legal refuses
    assert grey.contraband_sell_price(gw, legal, good) is None


def test_buy_then_sell_contraband_turns_profit():
    gw = _gw()
    p = gw.pilot
    good = gw.cfg.grey.contraband_goods[1]
    bm = _black_market(gw)
    p.current_station_id = bm.id
    c0 = p.credits
    ok, _ = grey.buy_contraband(gw, p, good, 10)
    assert ok and p.ship.has_contraband()
    assert p.credits < c0
    ok, _ = grey.sell_contraband(gw, p, good, 10)
    assert ok
    # sell premium > buy ⇒ net positive on the round trip
    assert p.credits > c0
    assert not p.ship.has_contraband()


def test_buy_contraband_refused_at_legal_node():
    gw = _gw()
    p = gw.pilot
    p.current_station_id = _legal(gw).id
    ok, msg = grey.buy_contraband(gw, p, gw.cfg.grey.contraband_goods[0], 5)
    assert not ok and "no contraband market" in msg


def test_docking_ban_below_rep_lock():
    gw = _gw()
    p = gw.pilot
    fid = next(iter(gw.universe.factions))
    p.rep[fid] = gw.cfg.faction.rep_lock - 1
    assert grey.docking_banned(gw, p, fid)
    p.rep[fid] = 0.0
    assert not grey.docking_banned(gw, p, fid)


# ----------------------------------------------------------- hacking tools
def test_tools_sold_only_at_black_market():
    gw = _gw()
    p = gw.pilot
    p.credits = 500_000.0
    p.current_station_id = _legal(gw).id
    ok, msg = grey.buy_hacking_tool(gw, p, "scanner_spoof")
    assert not ok and "black-market" in msg
    p.current_station_id = _black_market(gw).id
    ok, _ = grey.buy_hacking_tool(gw, p, "scanner_spoof")
    assert ok and "scanner_spoof" in p.ship.tools


def test_deep_tap_requires_allied_scanner_hardware():
    gw = _gw()
    p = gw.pilot
    p.credits = 500_000.0
    p.current_station_id = _black_market(gw).id
    ok, msg = grey.buy_hacking_tool(gw, p, "deep_tap")
    assert not ok and "scanner" in msg
    p.ship.components["scanner"] = Component("scanner",
                                             tier=gw.cfg.grey.deep_tap_scanner_req)
    ok, _ = grey.buy_hacking_tool(gw, p, "deep_tap")
    assert ok and p.ship.tools["deep_tap"] == 3


def test_scanner_spoof_cuts_detection():
    gw = _gw()
    p = gw.pilot
    assert grey.detection_multiplier(gw, p.ship) == 1.0
    p.ship.tools["scanner_spoof"] = 1
    assert grey.detection_multiplier(gw, p.ship) == gw.cfg.grey.scanner_spoof_detect_mult


# ----------------------------------------------------------- war profiteering
def test_war_profiteering_opportunities_from_active_wars():
    gw = _gw()
    factions = list(gw.universe.factions.values())
    a, b = factions[0], factions[1]
    a.at_war_with.add(b.id)
    b.at_war_with.add(a.id)
    a.military_strength = 100.0      # a is the loser
    b.military_strength = 500.0
    ops = grey.war_profiteering_opportunities(gw)
    assert len(ops) == 1
    o = ops[0]
    assert o["loser"] == a.id and o["winner"] == b.id
    # the losing faction's stations pay premium for weapons
    loser_station = next(s for s in gw.universe.stations.values()
                         if s.faction_id == a.id)
    assert grey.war_demand_multiplier(gw, loser_station, "Weapons") == gw.cfg.grey.war_premium
    # peacetime faction: no premium
    peace = next(s for s in gw.universe.stations.values()
                 if s.faction_id not in (a.id, b.id))
    assert grey.war_demand_multiplier(gw, peace, "Weapons") == 1.0


# ----------------------------------------------------------- intel network
def test_legitimate_access_requires_allied_rep_and_scanner():
    gw = _gw()
    p = gw.pilot
    st = gw.universe.stations[p.current_station_id]
    fid = st.faction_id
    # no scanner → denied
    report, msg = intelligence.access_intel(gw, p, st)
    assert report is None and "scanner" in msg
    p.ship.components["scanner"] = Component("scanner", tier=1)
    # not allied → denied
    report, msg = intelligence.access_intel(gw, p, st)
    assert report is None and "allied" in msg
    # allied → granted
    p.rep[fid] = gw.cfg.intel.allied_rep_gate
    report, _ = intelligence.access_intel(gw, p, st)
    assert report is not None and report.legitimate
    assert "true_military_strength" in report.data


def test_hack_needs_net_cracker_at_neutral_station():
    gw = _gw()
    p = gw.pilot
    p.ship.components["scanner"] = Component("scanner", tier=1)
    st = gw.universe.stations[p.current_station_id]
    report, ev = intelligence.attempt_hack(gw, p, random.Random(1), station=st)
    assert report is None and ev["outcome"] == "need_net_cracker"


def test_hack_success_reveals_data_and_sells():
    gw = _gw()
    p = gw.pilot
    p.ship.components["scanner"] = Component("scanner", tier=2)
    p.ship.tools["net_cracker"] = 2
    st = gw.universe.stations[p.current_station_id]
    # scripted RNG below success threshold → guaranteed success
    class R:
        def random(self): return 0.0
    report, ev = intelligence.attempt_hack(gw, p, R(), station=st)
    assert report is not None and ev["outcome"] == "success"
    c0 = p.credits
    ok, _ = intelligence.sell_intel(gw, p, report)
    assert ok and p.credits > c0
    assert report.sold


def test_hack_detection_drops_rep_and_flags_interdiction():
    gw = _gw()
    p = gw.pilot
    p.ship.components["scanner"] = Component("scanner", tier=2)
    p.ship.tools["net_cracker"] = 2
    st = gw.universe.stations[p.current_station_id]
    fid = st.faction_id
    rep0 = p.get_rep(fid)

    class R:
        def random(self): return 0.99   # above success threshold → detected
    report, ev = intelligence.attempt_hack(gw, p, R(), station=st)
    assert report is None and ev["outcome"] == "detected"
    assert p.get_rep(fid) == rep0 - gw.cfg.intel.detection_rep_loss
    assert p.flagged_for_interdiction


def test_deep_tap_reveals_treasury_and_war_plans():
    gw = _gw()
    p = gw.pilot
    p.ship.components["scanner"] = Component("scanner", tier=3)
    p.ship.tools["deep_tap"] = 3
    st = gw.universe.stations[p.current_station_id]

    class R:
        def random(self): return 0.0
    report, ev = intelligence.attempt_hack(gw, p, R(), station=st)
    assert ev["deep"] is True
    assert "hidden_treasury" in report.data and "war_plans" in report.data


def test_stale_intel_is_worthless_and_pruned():
    gw = _gw()
    p = gw.pilot
    p.ship.components["scanner"] = Component("scanner", tier=2)
    p.ship.tools["net_cracker"] = 2
    st = gw.universe.stations[p.current_station_id]

    class R:
        def random(self): return 0.0
    report, _ = intelligence.attempt_hack(gw, p, R(), station=st)
    # age the calendar past the TTL
    gw.market.clock.calendar.day = report.acquired_day + gw.cfg.intel.intel_ttl_days + 1
    ok, msg = intelligence.sell_intel(gw, p, report)
    assert not ok and "stale" in msg
    removed = intelligence.prune_stale(gw, p)
    assert removed == 1 and p.intel == []
