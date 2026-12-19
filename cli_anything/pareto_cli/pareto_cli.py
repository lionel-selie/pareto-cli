"""pareto-cli: read Pareto Security results and operate the app; change things only after explicit approval.

Read-only by default. Every change (`fix`, `disable`, `enable`, `set`, `snooze`, `resume`,
`trust add|remove`, `app update`) is a dry run that saves a plan. Applying needs the same command
with `--apply --plan <planid>` and nothing else. The tool never runs sudo.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import click

from cli_anything.pareto_cli import __version__
from cli_anything.pareto_cli.core import accepted as accepted_mod
from cli_anything.pareto_cli.core import catalog as cat
from cli_anything.pareto_cli.core import defaults as dfl
from cli_anything.pareto_cli.core import appctl, appsettings, appwrite
from cli_anything.pareto_cli.core import fixer, guidance, paths, status as st, toggle

EXIT_REFUSED = 3
NOT_IN_CLI = ["Team and license settings (link device, team reporting)",
              "Reset settings (wipes everything)"]


def _json_option(f):
    return click.option("--json", "as_json", is_flag=True, help="Machine-readable JSON output.")(f)


def _want_json(ctx, as_json):
    return bool(as_json or (ctx.obj or {}).get("json"))


def _dump(data):
    click.echo(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _view():
    try:
        results, last = dfl.read_results()
    except dfl.DefaultsError as e:
        raise click.ClickException(str(e))
    view = st.build(results, last, accepted_mod.load(), include_unresulted=False)
    return results, view


def _resolve(text, results):
    try:
        return cat.resolve_id(text, st.universe_ids(results))
    except cat.IdError as e:
        raise click.UsageError(str(e))


def _header_line(h):
    ver = f"Pareto Security {h['app_version']}" if h["app_version"] else "Pareto Security"
    parts = [f"{ver}", f"last check {h['last_check_age']} ago"]
    s = (f"{h['total']} checks: {h['passing']} pass, {h['failing']} fail "
         f"({h['failing_actionable']} to act on, {h['failing_disabled']} disabled) | accepted: {h['accepted_total']}")
    return " | ".join(parts) + "\n" + s


def _status_rows_human(rows):
    cols = [
        ("ID", "id"), ("GROUP", "group"), ("TITLE", "title"), ("STATE", "state"),
        ("AGE", "age"), ("FLAGS", lambda r: ",".join(r["flags"])),
        ("DETAILS", lambda r: st.first_line(r["details"])),
    ]
    return st.render_table(rows, cols, widths={"TITLE": 52, "DETAILS": 60, "GROUP": 20})


def _print_status(view, failing, show_all, as_json):
    rows = st.select(view, failing=failing, show_all=show_all)
    if as_json:
        _dump({"header": view["header"], "filter": {"failing": failing, "all": show_all}, "rows": rows})
        return
    click.echo(_header_line(view["header"]))
    click.echo("")
    if rows:
        click.echo(_status_rows_human(rows))
    else:
        click.echo("(no checks match)")
    hidden = view["header"]["failing_disabled"] + view["header"]["failing_accepted"]
    if failing and not show_all and hidden:
        click.echo(f"\n{hidden} failing check(s) hidden (disabled or accepted). Use --all to show them.")


@click.group(invoke_without_command=True, context_settings={"help_option_names": ["-h", "--help"]})
@click.option("--json", "as_json", is_flag=True, help="Machine-readable JSON output (also accepted per command).")
@click.version_option(__version__, prog_name="pareto-cli")
@click.pass_context
def cli(ctx, as_json):
    """pareto-cli: read Pareto Security results; apply fixes only after approval.

    With no command it prints `status --failing`.
    """
    ctx.obj = {"json": as_json}
    if ctx.invoked_subcommand is None:
        _, view = _view()
        _print_status(view, True, False, as_json)


@cli.command("status")
@click.option("--failing", is_flag=True, help="Only failing checks (hides ACCEPTED and DISABLED ones).")
@click.option("--all", "show_all", is_flag=True, help="Include ACCEPTED and DISABLED checks (and checks with no result).")
@_json_option
@click.pass_context
def status_cmd(ctx, failing, show_all, as_json):
    """Show check results: id, group, title, pass/fail, details, age, flags."""
    results, _ = _view()
    view = st.build(results, dfl.read_results()[1], accepted_mod.load(), include_unresulted=show_all)
    _print_status(view, failing, show_all, _want_json(ctx, as_json))


@cli.command("run")
@click.option("--timeout", default=120, show_default=True, help="Seconds to wait for Pareto to finish.")
@_json_option
@click.pass_context
def run_cmd(ctx, timeout, as_json):
    """Ask Pareto Security to re-run all checks, then show failing checks."""
    ok, before, after, msg = dfl.run_checks(timeout=timeout)
    _, view = _view()
    if _want_json(ctx, as_json):
        _dump({"run": {"ok": ok, "last_check_before": before, "last_check_after": after, "message": msg},
               "header": view["header"], "rows": st.select(view, failing=True)})
    else:
        click.echo(f"run: {'OK' if ok else 'FAILED'} - {msg} (lastCheck {before} -> {after})\n")
        _print_status(view, True, False, False)
    if not ok:
        sys.exit(1)


@cli.command("explain")
@click.argument("check_id")
@_json_option
@click.pass_context
def explain_cmd(ctx, check_id, as_json):
    """What a check tests, why it matters, how to fix it, and who can fix it."""
    results, view = _view()
    uuid = _resolve(check_id, results)
    if uuid not in results and uuid not in cat.load_catalog():
        raise click.UsageError("unknown check")
    full = st.build(results, dfl.read_results()[1], accepted_mod.load(), include_unresulted=True)
    row = next((r for r in full["rows"] if r["uuid"] == uuid), None)
    fix = guidance.fixability(uuid, row)
    info = guidance.explain(uuid, row, fix)
    if _want_json(ctx, as_json):
        _dump(info)
        return
    click.echo(f"{info['id']}  {info['title']}")
    click.echo(f"  uuid: {uuid}")
    click.echo(f"  group: {info['group']}   class: {info['class']}   source: {info['source_file']}")
    flags = (" [" + ",".join(info["flags"]) + "]") if info["flags"] else ""
    click.echo(f"  state: {info['state']}{flags}   result age: {info['age']}")
    if info["details"]:
        click.echo("  details:")
        for line in info["details"].splitlines():
            click.echo(f"    {line}")
    click.echo("\nWHAT IT TESTS\n  " + info["tests"])
    click.echo("\nWHY IT MATTERS\n  " + info["why"])
    click.echo("\nHOW TO FIX")
    for i, s in enumerate(info["steps"], 1):
        click.echo(f"  {i}. {s}")
    if info["commands_for_human"]:
        click.echo("  Commands for you to run (pareto-cli never runs sudo):")
        for c in info["commands_for_human"]:
            click.echo(f"    $ {c}")
    admin = {True: "yes", False: "no", None: "unknown"}[info["needs_admin"]]
    click.echo(f"\nNEEDS ADMIN/SUDO: {admin}")
    click.echo(f"FIXABILITY: {info['fixability']}  ({info['fixability_note']})")
    click.echo(f"PARETO-CLI CAN FIX AUTOMATICALLY: {'yes (after your approval)' if info['auto_fixable'] else 'no'}")
    if info["notes"]:
        click.echo(f"NOTES: {info['notes']}")
    if info["trust"]:
        t = info["trust"]
        click.echo(f"TRUST LIST: this check skips items on '{t['list']}' ({t['label']}). "
                   f"To trust a flagged {t['item_word']}: {t['command']}")
    if info["source_logic"] and not info["guidance_written_by_hand"]:
        click.echo("\nSOURCE (checkPasses):\n" + "\n".join("  " + l for l in info["source_logic"].splitlines()[:25]))
    click.echo(f"\nMore: {info['docs']}")


def _fix_list(ctx, as_json, show_all):
    results, view = _view()
    rows = [r for r in view["rows"] if r["state"] == "FAIL" and (show_all or "ACCEPTED" not in r["flags"])]
    out = []
    for r in rows:
        fx = guidance.fixability(r["uuid"], r)
        out.append({"id": r["id"], "uuid": r["uuid"], "title": r["title"], "flags": r["flags"],
                    "fixability": fx["category"], "note": fx["note"]})
    if _want_json(ctx, as_json):
        _dump({"header": view["header"], "fixes": out})
        return
    click.echo(_header_line(view["header"]) + "\n")
    cols = [("ID", "id"), ("FIX", "fixability"), ("TITLE", "title"), ("NOTE", "note")]
    click.echo(st.render_table(out, cols, widths={"TITLE": 50, "NOTE": 80}) if out else "(no failing checks)")
    click.echo("\nAUTO = pareto-cli can do it after your approval | SUDO = you run an admin command | "
               "MANUAL = System Settings steps | DISABLED = check is off in Pareto")


def _print_dry_run(uuid, row, fx, plan, info):
    click.echo("DRY RUN: nothing was changed.\n")
    click.echo(f"Check:       {row['id'] if row else uuid[:8]}  {row['title'] if row else ''}")
    click.echo(f"Fixability:  {fx['category']}  ({fx['note']})")
    if plan:
        click.echo(f"Why:         {plan['why']}")
        click.echo("\nChanges:")
        for op in plan["ops"]:
            where = fixer.tilde(Path(op["path"]))
            if op["op"] == "append_line":
                click.echo(f"  {where}: add line  {op['line']}")
            elif op["op"] == "create_file":
                click.echo(f"  {where}: create the file (it does not exist yet) with the line  {op['line']}")
            elif op["op"] == "prepend_line":
                click.echo(f"  {where}: add line at the top  {op['line']}")
            elif op["op"] == "replace_line_at":
                click.echo(f"  {where}: change line {op['index'] + 1}  exclude-newer = {op.get('old_value')}"
                           f"  ->  {op['line']}")
            else:
                click.echo(f"  {where}: change line  min-release-age={op.get('old_value')}  ->  {op['line']}")
        for d in (plan.get("creates") or {}).get("dirs", []):
            click.echo(f"  {fixer.tilde(Path(d))}/: create this folder (it does not exist yet)")
        click.echo("\nBackup before write:")
        for b in plan["backups"]:
            click.echo(f"  {fixer.tilde(Path(b['path']))}  ->  {b['dest_pattern']}")
        if not plan["backups"]:
            click.echo(f"  none: the file is new. Undo moves it to {paths.backups_dir()}/ and removes the "
                       "folders it made if they are empty.")
        tool = fixer.FIXER_TOOL.get(plan.get("fixer"), "npm")
        if tool == "uv":
            click.echo("\nCheck after write: pareto-cli runs `uv cache dir`, which makes uv read its config. "
                       "If uv cannot read it, the change is put back.")
        for n in plan.get("notes") or []:
            click.echo(f"\nNote: {n}")
        click.echo("\nShell equivalent (for reading; pareto-cli does not run these):")
        for c in plan["commands"]:
            click.echo(f"  {c}")
        click.echo(f"\nPlan id:  {plan['plan_id']}")
        click.echo(f"Created:  {plan['created_iso']}   Expires: {plan['expires_iso']} (30 min)")
        click.echo(f"Valid only while the file and the {tool} version are unchanged.")
        click.echo("\nTo apply, after you approve:")
        click.echo(f"  pareto-cli fix {row['id'] if row else uuid[:8]} --apply --plan {plan['plan_id']}")
        click.echo(f"To undo:\n  pareto-cli undo {plan['plan_id']}")
    else:
        click.echo(f"Why:         {info['why']}")
        click.echo("\nNo automatic fix. What to do:")
        for i, s in enumerate(info["steps"], 1):
            click.echo(f"  {i}. {s}")
        if info["commands_for_human"]:
            click.echo("\nCommands for YOU to run (pareto-cli never runs sudo or asks for a password):")
            for c in info["commands_for_human"]:
                click.echo(f"  $ {c}")
        if info["notes"]:
            click.echo(f"\nNote: {info['notes']}")


@cli.command("fix")
@click.argument("target")
@click.option("--apply", "apply_", is_flag=True, help="Apply a saved plan. Needs --plan.")
@click.option("--plan", "plan_id", default=None, help="Plan id from the dry run.")
@click.option("--no-recheck", is_flag=True, help="After applying, do not re-run Pareto's checks.")
@click.option("--all", "show_all", is_flag=True, help="With `fix list`: include accepted checks.")
@_json_option
@click.pass_context
def fix_cmd(ctx, target, apply_, plan_id, no_recheck, show_all, as_json):
    """`fix list`, or `fix <id>` (always a dry run), or `fix <id> --apply --plan <planid>`."""
    j = _want_json(ctx, as_json)
    if target == "list":
        return _fix_list(ctx, as_json, show_all)
    results, _ = _view()
    uuid = _resolve(target, results)
    if plan_id and not apply_:
        raise click.UsageError("--plan only works together with --apply. Run `fix <id>` first for a dry run.")
    if apply_:
        return _apply(ctx, uuid, plan_id, no_recheck, j)
    full = st.build(results, dfl.read_results()[1], accepted_mod.load(), include_unresulted=True)
    row = next((r for r in full["rows"] if r["uuid"] == uuid), None)
    fx = guidance.fixability(uuid, row)
    info = guidance.explain(uuid, row, fx)
    plan = fx["plan"]
    if plan:
        path = fixer.save_plan(plan)
    if j:
        _dump({"dry_run": True, "check": uuid, "fixability": fx["category"], "note": fx["note"],
               "plan": plan, "plan_file": str(path) if plan else None,
               "steps": info["steps"], "commands_for_human": info["commands_for_human"], "notes": info["notes"]})
    else:
        _print_dry_run(uuid, row, fx, plan, info)
        if plan:
            click.echo(f"Plan file: {path}")


def _apply(ctx, uuid, plan_id, no_recheck, j):
    if not plan_id:
        fixer.audit("apply_refused", check=uuid, plan_arg=None, reason="--apply without --plan")
        click.echo("REFUSED: --apply needs --plan <planid>. Run `pareto-cli fix <id>` first and get approval.", err=True)
        sys.exit(EXIT_REFUSED)
    try:
        res = fixer.apply_plan(uuid, plan_id)
    except fixer.GateRefused as e:
        click.echo(f"REFUSED: {e}", err=True)
        sys.exit(EXIT_REFUSED)
    except fixer.FixReverted as e:
        if j:
            _dump({"applied": False, "reverted": True, "plan_id": plan_id, "reason": str(e)})
        else:
            click.echo(f"REVERTED: {e}")
        sys.exit(1)
    verify = {"config_rules_ok": res["config_ok_after"], "pareto_rechecked": False}
    if not no_recheck:
        ok, before, after, msg = dfl.run_checks(timeout=120)
        verify["pareto_rechecked"] = ok
        verify["pareto_message"] = msg
        if ok:
            results, _ = dfl.read_results()
            r = results.get(uuid)
            verify["pareto_result"] = None if r is None else ("PASS" if r.passes else "FAIL")
            verify["pareto_details"] = None if r is None else st.safe_details(uuid, r.details)
    fixer.audit("verify", plan_id=res["plan_id"], check=uuid, **verify)
    if j:
        _dump({"applied": True, **res, "verify": verify})
        return
    click.echo("APPLIED.\n")
    click.echo(f"  file:    {fixer.tilde(Path(res['target']))}" + ("  (new file)" if res.get("created") else ""))
    for d in res.get("created_dirs") or []:
        click.echo(f"  folder:  {fixer.tilde(Path(d))}  (new)")
    click.echo(f"  backup:  {res['backup'] or 'none (the file is new; undo moves it away)'}")
    click.echo(f"  before:  sha256 {res['before']['sha256'][:16]}  problems: {res['before']['problems']}")
    click.echo(f"  after:   sha256 {res['after']['sha256'][:16]}  problems: {res['after']['problems']}")
    click.echo(f"  audit:   {paths.audit_log()}")
    click.echo(f"\nVerify: config rules {'OK' if verify['config_rules_ok'] else 'STILL FAIL'}.")
    if res.get("tool_check"):
        click.echo(f"{res['tool_check']['tool']} reads the new config: OK")
    if no_recheck:
        click.echo("Pareto re-check skipped (--no-recheck).")
    elif verify["pareto_rechecked"]:
        click.echo(f"Pareto now reports: {verify.get('pareto_result')}"
                   + (f"  ({st.first_line(verify.get('pareto_details'))})" if verify.get("pareto_details") else ""))
        if verify.get("pareto_result") == "FAIL":
            click.echo("The fix did not make Pareto pass. Another cause remains; see `pareto-cli explain`.")
    else:
        click.echo(f"Pareto re-check did not finish: {verify.get('pareto_message')}")
    click.echo(f"Undo: pareto-cli undo {res['plan_id']}")


def _toggle_dry_run_human(plan, row, uuid, pids):
    old, new = plan["old_value"], plan["new_value"]
    click.echo("DRY RUN: nothing was changed.\n")
    click.echo(f"Check:       {row['id'] if row else uuid[:8]}  {row['title'] if row else plan['check_title']}")
    if row:
        click.echo(f"Result now:  {row['state']}" + (f"  ({st.first_line(row['details'])})" if row["details"] else ""))
    click.echo(f"Action:      {plan['action']}")
    click.echo(f"Why:         {plan['why']}")
    if plan["action"] == "disable":
        click.echo(f"DOWNSIDE:    {plan['downside']}")
    else:
        click.echo(f"Note:        {plan['downside']}")
    click.echo("\nChange (app settings, domain " + plan["domain"] + "):")
    click.echo(f"  key:        {plan['key']}")
    click.echo(f"  old value:  {toggle.fmt_value(old)}")
    click.echo(f"  new value:  {toggle.fmt_value(new)}")
    click.echo("\nHow apply works (the app must be quit while the key is written, or it can write its old value back):")
    if pids:
        click.echo(f"  Pareto Security is running now (pid {', '.join(map(str, pids))}). Apply will quit it with SIGTERM,")
        click.echo("  write the key, open the app again, run the checks, and read the key back to verify.")
    else:
        click.echo("  Pareto Security is not running now. Apply will write the key and will NOT start the app.")
    click.echo("\nBackup before write:")
    for b in plan["backups"]:
        click.echo(f"  {b['path']}  ->  {b['dest_pattern']}")
    click.echo("\nSteps (pareto-cli runs these itself, no shell, no sudo):")
    for c in plan["commands"]:
        click.echo(f"  {c}")
    click.echo(f"\nPlan id:  {plan['plan_id']}")
    click.echo(f"Created:  {plan['created_iso']}   Expires: {plan['expires_iso']} (30 min)")
    click.echo("Valid only while the key keeps its current value.")
    click.echo("\nTo apply, after you approve:")
    click.echo(f"  pareto-cli {plan['action']} {row['id'] if row else uuid[:8]} --apply --plan {plan['plan_id']}")
    click.echo(f"To undo:\n  pareto-cli undo {plan['plan_id']}")


def _toggle(ctx, action, check_id, apply_, plan_id, no_recheck, as_json):
    j = _want_json(ctx, as_json)
    results, _ = _view()
    uuid = _resolve(check_id, results)
    if uuid not in cat.load_catalog():
        raise click.UsageError(f"{uuid} is not a check in the catalog")
    if plan_id and not apply_:
        raise click.UsageError(f"--plan only works together with --apply. Run `{action} <id>` first for a dry run.")
    if apply_:
        return _toggle_apply(ctx, action, uuid, plan_id, no_recheck, j)
    full = st.build(results, dfl.read_results()[1], accepted_mod.load(), include_unresulted=True)
    row = next((r for r in full["rows"] if r["uuid"] == uuid), None)
    res = toggle.make_plan(action, uuid, row["title"] if row else uuid)
    if not res["ok"]:
        if j:
            _dump({"dry_run": True, "action": action, "check": uuid, "changes": False, "reason": res["reason"]})
        else:
            click.echo(f"DRY RUN: nothing was changed.\n\nCheck:  {row['id'] if row else uuid[:8]}  {row['title'] if row else ''}")
            click.echo(f"\n{res['reason']}.\nNo plan was saved.")
        return
    plan = res["plan"]
    path = fixer.save_plan(plan)
    pids = toggle.app_pids()
    if j:
        _dump({"dry_run": True, "changes": True, "plan": plan, "plan_file": str(path), "app_running": bool(pids), "app_pids": pids})
    else:
        _toggle_dry_run_human(plan, row, uuid, pids)
        click.echo(f"Plan file: {path}")


def _toggle_apply(ctx, action, uuid, plan_id, no_recheck, j):
    if not plan_id:
        fixer.audit("apply_refused", check=uuid, action=action, plan_arg=None, reason="--apply without --plan")
        click.echo(f"REFUSED: --apply needs --plan <planid>. Run `pareto-cli {action} <id>` first and get approval.", err=True)
        sys.exit(EXIT_REFUSED)
    try:
        res = toggle.apply_plan(action, uuid, plan_id, run_checks=not no_recheck)
    except fixer.GateRefused as e:
        click.echo(f"REFUSED: {e}", err=True)
        sys.exit(EXIT_REFUSED)
    except toggle.ToggleError as e:
        click.echo(f"FAILED: {e}", err=True)
        sys.exit(1)
    _toggle_report(res, "APPLIED" if res["ok"] else "APPLIED WITH PROBLEMS", j, no_recheck)
    if not res["ok"]:
        sys.exit(1)


def _toggle_report(res, head, j, no_recheck=False, fmt=toggle.fmt_value):
    if j:
        _dump({"applied": res["action"] != "undo", "undone": res["action"] == "undo", **res})
    else:
        click.echo(f"{head}.\n")
        click.echo(f"  key:       {res['key']}")
        click.echo(f"  before:    {fmt(res['before'])}")
        click.echo(f"  after:     {fmt(res['after'])}   (read back from the app's settings; wanted {fmt(res['wanted'])})")
        click.echo(f"  backup:    {res['backup']}")
        click.echo(f"  audit:     {paths.audit_log()}")
        if res["app_was_running"]:
            click.echo(f"  app:       was running (pid {', '.join(map(str, res['pids_before']))}); quit with SIGTERM; "
                       f"{'opened again' if res['relaunched'] else 'NOT opened again'}"
                       + (f" (pid {', '.join(map(str, res['pids_after']))})" if res["pids_after"] else ""))
        else:
            click.echo("  app:       was not running; not started")
        c = res["checks"]
        if c.get("ran"):
            click.echo(f"  re-check:  {'OK' if c['ok'] else 'FAILED'} - {c['message']} (lastCheck {c['last_check_before']} -> {c['last_check_after']})")
        elif res["app_was_running"] and no_recheck:
            click.echo("  re-check:  skipped (--no-recheck)")
        else:
            click.echo("  re-check:  not run")
        ts0, ts1 = res.get("check_ts_before"), res.get("check_ts_after")
        if ts0 is not None or ts1 is not None:
            click.echo(f"  result:    check timestamp {ts0} -> {ts1} ({'refreshed' if ts1 != ts0 else 'not refreshed'}); "
                       f"passes={res['check_passes_now']}")
        for p in res["problems"]:
            click.echo(f"  PROBLEM:   {p}")
        if res["action"] != "undo":
            click.echo(f"\nUndo: pareto-cli undo {res['plan_id']}")


def _toggle_options(f):
    f = click.option("--apply", "apply_", is_flag=True, help="Apply a saved plan. Needs --plan.")(f)
    f = click.option("--plan", "plan_id", default=None, help="Plan id from the dry run.")(f)
    f = click.option("--no-recheck", is_flag=True, help="After applying, do not re-run Pareto's checks.")(f)
    return _json_option(f)


@cli.command("disable")
@click.argument("check_id")
@_toggle_options
@click.pass_context
def disable_cmd(ctx, check_id, apply_, plan_id, no_recheck, as_json):
    """Turn a check off in Pareto (always a dry run unless `--apply --plan <planid>`).

    The check stops running, so later problems will not be flagged."""
    _toggle(ctx, "disable", check_id, apply_, plan_id, no_recheck, as_json)


@cli.command("enable")
@click.argument("check_id")
@_toggle_options
@click.pass_context
def enable_cmd(ctx, check_id, apply_, plan_id, no_recheck, as_json):
    """Turn a check on in Pareto (always a dry run unless `--apply --plan <planid>`)."""
    _toggle(ctx, "enable", check_id, apply_, plan_id, no_recheck, as_json)


@cli.command("undo")
@click.argument("plan_id")
@click.option("--no-recheck", is_flag=True, help="For disable/enable plans: do not re-run Pareto's checks.")
@_json_option
@click.pass_context
def undo_cmd(ctx, plan_id, no_recheck, as_json):
    """Undo an applied plan: restore a fix backup, or put back the old value of a setting
    (disable/enable, set, snooze, resume, trust). An app update cannot be undone."""
    plan = None
    try:
        try:
            plan = fixer.load_plan(plan_id)
            kind = plan.get("kind", "fix")
        except fixer.GateRefused:
            kind = "fix"            # fixer.undo_plan raises and audits the same refusal
        if kind == toggle.KIND:
            res = toggle.undo_plan(plan_id, run_checks=not no_recheck)
        elif kind == appsettings.KIND:
            res = appsettings.undo_plan(plan_id, run_checks=not no_recheck)
        elif kind == appctl.UPDATE_KIND:
            fixer.audit("undo_refused", plan_arg=plan_id, reason="app update")
            raise fixer.GateRefused("an app update cannot be undone with pareto-cli. To go back, install an older "
                                    "release from https://github.com/ParetoSecurity/pareto-mac/releases by hand")
        else:
            res = fixer.undo_plan(plan_id)
    except fixer.GateRefused as e:
        click.echo(f"REFUSED: {e}", err=True)
        sys.exit(EXIT_REFUSED)
    except appwrite.WriteError as e:
        click.echo(f"FAILED: {e}", err=True)
        sys.exit(1)
    if kind in (toggle.KIND, appsettings.KIND):
        fmt = toggle.fmt_value if kind == toggle.KIND else (lambda v: _setting_value(plan, v))
        _toggle_report(res, "RESTORED" if res["ok"] else "RESTORED WITH PROBLEMS", _want_json(ctx, as_json),
                       no_recheck and (kind == toggle.KIND or bool(plan.get("run_checks"))), fmt)
        if not res["ok"]:
            sys.exit(1)
        return
    if _want_json(ctx, as_json):
        _dump({"undone": True, **res})
        return
    if res.get("moved_to"):
        click.echo(f"RESTORED: {fixer.tilde(Path(res['target']))} is gone again (pareto-cli had created it).")
        click.echo(f"  moved to:  {res['moved_to']}")
        for d in res.get("removed_dirs") or []:
            click.echo(f"  removed empty folder:  {fixer.tilde(Path(d))}")
        click.echo(f"  (restore verified: {res['restored_ok']})")
        return
    click.echo(f"RESTORED {fixer.tilde(Path(res['target']))} from {res['backup']}")
    click.echo(f"  sha256 {res['before']['sha256'][:16]} -> {res['after']['sha256'][:16]}  (restore verified: {res['restored_ok']})")


# ---------------------------------------------------------------- app settings: settings, set, snooze, resume, trust

def _plist():
    try:
        return dfl.load_plist()
    except dfl.DefaultsError as e:
        raise click.ClickException(str(e))


def _snooze_text(v, now=None):
    if not v:
        return "not snoozed" + (" (0)" if v == 0 else "")
    end = fixer.iso(v / 1000)
    return f"snoozed until {end}" if v > appsettings.now_ms(now or time.time()) else f"snooze ended {end}"


def _setting_value(plan, v):
    """A value of a settings plan in plain words."""
    action = plan["action"]
    if action == "set":
        s = appsettings.SETTINGS[plan["name"]]
        return f"not set (app default: {appsettings.word(s.default)})" if v is None else appsettings.word(v)
    if action in ("snooze", "resume"):
        return _snooze_text(v)
    if v is None:
        return "not set (empty)"
    return "(empty)" if not v else ", ".join(v)


def _plan_options(recheck):
    def deco(f):
        f = click.option("--apply", "apply_", is_flag=True, help="Apply a saved plan. Needs --plan.")(f)
        f = click.option("--plan", "plan_id", default=None, help="Plan id from the dry run.")(f)
        if recheck:
            f = click.option("--no-recheck", is_flag=True, help="After applying, do not re-run Pareto's checks.")(f)
        return _json_option(f)
    return deco


def _setting_dry_run(res, j):
    if not res["ok"]:
        if j:
            _dump({"dry_run": True, "changes": False, "reason": res["reason"], "old_value": res.get("old_value")})
        else:
            click.echo(f"DRY RUN: nothing was changed.\n\n{res['reason']}.\nNo plan was saved.")
        return
    plan = res["plan"]
    path = fixer.save_plan(plan)
    pids = appwrite.app_pids()
    if j:
        _dump({"dry_run": True, "changes": True, "plan": plan, "plan_file": str(path),
               "app_running": bool(pids), "app_pids": pids})
        return
    new = (f"now + {appsettings.SNOOZE_WORDS[plan['duration']]} (the time is taken at apply)"
           if plan["action"] == "snooze" else _setting_value(plan, plan["new_value"]))
    click.echo("DRY RUN: nothing was changed.\n")
    click.echo(f"Change:      {plan['why']}")
    click.echo(f"Setting:     {plan['label']}  ({plan['name']})")
    if plan.get("item"):
        click.echo(f"Item:        {plan['item']}")
    click.echo(f"{'DOWNSIDE:   ' if appsettings.is_risky(plan) else 'Note:       '} {plan['downside']}")
    click.echo("\nChange (app settings, domain " + plan["domain"] + "):")
    click.echo(f"  key:        {plan['key']}")
    click.echo(f"  old value:  {_setting_value(plan, plan['old_value'])}")
    click.echo(f"  new value:  {new}")
    click.echo("\nHow apply works (the app must be quit while the key is written, or it can write its old value back):")
    if pids:
        click.echo(f"  Pareto Security is running now (pid {', '.join(map(str, pids))}). Apply will quit it with SIGTERM,")
        click.echo("  write the key, open the app again" + (", run the checks," if plan["run_checks"] else "")
                   + " and read the key back to verify.")
    else:
        click.echo("  Pareto Security is not running now. Apply will write the key and will NOT start the app.")
    click.echo("\nBackup before write:")
    for b in plan["backups"]:
        click.echo(f"  {b['path']}  ->  {b['dest_pattern']}")
    click.echo("\nSteps (pareto-cli runs these itself, no shell, no sudo):")
    for c in plan["commands"]:
        click.echo(f"  {c}")
    click.echo(f"\nPlan id:  {plan['plan_id']}")
    click.echo(f"Created:  {plan['created_iso']}   Expires: {plan['expires_iso']} (30 min)")
    click.echo("Valid only while the key keeps its current value.")
    click.echo("\nTo apply, after you approve:")
    click.echo(f"  {plan['apply_command']} --plan {plan['plan_id']}")
    click.echo(f"To undo:\n  pareto-cli undo {plan['plan_id']}")
    click.echo(f"Plan file: {path}")


def _setting_apply(action, name, plan_id, no_recheck, j, expect):
    if not plan_id:
        fixer.audit("apply_refused", setting=name, action=action, plan_arg=None, reason="--apply without --plan")
        click.echo("REFUSED: --apply needs --plan <planid>. Run the dry run first (same command without --apply) "
                   "and get approval.", err=True)
        sys.exit(EXIT_REFUSED)
    try:
        plan = fixer.load_plan(plan_id)
    except fixer.GateRefused:
        plan = None                       # apply_plan raises and audits the same refusal
    try:
        res = appsettings.apply_plan(action, name, plan_id, run_checks=not no_recheck, expect=expect)
    except fixer.GateRefused as e:
        click.echo(f"REFUSED: {e}", err=True)
        sys.exit(EXIT_REFUSED)
    except appwrite.WriteError as e:
        click.echo(f"FAILED: {e}", err=True)
        sys.exit(1)
    _toggle_report(res, "APPLIED" if res["ok"] else "APPLIED WITH PROBLEMS", j,
                   no_recheck and bool(plan and plan.get("run_checks")), lambda v: _setting_value(plan, v))
    if not res["ok"]:
        sys.exit(1)


def _no_plan_without_apply(plan_id, apply_):
    if plan_id and not apply_:
        raise click.UsageError("--plan only works together with --apply. Run the command without them first for a dry run.")


@cli.command("settings")
@_json_option
@click.pass_context
def settings_cmd(ctx, as_json):
    """Show the app's settings: General switches, snooze, and the trust lists. Read-only."""
    data = appsettings.read_all(_plist())
    data["launch_at_login"] = {"managed_by": "macOS login items",
                               "how": "pareto-cli open login-items (System Settings > General > Login Items)"}
    data["not_in_pareto_cli"] = NOT_IN_CLI
    if _want_json(ctx, as_json):
        _dump(data)
        return
    rows = [{"name": s["name"], "value": appsettings.word(s["effective"]) + ("" if s["value"] is not None else " (default)"),
             "key": s["key"], "label": s["label"]} for s in data["settings"]]
    rows.append({"name": "launch-at-login", "value": "-", "key": "(macOS login item)",
                 "label": "Automatically launch on system startup: pareto-cli open login-items"})
    click.echo("General (change with: pareto-cli set <name> on|off)\n")
    click.echo(st.render_table(rows, [("NAME", "name"), ("VALUE", "value"), ("KEY", "key"), ("SWITCH IN THE APP", "label")],
                               widths={"SWITCH IN THE APP": 70}))
    sn = data["snooze"]
    click.echo(f"\nSnooze: {_snooze_text(sn['value'])}   (pareto-cli snooze 1h|1d|1w, pareto-cli resume)")
    click.echo("\nTrust lists (pareto-cli trust add|remove <list> <item>)\n")
    for name, t in data["lists"].items():
        click.echo(f"  {name}  [{t['key']}]  {t['label']}")
        click.echo(f"    on the list: {', '.join(t['items']) if t['items'] else '(empty)'}")
        if t["can_add"]:
            click.echo(f"    can add:     {', '.join(t['can_add'])}")
    click.echo("\nNot in pareto-cli: " + "; ".join(NOT_IN_CLI) + ".")


