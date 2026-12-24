"""Command line entry point. `mcp` is dispatched before anything heavy is imported."""

import sys


def main() -> int:
    if sys.argv[1:] == ["mcp"]:
        from clipwrench.mcp.server import run_stdio

        run_stdio()
        return 0
    from clipwrench.cli.commands import run

    return run()


if __name__ == "__main__":
    sys.exit(main())
