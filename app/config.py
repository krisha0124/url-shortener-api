from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://shortener:shortener@localhost:5432/shortener"
    redis_url: str = "redis://localhost:6379/0"
    base_url: str = "http://localhost:8000"

    code_length: int = 7
    max_code_attempts: int = 5
    max_url_length: int = 2048

    cache_enabled: bool = True
    cache_ttl_seconds: int = 3600
    negative_cache_ttl_seconds: int = 60

    rate_limit_enabled: bool = True
    # Token bucket: `capacity` burst, refilled at `rate` tokens/second, per client IP.
    create_bucket_capacity: int = 20
    create_bucket_rate: float = 0.5        # ~30 links/minute sustained
    redirect_bucket_capacity: int = 200
    redirect_bucket_rate: float = 50.0
    trust_forwarded_for: bool = False

    click_batch_size: int = 500
    click_flush_interval_ms: int = 200
    click_queue_max: int = 100_000
    ip_hash_salt: str = "change-me"


@lru_cache
def get_settings() -> Settings:
    return Settings()
