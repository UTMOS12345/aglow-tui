#!/usr/bin/env python3
"""Night shift: Qwen works through a task queue while you sleep and leaves a report for the morning.

Queue: vault/99_System/Night queue.md, one task per line (edit it in Obsidian or with `qwen night add`):
  - [ ] ask :: Write 10 practice questions on D latches vs flip-flops, answers at the end
  - [ ] ask ~/notes/fsm.md :: Quiz me on these notes (files before :: are used as source material)
  - [ ] summarize ~/notes/long.md "~/aglow-notes/vault/03_Knowledge/x.md" :: key formulas and traps
  - [ ] work ~/Coding/myrepo run :: Write unittest tests for utils.py. Done when python3 -m unittest passes.
  - [ ] convert :: the drop folder   (note converter: vault/00_Inbox/convert; added by itself when files wait there)
  - [ ] cards :: check new answers   (memory: Qwen reads answers nobody has looked at; added by itself)

Rules: `work` needs a git repo (so you can review/undo the diff); private folders are refused.
Done lines become [x] with a link to the output; failed lines become [!].
Report: vault/00_Inbox/night-YYYY-MM-DD.md (the morning's date).

  night.py add "ask :: ..."     queue a task
  night.py list                 show the queue
  night.py start [--until 07:00] start in the background (blocks sleep while running)
  night.py status | stop
"""

import argparse
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow  # noqa: E402
import qwen  # noqa: E402
import worker  # noqa: E402

CFG = aglow.load_config()
NIGHT = {"until": "07:00", "auto_practice": True, "self_check": True, "work_minutes": 60, **CFG.get("night", {})}
POLL = 10     # seconds between two looks at a coding task
GRACE = 120   # seconds a worker gets to stop by itself when its time is up
CONTEXT_LIMIT = 150_000  # characters of source material for an ask task
VAULT = CFG["paths"]["vault"]
QUEUE = VAULT / "99_System" / "Night queue.md"
OUT = VAULT / "04_Sources" / "night"
STATE = qwen.STATE / "night.json"
TASK = re.compile(r"^- \[ \] (ask|summarize|work|convert|cards)\b\s*(.*?)\s*::\s*(.+)$")
QUEUE_HEADER = """---
tags: [system, night]
---
# Night queue
One task per line. Start before bed: `qwen night start` (or ask Qwen in the dashboard chat).
Formats:
- `- [ ] ask :: <prompt>`: a draft or practice questions, saved to 04_Sources/night
- `- [ ] ask <file> <file> :: <prompt>`: the same, using your notes as source material
- `- [ ] summarize <file> <file> :: <what to focus on>`: quote paths with spaces
- `- [ ] work <git repo folder> [run] :: <task with a 'done when'>`: a coding worker; `run` allows tests
- `- [ ] convert :: the drop folder`: the note converter (files in 00_Inbox/convert); added by itself when files wait
- `- [ ] cards :: check new answers`: Qwen reads the answers on new cards; added by itself

## Tasks
"""


def morning_date(now=None):
    now = now or datetime.now()
    return (now + timedelta(days=1)).date() if now.hour >= 12 else now.date()


def read_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {}


def write_state(**kw):
    s = read_state()
    s.update(kw)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(s, indent=2))


def running_pid():
    pid = read_state().get("pid")
    if pid:
        try:
            os.kill(pid, 0)
            return pid
        except OSError:
            pass
    return None


# ---------- queue ----------

def ensure_queue():
    if not QUEUE.exists():
        QUEUE.parent.mkdir(parents=True, exist_ok=True)
        QUEUE.write_text(QUEUE_HEADER, encoding="utf-8")


def add(line):
    line = line.strip()
    if not line.startswith("- ["):
        line = "- [ ] " + line
    m = TASK.match(line)
    if not m:
        raise ValueError("format: 'ask :: prompt' · 'summarize <files> :: focus' · 'work <repo> [run] :: task'")
    problem = check(m.group(1), m.group(2))
    if problem:
        raise ValueError(problem)
    ensure_queue()
    with QUEUE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    return line


