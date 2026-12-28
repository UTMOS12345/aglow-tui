#!/usr/bin/env python3
"""Control: everything the agent can see and change in Aglow. One layer for Qwen, for Claude and for the terminal.

Every tool call has a level (`level(name, args)`):
  look   only reads: runs at once
  do     changes something of Aglow's own that `undo` puts back exactly: runs at once and is shown
  ask    changes his plans or starts something: he says y/n first
  hard   leaves the laptop, costs his Claude limits, throws away or publishes: always y/n, in every trust mode
Trust modes: "ask" (every change asks) · "normal" · "full" (only `hard` asks).

Rules that code keeps, whatever a model says:
  - private folders do not exist for it; the hubs (folders under `hubs` in the settings) are read-only here
  - generated files, the card files and the memory log are changed only through their own tools
  - an answer on a card and a reflection must be HIS words: they have to stand in what he typed
  - text he did not write is marked as added by AI in his notes
  - old late school tasks are only counted: he dropped them on purpose
"""

import json
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import threading
import time
from collections import namedtuple
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow   # noqa: E402
import memory  # noqa: E402
import night   # noqa: E402
import qwen    # noqa: E402
import recall  # noqa: E402
import work as worklog  # noqa: E402
import worker  # noqa: E402

HOME = Path.home()
LOOK, DO, ASK, HARD = "look", "do", "ask", "hard"
TRUST = ("ask", "normal", "full")
JOURNAL = qwen.STATE / "journal"
KEEP = 200                       # changes that can still be undone
MEMORY_NAME = "99_System/Agent memory.md"   # in the vault: facts the agent remembers (he can edit it)
MEMORY_HEAD = ("---\ntags: [aglow, system]\n---\n# Agent memory\n\n"
               "Facts the Aglow agent (chat view 9) remembers. Edit or delete lines freely.\n\n")
SOURCES = ("main", "skills", "physics", "ib")
AI_NOTE = "> [!note] Added by AI"
SYNC_LIMIT = 420                 # seconds the chat waits for ManageBac

Signal = namedtuple("Signal", "key text ask")     # ask = what he can send with one number


class Refused(Exception):
    """A rule says no. The message tells the model what to do instead."""


def _obj(required="", **props):
    return {"type": "object", "properties": props, **({"required": required.split()} if required else {})}


def _s(about="", *choices):
    return {"type": "string", **({"description": about} if about else {}), **({"enum": list(choices)} if choices else {})}


def _i(about):
    return {"type": "integer", "description": about}


def _b(about):
    return {"type": "boolean", "description": about}


VIEWS_TEXT = "today | day | work | history | deadlines | ib | projects | physics | inbox | cards | drafts | night | workers | shortcuts | dashboard | health | changes"
TOOLS = [
    {"name": "recall", "description": (
        "Search his whole second brain (vault, plans, projects, daily notes, old chats) by "
        "meaning and words. Gives whole passages with file, line and date. Use it before you answer anything about his notes, plans, projects or past."),
     "parameters": _obj("query", query=_s("a question or words"),
                        where=_s("optional: one part of the brain, or a folder path", *recall.WHERE, "chats"),
                        since=_s("optional YYYY-MM-DD"), until=_s("optional YYYY-MM-DD"), k=_i("passages, default 4, at most 6"))},
    {"name": "read_file", "description": (
        "Read a note or a file: by path, or by the note's name as in a [[link]]. With section only that heading's part. Lines are numbered."),
     "parameters": _obj("path", path=_s("path or note name"), section=_s("optional heading"), offset=_i("first line, default 1"), limit=_i("lines, default 200"))},
    {"name": "links", "description": "What a note links to and which notes link to it. Good for finding connected ideas.",
     "parameters": _obj("note", note=_s("note name or path"))},
    {"name": "list_dir", "description": "List a folder (default: the work folder).", "parameters": _obj(path=_s())},
    {"name": "grep", "description": "Find a regex in files under a folder (default: the work folder). Returns file:line: text.",
     "parameters": _obj("pattern", pattern=_s(), path=_s(), glob=_s("optional file filter, e.g. *.py"))},
    {"name": "look", "description": (
        "The live state of Aglow. today = now, plan, focus, what waits. day = schedule, plan and log of any date. work = planned and real hours, next steps. history = what he did from since to until. "
        "ib = marks, targets, coming work. cards = spaced repetition. drafts = converted notes that wait. changes = what you changed (for undo)."),
     "parameters": _obj("what", what=_s("", *VIEWS_TEXT.split(" | ")), date=_s("YYYY-MM-DD, today, tomorrow, yesterday"),
                        since=_s("for history"), until=_s("for history"), n=_i("how many, for deadlines"))},
    {"name": "plan", "description": "Your step checklist for a task with 3 or more steps. Send all steps every time; done = numbers of finished steps.",
     "parameters": _obj("steps", steps={"type": "array", "items": {"type": "string"}}, done={"type": "array", "items": {"type": "integer"}})},
    {"name": "search_apps", "description": "Search installed apps and commands by name; returns the exact launch command.",
     "parameters": _obj("query", query=_s())},
    {"name": "capture", "description": "Save an idea or task to the inbox.", "parameters": _obj("text", text=_s())},
    {"name": "inbox", "description": "Work on an open inbox item: tick it, or file it (its text goes into a note and the item is ticked with a link).",
     "parameters": _obj("action item", action=_s("", "tick", "file"), item=_s("words from the item"), note=_s("for file: note name"), heading=_s("for file: heading in it"))},
    {"name": "schedule", "description": (
        "Change the time blocks of ONE day (default today): tick a finished block (goes to the work log), add, move (new time or name), remove. "
        "every_day=true changes the everyday template instead. Only change what he asked for."),
     "parameters": _obj("action label", action=_s("", "tick", "add", "move", "remove"), label=_s("name of the block"), start=_s("HH:MM"), end=_s("HH:MM"),
                        new_label=_s(), date=_s("YYYY-MM-DD, tomorrow"), every_day=_b("the template, not one day"),
                        source=_s("auto task shown in the block", *SOURCES))},
    {"name": "work", "description": (
        "His work log: what he really did. start = start the clock for a block (no label: the block of now). end = end the running block, or write down another one (label): "
        "result done / part / no, and did, stuck, next as he told you (empty if he said nothing). note = one line into the log. must = the one thing that must happen that day. "
        "late = a new plan for the rest of today, only when he asks for it. See it with look work."),
     "parameters": _obj("action", action=_s("", "start", "end", "note", "must", "late"), label=_s("name of the block"), result=_s("", "done", "part", "no"), did=_s(), stuck=_s(),
                        next=_s("his next step in this area"), start=_s("HH:MM, only if he says when he really began"), end=_s("HH:MM, only if he says when he really stopped"),
                        text=_s("for note and must"), date=_s("default today"))},
    {"name": "daily", "description": (
        "Write into the daily note. focus = today's top 3 (replaces the old focus). went_well / change_tomorrow / diary = only his own words, copied from his message."),
     "parameters": _obj("part text", part=_s("", "focus", "went_well", "change_tomorrow", "diary"), text=_s(), date=_s("default today"))},
    {"name": "note", "description": (
        "Write in the vault. create = new note (title, folder, text). append = add text at the end of a note or under a heading. "
        "edit = replace old by new (old must stand there exactly once; also for ticking a box). move = other folder or new title (links follow). "
        "archive = put it away. Obsidian markdown, [[links]] to other notes."),
     "parameters": _obj("action note", action=_s("", "create", "append", "edit", "move", "archive"), note=_s("title or name"), text=_s("for create and append"),
                        folder=_s("in the vault, e.g. 03_Knowledge/Physics"), heading=_s("for append"), old=_s("for edit"), new=_s("for edit"), title=_s("for move: new title"))},
    {"name": "card", "description": (
        "Add a spaced-repetition question (one idea: why, when, what changes) or a redo problem. He writes the answer himself in view =. "
        "answer only if he said it in this chat, letter by letter."),
     "parameters": _obj("question", question=_s(), kind=_s("", *memory.SECONDS), topic=_s("his subject, for example Physics or History"), source=_s("Note name#Heading"), answer=_s("only his own words"))},
    {"name": "remember", "description": "Keep a lasting fact about him, his tools or his projects in your memory.", "parameters": _obj("fact", fact=_s())},
    {"name": "forget", "description": "Remove memory lines that contain this text.", "parameters": _obj("text", text=_s())},
    {"name": "shortcut", "description": "The shortcut menu (space + key): run one, add one (key = 1 free character, cmd from search_apps, websites: xdg-open https://…), remove one.",
     "parameters": _obj("action", action=_s("", "run", "add", "remove"), key=_s("one character"), label=_s(), cmd=_s("shell command"))},
    {"name": "open", "description": (
        "Show him something: a view of Aglow (dash, schedule, countdown, maker, ib, agents, inbox, shortcuts, calendar, notes, memory), 'review' = start today's cards, "
        "a note (opens in Obsidian), or a web address."),
     "parameters": _obj("what", what=_s())},
    {"name": "dashboard", "description": "Add or remove a panel of the dashboard (schedule, countdown, maker, ib, calendar, stats, inbox, agents, shortcuts, notes, repeat, …), or put the standard layout back.",
     "parameters": _obj("action", action=_s("", "add", "remove", "reset"), panel=_s())},
    {"name": "system", "description": (
        "ib_sync = fetch new grades and tasks from ManageBac now (about 2 min, waits for the result). refresh = renew Home.md and the daily brief. "
        "deadlines_file = renew the calendar file. reindex = search index. broken_links = check [[links]]. reminder = time of the cards reminder (value HH:MM or off). "
        "stop_qwen = free the graphics memory after this chat."),
     "parameters": _obj("action", action=_s("", "ib_sync", "refresh", "deadlines_file", "reindex", "broken_links", "reminder", "stop_qwen"), value=_s())},
    {"name": "convert", "description": (
        "The note converter. start = convert the files in the drop folder. approve = file a draft (note = title or number from look drafts). reject = write it again (reason). "
        "drop = throw a draft away. make = summary, cards or practice questions from a note (kind)."),
     "parameters": _obj("action", action=_s("", "start", "approve", "reject", "drop", "make"), note=_s(), folder=_s("for approve"), reason=_s("for reject"),
                        kind=_s("for make", "summary", "cards", "practice"))},
    {"name": "night", "description": (
        "The night shift. add = queue a task: 'ask :: <prompt>', 'ask <files> :: <prompt>', 'summarize <files> :: <focus>', "
        "'work <git folder> run :: <task with a done-when>'. remove = take a queued task out. start / stop the shift."),
     "parameters": _obj("action", action=_s("", "add", "remove", "start", "stop"), task=_s("for add and remove"), until=_s("HH:MM, default 07:00"))},
    {"name": "worker", "description": "Background coding worker (local Qwen, one folder, sandbox): start a task, message or stop a running one, report = status and result.",
     "parameters": _obj("action", action=_s("", "start", "message", "stop", "report"), task=_s("for start: precise, with a 'done when'"), folder=_s(), allow_run=_b("may run tests in the sandbox"),
                        job=_s("job id"), text=_s("for message"))},
    {"name": "aglow_code", "description": (
        "Change Aglow's own program. start = make a safe copy and turn coding mode on in it (then edit files there as usual). check = run all tests in the copy. "
        "merge = bring the tested change into Aglow. drop = throw the copy away."),
     "parameters": _obj("action", action=_s("", "start", "check", "merge", "drop"), task=_s("for start: what should change"))},
    {"name": "undo", "description": "Take back your last change (or the last n).", "parameters": _obj(n=_i("default 1"))},
]
NAMES = {t["name"] for t in TOOLS}
VIEW_NAMES = ("dash", "schedule", "countdown", "maker", "ib", "agents", "inbox", "shortcuts", "chat", "calendar", "notes", "memory", "review")
SAME_VIEW = {"dashboard": "dash", "home": "dash", "deadlines": "countdown", "projects": "maker", "grades": "ib", "workers": "agents", "night": "agents",
             "cards": "memory", "drafts": "notes", "converter": "notes", "day": "schedule", "month": "calendar"}
