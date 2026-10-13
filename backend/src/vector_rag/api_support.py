"""Common dependencies and safe API serialization."""

from typing import Annotated

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from .core.auth import get_user
from .platform import Platform

User = Annotated[str, Depends(get_user)]


def platform_from(request: Request) -> Platform:
    return request.app.state.platform


Runtime = Annotated[Platform, Depends(platform_from)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Page:
    def __init__(
        self,
        offset: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        include_total: bool = False,
    ):
        self.offset = offset
        self.limit = limit
        self.include_total = include_total

    def select(self, statement):
        """Apply this page's offset and limit to an ordered statement."""
        return statement.offset(self.offset).limit(self.limit)

    async def response(self, session, statement, items: list):
        """Return the existing list or an explicit page envelope with a filtered total."""
        if not self.include_total:
            return items
        total = await session.scalar(
            select(func.count()).select_from(statement.order_by(None).subquery())
        )
        return {"total": total, "items": items}


def fields(row, names: str) -> dict:
    """Read only the explicitly allowed response attributes."""
    return {name: getattr(row, name) for name in names.split()}
