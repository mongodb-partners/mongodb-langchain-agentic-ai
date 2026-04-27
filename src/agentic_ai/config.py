"""Application settings loaded from environment variables and .env.

Single source of truth for secrets + tunables. Redacted in ``repr`` so accidental logging does not
leak credentials.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_domains_root() -> Path:
    """Repo-relative ``domains/`` resolved from this module's install location.

    When the package is installed editable from ``src/``, walking up from this file
    lands at the repo root. When installed non-editable into ``site-packages``, the
    caller should pass ``DOMAINS_ROOT`` explicitly (the container does via an env var).
    """
    return Path(__file__).resolve().parents[2] / "domains"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- MongoDB ---
    mongodb_uri: SecretStr = Field(..., alias="MONGODB_URI")
    mongodb_db: str = Field("agentic_ai", alias="MONGODB_DB")
    # Optional least-privilege URI for the data agent (see docs/operators/rbac-example.md,
    # role ``agentic_ai_dataagent``). Falls back to ``mongodb_uri`` when unset.
    data_agent_mongodb_uri: SecretStr | None = Field(None, alias="DATA_AGENT_MONGODB_URI")

    # --- LLM ---
    llm_provider: str = Field("bedrock", alias="LLM_PROVIDER")
    llm_model: str = Field("us.anthropic.claude-sonnet-4-5-v2:0", alias="LLM_MODEL")
    aws_region: str = Field("us-east-1", alias="AWS_DEFAULT_REGION")

    # --- Embeddings (Voyage AI) ---
    #
    # Asymmetric retrieval: ingest with the highest-capacity model and serve queries with the
    # latency-optimized "-lite" variant trained to project into the same vector space.
    voyage_api_key: SecretStr = Field(..., alias="VOYAGE_API_KEY")
    voyage_document_model: str = Field("voyage-4", alias="VOYAGE_DOCUMENT_MODEL")
    voyage_query_model: str = Field("voyage-4-lite", alias="VOYAGE_QUERY_MODEL")
    # Retained for back-compat / migration; no new code should read this directly.
    voyage_model: str = Field("voyage-4", alias="VOYAGE_MODEL")
    voyage_dimensions: int = Field(1024, alias="VOYAGE_DIMENSIONS")
    voyage_rerank_model: str = Field("rerank-2.5", alias="VOYAGE_RERANK_MODEL")
    # Optional override — point embeddings/rerank at a gateway (e.g. MongoDB AI Gateway)
    # instead of Voyage's public API. The embeddings path reads ``base_url`` from this field.
    voyage_base_url: str | None = Field(None, alias="VOYAGE_BASE_URL")

    # --- LangSmith ---
    langsmith_tracing: bool = Field(False, alias="LANGSMITH_TRACING")
    langsmith_api_key: SecretStr | None = Field(None, alias="LANGSMITH_API_KEY")
    langsmith_project: str = Field("agentic_ai", alias="LANGSMITH_PROJECT")

    # --- Tunables ---
    semantic_cache_threshold: float = Field(0.9, alias="SEMANTIC_CACHE_THRESHOLD")
    max_hops: int = Field(8, alias="MAX_HOPS")

    # --- Collection names (overrideable for multi-tenant or adaptation) ---
    checkpoints_collection: str = "checkpoints"
    checkpoint_writes_collection: str = "checkpoint_writes"
    long_term_memory_collection: str = "long_term_memory"
    chat_history_collection: str = "chat_history"
    llm_cache_collection: str = "llm_cache"
    knowledge_base_collection: str = "knowledge_base"
    knowledge_graph_collection: str = "knowledge_graph"
    stream_events_collection: str = "stream_events"
    feedback_collection: str = "feedback"

    # --- Index names ---
    knowledge_base_vector_index: str = "vector_index"
    knowledge_base_search_index: str = "search_index"
    llm_cache_vector_index: str = "llm_cache_semantic_index"
    long_term_memory_vector_index: str = "memory_semantic_index"

    # --- Dev escape hatch ---
    allow_insecure: bool = Field(False, alias="ALLOW_INSECURE")

    # --- Domain pack selection ---
    domain: str = Field("reference", alias="DOMAIN")
    domains_root: Path = Field(default_factory=_default_domains_root, alias="DOMAINS_ROOT")

    @field_validator("voyage_dimensions")
    @classmethod
    def _positive_dims(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("voyage_dimensions must be positive")
        return v

    @field_validator("domain")
    @classmethod
    def _validate_domain_name(cls, v: str) -> str:
        if not v or "/" in v or "\\" in v or ".." in v:
            raise ValueError(
                f"DOMAIN {v!r} must be a simple identifier; "
                "path separators and '..' are not allowed"
            )
        return v

    @model_validator(mode="after")
    def _enforce_tls(self) -> Settings:
        uri = self.mongodb_uri.get_secret_value()
        is_srv = uri.startswith("mongodb+srv://")
        tls_flag = "tls=true" in uri.lower() or "ssl=true" in uri.lower()
        if not is_srv and not tls_flag and not self.allow_insecure:
            raise ValueError(
                "MONGODB_URI must enforce TLS (use mongodb+srv:// or include tls=true); "
                "set ALLOW_INSECURE=true to override for local dev."
            )
        return self

    def __repr__(self) -> str:  # pragma: no cover - trivial
        return f"<Settings db={self.mongodb_db} provider={self.llm_provider} [redacted]>"

    __str__ = __repr__


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
