import os

import pytest
from fastapi.testclient import TestClient

from app.config.settings import Settings
from app.main import create_app
from app.telemetry import Telemetry, exporter_name


@pytest.fixture(autouse=True)
def clean_otel_env(monkeypatch):
    for name in [key for key in os.environ if key.startswith("OTEL_")]:
        monkeypatch.delenv(name)


def test_without_otel_variables_nothing_is_exported_and_the_app_starts():
    assert exporter_name("traces") == "none"
    assert exporter_name("metrics") == "none"

    with TestClient(create_app(Settings())) as client:
        assert client.get("/health").status_code == 200


def test_an_otlp_endpoint_turns_on_the_otlp_exporters(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")

    assert exporter_name("traces") == "otlp"
    assert exporter_name("metrics") == "otlp"


def test_an_explicit_exporter_wins_over_the_endpoint(monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.setenv("OTEL_TRACES_EXPORTER", "console")
    monkeypatch.setenv("OTEL_METRICS_EXPORTER", "none")

    assert exporter_name("traces") == "console"
    assert exporter_name("metrics") == "none"


def test_service_name_comes_from_otel_service_name(monkeypatch):
    monkeypatch.setenv("OTEL_SERVICE_NAME", "argo-app")

    telemetry = Telemetry.from_env("1.2.3")

    attributes = telemetry.tracer_provider.resource.attributes
    assert attributes["service.name"] == "argo-app"
    assert attributes["service.version"] == "1.2.3"
    telemetry.shutdown()


@pytest.mark.parametrize(
    ("variable", "value"),
    [("OTEL_EXPORTER_OTLP_PROTOCOL", "grpc"), ("OTEL_TRACES_EXPORTER", "zipkin")],
)
def test_unsupported_configuration_fails_at_startup(monkeypatch, variable, value):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValueError):
        Telemetry.from_env("dev")
