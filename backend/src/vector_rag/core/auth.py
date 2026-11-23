"""Verify issuer-bound JWTs and validate owner IDs before using them as keys."""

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
    """Check that an identity can address a single storage directory."""
    return (
        isinstance(value, str)
        and bool(OWNER_ID.fullmatch(value))
        and value.upper() not in WINDOWS_DEVICES
    )


def verified_bearer_claims(settings: Settings, authorization: str | None) -> dict | None:
    """Return verified Vector JWT claims, or None for missing or invalid credentials."""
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
    """Return the authenticated subject, or fail closed with HTTP 401."""
    settings: Settings = request.app.state.platform.settings
    authorization = request.headers.get("Authorization")
    claims = verified_bearer_claims(settings, authorization)
    subject = claims["sub"] if claims and claims.get("purpose") is None else None
    if authorization is None and settings.allow_debug_header:
        subject = request.headers.get("X-User-ID")
    if not is_owner_id(subject):
        raise VectorError("unauthorized", "Valid authentication is required", 401)
    return subject