@cli.command("set")
@click.argument("name", required=False)
@click.argument("value", required=False)
@_plan_options(recheck=False)
@click.pass_context
def set_cmd(ctx, name, value, apply_, plan_id, as_json):
    """Turn a switch in the app's General settings on or off (dry run unless `--apply --plan <planid>`).

    NAME is one of: update-check-recent-apps, hide-when-passing, alternative-colors,
    skip-checks-on-events, beta-updates. VALUE is on or off. See `pareto-cli settings`."""
    j = _want_json(ctx, as_json)
    if name == "launch-at-login":
        raise click.UsageError("Launch at login is a macOS login item, not a Pareto setting. "
                               "Run `pareto-cli open login-items` and switch it there")
    if not name or value is None:
        raise click.UsageError(f"give a setting and on|off. Settings: {', '.join(appsettings.SETTINGS)}")
    if name not in appsettings.SETTINGS:
        raise click.UsageError(f"unknown setting '{name}'. Settings: {', '.join(appsettings.SETTINGS)}")
    try:
        v = appsettings.parse_on_off(value)
    except ValueError as e:
        raise click.UsageError(str(e))
    _no_plan_without_apply(plan_id, apply_)
    if apply_:
        return _setting_apply("set", name, plan_id, True, j, {"new_value": v})
    _setting_dry_run(appsettings.make_set_plan(name, v, plist=_plist()), j)


