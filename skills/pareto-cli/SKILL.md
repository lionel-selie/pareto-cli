---
name: pareto-cli
version: 1.3.0
description: Use when reviewing, explaining, fixing, disabling or enabling Pareto Security checks on macOS, or when operating the Pareto Security app without its interface (settings, snooze, trust lists, run checks, update, quit or start). Read-only by default; every change needs the user's explicit yes.
---

# pareto-cli

`pareto-cli` reads Pareto Security's results on this Mac. It explains each flagged check. It can apply a few safe fixes, turn a check off or on, change the app's settings, snooze it, trust a flagged item and update the app, but only after the user says yes in chat. Use it instead of the Pareto app's interface. Team and license settings and "Reset settings" are not in pareto-cli.

Repo: https://github.com/lionel-selie/pareto-cli (the README has the same rules and how to extend the tool).

## Install this skill

Copy this folder (`skills/pareto-cli`) to `~/.hermes/skills/` (Hermes Agent) or `~/.claude/skills/` (Claude).

## Install the tool

    uv tool install git+https://github.com/lionel-selie/pareto-cli
    uv tool upgrade pareto-cli      # later, to update

Then `pareto-cli doctor`. Pareto Security must be installed and must have run once.

## Commands

All commands take `--json`.

- `pareto-cli` or `pareto-cli status --failing`: failing checks. `--all` shows DISABLED and ACCEPTED too.
- `pareto-cli run`: ask Pareto to re-check, then show failing checks.
- `pareto-cli explain <id>`: what the check tests, why, fix steps, commands, sudo needed or not, and the flagged item (for example the CA bundle path and CA name, or the app path).
- `pareto-cli fix list`: AUTO, SUDO, MANUAL or DISABLED for each failing check.
- `pareto-cli fix <id>`: dry run. Saves a plan. Changes nothing.
- `pareto-cli fix <id> --apply --plan <planid>`: apply that plan.
- `pareto-cli disable <id>` / `pareto-cli enable <id>`: dry run. Plan to turn a check off or on in Pareto (`ParetoCheck-<uuid>-Enabled`). Apply with `--apply --plan <planid>`.
- `pareto-cli settings`: the General switches, snooze, and the trust lists with what can be added. Read-only.
- `pareto-cli set <name> on|off`: dry run. Names: `update-check-recent-apps`, `hide-when-passing`, `alternative-colors`, `skip-checks-on-events`, `beta-updates`.
- `pareto-cli snooze 1h|1d|1w`, `pareto-cli resume`: dry run. Pause the checks or end the pause.
- `pareto-cli trust list [firewall-apps|ssh-keys|user-accounts]`: read-only. `trust add|remove <list> <item>`: dry run. A trusted item is not flagged by its check; the check stays on.
- Apply any of these with the same command plus `--apply --plan <planid>`.
- `pareto-cli app status|start|quit|restart|menu|logs`: control the app (no plan). `pareto-cli app update`: dry run, then `--apply --plan <planid>`.
- `pareto-cli open [page]`: open docs, support, a check's page (`open check <id>`), or a System Settings pane (`full-disk-access`, `automation`, `login-items`). No page: list them.
- `pareto-cli undo <planid>`: restore the backup (fix) or the old value (disable, enable, set, snooze, resume, trust). An app update cannot be undone.
- `pareto-cli ignore <id> --reason TEXT`, `--list`, `--remove <id>`: accepted risks.
- `pareto-cli doctor`: check the setup.

Ids are the first 8 characters of the check UUID (longer if two checks share them). Any unique prefix works.

## Review (read-only)

1. `pareto-cli doctor`, `pareto-cli status --failing`, `pareto-cli fix list`.
2. For each check the user cares about, run `pareto-cli explain <id>` and tell the user in plain words: what it tests, why it matters, which item was flagged (certificate and bundle path, app, file path), and the fix steps.

## Approval workflow (follow every time)

1. Run `pareto-cli fix <id>` (dry run). If it says "nothing to change", tell the user and stop.
2. Show the user the full dry-run output in chat. Include the plan id and the undo command.
3. Wait for the user's explicit yes in chat. A past yes, or a yes for a different check, does not count.
4. Apply one fix at a time: `pareto-cli fix <id> --apply --plan <planid>`. A plan expires after 30 minutes. If it expires, redo from step 1 and ask again.
5. Report the real result: backup path (or that the file is new), the Pareto re-check result, the undo command. If Pareto still fails, say so. If it prints REVERTED, the tool could not read the new file and the change was put back: say so, nothing changed.

