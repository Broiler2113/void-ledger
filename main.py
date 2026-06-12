"""MARKET / VOID LEDGER entry point.

  python main.py --headless --days 252     # tick the MARKET sim a year, no UI
  python main.py --universe                # dump a generated VOID universe
  python main.py                           # launch the Norton TUI (M10)

The `--headless` mode is the contract that proves `sim/` runs without `ui/`.
"""
from __future__ import annotations
import argparse
import sys
import time
from collections import Counter

from config import DEFAULT, VOID_DEFAULT
from sim.model import Market


def _print_macro_line(market: Market) -> None:
    m = market.macro
    print(f"\n  macro:  rate {m.rate:>6.2%}   inflation {m.inflation:>6.2%}   "
          f"output gap {m.output_gap:>+6.2%}   price idx {m.price_index:>5.2f}   "
          f"phase {m.phase.value}")


def _print_sector_table(market: Market) -> None:
    print(f"\n  population: {market.world.population:>14,.0f}")
    print("  " + "-" * 78)
    print(f"  {'sector':<16} {'share':>6} {'trend':>7} "
          f"{'final demand':>16} {'intermed.':>14} {'avg $':>8} {'alive':>5}")
    print("  " + "-" * 78)
    for s in market.world.sectors:
        print(f"  {s.name:<16} {s.final_demand_share:>6.2f} "
              f"{s.trend_multiplier:>7.3f} {s.final_demand:>16,.0f} "
              f"{s.intermediate_demand:>14,.0f} {s.avg_unit_price:>8.2f} "
              f"{'yes' if s.alive else 'no':>5}")


def _print_company_table(market: Market) -> None:
    print("\n  " + "-" * 100)
    print(f"  {'ticker':<8} {'sector':<16} {'cap':>9} {'good$':>7} "
          f"{'stock$':>8} {'mkt cap':>14} {'cash':>14} {'equity':>14}")
    print("  " + "-" * 100)
    sectors = {s.id: s.name for s in market.world.sectors}
    for c in sorted(market.companies.values(), key=lambda c: c.name):
        s = sectors[c.primary_sector]
        bs = c.books.real.balance
        print(f"  {c.name:<8} {s:<16} {c.capacity:>9,.0f} "
              f"{c.price:>7.2f} {c.stock_price:>8.2f} "
              f"{c.market_cap:>14,.0f} {bs.cash:>14,.0f} {bs.equity:>14,.0f}")


def _print_trade_summary(market: Market) -> None:
    log = market.exchange._trade_log
    if not log:
        return
    n = len(log)
    total_notional = sum(t.price * t.qty for t in log)
    print(f"\n  trades total: {n:,}   notional: ${total_notional:,.0f}")
    # archetype-level capital concentration
    from collections import defaultdict
    cash_by_arch = defaultdict(float)
    nw_by_arch = defaultdict(float)
    counts = defaultdict(int)
    mark = {cid: c.stock_price for cid, c in market.companies.items()}
    for inv in market.investors.values():
        cash_by_arch[inv.archetype.value] += inv.cash
        nw_by_arch[inv.archetype.value] += inv.net_worth(mark)
        counts[inv.archetype.value] += 1
    print(f"\n  {'archetype':<14} {'count':>6} {'avg cash':>14} {'avg net worth':>16}")
    print("  " + "-" * 56)
    for arch in sorted(cash_by_arch):
        n_arch = counts[arch]
        print(f"  {arch:<14} {n_arch:>6} "
              f"{cash_by_arch[arch] / n_arch:>14,.0f} "
              f"{nw_by_arch[arch] / n_arch:>16,.0f}")