@cli.command("snooze")
@click.argument("duration", type=click.Choice(list(appsettings.SNOOZE_MS)))
@_plan_options(recheck=False)
@click.pass_context
def snooze_cmd(ctx, duration, apply_, plan_id, as_json):
    """Pause the checks for 1h, 1d or 1w, like Snooze in the menu (dry run unless `--apply --plan <planid>`)."""
    j = _want_json(ctx, as_json)
    _no_plan_without_apply(plan_id, apply_)
    if apply_:
        return _setting_apply("snooze", appsettings.SNOOZE_NAME, plan_id, True, j, {"duration": duration})
    _setting_dry_run(appsettings.make_snooze_plan(duration, plist=_plist()), j)


@cli.command("resume")
@_plan_options(recheck=False)
@click.pass_context
def resume_cmd(ctx, apply_, plan_id, as_json):
    """End a snooze now, like Resume checks in the menu (dry run unless `--apply --plan <planid>`)."""
    j = _want_json(ctx, as_json)
    _no_plan_without_apply(plan_id, apply_)
    if apply_:
        return _setting_apply("resume", appsettings.SNOOZE_NAME, plan_id, True, j, None)
    _setting_dry_run(appsettings.make_resume_plan(plist=_plist()), j)


@cli.group("trust")
def trust_grp():
    """Trust lists in check settings: firewall-apps, ssh-keys, user-accounts.

    A trusted item is not flagged by its check. `trust list` shows what is on each list and
    what Pareto flags now (what you can add)."""


