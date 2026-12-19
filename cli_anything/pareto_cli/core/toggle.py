"""Turn a Pareto check off or on (key ParetoCheck-<uuid>-Enabled), through the same gate as `fix`.

Flow:  `disable|enable <id>`  ->  dry run, saves plans/<planid>.json
       `disable|enable <id> --apply --plan <planid>`  ->  gate, backup, quit app, write, relaunch, re-check, verify
       `undo <planid>`  ->  puts the old value back (or deletes the key if it was absent)

Only one defaults key shape can ever be written: ParetoCheck-<catalog uuid>-Enabled in niteo.co.Pareto.
The app must be quit while the key is written (a running app can write its old settings back).
Quit method: `pkill -x 'Pareto Security'` (SIGTERM only; never SIGKILL). See README.
"""
from __future__ import annotations

import json
import os
import plistlib
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from cli_anything.pareto_cli.core import catalog as cat
from cli_anything.pareto_cli.core import defaults as dfl
from cli_anything.pareto_cli.core import paths
from cli_anything.pareto_cli.core.fixer import (GateRefused, audit, canonical, iso, load_plan, save_plan,
                                                sha256_bytes, _marker)
from cli_anything.pareto_cli.utils import proc

ACTIONS = ("disable", "enable")
QUIT_TIMEOUT = 15.0
LAUNCH_TIMEOUT = 20.0
KIND = "toggle"


class ToggleError(RuntimeError):
    """A step failed after the gate passed. The message says what state things are in."""


def enabled_key(uuid: str) -> str:
    return f"ParetoCheck-{uuid}-Enabled"


def fmt_value(v) -> str:
    return "absent (counts as enabled)" if v is None else ("true" if v else "false")


def effective(v) -> bool:
    """A missing key means enabled."""
    return True if v is None else bool(v)


def read_enabled(uuid: str, plist: Optional[dict] = None):
    """Raw value of the key: True / False / None (absent)."""
    plist = dfl.load_plist() if plist is None else plist
    v = plist.get(enabled_key(uuid))
    return None if v is None else bool(v)


def app_pids() -> list:
    r = proc.run(["pgrep", "-x", proc.APP_PROCESS], timeout=5)
    if r.returncode != 0:
        return []
    return [int(x) for x in r.stdout.split() if x.isdigit()]


# ---------------------------------------------------------------- planning