def pending():
    ensure_queue()
    return [l for l in QUEUE.read_text(encoding="utf-8").splitlines() if TASK.match(l)]


def mark(line, mark_char, note=""):
    text = QUEUE.read_text(encoding="utf-8")
    new = line.replace("- [ ]", f"- [{mark_char}]", 1) + (f"  → {note}" if note else "")
    QUEUE.write_text(text.replace(line, new, 1), encoding="utf-8")


def check(kind, args):
    """None if the task looks runnable, else why not (checked when adding and before running)."""
    try:
        words = shlex.split(args)
    except ValueError:
        return "unbalanced quotes in the paths"
    if kind == "convert":
        return "convert takes no files; put them in 00_Inbox/convert" if words else None
    if kind == "cards":
        return "cards takes no files" if words else None
    if kind == "summarize" and not words:
        return "summarize needs at least one file"
    if kind in ("ask", "summarize"):
        for w in words:
            p = Path(w).expanduser()
            if qwen.is_private(p):
                return f"{p} is private"
            if not p.is_file():
                return f"{p} is not a file"
        return None
    words = [w for w in words if w != "run"]
    if len(words) != 1:
        return "work needs exactly one folder (plus optional 'run')"
    wd = Path(words[0]).expanduser()
    if not (wd / ".git").exists():
        return f"{wd} is not a git repo; night coding only runs in git repos so you can review the diff"
    if qwen.is_private(wd):
        return f"{wd} is private"
    return None


# ---------- running ----------

def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower())[:40].strip("-")


def save_note(day, title, body, kind):
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"{day.isoformat()}-{slug(title)}.md"
    path.write_text(f"---\ntags: [night, qwen-draft]\ncreated: {datetime.now():%Y-%m-%d %H:%M}\n---\n"
                    f"> Night-shift {kind} by local Qwen. **Unchecked draft**: verify before you rely on it.\n\n"
                    f"**Task:** {title}\n\n{body.strip()}\n", encoding="utf-8")
    return path


def run_convert(stop_at):
    """The note converter on everything in the drop folder (stops between two jobs when time is up)."""
    import convert
    done = convert.run_all(log=lambda s: write_state(current=aglow.shorten(f"convert: {s.strip()}", 80)),
                           stop=lambda: datetime.now() >= stop_at or (STATE.parent / "night.stop").exists(), steps=True)
    ready = sum(len(j["notes"]) for j in done if j["status"] == "ready")
    failed = [j for j in done if j["status"] == "failed"]
    short = f"{ready} note(s) ready for your OK" + (f", {len(failed)} job(s) failed" if failed else "")
    return not failed, short if done else "nothing to convert", None, convert.report(done)


def run_cards():
    """Qwen reads new answers on his cards. Its opinion stands beside the card (view =), nothing is changed."""
    import memory
    done = memory.check(CFG, memory.load(CFG))
    odd = [(c, r) for c, r in done if r["verdict"] != "fine"]
    return True, f"{len(done)} answers checked, look again at {len(odd)}", None, "\n".join(
        f"- **{c.q}** ({r['verdict']}) {r['hint']}" for c, r in odd)


def wait_for(jid, end):
    """Wait for a coding task and return its job. It always comes back: a worker that died is noticed, and when the
    time is up the worker is asked to stop, then ended."""
    asked = None
    while True:
        running = worker.process(jid)       # looked up before the status: a job that finishes just now has not died
        job = json.loads((worker.JOBS / jid / "job.json").read_text())
        if job["status"] in ("done", "failed"):
            return job
        if not running:
            return worker.give_up(jid, "the worker process died (killed, or out of memory)")
        if not asked and datetime.now() >= end:
            worker.request_stop(jid, "the night shift (time was up)")
            asked = time.monotonic()
        if asked and time.monotonic() - asked > GRACE:
            return worker.give_up(jid, "time was up and the worker did not stop by itself")
        time.sleep(POLL)


