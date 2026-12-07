from __future__ import annotations

import contextlib
import os
import secrets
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
    llm_embed_model: str = "text-embedding-3-small"
    llm_memory_extract: bool = True
    llm_memory_reconcile: bool = True
    llm_memory_summarize: bool = True
    cors_origins: tuple[str, ...] = ()
    dev_token_file: Path | None = None
    require_device_credential: bool = True

    @property
    def mqtt_tls(self) -> bool:
        return self.mqtt_use_tls


def _load_dev_token(data_dir: Path, rotate: bool) -> tuple[str, Path]:
    """服务进程启动时轮换令牌；只读进程（CLI/测试）复用现有文件，避免把运行实例的令牌改掉。"""
    configured = os.environ.get("MIND_DEV_TOKEN")
    token_path = Path(_env("MIND_DEV_TOKEN_FILE", str(data_dir / "dev_token")))
    if configured:
        return configured, token_path
    if not rotate and token_path.exists():
        existing = token_path.read_text(encoding="utf-8").strip()
        if existing:
            return existing, token_path
    token = secrets.token_urlsafe(32)
    if rotate:
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(token, encoding="utf-8")
        os.chmod(token_path, 0o600)
    return token, token_path


def load_settings(rotate_token: bool = False) -> Settings:
    data_dir = Path(_env("MIND_DATA_DIR", str(DEFAULT_DATA)))
    data_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(data_dir, 0o700)
    os.environ.setdefault("TZ", "Asia/Shanghai")
    dev_token, dev_token_file = _load_dev_token(data_dir, rotate_token)
    cors = tuple(
        origin.strip()
        for origin in _env("MIND_CORS_ORIGINS", "").split(",")
        if origin.strip()
    )
    return Settings(
        db_path=Path(_env("MIND_DB_PATH", str(data_dir / "mind.db"))),
        mqtt_host=_env("MIND_MQTT_HOST", "127.0.0.1"),
        mqtt_port=_env_int("MIND_MQTT_PORT", 1883),
        mqtt_use_tls=_env("MIND_MQTT_TLS", "0") == "1",
        mqtt_username=os.environ.get("MIND_MQTT_USERNAME") or None,
        mqtt_password=os.environ.get("MIND_MQTT_PASSWORD") or None,
        api_host=_env("MIND_API_HOST", "127.0.0.1"),
        api_port=_env_int("MIND_API_PORT", 8000),
        dev_token=dev_token,
        public_host=_env("MIND_PUBLIC_HOST", "10.0.2.2"),
        policy_interval_s=_env_int("MIND_POLICY_INTERVAL_S", 300),
        outbox_interval_s=_env_int("MIND_OUTBOX_INTERVAL_S", 2),
        llm_base_url=os.environ.get("MIND_LLM_BASE_URL") or None,
        llm_api_key=os.environ.get("MIND_LLM_API_KEY") or None,
        llm_model=_env("MIND_LLM_MODEL", "gpt-4o-mini"),
        tz=_env("MIND_TZ", "Asia/Shanghai"),
        llm_embed_model=_env("MIND_LLM_EMBED_MODEL", "text-embedding-3-small"),
        llm_memory_extract=_env("MIND_LLM_MEMORY_EXTRACT", "1") == "1",
        llm_memory_reconcile=_env("MIND_MEMORY_RECONCILE", "1") == "1",
        llm_memory_summarize=_env("MIND_MEMORY_SUMMARIZE", "1") == "1",
        cors_origins=cors,
        dev_token_file=dev_token_file,
        require_device_credential=_env("MIND_REQUIRE_DEVICE_CREDENTIAL", "1") == "1",
    )
