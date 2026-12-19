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
URL_RUN_CHECKS = "paretosecurity://runChecks"
# The only key that may ever be written or deleted: ParetoCheck-<lowercase uuid>-Enabled
ENABLED_KEY_RE = re.compile(
    r"^ParetoCheck-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-Enabled$")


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
        if len(rest) == 5 and rest[0] == "write" and rest[1] == DOMAIN and ENABLED_KEY_RE.match(rest[2]):
            return rest[3] == "-bool" and rest[4] in ("true", "false")
        if len(rest) == 3 and rest[0] == "delete" and rest[1] == DOMAIN:
            return bool(ENABLED_KEY_RE.match(rest[2]))
        return False
    if prog == "open":
        return rest in ([URL_RUN_CHECKS], ["-a", APP_PROCESS])
    if prog == "pgrep":
        return rest == ["-x", APP_PROCESS]
    if prog == "pkill":                      # default signal (SIGTERM) only: no signal option is allowed
        return rest == ["-x", APP_PROCESS]
    if prog == "npm":
        return rest == ["--version"]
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


def run(argv, timeout: float = 15, env=None) -> Proc:
    check_argv(argv)
    try:
        r = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout, env=env, shell=False)
        return Proc(r.returncode, r.stdout, r.stderr)
    except FileNotFoundError:
        return Proc(127, "", f"not found: {argv[0]}")
    except subprocess.TimeoutExpired:
        return Proc(124, "", f"timeout after {timeout}s: {argv[0]}")
