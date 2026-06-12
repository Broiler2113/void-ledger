"""Founding, IPO, bankruptcy (M5) and starting-state seeding (M2).

M&A is deferred to v2. The hook lives here as a no-op `process_ma` so the
tick loop can call it unconditionally now — v2 fills it in without touching
`model.py`.
"""
from __future__ import annotations
import statistics
from typing import TYPE_CHECKING

from sim.company import Company, Lifecycle
from sim.events import Event, EventKind
from sim.investor import Archetype, Investor
from sim.manager import Manager, Traits
from sim.world import STARTING_UNIT_PRICE

if TYPE_CHECKING:
    from sim.model import Market


# Starting company counts and per-company capacities, tuned so that total
# sector capacity ≈ total demand at the $10 starting price. These are
# placeholder numbers — M3 manager decisions will drive them away from these
# values, and we'll calibrate once we can see live behavior.
# Archetype mix across the starting investor population. Sums to 1.0.
_ARCHETYPE_MIX: dict[Archetype, float] = {
    Archetype.VALUE:        0.25,
    Archetype.MOMENTUM:     0.20,
    Archetype.PANIC:        0.15,
    Archetype.PASSIVE:      0.15,
    Archetype.CONTRARIAN:   0.10,
    Archetype.MARKET_MAKER: 0.15,
}

_DEFAULT_PARAMS: dict[Archetype, dict[str, float]] = {
    Archetype.VALUE:        {"margin_of_safety": 0.15, "size_pct": 0.02},
    Archetype.MOMENTUM:     {"lookback": 20.0, "threshold": 0.03, "size_pct": 0.02},
    Archetype.PANIC:        {"panic_drawdown": 0.08, "size_pct": 0.05},
    Archetype.PASSIVE:      {"cadence_days": 5.0, "size_pct": 0.005},
    Archetype.CONTRARIAN:   {"move_threshold": 0.10, "size_pct": 0.02},
    Archetype.MARKET_MAKER: {"spread": 0.005, "size": 100.0},
}


_STARTING_LINEUP: dict[str, tuple[int, float]] = {
    # sector_name:       (n_companies, capacity_per_company units/day)
    "Agriculture":       (3,  4000),
    "Mining":            (2,  6000),
    "Energy":            (3, 10000),
    "Materials":         (3,  8000),
    "Consumer Goods":    (6,  5000),
    "Tech":              (5,  5000),
    "Healthcare":        (4,  5000),
    "Finance":           (4,  4000),
}


def seed_initial_companies(model: "Market") -> None:
    """Bootstrap the ~30 starting companies across the 8 sectors.

    Each starts public, mature, with a sensible balance sheet so the books
    don't blow up before M3 managers take over decisions.
    """
    rng = model.np_rng
    for sector in model.world.sectors:
        spec = _STARTING_LINEUP.get(sector.name)
        if spec is None:
            continue
        n, base_cap = spec
        for i in range(n):
            cap = float(base_cap) * float(rng.uniform(0.8, 1.2))
            quality = float(rng.uniform(0.85, 1.15))
            cid = model.new_id()
            cash = 5_000_000.0
            ppe = cap * 1000.0
            debt = 1_000_000.0
            shares = 1_000_000.0
            company = Company(
                id=cid,
                name=f"{sector.name[:4].upper()}{i+1:02d}",
                sectors=[sector.id],
                shares_outstanding=shares,
                stock_price=(cash + ppe - debt) / shares,    # bvps as M4 anchor
                is_public=True,
                lifecycle=Lifecycle.MATURE,
                capacity=cap,
                product_quality=quality,
                price=STARTING_UNIT_PRICE,
                fixed_opex_per_day=5_000.0,
            )
            company.books.real.balance.cash = cash
            company.books.real.balance.ppe = ppe
            company.books.real.balance.debt = debt
            model.companies[cid] = company

            # one manager per company, traits sampled from the population
            mid = model.new_id()
            traits = Traits.sample(rng, model.cfg.manager.trait_sigma)
            manager = Manager.from_traits(mid, cid, traits)
            company.manager_id = mid
            model.managers[mid] = manager


