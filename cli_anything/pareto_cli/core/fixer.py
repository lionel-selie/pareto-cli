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
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from cli_anything.pareto_cli.core import paths
from cli_anything.pareto_cli.utils import proc

MIN_AGE_DAYS = 2
MIN_AGE_MINUTES = MIN_AGE_DAYS * 24 * 60
MIN_AGE_SECONDS = MIN_AGE_DAYS * 86400
NPM_MIN_VERSION = (11, 14, 0)
UV_MIN_VERSION = (0, 9, 17)      # first uv that reads a relative exclude-newer such as "2 days"
NPM_UUID = "61bf7ef7-a3ee-4d66-a859-49c3ebeb1e7f"
MIN_PLAN_PREFIX = 12
UV_LINE = f'exclude-newer = "{MIN_AGE_DAYS} days"'

# uuid -> fixers, tried in this order. Only fixers that are user-level, no sudo, safe and reversible.
AUTO_FIXERS = {NPM_UUID: ("npmrc", "uvtoml")}


def uv_target(home) -> Path:
    return Path(home) / ".config" / "uv" / "uv.toml"


# fixer -> the one file it may write (under the home folder), and the tool whose version the plan records.
FIXER_TARGETS = {"npmrc": lambda home: Path(home) / ".npmrc", "uvtoml": uv_target}
FIXER_TOOL = {"npmrc": "npm", "uvtoml": "uv"}


class GateRefused(Exception):
    """The approval gate said no. Nothing was changed."""


class FixReverted(Exception):
    """The fix was written, the tool could not read it, and the old state was put back."""


# ---------------------------------------------------------------- helpers

def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    try:
        return sha256_bytes(Path(p).read_bytes())
    except FileNotFoundError:
        return "absent"
    except IsADirectoryError:
        return "not-a-file"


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


# ---------------------------------------------------------------- uv.toml analysis
# Same reading and rules as Pareto's validateUv (PackageManagerSupplyChain.swift): a line-based
# TOML reader, `exclude-newer` (or `pip.exclude-newer`) must be a relative duration of 2+ days.

_UNIT_SECONDS = {
    "ms": 0, "millisecond": 0, "milliseconds": 0,
    "s": 1, "second": 1, "seconds": 1,
    "m": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "week": 604800, "weeks": 604800,
    "mo": 2592000, "month": 2592000, "months": 2592000,
}
_ISO_DURATION_RE = re.compile(r"p(?:(\d+)w)?(?:(\d+)d)?(?:t(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?)?")
_DIGITS = "0123456789"


def _toml_strip_comment(line: str) -> str:
    out, quoted = [], False
    for ch in line:
        if ch == '"':
            quoted = not quoted
        if not quoted and ch in "#;":
            break
        out.append(ch)
    return "".join(out)


def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def analyze_uvtoml(text: str) -> dict:
    """{"values": {"section.key": value}, "top_line": index of the top-level exclude-newer line or None}."""
    values, section, top_line = {}, "", None
    for i, line in enumerate(text.split("\n")):
        t = _toml_strip_comment(line).strip()
        if not t:
            continue
        if t.startswith("[") and t.endswith("]"):
            section = t[1:-1]
            continue
        if "=" not in t:
            continue
        key, val = t.split("=", 1)
        full = f"{section}.{key.strip()}" if section else key.strip()
        values[full] = _unquote(val)
        if full == "exclude-newer":
            top_line = i
    return {"values": values, "top_line": top_line}


def _norm(v: str) -> str:
    return _unquote(v).strip().lower()


def _iso_duration_seconds(v: str) -> Optional[int]:
    n = _norm(v)
    if not n.startswith("p") or len(n) < 2:
        return None
    m = _ISO_DURATION_RE.fullmatch(n)
    if not m:
        return None
    return sum(int(g) * s for g, s in zip(m.groups(), (604800, 86400, 3600, 60, 1)) if g is not None)


