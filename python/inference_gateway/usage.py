import json
from dataclasses import dataclass, field

# Bytes of a non-streamed reply kept to read its usage from. A model reply is far smaller.
MAX_BODY = 8 * 1024 * 1024


def estimate_tokens(chars: int) -> int:
    """About four characters to a token, for the calls whose usage the upstream did not report."""
    return max(1, chars // 4) if chars else 0


@dataclass
class UsageReader:
    """Reads token usage out of a model reply, plain or streamed, as the bytes pass through.

    A streamed reply reports the input tokens in `message_start` and the output tokens in the last
    `message_delta`, because the closing `message_stop` carries no usage.
    """

    streamed: bool
    input_tokens: int | None = None
    output_tokens: int | None = None
    text_chars: int = 0
    _buf: bytearray = field(default_factory=bytearray)

    def feed(self, chunk: bytes) -> None:
        if len(self._buf) < MAX_BODY:
            self._buf += chunk
        if self.streamed:
            self._drain_events()

    def finish(self) -> None:
        if not self.streamed:
            self._read_message(self._buf)
        else:
            self._drain_events(final=True)

    def _drain_events(self, final: bool = False) -> None:
        while True:
            end = self._buf.find(b"\n")
            if end < 0:
                if not final or not self._buf:
                    return
                end = len(self._buf)
            line = bytes(self._buf[:end]).strip()
            del self._buf[: end + 1]
            if line.startswith(b"data:"):
                self._event(line[5:].strip())

    def _event(self, raw: bytes) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        kind = event.get("type")
        if kind == "message_start":
            usage = (event.get("message") or {}).get("usage") or {}
            if isinstance(usage.get("input_tokens"), int):
                self.input_tokens = usage["input_tokens"]
            if isinstance(usage.get("output_tokens"), int) and self.output_tokens is None:
                self.output_tokens = usage["output_tokens"]
        elif kind == "message_delta":
            usage = event.get("usage") or {}
            if isinstance(usage.get("output_tokens"), int):
                self.output_tokens = usage["output_tokens"]
            if isinstance(usage.get("input_tokens"), int) and self.input_tokens is None:
                self.input_tokens = usage["input_tokens"]
        elif kind == "content_block_delta":
            delta = event.get("delta") or {}
            self.text_chars += (
                len(delta.get("text") or "")
                + len(delta.get("thinking") or "")
                + len(delta.get("partial_json") or "")
            )

    def _read_message(self, raw: bytes | bytearray) -> None:
        try:
            message = json.loads(bytes(raw))
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        usage = message.get("usage") or {}
        if isinstance(usage.get("input_tokens"), int):
            self.input_tokens = usage["input_tokens"]
        if isinstance(usage.get("output_tokens"), int):
            self.output_tokens = usage["output_tokens"]
        for block in message.get("content") or []:
            if isinstance(block, dict):
                self.text_chars += len(block.get("text") or "") + len(block.get("thinking") or "")

    def tokens(self, request_chars: int, complete: bool) -> tuple[int, int, bool]:
        """`(input, output, estimated)`. A figure the upstream gave is used as it is, the rest is estimated from text length."""
        estimated = False
        input_tokens = self.input_tokens
        if input_tokens is None:
            input_tokens, estimated = estimate_tokens(request_chars), True
        output_tokens = self.output_tokens
        if output_tokens is None or not complete:
            # A reply cut short has only the output of its first events, so the text seen is the better figure.
            guess = estimate_tokens(self.text_chars)
            if output_tokens is None or guess > output_tokens:
                output_tokens = guess
            estimated = True
        return input_tokens, output_tokens, estimated