def _print_instruments_summary(market: Market) -> None:
    from sim import instruments
    marks = {cid: c.stock_price for cid, c in market.companies.items()}
    # short interest + leverage across the investor population
    short_legs = 0
    short_notional = 0.0
    breached = 0
    for inv in market.investors.values():
        for cid, q in inv.holdings.items():
            if q < 0:
                short_legs += 1
                short_notional += -q * marks.get(cid, 0.0)
        if instruments.is_breached(inv, marks, market.cfg.market.maintenance_margin):
            breached += 1
    print(f"\n  open short positions: {short_legs:,}   "
          f"short notional: ${short_notional:,.0f}   "
          f"accounts under margin: {breached}")
    # live option chain
    if market.options:
        print(f"\n  {'option':<10} {'under':<8} {'right':<5} {'strike':>8} "
              f"{'expiry':>7} {'fair$':>10}")
        print("  " + "-" * 54)
        names = {c.id: c.name for c in market.companies.values()}
        for opt in list(market.options.values())[:10]:
            fair = instruments.option_fair_value(market, opt) * opt.multiplier
            print(f"  OPT{opt.id:<7} {names.get(opt.underlying_id,'?'):<8} "
                  f"{opt.right.value:<5} {opt.strike:>8.2f} "
                  f"{opt.expiry_day:>7} {fair:>10,.0f}")