def _duration_seconds(v: str) -> Optional[int]:
    """Plain seconds ("172800") or compound durations ("7 days", "3d12h"), as Pareto reads them."""
    n = _norm(v)
    if re.fullmatch(r"[+-]?\d+", n):
        return int(n)
    if not n:
        return None
    total, i = 0, 0
    while i < len(n):
        j = i
        while j < len(n) and n[j] in _DIGITS:
            j += 1
        if j == i:
            return None
        amount, i = int(n[i:j]), j
        while i < len(n) and n[i].isspace():
            i += 1
        j = i
        while j < len(n) and n[j].isalpha():
            j += 1
        unit = n[i:j]
        if unit not in _UNIT_SECONDS:
            return None
        total, i = total + amount * _UNIT_SECONDS[unit], j
    return total


def cooldown_seconds(v: str) -> Optional[int]:
    iso_s = _iso_duration_seconds(v)
    return iso_s if iso_s is not None else _duration_seconds(v)


def _is_absolute_timestamp(v: str) -> bool:
    n = _norm(v)
    return bool(n) and n[0] in _DIGITS and "-" in n


def uvtoml_problems(text: Optional[str]) -> list:
    """Same rules as Pareto's validateUv. text None means the file does not exist."""
    if text is None:
        return ["~/.config/uv/uv.toml is missing"]
    vals = analyze_uvtoml(text)["values"]
    raw = vals["exclude-newer"] if "exclude-newer" in vals else vals.get("pip.exclude-newer")
    if not raw:
        return ["exclude-newer is not set"]
    if _is_absolute_timestamp(raw):
        return ["exclude-newer is a fixed date, which goes stale"]
    if (cooldown_seconds(raw) or 0) < MIN_AGE_SECONDS:
        return [f"exclude-newer is below {MIN_AGE_DAYS} days"]
    return []


def detect_uv_version() -> Optional[str]:
    r = proc.run(["uv", "--version"], timeout=20)
    if r.returncode != 0:
        return None
    v = parse_version(r.stdout)
    return ".".join(map(str, v)) if v else None


def uv_reads_config() -> tuple:
    """(ok, message): ask uv itself to load its settings. `uv cache dir` reads the user's uv.toml,
    fails when uv cannot read a value in it, and changes nothing on disk."""
    r = proc.run(["uv", "cache", "dir"], timeout=20, cwd=str(Path.home()))
    if r.returncode == 0:
        return True, ""
    lines = [l.strip() for l in (r.stderr or r.stdout or "").splitlines() if l.strip()]
    return False, " ".join(lines[:2]) or f"uv exited with {r.returncode}"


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


def build_uv_ops(text: Optional[str], target: str) -> list:
    """text None: the file does not exist yet. A new top-level key goes on line 1, because TOML
    puts everything after a [table] line into that table."""
    if text is None:
        return [{"op": "create_file", "path": target, "line": UV_LINE}]
    if not uvtoml_problems(text):
        return []
    a = analyze_uvtoml(text)
    if a["top_line"] is not None:
        return [{"op": "replace_line_at", "path": target, "index": a["top_line"], "line": UV_LINE,
                 "old_value": a["values"].get("exclude-newer", "")}]
    return [{"op": "prepend_line", "path": target, "line": UV_LINE}]


def apply_ops(text: str, ops: list) -> str:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    for op in ops:
        if op["op"] in ("append_line", "create_file"):
            lines.append(op["line"])
        elif op["op"] == "prepend_line":
            lines.insert(0, op["line"])
        elif op["op"] == "replace_line_at":
            if not 0 <= op["index"] < len(lines):
                raise GateRefused(f"line {op['index'] + 1} is not in the file")
            lines[op["index"]] = op["line"]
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
        elif op["op"] == "create_file":
            out.append(f"mkdir -p {tilde(Path(op['path']).parent)} && printf '%s\\n' '{op['line']}' > {p}")
        elif op["op"] == "prepend_line":
            out.append(f"# in {p}: add this line at the top: {op['line']}")
        elif op["op"] == "replace_line_at":
            out.append(f"# in {p}: replace line {op['index'] + 1} (exclude-newer = {op.get('old_value')}) with {op['line']}")
        else:
            out.append(f"# in {p}: replace the line starting 'min-release-age' (was {op.get('old_value')}) with {op['line']}")
    return out


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def plan_state(target: Path, version: Optional[str], tool: str = "npm") -> dict:
    return {"files": {str(target): sha256_file(target)}, f"{tool}_version": version}


