#!/usr/bin/env python3
"""Minimal pass-through proxy for the harness feasibility spike (stdlib only).

Stands in for the future inference gateway so the spike can measure what the
gateway will rely on:

- usage as Ollama reports it (message_start input tokens, last message_delta
  output tokens), one JSON line per model call in --log
- a `/run/<run_id>` path prefix is stripped before forwarding (proof 7)
- request headers that start with `x-` are logged (proof 7: can a header be set)
- a client disconnect aborts the upstream request, even while waiting for the
  first byte (proof 6)
- an idle timeout (--idle-timeout) aborts a call that gets no bytes (proof 6)
- fault injection from a control file (--control), re-read on every request:
  {"mode": "pass" | "status" | "stall", "status": 429, "retry_after": 5, "body": "..."}
  (proof 7: 429 and terminal 4xx behaviour of the client)
"""
import argparse
import http.client
import json
import select
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authorization", "proxy-authenticate", "host", "content-length"}


class Cfg:
    upstream = ("127.0.0.1", 11434)
    log = None
    control = None
    idle = 300.0
    dump_dir = None
    lock = threading.Lock()
    seq = 0
    dumped = set()


def log(rec):
    with Cfg.lock:
        with open(Cfg.log, "a") as f:
            f.write(json.dumps(rec) + "\n")


def control():
    if not Cfg.control:
        return {"mode": "pass"}
    try:
        with open(Cfg.control) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"mode": "pass"}


