"""在处理请求或领取任务之前校验运行配置。"""

from functools import lru_cache
from ipaddress import ip_network
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    """API 和 Worker 的共用配置。敏感字段以掩码显示。"""

    model_config = SettingsConfigDict(
        env_prefix="VRAG_", env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    environment: Literal["development", "test", "production"] = "production"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    cors_allowed_origins: str = (
        "http://localhost:3090,http://127.0.0.1:3090,http://localhost:3000,http://127.0.0.1:3000"
    )
    allow_debug_header: bool = False
    database_url: SecretStr
    qdrant_url: str
    qdrant_api_key: SecretStr | None = None
    fernet_key: SecretStr
    jwt_secret: SecretStr | None = None
    jwt_issuer: str = "vector"
    jwt_audience: str = "vector-data"
    embedding_base_url: str | None = None
    embedding_api_key: SecretStr | None = None
    embedding_model: str = "BAAI/bge-m3"
    bge_m3_model_path: Path | None = None
    fact_model_path: Path | None = None
    fact_model_device: Literal["cpu", "cuda"] = "cpu"
    graph_extraction_enabled: bool = False
    graph_query_grounding_enabled: bool = False
    llm_base_url: str | None = None
    llm_api_key: SecretStr | None = None
    llm_model: str = "deepseek-chat"
    llm_timeout_seconds: float = Field(default=60.0, ge=5.0, le=300.0)
    llm_max_tokens: int = Field(default=2048, ge=128, le=8192)
    agent_max_model_calls: int = Field(default=8, ge=1, le=50)
    agent_turn_timeout_seconds: float = Field(default=90.0, ge=1.0, le=600.0)
    agent_guardrails_enabled: bool = True
    agent_compress_tool_results: bool = False
    rerank_base_url: str | None = None
    rerank_api_key: SecretStr | None = None
    rerank_model: str = "Qwen/Qwen3-Reranker-0.6B"
    rerank_concurrency: int = Field(default=1, ge=1, le=2)
    rerank_abstention_threshold: float | None = Field(default=None, allow_inf_nan=False)
    rerank_timeout_seconds: float = Field(default=45.0, ge=1.0, le=60.0)
    originals_path: Path = Path("./data/originals")
    skills_path: Path | None = None
    external_db_cidrs: str = ""
    web_fetch_enabled: bool = True
    web_allowed_cidrs: str = ""
    mcp_servers_json: str = ""
    allow_stdio_mcp: bool = False
    max_upload_bytes: int = Field(default=16 * 1024**2, ge=1024, le=100 * 1024**2)
    max_text_chars: int = Field(default=1_000_000, ge=1000, le=5_000_000)
    max_pdf_pages: int = Field(default=300, ge=1, le=1000)
    exact_deduplication: bool = True
    evaluation_enabled: bool = False
    evaluation_token: SecretStr | None = None
    metrics_token: SecretStr | None = None
    telemetry_enabled: bool = True
    langfuse_relay_endpoint: str | None = None
    phoenix_collector_endpoint: str | None = None
    phoenix_project_name: str = "vector-rag"
    phoenix_api_url: str | None = None
    phoenix_api_key: SecretStr | None = None
    phoenix_eval_dataset_id: str | None = None
    phoenix_eval_owner: str | None = None
    lease_seconds: int = Field(default=90, ge=15, le=900)
    max_attempts: int = Field(default=4, ge=1, le=12)
    embedding_batch_size: int = Field(default=32, ge=1, le=100)

    @field_validator("langfuse_relay_endpoint", mode="before")
    @classmethod
    def normalize_optional_relay(cls, value: str | None) -> str | None:
        """Compose 传入空值时，按禁用外部指标中继处理。"""
        return value.strip() or None if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_contract(self):
        """拒绝不安全的认证设置和格式无效的服务 URL。"""
        try:
            database = make_url(self.database_url.get_secret_value())
            if database.drivername != "postgresql+psycopg" or database.database != "vector_rag":
                raise ValueError
            Fernet(self.fernet_key.get_secret_value().encode())
            for cidr in self.external_db_cidrs.split(","):
                if cidr.strip():
                    ip_network(cidr.strip())
            for cidr in self.web_allowed_cidrs.split(","):
                if cidr.strip():
                    ip_network(cidr.strip())
            for service_url in (
                self.qdrant_url,
                *(
                    u
                    for u in (
                        self.embedding_base_url,
                        self.llm_base_url,
                        self.rerank_base_url,
                        self.langfuse_relay_endpoint,
                        self.phoenix_collector_endpoint,
                        self.phoenix_api_url,
                    )
                    if u is not None
                ),
            ):
                parsed = urlsplit(service_url)
                if (
                    parsed.scheme not in {"http", "https"}
                    or not parsed.hostname
                    or parsed.username is not None
                    or parsed.query
                    or parsed.fragment
                ):
                    raise ValueError
            if not self.bge_m3_model_path and (
                not self.embedding_base_url
                or not self.embedding_api_key
                or not self.embedding_api_key.get_secret_value().strip()
                or not self.embedding_model.strip()
            ):
                raise ValueError
            if bool(self.llm_base_url) != bool(self.llm_api_key):
                raise ValueError
            if self.llm_api_key and (
                not self.llm_api_key.get_secret_value().strip() or not self.llm_model.strip()
            ):
                raise ValueError
            if bool(self.rerank_base_url) != bool(self.rerank_api_key):
                raise ValueError
            if self.rerank_abstention_threshold is not None and not self.rerank_base_url:
                raise ValueError
            if self.rerank_api_key and (
                not self.rerank_api_key.get_secret_value().strip() or not self.rerank_model.strip()
            ):
                raise ValueError
        except (ValueError, TypeError, ArgumentError):
            raise ValueError(
                "Invalid database, Fernet key, service URL, embedding, LLM, or rerank settings"
            ) from None
        if (self.graph_extraction_enabled or self.graph_query_grounding_enabled) and not (
            self.llm_base_url
        ):
            raise ValueError(
                "Graph extraction and concept grounding require the Vector LLM endpoint"
            )
        if self.environment == "production" and self.allow_debug_header:
            raise ValueError("Debug authentication requires development or test")
        if not self.allow_debug_header and (
            not self.jwt_secret or len(self.jwt_secret.get_secret_value().encode()) < 32
        ):
            raise ValueError("JWT authentication requires a secret of at least 32 bytes")
        if self.jwt_secret and len(self.jwt_secret.get_secret_value().encode()) < 32:
            raise ValueError("JWT secret must contain at least 32 bytes")
        if self.langfuse_relay_endpoint and not self.jwt_secret:
            raise ValueError("Langfuse relay requires the shared Vector JWT signing key")
        if self.evaluation_enabled and not self.evaluation_token:
            raise ValueError("An evaluation service token is required when the gate is enabled")
        for token in (self.evaluation_token, self.metrics_token):
            if token and len(token.get_secret_value().encode()) < 32:
                raise ValueError("Service tokens must contain at least 32 bytes")
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """返回当前进程共用的已校验配置。"""
    # 本机可将权重路径单独存放，部署环境和主配置优先。
    return Settings(_env_file=(".env.fact-verifier", ".env"))
