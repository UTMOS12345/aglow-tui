#!/usr/bin/env python3
"""Qwen worker: give the local model a task and let it work on its own in one folder.

The worker reads and edits files and, if allowed, runs commands in a bubblewrap sandbox
(no network, only the work folder writable, only whitelisted folders visible). It stops
by calling `finish` with a report, or when it runs out of steps.

    worker.py new "task" --dir DIR [--read DIR ...] [--run] [--steps N]   queue + start a job
    worker.py list                     recent jobs
    worker.py show JOB                 status, last steps, result
    worker.py run JOB                  (internal) the job process itself
"""

import argparse
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import place  # noqa: E402
import qwen  # noqa: E402  (server management + privacy list)

JOBS = place.DATA / "jobs"
LOCK = qwen.STATE / "worker.lock"
OUT_LIMIT = 8000          # chars of tool output shown to the model per call
CONTEXT_BUDGET = 160_000  # chars of conversation before old tool outputs get trimmed
CMD_TIMEOUT = 300

SYSTEM = """You are a careful software and science worker running on the user's own computer.
Work ONLY inside the work folder: {workdir}
Readable extra folders: {read_dirs}
Commands: {run_rule}

How to work:
1. Look around first (list_dir, read_file). Understand before changing anything.
2. Make small, focused changes with edit_file (or write_file for new files).
3. If you can run commands, verify your work: run the code or the tests, read the errors, fix them.
4. When the task is done or you are stuck, call finish with a short report:
   what you changed (file names), how you verified it (exact commands and results),
   and anything unfinished or uncertain. Never claim something works unless you ran it.
Keep going without asking questions; nobody is watching live. Today is {today}."""

TOOLS = [
    {"name": "list_dir", "description": "List a directory (names, '/' marks folders).",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}},
    {"name": "read_file", "description": "Read a text file. Lines are numbered. Use offset/limit for big files.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "offset": {"type": "integer", "description": "first line, 1-based"},
         "limit": {"type": "integer", "description": "max lines, default 400"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Create or overwrite a file in the work folder.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}},
    {"name": "edit_file", "description": "Replace one exact, unique piece of text in a file.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}},
         "required": ["path", "old", "new"]}},
    {"name": "run", "description": "Run a shell command in the work folder (sandboxed, no network, "
                                   f"{CMD_TIMEOUT}s timeout). Returns exit code and output. "
                                   "In a pipe, the exit code is that of the part that failed.",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "finish", "description": "End the job with your final report.",
     "parameters": {"type": "object", "properties": {"report": {"type": "string"}}, "required": ["report"]}},
]


# ---------- path rules ----------

class Refused(Exception):
    pass


def resolve(path, job, write=False):
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path(job["workdir"]) / p
    p = p.resolve()
    if qwen.is_private(p):
        raise Refused(f"{p} is private and off limits")
    roots = [Path(job["workdir"])] + ([] if write else [Path(d) for d in job["read_dirs"]])
    if not any(p == r or r in p.parents for r in roots):
        where = "the work folder" if write else "the work folder or the readable folders"
        raise Refused(f"{p} is outside {where}")
    return p


# ---------- tools ----------

def system_folders(*folders):
    """bwrap's words for folders of the system as they are here: /lib64 is a link to usr/lib on Arch and to usr/lib64 on Debian and Fedora."""
    out = []
    for f in folders:
        if os.path.islink(f):
            out += ["--symlink", os.readlink(f), f]
        elif os.path.isdir(f):
            out += ["--ro-bind", f, f]
    return out


def sandbox_cmd(command, job):
    wd = job["workdir"]
    args = ["bwrap", "--die-with-parent", "--unshare-net", "--unshare-pid", "--new-session",
            "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc", "--ro-bind-try", "/opt", "/opt",
            *system_folders("/bin", "/sbin", "/lib", "/lib64"),
            "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            "--setenv", "HOME", wd, "--setenv", "AGLOW_SANDBOX", "1", "--setenv", "PATH", "/usr/local/bin:/usr/bin",
            "--ro-bind-try", str(Path.home() / ".cache/uv"), str(Path.home() / ".cache/uv")]
    for d in job["read_dirs"]:
        args += ["--ro-bind", d, d]
    # pipefail: `python3 -m unittest | tail` must fail when the tests fail (else every check looks passed)
    args += ["--bind", wd, wd, "--chdir", wd, "bash", "-o", "pipefail", "-lc", command]
    return args


