"""Конфигурация приложения (pydantic-settings)."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Настройки сервиса, читаются из переменных окружения и файла .env."""

    model_config = SettingsConfigDict(env_file=".env")

    app_name: str = "bisness-sys"
    log_level: str = "INFO"
    port: int = 8000
    # Обязательный токен источников CRM/ERP (заголовок X-Auth-Token), из env
    source_token: str


# Синглтон настроек на всё приложение
settings: Settings = Settings()
