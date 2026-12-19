"""Shared test fixtures. Tests never touch the real defaults, ~/.npmrc, ~/.config/uv or ~/.pareto-cli."""
import plistlib
import time

import pytest

NPM = "61bf7ef7-a3ee-4d66-a859-49c3ebeb1e7f"
UNK = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Fake HOME, fake state dir, fake defaults file. Returns a namespace."""
    home = tmp_path / "home"
    home.mkdir()
    state = tmp_path / "state"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PARETO_HOME", str(state))
    plist_path = tmp_path / "defaults.plist"
    monkeypatch.setenv("PARETO_DEFAULTS_FILE", str(plist_path))
    for v in ("PARETO_YES", "PARETO_APPROVE", "PARETO_AUTO_APPROVE", "YES"):
        monkeypatch.delenv(v, raising=False)

    class E:
        pass

    e = E()
    e.home, e.state, e.plist_path, e.tmp = home, state, plist_path, tmp_path
    e.npmrc = home / ".npmrc"
    e.uvtoml = home / ".config" / "uv" / "uv.toml"
    # By default a test sees no uv, so it never starts the real uv. test_uvfix.py fakes one.
    from cli_anything.pareto_cli.core import fixer
    monkeypatch.setattr(fixer, "detect_uv_version", lambda: None)
    monkeypatch.setattr(fixer, "uv_reads_config", lambda: (False, "uv is faked out in tests"))
    e.write_plist = lambda entries, last=None: write_plist(plist_path, entries, last)
    e.write_plist({NPM: {"passes": False, "details": "- npm version could not be determined"}})
    return e


def write_plist(path, entries, last=None):
    """entries: uuid -> dict(passes, details, enabled, age_s)"""
    now = int(time.time() * 1000)
    d = {"lastCheck": last or now}
    for uuid, v in entries.items():
        d[f"ParetoCheck-{uuid}-Passes"] = bool(v.get("passes", True))
        d[f"ParetoCheck-{uuid}-TS"] = now - int(v.get("age_s", 60)) * 1000
        if "details" in v:
            d[f"ParetoCheck-{uuid}-Details"] = v["details"]
        if "enabled" in v:
            d[f"ParetoCheck-{uuid}-Enabled"] = bool(v["enabled"])
    with open(path, "wb") as f:
        plistlib.dump(d, f)
