"""State locations. PARETO_HOME only relocates state; it never bypasses approval."""
from __future__ import annotations

import os
from pathlib import Path

APP_PATH = Path(os.environ.get("PARETO_APP_PATH", "/Applications/Pareto Security.app"))
DEFAULTS_DOMAIN = "niteo.co.Pareto"
CHECKS_URL = "https://paretosecurity.com/mac/checks"
PLAN_TTL_SECONDS = 30 * 60


def state_home() -> Path:
    """State directory.

    1. $PARETO_HOME when set.
    2. ~/.pareto-cli (default).
    3. ~/.hermes/pareto only when it exists and ~/.pareto-cli does not (older installs).
    """
    env = os.environ.get("PARETO_HOME")
    if env:
        return Path(env).expanduser()
    new = Path.home() / ".pareto-cli"
    old = Path.home() / ".hermes" / "pareto"
    if not new.exists() and old.is_dir():
        return old
    return new


def plans_dir() -> Path:
    return state_home() / "plans"


def backups_dir() -> Path:
    return state_home() / "backups"


def audit_log() -> Path:
    return state_home() / "audit.log"


def accepted_file() -> Path:
    return state_home() / "accepted.json"


def ensure(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path