def tool_call(name, a, job):
    if name == "list_dir":
        p = resolve(a.get("path", "."), job)
        items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name))
        return "\n".join(x.name + ("/" if x.is_dir() else "") for x in items
                         if not x.name.startswith(".git")) or "(empty)"
    if name == "read_file":
        p = resolve(a["path"], job)
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        off, lim = max(1, a.get("offset") or 1), a.get("limit") or 400
        chunk = lines[off - 1: off - 1 + lim]
        more = f"\n… ({len(lines)} lines total)" if off - 1 + lim < len(lines) else ""
        return "\n".join(f"{i:5} {l}" for i, l in enumerate(chunk, off)) + more
    if name == "write_file":
        p = resolve(a["path"], job, write=True)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(a["content"], encoding="utf-8")
        return f"wrote {p} ({len(a['content'])} chars)"
    if name == "edit_file":
        p = resolve(a["path"], job, write=True)
        text = p.read_text(encoding="utf-8")
        n = text.count(a["old"])
        if n != 1:
            raise Refused(f"'old' text found {n} times in {p}; it must match exactly once")
        p.write_text(text.replace(a["old"], a["new"]), encoding="utf-8")
        return f"edited {p}"
    if name == "run":
        if not job["allow_run"]:
            raise Refused("running commands is not allowed for this job")
        r = subprocess.run(sandbox_cmd(a["command"], job), capture_output=True, text=True,
                           timeout=CMD_TIMEOUT)
        return f"exit code {r.returncode}\n{(r.stdout + r.stderr).strip()}"
    raise Refused(f"unknown tool {name}")


# ---------- the agent loop ----------

def llm(messages, stats=None, think=True):
    """One reply. `cut` is set when the token limit ended it (nearly always: too much thinking)."""
    qwen.touch_used()
    body = {"messages": messages, "max_tokens": 8192, "temperature": 0.4,
            "tools": [{"type": "function", "function": t} for t in TOOLS]}
    if not think:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    req = urllib.request.Request(qwen.BASE + "/v1/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        out = json.load(r)
    qwen.touch_used()
    if stats is not None:
        stats["qwen_tokens"] += out.get("usage", {}).get("total_tokens", 0)
        stats["qwen_made"] += out.get("usage", {}).get("completion_tokens", 0)
    choice = out["choices"][0]
    return {**choice["message"], "cut": choice.get("finish_reason") == "length"}


def trim(messages):
    """Keep the conversation under budget by blanking the oldest tool outputs."""
    size = sum(len(json.dumps(m)) for m in messages)
    for m in messages:
        if size <= CONTEXT_BUDGET:
            break
        if m["role"] == "tool" and m["content"] != "[old output removed]":
            size -= len(m["content"])
            m["content"] = "[old output removed]"


def log(job_dir, entry):
    with (job_dir / "transcript.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def set_status(job_dir, **kw):
    path = job_dir / "job.json"
    job = json.loads(path.read_text())
    job.update(kw)
    new = job_dir / "job.json.new"      # in one move: the night shift and the TUI never read a half-written file
    new.write_text(json.dumps(job, indent=2))
    new.replace(path)
    return job


def run_job(job_id):
    job_dir = JOBS / job_id
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one worker at a time; others wait here as "queued"
        job = set_status(job_dir, status="running", started=datetime.now().isoformat(timespec="seconds"))
        stats = {"qwen_tokens": 0, "qwen_made": 0, "read_chars": 0, "changed": [], "last_run": None}
        try:
            qwen.start()
            report = agent_loop(job, job_dir, stats)
            status = "done"
        except Exception as e:
            report, status = f"Worker crashed: {e!r}", "failed"
        review = review_summary(job, stats)
        (job_dir / "result.md").write_text(report + "\n\n" + review + "\n", encoding="utf-8")
        # Estimate: Claude would have read the same files and written the same code itself;
        # instead it writes the task and reads this result (+ ~1500 tokens of spot checks).
        saved = (qwen.tok(stats["read_chars"]) + stats["qwen_made"]
                 - qwen.tok(len(job["task"])) - qwen.tok(len(report) + len(review)) - 1500)
        qwen.record_saving("worker", saved, stats["qwen_tokens"], job["task"])
        set_status(job_dir, status=status, finished=datetime.now().isoformat(timespec="seconds"),
                   qwen_tokens=stats["qwen_tokens"], saved_estimate=saved)
        notify(f"Qwen job {status}", job["task"][:120])


def notify(title, body):
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "Aglow", title, body], capture_output=True, timeout=10)