def seed_initial_investors(model: "Market") -> None:
    """Create the starting investor population + distribute company shares.

    Bootstrap model: the world has been trading for a while. Each investor
    holds a slice of every public company plus some cash. Total shares
    distributed must equal `shares_outstanding` per company so the cap table
    is consistent — manager buybacks and the player's positions then move
    things from there.
    """
    rng = model.np_rng
    n = model.cfg.world.n_investors_start
    # 1. mint investors, slot them into archetypes by the mix, hand out cash
    investors: list[Investor] = []
    archetypes = list(_ARCHETYPE_MIX.keys())
    probs = [_ARCHETYPE_MIX[a] for a in archetypes]
    picks = rng.choice(len(archetypes), size=n, p=probs)
    for i in range(n):
        arch = archetypes[int(picks[i])]
        starting_cash = float(rng.uniform(100_000, 1_000_000))
        iid = model.new_id()
        inv = Investor(
            id=iid,
            archetype=arch,
            cash=starting_cash,
            params=dict(_DEFAULT_PARAMS[arch]),
        )
        model.investors[iid] = inv
        investors.append(inv)

    # 2. distribute each company's shares pro-rata among investors using
    # random weights so concentration isn't uniform.
    for co in model.companies.values():
        if not co.is_public or co.shares_outstanding <= 0:
            continue
        weights = rng.dirichlet([0.5] * n)         # heavy-tailed allocation
        for inv, w in zip(investors, weights):
            qty = co.shares_outstanding * float(w)
            if qty > 0:
                inv.holdings[co.id] = inv.holdings.get(co.id, 0.0) + qty
    # capture starting net worth so the adapt() comparison has a baseline
    mark = {cid: c.stock_price for cid, c in model.companies.items()}
    for inv in investors:
        inv.last_net_worth = inv.net_worth(mark)


# ---------------------------------------------------------------- per-tick

def maybe_found_company(model: "Market") -> None:
    """Three triggers per TDD §4.5: unmet demand, new tech, random.

    Unmet demand: if a sector's demand exceeds supply capacity by > 20%,
    spawn a startup to capture it.
    New tech: handled via niche birth in world._maybe_birth_niche; will
    trigger startup creation after the niche appears.
    Random: baseline ~0.02% chance per tick.
    """
    rng = model.np_rng
    # respect the population cap so founding can't run away
    n_live = sum(1 for c in model.companies.values() if c.lifecycle != Lifecycle.DEAD)
    if n_live >= model.cfg.world.n_companies_cap:
        return
    # Trigger 1: genuine unmet demand. Use the shortage measured at market
    # clearing (`sector.unfilled_demand_frac`) — the fraction of demanded units
    # consumers couldn't buy because firms ran out of inventory. This is the
    # only truly price-neutral signal: a USD or unit comparison of demand vs
    # installed capacity moves with the price level (capacity*price falls as
    # prices slide, demand_usd/price rises), manufacturing phantom unmet demand
    # and spawning an endless stream of entrants — the deflation → over-entry →
    # more deflation loop. Real shortages can't be faked by price drift: if
    # firms produce enough to fill the shelves, this reads zero.
    threshold = model.cfg.world.founding_unmet_threshold
    for sector in model.world.sectors:
        if not sector.alive:
            continue
        if sector.unfilled_demand_frac > threshold:
            _spawn_startup(model, sector.id)
            return  # one per tick
    # Trigger 2: random entrepreneurship roll
    if rng.uniform() < model.cfg.world.founding_random_rate:
        sector = model.np_rng.choice(model.world.alive_sectors())
        _spawn_startup(model, sector.id)


def _spawn_startup(model: "Market", sector_id: int) -> None:
    """Create a private startup in the given sector."""
    rng = model.np_rng
    sector = model.world.sector(sector_id)
    cid = model.new_id()
    # founder traits
    traits = Traits.sample(rng, model.cfg.manager.trait_sigma)
    # initial state: small, private, well-funded
    startup = Company(
        id=cid,
        name=f"{sector.name[:3].upper()}S{cid % 100:02d}",
        sectors=[sector_id],
        shares_outstanding=100_000.0,  # fewer shares at higher price point
        stock_price=0.0,  # private
        is_public=False,
        lifecycle=Lifecycle.STARTUP,
        capacity=float(rng.uniform(500, 2000)),
        product_quality=float(rng.uniform(0.8, 1.2)),
        price=sector.avg_unit_price if sector.avg_unit_price > 0 else 10.0,
        fixed_opex_per_day=2000.0,
    )
    # balance sheet
    cash = 500_000.0
    ppe = startup.capacity * 500.0
    startup.books.real.balance.cash = cash
    startup.books.real.balance.ppe = ppe
    startup.books.real.balance.debt = 100_000.0
    model.companies[cid] = startup
    # manager
    mid = model.new_id()
    manager = Manager.from_traits(mid, cid, traits)
    startup.manager_id = mid
    model.managers[mid] = manager