WAITS = {"ib_sync": "fetching from ManageBac, about 2 minutes", "make": "Qwen reads the note, about a minute", "check": "running all tests, about a minute"}


def level(name, a, control=None):
    """How much this call may do without asking."""
    action = a.get("action")
    if name in ("recall", "read_file", "links", "list_dir", "grep", "look", "plan", "search_apps"):
        return LOOK
    if name == "schedule":
        if action == "tick":
            return DO
        clash = control and action == "add" and control.overlaps(a)
        return ASK if action != "add" or a.get("every_day") or clash else DO
    if name == "note":
        return ASK if action in ("move", "archive") or (control and control.careful(a)) else DO
    if name == "shortcut":
        return DO if action == "run" else ASK
    if name == "open":
        return HARD if re.match(r"\w+://|www\.", a.get("what") or "") else LOOK
    if name == "dashboard":
        return DO
    if name == "system":
        return ASK if action == "reminder" else DO if action != "broken_links" else LOOK
    if name == "convert":
        return DO if action == "make" else ASK if action == "approve" else HARD
    if name == "night":
        return ASK if action in ("start", "stop") or (a.get("task") or "").lstrip("- []").startswith("work") else DO
    if name == "worker":
        return LOOK if action == "report" else DO if action == "message" else ASK
    if name == "aglow_code":
        return HARD if action in ("merge", "drop") else DO
    if name == "work":
        return ASK if action == "late" else DO
    if name in ("capture", "inbox", "daily", "card", "remember", "forget", "undo"):
        return DO
    return HARD


def asks(lvl, trust="normal"):
    return {LOOK: False, DO: trust == "ask", ASK: trust != "full", HARD: True}[lvl]


# ---------- small helpers ----------

def short(path):
    return str(path).replace(str(HOME), "~")


def words_of(text):
    return re.sub(r"[\W_]+", " ", text or "").strip().lower()


def clock(text):
    """'17', '5pm', '17.30', '7:5' -> '17:00' …; None if it is no time."""
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.h](\d{1,2}))?\s*(am|pm)?\s*", str(text or "").lower())
    if not m:
        return None
    h, mi = int(m[1]), int(m[2] or 0)
    if m[3]:
        if not 1 <= h <= 12:
            return None
        h = h % 12 + (12 if m[3] == "pm" else 0)
    return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else None


def minutes(t):
    h, m = map(int, t.split(":"))
    return h * 60 + m


def span(b):
    s, e = minutes(b["start"]), minutes(b["end"])
    return s, e if e > s else e + 24 * 60


def parse_day(text, today=None):
    today = today or date.today()
    t = (text or "").strip().lower()
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    if t in ("", "today"):
        return today
    if t in ("tomorrow", "yesterday"):
        return today + timedelta(days=1 if t == "tomorrow" else -1)
    if t in names or t in [n[:3] for n in names]:
        return today + timedelta(days=([n[:3] for n in names].index(t[:3]) - today.weekday()) % 7)
    try:
        return date.fromisoformat(t)
    except ValueError:
        raise Refused(f"“{text}” is not a date; use YYYY-MM-DD, today, tomorrow, yesterday or a weekday") from None


