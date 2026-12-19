"""Approval gate, backup/undo, audit and no-sudo tests. All state lives in tmp dirs."""
import ast
import json
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from cli_anything.pareto_cli import pareto_cli
from cli_anything.pareto_cli.core import defaults as dfl, fixer, guidance, paths
from cli_anything.pareto_cli.tests.conftest import NPM
from cli_anything.pareto_cli.utils import proc

PKG = Path(pareto_cli.__file__).resolve().parent
OLD = "registry=https://registry.npmjs.org/\n//registry.npmjs.org/:_authToken=SECRET-TOKEN-DO-NOT-PRINT\nmin-release-age=0\n"
V = lambda: "12.2.3"  # noqa: E731


def _plan(env, text=OLD, now=None, ver=V):
    env.npmrc.write_text(text)
    res = fixer.make_plan(NPM, "t", home=env.home, now=now, npm_version_fn=ver)
    assert res["ok"], res
    fixer.save_plan(res["plan"])
    return res["plan"]


@pytest.fixture
def fake_run(monkeypatch, env):
    calls = []

    def run(argv, timeout=15, env_=None, **kw):
        proc.check_argv(argv)
        calls.append(list(argv))
        if argv[:2] == ["npm", "--version"]:
            return proc.Proc(0, "12.2.3\n", "")
        if argv[0] == "open":
            from cli_anything.pareto_cli.tests.conftest import write_plist
            write_plist(env.plist_path, {NPM: {"passes": True}}, last=int(time.time() * 1000) + 7)
            return proc.Proc(0, "", "")
        return proc.Proc(127, "", "not faked")

    monkeypatch.setattr(proc, "run", run)
    monkeypatch.setattr(dfl, "SETTLE_SECONDS", 0)
    run.calls = calls
    return run


# ---------------------------------------------------------------- planning

def test_plan_contents_and_no_secret_leak(env):
    plan = _plan(env)
    assert [o["op"] for o in plan["ops"]] == ["replace_line", "append_line"]
    assert plan["ops"][0]["line"] == "min-release-age=2" and plan["ops"][1]["line"] == "save-exact=false"
    assert plan["backups"][0]["path"] == str(env.npmrc)
    assert plan["state"]["files"][str(env.npmrc)] == fixer.sha256_file(env.npmrc)
    assert plan["expires_at"] - plan["created_at"] == 1800
    assert len(plan["plan_id"]) == 64 and plan["plan_id"] == fixer.sha256_bytes(
        fixer.canonical({k: v for k, v in plan.items() if k != "plan_id"}))
    assert "SECRET-TOKEN" not in json.dumps(plan)
    assert (env.state / "plans" / f"{plan['plan_id']}.json").is_file()


@pytest.mark.parametrize("text,reason", [
    (None, "does not exist"),
    ("min-release-age=7\nsave-exact=true\n", "nothing to change"),
    ("registry=x\n", None),
])
def test_plan_feasibility(env, text, reason):
    if text is not None:
        env.npmrc.write_text(text)
    res = fixer.make_plan(NPM, "t", home=env.home, npm_version_fn=V)
    if reason:
        assert not res["ok"] and reason in res["reason"]
    else:
        assert res["ok"]


def test_plan_refuses_old_or_unknown_npm(env):
    env.npmrc.write_text("registry=x\n")
    old = fixer.make_plan(NPM, "t", home=env.home, npm_version_fn=lambda: "10.9.0")
    unk = fixer.make_plan(NPM, "t", home=env.home, npm_version_fn=lambda: None)
    assert not old["ok"] and "older than 11.14.0" in old["reason"]
    assert not unk["ok"] and "could not be determined" in unk["reason"]


def test_no_fixer_for_declined_or_dangerous_checks():
    assert set(fixer.AUTO_FIXERS) == {NPM}
    for u in ("c3aee29a-f16d-4573-a861-b3ba0d860067",   # FileVault
              "13e4dbf1-f87f-4bd9-8a82-f62044f002f4",   # screensaver
              "37dee029-605b-4aab-96b9-5438e5aa44d8",   # password after sleep
              "2e46c89a-5461-4865-a92e-3b799c12034a",   # firewall
              "d71104d6-3508-48b5-aae1-4b60e37ffde2"):  # SSH config
        assert not fixer.make_plan(u, "t")["ok"]


