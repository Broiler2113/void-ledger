"""The ten VOID LEDGER OS applications — pure formatters over `GameWorld`
(VOID LEDGER §16.3 app table).

Each app is an `AppDef`: a footer key/label plus two pure functions —

  * `list_fn(gw) -> (columns, rows)` populates the left selectable list, where
    each row is `(key, cells)` (`key` is the stable selection id, `cells` a list
    of `rich.Text`);
  * `detail_fn(gw, sel_key) -> Text` renders the right detail pane for whatever
    is selected.

No Textual imports live here — only `rich.Text` — so the whole app surface can be
unit-tested without a terminal. The OS shell (`os_app.py`) owns the widgets,
key routing, and the few mutating actions (travel, accept job); these builders
never mutate game state.
"""
from __future__ import annotations
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable

from rich.text import Text

from sim.faction import RepTier
from ui import theme

# typed for clarity; builders are duck-typed over GameWorld
Columns = list[str]
Row = tuple[str, list[Text]]
Rows = list[Row]


@dataclass(frozen=True)
class AppDef:
    app_id: str
    key: str                 # switch key (letter)
    short: str               # footer label (leading space + Title word)
    title: str               # detail-pane / list-pane title
    legend: str              # contextual action hint shown in the footer
    list_title: str
    list_fn: Callable
    detail_fn: Callable


# ------------------------------------------------------------------ shared
def net_worth(gw, pilot) -> float:
    """Credits + salvage-value of the hull + cargo − outstanding debt (§16.3
    LEDGER net worth line)."""
    from game import banking
    ship_val = pilot.ship.purchase_value * pilot.ship.hull_frac()
    return (pilot.credits + ship_val + pilot.ship.cargo_value()
            - banking.total_debt(pilot))


_TIER_STYLE = {
    RepTier.LOCKED:   theme.NORTON_RED,
    RepTier.HOSTILE:  theme.NORTON_RED,
    RepTier.NEUTRAL:  theme.NORTON_WHITE,
    RepTier.FRIENDLY: theme.NORTON_GREEN,
    RepTier.ALLIED:   theme.NORTON_CYAN,
}


def _haz_style(h: float) -> str:
    if h >= 0.5:
        return theme.NORTON_RED
    if h >= 0.25:
        return theme.NORTON_YELLOW
    return theme.NORTON_GREEN


def _head(t: Text, label: str) -> None:
    t.append(f"{label}\n", style=f"bold {theme.NORTON_CYAN}")


def _kv(t: Text, k: str, v: str, vstyle: str = theme.NORTON_WHITE) -> None:
    t.append(f"  {k:<14}", style=theme.NORTON_GREY)
    t.append(f"{v}\n", style=vstyle)


def _no_pilot() -> Text:
    return Text("  no pilot attached", style=theme.NORTON_RED)


def _empty_rows() -> Rows:
    return []


# ================================================================== NAVCOMP
def _navcomp_list(gw) -> tuple[Columns, Rows]:
    cols = ["DESTINATION", "TICKS", "FUEL", "HAZARD"]
    p = gw.pilot
    if p is None:
        return cols, _empty_rows()
    from game.travel import estimate_travel
    cur = p.current_station_id
    rows: Rows = []
    seen: set[int] = set()
    for r in gw.universe.graph.neighbors(cur):
        dest = r.other(cur)
        if dest in seen:
            continue
        seen.add(dest)
        est = estimate_travel(gw, p, dest)
        name = gw.universe.stations[dest].name
        rows.append((str(dest), [
            Text(name[:18], style=theme.NORTON_WHITE),
            Text(str(est.ticks), style=theme.NORTON_CYAN),
            Text(f"{est.fuel_units:.0f}", style=theme.NORTON_CYAN),
            Text(f"{r.hazard_level:.0%}", style=_haz_style(r.hazard_level)),
        ]))
    rows.sort(key=lambda row: int(row[0]))
    return cols, rows


