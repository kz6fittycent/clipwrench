"""Command line entry point. `mcp` is dispatched before anything heavy is imported."""

import json
import sys

from clipwrench import APP_NAME, __version__


def _pacing(args: list[str]) -> int:
    """pacing [relaxed|brisk|tight] [project]: how readily speech is cut."""
    from pydantic import TypeAdapter

    from clipwrench.core import settings
    from clipwrench.core.edits import SetPacing
    from clipwrench.core.errors import UserError
    from clipwrench.core.project import Project

    try:
        if len(args) == 2:
            project = Project.open(args[1])
            settings.check_pacing(args[0])
            edit = TypeAdapter(SetPacing).validate_python({"op": "set_pacing", "pacing": args[0]})
            project.edit(project.timeline().revision, [edit])
            print(f"{args[1]} is now {args[0]}")
        elif args:
            settings.set_pacing(args[0])
            print(f"New projects start with {args[0]} pacing.")
        else:
            print(f"New projects start with {settings.load().pacing} pacing.")
            print("  relaxed  whole sentences, natural pauses kept")
            print("  brisk    also cuts at pauses over 0.6 seconds")
            print("  tight    cuts at every pause, for fast jump cuts")
            print(f"Change it: {APP_NAME} pacing <name> [project]")
    except UserError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def main() -> int:
    command = sys.argv[1] if len(sys.argv) > 1 else "help"
    if command == "mcp":
        from clipwrench.mcp.server import run_stdio

        run_stdio()
        return 0
    if command == "serve":
        import argparse

        from clipwrench.mcp.server import DEFAULT_PORT, run_http

        options = argparse.ArgumentParser(prog=f"{APP_NAME} serve")
        options.add_argument("--host", default="127.0.0.1")
        options.add_argument("--port", type=int, default=DEFAULT_PORT)
        options.add_argument("--lan", action="store_true", help="allow other machines")
        given = options.parse_args(sys.argv[2:])
        return run_http(given.host, given.port, given.lan)
    if command == "pacing":
        return _pacing(sys.argv[2:])
    if command == "doctor":
        from clipwrench.core.encoders import CANDIDATES, test_encoder

        for candidate in CANDIDATES:
            result = test_encoder(candidate)
            print(f"{'works ' if result.works else 'failed'}  {result.name}: {result.detail}")
        return 0
    if command in ("jobs", "render"):
        from clipwrench.core import jobs
        from clipwrench.core.errors import UserError
        from clipwrench.core.project import Project
        from clipwrench.core.renders import start_render

        try:
            if command == "render":
                print(start_render(Project.open(sys.argv[2])))
            for job in jobs.recent(10):
                print(json.dumps({k: job[k] for k in ("id", "status", "progress", "error")}))
        except UserError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    commands = "mcp, serve, pacing, doctor, jobs, render <project>"
    print(f"{APP_NAME} {__version__} (early). Commands: {commands}")
    return 0 if command == "help" else 2


if __name__ == "__main__":
    sys.exit(main())
