"""Write one allow-listed key in Pareto Security's settings (domain niteo.co.Pareto), safely.

Every settings write in pareto-cli (disable/enable, set, snooze, resume, trust) goes through perform():

  1. back up the whole domain to <state>/backups/
  2. quit the app with SIGTERM (only if it runs); if it does not quit, nothing is written
  3. write the key (or delete it, to put back "not set")
  4. open the app again, only if it was running before
  5. optionally ask the app to re-run its checks
  6. read the key back from the app's settings and compare

The app must be quit while a key is written: a running app can write its old value back.
Only keys that utils/proc.py allows can be written. Callers do the approval gate first.
"""
from __future__ import annotations

import json
import os
import plistlib
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from cli_anything.pareto_cli.core import defaults as dfl
from cli_anything.pareto_cli.core import paths
from cli_anything.pareto_cli.utils import proc

QUIT_TIMEOUT = 15.0
LAUNCH_TIMEOUT = 20.0


class WriteError(RuntimeError):
    """A step failed after the gate passed. The message says what state things are in."""


def app_pids() -> list:
    r = proc.run(["pgrep", "-x", proc.APP_PROCESS], timeout=5)
    if r.returncode != 0:
        return []
    return [int(x) for x in r.stdout.split() if x.isdigit()]


def wait(pred, timeout, sleep, clock, poll=0.5) -> bool:
    deadline = clock() + timeout
    while True:
        if pred():
            return True
        if clock() >= deadline:
            return False
        sleep(poll)


