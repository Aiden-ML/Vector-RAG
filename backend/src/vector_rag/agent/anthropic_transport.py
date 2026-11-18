"""Lightweight native Anthropic Messages API adapter for httpx/AsyncOpenAI without extra SDK deps."""

import json
from typing import Any

import httpx


def _convert_tools(oai_tools: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    converted: list[dict[str, Any]] = []
    for tool in oai_tools or []:
        if not isinstance(tool, dict):
            continue
        fn = tool.get("function") if tool.get("type") == "function" else tool
        if not isinstance(fn, dict) or not fn.get("name"):
            continue
        schema = fn.get("parameters")
        if not isinstance(schema, dict):
            schema = {"type": "object", "properties": {}}
        item: dict[str, Any] = {
            "name": str(fn["name"]),
            "input_schema": schema,
        }
        if fn.get("description"):
            item["description"] = str(fn["description"])
        converted.append(item)
    return converted


def _convert_tool_choice(oai_choice: Any) -> dict[str, Any] | None:
    if oai_choice is None:
        return None
    if oai_choice == "auto":
        return {"type": "auto"}
    if oai_choice == "required":
        return {"type": "any"}
    if oai_choice == "none":
        return {"type": "none"}
    if isinstance(oai_choice, dict):
        fn = oai_choice.get("function")
        if isinstance(fn, dict) and fn.get("name"):
            return {"type": "tool", "name": str(fn["name"])}
    return None


def _openai_to_anthropic_payload(body: dict[str, Any]) -> dict[str, Any]:
    system_parts: list[str] = []
    messages: list[dict[str, Any]] = []

    for msg in body.get("messages") or []:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if isinstance(content, list):
            text_pieces = [
                str(part.get("text", ""))
                for part in content
                if isinstance(part, dict) and part.get("type") == "text"
            ]
            content = "\n".join(p for p in text_pieces if p)

        if role == "system":
            if content:
                system_parts.append(str(content))
            continue

        if role == "assistant":
            blocks: list[dict[str, Any]] = []
            if content:
                blocks.append({"type": "text", "text": str(content)})
            for tc in msg.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                raw_args = fn.get("arguments", "{}")
                try:
                    parsed_input = (
                        json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args or {})
                    )
                except Exception:
                    parsed_input = {"raw": str(raw_args)}
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": str(tc.get("id") or "toolu_1"),
                        "name": str(fn.get("name") or ""),
                        "input": parsed_input if isinstance(parsed_input, dict) else {},
                    }
                )
            if blocks:
                messages.append({"role": "assistant", "content": blocks})
            continue

        if role == "tool":
            tool_result_block = {
                "type": "tool_result",
                "tool_use_id": str(msg.get("tool_call_id") or "toolu_1"),
                "content": str(content or ""),
            }
            if (
                messages
                and messages[-1]["role"] == "user"
                and isinstance(messages[-1]["content"], list)
            ):
                messages[-1]["content"].append(tool_result_block)
            else:
                messages.append({"role": "user", "content": [tool_result_block]})
            continue

        if role == "user" and content:
            messages.append({"role": "user", "content": str(content)})

    if not messages:
        messages = [{"role": "user", "content": "Hello"}]

    payload: dict[str, Any] = {
        "model": body.get("model", "claude-3-5-sonnet-20241022"),
        "max_tokens": int(body.get("max_tokens") or body.get("max_completion_tokens") or 2048),
        "messages": messages,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    if body.get("temperature") is not None:
        payload["temperature"] = body["temperature"]
    if body.get("stream"):
        payload["stream"] = True

    tools = _convert_tools(body.get("tools"))
    if tools:
        payload["tools"] = tools
        tc_choice = _convert_tool_choice(body.get("tool_choice"))
        if tc_choice is not None:
            payload["tool_choice"] = tc_choice
    return payload


def _anthropic_to_openai_json(data: dict[str, Any], model: str) -> dict[str, Any]:
    text_parts: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    for block in data.get("content") or []:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype == "text":
            text_parts.append(str(block.get("text", "")))
        elif btype == "tool_use":
            tool_calls.append(
                {
                    "id": str(block.get("id") or f"toolu_{len(tool_calls) + 1}"),
                    "type": "function",
                    "function": {
                        "name": str(block.get("name") or ""),
                        "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
                    },
                }
            )

    usage = data.get("usage") or {}
    in_tok = int(usage.get("input_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or 0)
    message: dict[str, Any] = {
        "role": "assistant",
        "content": "".join(text_parts) if text_parts else (None if tool_calls else ""),
    }
    if tool_calls:
        message["tool_calls"] = tool_calls

    finish_reason = "tool_calls" if tool_calls else "stop"
    return {
        "id": str(data.get("id") or "msg-anthropic"),
        "object": "chat.completion",
        "created": 0,
        "model": str(data.get("model") or model),
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": in_tok,
            "completion_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
        },
    }


def _anthropic_sse_to_openai_sse(
    raw_sse: bytes, model: str
) -> tuple[bytes | None, dict[str, Any] | None]:
    """Convert Anthropic SSE to OpenAI SSE. Returns (None, error_dict) if an error event occurred."""
    out_chunks: list[str] = []
    tool_index_by_block: dict[int, int] = {}
    next_tool_idx = 0
    saw_tool_use = False

    for line in raw_sse.decode("utf-8", errors="replace").splitlines():
        if not line.startswith("data:"):
            continue
        raw = line[5:].strip()
        if not raw or raw == "[DONE]":
            continue
        try:
            ev = json.loads(raw)
        except Exception:
            continue
        ev_type = ev.get("type")
        if ev_type == "error":
            err_obj = ev.get("error") if isinstance(ev.get("error"), dict) else {}
            return None, {
                "error": {
                    "type": str(err_obj.get("type") or "anthropic_stream_error"),
                    "message": str(
                        err_obj.get("message") or "Upstream Anthropic stream returned an error"
                    ),
                }
            }
        if ev_type == "content_block_start":
            block = ev.get("content_block") or {}
            block_idx = int(ev.get("index", 0))
            if isinstance(block, dict) and block.get("type") == "tool_use":
                saw_tool_use = True
                t_idx = next_tool_idx
                next_tool_idx += 1
                tool_index_by_block[block_idx] = t_idx
                chunk = {
                    "id": "msg-anthropic-stream",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": model,
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": t_idx,
                                        "id": str(block.get("id") or f"toolu_{t_idx + 1}"),
                                        "type": "function",
                                        "function": {
                                            "name": str(block.get("name") or ""),
                                            "arguments": "",
                                        },
                                    }
                                ]
                            },
                            "finish_reason": None,
                        }
                    ],
                }
                out_chunks.append(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n")
        elif ev_type == "content_block_delta":
            delta = ev.get("delta") or {}
            block_idx = int(ev.get("index", 0))
            if delta.get("type") == "input_json_delta" and block_idx in tool_index_by_block:
                t_idx = tool_index_by_block[block_idx]
                partial = str(delta.get("partial_json") or "")
                if partial:
                    chunk = {
                        "id": "msg-anthropic-stream",
                        "object": "chat.completion.chunk",
                        "created": 0,
                        "model": model,
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": t_idx,
                                            "function": {"arguments": partial},
                                        }
                                    ]
                                },
                                "finish_reason": None,
                            }
                        ],
                    }
                    out_chunks.append(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n")
            elif delta.get("text"):
                chunk = {
                    "id": "msg-anthropic-stream",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": model,
                    "choices": [
                        {"index": 0, "delta": {"content": delta["text"]}, "finish_reason": None}
                    ],
                }
                out_chunks.append(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n")
        elif ev_type == "message_stop":
            done_chunk = {
                "id": "msg-anthropic-stream",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "delta": {},
                        "finish_reason": "tool_calls" if saw_tool_use else "stop",
                    }
                ],
            }
            out_chunks.append(f"data: {json.dumps(done_chunk, ensure_ascii=False)}\n\n")
            out_chunks.append("data: [DONE]\n\n")

    if not any("[DONE]" in c for c in out_chunks):
        out_chunks.append("data: [DONE]\n\n")
    return "".join(out_chunks).encode("utf-8"), None


