"""Jobler's settings: read from JOBLER_* environment variables, then .env, then the defaults."""

from pathlib import Path

from pydantic import Field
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

    # The embedding model: a LangChain provider name, its model and its server. The model's name is
    # stored beside each vector, so changing it re-embeds every Job.
    embedding_provider: str = "ollama"
    embedding_model: str = "qwen3-embedding:0.6b"
    embedding_base_url: str = "http://localhost:11434"

    # The cross-encoder that reranks retrieved Jobs; off, retrieval's order stands. It runs on the
    # CPU by default, because the 8 GB GPU belongs to the chat model.
    reranker_enabled: bool = True
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_device: str = "cpu"

    # How many Jobs the Judge scores; a slower machine judges fewer. At most the 200 Jobs retrieval
    # hands to the Rerank (RERANK_CANDIDATES, in the ranking workflow above this layer).
    shortlist_size: int = Field(default=40, ge=1, le=200)

    # How many queries one Search attempt sends each Source.
    max_queries_per_attempt: int = Field(default=5, ge=1, le=20)

    # Broadening: a Match scoring at least strong_match_score is a Strong Match, and a Search
    # broadens until it has enough_strong_matches of them or has made max_search_attempts.
    strong_match_score: int = Field(default=60, ge=0, le=100)
    enough_strong_matches: int = Field(default=10, ge=1)
    max_search_attempts: int = Field(default=3, ge=1, le=5)
