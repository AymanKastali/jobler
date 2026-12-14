"""The composition root: the one module that builds the concrete Sources, store and database."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from jobler.contexts.job_discovery.postgres_job_store import PostgresJobStore
from jobler.contexts.job_discovery.sources.himalayas import HIMALAYAS_TERMS, HimalayasAdapter
from jobler.infrastructure.database import create_database_engine, create_session_factory
from jobler.infrastructure.http_client import PacedHttpClient
from jobler.interfaces.api.routes import router
from jobler.settings import Settings


def create_app() -> FastAPI:
    """The Jobler API, serving Searches and Jobs."""
    app = FastAPI(title="Jobler", lifespan=_build_sources_and_store)
    app.include_router(router)
    return app


@asynccontextmanager
async def _build_sources_and_store(app: FastAPI) -> AsyncGenerator[None]:
    # Built once per process: one paced client per Source keeps its pace across requests.
    settings = Settings()
    engine = create_database_engine(settings.database_url)
    himalayas_client = PacedHttpClient(HIMALAYAS_TERMS.max_requests_per_minute)
    app.state.source_adapters = (HimalayasAdapter(himalayas_client),)
    app.state.job_store = PostgresJobStore(create_session_factory(engine))
    yield
    await engine.dispose()