def _navcomp_detail(gw, sel_key) -> Text:
    p = gw.pilot
    if p is None:
        return _no_pilot()
    from game.travel import estimate_travel, plan_multihop
    t = Text()
    here = gw.universe.stations[p.current_station_id]
    fac = gw.universe.factions.get(here.faction_id)
    _head(t, "CURRENT POSITION")
    _kv(t, "Station", here.name)
    _kv(t, "Type", here.type.replace("_", " "))
    _kv(t, "Controller", fac.name if fac else "Independent")
    _kv(t, "Security", f"{here.security_level:.0%}")
    _kv(t, "Fuel price", f"{gw.station_fuel_price(p.current_station_id):,.2f} cr/u")
    t.append("\n")

    if p.in_transit and p.voyage is not None:
        v = p.voyage
        dn = gw.universe.stations[v.destination].name
        _head(t, "IN TRANSIT")
        _kv(t, "Destination", dn, theme.NORTON_YELLOW)
        _kv(t, "Ticks left", str(v.ticks_remaining), theme.NORTON_YELLOW)
        return t

    if sel_key is None:
        t.append("  select a destination to plan a hop\n",
                 style=theme.NORTON_GREY)
        return t

    dest = int(sel_key)
    est = estimate_travel(gw, p, dest)
    dn = gw.universe.stations[dest].name
    _head(t, f"PLOT → {dn}")
    if not est.ok:
        t.append(f"  {est.reason}\n", style=theme.NORTON_RED)
    else:
        _kv(t, "Ticks", str(est.ticks))
        _kv(t, "Fuel burn", f"{est.fuel_units:.1f} u  ({est.fuel_credits:,.0f} cr)")
        _kv(t, "Docking fee", f"{est.docking_fee:,.0f} cr")
        if est.express_fee:
            _kv(t, "Express fee", f"{est.express_fee:,.0f} cr")
        _kv(t, "Trip cost", f"{est.total_credits:,.0f} cr",
            theme.NORTON_YELLOW)
        haz = est.route.hazard_level if est.route else 0.0
        _kv(t, "Hazard", f"{haz:.0%}", _haz_style(haz))
        fuel_ok = p.ship.fuel_current >= est.fuel_units
        _kv(t, "Fuel aboard", f"{p.ship.fuel_current:.0f} / {p.ship.fuel_capacity:.0f}",
            theme.NORTON_GREEN if fuel_ok else theme.NORTON_RED)
    path, cost = plan_multihop(gw, p, dest, by="ticks")
    if path and len(path) > 2:
        names = " → ".join(gw.universe.stations[s].name for s in path)
        t.append("\n")
        _head(t, "SHORTEST MULTI-HOP")
        t.append(f"  {names}\n", style=theme.NORTON_CYAN)
        t.append(f"  {cost:.0f} ticks total\n", style=theme.NORTON_GREY)
    t.append("\n  [T] engage drive\n", style=theme.NORTON_GREEN)
    return t


# ================================================================== LEDGER
_LEDGER_SECTIONS = ["Account", "Ship", "Loans", "Net Worth"]


def _section_list(names: list[str]) -> tuple[Columns, Rows]:
    return ["SECTION"], [(n, [Text(n, style=theme.NORTON_WHITE)]) for n in names]


def _ledger_list(gw) -> tuple[Columns, Rows]:
    return _section_list(_LEDGER_SECTIONS)


