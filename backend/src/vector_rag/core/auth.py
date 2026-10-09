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


async def get_user(request: Request) -> str:
    """Return the authenticated subject, or fail closed with HTTP 401."""
    settings: Settings = request.app.state.platform.settings
    authorization = request.headers.get("Authorization")
    subject = None
    if authorization is not None:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer" and token and settings.jwt_secret:
            try:
                claims = jwt.decode(
                    token,
                    settings.jwt_secret.get_secret_value(),
                    algorithms=["HS256"],
                    issuer=settings.jwt_issuer,
                    audience=settings.jwt_audience,
                    options={"require": ["exp", "sub", "iss", "aud"]},
                )
                subject = claims["sub"]
            except jwt.InvalidTokenError:
                pass
    elif settings.allow_debug_header:
        subject = request.headers.get("X-User-ID")
    if not is_owner_id(subject):
        raise VectorError("unauthorized", "Valid authentication is required", 401)
    return subject