def _print_news_feed(market: Market, n: int = 15) -> None:
    from collections import Counter
    events = market.events.all_events
    if not events:
        return
    counts = Counter(e.kind.value for e in events)
    print("\n  " + "-" * 78)
    print(f"  news feed — {len(events):,} events: "
          + "  ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print("  " + "-" * 78)
    for line in market.events.headlines(n):
        print(f"  {line}")


def _print_player_summary(market: Market) -> None:
    p = market.player
    if p is None:
        return
    curve = p.net_worth_curve
    start = p.starting_capital
    nw = curve[-1][1] if curve else start
    ret = (nw / start - 1.0) if start > 0 else 0.0
    status = "RUINED" if p.ruined else "solvent"
    print("\n  " + "-" * 60)
    print(f"  player ({status})")
    print(f"  {'starting capital':<22} ${start:>16,.0f}")
    print(f"  {'net worth':<22} ${nw:>16,.0f}  ({ret:>+.2%})")
    print(f"  {'cash':<22} ${p.cash:>16,.0f}")
    n_long = sum(1 for q in p.holdings.values() if q > 0)
    n_short = sum(1 for q in p.holdings.values() if q < 0)
    print(f"  {'stock positions':<22} {n_long} long / {n_short} short")
    print(f"  {'option positions':<22} {len(p.option_holdings)}")


def run_headless(days: int, verbose: bool = False,
                 with_player: bool = False) -> Market:
    market = Market(DEFAULT)
    if with_player:
        market.attach_player()
    t0 = time.perf_counter()
    for _ in range(days):
        market.step()
        if verbose and market.clock.calendar.is_quarter_end():
            print(f"day {market.clock.calendar.day:>5}  "
                  f"Q{market.clock.calendar.quarter}  "
                  f"pop={market.world.population:>14,.0f}  "
                  f"rate={market.macro.rate:>5.2%}  "
                  f"infl={market.macro.inflation:>6.2%}  "
                  f"gap={market.macro.output_gap:>+6.2%}  "
                  f"events={len(market.events.all_events)}")
    dt = time.perf_counter() - t0
    print(f"\nticked {days} days in {dt:.3f}s "
          f"({days / dt:.0f} ticks/s) — companies={len(market.companies)} "
          f"investors={len(market.investors)}")
    if verbose:
        _print_macro_line(market)
        _print_sector_table(market)
        _print_company_table(market)
        _print_instruments_summary(market)
        _print_trade_summary(market)
        _print_news_feed(market)
        _print_player_summary(market)
    return market


def dump_universe(seed: int = 0, ticks: int = 0, verbose: bool = False) -> None:
    """Generate a VOID LEDGER universe and print a structural report.

    Optionally fast-forwards `ticks` faction-war evaluations to show the war
    logic in motion. Pure game-layer; no MARKET sim, no UI.
    """
    import random
    from world.generator import generate_universe
    from sim.faction import evaluate_wars, rep_tier

    cfg = VOID_DEFAULT
    uni = generate_universe(cfg, seed=seed)
    g = uni.graph

    print(f"\n  VOID LEDGER — universe seed {seed}")
    print("  " + "=" * 74)
    print(f"  factions : {len(uni.factions)}")
    print(f"  stations : {len(uni.stations)}")
    print(f"  routes   : {g.n_routes}")
    print(f"  connected: {g.is_connected()}")
    degs = [g.degree(s) for s in uni.stations]
    print(f"  degree   : min {min(degs)}  mean {sum(degs)/len(degs):.2f}  max {max(degs)}")
    hz = [r.hazard_level for r in g.routes]
    exp = sum(1 for r in g.routes if r.has_express_lane)
    print(f"  hazard   : min {min(hz):.2f}  mean {sum(hz)/len(hz):.2f}  max {max(hz):.2f}")
    print(f"  express  : {exp}/{g.n_routes} routes ({exp/g.n_routes:.0%})")

    types = Counter(s.type for s in uni.stations.values())
    print("\n  station types:")
    for t, n in types.most_common():
        print(f"    {t:<14} {n:>4}")

    print("\n  " + "-" * 74)
    print(f"  {'faction':<34} {'stns':>4} {'treasury':>14} {'mil str':>10}")
    print("  " + "-" * 74)
    for fid in sorted(uni.factions):
        f = uni.factions[fid]
        print(f"  {f.name[:33]:<34} {len(f.controlled_stations):>4} "
              f"{f.treasury:>14,.0f} {f.military_strength:>10,.0f}")
        if verbose:
            pv = "  ".join(f"{k[:4]}={v:.2f}" for k, v in f.personality.items())
            print(f"      [{f.archetype}] {pv}")

    if ticks > 0:
        print("\n  " + "-" * 74)
        print(f"  simulating {ticks} war-evaluation steps...")
        events: list[str] = []
        rng = random.Random(seed ^ 0x5eed)

        def on_event(kind, **kw):
            events.append(f"{kind}: {kw}")
        for _ in range(ticks):
            evaluate_wars(uni.factions, g, cfg.faction, rng, on_event=on_event)
        print(f"  {len(events)} war events:")
        for line in events[:30]:
            print(f"    {line}")
        live = [f for f in uni.factions.values() if f.controlled_stations]
        print(f"\n  factions still holding territory: {len(live)}/{len(uni.factions)}")
        for fid in sorted(uni.factions):
            f = uni.factions[fid]
            war = f"war:{sorted(f.at_war_with)}" if f.at_war else "at peace"
            print(f"    {f.name[:30]:<31} {len(f.controlled_stations):>4} stns  {war}")

    # a sample shortest path to show NAVCOMP data is queryable
    sids = sorted(uni.stations)
    src, dst = sids[0], sids[-1]
    path, cost = g.shortest_path(src, dst, by="ticks")
    print("\n  sample route plan (by ticks):")
    print(f"    {uni.stations[src].name} -> {uni.stations[dst].name}")
    print(f"    {len(path)} hops, {cost:.0f} ticks")


def dump_game(seed: int = 0, days: int = 252, verbose: bool = False) -> None:
    """Build the integrated GameWorld (universe + live MARKET sim), tick it,
    and show faction power tracking company market caps plus station prices
    drawn live from the sim. Headless; no UI."""
    from game.world import GameWorld

    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)

    print(f"\n  VOID LEDGER — integrated world (seed {seed})")
    print("  " + "=" * 74)
    bound = sum(len(f.company_ids) for f in gw.universe.factions.values())
    print(f"  companies bound to factions: {bound}/{len(gw.market.companies)}")

    def faction_table(title: str) -> None:
        print(f"\n  {title}")
        print(f"  {'faction':<34} {'cos':>4} {'company mktcap':>16} {'mil str':>10}")
        print("  " + "-" * 70)
        for fid in sorted(gw.universe.factions):
            f = gw.universe.factions[fid]
            cap = gw.faction_company_cap(fid)
            print(f"  {f.name[:33]:<34} {len(f.company_ids):>4} "
                  f"{cap:>16,.0f} {f.military_strength:>10,.0f}")

    faction_table("at start:")
    t0 = time.perf_counter()
    for _ in range(days):
        gw.step()
    dt = time.perf_counter() - t0
    print(f"\n  ticked {days} days in {dt:.2f}s "
          f"({days/dt:.0f} ticks/s); {len(gw.events)} faction events")
    faction_table(f"after {days} days:")

    # station prices drawn live from the sim
    print("\n  sample station prices (live from MARKET sim):")
    print(f"  {'station':<22} {'type':<13} {'commodity$':>11} {'fuel$':>8}")
    print("  " + "-" * 60)
    for sid in list(gw.universe.stations)[::40]:
        st = gw.universe.stations[sid]
        print(f"  {st.name[:21]:<22} {st.type:<13} "
              f"{gw.station_commodity_price(sid):>11.2f} "
              f"{gw.station_fuel_price(sid):>8.2f}")

    if verbose and gw.events:
        print(f"\n  last faction events:")
        for day, kind, payload in gw.events[-20:]:
            print(f"    day {day:>5}  {kind}: {payload}")


