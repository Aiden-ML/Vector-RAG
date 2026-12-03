"""Verify the order database through the running Vector data API."""

import argparse
import time
from decimal import Decimal
from uuid import uuid4

import httpx


def check(response: httpx.Response, status: int, action: str) -> dict:
    """Report the outcome without exposing account or connection credentials."""
    if response.status_code != status:
        raise RuntimeError(
            f"{action}: expected HTTP {status}, received {response.status_code}"
        )
    print(f"{action}: HTTP {status}", flush=True)
    return response.json()


def main() -> None:
    """Create disposable demo assets, query the fixture, and wait for sync to finish."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url", default="http://127.0.0.1:3080", help="Demo gateway or API URL"
    )
    parser.add_argument(
        "--host", default="demo-orders:5432", help="Fixture host as seen by Vector"
    )
    args = parser.parse_args()
    username = f"orders-demo-{uuid4().hex[:12]}"
    dsn = f"postgresql://vector_example_read:vector-example-read@{args.host}/vector_orders"

    with httpx.Client(base_url=args.url, timeout=60, trust_env=False) as client:
        account = check(
            client.post(
                "/v1/auth/register",
                json={
                    "username": username,
                    "email": f"{username}@example.test",
                    "password": f"Aa1!{uuid4().hex}",
                },
            ),
            201,
            "Register demo account",
        )
        client.headers["Authorization"] = f"Bearer {account['access_token']}"
        source = check(
            client.post(
                "/v1/data/sources", json={"name": "Demo orders", "kind": "database"}
            ),
            201,
            "Create database source",
        )
        source_path = f"/v1/data/sources/{source['id']}"
        connection_path = None
        try:
            connection = check(
                client.post(
                    "/v1/data/db-connections",
                    json={
                        "name": "Demo PostgreSQL",
                        "dsn": dsn,
                        "tables": [
                            {
                                "schema_name": "public",
                                "table_name": "orders",
                                "watermark": "updated_at",
                            }
                        ],
                    },
                ),
                201,
                "Create read-only connection",
            )
            connection_path = f"/v1/data/db-connections/{connection['id']}"
            probe = check(
                client.post(f"{connection_path}/probe"), 200, "Probe PostgreSQL"
            )
            if probe["health"] != "online":
                raise RuntimeError("Expected the demo connection to be online")
            result = check(
                client.post(
                    f"{connection_path}/query",
                    json={
                        "sql": "SELECT order_id, status, amount_usd FROM public.orders "
                        "WHERE order_id = 'SO-1042'"
                    },
                ),
                200,
                "Query order SO-1042",
            )
            if result["row_count"] != 1:
                raise RuntimeError("Expected one demo order")
            order_id, status, amount = result["rows"][0]
            if (order_id, status, Decimal(str(amount))) != (
                "SO-1042",
                "awaiting_approval",
                Decimal(1200),
            ):
                raise RuntimeError("Unexpected demo order result")
            sync = check(
                client.post(
                    f"{connection_path}/sync",
                    json={
                        "source_id": source["id"],
                        "schema_name": "public",
                        "table_name": "orders",
                    },
                ),
                202,
                "Start order sync",
            )
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                response = client.get(f"/v1/data/jobs/{sync['job_id']}")
                response.raise_for_status()
                status = response.json()["status"]
                if status in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(1)
            else:
                raise TimeoutError("Order sync did not finish within 120 seconds")
            if status != "succeeded":
                raise RuntimeError(f"Order sync ended with status {status}")
            print(
                "PASS: SO-1042 awaits approval for USD 1,200 and the order table synced."
            )
        finally:
            try:
                check(client.delete(source_path), 202, "Archive the demo source")
            finally:
                if connection_path:
                    check(
                        client.delete(connection_path),
                        200,
                        "Remove the demo connection",
                    )


if __name__ == "__main__":
    main()
