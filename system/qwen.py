#!/usr/bin/env python3
"""Local Qwen for Aglow: start/stop the llama.cpp server, ask it things, and serve it to Claude over MCP.

    qwen.py start | stop | status
    qwen.py ask "question"                 (starts the server if needed)
    qwen.py summarize FILE... [-i "focus"] (Qwen reads the files locally)
    qwen.py mcp                            (MCP stdio server; Claude Code runs this)
    qwen.py savings [--days N]             (estimated Claude tokens saved)
    qwen.py watchdog                       (internal: stops the server after IDLE_MIN idle)
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import place  # noqa: E402
import plugins  # noqa: E402

HOME = Path.home()
_S = place.settings()
MODEL = place.expand(_S["qwen"]["model"])      # [qwen] in config.toml
PORT = _S["qwen"]["port"]
BASE = f"http://127.0.0.1:{PORT}"
STATE = place.STATE
LOG, PIDFILE = STATE / "qwen-server.log", STATE / "qwen-server.pid"
VISION_NAME = "mmproj-F16.gguf"     # the image part of the model (same Hugging Face repo, 0.9 GB): with it Qwen can read pictures
SERVER_CMD = ["llama-server", "-m", str(MODEL), *map(str, _S["qwen"]["options"]), "--jinja", "--host", "127.0.0.1", "--port", str(PORT)]

LAST_USED = STATE / "qwen-last-used"
SAVINGS = STATE / "savings.jsonl"
SUMMARY_CACHE = STATE / "summaries"
IDLE_MIN = 15  # the watchdog stops the server after this many idle minutes (frees ~7 GB)

MAX_FILE_CHARS = 200_000  # ~50k tokens; the context is 64k
# These never go through a tool whose output reaches Claude.
# Add your own folders under [private] in config.toml.
PRIVATE = [p.resolve() for p in (place.expand(_S["paths"]["vault"]) / "06_Private",
                                 *(place.expand(p) for p in _S.get("private", {}).get("folders", [])), *plugins.current().private())]


# ---------- server management ----------

def healthy():
    try:
        with urllib.request.urlopen(BASE + "/health", timeout=2) as r:
            return json.load(r).get("status") == "ok"
    except (urllib.error.URLError, OSError, ValueError):
        return False


def server_pid():
    """The pid of our running server, or None. Its command line is checked, because the number alone proves nothing:
    a crashed server keeps it as a zombie (empty command line), and after a reboot another program can have it."""
    try:
        pid = int(PIDFILE.read_text())
        return pid if b"llama-server" in Path(f"/proc/{pid}/cmdline").read_bytes() else None
    except (OSError, ValueError):
        return None


def vision_file():
    """The image part beside the model, or None: then Qwen only reads text."""
    return next(iter(sorted(MODEL.parent.glob("mmproj*.gguf"))), None)


def server_command():
    """With the image part on the processor, so that the graphics memory stays as it is."""
    return SERVER_CMD + (["--mmproj", str(vision_file()), "--no-mmproj-offload"] if vision_file() else [])


def start(wait=240):
    if healthy():
        return "already running"
    if not server_pid():
        if not shutil.which(SERVER_CMD[0]):
            raise RuntimeError(f"the local AI needs {SERVER_CMD[0]}, a program of llama.cpp, and it is not there. Everything without AI works")
        if not Path(MODEL).exists():
            raise RuntimeError(f"the local AI has no model yet: {place.nice(MODEL)} is not there. Another one: model = \"…\" under [qwen] in {place.nice(place.settings_file())}. Everything without AI works")
        STATE.mkdir(parents=True, exist_ok=True)
        with LOG.open("w") as log:
            proc = subprocess.Popen(server_command(), stdout=log, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, start_new_session=True)
        PIDFILE.write_text(str(proc.pid))
        touch_used()
        subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve()), "watchdog"],
                         start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < wait:
        if healthy():
            return f"started in {time.time() - t0:.0f}s"
        if not server_pid():
            raise RuntimeError(f"llama-server exited; see {LOG}")
        time.sleep(2)
    raise RuntimeError(f"llama-server not ready after {wait}s; see {LOG}")


def stop():
    pid = server_pid()
    if not pid:
        return "not running"
    os.kill(pid, signal.SIGTERM)
    for _ in range(20):
        if not server_pid():
            break
        time.sleep(0.5)
    PIDFILE.unlink(missing_ok=True)
    return "stopped"


def status():
    if healthy():
        return f"running on {BASE} (pid {server_pid() or '?'})"
    return "starting" if server_pid() else "stopped"


def touch_used():
    STATE.mkdir(parents=True, exist_ok=True)
    LAST_USED.write_text(str(time.time()))


def worker_busy():
    """True while a worker job holds the lock."""
    lock = STATE / "worker.lock"
    if not lock.exists():
        return False
    with lock.open("a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(f, fcntl.LOCK_UN)
            return False
        except OSError:
            return True


def watchdog():
    while True:
        time.sleep(60)
        if not server_pid():
            return
        try:
            idle = time.time() - float(LAST_USED.read_text())
        except (OSError, ValueError):
            idle = 0
        if idle > IDLE_MIN * 60 and not worker_busy():
            stop()
            return


# ---------- savings ledger (estimates: ~4 chars per token) ----------

def tok(chars):
    return int(chars / 4)


def record_saving(kind, saved, qwen_tokens, note=""):
    """saved = estimated Claude tokens avoided (can be negative: honest bookkeeping)."""
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with SAVINGS.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "kind": kind,
                                "saved": int(saved), "qwen_tokens": int(qwen_tokens),
                                "note": note[:120]}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def savings(days=7):
    """(total_saved, qwen_tokens, {kind: [count, saved]}) over the last `days` days."""
    cutoff = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400))
    total, qt, by = 0, 0, {}
    if SAVINGS.exists():
        for line in SAVINGS.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e["time"] < cutoff:
                continue
            total += e["saved"]; qt += e["qwen_tokens"]
            k = by.setdefault(e["kind"], [0, 0]); k[0] += 1; k[1] += e["saved"]
    return total, qt, by


# ---------- asking ----------

LAST_USAGE = {}


def ask_server(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as r:
        return json.load(r)


def can_see():
    """Was the running server started with the image part?"""
    try:
        return bool((ask_server("/props").get("modalities") or {}).get("vision"))
    except (OSError, ValueError):
        return False


def busy():
    try:
        return worker_busy() or any(s.get("is_processing") for s in ask_server("/slots"))
    except (OSError, ValueError):
        return False


def open_eyes(wait=600):
    """A server that was started before the image part was there reads only text: start it again, but never in the
    middle of someone's answer."""
    start()
    if can_see():
        return
    if not vision_file():
        raise RuntimeError(f"Qwen cannot see pictures: {VISION_NAME} is missing beside the model")
    with open(STATE / "eyes.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        t0 = time.time()
        while not can_see():
            if not busy():
                stop()
                start()
                if not can_see():
                    raise RuntimeError(f"Qwen started without its image part; see {LOG}")
            elif time.time() - t0 > wait:
                raise RuntimeError("Qwen is busy with something else")
            else:
                time.sleep(3)


def see(prompt, pictures, max_tokens=4096, temperature=0.1):
    """Ask about pictures (base64 JPEG)."""
    open_eyes()
    return chat(prompt, max_tokens=max_tokens, think=False, temperature=temperature, pictures=pictures)


def chat(prompt, system=None, max_tokens=4096, think=True, temperature=0.6, pictures=()):
    start()
    touch_used()
    content = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{p}"}} for p in pictures] + [
        {"type": "text", "text": prompt}] if pictures else prompt
    msgs = ([{"role": "system", "content": system}] if system else []) + \
           [{"role": "user", "content": content}]
    body = {"messages": msgs, "max_tokens": max_tokens, "temperature": temperature,
            "chat_template_kwargs": {"enable_thinking": think}}
    req = urllib.request.Request(BASE + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=900) as r:
        out = json.load(r)
    touch_used()
    msg = out["choices"][0]["message"]
    LAST_USAGE.clear(); LAST_USAGE.update(out.get("usage", {}))
    tim = out.get("timings", {})
    meta = (f"[qwen: {tim.get('predicted_n', '?')} tokens, "
            f"{tim.get('predicted_per_second', 0):.0f} t/s, {time.time() - t0:.0f}s]")
    return (msg.get("content") or "").strip(), meta