def dump_travel(seed: int = 0, hops: int = 12, verbose: bool = False) -> None:
    """Attach a pilot and auto-travel a multi-hop voyage across the galaxy,
    executing hops tick-by-tick and reporting hazards, arrivals, and the final
    ship state. Headless demonstration of VL-M3 travel + hazard + destruction."""
    from game.world import GameWorld
    from game.travel import begin_travel, plan_multihop

    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    pilot = gw.attach_pilot("Mercer")
    ship = pilot.ship

    def ship_line(tag: str) -> None:
        print(f"  {tag:<10} hull {ship.hull_integrity:>5.1f}  "
              f"fuel {ship.fuel_current:>5.1f}/{ship.fuel_capacity:.0f}  "
              f"credits {pilot.credits:>10,.0f}  "
              f"@ {gw.universe.stations[pilot.current_station_id].name}")

    print(f"\n  VOID LEDGER — voyage (seed {seed})")
    print("  " + "=" * 74)
    ship_line("start")

    # pick a far destination and plan a multi-hop route by ticks
    far = max(gw.universe.stations,
              key=lambda s: gw.universe.graph.shortest_path(
                  pilot.current_station_id, s, by="ticks")[1])
    path, total = plan_multihop(gw, pilot, far, by="ticks")
    print(f"\n  plotting {len(path)-1} hops to "
          f"{gw.universe.stations[far].name} (~{total:.0f} ticks)\n")

    n_hops = min(hops, len(path) - 1)
    for i in range(n_hops):
        nxt = path[i + 1]
        ok, msg = begin_travel(gw, pilot, nxt, use_express=False)
        if not ok:
            print(f"  hop {i+1}: REFUSED — {msg}")
            break
        if verbose:
            print(f"  hop {i+1}: {msg}")
        # tick until docked (or dead)
        guard = 0
        while pilot.alive and pilot.in_transit and guard < 500:
            guard += 1
            for ev in gw.step():
                if ev["kind"] == "arrival":
                    continue
                print(f"      ! {ev}")
        if not pilot.alive:
            print(f"\n  *** PILOT DEAD: {pilot.death_reason} "
                  f"(day {pilot.death_day}) ***")
            break
        ship_line(f"hop {i+1}")

    print()
    ship_line("final")
    print(f"\n  stats: {pilot.stats}")