class AnthropicMessagesTransport(httpx.AsyncBaseTransport):
    """Translates OpenAI /chat/completions calls into native Anthropic /v1/messages calls."""

    def __init__(self, *, base_url: str, api_key: str, inner_client: httpx.AsyncClient):
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._inner = inner_client

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        raw_body = await request.aread()
        oai_payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
        model = str(oai_payload.get("model") or "claude-3-5-sonnet-20241022")
        is_stream = bool(oai_payload.get("stream"))
        anth_payload = _openai_to_anthropic_payload(oai_payload)

        target_url = (
            f"{self._base_url}/messages"
            if self._base_url.endswith("/v1")
            else f"{self._base_url}/v1/messages"
        )
        headers = {
            "content-type": "application/json",
            "anthropic-version": "2023-06-01",
        }
        if self._api_key:
            headers["x-api-key"] = self._api_key

        resp = await self._inner.post(target_url, headers=headers, json=anth_payload)
        if resp.status_code >= 400:
            return httpx.Response(
                status_code=resp.status_code,
                headers={"content-type": resp.headers.get("content-type", "application/json")},
                content=resp.content,
                request=request,
            )

        if is_stream and "text/event-stream" in resp.headers.get("content-type", ""):
            converted, stream_err = _anthropic_sse_to_openai_sse(resp.content, model)
            if stream_err is not None or converted is None:
                return httpx.Response(
                    status_code=502,
                    headers={"content-type": "application/json"},
                    content=json.dumps(stream_err or {"error": {"message": "Stream error"}}).encode(
                        "utf-8"
                    ),
                    request=request,
                )
            return httpx.Response(
                status_code=200,
                headers={"content-type": "text/event-stream"},
                content=converted,
                request=request,
            )

        anth_json = resp.json()
        if isinstance(anth_json, dict) and anth_json.get("type") == "error":
            return httpx.Response(
                status_code=502,
                headers={"content-type": "application/json"},
                content=json.dumps(anth_json).encode("utf-8"),
                request=request,
            )
        oai_json = _anthropic_to_openai_json(anth_json, model)
        if is_stream:
            msg = oai_json["choices"][0]["message"]
            delta: dict[str, Any] = {}
            if msg.get("content"):
                delta["content"] = msg["content"]
            if msg.get("tool_calls"):
                delta["tool_calls"] = [
                    {**tc, "index": idx} for idx, tc in enumerate(msg["tool_calls"])
                ]
            sse = (
                f"data: {json.dumps({'id': oai_json['id'], 'object': 'chat.completion.chunk', 'created': 0, 'model': model, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': oai_json['choices'][0]['finish_reason']}]}, ensure_ascii=False)}\n\n"
                "data: [DONE]\n\n"
            ).encode("utf-8")
            return httpx.Response(
                status_code=200,
                headers={"content-type": "text/event-stream"},
                content=sse,
                request=request,
            )
        return httpx.Response(
            status_code=200,
            headers={"content-type": "application/json"},
            content=json.dumps(oai_json, ensure_ascii=False).encode("utf-8"),
            request=request,
        )
