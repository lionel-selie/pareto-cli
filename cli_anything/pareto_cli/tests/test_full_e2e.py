"""End-to-end: runs the installed `pareto-cli` console script in a subprocess.

Uses a fake HOME, a temp PARETO_HOME and a fake defaults plist: the real defaults,
the real ~/.npmrc, the real ~/.config/uv and the real ~/.pareto-cli are never written.
The real-machine, read-only checks at the bottom are skipped when Pareto is not installed.
"""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from cli_anything.pareto_cli.tests.conftest import NPM, write_plist

CLI = shutil.which("pareto-cli")
pytestmark = pytest.mark.skipif(CLI is None, reason="pareto-cli is not installed (uv tool install -e .)")


def sh(args, env, expect=None):
    r = subprocess.run([CLI, *args], capture_output=True, text=True, env=env, timeout=120)
    if expect is not None:
        assert r.returncode == expect, (args, r.returncode, r.stdout, r.stderr)
    return r


@pytest.fixture
def sandbox(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    plist = tmp_path / "d.plist"
    write_plist(plist, {NPM: {"passes": False, "details": "- npm version could not be determined"},
                        "6f696d41-d626-480a-8ac2-d386adc346bd": {"passes": False},
                        "5cbe1cfd-ff28-4cc7-8998-5d72e608b28d": {"passes": True}})
    env = {**os.environ, "HOME": str(home), "PARETO_HOME": str(tmp_path / "state"),
           "PARETO_DEFAULTS_FILE": str(plist)}
    env.pop("PYTHONPATH", None)
    return env, home, tmp_path / "state"


def test_default_command_prints_failing(sandbox):
    env, _, _ = sandbox
    r = sh([], env, expect=0)
    assert "Package managers install new releases immediately" in r.stdout and "Terminal uses secure entry" not in r.stdout


def test_status_json_is_valid(sandbox):
    env, _, _ = sandbox
    data = json.loads(sh(["status", "--all", "--json"], env, 0).stdout)
    assert data["header"]["failing"] == 2 and {r["state"] for r in data["rows"]} >= {"PASS", "FAIL", "NO RESULT"}


def test_full_approved_cycle_in_sandbox(sandbox):
    env, home, state = sandbox
    npmrc = home / ".npmrc"
    original = "registry=https://registry.npmjs.org/\n//registry.npmjs.org/:_authToken=NOT-A-REAL-TOKEN\n"
    npmrc.write_text(original)
    real = Path.home() / ".npmrc"
    real_hash = hashlib.sha256(real.read_bytes()).hexdigest() if real.exists() else None

    dry = sh(["fix", "61bf7ef7", "--json"], env, 0)
    data = json.loads(dry.stdout)
    if (data["plan"] or {}).get("fixer") != "npmrc":
        pytest.skip("the npm fix needs npm 11.14.0 or newer on PATH (dry run offered: "
                    f"{(data['plan'] or {}).get('fixer') or data['note']})")
    plan = data["plan"]
    assert plan and "NOT-A-REAL-TOKEN" not in dry.stdout and npmrc.read_text() == original
    assert sh(["fix", "61bf7ef7", "--apply"], env).returncode == 3
    assert sh(["fix", "61bf7ef7", "--apply", "--plan", "0" * 64], env).returncode == 3
    assert npmrc.read_text() == original
    ok = sh(["fix", "61bf7ef7", "--apply", "--plan", plan["plan_id"], "--no-recheck"], env, 0)
    assert "APPLIED" in ok.stdout and "min-release-age=2" in npmrc.read_text()
    assert len(list((state / "backups").iterdir())) == 1
    assert sh(["undo", plan["plan_id"]], env, 0).returncode == 0
    assert npmrc.read_text() == original
    events = [json.loads(l)["event"] for l in (state / "audit.log").read_text().splitlines()]
    assert events.count("apply") == 1 and events.count("undo") == 1 and "apply_refused" in events
    if real_hash:
        assert hashlib.sha256(real.read_bytes()).hexdigest() == real_hash      # real ~/.npmrc untouched


def test_uv_fix_cycle_with_the_real_uv(sandbox):
    """The real uv reads the file pareto-cli writes into the sandbox HOME."""
    env, home, state = sandbox
    env = {k: v for k, v in env.items() if k != "XDG_CONFIG_HOME" and not k.startswith("UV_")}
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv is not installed")
    ver = subprocess.run([uv, "--version"], capture_output=True, text=True).stdout.split()[1]
    if tuple(int(x) for x in ver.split(".")[:3]) < (0, 9, 17):
        pytest.skip(f"uv {ver} is older than 0.9.17")
    target = home / ".config" / "uv" / "uv.toml"
    real = Path.home() / ".config" / "uv" / "uv.toml"
    real_hash = hashlib.sha256(real.read_bytes()).hexdigest() if real.exists() else None

    data = json.loads(sh(["fix", "61bf7ef7", "--json"], env, 0).stdout)
    plan = data["plan"]
    assert plan and plan["fixer"] == "uvtoml" and not target.exists()
    ok = sh(["fix", "61bf7ef7", "--apply", "--plan", plan["plan_id"], "--no-recheck"], env, 0)
    assert "APPLIED" in ok.stdout and "uv reads the new config: OK" in ok.stdout
    assert target.read_text() == 'exclude-newer = "2 days"\n'
    r = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True, env=env, cwd=home)
    assert r.returncode == 0, r.stderr
    sh(["undo", plan["plan_id"]], env, 0)
    assert not target.exists() and not (home / ".config").exists()
    if real_hash:
        assert hashlib.sha256(real.read_bytes()).hexdigest() == real_hash      # real uv.toml untouched


