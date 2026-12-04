from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from .api import create_app
from .config import load_settings
from .runtime import Runtime

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

_SETTINGS = load_settings(rotate_token=True)


def build() -> FastAPI:
    runtime = Runtime(_SETTINGS)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await runtime.start()
        try:
            yield
        finally:
            await runtime.stop()

    app = create_app(runtime)
    app.router.lifespan_context = lifespan
    return app


app = build()


def main() -> None:
    uvicorn.run(app, host=_SETTINGS.api_host, port=_SETTINGS.api_port, log_level="info")


if __name__ == "__main__":
    main()
