"""Tests for the persistence configuration module."""

import pytest

from persistence.config import Settings
from persistence.exceptions import ConfigurationError, DatabaseConnectionError


def test_from_env_requires_database_url(monkeypatch):
    monkeypatch.delenv("DB_URL", raising=False)
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)

    with pytest.raises(DatabaseConnectionError):
        Settings.from_env()


def test_from_env_does_not_require_s3_settings(monkeypatch):
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.delenv("S3_BUCKET_NAME", raising=False)
    monkeypatch.delenv("S3_REGION", raising=False)

    settings = Settings.from_env()

    assert settings.database_url == "postgresql://user:pass@localhost/db"
    assert settings.s3_bucket_name is None
    assert settings.s3_region is None


def test_from_env_reads_s3_settings_when_present(monkeypatch):
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.setenv("S3_BUCKET_NAME", "tenders-bucket")
    monkeypatch.setenv("S3_REGION", "eu-west-3")

    settings = Settings.from_env()

    assert settings.s3_bucket_name == "tenders-bucket"
    assert settings.s3_region == "eu-west-3"


def test_require_s3_raises_when_bucket_missing():
    settings = Settings(
        database_url="postgresql://x", s3_bucket_name=None, s3_region="eu-west-3"
    )

    with pytest.raises(ConfigurationError):
        settings.require_s3()


def test_require_s3_raises_when_region_missing():
    settings = Settings(
        database_url="postgresql://x", s3_bucket_name="tenders-bucket", s3_region=None
    )

    with pytest.raises(ConfigurationError):
        settings.require_s3()


def test_require_s3_returns_bucket_and_region_when_present():
    settings = Settings(
        database_url="postgresql://x",
        s3_bucket_name="tenders-bucket",
        s3_region="eu-west-3",
    )

    assert settings.require_s3() == ("tenders-bucket", "eu-west-3")


def test_from_env_uses_embedding_defaults(monkeypatch):
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("EMBEDDING_DIM", raising=False)

    settings = Settings.from_env()

    assert settings.embedding_model == "BAAI/bge-m3"
    assert settings.embedding_dim == 1024


def test_from_env_reads_embedding_overrides(monkeypatch):
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.setenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-base")
    monkeypatch.setenv("EMBEDDING_DIM", "768")

    settings = Settings.from_env()

    assert settings.embedding_model == "intfloat/multilingual-e5-base"
    assert settings.embedding_dim == 768


PIPELINE_ENV_VARS = (
    "SOURCE_BASE_URL",
    "REQUEST_DELAY_SECONDS",
    "CRAWL_WINDOW_DAYS",
    "INDEX_LIMIT",
    "RUN_TIME_BUDGET_MINUTES",
)


def test_from_env_uses_pipeline_defaults(monkeypatch):
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    for name in PIPELINE_ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    settings = Settings.from_env()

    assert settings.source_base_url == "https://www.marchespublics.gov.ma"
    assert settings.request_delay_seconds == 1.5
    assert settings.crawl_window_days == 3
    assert settings.index_limit is None
    assert settings.run_time_budget_minutes == 360


def test_from_env_reads_pipeline_overrides(monkeypatch):
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.setenv("SOURCE_BASE_URL", "https://example.test")
    monkeypatch.setenv("REQUEST_DELAY_SECONDS", "0.25")
    monkeypatch.setenv("CRAWL_WINDOW_DAYS", "1")
    monkeypatch.setenv("INDEX_LIMIT", "2")
    monkeypatch.setenv("RUN_TIME_BUDGET_MINUTES", "30")

    settings = Settings.from_env()

    assert settings.source_base_url == "https://example.test"
    assert settings.request_delay_seconds == 0.25
    assert settings.crawl_window_days == 1
    assert settings.index_limit == 2
    assert settings.run_time_budget_minutes == 30


def test_from_env_reads_cloudflare_settings_when_present(monkeypatch):
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "account-123")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "token-abc")

    settings = Settings.from_env()

    assert settings.require_cloudflare() == ("account-123", "token-abc")


@pytest.mark.parametrize(
    ("account_id", "api_token", "missing"),
    [(None, "token-abc", "CLOUDFLARE_ACCOUNT_ID"), ("account-123", None, "CLOUDFLARE_API_TOKEN")],
)
def test_require_cloudflare_names_the_missing_variable(account_id, api_token, missing):
    settings = Settings(
        database_url="postgresql://unused",
        cloudflare_account_id=account_id,
        cloudflare_api_token=api_token,
    )

    with pytest.raises(ConfigurationError, match=missing):
        settings.require_cloudflare()


def test_from_env_reads_bedrock_settings_when_present(monkeypatch):
    monkeypatch.setattr("persistence.config.load_dotenv", lambda: None)
    monkeypatch.setenv("DB_URL", "postgresql://user:pass@localhost/db")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "eu.anthropic.claude-haiku-5-5")
    monkeypatch.setenv("AWS_BEDROCK_REGION", "eu-west-3")
    monkeypatch.setenv("AWS_BEDROCK_PROFILE", "bedrock")

    settings = Settings.from_env()

    assert settings.require_bedrock() == ("eu.anthropic.claude-haiku-5-5", "eu-west-3")
    assert settings.bedrock_profile == "bedrock"


@pytest.mark.parametrize(
    ("model_id", "region", "missing"),
    [
        (None, "eu-west-3", "BEDROCK_MODEL_ID"),
        ("eu.anthropic.claude-haiku-5-5", None, "AWS_BEDROCK_REGION"),
    ],
)
def test_require_bedrock_names_the_missing_variable(model_id, region, missing):
    settings = Settings(
        database_url="postgresql://unused", bedrock_model_id=model_id, bedrock_region=region
    )

    with pytest.raises(ConfigurationError, match=missing):
        settings.require_bedrock()
