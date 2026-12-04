from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA = ROOT / "data"


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    db_path: Path
    mqtt_host: str
    mqtt_port: int
    mqtt_use_tls: bool
    mqtt_username: str | None
    mqtt_password: str | None
    api_host: str
    api_port: int
    dev_token: str
    public_host: str
    policy_interval_s: int
    outbox_interval_s: int
    llm_base_url: str | None
    llm_api_key: str | None
    llm_model: str
    tz: str

    @property
    def mqtt_tls(self) -> bool:
        return self.mqtt_use_tls


def load_settings() -> Settings:
    data_dir = Path(_env("MIND_DATA_DIR", str(DEFAULT_DATA)))
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("TZ", "Asia/Shanghai")
    return Settings(
        db_path=Path(_env("MIND_DB_PATH", str(data_dir / "mind.db"))),
        mqtt_host=_env("MIND_MQTT_HOST", "127.0.0.1"),
        mqtt_port=_env_int("MIND_MQTT_PORT", 1883),
        mqtt_use_tls=_env("MIND_MQTT_TLS", "0") == "1",
        mqtt_username=os.environ.get("MIND_MQTT_USERNAME") or None,
        mqtt_password=os.environ.get("MIND_MQTT_PASSWORD") or None,
        api_host=_env("MIND_API_HOST", "127.0.0.1"),
        api_port=_env_int("MIND_API_PORT", 8000),
        dev_token=_env("MIND_DEV_TOKEN", "dev-user-token"),
        public_host=_env("MIND_PUBLIC_HOST", "10.0.2.2"),
        policy_interval_s=_env_int("MIND_POLICY_INTERVAL_S", 300),
        outbox_interval_s=_env_int("MIND_OUTBOX_INTERVAL_S", 2),
        llm_base_url=os.environ.get("MIND_LLM_BASE_URL") or None,
        llm_api_key=os.environ.get("MIND_LLM_API_KEY") or None,
        llm_model=_env("MIND_LLM_MODEL", "gpt-4o-mini"),
        tz=_env("MIND_TZ", "Asia/Shanghai"),
    )
