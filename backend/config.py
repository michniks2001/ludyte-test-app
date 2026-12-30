import logging
from pathlib import Path
from typing import Literal

from pydantic import Field, HttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    campaign_db_path: Path = Path("data/campaigns.sqlite3")
    app_env: str = Field(default="development", min_length=1)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    ludyte_mcp_url: HttpUrl = HttpUrl("https://mcp.ludyte.com/mcp")
    ludyte_callback_port: int = Field(default=8765, ge=1024, le=65535)
    ludyte_token_storage: Literal["keyring", "memory"] = "keyring"
    ludyte_operation_timeout: float = Field(default=35, gt=0, allow_inf_nan=False)
    ludyte_wait_timeout: float = Field(default=1200, gt=0, allow_inf_nan=False)

    @field_validator("ludyte_mcp_url")
    @classmethod
    def validate_endpoint(cls, url: HttpUrl) -> HttpUrl:
        if url.scheme != "https" or url.username or url.password or url.query or url.fragment:
            raise ValueError("Use HTTPS without credentials, a query, or a fragment")
        return url


def configure_logging(settings: Settings) -> None:
    logging.getLogger("backend").setLevel(settings.log_level)
    # SDK exceptions and HTTP traces can contain OAuth responses or callback URLs.
    for name in ("mcp", "fastmcp", "httpx2", "httpcore2", "key_value"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
