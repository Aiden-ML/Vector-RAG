"""管理账户的模型配置，由服务端检查模型连接。"""

from time import perf_counter
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter
from pydantic import Field, SecretStr
from sqlalchemy import select, update

from .api_support import Input, Runtime, User
from .core.db import lock
from .core.errors import VectorError, not_found
from .models import UserModel
from .rag.clients import call_rerank_endpoint

router = APIRouter(prefix="/v1/models")
ModelProtocol = Literal["openai", "anthropic", "google", "ollama"]
RerankProtocol = Literal["auto", "dashscope", "openai"]


class RerankerConfigUpsert(Input):
    provider_id: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=500)
    api_key: SecretStr | None = None
    protocol: RerankProtocol = "auto"


class RerankerProbeRequest(Input):
    model_id: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=500)
    api_key: SecretStr | None = None
    protocol: RerankProtocol = "auto"


class RerankerDiscoverRequest(Input):
    base_url: str = Field(min_length=1, max_length=500)
    api_key: SecretStr | None = None
    protocol: RerankProtocol = "auto"


class UserModelCreate(Input):
    name: str = Field(min_length=1, max_length=200)
    provider_id: str = Field(min_length=1, max_length=64)
    protocol: ModelProtocol = "openai"
    model_id: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=500)
    api_key: SecretStr | None = None
    is_default: bool = False
    extra: dict[str, Any] = Field(default_factory=dict)


class UserModelUpdate(Input):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    provider_id: str | None = Field(default=None, min_length=1, max_length=64)
    protocol: ModelProtocol | None = None
    model_id: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: str | None = Field(default=None, min_length=1, max_length=500)
    api_key: SecretStr | None = None
    is_default: bool | None = None
    extra: dict[str, Any] | None = None


class ModelProbeRequest(Input):
    provider_id: str | None = Field(default=None, max_length=64)
    protocol: ModelProtocol = "openai"
    base_url: str = Field(min_length=1, max_length=500)
    api_key: SecretStr | None = None


def _validate_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise VectorError("invalid_url", "Model base_url must be a valid http/https URL", 422)
    return cleaned


def _key_hint(raw_key: str) -> str | None:
    s = raw_key.strip()
    if not s:
        return None
    if len(s) <= 8:
        return "****"
    return f"{s[:4]}...{s[-4:]}"


def _serialize(item: UserModel) -> dict[str, Any]:
    return {
        "id": item.id,
        "name": item.name,
        "provider_id": item.provider_id,
        "protocol": item.protocol,
        "model_id": item.model_id,
        "base_url": item.base_url,
        "has_api_key": bool(item.encrypted_api_key),
        "api_key_hint": item.api_key_hint,
        "is_default": item.is_default,
        "extra": item.extra or {},
        "created_at": item.created_at,
    }