def client_gone(sock):
    """True once the client closed its side (EOF is readable and returns b'')."""
    try:
        r, _, _ = select.select([sock], [], [], 0)
        return bool(r) and sock.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_any(self):
        with Cfg.lock:
            Cfg.seq += 1
            n = Cfg.seq
        t0 = time.time()
        path = self.path
        run_id = None
        if path.startswith("/run/"):
            parts = path.split("/", 3)  # ['', 'run', <id>, <rest>]
            run_id = parts[2]
            path = "/" + (parts[3] if len(parts) > 3 else "")
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            body = b""
            while True:
                size = int(self.rfile.readline().split(b";")[0] or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    break
                body += self.rfile.read(size)
                self.rfile.readline()
        else:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
        rec = {"n": n, "ts": t0, "method": self.command, "path": self.path, "fwd_path": path, "run_id": run_id,
               "x_headers": {k.lower(): v for k, v in self.headers.items() if k.lower().startswith("x-")},
               "auth_headers": [k.lower() for k in self.headers if k.lower() in ("authorization", "x-api-key")],
               "req_bytes": len(body)}
        stream = False
        if body:
            try:
                j = json.loads(body)
                stream = bool(j.get("stream"))
                rec.update(model=j.get("model"), stream=stream, max_tokens=j.get("max_tokens"),
                           n_tools=len(j.get("tools") or []), n_messages=len(j.get("messages") or []),
                           system_chars=len(json.dumps(j.get("system") or "")), tools_chars=len(json.dumps(j.get("tools") or [])))
                if Cfg.dump_dir and "tools" in j and (run_id, len(j["messages"])) not in Cfg.dumped:
                    Cfg.dumped.add((run_id, len(j["messages"])))
                    with open(f"{Cfg.dump_dir}/{run_id}-m{len(j['messages'])}.json", "wb") as f:
                        f.write(body)
            except ValueError:
                pass
        ctl = control()
        rec["fault"] = ctl.get("mode", "pass")
        if ctl.get("mode") == "status":
            self.fault_status(ctl, rec, t0)
            return
        if ctl.get("mode") == "stall":
            self.stall(rec, t0)
            return
        self.relay(path, body, rec, t0, stream)

    def fault_status(self, ctl, rec, t0):
        status = int(ctl.get("status", 429))
        payload = json.dumps({"type": "error", "error": {"type": ctl.get("error_type", "rate_limit_error"),
                                                           "message": ctl.get("body", "injected by spike proxy")}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        if ctl.get("retry_after") is not None:
            self.send_header("retry-after", str(ctl["retry_after"]))
        self.end_headers()
        self.wfile.write(payload)
        rec.update(status=status, dur=round(time.time() - t0, 3))
        log(rec)

    def stall(self, rec, t0):
        """Hold the call with no bytes until the client leaves or the idle timeout fires."""
        while time.time() - t0 < Cfg.idle:
            if client_gone(self.connection):
                rec.update(status=None, client_disconnect=True, dur=round(time.time() - t0, 3))
                log(rec)
                self.close_connection = True
                return
            time.sleep(0.2)
        self.send_error_json(504, "idle timeout (stall fault)", rec, t0, idle_timeout=True)

    def send_error_json(self, status, msg, rec, t0, **extra):
        payload = json.dumps({"type": "error", "error": {"type": "api_error", "message": msg}}).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            pass
        rec.update(status=status, dur=round(time.time() - t0, 3), **extra)
        log(rec)

    def relay(self, path, body, rec, t0, stream):
        up = http.client.HTTPConnection(*Cfg.upstream, timeout=1.0)
        fwd = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        usage = {"input": None, "output": None}
        sse_dump = open(f"{Cfg.dump_dir}/{rec['run_id'] or 'none'}-{rec['n']}.sse", "wb") if Cfg.dump_dir and stream else None
        sent = 0
        first = None
        try:
            up.connect()
            up.request(self.command, path, body=body or None, headers=fwd)
            # Wait for response headers in 1 s slices so a client hangup or an idle upstream is noticed.
            resp = None
            last = time.time()
            while resp is None:
                if client_gone(self.connection):
                    rec.update(client_disconnect=True, phase="waiting_first_byte")
                    raise ConnectionAbortedError
                try:
                    resp = up.getresponse()
                except (socket.timeout, TimeoutError):
                    if time.time() - last > Cfg.idle:
                        self.send_error_json(504, "upstream idle timeout", rec, t0, idle_timeout=True)
                        return
            up.sock.settimeout(1.0)
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in HOP:
                    self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            buf = b""
            last = time.time()
            while True:
                try:
                    chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.read(4096)
                except (socket.timeout, TimeoutError):
                    if client_gone(self.connection):
                        rec.update(client_disconnect=True, phase="streaming")
                        raise ConnectionAbortedError
                    if time.time() - last > Cfg.idle:
                        rec.update(idle_timeout=True)
                        break
                    continue
                if not chunk:
                    break
                last = time.time()
                first = first or time.time() - t0
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except OSError:
                    rec.update(client_disconnect=True, phase="streaming")
                    raise ConnectionAbortedError
                sent += len(chunk)
                if sse_dump:
                    sse_dump.write(chunk)
                    sse_dump.flush()
                buf += chunk
                if stream:
                    *lines, buf = buf.split(b"\n")
                    for ln in lines:
                        self.parse_sse(ln, usage)
            if not stream and buf:
                try:
                    u = json.loads(buf).get("usage") or {}
                    usage.update(input=u.get("input_tokens", u.get("prompt_tokens")), output=u.get("output_tokens", u.get("completion_tokens")))
                except ValueError:
                    pass
            rec.update(status=resp.status)
        except ConnectionAbortedError:
            pass  # closing `up` below aborts the Ollama request
        except OSError as e:
            rec.update(error=repr(e))
        finally:
            up.close()
            if sse_dump:
                sse_dump.close()
            rec.update(dur=round(time.time() - t0, 3), first_byte=None if first is None else round(first, 3),
                       resp_bytes=sent, in_tokens=usage["input"], out_tokens=usage["output"])
            log(rec)

    @staticmethod
    def parse_sse(line, usage):
        if not line.startswith(b"data:"):
            return
        try:
            d = json.loads(line[5:])
        except ValueError:
            return
        t = d.get("type")
        u = d.get("usage") or (d.get("response") or {}).get("usage") or {}
        if "prompt_tokens" in u:  # OpenAI chat completions, final chunk
            usage.update(input=u["prompt_tokens"], output=u.get("completion_tokens"))
        if t == "response.completed" and "input_tokens" in u:  # OpenAI Responses
            usage.update(input=u["input_tokens"], output=u.get("output_tokens"))
        if t == "message_start":
            usage["input"] = (d.get("message", {}).get("usage") or {}).get("input_tokens")
        elif t == "message_delta":
            u = d.get("usage") or {}
            usage["output"] = u.get("output_tokens", usage["output"])
            if u.get("input_tokens") is not None:
                usage["input"] = u["input_tokens"]

    do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = do_any


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=11500)
    ap.add_argument("--upstream", default="http://127.0.0.1:11434")
    ap.add_argument("--log", required=True)
    ap.add_argument("--control")
    ap.add_argument("--idle-timeout", type=float, default=300.0)
    ap.add_argument("--dump-dir")
    a = ap.parse_args()
    u = urlparse(a.upstream)
    Cfg.upstream, Cfg.log, Cfg.control, Cfg.idle, Cfg.dump_dir = (u.hostname, u.port or 80), a.log, a.control, a.idle_timeout, a.dump_dir
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)
    srv.daemon_threads = True
    print(f"proxy :{a.port} -> {a.upstream}, log {a.log}", file=sys.stderr, flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