def _annual_revenue(model: "Market", co: "Company") -> float:
    """Stable annualized revenue from the manager's quarterly history.

    Reads up to the last 4 booked quarters and annualizes (mean × 4). Uses the
    manager's `revenue_history` rather than the live income-statement field,
    which resets every quarter and would otherwise spike peer multiples.
    """
    mgr = model.managers.get(co.manager_id)
    if not mgr or not mgr.revenue_history:
        return 0.0
    recent = mgr.revenue_history[-4:]
    return (sum(recent) / len(recent)) * 4


def process_ipos(model: "Market") -> None:
    """Private firms crossing the size/profit threshold IPO at a peer multiple.

    Trigger: annualized revenue > ipo_min_annual_revenue AND equity >
    ipo_min_equity.
    Price: sector-median price-to-sales × the firm's annualized revenue,
    discounted for underwriting, then clamped to a sane band around book value
    so a thin / noisy peer set can never produce an absurd price.
    """
    mcfg = model.cfg.market
    for co in list(model.companies.values()):
        if co.is_public or co.lifecycle == Lifecycle.DEAD:
            continue
        mgr = model.managers.get(co.manager_id)
        if not mgr or len(mgr.revenue_history) < 2:
            continue
        revenue_ttm = _annual_revenue(model, co)
        bs = co.books.real.balance
        if revenue_ttm < mcfg.ipo_min_annual_revenue or bs.equity < mcfg.ipo_min_equity:
            continue

        # peer price-to-sales (market cap / annual revenue), median for robustness
        ps_ratios: list[float] = []
        for c in model.companies.values():
            if not c.is_public or c.primary_sector != co.primary_sector:
                continue
            peer_rev = _annual_revenue(model, c)
            if peer_rev <= 0:
                continue
            ps_ratios.append((c.stock_price * c.shares_outstanding) / peer_rev)
        # default P/S of 1.5 when no usable peers; clamp to a sane range
        ps = statistics.median(ps_ratios) if ps_ratios else 1.5
        ps = min(max(ps, 0.3), 10.0)

        target_cap = ps * revenue_ttm
        ipo_price = target_cap / co.shares_outstanding
        ipo_price *= (1 - mcfg.ipo_underwriting_discount)

        # clamp to [1/band, band] × book value per share so price stays sane
        bvps = bs.equity / co.shares_outstanding if co.shares_outstanding > 0 else ipo_price
        if bvps > 0:
            ipo_price = min(max(ipo_price, bvps / mcfg.ipo_price_band),
                            bvps * mcfg.ipo_price_band)

        # IPO: go public, set stock price, bootstrap the exchange book
        co.is_public = True
        co.stock_price = ipo_price
        co.lifecycle = Lifecycle.GROWTH
        book = model.exchange.book_for(co.id)
        book.last_trade_price = ipo_price
        book.recent_prices.append(ipo_price)

        raised = ipo_price * co.shares_outstanding
        model.events.emit(Event(
            day=model.clock.calendar.day,
            kind=EventKind.IPO,
            payload={"company_id": co.id, "ticker": co.name,
                     "price": ipo_price, "shares": co.shares_outstanding,
                     "valuation": raised},
            narration=(f"{co.name} IPOs at ${ipo_price:,.2f}/share "
                       f"— ${raised:,.0f} valuation"),
        ))


def process_bankruptcies(model: "Market") -> None:
    """Wind down firms with negative equity OR negative cash.

    Mark as DEAD; shareholders wiped, creditors recover from assets.
    Capacity goes to 0 so demand may exceed supply in the sector,
    inviting new entrants (maybe_found_company).
    """
    for co in list(model.companies.values()):
        if co.lifecycle == Lifecycle.DEAD:
            continue
        bs = co.books.real.balance
        if bs.equity < 0 or bs.cash < 0:
            co.lifecycle = Lifecycle.DEAD
            co.capacity = 0.0
            reason = "negative equity" if bs.equity < 0 else "ran out of cash"
            model.events.emit(Event(
                day=model.clock.calendar.day,
                kind=EventKind.BANKRUPTCY,
                payload={"company_id": co.id, "ticker": co.name,
                         "equity": bs.equity, "cash": bs.cash},
                narration=(f"{co.name} files for bankruptcy "
                           f"({reason}); shareholders wiped out"),
            ))


def process_ma(model: "Market") -> None:
    """v2 hook — mergers, acquisitions, hostile takeovers, going private."""
    return


def step(model: "Market") -> None:
    maybe_found_company(model)
    process_ipos(model)
    process_bankruptcies(model)
    process_ma(model)
