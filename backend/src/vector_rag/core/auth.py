"""验证指定签发方的 JWT，并校验账户标识能否作为存储键。"""

import re

import jwt
from fastapi import Request

from .config import Settings
from .errors import VectorError

OWNER_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}\Z")
WINDOWS_DEVICES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{n}" for n in range(10)),
    *(f"LPT{n}" for n in range(10)),
}


def is_owner_id(value: object) -> bool:
    """检查账户标识是否可安全映射到单个存储目录。"""
    return (
        isinstance(value, str)
        and bool(OWNER_ID.fullmatch(value))
        and value.upper() not in WINDOWS_DEVICES
    )


def verified_bearer_claims(settings: Settings, authorization: str | None) -> dict | None:
    """返回通过校验的 JWT 声明。缺少凭据或验证失败时返回 None。"""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token or not settings.jwt_secret:
        return None
    try:
        return jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
    except jwt.InvalidTokenError:
        return None


async def get_user(request: Request) -> str:
    """返回通过验证的账户标识，身份无效时返回 HTTP 401。"""
    settings: Settings = request.app.state.platform.settings
    authorization = request.headers.get("Authorization")
    claims = verified_bearer_claims(settings, authorization)
    subject = claims["sub"] if claims and claims.get("purpose") is None else None
    if authorization is None and settings.allow_debug_header:
        subject = request.headers.get("X-User-ID")
    if not is_owner_id(subject):
        raise VectorError("unauthorized", "Valid authentication is required", 401)
    return subject
