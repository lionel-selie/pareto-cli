import json
import sys
from pathlib import Path

import pytest

from cli_anything.pareto_cli.core import accepted, catalog as cat, defaults as dfl, status as st
from cli_anything.pareto_cli.tests.conftest import NPM, UNK, write_plist

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))
import gen_catalog  # noqa: E402


# ---------------------------------------------------------------- catalog parsing

SWIFT_SIMPLE = """
class FooCheck: ParetoCheck {
    static let sharedInstance = FooCheck()
    override var UUID: String {
        "aaaaaaaa-0000-4000-8000-000000000001"
    }
    override var TitleON: String { "Foo is on { really }" }
    override var TitleOFF: String {
        "Foo is off"
    }
    override func checkPasses() -> Bool {
        // a } brace in a comment
        let s = "}"
        return s.isEmpty
    }
}
class AppBarCheck: AppCheck {
    override var appMarketingName: String { "Bar" }
    override var UUID: String { "aaaaaaaa-0000-4000-8000-000000000002" }
}
class DynCheck: ParetoCheck {
    override var UUID: String { "aaaaaaaa-0000-4000-8000-000000000003" }
    override var TitleON: String { "Dyn ok" }
    override var TitleOFF: String {
        if x.isEmpty {
            return "Dyn bad"
        }
        return "Dyn \\(x) bad"
    }
}
class BadUuid: ParetoCheck {
    override var UUID: String { Foundation.UUID().uuidString }
}
"""


@pytest.fixture
def swift_src(tmp_path):
    d = tmp_path / "src" / "Pareto" / "Checks" / "Access Security"
    d.mkdir(parents=True)
    (d / "Foo.swift").write_text(SWIFT_SIMPLE)
    (d.parent / "Checks.swift").write_text(
        'Claim(withTitle: "Access Security", withChecks: [\n  FooCheck.sharedInstance,\n])\n'
        'static let updateChecks = [\n  AppBarCheck.sharedInstance,\n]\n')
    return tmp_path / "src"


def test_generator_parses_literals_inheritance_and_flags_problems(swift_src, tmp_path):
    result, problems = gen_catalog.build(swift_src, tmp_path / "out")
    by = {r["class"]: r for r in result}
    foo = by["FooCheck"]
    assert foo["uuid"] == "aaaaaaaa-0000-4000-8000-000000000001"
    assert foo["title_on"] == "Foo is on { really }"      # braces in strings are ignored
    assert foo["title_off"] == "Foo is off"
    assert foo["group"] == "Access Security" and foo["claim"] == "Access Security"
    assert "return s.isEmpty" in foo["check_passes"]
    bar = by["AppBarCheck"]                                 # titles derived from AppCheck
    assert bar["title_on"] == "Bar is up-to-date" and bar["title_off"] == "Bar has an available update"
    dyn = by["DynCheck"]
    assert dyn["title_dynamic"] and dyn["title_off"] == "Dyn bad"
    assert "BadUuid" not in by                              # non-literal UUID is reported, not guessed
    assert any("BadUuid" in p and "UUID" in p for p in problems)
    assert (tmp_path / "out" / "sources" / "FooCheck.swift").read_text().startswith("// Extracted from")


def test_shipped_catalog_is_complete_and_unique():
    c = cat.load_catalog()
    assert len(c) == 78
    for u, e in c.items():
        assert e["title_on"] and e["title_off"], u
        assert cat.snippet_path(e).is_file()
    # the three near-identical UUIDs are three different checks
    assert c["f962c423-fdf5-428a-a57a-816abc9b253e"]["class"] == "AutologinCheck"
    assert c["f962c423-fdf5-428a-a57a-827abc9b253e"]["class"] == "PasswordManager"
    assert c["f962c423-fdf5-428a-a57a-816abc9b252d"]["class"] == "RequirePasswordToUnlock"
    assert c[NPM]["title_off"] == "Package managers install new releases immediately"


def test_fixes_json_only_references_known_checks():
    c = cat.load_catalog()
    assert set(cat.load_fixes()) <= set(c)


# ---------------------------------------------------------------- plist parsing

def test_plist_parse_fields(tmp_path):
    p = tmp_path / "p.plist"
    write_plist(p, {NPM: {"passes": False, "details": "x", "enabled": False, "age_s": 100},
                    UNK: {"passes": True}}, last=1234)
    import plistlib
    results, last = dfl.parse_plist(plistlib.loads(p.read_bytes()))
    assert last == 1234
    assert results[NPM].passes is False and results[NPM].disabled and results[NPM].details == "x"
    assert results[UNK].passes is True and results[UNK].enabled is None and not results[UNK].disabled
    assert set(results) == {NPM, UNK}   # uuid with dashes parsed whole (not cut at first dash)


def test_plist_ignores_foreign_keys():
    results, last = dfl.parse_plist({"lastCheck": 5, "NSWindow Frame x": "1 2", "checksPassed": False})
    assert results == {} and last == 5


# ---------------------------------------------------------------- ids

def test_id_prefix_resolution():
    uni = ["0cd3ad3c-c41f-4291-82f8-c05dd23c0a9a", "0cd3ad3c-c41f-4291-82f8-c05dd23c0a9b", NPM]
    assert cat.resolve_id("61bf", uni) == NPM
    assert cat.resolve_id("61BF7EF7-A3EE", uni) == NPM
    with pytest.raises(cat.IdError, match="ambiguous"):
        cat.resolve_id("0cd3ad3c", uni)
    assert cat.resolve_id("0cd3ad3c-c41f-4291-82f8-c05dd23c0a9b", uni).endswith("9b")
    with pytest.raises(cat.IdError):
        cat.resolve_id("61", uni)
    with pytest.raises(cat.IdError):
        cat.resolve_id("zzzzzzzz", uni)
    with pytest.raises(cat.IdError, match="no check"):
        cat.resolve_id("99999999", uni)


