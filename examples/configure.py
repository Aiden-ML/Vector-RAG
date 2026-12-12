"""Create ignored local configuration files for the Vector RAG demo."""

import base64
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def write_env(path: Path, settings: dict[str, str]) -> None:
    """Create the file once and preserve existing operator settings."""
    with path.open("x", encoding="utf-8") as config:
        for name, value in settings.items():
            config.write(f"{name}={value}\n")


def main() -> None:
    paths = [ROOT / ".env", ROOT / "backend/.env", ROOT / "frontend/.env"]
    existing = [str(path.relative_to(ROOT)) for path in paths if path.exists()]
    if existing:
        raise SystemExit(f"Existing files preserved: {', '.join(existing)}")
    secret = secrets.token_hex(32)
    write_env(
        paths[0],
        {
            "VRAG_JWT_SECRET": secret,
            "VRAG_CONTAINER_LANGFUSE_RELAY_ENDPOINT": "http://web:3080/internal/vector/langfuse/v1/traces",
        },
    )
    write_env(
        paths[1],
        {
            "VRAG_ENVIRONMENT": "production",
            "VRAG_ALLOW_DEBUG_HEADER": "false",
            "PGSSLROOTCERT": "/etc/vector/external-db-certs/demo-orders.crt",
            "VRAG_FERNET_KEY": base64.urlsafe_b64encode(
                secrets.token_bytes(32)
            ).decode(),
            "VRAG_EMBEDDING_BASE_URL": "http://demo-model:18990/v1",
            "VRAG_EMBEDDING_API_KEY": "vector-demo-model",
            "VRAG_EMBEDDING_MODEL": "vector-demo-embed-1024",
            "VRAG_LLM_BASE_URL": "http://demo-model:18990/v1",
            "VRAG_LLM_API_KEY": "vector-demo-model",
            "VRAG_LLM_MODEL": "vector-demo-chat",
            "VRAG_MCP_SERVERS_JSON": (
                """'[{"name":"sap-demo","transport":"streamable-http","url":"http://demo-sap:18991/mcp"}]'"""
            ),
        },
    )
    write_env(
        paths[2],
        {
            "JWT_SECRET": secrets.token_hex(32),
            "JWT_REFRESH_SECRET": secrets.token_hex(32),
            "CREDS_KEY": secrets.token_hex(32),
            "CREDS_IV": secrets.token_hex(16),
            "ALLOW_EMAIL_LOGIN": "true",
            "ALLOW_REGISTRATION": "true",
            "ALLOW_PASSWORD_RESET": "false",
            "SCHEDULES_SINGLE_PROCESS": "true",
        },
    )
    print("Created local .env files. Start the demo profiles from the repository root.")


if __name__ == "__main__":
    main()