@trust_grp.command("list")
@click.argument("list_name", required=False, type=click.Choice(list(appsettings.LISTS)))
@_json_option
@click.pass_context
def trust_list_cmd(ctx, list_name, as_json):
    """Show the trust lists (read-only)."""
    lists = appsettings.read_all(_plist())["lists"]
    if list_name:
        lists = {list_name: lists[list_name]}
    if _want_json(ctx, as_json):
        _dump({"lists": lists})
        return
    for name, t in lists.items():
        click.echo(f"{name}  [{t['key']}]  {t['label']}")
        click.echo(f"  on the list: {', '.join(t['items']) if t['items'] else '(empty)'}")
        click.echo(f"  can add:     {', '.join(t['can_add']) if t['can_add'] else '(nothing flagged now)'}")


def _trust(ctx, add, list_name, item, apply_, plan_id, no_recheck, as_json):
    j = _want_json(ctx, as_json)
    _no_plan_without_apply(plan_id, apply_)
    norm = appsettings.normalize_item(list_name, item)
    if apply_:
        return _setting_apply("trust-add" if add else "trust-remove", list_name, plan_id, no_recheck, j, {"item": norm})
    try:
        res = appsettings.make_trust_plan(add, list_name, item, plist=_plist())
    except ValueError as e:
        raise click.UsageError(str(e))
    _setting_dry_run(res, j)


