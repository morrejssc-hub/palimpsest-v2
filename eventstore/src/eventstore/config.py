from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    # Database configuration
    # Default to local sqlite for development/testing
    database_url: str = "sqlite+aiosqlite:///./events.db"
    
    # API configuration
    host: str = "0.0.0.0"
    port: int = 8000
    
    # Environment name
    env: str = "dev"
    
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def get_db_url() -> str:
    return get_settings().database_url

def is_sqlite() -> bool:
    return get_db_url().startswith("sqlite")