@router.get("")
async def list_models(user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        rows = await session.scalars(
            select(UserModel)
            .where(UserModel.user_id == user, ~UserModel.provider_id.startswith("rerank:"))
            .order_by(UserModel.is_default.desc(), UserModel.created_at.desc(), UserModel.id)
        )
        return [_serialize(row) for row in rows]


def _serialize_reranker(item: UserModel | None, runtime: Runtime) -> dict[str, Any]:
    default_model = runtime.settings.rerank_model
    default_enabled = bool(runtime.settings.rerank_base_url and runtime.settings.rerank_api_key)
    if item is None:
        return {
            "mode": "local",
            "default_model": default_model,
            "default_enabled": default_enabled,
            "external": None,
        }
    extra = item.extra or {}
    return {
        "mode": "external",
        "default_model": default_model,
        "default_enabled": default_enabled,
        "external": {
            "id": item.id,
            "provider_id": str(extra.get("rerank_provider") or item.provider_id.removeprefix("rerank:")),
            "model_id": item.model_id,
            "base_url": item.base_url,
            "protocol": extra.get("rerank_protocol", "auto"),
            "has_api_key": bool(item.encrypted_api_key),
            "api_key_hint": item.api_key_hint,
        },
    }


@router.get("/rerank")
async def get_reranker_config(user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        item = await session.scalar(
            select(UserModel).where(
                UserModel.user_id == user, UserModel.provider_id.startswith("rerank:")
            )
        )
        return _serialize_reranker(item, runtime)


@router.put("/rerank")
async def upsert_reranker_config(body: RerankerConfigUpsert, user: User, runtime: Runtime):
    base_url = _validate_url(body.base_url)
    raw_key = body.api_key.get_secret_value().strip() if body.api_key else ""
    scoped_provider = f"rerank:{body.provider_id}"[:64]
    async with runtime.sessions.begin() as session:
        await lock(session, "user_models", user, "rerank")
        item = await session.scalar(
            select(UserModel).where(
                UserModel.user_id == user, UserModel.provider_id.startswith("rerank:")
            )
        )
        extra_payload = {
            "role": "rerank",
            "rerank_provider": body.provider_id,
            "rerank_protocol": body.protocol,
        }
        if item is None:
            encrypted = runtime.cipher.encrypt(SecretStr(raw_key)) if raw_key else b""
            item = UserModel(
                user_id=user,
                name=body.model_id,
                provider_id=scoped_provider,
                protocol="openai",
                model_id=body.model_id,
                base_url=base_url,
                encrypted_api_key=encrypted,
                api_key_hint=_key_hint(raw_key),
                is_default=False,
                extra=extra_payload,
            )
            session.add(item)
        else:
            item.name = body.model_id
            item.provider_id = scoped_provider
            item.model_id = body.model_id
            item.base_url = base_url
            item.extra = {**(item.extra or {}), **extra_payload}
            if body.api_key is not None and raw_key:
                item.encrypted_api_key = runtime.cipher.encrypt(SecretStr(raw_key))
                item.api_key_hint = _key_hint(raw_key)
        await session.flush()
        return _serialize_reranker(item, runtime)


@router.delete("/rerank")
async def reset_reranker_config(user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        item = await session.scalar(
            select(UserModel).where(
                UserModel.user_id == user, UserModel.provider_id.startswith("rerank:")
            )
        )
        if item is not None:
            await session.delete(item)
    return _serialize_reranker(None, runtime)


@router.post("/rerank/probe")
async def probe_reranker_endpoint(body: RerankerProbeRequest, user: User, runtime: Runtime):
    base_url = _validate_url(body.base_url)
    api_key = body.api_key.get_secret_value().strip() if body.api_key else ""
    if not api_key:
        async with runtime.sessions() as session:
            saved = await session.scalar(
                select(UserModel).where(
                    UserModel.user_id == user, UserModel.provider_id.startswith("rerank:")
                )
            )
            if saved is not None and saved.encrypted_api_key:
                api_key = runtime.cipher.decrypt(saved.encrypted_api_key).get_secret_value().strip()
    started = perf_counter()
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
            ranked = await call_rerank_endpoint(
                client,
                base_url=base_url,
                api_key=api_key,
                model=body.model_id.strip(),
                query="什么是文本排序模型",
                documents=[
                    "文本排序模型用于根据相关性对检索候选文档进行精排。",
                    "量子计算是一种基于量子力学的计算范式。",
                ],
                top_n=2,
                timeout=20.0,
                protocol=body.protocol,
            )
        latency_ms = int((perf_counter() - started) * 1000)
        return {
            "ok": True,
            "latency_ms": latency_ms,
            "top_score": round(ranked[0][1], 4) if ranked else None,
        }
    except httpx.HTTPStatusError as exc:
        return {
            "ok": False,
            "latency_ms": int((perf_counter() - started) * 1000),
            "error": f"HTTP {exc.response.status_code}",
        }
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": int((perf_counter() - started) * 1000),
            "error": type(exc).__name__,
        }


def _rerank_discovery_candidates(base_url: str, protocol: str) -> list[str]:
    parsed = urlsplit(_validate_url(base_url))
    origin = f"{parsed.scheme}://{parsed.netloc}"
    cleaned = _validate_url(base_url)
    lower = cleaned.lower()
    urls: list[str] = []
    if protocol == "dashscope" or "dashscope" in lower or "qianwenaiapi" in lower:
        urls.extend([f"{origin}/compatible-mode/v1/models", f"{origin}/v1/models"])
    if lower.endswith("/rerank"):
        urls.append(cleaned[:-len("/rerank")] + "/models")
    elif lower.endswith("/reranks"):
        urls.append(cleaned[:-len("/reranks")] + "/models")
    if not lower.endswith("/models"):
        urls.append(f"{cleaned}/models")
    urls.append(f"{origin}/v1/models")
    seen: set[str] = set()
    return [u for u in urls if not (u in seen or seen.add(u))]


@router.post("/rerank/discover")
async def discover_reranker_models(body: RerankerDiscoverRequest, user: User, runtime: Runtime):
    base_url = _validate_url(body.base_url)
    api_key = body.api_key.get_secret_value().strip() if body.api_key else ""
    if not api_key:
        async with runtime.sessions() as session:
            saved = await session.scalar(
                select(UserModel).where(
                    UserModel.user_id == user, UserModel.provider_id.startswith("rerank:")
                )
            )
            if saved is not None and saved.encrypted_api_key:
                api_key = runtime.cipher.decrypt(saved.encrypted_api_key).get_secret_value().strip()
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    started = perf_counter()
    last_error = "HTTP 404"
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
        for target in _rerank_discovery_candidates(base_url, body.protocol):
            try:
                resp = await client.get(target, headers=headers)
                if resp.status_code >= 400:
                    last_error = f"HTTP {resp.status_code}"
                    continue
                data = resp.json()
                raw_list = data.get("data") if isinstance(data, dict) else None
                if not isinstance(raw_list, list) and isinstance(data, dict):
                    raw_list = data.get("models")
                if not isinstance(raw_list, list):
                    continue
                all_ids = [
                    str(item.get("id") or item.get("name"))
                    for item in raw_list
                    if isinstance(item, dict) and (item.get("id") or item.get("name"))
                ]
                rerank_ids = sorted(
                    {m for m in all_ids if "rerank" in m.lower()}
                )[:100]
                return {
                    "ok": True,
                    "models": rerank_ids,
                    "latency_ms": int((perf_counter() - started) * 1000),
                }
            except Exception as exc:
                last_error = type(exc).__name__
    return {
        "ok": False,
        "models": [],
        "latency_ms": int((perf_counter() - started) * 1000),
        "error": last_error,
    }


@router.post("", status_code=201)
async def create_model(body: UserModelCreate, user: User, runtime: Runtime):
    base_url = _validate_url(body.base_url)
    raw_key = body.api_key.get_secret_value().strip() if body.api_key else ""
    encrypted = runtime.cipher.encrypt(SecretStr(raw_key)) if raw_key else b""
    async with runtime.sessions.begin() as session:
        if body.is_default:
            await lock(session, "user_models", user, user)
            await session.execute(
                update(UserModel).where(UserModel.user_id == user).values(is_default=False)
            )
        item = UserModel(
            user_id=user,
            name=body.name,
            provider_id=body.provider_id,
            protocol=body.protocol,
            model_id=body.model_id,
            base_url=base_url,
            encrypted_api_key=encrypted,
            api_key_hint=_key_hint(raw_key),
            is_default=body.is_default,
            extra=body.extra,
        )
        session.add(item)
        await session.flush()
        return _serialize(item)


@router.patch("/{model_id}")
async def update_model(model_id: UUID, body: UserModelUpdate, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        item = await session.scalar(
            select(UserModel).where(UserModel.user_id == user, UserModel.id == model_id)
        )
        if item is None:
            raise not_found()
        if body.is_default is True:
            await lock(session, "user_models", user, user)
            await session.execute(
                update(UserModel).where(UserModel.user_id == user).values(is_default=False)
            )
        if body.name is not None:
            item.name = body.name
        if body.provider_id is not None:
            item.provider_id = body.provider_id
        if body.protocol is not None:
            item.protocol = body.protocol
        if body.model_id is not None:
            item.model_id = body.model_id
        if body.base_url is not None:
            item.base_url = _validate_url(body.base_url)
        if body.api_key is not None:
            raw_key = body.api_key.get_secret_value().strip()
            item.encrypted_api_key = runtime.cipher.encrypt(SecretStr(raw_key)) if raw_key else b""
            item.api_key_hint = _key_hint(raw_key)
        if body.is_default is not None:
            item.is_default = body.is_default
        if body.extra is not None:
            item.extra = body.extra
        await session.flush()
        return _serialize(item)


@router.delete("/{model_id}")
async def delete_model(model_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        item = await session.scalar(
            select(UserModel).where(UserModel.user_id == user, UserModel.id == model_id)
        )
        if item is None:
            raise not_found()
        await session.delete(item)
        return {"id": model_id, "status": "deleted"}


async def _probe_upstream(protocol: str, base_url: str, api_key: str) -> dict[str, Any]:
    base = _validate_url(base_url)
    headers: dict[str, str] = {"Accept": "application/json"}

    if protocol == "ollama":
        target = f"{base}/api/tags"
    elif protocol == "google":
        target = f"{base}/v1beta/models" if "/v1" not in base else f"{base}/models"
        if api_key:
            headers["x-goog-api-key"] = api_key
    elif protocol == "anthropic":
        target = f"{base}/v1/models" if not base.endswith("/v1") else f"{base}/models"
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    else:
        target = f"{base}/models"
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

    started = perf_counter()
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
            resp = await client.get(target, headers=headers)
        latency_ms = int((perf_counter() - started) * 1000)
        if resp.status_code >= 400:
            return {
                "ok": False,
                "models": [],
                "latency_ms": latency_ms,
                "error": f"HTTP {resp.status_code}",
            }
        data = resp.json()
        models: list[str] = []
        if protocol == "ollama" and isinstance(data.get("models"), list):
            models = [str(m.get("name") or m.get("model")) for m in data["models"] if m]
        elif protocol == "google" and isinstance(data.get("models"), list):
            models = [
                str(m.get("name", "")).removeprefix("models/")
                for m in data["models"]
                if isinstance(m, dict) and m.get("name")
            ]
        elif isinstance(data.get("data"), list):
            models = [str(m.get("id")) for m in data["data"] if isinstance(m, dict) and m.get("id")]
        elif isinstance(data.get("models"), list):
            models = [
                str(m.get("id") or m.get("name"))
                for m in data["models"]
                if isinstance(m, dict) and (m.get("id") or m.get("name"))
            ]
        return {
            "ok": True,
            "models": sorted(set(m for m in models if m))[:200],
            "latency_ms": latency_ms,
        }
    except Exception as exc:
        return {
            "ok": False,
            "models": [],
            "latency_ms": int((perf_counter() - started) * 1000),
            "error": type(exc).__name__,
        }


@router.post("/probe")
async def probe_model_endpoint(body: ModelProbeRequest, user: User):
    _ = user
    api_key = body.api_key.get_secret_value().strip() if body.api_key else ""
    return await _probe_upstream(body.protocol, body.base_url, api_key)


@router.post("/{model_id}/probe")
async def probe_saved_model(model_id: UUID, user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        item = await session.scalar(
            select(UserModel).where(UserModel.user_id == user, UserModel.id == model_id)
        )
        if item is None:
            raise not_found()
        raw_key = (
            runtime.cipher.decrypt(item.encrypted_api_key).get_secret_value().strip()
            if item.encrypted_api_key
            else ""
        )
        protocol = item.protocol
        base_url = item.base_url
    return await _probe_upstream(protocol, base_url, raw_key)
