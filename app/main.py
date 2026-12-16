from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.config.settings import Settings, settings
from app.json_logging import configure_logging
from app.podinfo import open_podinfo
from app.routers import items
from app.telemetry import Telemetry

meta = APIRouter()


@meta.get("/version", tags=["meta"])
async def version(request: Request):
    """Expõe a versão do build — vinda da tag via --build-arg APP_VERSION.

    É a rota que prova o ciclo de CD: a cada release, a imagem nova reporta a
    versão nova aqui.
    """
    return {"version": request.app.state.settings.app_version}


@meta.get("/health", tags=["meta"])
async def health(request: Request):
    """Liveness probe — responde 200 enquanto o processo está de pé.

    NÃO depende de dependências externas: usado pelo livenessProbe do K8s.
    """
    return {"status": "ok", "version": request.app.state.settings.app_version}


def create_app(
    app_settings: Settings = settings,
    telemetry: Telemetry | None = None,
    podinfo_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Builds the API; telemetry and the podinfo transport are parameters so tests can record and fake them."""
    telemetry = telemetry or Telemetry.from_env(app_settings.app_version)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(app_settings.app_log_level)
        async with open_podinfo(app_settings.podinfo_url, telemetry, podinfo_transport) as podinfo:
            app.state.podinfo = podinfo
            yield
        telemetry.shutdown()

    app = FastAPI(
        title="argocd-app",
        description="API de demonstração (CRUD in-memory) do lab de GitOps com ArgoCD",
        version=app_settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = app_settings
    app.state.item_requests = items.create_request_counter(telemetry.meter_provider)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.app_cors_origins,
        allow_credentials=app_settings.app_allow_credentials,
        allow_methods=app_settings.app_allow_methods,
        allow_headers=app_settings.app_allow_headers,
    )

    app.include_router(items.router)
    app.include_router(meta)
    telemetry.instrument_app(app, raw_path_span_names=app_settings.high_cardinality)
    return app


app = create_app()