def run_task(kind, args, task, day, stop_at=None):
    """Returns (ok, short result, link-or-None, details)."""
    if kind == "convert":
        return run_convert(stop_at or datetime.max)
    if kind == "cards":
        return run_cards()
    if kind == "ask":
        files = shlex.split(args)
        prompt = task
        if files:
            ctx = "".join(f"\n=== {Path(f).expanduser().name} ===\n" +
                          Path(f).expanduser().read_text(encoding="utf-8", errors="replace") for f in files)
            prompt = (f"Source material (the user's own notes):\n{ctx[:CONTEXT_LIMIT]}\n\n"
                      f"Task (base it on the source material above): {task}")
        text, meta = answer(prompt)
        if NIGHT["self_check"]:
            text, meta = self_check(prompt, text, meta)
        p = save_note(day, task, text, "answer")
        return True, meta, f"[[04_Sources/night/{p.stem}]]", ""
    if kind == "summarize":
        files = shlex.split(args)
        text, meta = qwen.summarize(files, task)
        p = save_note(day, f"summary of {', '.join(Path(f).name for f in files)}", text, "summary")
        return True, meta, f"[[04_Sources/night/{p.stem}]]", f"Focus: {task}"
    words = shlex.split(args)
    allow_run = "run" in words
    wd = next(w for w in words if w != "run")
    jid = worker.new_job(task, wd, [], allow_run, 60, origin="night")
    job = wait_for(jid, min(stop_at or datetime.max, datetime.now() + timedelta(minutes=NIGHT["work_minutes"])))
    report = (worker.JOBS / jid / "result.md").read_text(encoding="utf-8").strip()
    diff = subprocess.run(["git", "-C", str(Path(wd).expanduser()), "status", "--short"],
                          capture_output=True, text=True).stdout.strip()
    why = job.get("unfinished")
    return job["status"] == "done" and not why, f"job {jid}, {job.get('steps', 0)} steps" + (f": {why}" if why else ""), None, \
        f"{report}\n\nChanged files (review with `git diff` before keeping):\n```\n{diff or '(none)'}\n```"


def answer(prompt, chat=None):
    """Ask Qwen with thinking; if it used the whole budget thinking and wrote nothing, retry without
    thinking. Raises if both tries are empty, so the task is reported as FAILED instead of 'done'."""
    chat = chat or qwen.chat
    text, meta = chat(prompt, max_tokens=24000, think=True)
    if text.strip():
        return text, meta
    text, meta2 = chat(prompt, max_tokens=16000, think=False)
    if not text.strip():
        raise RuntimeError(f"Qwen gave an empty answer twice ({meta}, then without thinking {meta2})")
    return text, f"{meta} → empty, retried without thinking {meta2}"


def self_check(prompt, draft, meta):
    """Second pass: Qwen checks its own draft for errors and returns a corrected final version."""
    review = (f"Here is a task and a draft answer.\n\nTASK:\n{prompt[-20000:]}\n\nDRAFT:\n{draft}\n\n"
              "Check the draft carefully: wrong facts, wrong formulas or numbers, wrong answers in any "
              "answer key, parts of the task that were skipped, and instructions that were not followed. "
              "Then output the corrected FINAL version only (same format as the draft). At the very end add a "
              "section '## Self-check' with 1-5 bullets saying what you corrected, or 'no changes needed'.")
    try:
        final, meta2 = answer(review)
    except Exception as e:  # keep the draft if the check fails
        return draft + f"\n\n## Self-check\n- failed: {e}", meta
    if len(final.strip()) < 0.3 * len(draft.strip()):  # the check went wrong: keep the draft
        return draft + "\n\n## Self-check\n- skipped (the review output was too short)", meta
    if "## Self-check" not in final:  # the section comes last, so the output was cut off at the length limit
        return draft + "\n\n## Self-check\n- skipped (the review was cut off before the end)", meta
    return final, f"{meta} + self-check {meta2}"


