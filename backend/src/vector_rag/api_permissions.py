"""Owner-scoped peripheral asset permission matrix endpoints."""

from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Query
from pydantic import Field
from sqlalchemy import select

from .api_support import Input, Runtime, User
from .core.errors import not_found
from .models import AssetPermission

router = APIRouter(prefix="/v1/data/permissions")
AssetType = Literal["source", "db_connection", "db_table"]


class AssetPermissionInput(Input):
    enabled: bool = True
    allowed_projects: list[str] = Field(default_factory=list, max_length=100)
    allowed_subagents: list[str] = Field(default_factory=list, max_length=100)
    allowed_roles: list[str] = Field(default_factory=list, max_length=100)


def _serialize(item: AssetPermission) -> dict[str, Any]:
    return {
        "id": item.id,
        "asset_type": item.asset_type,
        "asset_id": item.asset_id,
        "enabled": item.enabled,
        "allowed_projects": item.allowed_projects or [],
        "allowed_subagents": item.allowed_subagents or [],
        "allowed_roles": item.allowed_roles or [],
        "created_at": item.created_at,
        "updated_at": item.updated_at,
    }


@router.get("")
async def list_permissions(
    user: User,
    runtime: Runtime,
    asset_type: AssetType | None = Query(default=None),
    asset_id: str | None = Query(default=None, max_length=260),
):
    stmt = select(AssetPermission).where(AssetPermission.user_id == user)
    if asset_type is not None:
        stmt = stmt.where(AssetPermission.asset_type == asset_type)
    if asset_id is not None:
        stmt = stmt.where(AssetPermission.asset_id == asset_id)
    stmt = stmt.order_by(AssetPermission.updated_at.desc(), AssetPermission.id)
    async with runtime.sessions() as session:
        rows = await session.scalars(stmt)
        return [_serialize(row) for row in rows]


@router.put("/{asset_type}/{asset_id:path}")
async def upsert_permission(
    asset_type: AssetType,
    asset_id: str,
    body: AssetPermissionInput,
    user: User,
    runtime: Runtime,
):
    clean_id = unquote(asset_id).strip()
    async with runtime.sessions.begin() as session:
        item = await session.scalar(
            select(AssetPermission).where(
                AssetPermission.user_id == user,
                AssetPermission.asset_type == asset_type,
                AssetPermission.asset_id == clean_id,
            )
        )
        now = datetime.now(timezone.utc)
        if item is None:
            item = AssetPermission(
                user_id=user,
                asset_type=asset_type,
                asset_id=clean_id,
                enabled=body.enabled,
                allowed_projects=body.allowed_projects,
                allowed_subagents=body.allowed_subagents,
                allowed_roles=body.allowed_roles,
                updated_at=now,
            )
            session.add(item)
        else:
            item.enabled = body.enabled
            item.allowed_projects = body.allowed_projects
            item.allowed_subagents = body.allowed_subagents
            item.allowed_roles = body.allowed_roles
            item.updated_at = now
        await session.flush()
        await session.refresh(item)
        return _serialize(item)


@router.delete("/{asset_type}/{asset_id:path}")
async def delete_permission(asset_type: AssetType, asset_id: str, user: User, runtime: Runtime):
    clean_id = unquote(asset_id).strip()
    async with runtime.sessions.begin() as session:
        item = await session.scalar(
            select(AssetPermission).where(
                AssetPermission.user_id == user,
                AssetPermission.asset_type == asset_type,
                AssetPermission.asset_id == clean_id,
            )
        )
        if item is None:
            raise not_found("permission")
        await session.delete(item)
        return {"asset_type": asset_type, "asset_id": clean_id, "status": "deleted"}