def parse_json(text):
    """The first JSON value in a model's answer (tolerates ``` fences and text around it), or None."""
    dec = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", text or ""):
        try:
            return dec.raw_decode(text[m.start():])[0]
        except ValueError:
            continue
    return None


def is_private(path):
    p = path.resolve()
    return any(p == d or d in p.parents for d in PRIVATE)


def summarize(paths, instructions=""):
    parts, total = [], 0
    for raw in paths:
        p = Path(raw).expanduser()
        if is_private(p):
            raise PermissionError(f"{p} is private; it can't be summarized through this tool")
        text = p.read_text(encoding="utf-8", errors="replace")
        total += len(text)
        if total > MAX_FILE_CHARS:
            raise ValueError(f"files too large together (>{MAX_FILE_CHARS} chars); send fewer")
        parts.append(f"=== FILE: {p} ===\n{text}")
    key = hashlib.sha256(json.dumps(
        [[str(Path(r).expanduser().resolve()), Path(r).expanduser().stat().st_mtime_ns,
          Path(r).expanduser().stat().st_size] for r in paths] + [instructions]).encode()).hexdigest()[:24]
    cached = SUMMARY_CACHE / f"{key}.txt"
    if cached.exists():
        LAST_USAGE.clear()
        return cached.read_text(encoding="utf-8"), "[qwen: cached summary, files unchanged]"
    prompt = ("Summarize the files below for a busy reader. Be accurate and concrete: keep "
              "numbers, dates, names and decisions. Use short bullet points under a heading per "
              "file. Say plainly if something is missing or unclear; do not invent anything.")
    if instructions:
        prompt += f"\n\nFocus: {instructions}"
    text, meta = chat(prompt + "\n\n" + "\n\n".join(parts))
    SUMMARY_CACHE.mkdir(parents=True, exist_ok=True)
    cached.write_text(text, encoding="utf-8")
    return text, meta


