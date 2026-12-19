"""disable / enable: approval gate, backup, quit/write/relaunch order, undo, allow-list.

Nothing here touches the real Pareto defaults or the real app. A fake Mac replaces proc.run:
it keeps a plist file, a running/not-running flag and a call log. The REAL allow-list
(proc.check_argv) runs on every call, so a forbidden command fails the test.
"""
import json
import plistlib
import re
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from cli_anything.pareto_cli import pareto_cli
from cli_anything.pareto_cli.core import defaults as dfl, fixer, paths, toggle
from cli_anything.pareto_cli.tests.conftest import NPM, UNK, write_plist
from cli_anything.pareto_cli.utils import proc

ON = "5cbe1cfd-ff28-4cc7-8998-5d72e608b28d"       # passing, no Enabled key (= enabled)
OTHER = "6f696d41-d626-480a-8ac2-d386adc346bd"    # a second catalog check
DOMAIN = "niteo.co.Pareto"
KEY = lambda u: f"ParetoCheck-{u}-Enabled"        # noqa: E731


class FakeMac:
    def __init__(self, env):
        self.env = env
        self.running = True
        self.pid = 4000
        self.ignore_sigterm = False
        self.restore_old_on_launch = None      # dict key->value the "app" writes back at launch
        self.violations = []
        self.calls = []

    # plist helpers
    def plist(self):
        return plistlib.loads(self.env.plist_path.read_bytes())

    def save(self, d):
        self.env.plist_path.write_bytes(plistlib.dumps(d))

    def __call__(self, argv, timeout=15, env=None):
        proc.check_argv(argv)                  # the real allow-list
        self.calls.append(list(argv))
        prog, rest = argv[0], argv[1:]
        if prog == "defaults":
            if rest[0] == "export":
                if rest[2] == "-":
                    return proc.Proc(0, plistlib.dumps(self.plist(), fmt=plistlib.FMT_XML).decode(), "")
                Path(rest[2]).write_bytes(self.env.plist_path.read_bytes())
                return proc.Proc(0, "", "")
            if self.running:
                self.violations.append(list(argv))     # a write while the app runs can be overwritten
            d = self.plist()
            if rest[0] == "write":
                d[rest[2]] = (rest[4] == "true")
            else:
                if rest[2] not in d:
                    return proc.Proc(1, "", "does not exist")
                del d[rest[2]]
            self.save(d)
            return proc.Proc(0, "", "")
        if prog == "pgrep":
            return proc.Proc(0, f"{self.pid}\n", "") if self.running else proc.Proc(1, "", "")
        if prog == "pkill":
            if not self.ignore_sigterm:
                self.running = False
            return proc.Proc(0, "", "")
        if prog == "open" and rest[0] == "-a":
            self.running = True
            self.pid += 1
            if self.restore_old_on_launch:
                d = self.plist()
                d.update(self.restore_old_on_launch)
                self.save(d)
            return proc.Proc(0, "", "")
        if prog == "open":
            d = self.plist()
            if self.running:
                d["lastCheck"] = int(d["lastCheck"]) + 7
                self.save(d)
            return proc.Proc(0, "", "")
        if prog == "npm":
            return proc.Proc(0, "12.2.3\n", "")
        raise AssertionError(argv)

    def progs(self):
        return [c[0] for c in self.calls]

    def mutating(self):
        return [c for c in self.calls if c[0] in ("pkill",) or c[:2] in (["defaults", "write"], ["defaults", "delete"])
                or c[:2] == ["open", "-a"]]


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(dfl, "SETTLE_SECONDS", 0)


@pytest.fixture
def mac(env, monkeypatch):
    monkeypatch.delenv("PARETO_DEFAULTS_FILE")            # everything goes through the fake `defaults export`
    write_plist(env.plist_path, {ON: {"passes": True}, OTHER: {"passes": False}, NPM: {"passes": False, "enabled": False}})
    m = FakeMac(env)
    monkeypatch.setattr(proc, "run", m)
    return m


def invoke(*args):
    return CliRunner().invoke(pareto_cli.cli, list(args))


def make(mac, action, uuid, ctx=None):
    r = invoke(action, uuid[:8], "--json")
    assert r.exit_code == 0, r.output
    data = json.loads(r.output)
    return data["plan"]


