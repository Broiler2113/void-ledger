"""Helper for the sim↔ui decoupling guard.

The invariant — `sim/` never imports anything under `ui/` — must hold in a
CLEAN interpreter. Checking `sys.modules` in-process is fragile: once any test
in the session imports `ui` (e.g. the TUI tests), it stays resident and a
naive in-process check reports a false violation. So we assert it where it
actually matters: a fresh `python` that imports only the sim, ticks it, and
reports whether any `ui.*` module got pulled in.
"""
import subprocess
import sys
import os

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))


def assert_sim_headless_imports_no_ui(steps: int) -> None:
    code = (
        "import sys\n"
        "from config import Config\n"
        "from sim.model import Market\n"
        "m = Market(Config())\n"
        f"[m.step() for _ in range({steps})]\n"
        "ui = sorted(k for k in sys.modules if k == 'ui' or k.startswith('ui.'))\n"
        "print(','.join(ui))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=_ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, f"headless sim crashed:\n{proc.stderr}"
    pulled = proc.stdout.strip()
    assert pulled == "", f"sim pulled in UI modules: {pulled}"
