#!/usr/bin/env python3
"""Generate the Pareto Security check catalog from the upstream Swift source.

Usage:
    git clone https://github.com/ParetoSecurity/pareto-mac /path/to/pareto-mac
    python scripts/gen_catalog.py /path/to/pareto-mac [--out DATA_DIR]

Writes into DATA_DIR (default: cli_anything/pareto_cli/data):
    catalog.json        one entry per check class that defines a UUID
    sources/<Class>.swift  the class source (so runtime needs no clone)

Only the Python standard library is used.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import textwrap
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parent / "cli_anything" / "pareto_cli" / "data"

UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
CLASS_RE = re.compile(r"^[ \t]*(?:final\s+)?class\s+(\w+)\s*:\s*([\w\.]+)[^{\n]*\{", re.M)


def mask_swift(text: str) -> str:
    """Return text with comments and string contents blanked (same length).

    Lets brace matching ignore braces inside strings/comments. Newlines kept.
    """
    out = list(text)
    i, n = 0, len(text)

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]
        if text.startswith("//", i):
            j = text.find("\n", i)
            j = n if j == -1 else j
            blank(i, j)
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j == -1 else j + 2
            blank(i, j)
            i = j
        elif text.startswith('"""', i):
            j = text.find('"""', i + 3)
            j = n if j == -1 else j + 3
            blank(i + 1, j - 1)
            i = j
        elif c == '"' or (c == "#" and re.match(r'#+"', text[i:i + 6])):
            hashes = 0
            k = i
            while text[k] == "#":
                hashes += 1
                k += 1
            # k is at the opening quote
            close = '"' + "#" * hashes
            j = k + 1
            while j < n:
                if text[j] == "\\" and hashes == 0:
                    j += 2
                    continue
                if text.startswith(close, j):
                    break
                if text[j] == "\n" and hashes == 0:
                    break
                j += 1
            blank(k + 1, j)
            i = j + len(close)
        else:
            i += 1
    return "".join(out)


def block_end(masked: str, open_idx: int) -> int:
    depth = 0
    for k in range(open_idx, len(masked)):
        ch = masked[k]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return k
    return len(masked) - 1


def find_var_block(body: str, mbody: str, name: str):
    """Find `override var NAME: Type { ... }` or `var NAME ...`. Return inner text."""
    m = re.search(r"\bvar\s+" + re.escape(name) + r"\s*:\s*[\w\?\[\]:\s]+\{", mbody)
    if not m:
        return None
    o = m.end() - 1
    e = block_end(mbody, o)
    return body[o + 1:e].strip()


def find_func_block(body: str, mbody: str, name: str):
    m = re.search(r"\bfunc\s+" + re.escape(name) + r"\s*\([^)]*\)\s*(?:->\s*[\w\?\[\]]+)?\s*\{", mbody)
    if not m:
        return None
    o = m.end() - 1
    e = block_end(mbody, o)
    return body[o + 1:e].strip("\n")


def string_literal(expr: str):
    """If expr is exactly one simple string literal, return its value."""
    expr = expr.strip()
    m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', expr, re.S)
    if m:
        return bytes(m.group(1), "utf-8").decode("unicode_escape") if "\\" in m.group(1) else m.group(1)
    return None


def parse_file(path: Path, root: Path):
    text = path.read_text(encoding="utf-8")
    masked = mask_swift(text)
    entries = []
    for m in CLASS_RE.finditer(masked):
        o = m.end() - 1
        e = block_end(masked, o)
        body = text[o + 1:e]
        mbody = masked[o + 1:e]
        cls, parent = m.group(1), m.group(2)
        entries.append({
            "class": cls, "parent": parent, "body": body, "mbody": mbody,
            "text": text[m.start():e + 1].lstrip("\n"),
        })
    return text, entries


