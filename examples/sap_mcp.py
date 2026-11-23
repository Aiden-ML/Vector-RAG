"""Serve a read-only SAP sales order fixture over MCP for the local demo."""

import os
from hmac import compare_digest

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.datastructures import Headers
from starlette.responses import Response

server = FastMCP(
    "Vector SAP demo",
    host="0.0.0.0",
    port=18991,
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(
        allowed_hosts=["demo-sap:18991", "localhost:18991", "127.0.0.1:18991"],
    ),
)

ORDERS = {
    "SO-1042": {"status": "awaiting_approval", "amount_usd": 1200},
    "SO-1043": {"status": "shipped", "amount_usd": 750},
    "SO-1044": {"status": "cancelled", "amount_usd": 350},
}


@server.tool()
def get_sales_order(order_id: str) -> dict:
    """Return the status and amount for one synthetic sales order."""
    order = ORDERS.get(order_id.strip().upper())
    return {"order_id": order_id, **order} if order else {"error": "order_not_found"}


if __name__ == "__main__":
    app = server.streamable_http_app()
    token = os.environ.get("VECTOR_DEMO_SAP_TOKEN")

    async def authenticate(scope, receive, send):
        """Require the configured local fixture token on HTTP requests."""
        if token and scope["type"] == "http":
            authorized = Headers(scope=scope).get("authorization", "").encode()
            if not compare_digest(authorized, f"Bearer {token}".encode()):
                await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(
                    scope, receive, send
                )
                return
        await app(scope, receive, send)

    uvicorn.run(authenticate, host="0.0.0.0", port=18991)
