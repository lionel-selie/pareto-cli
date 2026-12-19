"""Fix planning and the approval gate.

Flow:  `fix <id>`  ->  dry run, saves plans/<planid>.json
       `fix <id> --apply --plan <planid>`  ->  re-checks plan, backs up, writes, audits
       `undo <planid>`  ->  restores the backup

There is no auto-approve switch, no --yes, no environment variable that skips this.
Plans are only executed by the internal operations below (never by a shell, never sudo).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from cli_anything.pareto_cli.core import paths
from cli_anything.pareto_cli.utils import proc

MIN_AGE_DAYS = 2
MIN_AGE_MINUTES = MIN_AGE_DAYS * 24 * 60
NPM_MIN_VERSION = (11, 14, 0)
NPM_UUID = "61bf7ef7-a3ee-4d66-a859-49c3ebeb1e7f"
MIN_PLAN_PREFIX = 12

# uuid -> fixer name. Only fixers that are user-level, no sudo, safe and reversible.
AUTO_FIXERS = {NPM_UUID: "npmrc"}


class GateRefused(Exception):
    """The approval gate said no. Nothing was changed."""


# ---------------------------------------------------------------- helpers

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    try:
        return sha256_bytes(Path(p).read_bytes())
    except FileNotFoundError:
        return "absent"


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tilde(p: Path) -> str:
    h = str(Path.home())
    s = str(p)
    return "~" + s[len(h):] if s.startswith(h + "/") else s


def audit(event: str, **fields) -> None:
    f = paths.audit_log()
    paths.ensure(f.parent)
    rec = {"ts": iso(time.time()), "event": event, **fields}
    with open(f, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, sort_keys=True) + "\n")


def atomic_write(path: Path, data: bytes) -> None:
    """Write via temp file + rename, keeping the original mode."""
    path = Path(path)
    mode = path.stat().st_mode & 0o7777 if path.exists() else 0o600
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ---------------------------------------------------------------- npmrc analysis

def _key_value(line: str):
    s = line.strip()
    if not s or s[0] in "#;" or s.startswith("//"):
        return None
    sep = min([i for i in (s.find("="), s.find(":")) if i >= 0], default=-1)
    if sep < 0:
        return None
    key = s[:sep].strip().lower()
    val = s[sep + 1:].strip().strip("\"'")
    return key, val


def analyze_npmrc(text: str) -> dict:
    """Read only the keys this fixer cares about. Other lines (tokens!) are ignored."""
    out = {"min-release-age": None, "minimum-release-age": None, "save-exact": None, "min_line": None}
    for i, line in enumerate(text.splitlines()):
        kv = _key_value(line)
        if not kv:
            continue
        k, v = kv
        if k in ("min-release-age", "minimum-release-age", "save-exact"):
            out[k] = v
            if k == "min-release-age":
                out["min_line"] = i
    return out


def _int(v) -> int:
    try:
        return int(str(v))
    except (TypeError, ValueError):
        return 0


def npmrc_problems(text: str) -> list:
    """Same rules as Pareto's validateNpmrc (config part only)."""
    a = analyze_npmrc(text)
    probs = []
    if _int(a["min-release-age"]) < MIN_AGE_DAYS and _int(a["minimum-release-age"]) < MIN_AGE_MINUTES:
        probs.append("release age below 2 days")
    if a["save-exact"] is None:
        probs.append("save-exact not set")
    return probs


def parse_version(s: Optional[str]):
    if not s:
        return None
    m = re.search(r"v?(\d+)\.(\d+)(?:\.(\d+))?", s)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def detect_npm_version() -> Optional[str]:
    r = proc.run(["npm", "--version"], timeout=20)
    if r.returncode != 0:
        return None
    v = parse_version(r.stdout)
    return ".".join(map(str, v)) if v else None


# ---------------------------------------------------------------- planning

def build_ops(text: str, target: str) -> list:
    a = analyze_npmrc(text)
    ops = []
    if _int(a["min-release-age"]) < MIN_AGE_DAYS and _int(a["minimum-release-age"]) < MIN_AGE_MINUTES:
        line = f"min-release-age={MIN_AGE_DAYS}"
        if a["min-release-age"] is not None:
            ops.append({"op": "replace_line", "path": target, "key": "min-release-age", "line": line,
                        "old_value": a["min-release-age"]})
        else:
            ops.append({"op": "append_line", "path": target, "line": line})
    if a["save-exact"] is None:
        ops.append({"op": "append_line", "path": target, "line": "save-exact=false"})
    return ops


def apply_ops(text: str, ops: list) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for op in ops:
        if op["op"] == "append_line":
            lines.append(op["line"])
        elif op["op"] == "replace_line":
            for i, l in enumerate(lines):
                kv = _key_value(l)
                if kv and kv[0] == op["key"]:
                    lines[i] = op["line"]
                    break
            else:
                lines.append(op["line"])
        else:
            raise GateRefused(f"unknown op {op['op']!r}")
    return "\n".join(lines) + "\n"


