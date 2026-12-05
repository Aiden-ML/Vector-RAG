"""Check the demo gateway contracts used by model settings and Agent tools."""

import json
import runpy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def gateway():
    script = Path(__file__).resolve().parents[1] / "demo" / "demo_model_gateway.py"
    return runpy.run_path(str(script))


def test_model_discovery_lists_the_demo_chat_model(gateway):
    with TestClient(gateway["app"]) as client:
        response = client.get("/v1/models")

    assert response.status_code == 200
    assert [model["id"] for model in response.json()["data"]] == ["vector-demo-chat"]


def test_sap_tool_uses_the_order_from_the_current_turn(gateway):
    tool_name = "mcp_sap-demo__get_sales_order"
    previous_call = {"function": {"name": tool_name, "arguments": '{"order_id":"SO-1042"}'}}
    request = {
        "messages": [
            {"role": "user", "content": "Look up SO-1042"},
            {"role": "assistant", "tool_calls": [previous_call]},
            {"role": "tool", "name": tool_name, "content": '{"status":"awaiting_approval"}'},
            {"role": "user", "content": "Look up SO-1043"},
        ],
        "tools": [{"function": {"name": tool_name}}],
    }

    _, calls = gateway["_decide_response"](request)

    assert calls[0]["function"]["name"] == tool_name
    assert json.loads(calls[0]["function"]["arguments"]) == {"order_id": "SO-1043"}


def test_order_query_uses_the_fixture_primary_key(gateway):
    catalog = [{"connection_id": "demo-orders", "tables": ["public.orders"]}]
    request = {
        "messages": [
            {"role": "user", "content": "Look up SO-1042 in the database"},
            {"role": "tool", "name": "vector_list_db_connections", "content": json.dumps(catalog)},
        ],
        "tools": [{"function": {"name": "vector_query_database"}}],
    }

    _, calls = gateway["_decide_response"](request)

    assert json.loads(calls[0]["function"]["arguments"]) == {
        "connection_id": "demo-orders",
        "sql": "SELECT order_id, status, amount_usd FROM public.orders WHERE order_id = 'SO-1042'",
    }


@pytest.mark.parametrize(
    ("prompt", "tool_name", "arguments", "label"),
    [
        ("List evaluation tools", "list_tools", {}, "Evaluation tool catalog"),
        ("List Phoenix tools", "list_tools", {}, "Evaluation tool catalog"),
        (
            "Read https://www.iana.org/help/example-domains",
            "vector_fetch_webpage",
            {"url": "https://www.iana.org/help/example-domains"},
            "IANA reference page",
        ),
    ],
)
def test_demo_tool_reports_the_current_result(gateway, prompt, tool_name, arguments, label):
    request = {
        "messages": [{"role": "user", "content": prompt}],
        "tools": [{"function": {"name": tool_name}}],
    }

    _, [call] = gateway["_decide_response"](request)
    assert call["function"]["name"] == tool_name
    assert json.loads(call["function"]["arguments"]) == arguments

    request["messages"].extend(
        [
            {"role": "assistant", "tool_calls": [call]},
            {"role": "tool", "name": tool_name, "content": "Result from the current tool call"},
        ]
    )
    response, calls = gateway["_decide_response"](request)

    assert calls is None
    assert response == f"{label}: Result from the current tool call"
