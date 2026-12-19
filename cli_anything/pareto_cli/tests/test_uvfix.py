"""The uv fix for check 61bf7ef7: ~/.config/uv/uv.toml needs a relative exclude-newer of 2+ days.

Rules are copied from Pareto's validateUv (PackageManagerSupplyChain.swift). All state lives in tmp
dirs; uv itself is faked here (test_full_e2e.py runs the real uv against a fake HOME).
"""
import json
import os

import pytest
from click.testing import CliRunner

from cli_anything.pareto_cli import pareto_cli
from cli_anything.pareto_cli.core import fixer, guidance
from cli_anything.pareto_cli.tests.conftest import NPM
from cli_anything.pareto_cli.utils import proc

LINE = 'exclude-newer = "2 days"'
UV = lambda: "0.14.0"  # noqa: E731
CFG_OK = lambda: (True, "")  # noqa: E731


def _plan(env, text=None, ver=UV, cfg=CFG_OK, now=None):
    if text is not None:
        env.uvtoml.parent.mkdir(parents=True, exist_ok=True)
        env.uvtoml.write_text(text)
    res = fixer.make_plan(NPM, "t", home=env.home, now=now, uv_version_fn=ver, uv_config_fn=cfg)
    assert res["ok"], res
    fixer.save_plan(res["plan"])
    return res["plan"]


def _apply(plan, ver=UV, cfg=CFG_OK):
    return fixer.apply_plan(NPM, plan["plan_id"], uv_version_fn=ver, uv_config_fn=cfg)


def _events(env):
    return [json.loads(l)["event"] for l in (env.state / "audit.log").read_text().splitlines()]


# ---------------------------------------------------------------- Pareto's rules

@pytest.mark.parametrize("text,ok", [
    ('exclude-newer = "2 days"\n', True),
    ('exclude-newer = "1 day"\n', False),
    ("exclude-newer = '7 days'\n", True),
    ('exclude-newer = "P2D"\n', True),
    ('exclude-newer = "P1W"\n', True),
    ('exclude-newer = "PT47H"\n', False),
    ('exclude-newer = "172800"\n', True),
    ('exclude-newer = "172799"\n', False),
    ('exclude-newer = "3d12h"\n', True),
    ('exclude-newer = "1 week"\n', True),
    ('exclude-newer = "2 days 3 hours"\n', False),          # Pareto reads no space after a unit
    ('exclude-newer = "2025-01-01T00:00:00Z"\n', False),    # a fixed date goes stale
    ('exclude-newer = "2 days"  # comment\n', True),
    ('# exclude-newer = "7 days"\n', False),
    ('[pip]\nexclude-newer = "7 days"\n', True),
    ('exclude-newer = ""\n[pip]\nexclude-newer = "7 days"\n', False),
    ('[tool]\nexclude-newer = "7 days"\n', False),
    ("", False),
])
def test_rules_match_pareto(text, ok):
    assert (fixer.uvtoml_problems(text) == []) is ok


def test_missing_file_is_a_problem():
    assert fixer.uvtoml_problems(None) == ["~/.config/uv/uv.toml is missing"]


# ---------------------------------------------------------------- planning

def test_plan_creates_missing_file_and_folders(env):
    plan = _plan(env)
    assert plan["fixer"] == "uvtoml"
    assert plan["ops"] == [{"op": "create_file", "path": str(env.uvtoml), "line": LINE}]
    assert plan["creates"] == {"file": str(env.uvtoml), "dirs": [str(env.home / ".config"), str(env.uvtoml.parent)]}
    assert plan["backups"] == [] and plan["state"] == {"files": {str(env.uvtoml): "absent"}, "uv_version": "0.14.0"}
    assert not env.uvtoml.parent.exists()                    # a dry run writes nothing


def test_plan_only_creates_the_folders_that_are_missing(env):
    (env.home / ".config").mkdir()
    assert _plan(env)["creates"]["dirs"] == [str(env.uvtoml.parent)]


def test_plan_adds_line_at_top_of_existing_file(env):
    plan = _plan(env, '[[index]]\nurl = "https://example.org/simple"\n')
    assert plan["ops"] == [{"op": "prepend_line", "path": str(env.uvtoml), "line": LINE}]
    assert plan["creates"] is None and plan["backups"][0]["path"] == str(env.uvtoml)


def test_plan_replaces_a_bad_top_level_value(env):
    plan = _plan(env, 'native-tls = true\nexclude-newer = "2024-01-01T00:00:00Z"\n')
    assert plan["ops"] == [{"op": "replace_line_at", "path": str(env.uvtoml), "index": 1, "line": LINE,
                            "old_value": "2024-01-01T00:00:00Z"}]


