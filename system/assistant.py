#!/usr/bin/env python3
#!/usr/bin/env python3
"""Aglow assistant: local Qwen that chats inside the TUI, knows the brain and can code.

Read-only tools run straight away. Tools that change something wait for the user's y/n
(file edits and commands in the work folder can be auto-approved for the session with /auto).
The UI drives it:  ask(text) → advance(emit) → events … → (answer(yes) → advance(emit)) …
emit gets live events: ("delta", text) · ("thinking", n_chars) · ("tool", …) · ("confirm", …).

    aglow ask <question>     one-shot answer from your notes (read-only, prints sources)
"""

import difflib
import json
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow   # noqa: E402
import qwen    # noqa: E402
import worker  # noqa: E402
import night   # noqa: E402
import claude  # noqa: E402

HOME = Path.home()
HUBS = [HOME / "Aglow/plans"]   # the agent reads these but never edits them
OUT_LIMIT = 6000        # chars of one tool result shown to Qwen
CONTEXT_BUDGET = 110_000  # chars of conversation before old tool results are shortened
RUN_TIMEOUT = 180
CHATS = qwen.STATE / "chats"     # saved chat sessions (json)
MEMORY_NAME = "99_System/Agent memory.md"  # in the vault: facts the agent remembers (he can edit it)
MEMORY_LIMIT = 4000              # chars of memory put in the system prompt
MODELS = ["fast", "smart", "claude"]  # qwen no-think · qwen thinking · Claude Code (his Pro limits)
MENTION = re.compile(r'(?<![\w/])@(?:"([^"]+)"|([\w./~+-]+))')
MENTION_LIMIT = 30_000           # chars of one @file attached to a message

SYSTEM = """You are Aglow, the assistant inside the user's terminal command centre (a TUI).
Use simple English and keep replies short (1–6 lines) unless
he asks for more. Markdown is rendered.

You know his "brain": notes in the Aglow vault and the plan files.
- If he writes @some/path, read that file first.
- MEMORY: when he tells you a lasting fact or preference about himself, his tools or his projects
  ("I use Verilog", "gym is at 17:00", "call me Sam"), offer to save it with remember. Never store
  passwords, keys or private feelings. What you remember so far:
{memory}
- For ANY question about his plans, notes, projects, deadlines or past work: call search_notes first,
  then read_file the best hits if the snippet is not enough. Answer from what you found and name the
  files you used (short paths, e.g. `vault/03_Knowledge/...`). If nothing relevant is found, say so.
- LEARNING RULE: for physics, maths and ASIC/digital-logic learning questions (how/why something works,
  practice problems) do NOT give the full answer. Point him to the note that covers it, give one hint
  or a check question. He learns by doing. Plans, facts, code and tool questions: answer normally.

You can look things up and change Aglow with tools. Rules:
- Use tools instead of guessing. Before adding an app shortcut, call search_apps or check_command to
  find the real command and COPY IT EXACTLY (commands are case-sensitive).
  Websites: "xdg-open https://...". Terminal programs: "kitty -e <program>".
  Folders: "xdg-open <path>". Shortcut keys are ONE character and must not be in use already.
- Tools that change things are shown to the user for approval; if he declines, accept it.
- For work that can wait (drafts, practice questions, summaries, tests), offer to queue it for the night shift.
- For coding tasks in a folder, offer start_worker (a background Qwen worker with a sandbox).
- If a task is too hard for you (a bug still failing after 2 tries, a design decision, hard physics,
  a careful review), offer ask_claude: it hands the task to Claude Code. It uses his Claude limits,
  so only when it is worth it (the tool asks him first). Give Claude a precise, self-contained task.
- The system is Linux. Today is {today}, time {time}.{code}"""

CODE_MODE = """

CODING MODE is on. Work folder: {wd}
You are a careful coding agent in this folder. Paths may be relative to it.
- Look before you change: list_dir / grep / read_file first. Never guess file contents.
- Small change: edit_file (old text must match the file exactly, once; include enough lines).
  New file or full rewrite: write_file. Every edit is shown to him as a diff for approval.
- Check your work: run_command runs a shell command in a sandbox (no network, only the work folder
  is writable, 3 min limit), e.g. tests, builds, `python3 x.py`, `iverilog`. Fix and rerun until it passes.
- For a task with 3 or more steps, first call plan with the steps, then call plan again to tick
  each step off (done = numbers of finished steps) as you go. He sees the checklist live.
- Act, verify, then report briefly what changed and the test result.
- For big jobs (many files, long runs) offer start_worker instead (a background worker)."""

