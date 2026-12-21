from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ThinkingMode = Literal["disabled", "low", "medium", "high", "default", "enabled"]


class RuntimeOptions(BaseModel):
    max_steps: int = Field(default=50, ge=1, le=1000)
    model_timeout: int = Field(default=90, ge=1, le=600)
    max_input_tokens: int = Field(default=64_000, ge=1024, le=2_000_000)
    max_output_tokens: int = Field(default=8192, ge=1, le=131_072)
    max_retries: int = Field(default=2, ge=0, le=10)
    thinking_mode: ThinkingMode = "low"
    auto_approve: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"


RUNTIME_FIELDS = frozenset(RuntimeOptions.model_fields)
_RUNTIME_SCHEMA = RuntimeOptions.model_json_schema()["properties"]


def runtime_limits() -> dict[str, dict[str, int]]:
    return {
        name: {"min": field["minimum"], "max": field["maximum"]}
        for name, field in _RUNTIME_SCHEMA.items()
        if "minimum" in field
    }


class Settings(BaseSettings, RuntimeOptions):
    model_config = SettingsConfigDict(
        env_prefix="FOLIO_", env_file=".env", env_file_encoding="utf-8", extra="ignore", frozen=True
    )
    model: str = "deepseek-chat"
    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    data_dir: Path = Path("data")
    task_workers: int = Field(default=2, gt=0)
    max_queued_tasks: int = Field(default=8, ge=0)
    max_upload_bytes: int = Field(default=80 * 1024 * 1024, gt=0)
    log_max_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    log_backup_count: int = Field(default=3, gt=0)
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "::1", "testserver")