def _ledger_detail(gw, sel_key) -> Text:
    p = gw.pilot
    if p is None:
        return _no_pilot()
    from game import banking
    sec = sel_key or "Account"
    t = Text()
    if sec == "Account":
        _head(t, "PILOT ACCOUNT")
        _kv(t, "Pilot", p.name)
        _kv(t, "Credits", f"{p.credits:,.0f} cr", theme.NORTON_YELLOW)
        _kv(t, "Credit score", f"{p.credit_score:.0f} / 1000")
        _kv(t, "Total debt", f"{banking.total_debt(p):,.0f} cr",
            theme.NORTON_RED if banking.total_debt(p) else theme.NORTON_GREEN)
    elif sec == "Ship":
        s = p.ship
        _head(t, "SHIP")
        _kv(t, "Class", s.ship_class)
        _kv(t, "Name", s.name)
        _kv(t, "Hull", f"{s.hull_integrity:.0f}%",
            theme.NORTON_GREEN if s.hull_frac() >= 0.66 else
            theme.NORTON_YELLOW if s.hull_frac() >= 0.33 else theme.NORTON_RED)
        _kv(t, "Fuel", f"{s.fuel_current:.0f} / {s.fuel_capacity:.0f}")
        _kv(t, "Cargo", f"{s.cargo_used():.0f} / {s.cargo_capacity(gw.cfg.ship):.0f} t")
        _kv(t, "Maintenance", f"{s.maintenance_due} ticks")
        t.append("\n")
        _head(t, "COMPONENTS")
        if s.components:
            for kind, comp in sorted(s.components.items()):
                _kv(t, kind, f"tier {comp.tier}")
        else:
            t.append("  none\n", style=theme.NORTON_GREY)
        if s.tools:
            t.append("\n")
            _head(t, "TOOLS (illicit)")
            for tool, tier in sorted(s.tools.items()):
                _kv(t, tool, f"tier {tier}", theme.NORTON_RED)
    elif sec == "Loans":
        _head(t, "LOANS")
        live = [l for l in p.loans if not l.closed]
        if not live:
            t.append("  no outstanding loans\n", style=theme.NORTON_GREY)
        for l in live:
            t.append(f"  Loan {l.id} [{l.tier.value}]\n",
                     style=f"bold {theme.NORTON_WHITE}")
            _kv(t, "  balance", f"{l.balance:,.0f} cr", theme.NORTON_RED)
            _kv(t, "  rate", f"{l.rate_yr:.2%}/yr")
            _kv(t, "  payment", f"{l.payment:,.0f} cr/tick")
            if l.missed_payments:
                _kv(t, "  missed", str(l.missed_payments), theme.NORTON_RED)
    else:  # Net Worth
        _head(t, "NET WORTH")
        ship_val = p.ship.purchase_value * p.ship.hull_frac()
        _kv(t, "Credits", f"{p.credits:,.0f} cr")
        _kv(t, "Hull value", f"{ship_val:,.0f} cr")
        _kv(t, "Cargo value", f"{p.ship.cargo_value():,.0f} cr")
        _kv(t, "Less debt", f"-{banking.total_debt(p):,.0f} cr", theme.NORTON_RED)
        nw = net_worth(gw, p)
        t.append("  " + "-" * 28 + "\n", style=theme.NORTON_GREY)
        _kv(t, "NET WORTH", f"{nw:,.0f} cr",
            f"bold {theme.NORTON_GREEN if nw >= 0 else theme.NORTON_RED}")
    return t


# ================================================================== MARKET
def _market_list(gw) -> tuple[Columns, Rows]:
    cols = ["TICKER", "SECTOR", "LAST", "MKT CAP"]
    from ui.panels import builders as mb
    companies = sorted(
        (c for c in gw.market.companies.values() if c.lifecycle.value != "dead"),
        key=lambda c: c.market_cap, reverse=True)
    rows: Rows = []
    for c in companies[:40]:
        sector = mb._sector_name(gw.market, c.primary_sector)
        rows.append((str(c.id), [
            Text(c.name[:10], style=theme.NORTON_WHITE),
            Text(sector[:10], style=theme.NORTON_CYAN),
            Text(f"{c.stock_price:,.2f}", style=theme.NORTON_WHITE),
            Text(f"{c.market_cap:,.0f}", style=theme.NORTON_GREY),
        ]))
    return cols, rows


def _market_detail(gw, sel_key) -> Text:
    from ui.panels import builders as mb
    cid = int(sel_key) if sel_key is not None else None
    return mb.build_company(gw.market, cid)


# ================================================================== COMMS
_COMMS_FEEDS = ["Faction News", "Market Wire", "War Profiteering"]


def _comms_list(gw) -> tuple[Columns, Rows]:
    return ["FEED"], [(f, [Text(f, style=theme.NORTON_WHITE)]) for f in _COMMS_FEEDS]


def _comms_detail(gw, sel_key) -> Text:
    feed = sel_key or "Faction News"
    t = Text()
    if feed == "Faction News":
        _head(t, "FACTION RELAY")
        if not gw.events:
            t.append("  the void is quiet\n", style=theme.NORTON_GREY)
        for day, kind, payload in gw.events[-20:][::-1]:
            t.append(f"  D{day:<5} ", style=theme.NORTON_CYAN)
            t.append(f"{kind}", style=theme.NORTON_YELLOW)
            extra = ", ".join(f"{k}={v}" for k, v in payload.items())
            if extra:
                t.append(f"  {extra}", style=theme.NORTON_GREY)
            t.append("\n")
    elif feed == "Market Wire":
        from ui.panels import builders as mb
        return mb.build_news(gw.market)
    else:  # War Profiteering
        from game import grey
        _head(t, "WAR PROFITEERING (grey)")
        opps = grey.war_profiteering_opportunities(gw)
        if not opps:
            t.append("  no active wars — no demand spikes\n",
                     style=theme.NORTON_GREY)
        for o in opps:
            t.append(f"  {o['loser_name']} vs {o['winner_name']}\n",
                     style=f"bold {theme.NORTON_RED}")
            _kv(t, "  loser buys", ", ".join(o["loser_buys"]))
            _kv(t, "  winner buys", ", ".join(o["winner_buys"]))
            _kv(t, "  premium", f"x{o['premium']:.2f}", theme.NORTON_YELLOW)
    return t