def dump_jobs(seed: int = 0, days: int = 60, verbose: bool = False) -> None:
    """Attach a pilot, show the named NPC cast and a station job board, accept a
    deliverable contract, fly it to completion, and report the payout + rep.
    Headless demonstration of VL-M4 jobs + NPCs."""
    from game.world import GameWorld
    from game.jobs import accept_job, JobType
    from game.travel import begin_travel, plan_multihop

    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    pilot = gw.attach_pilot("Mercer")
    here = pilot.current_station_id

    print(f"\n  VOID LEDGER — jobs + NPCs (seed {seed})")
    print("  " + "=" * 74)
    print(f"  named contacts: {len(gw.npcs)}")
    print(f"  {'name':<22} {'archetype':<12} {'faction':<26} {'home'}")
    print("  " + "-" * 74)
    for npc in gw.npcs.values():
        fac = gw.universe.factions[npc.faction_id].name[:25]
        home = gw.universe.stations[npc.home_station_id].name
        print(f"  {npc.name:<22} {npc.archetype.value:<12} {fac:<26} {home}")

    board = gw.jobs.get(here, [])
    print(f"\n  job board @ {gw.universe.stations[here].name} "
          f"({len(board)} postings):")
    print("  " + "-" * 74)
    for c in board:
        print("  " + c.display(gw).replace("\n", "\n  "))
        print("  " + "-" * 74)

    if gw.contact_offers:
        print(f"\n  exclusive NPC contact offers: {len(gw.contact_offers)}")
        for c in gw.contact_offers:
            npc = gw.npcs[c.contact_npc_id]
            print(f"    from {npc.name} ({npc.archetype.value}): "
                  f"JOB-{c.id:04d} {c.jtype.value}  {c.payout:,.0f} cr")

    # accept the first cargo-deliverable posting we can, then fly it home
    target = next((c for c in board if c.is_cargo), None)
    if target is None:
        print("\n  (no deliverable cargo job on the board this week)")
        return
    ok, msg = accept_job(gw, pilot, target)
    print(f"\n  accept -> {ok}: {msg}")
    print(f"  manifest: {len(pilot.active_contracts)} active; "
          f"cargo used {pilot.ship.cargo_used():.1f}/"
          f"{pilot.ship.cargo_capacity(cfg.ship):.0f}")
    print(f"  credits before delivery: {pilot.credits:,.0f}  "
          f"rep(employer)={pilot.get_rep(target.employer_faction_id):+.0f}")

    path, _ = plan_multihop(gw, pilot, target.dest_station_id, by="ticks")
    print(f"\n  delivering over {len(path)-1} hops to "
          f"{gw.universe.stations[target.dest_station_id].name}...")
    done = False
    for i in range(len(path) - 1):
        ok, _ = begin_travel(gw, pilot, path[i + 1])
        if not ok:
            print(f"    hop {i+1} refused: {_}")
            break
        guard = 0
        while pilot.alive and pilot.in_transit and guard < 500:
            guard += 1
            for ev in gw.step():
                if ev["kind"] in ("job_completed", "job_failed"):
                    print(f"    >>> {ev}")
                    done = True
                elif verbose and ev["kind"] != "arrival":
                    print(f"      ! {ev}")
        if not pilot.alive or done:
            break

    print(f"\n  credits after delivery:  {pilot.credits:,.0f}  "
          f"rep(employer)={pilot.get_rep(target.employer_faction_id):+.0f}")
    print(f"  stats: jobs_completed={pilot.stats['jobs_completed']}  "
          f"credits_earned={pilot.stats['credits_earned']:,.0f}")


def dump_bank(seed: int = 0, days: int = 120, verbose: bool = False) -> None:
    """Attach a pilot, quote loans from all three lender tiers, take a faction
    loan, buy life + ship insurance, then fast-forward to show debt service,
    the credit score moving, and (by skipping payments) a default + enforcement.
    Headless demonstration of VL-M5 banking + insurance."""
    from game.world import GameWorld
    from game import banking, insurance
    from game.banking import LenderTier
    from game.insurance import PolicyType

    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    pilot = gw.attach_pilot("Mercer")
    home_fac = gw.universe.stations[pilot.current_station_id].faction_id

    print(f"\n  VOID LEDGER — banking + insurance (seed {seed})")
    print("  " + "=" * 74)
    print(f"  credit score: {pilot.credit_score:.0f}   "
          f"credits: {pilot.credits:,.0f}   "
          f"policy rate (CIB base): {banking._base_rate(gw):.2%}")

    print("\n  loan quotes (annual rate):")
    for tier in LenderTier:
        rate, reason = banking.offer_rate(gw, pilot, tier, faction_id=home_fac)
        shown = f"{rate:.2%}" if rate is not None else f"DENIED ({reason})"
        print(f"    {tier.value:<14} {shown}")

    ok, msg, loan = banking.take_loan(gw, pilot, LenderTier.FACTION, 100_000.0,
                                      faction_id=home_fac)
    print(f"\n  take faction loan -> {ok}: {msg}")
    print(f"  credits now: {pilot.credits:,.0f}   total debt: "
          f"{banking.total_debt(pilot):,.0f}")

    for pt in (PolicyType.LIFE, PolicyType.SHIP):
        ok, msg, _ = insurance.buy_policy(gw, pilot, pt)
        print(f"  buy {pt.value} insurance -> {ok}: {msg}")
    print(f"  credit score after premiums: {pilot.credit_score:.1f}")

    print(f"\n  servicing debt for {days} ticks...")
    cleared = missed = 0
    for _ in range(days):
        for ev in gw.step():
            if ev["kind"] == "loan_cleared":
                cleared += 1
            elif ev["kind"] == "loan_missed":
                missed += 1
            if verbose and ev["kind"] in ("loan_missed", "premium_paid",
                                          "policy_lapsed", "ship_repossessed",
                                          "debt_bounty_posted", "debt_writeoff"):
                print(f"    ! {ev}")
    print(f"  after {days} ticks: credits {pilot.credits:,.0f}  "
          f"debt {banking.total_debt(pilot):,.0f}  "
          f"credit score {pilot.credit_score:.1f}  "
          f"(cleared={cleared}, missed={missed})")

    # now force a black-market default to show enforcement + bounty
    print("\n  --- black-market default scenario ---")
    ok, msg, bl = banking.take_loan(gw, pilot, LenderTier.BLACK_MARKET, 50_000.0)
    print(f"  black-market loan -> {ok}: {msg}")
    pilot.credits = 0.0   # ensure payments now bounce
    grace = cfg.banking.default_grace
    for _ in range(grace + 1):
        for ev in gw.step():
            if ev["kind"] in ("loan_missed", "debt_bounty_posted"):
                print(f"    ! {ev}")
    print(f"  bounties on pilot: {pilot.bounties}")
    print(f"  final credit score: {pilot.credit_score:.1f}")