def test_ignore_roundtrip(sandbox):
    env, _, _ = sandbox
    assert "(none)" in sh(["ignore", "--list"], env, 0).stdout                  # new install: empty list
    sh(["ignore", "6f696d41", "--reason", "needed for remote access"], env, 0)
    out = sh(["status", "--failing"], env, 0).stdout
    assert "Screen Sharing" not in out and "hidden" in out
    assert "Screen Sharing" in sh(["status", "--failing", "--all"], env, 0).stdout
    lst = sh(["ignore", "--list"], env, 0).stdout
    assert "needed for remote access" in lst
    sh(["ignore", "--remove", "6f696d41"], env, 0)
    assert "Screen Sharing" in sh(["status", "--failing"], env, 0).stdout
    assert sh(["ignore", "6f696d41"], env).returncode == 2                         # reason is required


def test_explain_unknown_check_uses_generic_text(sandbox):
    env, _, _ = sandbox
    write_plist(Path(env["PARETO_DEFAULTS_FILE"]), {"0a076668-f8c6-4d53-b275-6806afcddca8": {"passes": False}})
    out = sh(["explain", "0a076668"], env, 0).stdout
    assert "https://paretosecurity.com/mac/checks" in out and "checkPasses" in out


def test_settings_commands_in_sandbox(sandbox):
    """1.2.0 commands through the installed script. PARETO_DEFAULTS_FILE is set, so dry runs read the
    file and every apply is refused: the real app settings are never written."""
    env, _, state = sandbox
    plist = Path(env["PARETO_DEFAULTS_FILE"])
    before = plist.read_bytes()
    data = json.loads(sh(["settings", "--json"], env, 0).stdout)
    assert {s["name"] for s in data["settings"]} == {"update-check-recent-apps", "hide-when-passing",
                                                     "alternative-colors", "skip-checks-on-events", "beta-updates"}
    assert set(data["lists"]) == {"firewall-apps", "ssh-keys", "user-accounts"}
    assert json.loads(sh(["trust", "list", "--json"], env, 0).stdout)["lists"]
    d = json.loads(sh(["set", "alternative-colors", "on", "--json"], env, 0).stdout)
    assert d["changes"] and d["plan"]["key"] == "alternativeColor" and d["plan"]["new_value"] is True
    r = sh(["set", "alternative-colors", "on", "--apply", "--plan", d["plan"]["plan_id"]], env)
    assert r.returncode == 3 and "PARETO_DEFAULTS_FILE" in r.stderr
    s = json.loads(sh(["snooze", "1d", "--json"], env, 0).stdout)
    assert s["plan"]["snooze_ms"] == 86400000
    assert sh(["snooze", "1d", "--apply", "--plan", s["plan"]["plan_id"]], env).returncode == 3
    assert sh(["set", "nope", "on"], env).returncode == 2
    assert sh(["trust", "add", "firewall-apps", "/Applications/Nothing.app"], env).returncode == 2
    assert json.loads(sh(["open", "--json"], env, 0).stdout)["pages"]          # list only, opens nothing
    assert plist.read_bytes() == before
    events = [json.loads(l)["event"] for l in (state / "audit.log").read_text().splitlines()]
    assert events.count("plan_created") == 2 and events.count("apply_refused") == 2
