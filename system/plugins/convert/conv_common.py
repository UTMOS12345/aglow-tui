"""Note converter: shared paths, privacy guard, nightly Claude budget and the isolated Claude call.

The pipeline (see docs/note-converter-spec.md):
  convert.py      jobs, stages, staging, approve/reject, CLI
  conv_read.py    any file -> text blocks + page images + figures
  conv_write.py   blocks -> clean note drafts (Qwen), folder, links, duplicates, gaps
  conv_format.py  vault format rules: fix() and lint()
  conv_check.py   claims -> books, maths, web -> marks in the note
  conv_export.py  .md -> .tex -> .pdf
"""

import json
import re
import subprocess
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import aglow
import claude
import machine
import plugins
import qwen

HOME = Path.home()
CFG = aglow.load_config()
OPTIONS = dict(plugins.options("convert"))      # [options] in plugin.toml, and [plugin.convert] of the user
VAULT = Path(CFG["paths"]["vault"])
DROP = VAULT / "00_Inbox" / "convert"
STAGING = VAULT / "00_Inbox" / "converted"
ATTACH = VAULT / "99_System" / "Attachments"
ORIGINALS = ATTACH / "originals"
PUBLIC_VAULT = aglow.place.DATA / "public-vault"   # optional: a vault you publish
STATE = qwen.STATE / "convert"          # jobs, budget, book index (outside the vault and git)
VENV_PY = aglow.ROOT.parent / ".venv" / ("Scripts/python.exe" if machine.WINDOWS else "bin/python")   # has sympy


class Refused(Exception):
    """A rule says no (private path, outside the allowed folder, budget used up)."""


def guard(path):
    """The resolved path, or Refused if it is private (symlinks are followed first)."""
    p = Path(path).expanduser().resolve()
    if qwen.is_private(p):
        raise Refused(f"{p.name} is in a private folder")
    return p


def slug(text, limit=48):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:limit].strip("-") or "note"


def write_json(path, data):
    """Atomic write, so a crash never leaves half a file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    machine.replace(tmp, path)


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def read_json_text(text, default=""):
    try:
        return json.loads(text)
    except ValueError:
        return default


# ---------- nightly budget for Claude ----------

def budget_day(now=None):
    """One night counts as one day: from noon to noon."""
    return ((now or datetime.now()) - timedelta(hours=12)).date().isoformat()


def budget_left(kind):
    used = (read_json(STATE / "budget.json", {}) or {}).get(budget_day(), {}).get(kind, 0)
    return max(0, int(OPTIONS[kind]) - used)


def budget_take(kind, n=1):
    """Reserve n units ('claude_pages' or 'web_checks'). False if tonight's cap would be passed."""
    STATE.mkdir(parents=True, exist_ok=True)
    with machine.locked(STATE / "budget.lock"):   # the night shift and a run by hand can overlap
        if n > budget_left(kind):
            return False
        data = read_json(STATE / "budget.json", {}) or {}
        day = data.setdefault(budget_day(), {})
        day[kind] = day.get(kind, 0) + n
        write_json(STATE / "budget.json", {k: data[k] for k in sorted(data)[-14:]})
        return True


# ---------- Claude, isolated ----------

def claude_available():
    return claude.available()


def claude_command(tools, model=""):
    """Claude Code with nothing but the named tools: no shell, no edits, no connectors, no saved session,
    and file access only inside the folder it is started in."""
    cmd = ["claude", "-p", "--output-format", "json", "--restricted", "--strict-mcp-config",
           "--no-session-persistence", "--tools", ",".join(tools)]
    if tools:
        cmd += ["--allowedTools", ",".join(tools)]
    if model or OPTIONS["claude_model"]:
        cmd += ["--model", model or OPTIONS["claude_model"]]
    return cmd


def ask_claude(prompt, folder=None, tools=(), model="", timeout=600):
    """One isolated Claude call. The prompt goes through stdin (never visible in the process list).
    folder: what Claude may Read (default: an empty temporary folder).
    Returns {"text", "error" (None or a message), "cost"}."""
    if not claude_available():
        return {"text": "", "error": "Claude Code (`claude`) is not installed", "cost": 0.0}
    with tempfile.TemporaryDirectory(prefix="aglow-claude-") as empty:
        cwd = guard(folder) if folder else Path(empty)
        try:
            r = subprocess.run([machine.tool("claude"), *claude_command(list(tools), model)[1:]], input=prompt, cwd=str(cwd),
                               capture_output=True, text=True, timeout=timeout, encoding="utf-8")
        except subprocess.TimeoutExpired:
            return {"text": "", "error": f"Claude timed out after {timeout}s", "cost": 0.0}
    try:
        d = json.loads(r.stdout)
    except ValueError:
        return {"text": "", "error": (r.stderr or r.stdout or "no output").strip()[-400:], "cost": 0.0}
    text = d.get("result") or ""
    return {"text": text, "error": (text or "unknown error") if d.get("is_error") else None,
            "cost": d.get("total_cost_usd") or 0.0}


# ---------- personal data ----------

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"(?<![\w.])\+?\d[\d ()-]{8,}\d(?![\w.])")
NOT_PHONES = {"299792458", "9192631770"}     # the speed of light and the caesium frequency


def personal_words():
    """Words that must never leave the laptop or enter the public vault: the user name plus one word or
    phrase per line in ~/.cache/aglow/convert/personal_words.txt (his file, never in git)."""
    words = {HOME.name}
    try:
        words |= {w.strip() for w in (STATE / "personal_words.txt").read_text(encoding="utf-8").splitlines()}
    except OSError:
        pass
    return {w for w in words if len(w) >= 3}


def personal_hits(text):
    """What looks personal in a text: emails, phone numbers and his listed words."""
    hits = EMAIL.findall(text) + [m.group(0) for m in PHONE.finditer(text)
                                  if len(d := re.sub(r"\D", "", m.group(0))) >= 9 and not (d in NOT_PHONES and "+" not in m.group(0))]
    return hits + [w for w in personal_words() if re.search(rf"\b{re.escape(w)}\b", text, re.I)]
