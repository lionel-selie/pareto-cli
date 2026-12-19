# Changelog

## 1.3.0

- New automatic fix for the package manager check (`61bf7ef7`): `~/.config/uv/uv.toml` gets `exclude-newer = "2 days"`, so uv skips package versions uploaded in the last 2 days. Same gate as the npm fix: dry run, plan, `--apply --plan`, backup, audit, `undo`.
- The rules are the same as Pareto's `validateUv`: a top-level (or `[pip]`) `exclude-newer` that is a relative duration of 2 days or more. A fixed date fails, because it goes stale.
- The uv fix can create the file and the `~/.config/uv` folder (the npm fix still only edits an existing `~/.npmrc`). In an existing file it changes the top-level `exclude-newer` line, or adds one on line 1. Undo moves a created file to the backups folder (never deletes it) and removes only the empty folders it made.
- Needs uv 0.9.17 or newer (the first uv that reads a relative `exclude-newer`). Before and after the write, `uv cache dir` makes uv load its config; if uv cannot read the new file, the change is put back and `fix` prints REVERTED (exit 1).
- Refused: a `uv.toml` that is a link, a config uv cannot read now, an older uv.
- `fix` tries the npm fix first, then the uv fix, and shows the first one it can make.
- `utils/proc.py` allow-list: `uv --version` and `uv cache dir` only. `proc.run` takes a `cwd` (uv runs from the home folder).
- Tests: `tests/test_uvfix.py` (51 tests, uv faked) and an end-to-end test that runs the real uv against a fake HOME. Other tests see no uv.

## 1.2.0

Operate the Pareto Security app without its interface. Built with the CLI-Anything method (real backend: the app's own settings domain and URL commands; `--json` everywhere; unit and end-to-end tests; `tests/TEST.md`).

- `settings`: read the General switches, snooze, and the trust lists (with the items that can be added).
- `set <name> on|off` for the five General switches: `update-check-recent-apps`, `hide-when-passing`, `alternative-colors`, `skip-checks-on-events`, `beta-updates`.
- `snooze 1h|1d|1w` and `resume`, like the menu bar. The snooze starts at apply.
- `trust list|add|remove` for `firewall-apps`, `ssh-keys` and `user-accounts` (the lists in the checks' settings). Only an item Pareto flags now can be added. Re-runs the checks after apply.
- `app status|start|quit|restart|menu|logs`, and `app update` (gated, cannot be undone).
- `open <page>`: docs, support, checks, `check <id>` (no details of the Mac are sent), Full Disk Access, Automation, Login Items, permission help pages.
- All new writes use the same gate as `disable`: dry run, plan (30 min, sha256), `--apply --plan <planid>`, backup, quit the app, write, reopen, read back, audit, `undo`. Apply refuses a plan for another value, item or length than the command line says.
- `utils/proc.py` allow-list: narrow new shapes for the new keys (`-bool`, `-int`, `-array`), exact app URL commands and pages. Team and license keys, `reset` and `linkDevice` stay refused.
- `explain` names the check's trust list when it has one. Firewall exceptions guidance mentions `trust add`.
- New shared write engine `core/appwrite.py`; `disable`/`enable` use it with no change in behavior.
- The npm end-to-end test now skips, with the reason, when npm 11.14.0 or newer is not on PATH.
- Not included on purpose: team and license settings, Reset settings. Launch at login and app permissions open the right System Settings pane.

## 1.1.0

First public release.

- Commands: `status`, `run`, `explain`, `fix list`, `fix`, `fix --apply --plan`, `disable`, `enable`, `undo`, `ignore`, `doctor`.
- Approval gate: every change is a dry run that saves a plan (sha256 id, 30 minute expiry, state re-check, tamper checks). Apply needs `--apply --plan <planid>`. No `--yes`.
- `disable <id>` / `enable <id>`: turn a check off or on in Pareto (`ParetoCheck-<uuid>-Enabled`). Backs up the domain, quits and reopens the app, reads the key back.
- `undo <planid>` restores a fix backup or the old Enabled value.
- `utils/proc.py` allow-list: no sudo, doas, su, pkexec or osascript; `defaults write/delete` only for the Enabled key; `pkill`/`pgrep`/`open` only for the Pareto app.
- One automatic fixer: `~/.npmrc` `min-release-age` and `save-exact`.
- Accepted-risk list starts empty on a new install.
- State directory is `~/.pareto-cli` (`PARETO_HOME` overrides). An existing `~/.hermes/pareto` is still used when `~/.pareto-cli` does not exist.
- Modern packaging (`pyproject.toml`), install with `uv tool install git+https://github.com/lionel-selie/pareto-cli`.
