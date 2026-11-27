"""The plan usage a provider last reported, kept across runs.

A one-shot run (`diwan -p`) that starts while the plan's window is already spent would
otherwise pay for five retries before failing. The windows only arrive with a response, so
the last seen ones are written to ~/.diwan/limits.json and checked before a one-shot starts.
Only a window whose status is `rejected` and whose reset is still ahead can block, so a
stale file stops mattering at the reset time.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from tarjuman import Limits, Window


def path() -> Path:
    return Path(os.environ.get("DIWAN_HOME", Path.home() / ".diwan")) / "limits.json"


def save(provider: str, limits: Limits) -> None:
    """Remember what this provider last reported. Never fails a turn."""
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    data[provider] = {"five_hour": _window(limits.five_hour),
                      "weekly": _window(limits.weekly), "saved": int(time.time())}
    try:
        path().parent.mkdir(parents=True, exist_ok=True)
        tmp = path().with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path())
    except OSError:
        pass


def saved(provider: str) -> Limits | None:
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
        row = data[provider]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    five, week = _window_of(row.get("five_hour")), _window_of(row.get("weekly"))
    return Limits(five, week) if five or week else None


def blocked(provider: str, now: float | None = None) -> str | None:
    """One sentence when a spent window would refuse the next call, else None."""
    limits = saved(provider)
    if limits is None:
        return None
    now = time.time() if now is None else now
    spent = []
    for label, window in (("5h", limits.five_hour), ("7d", limits.weekly)):
        if (window and window.status == "rejected" and window.reset
                and window.reset > now):
            when = time.strftime("%a %H:%M", time.localtime(window.reset))
            spent.append(f"the {label} window is spent (resets {when})")
    if not spent:
        return None
    return "; ".join(spent) + " — wait for it, or use the TUI to watch for the reset"


def _window(w: Window | None) -> dict | None:
    return None if w is None else {"utilization": w.utilization, "reset": w.reset,
                                   "status": w.status}


def _window_of(row: object) -> Window | None:
    if not isinstance(row, dict):
        return None
    util, reset = row.get("utilization"), row.get("reset")
    return Window(float(util) if isinstance(util, (int, float)) else None,
                  int(reset) if isinstance(reset, (int, float)) else None,
                  row.get("status") if isinstance(row.get("status"), str) else None)
