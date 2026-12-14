"""Jobler's settings: read from JOBLER_* environment variables, then .env, then the defaults."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Everything Jobler reads from its environment."""

    model_config = SettingsConfigDict(env_prefix="JOBLER_", env_file=".env", extra="ignore")

    # The default is the Postgres that docker-compose.yml starts on this machine.
    database_url: str = "postgresql+psycopg://jobler:jobler@localhost:5432/jobler"

    # Where the Candidate's files are kept; git ignores it.
    data_dir: Path = Path("data")

    # Docling's layout models run here; the 8 GB GPU belongs to the chat model.
    docling_device: str = "cpu"

    # The chat model behind every LLM call: a LangChain provider name, its model and its server.
    llm_provider: str = "ollama"
    llm_model: str = "qwen3.5:9b"
    llm_base_url: str = "http://localhost:11434"
    llm_context_tokens: int = 16384
    # A long CV on a local GPU can take minutes to read.
    llm_timeout_seconds: float = 300
