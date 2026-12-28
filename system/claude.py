#!/usr/bin/env python3
"""Hand a task from the Aglow chat to Claude Code (`claude -p`) and stream the answer back.

Modes:
  ask   read-only: Read, Grep, Glob and read-only git commands (answers, plans, reviews)
  agent the chat itself (/model claude): files are only read, but all of Aglow's tools are there, with its rules, y/n and undo
  edit  may also Edit/Write files inside the folder (no shell); the chat makes a git checkpoint first
Both can get Aglow's own tools (recall, look, schedule, note, …) through bridge.py; the chat checks and approves every call.

Every call counts toward his Claude usage limits, so the chat only calls this when he asks
(/claude, /review, /model claude) or approves Qwen's ask_claude suggestion.
"""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine  # noqa: E402
import qwen  # noqa: E402

HOME = Path.home()
READ_TOOLS = ["Read", "Grep", "Glob", "Bash(git diff:*)", "Bash(git status:*)", "Bash(git log:*)",
              "Bash(git show:*)"]
EDIT_TOOLS = READ_TOOLS + ["Edit", "Write", "MultiEdit"]
APPEND = """You were called from the Aglow TUI chat (view 9) by the user.
Use simple English and keep the answer short unless the task needs more. Markdown is rendered.
Privacy, always: never read 06_Private in the vault or any other folder that is denied to you.
For learning questions, mentor: give hints and checks, not full solutions.
Mode: {mode}. {mode_rule}{extra}"""
MODE_RULE = {"ask": "You are read-only: do not try to edit files or run commands other than read-only git.",
             "agent": "You run Aglow for him: do what he asks yourself with the tools mcp__aglow__… (inbox, schedule, work log, notes, cards, everything). They check the rules, "
                      "ask him y/n when it matters, and can be undone. Your own file tools here are only for reading.",
             "edit": "You may edit files in this folder only. No shell. Keep changes small and say what you changed."}


def available():
    """On Windows only the real program: an old npm installation is a .cmd file, and cmd.exe would read signs like & and % in a prompt as commands."""
    found = shutil.which("claude")
    return found is not None and not (machine.WINDOWS and found.lower().endswith((".cmd", ".bat", ".ps1")))


def private_rules():
    """Deny rules for the private folders (// = absolute path), so it is not only a request in the prompt."""
    return [f"{tool}(/{posix(folder)}/**)" for folder in qwen.PRIVATE for tool in ("Read", "Edit")]


def posix(folder):
    """A folder as Claude Code writes it in its rules: C:\\Users\\me is /c/Users/me there."""
    text = str(folder).replace("\\", "/")
    return f"/{text[0].lower()}{text[2:]}" if re.match(r"[A-Za-z]:/", text) else text


def command(prompt, cwd, mode="ask", session=None, model=None, mcp=None, extra=""):
    """mcp: the config text of bridge.Bridge (then no other MCP server is loaded) · extra: more rules for the system prompt"""
    tools = (EDIT_TOOLS if mode == "edit" else READ_TOOLS) + (["mcp__aglow"] if mcp else [])
    cmd = ["claude", "-p", *([] if machine.WINDOWS else [prompt]), "--output-format", "stream-json", "--verbose", "--include-partial-messages",
           "--permission-mode", "acceptEdits" if mode == "edit" else "default",
           "--allowedTools", *tools, "--disallowedTools", "Bash(rm:*)", "WebFetch", *private_rules(),
           "--append-system-prompt", APPEND.format(mode=mode, mode_rule=MODE_RULE[mode], extra="\n\n" + extra if extra else "")]
    if mcp:
        cmd += ["--mcp-config", mcp, "--strict-mcp-config"]
    if session:
        cmd += ["--resume", session]
    if model:
        cmd += ["--model", model]
    return cmd


def parse(line):
    """One stream-json line → list of events: ("delta", text) · ("tool", name, input) ·
    ("result", dict) · ("session", id). Unknown lines give []."""
    try:
        d = json.loads(line)
    except ValueError:
        return []
    t = d.get("type")
    if t == "system" and d.get("subtype") == "init":
        return [("session", d.get("session_id"))]
    if t == "stream_event":
        delta = (d.get("event") or {}).get("delta") or {}
        if delta.get("type") == "text_delta" and delta.get("text"):
            return [("delta", delta["text"])]
        return []
    if t == "assistant":
        return [("tool", b.get("name", "?"), b.get("input") or {})
                for b in (d.get("message") or {}).get("content") or [] if b.get("type") == "tool_use"]
    if t == "result":
        return [("result", {"text": d.get("result") or "", "session": d.get("session_id"),
                            "cost": d.get("total_cost_usd") or 0.0, "turns": d.get("num_turns") or 0,
                            "error": bool(d.get("is_error")), "ms": d.get("duration_ms") or 0})]
    return []


def run(prompt, cwd, mode="ask", session=None, model=None, emit=None, cancelled=lambda: False, timeout=900, mcp=None, extra=""):
    """Run Claude Code and stream events to emit. Returns the result dict
    {text, session, cost, turns, error, ms}; text holds the error message when it fails."""
    if not available():
        return {"text": f"Claude Code (`claude`) is not installed{machine.how_to_get('claude')}.", "error": True, "session": session,
                "cost": 0.0, "turns": 0, "ms": 0}
    env = {**os.environ, "MCP_TOOL_TIMEOUT": str(timeout * 1000)}      # a tool may wait for his y/n
    proc = subprocess.Popen(command(prompt, cwd, mode, session, model, mcp, extra), cwd=str(cwd), stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, stdin=subprocess.PIPE if machine.WINDOWS else subprocess.DEVNULL, text=True, env=env, encoding="utf-8")
    if machine.WINDOWS:                          # a command line there has at most 32,000 characters
        proc.stdin.write(prompt)
        proc.stdin.close()
    result, streamed = None, []
    try:
        for line in proc.stdout:
            if cancelled():
                proc.terminate()
                break
            for e in parse(line):
                if e[0] == "result":
                    result = e[1]
                elif e[0] == "session":
                    session = e[1] or session
                else:
                    if e[0] == "delta":
                        streamed.append(e[1])
                    emit and emit(e)
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
    err = (proc.stderr.read() or "").strip()[-500:] if result is None and proc.stderr else ""
    for pipe in (proc.stdout, proc.stderr):
        if hasattr(pipe, "close"):
            pipe.close()
    if result is None:
        result = {"text": "".join(streamed) or ("(stopped)" if cancelled() else f"Claude Code failed: {err}"),
                  "session": session, "cost": 0.0, "turns": 0, "error": not streamed, "ms": 0}
    return result
