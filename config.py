"""Настройки бота «Проверка звонка». Всё из .env, без хардкода данных, которые могут меняться."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


class ConfigError(RuntimeError):
    pass


@dataclass(slots=True)
class Settings:
    bot_token: str
    admin_id: int
    proxy: str                      # SOCKS5 для Telegram
    llm_url: str
    llm_model: str
    llm_api_key: str
    llm_timeout: float
    whisper_cache: Path
    whisper_model: str
    max_voice_seconds: int
    free_transcriptions_per_month: int
    rate_limit_per_minute: int
    voxlink_base: str
    voxlink_timeout: float
    data_dir: Path
    nnk_dir: Path
    nnk_index: Path
    db_path: Path
    tmp_dir: Path
    log_dir: Path
    test_mode: bool

    def validate(self) -> None:
        if not self.bot_token:
            raise ConfigError("BOT_TOKEN не задан (см. .env.example)")
        if not re.match(r"^\d{6,}:[\w-]{30,}$", self.bot_token):
            raise ConfigError("BOT_TOKEN имеет неверный формат")
        if not self.llm_url:
            raise ConfigError("LLM_URL не задан")


def load_settings(env_file: Path | None = None) -> Settings:
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False, encoding="utf-8")

    data_dir = Path(_env("DATA_DIR") or PROJECT_ROOT / "data")
    s = Settings(
        bot_token=_env("BOT_TOKEN"),
        admin_id=_env_int("ADMIN_ID", 0),
        proxy=_env("TG_PROXY", "socks5://127.0.0.1:10808"),
        llm_url=_env("LLM_URL", "http://192.168.1.74:8081/v1/chat/completions"),
        llm_model=_env("LLM_MODEL", "gptoss20b:latest"),
        llm_api_key=_env("LLM_API_KEY"),
        llm_timeout=float(_env_int("LLM_TIMEOUT", 60)),
        whisper_cache=Path(_env("WHISPER_CACHE") or PROJECT_ROOT / ".cache" / "whisper"),
        whisper_model=_env("WHISPER_MODEL", "small"),
        max_voice_seconds=_env_int("MAX_VOICE_SECONDS", 90),
        free_transcriptions_per_month=_env_int("FREE_TRANSCRIPTIONS", 3),
        rate_limit_per_minute=_env_int("RATE_LIMIT", 12),
        voxlink_base=_env("VOXLINK_BASE", "http://num.voxlink.ru/get/"),
        voxlink_timeout=float(_env_int("VOXLINK_TIMEOUT", 10)),
        data_dir=data_dir,
        nnk_dir=Path(_env("NNK_DIR") or data_dir / "nnk"),
        nnk_index=Path(_env("NNK_IDX") or data_dir / "nnk.idx"),
        db_path=Path(_env("DB_PATH") or data_dir / "zvonki.db"),
        tmp_dir=Path(
            _env("TMP_DIR")
            or Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
            / "Temp" / "opencode" / "zvonki"
        ),
        log_dir=PROJECT_ROOT / "logs",
        test_mode=_env("TEST", "").lower() in {"1", "true", "yes"},
    )
    for p in (s.data_dir, s.tmp_dir, s.log_dir):
        p.mkdir(parents=True, exist_ok=True)
    s.validate()
    return s