def forge(env, plan, **changes):
    """Self-consistent forged plan: valid hash, saved under its own id."""
    d = {k: v for k, v in plan.items() if k != "plan_id"}
    for k, v in changes.items():
        if k == "state":
            d["state"] = {**d["state"], **v}
        else:
            d[k] = v
    d["plan_id"] = fixer.sha256_bytes(fixer.canonical(d))
    (env.state / "plans" / f"{d['plan_id']}.json").write_text(json.dumps(d))
    return d["plan_id"]


# ---------------------------------------------------------------- dry runs

def test_disable_dry_run_shows_change_and_downside_and_writes_nothing(env, mac):
    before = env.plist_path.read_bytes()
    r = invoke("disable", ON[:8])
    assert r.exit_code == 0, r.output
    for text in ("DRY RUN: nothing was changed", KEY(ON), "old value:  absent (counts as enabled)", "new value:  false",
                 "DOWNSIDE", "will not warn you", "--apply --plan", "pareto-cli undo", "SIGTERM"):
        assert text in r.output, text
    assert env.plist_path.read_bytes() == before and not mac.mutating()
    plans = list((env.state / "plans").glob("*.json"))
    assert len(plans) == 1
    plan = json.loads(plans[0].read_text())
    assert plan["plan_id"] == plans[0].stem and len(plan["plan_id"]) == 64
    assert plan["plan_id"] == fixer.sha256_bytes(fixer.canonical({k: v for k, v in plan.items() if k != "plan_id"}))
    assert plan["expires_at"] - plan["created_at"] == 1800
    assert (plan["key"], plan["old_value"], plan["new_value"], plan["domain"]) == (KEY(ON), None, False, DOMAIN)
    assert not (env.state / "backups").exists()


def test_enable_dry_run_of_disabled_check(env, mac):
    r = invoke("enable", NPM[:8])
    assert r.exit_code == 0 and "old value:  false" in r.output and "new value:  true" in r.output
    assert "DOWNSIDE" not in r.output and not mac.mutating()


def test_dry_run_says_when_app_is_not_running(env, mac):
    mac.running = False
    r = invoke("disable", ON[:8])
    assert "is not running now" in r.output and "will NOT start the app" in r.output


@pytest.mark.parametrize("action,uuid,word", [("enable", ON, "already enabled"), ("disable", NPM, "already disabled")])
def test_nothing_to_change_saves_no_plan(env, mac, action, uuid, word):
    r = invoke(action, uuid[:8])
    assert r.exit_code == 0 and "nothing to change" in r.output and word in r.output
    assert not (env.state / "plans").exists() or not list((env.state / "plans").glob("*.json"))
    assert not mac.mutating()
    r = invoke(action, uuid[:8], "--json")
    assert json.loads(r.output)["changes"] is False


def test_enable_with_explicit_true_key_is_nothing_to_change(env, mac):
    d = mac.plist()
    d[KEY(ON)] = True
    mac.save(d)
    assert "nothing to change" in invoke("enable", ON[:8]).output


def test_unknown_and_ambiguous_ids_refused(env, mac):
    for bad in ("zzzz", "00000000", "abc"):
        r = invoke("disable", bad)
        assert r.exit_code == 2, r.output
    assert not mac.mutating()
    assert not (env.state / "plans").exists()


def test_result_uuid_outside_catalog_refused(env, mac):
    write_plist(env.plist_path, {UNK: {"passes": False}, ON: {"passes": True}})
    r = invoke("disable", UNK[:8])
    assert r.exit_code == 2 and "not a check in the catalog" in r.output


# ---------------------------------------------------------------- the gate

def test_apply_without_plan_refused(env, mac):
    for action in ("disable", "enable"):
        r = invoke(action, ON[:8], "--apply")
        assert r.exit_code == pareto_cli.EXIT_REFUSED and "needs --plan" in r.output
    assert not mac.mutating() and not (env.state / "backups").exists()
    assert "apply_refused" in (env.state / "audit.log").read_text()


