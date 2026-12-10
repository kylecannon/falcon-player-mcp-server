"""Entry points: `fpp-mcp` (stdio, both groups) and `fpp-mcp serve-http` (player group)."""

from __future__ import annotations

import argparse

from fpp_mcp.tools.registry import build_server


def serve_http(host: str, port: int) -> None:
    import uvicorn

    server = build_server(("player",), allow_host=False)
    app = server.streamable_http_app(json_response=True, stateless_http=True, host=host)
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="fpp-mcp")
    sub = parser.add_subparsers(dest="command")
    http = sub.add_parser("serve-http", help="serve the player tools over Streamable HTTP")
    http.add_argument("--host", default="127.0.0.1")
    http.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    if args.command == "serve-http":
        serve_http(args.host, args.port)
    else:
        build_server().run("stdio")