def shell_equivalent(ops: list) -> list:
    """Display only. The tool does not run these; it runs the internal ops."""
    out = []
    for op in ops:
        p = tilde(Path(op["path"]))
        if op["op"] == "append_line":
            out.append(f"printf '%s\\n' '{op['line']}' >> {p}")
        else:
            out.append(f"# in {p}: replace the line starting 'min-release-age' (was {op.get('old_value')}) with {op['line']}")
    return out


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def plan_state(target: Path, npm_version: Optional[str]) -> dict:
    return {"files": {str(target): sha256_file(target)}, "npm_version": npm_version}


def make_plan(uuid: str, title: str, home: Optional[Path] = None, now: Optional[float] = None,
              npm_version_fn: Callable[[], Optional[str]] = detect_npm_version) -> dict:
    """Return {"ok": bool, "reason": str, "plan": dict|None, "notes": [..]}. Writes nothing."""
    home = Path(home) if home else Path.home()
    now = time.time() if now is None else now
    fixer = AUTO_FIXERS.get(uuid)
    if fixer != "npmrc":
        return {"ok": False, "reason": "no automatic fixer for this check", "plan": None}
    target = home / ".npmrc"
    if not target.is_file():
        return {"ok": False, "reason": "~/.npmrc does not exist; create it by hand (fixer never creates files)", "plan": None}
    text = target.read_text(encoding="utf-8", errors="replace")
    ops = build_ops(text, str(target))
    if not ops:
        return {"ok": False, "plan": None,
                "reason": "nothing to change: ~/.npmrc already has a release delay of 2+ days and a save-exact line. "
                          "The fail does not come from ~/.npmrc"}
    ver = npm_version_fn()
    v = parse_version(ver)
    if v is None:
        return {"ok": False, "plan": None, "reason": "npm version could not be determined; not safe to add min-release-age"}
    if v < NPM_MIN_VERSION:
        return {"ok": False, "plan": None,
                "reason": f"npm {ver} is older than 11.14.0 and does not enforce min-release-age; upgrade npm first"}
    body = {
        "schema": 1,
        "check_uuid": uuid,
        "check_title": title,
        "fixer": "npmrc",
        "created_at": now,
        "created_iso": iso(now),
        "expires_at": now + paths.PLAN_TTL_SECONDS,
        "expires_iso": iso(now + paths.PLAN_TTL_SECONDS),
        "why": "Delay new npm releases by 2 days to block fresh malicious versions; satisfy the save-exact rule without changing npm behaviour (false is the npm default).",
        "ops": ops,
        "commands": shell_equivalent(ops),
        "backups": [{"path": str(target), "dest_pattern": str(paths.backups_dir() / "<UTC-timestamp>-.npmrc")}],
        "state": plan_state(target, ver),
        "undo": "pareto-cli undo <planid>",
    }
    plan_id = sha256_bytes(canonical(body))
    plan = {**body, "plan_id": plan_id}
    return {"ok": True, "reason": "", "plan": plan}