# ---------- MCP (stdio JSON-RPC) ----------

TOOLS = [
    {"name": "qwen_ask",
     "description": ("Ask the local Qwen model (free, private, ~35 tokens/s, 64k context). Use it "
                     "for drafts, boilerplate code, rewording, simple explanations, brainstorming. "
                     "Check its answers on anything important: it is weaker than you on hard "
                     "reasoning. First call may take ~30-60 s while the model loads."),
     "inputSchema": {"type": "object", "properties": {
         "prompt": {"type": "string", "description": "The full task, self-contained."},
         "system": {"type": "string", "description": "Optional system prompt."},
         "max_tokens": {"type": "integer", "description": "Default 4096."},
         "think": {"type": "boolean", "description": "Let it reason first (default true). "
                                                     "False is faster for simple tasks."}},
         "required": ["prompt"]}},
    {"name": "qwen_summarize",
     "description": ("Have the local Qwen read text files ON DISK and return a summary, so the "
                     "full files never enter your context. Use for long notes, reports, logs, "
                     "extracted PDFs (total up to ~200k characters). Private folders are refused."),
     "inputSchema": {"type": "object", "properties": {
         "paths": {"type": "array", "items": {"type": "string"},
                   "description": "Absolute paths of text files."},
         "instructions": {"type": "string",
                          "description": "What to focus on, e.g. 'deadlines and risks'."}},
         "required": ["paths"]}},
    {"name": "qwen_status",
     "description": "Is the local Qwen server running? Optionally start or stop it.",
     "inputSchema": {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["status", "start", "stop"]}}}},
    {"name": "qwen_worker_start",
     "description": ("Hand a whole task to a local Qwen WORKER that works on its own in one folder: "
                     "it reads and edits files and (if allow_run) runs commands in a sandbox with no "
                     "network, then writes a report. Runs in the background; returns a job id. Good "
                     "for: writing tests, boilerplate, refactors, small scripts, data-analysis "
                     "scripts, fixing failing tests. Give a precise, self-contained task with a clear "
                     "'done when'. Prefer a git repo or a copy, so you can review the diff."),
     "inputSchema": {"type": "object", "properties": {
         "task": {"type": "string", "description": "Full instructions including how to verify."},
         "workdir": {"type": "string", "description": "Absolute path; the only writable folder."},
         "read_dirs": {"type": "array", "items": {"type": "string"},
                       "description": "Extra folders it may read (read-only)."},
         "allow_run": {"type": "boolean", "description": "Allow sandboxed commands (default false)."},
         "max_steps": {"type": "integer", "description": "Default 40."}},
         "required": ["task", "workdir"]}},
    {"name": "qwen_worker_message",
     "description": ("Send an instruction to a RUNNING worker job (it reads it before its next step). "
                     "Use it to steer: 'also cover empty input', 'stop editing X, only tests'."),
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"},
                                                      "text": {"type": "string"}},
                     "required": ["job_id", "text"]}},
    {"name": "qwen_worker_stop",
     "description": "Ask a running worker job to stop before its next step.",
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}},
                     "required": ["job_id"]}},
    {"name": "qwen_night_add",
     "description": ("Queue a task for tonight's night shift (Qwen runs the queue while the user sleeps; "
                     "results in vault/00_Inbox/night-<date>.md). Line formats: 'ask :: <prompt>', "
                     "'ask <files> :: <prompt>' (his notes as source), 'summarize <files> :: <focus>', "
                     "'work <git repo> [run] :: <task with done-when>'. Quote paths with spaces. Only queue "
                     "what he agreed to; never his own learning or decisions."),
     "inputSchema": {"type": "object", "properties": {"line": {"type": "string"}}, "required": ["line"]}},
    {"name": "qwen_night_status",
     "description": "Night shift status, the queued tasks, and the auto tasks that will be added at start.",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "qwen_worker_status",
     "description": ("Check a worker job: status, recent steps, and the final report plus git status "
                     "when done. Omit job_id to list recent jobs. Always review the work yourself "
                     "(read the diff, rerun the tests) before telling the user it is done."),
     "inputSchema": {"type": "object", "properties": {"job_id": {"type": "string"}}}},
]


