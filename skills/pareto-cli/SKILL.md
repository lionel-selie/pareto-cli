---
name: pareto-cli
version: 1.1.0
description: Use when reviewing, explaining, fixing, disabling or enabling Pareto Security checks on macOS. Read-only by default; every change needs the user's explicit yes.
---

# pareto-cli

`pareto-cli` reads Pareto Security's results on this Mac. It explains each flagged check. It can apply a few safe fixes, and turn a check off or on in the app, but only after the user says yes in chat.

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
- `pareto-cli undo <planid>`: restore the backup (fix) or the old Enabled value (disable/enable).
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
5. Report the real result: backup path, the Pareto re-check result, the undo command. If Pareto still fails, say so.

## Approval workflow for disable and enable (same gate)

1. Run `pareto-cli disable <id>` (or `enable <id>`). It is always a dry run.
2. Show the full dry-run output: key, old value, new value, why, the DOWNSIDE line, plan id, undo command.
3. For `disable`, say it in plain words: the check stops running, and later problems will not be flagged.
4. Say that apply quits the Pareto menu bar app and opens it again (SIGTERM; with the re-check it can take up to 2 minutes). If the app was not running, it is not started.
5. Wait for the user's explicit yes for this check and this action.
6. Run `pareto-cli disable <id> --apply --plan <planid>` (one check at a time).
7. Report the real output: backup path, the value read back, whether the app came back, the undo command. If it prints PROBLEM or exits 1, say so. Do not retry silently.

Never edit `niteo.co.Pareto` by hand with `defaults write`. A running app can overwrite a manual write.

## Rules

- Never run sudo. Never ask for or read a password. For SUDO items, show the printed command and let the user run it.
- There is no `--yes` and no auto-approve. Do not look for a way around the plan gate.
- Never touch password managers, SSH config or keys, the firewall, FileVault, or screen lock settings. Never delete files or users.
- Do not print secrets. `~/.npmrc` can hold tokens: only show the lines the dry run shows.
- Do not use `pareto-cli` to "fix" ACCEPTED checks. Ask the user first.

## Pitfall: accepted is not disabled

`pareto-cli ignore` hides a check only inside pareto-cli. The Pareto app does not read the accepted list, so it keeps flagging the check. To stop the app flagging it, use `pareto-cli disable <id>` (needs the user's yes). A disabled check will not warn if the setting changes later. Tell the user this before they mark checks accepted. A new install has an empty accepted list.

## Troubleshooting

- `pareto-cli doctor` fails: read the line that says FAIL.
- `run` times out: open the Pareto Security menu bar app and check that it is running.
- A check is missing from the catalog after a Pareto update: `git clone https://github.com/ParetoSecurity/pareto-mac`, then `scripts/gen_catalog.py <clone path>` in the pareto-cli repo.
- State is in `~/.pareto-cli` (override: `PARETO_HOME`).
