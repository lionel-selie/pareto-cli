"""Control the Pareto Security app itself: status, start, quit, restart, menu, logs, update, and the
pages its buttons open.

Everything here goes through the app's own ways in: `open -a`, SIGTERM (as Quit does), and the
paretosecurity:// URL commands the app handles. No settings are written here.

Only `update` changes something lasting (it installs a newer app), so it has the same plan gate
as the settings changes. The others act like clicking the button in the app.
"""
from __future__ import annotations

import os
import time
from typing import Optional

from cli_anything.pareto_cli.core import appsettings
from cli_anything.pareto_cli.core import appwrite
from cli_anything.pareto_cli.core import defaults as dfl
from cli_anything.pareto_cli.core import paths
from cli_anything.pareto_cli.core.fixer import GateRefused, audit, canonical, iso, load_plan, sha256_bytes, _marker
from cli_anything.pareto_cli.utils import proc

START_TIMEOUT = 20.0
QUIT_TIMEOUT = 15.0
UPDATE_TIMEOUT = 300.0
UPDATE_KIND = "appupdate"

PAGES = dict(proc.OPEN_PAGES)          # name -> exact URL (also checked again by proc.run)
PAGE_HELP = {
    "docs": "Pareto Security documentation (menu > Documentation)",
    "support": "Contact support / report a bug (menu > Contact Support)",
    "checks": "List of all Pareto checks",
    "permissions-docs": "Help for the app's Permissions settings",
    "helper-docs": "Help for the System Checks Access helper (needs an admin prompt in the app)",
    "full-disk-access": "System Settings > Privacy & Security > Full Disk Access (check Authorize button)",
    "automation": "System Settings > Privacy & Security > Automation (Permissions > App Access)",
    "login-items": "System Settings > General > Login Items (Launch at login)",
}


def _sleep_clock(sleep, clock):
    return sleep or time.sleep, clock or time.time


def check_page(uuid: str) -> str:
    """The Learn more page of one check. No query string, so no details of this Mac are sent."""
    url = f"https://paretosecurity.com/check/{uuid}"
    if not proc.CHECK_PAGE_RE.match(url):
        raise ValueError(f"not a check uuid: {uuid}")
    return url


# ---------------------------------------------------------------- read

