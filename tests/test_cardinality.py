from opentelemetry.trace import SpanKind

ITEM_IDS = (5001, 5002, 5003)


def request_items(make_client, high_cardinality: bool) -> None:
    with make_client(high_cardinality=high_cardinality) as client:
        for item_id in ITEM_IDS:
            client.get(f"/items/{item_id}")


def item_series(recorder) -> list[dict]:
    return [
        dict(point.attributes)
        for point in recorder.metric_points("app.item.requests")
        if point.attributes["http.route"] == "/items/{item_id}"
    ]


def test_flag_off_keeps_one_series_per_route(make_client, recorder):
    request_items(make_client, high_cardinality=False)

    [series] = item_series(recorder)
    assert series == {"http.request.method": "GET", "http.route": "/items/{item_id}"}
    names = {span.name for span in recorder.spans_of_kind(SpanKind.SERVER)}
    assert names == {"GET /items/{item_id}"}


def test_flag_on_adds_the_raw_path_one_series_per_item(make_client, recorder):
    request_items(make_client, high_cardinality=True)

    paths = sorted(series["url.path"] for series in item_series(recorder))
    assert paths == [f"/items/{item_id}" for item_id in ITEM_IDS]
    names = {span.name for span in recorder.spans_of_kind(SpanKind.SERVER)}
    assert names == {f"GET /items/{item_id}" for item_id in ITEM_IDS}
