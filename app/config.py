"""Конфигурация приложения (pydantic-settings)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки сервиса, читаются из переменных окружения и файла .env."""

    model_config = SettingsConfigDict(env_file=".env")

    app_name: str = "bisness-sys"
    log_level: str = "INFO"
    port: int = 8000
    # Токен источников CRM/ERP (заголовок X-Auth-Token). Дефолт — публичный
    # токен из ТЗ (fallback на случай, если платформа не инжектит env);
    # переменная окружения SOURCE_TOKEN переопределяет его, если задана.
    source_token: str = "ooobs-task-2026"


# Синглтон настроек на всё приложение
settings: Settings = Settings()