def build(src: Path, out: Path):
    checks_dir = src / "Pareto" / "Checks"
    if not checks_dir.is_dir():
        sys.exit(f"not found: {checks_dir}")
    # Claim (group) titles from Checks.swift, as shown in the app
    claims = parse_claims(checks_dir / "Checks.swift")

    raw = []
    for path in sorted(checks_dir.rglob("*.swift")):
        _, classes = parse_file(path, src)
        for c in classes:
            uuid_expr = find_var_block(c["body"], c["mbody"], "UUID")
            if uuid_expr is None:
                continue
            uuid = string_literal(uuid_expr)
            c["uuid_expr"] = uuid_expr
            c["uuid"] = uuid
            c["path"] = path
            raw.append(c)

    parents_by_class = {c["class"]: c for c in raw}
    problems = []
    result = []
    sources_dir = out / "sources"
    if sources_dir.exists():
        shutil.rmtree(sources_dir)
    sources_dir.mkdir(parents=True)

    for c in raw:
        body, mbody = c["body"], c["mbody"]
        uuid = c["uuid"]
        if uuid is None or not UUID_RE.match(uuid):
            problems.append(f"{c['class']}: UUID is not a plain literal: {c['uuid_expr']!r}")
            continue
        rel = c["path"].relative_to(src)
        folder = c["path"].parent.name
        group = folder if folder != "Checks" else "Application Updates"
        ton_expr = find_var_block(body, mbody, "TitleON")
        toff_expr = find_var_block(body, mbody, "TitleOFF")
        market = find_var_block(body, mbody, "appMarketingName")
        market_s = string_literal(market) if market else None
        is_app = c["parent"] == "AppCheck" or "AppCheck" in c["parent"]
        title_on = title_off = None
        dynamic = False
        if ton_expr is not None:
            title_on = string_literal(ton_expr)
        elif is_app and market_s:
            title_on = f"{market_s} is up-to-date"
        if toff_expr is not None:
            title_off = string_literal(toff_expr)
        elif is_app and market_s:
            title_off = f"{market_s} has an available update"
        for label in ("on", "off"):
            expr = ton_expr if label == "on" else toff_expr
            cur = title_on if label == "on" else title_off
            if cur is None and expr is not None:
                lits = re.findall(r'"((?:[^"\\]|\\.)*)"', expr)
                plain = [x for x in lits if "\\(" not in x]
                if plain:
                    dynamic = True
                    if label == "on":
                        title_on = plain[0]
                    else:
                        title_off = plain[0]
        if title_on is None or title_off is None:
            # try simple interpolation of known literal vars
            for label, expr in (("on", ton_expr), ("off", toff_expr)):
                if expr is not None and string_literal(expr) is None:
                    dynamic = True
            problems.append(f"{c['class']}: title not a plain literal (on={ton_expr!r}, off={toff_expr!r})")
        passes = find_func_block(body, mbody, "checkPasses")
        if passes is None:
            passes = find_func_block(body, mbody, "passes")
        if passes is not None:
            passes = "\n".join(l.rstrip() for l in passes.splitlines())
            passes = re.sub(r"\n\s*\n+", "\n", passes).strip("\n")
            passes = textwrap.dedent(passes)[:2000]
        fname = f"{c['class']}.swift"
        (sources_dir / fname).write_text(
            f"// Extracted from {rel} of ParetoSecurity/pareto-mac (GPL-3.0). Class snippet only.\n" + c["text"] + "\n",
            encoding="utf-8")
        result.append({
            "uuid": uuid.lower(),
            "group": group,
            "claim": claim_for(c["class"], claims),
            "class": c["class"],
            "parent": c["parent"],
            "title_on": title_on,
            "title_off": title_off,
            "title_dynamic": dynamic,
            "file": str(rel),
            "source_snippet": f"sources/{fname}",
            "has_check_passes": passes is not None,
            "check_passes": passes,
        })

    # duplicates
    seen = {}
    for e in result:
        if e["uuid"] in seen:
            problems.append(f"duplicate uuid {e['uuid']}: {seen[e['uuid']]} / {e['class']}")
        seen[e["uuid"]] = e["class"]
    result.sort(key=lambda e: (e["group"], e["title_on"] or e["class"]))
    out.mkdir(parents=True, exist_ok=True)
    (out / "catalog.json").write_text(json.dumps({
        "source": "https://github.com/ParetoSecurity/pareto-mac",
        "count": len(result),
        "checks": result,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result, problems


def parse_claims(path: Path):
    """Map class name -> claim title from Claim(withTitle: "X", withChecks: [...])."""
    mapping = {}
    if not path.exists():
        return mapping
    text = path.read_text(encoding="utf-8")
    current = None
    in_update_list = False
    for line in text.splitlines():
        m = re.search(r'Claim\(withTitle:\s*"([^"]+)"', line)
        if m:
            current = m.group(1)
        if "static let updateChecks" in line:
            current, in_update_list = "Application Updates", True
        elif in_update_list and line.strip().startswith("]"):
            in_update_list = False
            current = None
        for cls in re.findall(r"(\w+)\.sharedInstance", line):
            if current:
                mapping.setdefault(cls, current)
    return mapping


def claim_for(cls, claims):
    return claims.get(cls)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("src", help="path to a clone of https://github.com/ParetoSecurity/pareto-mac")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="output data directory")
    a = ap.parse_args()
    result, problems = build(Path(a.src).expanduser(), Path(a.out))
    print(f"catalog: {len(result)} checks -> {a.out}/catalog.json")
    for p in problems:
        print("PROBLEM:", p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