def test_no_yes_flag_and_no_env_override(env, mac, monkeypatch):
    for var in ("PARETO_YES", "PARETO_APPROVE", "PARETO_AUTO_APPROVE", "PARETO_ASSUME_YES"):
        monkeypatch.setenv(var, "1")
    assert invoke("disable", ON[:8], "--apply", "--yes").exit_code == 2
    assert invoke("enable", NPM[:8], "--apply", "--yes").exit_code == 2
    r = invoke("disable", ON[:8], "--apply")
    assert r.exit_code == pareto_cli.EXIT_REFUSED and not mac.mutating()


def test_plan_option_needs_apply(env, mac):
    r = invoke("disable", ON[:8], "--plan", "a" * 64)
    assert r.exit_code == 2 and "--apply" in r.output


def test_wrong_plan_ids_refused(env, mac):
    plan = make(mac, "disable", ON)
    p = plan["plan_id"]
    for bad in ("0" * 64, "abc", p[:11], p[:-1] + ("0" if p[-1] != "0" else "1")):
        r = invoke("disable", ON[:8], "--apply", "--plan", bad)
        assert r.exit_code == pareto_cli.EXIT_REFUSED, bad
    assert not mac.mutating()


def test_plan_for_another_check_or_action_refused(env, mac):
    plan = make(mac, "disable", ON)
    p = plan["plan_id"]
    r = invoke("disable", OTHER[:8], "--apply", "--plan", p)
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "is for check" in r.output
    r = invoke("enable", ON[:8], "--apply", "--plan", p)
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "'disable' plan, not 'enable'" in r.output
    r = invoke("fix", ON[:8], "--apply", "--plan", p)
    assert r.exit_code == pareto_cli.EXIT_REFUSED
    with pytest.raises(fixer.GateRefused, match="not a fix plan"):
        fixer.apply_plan(ON, p)
    assert not mac.mutating()


def test_expired_plan_refused(env, mac):
    plan = make(mac, "disable", ON)
    with pytest.raises(fixer.GateRefused, match="expired"):
        toggle.apply_plan("disable", ON, plan["plan_id"], now=plan["created_at"] + 1801)
    assert not mac.mutating() and not (env.state / "backups").exists()
    res = toggle.apply_plan("disable", ON, plan["plan_id"], now=plan["created_at"] + 1799)   # inside the window
    assert res["ok"]


def test_state_change_invalidates_plan(env, mac):
    plan = make(mac, "disable", ON)
    d = mac.plist()
    d[KEY(ON)] = True                      # someone set the key (e.g. in the app) after the dry run
    mac.save(d)
    r = invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "state changed" in r.output
    assert not mac.mutating()
    d[KEY(ON)] = False
    mac.save(d)
    assert "state changed" in invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"]).output


def test_edited_plan_refused(env, mac):
    plan = make(mac, "disable", ON)
    f = env.state / "plans" / f"{plan['plan_id']}.json"
    data = json.loads(f.read_text())
    data["new_value"] = True
    f.write_text(json.dumps(data))
    r = invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "hash mismatch" in r.output
    assert not mac.mutating()


@pytest.mark.parametrize("changes,msg", [
    ({"domain": "com.apple.finder"}, "domain"),
    ({"key": f"ParetoCheck-{ON}-Passes"}, "key"),
    ({"key": f"ParetoCheck-{OTHER}-Enabled"}, "key"),
    ({"key": "ParetoCheck-11111111-2222-3333-4444-555555555555-Enabled"}, "key"),
    ({"key": f"ParetoCheck-{ON}-Enabled; rm -rf ~"}, "key"),
    ({"key": "AppleShowAllFiles"}, "key"),
    ({"new_value": True}, "new value"),
    ({"new_value": "false"}, "new value"),
    ({"state": {"key": "lastCheck"}}, "domain and key"),
    ({"state": {"domain": "com.apple.finder"}}, "domain and key"),
    ({"kind": "fix"}, "not a disable plan"),
    ({"check_uuid": "11111111-2222-3333-4444-555555555555"}, "is for check"),
])
def test_forged_self_consistent_plans_refused(env, mac, changes, msg):
    plan = make(mac, "disable", ON)
    forged = forge(env, plan, **changes)
    with pytest.raises(fixer.GateRefused, match=msg):
        toggle.apply_plan("disable", ON, forged)
    r = invoke("disable", ON[:8], "--apply", "--plan", forged)
    assert r.exit_code == pareto_cli.EXIT_REFUSED
    assert not mac.mutating() and not (env.state / "backups").exists()
    assert "apply_refused" in (env.state / "audit.log").read_text()


