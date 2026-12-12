"""Lightweight register/login endpoints issuing standard Vector HS256 JWTs."""

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt
from fastapi import APIRouter, Header
from pydantic import Field
from sqlalchemy import or_, select

from .api_support import Input, Runtime, User
from .core.auth import is_owner_id
from .core.config import Settings
from .core.errors import VectorError
from .models import UserAccount

router = APIRouter(prefix="/v1/auth")
PBKDF2_ITERATIONS = 200_000


class RegisterInput(Input):
    username: str = Field(min_length=2, max_length=64)
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    display_name: str | None = Field(default=None, max_length=200)


class LoginInput(Input):
    identifier: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=128)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return (
        f"pbkdf2_sha256${PBKDF2_ITERATIONS}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(digest).decode('ascii')}"
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iter_s, salt_b64, digest_b64 = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(digest_b64.encode("ascii"))
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iter_s))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def issue_jwt(settings: Settings, user_id: str) -> str:
    if not settings.jwt_secret:
        raise VectorError(
            "jwt_not_configured",
            "VRAG_JWT_SECRET must be configured to issue login tokens",
            503,
        )
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=24)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret.get_secret_value(), algorithm="HS256")


@router.post("/register", status_code=201)
async def register(body: RegisterInput, runtime: Runtime):
    user_id = body.username.strip()
    email = body.email.strip().lower()
    if not is_owner_id(user_id):
        raise VectorError(
            "invalid_username",
            "Username must start with a letter/digit and contain only letters, digits, _ or -",
            422,
        )
    if "@" not in email:
        raise VectorError("invalid_email", "Provide a valid email address", 422)

    async with runtime.sessions.begin() as session:
        existing = await session.scalar(
            select(UserAccount).where(
                or_(UserAccount.user_id == user_id, UserAccount.email == email)
            )
        )
        if existing is not None:
            raise VectorError("user_exists", "Username or email is already registered", 409)
        account = UserAccount(
            user_id=user_id,
            email=email,
            display_name=(body.display_name or user_id).strip(),
            password_hash=hash_password(body.password),
        )
        session.add(account)
        await session.flush()

    token = issue_jwt(runtime.settings, user_id)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "user_id": account.user_id,
            "email": account.email,
            "display_name": account.display_name,
        },
    }


@router.post("/login")
async def login(body: LoginInput, runtime: Runtime):
    ident = body.identifier.strip()
    async with runtime.sessions() as session:
        account = await session.scalar(
            select(UserAccount).where(
                or_(UserAccount.user_id == ident, UserAccount.email == ident.lower())
            )
        )
    if account is None or not verify_password(body.password, account.password_hash):
        raise VectorError("invalid_credentials", "Invalid username/email or password", 401)
    token = issue_jwt(runtime.settings, account.user_id)
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "user_id": account.user_id,
            "email": account.email,
            "display_name": account.display_name,
        },
    }


@router.get("/me")
async def me(user: User, runtime: Runtime):
    async with runtime.sessions() as session:
        account = await session.scalar(select(UserAccount).where(UserAccount.user_id == user))
    if account is None:
        return {"user_id": user, "email": None, "display_name": user}
    return {
        "user_id": account.user_id,
        "email": account.email,
        "display_name": account.display_name,
    }


class UpdateProfileInput(Input):
    email: str | None = Field(default=None, min_length=3, max_length=255)
    display_name: str | None = Field(default=None, min_length=1, max_length=200)


class ChangePasswordInput(Input):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=6, max_length=128)


@router.patch("/me")
async def update_me(body: UpdateProfileInput, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        account = await session.scalar(select(UserAccount).where(UserAccount.user_id == user))
        if account is None:
            raise VectorError("not_found", "User account not found", 404)
        if body.email is not None:
            new_email = body.email.strip().lower()
            if "@" not in new_email:
                raise VectorError("invalid_email", "Provide a valid email address", 422)
            if new_email != account.email:
                conflict = await session.scalar(
                    select(UserAccount).where(
                        UserAccount.email == new_email,
                        UserAccount.user_id != user,
                    )
                )
                if conflict is not None:
                    raise VectorError("email_in_use", "Email is already registered", 409)
                account.email = new_email
        if body.display_name is not None:
            cleaned_name = body.display_name.strip()
            if not cleaned_name:
                raise VectorError("invalid_display_name", "Display name cannot be empty", 422)
            account.display_name = cleaned_name
        await session.flush()
        return {
            "user_id": account.user_id,
            "email": account.email,
            "display_name": account.display_name,
        }


@router.post("/change-password")
async def change_password(body: ChangePasswordInput, user: User, runtime: Runtime):
    async with runtime.sessions.begin() as session:
        account = await session.scalar(select(UserAccount).where(UserAccount.user_id == user))
        if account is None:
            raise VectorError("not_found", "User account not found", 404)
        if not verify_password(body.current_password, account.password_hash):
            raise VectorError("invalid_credentials", "Current password is incorrect", 401)
        account.password_hash = hash_password(body.new_password)
        await session.flush()
    return {"status": "updated"}


class InternalResetPasswordInput(Input):
    email: str = Field(min_length=3, max_length=255)
    new_password: str = Field(min_length=6, max_length=128)


@router.post("/internal-reset-password")
async def internal_reset_password(
    body: InternalResetPasswordInput,
    runtime: Runtime,
    x_internal_sync_secret: str | None = Header(default=None, alias="X-Internal-Sync-Secret"),
):
    expected = runtime.settings.jwt_secret.get_secret_value() if runtime.settings.jwt_secret else ""
    if (
        not expected
        or not x_internal_sync_secret
        or not hmac.compare_digest(x_internal_sync_secret, expected)
    ):
        raise VectorError("unauthorized", "Invalid internal sync secret", 401)
    email = body.email.strip().lower()
    async with runtime.sessions.begin() as session:
        account = await session.scalar(select(UserAccount).where(UserAccount.email == email))
        if account is None:
            return {"status": "not_found"}
        account.password_hash = hash_password(body.new_password)
        await session.flush()
    return {"status": "updated"}