# ================================================================== JOBS
def _jobs_index(gw):
    """Return an ordered dict job_id(str) -> (contract, tag)."""
    p = gw.pilot
    out: "OrderedDict[str, tuple]" = OrderedDict()
    if p is None:
        return out
    for c in p.active_contracts:
        out[str(c.id)] = (c, "ACTIVE")
    for c in gw.contact_offers:
        out.setdefault(str(c.id), (c, "CONTACT"))
    for c in gw.jobs.get(p.current_station_id, []):
        out.setdefault(str(c.id), (c, "BOARD"))
    return out


def _jobs_list(gw) -> tuple[Columns, Rows]:
    cols = ["JOB", "TYPE", "PAYOUT", "SRC"]
    rows: Rows = []
    for key, (c, tag) in _jobs_index(gw).items():
        tag_style = (theme.NORTON_YELLOW if tag == "ACTIVE" else
                     theme.NORTON_GREEN if tag == "CONTACT" else theme.NORTON_GREY)
        rows.append((key, [
            Text(f"JOB-{c.id:04d}", style=theme.NORTON_WHITE),
            Text(c.jtype.value.replace("_", " ")[:10], style=theme.NORTON_CYAN),
            Text(f"{c.payout:,.0f}", style=theme.NORTON_WHITE),
            Text(tag[:4], style=tag_style),
        ]))
    return cols, rows


def _jobs_detail(gw, sel_key) -> Text:
    p = gw.pilot
    if p is None:
        return _no_pilot()
    idx = _jobs_index(gw)
    if sel_key is None or sel_key not in idx:
        t = Text()
        _head(t, "JOBS")
        t.append("  select a contract from the board\n", style=theme.NORTON_GREY)
        return t
    c, tag = idx[sel_key]
    t = Text(c.display(gw), style=theme.NORTON_WHITE)
    t.append("\n\n")
    if tag == "ACTIVE":
        t.append("  ✓ in your manifest — deliver to complete\n",
                 style=theme.NORTON_YELLOW)
    else:
        from game import jobs as jobs_mod
        from game import certificates as certs
        notes: list[tuple[str, str]] = []
        if p.current_station_id != c.origin_station_id:
            notes.append(("must be docked at origin to accept", theme.NORTON_RED))
        if c.source == "board" and \
                p.get_rep(c.employer_faction_id) < gw.cfg.faction.rep_neutral:
            notes.append(("rep too low for this faction's board", theme.NORTON_RED))
        req = certs.job_cert_requirement(gw, c)
        if req is not None and not certs.has_certificate(p, req):
            notes.append((f"requires {certs.CERT_DEFS[req].title}", theme.NORTON_RED))
        if c.jtype == jobs_mod.JobType.SMUGGLING and p.ship.tier("smuggling_bay") <= 0:
            notes.append(("needs a smuggling bay", theme.NORTON_RED))
        if c.is_cargo and p.ship.cargo_free(gw.cfg.ship) < c.cargo_units:
            notes.append(("not enough cargo space", theme.NORTON_RED))
        if notes:
            for msg, style in notes:
                t.append(f"  ✗ {msg}\n", style=style)
        else:
            t.append("  [A] accept contract\n", style=theme.NORTON_GREEN)
    return t


# ================================================================== MANIFEST
def _manifest_list(gw) -> tuple[Columns, Rows]:
    cols = ["GOOD", "UNITS", "VALUE"]
    p = gw.pilot
    if p is None:
        return cols, _empty_rows()
    rows: Rows = []
    for i, lot in enumerate(p.ship.cargo):
        style = theme.NORTON_RED if lot.contraband else theme.NORTON_WHITE
        rows.append((str(i), [
            Text(lot.good[:14], style=style),
            Text(f"{lot.units:g}", style=theme.NORTON_CYAN),
            Text(f"{lot.value:,.0f}", style=theme.NORTON_GREY),
        ]))
    return cols, rows