def test_forged_plan_for_check_outside_catalog_refused(env, mac):
    plan = make(mac, "disable", ON)
    forged = forge(env, plan, check_uuid=UNK, key=KEY(UNK), state={"key": KEY(UNK)})
    with pytest.raises(fixer.GateRefused, match="not in the catalog"):
        toggle.apply_plan("disable", UNK, forged)
    assert not mac.mutating()


def test_defaults_file_override_blocks_apply(env, mac, monkeypatch):
    plan = make(mac, "disable", ON)
    monkeypatch.setenv("PARETO_DEFAULTS_FILE", str(env.plist_path))
    r = invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "PARETO_DEFAULTS_FILE" in r.output
    assert not mac.mutating()


# ---------------------------------------------------------------- allow-list in proc.py

@pytest.mark.parametrize("argv", [
    ["defaults", "write", DOMAIN, KEY(ON), "-bool", "false"],
    ["defaults", "write", DOMAIN, KEY(ON), "-bool", "true"],
    ["defaults", "delete", DOMAIN, KEY(ON)],
    ["defaults", "export", DOMAIN, "-"],
    ["defaults", "export", DOMAIN, "/tmp/x.plist"],
    ["pkill", "-x", "Pareto Security"], ["pgrep", "-x", "Pareto Security"],
    ["open", "-a", "Pareto Security"], ["open", "paretosecurity://runChecks"],
])
def test_allow_list_accepts_exact_commands(argv):
    proc.check_argv(argv)


@pytest.mark.parametrize("argv", [
    ["defaults", "write", "com.apple.finder", KEY(ON), "-bool", "false"],            # other domain
    ["defaults", "write", DOMAIN, f"ParetoCheck-{ON}-Passes", "-bool", "false"],     # other key
    ["defaults", "write", DOMAIN, "lastCheck", "-int", "1"],
    ["defaults", "write", DOMAIN, KEY(ON), "-string", "false"],                      # other type
    ["defaults", "write", DOMAIN, KEY(ON).upper(), "-bool", "false"],
    ["defaults", "write", DOMAIN, "ParetoCheck-xyz-Enabled", "-bool", "false"],
    ["defaults", "delete", DOMAIN],                                                  # whole domain
    ["defaults", "delete", DOMAIN, "lastCheck"],
    ["defaults", "delete", "com.apple.finder", KEY(ON)],
    ["defaults", "import", DOMAIN, "/tmp/x.plist"],
    ["defaults", "export", "com.apple.finder", "-"],
    ["defaults", "export", DOMAIN, "relative.plist"],
    ["pkill", "-9", "-x", "Pareto Security"], ["pkill", "-KILL", "-x", "Pareto Security"],
    ["pkill", "-x", "Finder"], ["pkill", "Pareto Security"], ["pkill", "-f", "Pareto"],
    ["killall", "Pareto Security"], ["kill", "-9", "1"],
    ["open", "-a", "Safari"], ["open", "https://example.com"], ["open", "paretosecurity://other"],
    ["open", "-a", "Pareto Security", "--args", "x"],
    ["rm", "-rf", "/"], ["sh", "-c", "true"], ["env", "true"], ["launchctl", "list"],
])
def test_allow_list_refuses_everything_else(argv):
    with pytest.raises(proc.CommandRefused):
        proc.check_argv(argv)


@pytest.mark.parametrize("argv", [["sudo", "defaults", "write", DOMAIN, KEY(ON), "-bool", "false"],
                                  ["/usr/bin/sudo", "pkill", "-x", "Pareto Security"],
                                  ["osascript", "-e", 'quit app "Pareto Security"'], ["doas", "true"], ["su", "-c", "x"]])
def test_privilege_tools_still_banned(argv):
    with pytest.raises(proc.PrivilegeRefused):
        proc.check_argv(argv)


# ---------------------------------------------------------------- apply, backup, undo

