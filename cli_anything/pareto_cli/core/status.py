"""Build the status view from stored results + catalog + accepted list."""
from __future__ import annotations

import re
import time
from typing import Optional

from cli_anything.pareto_cli.core import accepted as accepted_mod
from cli_anything.pareto_cli.core import catalog as cat
from cli_anything.pareto_cli.core import defaults as dfl

# Checks whose Details could hold secret material: show file paths only.
SENSITIVE = {"de814893-b97e-48fe-a917-4ee4a2d7c58c"}  # PlaintextCredentials
STALE_SECONDS = 7 * 86400  # a result older than this was not refreshed by the last runs
_PATH_RE = re.compile(r"^[-*\s]*((?:~|/)[^\s:]*(?: [^\s:]+)*)")


def fmt_age(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-"
    s = max(0, int(seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h"
    return f"{s // 86400}d"


def safe_details(uuid: str, details: Optional[str]) -> Optional[str]:
    """Strip anything that is not a path for credential checks."""
    if details is None or uuid not in SENSITIVE:
        return details
    lines = []
    for line in details.splitlines():
        m = _PATH_RE.match(line)
        if m:
            lines.append("- " + m.group(1).strip())
    return "\n".join(lines) if lines else "(details hidden: may hold credentials)"


def clean_details(d: Optional[str]) -> Optional[str]:
    """Pareto stores the string 'None' when a check has no details."""
    if d is None or d.strip() in ("", "None"):
        return None
    return d


def universe_ids(results: dict) -> list:
    return sorted(set(cat.load_catalog()) | set(results))


def build(results: dict, last_check_ms: Optional[int], accepted: dict, now: Optional[float] = None,
          include_unresulted: bool = False) -> dict:
    now = time.time() if now is None else now
    catalog = cat.load_catalog()
    ids = cat.display_ids(universe_ids(results))
    rows = []
    uuids = set(results)
    if include_unresulted:
        uuids |= set(catalog)
    for uuid in sorted(uuids):
        r = results.get(uuid)
        c = catalog.get(uuid)
        if c:
            passes = r.passes if r else None
            title = c["title_on"] if passes else (c["title_off"] if passes is False else c["title_on"])
            if passes is None:
                title = c["title_on"]
            group, klass = c["group"], c["class"]
        else:
            title, group, klass = f"(unknown check {uuid})", "?", None
        flags = []
        if r and r.disabled:
            flags.append("DISABLED")
        if uuid in accepted:
            flags.append("ACCEPTED")
        age_s = (now - r.ts_ms / 1000) if (r and r.ts_ms) else None
        if age_s is not None and age_s > STALE_SECONDS and not (r and r.disabled):
            flags.append("STALE")
        rows.append({
            "id": ids.get(uuid, uuid[:8]),
            "uuid": uuid,
            "group": group,
            "class": klass,
            "title": title,
            "state": "NO RESULT" if (not r or r.passes is None) else ("PASS" if r.passes else "FAIL"),
            "details": safe_details(uuid, clean_details(r.details if r else None)),
            "age_seconds": (now - r.ts_ms / 1000) if (r and r.ts_ms) else None,
            "age": fmt_age((now - r.ts_ms / 1000) if (r and r.ts_ms) else None),
            "flags": flags,
            "accepted_reason": accepted.get(uuid, {}).get("reason"),
            "catalog_known": c is not None,
        })
    rows.sort(key=lambda x: (x["group"], x["title"].lower()))
    fails = [x for x in rows if x["state"] == "FAIL"]
    actionable = [x for x in fails if not ({"DISABLED", "ACCEPTED"} & set(x["flags"]))]
    header = {
        "app_version": dfl.app_version(),
        "last_check_ms": last_check_ms,
        "last_check_age": fmt_age(now - last_check_ms / 1000) if last_check_ms else "never",
        "last_check_age_seconds": (now - last_check_ms / 1000) if last_check_ms else None,
        "total": sum(1 for x in rows if x["state"] != "NO RESULT"),
        "passing": sum(1 for x in rows if x["state"] == "PASS"),
        "failing": len(fails),
        "failing_actionable": len(actionable),
        "failing_disabled": sum(1 for x in fails if "DISABLED" in x["flags"]),
        "failing_accepted": sum(1 for x in fails if "ACCEPTED" in x["flags"]),
        "accepted_total": sum(1 for x in rows if "ACCEPTED" in x["flags"]),
        "no_result": sum(1 for x in rows if x["state"] == "NO RESULT"),
    }
    return {"header": header, "rows": rows}


def select(view: dict, failing: bool = False, show_all: bool = False) -> list:
    rows = view["rows"]
    if failing:
        rows = [x for x in rows if x["state"] == "FAIL"]
        if not show_all:
            rows = [x for x in rows if not ({"DISABLED", "ACCEPTED"} & set(x["flags"]))]
    elif not show_all:
        rows = [x for x in rows if x["state"] != "NO RESULT"]
    return rows


def gather(now=None, include_unresulted=False) -> dict:
    results, last = dfl.read_results()
    return build(results, last, accepted_mod.load(), now, include_unresulted)


def first_line(details: Optional[str], limit: int = 70) -> str:
    if not details:
        return ""
    lines = [l for l in details.splitlines() if l.strip()]
    if not lines:
        return ""
    s = lines[0].lstrip("-* ").strip()
    if len(s) > limit:
        s = s[: limit - 1] + "…"
    if len(lines) > 1:
        s += f" (+{len(lines) - 1} more)"
    return s


def render_table(rows: list, columns: list, widths: dict | None = None) -> str:
    """columns: list of (header, key_or_callable)."""
    data = []
    for r in rows:
        data.append([str(k(r) if callable(k) else r.get(k, "")) for _, k in columns])
    heads = [h for h, _ in columns]
    w = [max([len(h)] + [len(d[i]) for d in data]) for i, h in enumerate(heads)]
    if widths:
        for i, h in enumerate(heads):
            if h in widths:
                w[i] = min(w[i], widths[h])
    def fit(s, n):
        return s if len(s) <= n else s[: n - 1] + "…"
    lines = ["  ".join(fit(h, w[i]).ljust(w[i]) for i, h in enumerate(heads)).rstrip()]
    lines.append("  ".join("-" * w[i] for i in range(len(heads))))
    for d in data:
        lines.append("  ".join(fit(v, w[i]).ljust(w[i]) for i, v in enumerate(d)).rstrip())
    return "\n".join(lines)
