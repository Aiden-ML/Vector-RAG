"""Standard Model Context Protocol (MCP) Server exposing Vector RAG, SQL, and Workspace tools."""

import asyncio
import json
import os
import sys

from mcp.server.fastmcp import FastMCP

from ..core.config import get_settings
from ..platform import Platform
from .tools import VectorTurnLedger, build_vector_tools


def create_vector_mcp_server(
    platform: Platform | None = None, *, default_user_id: str | None = None
) -> FastMCP:
    """Create a FastMCP server exposing owner-scoped Vector tools to external AI clients."""
    runtime = platform or Platform(get_settings())
    owner = default_user_id or os.getenv("VRAG_MCP_USER_ID", "demo-user")

    mcp = FastMCP(
        name="Vector",
        instructions=(
            "Vector enterprise knowledge base, read-only SQL gateway, and isolated workspace server."
        ),
    )

    def _tools_map():
        ledger = VectorTurnLedger(max_items=50)
        return {fn.__name__: fn for fn in build_vector_tools(runtime, owner, ledger)}

    @mcp.tool()
    async def vector_search_knowledge(query: str, mode: str = "hybrid", top_k: int = 5) -> str:
        """Search Vector hybrid/dense/sparse knowledge base and return [ref:E#] evidence blocks."""
        return await _tools_map()["vector_search_knowledge"](query=query, mode=mode, top_k=top_k)

    @mcp.tool()
    async def vector_list_db_connections() -> str:
        """List authorized external databases and allowlisted tables for this Vector user."""
        return await _tools_map()["vector_list_db_connections"]()

    @mcp.tool()
    async def vector_get_db_schema(connection_id: str) -> str:
        """Inspect allowlisted table schemas for a Vector database connection."""
        return await _tools_map()["vector_get_db_schema"](connection_id=connection_id)

    @mcp.tool()
    async def vector_query_database(connection_id: str, sql: str) -> str:
        """Run a read-only SQLGlot-validated SELECT query against an allowlisted Vector database."""
        return await _tools_map()["vector_query_database"](connection_id=connection_id, sql=sql)

    @mcp.tool()
    async def vector_list_workspace_files(scope: str = "all", prefix: str = "") -> str:
        """List the nested folder tree of Vector knowledge files and user sandbox artifacts."""
        return await _tools_map()["vector_list_workspace_files"](scope=scope, prefix=prefix)

    @mcp.tool()
    async def vector_read_workspace_file(
        scope: str, path: str, start_line: int = 1, end_line: int = 200
    ) -> str:
        """Preview bounded lines of a knowledge file or sandbox artifact."""
        return await _tools_map()["vector_read_workspace_file"](
            scope=scope, path=path, start_line=start_line, end_line=end_line
        )

    @mcp.tool()
    async def vector_write_workspace_file(path: str, content: str) -> str:
        """Write a UTF-8 file strictly inside the user's isolated Vector artifacts sandbox."""
        return await _tools_map()["vector_write_workspace_file"](path=path, content=content)

    @mcp.resource("vector://capabilities")
    def vector_capabilities_resource() -> str:
        """Return Vector Agent capability metadata as JSON."""
        return json.dumps(runtime.agent.capabilities().model_dump(mode="json"), ensure_ascii=False)

    mcp._vector_platform = runtime  # type: ignore[attr-defined]
    return mcp


def main() -> None:
    """Run Vector MCP Server (default stdio; set VRAG_MCP_TRANSPORT=streamable-http for HTTP)."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    transport = os.getenv("VRAG_MCP_TRANSPORT", "stdio")
    server = create_vector_mcp_server()
    server.run(transport=transport)  # type: ignore[arg-type]
