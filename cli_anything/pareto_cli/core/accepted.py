"""Accepted-risk list (<state dir>/accepted.json). Starts empty."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from cli_anything.pareto_cli.core import paths


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(data: dict) -> None:
    f = paths.accepted_file()
    paths.ensure(f.parent)
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, f)


def load() -> dict:
    """Return {uuid: {reason, added}}. A new install has an empty list; nothing is pre-accepted."""
    f = paths.accepted_file()
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("accepted", {})
    except json.JSONDecodeError:
        raise ValueError(f"{f} is not valid JSON; fix or move it")


def add(uuid: str, reason: str) -> None:
    if not reason or not reason.strip():
        raise ValueError("a reason is required")
    acc = load()
    acc[uuid] = {"reason": reason.strip(), "added": _now_iso()}
    _write({"version": 1, "accepted": acc})


def remove(uuid: str) -> bool:
    acc = load()
    if uuid not in acc:
        return False
    del acc[uuid]
    _write({"version": 1, "accepted": acc})
    return True
