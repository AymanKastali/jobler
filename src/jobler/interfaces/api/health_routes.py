"""The liveness endpoint: the API answers once its lifespan has built every service.

The container healthcheck and `docker compose up --wait` call it. It checks nothing deeper: a
database or model server that is down fails the Search that needs it, with its own error.
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

health_router = APIRouter()


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


@health_router.get("/health")
async def report_health() -> HealthResponse:
    return HealthResponse()