def pick(name, options, what):
    """The one option he means: exact, then beginning, then a piece of it, then all words."""
    want = words_of(name)
    if want:
        for test in (lambda o: words_of(o) == want, lambda o: words_of(o).startswith(want), lambda o: want in words_of(o),
                     lambda o: set(want.split()) <= set(words_of(o).split())):
            hits = [i for i, o in enumerate(options) if test(o)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                raise Refused(f"{len(hits)} {what}s fit “{name}”: " + " · ".join(aglow.shorten(options[i], 60) for i in hits[:8]))
    raise Refused(f"no {what} fits “{name}”. There are: " + (" · ".join(aglow.shorten(o, 50) for o in options[:20]) or "none"))


def search_apps(query, dirs=None):
    q = query.lower()
    if dirs is None:
        dirs = [Path("/usr/share/applications"), HOME / ".local/share/applications", Path("/var/lib/flatpak/exports/share/applications")]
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
            if q in name[1].lower() or q in f.stem.lower() or q in exe[1].lower():
                cmd = re.sub(r"\s*%[fFuUick]", "", exe[1]).strip()
                hits.append(f"{name[1]} → {re.sub(r'\s+--$', '', cmd)}")
    if re.fullmatch(r"[\w.+-]+", query) and shutil.which(query):
        hits.append(f"command {query} → {shutil.which(query)}")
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


# ---------- the journal: every change can be taken back ----------

class Change:
    """Collects what one action touches. Files are remembered before they are written."""

    def __init__(self, control, what):
        self.control, self.what, self.files, self.values, self.work = control, what, {}, [], []

    def file(self, path):
        path = Path(path).resolve()
        self.files.setdefault(path, aglow.read(path))
        return path

    def write(self, path, text):
        path = self.file(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        aglow.write_safe(path, text)

    def value(self, store, keys, new):
        """Set a value in tui.json ("conf"). The file is read again first: Claude may have changed it."""
        path = self.control.ctx.stores[store]
        data = json.loads(aglow.read(path) or "{}")
        spot = data
        for key in keys[:-1]:
            spot = spot.setdefault(key, {})
        old = spot.get(keys[-1])
        if new is None:
            spot.pop(keys[-1], None)
        else:
            spot[keys[-1]] = new
        path.parent.mkdir(parents=True, exist_ok=True)
        aglow.write_safe(path, json.dumps(data, indent=2, ensure_ascii=False))
        self.control.ctx.adopt(store, data)
        self.values.append([store, list(keys), old, new])

    def log(self, day, n):
        """A line in the work log. That file only grows, so undo adds a line, too."""
        self.work.append([day.isoformat(), n])

    def entry(self):
        files = [[str(p), before, aglow.read(p)] for p, before in self.files.items()]
        return {"id": datetime.now().strftime("%Y%m%d-%H%M%S-%f-") + secrets.token_hex(2), "when": datetime.now().isoformat(timespec="seconds"),
                "what": self.what, "by": self.control.speaker, "files": [f for f in files if f[1] != f[2]], "values": self.values, "work": self.work}


class Journal:
    def __init__(self, folder=None):
        self.folder = Path(folder or JOURNAL)

    def save(self, entry):
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / f"{entry['id']}.json"
        aglow.write_safe(path, json.dumps(entry, ensure_ascii=False))
        path.chmod(0o600)
        for old in sorted(self.folder.glob("*.json"))[:-KEEP]:
            old.unlink(missing_ok=True)

    def entries(self, n=20):
        out = []
        for f in sorted(self.folder.glob("*.json"), reverse=True):
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
            if len(out) >= n:
                break
        return out

    def undo(self, ctx, n=1):
        """Take back the last n changes, newest first. What he changed since then stays; a clash leaves everything as it is."""
        said = []
        for e in [e for e in self.entries(KEEP) if not e.get("undone")][:n]:
            try:
                self._back(ctx, e)
            except Refused as no:
                if not said:
                    raise
                said.append(f"but not further: {no}")
                break
            e["undone"] = datetime.now().isoformat(timespec="seconds")
            self.save(e)
            said.append(f"taken back: {e['what']}")
        return said

    @staticmethod
    def _back(ctx, e):
        plan = []
        for path, before, after in e["files"]:
            p, now = Path(path), aglow.read(Path(path))
            if now == after:
                plan.append((p, before))
            elif now is not None and before is not None and after is not None:
                import convert
                mixed = convert.three_way(now.encode(), after.encode(), before.encode())      # keep what he wrote since then
                if mixed is None:
                    raise Refused(f"{p.name} changed in the same place since then, so “{e['what']}” stays")
                plan.append((p, mixed.decode()))
            else:
                raise Refused(f"{p.name} was moved or deleted since then, so “{e['what']}” stays")
        stores = {}
        for store, keys, before, after in reversed(e["values"]):
            data = stores.setdefault(store, json.loads(aglow.read(ctx.stores[store]) or "{}"))
            spot = data
            for key in keys[:-1]:
                spot = spot.setdefault(key, {})
            if spot.get(keys[-1]) != after:
                raise Refused(f"{' '.join(keys)} was changed again since then, so “{e['what']}” stays")
            if before is None:
                spot.pop(keys[-1], None)
            else:
                spot[keys[-1]] = before
        for p, text in plan:                       # everything fits: now write
            if text is None:
                p.unlink(missing_ok=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                aglow.write_safe(p, text)
        for store, data in stores.items():
            aglow.write_safe(ctx.stores[store], json.dumps(data, indent=2, ensure_ascii=False))
            ctx.adopt(store, data)
        live = {x.get("n") for x in worklog.read_events(ctx.cfg)[0]} if e.get("work") else set()
        for day, n in reversed(e.get("work", [])):
            if n in live:                          # else he took it back himself (key u in the schedule)
                memory.append(worklog.log_path(ctx.cfg), {"undo": n})
                worklog.write_note(ctx.cfg, date.fromisoformat(day))


# ---------- the control layer ----------

class Control:
    """ctx: .cfg · .conf (tui.json) · .stores {"conf": Path} · .adopt(store, data) · .reload_all() · .ui(what, **args)"""

    def __init__(self, ctx, brain=None, journal=None, said=lambda: ""):
        self.ctx, self.said = ctx, said           # said() = everything he typed in this chat
        self._brain = brain
        self.journal = journal or Journal()
        self.lock = threading.RLock()             # the chat and Claude's bridge never write at the same time
        self.speaker = "qwen"
        self.cancelled = lambda: False
        self.workdir = None                       # set by the assistant in coding mode
        self.coder = None                         # selfcode.Copy, when Aglow's own code is being changed
        self.steps = []

    @property
    def brain(self):
        if self._brain is None:
            self._brain = recall.Brain()
        return self._brain

    @property
    def vault(self):
        return Path(self.ctx.cfg["paths"]["vault"])

    @contextmanager
    def change(self, what):
        with self.lock:
            c = Change(self, what)
            try:
                yield c
            finally:                              # also when it breaks in the middle: then the half can be taken back
                e = c.entry()
                if e["files"] or e["values"] or e["work"]:
                    self.journal.save(e)
                    if self._brain:
                        self._brain.searcher.time = min(self._brain.searcher.time, 1)       # new text is found at once
        self.ctx.reload_all()                     # after the lock: the dashboard's own thread may be waiting for it

    # ---------- his words ----------

    def his_words(self, text):
        want = words_of(text)
        return bool(want) and want in words_of(self.said())

    def from_him(self, text):
        """Did he say this, more or less? (Shortened or put in another order is fine, invented is not.)"""
        want, said = {w for w in words_of(text).split() if len(w) > 3}, set(words_of(self.said()).split())
        return not want or len(want & said) >= 2 * len(want) / 3

    # ---------- where it may write ----------

    def writable(self, path):
        """The path inside the vault, or Refused with the right way to do it."""
        p = Path(path).resolve()
        root = self.vault.resolve()
        if qwen.is_private(p) or "06_Private" in p.parts:
            raise Refused("that folder is private and off limits")
        if root not in p.parents:
            raise Refused(f"{short(p)} is not in the vault. The hubs (his plan folders) are read-only for me")
        rel = p.relative_to(root)
        top = rel.parts[0]
        for test, why in [
                (rel.as_posix() == "Home.md", "Home.md is generated: use system refresh"),
                (rel.as_posix() == MEMORY_NAME, "use remember and forget for your memory"),
                (rel.as_posix() == "99_System/Night queue.md", "use the night tool for the queue"),
                (rel.as_posix().startswith("02_Areas/Memory/"), "cards are changed with the card tool; he writes the answers himself in view ="),
                (top == "01_Daily", "use the daily tool for daily notes"),
                (rel.as_posix().startswith("00_Inbox/converted"), "a draft of the converter: use convert, or he edits it himself"),
                (top == "99_System" and rel.as_posix() != "99_System/Converter rules.md", "99_System belongs to the program"),
                (top.startswith(".") or "_export" in rel.parts or "_study" in rel.parts, "that folder is generated"),
                (p.suffix != ".md", "I only write .md notes in the vault")]:
            if test:
                raise Refused(why)
        return p

    def careful(self, a):
        """Notes that are plans: he decides about every change in them."""
        try:
            return self.find(a.get("note") or "").name == Path(self.ctx.cfg["paths"].get("physics_plan", "")).name
        except (Refused, KeyError):
            return False

    def read_roots(self):
        """What it may read: Aglow (the checkout and this code), the folders of the brain, the IB data, and the work folder."""
        paths = self.ctx.cfg["paths"]
        ib = [Path(paths[k]).parent for k in ("ib_plan",) if k in paths]
        return [aglow.place.DATA, aglow.ROOT.parent, self.vault, *self.brain.roots, *ib] + ([self.workdir] if self.workdir else [])

    def readable(self, path):
        p = Path(path).expanduser()
        if not p.is_absolute():
            p = (self.workdir or aglow.place.DATA) / p
        p = p.resolve()
        if qwen.is_private(p):
            raise Refused(f"{short(p)} is private and off limits")
        if not any(p == r or r in p.parents for r in (Path(r).resolve() for r in self.read_roots())):
            raise Refused(f"{short(p)} is outside the folders I may read")
        return p

    def find(self, name):
        """A note or file, from a path or a name."""
        name = (name or "").strip()
        if not name:
            raise Refused("which note?")
        p = Path(name).expanduser()
        for q in ([p] if p.is_absolute() else [(self.workdir or aglow.place.DATA) / p, self.vault / p, self.vault / f"{name}.md"]):
            if q.exists():
                return self.readable(q)
        if p.is_absolute():
            return self.readable(p)
        try:
            return self.readable(self.brain.find(name))
        except recall.NotFound as e:
            raise Refused(str(e)) from None

    # ---------- before he is asked ----------

    def problem(self, name, a):
        """None, or why this call can't work (told to the model instead of bothering him)."""
        try:
            return getattr(self, f"_check_{name}", lambda a: None)(a)
        except Refused as e:
            return str(e)

    def _check_schedule(self, a):
        if a.get("action") == "add":
            for k in ("start", "end"):
                if not clock(a.get(k)):
                    return "start and end must be HH:MM"
            if not (a.get("label") or "").strip():
                return "the block needs a name"
            twin = next((b for b in self.blocks(a)[1] if words_of(b["label"]) == words_of(a["label"])), None)
            if twin and any(x.endswith(f" {twin['label']}") for x in self.overlaps(a)):
                return f"there is already {twin['start']}–{twin['end']} {twin['label']}: use action move (new start and/or end) instead of a second one"
        elif a.get("action") in ("tick", "move", "remove"):
            self.block(a)
            if a["action"] == "move" and not (a.get("start") or a.get("end") or a.get("new_label")):
                return "say the new start, end or name"
            if any(a.get(k) and not clock(a[k]) for k in ("start", "end")):
                return "start and end must be HH:MM"
        else:
            return "action is tick, add, move or remove"

    def _check_shortcut(self, a):
        keys = {s["key"]: s for s in self.ctx.conf.get("shortcuts", [])}
        key = a.get("key") or ""
        if a.get("action") == "add":
            if len(key) != 1:
                return "key must be exactly one character"
            if key in keys:
                return f"key '{key}' is already used; pick a free one"
            return command_problem(a.get("cmd") or "")
        self.which_shortcut(a)

    def _check_night(self, a):
        if a.get("action") == "add":
            m = night.TASK.match("- [ ] " + (a.get("task") or "").removeprefix("- [ ] "))
            return night.check(m[1], m[2]) if m else \
                "bad format; use 'ask :: ...', 'ask <files> :: ...', 'summarize <files> :: ...' or 'work <repo> run :: ...'"
        if a.get("action") == "remove":
            pick(a.get("task"), night.pending(), "queued task")

    def _check_worker(self, a):
        if a.get("action") == "start":
            if not a.get("task"):
                return "the worker needs a task"
            folder = Path(a.get("folder") or "").expanduser()
            if not a.get("folder") or not folder.is_dir():
                return f"folder {folder} does not exist"
            if any(h == folder.resolve() or h in folder.resolve().parents for h in HUBS):
                return "never a worker in a hub folder (his plans)"
        elif not a.get("job"):
            return "which job? (look workers)"

    def _check_remember(self, a):
        fact = a.get("fact") or ""
        if not fact.strip():
            return "empty fact"
        if re.search(r"password|passwd|api[_ -]?key|token|secret", fact, re.I):
            return "never store passwords, keys or secrets in memory"

    def _check_daily(self, a):
        if not (a.get("text") or "").strip():
            return "no text"
        if a.get("part") not in ("focus", "went_well", "change_tomorrow", "diary"):
            return "part is focus, went_well, change_tomorrow or diary (a line about what happened: work note)"
        if a["part"] != "focus" and not self.his_words(a["text"]):
            return "the reflection and the diary must be his own words: ask him the question, then copy his answer exactly"

    def _check_work(self, a):
        act, log = a.get("action"), worklog.read_log(self.ctx.cfg)
        if act not in ("start", "end", "note", "must", "late"):
            return "action is start, end, note, must or late"
        if act == "note" and any(a.get(k) for k in ("result", "did", "stuck", "next", "start", "end")):
            return "this is about a block, and a note does not count its hours: use action end with label, result, start and end (HH:MM), stuck"
        if act == "note" and not (a.get("text") or "").strip():
            return "no text"
        if bad := [k for k in ("start", "end") if a.get(k) and not clock(a[k])]:
            return f"{bad[0]} must be HH:MM"
        if act == "start":
            if log.running:
                return f"{log.running.label} is running since {log.running.at:%H:%M}: end it first (ask him how it went)"
            self.work_block(a, log)
        if act == "end":
            if (a.get("result") or "done") not in worklog.RESULTS:
                return "result is done, part or no"
            if made_up := [k for k in ("did", "stuck", "next") if a.get(k) and not self.from_him(a[k])]:
                return f"{made_up[0]} is not what he said: leave it empty, or ask him"
            run = log.running
            if self.is_running(a, run):
                if not a.get("end") and (datetime.now() - run.at).total_seconds() / 60 > run.planned + 180:
                    return f"{run.label} is running since {run.at:%a %H:%M}, he forgot the clock: ask him when he really stopped, then give end"
            else:
                self.work_block(a, log)
        if act == "late":
            before, plan = self.new_plan(log)
            if plan.after == before and not plan.cut:
                return "he is on time: nothing has to move"

    def _check_card(self, a):
        if a.get("answer") and not self.his_words(a["answer"]):
            return "he writes the answers himself, that is how he learns: leave answer empty (or copy exactly what he said)"

    def _check_note(self, a):
        action = a.get("action")
        if action == "create":
            p = self.new_note(a)
            if p.exists():
                return f"{short(p)} exists already: use append or edit"
            same = [x for x in self.brain.notes() if x.stem.lower() == p.stem.lower() and self.vault in x.parents]
            if same:
                return f"a note with this name exists: {short(same[0])}. Append to it, or choose another title"
            if not (a.get("text") or "").strip():
                return "no text"
        elif action in ("append", "edit", "move", "archive"):
            p = self.writable(self.find(a.get("note")))
            if action == "append" and not (a.get("text") or "").strip():
                return "no text"
            if action == "edit":
                text, old, new = aglow.read(p) or "", a.get("old") or "", a.get("new") or ""
                n = text.count(old) if old else 0
                if n != 1:
                    return f"'old' stands {n} times in {p.name}; read the note and copy it exactly, with enough around it to be unique"
                if generated(text) != generated(text.replace(old, new, 1)):
                    return "this part is generated by Aglow (between <!-- aglow: --> marks)"
                if "03_Knowledge" in p.parts and len(new) - len(old) > 80 and not self.his_words(new):
                    return "longer new text in a knowledge note must be marked as yours: use append"
        else:
            return "action is create, append, edit, move or archive"

    def _check_inbox(self, a):
        self.item(a)
        if a.get("action") == "file":
            self.writable(self.find(a.get("note")))

    def _check_convert(self, a):
        if a.get("action") in ("approve", "reject", "drop"):
            import convert
            import conv_common
            try:
                convert.find_note(a.get("note") or "")
            except conv_common.Refused as e:
                return str(e)
        if a.get("action") == "make" and not (a.get("note") and a.get("kind")):
            return "make needs a note and a kind (summary, cards or practice)"

    def _check_dashboard(self, a):
        if a.get("action") in ("add", "remove") and not a.get("panel"):
            return "which panel?"

    def _check_open(self, a):
        what = a.get("what") or ""
        if not what.strip():
            return "open what?"
        if re.match(r"\w+://", what) and not re.match(r"https?://", what):
            return "only http and https addresses"

    def _check_aglow_code(self, a):
        if a.get("action") != "start" and self.coder is None:
            return "there is no copy of Aglow's code open: use start first"
        if a.get("action") == "start" and self.coder is not None:
            return f"a copy is open already in {short(self.coder.folder)}: go on there, or drop it"
        if a.get("action") == "merge" and not self.coder.tested():
            return "run check first: only a tested change goes into Aglow"

    # ---------- one line for him ----------

    def describe(self, name, a):
        act, day = a.get("action"), f" · {a['date']}" if a.get("date") else ""
        s = aglow.shorten
        try:
            if name == "schedule":
                if act == "add":
                    clash = self.overlaps(a)
                    return (f"add {'to EVERY day' if a.get('every_day') else 'block'}: {clock(a.get('start'))}–{clock(a.get('end'))} {a.get('label')}{day}"
                            + (f"   ⚠ on top of: {', '.join(clash)}" if clash else ""))
                b = self.block(a)[2]
                if act == "move":
                    n = self.moved(b, a)
                    return f"move{' EVERY day' if a.get('every_day') else ''}: {b['label']} {b['start']}–{b['end']} → {n['start']}–{n['end']}" + \
                        (f" “{n['label']}”" if n["label"] != b["label"] else "") + day
                return f"{'tick' if act == 'tick' else 'remove'}{' EVERY day' if a.get('every_day') else ''}: {b['start']}–{b['end']} {b['label']}{day}"
            if name == "work":
                run = worklog.read_log(self.ctx.cfg).running
                if act in ("start", "end"):
                    label = run.label if act == "end" and self.is_running(a, run) else self.work_block(a)[0]["label"]
                    return f"start: {label}" if act == "start" else f"{worklog.RESULTS.get(a.get('result') or 'done', '?')}: {label}{day}"
                return {"note": f"log line: {s(a.get('text') or '', 90)}", "must": f"★ must-do{day}: {a.get('text') or 'none'}", "late": "new plan for the rest of today"}[act]
            if name == "note" and act != "create":
                p = self.find(a.get("note"))
                return {"append": f"add to {p.name}{' › ' + a['heading'] if a.get('heading') else ''} ({len(a.get('text') or '')} characters)",
                        "edit": f"edit {p.name}: “{s(' '.join((a.get('old') or '').split()), 50)}” → “{s(' '.join((a.get('new') or '').split()), 50)}”",
                        "move": f"move {p.name} → {a.get('folder') or 'same folder'}" + (f" as “{a['title']}”" if a.get("title") else ""),
                        "archive": f"put {p.name} into _ARCHIVE"}[act]
        except (Refused, KeyError):
            pass
        return {
            "note": lambda: f"new note {short(self.new_note(a)).split('/vault/')[-1]} ({len(a.get('text') or '')} characters)",
            "capture": lambda: f"inbox: {s(a.get('text') or '', 90)}",
            "inbox": lambda: f"inbox item “{s(a.get('item') or '', 50)}”: {'done' if act == 'tick' else 'file in ' + (a.get('note') or '?')}",
            "daily": lambda: f"daily note, {(a.get('part') or '').replace('_', ' ')}{day}: {s(' '.join((a.get('text') or '').split()), 90)}",
            "card": lambda: f"new {'redo problem' if a.get('kind') == 'problem' else 'card question'}: {s(a.get('question') or '', 100)}",
            "remember": lambda: f"remember: {a.get('fact')}",
            "forget": lambda: f"forget memory lines with “{a.get('text')}”",
            "shortcut": lambda: f"{act} shortcut [{a.get('key') or a.get('label')}]" + (f" {a.get('label')} → {a.get('cmd')}" if act == "add" else ""),
            "open": lambda: f"open {a.get('what')}",
            "dashboard": lambda: f"dashboard: {act} {a.get('panel') or ''}".strip(),
            "system": lambda: {"ib_sync": "fetch new grades and tasks from ManageBac", "reminder": f"cards reminder at {a.get('value')}"}.get(act, f"system: {act}"),
            "convert": lambda: {"start": "convert the drop folder now (uses Qwen and tonight's Claude pages)", "approve": f"file the draft “{a.get('note')}”" + (f" in {a['folder']}" if a.get("folder") else ""),
                                "reject": f"write “{a.get('note')}” again: {a.get('reason') or 'no reason'}", "drop": f"throw the draft “{a.get('note')}” away (originals stay)",
                                "make": f"{a.get('kind')} from {a.get('note')}"}.get(act, "convert"),
            "night": lambda: {"add": f"queue for tonight: {a.get('task')}", "remove": f"take out of the night queue: {a.get('task')}",
                              "start": f"start the night shift now (until {a.get('until') or night.NIGHT['until']})"}.get(act, "stop the night shift"),
            "worker": lambda: {"start": f"start a worker in {a.get('folder')}{' (can run commands)' if a.get('allow_run') else ''}: {a.get('task')}",
                               "stop": f"stop worker {a.get('job')}"}.get(act, f"worker {a.get('job')}: {a.get('text') or 'report'}"),
            "aglow_code": lambda: {"start": f"make a safe copy of Aglow's code: {s(a.get('task') or '', 80)}", "check": "run all tests in the copy",
                                   "merge": "bring the tested change into Aglow (git merge; restart the dashboard after it)",
                                   "drop": "throw the copy of Aglow's code and its changes away"}.get(act, "Aglow's code"),
            "undo": lambda: f"undo the last {a.get('n') or 1} change(s)",
        }.get(name, lambda: f"{name} {a}")()

    def detail(self, name, a):
        """More for the y/n box: a diff, or the text."""
        import difflib
        try:
            if name == "note" and a.get("action") == "edit":
                p = self.find(a["note"])
                old = aglow.read(p) or ""
                return "\n".join(difflib.unified_diff(old.splitlines(), old.replace(a["old"], a["new"], 1).splitlines(), p.name, p.name, lineterm="", n=1))
            if name == "note" and a.get("text"):
                return aglow.shorten(a["text"], 1500)
            if name == "work" and a.get("action") == "late":
                return "\n".join(worklog.show_plan(*self.new_plan()))
            if name == "aglow_code" and a.get("action") == "merge":
                return self.coder.stat() + self.coder.gap()
        except (Refused, KeyError, AttributeError):
            pass
        return ""

    # ---------- run ----------

    def run(self, name, a):
        fn = getattr(self, f"_{name}", None)
        if name not in NAMES or fn is None:
            return f"unknown tool {name}"
        return fn(a)

    # ----- reading

    def _recall(self, a):
        since, until = (parse_day(a[k]) if a.get(k) else None for k in ("since", "until"))
        where, k = (a.get("where") or "").strip(), min(int(a.get("k") or 4), 6)      # the local model reads about 250 tokens a second
        hits = self.brain.search(a["query"], where, since, until, k)
        if where and not hits:                    # the wrong part of the brain is not the same as "he has no such note"
            if hits := self.brain.search(a["query"], None, since, until, k):
                return f"nothing in “{where}”; this is from everywhere else:\n\n" + recall.show(hits, self.brain.note)
        return recall.show(hits, self.brain.note)

    def _read_file(self, a):
        p = self.find(a["path"])
        if p.is_dir():
            return self._list_dir({"path": str(p)})
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        off, lim, head = max(1, int(a.get("offset") or 1)), min(int(a.get("limit") or 200), 400), ""
        if a.get("section"):
            part = recall.section(text, a["section"])
            if part is None:
                return f"{short(p)} has no heading like “{a['section']}”. Headings:\n" + "\n".join(f"{ln:5} {'#' * lv} {t}" for ln, lv, t in recall.outline(text)[:60])
            off, lim = part[0], min(part[1] - part[0] + 1, 400)
        elif off == 1 and len(lines) > lim:
            head = "headings: " + " · ".join(f"{t} ({ln})" for ln, lv, t in recall.outline(text) if lv <= 2)[:900] + "\n"
        chunk = lines[off - 1: off - 1 + lim]
        more = f"\n… ({len(lines)} lines total; read on with offset={off + lim})" if off - 1 + lim < len(lines) and not a.get("section") else ""
        return f"{short(p)}\n{head}" + "\n".join(f"{i:5} {l}" for i, l in enumerate(chunk, off)) + more

    def _links(self, a):
        p = self.find(a["note"])
        out, back = self.brain.links(p)
        return (f"{short(p)}\nlinks to: {' · '.join(out[:40]) or 'nothing'}\nlinked from: " +
                (" · ".join(short(x) for x in back[:40] if not qwen.is_private(x)) or "nothing"))

    def _list_dir(self, a):
        p = self.readable(a.get("path") or str(self.workdir or aglow.place.DATA))
        if not p.is_dir():
            raise Refused(f"{short(p)} is not a folder")
        items = [x for x in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())) if not x.name.startswith(".") and not qwen.is_private(x)]
        return f"{short(p)}/\n" + ("\n".join(x.name + ("/" if x.is_dir() else "") for x in items[:200]) or "(empty)")

    def _grep(self, a):
        p = self.readable(a.get("path") or str(self.workdir or aglow.place.DATA))
        cmd = ["rg", "-n", "-S", "--max-count", "5", "--max-columns", "200"]
        if a.get("glob"):
            cmd += ["-g", a["glob"]]
        for d in qwen.PRIVATE:
            cmd += ["-g", f"!{d}/**"]
        r = subprocess.run([*cmd, "-e", a["pattern"], str(p)], capture_output=True, text=True, timeout=30)
        lines = [l for l in r.stdout.splitlines() if not qwen.is_private(Path(l.split(":", 1)[0]))]
        return "\n".join(short(l) for l in lines[:80])[:5000] or "no matches"

    def _search_apps(self, a):
        return search_apps(a["query"])

    def _plan(self, a):
        done = set(a.get("done") or [])
        self.steps[:] = [[str(s), i in done] for i, s in enumerate(a.get("steps") or [], 1)]
        return "plan: " + " | ".join(("[x] " if d else "[ ] ") + s for s, d in self.steps)

    # ----- the state of Aglow

    def _look(self, a):
        what = a.get("what") or "today"
        fn = getattr(self, f"see_{what}", None)
        if fn is None:
            return f"look at one of: {VIEWS_TEXT}"
        return fn(a)

    def old_ticks(self, day):
        """Blocks ticked in the note by hand, or before the work log existed (Dec 27)."""
        text = self.daily_text(day)
        lines = aglow.log_lines(aglow.replace_block(text, "aglow:log", "")) if text else []
        return list(dict.fromkeys(re.sub(r"^\[x\]\s*(\d{1,2}:\d{2}\s*)?", "", l).split(":", 1)[0].strip() for l in lines if l.startswith("[x]")))

    def finished(self, day=None):
        """(label, which one) of the blocks that are done, partly done or not done that day."""
        day = day or date.today()
        old = set(self.old_ticks(day))
        return {k for k, e in worklog.read_log(self.ctx.cfg).of(day).items() if e.result} | {k for k in worklog.keys(aglow.day_schedule(self.ctx.conf, day)) if k[0] in old}

    def now_and_next(self, now=None):
        """(the block of this minute or None, the next one or None)"""
        now = now or datetime.now()
        blocks = aglow.day_schedule(self.ctx.conf, now.date())
        at = now.hour * 60 + now.minute
        cur = next((b for b in blocks if span(b)[0] <= at < span(b)[1] or at + 24 * 60 < span(b)[1]), None)
        later = [b for b in blocks if minutes(b["start"]) > at]
        return cur, min(later, key=lambda b: minutes(b["start"])) if later else None

    def line(self):
        """The world in one line; it goes in front of every message."""
        now = datetime.now()
        cur, nxt = self.now_and_next(now)
        log = worklog.read_log(self.ctx.cfg)
        bits = [f"{now:%a %d %b %Y, %H:%M}", f"now: {cur['label']} until {cur['end']}" if cur else "now: no block", f"next: {nxt['start']} {nxt['label']}" if nxt else "",
                f"the clock runs for {log.running.label} since {log.running.at:%H:%M}" if log.running else "", f"★ must-do: {log.must[now.date()]}" if log.must.get(now.date()) else ""]
        return " · ".join(b for b in bits if b)

    def signals(self, now=None):
        """What waits for him, most useful first. Made by code: no model, no wait."""
        now = now or datetime.now()
        today, cfg, out = now.date(), self.ctx.cfg, []

        def add(key, text, ask):
            out.append(Signal(key, text, ask))

        def safe(fn):
            try:
                fn()
            except Exception as e:                 # one broken part must not hide the others
                add("broken", f"a part of Aglow could not be read ({type(e).__name__}: {aglow.shorten(str(e), 60)})", "/health")
        rest = any("Rest day" in l for l in aglow.render_today(cfg, today))

        def deadlines():
            ds, _ = aglow.read_deadlines(cfg, today)
            for d in [d for d in ds if d.end >= today and (d.start - today).days <= (1 if rest else 3)][:2]:
                add(f"deadline-{d.milestone[:20]}", f"{aglow.days_label(d, today)}: {aglow.shorten(d.milestone, 80)}", f"What do I have to do for “{aglow.shorten(d.milestone, 60)}”? Look in my notes.")

        def focus():
            if not aglow.read_focus(cfg, today) and 5 <= now.hour < 20:
                add("focus", "no focus for today yet", "/morning")

        def report():
            f = self.vault / "00_Inbox" / f"night-{today.isoformat()}.md"
            if f.exists() and now.hour < 14:
                add(f"night-{today}", "the night shift left a report", f"Read {f.name} in my inbox and tell me what is done and what I must check.")

        def ib():
            data = aglow.read_ib(cfg, today)
            soon = [r for r in (data or {}).get("coming", []) if r["days"] <= 3]
            for r in soon[:2]:
                add(f"ib-{r['title'][:20]}", f"IB {'today' if not r['days'] else f'in {r["days"]}d'}: {r['subject']}: {aglow.shorten(r['title'], 50)}", f"Help me plan the work for {r['subject']}: {r['title']}. Look in my notes and class files first.")

        def drafts():
            import convert
            n = len(convert.staged())
            if n:
                add("drafts", f"{n} converted note{'s wait' if n > 1 else ' waits'} for your OK", "Which converted drafts wait, and is something disputed in them?")

        def cards():
            p = memory.plan(cfg)
            if p.words:
                add("cards", f"review: {p.words}, about {p.minutes} min", "/review-cards")
            if p.write:                            # one a day is enough, so it is not a pile
                add("answers", f"one card answer to write: {p.drafts[0].topic}", "/view memory")

        def forgotten():
            run = worklog.read_log(cfg).running
            if run and (now - run.at).total_seconds() / 60 > run.planned + 60:
                add("running", f"the clock still runs: {run.label}, since {run.at:%H:%M}", f"The clock still runs for {run.label}. Ask me when I stopped and how it went (did, stuck, next), then end it.")

        def inbox():
            items = self.open_items()
            if len(items) >= 1:
                add("inbox", f"{len(items)} open inbox item{'s' * (len(items) > 1)}", "/inbox")

        def evening():
            if now.hour >= 20 and not re.search(r"Went well:[ \t]*\S", self.daily_text(today)):
                add("evening", "today's reflection is empty", "/evening")
        if rest:                                   # no nagging, but a deadline of today or tomorrow is still said
            safe(deadlines)
            return [Signal("rest", "rest day: nothing to do today", "")] + out
        for fn in (forgotten, deadlines, report, focus, ib, cards, drafts, inbox, evening):
            safe(fn)
        return out

    def see_today(self, a):
        today = date.today()
        blocks, log = aglow.day_schedule(self.ctx.conf, today), worklog.read_log(self.ctx.cfg).of(today)
        focus = aglow.read_focus(self.ctx.cfg, today)
        return "\n".join([self.line(), f"blocks done: {sum(e.result == 'done' for e in log.values())} of {len(blocks)}",
                          "focus: " + (" / ".join(focus) if focus else "none yet"), "plan and deadlines:", *aglow.build_brief(self.ctx.cfg, today),
                          "waits for him:", *(f"- {s.text}" for s in self.signals())])

    def see_day(self, a):
        day, cfg = parse_day(a.get("date")), self.ctx.cfg
        ds, _ = aglow.read_deadlines(cfg, day)
        own = day.isoformat() in self.ctx.conf.get("days", {})
        _, *blocks = self.day_status(day)
        log = worklog.read_log(cfg)
        out = [f"{day:%A %d %b %Y}", "deadlines: " + ("; ".join(d.milestone for d in ds if d.start <= day <= d.end) or "none"),
               f"schedule{'' if own else ' (everyday template)'}:",
               *(f"  {l}" for l in blocks),
               "plan:", *aglow.render_today(cfg, day)]
        if focus := aglow.read_focus(cfg, day):
            out += ["focus:", *focus]
        by_hand = aglow.log_lines(aglow.replace_block(t, "aglow:log", "")) if (t := self.daily_text(day)) else []
        if lines := worklog.log_block(log, day) + [f"- {l}" for l in by_hand]:
            out += ["log:", *lines]
        return "\n".join(out)

    def see_work(self, a):
        """Planned and real, what stands as the next step, hours by area."""
        return "\n".join(self.day_status(parse_day(a.get("date"))))

    def day_status(self, day):
        """The day from the work log, together with the blocks ticked before that log existed."""
        cfg, conf, opt, old = self.ctx.cfg, self.ctx.conf, worklog.options(self.ctx.cfg), self.old_ticks(day)
        out = worklog.status(cfg, conf, day)
        if not old:
            return out
        log = worklog.read_log(cfg)
        have, want = worklog.real(log, day)[0], worklog.planned(conf, log, day, opt)
        for area, m in worklog.ticked(conf, day, old, {e.label for e in log.day(day)}, opt):
            have[area] = have.get(area, 0) + m
        hours = "hours: " + " · ".join(f"{x} {worklog.dur(have.get(x, 0))} of {worklog.dur(want.get(x, 0))}" for x in {**want, **have})
        ticked = lambda l: l.startswith("[ ]") and any(re.match(rf"\[ \] \S+  {re.escape(x)}(  |$)", l) for x in old)  # noqa: E731
        return [hours if l.startswith("hours: ") and (want or have) else l.replace("[ ]", "[x]", 1) if ticked(l) else l for l in out]

    def daily_text(self, day):
        return aglow.read(self.vault / "01_Daily" / f"{day.isoformat()}.md") or ""

    def see_history(self, a):
        until = parse_day(a.get("until") or a.get("date"))
        since = parse_day(a["since"]) if a.get("since") else until - timedelta(days=0 if a.get("date") else 6)
        since = max(since, until - timedelta(days=61))
        cfg, conf, opt, log = self.ctx.cfg, self.ctx.conf, worklog.options(self.ctx.cfg), worklog.read_log(self.ctx.cfg)
        out, real, want = [f"{since:%d %b} to {until:%d %b %Y}"], {}, {}
        for i in range((until - since).days + 1):
            day = since + timedelta(days=i)
            text = self.daily_text(day)
            if not text:
                continue
            ticked, lines = self.old_ticks(day), worklog.log_block(log, day)
            for area, m in [*worklog.real(log, day)[0].items(), *worklog.ticked(conf, day, ticked, {e.label for e in log.day(day)}, opt)]:
                real[area] = real.get(area, 0) + m
            if ticked or lines:
                for area, m in worklog.planned(conf, log, day, opt).items():
                    want[area] = want.get(area, 0) + m
            own = [l for l in aglow.log_lines(aglow.replace_block(text, "aglow:log", "")) if not l.startswith("[x]")]
            refl = [l.strip("- ").strip() for l in text.split("## Reflection", 1)[-1].splitlines() if re.search(r":[ \t]*\S", l)] if "## Reflection" in text else []
            out.append(f"{day:%a %d %b}: " + (", ".join(ticked) or ("" if lines else "nothing ticked")) + "".join(f"\n    {l}" for l in lines[:14]) + "".join(f"\n    log: {l}" for l in own[:8])
                       + "".join(f"\n    {l}" for l in refl))
        if any(real.values()):
            out.append("work hours, real of planned: " + ", ".join(f"{k} {worklog.dur(v)} of {worklog.dur(want.get(k, 0))}" for k, v in sorted(real.items(), key=lambda x: -x[1]) if v))
        p = memory.plan(self.ctx.cfg)
        seen = [e for e in p.log if since <= e["day"] <= until and not e.get("first")]
        out.append(f"cards and problems answered: {len(seen)}")
        return "\n".join(out) if len(out) > 2 else f"no daily notes from {since} to {until}"

    def see_deadlines(self, a):
        today = date.today()
        ds, err = aglow.read_deadlines(self.ctx.cfg, today)
        return "\n".join(f"{aglow.days_label(d, today)} {d.start:%b %d}{'–' + format(d.end, '%b %d') if d.end != d.start else ''}: {d.milestone}"
                         for d in [d for d in ds if d.end >= today][: int(a.get("n") or 10)]) or err or "none"

    def days_left(self, text):
        """The deadlines a question is about, counted now: the day numbers written in his plans are as old as the file."""
        words = set(words_of(text).split()) - {"the", "and", "for", "when", "what", "how", "due", "deadline", "deadlines", "days", "left", "need", "until", "day"}
        ds = [d for d in aglow.read_deadlines(self.ctx.cfg, date.today())[0] if d.end >= date.today()]
        about = [d for d in ds if words & {w for w in words_of(d.milestone).split() if len(w) > 2}][:6]
        return "\n".join(f"{(d.end - date.today()).days} days left, {d.end:%b} {d.end.day}, {d.end.year}: {d.milestone}" for d in about or ds[:5])

    def see_ib(self, a):
        ib = aglow.read_ib(self.ctx.cfg, date.today())
        if ib is None:
            return "IB data not found"
        old = f"\n({len(ib['old'])} tasks that are late for more than {aglow.IB_LATE_DAYS} days were dropped by him on purpose: never bring them up)" if ib["old"] else ""
        return "\n".join(aglow.render_ib(ib, limit=15)) + "\nNext: " + aglow.ib_next(ib) + old

    def see_projects(self, a):
        cfg, today = self.ctx.cfg, date.today()
        out = [f"- {r['project']}: {r['stage']} · next: {r['next']}" + (f" · {r['expected']}" if r["expected"] else "") for r in aglow.read_maker(cfg)]
        out.append("Main plan, day by day:")
        for i in range(4):
            r = aglow.read_main_today(cfg, today + timedelta(days=i))
            if r:
                out.append(f"- {today + timedelta(days=i):%a %d %b} ({r['hours']} h): {r['do']} · done when: {r['check']}")
        return "\n".join(out)

    def see_physics(self, a):
        today = date.today()
        p = aglow.read_physics_today(self.ctx.cfg, today)
        out = [f"week {p['week']}: {p['topic']}\ntoday: {p['do']}\nweek done when: {p['check']}"] if p else ["the 28-week plan has not started yet or has no row for today"]
        tracker = aglow.read(self.vault / "02_Areas" / "Physics tracker.md") or ""
        todo = [l for l in tracker.splitlines() if l.startswith("- [ ]")]
        if todo:
            out += ["open in the tracker:", *todo[:10]]
        if p and (row := next((l for l in tracker.splitlines() if l.startswith(f"| {p['week']} |")), None)):
            out.append("tracker row: " + row)
        return "\n".join(out)

    def open_items(self):
        """[(file, line number, text)] of open captures, newest day first."""
        out = []
        for f in sorted((self.vault / "00_Inbox").glob("????-??-??.md"), reverse=True):
            for i, line in enumerate((aglow.read(f) or "").splitlines()):
                if line.startswith("- [ ] ") and line[6:].strip():
                    out.append((f, i, line[6:].strip()))
        return out

    def see_inbox(self, a):
        items = self.open_items()
        return "\n".join(f"- {f.stem} {text}" for f, _, text in items) or "the inbox is empty"

    def see_cards(self, a):
        p = memory.plan(self.ctx.cfg)
        import fsrs
        weak = sorted((c for c in p.all if (st := p.states.get(c.id)) and st.s), key=lambda c: fsrs.recall((p.today - p.states[c.id].last).days, p.states[c.id].s))[:5]
        out = [f"today: {p.words or 'nothing left'}" + (f", about {p.minutes} min" if p.words else "") + f" · answered today: {p.answered} cards, {p.solved} problems"]
        out += [f"problem to redo: {c.q}" for c in p.problems]
        if p.drafts:
            out += [f"{len(p.drafts)} questions have no answer yet, HE writes them, one a day is enough (never tell him the answer). Next to write:", *(f"- [{c.topic}] {c.q}" for c in p.drafts[:3])]
        if weak:
            out += ["weakest now:", *(f"- {c.q} ({memory.status_word(p, c)})" for c in weak)]
        if p.stuck:
            out += ["forgotten again and again, he should rewrite them:", *(f"- {c.q}" for c in p.stuck[:5])]
        return "\n".join(out) + f"\nall cards: {sum(c.kind != 'problem' for c in p.all)}, redo problems: {sum(c.kind == 'problem' for c in p.all)}. He reviews in view = (open review)."

    def see_drafts(self, a):
        import convert
        return convert.status()

    def see_night(self, a):
        reports = sorted((self.vault / "00_Inbox").glob("night-*.md"))
        return night.status() + "\nqueue:\n" + ("\n".join(night.pending()) or "(empty)") + (f"\nlast report: {short(reports[-1])}" if reports else "")

    def see_workers(self, a):
        return worker.list_jobs()

    def see_shortcuts(self, a):
        return "\n".join(f"[{s['key']}] {s['label']} → {s['cmd']}" for s in self.ctx.conf.get("shortcuts", [])) or "none"

    def see_dashboard(self, a):
        import dashlayout as dl
        now = dl.names(self.ctx.conf["dashboard"]) if isinstance(self.ctx.conf.get("dashboard"), dict) else []
        return f"on the dashboard: {', '.join(now) or 'nothing'}\n" + self.ctx.ui("panels")

    def see_health(self, a):
        import doctor
        checks = doctor.run_checks(self.ctx.cfg)
        bad = [f"{c.level}: {c.name}: {c.detail}" for c in checks if c.level != "ok"]
        return f"{len(checks)} checks, {len(checks) - len(bad)} fine" + "".join("\n" + b for b in bad)

    def see_changes(self, a):
        return "\n".join(f"{i}. {e['when'][5:16].replace('T', ' ')} {e['what']}{'  (taken back)' if e.get('undone') else ''}"
                         for i, e in enumerate(self.journal.entries(int(a.get("n") or 12)), 1)) or "nothing changed yet"

    # ----- schedule

    def blocks(self, a):
        """(keys in tui.json, a copy of the blocks, day) for one day or the template."""
        if a.get("every_day"):
            return ["schedule"], [dict(b) for b in self.ctx.conf["schedule"]], None
        day = parse_day(a.get("date"))
        return ["days", day.isoformat()], [dict(b) for b in aglow.day_schedule(self.ctx.conf, day)], day

    def block(self, a):
        keys, blocks, day = self.blocks(a)
        names = [f"{b['start']} {b['label']}" for b in blocks]
        try:
            i = pick(a.get("label"), [b["label"] for b in blocks], "block")
        except Refused:
            try:
                i = pick(a.get("label"), names, "block")            # two blocks with one name: "11:15 CS"
            except Refused:
                if a.get("action") == "tick" and words_of(a.get("label")):     # "the Main block": the one that has begun and is not ticked yet
                    done, now = self.finished(day), datetime.now()
                    begun = [i for i, (b, key) in enumerate(zip(blocks, worklog.keys(blocks))) if words_of(a["label"]) in words_of(b["label"]) and key not in done
                             and ((day or now.date()) < now.date() or minutes(b["start"]) <= now.hour * 60 + now.minute)]
                    if len(begun) == 1:
                        return keys, blocks, blocks[begun[0]], begun[0], day
                want = clock(a.get("start")) if a.get("action") != "move" else None
                same = [i for i, b in enumerate(blocks) if words_of(b["label"]) == words_of(a.get("label")) and b["start"] == want]
                if len(same) != 1:
                    raise Refused(f"which block is “{a.get('label')}”? Use time and name: " + " · ".join(names)) from None
                i = same[0]
        return keys, blocks, blocks[i], i, day

    def overlaps(self, a):
        s, e = clock(a.get("start")), clock(a.get("end"))
        if not (s and e):
            return []
        try:
            s, e = span({"start": s, "end": e})
            return [f"{b['start']}–{b['end']} {b['label']}" for b in self.blocks(a)[1] if words_of(b["label"]) != "free" and s < span(b)[1] and span(b)[0] < e]
        except Refused:
            return []

    @staticmethod
    def moved(b, a):
        new = dict(b)
        length = span(b)[1] - span(b)[0]
        if a.get("start"):
            new["start"] = clock(a["start"])
            if not a.get("end"):
                end = (minutes(new["start"]) + length) % (24 * 60)
                new["end"] = f"{end // 60:02d}:{end % 60:02d}"
        if a.get("end"):
            new["end"] = clock(a["end"])
        if a.get("new_label"):
            new["label"] = a["new_label"]
        return new

    def _schedule(self, a):
        what = self.describe("schedule", a).split("   ⚠")[0]            # the warning is for the question, not for the list of changes
        if a["action"] == "tick":
            _, blocks, b, i, day = self.block(a)
            day, key = day or date.today(), worklog.keys(blocks)[i]
            if day > date.today():
                raise Refused("a block of a coming day can't be done yet")
            log = worklog.read_log(self.ctx.cfg)
            entry = log.of(day).get(key)
            if entry and entry.result == "done" or not entry and b["label"] in self.old_ticks(day):
                return f"already ticked: {b['label']}"
            with self.change(what) as c:
                running = entry and not entry.result
                c.log(day, worklog.finish(self.ctx.cfg, "done") if running else worklog.record(self.ctx.cfg, b, key[1], "done", day=day))
            return f"ticked and logged: {b['label']}"
        if a["action"] == "add":
            clash = self.overlaps(a)
            keys, blocks, _ = self.blocks(a)
            new = {"start": clock(a["start"]), "end": clock(a["end"]), "label": a["label"].strip(), "source": a.get("source") if a.get("source") in SOURCES else ""}
            blocks.append(new)
            said = f"added {new['start']}–{new['end']} {new['label']}" + (f"; it lies on top of {', '.join(clash)}" if clash else "")
        else:
            keys, blocks, b, i, _ = self.block(a)
            if a["action"] == "remove":
                blocks.pop(i)
                said = f"removed {b['start']}–{b['end']} {b['label']}"
            else:
                blocks[i] = self.moved(b, a)
                said = f"now {blocks[i]['start']}–{blocks[i]['end']} {blocks[i]['label']}"
        blocks.sort(key=lambda b: minutes(b["start"]))
        with self.change(what) as c:
            c.value("conf", keys, blocks)
        return said + (" (every day)" if a.get("every_day") else f" ({keys[1]} only)")

    # ----- the work log

    @staticmethod
    def is_running(a, run):
        return bool(run) and (not a.get("label") or words_of(a["label"]) in words_of(run.label))

    def work_block(self, a, log=None):
        """(block, its number, day) he means: by name, else the block of now or the next open one."""
        log, now = log or worklog.read_log(self.ctx.cfg), datetime.now()
        if a.get("label"):
            _, blocks, day = self.blocks({"date": a.get("date")})
            same = [i for i, b in enumerate(blocks) if words_of(a["label"]) in words_of(b["label"])]
            if len(same) > 1 and a.get("action") == "end" and clock(a.get("start")):       # "Main from 9 to 11": the one nearest to that time
                i = min(same, key=lambda i: abs(minutes(blocks[i]["start"]) - minutes(clock(a["start"]))))
                return blocks[i], worklog.keys(blocks)[i][1], day
            _, blocks, b, i, day = self.block({"label": a["label"], "date": a.get("date"), "action": "tick"})
            return b, worklog.keys(blocks)[i][1], day
        blocks = aglow.day_schedule(self.ctx.conf, now.date())
        i = worklog.current(blocks, now, log.of(now.date()), worklog.options(self.ctx.cfg)) if a.get("action") == "start" else None
        if i is None:
            raise Refused("which block? No clock is running. Today: " + " · ".join(f"{b['start']} {b['label']}" for b in blocks))
        return blocks[i], worklog.keys(blocks)[i][1], now.date()

    def new_plan(self, log=None):
        """(today's blocks, a plan for the rest of the day)"""
        cfg, today = self.ctx.cfg, date.today()
        blocks = aglow.day_schedule(self.ctx.conf, today)
        return blocks, worklog.replan(blocks, datetime.now(), log or worklog.read_log(cfg), today, worklog.options(cfg))

    def _work(self, a):
        cfg, act, now = self.ctx.cfg, a["action"], datetime.now()
        what, day = self.describe("work", a), parse_day(a.get("date"))
        at_day = lambda k, d: datetime.combine(d, datetime.min.time()) + timedelta(minutes=minutes(clock(a[k]))) if a.get(k) else None  # noqa: E731
        said = {k: a.get(k) or "" for k in ("did", "stuck", "next")}
        with self.change(what) as c:
            if act == "start":
                b, k, day = self.work_block(a)
                if day != now.date():
                    raise Refused("the clock only runs for today")
                if worklog.kind(b, worklog.options(cfg))[0] == "fixed":
                    c.log(day, worklog.record(cfg, b, k))              # prayer, meals: there is nothing to measure
                    return f"done: {b['label']}"
                c.log(day, worklog.start(cfg, b, k, now=at_day("start", day) or now))
                step, missed = worklog.carry(worklog.read_log(cfg), worklog.kind(b, worklog.options(cfg))[1], b["label"], day)
                return f"the clock runs: {b['label']}" + (f". Last time he wrote as next step: {step}" if step else "") + (f". Not finished {missed} times in a row: smaller, or drop it?" if missed >= 2 else "")
            if act == "end":
                run, result = worklog.read_log(cfg).running, a.get("result") or "done"
                if self.is_running(a, run):
                    until = at_day("end", run.at.date())
                    if until and until < run.at:
                        until += timedelta(days=1)                     # past midnight
                    c.log(run.day, worklog.finish(cfg, result, at=at_day("start", run.at.date()), until=until, **said))
                    e = worklog.read_log(cfg).of(run.day)[(run.label, run.k)]
                    return f"{worklog.RESULTS[result]}: {run.label}, {worklog.dur(e.minutes)} (plan {worklog.dur(e.planned)})"
                b, k, day = self.work_block(a)
                day = day or now.date()
                if day > now.date():
                    raise Refused("a block of a coming day can't be done yet")
                c.log(day, worklog.record(cfg, b, k, result, day=day, at=at_day("start", day), until=at_day("end", day), **said))
                return f"{worklog.RESULTS[result]}: {b['label']}"
            if act == "note":
                if day == now.date():
                    c.log(day, worklog.note(cfg, a["text"]))
                else:
                    c.log(day, worklog.write(cfg, day, t=worklog.stamp(datetime.combine(day, now.time())), do="note", text=worklog.flat(a["text"]), of=""))
                return "in the log"
            if act == "must":
                c.log(day, worklog.must(cfg, day, a.get("text") or ""))
                return f"★ must-do for {day:%a %d %b}: {worklog.flat(a.get('text')) or 'none'}"
            before, plan = self.new_plan()
            c.log(day, worklog.accept(cfg, day, before, plan, lambda d, blocks: c.value("conf", ["days", d.isoformat()], blocks)))
            return "new plan for the rest of today:\n" + "\n".join(worklog.show_plan(before, plan))

    # ----- inbox, daily note, notes

    def _capture(self, a):
        text = " ".join((a.get("text") or "").split())
        if not text:
            raise Refused("nothing to capture")
        with self.change(self.describe("capture", a)) as c:
            c.file(self.vault / "00_Inbox" / f"{date.today().isoformat()}.md")
            aglow.capture(self.ctx.cfg, text, date.today())
        return "captured"

    def item(self, a):
        items = self.open_items()
        return items[pick(re.sub(r"^\d\d:\d\d ", "", a.get("item") or ""), [re.sub(r"^\d\d:\d\d ", "", t) for _, _, t in items], "open item")]

    def _inbox(self, a):
        f, i, text = self.item(a)
        with self.change(self.describe("inbox", a)) as c:
            link = ""
            if a["action"] == "file":
                note = self.writable(self.find(a["note"]))
                plain = re.sub(r"^\d\d:\d\d ", "", text)
                self.put_under(c, note, f"- {plain} (inbox {f.stem})", a.get("heading"))
                link = f" → [[{note.stem}]]"
            lines = (aglow.read(f) or "").splitlines()
            lines[i] = lines[i].replace("- [ ]", "- [x]", 1) + link
            c.write(f, "\n".join(lines) + "\n")
        return f"done: {aglow.shorten(text, 60)}{link}"

    def _daily(self, a):
        part, text = a["part"], a["text"].strip()
        day = parse_day(a["date"]) if a.get("date") else date.today() if part == "focus" else memory.learning_day()      # after midnight it is still yesterday's evening
        path = self.vault / "01_Daily" / f"{day.isoformat()}.md"
        with self.change(self.describe("daily", a)) as c:
            c.file(path)
            if part == "diary":
                worklog.diary(self.ctx.cfg, text, day=day)
                return "in his diary, word for word"
            aglow.write_daily(self.ctx.cfg, day)
            note = aglow.read(path)
            if part == "focus":
                if "<!-- claude:focus:start -->" not in note:
                    raise Refused("this daily note has no focus block")
                aglow.write_safe(path, aglow.replace_block(note, "claude:focus", "\n".join(text.replace("<!--", "").splitlines()[:14])))
                return "focus written; it is in the top bar too"
            given = worklog.answers(self.ctx.cfg, day)
            i = 0 if part == "went_well" else 1
            given[i] = f"{given[i]}; {text}" if given[i] else text
            worklog.reflect(self.ctx.cfg, day, *given)
        return "his reflection is written"

    def new_note(self, a):
        title = re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", (a.get("note") or "").removesuffix(".md").split("/")[-1])
        title = " ".join(title.split())
        if not title:
            raise Refused("the note needs a title")
        folder = Path((a.get("folder") or "00_Inbox").strip().removeprefix("~/aglow-notes/").removeprefix("vault/")).expanduser()
        p = self.writable(self.vault / folder / f"{title}.md")         # an absolute folder replaces the vault, and is refused if it is outside
        top = p.relative_to(self.vault.resolve()).parts[0]
        if top != p.name and not (self.vault / top).is_dir():
            raise Refused(f"there is no folder {top} in the vault; it has " + ", ".join(sorted(
                d.name for d in self.vault.iterdir() if d.is_dir() and not d.name.startswith(".") and not qwen.is_private(d))))
        return p

    def marked(self, text, path):
        """Text he did not write is shown as such in his knowledge notes."""
        if self.his_words(text) or not {"03_Knowledge", "04_Sources"} & set(path.parts):
            return text
        return "\n".join([AI_NOTE] + ["> " + l if l else ">" for l in text.strip().splitlines()])

    def put_under(self, c, path, text, heading=None):
        old = aglow.read(path) or ""
        lines = old.rstrip("\n").splitlines()
        at = len(lines)
        if heading:
            part = recall.section(old, heading)
            if part is None:
                raise Refused(f"{path.name} has no heading like “{heading}”. It has: " + " · ".join(t for _, _, t in recall.outline(old)[:25]))
            at = min(part[1], len(lines))
            while at > part[0] and not lines[at - 1].strip():
                at -= 1
        flat = text.startswith("- ") and at and lines[at - 1].startswith("- ")
        new = lines[:at] + ([] if flat else [""]) + text.strip("\n").splitlines() + ([""] if at < len(lines) and lines[at].strip() else []) + lines[at:]
        new = "\n".join(new) + "\n"
        if generated(new) != generated(old):
            raise Refused("this part is generated by Aglow; choose another heading")
        c.write(path, new)

    def _note(self, a):
        action, what = a["action"], self.describe("note", a)
        if action == "create":
            p = self.new_note(a)
            text = embed_free(a["text"]).strip()
            mine = self.his_words(text)
            head = f"---\ntags: [{'note' if mine else 'ai-draft'}]\ncreated: {date.today().isoformat()}\n---\n"
            body = text if re.match(r"# ", text) else f"# {p.stem}\n\n{text}"
            if not mine:
                first, _, rest = body.partition("\n")
                body = f"{first}\n\n> [!note] Written by the Aglow agent, not checked yet\n\n{rest.lstrip()}"
            with self.change(what) as c:
                c.write(p, head + body.rstrip() + "\n")
            return f"created [[{p.stem}]] in {p.parent.relative_to(self.vault.resolve())}"
        p = self.writable(self.find(a["note"]))
        if action == "append":
            with self.change(what) as c:
                self.put_under(c, p, self.marked(a["text"], p), a.get("heading"))
            return f"added to [[{p.stem}]]"
        if action == "edit":
            text = aglow.read(p)
            with self.change(what) as c:
                c.write(p, text.replace(a["old"], a["new"], 1))
            return f"edited [[{p.stem}]]"
        if action == "archive":
            dest = self.vault / "_ARCHIVE" / p.relative_to(self.vault.resolve())
        else:
            dest = self.new_note({"note": a.get("title") or p.stem, "folder": a.get("folder") or str(p.parent.relative_to(self.vault.resolve()))})
        if dest.exists():
            raise Refused(f"{short(dest)} exists already")
        with self.change(what) as c:
            text = aglow.read(p)
            c.write(dest, text)
            c.file(p)
            p.unlink()
            n = self.relink(c, p.stem, dest.stem) if dest.stem != p.stem else 0
        return f"moved to {dest.relative_to(self.vault)}" + (f", {n} notes link to the new name" if n else "")

    def relink(self, c, old, new):
        """[[old]], [[old|x]], [[old#y]] -> new, in all notes of the vault that I may write."""
        n, pat = 0, re.compile(rf"(\[\[){re.escape(old)}(?=[\]|#])")
        for f in self.vault.rglob("*.md"):
            if qwen.is_private(f) or "06_Private" in f.parts or any(x.startswith(".") for x in f.relative_to(self.vault).parts):
                continue
            text = aglow.read(f) or ""
            if pat.search(text):
                c.write(f, pat.sub(lambda m: m[1] + new, text))
                n += 1
        return n

    # ----- cards and memory of the agent

    def _card(self, a):
        kind = a.get("kind") or "hard"
        path = memory.folder(self.ctx.cfg)
        with self.change(self.describe("card", a)) as c:
            for f in memory.files(self.ctx.cfg):
                c.file(f)
            topic = " ".join(re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", a.get("topic") or "Physics").split()) or "Physics"
            topic = next((x for x in memory.subjects(self.ctx.cfg) if x.lower() == topic.lower()), topic)
            c.file(path / (f"{memory.REDO}.md" if kind == "problem" else f"{topic} cards.md"))
            new = memory.add(self.ctx.cfg, topic, a["question"], a.get("answer") or "", kind, memory.link(a.get("source") or ""))
        hints = memory.look(self.ctx.cfg, new, memory.load(self.ctx.cfg))
        return (f"added to {new.deck}" + (". He writes the answer in view = (key e)" if new.draft else "") + ("; look again: " + "; ".join(hints) if hints else ""))

    def memory_text(self):
        return aglow.read(self.vault / MEMORY_NAME) or ""

    def _remember(self, a):
        fact = " ".join((a.get("fact") or "").split())
        if not fact:
            raise Refused("empty fact")
        text = self.memory_text() or MEMORY_HEAD
        if f"- {fact}" in text:
            return "already remembered"
        with self.change(f"remember: {fact}") as c:
            c.write(self.vault / MEMORY_NAME, text.rstrip("\n") + f"\n- {fact} ({date.today():%b %d})\n")
        return "remembered"

    def _forget(self, a):
        needle, lines = (a.get("text") or "").lower().strip(), self.memory_text().splitlines()
        keep = [l for l in lines if not (needle and l.startswith("- ") and needle in l.lower())]
        if len(keep) == len(lines):
            return "nothing matched"
        with self.change(f"forget “{needle}”") as c:
            c.write(self.vault / MEMORY_NAME, "\n".join(keep) + "\n")
        return f"forgot {len(lines) - len(keep)} line(s)"

    # ----- the dashboard and the system

    def which_shortcut(self, a):
        have = self.ctx.conf.get("shortcuts", [])
        key = a.get("key") or ""
        if len(key) == 1 and any(s["key"] == key for s in have):
            return next(s for s in have if s["key"] == key)
        return have[pick(a.get("label") or key, [s["label"] for s in have], "shortcut")]

    def _shortcut(self, a):
        have = [dict(s) for s in self.ctx.conf.get("shortcuts", [])]
        if a["action"] == "add":
            if problem := self._check_shortcut(a):
                raise Refused(problem)
            have.append({"key": a["key"], "label": a.get("label") or a["cmd"], "cmd": a["cmd"]})
            said = f"added [{a['key']}]: space + {a['key']}"
        else:
            s = self.which_shortcut(a)
            if a["action"] == "run":
                run_detached(s["cmd"])
                return f"started: {s['label']}"
            have = [x for x in have if x["key"] != s["key"]]
            said = f"removed [{s['key']}] {s['label']}"
        with self.change(self.describe("shortcut", a)) as c:
            c.value("conf", ["shortcuts"], have)
        return said

    def _open(self, a):
        what = a["what"].strip()
        if re.match(r"https?://|www\.", what):
            url = what if what.startswith("http") else "https://" + what
            open_outside(url)
            return f"opened {url}"
        view = re.sub(r"^(the|my|view)\s+|\s+view$", "", what.lower())
        if SAME_VIEW.get(view, view) in VIEW_NAMES:
            return self.ctx.ui("view", name=SAME_VIEW.get(view, view))
        p = self.find(what)
        open_outside(f"obsidian://open?path={quote(str(p))}" if p.suffix == ".md" else str(p))
        return f"opened {short(p)}"

    def _dashboard(self, a):
        return self.ctx.ui("dashboard", action=a["action"], panel=(a.get("panel") or "").lower())

    def _system(self, a):
        act, cfg = a["action"], self.ctx.cfg
        if act == "ib_sync":
            return self.ib_sync()
        if act == "refresh":
            with self.change("renew Home.md and the daily brief") as c:
                c.file(self.vault / "01_Daily" / f"{date.today().isoformat()}.md")
                aglow.write_safe(self.vault / "Home.md", aglow.build_home(cfg, date.today()))
                aglow.write_daily(cfg, date.today())
            return "Home.md and the daily brief are new"
        if act == "deadlines_file":
            import ics
            ds = [d for d in aglow.read_deadlines(cfg, date.today())[0] if d.end >= date.today()]
            with self.change("renew deadlines.ics") as c:
                p = c.file(self.vault / "99_System" / "deadlines.ics")
                p.write_text(ics.build_ics(ds, datetime.now()), encoding="utf-8", newline="")
            return f"deadlines.ics has {len(ds)} deadlines; he imports it into the calendar “Aglow deadlines”"
        if act == "reindex":
            self.brain.searcher.time = min(self.brain.searcher.time, 1)
            self.brain.refresh()
            return "the search index is being renewed in the background"
        if act == "broken_links":
            import links
            bad = links.broken_links(self.vault)
            return f"{len(bad)} broken links" + "".join(f"\n{f}:{n} → [[{t}]]" for f, n, t in bad[:25])
        if act == "reminder":
            said = memory.set_reminder(cfg, a.get("value") or "off")
            self.ctx.reload_all()
            return said
        if act == "stop_qwen":
            threading.Timer(20, qwen.stop).start()          # not in the middle of this answer
            return "Qwen stops in 20 seconds and starts again with the next message"
        raise Refused(f"no system action {act}")

    def ib_sync(self):
        """His own ManageBac script (as key u in the IB view), then what is new."""
        cfg = self.ctx.cfg
        script, before, old = cfg["paths"].get("ib_sync"), aglow.ib_synced(cfg), aglow.read_ib(cfg, date.today())
        if not script or not Path(script).exists():
            raise Refused("the ManageBac script was not found (ib_sync in your settings)")
        log = qwen.STATE / "ib-sync.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        import os
        with open(log, "w") as out:
            proc = subprocess.Popen([str(script)], stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True, env={**os.environ, "MB_RETRY_DELAYS": ""})
        end = time.time() + SYNC_LIMIT
        while proc.poll() is None:
            if self.cancelled() or time.time() > end:
                return "ManageBac is still being read in the background; look ib in a few minutes"
            time.sleep(0.5)
        ok, msg = aglow.ib_sync_result(proc.returncode, log.read_text(errors="replace"), before, aglow.ib_synced(cfg))
        self.ctx.reload_all()
        if not ok:
            return msg
        return f"{msg}\n{ib_news(old, aglow.read_ib(cfg, date.today()))}\n\n{self.see_ib({})}"

    # ----- converter, night, workers, code

    def _convert(self, a):
        import convert
        import conv_common
        act = a["action"]
        try:
            if act == "start":
                n = len(convert.fresh_entries()) + len(convert.queue())
                if not n:
                    return f"nothing new in {short(convert.cc.DROP)}"
                subprocess.Popen([sys.executable, "-I", str(aglow.ROOT / "convert.py")], start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"the converter works on {n} job(s) in the background; he gets a notification when drafts are ready (view -)"
            if act == "make":
                import conv_output
                return conv_output.make(a["kind"], a["note"])
            said = {"approve": lambda: convert.approve(a["note"], a.get("folder")), "reject": lambda: convert.reject(a["note"], a.get("reason") or ""),
                    "drop": lambda: convert.drop(a["note"])}[act]()
        except conv_common.Refused as e:
            raise Refused(str(e)) from None
        self.ctx.reload_all()
        return said

    def _night(self, a):
        act = a["action"]
        if act == "start":
            return night.start(clock(a.get("until")) or night.NIGHT["until"])
        if act == "stop":
            return night.stop()
        with self.change(self.describe("night", a)) as c:
            c.file(night.QUEUE)
            if act == "add":
                try:
                    return "queued: " + night.add(a["task"])
                except ValueError as e:
                    raise Refused(str(e)) from None
            line = night.pending()[pick(a["task"], night.pending(), "queued task")]
            aglow.write_safe(night.QUEUE, (aglow.read(night.QUEUE) or "").replace(line + "\n", "", 1))
        return f"taken out: {aglow.shorten(line, 80)}"

    def _worker(self, a):
        act = a["action"]
        if act == "start":
            if problem := self._check_worker(a):
                raise Refused(problem)
            jid = worker.new_job(a["task"], a["folder"], [], bool(a.get("allow_run")), 40, origin="chat")
            self.ctx.reload_all()
            return f"started job {jid}; it works in the background"
        try:
            if act == "report":
                return worker.show(a["job"], tail=12)
            if act == "message":
                worker.send_message(a["job"], a.get("text") or "", sender="chat")
                return "message sent; the worker reads it before its next step"
            worker.request_stop(a["job"])
        except (OSError, ValueError) as e:
            raise Refused(f"no such job: {e}") from None
        return "stop requested; it stops before its next step"

    def _aglow_code(self, a):
        import selfcode
        act = a["action"]
        if problem := self._check_aglow_code(a):
            raise Refused(problem)
        if act == "start":
            try:
                self.coder = selfcode.Copy.open(a.get("task") or "change")
            except (selfcode.Refused, OSError) as e:
                raise Refused(f"the copy of Aglow's code could not be made ({e}). Without the copy nothing can be changed: tell him this and stop") from None
            return (f"coding mode is on in a copy of Aglow: {short(self.coder.folder)} (program in system/, tests in system/test_*.py). "
                    f"Look first, edit, write a test, then aglow_code check.")
        if act == "check":
            return self.coder.check(self.cancelled)
        if act == "merge":
            said = self.coder.merge()
        else:
            said = self.coder.drop()
        self.coder = None
        return said

    def _undo(self, a):
        with self.lock:
            said = self.journal.undo(self.ctx, max(1, min(int(a.get("n") or 1), 10)))
            if self._brain:
                self._brain.searcher.time = min(self._brain.searcher.time, 1)
        self.ctx.reload_all()
        return "\n".join(said) or "nothing to undo"


HUBS = [aglow.place.expand(h).resolve() for h in aglow.load_config().get("agent", {}).get("hubs", [])]


def generated(text):
    """The blocks that aglow.py writes; nobody else may change them."""
    return re.findall(r"<!-- aglow:(\w+):start -->\n(.*?)<!-- aglow:\1:end -->", text, re.S)


def embed_free(text):
    """A model sometimes sends its own frontmatter: the note gets ours."""
    return re.sub(r"\A\s*---\n.*?\n---\n", "", text or "", flags=re.S)


def ib_news(old, new):
    """What a sync changed: marks that moved, tasks that came or got a mark."""
    if not (old and new):
        return ""
    was, out = {s["key"]: s for s in old["subjects"]}, []
    for s in new["subjects"]:
        b = was.get(s["key"])
        if b and s["percent"] is not None and (b["percent"] is None or round(s["percent"], 1) != round(b["percent"], 1)):
            out.append(f"{s['subject']}: {'—' if b['percent'] is None else format(b['percent'], '.1f') + '%'} → {s['percent']:.1f}% (grade {s['grade'] or '?'})")
    known = {(r["subject"], r["title"]) for r in old["coming"] + old["late"]}
    out += [f"new task: {r['subject']}: {r['title']} ({r['due']:%b %d})" for r in new["coming"] if (r["subject"], r["title"]) not in known and r["what"] != "Milestone"]
    waited = {(r["subject"], r["title"]) for r in old["waiting"]} - {(r["subject"], r["title"]) for r in new["waiting"]}
    out += [f"marked now: {s}: {t}" for s, t in sorted(waited)]
    return "New: " + "; ".join(out) if out else "Nothing changed since the last time."


def run_detached(cmd):
    subprocess.Popen(cmd, shell=True, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_outside(target):
    subprocess.Popen(["xdg-open", target], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class FileCtx:
    """Aglow without the dashboard: for `aglow ask`, `aglow do` and tests."""

    def __init__(self, cfg=None, conf=None):
        self.cfg = cfg or aglow.load_config()
        self.stores = {"conf": Path(conf or aglow.tui_file())}
        for name in self.stores:
            setattr(self, name, json.loads(aglow.read(self.stores[name]) or "{}"))
        self.conf.setdefault("schedule", [])
        self.conf.setdefault("shortcuts", [])

    def adopt(self, store, data):
        setattr(self, store, data)

    def reload_all(self):
        pass

    def ui(self, what, **args):
        if what == "panels":
            return "(the dashboard is not open)"
        raise Refused("this needs the open dashboard (`aglow`)")