def save_plan(plan: dict) -> Path:
    d = paths.ensure(paths.plans_dir())
    f = d / f"{plan['plan_id']}.json"
    f.write_text(json.dumps(plan, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(f, 0o600)
    audit("plan_created", plan_id=plan["plan_id"], check=plan.get("check_uuid"), fixer=plan.get("fixer"),
          kind=plan.get("kind", "fix"), action=plan.get("action"))
    return f


def load_plan(plan_arg: str) -> dict:
    flat = (plan_arg or "").strip().lower()
    if len(flat) < MIN_PLAN_PREFIX or not re.fullmatch(r"[0-9a-f]+", flat):
        raise GateRefused(f"plan id '{plan_arg}' is not valid (hex, at least {MIN_PLAN_PREFIX} characters)")
    d = paths.plans_dir()
    hits = sorted(p for p in d.glob("*.json") if p.stem.startswith(flat)) if d.is_dir() else []
    if not hits:
        raise GateRefused(f"no plan with id '{plan_arg}' (run the dry run first)")
    if len(hits) > 1:
        raise GateRefused(f"plan id '{plan_arg}' is ambiguous")
    plan = json.loads(hits[0].read_text(encoding="utf-8"))
    body = {k: v for k, v in plan.items() if k != "plan_id"}
    if sha256_bytes(canonical(body)) != plan.get("plan_id") or hits[0].stem != plan.get("plan_id"):
        raise GateRefused("plan file was changed after it was created (hash mismatch)")
    return plan


def _marker(plan_id: str, kind: str) -> Path:
    return paths.plans_dir() / f"{plan_id}.{kind}"


def apply_plan(check_uuid: str, plan_arg: str, now: Optional[float] = None,
               npm_version_fn: Callable[[], Optional[str]] = detect_npm_version) -> dict:
    """Apply a saved plan. Raises GateRefused on any gate failure (and audits it)."""
    now = time.time() if now is None else now
    try:
        plan = load_plan(plan_arg)
        pid = plan["plan_id"]
        if plan.get("kind", "fix") != "fix":
            raise GateRefused(f"plan {pid[:12]} is not a fix plan (use the command that made it)")
        if plan["check_uuid"] != check_uuid:
            raise GateRefused(f"plan {pid[:12]} is for check {plan['check_uuid']}, not {check_uuid}")
        if _marker(pid, "applied").exists():
            raise GateRefused(f"plan {pid[:12]} was already applied (use undo, then make a new plan)")
        if now > plan["expires_at"]:
            raise GateRefused(f"plan {pid[:12]} expired at {plan['expires_iso']} (30 minute limit); run the dry run again")
        if plan["created_at"] > now + 60:
            raise GateRefused("plan is dated in the future")
        targets = [Path(o["path"]) for o in plan["ops"]]
        for t in targets:
            if t.name != ".npmrc" or t.parent != Path.home():
                raise GateRefused(f"plan target {t} is not allowed")
        target = targets[0]
        current = plan_state(target, npm_version_fn())
        if current != plan["state"]:
            raise GateRefused("system state changed since the plan was made "
                              f"(planned {plan['state']}, now {current}); run the dry run again")
    except GateRefused as e:
        audit("apply_refused", check=check_uuid, plan_arg=plan_arg, reason=str(e))
        raise

    before_bytes = target.read_bytes()
    before = {"sha256": sha256_bytes(before_bytes), "problems": npmrc_problems(before_bytes.decode("utf-8", "replace"))}
    new_text = apply_ops(before_bytes.decode("utf-8"), plan["ops"])
    # 1. backup first
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bdir = paths.ensure(paths.backups_dir())
    backup = bdir / f"{stamp}-{target.name}"
    n = 1
    while backup.exists():
        backup = bdir / f"{stamp}-{n}-{target.name}"
        n += 1
    backup.write_bytes(before_bytes)
    os.chmod(backup, 0o600)
    if sha256_file(backup) != before["sha256"]:
        raise GateRefused("backup could not be verified; nothing was changed")
    # 2. write
    atomic_write(target, new_text.encode("utf-8"))
    after_bytes = target.read_bytes()
    after = {"sha256": sha256_bytes(after_bytes), "problems": npmrc_problems(after_bytes.decode("utf-8", "replace"))}
    result = {
        "plan_id": pid, "check_uuid": check_uuid, "target": str(target), "backup": str(backup),
        "before": before, "after": after, "config_ok_after": not after["problems"],
    }
    _marker(pid, "applied").write_text(json.dumps({**result, "applied_at": iso(now)}, indent=2) + "\n", encoding="utf-8")
    audit("apply", **result)
    return result


def undo_plan(plan_arg: str, now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    try:
        plan = load_plan(plan_arg)
        pid = plan["plan_id"]
        if plan.get("kind", "fix") != "fix":
            raise GateRefused(f"plan {pid[:12]} is not a fix plan (the undo command routes toggle plans itself)")
        mk = _marker(pid, "applied")
        if not mk.exists():
            raise GateRefused(f"plan {pid[:12]} was never applied; nothing to undo")
        if _marker(pid, "undone").exists():
            raise GateRefused(f"plan {pid[:12]} was already undone")
        rec = json.loads(mk.read_text(encoding="utf-8"))
        target, backup = Path(rec["target"]), Path(rec["backup"])
        if not backup.is_file():
            raise GateRefused(f"backup {backup} is missing")
        if sha256_file(backup) != rec["before"]["sha256"]:
            raise GateRefused("backup file does not match its recorded hash; not restoring")
        if sha256_file(target) != rec["after"]["sha256"]:
            raise GateRefused(f"{target} changed after the fix was applied; restore {backup} by hand if you want it")
    except GateRefused as e:
        audit("undo_refused", plan_arg=plan_arg, reason=str(e))
        raise
    cur = sha256_file(target)
    atomic_write(target, backup.read_bytes())
    restored = sha256_file(target)
    out = {"plan_id": pid, "target": str(target), "backup": str(backup),
           "before": {"sha256": cur}, "after": {"sha256": restored}, "restored_ok": restored == rec["before"]["sha256"]}
    _marker(pid, "undone").write_text(json.dumps({**out, "undone_at": iso(now)}, indent=2) + "\n", encoding="utf-8")
    audit("undo", **out)
    return out
