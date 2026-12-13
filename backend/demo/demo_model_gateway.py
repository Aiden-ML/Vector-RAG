"""Context-aware local OpenAI-compatible + Rerank + OTLP gateway for the Vector full backend demo.

Provides:
- GET  /v1/models           (model discovery for Vector settings)
- POST /v1/embeddings       (1024-dim semantic token/trigram feature-hash vectors + redaction leak sensor)
- POST /v1/rerank           (deterministic query-document lexical + phrase reranker)
- POST /v1/chat/completions (supports RAG QA, query rewrite, Agno tool-calling loops, SSE streaming,
                             Subagent delegation, Plan/Goal modes, MemoryManager, and Ragas LLM Judge)
- POST /v1/traces           (OTLP/HTTP trace sink verifying Arize Phoenix OpenInference export)
- GET  /__demo/stats        (live telemetry counters for automated demo verification)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import time
from collections import Counter
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="Vector Demo Model & OTLP Gateway")

STATS: dict[str, Any] = {
    "embeddings_calls": 0,
    "embedded_texts": 0,
    "redaction_leak_detected": False,
    "rerank_calls": 0,
    "chat_calls": 0,
    "stream_calls": 0,
    "otlp_batches": 0,
    "otlp_bytes": 0,
}

TOKEN_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")
REF_E_RE = re.compile(r"\[ref:(E\d+)\]")
SQL_Q_RE = re.compile(r"\[sql:(Q\d+)\]")
DEMO_ORDER_RE = re.compile(r"\bSO-\d{4}\b", re.IGNORECASE)
SAP_ORDER_TOOL = "mcp_sap-demo__get_sales_order"
DEMO_REFERENCE_PAGE = "https://www.iana.org/help/example-domains"


def _tokens(text: str) -> list[str]:
    return [t.lower() for t in TOKEN_RE.findall(text or "")]


def _semantic_embed(text: str, dims: int = 1024) -> list[float]:
    """Deterministic 1024-dim normalized bag-of-tokens + char-trigram vector."""
    vec = [0.0] * dims
    toks = _tokens(text)
    if not toks:
        vec[0] = 1.0
        return vec
    for tok in toks:
        digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % dims
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign * 2.0
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                tri = tok[i : i + 3]
                td = hashlib.blake2b(tri.encode("utf-8"), digest_size=4).digest()
                tidx = int.from_bytes(td, "big") % dims
                vec[tidx] += 0.35
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def _extract_user_message(messages: list[dict[str, Any]]) -> str:
    for msg in reversed(messages):
        if msg.get("role") == "user":
            content = msg.get("content", "")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return " ".join(
                    str(part.get("text", "")) for part in content if isinstance(part, dict)
                )
    return ""


def _tool_names(body: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for tool in body.get("tools") or []:
        if isinstance(tool, dict):
            fn = tool.get("function") or {}
            name = fn.get("name") or tool.get("name")
            if name:
                names.add(str(name))
    return names


def _collect_tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for msg in messages:
        if msg.get("role") == "tool":
            raw = msg.get("content", "")
            try:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                parsed = {"raw": str(raw)}
            results.append({"name": msg.get("name", ""), "data": parsed, "raw": str(raw)})
    return results


def _called_tool_names(messages: list[dict[str, Any]]) -> set[str]:
    called: set[str] = set()
    for msg in messages:
        if msg.get("role") == "tool" and msg.get("name"):
            called.add(str(msg["name"]))
        if msg.get("role") == "assistant":
            for tc in msg.get("tool_calls") or []:
                fn = (tc.get("function") or {}) if isinstance(tc, dict) else {}
                if fn.get("name"):
                    called.add(str(fn["name"]))
    return called


def _find_first_db_connection(tool_results: list[dict[str, Any]]) -> tuple[str, str, str] | None:
    for item in tool_results:
        data = item["data"]
        conns = (
            data
            if isinstance(data, list)
            else (data.get("connections") if isinstance(data, dict) else None)
        )
        if isinstance(conns, list):
            for conn in conns:
                if not isinstance(conn, dict):
                    continue
                cid = conn.get("connection_id") or conn.get("id")
                tables = conn.get("tables") or []
                if cid and tables:
                    t0 = tables[0]
                    if isinstance(t0, str) and "." in t0:
                        schema, table = t0.split(".", 1)
                        return str(cid), schema, table
                    if isinstance(t0, dict) and t0.get("table_name"):
                        return (
                            str(cid),
                            str(t0.get("schema_name") or "public"),
                            str(t0["table_name"]),
                        )
    return None


def _chat_payload(
    *,
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    model: str = "vector-demo-chat",
) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {
        "id": f"chatcmpl-demo-{int(time.time() * 1000)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": msg,
                "finish_reason": "tool_calls" if tool_calls else "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 120,
            "completion_tokens": max(16, len((content or "").split()) * 2),
            "total_tokens": 120 + max(16, len((content or "").split()) * 2),
        },
    }


def _stream_sse(
    *,
    content: str | None = None,
    tool_calls: list[dict[str, Any]] | None = None,
    model: str = "vector-demo-chat",
):
    cid = f"chatcmpl-demo-{int(time.time() * 1000)}"
    created = int(time.time())
    if tool_calls:
        chunk = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "delta": {
                        "role": "assistant",
                        "tool_calls": [
                            {
                                "index": idx,
                                "id": tc["id"],
                                "type": "function",
                                "function": tc["function"],
                            }
                            for idx, tc in enumerate(tool_calls)
                        ],
                    },
                    "finish_reason": None,
                }
            ],
        }
        yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
        end_chunk = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
            "usage": {"prompt_tokens": 96, "completion_tokens": 24, "total_tokens": 120},
        }
        yield f"data: {json.dumps(end_chunk, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"
        return

    text = content or ""
    step = max(12, len(text) // 4 or 1)
    for i in range(0, len(text), step):
        part = text[i : i + step]
        chunk = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": {"content": part}, "finish_reason": None}],
        }
        yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"
    final_chunk = {
        "id": cid,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": 128,
            "completion_tokens": max(18, len(text.split()) * 2),
            "total_tokens": 128 + max(18, len(text.split()) * 2),
        },
    }
    yield f"data: {json.dumps(final_chunk, ensure_ascii=False)}\n\n"
    yield "data: [DONE]\n\n"


def _decide_response(body: dict[str, Any]) -> tuple[str | None, list[dict[str, Any]] | None]:
    messages = body.get("messages") or []
    full_prompt = json.dumps(messages, ensure_ascii=False)
    user_q = _extract_user_message(messages)
    user_q_lower = user_q.lower()
    available_tools = _tool_names(body)
    tool_results = _collect_tool_results(messages)
    called_names = _called_tool_names(messages)

    # 1. Ragas LLM-as-a-Judge
    if "strict Ragas evaluation judge" in full_prompt:
        has_ref = "[ref:E" in full_prompt
        return (
            json.dumps(
                {
                    "faithfulness": 0.95 if has_ref else 0.72,
                    "answer_relevancy": 0.93,
                    "context_precision": 0.91 if has_ref else 0.65,
                    "context_recall": 0.94 if has_ref else 0.68,
                }
            ),
            None,
        )

    # 2. Vector Query Rewriter
    if "rewrite the user question into a concise search query" in full_prompt.lower() or (
        "search query rewriter" in full_prompt.lower()
    ):
        clean_q = re.sub(r"[^\w\u4e00-\u9fff\s-]+", " ", user_q).strip()
        return clean_q[:180] or "Vector architecture PostgreSQL Qdrant", None

    # 3. Agno MemoryManager (uses memory tools like add_memory / update_memory)
    if "add_memory" in available_tools:
        if not tool_results:
            return (
                None,
                [
                    {
                        "id": "call_mem_add_1",
                        "type": "function",
                        "function": {
                            "name": "add_memory",
                            "arguments": json.dumps(
                                {
                                    "memory": f"User prefers concise evidence-backed Vector engineering summaries ({user_q[:80]}).",
                                    "topics": ["vector", "preferences"],
                                },
                                ensure_ascii=False,
                            ),
                        },
                    }
                ],
            )
        return "Memory updated.", None

    # 4. Direct Vector RAG PromptBuilder (no tools, evidence blocks embedded in prompt)
    if "enterprise knowledge and code retrieval assistant" in full_prompt and not available_tools:
        if "[simulate_bad_citation]" in user_q_lower:
            return "Simulated ungrounded response citing a nonexistent source [ref:E99].", None
        refs = REF_E_RE.findall(full_prompt)
        if not refs:
            return (
                "No verified Vector knowledge-base evidence was found to answer this question.",
                None,
            )
        # Extract snippet from E1 section in user prompt
        snippet = "Vector runs on PostgreSQL 16 and Qdrant with hybrid retrieval, SQLGlot read-only SQL gateway, Agno Agent, and Ragas/TrustRAG evaluation."
        m = re.search(r"\[ref:E1\][^\n]*\n(.+?)(?:\n\n|\Z)", user_q, re.DOTALL)
        if m:
            first_lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()][:2]
            if first_lines:
                snippet = " ".join(first_lines)[:320]
        return f"Based on verified Vector evidence: {snippet} [ref:E1].", None

    # 5. Agent Tool-Calling Flows (Agno VectorAgentService)
    if "[simulate_bad_citation]" in user_q_lower:
        if (
            "vector_search_knowledge" in available_tools
            and "vector_search_knowledge" not in called_names
        ):
            return (
                None,
                [
                    {
                        "id": "call_rag_badcite",
                        "type": "function",
                        "function": {
                            "name": "vector_search_knowledge",
                            "arguments": json.dumps({"query": "Vector architecture SLA"}),
                        },
                    }
                ],
            )
        return "This answer intentionally cites an invalid reference [ref:E99].", None

    order_match = DEMO_ORDER_RE.search(user_q)
    demo_tool = None
    if order_match and SAP_ORDER_TOOL in available_tools:
        order_id = order_match.group().upper()
        demo_tool = (SAP_ORDER_TOOL, {"order_id": order_id}, f"SAP order {order_id}")
    elif DEMO_REFERENCE_PAGE in user_q and "vector_fetch_webpage" in available_tools:
        demo_tool = ("vector_fetch_webpage", {"url": DEMO_REFERENCE_PAGE}, "IANA reference page")
    elif "list_tools" in available_tools and any(
        prompt in user_q_lower for prompt in ("list evaluation tools", "list phoenix tools")
    ):
        demo_tool = ("list_tools", {}, "Evaluation tool catalog")

    if demo_tool:
        tool_name, arguments, label = demo_tool
        last_user_index = next(
            index
            for index in reversed(range(len(messages)))
            if messages[index].get("role") == "user"
        )
        current_turn = messages[last_user_index + 1 :]
        if tool_name not in _called_tool_names(current_turn):
            return None, [
                {
                    "id": f"call_demo_{tool_name}",
                    "type": "function",
                    "function": {
                        "name": tool_name,
                        "arguments": json.dumps(arguments),
                    },
                }
            ]
        results = _collect_tool_results(current_turn)
        if results:
            return f"{label}: {results[-1]['raw'][:1200]}", None
        return f"{label}: the tool did not return a result.", None

    is_plan_mode = "Create an actionable numbered execution plan" in full_prompt
    is_goal_mode = "[GOAL_COMPLETE]" in full_prompt
    wants_subagent = any(k in user_q_lower for k in ("subagent", "delegate", "委派", "子智能体"))
    wants_sql = any(
        k in user_q_lower
        for k in ("sql", "database", "order", "revenue", "sales", "数据库", "订单", "营收")
    )
    wants_rag = (
        any(
            k in user_q_lower
            for k in (
                "architecture",
                "qdrant",
                "postgresql",
                "sla",
                "quota",
                "billing",
                "policy",
                "redaction",
                "rag",
                "架构",
                "配额",
                "安全",
                "plan",
                "goal",
            )
        )
        or not wants_sql
    )

    # Step 5a: Subagent delegation
    if (
        wants_subagent
        and "vector_delegate_subagent" in available_tools
        and "vector_delegate_subagent" not in called_names
    ):
        return (
            None,
            [
                {
                    "id": "call_subagent_1",
                    "type": "function",
                    "function": {
                        "name": "vector_delegate_subagent",
                        "arguments": json.dumps(
                            {
                                "specialist": "knowledge_researcher",
                                "task": "Verify Vector storage architecture and retrieval SLA with citations.",
                            }
                        ),
                    },
                }
            ],
        )

    # Step 5b: Initial discovery calls (RAG and/or DB list)
    pending_calls: list[dict[str, Any]] = []
    if (
        wants_rag
        and "vector_search_knowledge" in available_tools
        and "vector_search_knowledge" not in called_names
        and not wants_subagent
    ):
        pending_calls.append(
            {
                "id": "call_rag_1",
                "type": "function",
                "function": {
                    "name": "vector_search_knowledge",
                    "arguments": json.dumps({"query": user_q[:200], "top_k": 4}),
                },
            }
        )
    if (
        wants_sql
        and "vector_list_db_connections" in available_tools
        and "vector_list_db_connections" not in called_names
    ):
        pending_calls.append(
            {
                "id": "call_db_list_1",
                "type": "function",
                "function": {"name": "vector_list_db_connections", "arguments": "{}"},
            }
        )
    if pending_calls:
        return None, pending_calls

    # Step 5c: Execute read-only SQL query once connection_id & table are discovered
    if (
        wants_sql
        and "vector_query_database" in available_tools
        and "vector_query_database" not in called_names
    ):
        conn_info = _find_first_db_connection(tool_results)
        if conn_info:
            cid, schema, table = conn_info
            sql = f"SELECT * FROM {schema}.{table} ORDER BY id LIMIT 10"
            if table == "orders" and order_match:
                order_id = order_match.group().upper()
                sql = (
                    f"SELECT order_id, status, amount_usd FROM {schema}.{table} "
                    f"WHERE order_id = '{order_id}'"
                )
            return (
                None,
                [
                    {
                        "id": "call_db_query_1",
                        "type": "function",
                        "function": {
                            "name": "vector_query_database",
                            "arguments": json.dumps(
                                {
                                    "connection_id": cid,
                                    "sql": sql,
                                }
                            ),
                        },
                    }
                ],
            )

    # Step 5d: In PLAN mode, persist structured execution plan artifact if tool available
    if (
        is_plan_mode
        and "vector_write_workspace_file" in available_tools
        and "vector_write_workspace_file" not in called_names
    ):
        return (
            None,
            [
                {
                    "id": "call_write_plan_1",
                    "type": "function",
                    "function": {
                        "name": "vector_write_workspace_file",
                        "arguments": json.dumps(
                            {
                                "path": "plans/vector_rollout_plan.md",
                                "content": (
                                    "# Vector Rollout Execution Plan\n\n"
                                    "1. Ingest architecture specs & source modules into PostgreSQL + Qdrant.\n"
                                    "2. Validate Hybrid RRF retrieval and SQLGlot read-only gateway.\n"
                                    "3. Run Ragas + TrustRAG evaluation gate before version promotion.\n"
                                ),
                            }
                        ),
                    },
                }
            ],
        )

    # Step 5e: Synthesize final grounded answer citing real [ref:E#] and [sql:Q#] from tool outputs
    has_rag_ev = any("E1" in r["raw"] for r in tool_results)
    has_sql_ev = any("Q1" in r["raw"] for r in tool_results)
    parts: list[str] = []
    if is_plan_mode:
        parts.append(
            "### Structured Execution Plan\n"
            "1. Audit PostgreSQL 16 + Qdrant storage and hybrid retrieval SLA [ref:E1].\n"
            "2. Validate SQLGlot read-only gateway rules and workspace artifact persistence.\n"
            "3. Gate production document promotion through Ragas + TrustRAG evaluation.\n"
            "Saved plan artifact to `artifacts/plans/vector_rollout_plan.md`."
        )
    else:
        if has_rag_ev:
            parts.append(
                "Vector operates on PostgreSQL 16 and Qdrant with Hybrid RRF search, visibility double-check, and strict citation verification [ref:E1]."
            )
        if has_sql_ev:
            parts.append(
                "Live read-only SQL gateway query succeeded against the whitelisted business table and returned verified rows [sql:Q1]."
            )
        if not parts:
            parts.append("Completed Vector Agent turn cleanly.")
    if is_goal_mode:
        parts.append("\n\n[GOAL_COMPLETE]")
    return " ".join(parts), None


@app.get("/v1/models")
async def list_models() -> dict[str, Any]:
    """Advertise the fixture chat model through OpenAI-compatible discovery."""
    return {
        "object": "list",
        "data": [
            {"id": "vector-demo-chat", "object": "model", "created": 0, "owned_by": "vector-demo"}
        ],
    }


@app.post("/v1/embeddings")
async def embeddings(request: Request):
    body = await request.json()
    inputs = body.get("input") or []
    if isinstance(inputs, str):
        inputs = [inputs]
    STATS["embeddings_calls"] += 1
    STATS["embedded_texts"] += len(inputs)
    for text in inputs:
        if "BEGIN PRIVATE KEY" in str(text) or "VectorDemoSecretKeyNeverAllowed" in str(text):
            STATS["redaction_leak_detected"] = True
    return {
        "object": "list",
        "model": body.get("model", "vector-demo-embed-1024"),
        "data": [
            {"object": "embedding", "index": idx, "embedding": _semantic_embed(str(text))}
            for idx, text in enumerate(inputs)
        ],
        "usage": {"prompt_tokens": sum(len(str(t).split()) for t in inputs), "total_tokens": 0},
    }


@app.post("/v1/rerank")
async def rerank(request: Request):
    body = await request.json()
    STATS["rerank_calls"] += 1
    query = str(body.get("query") or "")
    docs = body.get("documents") or []
    q_counts = Counter(_tokens(query))
    q_total = sum(q_counts.values()) or 1
    scored = []
    for idx, doc in enumerate(docs):
        text = doc if isinstance(doc, str) else str(doc.get("text", ""))
        d_counts = Counter(_tokens(text))
        overlap = sum((q_counts & d_counts).values())
        score = round(min(0.99, 0.25 + 0.74 * (overlap / q_total)), 4)
        scored.append({"index": idx, "relevance_score": score})
    scored.sort(key=lambda item: item["relevance_score"], reverse=True)
    top_n = body.get("top_n")
    if isinstance(top_n, int) and top_n > 0:
        scored = scored[:top_n]
    return {"model": body.get("model", "vector-demo-rerank"), "results": scored}


@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    STATS["chat_calls"] += 1
    model = str(body.get("model") or "vector-demo-chat")
    content, tool_calls = _decide_response(body)
    if body.get("stream"):
        STATS["stream_calls"] += 1
        return StreamingResponse(
            _stream_sse(content=content, tool_calls=tool_calls, model=model),
            media_type="text/event-stream",
        )
    return JSONResponse(_chat_payload(content=content, tool_calls=tool_calls, model=model))


@app.post("/v1/traces")
async def receive_otlp_traces(request: Request):
    raw = await request.body()
    STATS["otlp_batches"] += 1
    STATS["otlp_bytes"] += len(raw)
    return JSONResponse({"partialSuccess": {}})


@app.get("/__demo/stats")
async def demo_stats():
    return STATS


@app.get("/health")
async def health():
    return {"status": "ok", "service": "vector-demo-gateway"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18990)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