@trust_grp.command("add")
@click.argument("list_name", type=click.Choice(list(appsettings.LISTS)))
@click.argument("item")
@_plan_options(recheck=True)
@click.pass_context
def trust_add_cmd(ctx, list_name, item, apply_, plan_id, no_recheck, as_json):
    """Add an item Pareto flags to a trust list (dry run unless `--apply --plan <planid>`).

    ITEM: an app path for firewall-apps, a key file name for ssh-keys, a user name for user-accounts."""
    _trust(ctx, True, list_name, item, apply_, plan_id, no_recheck, as_json)


@trust_grp.command("remove")
@click.argument("list_name", type=click.Choice(list(appsettings.LISTS)))
@click.argument("item")
@_plan_options(recheck=True)
@click.pass_context
def trust_remove_cmd(ctx, list_name, item, apply_, plan_id, no_recheck, as_json):
    """Take an item off a trust list, so Pareto checks it again (dry run unless `--apply --plan <planid>`)."""
    _trust(ctx, False, list_name, item, apply_, plan_id, no_recheck, as_json)


# ---------------------------------------------------------------- app control and pages

def _app_result(ctx, as_json, res, ok_key="running", ok_want=True):
    if _want_json(ctx, as_json):
        _dump(res)
    else:
        click.echo(res["message"] + (f" (pid {', '.join(map(str, res['pids']))})" if res.get("pids") else ""))
    if res.get(ok_key) != ok_want:
        sys.exit(1)


