"""Outbound webhook delivery."""

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Endpoint:
    url: str


@dataclass(frozen=True)
class Request:
    url: str
    headers: dict[str, str]
    body: bytes


def build_request(endpoint: Endpoint, payload: dict) -> Request:
    """Builds the HTTP request that delivers `payload` to `endpoint`."""
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return Request(endpoint.url, {"Content-Type": "application/json"}, body)
