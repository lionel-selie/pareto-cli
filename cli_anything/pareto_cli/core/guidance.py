"""explain + fixability + doctor."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from cli_anything.pareto_cli.core import accepted as accepted_mod
from cli_anything.pareto_cli.core import catalog as cat
from cli_anything.pareto_cli.core import defaults as dfl
from cli_anything.pareto_cli.core import fixer, paths, status
from cli_anything.pareto_cli.utils import proc

GENERIC = {
    "tests": "No hand-written summary for this check. The checkPasses() source is shown below.",
    "why": "It is one of Pareto Security's checks for common Mac security settings.",
    "steps": ["Open the Pareto Security menu and click this check for its own help.",
              f"Read the description at {paths.CHECKS_URL}"],
    "needs_admin": None,
    "fixability": "MANUAL",
    "commands": [],
    "notes": "",
}


def guidance(uuid: str) -> tuple[dict, bool]:
    g = cat.load_fixes().get(uuid)
    return (g, True) if g else (dict(GENERIC), False)


def fixability(uuid: str, row: Optional[dict], home=None, now=None, npm_version_fn=None,
               uv_version_fn=None, uv_config_fn=None) -> dict:
    """Category for one check: AUTO / SUDO / MANUAL / DISABLED / NONE (passing)."""
    g, known = guidance(uuid)
    if row and row["state"] == "PASS":
        return {"category": "NONE", "note": "check passes", "plan": None}
    if row and "DISABLED" in row["flags"]:
        return {"category": "DISABLED", "note": "check is switched off in Pareto; stored result is old", "plan": None}
    if uuid in fixer.AUTO_FIXERS:
        kw = {}
        if npm_version_fn:
            kw["npm_version_fn"] = npm_version_fn
        res = fixer.make_plan(uuid, row["title"] if row else uuid, home=home, now=now,
                              uv_version_fn=uv_version_fn, uv_config_fn=uv_config_fn, **kw)
        if res["ok"]:
            plan = res["plan"]
            where = fixer.tilde(Path(plan["ops"][0]["path"]))
            how = f"creates {where}; undo moves it away" if plan.get("creates") else f"user-level edit of {where}; backup + undo"
            return {"category": "AUTO", "note": f"{how}; needs your approval", "plan": plan}
        return {"category": g["fixability"], "note": res["reason"], "plan": None}
    cmds = g.get("commands") or []
    if g["fixability"] == "SUDO" or any(c.strip().startswith("sudo ") for c in cmds):
        return {"category": "SUDO", "note": "needs admin: run the printed command yourself", "plan": None}
    hint = (g.get("steps") or [""])[0]
    return {"category": g["fixability"], "note": hint or "manual steps", "plan": None}


def explain(uuid: str, row: Optional[dict], fix: dict) -> dict:
    c = cat.load_catalog().get(uuid)
    g, known = guidance(uuid)
    out = {
        "uuid": uuid,
        "id": row["id"] if row else uuid[:8],
        "title": (row["title"] if row else (c["title_on"] if c else None)),
        "group": c["group"] if c else None,
        "class": c["class"] if c else None,
        "source_file": c["file"] if c else None,
        "state": row["state"] if row else None,
        "flags": row["flags"] if row else [],
        "details": row["details"] if row else None,
        "age": row["age"] if row else None,
        "tests": g["tests"],
        "why": g["why"],
        "steps": g["steps"],
        "needs_admin": g["needs_admin"],
        "fixability": fix["category"],
        "fixability_note": fix["note"],
        "auto_fixable": fix["category"] == "AUTO",
        "commands_for_human": g.get("commands", []),
        "notes": g.get("notes", ""),
        "source_logic": (c or {}).get("check_passes"),
        "guidance_written_by_hand": known,
        "docs": paths.CHECKS_URL,
        "trust": _trust_hint(uuid),
    }
    return out


def _trust_hint(uuid: str) -> Optional[dict]:
    """The check's own trust list in the app's settings, if it has one."""
    from cli_anything.pareto_cli.core import appsettings
    for t in appsettings.LISTS.values():
        if uuid in t.checks:
            return {"list": t.name, "label": t.label, "item_word": t.item_word,
                    "command": f"pareto-cli trust add {t.name} <{t.item_word}>"}
    return None


def doctor() -> list:
    checks = []

    def add(name, ok, detail):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    ver = dfl.app_version()
    add("app installed", paths.APP_PATH.is_dir() and ver, f"{paths.APP_PATH} (version {ver})" if ver else f"{paths.APP_PATH} not found")
    r = proc.run(["pgrep", "-x", "Pareto Security"], timeout=5)
    add("app running", r.returncode == 0, "process found" if r.returncode == 0 else "not running (results may be old)")
    results = {}
    try:
        results, last = dfl.read_results()
        n_fail = sum(1 for x in results.values() if x.passes is False)
        add("defaults readable", bool(results), f"{len(results)} check results, {n_fail} failing, lastCheck={last}"
            + (" [PARETO_DEFAULTS_FILE override]" if os.environ.get("PARETO_DEFAULTS_FILE") else ""))
    except Exception as e:  # noqa: BLE001
        add("defaults readable", False, str(e))
    schemes = dfl.app_url_schemes()
    add("URL scheme registered", "paretosecurity" in schemes, f"Info.plist schemes: {schemes}")
    catalog = cat.load_catalog()
    missing_src = [c["class"] for c in catalog.values() if not cat.snippet_path(c).is_file()]
    unmapped = sorted(u for u in results if u not in catalog)
    add("catalog complete", catalog and not missing_src and not unmapped,
        f"{len(catalog)} checks, snippets missing: {len(missing_src)}, defaults UUIDs unmapped: {len(unmapped)}"
        + (f" {unmapped}" if unmapped else ""))
    fixes = cat.load_fixes()
    bad = [u for u in fixes if u not in catalog]
    no_guide = sorted(u for u, r_ in results.items() if r_.passes is False and u not in fixes)
    add("fix guidance", not bad and not no_guide,
        f"{len(fixes)} entries; unknown uuids: {len(bad)}; failing checks without guidance: {len(no_guide)}")
    try:
        paths.ensure(paths.state_home())
        accepted_mod.load()
        add("state dir", os.access(paths.state_home(), os.W_OK), f"{paths.state_home()} writable: {os.access(paths.state_home(), os.W_OK)}, accepted.json valid")
    except Exception as e:  # noqa: BLE001
        add("state dir", False, f"{paths.state_home()}: {e}")
    return checks
