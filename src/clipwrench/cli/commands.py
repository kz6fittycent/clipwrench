"""The commands people type. Each does its imports itself, to start quickly."""

import json
import sys
import time
from typing import Annotated, Any

import typer

from clipwrench import APP_NAME, APP_TITLE, __version__

app = typer.Typer(
    name=APP_NAME,
    help=f"{APP_TITLE}: your AI edits your videos. Run it without a command to see the screen.",
    epilog=f"Start with: {APP_NAME} connect. Guide: https://github.com/kz6fittycent/clipwrench/wiki",
    add_completion=False,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
Project_ = Annotated[
    str,
    typer.Argument(
        metavar="PROJECT", help="A folder in Videos/ClipWrench, or one of its edits: trip/short"
    ),
]


@app.callback(invoke_without_command=True)
def screen(
    ctx: typer.Context,
    version: Annotated[bool, typer.Option("--version", help="Show the version")] = False,
) -> None:
    if version:
        print(f"{APP_NAME} {__version__}")
        raise typer.Exit
    if ctx.invoked_subcommand:
        return
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        print(ctx.get_help())
        raise typer.Exit
    from clipwrench.tui.app import ClipWrench

    ClipWrench().run()


@app.command("help", hidden=True)
def help_(ctx: typer.Context) -> None:
    print(f"{APP_NAME} {__version__}")
    print(ctx.parent.get_help() if ctx.parent else "")


@app.command()
def connect(
    name: Annotated[str, typer.Argument(metavar="[APP]", help="Such as claude or codex")] = "",
) -> None:
    """Show how to connect your AI app."""
    from clipwrench.core.connect import app as find
    from clipwrench.core.connect import apps

    if not name:
        print("Which AI app do you use?\n")
        for one in apps():
            print(f"  {APP_NAME} connect {one.key:<15} {one.title}")
        return
    chosen = find(name)
    print(f"{chosen.say}\n\n{chosen.text}\n\n{chosen.then}")
    if not chosen.tested:
        print("We have not tried this app ourselves yet.")
    print(f'\nThen ask it, for example: "Use {APP_NAME} to make a short video from my Vacation '
          'folder."')  # fmt: skip


@app.command()
def doctor(
    as_json: Annotated[bool, typer.Option("--json", help="For scripts")] = False,
) -> None:
    """Check that everything works on this computer."""
    from dataclasses import asdict

    from clipwrench.core.health import checks

    found = []
    for check in checks():
        found.append(check)
        if not as_json:
            mark = {"ok": "ok     ", "note": "note   ", "problem": "PROBLEM"}[check.status]
            print(f"{mark}  {check.name}: {check.detail}", flush=True)
            if check.fix:
                print(f"         {check.fix}")
    bad = any(check.status == "problem" for check in found)
    if as_json:
        print(json.dumps([asdict(check) for check in found], indent=2))
    else:
        print("\nSomething needs fixing, see above." if bad else "\nReady to edit.")
    if bad:
        raise typer.Exit(1)


@app.command("jobs")
def jobs_(
    cancel: Annotated[str, typer.Option(metavar="ID", help="Cancel this job")] = "",
    as_json: Annotated[bool, typer.Option("--json", help="For scripts")] = False,
) -> None:
    """Show recent jobs, or cancel one."""
    from clipwrench.core import jobs
    from clipwrench.core.errors import UserError
    from clipwrench.core.words import STATUS_WORDS, clean, job_words

    if cancel:
        job = jobs.get(cancel)
        if job is None:
            raise UserError(f"There is no job '{cancel}'.", f"See: {APP_NAME} jobs")
        if job["status"] in jobs.FINISHED:
            raise UserError(f"That job is already {job['status']}.", "")
        jobs.cancel(cancel)
        print(f"Cancelled: {job_words(job)}")
        return
    recent = jobs.recent(20)
    if as_json:
        keys = ("id", "kind", "project", "status", "progress", "error", "result")
        print(json.dumps([{k: job[k] for k in keys} for job in recent], indent=2))
        return
    if not recent:
        print("No jobs yet.")
    for job in recent:
        words = STATUS_WORDS.get(job["status"], job["status"])
        share = f" {job['progress']:.0%}" if job["status"] == "running" else ""
        print(f"{job['id']}  {words + share:<16} {job_words(job)}  ({clean(job['project'] or '')})")
        if job["error"]:
            print(f"              {clean(job['error'])}")


def _follow(job_id: str) -> dict[str, Any]:
    from clipwrench.core import jobs

    live = sys.stderr.isatty()
    while True:
        job = jobs.get(job_id)
        assert job is not None  # noqa: S101
        if live:
            sys.stderr.write(f"\r{job['progress']:4.0%} ")
            sys.stderr.flush()
        if job["status"] not in jobs.ACTIVE:
            if live:
                sys.stderr.write("\r")
            return job
        time.sleep(0.5)


@app.command()
def render(
    project: Project_,
    size: Annotated[str, typer.Option(help="source, 4k, 1080p or vertical")] = "source",
    wait: Annotated[bool, typer.Option(help="Wait until it is finished")] = True,
) -> None:
    """Render a project's current timeline to a finished file."""
    from typing import get_args

    from clipwrench.core.errors import UserError
    from clipwrench.core.project import Project
    from clipwrench.core.renders import Preset, start_render

    if size not in get_args(Preset):
        raise UserError(
            f"There is no size '{size}'.", f"Use one of: {', '.join(get_args(Preset))}."
        )
    found = Project.open(project)
    name = None if size == "source" else f"{found.plain_name}-{size}.mp4"
    job_id = start_render(found, name, preset=size)  # type: ignore[arg-type]
    if not wait:
        print(job_id)
        return
    try:
        job = _follow(job_id)
    except KeyboardInterrupt:
        print(f"\nIt goes on in the background. To stop it: {APP_NAME} jobs --cancel {job_id}")
        raise typer.Exit(130) from None
    if job["status"] != "done":
        raise UserError(f"The render was not finished ({job['status']}).", job["error"] or "")
    print(found.output / json.loads(job["params"])["output"])


@app.command()
def pacing(
    choice: Annotated[
        str, typer.Argument(metavar="[relaxed|brisk|tight]", help="Shows the setting if empty")
    ] = "",
    project: Annotated[
        str, typer.Argument(metavar="[PROJECT]", help="Only this one; new projects if empty")
    ] = "",
) -> None:
    """Show or set how readily speech is cut."""
    from pydantic import TypeAdapter

    from clipwrench.core import settings
    from clipwrench.core.edits import SetPacing
    from clipwrench.core.project import Project

    if project:
        settings.check_pacing(choice)
        found = Project.open(project)
        edit = TypeAdapter(SetPacing).validate_python({"op": "set_pacing", "pacing": choice})
        found.edit(found.timeline().revision, [edit])
        print(f"{project} is now {choice}")
    elif choice:
        settings.set_pacing(choice)
        print(f"New projects start with {choice} pacing.")
    else:
        print(f"New projects start with {settings.load().pacing} pacing.")
        print("  relaxed  whole sentences, natural pauses kept")
        print("  brisk    also cuts at pauses over 0.6 seconds")
        print("  tight    cuts at every pause, for fast jump cuts")
        print(f"Change it: {APP_NAME} pacing <name> [project]")


@app.command()
def mcp() -> None:
    """For your AI app: it starts this by itself."""
    from clipwrench.mcp.server import run_stdio

    run_stdio()


@app.command()
def serve(
    host: Annotated[str, typer.Option(help="Address to listen on")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="Port to listen on")] = 8765,
    lan: Annotated[bool, typer.Option("--lan", help="Allow other machines")] = False,
) -> None:
    """For AI apps that need a web address."""
    from clipwrench.mcp.server import run_http

    raise typer.Exit(run_http(host, port, lan))


def run() -> int:
    from clipwrench.core.errors import UserError

    try:
        result = app(prog_name=APP_NAME, standalone_mode=False)
    except UserError as exc:
        print(exc, file=sys.stderr)
        return 1
    except typer.Abort:
        return 130
    except Exception as exc:
        if hasattr(exc, "format_message") and hasattr(exc, "exit_code"):  # a mistyped command
            print(f"{exc.format_message()} See: {APP_NAME} --help", file=sys.stderr)
            return int(exc.exit_code)
        raise
    return result if isinstance(result, int) else 0
