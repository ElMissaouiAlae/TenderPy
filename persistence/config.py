"""Configuration management for the persistence layer."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

from .exceptions import ConfigurationError, DatabaseConnectionError


@dataclass
class Settings:
    """Configuration settings for database connections and S3 uploads.

    Attributes:
        database_url: PostgreSQL connection string
        s3_bucket_name: Name of the S3 bucket DCE archives are uploaded to,
            or None if not configured. Not required unless S3 is actually
            used - call require_s3() at the point of use to validate.
        s3_region: AWS region the S3 bucket lives in, or None if not
            configured. Same lazy-validation caveat as s3_bucket_name.
        embedding_model: Hugging Face name of the embedding model whose
            tokenizer sizes chunks. The vectors themselves come from
            Cloudflare's hosted bge-m3 (ADR 0003), so keep "BAAI/bge-m3".
        embedding_dim: Dimension of the embedding vectors, which must match
            the stored ones.
        cloudflare_account_id: Cloudflare account whose Workers AI embeds
            chunks and queries (ADR 0003), or None if not configured. Validated by
            require_cloudflare() at the point of use.
        cloudflare_api_token: API token for that account's Workers AI, or
            None if not configured. Same caveat as cloudflare_account_id.
        bedrock_model_id: Bedrock model ID or inference profile the API
            generates answers with (BEDROCK_MODEL_ID), or None if not
            configured. Validated by require_bedrock() at the point of use.
        bedrock_region: AWS region Bedrock is called in (AWS_BEDROCK_REGION),
            or None if not configured. Same caveat as bedrock_model_id.
        bedrock_profile: Local AWS profile for Bedrock (AWS_BEDROCK_PROFILE),
            or None to use the default credential chain (the task role in AWS).
        pool_size: Connection pool size
        max_overflow: Maximum overflow connections beyond pool_size
        pool_timeout: Timeout in seconds for getting a connection from pool
        pool_recycle: Recycle connections after this many seconds
        connect_timeout: Seconds to wait for a new connection before giving up
        source_base_url: Base URL of the source platform tenders are crawled from.
        request_delay_seconds: Delay between requests to the source platform.
        crawl_window_days: How many days of publication dates a crawl run
            searches, ending today (Moroccan local date).
        index_limit: Maximum number of tenders a pipeline run indexes, or
            None for no limit.
        run_time_budget_minutes: Minutes after which a pipeline run starts
            no more indexing work.
    """

    database_url: str
    s3_bucket_name: str | None = None
    s3_region: str | None = None
    embedding_model: str = "BAAI/bge-m3"
    embedding_dim: int = 1024
    cloudflare_account_id: str | None = None
    cloudflare_api_token: str | None = None
    bedrock_model_id: str | None = None
    bedrock_region: str | None = None
    bedrock_profile: str | None = None
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout: int = 30
    pool_recycle: int = 3600
    connect_timeout: int = 5
    source_base_url: str = "https://www.marchespublics.gov.ma"
    request_delay_seconds: float = 1.5
    crawl_window_days: int = 3
    index_limit: int | None = None
    run_time_budget_minutes: int = 360

    @classmethod
    def from_env(cls) -> Settings:
        """Load settings from environment variables.

        Loads environment variables from .env file if present.
        Expects DB_URL to be set. The pipeline settings (SOURCE_BASE_URL,
        REQUEST_DELAY_SECONDS, CRAWL_WINDOW_DAYS, INDEX_LIMIT,
        RUN_TIME_BUDGET_MINUTES) are optional and fall back to their defaults. S3_BUCKET_NAME and S3_REGION are
        read if present but not required here - they're only validated by
        require_s3(), called at the point S3 access is actually needed, so
        that callers who only need database settings aren't forced to
        configure S3. CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN work the
        same way, validated by require_cloudflare(), and so do
        BEDROCK_MODEL_ID and AWS_BEDROCK_REGION, validated by require_bedrock().

        Returns:
            Settings instance configured from environment.

        Raises:
            DatabaseConnectionError: if DB_URL is missing.
        """
        load_dotenv()

        database_url = os.getenv("DB_URL")
        if not database_url:
            raise DatabaseConnectionError(
                "DB_URL environment variable is required"
            )

        index_limit = os.getenv("INDEX_LIMIT")

        return cls(
            database_url=database_url,
            s3_bucket_name=os.getenv("S3_BUCKET_NAME"),
            s3_region=os.getenv("S3_REGION"),
            embedding_model=os.getenv("EMBEDDING_MODEL", cls.embedding_model),
            embedding_dim=int(os.getenv("EMBEDDING_DIM", str(cls.embedding_dim))),
            cloudflare_account_id=os.getenv("CLOUDFLARE_ACCOUNT_ID"),
            cloudflare_api_token=os.getenv("CLOUDFLARE_API_TOKEN"),
            bedrock_model_id=os.getenv("BEDROCK_MODEL_ID"),
            bedrock_region=os.getenv("AWS_BEDROCK_REGION"),
            bedrock_profile=os.getenv("AWS_BEDROCK_PROFILE") or None,
            pool_size=int(os.getenv("DB_POOL_SIZE", str(cls.pool_size))),
            max_overflow=int(os.getenv("DB_MAX_OVERFLOW", str(cls.max_overflow))),
            pool_timeout=int(os.getenv("DB_POOL_TIMEOUT", str(cls.pool_timeout))),
            pool_recycle=int(os.getenv("DB_POOL_RECYCLE", str(cls.pool_recycle))),
            connect_timeout=int(os.getenv("DB_CONNECT_TIMEOUT", str(cls.connect_timeout))),
            source_base_url=os.getenv("SOURCE_BASE_URL", cls.source_base_url),
            request_delay_seconds=float(
                os.getenv("REQUEST_DELAY_SECONDS", str(cls.request_delay_seconds))
            ),
            crawl_window_days=int(os.getenv("CRAWL_WINDOW_DAYS", str(cls.crawl_window_days))),
            index_limit=int(index_limit) if index_limit else None,
            run_time_budget_minutes=int(
                os.getenv("RUN_TIME_BUDGET_MINUTES", str(cls.run_time_budget_minutes))
            ),
        )

    def require_s3(self) -> tuple[str, str]:
        """Validate that S3 settings are present, raising if not.

        Call this at the point S3 access is actually needed rather than in
        from_env(), so that flows which never touch S3 aren't forced to
        configure it.

        Returns:
            A (bucket_name, region) tuple.

        Raises:
            ConfigurationError: if s3_bucket_name or s3_region is missing.
        """
        if not self.s3_bucket_name:
            raise ConfigurationError(
                "S3_BUCKET_NAME environment variable is required"
            )
        if not self.s3_region:
            raise ConfigurationError(
                "S3_REGION environment variable is required"
            )
        return self.s3_bucket_name, self.s3_region

    def require_cloudflare(self) -> tuple[str, str]:
        """Validate that the Cloudflare Workers AI settings are present.

        Returns:
            An (account_id, api_token) tuple.

        Raises:
            ConfigurationError: if cloudflare_account_id or
                cloudflare_api_token is missing.
        """
        if not self.cloudflare_account_id:
            raise ConfigurationError(
                "CLOUDFLARE_ACCOUNT_ID environment variable is required"
            )
        if not self.cloudflare_api_token:
            raise ConfigurationError(
                "CLOUDFLARE_API_TOKEN environment variable is required"
            )
        return self.cloudflare_account_id, self.cloudflare_api_token

    def require_bedrock(self) -> tuple[str, str]:
        """Validate that the Bedrock settings the API answers with are present.

        Returns:
            A (model_id, region) tuple.

        Raises:
            ConfigurationError: if bedrock_model_id or bedrock_region is missing.
        """
        if not self.bedrock_model_id:
            raise ConfigurationError("BEDROCK_MODEL_ID environment variable is required")
        if not self.bedrock_region:
            raise ConfigurationError("AWS_BEDROCK_REGION environment variable is required")
        return self.bedrock_model_id, self.bedrock_region