def test_disable_apply_order_backup_audit_and_undo_roundtrip(env, mac):
    orig = mac.plist()
    plan = make(mac, "disable", ON)
    mac.calls.clear()
    r = invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 0, r.output
    assert "APPLIED." in r.output and "was running (pid 4000)" in r.output and "opened again (pid 4001)" in r.output
    assert "wanted false" in r.output and "lastCheck" in r.output
    # order: backup -> quit -> write (app not running) -> relaunch -> runChecks
    steps = [c for c in mac.calls if c[0] in ("pkill",) or c[:2] in (["defaults", "write"], ["open", "-a"])
             or c[:2] == ["defaults", "export"] and c[3] != "-" or c == ["open", "paretosecurity://runChecks"]]
    assert [s[0] + (" " + s[1] if s[0] in ("defaults", "open") else "") for s in steps] == [
        "defaults export", "pkill", "defaults write", "open -a", "open paretosecurity://runChecks"]
    assert steps[2] == ["defaults", "write", DOMAIN, KEY(ON), "-bool", "false"]
    assert steps[1] == ["pkill", "-x", "Pareto Security"]
    assert mac.violations == []                                    # nothing written while the app ran
    assert mac.plist()[KEY(ON)] is False and mac.running
    # backup = full domain as it was before
    backups = list((env.state / "backups").glob("*-niteo.co.Pareto.plist"))
    assert len(backups) == 1 and re.fullmatch(r"\d{8}T\d{6}Z-niteo\.co\.Pareto\.plist", backups[0].name)
    assert plistlib.loads(backups[0].read_bytes()) == orig and KEY(ON) not in plistlib.loads(backups[0].read_bytes())
    assert oct(backups[0].stat().st_mode & 0o777) == "0o600"
    # audit
    ev = [json.loads(l) for l in (env.state / "audit.log").read_text().splitlines()]
    ap = [e for e in ev if e["event"] == "toggle_apply"][0]
    assert ap["before"] is None and ap["after"] is False and ap["backup"] == str(backups[0]) and ap["verified"]
    # status agrees
    assert "DISABLED" in invoke("status", "--all").output
    # second apply of the same plan refused
    assert invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"]).exit_code == pareto_cli.EXIT_REFUSED
    # undo: key was absent -> deleted again
    mac.calls.clear()
    r = invoke("undo", plan["plan_id"])
    assert r.exit_code == 0 and "RESTORED" in r.output, r.output
    assert KEY(ON) not in mac.plist() and mac.violations == []
    assert ["defaults", "delete", DOMAIN, KEY(ON)] in mac.calls and ["pkill", "-x", "Pareto Security"] in mac.calls
    assert ["open", "-a", "Pareto Security"] in mac.calls
    assert any(json.loads(l)["event"] == "toggle_undo" for l in (env.state / "audit.log").read_text().splitlines())
    assert len(list((env.state / "backups").glob("*-niteo.co.Pareto.plist"))) == 2    # undo backs up too
    assert "already undone" in invoke("undo", plan["plan_id"]).output