ACTIVITY = STATE / "activity.jsonl"  # what Claude asked Qwen to do (shown in the TUI)


def log_activity(who, tool, what, result="", secs=0.0, ok=True):
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        with ACTIVITY.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "who": who, "tool": tool,
                                "what": what[:300], "result": result[:300], "secs": round(secs, 1),
                                "ok": ok}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def describe_call(name, a):
    if name == "qwen_ask":
        return a.get("prompt", "")
    if name == "qwen_summarize":
        return ", ".join(Path(x).name for x in a.get("paths", [])) + (f" — {a['instructions']}" if a.get("instructions") else "")
    if name == "qwen_worker_start":
        return f"[{a.get('workdir')}] {a.get('task', '')}"
    if name == "qwen_night_add":
        return a.get("line", "")
    if name in ("qwen_worker_message", "qwen_worker_stop", "qwen_worker_status"):
        return f"{a.get('job_id', 'all jobs')}" + (f": {a['text']}" if a.get("text") else "")
    return a.get("action", "status")


def call_tool(name, args):
    t0 = time.time()
    try:
        out = _call_tool(name, args)
    except Exception as e:
        log_activity("claude", name, describe_call(name, args), f"ERROR: {e}", time.time() - t0, False)
        raise
    log_activity("claude", name, describe_call(name, args), out.strip().splitlines()[0] if out.strip() else "",
                 time.time() - t0)
    return out


