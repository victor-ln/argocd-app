import logging
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx
import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind

from app.config.settings import Settings
from app.main import create_app
from app.telemetry import Telemetry

PODINFO_URL = "http://podinfo.test:9898"


@dataclass
class Recorder:
    spans: InMemorySpanExporter = field(default_factory=InMemorySpanExporter)
    metrics: InMemoryMetricReader = field(default_factory=InMemoryMetricReader)

    def telemetry(self) -> Telemetry:
        tracer_provider = TracerProvider()
        tracer_provider.add_span_processor(SimpleSpanProcessor(self.spans))
        return Telemetry(tracer_provider, MeterProvider(metric_readers=[self.metrics]))

    def spans_of_kind(self, kind: SpanKind) -> list[ReadableSpan]:
        return [span for span in self.spans.get_finished_spans() if span.kind is kind]

    def metric_points(self, name: str) -> list:
        data = self.metrics.get_metrics_data()
        return [
            point
            for resource in data.resource_metrics
            for scope in resource.scope_metrics
            for metric in scope.metrics
            if metric.name == name
            for point in metric.data.data_points
        ]


class FakePodinfo:
    """Answers like podinfo: /status/{code} with that code, /delay/{s} at once, / with hostname and version."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.startswith("/status/"):
            code = int(path.removeprefix("/status/"))
            return httpx.Response(code, json={"status": code})
        if path.startswith("/delay/"):
            return httpx.Response(200, json={"delay": int(path.removeprefix("/delay/"))})
        return httpx.Response(200, json={"hostname": "podinfo-test", "version": "7.0.0"})

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


@pytest.fixture(autouse=True)
def restore_logging():
    managed = ["", "uvicorn", "uvicorn.error", "uvicorn.access"]
    saved = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).level, logging.getLogger(name).propagate) for name in managed}
    yield
    for name, (handlers, level, propagate) in saved.items():
        target = logging.getLogger(name)
        target.handlers[:] = handlers
        target.setLevel(level)
        target.propagate = propagate


@pytest.fixture
def recorder() -> Recorder:
    return Recorder()


@pytest.fixture
def podinfo() -> FakePodinfo:
    return FakePodinfo()


@pytest.fixture
def make_client(recorder, podinfo):
    @contextmanager
    def factory(podinfo_url: str | None = PODINFO_URL, high_cardinality: bool = False, transport=None):
        settings = Settings(podinfo_url=podinfo_url, high_cardinality=high_cardinality)
        app = create_app(settings, recorder.telemetry(), transport or httpx.MockTransport(podinfo))
        with TestClient(app) as client:
            yield client

    return factory


@pytest.fixture
def create_item():
    def factory(client: TestClient, name: str = "lab") -> int:
        response = client.post("/items", json={"name": name})
        assert response.status_code == 201
        return response.json()["id"]

    return factory