@pytest.mark.parametrize("ver,cfg,reason", [
    (UV, CFG_OK, "nothing to change"),
    (lambda: "0.9.16", CFG_OK, "older than 0.9.17"),
    (UV, lambda: (False, "error: Failed to parse"), "cannot read its configuration"),
])
def test_plan_refusals(env, ver, cfg, reason):
    if reason == "nothing to change":
        env.uvtoml.parent.mkdir(parents=True)
        env.uvtoml.write_text('exclude-newer = "7 days"\n')
    res = fixer.make_plan(NPM, "t", home=env.home, uv_version_fn=ver, uv_config_fn=cfg)
    assert not res["ok"] and reason in res["reason"]


def test_no_uv_means_no_uv_plan(env):
    res = fixer.make_plan(NPM, "t", home=env.home, uv_version_fn=lambda: None, uv_config_fn=CFG_OK)
    assert not res["ok"] and "uv" not in res["reason"]


def test_symlinked_file_is_refused(env):
    real = env.tmp / "dotfiles-uv.toml"
    real.write_text("")
    env.uvtoml.parent.mkdir(parents=True)
    env.uvtoml.symlink_to(real)
    res = fixer.make_plan(NPM, "t", home=env.home, uv_version_fn=UV, uv_config_fn=CFG_OK)
    assert not res["ok"] and "link" in res["reason"]


def test_npm_comes_first_then_uv(env):
    env.npmrc.write_text("registry=x\n")
    first = fixer.make_plan(NPM, "t", home=env.home, npm_version_fn=lambda: "12.0.0", uv_version_fn=UV,
                            uv_config_fn=CFG_OK)
    assert first["plan"]["fixer"] == "npmrc"
    second = fixer.make_plan(NPM, "t", home=env.home, npm_version_fn=lambda: "10.0.0", uv_version_fn=UV,
                             uv_config_fn=CFG_OK)
    assert second["plan"]["fixer"] == "uvtoml"


# ---------------------------------------------------------------- apply and undo

def test_create_apply_and_undo(env):
    plan = _plan(env)
    res = _apply(plan)
    assert env.uvtoml.read_text() == LINE + "\n"
    assert oct(env.uvtoml.stat().st_mode & 0o777) == "0o600"
    assert res["created"] and res["backup"] is None and res["config_ok_after"]
    assert res["before"] == {"sha256": "absent", "problems": ["~/.config/uv/uv.toml is missing"]}
    assert res["tool_check"] == {"tool": "uv", "ok": True, "message": ""}
    assert res["created_dirs"] == [str(env.home / ".config"), str(env.uvtoml.parent)]
    with pytest.raises(fixer.GateRefused, match="already applied"):
        _apply(plan)
    out = fixer.undo_plan(plan["plan_id"])
    assert out["restored_ok"] and not env.uvtoml.exists() and not (env.home / ".config").exists()
    moved = env.state / "backups" / os.path.basename(out["moved_to"])
    assert moved.read_text() == LINE + "\n"                  # undo moves the file away, it never deletes it
    assert _events(env).count("apply") == 1 and _events(env).count("undo") == 1


def test_undo_keeps_a_folder_that_holds_other_files(env):
    plan = _plan(env)
    _apply(plan)
    (env.home / ".config" / "other.conf").write_text("keep me\n")
    fixer.undo_plan(plan["plan_id"])
    assert not env.uvtoml.parent.exists() and (env.home / ".config" / "other.conf").read_text() == "keep me\n"


def test_edit_apply_and_undo_restore_bytes(env):
    old = '# my settings\n[[index]]\nurl = "https://example.org/simple"\n'
    plan = _plan(env, old)
    res = _apply(plan)
    assert env.uvtoml.read_text() == LINE + "\n" + old
    assert res["backup"] and not res["created"] and res["created_dirs"] == []
    fixer.undo_plan(plan["plan_id"])
    assert env.uvtoml.read_text() == old


def test_replace_keeps_other_lines(env):
    plan = _plan(env, 'native-tls = true\nexclude-newer = "1 day"\n[pip]\nindex-url = "x"\n')
    _apply(plan)
    assert env.uvtoml.read_text() == f'native-tls = true\n{LINE}\n[pip]\nindex-url = "x"\n'


def test_uv_rejecting_the_new_file_puts_everything_back(env):
    plan = _plan(env)
    answers = iter([(True, ""), (False, "error: Failed to parse: .config/uv/uv.toml")])
    with pytest.raises(fixer.FixReverted, match="put back"):
        _apply(plan, cfg=lambda: next(answers))
    assert not env.uvtoml.exists() and not (env.home / ".config").exists()
    assert not (env.state / "plans" / f"{plan['plan_id']}.applied").exists()
    assert "apply_reverted" in _events(env)