# ---------------------------------------------------------------- the gate

def test_apply_without_plan_is_refused_via_cli(env, fake_run):
    env.npmrc.write_text(OLD)
    r = CliRunner().invoke(pareto_cli.cli, ["fix", NPM[:8], "--apply"])
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "needs --plan" in r.output
    assert env.npmrc.read_text() == OLD
    assert not (env.state / "backups").exists()
    assert "apply_refused" in (env.state / "audit.log").read_text()


def test_dry_run_never_writes_the_target(env, fake_run):
    env.npmrc.write_text(OLD)
    r = CliRunner().invoke(pareto_cli.cli, ["fix", NPM[:8]])
    assert r.exit_code == 0 and "DRY RUN" in r.output and "--apply --plan" in r.output
    assert "SECRET-TOKEN" not in r.output
    assert env.npmrc.read_text() == OLD and not (env.state / "backups").exists()


def test_no_yes_flag_and_no_env_override(env, fake_run, monkeypatch):
    env.npmrc.write_text(OLD)
    runner = CliRunner()
    r = runner.invoke(pareto_cli.cli, ["fix", NPM[:8], "--apply", "--yes"])
    assert r.exit_code == 2 and "No such option" in r.output
    for var in ("PARETO_YES", "PARETO_APPROVE", "PARETO_AUTO_APPROVE", "PARETO_ASSUME_YES", "PARETO_HOME"):
        monkeypatch.setenv(var, "1" if var != "PARETO_HOME" else str(env.state))
    r = runner.invoke(pareto_cli.cli, ["fix", NPM[:8], "--apply"])
    assert r.exit_code == pareto_cli.EXIT_REFUSED
    assert env.npmrc.read_text() == OLD


def test_plan_option_needs_apply(env, fake_run):
    r = CliRunner().invoke(pareto_cli.cli, ["fix", NPM[:8], "--plan", "a" * 64])
    assert r.exit_code == 2 and "--apply" in r.output


def test_wrong_plan_id_refused(env):
    plan = _plan(env)
    for bad in ("0" * 64, "abc", plan["plan_id"][:11], plan["plan_id"][:-1] + ("0" if plan["plan_id"][-1] != "0" else "1")):
        with pytest.raises(fixer.GateRefused):
            fixer.apply_plan(NPM, bad, npm_version_fn=V)
    assert env.npmrc.read_text() == OLD


def test_plan_for_other_check_refused(env):
    plan = _plan(env)
    with pytest.raises(fixer.GateRefused, match="is for check"):
        fixer.apply_plan("6f696d41-d626-480a-8ac2-d386adc346bd", plan["plan_id"], npm_version_fn=V)


def test_expired_plan_refused(env):
    plan = _plan(env)
    with pytest.raises(fixer.GateRefused, match="expired"):
        fixer.apply_plan(NPM, plan["plan_id"], now=plan["created_at"] + 1801, npm_version_fn=V)
    assert env.npmrc.read_text() == OLD and not (env.state / "backups").exists()
    # inside the window it works
    fixer.apply_plan(NPM, plan["plan_id"], now=plan["created_at"] + 1799, npm_version_fn=V)


def test_state_change_invalidates_plan(env):
    plan = _plan(env)
    env.npmrc.write_text(OLD + "# someone edited this\n")
    with pytest.raises(fixer.GateRefused, match="state changed"):
        fixer.apply_plan(NPM, plan["plan_id"], npm_version_fn=V)
    with pytest.raises(fixer.GateRefused, match="state changed"):          # npm upgraded/downgraded
        env.npmrc.write_text(OLD)
        fixer.apply_plan(NPM, plan["plan_id"], npm_version_fn=lambda: "12.9.9")


def test_tampered_plan_refused(env):
    plan = _plan(env)
    f = env.state / "plans" / f"{plan['plan_id']}.json"
    data = json.loads(f.read_text())
    data["ops"][0]["line"] = "min-release-age=0"
    f.write_text(json.dumps(data))
    with pytest.raises(fixer.GateRefused, match="hash mismatch"):
        fixer.apply_plan(NPM, plan["plan_id"], npm_version_fn=V)


