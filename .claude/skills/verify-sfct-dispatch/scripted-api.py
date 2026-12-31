"""A scripted Anthropic Messages API that bash-sandbox.sh starts on the stand-in, so a real claude runs a session with no
account. A session's first turn gets one Bash call, the test command its prompt names (`Run the tests with `...``, or the
first of the commands it lists as `- `...``), its
second one Write of a new file under work/project, and every later turn ends the session. A prompt that names no test
command gets a reply saying so, and no call.
Usage: python3 scripted-api.py <port>, on 127.0.0.1. It serves one session and is restarted for the next."""

import json
import re
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# The prompt names one test command, or lists the target's verify commands, and the session runs the first.
TEST_COMMAND = re.compile(r"Run the tests with `([^`]+)`|^- `([^`]+)`$", re.M)
# Write takes an absolute path, and the session's folder is named only in claude's own system prompt.
WORKING_DIRECTORY = re.compile(r"[Ww]orking directory: (\S+)")
WRITTEN = "work/project/written-after-the-tests.txt"
USAGE = {
    "input_tokens": 10,
    "output_tokens": 5,
    "cache_read_input_tokens": 0,
    "cache_creation_input_tokens": 0,
}
# claude also sends requests with no tools, such as a title for the session. Only those with Bash get the calls.
calls = 0


def text_of(body: dict) -> str:
    """The system prompt and the messages' text, as claude sent them."""
    parts = body.get("system") or ""
    text = parts if isinstance(parts, str) else "\n".join(p.get("text", "") for p in parts)
    for message in body.get("messages") or []:
        content = message.get("content")
        if isinstance(content, str):
            text += "\n" + content
        else:
            text += "\n" + "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
    return text


def tool_use(name: str, call: dict) -> tuple[list[dict], str]:
    return [
        {
            "type": "tool_use",
            "id": "toolu_" + uuid.uuid4().hex[:12],
            "name": name,
            "input": call,
        }
    ], "tool_use"


def turn(body: dict) -> tuple[list[dict], str]:
    """The content blocks and stop reason of the reply to one request."""
    global calls
    if calls == 2 or not any(t.get("name") == "Bash" for t in body.get("tools") or []):
        return [{"type": "text", "text": "Done."}], "end_turn"
    text = text_of(body)
    if calls == 1:
        calls = 2
        folder = WORKING_DIRECTORY.search(text)
        path = f"{folder.group(1) if folder else '/nowhere'}/{WRITTEN}"
        return tool_use("Write", {"file_path": path, "content": "written after the tests ran\n"})
    found = TEST_COMMAND.search(text)
    if not found:
        return [{"type": "text", "text": "The prompt names no test command."}], "end_turn"
    calls = 1
    return tool_use("Bash", {"command": found.group(1) or found.group(2), "description": "Run the tests"})


def events(body: dict, blocks: list[dict], stop: str):
    message = {
        "id": "msg_" + uuid.uuid4().hex[:12],
        "type": "message",
        "role": "assistant",
        "model": body.get("model", ""),
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": USAGE,
    }
    yield "message_start", {"type": "message_start", "message": message}
    for i, block in enumerate(blocks):
        if block["type"] == "text":
            start, delta = (
                {**block, "text": ""},
                {"type": "text_delta", "text": block["text"]},
            )
        else:
            start = {**block, "input": {}}
            delta = {
                "type": "input_json_delta",
                "partial_json": json.dumps(block["input"]),
            }
        yield (
            "content_block_start",
            {"type": "content_block_start", "index": i, "content_block": start},
        )
        yield (
            "content_block_delta",
            {"type": "content_block_delta", "index": i, "delta": delta},
        )
        yield "content_block_stop", {"type": "content_block_stop", "index": i}
    yield (
        "message_delta",
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop, "stop_sequence": None},
            "usage": {"output_tokens": 5},
        },
    )
    yield "message_stop", {"type": "message_stop"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply_json(self, data: dict) -> None:
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())

    def do_GET(self):
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if not self.path.split("?")[0].endswith("/v1/messages"):
            self.reply_json({"input_tokens": 10})
            return
        blocks, stop = turn(body)
        if not body.get("stream"):
            self.reply_json(
                {
                    "id": "msg_" + uuid.uuid4().hex[:12],
                    "type": "message",
                    "role": "assistant",
                    "model": body.get("model", ""),
                    "content": blocks,
                    "stop_reason": stop,
                    "stop_sequence": None,
                    "usage": USAGE,
                }
            )
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.end_headers()
        for name, data in events(body, blocks, stop):
            self.wfile.write(f"event: {name}\ndata: {json.dumps(data)}\n\n".encode())
            self.wfile.flush()


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