def test_uv_rejecting_an_edit_restores_the_old_bytes(env):
    old = 'native-tls = true\n'
    plan = _plan(env, old)
    answers = iter([(True, ""), (False, "error")])
    with pytest.raises(fixer.FixReverted):
        _apply(plan, cfg=lambda: next(answers))
    assert env.uvtoml.read_text() == old


@pytest.mark.parametrize("change", ["file", "uv", "config"])
def test_apply_refused_when_state_changed(env, change):
    plan = _plan(env)
    ver, cfg = UV, CFG_OK
    if change == "file":
        env.uvtoml.parent.mkdir(parents=True)
        env.uvtoml.write_text("")
    elif change == "uv":
        ver = lambda: "0.15.0"  # noqa: E731
    else:
        cfg = lambda: (False, "error")  # noqa: E731
    with pytest.raises(fixer.GateRefused):
        _apply(plan, ver=ver, cfg=cfg)
    assert change == "file" or not env.uvtoml.exists()
    assert "apply_refused" in _events(env)


def test_forged_target_is_refused(env):
    plan = _plan(env)
    data = json.loads((env.state / "plans" / f"{plan['plan_id']}.json").read_text())
    elsewhere = env.tmp / "elsewhere.toml"
    for o in data["ops"]:
        o["path"] = str(elsewhere)
    del data["plan_id"]
    data["plan_id"] = fixer.sha256_bytes(fixer.canonical(data))
    (env.state / "plans" / f"{data['plan_id']}.json").write_text(json.dumps(data))
    with pytest.raises(fixer.GateRefused, match="not allowed"):
        _apply(data)
    assert not elsewhere.exists()


def test_undo_refused_when_file_changed_after_apply(env):
    plan = _plan(env)
    _apply(plan)
    env.uvtoml.write_text('exclude-newer = "9 days"\n')
    with pytest.raises(fixer.GateRefused, match="changed after"):
        fixer.undo_plan(plan["plan_id"])
    assert env.uvtoml.read_text() == 'exclude-newer = "9 days"\n'


# ---------------------------------------------------------------- allow-list

@pytest.mark.parametrize("argv", [["uv", "--version"], ["uv", "cache", "dir"]])
def test_allow_list_accepts_uv_reads(argv):
    proc.check_argv(argv)


@pytest.mark.parametrize("argv", [["uv", "pip", "install", "x"], ["uv", "cache", "clean"], ["uv", "self", "update"],
                                  ["uv", "tool", "install", "x"], ["uv"], ["uv", "--version", "x"]])
def test_allow_list_refuses_other_uv_commands(argv):
    with pytest.raises(proc.CommandRefused):
        proc.check_argv(argv)


# ---------------------------------------------------------------- the CLI

@pytest.fixture
def uv_ok(monkeypatch):
    monkeypatch.setattr(fixer, "detect_uv_version", UV)
    monkeypatch.setattr(fixer, "uv_reads_config", CFG_OK)


def test_cli_dry_run_apply_and_undo(env, uv_ok):
    run = lambda *a: CliRunner().invoke(pareto_cli.cli, list(a))  # noqa: E731
    dry = run("fix", "61bf7ef7")
    assert dry.exit_code == 0 and "DRY RUN" in dry.output and "create the file" in dry.output
    assert LINE in dry.output and "Undo moves it to" in dry.output and not env.uvtoml.exists()
    plan_id = json.loads(run("fix", "61bf7ef7", "--json").output)["plan"]["plan_id"]
    ok = run("fix", "61bf7ef7", "--apply", "--plan", plan_id, "--no-recheck")
    assert ok.exit_code == 0 and "APPLIED" in ok.output and "uv reads the new config: OK" in ok.output
    assert env.uvtoml.read_text() == LINE + "\n"
    undo = run("undo", plan_id)
    assert undo.exit_code == 0 and "RESTORED" in undo.output and not env.uvtoml.exists()


def test_cli_reports_a_revert(env, monkeypatch, uv_ok):
    plan_id = json.loads(CliRunner().invoke(pareto_cli.cli, ["fix", "61bf7ef7", "--json"]).output)["plan"]["plan_id"]
    answers = iter([(True, ""), (False, "error: Failed to parse")])
    monkeypatch.setattr(fixer, "uv_reads_config", lambda: next(answers))
    r = CliRunner().invoke(pareto_cli.cli, ["fix", "61bf7ef7", "--apply", "--plan", plan_id, "--no-recheck"])
    assert r.exit_code == 1 and "REVERTED" in r.output and not env.uvtoml.exists()


def test_fix_list_shows_auto_for_uv(env, uv_ok):
    row = {"state": "FAIL", "flags": [], "title": "t"}
    fx = guidance.fixability(NPM, row, home=env.home)
    assert fx["category"] == "AUTO" and "~/.config/uv/uv.toml" in fx["note"]