def _not_a_plain_file(p: Path) -> bool:
    return p.is_symlink() or (p.exists() and not p.is_file())


def _plan_times(now: float) -> dict:
    return {"created_at": now, "created_iso": iso(now),
            "expires_at": now + paths.PLAN_TTL_SECONDS, "expires_iso": iso(now + paths.PLAN_TTL_SECONDS)}


def _with_id(body: dict) -> dict:
    return {"ok": True, "reason": "", "plan": {**body, "plan_id": sha256_bytes(canonical(body))}}


def make_plan(uuid: str, title: str, home: Optional[Path] = None, now: Optional[float] = None,
              npm_version_fn: Callable[[], Optional[str]] = detect_npm_version,
              uv_version_fn: Optional[Callable[[], Optional[str]]] = None,
              uv_config_fn: Optional[Callable[[], tuple]] = None) -> dict:
    """Return {"ok": bool, "reason": str, "plan": dict|None}. Writes nothing.
    Tries each fixer of the check in order and returns the first plan; else every reason."""
    home = Path(home) if home else Path.home()
    now = time.time() if now is None else now
    fixers = AUTO_FIXERS.get(uuid)
    if not fixers:
        return {"ok": False, "reason": "no automatic fixer for this check", "plan": None}
    reasons = []
    for name in fixers:
        if name == "npmrc":
            res = _plan_npmrc(uuid, title, home, now, npm_version_fn)
        else:
            res = _plan_uvtoml(uuid, title, home, now, uv_version_fn or detect_uv_version,
                               uv_config_fn or uv_reads_config)
        if res["ok"]:
            return res
        if res["reason"]:
            reasons.append(res["reason"])
    return {"ok": False, "plan": None, "reason": " | ".join(reasons)}


def _plan_uvtoml(uuid, title, home: Path, now: float, version_fn, config_fn) -> dict:
    target = uv_target(home)
    ver = version_fn()
    if ver is None:                      # no uv: Pareto does not ask for uv.toml
        return {"ok": False, "plan": None, "reason": ""}
    if _not_a_plain_file(target) or any(d.exists() and not d.is_dir() for d in (target.parent.parent, target.parent)):
        return {"ok": False, "plan": None,
                "reason": "~/.config/uv/uv.toml is a link or not a plain file; edit the real file by hand"}
    text = target.read_text(encoding="utf-8", errors="replace") if target.exists() else None
    ops = build_uv_ops(text, str(target))
    if not ops:
        return {"ok": False, "plan": None,
                "reason": "nothing to change: ~/.config/uv/uv.toml already delays new uv releases by 2+ days. "
                          "The fail does not come from uv"}
    v = parse_version(ver)
    if v is None or v < UV_MIN_VERSION:
        return {"ok": False, "plan": None,
                "reason": f"uv {ver} is older than 0.9.17 and cannot read exclude-newer = \"2 days\"; upgrade uv first"}
    ok, msg = config_fn()
    if not ok:
        return {"ok": False, "plan": None, "reason": f"uv cannot read its configuration now ({msg}); fix that first"}
    notes = ["All uv commands (uv pip, uv tool, uv add, uv lock, uv run) skip package versions uploaded in the "
             "last 2 days. A project's own [tool.uv] exclude-newer still wins. For an urgent release, pass "
             "--exclude-newer with a later date to that one command."]
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and Path(xdg) != home / ".config":
        notes.append(f"XDG_CONFIG_HOME is set ({xdg}), so uv reads {xdg}/uv/uv.toml. This file only "
                     "satisfies Pareto's check.")
    creating = text is None
    body = {
        "schema": 1,
        "check_uuid": uuid,
        "check_title": title,
        "fixer": "uvtoml",
        **_plan_times(now),
        "why": "Make uv skip package versions uploaded less than 2 days ago, so a fresh malicious release cannot "
               "reach this Mac before it is found and pulled. Pareto checks this setting in ~/.config/uv/uv.toml.",
        "ops": ops,
        "commands": shell_equivalent(ops),
        "backups": [] if creating else [{"path": str(target),
                                         "dest_pattern": str(paths.backups_dir() / "<UTC-timestamp>-uv.toml")}],
        "creates": {"file": str(target), "dirs": [str(d) for d in (target.parent.parent, target.parent)
                                                  if not d.exists()]} if creating else None,
        "notes": notes,
        "state": plan_state(target, ver, "uv"),
        "undo": "pareto-cli undo <planid>",
    }
    return _with_id(body)


