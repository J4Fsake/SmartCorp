import json
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


ENV_FILE_PATH = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ENV_FILE_PATH), extra="ignore")

    DATABASE_URL: str = Field(validation_alias=AliasChoices("DATABASE_URL", "DB_URL"))
    MIGRATION_DATABASE_URL: str | None = Field(
        default=None,
        validation_alias=AliasChoices("MIGRATION_DATABASE_URL", "ALEMBIC_DATABASE_URL"),
    )
    JWT_ACCESS_SECRET: str = Field(
        validation_alias=AliasChoices("JWT_ACCESS_SECRET", "SECRET", "SECRET_KEY")
    )
    JWT_REFRESH_SECRET: str = Field(
        validation_alias=AliasChoices("JWT_REFRESH_SECRET", "REFRESH_TOKEN_SECRET")
    )
    JWT_ALGORITHM: str = Field(default="HS256", validation_alias=AliasChoices("JWT_ALGORITHM", "ALGORITHM"))
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    COOKIE_SECURE: bool = False
    COOKIE_DOMAIN: str | None = None
    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:3001" 
    QDRANT_HOST: str = "http://localhost:6333"
    QDRANT_COLLECTION: str = "SmartCorpe"
    CLOUDFLARE_ACCOUNT_ID: str | None = None
    CLOUDFLARE_ACCESS_KEY: str | None = None
    CLOUDFLARE_SECRET_KEY: str | None = None
    CLOUDFLARE_BUCKET_NAME: str | None = None
    CLOUDFLARE_PUBLIC_URL: str | None = None
    CELERY_BROKER_URL: str = "redis://redis:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/1"
    LOCAL_STORAGE_ROOT: str = "./app/doc/uploads"
    INGESTION_MAX_LOCAL_CONCURRENCY: int = 2
    INGESTION_SLOT_ACQUIRE_TIMEOUT_SECONDS: int = 5
    INGESTION_RETRY_BASE_SECONDS: int = 15
    INGESTION_RETRY_MAX_SECONDS: int = 300
    INGESTION_RETRY_MAX_ATTEMPTS: int = 3
    INGESTION_MAX_FILE_SIZE_BYTES: int = 100 * 1024 * 1024
    INGESTION_MAX_PAGE_COUNT: int = 200
    INGESTION_MAX_CHUNK_COUNT: int = 4000
    INGESTION_ALLOWED_MIME_TYPES: str = (
        "application/pdf,"
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document,"
        "text/plain,"
        "text/markdown"
    )
    INGESTION_DEFAULT_ALLOWED_ROLES: str = "admin,analyst"
    INGESTION_DISTRIBUTED_LIMIT_ENABLED: bool = False
    INGESTION_DISTRIBUTED_MAX_CONCURRENCY: int = 4
    INGESTION_DISTRIBUTED_SLOT_TTL_SECONDS: int = 900
    INGESTION_DISTRIBUTED_COUNTER_KEY: str = "smartcope:ingestion:inflight"
    INGESTION_DISTRIBUTED_REDIS_URL: str | None = None
    INGESTION_PRELOAD_MODELS: bool = True
    INGESTION_MODEL_CACHE_DIR: str | None = None
    INGESTION_ENABLE_ARTIFACT_STORAGE: bool = False
    INGESTION_ENABLE_TABLE_EXTRACTION: bool = True
    INGESTION_ENABLE_OCR: bool = True
    # Comma-separated Tesseract/Unstructured language codes (e.g. "vie,eng").
    # Passed to partition_pdf(languages=...); empty/invalid falls back to vie+eng.
    INGESTION_OCR_LANGUAGES: str = "vie,eng"
    INGESTION_ENABLE_TABLE_EXTRACTION_AUTO: bool = True
    INGESTION_ENABLE_OCR_AUTO: bool = True
    INGESTION_OCR_TEXT_CHAR_THRESHOLD: int = 60
    INGESTION_TABLE_LINE_THRESHOLD: int = 8
    INGESTION_HEAVY_MAX_PAGES_PER_BATCH: int = 2
    INGESTION_TABLE_SUMMARY_MAX_CALLS: int = 6
    INGESTION_TABLE_SUMMARY_BATCH_SIZE: int = 3
    INGESTION_TABLE_SUMMARY_MIN_TEXT_CHARS: int = 200
    INGESTION_PHASE3_ENABLED: bool = False
    INGESTION_DEBUG_MODE: bool = False
    INGESTION_MAX_PAGES_PER_BATCH: int = 5
    INGESTION_EMBED_BATCH_SIZE: int = 64
    INGESTION_UPSERT_BATCH_SIZE: int = 64
    INGESTION_STALE_PROCESSING_TIMEOUT_SECONDS: int = 1800
    INGESTION_WATCHDOG_SCAN_BATCH_SIZE: int = 100
    INGESTION_HEAVY_FILE_SIZE_BYTES_THRESHOLD: int = 15728640
    INGESTION_HEAVY_PAGE_COUNT_THRESHOLD: int = 40
    DB_POOL_RECYCLE_SECONDS: int = 180
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DOCUMENTS_MAX_OFFSET: int = 10000
    ROLE_MANAGER_ALLOWLIST: str = "admin,manager"
    OPENAI_API_KEY: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_API_KEY", "OPENAI_KEY", "OpenAI_Key"),
    )
    GEMINI_API_KEY: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "GEMINI_API_KEY",
            "GEMINI_KEY",
            "Gemini_Key",
            "GOOGLE_API_KEY",
        ),
    )
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-2"
    GEMINI_EMBEDDING_OUTPUT_DIMENSIONALITY: int = 768
    # Retry/backoff for transient Gemini embedding failures (429 rate-limit, 5xx, network).
    # Non-retryable errors (e.g. depleted billing credits) fail fast regardless of these.
    GEMINI_EMBEDDING_MAX_RETRIES: int = 5
    GEMINI_EMBEDDING_RETRY_BASE_SECONDS: float = 2.0
    GEMINI_EMBEDDING_RETRY_MAX_SECONDS: float = 60.0
    # Minimum pause between consecutive embed HTTP batches (free-tier RPM pacing).
    GEMINI_EMBEDDING_MIN_INTERVAL_SECONDS: float = 0.7
    SPARSE_EMBEDDING_MODEL: str = "Qdrant/bm25"
    EMBEDDING_MAX_CHARS: int = 8000
    # ISO-8601 UTC timestamp for normalization deploy; when set, reingest_pending_count
    # tracks ready documents not re-indexed since this moment (latest succeeded job).
    NORMALIZATION_DEPLOYED_AT: str | None = None
    # generateContent models. gemini-2.0-* were shut down 2026-06-01; use current replacements.
    # Lightweight default (table summaries, query routing).
    GEMINI_GENERATE_MODEL: str = "gemini-3.1-flash-lite"
    # Heavier model for the final chatbot answer.
    GEMINI_CHAT_MODEL: str = "gemini-3.5-flash"
    RETRIEVAL_RERANKER: str = "bge"
    OVERFETCH_MULTIPLIER: int = 3
    RERANK_K: int = 30
    MAX_CONTEXT_TOKENS: int = 30000
    CONFIDENCE_THRESHOLD: float = 0.55
    CONFIDENCE_THRESHOLD_VI: float = 0.50
    CONFIDENCE_THRESHOLD_FALLBACK: float = 0.60
    RERANKER_TIMEOUT_SECONDS: float = 2.5
    RERANKER_CONNECT_TIMEOUT_SECONDS: float = 1.0
    RERANKER_MAX_CONCURRENCY: int = 2
    BGE_RERANKER_URL: str = "http://localhost:8002/rerank"
    COHERE_API_KEY: str | None = Field(
        default=None,
        validation_alias=AliasChoices("COHERE_API_KEY", "COHERE_KEY"),
    )
    COHERE_RERANK_MODEL: str = "rerank-v3.5"
    CONVERSATION_HISTORY_TURNS: int = 5
    CONTEXTUALIZE_TIMEOUT_MS: int = 5000
    # Wall-clock / HTTP timeout for streamed answer generation (SSE path).
    STREAM_TIMEOUT_SECONDS: int = 60

    @property
    def gemini_embedding_model_resource(self) -> str:
        model = self.GEMINI_EMBEDDING_MODEL.strip()
        return model if model.startswith("models/") else f"models/{model}"

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]

    @property
    def migration_database_url(self) -> str:
        # Use direct Neon endpoint for migrations when provided.
        return self.MIGRATION_DATABASE_URL or self.DATABASE_URL

    @property
    def role_manager_allowlist(self) -> list[str]:
        raw = self.ROLE_MANAGER_ALLOWLIST.strip()

        # Support both CSV (admin,manager) and JSON array (["admin","manager"]).
        candidates: list[str]
        if raw.startswith("[") and raw.endswith("]"):
            try:
                parsed = json.loads(raw)
                candidates = [str(role) for role in parsed] if isinstance(parsed, list) else [raw]
            except json.JSONDecodeError:
                candidates = [raw]
        else:
            candidates = raw.split(",")

        normalized = [
            " ".join(role.strip().lower().split())
            for role in candidates
            if role and str(role).strip()
        ]
        return normalized or ["admin"]

    @staticmethod
    def _parse_csv_or_json_list(raw: str, default: list[str]) -> list[str]:
        value = (raw or "").strip()
        if not value:
            return default

        candidates: list[str]
        if value.startswith("[") and value.endswith("]"):
            try:
                parsed = json.loads(value)
                candidates = [str(item) for item in parsed] if isinstance(parsed, list) else [value]
            except json.JSONDecodeError:
                candidates = [value]
        else:
            candidates = value.split(",")

        normalized = [
            " ".join(item.strip().lower().split())
            for item in candidates
            if item and str(item).strip()
        ]
        return normalized or default

    @property
    def ingestion_allowed_mime_types(self) -> list[str]:
        return self._parse_csv_or_json_list(
            self.INGESTION_ALLOWED_MIME_TYPES,
            default=["application/pdf", "text/plain"],
        )

    @property
    def ingestion_default_allowed_roles(self) -> list[str]:
        return self._parse_csv_or_json_list(
            self.INGESTION_DEFAULT_ALLOWED_ROLES,
            default=["admin", "analyst"],
        )

    @property
    def ingestion_ocr_languages(self) -> list[str]:
        return self._parse_csv_or_json_list(
            self.INGESTION_OCR_LANGUAGES,
            default=["vie", "eng"],
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()