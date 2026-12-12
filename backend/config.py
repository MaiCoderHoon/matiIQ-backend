from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded lazily from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    supabase_url: str | None = None
    supabase_key: str | None = None
    groq_api_key: str | None = None
    gemini_api_key: str | None = None

    def require(self, name: str) -> str:
        """Return a required setting value or raise if missing/empty."""
        value = getattr(self, name.lower(), None)
        if not value:
            raise RuntimeError(f"Missing required environment variable: {name.upper()}")
        return value


settings = Settings()
