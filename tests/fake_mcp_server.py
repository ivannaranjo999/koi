"""Tiny fake MCP servers for tests: a stdio script (argv: ok|hang|bad) and an HTTP fixture."""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOOLS = [{"name": "alpha"}, {"name": "beta"}]


def reply(msg: dict) -> dict | None:
    """JSON-RPC response for one request (None for notifications)."""
    if "id" not in msg:
        return None
    m = msg["method"]
    if m == "initialize":
        res = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1.2"}}
    elif m == "tools/list":
        if msg.get("params", {}).get("cursor") == "p2":
            res = {"tools": TOOLS[1:]}
        else:
            res = {"tools": TOOLS[:1], "nextCursor": "p2"}
    else:
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "nope"}}
    return {"jsonrpc": "2.0", "id": msg["id"], "result": res}


def main(mode: str) -> None:
    for line in sys.stdin:
        if mode == "hang":
            time.sleep(600)
        if mode == "bad":
            print("not json", flush=True)
            print(json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -1, "message": "boom"}}), flush=True)
            continue
        out = reply(json.loads(line))
        if out:
            print(json.dumps(out), flush=True)


class HttpFake:
    def __init__(self, mode: str = "ok"):
        outer = self
        self.mode, self.seen = mode, []

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                outer.seen.append((dict(self.headers), body))
                if outer.mode in ("401", "403"):
                    self.send_response(int(outer.mode)); self.end_headers(); return
                if outer.mode == "hang":
                    time.sleep(5); return
                out = reply(body)
                if out is None:
                    self.send_response(202); self.end_headers(); return
                data = json.dumps(out).encode()
                sse = outer.mode == "sse-body"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
                self.send_header("Mcp-Session-Id", "sess1")
                if sse:
                    data = b"event: message\ndata: " + data + b"\n\n"
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data)

            def do_GET(self):
                self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
                self.wfile.write(b"event: endpoint\ndata: /m\n\n"); self.wfile.flush()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/mcp"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown(); self.httpd.server_close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ok")