def test_display_ids_are_unique_and_resolvable():
    uni = list(cat.load_catalog())
    ids = cat.display_ids(uni)
    assert len(set(ids.values())) == len(uni)
    for u, short in ids.items():
        assert len(short.replace("-", "")) >= 8
        assert cat.resolve_id(short, uni) == u


# ---------------------------------------------------------------- status

def _view(entries, acc=None, now=None):
    import plistlib, tempfile, os
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "p.plist")
        write_plist(p, entries)
        results, last = dfl.parse_plist(plistlib.load(open(p, "rb")))
    return st.build(results, last, acc or {})


def test_status_flags_and_filtering():
    ok = "5cbe1cfd-ff28-4cc7-8998-5d72e608b28d"
    v = _view({NPM: {"passes": False}, ok: {"passes": True},
               "4ced961d-7cfc-4e7b-8f80-195f6379446e": {"passes": False, "enabled": False},
               "6f696d41-d626-480a-8ac2-d386adc346bd": {"passes": False}},
              acc={"6f696d41-d626-480a-8ac2-d386adc346bd": {"reason": "needed"}})
    h = v["header"]
    assert (h["total"], h["passing"], h["failing"], h["failing_actionable"]) == (4, 1, 3, 1)
    assert [r["uuid"] for r in st.select(v, failing=True)] == [NPM]
    allf = st.select(v, failing=True, show_all=True)
    assert len(allf) == 3
    flags = {r["uuid"][:8]: r["flags"] for r in allf}
    assert flags["4ced961d"] == ["DISABLED"] and flags["6f696d41"] == ["ACCEPTED"]
    row = next(r for r in v["rows"] if r["uuid"] == NPM)
    assert row["title"] == "Package managers install new releases immediately" and row["state"] == "FAIL"
    okrow = next(r for r in v["rows"] if r["uuid"] == ok)
    assert okrow["title"] == "Terminal uses secure entry"      # TitleON when passing


def test_status_stale_flag_and_age():
    v = _view({NPM: {"passes": False, "age_s": 9 * 86400}})
    r = v["rows"][0]
    assert "STALE" in r["flags"] and r["age"] == "9d"
    assert st.select(v, failing=True)          # stale is a hint, not a filter


def test_none_details_hidden_and_credential_details_paths_only():
    v = _view({NPM: {"passes": False, "details": "None"}})
    assert v["rows"][0]["details"] is None
    cred = "de814893-b97e-48fe-a917-4ee4a2d7c58c"
    out = st.safe_details(cred, "- ~/.aws/credentials: aws_secret_access_key=ABCSECRET\nAKIA_FAKE_TOKEN")
    assert "ABCSECRET" not in out and "AKIA" not in out and "~/.aws/credentials" in out


def test_fmt_age():
    assert [st.fmt_age(x) for x in (5, 120, 7300, 3 * 86400, None)] == ["5s", "2m", "2h", "3d", "-"]


# ---------------------------------------------------------------- accepted

def test_accepted_starts_empty_then_editable(env):
    assert accepted.load() == {}                                   # nothing is pre-accepted
    assert not (env.state / "accepted.json").exists()              # reading does not create the file
    with pytest.raises(ValueError):
        accepted.add(NPM, "  ")
    accepted.add(NPM, "npm lives in a symlinked dir")
    assert accepted.load()[NPM]["reason"] == "npm lives in a symlinked dir"
    assert json.loads((env.state / "accepted.json").read_text())["version"] == 1
    assert accepted.remove(NPM) is True
    assert accepted.load() == {} and accepted.remove(NPM) is False


def test_state_home_default_override_and_legacy_fallback(tmp_path, monkeypatch):
    from cli_anything.pareto_cli.core import paths
    home = tmp_path / "h"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("PARETO_HOME", raising=False)
    assert paths.state_home() == home / ".pareto-cli"              # default
    (home / ".hermes" / "pareto").mkdir(parents=True)
    assert paths.state_home() == home / ".hermes" / "pareto"       # old location, new one absent
    (home / ".pareto-cli").mkdir()
    assert paths.state_home() == home / ".pareto-cli"              # new one wins when it exists
    monkeypatch.setenv("PARETO_HOME", str(tmp_path / "x"))
    assert paths.state_home() == tmp_path / "x"                    # env wins


# ---------------------------------------------------------------- run polling

def test_run_checks_waits_until_last_check_changes_then_settles():
    state = {"last": 100, "ts": 5, "reads": 0, "t": 0.0}

    def read():
        state["reads"] += 1
        if state["reads"] >= 3:
            state["last"] = 200
        r = dfl.Result("u", True, None, state["ts"])
        return {"u": r}, state["last"]

    clock = lambda: state["t"]                       # noqa: E731

    def sleep(s):
        state["t"] += s

    opened = []
    ok, before, after, msg = dfl.run_checks(timeout=50, poll=1, read=read, opener=lambda: opened.append(1),
                                            sleep=sleep, clock=clock, settle=2)
    assert ok and (before, after) == (100, 200) and opened == [1]


def test_run_checks_times_out_honestly():
    state = {"t": 0.0}
    ok, before, after, msg = dfl.run_checks(timeout=5, poll=1, read=lambda: ({}, 7), opener=lambda: None,
                                            sleep=lambda s: state.__setitem__("t", state["t"] + s),
                                            clock=lambda: state["t"], settle=0)
    assert not ok and before == after == 7 and "timeout" in msg
