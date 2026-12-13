from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded lazily from environment variables."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Use the service_role (secret) key: row level security blocks every other key.
    supabase_url: str | None = None
    supabase_key: str | None = None

    groq_api_key: str | None = None
    gemini_api_key: str | None = None

    # Providers retire models often. These can be changed without a code change.
    groq_chat_model: str = "openai/gpt-oss-120b"
    groq_vision_model: str = "qwen/qwen3.8-27b"
    groq_speech_model: str = "whisper-large-v3-turbo"
    gemini_model: str = "gemini-3.8-flash"

    # Serves in-memory SAMPLE data instead of Supabase. Never set this by
    # accident: it has to be asked for, so a missing key cannot pass sample
    # prices off as real ones.
    demo_data: bool = False

    # Comma separated web origins allowed to call the API. localhost always is.
    cors_origins: str = ""

    # Requests allowed per minute from one IP address. Opening the app takes
    # several, and phones on one Wi-Fi or mobile network can share an address.
    rate_limit_per_minute: int = 60
    # For each route that uses the AI quota: /diagnose, /chat/voice, /chat/text.
    ai_rate_limit_per_minute: int = 6

    # data.gov.in key, used only by scripts/import_prices.py.
    data_gov_api_key: str | None = None

    def require(self, name: str) -> str:
        """Return a required setting value or raise if missing/empty."""
        value = getattr(self, name.lower(), None)
        if not value:
            raise RuntimeError(f"Missing required environment variable: {name.upper()}")
        return value


settings = Settings()