def dump_grey(seed: int = 0, war_ticks: int = 400, verbose: bool = False) -> None:
    """Demonstrate the grey economy + intel layer: contraband trade at a black
    market, hacking-tool purchase, a scanner-spoofed smuggling detection cut, a
    network hack with sale, and war-profiteering opportunities surfaced from
    live faction wars. Headless VL-M6 demo."""
    import random
    from game.world import GameWorld
    from game import grey, intelligence
    from game.ship import Component

    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    pilot = gw.attach_pilot("Mercer")

    # find a black-market node and dock the pilot there
    bm = next((sid for sid, st in gw.universe.stations.items()
               if st.type == "black_market"), None)
    print(f"\n  VOID LEDGER — grey economy + intel (seed {seed})")
    print("  " + "=" * 74)
    if bm is None:
        print("  (no black-market node in this universe)")
        return
    pilot.current_station_id = bm
    pilot.credits = 300_000.0   # bankroll for the demo (tools are pricey)
    st = gw.universe.stations[bm]
    print(f"  docked at black market: {st.name} (faction {st.faction_id})")

    good = cfg.grey.contraband_goods[1]   # Weapons
    print(f"\n  contraband prices for {good}:")
    print(f"    buy @ black market : {grey.contraband_buy_price(gw, st, good):,.0f}")
    print(f"    sell @ black market: {grey.contraband_sell_price(gw, st, good):,.0f}")
    legal = next(s for s in gw.universe.stations.values()
                 if s.type != "black_market")
    print(f"    legal node refuses : "
          f"{grey.contraband_buy_price(gw, legal, good)}")

    ok, msg = grey.buy_contraband(gw, pilot, good, 10)
    print(f"\n  {msg if ok else 'buy failed: ' + msg}")
    print(f"  hold contraband value: {pilot.ship.contraband_value():,.0f}  "
          f"credits {pilot.credits:,.0f}")

    # buy hacking tools (scanner spoof + net cracker)
    for tool in ("scanner_spoof", "net_cracker"):
        ok, msg = grey.buy_hacking_tool(gw, pilot, tool)
        print(f"  buy {tool}: {msg}")
    print(f"  smuggling-detection multiplier now: "
          f"{grey.detection_multiplier(gw, pilot.ship):.2f}×")

    # install a scanner and hack a neutral station's network
    pilot.ship.components["scanner"] = Component("scanner", tier=2)
    target = gw.universe.stations[next(iter(gw.universe.stations))]
    rng = random.Random(seed ^ 0xACE)
    print(f"\n  hacking {gw.universe.factions[target.faction_id].name} "
          f"(success chance {intelligence.hack_success_chance(gw, pilot):.0%})...")
    report, ev = intelligence.attempt_hack(gw, pilot, rng, station=target)
    print(f"    -> {ev}")
    if report is not None:
        print(f"    data: {report.data}")
        ok, msg = intelligence.sell_intel(gw, pilot, report)
        print(f"    {msg}")

    # advance to spark faction wars, then surface profiteering opportunities
    print(f"\n  advancing {war_ticks} ticks to develop wars...")
    for _ in range(war_ticks):
        gw.step()
    ops = grey.war_profiteering_opportunities(gw)
    print(f"  active war-profiteering opportunities: {len(ops)}")
    for o in ops[:5]:
        print(f"    {o['loser_name'][:24]:<24} (losing) buys {o['loser_buys']} "
              f"@ {o['premium']}×  |  winner {o['winner_name'][:20]} buys intel")
    print(f"\n  final: credits {pilot.credits:,.0f}  "
          f"intel cached {len(pilot.intel)}")


