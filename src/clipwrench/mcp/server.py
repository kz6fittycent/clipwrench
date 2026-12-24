"""Starting the server, on stdio or HTTP."""

import hmac
import os
import secrets
import sys
import threading
from typing import TYPE_CHECKING, Any

from clipwrench.core import jobs
from clipwrench.core.paths import state_dir
from clipwrench.mcp import (
    prompts,
    tools_deliver,
    tools_edit,
    tools_listen,
    tools_look,
    tools_publish,
)
from clipwrench.mcp.app import refuse_unknown, server
from clipwrench.mcp.watch import Watch

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

__all__ = ["prompts", "tools_deliver", "tools_edit", "tools_listen", "tools_look", "tools_publish"]

DEFAULT_PORT = 8765


def run_stdio() -> None:
    # The SDK keeps stdout for the protocol and sends stray output to stderr.
    threading.Thread(target=jobs.resume_interrupted, daemon=True).start()
    server.middleware.extend([Watch("stdio"), refuse_unknown])
    server.run()


def access_token() -> str:
    """Made once and kept private to the user, so clients don't need setting up again."""
    path = state_dir() / "http-token"
    if not path.exists():
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as file:
            file.write(secrets.token_urlsafe(32))
    return path.read_text().strip()


class RequireToken:
    def __init__(self, app: "ASGIApp", token: str) -> None:
        self.app, self.expected = app, f"Bearer {token}".encode()

    async def __call__(self, scope: "Scope", receive: "Receive", send: "Send") -> None:
        if scope["type"] == "http":
            given = [v for k, v in scope["headers"] if k.lower() == b"authorization"]
            if len(given) != 1 or not hmac.compare_digest(given[0], self.expected):
                headers = [(b"www-authenticate", b"Bearer"), (b"content-type", b"text/plain")]
                await send({"type": "http.response.start", "status": 401, "headers": headers})
                await send({"type": "http.response.body", "body": b"A valid token is required.\n"})
                return
        await self.app(scope, receive, send)


def http_app(host: str, port: int, token: str | None) -> Any:
    from clipwrench.mcp.sdk import TransportSecuritySettings

    names = {"127.0.0.1", "localhost", "[::1]", host} - {"0.0.0.0", "::"}  # noqa: S104
    hosts = [f"{name}:{port}" for name in sorted(names)]
    security = TransportSecuritySettings(
        allowed_hosts=hosts, allowed_origins=[f"http://{name}" for name in hosts]
    )
    app = server.streamable_http_app(host=host, stateless_http=True, json_response=True,
                                     transport_security=security)  # fmt: skip
    return RequireToken(app, token) if token else app


def _say(text: str) -> None:
    sys.stderr.write(text + "\n")
    sys.stderr.flush()


def run_http(host: str, port: int, lan: bool) -> int:
    import uvicorn

    if host not in ("127.0.0.1", "localhost", "::1") and not lan:
        _say(f"Listening on {host} lets other machines in. Add --lan if you want that.")
        return 2
    if host in ("0.0.0.0", "::"):  # noqa: S104
        _say("Give this machine's own address with --host, such as 192.168.1.20.")
        return 2
    if lan:
        _say(
            "WARNING: anyone on your network who has the token can use this server, see your "
            "footage and fill your disk. The connection is not encrypted."
        )
    server.middleware.extend([Watch("http"), refuse_unknown])
    token = access_token()
    _say(f"URL: http://{host}:{port}/mcp\nToken: {token}")
    threading.Thread(target=jobs.resume_interrupted, daemon=True).start()
    uvicorn.run(http_app(host, port, token), host=host, port=port, log_level="warning")
    return 0
