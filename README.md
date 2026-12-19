# pareto-cli

Agent-friendly command line tool to review and fix [Pareto Security](https://paretosecurity.com) recommendations on macOS, and to operate the app without opening it. It reads what the Pareto Security app flags, explains each flag, and changes something (a fix, a setting, a trust list, a snooze, an app update) **only after a human says yes**.

What you can do in the app's interface, you can do here too: the General switches, snooze and resume, the trust lists in check settings, run checks, open the menu, copy logs, update, quit and start the app, and open the pages its buttons open. Team and license settings and "Reset settings" are left out on purpose.

It is made to be driven by an AI agent (Claude, Hermes Agent, or similar) in a chat with you. You can also run it by hand.

> Pareto Security is a separate project by Niteo. `pareto-cli` is independent and not affiliated with or endorsed by Pareto Security or Niteo. See [NOTICE](NOTICE).

## Requirements

- macOS with the [Pareto Security](https://paretosecurity.com) app installed (it must have run its checks at least once).
- [uv](https://docs.astral.sh/uv/) (or any tool that installs Python packages from git). Python 3.10 or newer.

## Install

    uv tool install git+https://github.com/lionel-selie/pareto-cli

This is not pinned: it follows the `main` branch.

## Upgrade

    uv tool upgrade pareto-cli

## Quick start

    pareto-cli doctor              # is the setup ok?
    pareto-cli                     # same as: status --failing
    pareto-cli status --all        # also shows DISABLED and ACCEPTED checks
    pareto-cli explain <id>        # what a failing check means
    pareto-cli fix list            # which failing checks can be fixed, and how

Check ids are the first 8 characters of the check UUID (any unique prefix of 4 or more hex characters works).

## What `explain` shows

`pareto-cli explain <id>` prints, for one check:

- **What it tests**: what Pareto looks at and when it passes (written after reading the check's Swift source).
- **Why it matters**: the risk behind the check.
- **How to fix**: numbered steps (for example the System Settings path).
- **Commands** you can run yourself (marked when they need `sudo`; pareto-cli never runs them).
- **Admin needed**, **fixability** (AUTO, SUDO, MANUAL, DISABLED) and notes or side effects.
- **The specific flagged item**, as reported by Pareto in its details: for example the CA bundle path and the name of the compromised CA, or the path of an outdated app. If Pareto stores no details for a check, none are shown.
- For checks without hand-written guidance, the check's `checkPasses` source from Pareto Security.

`status --all` shows checks that are normally hidden: DISABLED (turned off in Pareto) and ACCEPTED (risk accepted in pareto-cli). `status --failing` hides them.

## Commands

All commands take `--json`.

| Command | What it does |
|---|---|
| `pareto-cli` | Same as `status --failing`. |
| `status [--failing] [--all]` | Id, group, title, pass/fail, details, age, flags (DISABLED, ACCEPTED, STALE). `--all` also shows DISABLED and ACCEPTED checks. |
| `run` | Ask Pareto to re-check (`paretosecurity://runChecks`), wait, show failing checks. |
| `explain <id>` | What the check tests, why, steps, commands, the flagged item. |
| `fix list` | Failing checks: AUTO, SUDO, MANUAL or DISABLED. |
| `fix <id>` | **Dry run only.** Shows the change, saves a plan. |
| `fix <id> --apply --plan <planid>` | Apply a saved plan. Nothing else can apply. |
| `disable <id>` / `enable <id>` | **Dry run only.** Plan to turn a check off or on in Pareto (`ParetoCheck-<uuid>-Enabled`). |
| `disable <id> --apply --plan <planid>` (same for `enable`) | Apply a saved toggle plan. |
| `settings` | All app settings: General switches, snooze, trust lists (with what you can add). Read-only. |
| `set <name> on\|off` | **Dry run only.** Plan to turn a General switch on or off: `update-check-recent-apps`, `hide-when-passing`, `alternative-colors`, `skip-checks-on-events`, `beta-updates`. |
| `snooze 1h\|1d\|1w` / `resume` | **Dry run only.** Plan to pause the checks or end the pause, like the menu bar items. |
| `trust list [<list>]` | The trust lists `firewall-apps`, `ssh-keys`, `user-accounts`, and the items Pareto flags now. Read-only. |
| `trust add\|remove <list> <item>` | **Dry run only.** Plan to trust an item Pareto flags (so the check skips it), or take it off the list. |
| `<any of the above> --apply --plan <planid>` | Apply a saved plan. |
| `app status` | Running or not, version, last check, snooze. Read-only. |
| `app start` / `app quit` / `app restart` | Open the app, quit it (SIGTERM, never a force-kill), or both. |
| `app menu` / `app logs` | Open the menu bar menu; ask the app to copy its logs to the clipboard. |
| `app update` | **Dry run only.** Plan to let the app check for a newer release and install it. Apply with `--apply --plan <planid>`. |
| `open [<page>]` | Open a page the app's buttons open: `docs`, `support`, `checks`, `check <id>`, `full-disk-access`, `automation`, `login-items`, `permissions-docs`, `helper-docs`. No page: list them. |
| `undo <planid>` | Restore the backup of a fix, or put back the old value of a setting (disable/enable, set, snooze, resume, trust). An app update cannot be undone. |
| `ignore <id> --reason TEXT` / `--list` / `--remove <id>` | Accepted risks (hidden in pareto-cli only). |
| `doctor` | Check the app, the defaults, the URL scheme, the catalog and the state folder. |

## Approval model

- `fix`, `disable`, `enable`, `set`, `snooze`, `resume`, `trust add|remove` and `app update` never write. They print the change and save a **plan** (sha256 id, expires after **30 minutes**).
- `--apply` needs `--plan <planid>`. There is no `--yes`, no auto-approve switch, no environment variable that skips this.
- A plan is refused when it is expired, edited, for another check, setting, value, item or action than the command line says, or when the state it was made for changed (file hash, npm version, the setting's value, the app version). A `trust add` is refused when Pareto no longer flags the item.
- The agent must show you the full dry run and wait for your explicit yes in chat, for each fix, one at a time. See "For AI agents" below.

## Safety limits

- **Never sudo.** All child processes go through `cli_anything/pareto_cli/utils/proc.py`, which has an allow-list of commands and refuses `sudo`, `doas`, `su`, `pkexec` and `osascript`. The only tool commands on it are `npm --version`, `uv --version` and `uv cache dir`. For admin steps the tool prints a command for you to run.
- **Only allow-listed settings keys** can be written: `ParetoCheck-<uuid>-Enabled`, the five General switches (`-bool`), `snoozeTime` (`-int`), and the trust lists `ignoredFirewallApps`, `ignoredSSHKeys`, `ignoredUserAccounts` (`-array`). Team and license keys (`teamAuth`, `teamID`, `license`, ...) are never written or printed.
- **Only fixed pages** can be opened: the app's own URL commands (`runChecks`, `showMenu`, `logs`, `update`), its help pages, a check's page with no details of your Mac, and three System Settings panes. Never `paretosecurity://reset` or `linkDevice`.
- **Backups** before every write, in `<state>/backups/`.
- **Audit log**: every apply, undo and refusal is a JSON line in `<state>/audit.log`.
- **Undo**: `pareto-cli undo <planid>`.
- No fixers for FileVault, screen lock, sleep, firewall, SSH config or keys, or password managers. A trust list only tells Pareto to stop flagging an item; it does not change the firewall, the key or the account. No deleting files or users. Secrets are not printed.
- Two automatic file fixes exist today, both for the package manager check (`61bf7ef7`): `~/.npmrc` (`min-release-age`, `save-exact`) and `~/.config/uv/uv.toml` (`exclude-newer = "2 days"`). `fix` offers the npm fix first, then the uv fix. The uv fix can create the file (and the `~/.config/uv` folder); its undo moves the file to the backups folder and never deletes it. It needs uv 0.9.17 or newer, and after the write it runs `uv cache dir` to make sure uv still reads its config. If uv cannot, the change is put back. Everything else is manual or for a human to run with sudo.

## State

State lives in `~/.pareto-cli` (override with the `PARETO_HOME` environment variable): `accepted.json`, `audit.log`, `plans/`, `backups/`. A new install starts with an **empty** accepted list. If `~/.pareto-cli` does not exist and an older `~/.hermes/pareto` does, the old folder is used.

## Disable and enable a check

`disable` turns a check off in Pareto, so it stops running and later problems are not flagged. Apply steps: back up the whole `niteo.co.Pareto` domain, quit the Pareto app (SIGTERM, no force-kill), write the key, open the app again (only if it was running), run the checks, read the key back. Only the key `ParetoCheck-<uuid>-Enabled` can be written.

Note: `ignore` (accepted) hides a check only inside pareto-cli. The Pareto app keeps flagging it. Use `disable` to stop the app from flagging it, or `trust add` to stop it flagging one item and keep the check on.

## Operate the app

`set`, `snooze`, `resume` and `trust add|remove` use the same safe write as `disable`: back up the domain, quit the app (SIGTERM), write one allow-listed key, open the app again (only if it was running), read the key back. `trust` also re-runs the checks, so the result updates at once.

- **Trust an item instead of turning a check off.** Example, a VPN's firewall exception:

      pareto-cli trust list firewall-apps          # shows the flagged path under "can add"
      pareto-cli trust add firewall-apps "/Library/SystemExtensions/.../io.tailscale...systemextension"
      # read the dry run, then:
      pareto-cli trust add firewall-apps "<same path>" --apply --plan <planid>

  Only an item Pareto flags now (or, for SSH keys, a key name in `~/.ssh`) can be added. SSH keys are stored by file name, as the app does.
- **Snooze** takes its start time at apply, not at the dry run.
- **Launch at login** is a macOS login item, not a Pareto setting: `pareto-cli open login-items`.
- **Permissions** (Full Disk Access, Automation, the System Checks Access helper) need you in System Settings or an admin prompt. `pareto-cli open full-disk-access` (or `automation`, `helper-docs`) takes you there.
- **`app update`** lets the app download and install the newest release from GitHub (a pre-release if `beta-updates` is on). It is gated like a settings change and cannot be undone by pareto-cli.
- **`app logs`** works on admin accounts; the app copies its logs to the clipboard and shows an alert.

## For AI agents

A ready-made skill with the full workflow is in [skills/pareto-cli/SKILL.md](skills/pareto-cli/SKILL.md). Install it by copying the folder `skills/pareto-cli` to `~/.hermes/skills/` or `~/.claude/skills/`. The rules in short:

1. Run `pareto-cli doctor`, `pareto-cli status --failing`, then `pareto-cli explain <id>` for each check the human cares about. Tell the human what it tests, why it matters, and which item was flagged.
2. To change anything, run the dry run (`fix <id>`, `disable <id>`, `enable <id>`, `set`, `snooze`, `resume`, `trust add|remove`, `app update`) and **show the full output to the human in chat**.
3. **Wait for an explicit yes** for that check and that action. A past yes does not count.
4. Apply **one change at a time** with `--apply --plan <planid>`. Report the real result and the undo command.
5. **Never run sudo.** Never read secrets (`~/.npmrc`, SSH keys, keychains). Never edit `niteo.co.Pareto` by hand. Do not look for a way around the plan gate.
6. Do not fix ACCEPTED checks without asking. Remember: `ignore` hides a check only in pareto-cli; `disable` stops the app from flagging it.
7. `app start|quit|restart|menu|logs` and `open` need no plan, but say what you will do first: they act on the human's screen.

### Extending the tool (CLI-Anything)

This project follows the [CLI-Anything](https://github.com/HKUDS/CLI-Anything) methodology (`cli-anything-plugin/HARNESS.md` there, or the `cli-anything-hermes` skill): a Click CLI in the `cli_anything.<software>` namespace package (keep `cli_anything/` without an `__init__.py`), a real backend, `--json` on every command, unit tests plus end-to-end tests of the installed script. To add a feature:

- Read the code and tests first; plan tests before code.
- **Keep the approval gate**: anything that writes is a dry run first, saves a plan, and applies only with `--apply --plan <planid>`. No `--yes`, no environment bypass.
- **Keep the `utils/proc.py` allow-list**: start child processes only through it. A new argv shape must be narrow and have a test that proves other shapes are refused. Never allow sudo, doas, su, pkexec or osascript.
- Keep `data/fixes.json` guidance generic (valid on any Mac).
- Tests must not touch the real Pareto settings or state folder; use the fixtures in `tests/conftest.py` and the fake Mac in `tests/test_toggle.py`.
- All tests must pass (`pytest -q`). Update README, the skill and CHANGELOG.

Layout: `pareto_cli.py` (commands), `core/` (catalog, defaults, status, guidance, fixer, toggle, appwrite, appsettings, appctl, accepted, paths), `utils/proc.py` (child process allow-list), `data/` (catalog, guidance, Swift snippets), `tests/` (with `TEST.md`, the test plan and results), `scripts/gen_catalog.py`. More detail for developers: [cli_anything/pareto_cli/README.md](cli_anything/pareto_cli/README.md).

To add an app setting: put its key in `utils/proc.py` (`PREF_BOOL_KEYS` or `LIST_KEYS`) and in `core/appsettings.py` (`SETTINGS` or `LISTS`), with tests in `tests/test_appsettings.py`. Never add a team or license key.

## Develop

    git clone https://github.com/lionel-selie/pareto-cli && cd pareto-cli
    uv venv && uv pip install -e ".[test]"
    PATH="$PWD/.venv/bin:$PATH" pytest -q      # e2e tests need the pareto-cli script on PATH

Tests never touch the real Pareto settings or the real state folder (fake HOME, temp `PARETO_HOME`, fake defaults file, fake `proc.run`). Test hooks: `PARETO_DEFAULTS_FILE` (read-only input, blocks apply), `PARETO_HOME`, `PARETO_APP_PATH`.

Refresh the check catalog after a Pareto update:

    git clone https://github.com/ParetoSecurity/pareto-mac /tmp/pareto-mac
    python scripts/gen_catalog.py /tmp/pareto-mac

## License

GPL-3.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).