def review_summary(job, stats):
    """Short, structured result so the reviewer reads the diff, not whole files."""
    out = ["## Review summary"]
    wd = job["workdir"]
    if job.get("git_head_at_start"):
        diff = subprocess.run(["git", "-C", wd, "diff", "--stat", job["git_head_at_start"]],
                              capture_output=True, text=True).stdout.strip()
        new = subprocess.run(["git", "-C", wd, "ls-files", "--others", "--exclude-standard"],
                             capture_output=True, text=True).stdout.strip()
        out.append("Changed (git diff --stat vs start):\n" + (diff or "(no tracked changes)"))
        if new:
            out.append("New untracked files:\n" + new)
    elif stats["changed"]:
        rows = []
        for f in dict.fromkeys(stats["changed"]):
            try:
                rows.append(f"  {f}  ({len(Path(f).read_text(errors='replace').splitlines())} lines)")
            except OSError:
                rows.append(f"  {f}  (gone)")
        out.append("Files written/edited:\n" + "\n".join(rows))
    else:
        out.append("No files changed.")
    if stats["last_run"]:
        cmd, code, text = stats["last_run"]
        tail = "\n".join(text.strip().splitlines()[-15:])
        out.append(f"Last command: `{cmd}` → exit {code}\n```\n{tail}\n```")
    elif job["allow_run"]:
        out.append("WARNING: no command was run, so nothing was verified.")
    return "\n\n".join(out)