def convert_task(day):
    """A `convert` line when files wait in the note converter's drop folder (or a job is not finished)."""
    try:
        import convert
        if not convert.cc.OPTIONS["auto_night"]:
            return []
        n = len(convert.fresh_entries()) + len(convert.queue())
        if convert.cc.OPTIONS["fact_checker"] != "claude" or convert.cc.budget_left("web_checks"):       # open facts that still wait
            n += len(convert.rechecks())
    except Exception:  # the converter must never stop the night shift
        return []
    return [f"- [ ] convert :: (auto convert {day:%b %d}) {n} new or unfinished item(s) in 00_Inbox/convert"] if n else []


def cards_task(day):
    try:
        import memory
        n = len(memory.unchecked(memory.load(CFG)))
    except Exception:  # the cards must never stop the night shift
        return []
    return [f"- [ ] cards :: (auto cards {day:%b %d}) check {n} new answer(s)"] if n else []


def auto_tasks(day):
    """Lines to add automatically for the morning `day`: waiting notes, new cards, and practice for tomorrow's plan."""
    return convert_task(day) + cards_task(day) + practice_task(day)


def practice_task(day):
    if not NIGHT["auto_practice"]:
        return []
    main = aglow.read_main_today(CFG, day)
    if not main or re.match(r"(Rest|Off)\b", main["do"]):
        return []
    return [f"- [ ] ask :: (auto {day:%b %d}) Practice for tomorrow's main block. The plan says: \"{main['do']}\" "
            f"Done when: \"{main['check']}\". Write 10 practice questions that prepare a beginner for "
            "exactly this material: 4 concept checks, 4 apply/trace problems (e.g. trace a circuit or timing "
            "diagram step by step), 2 harder ones. Put ALL answers with short explanations in a separate "
            "'## Answers' section at the end, so the questions can be tried first. No internet links."]


def add_auto(day):
    ensure_queue()
    text = QUEUE.read_text(encoding="utf-8")
    added = []
    for line in auto_tasks(day):
        tag = re.search(r"\(auto [^)]+\)", line).group(0)
        if tag not in text:
            with QUEUE.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            added.append(line)
    return added


def run(until):
    stop_at = datetime.combine(morning_date(), datetime.strptime(until, "%H:%M").time())
    day = morning_date()
    write_state(pid=os.getpid(), started=datetime.now().isoformat(timespec="seconds"),
                until=stop_at.isoformat(timespec="minutes"), current=None, done=0, failed=0, finished=None)
    qwen.log_activity("night", "night_start", f"{len(pending())} tasks, until {until}")
    results = []
    done = failed = 0
    for line in pending():
        if datetime.now() >= stop_at:
            results.append(("skipped", line, "out of time", None, ""))
            continue
        if (STATE.parent / "night.stop").exists():
            break
        kind, args, task = TASK.match(line).groups()
        write_state(current=aglow.shorten(task, 80))
        t0 = time.time()
        problem = check(kind, args)
        try:
            if problem:
                raise ValueError(problem)
            ok, short, link, details = run_task(kind, args, task, day, stop_at)
        except Exception as e:
            ok, short, link, details = False, f"error: {e}", None, ""
        mins = (time.time() - t0) / 60
        mark(line, "x" if ok else "!", link or short)
        qwen.log_activity("night", f"night_{kind}", task, short, time.time() - t0, ok)
        results.append(("done" if ok else "FAILED", line, f"{short} · {mins:.0f} min", link, details))
        done += ok
        failed += not ok
        write_state(done=done, failed=failed)
    report = write_report(day, results)
    (STATE.parent / "night.stop").unlink(missing_ok=True)
    qwen.stop()  # free the GPU and RAM for the morning
    write_state(pid=None, current=None, finished=datetime.now().isoformat(timespec="seconds"), report=str(report))
    qwen.log_activity("night", "night_end", f"{done} done, {failed} failed", str(report.name))