def _call_tool(name, args):
    if name == "qwen_ask":
        text, meta = chat(args["prompt"], args.get("system"), args.get("max_tokens", 4096),
                          args.get("think", True))
        # I still write the prompt and read the answer; the saving is the work Qwen did beyond that
        made = LAST_USAGE.get("completion_tokens", tok(len(text)))
        record_saving("ask", made - tok(len(text)) - tok(len(args["prompt"])), made,
                      args["prompt"])
        return f"{text}\n\n{meta}"
    if name == "qwen_summarize":
        text, meta = summarize(args["paths"], args.get("instructions", ""))
        size = sum(Path(x).expanduser().stat().st_size for x in args["paths"])
        record_saving("summarize", tok(size) - tok(len(text)) - 60,
                      LAST_USAGE.get("total_tokens", 0), ", ".join(Path(x).name for x in args["paths"]))
        return f"{text}\n\n{meta}"
    if name == "qwen_status":
        action = args.get("action", "status")
        return {"start": start, "stop": stop}.get(action, status)()
    if name.startswith("qwen_night_"):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import night
        if name == "qwen_night_add":
            return "queued: " + night.add(args["line"])
        auto = night.auto_tasks(night.morning_date())
        return (night.status() + "\nQueue:\n" + ("\n".join(night.pending()) or "(empty)") +
                (f"\nAuto at start: {len(auto)} practice task(s) for tomorrow's main block" if auto else ""))
    if name.startswith("qwen_worker_"):
        sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir
        import worker
        if name == "qwen_worker_start":
            job_id = worker.new_job(args["task"], args["workdir"], args.get("read_dirs", []),
                                    args.get("allow_run", False), args.get("max_steps", 40), origin="claude")
            return (f"Started worker job {job_id}. It runs in the background (usually 1-10 min). "
                    f"Check it with qwen_worker_status.")
        if name == "qwen_worker_message":
            worker.send_message(args["job_id"], args["text"], sender="claude")
            return "Message sent; the worker reads it before its next step."
        if name == "qwen_worker_stop":
            worker.request_stop(args["job_id"])
            return "Stop requested; it stops before its next step."
        return worker.show(args["job_id"]) if args.get("job_id") else worker.list_jobs()
    raise ValueError(f"unknown tool {name}")


def mcp_serve():
    def send(obj):
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()

    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:  # notification, e.g. notifications/initialized
            continue
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "aglow-qwen", "version": "0.1"}}})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            try:
                text = call_tool(params.get("name"), params.get("arguments") or {})
                result = {"content": [{"type": "text", "text": text}]}
            except Exception as e:  # report to the model instead of crashing the server
                result = {"content": [{"type": "text", "text": f"Error: {e}"}], "isError": True}
            send({"jsonrpc": "2.0", "id": mid, "result": result})
        else:
            send({"jsonrpc": "2.0", "id": mid,
                  "error": {"code": -32601, "message": f"method not found: {method}"}})


# ---------- CLI ----------

def main():
    p = argparse.ArgumentParser(prog="qwen", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["start", "stop", "status", "ask", "summarize", "mcp", "savings", "watchdog"])
    p.add_argument("--days", type=int, default=7)
    p.add_argument("args", nargs="*")
    p.add_argument("-i", "--instructions", default="")
    p.add_argument("--fast", action="store_true", help="ask without thinking first")
    a = p.parse_args()
    try:
        if a.cmd == "mcp":
            mcp_serve()
        elif a.cmd == "watchdog":
            watchdog()
        elif a.cmd == "savings":
            total, qt, by = savings(a.days)
            print(f"Last {a.days} days: ~{total:,} Claude tokens saved (estimate), Qwen did {qt:,} tokens")
            for k, (n, sv) in sorted(by.items()):
                print(f"  {k:<10} {n:>3}x  {sv:>8,}")
        elif a.cmd == "start":
            print(start())
        elif a.cmd == "stop":
            print(stop())
        elif a.cmd == "status":
            print(status())
        elif a.cmd == "ask":
            question = " ".join(a.args) or sys.stdin.read()
            text, meta = chat(question, think=not a.fast)
            print(f"{text}\n\n{meta}")
        elif a.cmd == "summarize":
            text, meta = summarize(a.args, a.instructions)
            print(f"{text}\n\n{meta}")
    except (RuntimeError, PermissionError, ValueError, OSError) as e:
        sys.exit(f"qwen: {e}")


if __name__ == "__main__":
    main()
