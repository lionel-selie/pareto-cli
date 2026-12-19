# cli_anything.pareto_cli

The Python package behind `pareto-cli`. User docs are in the [repository README](../../README.md).
This file is for people (and agents) who change the code.

## Backend

pareto-cli does not copy any logic of Pareto Security. It uses the app's own ways in:

| What | How |
|---|---|
| Check results and settings | `defaults export niteo.co.Pareto -` (read), `defaults write/delete` of allow-listed keys (write) |
| Run checks, menu, logs, update | The app's URL commands: `paretosecurity://runChecks`, `showMenu`, `logs`, `update` |
| Start and quit | `open -a "Pareto Security"`, `pkill -x "Pareto Security"` (SIGTERM only) |
| Check catalog | Generated from the Pareto source by `scripts/gen_catalog.py` into `data/catalog.json` |

The app must be quit while a key is written; a running app can write its old value back.

## Modules

| Module | Job |
|---|---|
| `pareto_cli.py` | Click commands and their human and `--json` output. |
| `utils/proc.py` | The ONLY place that starts programs. Allow-list of exact argv shapes. No shell, never sudo. |
| `core/defaults.py` | Read the settings domain, parse results, app version, `run_checks`. |
| `core/appwrite.py` | The safe write: backup, quit, write one key, reopen, re-check, read back. |
| `core/toggle.py` | `disable` / `enable` plans and gate (uses `appwrite`). |
| `core/appsettings.py` | `set`, `snooze`, `resume`, `trust`: registry of settings and lists, plans, gate, apply, undo. |
| `core/appctl.py` | `app ...` and `open ...`; the gated `app update`. |
| `core/fixer.py` | File fixes (`~/.npmrc`, `~/.config/uv/uv.toml`), plan storage (sha256 id, 30 min), audit log, markers. |
| `core/status.py`, `core/guidance.py`, `core/catalog.py`, `core/accepted.py`, `core/paths.py` | Status table, explain and doctor, catalog and ids, accepted risks, state paths. |

## Plans

Every write is a plan first. A plan is a JSON file in `<state>/plans/<sha256>.json`; the id is the
hash of its body, so an edited file is refused. `kind` says which module applies and undoes it:
`fix`, `toggle`, `appsetting`, `appupdate`. Apply checks: not expired, not applied before, the
fields rebuilt from the old value and the item match, the command line matches, the current value
is still the planned old value, and `PARETO_DEFAULTS_FILE` is not set.

## Add an app setting

1. Find the key in the Pareto source (`Pareto/Defaults.swift`) and where the interface changes it.
2. Add the key to `utils/proc.py` (`PREF_BOOL_KEYS`, `LIST_KEYS`, or a new narrow shape).
3. Add it to `SETTINGS` or `LISTS` in `core/appsettings.py`, with the switch text from the app.
4. Add tests in `tests/test_appsettings.py` (allowed and refused argv, dry run, apply, undo). Update `tests/TEST.md`.
5. Never add a team or license key (`teamAuth`, `teamID`, `license`, `userEmail`, ...).

## Tests

See [tests/TEST.md](tests/TEST.md). Run `PATH="$PWD/.venv/bin:$PATH" .venv/bin/pytest -q` from the repository root.