The package manager check (`61bf7ef7`) has two fixes. `fix` offers `~/.npmrc` first, then `~/.config/uv/uv.toml` (`exclude-newer = "2 days"`: uv skips package versions uploaded in the last 2 days). After one is applied, run `fix` again for the next one, with a new yes. The uv fix can create the file; its undo moves the file to the backups folder.

## Approval workflow for disable and enable (same gate)

1. Run `pareto-cli disable <id>` (or `enable <id>`). It is always a dry run.
2. Show the full dry-run output: key, old value, new value, why, the DOWNSIDE line, plan id, undo command.
3. For `disable`, say it in plain words: the check stops running, and later problems will not be flagged.
4. Say that apply quits the Pareto menu bar app and opens it again (SIGTERM; with the re-check it can take up to 2 minutes). If the app was not running, it is not started.
5. Wait for the user's explicit yes for this check and this action.
6. Run `pareto-cli disable <id> --apply --plan <planid>` (one check at a time).
7. Report the real output: backup path, the value read back, whether the app came back, the undo command. If it prints PROBLEM or exits 1, say so. Do not retry silently.

## Approval workflow for settings, snooze, trust and update (same gate)

1. Run the dry run: `pareto-cli set <name> on|off`, `snooze <1h|1d|1w>`, `resume`, `trust add|remove <list> <item>`, or `app update`. If it says "nothing to change", tell the user and stop.
2. Show the full dry-run output: setting, key, old value, new value, the Note or DOWNSIDE line, plan id, undo command.
3. Say it in plain words. For `trust add`: Pareto stops flagging this one item, and the item itself (firewall rule, key, account) does not change. For `snooze`: no checks run and no new problems show until it ends. For `app update`: the app downloads and installs the newest release and restarts; this cannot be undone with pareto-cli.
4. Say that apply quits and reopens the Pareto app if it is running (not for `app update`).
5. Wait for the user's explicit yes for this exact change.
6. Run the same command with `--apply --plan <planid>` (one change at a time). The command line must match the plan (same setting, value, length or item), or it is refused.
7. Report the real output: value read back, backup path, whether the app came back, the undo command. If it prints PROBLEM, REFUSED or exits non-zero, say so.

To stop Pareto flagging one item, prefer `trust add` over `disable`: the check keeps watching everything else. Use `trust list` to find the exact item; only items Pareto flags now can be added.

`app start|quit|restart|menu|logs` and `open` need no plan, but tell the user first: they act on the user's screen. `app logs` puts the app's logs on the clipboard.

Not possible from the command line: Launch at login (a macOS login item: `pareto-cli open login-items`), granting Full Disk Access or Automation, and the System Checks Access helper (they need the user in System Settings or an admin prompt). Open the right pane with `pareto-cli open ...` and tell the user what to click.

Never edit `niteo.co.Pareto` by hand with `defaults write`. A running app can overwrite a manual write.

## Rules

- Never run sudo. Never ask for or read a password. For SUDO items, show the printed command and let the user run it.
- There is no `--yes` and no auto-approve. Do not look for a way around the plan gate.
- Never touch password managers, SSH config or keys, the firewall, FileVault, or screen lock settings. Never delete files or users. (`trust add` only changes Pareto's own trust list, not the firewall, key or account.)
- Never touch Pareto's team or license settings, and never reset Pareto's settings.
- Do not print secrets. `~/.npmrc` can hold tokens: only show the lines the dry run shows.
- Do not use `pareto-cli` to "fix" ACCEPTED checks. Ask the user first.

## Pitfall: accepted is not disabled

`pareto-cli ignore` hides a check only inside pareto-cli. The Pareto app does not read the accepted list, so it keeps flagging the check. To stop the app flagging it, use `pareto-cli disable <id>`, or `pareto-cli trust add <list> <item>` for the firewall, SSH key and user account checks (both need the user's yes). A disabled check will not warn if the setting changes later. Tell the user this before they mark checks accepted. A new install has an empty accepted list.

## Troubleshooting

- `pareto-cli doctor` fails: read the line that says FAIL.
- `run` times out: run `pareto-cli app status`; if the app is not running, `pareto-cli app start` (tell the user first).
- A check is missing from the catalog after a Pareto update: `git clone https://github.com/ParetoSecurity/pareto-mac`, then `scripts/gen_catalog.py <clone path>` in the pareto-cli repo.
- State is in `~/.pareto-cli` (override: `PARETO_HOME`).
