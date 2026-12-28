#!/usr/bin/env python3
"""The same controls for Claude Code: `claude -p` gets Aglow's tools over MCP.

    dashboard (Assistant)  <-- socket, only this user -->  bridge.py relay  <-- MCP over stdio -->  claude -p

The relay can do nothing by itself. Every call goes back into the chat, where the same rules, y/n questions and undo
journal apply as for Qwen. The socket lives only as long as one Claude turn.
"""

import hmac
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine  # noqa: E402

UNIX = hasattr(socket, "AF_UNIX")    # Windows: a port on this computer and a key
NAME = "aglow"                    # Claude sees the tools as mcp__aglow__recall, …


class Bridge:
    """with Bridge(tools, call) as b: run claude with b.config()

    tools: [{"name", "description", "parameters"}] · call(name, args) -> text (may wait for his y/n)"""

    def __init__(self, tools, call):
        self.tools, self.call = tools, call
        self.dir = tempfile.mkdtemp(prefix="aglow-bridge-")       # mode 700
        self.path, self.key = str(Path(self.dir) / "socket"), ""
        if UNIX:
            self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.server.bind(self.path)
            os.chmod(self.path, 0o600)
        else:                                    # a port is open to every program here: it must know the key, and the file is in his own folder
            self.server, self.key = socket.create_server(("127.0.0.1", 0)), secrets.token_hex(32)
            Path(self.path).write_text(f"{self.server.getsockname()[1]} {self.key}", encoding="utf-8")
        self.server.listen(4)
        self.open = True

    def __enter__(self):
        threading.Thread(target=self._accept, daemon=True).start()
        return self

    def __exit__(self, *_):
        self.open = False
        self.server.close()
        Path(self.path).unlink(missing_ok=True)
        os.rmdir(self.dir)

    def config(self):
        return json.dumps({"mcpServers": {NAME: {"command": sys.executable, "args": [*machine.python(Path(__file__).resolve(), "relay", self.path)[1:]]}}})

    def _accept(self):
        while self.open:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn, conn.makefile("rw", encoding="utf-8", newline="\n") as f:
            if self.key and not hmac.compare_digest(f.readline(200).strip().encode(), self.key.encode()):
                return
            for line in f:
                try:
                    req = json.loads(line)
                    if req.get("list"):
                        out = {"tools": [{"name": t["name"], "description": t["description"], "inputSchema": t["parameters"]} for t in self.tools]}
                    elif req.get("tool") in {t["name"] for t in self.tools}:
                        out = {"text": self.call(req["tool"], req.get("args") or {})}
                    else:
                        out = {"text": f"ERROR: no tool {req.get('tool')}"}
                except Exception as e:                        # the model reads the error; the chat goes on
                    out = {"text": f"ERROR: {e}"}
                try:
                    f.write(json.dumps(out) + "\n")
                    f.flush()
                except OSError:
                    return


def relay(path, lines=sys.stdin, out=sys.stdout):
    """MCP (JSON-RPC over stdio) on one side, the socket on the other."""
    if not Path(path).is_file():                 # a real socket is no normal file
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        conn.connect(path)
        f = conn.makefile("rw", encoding="utf-8", newline="\n")
    else:
        port, key = Path(path).read_text(encoding="utf-8").split()
        conn = socket.create_connection(("127.0.0.1", int(port)))
        f = conn.makefile("rw", encoding="utf-8", newline="\n")
        f.write(key + "\n")

    def ask(req):
        f.write(json.dumps(req) + "\n")
        f.flush()
        answer = f.readline()
        if not answer:
            raise OSError("Aglow closed the connection")
        return json.loads(answer)

    def send(mid, **body):
        out.write(json.dumps({"jsonrpc": "2.0", "id": mid, **body}) + "\n")
        out.flush()
    for line in lines:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            continue
        if method == "initialize":
            send(mid, result={"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {}},
                              "serverInfo": {"name": NAME, "version": "1"}})
        elif method == "ping":
            send(mid, result={})
        elif method == "tools/list":
            send(mid, result=ask({"list": True}))
        elif method == "tools/call":
            try:
                text = ask({"tool": params.get("name"), "args": params.get("arguments") or {}})["text"]
            except (OSError, ValueError, KeyError) as e:
                text = f"ERROR: {e}"
            send(mid, result={"content": [{"type": "text", "text": text}], "isError": text.startswith("ERROR")})
        else:
            send(mid, error={"code": -32601, "message": f"method not found: {method}"})


if __name__ == "__main__":
    if sys.argv[1:2] == ["relay"]:
        relay(sys.argv[2])
