"""Lightweight native Anthropic Messages API adapter for httpx/AsyncOpenAI without extra SDK deps."""

import json
from typing import Any

import httpx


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
        elif role in {"user", "assistant"}:
            if content:
                messages.append({"role": role, "content": str(content)})
        elif role == "tool" and content:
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
    return payload


def _anthropic_to_openai_json(data: dict[str, Any], model: str) -> dict[str, Any]:
    text_parts: list[str] = []
    for block in data.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            text_parts.append(str(block.get("text", "")))
    usage = data.get("usage") or {}
    in_tok = int(usage.get("input_tokens") or 0)
    out_tok = int(usage.get("output_tokens") or 0)
    return {
        "id": str(data.get("id") or "msg-anthropic"),
        "object": "chat.completion",
        "created": 0,
        "model": str(data.get("model") or model),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "".join(text_parts)},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": in_tok,
            "completion_tokens": out_tok,
            "total_tokens": in_tok + out_tok,
        },
    }


def _anthropic_sse_to_openai_sse(raw_sse: bytes, model: str) -> bytes:
    out_chunks: list[str] = []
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
        if ev_type == "content_block_delta":
            delta = ev.get("delta") or {}
            text = delta.get("text")
            if text:
                chunk = {
                    "id": "msg-anthropic-stream",
                    "object": "chat.completion.chunk",
                    "created": 0,
                    "model": model,
                    "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}],
                }
                out_chunks.append(f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n")
        elif ev_type == "message_stop":
            done_chunk = {
                "id": "msg-anthropic-stream",
                "object": "chat.completion.chunk",
                "created": 0,
                "model": model,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            }
            out_chunks.append(f"data: {json.dumps(done_chunk, ensure_ascii=False)}\n\n")
            out_chunks.append("data: [DONE]\n\n")
    if not any("[DONE]" in c for c in out_chunks):
        out_chunks.append("data: [DONE]\n\n")
    return "".join(out_chunks).encode("utf-8")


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
            converted = _anthropic_sse_to_openai_sse(resp.content, model)
            return httpx.Response(
                status_code=200,
                headers={"content-type": "text/event-stream"},
                content=converted,
                request=request,
            )

        anth_json = resp.json()
        oai_json = _anthropic_to_openai_json(anth_json, model)
        if is_stream:
            text = oai_json["choices"][0]["message"]["content"]
            sse = (
                f"data: {json.dumps({'id': oai_json['id'], 'object': 'chat.completion.chunk', 'created': 0, 'model': model, 'choices': [{'index': 0, 'delta': {'content': text}, 'finish_reason': 'stop'}]}, ensure_ascii=False)}\n\n"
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