def write_report(day, results):
    path = VAULT / "00_Inbox" / f"night-{day.isoformat()}.md"
    lines = [f"---\ntags: [night]\n---\n# Night shift report, {day:%a %d %b}", "",
             f"Finished {datetime.now():%H:%M}. Everything here is an **unchecked Qwen draft**: review it, "
             f"keep what is right. Coding changes are not committed; check them with `git diff`.", ""]
    if not results:
        lines.append("The queue was empty.")
    for status, line, short, link, details in results:
        task = TASK.match(line).group(3) if TASK.match(line) else line
        lines.append(f"## {status}: {aglow.shorten(task, 90)}")
        lines.append(f"- {short}" + (f" → {link}" if link else ""))
        if details:
            lines += ["", details]
        lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():  # a second run on the same night: add below, never wipe the first report
        old = path.read_text(encoding="utf-8").rstrip()
        body = "\n".join(lines[1:]).strip()  # drop the frontmatter and title
        path.write_text(f"{old}\n\n---\n\n# Later run\n\n{body}\n", encoding="utf-8")
    else:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def start(until=None):
    until = until or NIGHT["until"]
    if running_pid():
        return f"night shift already running (pid {running_pid()})"
    auto = add_auto(morning_date())
    n = len(pending())
    if not n:
        return "the night queue is empty; add tasks first"
    (STATE.parent / "night.stop").unlink(missing_ok=True)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    log = (STATE.parent / "night.log").open("w")
    subprocess.Popen(["systemd-inhibit", "--what=sleep:idle", "--who=Aglow", "--why=Qwen night shift",
                      sys.executable, "-I", __file__, "run", "--until", until],
                     start_new_session=True, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    return (f"night shift started: {n} task(s){f' (incl. {len(auto)} auto)' if auto else ''}, stops by {until}. "
            f"Report: 00_Inbox/night-{morning_date()}.md")


def status():
    s = read_state()
    if running_pid():
        return (f"RUNNING since {s.get('started', '?')[11:16]} until {s.get('until', '?')[11:]} · "
                f"{s.get('done', 0)} done, {s.get('failed', 0)} failed · now: {s.get('current') or '…'} · "
                f"{len(pending())} left")
    if s.get("finished"):
        return f"last night shift finished {s['finished'][:16].replace('T', ' ')} · " \
               f"{s.get('done', 0)} done, {s.get('failed', 0)} failed · {len(pending())} queued"
    return f"idle · {len(pending())} queued"


def stop():
    if not running_pid():
        return "not running"
    (STATE.parent / "night.stop").touch()
    jobs = [d for d in worker.JOBS.glob("*") if (d / "job.json").exists()
            and json.loads((d / "job.json").read_text()).get("status") == "running"]
    for d in jobs:
        worker.request_stop(d.name)
    return "stopping after the current task"


def main():
    p = argparse.ArgumentParser(prog="qwen night", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["add", "list", "start", "status", "stop", "run"])
    p.add_argument("text", nargs="*")
    p.add_argument("--until", default=None)
    a = p.parse_args()
    if a.cmd == "add":
        try:
            print("queued:", add(" ".join(a.text)))
        except ValueError as e:
            sys.exit(f"not queued: {e}")
    elif a.cmd == "list":
        print("\n".join(pending()) or "(empty)")
        auto = [l for l in auto_tasks(morning_date()) if re.search(r"\(auto [^)]+\)", l).group(0)
                not in QUEUE.read_text(encoding="utf-8")]
        if auto:
            print(f"+ {len(auto)} auto task(s) added at start: " + "; ".join(
                aglow.shorten(TASK.match(l).group(3), 60) for l in auto))
    elif a.cmd == "start":
        print(start(a.until))
    elif a.cmd == "status":
        print(status())
    elif a.cmd == "stop":
        print(stop())
    elif a.cmd == "run":
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
        run(a.until or NIGHT["until"])


if __name__ == "__main__":
    main()
