"""1.2.0: settings, set, snooze, resume, trust, app, open, and undo for these plans.

A fake Mac replaces proc.run (see test_toggle.FakeMac). It runs the REAL allow-list on every call.
Nothing here touches the real Pareto settings or the real app.
"""
import json
import plistlib
import time

import pytest
from click.testing import CliRunner

from cli_anything.pareto_cli import pareto_cli
from cli_anything.pareto_cli.core import appctl, appsettings, appwrite, fixer, paths
from cli_anything.pareto_cli.tests.conftest import write_plist
from cli_anything.pareto_cli.tests.test_toggle import FakeMac, _fast  # noqa: F401  (autouse fixture)
from cli_anything.pareto_cli.utils import proc

D = proc.DOMAIN
FW = appsettings.FIREWALL_EXCEPTIONS
SSH = appsettings.SSH_KEYS
USERS = appsettings.UNUSED_USERS
TAILSCALE = "/Library/SystemExtensions/76B19282/io.tailscale.ipn.macsys.network-extension.systemextension"
OTHER_APP = "/Applications/Other App.app"
SECRET = "SECRET-TEAM-TOKEN-123"
UUID = "2e46c89a-5461-4865-a92e-3b799c12034a"


class Mac(FakeMac):
    """FakeMac plus -int / -array writes, app URL commands, and an app version."""

    def __init__(self, env, app):
        super().__init__(env)
        self.app = app
        self.update_to = None
        self.opened = []

    def set_version(self, v):
        (self.app / "Contents").mkdir(parents=True, exist_ok=True)
        (self.app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": v}))

    def __call__(self, argv, timeout=15, env=None):
        if argv[:2] == ["defaults", "write"] and len(argv) > 4 and argv[4] in ("-int", "-array"):
            proc.check_argv(argv)
            self.calls.append(list(argv))
            if self.running:
                self.violations.append(list(argv))
            d = self.plist()
            d[argv[3]] = int(argv[5]) if argv[4] == "-int" else list(argv[5:])
            self.save(d)
            return proc.Proc(0, "", "")
        if argv[0] == "open" and len(argv) == 2 and argv[1] != proc.URL_RUN_CHECKS:
            proc.check_argv(argv)
            self.calls.append(list(argv))
            self.opened.append(argv[1])
            if argv[1] == proc.URL_UPDATE and self.update_to:
                self.set_version(self.update_to)
            return proc.Proc(0, "", "")
        return super().__call__(argv, timeout, env)


@pytest.fixture
def m(env, monkeypatch, tmp_path):
    monkeypatch.delenv("PARETO_DEFAULTS_FILE")
    write_plist(env.plist_path, {
        FW: {"passes": False, "details": f"- {TAILSCALE}\n- {OTHER_APP}"},
        SSH: {"passes": False, "details": "- /Users/x/.ssh/id_work"},
        USERS: {"passes": False, "details": "* [FAIL] olduser: not used in 30 days\n* [PASS] me: used today"},
    })
    d = plistlib.loads(env.plist_path.read_bytes())
    d.update({"teamAuth": SECRET, "teamID": "team-1", "license": "lic-1", "ignoredUserAccounts": ["windscribe"],
              "alternativeColor": False, "snoozeTime": 0})
    env.plist_path.write_bytes(plistlib.dumps(d))
    (env.home / ".ssh").mkdir()
    (env.home / ".ssh" / "id_home.pub").write_text("ssh-ed25519 AAAA test\n")
    app = tmp_path / "Pareto Security.app"
    monkeypatch.setattr(paths, "APP_PATH", app)
    mac = Mac(env, app)
    mac.set_version("1.55.0")
    monkeypatch.setattr(proc, "run", mac)
    monkeypatch.setattr(appctl, "QUIT_TIMEOUT", 0.05)
    monkeypatch.setattr(appwrite, "QUIT_TIMEOUT", 0.05)
    return mac


def invoke(*args):
    return CliRunner().invoke(pareto_cli.cli, list(args))


def dry(*args):
    r = invoke(*args, "--json")
    assert r.exit_code == 0, r.output
    return json.loads(r.output)


def plan_of(*args):
    data = dry(*args)
    assert data["changes"], data
    return data["plan"]


def apply(*args):
    return invoke(*args)


def key(mac, k):
    return mac.plist().get(k)


def forge(env, plan, **changes):
    d = {k: v for k, v in plan.items() if k != "plan_id"}
    for k, v in changes.items():
        if k == "state":
            d["state"] = {**d["state"], **v}
        else:
            d[k] = v
    d["plan_id"] = fixer.sha256_bytes(fixer.canonical(d))
    (env.state / "plans" / f"{d['plan_id']}.json").write_text(json.dumps(d))
    return d["plan_id"]


def audit_events(env):
    p = env.state / "audit.log"
    return [json.loads(x)["event"] for x in p.read_text().splitlines()] if p.exists() else []


# ---------------------------------------------------------------- allow-list

ALLOWED = [
    ["defaults", "write", D, "alternativeColor", "-bool", "true"],
    ["defaults", "write", D, "showBeta", "-bool", "false"],
    ["defaults", "write", D, "snoozeTime", "-int", "0"],
    ["defaults", "write", D, "snoozeTime", "-int", "1797715680305"],
    ["defaults", "write", D, "ignoredFirewallApps", "-array", "/Applications/Tail scale.app"],
    ["defaults", "write", D, "ignoredUserAccounts", "-array"],
    ["defaults", "delete", D, "showBeta"],
    ["defaults", "delete", D, "ignoredSSHKeys"],
    ["defaults", "delete", D, "snoozeTime"],
    ["open", "paretosecurity://showMenu"],
    ["open", "paretosecurity://logs"],
    ["open", "paretosecurity://update"],
    ["open", "https://paretosecurity.com/docs/mac"],
    ["open", f"https://paretosecurity.com/check/{UUID}"],
    ["open", "x-apple.systempreferences:com.apple.LoginItems-Settings.extension"],
    ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_FullDisk"],
]

REFUSED = [
    ["defaults", "write", D, "teamAuth", "-string", "x"],
    ["defaults", "write", D, "license", "-bool", "true"],
    ["defaults", "write", D, "isTeamOwner", "-bool", "true"],
    ["defaults", "delete", D, "teamID"],
    ["defaults", "delete", D, "lastCheck"],
    ["defaults", "delete", D, "userEmail"],
    ["defaults", "write", D, "alternativeColor", "-int", "1"],
    ["defaults", "write", D, "alternativeColor", "-bool", "yes"],
    ["defaults", "write", D, "snoozeTime", "-int", "-5"],
    ["defaults", "write", D, "snoozeTime", "-int", "12345678901234567"],
    ["defaults", "write", D, "snoozeTime", "-bool", "true"],
    ["defaults", "write", D, "ignoredFirewallApps", "-array", "-dict"],
    ["defaults", "write", D, "ignoredFirewallApps", "-array", "a\nb"],
    ["defaults", "write", D, "ignoredFirewallApps", "-array", " padded"],
    ["defaults", "write", D, "ignoredFirewallApps", "-array-add", "x"],
    ["defaults", "write", D, "ignoredFirewallApps", "-string", "x"],
    ["defaults", "write", "other.domain", "alternativeColor", "-bool", "true"],
    ["defaults", "write", D, "ignoredSSHKeys", "-array", *[f"k{i}" for i in range(501)]],
    ["open", "paretosecurity://reset"],
    ["open", "paretosecurity://linkDevice?invite=x"],
    ["open", "paretosecurity://showBeta"],
    ["open", "paretosecurity://showMenu", "extra"],
    ["open", f"https://paretosecurity.com/check/{UUID}?details=x"],
    ["open", "https://evil.example.com/docs/mac"],
    ["open", "-a", "Terminal"],
]


@pytest.mark.parametrize("argv", ALLOWED, ids=lambda a: " ".join(a)[:70])
def test_allow_list_accepts_new_shapes(argv):
    proc.check_argv(argv)


@pytest.mark.parametrize("argv", REFUSED, ids=lambda a: " ".join(a)[:70])
def test_allow_list_refuses(argv):
    with pytest.raises((proc.CommandRefused, proc.PrivilegeRefused, ValueError)):
        proc.check_argv(argv)


# ---------------------------------------------------------------- read

def test_settings_json_shows_values_and_never_team_secrets(env, m):
    r = invoke("settings", "--json")
    assert r.exit_code == 0, r.output
    assert SECRET not in r.output and "team-1" not in r.output and "lic-1" not in r.output
    data = json.loads(r.output)
    names = {s["name"]: s for s in data["settings"]}
    assert names["alternative-colors"]["value"] is False
    assert names["hide-when-passing"]["value"] is None and names["hide-when-passing"]["effective"] is False
    assert names["update-check-recent-apps"]["effective"] is True        # app default when not set
    fw = data["lists"]["firewall-apps"]
    assert fw["items"] == [] and fw["can_add"] == sorted([TAILSCALE, OTHER_APP])
    assert data["lists"]["ssh-keys"]["can_add"] == ["id_home", "id_work"]
    assert data["lists"]["user-accounts"]["items"] == ["windscribe"]
    assert set(data["lists"]["user-accounts"]["can_add"]) == {"olduser", "me"}
    assert m.mutating() == []


def test_settings_and_trust_list_human_output(env, m):
    r = invoke("settings")
    assert r.exit_code == 0 and "alternative-colors" in r.output and "launch-at-login" in r.output
    assert "Not in pareto-cli" in r.output and SECRET not in r.output
    r = invoke("trust", "list", "firewall-apps")
    assert r.exit_code == 0 and TAILSCALE in r.output and "ssh-keys" not in r.output


def test_app_status_reads_only(env, m):
    r = invoke("app", "status", "--json")
    assert r.exit_code == 0, r.output
    s = json.loads(r.output)
    assert s["running"] and s["version"] == "1.55.0" and s["snooze"]["snoozed"] is False
    assert m.mutating() == [] and m.opened == []


# ---------------------------------------------------------------- set

def test_set_dry_run_changes_nothing(env, m):
    before = env.plist_path.read_bytes()
    r = invoke("set", "alternative-colors", "on")
    assert r.exit_code == 0, r.output
    assert "DRY RUN" in r.output and "alternativeColor" in r.output and "--apply --plan" in r.output
    assert "DOWNSIDE" not in r.output
    assert env.plist_path.read_bytes() == before and m.mutating() == []


def test_set_risky_switch_shows_downside(env, m):
    r = invoke("set", "skip-checks-on-events", "on")
    assert r.exit_code == 0 and "DOWNSIDE" in r.output


def test_set_same_as_app_default_makes_no_plan(env, m):
    data = dry("set", "hide-when-passing", "off")
    assert data["changes"] is False and "already off" in data["reason"]
    data = dry("set", "update-check-recent-apps", "on")      # not set, default on
    assert data["changes"] is False


@pytest.mark.parametrize("args,needle", [
    (("set", "nope", "on"), "unknown setting"),
    (("set", "alternative-colors", "maybe"), "not on or off"),
    (("set", "launch-at-login", "on"), "login item"),
    (("set",), "give a setting"),
])
def test_set_usage_errors(env, m, args, needle):
    r = invoke(*args)
    assert r.exit_code == 2 and needle in r.output


def test_set_apply_full_cycle_and_undo(env, m):
    plan = plan_of("set", "alternative-colors", "on")
    r = apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 0, r.output
    assert "APPLIED" in r.output and key(m, "alternativeColor") is True
    assert m.violations == []                                   # never written while the app ran
    order = [c[0] if c[0] != "defaults" else c[1] for c in m.mutating()]
    assert order == ["pkill", "write", "open"]
    assert not any(c == ["open", proc.URL_RUN_CHECKS] for c in m.calls)     # no re-check for a switch
    assert "re-check:  not run" in r.output and "--no-recheck" not in r.output
    assert m.running
    assert list((env.state / "backups").glob(f"*-{D}.plist"))
    # undo puts back False
    r = invoke("undo", plan["plan_id"])
    assert r.exit_code == 0, r.output
    assert "RESTORED" in r.output and key(m, "alternativeColor") is False
    assert "setting_apply" in audit_events(env) and "setting_undo" in audit_events(env)


def test_undo_deletes_a_key_that_was_not_set(env, m):
    plan = plan_of("set", "hide-when-passing", "on")
    assert apply("set", "hide-when-passing", "on", "--apply", "--plan", plan["plan_id"]).exit_code == 0
    assert key(m, "hideWhenNoFailures") is True
    assert invoke("undo", plan["plan_id"]).exit_code == 0
    assert "hideWhenNoFailures" not in m.plist()


def test_apply_without_plan_is_refused_and_audited(env, m):
    r = apply("set", "alternative-colors", "on", "--apply")
    assert r.exit_code == 3 and "REFUSED" in r.output
    assert "apply_refused" in audit_events(env) and m.mutating() == []


def test_plan_without_apply_is_a_usage_error(env, m):
    r = invoke("set", "alternative-colors", "on", "--plan", "abc")
    assert r.exit_code == 2


def test_apply_refuses_a_plan_for_another_value(env, m):
    plan = plan_of("set", "alternative-colors", "on")
    r = apply("set", "alternative-colors", "off", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and "command says" in r.output and m.mutating() == []


def test_apply_refuses_a_plan_for_another_setting(env, m):
    plan = plan_of("set", "alternative-colors", "on")
    r = apply("set", "beta-updates", "on", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and m.mutating() == []


def test_apply_twice_is_refused(env, m):
    plan = plan_of("set", "alternative-colors", "on")
    assert apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"]).exit_code == 0
    r = apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and "already applied" in r.output


def test_expired_plan_is_refused(env, m):
    plan = plan_of("set", "alternative-colors", "on")
    with pytest.raises(fixer.GateRefused, match="expired"):
        appsettings.apply_plan("set", "alternative-colors", plan["plan_id"], now=time.time() + 31 * 60)
    assert m.mutating() == []


def test_changed_setting_makes_the_plan_stale(env, m):
    plan = plan_of("set", "alternative-colors", "on")
    d = m.plist()
    d["alternativeColor"] = True
    m.save(d)
    r = apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and "changed since the plan" in r.output


@pytest.mark.parametrize("changes", [
    {"key": "teamAuth", "state": {"key": "teamAuth"}},
    {"key": "license", "state": {"key": "license"}},
    {"new_value": "yes"},
    {"domain": "other.domain", "state": {"domain": "other.domain"}},
    {"kind": "toggle"},
])
def test_forged_plans_are_refused(env, m, changes):
    plan = plan_of("set", "alternative-colors", "on")
    pid = forge(env, plan, **changes)
    r = apply("set", "alternative-colors", "on", "--apply", "--plan", pid)
    assert r.exit_code == 3, r.output
    assert m.mutating() == [] and m.plist()["teamAuth"] == SECRET


def test_tampered_plan_file_is_refused(env, m):
    plan = plan_of("set", "alternative-colors", "on")
    f = env.state / "plans" / f"{plan['plan_id']}.json"
    d = json.loads(f.read_text())
    d["key"] = "teamAuth"
    f.write_text(json.dumps(d))
    r = apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and m.mutating() == []


def test_defaults_file_override_blocks_apply(env, monkeypatch):
    # env fixture keeps PARETO_DEFAULTS_FILE: dry run works from the file, apply is refused
    d = plistlib.loads(env.plist_path.read_bytes())
    d["alternativeColor"] = False
    env.plist_path.write_bytes(plistlib.dumps(d))
    plan = plan_of("set", "alternative-colors", "on")
    r = apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and "PARETO_DEFAULTS_FILE" in r.output


def test_app_not_running_is_not_started(env, m):
    m.running = False
    plan = plan_of("set", "alternative-colors", "on")
    assert apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"]).exit_code == 0
    assert key(m, "alternativeColor") is True and not m.running
    assert not any(c[:2] == ["open", "-a"] for c in m.calls)


def test_app_that_will_not_quit_gets_no_write(env, m):
    m.ignore_sigterm = True
    plan = plan_of("set", "alternative-colors", "on")
    r = apply("set", "alternative-colors", "on", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 1 and "did not quit" in r.output
    assert key(m, "alternativeColor") is False
    assert not any(c[:2] == ["defaults", "write"] for c in m.calls)
    assert not any(c[0] == "pkill" and len(c) > 3 for c in m.calls)   # no force-kill


# ---------------------------------------------------------------- snooze / resume

def test_snooze_time_is_taken_at_apply(env, m):
    plan = plan_of("snooze", "1w")
    assert plan["snooze_ms"] == 7 * 24 * 3600 * 1000 and plan["new_value"] is None
    later = time.time() + 600
    res = appsettings.apply_plan("snooze", "snooze", plan["plan_id"], now=later, expect={"duration": "1w"})
    assert res["ok"], res
    assert key(m, "snoozeTime") == int(later * 1000) + 7 * 24 * 3600 * 1000


def test_snooze_cli_apply_and_resume_and_undo(env, m):
    plan = plan_of("snooze", "1h")
    t0 = int(time.time() * 1000)
    r = apply("snooze", "1h", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 0, r.output
    v = key(m, "snoozeTime")
    assert t0 + 3600 * 1000 - 5000 <= v <= t0 + 3600 * 1000 + 60000
    assert json.loads(invoke("app", "status", "--json").output)["snooze"]["snoozed"] is True
    # wrong length on the command line
    p2 = plan_of("snooze", "1d")
    assert apply("snooze", "1w", "--apply", "--plan", p2["plan_id"]).exit_code == 3
    # resume
    rp = plan_of("resume")
    assert rp["new_value"] == 0 and rp["old_value"] == v
    assert apply("resume", "--apply", "--plan", rp["plan_id"]).exit_code == 0
    assert key(m, "snoozeTime") == 0
    # undo the resume puts the snooze back
    assert invoke("undo", rp["plan_id"]).exit_code == 0
    assert key(m, "snoozeTime") == v


def test_resume_when_not_snoozed_makes_no_plan(env, m):
    data = dry("resume")
    assert data["changes"] is False and "not snoozed" in data["reason"]


def test_snooze_rejects_other_lengths(env, m):
    assert invoke("snooze", "2h").exit_code == 2


# ---------------------------------------------------------------- trust

def test_trust_add_must_be_flagged_or_offered(env, m):
    r = invoke("trust", "add", "firewall-apps", "/Applications/Evil.app")
    assert r.exit_code == 2 and "You can add" in r.output and TAILSCALE in r.output


def test_trust_add_firewall_full_cycle(env, m):
    plan = plan_of("trust", "add", "firewall-apps", TAILSCALE)
    assert plan["old_value"] is None and plan["new_value"] == [TAILSCALE] and plan["run_checks"]
    r = apply("trust", "add", "firewall-apps", TAILSCALE, "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 0, r.output
    assert key(m, "ignoredFirewallApps") == [TAILSCALE] and m.violations == []
    assert ["open", proc.URL_RUN_CHECKS] in m.calls                  # re-check after a trust change
    # add a second one: list stays sorted
    p2 = plan_of("trust", "add", "firewall-apps", OTHER_APP)
    assert p2["new_value"] == sorted([TAILSCALE, OTHER_APP])
    # remove
    rp = plan_of("trust", "remove", "firewall-apps", TAILSCALE)
    assert rp["new_value"] == []
    assert apply("trust", "remove", "firewall-apps", TAILSCALE, "--apply", "--plan", rp["plan_id"]).exit_code == 0
    assert key(m, "ignoredFirewallApps") == []
    # undo the first add: the key was not set before, so it is deleted
    assert invoke("undo", plan["plan_id"]).exit_code == 3       # list changed after that apply
    assert invoke("undo", rp["plan_id"]).exit_code == 0
    assert invoke("undo", plan["plan_id"]).exit_code == 0
    assert "ignoredFirewallApps" not in m.plist()


def test_trust_apply_refuses_another_item(env, m):
    plan = plan_of("trust", "add", "firewall-apps", TAILSCALE)
    r = apply("trust", "add", "firewall-apps", OTHER_APP, "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and m.mutating() == []


def test_trust_add_refused_when_no_longer_flagged(env, m):
    plan = plan_of("trust", "add", "firewall-apps", TAILSCALE)
    d = m.plist()
    d[f"ParetoCheck-{FW}-Details"] = f"- {OTHER_APP}"
    m.save(d)
    r = apply("trust", "add", "firewall-apps", TAILSCALE, "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and "no longer flagged" in r.output


def test_trust_ssh_keys_are_stored_as_base_names(env, m):
    plan = plan_of("trust", "add", "ssh-keys", "/Users/x/.ssh/id_work")
    assert plan["item"] == "id_work" and plan["new_value"] == ["id_work"]
    plan = plan_of("trust", "add", "ssh-keys", "id_home.pub")
    assert plan["item"] == "id_home"
    r = apply("trust", "add", "ssh-keys", "id_home", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 0 and key(m, "ignoredSSHKeys") == ["id_home"]


def test_trust_user_accounts_keeps_existing_items(env, m):
    plan = plan_of("trust", "add", "user-accounts", "olduser")
    assert plan["old_value"] == ["windscribe"] and plan["new_value"] == ["olduser", "windscribe"]


def test_trust_remove_not_on_list_makes_no_plan(env, m):
    data = dry("trust", "remove", "user-accounts", "olduser")
    assert data["changes"] is False and "not on the" in data["reason"]
    data = dry("trust", "add", "user-accounts", "windscribe")
    assert data["changes"] is False


# ---------------------------------------------------------------- app control

def test_app_start_quit_restart(env, m):
    r = invoke("app", "start", "--json")
    assert r.exit_code == 0 and json.loads(r.output)["changed"] is False     # already running
    r = invoke("app", "quit", "--json")
    assert r.exit_code == 0 and not m.running and ["pkill", "-x", proc.APP_PROCESS] in m.calls
    r = invoke("app", "start")
    assert r.exit_code == 0 and m.running and ["open", "-a", proc.APP_PROCESS] in m.calls
    r = invoke("app", "restart", "--json")
    assert r.exit_code == 0 and json.loads(r.output)["ok"] and m.running


def test_app_quit_never_force_kills(env, m):
    m.ignore_sigterm = True
    r = invoke("app", "quit")
    assert r.exit_code == 1 and "no force-kill" in r.output
    assert all(c == ["pkill", "-x", proc.APP_PROCESS] for c in m.calls if c[0] == "pkill")


def test_app_menu_and_logs_open_the_exact_urls(env, m):
    assert invoke("app", "menu").exit_code == 0
    assert invoke("app", "logs").exit_code == 0
    assert m.opened == [proc.URL_SHOW_MENU, proc.URL_COPY_LOGS]


def test_app_update_gated_cycle(env, m):
    data = dry("app", "update")
    plan = data["plan"]
    assert plan["old_value"] == "1.55.0" and m.opened == []
    assert invoke("app", "update", "--apply").exit_code == 3
    m.update_to = "1.56.0"
    r = invoke("app", "update", "--apply", "--plan", plan["plan_id"], "--timeout", "1")
    assert r.exit_code == 0, r.output
    assert "UPDATED" in r.output and "1.55.0 -> 1.56.0" in r.output and m.opened == [proc.URL_UPDATE]
    r = invoke("app", "update", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3                                    # applied once only
    r = invoke("undo", plan["plan_id"])
    assert r.exit_code == 3 and "cannot be undone" in r.output


def test_app_update_plan_stale_after_version_change(env, m):
    plan = dry("app", "update")["plan"]
    m.set_version("1.56.0")
    r = invoke("app", "update", "--apply", "--plan", plan["plan_id"])
    assert r.exit_code == 3 and "version changed" in r.output and m.opened == []


def test_app_update_no_newer_release(env, m):
    plan = dry("app", "update")["plan"]
    r = invoke("app", "update", "--apply", "--plan", plan["plan_id"], "--timeout", "0.01")
    assert r.exit_code == 0 and "NOT UPDATED" in r.output


# ---------------------------------------------------------------- open

def test_open_pages(env, m):
    assert invoke("open", "docs").exit_code == 0
    assert invoke("open", "login-items").exit_code == 0
    assert invoke("open", "check", "783c9607").exit_code == 0
    assert invoke("open", "check", "2e46c89a").exit_code == 2          # two checks share this prefix
    assert m.opened == ["https://paretosecurity.com/docs/mac",
                        "x-apple.systempreferences:com.apple.LoginItems-Settings.extension",
                        f"https://paretosecurity.com/check/{FW}"]


def test_open_list_and_errors(env, m):
    r = invoke("open", "--json")
    assert r.exit_code == 0 and any(p["page"] == "full-disk-access" for p in json.loads(r.output)["pages"])
    assert invoke("open", "evil").exit_code == 2
    assert invoke("open", "check").exit_code == 2
    assert invoke("open", "docs", "783c9607").exit_code == 2
    assert m.opened == []
