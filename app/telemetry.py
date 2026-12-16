"""OpenTelemetry providers configured by the standard OTEL_* variables; without an endpoint nothing is exported."""

import os
from dataclasses import dataclass

import httpx
from fastapi import FastAPI
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import ConsoleMetricExporter, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Span, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

OTLP_PROTOCOL = "http/protobuf"
SPAN_EXPORTERS = {"otlp": OTLPSpanExporter, "console": ConsoleSpanExporter}
METRIC_EXPORTERS = {"otlp": OTLPMetricExporter, "console": ConsoleMetricExporter}


def exporter_name(signal: str) -> str:
    """Exporter of a signal: OTEL_<SIGNAL>_EXPORTER, else otlp when an OTLP endpoint is set, else none."""
    explicit = os.getenv(f"OTEL_{signal.upper()}_EXPORTER", "").strip().lower()
    if explicit:
        return explicit
    endpoints = ("OTEL_EXPORTER_OTLP_ENDPOINT", f"OTEL_EXPORTER_OTLP_{signal.upper()}_ENDPOINT")
    return "otlp" if any(os.getenv(name) for name in endpoints) else "none"


def _build_exporter(signal: str, factories: dict):
    name = exporter_name(signal)
    if name == "none":
        return None
    if name not in factories:
        raise ValueError(f"OTEL_{signal.upper()}_EXPORTER={name!r} is not supported; use otlp, console or none")
    if name == "otlp":
        _require_http_protobuf(signal)
    return factories[name]()


def _require_http_protobuf(signal: str) -> None:
    protocol = (
        os.getenv(f"OTEL_EXPORTER_OTLP_{signal.upper()}_PROTOCOL")
        or os.getenv("OTEL_EXPORTER_OTLP_PROTOCOL")
        or OTLP_PROTOCOL
    )
    if protocol != OTLP_PROTOCOL:
        raise ValueError(f"OTLP protocol {protocol!r} is not supported for {signal}; use {OTLP_PROTOCOL}")


def _name_span_by_raw_path(span: Span, scope: dict) -> None:
    if span is not None and span.is_recording():
        span.update_name(f"{scope.get('method', 'HTTP')} {scope.get('path', '')}")


@dataclass(frozen=True)
class Telemetry:
    tracer_provider: TracerProvider
    meter_provider: MeterProvider

    @classmethod
    def from_env(cls, service_version: str) -> "Telemetry":
        resource = Resource.create({"service.version": service_version})
        tracer_provider = TracerProvider(resource=resource)
        span_exporter = _build_exporter("traces", SPAN_EXPORTERS)
        if span_exporter is not None:
            tracer_provider.add_span_processor(BatchSpanProcessor(span_exporter))
        metric_exporter = _build_exporter("metrics", METRIC_EXPORTERS)
        readers = [PeriodicExportingMetricReader(metric_exporter)] if metric_exporter is not None else []
        return cls(tracer_provider, MeterProvider(resource=resource, metric_readers=readers))

    def instrument_app(self, app: FastAPI, raw_path_span_names: bool) -> None:
        """Server spans are named by route template, or by the raw path when raw_path_span_names is on."""
        FastAPIInstrumentor.instrument_app(
            app,
            tracer_provider=self.tracer_provider,
            meter_provider=self.meter_provider,
            exclude_spans=["receive", "send"],
            server_request_hook=_name_span_by_raw_path if raw_path_span_names else None,
        )

    def instrument_client(self, client: httpx.AsyncClient) -> None:
        HTTPXClientInstrumentor.instrument_client(
            client, tracer_provider=self.tracer_provider, meter_provider=self.meter_provider
        )

    def shutdown(self) -> None:
        self.tracer_provider.shutdown()
        self.meter_provider.shutdown()
