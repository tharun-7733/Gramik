"""Application settings loaded from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_path: Path
    price_run_interval_seconds: int
    cluster_band_pct: float
    alert_threshold_pct: float
    max_agent_active_chats: int
    whatsapp_verify_token: str
    whatsapp_provider: str
    whatsapp_api_token: str
    whatsapp_phone_number_id: str
    app_host: str
    app_port: int


def get_settings() -> Settings:
    """Return immutable configuration parsed from environment variables."""
    return Settings(
        database_path=Path(os.getenv("DATABASE_PATH", "data/gramik.db")),
        price_run_interval_seconds=int(os.getenv("PRICE_RUN_INTERVAL_SECONDS", "120")),
        cluster_band_pct=float(os.getenv("CLUSTER_BAND_PCT", "1.5")),
        alert_threshold_pct=float(os.getenv("ALERT_THRESHOLD_PCT", "1.0")),
        max_agent_active_chats=int(os.getenv("MAX_AGENT_ACTIVE_CHATS", "5")),
        whatsapp_verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", "change-me-verify-token"),
        whatsapp_provider=os.getenv("WHATSAPP_PROVIDER", "simulator"),
        whatsapp_api_token=os.getenv("WHATSAPP_API_TOKEN", ""),
        whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", ""),
        app_host=os.getenv("APP_HOST", "127.0.0.1"),
        app_port=int(os.getenv("APP_PORT", "8000")),
    )
