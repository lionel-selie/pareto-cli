# Changelog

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
