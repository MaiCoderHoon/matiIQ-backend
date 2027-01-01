from typing import Literal

from pydantic import AliasChoices, Field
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
    # Asked in turn when [gemini_model] is busy.
    gemini_backup_models: str = "gemini-3.5-flash,gemini-3.1-flash-lite"
    gemini_speech_model: str = "gemini-3.8-flash-lite-tts"

    # Serves in-memory SAMPLE data instead of Supabase. Never set this by
    # accident: it has to be asked for, so a missing key cannot pass sample
    # prices off as real ones.
    # "real" keeps the sample pools, soil and schemes, but takes the prices from
    # the Agmarknet files in data/ (scripts/fetch_history.py). For local use.
    demo_data: bool | Literal["real"] = False

    # Comma separated web origins allowed to call the API. localhost always is.
    cors_origins: str = ""

    # Requests allowed per minute from one IP address. Opening the app takes
    # several, and phones on one Wi-Fi or mobile network can share an address.
    rate_limit_per_minute: int = 60
    # For each route that uses the AI quota: /diagnose, /chat/voice, /chat/text.
    ai_rate_limit_per_minute: int = 6

    # data.gov.in key, for scripts/import_prices.py and /mandis/live. Either
    # DATA_GOV_API_KEY or DATA_GOV_IN_API_KEY works.
    data_gov_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("data_gov_api_key", "data_gov_in_api_key"),
    )

    # Read as text, not a bool, so a stray value means off instead of an error
    # at start-up. Use whatsapp_calling to read it.
    whatsapp_calling_enabled: str = ""

    # WhatsApp Cloud API, for the text bot at /whatsapp/webhook.
    whatsapp_verify_token: str | None = None
    whatsapp_app_secret: str | None = None
    whatsapp_access_token: str | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_graph_version: str = "v23.0"

    # Telegram bot, at /telegram/webhook.
    telegram_bot_token: str | None = None
    telegram_webhook_secret: str | None = None

    # Twilio phone line, at /voice/incoming. Checks that a call is from Twilio.
    twilio_auth_token: str | None = None

    @property
    def whatsapp_calling(self) -> bool:
        """True only when WHATSAPP_CALLING_ENABLED is "true" or "1", any case."""
        return self.whatsapp_calling_enabled.strip().lower() in ("true", "1")

    def require(self, name: str) -> str:
        """Return a required setting value or raise if missing/empty."""
        value = getattr(self, name.lower(), None)
        if not value:
            raise RuntimeError(f"Missing required environment variable: {name.upper()}")
        return value


settings = Settings()