def dump_certs(seed: int = 0, days: int = 60, verbose: bool = False) -> None:
    """Demonstrate certificates + reputation (VL-M7): the starting Commercial
    Pilot Licence, a rep-gated faction-issued cert, a cert-gated job, the
    reputation price/interdiction tiers, a forged black-market cert, and the
    Intelligence Analyst legitimizing INTEL access off an allied node. Headless."""
    from game.world import GameWorld
    from game import certificates as certs, reputation, jobs as jobs_mod
    from game.certificates import CertType
    from sim.faction import rep_tier

    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    pilot = gw.attach_pilot("Vega")
    st = gw.universe.stations[pilot.current_station_id]
    fid = st.faction_id

    print(f"\n  VOID LEDGER — certificates + reputation (seed {seed})")
    print("  " + "=" * 74)
    print(f"  pilot docked at {st.name} ({st.type}), faction {fid}")
    print("\n  starting licence book:")
    for c in pilot.certificates:
        print(f"    [{c.quality:7}] {c.title}")

    # --- reputation tiers gate prices + interdiction risk (§5.3)
    print("\n  reputation tier effects at this faction:")
    for rep in (-300.0, -50.0, 0.0, 400.0, 800.0):
        pilot.rep[fid] = rep
        t = rep_tier(rep, cfg.faction).value
        print(f"    rep {rep:>7.0f}  tier {t:<9}  "
              f"price ×{reputation.price_multiplier(gw, pilot, fid):.2f}  "
              f"interdict ×{reputation.interdiction_multiplier(gw, pilot, fid):.2f}  "
              f"board={reputation.can_use_job_board(gw, pilot, fid)}")

    # --- a faction-issued cert behind a rep gate
    pilot.rep[fid] = 0.0
    ok, msg = certs.issue_certificate(gw, pilot, CertType.HAZMAT_HANDLER)
    print(f"\n  issue HAZMAT @ neutral rep: {msg}")
    pilot.rep[fid] = cfg.faction.rep_friendly
    ok, msg = certs.issue_certificate(gw, pilot, CertType.HAZMAT_HANDLER)
    print(f"  issue HAZMAT @ friendly rep: {msg}")

    # --- Cargo Master gates the bulk-cargo job tier
    pilot.rep[fid] = cfg.faction.rep_friendly
    big = jobs_mod.generate_contract(gw, st, gw.next_job_id(), gw._jobs_rng,
                                     jtype=jobs_mod.JobType.CARGO_HAULING)
    big.cargo_units = cfg.cert.bulk_cargo_threshold + 10.0
    ok, msg = jobs_mod.accept_job(gw, pilot, big)
    print(f"\n  accept {big.cargo_units:.0f}t bulk cargo without Cargo Master: {msg}")
    certs.issue_certificate(gw, pilot, CertType.CARGO_MASTER)
    big.status = jobs_mod.JobStatus.OPEN
    ok, msg = jobs_mod.accept_job(gw, pilot, big)
    print(f"  accept after Cargo Master issued: {msg}")

    # --- forge a Black Market Broker at a black-market node
    bm = next((sid for sid, s in gw.universe.stations.items()
               if s.type == "black_market"), None)
    if bm is not None:
        pilot.current_station_id = bm
        pilot.credits = 100_000.0
        ok, msg = certs.buy_black_market_cert(gw, pilot, CertType.BLACK_MARKET_BROKER)
        print(f"\n  forge Black Market Broker: {msg}")
        print(f"    broker contraband-detect ×: "
              f"{certs.broker_detection_multiplier(gw, pilot):.2f}  "
              f"deep-tap purchasable: {certs.can_buy_deep_tap(pilot)}")

    print("\n  final licence book:")
    for c in pilot.certificates:
        tag = " (forged — revocable on scan)" if c.forged else ""
        print(f"    [{c.quality:7}] {c.title}{tag}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="market")
    p.add_argument("--headless", action="store_true",
                   help="run MARKET sim without TUI")
    p.add_argument("--universe", action="store_true",
                   help="generate and dump a VOID LEDGER universe (headless)")
    p.add_argument("--game", action="store_true",
                   help="build integrated GameWorld (universe + MARKET sim) "
                        "and tick it headless")
    p.add_argument("--voyage", action="store_true",
                   help="attach a pilot and auto-travel a multi-hop route "
                        "(VL-M3 travel + hazard demo)")
    p.add_argument("--hops", type=int, default=12,
                   help="max hops to execute in --voyage")
    p.add_argument("--jobs", action="store_true",
                   help="show NPC cast + job board, accept and deliver a "
                        "contract (VL-M4 jobs + NPCs demo)")
    p.add_argument("--bank", action="store_true",
                   help="quote loans, borrow, insure, service debt and force a "
                        "default (VL-M5 banking + insurance demo)")
    p.add_argument("--grey", action="store_true",
                   help="contraband trade, hacking tools, network hack, war "
                        "profiteering (VL-M6 grey economy + intel demo)")
    p.add_argument("--certs", action="store_true",
                   help="licence book, rep-gated cert issue, cert-gated jobs, "
                        "forged certs (VL-M7 certificates + reputation demo)")
    p.add_argument("--seed", type=int, default=0,
                   help="universe generation seed")
    p.add_argument("--war-ticks", type=int, default=0,
                   help="simulate N faction-war evaluation steps in --universe")
    p.add_argument("--days", type=int, default=252,
                   help="number of trading days to tick in headless mode")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--player", action="store_true",
                   help="attach a (passive) player account and report its curve")
    p.add_argument("--market", action="store_true",
                   help="launch the standalone MARKET trading-desk TUI (M10)")
    args = p.parse_args(argv)

    if args.universe:
        dump_universe(seed=args.seed, ticks=args.war_ticks, verbose=args.verbose)
        return 0

    if args.game:
        dump_game(seed=args.seed, days=args.days, verbose=args.verbose)
        return 0

    if args.voyage:
        dump_travel(seed=args.seed, hops=args.hops, verbose=args.verbose)
        return 0

    if args.jobs:
        dump_jobs(seed=args.seed, days=args.days, verbose=args.verbose)
        return 0

    if args.bank:
        dump_bank(seed=args.seed, days=args.days, verbose=args.verbose)
        return 0

    if args.grey:
        dump_grey(seed=args.seed, war_ticks=args.days, verbose=args.verbose)
        return 0

    if args.certs:
        dump_certs(seed=args.seed, days=args.days, verbose=args.verbose)
        return 0

    if args.headless:
        run_headless(args.days, verbose=args.verbose, with_player=args.player)
        return 0

    # --market: the standalone MARKET trading-desk TUI (M10) still ships intact
    if args.market:
        try:
            from ui.app import run as run_tui
        except ImportError as exc:                  # textual/plotext missing
            print(f"TUI unavailable ({exc}). Re-run with --headless.",
                  file=sys.stderr)
            return 2
        run_tui(cfg=DEFAULT)
        return 0

    # default: boot the VOID LEDGER OS (VL-M8)
    try:
        from ui.void.os_app import run as run_void
    except ImportError as exc:                       # textual missing
        print(f"VOID OS unavailable ({exc}). Re-run with --headless.",
              file=sys.stderr)
        return 2
    run_void(cfg=VOID_DEFAULT, seed=args.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