def stamp(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup(now: float) -> Path:
    """Copy of the whole domain, mode 0600. Raises WriteError (nothing changed) when it fails."""
    bdir = paths.ensure(paths.backups_dir())
    st = stamp(now)
    dest = bdir / f"{st}-{proc.DOMAIN}.plist"
    n = 1
    while dest.exists():
        dest = bdir / f"{st}-{n}-{proc.DOMAIN}.plist"
        n += 1
    r = proc.run(["defaults", "export", proc.DOMAIN, str(dest)], timeout=15)
    if r.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
        raise WriteError(f"backup failed ({r.stderr.strip() or 'no file'}); nothing was changed")
    try:
        plistlib.loads(dest.read_bytes())
    except Exception as e:  # noqa: BLE001
        raise WriteError(f"backup is not a valid plist ({e}); nothing was changed")
    os.chmod(dest, 0o600)
    return dest


# ---------------------------------------------------------------- values

def kind_of(key: str) -> str:
    """bool / int / list. Raises WriteError for a key pareto-cli may not write."""
    if not proc.writable_key(key):
        raise WriteError(f"refusing key {key!r}: not on the allow-list")
    if key == proc.SNOOZE_KEY:
        return "int"
    if key in proc.LIST_KEYS:
        return "list"
    return "bool"


def normalize(key: str, value):
    """The value as pareto-cli compares it. None means the key is not set."""
    if value is None:
        return None
    k = kind_of(key)
    if k == "bool":
        return bool(value)
    if k == "int":
        return int(value)
    return [str(x) for x in value]


def read_key(key: str, plist: Optional[dict] = None):
    plist = dfl.load_plist() if plist is None else plist
    return normalize(key, plist.get(key))


def fmt(value) -> str:
    if value is None:
        return "not set"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def write_argv(key: str, value) -> list:
    """argv for `defaults` that sets key to value (None: delete the key). For plans and pre-checks;
    _run_write() runs the same shapes with literal argv lists (tests scan for that)."""
    if value is None:
        return ["defaults", "delete", proc.DOMAIN, key]
    k = kind_of(key)
    if k == "bool":
        return ["defaults", "write", proc.DOMAIN, key, "-bool", "true" if value else "false"]
    if k == "int":
        return ["defaults", "write", proc.DOMAIN, key, "-int", str(int(value))]
    return ["defaults", "write", proc.DOMAIN, key, "-array", *[str(x) for x in value]]


def _run_write(key: str, value):
    if value is None:
        return proc.run(["defaults", "delete", proc.DOMAIN, key], timeout=15)
    k = kind_of(key)
    if k == "bool":
        return proc.run(["defaults", "write", proc.DOMAIN, key, "-bool", "true" if value else "false"], timeout=15)
    if k == "int":
        return proc.run(["defaults", "write", proc.DOMAIN, key, "-int", str(int(value))], timeout=15)
    return proc.run(["defaults", "write", proc.DOMAIN, key, "-array", *[str(x) for x in value]], timeout=15)


# ---------------------------------------------------------------- the work

def perform(key: str, target, now: float, run_checks: bool = True, check_timeout: float = 120,
            sleep: Optional[Callable] = None, clock: Optional[Callable] = None,
            quit_timeout: Optional[float] = None, launch_timeout: Optional[float] = None,
            extra: Optional[Callable[[dict, dict], dict]] = None) -> dict:
    """Backup, quit the app, write the key, relaunch, (re-check), read back.

    target: the new value; None deletes the key. Returns a result dict; ok=False means
    something did not work and `problems` says what. Raises WriteError when nothing was written.
    extra(plist_before, plist_after) can add fields to the result.
    """
    sleep = sleep or time.sleep
    clock = clock or time.time
    quit_timeout = QUIT_TIMEOUT if quit_timeout is None else quit_timeout
    launch_timeout = LAUNCH_TIMEOUT if launch_timeout is None else launch_timeout
    target = normalize(key, target)
    argv = write_argv(key, target)
    try:
        proc.check_argv(argv)                   # refuse before anything happens, not halfway
    except (proc.CommandRefused, proc.PrivilegeRefused, ValueError) as e:
        raise WriteError(f"refusing the write ({e}); nothing was changed")
    problems: list = []
    plist0 = dfl.load_plist()
    before = read_key(key, plist0)
    last_before = plist0.get("lastCheck")
    pids_before = app_pids()
    was_running = bool(pids_before)

    # (a) back up the whole domain
    bak = backup(now)

    # (b) quit the app (SIGTERM). Never escalate: if it does not quit, nothing is written.
    quit_ok = None
    if was_running:
        proc.run(["pkill", "-x", proc.APP_PROCESS], timeout=10)
        quit_ok = wait(lambda: not app_pids(), quit_timeout, sleep, clock)
        if not quit_ok:
            raise WriteError(f"Pareto Security did not quit within {int(quit_timeout)}s after SIGTERM. "
                             f"Nothing was written (backup: {bak}). The app is still running; no force-kill was tried")

    wrote = False
    relaunched = None
    pids_after: list = []
    checks = {"ran": False}
    try:
        # (c) write
        r = _run_write(key, target)
        after_write = read_key(key)
        wrote = (after_write == target)
        if not wrote:
            problems.append(f"write did not take effect: key is {fmt(after_write)}, wanted {fmt(target)}"
                            + (f" (defaults said: {r.stderr.strip()})" if r.returncode != 0 else ""))
    finally:
        # (d) relaunch only if it was running before, even when the write failed
        if was_running:
            r = proc.run(["open", "-a", proc.APP_PROCESS], timeout=15)
            relaunched = wait(lambda: bool(app_pids()), launch_timeout, sleep, clock)
            pids_after = app_pids()
            if relaunched:
                sleep(2.0)                       # let the app finish starting before a URL event
            if r.returncode != 0 or not relaunched:
                problems.append(f"Pareto Security did not start again ({r.stderr.strip() or 'no process'}). "
                                "Open it by hand")
    # (e) trigger a re-run and wait for lastCheck to change
    if wrote and was_running and relaunched and run_checks:
        ok, lb, la, msg = dfl.run_checks(timeout=check_timeout, sleep=sleep, clock=clock)
        checks = {"ran": True, "ok": ok, "last_check_before": lb, "last_check_after": la, "message": msg}
        if not ok:
            problems.append(f"re-check did not finish: {msg}")
    # (f) verify again from the app's own settings
    plist1 = dfl.load_plist()
    final = read_key(key, plist1)
    verified = (final == target)
    if wrote and not verified:
        problems.append(f"after relaunch the key is {fmt(final)}, wanted {fmt(target)}: "
                        "the app wrote its old value back")
    res = {
        "key": key, "domain": proc.DOMAIN, "before": before, "wanted": target, "after": final,
        "backup": str(bak), "app_was_running": was_running, "pids_before": pids_before,
        "quit_ok": quit_ok, "wrote": wrote, "relaunched": relaunched, "pids_after": pids_after,
        "checks": checks, "last_check_before_apply": last_before, "last_check_now": plist1.get("lastCheck"),
        "verified": verified, "ok": bool(wrote and verified and not problems), "problems": problems,
    }
    if extra:
        res.update(extra(plist0, plist1))
    return res
