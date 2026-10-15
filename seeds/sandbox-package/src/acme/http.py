from dataclasses import dataclass, field


@dataclass(frozen=True)
class Response:
    """What a request handler answers with."""

    status: int
    body: str
    headers: dict[str, str] = field(default_factory=dict)
