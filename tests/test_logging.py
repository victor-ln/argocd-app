import io
import json
import logging

import pytest
from opentelemetry import trace
from opentelemetry.trace import SpanKind

from app.json_logging import JsonFormatter, configure_logging


@pytest.fixture
def app_log():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    app_logger = logging.getLogger("app")
    app_logger.addHandler(handler)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    app_logger.removeHandler(handler)


def test_request_log_carries_the_trace_and_span_of_the_server_span(make_client, create_item, recorder, app_log):
    with make_client() as client:
        item_id = create_item(client)
        client.get(f"/items/{item_id}/enrich")

    [entry] = [line for line in app_log() if line["message"] == "item enriched"]
    [server] = [s for s in recorder.spans_of_kind(SpanKind.SERVER) if s.name.endswith("/enrich")]
    assert entry["trace_id"] == trace.format_trace_id(server.context.trace_id)
    assert entry["span_id"] == trace.format_span_id(server.context.span_id)
    assert entry["level"] == "info"
    assert entry["logger"] == "app.routers.items"
    assert entry["item_id"] == item_id


def test_log_outside_a_span_has_no_trace_fields():
    record = logging.makeLogRecord({"name": "app", "levelno": logging.INFO, "levelname": "INFO", "msg": "boot"})

    entry = json.loads(JsonFormatter().format(record))

    assert entry["message"] == "boot"
    assert "trace_id" not in entry
    assert "span_id" not in entry


def test_configure_logging_routes_uvicorn_through_the_json_root_handler():
    configure_logging("info")

    [handler] = logging.getLogger().handlers
    assert isinstance(handler.formatter, JsonFormatter)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        assert logging.getLogger(name).handlers == []
        assert logging.getLogger(name).propagate is True
