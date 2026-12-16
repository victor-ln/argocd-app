import httpx
from opentelemetry.trace import SpanKind, StatusCode


def test_enrich_calls_podinfo_in_the_same_trace(make_client, create_item, recorder, podinfo):
    with make_client() as client:
        item_id = create_item(client, "enriquecer")
        response = client.get(f"/items/{item_id}/enrich")

    assert response.status_code == 200
    assert response.json() == {
        "id": item_id,
        "name": "enriquecer",
        "description": None,
        "podinfo": {"hostname": "podinfo-test", "version": "7.0.0"},
    }
    [server] = [s for s in recorder.spans_of_kind(SpanKind.SERVER) if s.name == "GET /items/{item_id}/enrich"]
    [client_span] = recorder.spans_of_kind(SpanKind.CLIENT)
    assert client_span.context.trace_id == server.context.trace_id
    assert client_span.parent.span_id == server.context.span_id
    _, trace_id, parent_id, _ = podinfo.requests[0].headers["traceparent"].split("-")
    assert int(trace_id, 16) == server.context.trace_id
    assert int(parent_id, 16) == client_span.context.span_id


def test_upstream_status_error_becomes_bad_gateway(make_client, create_item, recorder, podinfo):
    with make_client() as client:
        item_id = create_item(client)
        response = client.get(f"/items/{item_id}/enrich", params={"upstream_status": 500})

    assert response.status_code == 502
    assert response.json() == {"detail": "podinfo respondeu 500 em /status/500"}
    assert podinfo.paths == ["/status/500"]
    [server] = [s for s in recorder.spans_of_kind(SpanKind.SERVER) if s.name.endswith("/enrich")]
    [client_span] = recorder.spans_of_kind(SpanKind.CLIENT)
    assert server.status.status_code is StatusCode.ERROR
    assert client_span.status.status_code is StatusCode.ERROR


def test_upstream_delay_and_status_call_podinfo_before_the_lookup(make_client, create_item, podinfo):
    with make_client() as client:
        item_id = create_item(client)
        response = client.get(
            f"/items/{item_id}/enrich", params={"upstream_delay_seconds": 2, "upstream_status": 200}
        )

    assert response.status_code == 200
    assert podinfo.paths == ["/delay/2", "/status/200", "/"]


def test_podinfo_timeout_becomes_gateway_timeout(make_client, create_item):
    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with make_client(transport=httpx.MockTransport(slow)) as client:
        item_id = create_item(client)
        response = client.get(f"/items/{item_id}/enrich", params={"upstream_delay_seconds": 10})

    assert response.status_code == 504


def test_unreachable_podinfo_becomes_bad_gateway(make_client, create_item):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with make_client(transport=httpx.MockTransport(refuse)) as client:
        item_id = create_item(client)
        response = client.get(f"/items/{item_id}/enrich")

    assert response.status_code == 502


def test_enrich_without_podinfo_url_answers_without_calling_it(make_client, create_item, podinfo):
    with make_client(podinfo_url=None) as client:
        item_id = create_item(client)
        response = client.get(f"/items/{item_id}/enrich", params={"upstream_status": 500})

    assert response.status_code == 200
    assert response.json()["podinfo"] is None
    assert podinfo.requests == []


def test_enrich_unknown_item_is_not_found_without_calling_podinfo(make_client, podinfo):
    with make_client() as client:
        response = client.get("/items/987654/enrich")

    assert response.status_code == 404
    assert podinfo.requests == []


def test_out_of_range_fault_parameters_are_rejected(make_client, create_item, podinfo):
    with make_client() as client:
        item_id = create_item(client)
        statuses = [
            client.get(f"/items/{item_id}/enrich", params={"upstream_status": 700}).status_code,
            client.get(f"/items/{item_id}/enrich", params={"upstream_delay_seconds": 11}).status_code,
        ]

    assert statuses == [422, 422]
    assert podinfo.requests == []