def _plan_npmrc(uuid, title, home: Path, now: float, npm_version_fn) -> dict:
    target = home / ".npmrc"
    if not target.is_file():
        return {"ok": False, "reason": "~/.npmrc does not exist; create it by hand (the npm fix only edits an "
                                       "existing ~/.npmrc)", "plan": None}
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


def _unique(bdir: Path, name: str) -> Path:
    out, n = bdir / name, 1
    while out.exists():
        out = bdir / f"{name}.{n}"
        n += 1
    return out


def _problems(fixer_name: str, text: Optional[str]) -> list:
    if fixer_name == "uvtoml":
        return uvtoml_problems(text)
    return npmrc_problems(text or "")


def apply_plan(check_uuid: str, plan_arg: str, now: Optional[float] = None,
               npm_version_fn: Callable[[], Optional[str]] = detect_npm_version,
               uv_version_fn: Optional[Callable[[], Optional[str]]] = None,
               uv_config_fn: Optional[Callable[[], tuple]] = None) -> dict:
    """Apply a saved plan. Raises GateRefused on any gate failure (and audits it), and
    FixReverted when uv cannot read what was written (the old state is back by then)."""
    now = time.time() if now is None else now
    uv_version_fn = uv_version_fn or detect_uv_version
    uv_config_fn = uv_config_fn or uv_reads_config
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
        name = plan.get("fixer")
        if name not in FIXER_TARGETS:
            raise GateRefused(f"plan {pid[:12]} names an unknown fixer {name!r}")
        target = FIXER_TARGETS[name](Path.home())
        for t in [Path(o["path"]) for o in plan["ops"]] or [None]:
            if t != target:
                raise GateRefused(f"plan target {t} is not allowed (this fix may only write {tilde(target)})")
        if _not_a_plain_file(target):
            raise GateRefused(f"{tilde(target)} is a link or not a plain file; nothing was changed")
        version_fn = uv_version_fn if name == "uvtoml" else npm_version_fn
        current = plan_state(target, version_fn(), FIXER_TOOL[name])
        if current != plan["state"]:
            raise GateRefused("system state changed since the plan was made "
                              f"(planned {plan['state']}, now {current}); run the dry run again")
        if name == "uvtoml":
            ok, msg = uv_config_fn()
            if not ok:
                raise GateRefused(f"uv cannot read its configuration now ({msg}); nothing was changed")
    except GateRefused as e:
        audit("apply_refused", check=check_uuid, plan_arg=plan_arg, reason=str(e))
        raise

    existed = target.exists()
    before_bytes = target.read_bytes() if existed else b""
    before_text = before_bytes.decode("utf-8", "replace") if existed else None
    before = {"sha256": sha256_bytes(before_bytes) if existed else "absent", "problems": _problems(name, before_text)}
    new_text = apply_ops(before_bytes.decode("utf-8"), plan["ops"])
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    bdir = paths.ensure(paths.backups_dir())
    # 1. backup first (a new file has nothing to back up)
    backup = None
    if existed:
        backup = _unique(bdir, f"{stamp}-{target.name}")
        backup.write_bytes(before_bytes)
        os.chmod(backup, 0o600)
        if sha256_file(backup) != before["sha256"]:
            raise GateRefused("backup could not be verified; nothing was changed")
    # 2. write (uv only: make the missing ~/.config and ~/.config/uv folders)
    created_dirs = []
    if name == "uvtoml":
        for d in (target.parent.parent, target.parent):
            if not d.exists():
                d.mkdir(mode=0o700)
                created_dirs.append(str(d))
    atomic_write(target, new_text.encode("utf-8"))
    # 3. the tool must still read its own config, or the change goes back
    tool_check = None
    if name == "uvtoml":
        ok, msg = uv_config_fn()
        tool_check = {"tool": "uv", "ok": ok, "message": msg}
        if not ok:
            if existed:
                atomic_write(target, before_bytes)
            else:
                shutil.move(str(target), str(_unique(bdir, f"{stamp}-{target.name}.rejected")))
                for d in reversed(created_dirs):
                    os.rmdir(d)
            audit("apply_reverted", plan_id=pid, check=check_uuid, target=str(target), reason=msg)
            raise FixReverted(f"uv could not read the new {tilde(target)} ({msg}). The change was put back; "
                              "nothing is different now.")
    after_bytes = target.read_bytes()
    after = {"sha256": sha256_bytes(after_bytes), "problems": _problems(name, after_bytes.decode("utf-8", "replace"))}
    result = {
        "plan_id": pid, "check_uuid": check_uuid, "fixer": name, "target": str(target),
        "backup": str(backup) if backup else None, "created": not existed, "created_dirs": created_dirs,
        "before": before, "after": after, "config_ok_after": not after["problems"], "tool_check": tool_check,
    }
    _marker(pid, "applied").write_text(json.dumps({**result, "applied_at": iso(now)}, indent=2) + "\n", encoding="utf-8")
    audit("apply", **result)
    return result


