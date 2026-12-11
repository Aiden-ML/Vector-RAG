"""Unit tests for Stage 1 peripheral frontend-alignment backend extensions."""

from vector_rag.agent.service import _active_user_model
from vector_rag.api_auth import hash_password, verify_password
from vector_rag.api_catalog import SourceConfig, SourceInput, SourceUpdate
from vector_rag.api_database import _apply_mask_value, _mask_query_result
from vector_rag.api_models import _key_hint, _validate_url
from vector_rag.main import create_app
from vector_rag.parsing import parse_original


def test_source_config_and_custom_chunk_size():
    cfg = SourceConfig(
        description="Tech docs", domain="engineering", chunk_size=512, chunk_overlap=64
    )
    src = SourceInput(name="Docs", kind="file", config=cfg)
    assert src.config is not None
    assert src.config.chunk_size == 512

    upd = SourceUpdate(config=SourceConfig(chunk_size=768))
    assert upd.name is None
    assert upd.config is not None and upd.config.chunk_size == 768

    sample = ("Paragraph line content for vector rag testing.\n" * 40).encode("utf-8")
    parsed_small = parse_original(
        sample, "notes.md", 100_000, 10, chunk_size=300, min_chunk_size=80, chunk_overlap=40
    )
    parsed_large = parse_original(sample, "notes.md", 100_000, 10)
    assert parsed_small.report["child_count"] >= parsed_large.report["child_count"]


def test_query_result_column_masking():
    assert _apply_mask_value("13812345678", "phone") == "138****5678"
    assert _apply_mask_value("alice@example.com", "email") == "al***@example.com"
    assert _apply_mask_value("张三丰", "name") == "张**"
    assert _apply_mask_value("secret", "mask_all") == "******"

    raw = {
        "columns": ["id", "phone", "email", "city"],
        "rows": [[1, "13812345678", "alice@example.com", "Shanghai"]],
    }
    governance = {
        "tables": {
            "public.users": {
                "columns": {
                    "phone": {"mask": "phone"},
                    "email": {"mask": "email"},
                }
            }
        }
    }
    masked = _mask_query_result(raw, governance)
    assert masked["rows"] == [[1, "138****5678", "al***@example.com", "Shanghai"]]


def test_model_url_validation_and_hint():
    assert _validate_url("https://api.openai.com/v1/") == "https://api.openai.com/v1"
    assert _key_hint("sk-1234567890abcdef") == "sk-1...cdef"
    assert _key_hint("") is None


def test_app_registers_new_peripheral_routes():
    app = create_app()
    paths = set(app.openapi()["paths"].keys())
    assert "/v1/models" in paths
    assert "/v1/models/probe" in paths
    assert "/v1/data/permissions" in paths
    assert "/v1/data/db-connections/probe-preview" in paths
    assert "/v1/data/db-connections/{conn_id}/governance" in paths
    assert "/v1/auth/register" in paths
    assert "/v1/auth/login" in paths
    assert "/v1/auth/me" in paths


def test_password_hashing_and_verification():
    hashed = hash_password("SecurePass123!")
    assert hashed.startswith("pbkdf2_sha256$")
    assert verify_password("SecurePass123!", hashed) is True
    assert verify_password("WrongPass", hashed) is False


def test_active_user_model_contextvar_override_and_reset():
    assert _active_user_model.get() is None
    tok = _active_user_model.set(("deepseek-reasoner", "https://api.deepseek.com/v1", "sk-live"))
    try:
        assert _active_user_model.get() == (
            "deepseek-reasoner",
            "https://api.deepseek.com/v1",
            "sk-live",
        )
    finally:
        _active_user_model.reset(tok)
    assert _active_user_model.get() is None