def status(now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    pids = appwrite.app_pids()
    try:
        plist = dfl.load_plist()
        err = None
    except dfl.DefaultsError as e:
        plist, err = {}, str(e)
    last = plist.get("lastCheck")
    return {
        "running": bool(pids), "pids": pids,
        "app_path": str(paths.APP_PATH), "installed": paths.APP_PATH.is_dir(),
        "version": dfl.app_version(),
        "last_check_ms": last, "last_check_iso": iso(last / 1000) if last else None,
        "snooze": appsettings.snooze_state(plist, now),
        "settings_error": err,
    }


# ---------------------------------------------------------------- start / quit / restart

def start(timeout: Optional[float] = None, sleep=None, clock=None) -> dict:
    sleep, clock = _sleep_clock(sleep, clock)
    timeout = START_TIMEOUT if timeout is None else timeout
    before = appwrite.app_pids()
    if before:
        return {"action": "start", "changed": False, "running": True, "pids": before, "message": "already running"}
    r = proc.run(["open", "-a", proc.APP_PROCESS], timeout=15)
    ok = appwrite.wait(lambda: bool(appwrite.app_pids()), timeout, sleep, clock)
    pids = appwrite.app_pids()
    res = {"action": "start", "changed": ok, "running": bool(pids), "pids": pids,
           "message": "started" if ok else f"did not start within {int(timeout)}s ({r.stderr.strip() or 'no process'})"}
    audit("app_start", **res)
    return res


def quit_app(timeout: Optional[float] = None, sleep=None, clock=None) -> dict:
    """SIGTERM, as the app's own Quit does. Never escalates to a force-kill."""
    sleep, clock = _sleep_clock(sleep, clock)
    timeout = QUIT_TIMEOUT if timeout is None else timeout
    before = appwrite.app_pids()
    if not before:
        return {"action": "quit", "changed": False, "running": False, "pids": [], "message": "not running"}
    proc.run(["pkill", "-x", proc.APP_PROCESS], timeout=10)
    ok = appwrite.wait(lambda: not appwrite.app_pids(), timeout, sleep, clock)
    pids = appwrite.app_pids()
    res = {"action": "quit", "changed": ok, "running": bool(pids), "pids": pids, "pids_before": before,
           "message": "quit" if ok else f"still running {int(timeout)}s after SIGTERM; no force-kill was tried"}
    audit("app_quit", **res)
    return res


def restart(sleep=None, clock=None) -> dict:
    q = quit_app(sleep=sleep, clock=clock)
    if q["running"]:
        return {"action": "restart", "ok": False, "quit": q, "start": None, "message": q["message"]}
    s = start(sleep=sleep, clock=clock)
    return {"action": "restart", "ok": s["running"], "quit": q, "start": s,
            "message": "restarted" if s["running"] else s["message"]}


# ---------------------------------------------------------------- URL commands and pages

def show_menu() -> dict:
    """Opens the menu bar menu (starts the app if needed)."""
    r = proc.run(["open", proc.URL_SHOW_MENU], timeout=15)
    return {"action": "menu", "ok": r.returncode == 0, "url": proc.URL_SHOW_MENU, "error": r.stderr.strip() or None}


def copy_logs() -> dict:
    """The app copies its own log lines to the clipboard and shows an alert (admin accounts only)."""
    r = proc.run(["open", proc.URL_COPY_LOGS], timeout=15)
    res = {"action": "logs", "ok": r.returncode == 0, "url": proc.URL_COPY_LOGS, "error": r.stderr.strip() or None}
    audit("app_logs", **res)
    return res


def open_page(name: str, uuid: Optional[str] = None) -> dict:
    if name == "check":
        if not uuid:
            raise ValueError("open check needs a check id")
        url = check_page(uuid)
        r = proc.run(["open", url], timeout=15)
    elif name in PAGES:
        url = PAGES[name]
        r = proc.run(["open", url], timeout=15)
    else:
        raise ValueError(f"unknown page '{name}'. Pages: {', '.join(list(PAGES) + ['check'])}")
    return {"action": "open", "page": name, "url": url, "ok": r.returncode == 0, "error": r.stderr.strip() or None}


# ---------------------------------------------------------------- update (gated)

def make_update_plan(now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    version = dfl.app_version()
    if not version:
        return {"ok": False, "plan": None, "reason": f"cannot read the app version at {paths.APP_PATH}"}
    body = {
        "schema": 1,
        "kind": UPDATE_KIND,
        "fixer": "pareto-app-update",
        "action": "update",
        "app_path": str(paths.APP_PATH),
        "old_value": version,
        "created_at": now,
        "created_iso": iso(now),
        "expires_at": now + paths.PLAN_TTL_SECONDS,
        "expires_iso": iso(now + paths.PLAN_TTL_SECONDS),
        "why": "Ask Pareto Security to check for a newer release and install it, like Check for updates in About.",
        "downside": ("The app downloads the newest release from GitHub, replaces itself and restarts, with no other "
                     "prompt. If beta-updates is on, that can be a pre-release. pareto-cli cannot undo an update."),
        "commands": [f"open {proc.URL_UPDATE}    # the app does the check, download and install itself"],
        "state": {"app_version": version},
        "apply_command": "pareto-cli app update --apply",
        "undo": "not possible with pareto-cli (install an older release by hand)",
    }
    return {"ok": True, "reason": "", "plan": {**body, "plan_id": sha256_bytes(canonical(body))}}


def check_update_gate(plan_arg: str, now: float) -> dict:
    if os.environ.get("PARETO_DEFAULTS_FILE"):
        raise GateRefused("PARETO_DEFAULTS_FILE is set: results come from a file, but apply would act on the real app. "
                          "Unset it to apply")
    plan = load_plan(plan_arg)
    pid = plan["plan_id"]
    if plan.get("kind") != UPDATE_KIND or plan.get("action") != "update":
        raise GateRefused(f"plan {pid[:12]} is not an app update plan")
    if plan.get("app_path") != str(paths.APP_PATH):
        raise GateRefused("plan app path does not match the installed app")
    if plan.get("commands") != [f"open {proc.URL_UPDATE}    # the app does the check, download and install itself"]:
        raise GateRefused("plan commands are not the update command")
    if _marker(pid, "applied").exists():
        raise GateRefused(f"plan {pid[:12]} was already applied; run the dry run again")
    if now > plan["expires_at"]:
        raise GateRefused(f"plan {pid[:12]} expired at {plan['expires_iso']} (30 minute limit); run the dry run again")
    if plan["created_at"] > now + 60:
        raise GateRefused("plan is dated in the future")
    cur = dfl.app_version()
    if cur != (plan.get("state") or {}).get("app_version"):
        raise GateRefused(f"the app version changed since the plan was made (planned {plan['state'].get('app_version')}, "
                          f"now {cur}); run the dry run again")
    return plan


def apply_update(plan_arg: str, now: Optional[float] = None, timeout: Optional[float] = None,
                 sleep=None, clock=None) -> dict:
    sleep, clock = _sleep_clock(sleep, clock)
    now = time.time() if now is None else now
    timeout = UPDATE_TIMEOUT if timeout is None else timeout
    try:
        plan = check_update_gate(plan_arg, now)
    except GateRefused as e:
        audit("apply_refused", action="app-update", plan_arg=plan_arg, reason=str(e))
        raise
    pid = plan["plan_id"]
    before = plan["state"]["app_version"]
    r = proc.run(["open", proc.URL_UPDATE], timeout=15)
    _marker(pid, "applied").write_text(iso(now) + "\n", encoding="utf-8")
    sent = r.returncode == 0
    changed = sent and appwrite.wait(lambda: dfl.app_version() not in (None, before), timeout, sleep, clock, poll=5.0)
    after = dfl.app_version()
    if changed:                           # the updater restarts the app; give it a moment
        appwrite.wait(lambda: bool(appwrite.app_pids()), START_TIMEOUT, sleep, clock)
    res = {"plan_id": pid, "action": "update", "sent": sent, "version_before": before, "version_after": after,
           "updated": bool(changed), "running": bool(appwrite.app_pids()),
           "message": (f"updated {before} -> {after}" if changed else
                       (f"could not send the update command: {r.stderr.strip()}" if not sent else
                        f"version still {after} after {int(timeout)}s: no newer release, a non-admin account, "
                        "or the download is still running"))}
    audit("app_update", **res)
    return res
