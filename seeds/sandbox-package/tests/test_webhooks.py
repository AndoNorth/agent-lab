import json

from acme.webhooks import Endpoint, build_request


def test_the_body_is_compact_sorted_json():
    request = build_request(Endpoint("https://example.com/hook"), {"b": 1, "a": 2})

    assert request.body == b'{"a":2,"b":1}'
    assert json.loads(request.body) == {"a": 2, "b": 1}


def test_the_request_goes_to_the_endpoint_as_json():
    request = build_request(Endpoint("https://example.com/hook"), {})

    assert request.url == "https://example.com/hook"
    assert request.headers["Content-Type"] == "application/json"
