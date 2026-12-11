"""Tool registry: each tool belongs to a group.

player: needs only the FPP API, so it can be served from the Pi.
local:  needs the Mac's show folder.
"""

from __future__ import annotations

import functools
import inspect
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

GROUPS = ("player", "local")
_registry: dict[str, list[tuple[Callable[..., Any], dict[str, Any]]]] = {g: [] for g in GROUPS}


def tool(group: str, *, read_only: bool = True, destructive: bool = False, **kwargs: Any):
    """Register a function as a tool in a group."""
    if group not in _registry:
        raise ValueError(f"unknown tool group {group!r}")

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        ann = ToolAnnotations(readOnlyHint=read_only, destructiveHint=destructive)
        _registry[group].append((fn, {"annotations": ann, **kwargs}))
        return fn

    return deco


def tool_names(group: str) -> list[str]:
    load_all()
    return [fn.__name__ for fn, _ in _registry[group]]


def load_all() -> None:
    from fpp_mcp.tools import local, read, status  # noqa: F401  (each module registers itself)


def _without_host(fn: Callable[..., Any]) -> Callable[..., Any]:
    """The same tool with no `host` argument, so it only ever talks to FPP_HOST."""

    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        return await fn(*args, host=None, **kwargs)

    sig = inspect.signature(fn, eval_str=True)
    params = [p for name, p in sig.parameters.items() if name != "host"]
    wrapper.__signature__ = sig.replace(parameters=params)  # type: ignore[attr-defined]
    return wrapper


def build_server(groups: tuple[str, ...] = GROUPS, allow_host: bool = True) -> MCPServer:
    """allow_host=False drops the per-call `host` argument from every tool."""
    load_all()
    server = MCPServer("fpp-mcp")
    for g in groups:
        for fn, opts in _registry[g]:
            server.tool(**opts)(fn if allow_host else _without_host(fn))
    return server