def agent_loop(job, job_dir, stats):
    sysmsg = SYSTEM.format(
        workdir=job["workdir"], read_dirs=", ".join(job["read_dirs"]) or "none",
        run_rule="allowed via the run tool (sandboxed, no network)" if job["allow_run"]
        else "NOT allowed; do not call run", today=datetime.now().date())
    messages = [{"role": "system", "content": sysmsg}, {"role": "user", "content": job["task"]}]
    seen_msgs = 0
    last_change = last_ok_run = 0   # step numbers, for the self-check
    holds, think = 0, True
    for step in range(1, job["max_steps"] + 1):
        if (job_dir / "stop").exists():
            who = (job_dir / "stop").read_text(encoding="utf-8").strip() or "the user"
            log(job_dir, {"step": step, "say": f"[stopped by {who}]"})
            set_status(job_dir, unfinished=f"stopped by {who}")
            return f"Stopped by {who} before finishing. Check the work folder for partial changes."
        inbox = job_dir / "messages.jsonl"  # messages sent from the TUI while the job runs
        if inbox.exists():
            new = inbox.read_text(encoding="utf-8").splitlines()[seen_msgs:]
            seen_msgs += len(new)
            for line in new:
                m = json.loads(line)
                text, sender = m["text"], m.get("from", "you")
                who = "Claude (your manager)" if sender == "claude" else "User"
                log(job_dir, {"step": step, "user": text, "from": sender})
                messages.append({"role": "user", "content": f"Message from {who} (follow it): {text}"})
        trim(messages)
        msg = llm(messages, stats, think)
        think = True
        calls = msg.get("tool_calls") or []
        messages.append({"role": "assistant", "content": msg.get("content") or "",
                         **({"tool_calls": calls} if calls else {})})
        if calls and (msg.get("content") or "").strip():
            log(job_dir, {"step": step, "say": msg["content"].strip()[:400]})
        if msg.get("cut"):  # a half-written call is useless, and "continue" would only repeat the long thinking
            log(job_dir, {"step": step, "say": "[reply cut off at the token limit: next step without long thinking]"})
            messages[-1].pop("tool_calls", None)
            messages.append({"role": "user", "content":
                             "Your last reply was too long and was cut off; nothing was saved. Do ONE small step now: "
                             "write or edit one file with at most about 120 lines, then continue in the next step."})
            think = False
            continue
        if not calls:
            log(job_dir, {"step": step, "say": msg.get("content", "")})
            messages.append({"role": "user", "content": "Continue with the tools, or call finish if done."})
            continue
        for c in calls:
            name = c["function"]["name"]
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            if name == "finish":
                inbox = job_dir / "messages.jsonl"
                unread = inbox.exists() and len(inbox.read_text(encoding="utf-8").splitlines()) > seen_msgs
                if unread:  # a message arrived during this step: handle it before finishing
                    log(job_dir, {"step": step, "say": "[finish held: new message arrived]"})
                    messages.append({"role": "tool", "tool_call_id": c.get("id", name),
                                     "content": "NOT finished: a new message just arrived (next turn). "
                                                "Do what it asks, re-check, then call finish again."})
                    continue
                if job["allow_run"] and last_change and last_ok_run < last_change and holds < 2:
                    holds += 1  # self-check: changed files but no passing command since
                    log(job_dir, {"step": step, "say": "[finish held: changes not verified]"})
                    why = ("the last command failed" if stats["last_run"] and stats["last_run"][1] != 0
                           else "you changed files after the last successful command")
                    messages.append({"role": "tool", "tool_call_id": c.get("id", name),
                                     "content": f"NOT finished: {why}. Run the check from the task "
                                                "(e.g. the tests), fix any failures, then call finish."})
                    continue
                log(job_dir, {"step": step, "tool": "finish"})
                set_status(job_dir, steps=step)
                return args.get("report", "(no report)")
            try:
                out = tool_call(name, args, job)
            except Refused as e:
                out = f"REFUSED: {e}"
            except subprocess.TimeoutExpired:
                out = f"command timed out after {CMD_TIMEOUT}s"
            except Exception as e:
                out = f"ERROR: {e}"
            if name == "read_file" and not out.startswith(("REFUSED", "ERROR")):
                stats["read_chars"] += len(out)
            if name in ("write_file", "edit_file") and out.startswith(("wrote", "edited")):
                last_change = step
                stats["changed"].append(out.split(" ", 1)[1].split(" (")[0])
            if name == "run" and out.startswith("exit code"):
                code = int(out.split()[2])
                stats["last_run"] = (args.get("command", ""), code, out.split("\n", 1)[-1])
                if code == 0:
                    last_ok_run = step
            short = out if len(out) <= OUT_LIMIT else out[:OUT_LIMIT // 2] + \
                f"\n… [{len(out) - OUT_LIMIT} chars cut] …\n" + out[-OUT_LIMIT // 2:]
            log(job_dir, {"step": step, "tool": name,
                          "args": {k: (v if len(str(v)) < 300 else str(v)[:300] + "…") for k, v in args.items()},
                          "out": short[:600]})
            messages.append({"role": "tool", "tool_call_id": c.get("id", name), "content": short})
        set_status(job_dir, steps=step)
    return f"Stopped after {job['max_steps']} steps without calling finish. Check the work folder."


# ---------- job management ----------

def new_job(task, workdir, read_dirs=(), allow_run=False, max_steps=40, origin="cli"):
    wd = Path(workdir).expanduser().resolve()
    if not wd.is_dir():
        raise ValueError(f"work folder {wd} does not exist")
    if qwen.is_private(wd):
        raise ValueError(f"{wd} is private")
    rds = [str(Path(d).expanduser().resolve()) for d in read_dirs]
    for d in rds:
        if qwen.is_private(Path(d)):
            raise ValueError(f"{d} is private")
    job_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + re.sub(r"[^a-z0-9]+", "-", task.lower())[:30].strip("-")
    job_dir = JOBS / job_id
    job_dir.mkdir(parents=True)
    job = {"id": job_id, "task": task, "workdir": str(wd), "read_dirs": rds, "allow_run": allow_run,
           "max_steps": max_steps, "status": "queued", "created": datetime.now().isoformat(timespec="seconds"),
           "steps": 0, "origin": origin}
    if (wd / ".git").exists():
        head = subprocess.run(["git", "-C", str(wd), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True).stdout.strip()
        job["git_head_at_start"] = head or None
    (job_dir / "job.json").write_text(json.dumps(job, indent=2))
    proc = subprocess.Popen([sys.executable, "-I", __file__, "run", job_id], start_new_session=True,
                            stdin=subprocess.DEVNULL, stdout=(job_dir / "worker.log").open("w"),
                            stderr=subprocess.STDOUT)
    (job_dir / "pid").write_text(str(proc.pid))
    return job_id


def process(job_id):
    """The pid of the job's process while it runs, else None (a killed one has an empty command line)."""
    try:
        pid = int((JOBS / job_id / "pid").read_text())
        return pid if job_id.encode() in Path(f"/proc/{pid}/cmdline").read_bytes() else None
    except (OSError, ValueError):
        return None


def give_up(job_id, why):
    """End a job from outside: end its process if it still runs, and leave a report, so that it never stays "running"."""
    job_dir = JOBS / job_id
    if pid := process(job_id):
        os.killpg(pid, signal.SIGKILL)          # it has its own group; a sandboxed command ends with it
    job = json.loads((job_dir / "job.json").read_text())
    left = (review_summary({**job, "allow_run": False}, {"changed": [], "last_run": None})
            if job.get("git_head_at_start") else "Check the work folder for partial changes.")
    (job_dir / "result.md").write_text(f"No report from the worker: {why}. Nothing below is verified.\n\n{left}\n",
                                       encoding="utf-8")
    return set_status(job_dir, status="failed", unfinished=why,
                      finished=datetime.now().isoformat(timespec="seconds"))


def send_message(job_id, text, sender="you"):
    with (JOBS / job_id / "messages.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), "text": text,
                            "from": sender}) + "\n")


def request_stop(job_id, who="the user"):
    (JOBS / job_id / "stop").write_text(who, encoding="utf-8")


def transcript(job_id, tail=30):
    """Recent transcript entries as dicts (for the live view)."""
    tr = JOBS / job_id / "transcript.jsonl"
    if not tr.exists():
        return []
    return [json.loads(l) for l in tr.read_text(encoding="utf-8").splitlines()[-tail:]]


def show(job_id, tail=8):
    job_dir = JOBS / job_id
    if not job_dir.is_dir():
        matches = sorted(JOBS.glob(f"*{job_id}*"))
        if not matches:
            raise ValueError(f"no job {job_id}")
        job_dir = matches[-1]
    job = json.loads((job_dir / "job.json").read_text())
    out = [f"job {job['id']}: {job['status']} · step {job.get('steps', 0)}/{job['max_steps']}",
           f"task: {job['task']}", f"folder: {job['workdir']}"]
    tr = job_dir / "transcript.jsonl"
    if tr.exists():
        out.append("recent steps:")
        for line in tr.read_text().splitlines()[-tail:]:
            e = json.loads(line)
            if "tool" in e:
                arg = e.get("args", {}).get("path") or e.get("args", {}).get("command") or ""
                out.append(f"  {e['step']:>2}. {e['tool']} {arg}"[:140])
            else:
                out.append(f"  {e['step']:>2}. (said) {e['say'][:100]}")
    res = job_dir / "result.md"
    if res.exists():
        out += ["", "REPORT:", res.read_text().strip()]
        if job.get("git_head_at_start"):
            diff = subprocess.run(["git", "-C", job["workdir"], "status", "--short"],
                                  capture_output=True, text=True).stdout.strip()
            out += ["", "git status now:", diff or "(no changes)"]
    return "\n".join(out)


def list_jobs(n=10):
    rows = []
    for d in sorted(JOBS.glob("*"))[-n:]:
        try:
            j = json.loads((d / "job.json").read_text())
            rows.append(f"{j['id']:<48} {j['status']:<8} {j.get('steps', 0):>3} steps")
        except (OSError, ValueError):
            pass
    return "\n".join(rows) or "no jobs yet"


def main():
    p = argparse.ArgumentParser(prog="worker", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["new", "list", "show", "run"])
    p.add_argument("arg", nargs="?")
    p.add_argument("--dir", default=".")
    p.add_argument("--read", action="append", default=[])
    p.add_argument("--run", action="store_true", help="allow sandboxed commands")
    p.add_argument("--steps", type=int, default=40)
    a = p.parse_args()
    try:
        if a.cmd == "new":
            print(new_job(a.arg, a.dir, a.read, a.run, a.steps))
        elif a.cmd == "list":
            print(list_jobs())
        elif a.cmd == "show":
            print(show(a.arg))
        elif a.cmd == "run":
            run_job(a.arg)
    except (ValueError, OSError) as e:
        sys.exit(f"worker: {e}")


if __name__ == "__main__":
    main()