TOOLS = [
    {"name": "search_notes", "description": ("Search his notes by meaning and keywords (vault, Physics Vault, "
                                             "plans). Returns files, line and a snippet."),
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string", "description": "a question or words"},
         "k": {"type": "integer", "description": "how many results, default 6"}}, "required": ["query"]}},
    {"name": "read_file", "description": "Read a text file (notes, code). Lines are numbered. Use offset/limit for long files.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "offset": {"type": "integer", "description": "first line, default 1"},
         "limit": {"type": "integer", "description": "lines, default 200"}}, "required": ["path"]}},
    {"name": "list_dir", "description": "List a folder (default: the work folder).",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}},
    {"name": "grep", "description": "Find a regex in files under a folder (default: the work folder). Returns file:line: text.",
     "parameters": {"type": "object", "properties": {
         "pattern": {"type": "string"}, "path": {"type": "string"},
         "glob": {"type": "string", "description": "optional file filter, e.g. *.py"}}, "required": ["pattern"]}},
    {"name": "get_day", "description": "Schedule blocks and deadlines for any date (YYYY-MM-DD, 'tomorrow', or empty for today).",
     "parameters": {"type": "object", "properties": {"date": {"type": "string"}}}},
    {"name": "plan", "description": ("Show or update your step checklist for the current task. Send all steps "
                                     "every time; done lists the 1-based numbers of finished steps."),
     "parameters": {"type": "object", "properties": {
         "steps": {"type": "array", "items": {"type": "string"}},
         "done": {"type": "array", "items": {"type": "integer"}}}, "required": ["steps"]}},
    {"name": "remember", "description": "Save a lasting fact about him or his work to your memory (asks him first).",
     "parameters": {"type": "object", "properties": {"fact": {"type": "string"}}, "required": ["fact"]}},
    {"name": "forget", "description": "Remove memory lines containing this text (asks him first).",
     "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "ask_claude", "description": ("Hand a hard task to Claude Code (smarter, uses his Claude limits; "
                                           "he approves first). mode 'ask' = read-only answer/review, "
                                           "'edit' = may edit files in the work folder."),
     "parameters": {"type": "object", "properties": {
         "task": {"type": "string", "description": "precise, self-contained task"},
         "mode": {"type": "string", "enum": ["ask", "edit"]}}, "required": ["task"]}},
    {"name": "get_today", "description": "Today's plan: ASIC block, skills block, deadlines soon, IB overdue.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "get_deadlines", "description": "Upcoming deadlines from the timeline.",
     "parameters": {"type": "object", "properties": {"n": {"type": "integer", "description": "how many, default 10"}}}},
    {"name": "get_schedule", "description": "Today's time-block schedule template.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "get_shortcuts", "description": "The user's TUI shortcuts (key, label, command).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "search_apps", "description": "Search installed desktop apps by name; returns names and launch commands.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}},
    {"name": "check_command", "description": "Is a command installed? Returns its path or 'not found'.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "list_jobs", "description": "Recent Qwen worker jobs and their status.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "job_report", "description": "Status, recent steps and report of one worker job.",
     "parameters": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
    {"name": "capture", "description": "Save a note to the inbox.",
     "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}},
    {"name": "message_worker", "description": "Send an instruction to a RUNNING worker job.",
     "parameters": {"type": "object", "properties": {"job_id": {"type": "string"}, "text": {"type": "string"}},
                    "required": ["job_id", "text"]}},
    {"name": "night_status", "description": "Night shift status and the queued night tasks.",
     "parameters": {"type": "object", "properties": {}}},
    # ---- need approval ----
    {"name": "night_add", "description": ("Queue a task for tonight's night shift. Formats: 'ask :: <prompt>' "
                                          "(draft/practice questions), 'summarize <file paths> :: <focus>', "
                                          "'work <git repo folder> [run] :: <task with a done-when>'."),
     "parameters": {"type": "object", "properties": {"line": {"type": "string"}}, "required": ["line"]}},
    {"name": "night_start", "description": "Start the night shift now (runs the queue in the background until 'until').",
     "parameters": {"type": "object", "properties": {"until": {"type": "string", "description": "HH:MM, default 07:00"}}}},
    {"name": "add_shortcut", "description": "Add a TUI shortcut (space + key runs the command).",
     "parameters": {"type": "object", "properties": {
         "key": {"type": "string", "description": "one character"}, "label": {"type": "string"},
         "cmd": {"type": "string", "description": "shell command"}}, "required": ["key", "label", "cmd"]}},
    {"name": "delete_shortcut", "description": "Delete the shortcut with this key.",
     "parameters": {"type": "object", "properties": {"key": {"type": "string"}}, "required": ["key"]}},
    {"name": "add_schedule_block", "description": "Add a block to the daily schedule template.",
     "parameters": {"type": "object", "properties": {
         "start": {"type": "string", "description": "HH:MM"}, "end": {"type": "string", "description": "HH:MM"},
         "label": {"type": "string"},
         "source": {"type": "string", "description": "optional auto task: asic, skills, physics, ib"}},
         "required": ["start", "end", "label"]}},
    {"name": "delete_schedule_block", "description": "Delete the schedule block with this label.",
     "parameters": {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]}},
    {"name": "start_worker", "description": "Start a background Qwen worker on a coding task in one folder.",
     "parameters": {"type": "object", "properties": {
         "task": {"type": "string", "description": "precise task with a 'done when'"},
         "workdir": {"type": "string", "description": "absolute folder path"},
         "allow_run": {"type": "boolean", "description": "allow sandboxed commands (tests)"}},
         "required": ["task", "workdir"]}},
    {"name": "stop_worker", "description": "Ask a running worker job to stop.",
     "parameters": {"type": "object", "properties": {"job_id": {"type": "string"}}, "required": ["job_id"]}},
]
CODE_TOOLS = [
    {"name": "write_file", "description": "Create or overwrite a file in the work folder with the full content.",
     "parameters": {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"]}},
    {"name": "edit_file", "description": "Replace text in a work-folder file. 'old' must match exactly once.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}},
         "required": ["path", "old", "new"]}},
    {"name": "run_command", "description": "Run a shell command in the work folder (sandbox: no network, 3 min).",
     "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
]
NEEDS_OK = {"add_shortcut", "delete_shortcut", "add_schedule_block", "delete_schedule_block",
            "start_worker", "stop_worker", "night_add", "night_start", "write_file", "edit_file", "run_command",
            "remember", "forget", "ask_claude"}
AUTO_OK = {"write_file", "edit_file", "run_command"}  # /auto approves these (work folder only, sandboxed)
_SEARCHER = None


def search_apps(query, dirs=None):
    q = query.lower()
    if dirs is None:
        dirs = [Path("/usr/share/applications"), Path.home() / ".local/share/applications",
                Path("/var/lib/flatpak/exports/share/applications")]
    hits = []
    for d in dirs:
        for f in d.glob("*.desktop"):
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            name = re.search(r"^Name=(.*)$", text, re.M)
            exe = re.search(r"^Exec=(.*)$", text, re.M)
            if not name or not exe or re.search(r"^NoDisplay=true", text, re.M):
                continue
            if q in name.group(1).lower() or q in f.stem.lower() or q in exe.group(1).lower():
                cmd = re.sub(r"\s*%[fFuUick]", "", exe.group(1)).strip()
                cmd = re.sub(r"\s+--$", "", cmd)
                hits.append(f"{name.group(1)} → {cmd}")
    return "\n".join(sorted(set(hits))[:10]) or f"no installed app matches '{query}'"


def command_problem(cmd):
    """None if the command's program exists, else a short reason (checked before asking for approval)."""
    try:
        words = shlex.split(cmd)
    except ValueError:
        return "the command has unbalanced quotes"
    if not words:
        return "the command is empty"
    prog = words[0]
    if prog in ("env", "sh", "bash"):
        return None
    if not (shutil.which(prog) or Path(prog).expanduser().exists()):
        return (f"'{prog}' is not installed or not on PATH. Copy the exact command from search_apps "
                f"(commands are case-sensitive), or use xdg-open for websites/files.")
    return None


def short(path, base=None):
    """~/... path, or relative to base (the work folder) when inside it."""
    p = Path(path)
    if base:
        try:
            return str(p.relative_to(base)) or "."
        except ValueError:
            pass
    return str(p).replace(str(HOME), "~")


def is_hub(path):
    p = Path(path).resolve()
    return any(p == h or h in p.parents for h in HUBS)


def clip(text, limit=OUT_LIMIT):
    return text if len(text) <= limit else text[:limit] + f"\n… (cut, {len(text)} chars total)"


def parse_day(text, today=None):
    today = today or date.today()
    t = (text or "").strip().lower()
    if t in ("", "today"):
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    if t == "yesterday":
        return today - timedelta(days=1)
    return date.fromisoformat(t)


class Refused(Exception):
    pass


class Assistant:
    def __init__(self, ctx):
        """ctx needs: .cfg, .conf (dict), .save_conf(), .reload_all()."""
        self.ctx = ctx
        self.messages = []
        self.pending = []  # [(call_id, name, args)] waiting for y/n
        self.think = False
        self.workdir = None   # Path: coding mode when set
        self.auto = False     # auto-approve AUTO_OK tools in the work folder
        self.undo = []        # [(Path, old text or None)] newest last
        self.changed = []     # files changed this session (Paths)
        self.cancel = False
        self.last_diff = ""   # diff of the last file change (the UI shows it)
        self.plan = []        # [[step, done]] the checklist shown in the sidebar
        self.checkpoints = [] # [(commit sha, label, "HH:MM")] git checkpoints in the work folder
        self.turn_checkpoint = False  # made one already this turn?
        self.session_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.model = "fast"
        self.claude_session = None    # Claude Code session id, resumed on the next call
        self.claude_cost = 0.0        # what the calls would cost on the API (Pro: counts toward limits)
        self.claude_calls = 0
        self.emit = None              # live event callback during advance/answer
        self.stats = {"prompt": 0, "made": 0, "tps": 0.0, "tools": 0, "turn_s": 0.0}

    def reset(self):
        self.messages, self.pending, self.changed, self.undo, self.plan = [], [], [], [], []
        self.checkpoints = []
        self.session_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.claude_session = None
        self.stats.update(prompt=0, made=0, tools=0)

    def set_workdir(self, path):
        """Turn coding mode on for a folder (None turns it off). Returns a note for the UI."""
        if path is None:
            self.workdir, self.auto = None, False
            return "coding mode off"
        p = Path(path).expanduser().resolve()
        if not p.is_dir():
            raise Refused(f"{short(p)} is not a folder")
        if qwen.is_private(p) or p == HOME:
            raise Refused(f"{short(p)} is off limits as a work folder")
        self.workdir = p
        note = f"coding mode: {short(p)}"
        if is_hub(p):
            note += "  (hub folder: every change still needs your y)"
        if not (p / ".git").exists():
            note += "  (not a git repo: /undo is your only way back)"
        return note

    def system_prompt(self):
        code = CODE_MODE.format(wd=self.workdir) if self.workdir else ""
        mem = self.memory_text()
        mem = "\n".join("  " + l for l in mem.splitlines() if l.startswith("- ")) or "  (nothing yet)"
        return SYSTEM.format(today=date.today().strftime("%a %d %b %Y"), time=datetime.now().strftime("%H:%M"),
                             code=code, memory=mem[-MEMORY_LIMIT:])

    def tools(self):
        return TOOLS + (CODE_TOOLS if self.workdir else [])

    def set_model(self, name=None):
        """fast / smart / claude (None = next one). Returns a note for the UI."""
        name = name or MODELS[(MODELS.index(self.model) + 1) % len(MODELS)]
        if name not in MODELS:
            raise Refused(f"models: {', '.join(MODELS)}")
        if name == "claude" and not claude.available():
            raise Refused("Claude Code (`claude`) is not installed")
        self.model = name
        if name != "claude":
            self.think = name == "smart"
        return {"fast": "fast: local Qwen, no thinking",
                "smart": "smart: local Qwen with thinking (slower, better)",
                "claude": "claude: every message goes to Claude Code (uses your Claude limits)"
                          + (" · it may edit files in the work folder (checkpoint first)" if self.workdir else
                             " · read-only")}[name]

    def expand_mentions(self, text):
        """Attach the files named with @path (readable ones only) to the message."""
        parts = []
        for m in MENTION.finditer(text):
            try:
                p = self.resolve(m.group(1) or m.group(2))
            except Refused:
                continue
            if p.is_file() and not any(f'path="{short(p, self.workdir)}"' in x for x in parts):
                body = p.read_text(encoding="utf-8", errors="replace")
                if len(body) > MENTION_LIMIT:
                    body = body[:MENTION_LIMIT] + "\n… (cut; use read_file with offset for the rest)"
                parts.append(f'<file path="{short(p, self.workdir)}">\n{body}\n</file>')
        return text + ("\n\n" + "\n\n".join(parts) if parts else "")

    def ask(self, text):
        if not self.messages:
            self.messages.append({"role": "system", "content": ""})
        self.messages.append({"role": "user", "content": self.expand_mentions(text)})
        self.turn_checkpoint = False

    # ---------- memory ----------

    def memory_path(self):
        return Path(self.ctx.cfg["paths"]["vault"]) / MEMORY_NAME

    def memory_text(self):
        try:
            return self.memory_path().read_text(encoding="utf-8")
        except OSError:
            return ""

    def remember(self, fact):
        fact = " ".join(fact.split())
        if not fact:
            raise Refused("empty fact")
        p = self.memory_path()
        text = self.memory_text() or ("---\ntags: [aglow, system]\n---\n# Agent memory\n\n"
                                       "Facts the Aglow agent (chat view 9) remembers. Edit or delete lines freely.\n\n")
        if f"- {fact}" in text:
            return "already remembered"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text.rstrip("\n") + f"\n- {fact} ({date.today():%b %d})\n", encoding="utf-8")
        return "remembered"

    def forget(self, needle):
        lines = self.memory_text().splitlines()
        keep = [l for l in lines if not (l.startswith("- ") and needle.lower() in l.lower())]
        if len(keep) == len(lines):
            return "nothing matched"
        self.memory_path().write_text("\n".join(keep) + "\n", encoding="utf-8")
        return f"forgot {len(lines) - len(keep)} line(s)"

    # ---------- saved sessions ----------

    def title(self):
        first = next((m["content"] for m in self.messages if m["role"] == "user"), "")
        return aglow.shorten(" ".join(first.split()), 60) or "(empty)"

    def save(self, folder=None):
        if len(self.messages) < 2:
            return None
        folder = Path(folder or CHATS)
        folder.mkdir(parents=True, exist_ok=True)
        data = {"id": self.session_id, "title": self.title(), "saved": datetime.now().isoformat(timespec="seconds"),
                "workdir": str(self.workdir) if self.workdir else None, "messages": self.messages[1:],
                "plan": self.plan, "changed": [str(p) for p in self.changed],
                "checkpoints": self.checkpoints, "stats": self.stats, "model": self.model,
                "claude_session": self.claude_session}
        path = folder / f"{self.session_id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(path)
        return path

    def load(self, session_id, folder=None):
        data = json.loads((Path(folder or CHATS) / f"{session_id}.json").read_text(encoding="utf-8"))
        self.reset()
        self.session_id = data["id"]
        self.messages = [{"role": "system", "content": ""}] + data["messages"]
        self.plan = data.get("plan") or []
        self.changed = [Path(p) for p in data.get("changed") or []]
        self.checkpoints = [tuple(c) for c in data.get("checkpoints") or []]
        self.stats.update(data.get("stats") or {})
        self.claude_session = data.get("claude_session")
        if data.get("model") in MODELS:
            self.model = data["model"]
            self.think = self.model == "smart"
        note = ""
        if data.get("workdir"):
            try:
                note = self.set_workdir(data["workdir"])
            except Refused as e:
                note = f"work folder gone: {e}"
        return note

    # ---------- git checkpoints ----------

    def git(self, *args, env=None, check=True):
        import os
        r = subprocess.run(["git", "-C", str(self.workdir), *args], capture_output=True, text=True,
                           env={**os.environ, **(env or {})}, timeout=60)
        if check and r.returncode != 0:
            raise Refused(f"git {args[0]}: {r.stderr.strip()[:200]}")
        return r.stdout.strip()

    def is_repo(self):
        return bool(self.workdir) and (self.workdir / ".git").exists()

    def checkpoint(self, label):
        """Snapshot the whole work folder (tracked + new files, not ignored ones) as a commit object
        under refs/aglow/, without touching his branch, index or files. Returns the sha or None."""
        if not self.is_repo():
            return None
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
            self.git("add", "-A", env=env)
            tree = self.git("write-tree", env=env)
        head = self.git("rev-parse", "-q", "--verify", "HEAD", check=False)
        sha = self.git("commit-tree", tree, *(["-p", head] if head else []), "-m", f"aglow checkpoint: {label}")
        self.git("update-ref", f"refs/aglow/{self.session_id}-{len(self.checkpoints) + 1}", sha)
        self.checkpoints.append((sha, aglow.shorten(label, 50), datetime.now().strftime("%H:%M")))
        return sha

    def rewind(self, n=None):
        """Put the work folder back to checkpoint n (1-based, default: the last one). Files the agent
        created after it are removed. A checkpoint of the current state is made first, so this can be undone."""
        if not self.checkpoints:
            return "no checkpoints in this chat"
        n = n or len(self.checkpoints)
        sha, label, when = self.checkpoints[n - 1]
        self.checkpoint(f"before rewind to #{n}")
        import tempfile
        before = set(self.git("ls-tree", "-r", "--name-only", sha).splitlines())
        with tempfile.TemporaryDirectory() as d:
            env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
            self.git("read-tree", sha, env=env)
            self.git("checkout-index", "-a", "-f", env=env)
        removed = []
        for p in self.changed:
            rel = short(p, self.workdir)
            if p.exists() and self.workdir in p.parents and rel not in before:
                p.unlink()
                removed.append(rel)
        self.undo = []
        self.messages.append({"role": "user", "content": f"(note: I rewound the folder to checkpoint #{n} '{label}'.)"})
        return f"rewound to #{n} {when} '{label}'" + (f" · removed {', '.join(removed)}" if removed else "")

    def commit(self, message=None):
        """git add -A + commit in the work folder. Without a message Qwen writes one from the diff."""
        if not self.is_repo():
            return "not a git repo"
        if not self.git("status", "--porcelain"):
            return "nothing to commit"
        if not message:
            stat = self.git("diff", "HEAD", "--stat", check=False)
            body = self.git("diff", "HEAD", check=False)[:8000]
            text, _ = qwen.chat(f"Write ONE git commit message line (max 72 chars, imperative, no quotes) for:\n"
                                f"{stat}\n\n{body}", max_tokens=200, think=False, temperature=0.2)
            message = (text.strip().splitlines() or ["Update"])[0].strip("`\"' ")[:72]
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return f"committed: {message}"

    # ---------- talking to Qwen ----------

    def context(self):
        """System prompt (fresh every call) + messages, shortening old tool results to fit the budget."""
        msgs = [dict(m) for m in self.messages]
        msgs[0] = {"role": "system", "content": self.system_prompt()}
        total = sum(len(m.get("content") or "") for m in msgs)
        for m in msgs[1:-8]:  # oldest first, keep the last few intact
            if total <= CONTEXT_BUDGET:
                break
            if m["role"] == "tool" and len(m.get("content") or "") > 400:
                total -= len(m["content"]) - 300
                m["content"] = m["content"][:300] + "\n… (old output shortened)"
        while total > CONTEXT_BUDGET and len(msgs) > 3:  # still too big: drop whole old turns
            cut = next((i for i in range(2, len(msgs)) if msgs[i]["role"] == "user"), None)
            if cut is None:
                break
            total -= sum(len(m.get("content") or "") for m in msgs[1:cut])
            msgs = [msgs[0]] + msgs[cut:]
        return msgs

    def _llm(self, emit=None, tools=True):
        body = {"messages": self.context(), "max_tokens": 8192 if self.workdir else 3072,
                "temperature": 0.3, "chat_template_kwargs": {"enable_thinking": self.think}, "stream": True}
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in self.tools()]
        req = urllib.request.Request(qwen.BASE + "/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        qwen.touch_used()
        content, calls, thought = [], {}, 0
        with urllib.request.urlopen(req, timeout=900) as r:
            for raw in r:
                if self.cancel:
                    break
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    ch = json.loads(data)
                except ValueError:
                    continue
                if ch.get("timings"):
                    t = ch["timings"]
                    self.stats["prompt"] += t.get("prompt_n", 0)
                    self.stats["made"] += t.get("predicted_n", 0)
                    self.stats["tps"] = t.get("predicted_per_second", self.stats["tps"])
                for c in ch.get("choices") or []:
                    d = c.get("delta") or {}
                    if d.get("reasoning_content"):
                        thought += len(d["reasoning_content"])
                        emit and emit(("thinking", thought))
                    if d.get("content"):
                        content.append(d["content"])
                        emit and emit(("delta", d["content"]))
                    for tc in d.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0),
                                                {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                        slot["id"] = tc.get("id") or slot["id"]
                        f = tc.get("function") or {}
                        slot["function"]["name"] += f.get("name") or ""
                        slot["function"]["arguments"] += f.get("arguments") or ""
        qwen.touch_used()
        return {"content": "".join(content), "tool_calls": [calls[i] for i in sorted(calls)]}

    def recent_context(self, limit=4000):
        """The last few chat turns as plain text (no tool output), for handing over to Claude."""
        lines = []
        for m in self.messages[1:]:
            if m["role"] in ("user", "assistant") and (m.get("content") or "").strip():
                who = "User" if m["role"] == "user" else "Qwen"
                lines.append(f"{who}: {' '.join(m['content'].split())[:800]}")
        text = "\n".join(lines)
        return text[-limit:]

    def claude_turn(self, task, mode="ask", context=True):
        """Run Claude Code on a task; streams through self.emit. Returns the answer text."""
        if mode == "edit" and not self.workdir:
            mode = "ask"
        if mode == "edit" and self.is_repo() and not self.turn_checkpoint:
            self.checkpoint("before Claude: " + task)
            self.turn_checkpoint = True
        prompt = task
        if context and not self.claude_session:
            ctx = self.recent_context()
            if ctx:
                prompt = f"Context from the Aglow chat so far:\n{ctx}\n\nTask: {task}"
        emit = self.emit
        emit and emit(("speaker", "claude"))
        header = [False]  # a new "◆ claude" line is needed before text that follows tool steps

        def relay(e):
            if not emit:
                return
            if e[0] == "tool":
                arg = next(iter(e[2].values()), "") if e[2] else ""
                emit(("tool", f"claude·{e[1]}", {"arg": str(arg)}, "done"))
                header[0] = True
            else:
                if header[0]:
                    emit(("speaker", "claude"))
                    header[0] = False
                emit(e)
        cwd = self.workdir or HOME / "Aglow"
        res = claude.run(prompt, cwd, mode, self.claude_session, emit=relay, cancelled=lambda: self.cancel)
        self.claude_session = res.get("session") or self.claude_session
        self.claude_cost += res.get("cost") or 0.0
        self.claude_calls += 1
        if mode == "edit" and self.workdir and self.is_repo():  # files Claude touched
            for f in self.git("status", "--porcelain", check=False).splitlines():
                p = (self.workdir / f[3:].strip()).resolve()
                if p.is_file():
                    self._changed(p)
        return res["text"]

    def advance(self, max_rounds=None, emit=None):
        """Run Qwen until it replies, or until an action needs approval. Returns events:
        ("say", text) · ("tool", name, args, result) · ("confirm", description, detail).
        emit (optional) also gets each event live, plus ("delta", text) and ("thinking", n)."""
        self.cancel = False
        self.emit = emit
        t0 = time.time()
        events = []

        def out(e):
            events.append(e)
            emit and emit(e)
        if self.model == "claude":
            task = next((m["content"] for m in reversed(self.messages) if m["role"] == "user"), "")
            text = self.claude_turn(task, "edit" if self.workdir else "ask")
            self.messages.append({"role": "assistant", "content": text})
            out(("say", text))
            self.stats["turn_s"] = time.time() - t0
            return events
        qwen.start()
        rounds = max_rounds or (25 if self.workdir else 8)
        searches = 0
        for n in range(rounds):
            last = n == rounds - 1
            if last:  # out of rounds: no more tools, it must answer with what it has
                self.messages.append({"role": "user", "content": "(system: no more tools now. Answer with what "
                                      "you found so far, and say what is still unknown.)"})
            msg = self._llm(emit, tools=not last)
            calls = msg.get("tool_calls") or []
            content = (msg.get("content") or "").strip()
            self.messages.append({"role": "assistant", "content": content,
                                  **({"tool_calls": calls} if calls else {})})
            if content:
                out(("say", content))
            if self.cancel:
                out(("say", "(stopped)"))
                break
            if not calls or last:
                break
            for c in calls:
                name = c["function"]["name"]
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                cid = c.get("id") or name
                self.stats["tools"] += 1
                problem = self._precheck(name, args) if name in NEEDS_OK else None
                if name in ("search_notes", "grep"):
                    searches += 1
                    if searches > 4:
                        problem = ("you already searched 4 times this turn. Stop searching: read_file a hit "
                                   "or answer now with what you found (say if nothing fits).")
                if problem:  # tell Qwen to fix it instead of bothering the user
                    out(("tool", name, args, f"rejected: {problem}"))
                    self.messages.append({"role": "tool", "tool_call_id": cid, "content": f"ERROR: {problem}"})
                elif name in NEEDS_OK and not (self.auto and name in AUTO_OK):
                    self.pending.append((cid, name, args))
                else:
                    result = self._safe_run(name, args)
                    out(("tool", name, args, result))
                    self.messages.append({"role": "tool", "tool_call_id": cid, "content": clip(result)})
            if self.pending:
                out(("confirm", self.describe(*self.pending[0][1:]), self.detail(*self.pending[0][1:])))
                break
        self.stats["turn_s"] = time.time() - t0
        return events

    def _safe_run(self, name, args):
        try:
            return self._run(name, args)
        except (Refused, ValueError, KeyError, OSError, subprocess.SubprocessError) as e:
            return f"ERROR: {e}"

    def answer(self, yes, always=False, emit=None):
        """Apply or decline the first pending action. always=True also turns /auto on for
        work-folder edits and commands. Returns (events, more_pending)."""
        self.emit = emit
        if always:
            self.auto = True
        events = []
        while self.pending:
            cid, name, args = self.pending.pop(0)
            if yes:
                result = self._safe_run(name, args)
                events.append(("tool", name, args, result))
            else:
                result = "The user declined this action. Ask what to do instead if unclear."
                events.append(("tool", name, args, "declined"))
            self.messages.append({"role": "tool", "tool_call_id": cid, "content": clip(result)})
            if not (self.pending and self.auto and self.pending[0][1] in AUTO_OK and yes):
                break
        if self.pending:
            events.append(("confirm", self.describe(*self.pending[0][1:]), self.detail(*self.pending[0][1:])))
        return events, bool(self.pending)

    def _changed(self, p):
        if p not in self.changed:
            self.changed.append(p)

    def undo_last(self):
        """Put back the file changed last. Returns a note."""
        if not self.undo:
            return "nothing to undo"
        p, old = self.undo.pop()
        if old is None:
            p.unlink(missing_ok=True)
            note = f"removed new file {short(p)}"
        else:
            p.write_text(old, encoding="utf-8")
            note = f"restored {short(p)}"
        self.messages.append({"role": "user", "content": f"(note: I undid your last change: {note})"})
        return note

    def _precheck(self, name, a):
        conf = self.ctx.conf
        if name == "add_shortcut":
            key = a.get("key") or ""
            if len(key) != 1:
                return "key must be exactly one character"
            if any(s["key"] == key for s in conf["shortcuts"]):
                return f"key '{key}' is already used; pick a free one"
            return command_problem(a.get("cmd") or "")
        if name == "add_schedule_block":
            if not all(re.fullmatch(r"\d{1,2}:\d{2}", a.get(k) or "") for k in ("start", "end")):
                return "start and end must be HH:MM"
        if name == "night_add":
            m = night.TASK.match("- [ ] " + (a.get("line") or "").removeprefix("- [ ] "))
            return night.check(m.group(1), m.group(2)) if m else \
                "bad format; use 'ask :: ...', 'summarize <files> :: ...' or 'work <repo> [run] :: ...'"
        if name == "start_worker":
            wd = Path(a.get("workdir") or "").expanduser()
            if not wd.is_dir():
                return f"folder {wd} does not exist"
        if name in ("write_file", "edit_file"):
            try:
                p = self.resolve(a.get("path") or "", write=True)
            except Refused as e:
                return str(e)
            if name == "edit_file":
                if not p.exists():
                    return f"{short(p)} does not exist; use write_file for new files"
                n = p.read_text(encoding="utf-8", errors="replace").count(a.get("old") or "\0")
                if n != 1 or not a.get("old"):
                    return f"'old' text found {n} times in {short(p)}; read the file and copy it exactly (once)"
        if name == "remember":
            fact = a.get("fact") or ""
            if not fact.strip():
                return "empty fact"
            if re.search(r"password|passwd|api[_ -]?key|token|secret", fact, re.I):
                return "never store passwords, keys or secrets in memory"
        if name == "run_command":
            if not self.workdir:
                return "no work folder; ask him to set one with /cd <folder>"
            if not (a.get("command") or "").strip():
                return "empty command"
        return None

    @staticmethod
    def describe(name, a):
        return {
            "add_shortcut": lambda: f"add shortcut  [{a.get('key')}] {a.get('label')}  →  {a.get('cmd')}",
            "delete_shortcut": lambda: f"delete shortcut [{a.get('key')}]",
            "add_schedule_block": lambda: f"add block {a.get('start')}–{a.get('end')} {a.get('label')}"
                                          + (f" (auto: {a['source']})" if a.get("source") else ""),
            "delete_schedule_block": lambda: f"delete block '{a.get('label')}'",
            "start_worker": lambda: f"start worker in {a.get('workdir')}"
                                    f"{' (can run commands)' if a.get('allow_run') else ''}: {a.get('task')}",
            "stop_worker": lambda: f"stop worker {a.get('job_id')}",
            "night_add": lambda: f"queue for tonight: {a.get('line')}",
            "night_start": lambda: f"start the night shift now (until {a.get('until') or '07:00'})",
            "write_file": lambda: f"write file {a.get('path')} ({len(a.get('content') or '')} chars)",
            "edit_file": lambda: f"edit {a.get('path')}",
            "run_command": lambda: f"run: {a.get('command')}",
            "remember": lambda: f"remember: {a.get('fact')}",
            "forget": lambda: f"forget memory lines with '{a.get('text')}'",
            "ask_claude": lambda: f"hand to Claude Code ({a.get('mode') or 'ask'}, uses your Claude limits): "
                                  f"{aglow.shorten(a.get('task') or '', 140)}",
        }.get(name, lambda: f"{name} {a}")()

    def detail(self, name, a):
        """Extra text shown with an approval: a diff for edits, the folder for commands."""
        try:
            if name == "edit_file":
                p = self.resolve(a["path"], write=True)
                old = p.read_text(encoding="utf-8", errors="replace")
                return diff(old, old.replace(a["old"], a["new"], 1), short(p, self.workdir))
            if name == "write_file":
                p = self.resolve(a["path"], write=True)
                old = p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""
                return diff(old, a["content"], short(p, self.workdir))
            if name == "run_command":
                return f"in {short(self.workdir)} · sandbox: no network, only this folder writable"
        except (Refused, OSError, KeyError):
            pass
        return ""

    # ---------- paths ----------

    def read_roots(self):
        roots = [HOME / "Aglow"]
        try:
            import embed
            roots += embed.config()[0]
        except Exception:
            pass
        if self.workdir:
            roots.append(self.workdir)
        return roots

    def resolve(self, path, write=False):
        """A safe absolute path: never private; reads inside the brain roots or the work folder,
        writes only inside the work folder."""
        p = Path(path or ".").expanduser()
        if not p.is_absolute():
            p = (self.workdir or HOME / "Aglow") / p
        p = p.resolve()
        if qwen.is_private(p):
            raise Refused(f"{short(p)} is private and off limits")
        if write:
            if not self.workdir:
                raise Refused("no work folder: he must turn on coding mode with /cd <folder>")
            if not (p == self.workdir or self.workdir in p.parents):
                raise Refused(f"{short(p)} is outside the work folder {short(self.workdir)}")
            if ".git" in p.parts:
                raise Refused("never write inside .git")
            return p
        if not any(p == r or r in p.parents for r in self.read_roots()):
            raise Refused(f"{short(p)} is outside the folders I may read")
        return p

    # ---------- tools ----------

    def _run(self, name, a):
        ctx, today = self.ctx, date.today()
        if name == "search_notes":
            return search_notes(a["query"], a.get("k") or 6)
        if name == "read_file":
            p = self.resolve(a["path"])
            if p.is_dir():
                return self._run("list_dir", {"path": str(p)})
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            off, lim = max(1, a.get("offset") or 1), min(a.get("limit") or 200, 400)
            chunk = lines[off - 1: off - 1 + lim]
            more = f"\n… ({len(lines)} lines total; read on with offset={off + lim})" if off - 1 + lim < len(lines) else ""
            return f"{short(p)}\n" + "\n".join(f"{i:5} {l}" for i, l in enumerate(chunk, off)) + more
        if name == "list_dir":
            p = self.resolve(a.get("path") or str(self.workdir or HOME / "Aglow"))
            items = [x for x in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
                     if not x.name.startswith(".") and not qwen.is_private(x)]
            return f"{short(p)}/\n" + ("\n".join(x.name + ("/" if x.is_dir() else "") for x in items[:200]) or "(empty)")
        if name == "grep":
            p = self.resolve(a.get("path") or str(self.workdir or HOME / "Aglow"))
            cmd = ["rg", "-n", "-S", "--max-count", "5", "--max-columns", "200", "-e", a["pattern"], str(p)]
            if a.get("glob"):
                cmd[1:1] = ["-g", a["glob"]]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            lines = [l for l in r.stdout.splitlines() if not qwen.is_private(Path(l.split(":", 1)[0]))]
            return clip("\n".join(short(l) for l in lines[:80]), 5000) or "no matches"
        if name == "get_day":
            day = parse_day(a.get("date"), today)
            ds, _ = aglow.read_deadlines(ctx.cfg, today)
            hits = [d for d in ds if d.start <= day <= d.end]
            own = day.isoformat() in ctx.conf.get("days", {})
            lines = [f"{day:%A %d %b %Y}", "deadlines: " + ("; ".join(("★ " if d.star else "") + d.milestone
                                                                       for d in hits) or "none"),
                     f"schedule{'' if own else ' (everyday template)'}:"]
            lines += [f"  {b['start']}-{b['end']} {b['label']}" for b in aglow.day_schedule(ctx.conf, day)]
            return "\n".join(lines)
        if name in ("write_file", "edit_file", "run_command") and not self.turn_checkpoint and self.is_repo():
            last = next((m["content"] for m in reversed(self.messages) if m["role"] == "user"), "")
            self.checkpoint(last)
            self.turn_checkpoint = True
        if name == "ask_claude":
            text = self.claude_turn(a["task"], a.get("mode") or "ask", context=False)
            return "Claude Code answered (he saw it too):\n" + text
        if name == "plan":
            done = set(a.get("done") or [])
            self.plan = [[str(s), i in done] for i, s in enumerate(a.get("steps") or [], 1)]
            return "plan: " + " | ".join(("[x] " if d else "[ ] ") + s for s, d in self.plan)
        if name == "remember":
            return self.remember(a["fact"])
        if name == "forget":
            return self.forget(a["text"])
        if name == "write_file":
            p = self.resolve(a["path"], write=True)
            old = p.read_text(encoding="utf-8", errors="replace") if p.exists() else None
            self.undo.append((p, old))
            self.last_diff = diff(old or "", a["content"], short(p, self.workdir), limit=40)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(a["content"], encoding="utf-8")
            self._changed(p)
            return f"wrote {short(p, self.workdir)} ({len(a['content'].splitlines())} lines)"
        if name == "edit_file":
            p = self.resolve(a["path"], write=True)
            text = p.read_text(encoding="utf-8")
            if text.count(a["old"]) != 1:
                raise Refused(f"'old' text found {text.count(a['old'])} times; it must match exactly once")
            self.undo.append((p, text))
            self.last_diff = diff(text, text.replace(a["old"], a["new"], 1), short(p, self.workdir), limit=40)
            p.write_text(text.replace(a["old"], a["new"], 1), encoding="utf-8")
            self._changed(p)
            return f"edited {short(p, self.workdir)}"
        if name == "run_command":
            if not self.workdir:
                raise Refused("no work folder")
            job = {"workdir": str(self.workdir), "read_dirs": []}
            try:
                r = subprocess.run(worker.sandbox_cmd(a["command"], job), capture_output=True, text=True,
                                   timeout=RUN_TIMEOUT)
            except subprocess.TimeoutExpired:
                return f"timed out after {RUN_TIMEOUT}s"
            out = (r.stdout + r.stderr).strip()
            if len(out) > OUT_LIMIT:  # keep the end: errors and test summaries live there
                out = "… (start cut)\n" + out[-OUT_LIMIT:]
            return f"exit code {r.returncode}\n{out}"
        if name == "get_today":
            return "\n".join(aglow.build_brief(ctx.cfg, today))
        if name == "get_deadlines":
            ds, _ = aglow.read_deadlines(ctx.cfg, today)
            upcoming = [d for d in ds if d.end >= today][: a.get("n") or 10]
            return "\n".join(f"{(d.start - today).days}d {d.start:%b %d}: {d.milestone}"
                             for d in upcoming) or "none"
        if name == "get_schedule":
            return "\n".join(f"{b['start']}-{b['end']} {b['label']}" for b in aglow.day_schedule(ctx.conf))
        if name == "get_shortcuts":
            return "\n".join(f"[{s['key']}] {s['label']} → {s['cmd']}" for s in ctx.conf["shortcuts"]) or "none"
        if name == "search_apps":
            return search_apps(a["query"])
        if name == "check_command":
            return shutil.which(a["name"]) or "not found"
        if name == "list_jobs":
            return worker.list_jobs()
        if name == "job_report":
            return worker.show(a["job_id"], tail=12)
        if name == "capture":
            aglow.capture(ctx.cfg, a["text"], today)
            ctx.reload_all()
            return "captured"
        if name == "message_worker":
            worker.send_message(a["job_id"], a["text"], sender="chat")
            return "message sent; the worker reads it before its next step"
        if name == "add_shortcut":
            key = (a.get("key") or "")[:1]
            if not key or any(s["key"] == key for s in ctx.conf["shortcuts"]):
                return f"key '{key}' is empty or already used; pick another"
            ctx.conf["shortcuts"].append({"key": key, "label": a.get("label") or a["cmd"], "cmd": a["cmd"]})
            ctx.save_conf(); ctx.reload_all()
            return f"added [{key}]"
        if name == "delete_shortcut":
            before = len(ctx.conf["shortcuts"])
            ctx.conf["shortcuts"] = [s for s in ctx.conf["shortcuts"] if s["key"] != a["key"]]
            ctx.save_conf(); ctx.reload_all()
            return "deleted" if len(ctx.conf["shortcuts"]) < before else "no such key"
        if name == "add_schedule_block":
            for t in (a["start"], a["end"]):
                if not re.fullmatch(r"\d{1,2}:\d{2}", t):
                    return "times must be HH:MM"
            src = a.get("source") if a.get("source") in ("asic", "skills", "physics", "ib") else ""
            aglow.day_schedule(ctx.conf).append({"start": a["start"].zfill(5), "end": a["end"].zfill(5),
                                         "label": a["label"], "source": src})
            aglow.day_schedule(ctx.conf).sort(key=lambda b: b["start"])
            ctx.save_conf(); ctx.reload_all()
            return "added"
        if name == "delete_schedule_block":
            blocks = aglow.day_schedule(ctx.conf)
            before = len(blocks)
            blocks[:] = [b for b in blocks if b["label"] != a["label"]]
            ctx.save_conf(); ctx.reload_all()
            return "deleted" if len(blocks) < before else "no block with that label"
        if name == "start_worker":
            jid = worker.new_job(a["task"], a["workdir"], [], bool(a.get("allow_run")), 40, origin="chat")
            ctx.reload_all()
            return f"started job {jid}"
        if name == "night_status":
            return night.status() + "\n" + ("\n".join(night.pending()) or "(queue empty)")
        if name == "night_add":
            return "queued: " + night.add(a["line"])
        if name == "night_start":
            return night.start(a.get("until") or "07:00")
        if name == "stop_worker":
            worker.request_stop(a["job_id"])
            return "stop requested; it stops before its next step"
        return f"unknown tool {name}"


def diff(old, new, name, limit=80):
    lines = list(difflib.unified_diff(old.splitlines(), new.splitlines(), f"a/{name}", f"b/{name}",
                                      lineterm="", n=2))
    if len(lines) > limit:
        lines = lines[:limit] + [f"… ({len(lines) - limit} more diff lines)"]
    return "\n".join(lines) or "(no change)"


def list_sessions(n=15, folder=None):
    """[(id, title, saved, workdir)] newest first."""
    out = []
    for f in sorted(Path(folder or CHATS).glob("*.json"), reverse=True)[:n]:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            out.append((d["id"], d.get("title", ""), d.get("saved", ""), d.get("workdir")))
        except (OSError, ValueError, KeyError):
            continue
    return out


def search_notes(query, k=6):
    """Hybrid brain search, formatted for Qwen. Reuses one Searcher (index kept in memory)."""
    global _SEARCHER
    import embed
    if _SEARCHER is None:
        _SEARCHER = embed.Searcher()
    res = _SEARCHER.search(query, k=k)
    if not res:
        return "no notes found"
    out = [f"{short(p)}  [{how}]\n    {snip}" for _, p, snip, how in res]
    return "\n".join(out) + (f"\n({_SEARCHER.note})" if _SEARCHER.note else "")


class _CliCtx:
    def __init__(self):
        self.cfg = aglow.load_config()
        conf = Path(__file__).resolve().parent / "tui.json"
        self.conf = json.loads(conf.read_text(encoding="utf-8"))

    def save_conf(self):
        pass

    def reload_all(self):
        pass


def main():
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        print("usage: aglow ask <question about your notes, plans or projects>")
        return 1
    a = Assistant(_CliCtx())
    a.ask(q + "\n\n(Answer from my notes; list the files you used at the end.)")
    shown = []

    def emit(e):
        if e[0] == "delta":
            print(e[1], end="", flush=True)
            shown.append(e[1])
        elif e[0] == "tool":
            arg = next(iter(e[2].values()), "") if e[2] else ""
            print(f"\033[2m  ⚙ {e[1]} {str(arg)[:60]}\033[0m", flush=True)
    events = a.advance(emit=emit)
    while a.pending:  # one-shot mode never changes anything
        events, _ = a.answer(False)
        events += a.advance(emit=emit)
    print(f"\n\033[2m[{a.stats['made']} tokens · {a.stats['tps']:.0f} t/s · {a.stats['turn_s']:.0f}s]\033[0m")
    return 0


if __name__ == "__main__":
    sys.exit(main())
