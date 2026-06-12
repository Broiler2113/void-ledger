"""VOID LEDGER VL-M8 — the full terminal OS (persistent shell + ten apps).

Two layers, mirroring tests/test_ui.py:

  * **pure builders** — every app's `list_fn` / `detail_fn` and the shell
    formatters render non-empty over a fresh `GameWorld`, with no terminal;
  * **app harness** — the real `VoidOSApp` boots, switches between every app by
    its letter key without blanking the shell, toggles clock speed, advances
    time on the frame timer, and routes the travel / accept-job actions.
"""
import asyncio

from config import VOID_DEFAULT
from game.world import GameWorld
from ui.void import shell, builders
from ui.void.builders import APPS
from ui.void.os_app import VoidOSApp


def _gw(seed=0):
    cfg = VOID_DEFAULT
    cfg.seed = seed
    gw = GameWorld.new(cfg)
    gw.attach_pilot("Tester")
    return gw


# --------------------------------------------------------------- shell
def test_boot_text_and_bars_render():
    gw = _gw()
    assert str(shell.boot_text()).strip()
    assert str(shell.top_bar(gw, gw.pilot)).strip()
    # docked → no transit strip; footer always renders
    assert shell.status_strip(gw, gw.pilot) is None
    assert str(shell.footer_text("navcomp")).strip()


def test_top_bar_handles_no_pilot():
    gw = _gw()
    assert "no pilot" in str(shell.top_bar(gw, None))


def test_status_strip_shows_in_transit():
    gw = _gw()
    p = gw.pilot
    from game.travel import begin_travel
    dest = builders._navcomp_list(gw)[1][0][0]   # first reachable destination key
    ok, _ = begin_travel(gw, p, int(dest))
    assert ok
    strip = shell.status_strip(gw, p)
    assert strip is not None and "TRANSIT" in str(strip)


# --------------------------------------------------------------- builders
def test_every_app_list_and_detail_render():
    gw = _gw()
    for aid, app in APPS.items():
        cols, rows = app.list_fn(gw)
        assert cols, f"{aid} has no columns"
        # detail with no selection
        assert str(app.detail_fn(gw, None)) is not None
        # detail for the first row, if any
        if rows:
            key = rows[0][0]
            assert str(app.detail_fn(gw, key)).strip(), f"{aid} detail empty"


def test_app_registry_keys_unique_and_complete():
    keys = [app.key for app in APPS.values()]
    assert len(keys) == len(set(keys))            # no key collisions
    assert set(APPS) == {"navcomp", "ledger", "market", "comms", "jobs",
                         "manifest", "intel", "bank", "status", "menu"}


def test_net_worth_is_credits_plus_assets_minus_debt():
    gw = _gw()
    p = gw.pilot
    nw = builders.net_worth(gw, p)
    expected = p.credits + p.ship.purchase_value * p.ship.hull_frac() \
        + p.ship.cargo_value()
    assert abs(nw - expected) < 1e-6              # no debt on a fresh pilot


# --------------------------------------------------------------- app harness
def test_os_boots_and_switches_every_app():
    gw = _gw()

    async def scenario():
        app = VoidOSApp(gw)
        async with app.run_test() as pilot:
            await pilot.press("escape")           # any key dismisses the boot
            assert app.booted
            # boot overlay is gone; the persistent panes remain mounted
            from textual.css.query import NoMatches
            try:
                app.query_one("#boot")
                assert False, "boot overlay should be removed"
            except NoMatches:
                pass
            seen = []
            for app_def in APPS.values():
                await pilot.press(app_def.key)
                seen.append(app.app_id)
                # the shell chrome never blanks on a swap
                assert app.query_one("#topbar")
                assert app.query_one("#footer")
                assert str(shell.top_bar(gw, gw.pilot)).strip()
                assert str(shell.footer_text(app.app_id)).strip()
            return seen

    seen = asyncio.run(scenario())
    assert seen == list(APPS)


def test_os_advances_time_after_boot():
    gw = _gw()

    async def scenario():
        app = VoidOSApp(gw)
        async with app.run_test() as pilot:
            d0 = gw.market.clock.calendar.day
            await pilot.press("escape")           # boot → normal speed
            # the void clock is deliberately slow (seconds per tick), so drive
            # the frame metering directly instead of waiting wall-clock seconds
            app._accum = gw.market.clock.seconds_per_tick * 3
            app._on_frame()
            return d0, gw.market.clock.calendar.day

    d0, d1 = asyncio.run(scenario())
    assert d1 > d0


def test_os_speed_toggle_pauses_clock():
    gw = _gw()

    async def scenario():
        app = VoidOSApp(gw)
        async with app.run_test() as pilot:
            await pilot.press("escape")
            assert gw.market.clock.speed == "normal"
            await pilot.press("space")
            return gw.market.clock.speed

    assert asyncio.run(scenario()) == "paused"


def test_os_engage_drive_starts_a_voyage():
    gw = _gw()

    async def scenario():
        app = VoidOSApp(gw)
        async with app.run_test() as pilot:
            await pilot.press("escape")
            await pilot.press("space")            # pause so arrival can't race us
            await pilot.press("n")                # NAVCOMP
            await pilot.press("t")                # engage drive to selection
            return gw.pilot.in_transit, app.msg

    in_transit, msg = asyncio.run(scenario())
    assert in_transit and "underway" in msg


def test_os_accept_action_runs_in_jobs():
    gw = _gw()

    async def scenario():
        app = VoidOSApp(gw)
        async with app.run_test() as pilot:
            await pilot.press("escape")
            await pilot.press("space")            # pause the clock
            await pilot.press("j")                # JOBS
            await pilot.press("a")                # accept the selected contract
            return app.msg

    assert asyncio.run(scenario()).strip()        # the action reported something