@cli.group("app")
def app_grp():
    """Control the Pareto Security app: status, start, quit, restart, menu, logs, update."""


@app_grp.command("status")
@_json_option
@click.pass_context
def app_status_cmd(ctx, as_json):
    """Is the app running, its version, last check and snooze. Read-only."""
    s = appctl.status()
    if _want_json(ctx, as_json):
        _dump(s)
        return
    click.echo(f"app:        {s['app_path']} ({'installed' if s['installed'] else 'NOT FOUND'}), version {s['version'] or '?'}")
    click.echo(f"running:    {'yes, pid ' + ', '.join(map(str, s['pids'])) if s['running'] else 'no'}")
    click.echo(f"last check: {s['last_check_iso'] or 'never'}")
    click.echo(f"snooze:     {_snooze_text(s['snooze']['value'])}")
    if s["settings_error"]:
        click.echo(f"settings:   cannot read ({s['settings_error']})")


@app_grp.command("start")
@_json_option
@click.pass_context
def app_start_cmd(ctx, as_json):
    """Open the app if it is not running."""
    _app_result(ctx, as_json, appctl.start())


@app_grp.command("quit")
@_json_option
@click.pass_context
def app_quit_cmd(ctx, as_json):
    """Quit the app (SIGTERM, like Quit in its menu; never a force-kill)."""
    _app_result(ctx, as_json, appctl.quit_app(), ok_want=False)