def _manifest_detail(gw, sel_key) -> Text:
    p = gw.pilot
    if p is None:
        return _no_pilot()
    s = p.ship
    t = Text()
    _head(t, "CARGO HOLD")
    _kv(t, "Used", f"{s.cargo_used():.0f} / {s.cargo_capacity(gw.cfg.ship):.0f} t")
    _kv(t, "Total value", f"{s.cargo_value():,.0f} cr")
    if s.has_contraband():
        _kv(t, "Contraband", f"{s.contraband_value():,.0f} cr", theme.NORTON_RED)
    t.append("\n")
    if not s.cargo:
        t.append("  hold is empty\n", style=theme.NORTON_GREY)
        return t
    if sel_key is None or int(sel_key) >= len(s.cargo):
        t.append("  select a lot for detail\n", style=theme.NORTON_GREY)
        return t
    lot = s.cargo[int(sel_key)]
    _head(t, "LOT")
    _kv(t, "Good", lot.good, theme.NORTON_RED if lot.contraband else theme.NORTON_WHITE)
    _kv(t, "Units", f"{lot.units:g} t")
    _kv(t, "Unit cost", f"{lot.unit_cost:,.2f} cr")
    _kv(t, "Lot value", f"{lot.value:,.0f} cr")
    _kv(t, "Contraband", "YES" if lot.contraband else "no",
        theme.NORTON_RED if lot.contraband else theme.NORTON_GREEN)
    if lot.contract_id is not None:
        _kv(t, "Contract", f"JOB-{lot.contract_id:04d}", theme.NORTON_YELLOW)
    return t


# ================================================================== INTEL
def _intel_list(gw) -> tuple[Columns, Rows]:
    cols = ["FACTION", "DAY", "KIND"]
    p = gw.pilot
    if p is None:
        return cols, _empty_rows()
    rows: Rows = []
    for i, r in enumerate(getattr(p, "intel", [])):
        rows.append((str(i), [
            Text(r.faction_name[:14], style=theme.NORTON_WHITE),
            Text(str(r.acquired_day), style=theme.NORTON_CYAN),
            Text("legit" if r.legitimate else "hacked",
                 style=theme.NORTON_GREEN if r.legitimate else theme.NORTON_RED),
        ]))
    return cols, rows


def _intel_detail(gw, sel_key) -> Text:
    p = gw.pilot
    if p is None:
        return _no_pilot()
    from game import intelligence
    t = Text()
    _head(t, "INTEL NETWORK")
    _kv(t, "Scanner", f"tier {p.ship.tier('scanner')}")
    _kv(t, "Hack chance", f"{intelligence.hack_success_chance(gw, p):.0%}")
    _kv(t, "Flagged", "YES" if p.flagged_for_interdiction else "no",
        theme.NORTON_RED if p.flagged_for_interdiction else theme.NORTON_GREEN)
    here = gw.universe.stations[p.current_station_id]
    legit = intelligence.can_access_legitimately(gw, p, here)
    _kv(t, "Allied here", "yes" if legit else "no",
        theme.NORTON_GREEN if legit else theme.NORTON_GREY)
    t.append("\n")
    cache = getattr(p, "intel", [])
    if not cache:
        t.append("  no intel cached — access or hack a network\n",
                 style=theme.NORTON_GREY)
        return t
    if sel_key is None or int(sel_key) >= len(cache):
        t.append("  select a report\n", style=theme.NORTON_GREY)
        return t
    r = cache[int(sel_key)]
    _head(t, f"REPORT — {r.faction_name}")
    _kv(t, "Source", "legitimate" if r.legitimate else "hacked")
    _kv(t, "Acquired", f"day {r.acquired_day}  (TTL {r.ttl_days}d)")
    _kv(t, "Value", f"{intelligence.intel_value(gw, r):,.0f} cr", theme.NORTON_YELLOW)
    _kv(t, "Sold", "yes" if r.sold else "no")
    t.append("\n")
    for k, v in r.data.items():
        _kv(t, k.replace("_", " "), str(v))
    return t


