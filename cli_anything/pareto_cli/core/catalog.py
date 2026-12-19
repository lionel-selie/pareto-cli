"""Check catalog (generated from Pareto's Swift source) and id resolution."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"


class IdError(ValueError):
    pass


@lru_cache(maxsize=None)
def load_catalog(path: str | None = None) -> dict:
    p = Path(path) if path else DATA_DIR / "catalog.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    return {c["uuid"].lower(): c for c in data["checks"]}


@lru_cache(maxsize=None)
def load_fixes(path: str | None = None) -> dict:
    p = Path(path) if path else DATA_DIR / "fixes.json"
    return json.loads(p.read_text(encoding="utf-8")).get("checks", {})


def snippet_path(entry: dict) -> Path:
    return DATA_DIR / entry["source_snippet"]


def norm(s: str) -> str:
    return s.strip().lower().replace("-", "")


def _hyphenate(flat: str) -> str:
    cuts = (8, 12, 16, 20)
    out, last = [], 0
    for c in cuts:
        if len(flat) > c:
            out.append(flat[last:c])
            last = c
    out.append(flat[last:])
    return "-".join(p for p in out if p)


def display_ids(uuids, min_len: int = 8) -> dict:
    """Shortest prefix (>= min_len hex chars) that is unique among uuids.

    Returned with hyphens so it can be pasted back as an argument.
    """
    flats = {u: norm(u) for u in uuids}
    out = {}
    for u, f in flats.items():
        n = min_len
        while n < len(f) and sum(1 for g in flats.values() if g.startswith(f[:n])) > 1:
            n += 1
        out[u] = _hyphenate(f[:n])
    return out


def resolve_id(text: str, universe) -> str:
    """Return the one uuid in universe that matches text (full uuid or unique prefix)."""
    flat = norm(text)
    if len(flat) < 4 or any(ch not in "0123456789abcdef" for ch in flat):
        raise IdError(f"'{text}' is not a check id (use hex prefix of at least 4 characters)")
    uni = {norm(u): u.lower() for u in universe}
    if flat in uni:
        return uni[flat]
    hits = sorted(u for f, u in uni.items() if f.startswith(flat))
    if not hits:
        raise IdError(f"no check matches '{text}'")
    if len(hits) > 1:
        try:
            names = load_catalog()
        except OSError:
            names = {}
        listing = "; ".join(f"{h} ({names[h]['title_on']})" if h in names else h for h in hits)
        raise IdError(f"'{text}' is ambiguous: {listing}")
    return hits[0]
