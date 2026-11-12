"""MCP Client bridge for connecting external MCP servers (e.g., Playwright browser, GitHub)."""

import json
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal

from agno.tools.mcp import MCPTools

from ..core.config import Settings
from ..core.errors import VectorError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class MCPServerConfig:
    """Validated external MCP server definition loaded from VRAG_MCP_SERVERS_JSON."""

    name: str
    transport: Literal["streamable-http", "sse", "stdio"]
    url: str | None = None
    command: str | None = None
    timeout_seconds: int = 15
    include_tools: list[str] | None = None
    exclude_tools: list[str] | None = None
    env: dict[str, str] = field(default_factory=dict)


def parse_mcp_servers(settings: Settings) -> list[MCPServerConfig]:
    """Parse configured external MCP servers without leaking env secrets."""
    raw = settings.mcp_servers_json.strip()
    if not raw:
        return []
    try:
        items = json.loads(raw)
        if not isinstance(items, list):
            raise ValueError("VRAG_MCP_SERVERS_JSON must be a JSON array")
    except Exception:
        raise VectorError(
            "invalid_mcp_config", "VRAG_MCP_SERVERS_JSON must be valid JSON", 500
        ) from None

    configs: list[MCPServerConfig] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        transport = str(item.get("transport") or "streamable-http").strip()
        if not name or transport not in {"streamable-http", "sse", "stdio"}:
            continue
        if transport == "stdio":
            if not settings.allow_stdio_mcp:
                log.warning("Skipping stdio MCP server %s because allow_stdio_mcp=False", name)
                continue
            cmd = str(item.get("command") or "").strip()
            if not cmd:
                continue
            configs.append(
                MCPServerConfig(
                    name=name,
                    transport="stdio",
                    command=cmd,
                    timeout_seconds=int(item.get("timeout_seconds") or 15),
                    include_tools=item.get("include_tools"),
                    exclude_tools=item.get("exclude_tools"),
                    env={str(k): str(v) for k, v in (item.get("env") or {}).items()},
                )
            )
        else:
            url = str(item.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            configs.append(
                MCPServerConfig(
                    name=name,
                    transport=transport,  # type: ignore[arg-type]
                    url=url,
                    timeout_seconds=int(item.get("timeout_seconds") or 15),
                    include_tools=item.get("include_tools"),
                    exclude_tools=item.get("exclude_tools"),
                )
            )
    return configs


def summarize_mcp_servers(settings: Settings) -> list[dict[str, Any]]:
    """Return non-sensitive metadata for configured external MCP servers."""
    try:
        configs = parse_mcp_servers(settings)
    except VectorError:
        return []
    return [
        {
            "name": cfg.name,
            "transport": cfg.transport,
            "endpoint": cfg.url if cfg.transport != "stdio" else "stdio",
        }
        for cfg in configs
    ]


@asynccontextmanager
async def open_mcp_toolkits(
    settings: Settings,
    *,
    enabled: bool = True,
    server_names: list[str] | None = None,
):
    """Connect configured MCP servers for one turn and close all sessions cleanly."""
    if not enabled:
        yield [], []
        return
    configs = parse_mcp_servers(settings)
    if server_names:
        wanted = set(server_names)
        configs = [cfg for cfg in configs if cfg.name in wanted]
    if not configs:
        yield [], []
        return

    toolkits: list[MCPTools] = []
    warnings: list[str] = []
    async with AsyncExitStack() as stack:
        for cfg in configs:
            try:
                if cfg.transport == "stdio":
                    tk = MCPTools(
                        command=cfg.command,
                        name=cfg.name,
                        transport="stdio",
                        env=cfg.env or None,
                        timeout_seconds=cfg.timeout_seconds,
                        include_tools=cfg.include_tools,
                        exclude_tools=cfg.exclude_tools,
                        tool_name_prefix=f"mcp_{cfg.name}_",
                    )
                else:
                    tk = MCPTools(
                        url=cfg.url,
                        name=cfg.name,
                        transport=cfg.transport,
                        timeout_seconds=cfg.timeout_seconds,
                        include_tools=cfg.include_tools,
                        exclude_tools=cfg.exclude_tools,
                        tool_name_prefix=f"mcp_{cfg.name}_",
                    )
                await stack.enter_async_context(tk)
                toolkits.append(tk)
            except Exception as exc:
                log.warning("MCP server %s unavailable (%s)", cfg.name, type(exc).__name__)
                warnings.append(f"mcp_unavailable:{cfg.name}")
        yield toolkits, warnings
