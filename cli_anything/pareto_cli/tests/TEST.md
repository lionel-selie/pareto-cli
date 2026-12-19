# pareto-cli test plan

Tests never touch the real Pareto settings, the real app, `~/.npmrc` or `~/.pareto-cli`.
The `env` fixture (conftest.py) gives a fake HOME, a fake state dir and a fake settings file.
Tests that change settings replace `proc.run` with a fake Mac. The fake Mac still calls the
real allow-list (`proc.check_argv`) on every command, so a forbidden command fails the test.

Run all tests:

    uv venv && uv pip install -e ".[test]"
    PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest -q

## Files

| File | What it covers |
|---|---|
| test_core.py | Catalog, ids, settings parsing, status table, explain, fix guidance. |
| test_gate.py | The `fix` plan gate (hash, expiry, state, applied marker), backups, undo, the allow-list, a static scan that only `utils/proc.py` starts programs and only with literal argv. |
| test_toggle.py | `disable` / `enable`: dry run, gate, quit, write, relaunch order, verify, undo. |
| test_appsettings.py | 1.2.0: `settings`, `set`, `snooze`, `resume`, `trust`, `app`, `open`, `undo` for these plans. |
| test_full_e2e.py | Runs the installed `pareto-cli` command as a subprocess in a sandbox. |

## Plan for 1.2.0 (written before the tests)

### Allow-list (utils/proc.py)
- Allowed: `-bool` writes of the five General switches; `-int` of `snoozeTime` (0 or up to 16 digits);
  `-array` of the three trust lists (0 to 500 items, printable, no leading `-`); `delete` of these keys;
  `open` of the app URL commands showMenu, logs, update, runChecks; `open` of the fixed help and
  System Settings pages and `https://paretosecurity.com/check/<uuid>` with no query.
- Refused: any team or license key (`teamAuth`, `license`, `teamID`, ...), internal keys (`lastCheck`),
  a wrong type for a key, negative or too long ints, list items with a leading `-` or control
  characters, `-array-add`, other domains, `paretosecurity://reset`, `linkDevice`, `showBeta`,
  a check page with a query string, other web sites, `open -a` of another app.

### Dry runs
- `set <name> on|off`, `snooze`, `resume`, `trust add|remove` save a plan and change nothing.
- No plan when nothing would change (same as the app default, not snoozed, item already listed).
- `trust add` accepts only an item Pareto flags or offers now; the error lists what can be added.
- SSH key items are stored as base names (`/Users/x/.ssh/id_rsa` and `id_rsa.pub` become `id_rsa`).
- Lists are sorted after an add, like the app does.

### Gate (apply)
- `--apply` without `--plan` is refused (exit 3) and audited. `--plan` without `--apply` is a usage error.
- Refused (exit 3): expired plan, plan applied twice, setting changed since the plan,
  a forged plan with another key or a new value that does not match the change,
  a plan for another value than the command line says, `PARETO_DEFAULTS_FILE` set,
  a `trust add` item that Pareto no longer flags.
- Apply quits the app before the write, writes, opens it again, and reads the key back.
  No write happens while the app runs.
- `snooze` takes the time at apply, not at the dry run.
- `trust` re-runs the checks after the write; `set`, `snooze` and `resume` do not.

### Undo
- Puts the old value back, or deletes the key when it was not set before.
- Refused when the key changed after apply.
- An app update plan cannot be undone (exit 3).

### App control and pages
- `app status` reads only. `app start` opens the app only if it is not running.
  `app quit` uses SIGTERM and never a force-kill; it reports failure if the app stays.
- `app menu` and `app logs` open the exact app URLs.
- `app update` is gated like a settings change; apply opens `paretosecurity://update` and reports
  the version before and after.
- `open <page>` opens only the fixed pages; `open check <id>` sends no details of this Mac.

### Secrets
- No command prints the team token or other team and license values.

## Results

2026-12-20, macOS 27.3, Python 3.14, Pareto Security 1.55.0, pareto-cli 1.2.0 (editable install):

    PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest -q -rs
    220 passed, 1 skipped in 5.8s
    SKIPPED test_full_e2e.py: the npm fix needs npm 11.14.0 or newer on PATH
      (npm is not installed on this Mac; the fixer correctly makes no plan)

- test_appsettings.py: 88 tests (41 allow-list cases, 47 behavior tests), all pass.
- The earlier tests (test_core, test_gate, test_toggle) pass unchanged after `disable`/`enable`
  moved to the shared write engine `core/appwrite.py`.
- Read-only commands tried on the real Mac: `settings`, `trust list`, `app status`, `open` (list only),
  `explain 783c9607`. No setting was changed.
