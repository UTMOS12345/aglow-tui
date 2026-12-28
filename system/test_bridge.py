#!/usr/bin/env python3
"""Aglow's tools for Claude Code: a real relay process that speaks MCP, without Claude."""

import io
import socket
from unittest import mock
import json
import os
import stat
import subprocess
import unittest
from pathlib import Path

import bridge
import claude

TOOLS = [{"name": "look", "description": "see", "parameters": {"type": "object", "properties": {"what": {"type": "string"}}}}]


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def call(self, name, args):
        self.calls.append((name, args))
        if args.get("what") == "bad":
            raise ValueError("no such view")
        return f"you see {args.get('what')} · ü"

    def test_mcp_round_trip(self):
        with bridge.Bridge(TOOLS, self.call) as b:
            server = json.loads(b.config())["mcpServers"]["aglow"]
            msgs = [{"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"},
                    {"id": 3, "method": "tools/call", "params": {"name": "look", "arguments": {"what": "today"}}},
                    {"id": 4, "method": "tools/call", "params": {"name": "look", "arguments": {"what": "bad"}}},
                    {"id": 5, "method": "tools/call", "params": {"name": "rm", "arguments": {}}}, {"id": 6, "method": "resources/list"}, {"id": 7, "method": "ping"}]
            r = subprocess.run([server["command"], *server["args"]], input="not json\n" + "".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in msgs),
                               capture_output=True, text=True, timeout=20, encoding="utf-8")
        out = {m["id"]: m for m in map(json.loads, r.stdout.splitlines())}
        self.assertEqual(sorted(out), [1, 2, 3, 4, 5, 6, 7], r.stderr)
        self.assertEqual(out[1]["result"]["capabilities"], {"tools": {}})
        self.assertEqual(out[2]["result"]["tools"][0]["inputSchema"], TOOLS[0]["parameters"])
        self.assertEqual(out[3]["result"], {"content": [{"type": "text", "text": "you see today · ü"}], "isError": False})
        self.assertTrue(out[4]["result"]["isError"])
        self.assertIn("no such view", out[4]["result"]["content"][0]["text"])
        self.assertTrue(out[5]["result"]["isError"])
        self.assertIn("error", out[6])
        self.assertEqual([n for n, _ in self.calls], ["look", "look"])

    def test_only_this_user_and_only_for_one_turn(self):
        with bridge.Bridge(TOOLS, self.call) as b:
            if bridge.UNIX:
                self.assertEqual(stat.S_IMODE(os.stat(b.dir).st_mode), 0o700)
                self.assertEqual(stat.S_IMODE(os.stat(b.path).st_mode), 0o600)
        self.assertFalse(Path(b.dir).exists())

    def test_with_a_port_only_who_knows_the_key_gets_in(self):
        """Windows: there every program of this computer could knock."""
        with mock.patch.object(bridge, "UNIX", False), bridge.Bridge(TOOLS, self.call) as b:
            port, key = Path(b.path).read_text(encoding="utf-8").split()
            self.assertEqual(b.server.getsockname()[0], "127.0.0.1")
            for said in ("wrong", "", key[:-1]):
                with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as c:
                    c.sendall(f'{said}\n{{"tool": "look"}}\n'.encode())
                    self.assertEqual(c.recv(100), b"")
            self.assertEqual(self.calls, [])
            out = io.StringIO()
            bridge.relay(b.path, ['{"id": 1, "method": "tools/list"}'], out)
            self.assertIn("look", out.getvalue())
        self.assertFalse(Path(b.dir).exists())

    def test_claude_gets_only_this_server(self):
        cmd = claude.command("t", "/tmp", "ask", mcp='{"mcpServers": {}}', extra="use look {now}")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertIn("mcp__aglow", cmd)
        self.assertTrue(any(x.endswith("use look {now}") for x in cmd))
        self.assertNotIn("Edit", cmd)
        self.assertNotIn("--mcp-config", claude.command("t", "/tmp", "ask"))


if __name__ == "__main__":
    unittest.main()
