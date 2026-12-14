"""Jobler's settings: read from JOBLER_* environment variables, then .env, then the defaults."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Everything Jobler reads from its environment."""

    model_config = SettingsConfigDict(env_prefix="JOBLER_", env_file=".env", extra="ignore")

    # The default is the Postgres that docker-compose.yml starts on this machine.
    database_url: str = "postgresql+psycopg://jobler:jobler@localhost:5432/jobler"
