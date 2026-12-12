"""Check the synthetic SAP MCP endpoint through the real MCP client."""

import asyncio
import json
import os

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent


async def main() -> None:
    """List the fixture tool and verify the status of a sample order."""
    url = "http://127.0.0.1:18991/mcp"
    token = os.environ.get("VECTOR_DEMO_SAP_TOKEN")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if token:
        async with httpx.AsyncClient(trust_env=False) as unsigned:
            response = await unsigned.post(url, json={})
            assert response.status_code == 401
    async with (
        httpx.AsyncClient(headers=headers, trust_env=False) as transport,
        streamable_http_client(url, http_client=transport) as (
            incoming,
            outgoing,
            _session_id,
        ),
        ClientSession(incoming, outgoing) as client,
    ):
        await client.initialize()
        tools = await client.list_tools()
        assert any(tool.name == "get_sales_order" for tool in tools.tools)
        result = await client.call_tool("get_sales_order", {"order_id": "SO-1042"})
        assert not result.isError
        payload = result.structuredContent
        if payload is None:
            assert isinstance(result.content[0], TextContent)
            payload = json.loads(result.content[0].text)
        assert payload["status"] == "awaiting_approval"
    print("SAP demo MCP returned the expected order status.")


if __name__ == "__main__":
    asyncio.run(main())