def undo_plan(plan_arg: str, now: Optional[float] = None) -> dict:
    """Put back the state before the fix: restore the backup, or, for a file the fix created,
    move that file to the backups folder (it is never deleted) and remove the empty folders it made."""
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
        target = Path(rec["target"])
        backup = Path(rec["backup"]) if rec.get("backup") else None
        if rec.get("created"):
            if sha256_file(target) != rec["after"]["sha256"]:
                raise GateRefused(f"{target} changed after the fix was applied; move it away by hand if you want it gone")
        else:
            if backup is None or not backup.is_file():
                raise GateRefused(f"backup {backup} is missing")
            if sha256_file(backup) != rec["before"]["sha256"]:
                raise GateRefused("backup file does not match its recorded hash; not restoring")
            if sha256_file(target) != rec["after"]["sha256"]:
                raise GateRefused(f"{target} changed after the fix was applied; restore {backup} by hand if you want it")
    except GateRefused as e:
        audit("undo_refused", plan_arg=plan_arg, reason=str(e))
        raise
    cur = sha256_file(target)
    out = {"plan_id": pid, "target": str(target), "backup": str(backup) if backup else None}
    if rec.get("created"):
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = _unique(paths.ensure(paths.backups_dir()), f"{stamp}-{target.name}.undone")
        shutil.move(str(target), str(dest))
        removed = []
        for d in reversed(rec.get("created_dirs") or []):
            try:
                os.rmdir(d)              # only an empty folder; anything else stays
                removed.append(d)
            except OSError:
                break
        restored = sha256_file(target)
        out.update({"moved_to": str(dest), "removed_dirs": removed, "restored_ok": restored == "absent"})
    else:
        atomic_write(target, backup.read_bytes())
        restored = sha256_file(target)
        out["restored_ok"] = restored == rec["before"]["sha256"]
    out.update({"before": {"sha256": cur}, "after": {"sha256": restored}})
    _marker(pid, "undone").write_text(json.dumps({**out, "undone_at": iso(now)}, indent=2) + "\n", encoding="utf-8")
    audit("undo", **out)
    return out