def test_enable_apply_and_undo_restores_false(env, mac):
    plan = make(mac, "enable", NPM)
    r = invoke("enable", NPM[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 0, r.output
    assert mac.plist()[KEY(NPM)] is True
    assert ["defaults", "write", DOMAIN, KEY(NPM), "-bool", "true"] in mac.calls
    r = invoke("undo", plan["plan_id"])
    assert r.exit_code == 0 and mac.plist()[KEY(NPM)] is False
    assert ["defaults", "write", DOMAIN, KEY(NPM), "-bool", "false"] in mac.calls


def test_other_keys_untouched_by_apply_and_undo(env, mac):
    orig = mac.plist()
    plan = make(mac, "disable", ON)
    invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    after = mac.plist()
    changed = {k for k in set(orig) | set(after) if orig.get(k) != after.get(k)}
    assert changed <= {KEY(ON), "lastCheck"}
    invoke("undo", plan["plan_id"])
    changed = {k for k in set(orig) | set(after) if orig.get(k) != mac.plist().get(k)}
    assert changed <= {"lastCheck"}


def test_app_not_running_is_not_started(env, mac):
    mac.running = False
    plan = make(mac, "disable", ON)
    r = invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 0 and "was not running; not started" in r.output
    assert mac.plist()[KEY(ON)] is False and mac.running is False
    assert not any(c[0] == "pkill" or c[:2] == ["open", "-a"] or c == ["open", "paretosecurity://runChecks"] for c in mac.calls)
    r = invoke("undo", plan["plan_id"])
    assert r.exit_code == 0 and KEY(ON) not in mac.plist() and mac.running is False


def test_app_that_will_not_quit_blocks_the_write_and_is_not_force_killed(env, mac, monkeypatch):
    monkeypatch.setattr(toggle, "QUIT_TIMEOUT", 0)
    mac.ignore_sigterm = True
    plan = make(mac, "disable", ON)
    r = invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 1 and "did not quit" in r.output and "no force-kill" in r.output
    assert KEY(ON) not in mac.plist() and not any(c[:2] == ["defaults", "write"] for c in mac.calls)
    assert [c for c in mac.calls if c[0] == "pkill"] == [["pkill", "-x", "Pareto Security"]]
    assert not (env.state / "plans" / f"{plan['plan_id']}.applied").exists()
    assert "toggle_failed" in (env.state / "audit.log").read_text()


def test_app_that_writes_old_value_back_is_reported_not_hidden(env, mac):
    mac.restore_old_on_launch = {KEY(ON): True}
    plan = make(mac, "disable", ON)
    r = invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 1 and "APPLIED WITH PROBLEMS" in r.output and "wrote its old value back" in r.output
    ap = [json.loads(l) for l in (env.state / "audit.log").read_text().splitlines() if '"toggle_apply"' in l][0]
    assert ap["ok"] is False and ap["verified"] is False


def test_undo_refused_when_never_applied_or_value_changed(env, mac):
    plan = make(mac, "disable", ON)
    r = invoke("undo", plan["plan_id"])
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "never applied" in r.output
    invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    d = mac.plist()
    d[KEY(ON)] = True
    mac.save(d)
    mac.calls.clear()
    r = invoke("undo", plan["plan_id"])
    assert r.exit_code == pareto_cli.EXIT_REFUSED and "changed after apply" in r.output
    assert not mac.mutating()


def test_undo_of_forged_applied_record_refused(env, mac):
    plan = make(mac, "disable", ON)
    invoke("disable", ON[:8], "--apply", "--plan", plan["plan_id"])
    mk = env.state / "plans" / f"{plan['plan_id']}.applied"
    rec = json.loads(mk.read_text())
    rec["key"] = "lastCheck"
    mk.write_text(json.dumps(rec))
    mac.calls.clear()
    assert invoke("undo", plan["plan_id"]).exit_code == pareto_cli.EXIT_REFUSED
    assert not mac.mutating()


def test_fix_plan_still_undoes_through_the_same_command(env, mac):
    """undo routes by plan kind; a fix plan still goes to the fix code."""
    env.npmrc.write_text("registry=x\n")
    write_plist(env.plist_path, {NPM: {"passes": False}})            # check enabled and failing
    r = invoke("fix", NPM[:8], "--json")
    plan = json.loads(r.output)["plan"]
    assert invoke("fix", NPM[:8], "--apply", "--plan", plan["plan_id"], "--no-recheck").exit_code == 0
    assert "RESTORED" in invoke("undo", plan["plan_id"]).output and env.npmrc.read_text() == "registry=x\n"


# ---------------------------------------------------------------- no sudo, ever

def test_toggle_flow_never_calls_sudo_and_only_writes_the_enabled_key(env, mac):
    for action, u in (("disable", ON), ("enable", NPM)):
        plan = make(mac, action, u)
        invoke(action, u[:8], "--apply", "--plan", plan["plan_id"])
        invoke("undo", plan["plan_id"])
    flat = [a for c in mac.calls for a in c]
    assert mac.calls and not any(Path(a).name in proc.FORBIDDEN for a in flat)
    for c in mac.calls:
        if c[:2] in (["defaults", "write"], ["defaults", "delete"]):
            assert c[2] == DOMAIN and proc.ENABLED_KEY_RE.match(c[3])
        assert c[0] in {"defaults", "pgrep", "pkill", "open", "npm"}
    assert mac.violations == []


def test_toggle_source_has_no_process_or_shell_use():
    src = Path(toggle.__file__).read_text()
    for bad in ("subprocess", "os.system", "shell=True", "sudo", "osascript", "kill -9", "pkill\", \"-9"):
        assert bad not in src, bad
    assert "-KILL" not in src
