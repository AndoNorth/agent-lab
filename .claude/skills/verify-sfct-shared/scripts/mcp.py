# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""A small MCP client for the isolated copy's two n8n servers, for sessions that do not mount .mcp.json.

usage: mcp.py <instance|community> list
       mcp.py <instance|community> call <tool> ['<json arguments>']

Environment, set by mcp.sh: SFCT_N8N_URL, SFCT_N8N_KEY_FILE, SFCT_N8N_MCP_TOKEN_FILE.
It reads the keys from those files and replaces them with <redacted> in everything it prints.
"""
import json, os, select, subprocess, sys, tempfile, time, urllib.request, urllib.error

PROTOCOL = "2025-03-26"
STDIO_TIMEOUT = 90
secrets = []


def read_secret(var, what):
    path = os.environ.get(var, "")
    try:
        value = open(path).read().strip()
    except OSError:
        value = ""
    if not value:
        sys.exit(f"mcp: no {what} at {path or '(unset)'}: a copy launched before MCP support keeps its owner, so run cleanup.sh --volumes and then launch.sh for a fresh one")
    secrets.append(value)
    return value


def scrub(text):
    for value in secrets:
        text = text.replace(value, "<redacted>")
    return text


def rpc(method, params=None, id_=None):
    msg = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        msg["params"] = params
    if id_ is not None:
        msg["id"] = id_
    return msg


class Http:
    def __init__(self, url, token):
        self.url, self.token, self.session = url, token, None

    def send(self, msg):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "Authorization": f"Bearer {self.token}"}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        req = urllib.request.Request(self.url, json.dumps(msg).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                self.session = resp.headers.get("Mcp-Session-Id", self.session)
                body = resp.read().decode()
                kind = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            sys.exit(scrub(f"mcp: {self.url} answered {e.code}: {e.read().decode()[:300]}"))
        except urllib.error.URLError as e:
            sys.exit(scrub(f"mcp: cannot reach {self.url}: {e.reason}"))
        if "id" not in msg or not body.strip():
            return None
        if "text/event-stream" in kind:
            for line in body.splitlines():
                if line.startswith("data:"):
                    return json.loads(line[5:])
            sys.exit("mcp: the event stream held no message")
        return json.loads(body)

    def close(self):
        pass


class Stdio:
    def __init__(self, env):
        self.buf = b""
        self.err = tempfile.TemporaryFile("w+")
        self.proc = subprocess.Popen(["npx", "-y", "n8n-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.err, text=True, env={**os.environ, **env})

    def send(self, msg):
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        if "id" not in msg:
            return None
        # The first npx run downloads n8n-mcp, so the deadline is generous; without one a dead registry hangs the caller.
        # Raw reads, because select cannot see lines that a buffered reader already holds.
        deadline = time.monotonic() + STDIO_TIMEOUT
        while True:
            while b"\n" not in self.buf:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([self.proc.stdout], [], [], left)[0]:
                    sys.exit(scrub(f"mcp: n8n-mcp did not answer within {STDIO_TIMEOUT}s{self.stderr_tail()}"))
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                if not chunk:
                    sys.exit(scrub(f"mcp: n8n-mcp exited before it answered{self.stderr_tail()}"))
                self.buf += chunk
            line, self.buf = self.buf.split(b"\n", 1)
            try:
                answer = json.loads(line)
            except ValueError:
                continue
            if answer.get("id") == msg["id"]:
                return answer

    def stderr_tail(self):
        self.err.seek(0)
        tail = " | ".join(self.err.read().strip().splitlines()[-3:])
        return f": {tail}" if tail else ""

    def close(self):
        self.proc.terminate()


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("instance", "community") or sys.argv[2] not in ("list", "call"):
        sys.exit(__doc__)
    server, action = sys.argv[1], sys.argv[2]
    base = os.environ["SFCT_N8N_URL"]
    if server == "instance":
        client = Http(f"{base}/mcp-server/http", read_secret("SFCT_N8N_MCP_TOKEN_FILE", "instance MCP token"))
    else:
        key = read_secret("SFCT_N8N_KEY_FILE", "n8n API key")
        # n8n-mcp 2.109.0 refuses localhost in its default strict SSRF mode; moderate allows it.
        client = Stdio({"MCP_MODE": "stdio", "LOG_LEVEL": "error", "WEBHOOK_SECURITY_MODE": "moderate", "N8N_MCP_TELEMETRY_DISABLED": "true",
                        "N8N_API_URL": f"{base}/api/v1", "N8N_API_KEY": key})
    try:
        init = client.send(rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                              "clientInfo": {"name": "sfct-verify", "version": "1"}}, 1))
        if "error" in init:
            sys.exit(scrub(f"mcp: initialize failed: {json.dumps(init['error'])}"))
        client.send(rpc("notifications/initialized"))
        if action == "list":
            tools = client.send(rpc("tools/list", {}, 2))["result"]["tools"]
            print(f"{server}: {len(tools)} tools")
            for tool in tools:
                print(f"  {tool['name']}")
            return
        if len(sys.argv) < 4:
            sys.exit(__doc__)
        args = json.loads(sys.argv[4]) if len(sys.argv) > 4 else {}
        answer = client.send(rpc("tools/call", {"name": sys.argv[3], "arguments": args}, 2))
        if "error" in answer:
            sys.exit(scrub(f"mcp: {sys.argv[3]} failed: {json.dumps(answer['error'])}"))
        result = answer["result"]
        for part in result.get("content", []):
            print(scrub(part.get("text", json.dumps(part))))
        if result.get("isError"):
            sys.exit(f"mcp: {sys.argv[3]} reported an error")
    finally:
        client.close()


main()
