"""Pareto Security app settings that pareto-cli can read and change.

What the app's own interface can change, and nothing more:
  * the switches in Settings > General                    `set <name> on|off`
  * Snooze 1 hour / 1 day / 1 week and Resume checks       `snooze 1h|1d|1w`, `resume`
  * the trust lists in three checks' settings             `trust add|remove <list> <item>`
      firewall-apps  (Firewall has app exceptions)
      ssh-keys       (SSH key is missing a password, SSH key is using weak encryption)
      user-accounts  (Unused user accounts are present)

Team and license settings are never shown or written. Every change is a dry run first and
applies only with `--apply --plan <planid>`, the same gate as disable/enable. The write
itself (backup, quit, write, relaunch, read back) is core/appwrite.py.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from cli_anything.pareto_cli.core import appwrite
from cli_anything.pareto_cli.core import defaults as dfl
from cli_anything.pareto_cli.core import paths
from cli_anything.pareto_cli.core.fixer import GateRefused, audit, canonical, iso, load_plan, sha256_bytes, _marker
from cli_anything.pareto_cli.utils import proc

KIND = "appsetting"
ACTIONS = ("set", "snooze", "resume", "trust-add", "trust-remove")
SNOOZE_NAME = "snooze"


@dataclass(frozen=True)
class Setting:
    name: str
    key: str
    label: str          # the switch text in the app
    default: bool       # the app's default when the key is not set
    note: str


SETTINGS = {s.name: s for s in (
    Setting("update-check-recent-apps", "checkForUpdatesRecentOnly",
            "Update check only for apps used in the last week", True,
            "Only scan for updates of apps used in the last week."),
    Setting("hide-when-passing", "hideWhenNoFailures",
            "Only show in menu bar when the checks are failing", False,
            "The menu bar icon hides while all checks pass. The app reads this when it starts."),
    Setting("alternative-colors", "alternativeColor", "Use alternative color scheme", False,
            "Improve the default colors for accessibility."),
    Setting("skip-checks-on-events", "disableChecksEvents", "Skip running checks on events", False,
            "Skip all processing after wake-up and network changes. The app shows this switch only "
            "when beta-updates is on."),
    Setting("beta-updates", "showBeta", "Update app to pre-release builds", False,
            "Updates install pre-release builds: newest features, but possibly bugs. It also shows the beta "
            "switches in the app. The app has no switch to turn this off again; pareto-cli can."),
)}

SNOOZE_MS = {"1h": 3600 * 1000, "1d": 24 * 3600 * 1000, "1w": 7 * 24 * 3600 * 1000}
SNOOZE_WORDS = {"1h": "1 hour", "1d": "1 day", "1w": "1 week"}

FIREWALL_EXCEPTIONS = "783c9607-b3dc-4a79-8d27-0f337e018c4b"
SSH_KEYS = "ef69f752-0e89-46e2-a644-310429ae5f45"
SSH_KEYS_STRENGTH = "b6aaec0f-d76c-429e-aecf-edab7f1ac400"
UNUSED_USERS = "c6559a48-c7ad-450b-a9eb-765f031ef49e"


@dataclass(frozen=True)
class TrustList:
    name: str
    key: str
    checks: tuple
    label: str
    item_word: str
    note: str


LISTS = {t.name: t for t in (
    TrustList("firewall-apps", "ignoredFirewallApps", (FIREWALL_EXCEPTIONS,),
              "Firewall exceptions you trust", "app path",
              "The firewall exception stays; the check stops flagging it. If the app moves to another path "
              "(an update can do that), Pareto flags the new path again."),
    TrustList("ssh-keys", "ignoredSSHKeys", (SSH_KEYS, SSH_KEYS_STRENGTH),
              "SSH keys to ignore", "key file name",
              "Both SSH key checks skip this key: no warning if it has no password or weak encryption."),
    TrustList("user-accounts", "ignoredUserAccounts", (UNUSED_USERS,),
              "User accounts to ignore", "user name",
              "The unused user accounts check skips this account (useful for service accounts)."),
)}

# Changes that lower protection: the dry run calls their note a DOWNSIDE.
RISKY_WHEN_ON = {"skip-checks-on-events", "beta-updates"}


def is_risky(plan: dict) -> bool:
    a = plan.get("action")
    return a in ("trust-add", "snooze") or (a == "set" and plan.get("name") in RISKY_WHEN_ON
                                            and plan.get("new_value") is True)


_ON = {"on", "true", "yes", "1", "enable", "enabled"}
_OFF = {"off", "false", "no", "0", "disable", "disabled"}
_DASH_ITEM_RE = re.compile(r"^- (.+)$")
_USER_RE = re.compile(r"^\* \[(?:PASS|FAIL)\] ([^:]+):")


# ---------------------------------------------------------------- reading

def parse_on_off(text: str) -> bool:
    t = (text or "").strip().lower()
    if t in _ON:
        return True
    if t in _OFF:
        return False
    raise ValueError(f"'{text}' is not on or off")


def word(value: bool) -> str:
    return "on" if value else "off"


def now_ms(now: float) -> int:
    return int(now * 1000)


def snooze_state(plist: dict, now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    raw = appwrite.read_key(proc.SNOOZE_KEY, plist)
    v = raw or 0
    active = v > now_ms(now)
    return {"key": proc.SNOOZE_KEY, "value": raw, "snoozed": active, "set": bool(v),
            "until_ms": v or None, "until_iso": iso(v / 1000) if v else None}


def read_list(name: str, plist: dict):
    return appwrite.read_key(LISTS[name].key, plist)


def read_all(plist: Optional[dict] = None, now: Optional[float] = None, home: Optional[Path] = None) -> dict:
    plist = dfl.load_plist() if plist is None else plist
    settings = []
    for s in SETTINGS.values():
        raw = appwrite.read_key(s.key, plist)
        settings.append({"name": s.name, "key": s.key, "label": s.label, "value": raw,
                         "effective": s.default if raw is None else raw, "default": s.default, "note": s.note})
    lists = {}
    for t in LISTS.values():
        items = read_list(t.name, plist)
        lists[t.name] = {"key": t.key, "label": t.label, "item_word": t.item_word, "checks": list(t.checks),
                         "items": items or [], "set": items is not None,
                         "can_add": [x for x in offered(t.name, plist, home) if x not in (items or [])]}
    return {"domain": proc.DOMAIN, "settings": settings, "snooze": snooze_state(plist, now), "lists": lists}


def _details(plist: dict, uuid: str) -> str:
    v = plist.get(f"ParetoCheck-{uuid}-Details")
    return "" if v is None else str(v)


def offered(name: str, plist: dict, home: Optional[Path] = None) -> list:
    """Items that may be added to a list: what Pareto flags now (and, for SSH keys, the key
    names in ~/.ssh, as the app's own settings offer them). Key files are never opened."""
    out = []
    if name == "firewall-apps":
        for line in _details(plist, FIREWALL_EXCEPTIONS).splitlines():
            m = _DASH_ITEM_RE.match(line.strip())
            if m:
                out.append(m.group(1).strip())
    elif name == "ssh-keys":
        for line in _details(plist, SSH_KEYS).splitlines():
            m = _DASH_ITEM_RE.match(line.strip())
            if m:
                out.append(normalize_item(name, m.group(1)))
        ssh = (Path(home) if home else Path.home()) / ".ssh"
        if ssh.is_dir():
            out.extend(p.stem for p in ssh.glob("*.pub"))
    elif name == "user-accounts":
        for line in _details(plist, UNUSED_USERS).splitlines():
            m = _USER_RE.match(line.strip())
            if m:
                out.append(m.group(1).strip())
    else:
        raise ValueError(f"unknown list {name!r}")
    return sorted({x for x in out if proc.list_item_ok(x)})


def normalize_item(name: str, item: str) -> str:
    item = (item or "").strip()
    if name == "ssh-keys":
        if "/" in item:
            item = Path(item).name
        if item.endswith(".pub"):
            item = item[:-4]
    return item


# ---------------------------------------------------------------- planning

def _write_display(key: str, value, snooze_ms: Optional[int] = None) -> str:
    if snooze_ms is not None:
        return f"defaults write {proc.DOMAIN} {key} -int <time of apply in ms + {snooze_ms}>"
    return " ".join(shlex.quote(a) for a in appwrite.write_argv(key, value))


def _plan(action: str, name: str, key: str, label: str, old, new, now: float, why: str, downside: str,
          run_checks: bool, apply_command: str, **more) -> dict:
    stamp_pat = str(paths.backups_dir() / f"<UTC-timestamp>-{proc.DOMAIN}.plist")
    commands = [
        f"defaults export {proc.DOMAIN} {stamp_pat}",
        f"pkill -x '{proc.APP_PROCESS}'    # SIGTERM; only if the app is running",
        _write_display(key, new, more.get("snooze_ms")),
        f"open -a '{proc.APP_PROCESS}'    # only if it was running before",
    ]
    if run_checks:
        commands.append(f"open {proc.URL_RUN_CHECKS}")
    body = {
        "schema": 1,
        "kind": KIND,
        "fixer": "pareto-app-setting",
        "action": action,
        "name": name,
        "label": label,
        "domain": proc.DOMAIN,
        "key": key,
        "old_value": old,
        "new_value": new,
        **more,
        "created_at": now,
        "created_iso": iso(now),
        "expires_at": now + paths.PLAN_TTL_SECONDS,
        "expires_iso": iso(now + paths.PLAN_TTL_SECONDS),
        "why": why,
        "downside": downside,
        "run_checks": run_checks,
        "commands": commands,
        "backups": [{"path": f"defaults domain {proc.DOMAIN}", "dest_pattern": stamp_pat}],
        "state": {"domain": proc.DOMAIN, "key": key, "value": old},
        "apply_command": apply_command,
        "undo": "pareto-cli undo <planid>",
    }
    return {"ok": True, "reason": "", "plan": {**body, "plan_id": sha256_bytes(canonical(body))}}


def _nothing(reason: str, old) -> dict:
    return {"ok": False, "plan": None, "old_value": old, "reason": f"nothing to change: {reason}"}


def make_set_plan(name: str, value: bool, now: Optional[float] = None, plist: Optional[dict] = None) -> dict:
    """Raises ValueError for an unknown setting. Writes nothing."""
    s = SETTINGS.get(name)
    if s is None:
        raise ValueError(f"unknown setting '{name}'. Settings: {', '.join(SETTINGS)}")
    now = time.time() if now is None else now
    plist = dfl.load_plist() if plist is None else plist
    old = appwrite.read_key(s.key, plist)
    eff = s.default if old is None else old
    if eff == value:
        how = f"key {s.key} is {appwrite.fmt(old)}" + (f", the app default is {word(s.default)}" if old is None else "")
        return _nothing(f"'{name}' is already {word(value)} ({how})", old)
    return _plan("set", name, s.key, s.label, old, value, now,
                 why=f"Turn '{s.label}' {word(value)}.", downside=s.note, run_checks=False,
                 apply_command=f"pareto-cli set {name} {word(value)} --apply")


def make_snooze_plan(duration: str, now: Optional[float] = None, plist: Optional[dict] = None) -> dict:
    if duration not in SNOOZE_MS:
        raise ValueError(f"snooze length must be one of {', '.join(SNOOZE_MS)}")
    now = time.time() if now is None else now
    plist = dfl.load_plist() if plist is None else plist
    old = appwrite.read_key(proc.SNOOZE_KEY, plist)
    w = SNOOZE_WORDS[duration]
    return _plan("snooze", SNOOZE_NAME, proc.SNOOZE_KEY, f"Snooze for {w}", old, None, now,
                 why=f"Pause Pareto Security's checks for {w}, like Snooze > for {w} in the menu bar.",
                 downside=("While snoozed, Pareto runs no checks and shows no new problems. "
                           f"The {w} count from the moment of apply."),
                 run_checks=False, apply_command=f"pareto-cli snooze {duration} --apply",
                 snooze_ms=SNOOZE_MS[duration], duration=duration)


def make_resume_plan(now: Optional[float] = None, plist: Optional[dict] = None) -> dict:
    now = time.time() if now is None else now
    plist = dfl.load_plist() if plist is None else plist
    old = appwrite.read_key(proc.SNOOZE_KEY, plist)
    if not old:
        return _nothing(f"Pareto Security is not snoozed (key {proc.SNOOZE_KEY} is {appwrite.fmt(old)})", old)
    return _plan("resume", SNOOZE_NAME, proc.SNOOZE_KEY, "Resume checks", old, 0, now,
                 why="End the snooze now, like Resume checks in the menu bar.",
                 downside="Checks run again at the next scheduled run and can show problems.",
                 run_checks=False, apply_command="pareto-cli resume --apply")


def make_trust_plan(add: bool, name: str, item: str, now: Optional[float] = None, plist: Optional[dict] = None,
                    home: Optional[Path] = None) -> dict:
    """Raises ValueError for an unknown list, a bad item, or an item Pareto does not flag or offer."""
    t = LISTS.get(name)
    if t is None:
        raise ValueError(f"unknown list '{name}'. Lists: {', '.join(LISTS)}")
    now = time.time() if now is None else now
    plist = dfl.load_plist() if plist is None else plist
    item = normalize_item(name, item)
    if not proc.list_item_ok(item):
        raise ValueError(f"'{item}' is not a valid {t.item_word}")
    old = read_list(name, plist)
    cur = old or []
    if not all(proc.list_item_ok(x) for x in cur):
        raise ValueError(f"the {name} list holds an item pareto-cli cannot write back; change it in the app")
    action = "trust-add" if add else "trust-remove"
    if add:
        if item in cur:
            return _nothing(f"'{item}' is already on the {name} list", old)
        can = offered(name, plist, home)
        if item not in can:
            raise ValueError(f"'{item}' is not a {t.item_word} that Pareto flags or offers now. "
                             f"You can add: {', '.join(can) if can else 'nothing at the moment'}")
        new = sorted(cur + [item])
        why = f"Tell Pareto Security to trust {t.item_word} '{item}' ({t.label})."
        downside = t.note
    else:
        if item not in cur:
            return _nothing(f"'{item}' is not on the {name} list", old)
        new = [x for x in cur if x != item]
        why = f"Take {t.item_word} '{item}' off the {name} list."
        downside = "Pareto checks this item again and can flag it at the next run."
    if len(new) > proc.MAX_LIST_ITEMS:
        raise ValueError(f"the {name} list would have more than {proc.MAX_LIST_ITEMS} items")
    verb = "add" if add else "remove"
    return _plan(action, name, t.key, t.label, old, new, now, why=why, downside=downside, run_checks=True,
                 apply_command=f"pareto-cli trust {verb} {name} {shlex.quote(item)} --apply",
                 item=item, checks=list(t.checks))


# ---------------------------------------------------------------- the gate

def _same(a, b) -> bool:
    return canonical(a) == canonical(b)


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def validate_plan_fields(plan: dict, action: str, name: str) -> None:
    """The plan file is only a claim. Rebuild every field that matters and compare."""
    pid = str(plan.get("plan_id", ""))[:12]
    if plan.get("kind") != KIND:
        raise GateRefused(f"plan {pid} is not a settings plan")
    if plan.get("action") != action:
        raise GateRefused(f"plan {pid} is a '{plan.get('action')}' plan, not '{action}'")
    if plan.get("name") != name:
        raise GateRefused(f"plan {pid} is for '{plan.get('name')}', not '{name}'")
    if plan.get("domain") != proc.DOMAIN:
        raise GateRefused(f"plan domain {plan.get('domain')!r} is not allowed (only {proc.DOMAIN})")
    key = plan.get("key")
    st = plan.get("state") or {}
    if st.get("domain") != proc.DOMAIN or st.get("key") != key:
        raise GateRefused("plan state does not match the allowed domain and key")
    old, new = plan.get("old_value"), plan.get("new_value")
    if not _same(old, st.get("value")):
        raise GateRefused("plan old value does not match its state")
    if action == "set":
        s = SETTINGS.get(name)
        if s is None or key != s.key:
            raise GateRefused(f"plan key {key!r} is not allowed for setting '{name}'")
        if old is not None and not isinstance(old, bool):
            raise GateRefused("plan old value is not valid")
        if not isinstance(new, bool):
            raise GateRefused(f"plan new value {new!r} is not on or off")
        if (s.default if old is None else old) == new:
            raise GateRefused("plan changes nothing")
    elif action in ("snooze", "resume"):
        if name != SNOOZE_NAME or key != proc.SNOOZE_KEY:
            raise GateRefused(f"plan key {key!r} is not allowed for {action}")
        if old is not None and not _is_int(old):
            raise GateRefused("plan old value is not valid")
        if action == "snooze":
            if new is not None or plan.get("snooze_ms") not in SNOOZE_MS.values() \
                    or SNOOZE_MS.get(plan.get("duration")) != plan.get("snooze_ms"):
                raise GateRefused("plan snooze length is not 1h, 1d or 1w")
        else:
            if not _is_int(new) or new != 0:
                raise GateRefused(f"plan new value {new!r} is not 0")
            if not old:
                raise GateRefused("plan changes nothing")
    elif action in ("trust-add", "trust-remove"):
        t = LISTS.get(name)
        if t is None or key != t.key:
            raise GateRefused(f"plan key {key!r} is not allowed for list '{name}'")
        item = plan.get("item")
        if not proc.list_item_ok(item) or normalize_item(name, item) != item:
            raise GateRefused(f"plan item {item!r} is not valid")
        if old is not None and (not isinstance(old, list) or not all(isinstance(x, str) for x in old)):
            raise GateRefused("plan old value is not valid")
        cur = old or []
        if action == "trust-add":
            if item in cur:
                raise GateRefused("plan changes nothing")
            want = sorted(cur + [item])
        else:
            if item not in cur:
                raise GateRefused("plan changes nothing")
            want = [x for x in cur if x != item]
        if not _same(new, want):
            raise GateRefused("plan new value does not match the list change")
        if len(new) > proc.MAX_LIST_ITEMS or not all(proc.list_item_ok(x) for x in new):
            raise GateRefused("plan new list is not valid")
    else:
        raise GateRefused(f"plan action {action!r} is not known")


def check_gate(action: str, name: str, plan_arg: str, now: float, plist: Optional[dict] = None,
               home: Optional[Path] = None, expect: Optional[dict] = None) -> dict:
    """Raise GateRefused unless this plan may run now. Returns the plan.

    expect: plan fields that must equal what the apply command line says (new_value, duration, item)."""
    if os.environ.get("PARETO_DEFAULTS_FILE"):
        raise GateRefused("PARETO_DEFAULTS_FILE is set: results come from a file, but apply would change the real "
                          "app settings. Unset it to apply")
    plan = load_plan(plan_arg)
    pid = plan["plan_id"]
    validate_plan_fields(plan, action, name)
    for field, want in (expect or {}).items():
        if not _same(plan.get(field), want):
            raise GateRefused(f"plan {pid[:12]} has {field} {plan.get(field)!r}, but the command says {want!r}")
    if _marker(pid, "applied").exists():
        raise GateRefused(f"plan {pid[:12]} was already applied (use undo, then make a new plan)")
    if now > plan["expires_at"]:
        raise GateRefused(f"plan {pid[:12]} expired at {plan['expires_iso']} (30 minute limit); run the dry run again")
    if plan["created_at"] > now + 60:
        raise GateRefused("plan is dated in the future")
    try:
        plist = dfl.load_plist() if plist is None else plist
    except dfl.DefaultsError as e:
        raise GateRefused(f"cannot read the current settings: {e}")
    current = appwrite.read_key(plan["key"], plist)
    if not _same(current, plan["state"]["value"]):
        raise GateRefused("settings changed since the plan was made "
                          f"(planned {appwrite.fmt(plan['state']['value'])}, now {appwrite.fmt(current)}); "
                          "run the dry run again")
    if action == "trust-add" and plan["item"] not in offered(name, plist, home):
        raise GateRefused(f"'{plan['item']}' is no longer flagged or offered by Pareto; run the dry run again")
    return plan


# ---------------------------------------------------------------- apply and undo

def apply_plan(action: str, name: str, plan_arg: str, now: Optional[float] = None, run_checks: bool = True,
               check_timeout: float = 120, sleep=None, clock=None, plist: Optional[dict] = None,
               home: Optional[Path] = None, expect: Optional[dict] = None) -> dict:
    """Raises GateRefused (audited) on gate failure, appwrite.WriteError when nothing was written."""
    now = time.time() if now is None else now
    try:
        plan = check_gate(action, name, plan_arg, now, plist, home, expect)
    except GateRefused as e:
        audit("apply_refused", setting=name, action=action, plan_arg=plan_arg, reason=str(e))
        raise
    pid = plan["plan_id"]
    target = now_ms(now) + plan["snooze_ms"] if action == "snooze" else plan["new_value"]
    try:
        res = appwrite.perform(plan["key"], target, now, bool(run_checks and plan["run_checks"]), check_timeout,
                               sleep, clock)
    except appwrite.WriteError as e:
        audit("setting_failed", plan_id=pid, setting=name, action=action, reason=str(e))
        raise
    res = {"plan_id": pid, "action": action, "name": name, "item": plan.get("item"), **res}
    if res["wrote"]:
        _marker(pid, "applied").write_text(json.dumps({**res, "applied_at": iso(now), "old_value": plan["old_value"],
                                                       "written_value": target}, indent=2) + "\n", encoding="utf-8")
    audit("setting_apply", **res)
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
            raise GateRefused(f"plan {pid[:12]} is not a settings plan")
        action, name = plan.get("action"), plan.get("name")
        validate_plan_fields(plan, action if action in ACTIONS else "?", name)
        mk = _marker(pid, "applied")
        if not mk.exists():
            raise GateRefused(f"plan {pid[:12]} was never applied; nothing to undo")
        if _marker(pid, "undone").exists():
            raise GateRefused(f"plan {pid[:12]} was already undone")
        rec = json.loads(mk.read_text(encoding="utf-8"))
        if rec.get("key") != plan["key"] or not _same(rec.get("old_value"), plan["old_value"]):
            raise GateRefused("applied record does not match the plan; not undoing")
        written = appwrite.normalize(plan["key"], rec.get("written_value"))
        if action != "snooze" and not _same(written, plan["new_value"]):
            raise GateRefused("applied record does not match the plan; not undoing")
        if action == "snooze" and not _is_int(written):
            raise GateRefused("applied record does not match the plan; not undoing")
        current = appwrite.read_key(plan["key"], plist)
        if not _same(current, written):
            raise GateRefused(f"{plan['key']} is now {appwrite.fmt(current)}, not {appwrite.fmt(written)} as set by "
                              f"the plan; it changed after apply. Backup: {rec.get('backup')}")
    except GateRefused as e:
        audit("undo_refused", plan_arg=plan_arg, reason=str(e))
        raise
    try:
        res = appwrite.perform(plan["key"], plan["old_value"], now, bool(run_checks and plan["run_checks"]),
                               check_timeout, sleep, clock)
    except appwrite.WriteError as e:
        audit("setting_failed", plan_id=pid, setting=name, action="undo", reason=str(e))
        raise
    res = {"plan_id": pid, "action": "undo", "undid": action, "name": name, "item": plan.get("item"), **res,
           "restored_ok": res["verified"]}
    if res["wrote"]:
        _marker(pid, "undone").write_text(json.dumps({**res, "undone_at": iso(now)}, indent=2) + "\n", encoding="utf-8")
    audit("setting_undo", **res)
    return res