@app_grp.command("restart")
@_json_option
@click.pass_context
def app_restart_cmd(ctx, as_json):
    """Quit the app and open it again."""
    res = appctl.restart()
    if _want_json(ctx, as_json):
        _dump(res)
    else:
        click.echo(res["message"])
    if not res["ok"]:
        sys.exit(1)


@app_grp.command("menu")
@_json_option
@click.pass_context
def app_menu_cmd(ctx, as_json):
    """Open the app's menu bar menu on screen."""
    res = appctl.show_menu()
    if _want_json(ctx, as_json):
        _dump(res)
    else:
        click.echo("menu opened" if res["ok"] else f"failed: {res['error']}")
    if not res["ok"]:
        sys.exit(1)


@app_grp.command("logs")
@_json_option
@click.pass_context
def app_logs_cmd(ctx, as_json):
    """Ask the app to copy its logs to the clipboard (admin accounts; the app shows an alert)."""
    res = appctl.copy_logs()
    if _want_json(ctx, as_json):
        _dump(res)
    else:
        click.echo("asked the app to copy its logs to the clipboard; it shows an alert when done"
                   if res["ok"] else f"failed: {res['error']}")
    if not res["ok"]:
        sys.exit(1)


@app_grp.command("update")
@_plan_options(recheck=False)
@click.option("--timeout", default=appctl.UPDATE_TIMEOUT, show_default=True, help="Seconds to wait for a new version.")
@click.pass_context
def app_update_cmd(ctx, apply_, plan_id, timeout, as_json):
    """Check for a newer app release and install it (dry run unless `--apply --plan <planid>`)."""
    j = _want_json(ctx, as_json)
    _no_plan_without_apply(plan_id, apply_)
    if apply_:
        if not plan_id:
            fixer.audit("apply_refused", action="app-update", plan_arg=None, reason="--apply without --plan")
            click.echo("REFUSED: --apply needs --plan <planid>. Run `pareto-cli app update` first and get approval.", err=True)
            sys.exit(EXIT_REFUSED)
        try:
            res = appctl.apply_update(plan_id, timeout=timeout)
        except fixer.GateRefused as e:
            click.echo(f"REFUSED: {e}", err=True)
            sys.exit(EXIT_REFUSED)
        if j:
            _dump(res)
        else:
            click.echo(("UPDATED" if res["updated"] else "NOT UPDATED") + f": {res['message']}")
        if not res["sent"]:
            sys.exit(1)
        return
    res = appctl.make_update_plan()
    if not res["ok"]:
        raise click.ClickException(res["reason"])
    plan = res["plan"]
    path = fixer.save_plan(plan)
    if j:
        _dump({"dry_run": True, "changes": True, "plan": plan, "plan_file": str(path)})
        return
    click.echo("DRY RUN: nothing was changed.\n")
    click.echo(f"Change:      {plan['why']}")
    click.echo(f"Version now: {plan['old_value']}")
    click.echo(f"DOWNSIDE:    {plan['downside']}")
    click.echo("\nSteps (pareto-cli runs these itself, no shell, no sudo):")
    for c in plan["commands"]:
        click.echo(f"  {c}")
    click.echo(f"\nPlan id:  {plan['plan_id']}")
    click.echo(f"Created:  {plan['created_iso']}   Expires: {plan['expires_iso']} (30 min)")
    click.echo("\nTo apply, after you approve:")
    click.echo(f"  {plan['apply_command']} --plan {plan['plan_id']}")
    click.echo(f"Undo: {plan['undo']}")
    click.echo(f"Plan file: {path}")