def make_plan(action: str, uuid: str, title: str = "", now: Optional[float] = None,
              plist: Optional[dict] = None) -> dict:
    """Return {"ok", "reason", "plan"}. Writes nothing."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    now = time.time() if now is None else now
    if uuid not in cat.load_catalog():
        return {"ok": False, "plan": None,
                "reason": "this id is not a check in the catalog; pareto-cli only toggles known checks"}
    key = enabled_key(uuid)
    if not proc.ENABLED_KEY_RE.match(key):
        return {"ok": False, "plan": None, "reason": f"key {key!r} has an unexpected shape"}
    old = read_enabled(uuid, plist)
    new = (action == "enable")
    if effective(old) == new:
        word = "enabled" if new else "disabled"
        return {"ok": False, "plan": None, "old_value": old,
                "reason": f"nothing to change: this check is already {word} (key {key} is {fmt_value(old)})"}
    if action == "disable":
        why = "Stop Pareto Security from running and flagging this check."
        downside = ("The check stops running. If the setting gets worse later, Pareto will not warn you. "
                    "The old result stays in the app and is not refreshed.")
    else:
        why = "Make Pareto Security run and flag this check again."
        downside = "The check runs again at the next run and can show as failing."
    stamp_pat = str(paths.backups_dir() / "<UTC-timestamp>-niteo.co.Pareto.plist")
    value = "true" if new else "false"
    body = {
        "schema": 1,
        "kind": KIND,
        "fixer": "pareto-enabled-toggle",
        "action": action,
        "check_uuid": uuid,
        "check_title": title,
        "domain": proc.DOMAIN,
        "key": key,
        "old_value": old,
        "new_value": new,
        "created_at": now,
        "created_iso": iso(now),
        "expires_at": now + paths.PLAN_TTL_SECONDS,
        "expires_iso": iso(now + paths.PLAN_TTL_SECONDS),
        "why": why,
        "downside": downside,
        "commands": [
            f"defaults export {proc.DOMAIN} {stamp_pat}",
            f"pkill -x '{proc.APP_PROCESS}'    # SIGTERM; only if the app is running",
            f"defaults write {proc.DOMAIN} {key} -bool {value}",
            f"open -a '{proc.APP_PROCESS}'    # only if it was running before",
            f"open {proc.URL_RUN_CHECKS}",
        ],
        "backups": [{"path": f"defaults domain {proc.DOMAIN}", "dest_pattern": stamp_pat}],
        "state": {"domain": proc.DOMAIN, "key": key, "enabled": old},
        "undo": "pareto-cli undo <planid>",
    }
    plan_id = sha256_bytes(canonical(body))
    return {"ok": True, "reason": "", "plan": {**body, "plan_id": plan_id}}


# ---------------------------------------------------------------- the gate

def validate_plan_fields(plan: dict, action: str, uuid: str) -> None:
    """The plan file is only a claim. Rebuild every field that matters and compare."""
    if plan.get("kind") != KIND:
        raise GateRefused(f"plan {plan['plan_id'][:12]} is not a {action} plan")
    if plan.get("action") != action:
        raise GateRefused(f"plan {plan['plan_id'][:12]} is a '{plan.get('action')}' plan, not '{action}'")
    if plan["check_uuid"] != uuid:
        raise GateRefused(f"plan {plan['plan_id'][:12]} is for check {plan['check_uuid']}, not {uuid}")
    if uuid not in cat.load_catalog():
        raise GateRefused(f"check {uuid} is not in the catalog")
    if plan.get("domain") != proc.DOMAIN:
        raise GateRefused(f"plan domain {plan.get('domain')!r} is not allowed (only {proc.DOMAIN})")
    want_key = enabled_key(uuid)
    if plan.get("key") != want_key or not proc.ENABLED_KEY_RE.match(str(plan.get("key"))):
        raise GateRefused(f"plan key {plan.get('key')!r} is not allowed (only {want_key})")
    st = plan.get("state") or {}
    if st.get("domain") != proc.DOMAIN or st.get("key") != want_key:
        raise GateRefused("plan state does not match the allowed domain and key")
    want_new = (action == "enable")
    if plan.get("new_value") is not want_new:
        raise GateRefused(f"plan new value {plan.get('new_value')!r} does not match '{action}'")
    if plan.get("old_value") not in (None, True, False) or plan.get("old_value") != st.get("enabled"):
        raise GateRefused("plan old value is not valid")
    if effective(plan["old_value"]) == want_new:
        raise GateRefused("plan changes nothing")


def check_gate(action: str, uuid: str, plan_arg: str, now: float, plist: Optional[dict] = None) -> dict:
    """Raise GateRefused unless this plan may run now. Returns the plan."""
    if os.environ.get("PARETO_DEFAULTS_FILE"):
        raise GateRefused("PARETO_DEFAULTS_FILE is set: results come from a file, but apply would change the real "
                          "app settings. Unset it to apply")
    plan = load_plan(plan_arg)
    pid = plan["plan_id"]
    validate_plan_fields(plan, action, uuid)
    if _marker(pid, "applied").exists():
        raise GateRefused(f"plan {pid[:12]} was already applied (use undo, then make a new plan)")
    if now > plan["expires_at"]:
        raise GateRefused(f"plan {pid[:12]} expired at {plan['expires_iso']} (30 minute limit); run the dry run again")
    if plan["created_at"] > now + 60:
        raise GateRefused("plan is dated in the future")
    try:
        current = read_enabled(uuid, plist)
    except dfl.DefaultsError as e:
        raise GateRefused(f"cannot read the current setting: {e}")
    if current != plan["state"]["enabled"]:
        raise GateRefused("system state changed since the plan was made "
                          f"(planned {fmt_value(plan['state']['enabled'])}, now {fmt_value(current)}); "
                          "run the dry run again")
    return plan


# ---------------------------------------------------------------- the work

def _wait(pred, timeout, sleep, clock, poll=0.5) -> bool:
    deadline = clock() + timeout
    while True:
        if pred():
            return True
        if clock() >= deadline:
            return False
        sleep(poll)


def _stamp(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _backup(now: float) -> Path:
    bdir = paths.ensure(paths.backups_dir())
    stamp = _stamp(now)
    backup = bdir / f"{stamp}-{proc.DOMAIN}.plist"
    n = 1
    while backup.exists():
        backup = bdir / f"{stamp}-{n}-{proc.DOMAIN}.plist"
        n += 1
    r = proc.run(["defaults", "export", proc.DOMAIN, str(backup)], timeout=15)
    if r.returncode != 0 or not backup.is_file() or backup.stat().st_size == 0:
        raise ToggleError(f"backup failed ({r.stderr.strip() or 'no file'}); nothing was changed")
    try:
        plistlib.loads(backup.read_bytes())
    except Exception as e:  # noqa: BLE001
        raise ToggleError(f"backup is not a valid plist ({e}); nothing was changed")
    os.chmod(backup, 0o600)
    return backup


def _newest_check_ts(uuid: str, plist: dict):
    v = plist.get(f"ParetoCheck-{uuid}-TS")
    return None if v is None else int(v)


def perform(uuid: str, target, now: float, run_checks: bool = True, check_timeout: float = 120,
            sleep: Optional[Callable] = None, clock: Optional[Callable] = None) -> dict:
    """Backup, quit the app, write the key, relaunch, re-check, verify.

    target: True / False -> `defaults write ... -bool`; None -> `defaults delete` (key was absent).
    Returns a result dict. ok=False means something did not work; `problems` says what.
    """
    sleep = sleep or time.sleep
    clock = clock or time.time
    key = enabled_key(uuid)
    if not proc.ENABLED_KEY_RE.match(key) or uuid not in cat.load_catalog():
        raise ToggleError(f"refusing key {key!r}")
    problems: list = []
    plist0 = dfl.load_plist()
    before = read_enabled(uuid, plist0)
    last_before = plist0.get("lastCheck")
    ts_before = _newest_check_ts(uuid, plist0)
    pids_before = app_pids()
    was_running = bool(pids_before)

    # (a) backup the whole domain
    backup = _backup(now)

    # (b) quit the app (SIGTERM). Never escalate: if it does not quit, nothing is written.
    quit_ok = None
    if was_running:
        proc.run(["pkill", "-x", proc.APP_PROCESS], timeout=10)
        quit_ok = _wait(lambda: not app_pids(), QUIT_TIMEOUT, sleep, clock)
        if not quit_ok:
            raise ToggleError(f"Pareto Security did not quit within {int(QUIT_TIMEOUT)}s after SIGTERM. "
                              f"Nothing was written (backup: {backup}). The app is still running; no force-kill was tried")

    wrote = False
    relaunched = None
    pids_after: list = []
    checks = {"ran": False}
    try:
        # (c) write
        if target is None:
            r = proc.run(["defaults", "delete", proc.DOMAIN, key], timeout=15)
        else:
            r = proc.run(["defaults", "write", proc.DOMAIN, key, "-bool", "true" if target else "false"], timeout=15)
        after_write = read_enabled(uuid)
        wrote = (after_write == target)
        if not wrote:
            problems.append(f"write did not take effect: key is {fmt_value(after_write)}, wanted {fmt_value(target)}"
                            + (f" (defaults said: {r.stderr.strip()})" if r.returncode != 0 else ""))
    finally:
        # (d) relaunch only if it was running before, even when the write failed
        if was_running:
            r = proc.run(["open", "-a", proc.APP_PROCESS], timeout=15)
            relaunched = _wait(lambda: bool(app_pids()), LAUNCH_TIMEOUT, sleep, clock)
            pids_after = app_pids()
            if relaunched:
                sleep(2.0)                       # let the app finish starting before the URL event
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
    final = read_enabled(uuid, plist1)
    verified = (final == target)
    if wrote and not verified:
        problems.append(f"after relaunch the key is {fmt_value(final)}, wanted {fmt_value(target)}: "
                        "the app wrote its old value back")
    return {
        "key": key, "domain": proc.DOMAIN, "before": before, "wanted": target, "after": final,
        "backup": str(backup), "app_was_running": was_running, "pids_before": pids_before,
        "quit_ok": quit_ok, "wrote": wrote, "relaunched": relaunched, "pids_after": pids_after,
        "checks": checks, "last_check_before_apply": last_before, "last_check_now": plist1.get("lastCheck"),
        "check_ts_before": ts_before, "check_ts_after": _newest_check_ts(uuid, plist1),
        "check_passes_now": plist1.get(f"ParetoCheck-{uuid}-Passes"),
        "verified": verified, "ok": bool(wrote and verified and not problems), "problems": problems,
    }


def apply_plan(action: str, uuid: str, plan_arg: str, now: Optional[float] = None, run_checks: bool = True,
               check_timeout: float = 120, sleep=None, clock=None, plist: Optional[dict] = None) -> dict:
    """Raises GateRefused (audited) on gate failure. Returns the result of perform()."""
    now = time.time() if now is None else now
    try:
        plan = check_gate(action, uuid, plan_arg, now, plist)
    except GateRefused as e:
        audit("apply_refused", check=uuid, action=action, plan_arg=plan_arg, reason=str(e))
        raise
    pid = plan["plan_id"]
    try:
        res = perform(uuid, plan["new_value"], now, run_checks, check_timeout, sleep, clock)
    except ToggleError as e:
        audit("toggle_failed", plan_id=pid, check=uuid, action=action, reason=str(e))
        raise
    res = {"plan_id": pid, "action": action, "check_uuid": uuid, **res}
    if res["wrote"]:
        _marker(pid, "applied").write_text(json.dumps({**res, "applied_at": iso(now),
                                                       "old_value": plan["old_value"],
                                                       "new_value": plan["new_value"]}, indent=2) + "\n",
                                           encoding="utf-8")
    audit("toggle_apply", **res)
    return res


def undo_plan(plan_arg: str, now: Optional[float] = None, run_checks: bool = True, check_timeout: float = 120,
              sleep=None, clock=None, plist: Optional[dict] = None) -> dict:
    now = time.time() if now is None else now
    try:
        if os.environ.get("PARETO_DEFAULTS_FILE"):
            raise GateRefused("PARETO_DEFAULTS_FILE is set: undo would change the real app settings. Unset it")
        plan = load_plan(plan_arg)
        pid = plan["plan_id"]
        if plan.get("kind") != KIND:
            raise GateRefused(f"plan {pid[:12]} is not a toggle plan")
        uuid = plan["check_uuid"]
        validate_plan_fields(plan, plan["action"] if plan.get("action") in ACTIONS else "?", uuid)
        mk = _marker(pid, "applied")
        if not mk.exists():
            raise GateRefused(f"plan {pid[:12]} was never applied; nothing to undo")
        if _marker(pid, "undone").exists():
            raise GateRefused(f"plan {pid[:12]} was already undone")
        rec = json.loads(mk.read_text(encoding="utf-8"))
        if rec.get("key") != plan["key"] or rec.get("old_value") != plan["old_value"]:
            raise GateRefused("applied record does not match the plan; not undoing")
        current = read_enabled(uuid, plist)
        if current != plan["new_value"]:
            raise GateRefused(f"{plan['key']} is now {fmt_value(current)}, not {fmt_value(plan['new_value'])} as "
                              f"set by the plan; it changed after apply. Backup: {rec.get('backup')}")
    except GateRefused as e:
        audit("undo_refused", plan_arg=plan_arg, reason=str(e))
        raise
    try:
        res = perform(uuid, plan["old_value"], now, run_checks, check_timeout, sleep, clock)
    except ToggleError as e:
        audit("toggle_failed", plan_id=pid, check=uuid, action="undo", reason=str(e))
        raise
    res = {"plan_id": pid, "action": "undo", "check_uuid": uuid, **res, "restored_ok": res["verified"]}
    if res["wrote"]:
        _marker(pid, "undone").write_text(json.dumps({**res, "undone_at": iso(now)}, indent=2) + "\n", encoding="utf-8")
    audit("toggle_undo", **res)
    return res