def test_target_outside_home_is_refused(env):
    plan = _plan(env)
    f = env.state / "plans" / f"{plan['plan_id']}.json"
    data = json.loads(f.read_text())
    other = env.tmp / "elsewhere"
    other.mkdir()
    (other / ".npmrc").write_text("x=1\n")
    for o in data["ops"]:
        o["path"] = str(other / ".npmrc")
    del data["plan_id"]
    data["plan_id"] = fixer.sha256_bytes(fixer.canonical(data))      # forged but self-consistent
    (env.state / "plans" / f"{data['plan_id']}.json").write_text(json.dumps(data))
    with pytest.raises(fixer.GateRefused, match="not allowed"):
        fixer.apply_plan(NPM, data["plan_id"], npm_version_fn=V)
    assert (other / ".npmrc").read_text() == "x=1\n"


# ---------------------------------------------------------------- apply, backup, undo, audit

def test_apply_backup_audit_undo_roundtrip(env):
    plan = _plan(env)
    before = fixer.sha256_file(env.npmrc)
    res = fixer.apply_plan(NPM, plan["plan_id"], npm_version_fn=V)
    new = env.npmrc.read_text()
    assert new == "registry=https://registry.npmjs.org/\n//registry.npmjs.org/:_authToken=SECRET-TOKEN-DO-NOT-PRINT\nmin-release-age=2\nsave-exact=false\n"
    assert res["config_ok_after"] is True and res["before"]["problems"] and not res["after"]["problems"]
    bk = Path(res["backup"])
    assert bk.parent == env.state / "backups" and bk.name.endswith("-.npmrc")
    assert fixer.sha256_file(bk) == before and bk.read_text() == OLD
    # audit: JSON lines with before/after
    lines = [json.loads(l) for l in (env.state / "audit.log").read_text().splitlines()]
    ap = [l for l in lines if l["event"] == "apply"][0]
    assert ap["before"]["sha256"] == before and ap["after"]["sha256"] == fixer.sha256_file(env.npmrc)
    assert ap["plan_id"] == plan["plan_id"] and ap["backup"] == str(bk)
    # a second apply of the same plan is refused
    with pytest.raises(fixer.GateRefused, match="already applied"):
        fixer.apply_plan(NPM, plan["plan_id"], npm_version_fn=V)
    # undo restores byte for byte
    out = fixer.undo_plan(plan["plan_id"])
    assert out["restored_ok"] and env.npmrc.read_text() == OLD
    assert any(json.loads(l)["event"] == "undo" for l in (env.state / "audit.log").read_text().splitlines())
    with pytest.raises(fixer.GateRefused, match="already undone"):
        fixer.undo_plan(plan["plan_id"])


def test_undo_refused_when_never_applied_or_file_changed(env):
    plan = _plan(env)
    with pytest.raises(fixer.GateRefused, match="never applied"):
        fixer.undo_plan(plan["plan_id"])
    fixer.apply_plan(NPM, plan["plan_id"], npm_version_fn=V)
    env.npmrc.write_text("changed after the fix\n")
    with pytest.raises(fixer.GateRefused, match="changed after"):
        fixer.undo_plan(plan["plan_id"])
    assert env.npmrc.read_text() == "changed after the fix\n"


def test_apply_keeps_file_mode_and_appends_when_key_missing(env):
    env.npmrc.write_text("registry=x")          # no trailing newline
    env.npmrc.chmod(0o600)
    res = fixer.make_plan(NPM, "t", home=env.home, npm_version_fn=V)
    fixer.save_plan(res["plan"])
    fixer.apply_plan(NPM, res["plan"]["plan_id"], npm_version_fn=V)
    assert env.npmrc.read_text() == "registry=x\nmin-release-age=2\nsave-exact=false\n"
    assert oct(env.npmrc.stat().st_mode & 0o777) == "0o600"


def test_apply_via_cli_with_recheck_reports_pareto_result(env, fake_run):
    env.npmrc.write_text(OLD)
    runner = CliRunner()
    r = runner.invoke(pareto_cli.cli, ["fix", NPM[:8], "--json"])
    plan = json.loads(r.output)["plan"]
    r = runner.invoke(pareto_cli.cli, ["fix", NPM[:8], "--apply", "--plan", plan["plan_id"], "--json"])
    assert r.exit_code == 0, r.output
    out = json.loads(r.output)
    assert out["applied"] and out["verify"]["config_rules_ok"] and out["verify"]["pareto_result"] == "PASS"
    r = runner.invoke(pareto_cli.cli, ["undo", plan["plan_id"]])
    assert r.exit_code == 0 and "RESTORED" in r.output and env.npmrc.read_text() == OLD