# ================================================================== BANK
_BANK_SECTIONS = ["Loan Offers", "Active Loans", "Insurance", "Credit Score"]


def _bank_list(gw) -> tuple[Columns, Rows]:
    return _section_list(_BANK_SECTIONS)


def _bank_detail(gw, sel_key) -> Text:
    p = gw.pilot
    if p is None:
        return _no_pilot()
    from game import banking, insurance
    sec = sel_key or "Loan Offers"
    t = Text()
    here = gw.universe.stations[p.current_station_id]
    if sec == "Loan Offers":
        _head(t, "LENDER QUOTES")
        central, msg = banking.offer_rate(gw, p, banking.LenderTier.CENTRAL)
        _kv(t, "Central", f"{central:.2%}/yr" if central is not None else msg,
            theme.NORTON_GREEN if central is not None else theme.NORTON_RED)
        frate, fmsg = banking.offer_rate(gw, p, banking.LenderTier.FACTION,
                                         faction_id=here.faction_id)
        _kv(t, "Faction", f"{frate:.2%}/yr" if frate is not None else fmsg,
            theme.NORTON_GREEN if frate is not None else theme.NORTON_RED)
        brate, _ = banking.offer_rate(gw, p, banking.LenderTier.BLACK_MARKET)
        _kv(t, "Black market", f"~{brate:.2%}/yr" if brate is not None else "—",
            theme.NORTON_YELLOW)
    elif sec == "Active Loans":
        _head(t, "ACTIVE LOANS")
        live = [l for l in p.loans if not l.closed]
        if not live:
            t.append("  no debt — clean ledger\n", style=theme.NORTON_GREEN)
        for l in live:
            t.append(f"  Loan {l.id} [{l.tier.value}]  "
                     f"{l.balance:,.0f} cr @ {l.rate_yr:.2%}\n",
                     style=theme.NORTON_WHITE)
    elif sec == "Insurance":
        _head(t, "INSURANCE")
        for pt in (insurance.PolicyType.SHIP, insurance.PolicyType.CARGO,
                   insurance.PolicyType.LIFE):
            pol = insurance.get_policy(p, pt)
            q = insurance.quote(gw, p, pt)
            if pol is not None:
                _kv(t, pt.value, f"ACTIVE  premium {pol.premium:,.0f} cr",
                    theme.NORTON_GREEN)
            else:
                _kv(t, pt.value, f"quote {q:,.0f} cr", theme.NORTON_GREY)
        _kv(t, "Life cover", "YES" if insurance.has_life_insurance(p) else "NO",
            theme.NORTON_GREEN if insurance.has_life_insurance(p) else theme.NORTON_RED)
    else:  # Credit Score
        _head(t, "CREDIT")
        _kv(t, "Score", f"{p.credit_score:.0f} / 1000",
            theme.NORTON_GREEN if p.credit_score >= 600 else
            theme.NORTON_YELLOW if p.credit_score >= 400 else theme.NORTON_RED)
        _kv(t, "Total debt", f"{banking.total_debt(p):,.0f} cr")
        if p.bounties:
            _kv(t, "Bounties", str(len(p.bounties)), theme.NORTON_RED)
    return t


# ================================================================== STATUS
_STATUS_SECTIONS = ["Reputation", "Certificates", "Statistics"]


def _status_list(gw) -> tuple[Columns, Rows]:
    return _section_list(_STATUS_SECTIONS)


def _status_detail(gw, sel_key) -> Text:
    p = gw.pilot
    if p is None:
        return _no_pilot()
    from game import reputation
    sec = sel_key or "Reputation"
    t = Text()
    if sec == "Reputation":
        _head(t, "FACTION STANDING")
        for fid, f in sorted(gw.universe.factions.items()):
            tier = reputation.tier(gw, p, fid)
            rep = p.get_rep(fid)
            t.append(f"  {f.name[:18]:<18} ", style=theme.NORTON_WHITE)
            t.append(f"{rep:>+7.0f} ", style=theme.NORTON_GREY)
            t.append(f"{tier.name}\n", style=_TIER_STYLE[tier])
    elif sec == "Certificates":
        from game import certificates as certs
        _head(t, "LICENCE BOOK")
        if not p.certificates:
            t.append("  no certificates\n", style=theme.NORTON_GREY)
        for c in p.certificates:
            style = theme.NORTON_RED if c.forged else theme.NORTON_GREEN
            _kv(t, certs.CERT_DEFS[c.ctype].title,
                "forged" if c.forged else c.quality, style)
    else:  # Statistics
        _head(t, "STATISTICS")
        s = p.stats
        _kv(t, "Days survived", str(s["days_survived"]))
        _kv(t, "Jobs completed", str(s["jobs_completed"]))
        _kv(t, "Credits earned", f"{s['credits_earned']:,.0f} cr")
        _kv(t, "Distance", f"{s['distance_ticks']} ticks")
        _kv(t, "Hazards survived", str(s["hazards_survived"]))
        _kv(t, "Stations seen", str(s["stations_visited"]))
        t.append("\n")
        _kv(t, "Net worth", f"{net_worth(gw, p):,.0f} cr", theme.NORTON_YELLOW)
    return t


