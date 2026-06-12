"""The persistent OS shell — top bar, status strip, footer, boot sequence
(VOID LEDGER §16.1-16.2).

The shell is *always* on screen: switching applications only ever swaps the
body content, never the bars. Everything here is a pure formatter over the
`GameWorld` / pilot — no mutation, no Textual imports — so it can be unit
tested without a terminal.
"""
from __future__ import annotations

from rich.text import Text

from ui import theme


# ------------------------------------------------------------------ boot
BOOT_LINES = [
    "VOID-BIOS v4.07  (c) Helios Microsystems",
    "POST .................................. OK",
    "  CPU      ... Helios HX-9 @ 3 cores",
    "  MEMORY   ... 640K base / 64M extended  OK",
    "  NAVCORE  ... route graph mounted",
    "  MARKET   ... exchange link established",
    "  COMMS    ... faction relay synchronised",
    "",
    "Loading VOID LEDGER OS ...",
    "  [##########] navcomp  ledger  market  comms  jobs",
    "  [##########] manifest intel   bank    status menu",
    "",
    "OS ready. Press any key to dock.",
]


def boot_text() -> Text:
    t = Text()
    for ln in BOOT_LINES:
        style = theme.NORTON_GREEN if "OK" in ln or "ready" in ln else theme.NORTON_CYAN
        if ln.startswith("VOID-BIOS"):
            style = f"bold {theme.NORTON_YELLOW}"
        t.append(f"  {ln}\n", style=style)
    return t


# ------------------------------------------------------------------ top bar
def _hull_style(frac: float) -> str:
    if frac >= 0.66:
        return theme.NORTON_GREEN
    if frac >= 0.33:
        return theme.NORTON_YELLOW
    return theme.NORTON_RED


def top_bar(gw, pilot) -> Text:
    """Station / IN TRANSIT · day · pilot · credits · hull% (§16.2)."""
    cal = gw.market.clock.calendar
    t = Text()
    if pilot is None:
        t.append("  VOID LEDGER OS — no pilot", style=f"bold {theme.NORTON_BLACK}")
        return t

    if pilot.in_transit and pilot.voyage is not None:
        dest = gw.universe.stations[pilot.voyage.destination].name
        where = f"IN TRANSIT → {dest}"
        where_style = theme.NORTON_RED
    elif not pilot.alive:
        where = "DECEASED"
        where_style = theme.NORTON_RED
    else:
        where = gw.universe.stations[pilot.current_station_id].name
        where_style = theme.NORTON_BLACK

    t.append("  ", style=theme.NORTON_BLACK)
    t.append(f"{where}", style=f"bold {where_style}")
    t.append(f"   day {cal.day:<5}", style=theme.NORTON_BLACK)
    t.append(f"   {pilot.name}", style=f"bold {theme.NORTON_BLACK}")
    t.append(f"   {pilot.credits:>12,.0f} cr", style=theme.NORTON_BLACK)
    hull = pilot.ship.hull_integrity
    t.append("   hull ", style=theme.NORTON_BLACK)
    t.append(f"{hull:>3.0f}%", style=f"bold {_hull_style(pilot.ship.hull_frac())}")
    return t


def status_strip(gw, pilot) -> Text | None:
    """Active travel countdown — shown only while in transit (§16.2)."""
    if pilot is None or not pilot.in_transit or pilot.voyage is None:
        return None
    v = pilot.voyage
    dest = gw.universe.stations[v.destination].name
    done = v.ticks_total - v.ticks_remaining
    bar_w = 24
    filled = int(round(bar_w * (done / v.ticks_total))) if v.ticks_total else bar_w
    bar = "█" * filled + "·" * (bar_w - filled)
    t = Text()
    t.append("  ◐ TRANSIT  ", style=f"bold {theme.NORTON_YELLOW}")
    t.append(f"[{bar}] ", style=theme.NORTON_CYAN)
    t.append(f"{v.ticks_remaining} ticks to {dest}", style=theme.NORTON_WHITE)
    return t


# ------------------------------------------------------------------ footer
def footer_text(active_app_id: str, app_legend: str = "") -> Text:
    """Bottom bar: the global app switcher plus the active app's contextual
    actions (§16.2 / §16.4)."""
    from ui.void.builders import APPS
    t = Text()
    for aid, app in APPS.items():
        on = (aid == active_app_id)
        key_style = f"bold {theme.NORTON_BLACK}" if not on else f"bold {theme.NORTON_RED}"
        name_style = theme.NORTON_BLACK if not on else f"bold {theme.NORTON_RED}"
        t.append(f"{app.key.upper()}", style=key_style)
        t.append(f"{app.short} ", style=name_style)
    if app_legend:
        t.append(f"· {app_legend}", style=theme.NORTON_BLUE)
    return t