# ---------------------------------------------------------------- no sudo, ever

@pytest.mark.parametrize("argv", [["sudo", "ls"], ["/usr/bin/sudo", "-n", "true"], ["env", "sudo", "id"],
                                  ["doas", "ls"], ["su", "-c", "id"], ["osascript", "-e", "x"]])
def test_proc_refuses_privilege_tools(argv):
    with pytest.raises(proc.PrivilegeRefused):
        proc.run(argv)


def test_proc_refuses_shell_strings():
    with pytest.raises(ValueError):
        proc.run("sudo ls")


def test_source_never_launches_sudo_or_a_shell():
    """Static scan of every module: only utils/proc.py may start processes, and every
    proc.run() call uses a literal argv whose program is on a short allow-list."""
    allowed_programs = {"defaults", "open", "pgrep", "pkill", "npm", "uv"}
    seen = set()
    for py in PKG.rglob("*.py"):
        rel = py.relative_to(PKG).as_posix()
        if rel.startswith("tests/"):
            continue
        tree = ast.parse(py.read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                if any(n.split(".")[0] in ("subprocess", "pty", "pexpect", "commands") for n in names):
                    assert rel == "utils/proc.py", f"{rel} imports a process module"
            if isinstance(node, ast.Call):
                f = node.func
                dotted = ast.unparse(f)
                assert dotted not in ("os.system", "os.popen", "os.execv", "os.execvp", "os.spawnl"), f"{rel}: {dotted}"
                for kw in node.keywords:
                    assert not (kw.arg == "shell" and getattr(kw.value, "value", False) is True), f"{rel}: shell=True"
                if dotted == "proc.run":
                    arg = node.args[0]
                    assert isinstance(arg, ast.List) and isinstance(arg.elts[0], ast.Constant), f"{rel}: non-literal argv"
                    prog = arg.elts[0].value
                    assert prog in allowed_programs, f"{rel}: runs {prog}"
                    seen.add(prog)
    assert seen <= allowed_programs and "sudo" not in seen


def test_full_flow_never_calls_sudo(env, fake_run):
    """Behavioural: run every command; record each child process; none is privileged."""
    env.npmrc.write_text(OLD)
    runner = CliRunner()
    runner.invoke(pareto_cli.cli, ["status", "--all"])
    runner.invoke(pareto_cli.cli, ["fix", "list"])
    r = runner.invoke(pareto_cli.cli, ["fix", NPM[:8], "--json"])
    pid = json.loads(r.output)["plan"]["plan_id"]
    runner.invoke(pareto_cli.cli, ["fix", NPM[:8], "--apply", "--plan", pid])
    runner.invoke(pareto_cli.cli, ["undo", pid])
    runner.invoke(pareto_cli.cli, ["explain", "284162c2"])
    runner.invoke(pareto_cli.cli, ["fix", "284162c2"])     # SUDO-class check: prints command only
    flat = [a for c in fake_run.calls for a in c]
    assert fake_run.calls and not any(Path(a).name in proc.FORBIDDEN for a in flat)


def test_sudo_class_fix_only_prints(env, fake_run):
    env.write_plist({"284162c2-f911-4b5e-8c81-30b2cf1ba73f": {"passes": False}})
    r = CliRunner().invoke(pareto_cli.cli, ["fix", "284162c2"])
    assert r.exit_code == 0 and "sudo softwareupdate" in r.output and "never runs sudo" in r.output
    assert not (env.state / "plans").exists() or not list((env.state / "plans").glob("*.json"))
    r = CliRunner().invoke(pareto_cli.cli, ["fix", "284162c2", "--apply", "--plan", "f" * 64])
    assert r.exit_code == pareto_cli.EXIT_REFUSED
    assert guidance.fixability("284162c2-f911-4b5e-8c81-30b2cf1ba73f", None)["category"] == "SUDO"
