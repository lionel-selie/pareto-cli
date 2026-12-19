"""Read Pareto Security results from its user defaults (read-only)."""
from __future__ import annotations

import os
import plistlib
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from cli_anything.pareto_cli.core import paths
from cli_anything.pareto_cli.utils import proc

KEY_RE = re.compile(r"^ParetoCheck-(.+)-(Passes|Details|TS|Enabled|DisabledReason)$")


@dataclass
class Result:
    uuid: str
    passes: Optional[bool] = None
    details: Optional[str] = None
    ts_ms: Optional[int] = None
    enabled: Optional[bool] = None  # None = key missing (treated as enabled)
    disabled_reason: Optional[str] = None

    @property
    def disabled(self) -> bool:
        return self.enabled is False


class DefaultsError(RuntimeError):
    pass


def load_plist() -> dict:
    """Plist of the Pareto domain. PARETO_DEFAULTS_FILE (a plist path) replaces
    the live read; used for tests and demos. It is read-only input."""
    override = os.environ.get("PARETO_DEFAULTS_FILE")
    if override:
        with open(override, "rb") as f:
            return plistlib.load(f)
    r = proc.run(["defaults", "export", paths.DEFAULTS_DOMAIN, "-"], timeout=15)
    if r.returncode != 0 or not r.stdout.strip():
        raise DefaultsError(f"cannot read defaults domain {paths.DEFAULTS_DOMAIN}: {r.stderr.strip() or 'empty'}")
    return plistlib.loads(r.stdout.encode("utf-8"))


def parse_plist(plist: dict):
    """Return (results: dict[uuid -> Result], last_check_ms or None)."""
    results: dict[str, Result] = {}
    for key, val in plist.items():
        m = KEY_RE.match(key)
        if not m:
            continue
        uuid, field = m.group(1).lower(), m.group(2)
        r = results.setdefault(uuid, Result(uuid))
        if field == "Passes":
            r.passes = bool(val)
        elif field == "Details":
            r.details = None if val is None else str(val)
        elif field == "TS":
            r.ts_ms = int(val)
        elif field == "Enabled":
            r.enabled = bool(val)
        elif field == "DisabledReason":
            r.disabled_reason = None if val is None else str(val)
    last = plist.get("lastCheck")
    return results, (int(last) if last is not None else None)


def read_results():
    return parse_plist(load_plist())


def app_version() -> Optional[str]:
    info = paths.APP_PATH / "Contents" / "Info.plist"
    try:
        with open(info, "rb") as f:
            return plistlib.load(f).get("CFBundleShortVersionString")
    except (OSError, plistlib.InvalidFileException):
        return None


def app_url_schemes() -> list:
    info = paths.APP_PATH / "Contents" / "Info.plist"
    try:
        with open(info, "rb") as f:
            data = plistlib.load(f)
    except (OSError, plistlib.InvalidFileException):
        return []
    out = []
    for t in data.get("CFBundleURLTypes", []):
        out.extend(t.get("CFBundleURLSchemes", []))
    return out


SETTLE_SECONDS = 3.0


def _newest_ts(results: dict) -> int:
    return max([r.ts_ms or 0 for r in results.values()] or [0])


def run_checks(timeout: float = 120, poll: float = 1.0, read=read_results, opener=None, sleep=None, clock=None,
               settle: float | None = None):
    """Trigger a Pareto re-check with its URL scheme and wait until lastCheck changes,
    then wait until result timestamps stop moving (checks finish one by one).

    Returns (ok, last_check_before, last_check_after, message).
    """
    sleep = sleep or time.sleep
    settle = SETTLE_SECONDS if settle is None else settle
    clock = clock or time.time
    _, before = read()
    opener = opener or (lambda: proc.run(["open", "paretosecurity://runChecks"], timeout=15))
    r = opener()
    if r is not None and getattr(r, "returncode", 0) != 0:
        return False, before, before, f"open failed: {getattr(r, 'stderr', '').strip()}"
    deadline = clock() + timeout
    while clock() < deadline:
        sleep(poll)
        res, now = read()
        if now != before:
            # settle: results are written one by one; wait for a quiet period
            newest = _newest_ts(res)
            quiet_since = clock()
            while clock() < deadline and clock() - quiet_since < settle:
                sleep(min(poll, settle))
                res, now = read()
                if _newest_ts(res) != newest:
                    newest, quiet_since = _newest_ts(res), clock()
            return True, before, now, "lastCheck changed; results settled"
    return False, before, before, f"timeout after {int(timeout)}s: lastCheck did not change"