# ================================================================== MENU
_MENU_ITEMS = ["Resume", "World Info", "Quit"]


def _menu_list(gw) -> tuple[Columns, Rows]:
    return ["MENU"], [(m, [Text(m, style=theme.NORTON_WHITE)]) for m in _MENU_ITEMS]


def _menu_detail(gw, sel_key) -> Text:
    item = sel_key or "Resume"
    t = Text()
    if item == "Resume":
        _head(t, "RESUME")
        t.append("  press a switch key to return to any app:\n\n",
                 style=theme.NORTON_GREY)
        for app in APPS.values():
            t.append(f"  {app.key.upper()}", style=f"bold {theme.NORTON_YELLOW}")
            t.append(f" {app.title}\n", style=theme.NORTON_WHITE)
        t.append("\n  [Space] pause / resume the clock\n", style=theme.NORTON_GREEN)
    elif item == "World Info":
        _head(t, "WORLD")
        _kv(t, "Seed", str(gw.universe.seed))
        _kv(t, "Factions", str(len(gw.universe.factions)))
        _kv(t, "Stations", str(len(gw.universe.stations)))
        cal = gw.market.clock.calendar
        _kv(t, "Calendar", f"day {cal.day}  Q{cal.quarter} Y{cal.year}")
        wars = sum(1 for f in gw.universe.factions.values() if f.at_war) // 2
        _kv(t, "Active wars", str(wars), theme.NORTON_RED if wars else theme.NORTON_GREEN)
    else:  # Quit
        _head(t, "QUIT")
        t.append("  [Q] abandon this pilot and close the OS.\n",
                 style=theme.NORTON_RED)
        t.append("  (permadeath + world reset arrive in VL-M9)\n",
                 style=theme.NORTON_GREY)
    return t


# ================================================================== registry
APPS: "OrderedDict[str, AppDef]" = OrderedDict()


def _register(app_id, key, short, title, legend, list_title, list_fn, detail_fn):
    APPS[app_id] = AppDef(app_id, key, short, title, legend, list_title,
                          list_fn, detail_fn)


_register("navcomp", "n", " Navcomp", "NAVCOMP", "[T] engage drive",
          "DESTINATIONS", _navcomp_list, _navcomp_detail)
_register("ledger", "l", " Ledger", "LEDGER", "balance sheet",
          "SECTIONS", _ledger_list, _ledger_detail)
_register("market", "m", " Market", "MARKET", "live exchange",
          "COMPANIES", _market_list, _market_detail)
_register("comms", "c", " Comms", "COMMS", "relay feeds",
          "FEEDS", _comms_list, _comms_detail)
_register("jobs", "j", " Jobs", "JOBS", "[A] accept",
          "CONTRACTS", _jobs_list, _jobs_detail)
_register("manifest", "g", " Manifest", "MANIFEST", "cargo hold",
          "LOTS", _manifest_list, _manifest_detail)
_register("intel", "i", " Intel", "INTEL", "faction networks",
          "REPORTS", _intel_list, _intel_detail)
_register("bank", "b", " Bank", "BANK", "loans + insurance",
          "SECTIONS", _bank_list, _bank_detail)
_register("status", "s", " Status", "STATUS", "rep + licences",
          "SECTIONS", _status_list, _status_detail)
_register("menu", "k", " Menu", "MENU", "[Q] quit",
          "MENU", _menu_list, _menu_detail)

# key -> app_id for the OS switch router
APP_BY_KEY: dict[str, str] = {app.key: aid for aid, app in APPS.items()}