@cli.command("open")
@click.argument("page", required=False)
@click.argument("check_id", required=False)
@_json_option
@click.pass_context
def open_cmd(ctx, page, check_id, as_json):
    """Open a page the app's buttons open: docs, support, checks, check <id>, full-disk-access,
    automation, login-items, permissions-docs, helper-docs. With no PAGE, list them."""
    j = _want_json(ctx, as_json)
    if not page:
        pages = [{"page": k, "url": v, "what": appctl.PAGE_HELP.get(k, "")} for k, v in appctl.PAGES.items()]
        pages.append({"page": "check <id>", "url": "https://paretosecurity.com/check/<uuid>",
                      "what": "Learn more about one check (no details of this Mac are sent)"})
        if j:
            _dump({"pages": pages})
        else:
            click.echo(st.render_table(pages, [("PAGE", "page"), ("WHAT", "what")], widths={"WHAT": 90}))
        return
    uuid = None
    if page == "check":
        if not check_id:
            raise click.UsageError("give a check id: pareto-cli open check <id>")
        results, _ = dfl.read_results()
        uuid = _resolve(check_id, set(results) | set(cat.load_catalog()))
    elif check_id:
        raise click.UsageError(f"'{page}' takes no check id")
    try:
        res = appctl.open_page(page, uuid)
    except ValueError as e:
        raise click.UsageError(str(e))
    if j:
        _dump(res)
    else:
        click.echo(f"opened {res['url']}" if res["ok"] else f"failed to open {res['url']}: {res['error']}")
    if not res["ok"]:
        sys.exit(1)


@cli.command("ignore")
@click.argument("check_id", required=False)
@click.option("--reason", default=None, help="Why this risk is accepted (required to add).")
@click.option("--list", "list_", is_flag=True, help="Show the accepted-risk list.")
@click.option("--remove", "remove_id", default=None, help="Remove a check from the accepted list.")
@_json_option
@click.pass_context
def ignore_cmd(ctx, check_id, reason, list_, remove_id, as_json):
    """Accept a risk (hides it from `status --failing`), list, or remove."""
    j = _want_json(ctx, as_json)
    results, _ = dfl.read_results()
    if list_:
        acc = accepted_mod.load()
        ids = cat.display_ids(st.universe_ids(results))
        rows = []
        for u, v in sorted(acc.items()):
            c = cat.load_catalog().get(u)
            rows.append({"id": ids.get(u, u[:8]), "uuid": u, "title": c["title_on"] if c else "?",
                         "reason": v["reason"], "added": v["added"]})
        if j:
            _dump({"accepted": rows})
        else:
            click.echo(st.render_table(rows, [("ID", "id"), ("TITLE", "title"), ("REASON", "reason"), ("ADDED", "added")],
                                       widths={"TITLE": 50, "REASON": 70}) if rows else "(none)")
        return
    if remove_id:
        uuid = _resolve(remove_id, set(results) | set(accepted_mod.load()))
        done = accepted_mod.remove(uuid)
        if j:
            _dump({"removed": done, "uuid": uuid})
        else:
            click.echo(f"removed {uuid} from accepted list" if done else f"{uuid} was not on the accepted list")
        return
    if not check_id:
        raise click.UsageError("give a check id, or use --list / --remove")
    if not reason or not reason.strip():
        raise click.UsageError("--reason TEXT is required")
    uuid = _resolve(check_id, results)
    accepted_mod.add(uuid, reason)
    if j:
        _dump({"accepted": uuid, "reason": reason})
    else:
        click.echo(f"accepted {uuid}: {reason}")


@cli.command("doctor")
@_json_option
@click.pass_context
def doctor_cmd(ctx, as_json):
    """Check the app, defaults, URL scheme, catalog and state dir."""
    items = guidance.doctor()
    ok = all(i["ok"] for i in items)
    if _want_json(ctx, as_json):
        _dump({"ok": ok, "checks": items})
    else:
        for i in items:
            click.echo(f"[{'OK' if i['ok'] else 'FAIL'}] {i['name']}: {i['detail']}")
        click.echo("\nAll good." if ok else "\nSome checks failed.")
    if not ok:
        sys.exit(1)


def main():
    cli(prog_name="pareto-cli")


if __name__ == "__main__":
    main()
