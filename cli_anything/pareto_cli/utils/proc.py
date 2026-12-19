"""The ONLY place that starts child processes.

Rules (enforced here and by tests):
  * never a shell (argv list only);
  * never sudo or any other privilege tool, however it is spelled or wrapped;
  * only the argv shapes on the allow-list below can run. Everything else is refused.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass

FORBIDDEN = {"sudo", "doas", "su", "pkexec", "osascript", "runas"}

DOMAIN = "niteo.co.Pareto"
APP_PROCESS = "Pareto Security"          # exact process and app name

# Commands the app itself accepts through its URL scheme (AppHandlers.swift in pareto-mac).
URL_RUN_CHECKS = "paretosecurity://runChecks"
URL_SHOW_MENU = "paretosecurity://showMenu"
URL_COPY_LOGS = "paretosecurity://logs"
URL_UPDATE = "paretosecurity://update"
APP_URLS = frozenset({URL_RUN_CHECKS, URL_SHOW_MENU, URL_COPY_LOGS, URL_UPDATE})

# Pages `pareto-cli open` can show. Exact strings only (plus one check page shape below).
OPEN_PAGES = {
    "docs": "https://paretosecurity.com/docs/mac",
    "support": "https://paretosecurity.com/report-bug",
    "checks": "https://paretosecurity.com/mac/checks",
    "permissions-docs": "https://paretosecurity.com/docs/mac/permissions",
    "helper-docs": "https://paretosecurity.com/docs/mac/privileged-helper-authorization",
    "full-disk-access": "x-apple.systempreferences:com.apple.preference.security?Privacy_FullDisk",
    "automation": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
    "login-items": "x-apple.systempreferences:com.apple.LoginItems-Settings.extension",
}
CHECK_PAGE_RE = re.compile(
    r"^https://paretosecurity\.com/check/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

# Keys that may be written or deleted. Nothing else in the domain (team, license, results) ever is.
# 1. ParetoCheck-<lowercase uuid>-Enabled (bool): a check on or off.
ENABLED_KEY_RE = re.compile(
    r"^ParetoCheck-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-Enabled$")
# 2. The switches in the app's General settings (bool).
PREF_BOOL_KEYS = frozenset({"checkForUpdatesRecentOnly", "hideWhenNoFailures", "alternativeColor",
                            "disableChecksEvents", "showBeta"})
# 3. Snooze end time in ms since 1970 (int); 0 = not snoozed.
SNOOZE_KEY = "snoozeTime"
SNOOZE_VALUE_RE = re.compile(r"^(0|[1-9][0-9]{0,15})$")
# 4. The trust lists of check settings (array of strings).
LIST_KEYS = frozenset({"ignoredFirewallApps", "ignoredSSHKeys", "ignoredUserAccounts"})
MAX_LIST_ITEMS = 500
MAX_ITEM_LEN = 1024
DELETABLE_KEYS = PREF_BOOL_KEYS | LIST_KEYS | {SNOOZE_KEY}


def list_item_ok(item) -> bool:
    """A trust-list item: printable text, not empty, no leading '-' (it would read as a defaults option)."""
    return (isinstance(item, str) and 0 < len(item) <= MAX_ITEM_LEN and not item.startswith("-")
            and item == item.strip() and not any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in item))


def writable_key(key) -> bool:
    return isinstance(key, str) and (bool(ENABLED_KEY_RE.match(key)) or key in DELETABLE_KEYS)


class PrivilegeRefused(RuntimeError):
    """Raised when code tries to start a privileged command."""


class CommandRefused(RuntimeError):
    """Raised when a command is not on the allow-list."""


@dataclass
class Proc:
    returncode: int
    stdout: str
    stderr: str


def _allowed(argv) -> bool:
    prog, rest = argv[0], list(argv[1:])
    if prog == "defaults":
        if len(rest) == 3 and rest[0] == "export" and rest[1] == DOMAIN:
            return rest[2] == "-" or (rest[2].startswith("/") and not rest[2].endswith("/"))
        if len(rest) >= 3 and rest[0] == "write" and rest[1] == DOMAIN:
            key, args = rest[2], rest[3:]
            if ENABLED_KEY_RE.match(key) or key in PREF_BOOL_KEYS:
                return len(args) == 2 and args[0] == "-bool" and args[1] in ("true", "false")
            if key == SNOOZE_KEY:
                return len(args) == 2 and args[0] == "-int" and bool(SNOOZE_VALUE_RE.match(args[1]))
            if key in LIST_KEYS:
                items = args[1:]
                return (args[:1] == ["-array"] and len(items) <= MAX_LIST_ITEMS
                        and all(list_item_ok(i) for i in items))
            return False
        if len(rest) == 3 and rest[0] == "delete" and rest[1] == DOMAIN:
            return writable_key(rest[2])
        return False
    if prog == "open":
        if rest == ["-a", APP_PROCESS]:
            return True
        if len(rest) != 1:
            return False
        return rest[0] in APP_URLS or rest[0] in OPEN_PAGES.values() or bool(CHECK_PAGE_RE.match(rest[0]))
    if prog == "pgrep":
        return rest == ["-x", APP_PROCESS]
    if prog == "pkill":                      # default signal (SIGTERM) only: no signal option is allowed
        return rest == ["-x", APP_PROCESS]
    if prog == "npm":
        return rest == ["--version"]
    if prog == "uv":                         # read only: the version, and `cache dir` to see uv load its config
        return rest in (["--version"], ["cache", "dir"])
    return False


def check_argv(argv):
    if not isinstance(argv, (list, tuple)) or not argv:
        raise ValueError("argv must be a non-empty list (no shell strings)")
    for a in argv:
        if not isinstance(a, str):
            raise ValueError("argv items must be str")
        if os.path.basename(a) in FORBIDDEN:
            raise PrivilegeRefused(f"refusing to run privileged command: {a!r}")
    if not _allowed(argv):
        raise CommandRefused(f"command is not on the allow-list: {list(argv)!r}")


def run(argv, timeout: float = 15, env=None, cwd=None) -> Proc:
    check_argv(argv)
    try:
        r = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd,
                           shell=False)
        return Proc(r.returncode, r.stdout, r.stderr)
    except FileNotFoundError:
        return Proc(127, "", f"not found: {argv[0]}")
    except subprocess.TimeoutExpired:
        return Proc(124, "", f"timeout after {timeout}s: {argv[0]}")
