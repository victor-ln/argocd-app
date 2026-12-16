"""CRUD bobo in-memory — proposital: o estado some no restart do Pod.

Serve só de cobaia para o ciclo de GitOps/CD (build → tag → ArgoCD → cluster).
Quem expõe a versão do build é a rota /version (em app/main.py).
"""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from opentelemetry.metrics import Counter, MeterProvider
from pydantic import BaseModel

from app.podinfo import PodinfoClient, PodinfoInfo, UpstreamError, UpstreamTimeout

logger = logging.getLogger(__name__)


def create_request_counter(meter_provider: MeterProvider) -> Counter:
    return meter_provider.get_meter(__name__).create_counter(
        "app.item.requests", unit="{request}", description="Requisições recebidas pelas rotas de itens"
    )


def count_item_request(request: Request) -> None:
    """Counts by route template; HIGH_CARDINALITY adds the raw path, one series per item id."""
    attributes = {"http.request.method": request.method, "http.route": request.scope["route"].path}
    if request.app.state.settings.high_cardinality:
        attributes["url.path"] = request.url.path
    request.app.state.item_requests.add(1, attributes)


router = APIRouter(prefix="/items", tags=["items"], dependencies=[Depends(count_item_request)])


class ItemIn(BaseModel):
    name: str
    description: str | None = None


class Item(ItemIn):
    id: int


class EnrichedItem(Item):
    podinfo: PodinfoInfo | None


class ErrorDetail(BaseModel):
    detail: str


NOT_FOUND = {404: {"model": ErrorDetail, "description": "Item não encontrado"}}
BAD_BODY = {400: {"model": ErrorDetail, "description": "Corpo da requisição ilegível"}}
BAD_GATEWAY = {502: {"model": ErrorDetail, "description": "O podinfo respondeu com erro ou está inacessível"}}
GATEWAY_TIMEOUT = {504: {"model": ErrorDetail, "description": "O podinfo não respondeu a tempo"}}


# Armazenamento em memória — sem persistência (some quando o processo morre).
_items: dict[int, Item] = {}
_next_id = 1


@router.get("")
def list_items() -> list[Item]:
    return list(_items.values())


@router.post("", status_code=201, responses=BAD_BODY)
def create_item(payload: ItemIn) -> Item:
    global _next_id
    item = Item(id=_next_id, **payload.model_dump())
    _items[item.id] = item
    _next_id += 1
    return item


@router.get("/{item_id}", responses=NOT_FOUND)
def get_item(item_id: int) -> Item:
    item = _items.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Item não encontrado")
    return item


@router.put("/{item_id}", responses={**NOT_FOUND, **BAD_BODY})
def update_item(item_id: int, payload: ItemIn) -> Item:
    if item_id not in _items:
        raise HTTPException(status_code=404, detail="Item não encontrado")
    item = Item(id=item_id, **payload.model_dump())
    _items[item_id] = item
    return item


@router.delete("/{item_id}", status_code=204, responses=NOT_FOUND)
def delete_item(item_id: int) -> None:
    if _items.pop(item_id, None) is None:
        raise HTTPException(status_code=404, detail="Item não encontrado")


@router.get("/{item_id}/enrich", responses={**NOT_FOUND, **BAD_GATEWAY, **GATEWAY_TIMEOUT})
async def enrich_item(
    item_id: int,
    request: Request,
    upstream_status: Annotated[
        int | None,
        Query(ge=200, le=599, description="Status que o podinfo devolve antes da consulta, via /status/{code}; 4xx e 5xx viram 502"),
    ] = None,
    upstream_delay_seconds: Annotated[
        int | None,
        Query(ge=1, le=10, description="Segundos que o podinfo espera antes da consulta, via /delay/{seconds}"),
    ] = None,
) -> EnrichedItem:
    """Completa o item com hostname e versão do podinfo; sem PODINFO_URL, devolve o item com podinfo nulo."""
    item = _items.get(item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Item não encontrado")
    podinfo: PodinfoClient | None = request.app.state.podinfo
    if podinfo is None:
        return EnrichedItem(**item.model_dump(), podinfo=None)
    try:
        info = await podinfo.info(delay_seconds=upstream_delay_seconds, status=upstream_status)
    except UpstreamTimeout as exc:
        logger.warning("podinfo timed out", extra={"item_id": item_id, "error": str(exc)})
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except UpstreamError as exc:
        logger.warning("podinfo failed", extra={"item_id": item_id, "error": str(exc)})
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    logger.info("item enriched", extra={"item_id": item_id, "podinfo_hostname": info.hostname})
    return EnrichedItem(**item.model_dump(), podinfo=info)
