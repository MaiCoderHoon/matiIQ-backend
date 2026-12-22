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
    # Tried once when gemini_model answers that it is overloaded (HTTP 503) or
    # over quota (429). Empty turns this off.
    gemini_fallback_model: str = "gemini-3.5-flash"

    # Crop Doctor confidence calibration, one temperature per vision model (see
    # app/services/calibration.py). Above 1 tones down an over-confident model.
    # 1.25 is a cautious starting value: fit the real ones on labelled photos
    # with `python -m scripts.calibrate_diagnosis`, then set them here.
    diagnosis_temperature_gemini: float = 1.25
    diagnosis_temperature_groq: float = 1.25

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

    # The header that holds the caller's address, set by the proxy in front of
    # the app. Only name one the proxy sets itself. Empty trusts no header. Left
    # unset, it is CF-Connecting-IP on Render (which sets RENDER) and empty elsewhere.
    client_ip_header: str | None = None
    render: bool = False

    # data.gov.in key, used only by scripts/import_prices.py.
    data_gov_api_key: str | None = None

    # Sarvam text to speech, for /chat/speak. Keep the key on the server.
    sarvam_api_key: str | None = None
    sarvam_tts_model: str = "bulbul:v2"
    sarvam_tts_speaker: str = "anushka"

    # Read as text, not a bool, so a stray value means off instead of an error
    # at start-up. Use whatsapp_calling to read it.
    whatsapp_calling_enabled: str = ""

    # WhatsApp Cloud API, for the text bot at /whatsapp/webhook.
    whatsapp_verify_token: str | None = None
    whatsapp_app_secret: str | None = None
    whatsapp_access_token: str | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_graph_version: str = "v23.0"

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
