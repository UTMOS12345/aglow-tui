#!/usr/bin/env python3
"""Aglow work log: what he really did in each block, his diary, and a new plan when the day slips.

The truth is vault/99_System/work-log.jsonl. It only grows; the daily note, the dashboard and the weekly numbers are
worked out from it again every time. The whole idea is in docs/work-log-spec.md.

    aglow work                          today: planned, real, what is next
    aglow work start [words of a block] start the clock (no words: the block of now)
    aglow work done|part|no [what I did] [--stuck "…"] [--next "…"]
    aglow work note "one line"          an idea, a problem, a number
    aglow work must "text" [--date …]   the one thing that must happen that day
    aglow work late [--yes]             a new plan for the rest of today (without --yes: only show it)
    aglow work undo                     take the last line back
"""

import argparse
import json
import os
import re
import statistics
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow   # noqa: E402
import memory  # noqa: E402
import plugins  # noqa: E402

OPTIONS = {
    "fixed": ["prayer", "breakfast", "lunch", "dinner", "sleep",
              "wake", "gym", "workout", "reflection", "review"],
    "rest": ["walk", "break", "rest"],
    "flex": ["flex", "free"],
    "cut_first": ["flex", "rest", "Other", "CS", "Engineering", "Physics", "Main"],
    "areas": {},       # name -> words in a block's label; empty = AREAS below
    "piece": 25,       # no part of a split block is shorter (minutes)
    "shortest": 40,    # work is not shortened below this: then it is better cut
}
SOURCES = {"main": "Main", "skills": "Engineering", "physics": "Physics"}
AREAS = {"Main": r"main", "Physics": r"physics", "Engineering": r"engineering|skills", "CS": r"cs|code|coding"}
RESULTS = {"done": "done", "part": "partly", "no": "not done"}
BOX = {"done": "[x]", "part": "[/]", "no": "[-]"}
DAY = 24 * 60


# ---------- blocks ----------

def options(cfg):
    opt = {**OPTIONS, **cfg.get("work", {})}
    extra = {s.area: s.words for _, s in plugins.current().parts("source").values() if s.words}
    return {**opt, "areas": {**extra, **(opt["areas"] or AREAS)}}


def sources():
    """{what a block shows by itself: the area its hours count for}"""
    return {**{n: s.area for n, (_, s) in plugins.current().parts("source").items()}, **SOURCES}


def has(words, text):
    return re.search(rf"\b(?:{'|'.join(map(re.escape, words))})\b", text, re.I) if words else None


def kind(b, opt):
    """(fixed | flex | rest | work, area). A block with a source is always work."""
    label = b["label"]
    if b.get("source") and (area := sources().get(b["source"])):
        return "work", area
    if re.match(rf"\W*(?:{'|'.join(map(re.escape, opt['flex']))})\b", label, re.I):
        return "flex", "flex"
    if has(opt["fixed"], label):
        return "fixed", ""
    if has(opt["rest"], label):
        return "rest", "rest"
    return "work", next((name for name, words in opt["areas"].items() if re.search(rf"\b(?:{words})\b", label, re.I)), "Other")


def mins(hhmm):
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def clock(m):
    return f"{m // 60 % 24:02d}:{m % 60:02d}"


def span(b):
    """(start, end) in minutes; a block past midnight ends after 1440."""
    s, e = mins(b["start"]), mins(b["end"])
    return s, e + DAY * (e < s)


def length(b):
    s, e = span(b)
    return e - s


def dur(m):
    h, m = divmod(int(round(m)), 60)
    return (f"{h}h{m:02d}" if m else f"{h}h") if h else f"{m}m"


def keys(blocks):
    """(label, which one with this label) for each block: two blocks may both be called CS."""
    seen, out = Counter(), []
    for b in blocks:
        seen[b["label"]] += 1
        out.append((b["label"], seen[b["label"]]))
    return out


def flat(s):
    """One safe line for the note: no line breaks, no marker of a generated block."""
    return " ".join(str(s or "").split()).replace("<!--", "‹!--").replace("-->", "--›")


# ---------- the log ----------

@dataclass
class Entry:
    n: str
    day: date
    label: str
    k: int = 1
    area: str = ""
    plan: tuple = ("", "")
    at: datetime = None            # really started; None = only ticked
    until: datetime = None
    result: str = ""               # "" = still running
    did: str = ""
    stuck: str = ""
    next: str = ""
    order: int = 0

    @property
    def planned(self):
        return length({"start": self.plan[0], "end": self.plan[1]}) if all(self.plan) else 0

    @property
    def measured(self):
        return self.at is not None and self.until is not None

    @property
    def minutes(self):
        """Real minutes; a block that was only ticked counts as planned."""
        if self.measured:
            return max(0, (self.until - self.at).total_seconds() / 60)
        return self.planned if self.result == "done" else 0


@dataclass
class Log:
    entries: list = field(default_factory=list)
    notes: list = field(default_factory=list)       # (day, time, text, id of the block or "")
    must: dict = field(default_factory=dict)        # day -> text
    replans: dict = field(default_factory=dict)     # day -> [event]
    last: dict = None                               # the last event that still counts, for undo
    bad: int = 0                                    # unreadable lines

    @property
    def running(self):
        return next((e for e in reversed(self.entries) if not e.result), None)

    def day(self, d):
        return [e for e in self.entries if e.day == d]

    def of(self, d):
        """(label, k) -> its last entry that day."""
        return {(e.label, e.k): e for e in self.day(d)}


def log_path(cfg):
    return Path(cfg["paths"]["vault"]) / "99_System" / "work-log.jsonl"


def moment(s):
    return datetime.fromisoformat(s).replace(tzinfo=None) if s else None


def read_events(cfg):
    """(events that still count, number of unreadable lines)"""
    events, gone, bad = [], set(), 0
    for text in (aglow.read(log_path(cfg)) or "").splitlines():
        if not text.strip():
            continue
        try:
            e = json.loads(text)
            if "undo" in e:
                gone.add(e["undo"])
                continue
            e["day"], e["t"] = date.fromisoformat(e["day"]), moment(e["t"])
            events.append(e)
        except (ValueError, KeyError, TypeError):
            bad += 1
    return [e for e in events if e.get("n") not in gone], bad


def read_log(cfg):
    log = Log()
    events, log.bad = read_events(cfg)
    by = {}
    for i, e in enumerate(events):
        try:
            what = e["do"]
            if what == "start":
                x = by[e["n"]] = Entry(e["n"], e["day"], e["label"], e["k"], e["area"], tuple(e["plan"]), moment(e["at"]), order=i)
                log.entries.append(x)
            elif what == "finish":
                if e["result"] not in RESULTS:
                    raise ValueError(e["result"])
                x = by.get(e.get("of"))
                if x is None:
                    if e.get("of"):                 # its start was taken back
                        continue
                    x = Entry(e["n"], e["day"], e["label"], e["k"], e["area"], tuple(e["plan"]))
                    log.entries.append(x)
                x.at, x.until, x.result, x.order = moment(e.get("at")), moment(e.get("until")), e["result"], i
                x.did, x.stuck, x.next = e.get("did", ""), e.get("stuck", ""), e.get("next", "")
            elif what == "note":
                log.notes.append((e["day"], e["t"], e["text"], e.get("of", "")))
            elif what == "must":
                log.must[e["day"]] = e["text"]
            elif what == "replan":
                log.replans.setdefault(e["day"], []).append(e)
            else:
                raise ValueError(what)
            log.last = e
        except (ValueError, KeyError, TypeError):
            log.bad += 1
    return log


def write(cfg, day, **event):
    n = memory.append(log_path(cfg), {"day": day.isoformat(), **event})
    write_note(cfg, day)
    return n


# ---------- what he does ----------

def about(cfg, b, k):
    return {"label": b["label"], "k": k, "area": kind(b, options(cfg))[1], "plan": [b["start"], b["end"]]}


def stamp(t):
    return t.isoformat(timespec="seconds") if t else None


def start(cfg, b, k=1, now=None, day=None):
    now = now or datetime.now()
    if r := read_log(cfg).running:
        raise ValueError(f"{r.label} is still running: finish it first")
    return write(cfg, day or now.date(), do="start", at=stamp(now), **about(cfg, b, k))


def finish(cfg, result, did="", stuck="", next="", at=None, until=None):
    """End the running block. at/until: corrected times, when he forgot the clock."""
    if result not in RESULTS:
        raise ValueError("done, part or no")
    r = read_log(cfg).running
    if r is None:
        raise ValueError("no block is running")
    at, until = at or r.at, until or datetime.now()
    if until < at:
        raise ValueError("the end is before the start")
    return write(cfg, r.day, do="finish", of=r.n, label=r.label, k=r.k, area=r.area, plan=list(r.plan), result=result,
                 at=stamp(at), until=stamp(until), did=flat(did), stuck=flat(stuck), next=flat(next))


def record(cfg, b, k=1, result="done", day=None, at=None, until=None, did="", stuck="", next=""):
    """A block without the clock: ticked, written down afterwards, or not done."""
    if at and until and until < at:
        raise ValueError("the end is before the start")
    return write(cfg, day or date.today(), do="finish", of="", result=result, at=stamp(at), until=stamp(until),
                 did=flat(did), stuck=flat(stuck), next=flat(next), **about(cfg, b, k))


def note(cfg, text, now=None):
    if not flat(text):
        raise ValueError("nothing written")
    r, now = read_log(cfg).running, now or datetime.now()
    return write(cfg, r.day if r else now.date(), t=stamp(now), do="note", text=flat(text), of=r.n if r else "")


def must(cfg, day, text):
    return write(cfg, day, do="must", text=flat(text))


def untick(cfg, entry):
    """Take a whole entry back: its finish, and its start if it had one."""
    for e in read_events(cfg)[0]:
        if e.get("n") == entry.n or (e.get("of") == entry.n and e["do"] == "finish"):
            memory.append(log_path(cfg), {"undo": e["n"]})
    write_note(cfg, entry.day)


def undo(cfg, conf=None, save=None):
    """Take the last line back. A re-plan needs conf (tui.json) and save(day, blocks)."""
    e = read_log(cfg).last
    if e is None:
        return "nothing to undo"
    if e["do"] == "replan":
        if conf is None or save is None or aglow.day_schedule(conf, e["day"]) != e["after"]:
            return "the schedule was changed after the re-plan: undo it by hand"
        save(e["day"], e["before"])
    memory.append(log_path(cfg), {"undo": e["n"]})
    write_note(cfg, e["day"])
    return "taken back: " + {"start": f"start of {e.get('label')}", "finish": f"end of {e.get('label')}", "note": "the note",
                             "must": "the must-do", "replan": "the new plan"}[e["do"]]


# ---------- what comes next ----------

def carry(log, area, label="", today=None):
    """(what he wrote as "next" in his last block of this area, how often in a row it was not finished).
    Older than a week does not count: what was left alone that long is dropped."""
    if area in ("", "rest", "flex"):
        return "", 0
    since = (today or date.today()) - timedelta(days=7)
    past = sorted((e for e in log.entries if e.result and e.area == area and e.day >= since
                   and (area != "Other" or e.label == label)), key=lambda e: e.order)
    missed = 0
    for e in reversed(past):
        if e.result == "done":
            break
        missed += 1
    return (past[-1].next if past else ""), missed


def usual(log, area, today=None):
    """How much longer his finished blocks take than planned, or None before there are 5."""
    since = (today or date.today()) - timedelta(days=28)
    ratios = [e.minutes / e.planned for e in log.entries
              if e.area == area and e.result == "done" and e.measured and e.planned and e.day >= since]
    return statistics.median(ratios) if len(ratios) >= 5 else None


def is_must(b, text, opt):
    if not text:
        return False
    what, area = kind(b, opt)
    return what == "work" and (b["label"].lower() == text.lower() or bool(has([b["label"]], text))      # whole words: "CS" is in "Physics"
                               or area != "Other" and bool(has([area], text)))


def current(blocks, now, done, opt):
    """Index of the work block to start: the one of now, else the next open one, else None."""
    m, open_ = now.hour * 60 + now.minute, []
    for i, (b, key) in enumerate(zip(blocks, keys(blocks))):
        if kind(b, opt)[0] in ("work", "flex") and key not in done:
            s, e = span(b)
            if s <= m < e:
                return i
            if s > m:
                open_.append(i)
    return open_[0] if open_ else None


# ---------- a new plan for the rest of the day ----------

@dataclass
class Plan:
    after: list
    cut: list = field(default_factory=list)          # labels that got no time
    shorter: list = field(default_factory=list)      # (label, before, after) in minutes


def replan(blocks, now, log, day, opt):
    """Put the open work into the free time from now until sleep. Fixed blocks and logged blocks stay.

    First try to keep every coming block at its time and fit the missed work into the holes, then the same without flex
    and breaks. If that fails, the work is shortened and cut, and packed from now on if it still does not fit."""
    piece, text = opt["piece"], log.must.get(day, "")
    m = -(-(now.hour * 60 + now.minute) // 5) * 5                 # the next full five minutes
    logged, running = log.of(day), log.running
    keep, pend, walls = [], [], []
    for i, (b, key) in enumerate(zip(blocks, keys(blocks))):
        what, area = kind(b, opt)
        s, e = span(b)
        entry = logged.get(key)
        if entry and entry is running:
            began = running.at.hour * 60 + running.at.minute
            ends = max(m, began + length(b))
            keep.append({**b, "start": clock(began), "end": clock(ends)})
            walls.append((began, ends))
        elif what == "fixed":
            keep.append(b)
            walls.append((s, e))
        elif entry or (what != "work" and e <= m):
            keep.append(b)
        else:
            pend.append({"b": b, "what": what, "area": area, "len": e - s, "old": e - s, "i": i, "s": s,
                         "must": is_must(b, text, opt)})
    nights = [span(b)[0] for b in blocks if kind(b, opt)[0] == "fixed" and has(["sleep"], b["label"]) and span(b)[1] > m]
    limit = min(nights, default=max([span(b)[1] for b in blocks if span(b)[1] <= DAY], default=DAY))
    gaps, at = [], m
    for s, e in sorted(walls) + [(limit, limit)]:
        if min(s, limit) > at:
            gaps.append((at, min(s, limit)))
        at = max(at, e)

    late_must = any(p["must"] and p["s"] < m for p in pend)
    small = [p for p in pend if p["what"] != "work"]
    placed = None
    for drop in ([], small):
        if placed is None and not late_must:
            placed = in_place([p for p in pend if p not in drop], gaps, m, piece)
    if placed is None:
        room = sum(e - s for s, e in gaps if e - s >= piece)
        while True:
            fit(pend, room, opt)
            placed = None if late_must else in_place([p for p in pend if p["len"]], gaps, m, piece)
            if placed is None:
                placed = packed(pend, gaps, {e for _, e in walls} | {m}, piece)
            lost = sum(p["len"] for p in pend if p["what"] != "rest") - sum(e - s for p, s, e in placed if p["what"] != "rest")
            if lost <= 0 or room <= 0:
                break
            room -= lost                                          # crumbs between the holes: the least important work pays

    new, got = [], Counter()
    for p, s, e in placed:
        new.append(p["b"] if (s, e) == span(p["b"]) else {**p["b"], "start": clock(s), "end": clock(e)})
        got[p["i"]] += e - s
    asked = [p for p in pend if p["what"] != "rest"]
    return Plan(sorted(keep + new, key=lambda b: span(b)[0]), [p["b"]["label"] for p in asked if not got[p["i"]]],
                [(p["b"]["label"], p["old"], got[p["i"]]) for p in asked if 0 < got[p["i"]] < p["old"]])


def take(free, begin, need, piece):
    """Parts of at least `piece` minutes from the free time after `begin`, or None if there is not enough.
    A block that is shorter than a piece needs one hole. -> (parts, what is free then)"""
    parts, rest = [], []
    for s, e in free:
        a = max(s, begin)
        room = e - a
        use = min(need, room) if room >= min(piece, need) and need > 0 else 0
        if use and 0 < need - use < piece:                        # do not leave a crumb for the next hole
            use = need - piece if need - piece >= piece else 0
        if use:
            parts.append((a, a + use))
            need -= use
            rest += [(x, y) for x, y in ((s, a), (a + use, e)) if y > x]
        else:
            rest.append((s, e))
    return (parts, rest) if need <= 0 else None


def in_place(pend, gaps, m, piece):
    """Coming blocks at their time (or soon after it), the missed ones into the holes. None = it does not fit.
    The block of now goes on at once; or, if that breaks less, the coming blocks do not wait for its last part."""
    now = lambda p: p["s"] < m < p["s"] + p["old"]
    ways = []
    for order in (lambda p: 0 if now(p) else 1 if p["s"] >= m else 2, lambda p: 0 if p["s"] >= m else 1 if now(p) else 2):
        free, out = list(gaps), []
        for p in sorted(pend, key=lambda p: (order(p), p["i"])):
            got = take(free, max(p["s"], m), p["len"], piece)
            if got is None:
                break
            parts, free = got
            out += [(p, s, e) for s, e in parts]
        else:
            ways.append(out)
    return min(ways, key=lambda out: (len(out), sum(s != p["s"] for p, s, _ in out)), default=None)


def fit(pend, room, opt):
    """Shorten and cut until the work fits: flex and breaks first, then the areas in the order of cut_first. The last area
    there (Main) and the must-do stay whole as long as anything else can go."""
    piece, rank = opt["piece"], {a: i for i, a in enumerate(opt["cut_first"])}
    order = sorted(pend, key=lambda p: (p["must"], rank.get(p["area"], len(rank)), -p["i"]))
    for p in pend:
        p["len"] = p["old"]
    over = lambda: sum(p["len"] for p in pend) - room
    for p in order:                                               # 1. less flex, or none
        if p["what"] != "work" and over() > 0:
            want = p["len"] - over()
            p["len"] = want if want >= piece else 0
    for p in order:                                               # 2. shorter work, at least half of it
        if p["what"] == "work" and over() > 0 and not p["must"] and p["area"] != opt["cut_first"][-1]:
            p["len"] = max(p["len"] - over(), min(p["len"], max(opt["shortest"], p["old"] // 10 * 5)))
    for p in order:                                               # 3. cut
        if p["what"] == "work" and over() > 0:
            want = p["len"] - over()
            p["len"] = want if want >= piece else 0
    for p in reversed(order):                                     # what a cut freed goes back to the most important
        if p["len"] and over() < 0:
            p["len"] = min(p["old"], p["len"] - over())


def packed(pend, gaps, edges, piece):
    """One after another from now on: the must-do first, then the old order. No break next to a meal or a prayer."""
    free, out = [list(g) for g in gaps if g[1] - g[0] >= piece], []
    for p in sorted((p for p in pend if p["len"]), key=lambda p: (not p["must"], p["i"])):
        left = p["len"]
        for g in free:
            room = g[1] - g[0]
            if left <= 0:
                break
            if p["what"] == "rest" and (room - left < piece or g[0] in edges):
                continue
            use = min(left, room) if room >= min(piece, left) else 0
            if use:
                out.append((p, g[0], g[0] + use))
                g[0] += use
                left -= use
                if left < piece:
                    left = 0
    return out


def accept(cfg, day, before, plan, save):
    """Save the new plan (save(day, blocks) writes tui.json) and remember the old one."""
    save(day, plan.after)
    return write(cfg, day, do="replan", before=before, after=plan.after, cut=plan.cut)


# ---------- the daily note ----------

def line(e, notes=()):
    """One entry as a line of the daily note."""
    if e.measured:
        when = f"{e.at:%H:%M}–{e.until:%H:%M}"
        time = dur(e.minutes) + (f", plan {dur(e.planned)}" if e.planned else "")
    elif e.at:
        when, time = f"{e.at:%H:%M}–…", "running"
    else:
        when, time = f"{e.plan[0]}–{e.plan[1]}", f"~{dur(e.planned)}" if e.result == "done" else ""
    more = "".join(f" · {name}: {text}" for name, text in (("did", e.did), ("stuck", e.stuck), ("next", e.next)) if text)
    out = [f"- {BOX.get(e.result, '[ ]')} {when} **{flat(e.label)}**" + (f" ({time})" if time else "") + more]
    return out + [f"    - {t:%H:%M} {text}" for t, text in notes]


def log_block(log, day):
    out = [f"- ★ **Must-do:** {log.must[day]}"] if log.must.get(day) else []
    rows, ids = [], {e.n for e in log.day(day)}
    for e in log.day(day):
        s = e.at or datetime.combine(day, datetime.min.time()) + timedelta(minutes=mins(e.plan[0]) if e.plan[0] else 0)
        rows.append((s, line(e, [(t, text) for _, t, text, of in log.notes if of == e.n])))
    rows += [(t, [f"- {t:%H:%M} {text}"]) for d, t, text, of in log.notes if d == day and of not in ids]
    for r in log.replans.get(day, []):
        rows.append((r["t"], [f"- {r['t']:%H:%M} new plan" + (f", cut: {', '.join(map(flat, r['cut']))}" if r.get("cut") else "")]))
    return out + [l for _, lines in sorted(rows, key=lambda x: x[0]) for l in lines]


def daily(cfg, day):
    return Path(cfg["paths"]["vault"]) / "01_Daily" / f"{day.isoformat()}.md"


def write_note(cfg, day):
    """Renew the generated block under "## Log". Lines he wrote there himself stay."""
    log = read_log(cfg)
    body = "\n".join(log_block(log, day))
    path = daily(cfg, day)
    if not path.exists():
        if not body:
            return
        if day > date.today():                   # tomorrow's must-do: the note is made tomorrow, with the brief of that day
            return
        aglow.write_daily(cfg, day)
    text = path.read_text(encoding="utf-8")
    if "<!-- aglow:log:start -->" in text:
        new = aglow.replace_block(text, "aglow:log", body)
    else:
        if not body:
            return
        block = f"<!-- aglow:log:start -->\n{body}\n<!-- aglow:log:end -->\n"
        head, sep, rest = text.partition("## Log\n")
        rest = re.sub(r"\A-[ \t]*\n", "", rest)
        new = head + sep + block + rest if sep else text.rstrip() + f"\n\n## Log\n{block}"
    if new != text:
        aglow.write_safe(path, new)


def section_end(text):
    """(this section, what comes from the next heading on)"""
    end = re.search(r"^## ", text, re.M)
    return (text[:end.start()], text[end.start():]) if end else (text, "")


QUESTIONS = ("Went well", "Change tomorrow")
ANSWER = r"(^- {}:)(.*?)(?=^- (?:Went well|Change tomorrow):|^## |\Z)"


def answers(cfg, day):
    """His two evening answers as they stand in the note."""
    text = (aglow.read(daily(cfg, day)) or "").partition("## Reflection")[2]
    found = [re.search(ANSWER.format(q), text, re.S | re.M) for q in QUESTIONS]
    return [m[2].strip() if m else "" for m in found]


def reflect(cfg, day, *given):
    """Write the two answers. An answer he did not change stays exactly as it is, also with several lines."""
    path = daily(cfg, day)
    if not path.exists():
        aglow.write_daily(cfg, day)
    text = path.read_text(encoding="utf-8")
    if "## Reflection" not in text:
        text = text.rstrip() + "\n\n## Reflection\n- Went well:\n- Change tomorrow:\n"
    head, sep, tail = text.partition("## Reflection\n")
    if not sep:
        head, sep, tail = text.rstrip("\n") + "\n", "", ""
    for q, new, old in zip(QUESTIONS, given, answers(cfg, day)):
        if flat(new) == flat(old):
            continue
        said = f"- {q}: {flat(new)}".rstrip() + "\n"
        tail, n = re.subn(ANSWER.format(q), lambda m: said + "\n" * m[2].endswith("\n\n"), tail, count=1, flags=re.S | re.M)
        if not n:
            mine, more = section_end(tail)
            tail = mine.rstrip("\n") + "\n" * bool(mine.strip()) + said + ("\n" + more if more else "")
    aglow.write_safe(path, head + sep + tail)


def diary(cfg, text, now=None, day=None):
    """Add to "## Diary" in the daily note (Claude and Qwen can read it)."""
    now = now or datetime.now()
    path = daily(cfg, day or now.date())
    if not path.exists():
        aglow.write_daily(cfg, day or now.date())
    old = path.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^(#{1,2}) ", r"### ", text.strip()).replace("<!--", "‹!--")
    if "\n## Diary\n" not in old:
        old = old.rstrip() + "\n\n## Diary\n"
    head, sep, tail = old.partition("\n## Diary\n")
    mine, rest = section_end(tail)
    mine = mine.rstrip() + f"\n\n**{now:%H:%M}** {text}\n"
    aglow.write_safe(path, head + sep + mine.lstrip("\n") + (f"\n{rest}" if rest else ""))
    return path


def private(cfg, text, now=None):
    """Add to the private diary. Only appended: nothing in Aglow opens this file for reading."""
    now = now or datetime.now()
    path = Path(cfg["paths"]["vault"]) / "06_Private" / "Diary" / f"{now:%Y-%m-%d}.md"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600), "a", encoding="utf-8") as f:
        f.write(f"\n### {now:%H:%M}\n\n{text.strip()}\n")
        f.flush()
        os.fsync(f.fileno())
    return path


# ---------- numbers ----------

def first_plan(conf, log, day):
    """The blocks of a day as they were planned, before any re-planning."""
    r = log.replans.get(day)
    return r[0]["before"] if r else aglow.day_schedule(conf, day)


def planned(conf, log, day, opt):
    """area -> planned minutes (work only)."""
    out = defaultdict(int)
    for b in first_plan(conf, log, day):
        what, area = kind(b, opt)
        if what == "work":
            out[area] += length(b)
    return dict(out)


def real(log, day):
    """(area -> real minutes, was one of them only ticked)."""
    out, rough = defaultdict(float), False
    for e in log.day(day):
        if e.result and e.area not in ("", "rest"):
            out[e.area] += e.minutes
            rough |= e.result == "done" and not e.measured
    return dict(out), rough


def gap(cfg, conf, log, day):
    """A line when the schedule has clearly less Main time than the Main plan asks for, else ""."""
    try:
        plan = aglow.read_main_today(cfg, day)
    except (KeyError, OSError):
        return ""
    want = re.match(r"\s*(\d+(?:[.,]\d+)?)", plan["hours"]) if plan else None
    if not want:
        return ""
    want, have = float(want[1].replace(",", ".")) * 60, planned(conf, log, day, options(cfg)).get("Main", 0)
    return f"Main has {dur(have)} in the schedule, its plan says {dur(want)}" if want - have >= 30 else ""


def load_conf():
    try:
        return json.loads(aglow.tui_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schedule": []}


def brief(cfg, day):
    """The line for the daily note: must-do, what was left open, too little Main time. Or None."""
    log, conf = read_log(cfg), load_conf()
    out = [f"★ {log.must[day]}"] if log.must.get(day) else []
    for area in planned(conf, log, day, options(cfg)):
        text, missed = carry(log, area, today=day)
        if text or missed >= 2:
            out.append(f"{area}: {f'next {text}' if text else 'open'}" + (f" (not finished {missed} times: smaller, or drop it?)" if missed >= 2 else ""))
    if g := gap(cfg, conf, log, day):
        out.append(g)
    return f"- **Work:** {' · '.join(out)}" if out else None


def ticked(conf, day, labels, known, opt):
    """(area, planned minutes) of the work blocks ticked in the note before this log existed."""
    by = {b["label"]: b for b in aglow.day_schedule(conf, day)}
    for label in dict.fromkeys(labels):                # ticked twice still counts once
        if label in by and label not in known and kind(by[label], opt)[0] == "work":
            yield kind(by[label], opt)[1], length(by[label])


def week(cfg, monday, conf=None):
    """The table of the weekly review. Days from before this log are read from the ticks in the note."""
    log, conf, opt = read_log(cfg), conf or load_conf(), options(cfg)
    rows, plan_sum, real_sum, count, stuck = [], Counter(), Counter(), Counter(), []
    old = {d["date"]: d for d in aglow.week_stats(cfg, monday, conf)}
    today = date.today()
    diaries = notes = 0
    for i in range(7):
        d = monday + timedelta(days=i)
        entries, legacy = log.day(d), old[d]
        have, rough = real(log, d)
        results = Counter(e.result for e in log.of(d).values() if e.result and e.area not in ("", "rest"))
        for area, m in ticked(conf, d, legacy["blocks"], {e.label for e in entries}, opt):
            have[area] = have.get(area, 0) + m
            rough = True
            results["done"] += 1
        known = have or entries or d.isoformat() in conf.get("days", {})
        want = planned(conf, log, d, opt) if known and d <= today else {}
        plan_sum.update(want)
        real_sum.update(have)
        count.update(results)
        diaries += legacy["reflected"]
        notes += legacy["note"] and bool(legacy["logs"] or entries)
        stuck += [f"{d:%a} {e.label}: {e.stuck}" for e in entries if e.stuck]
        t = "~" if rough else ""
        has_main = have.get("Main", 0)
        rows.append(f"| {d:%a %d} | " + " | ".join(
            [dur(want.get("Main", 0)) if want else "—", t * bool(has_main) + dur(has_main) if have else "—",
             dur(sum(want.values())) if want else "—", t + dur(sum(have.values())) if have else "—",
             " / ".join(str(results[r]) for r in RESULTS) if results else "—", "✓" if legacy["reflected"] else "—"]) + " |")
    out = ["| Day | Main plan | Main real | Work plan | Work real | done / partly / not | Diary |", "|---|---|---|---|---|---|---|", *rows, ""]
    if real_sum or plan_sum:
        out.append("- **Hours (real of planned):** " + " · ".join(
            f"{a} {dur(real_sum[a])} of {dur(plan_sum[a])}" for a in sorted({*real_sum, *plan_sum}, key=lambda a: -plan_sum[a])))
    out.append(f"- **Totals:** {sum(real_sum.values()) / 60:.1f} h of work · {count['done']} done, {count['part']} partly, {count['no']} not done · "
               f"{notes}/7 days logged · {diaries}/7 diaries · {sum(x['captures'] for x in old.values())} captures")
    slow = [f"{a} ×{u:.1f}" for a in real_sum if (u := usual(log, a, monday + timedelta(days=6)))]
    if slow:
        out.append(f"- **Real time against the plan:** {' · '.join(slow)}")
    if stuck:
        out.append("- **Stuck:** " + " · ".join(stuck[:8]))
    if cut := Counter(c for d, rs in log.replans.items() if monday <= d < monday + timedelta(days=7) for r in rs for c in r.get("cut", [])):
        out.append("- **Cut when re-planning:** " + ", ".join(f"{c} ×{n}" if n > 1 else c for c, n in cut.most_common()))
    if "~" in "".join(rows):
        out.append("- ~ = only ticked, so the planned length is counted")
    return out


# ---------- terminal ----------

def show_plan(blocks, plan):
    old = {(b["label"], b["start"], b["end"]) for b in blocks}
    out = [f"{'→' if (b['label'], b['start'], b['end']) not in old else ' '} {b['start']}–{b['end']}  {b['label']}" for b in plan.after]
    out += [f"  shorter: {label}, {dur(a)} → {dur(b)}" for label, a, b in plan.shorter]
    return out + ([f"  no time today: {', '.join(plan.cut)}"] if plan.cut else [])


def save_day(day, blocks):
    """Write one day's blocks into tui.json, everything else as it is in the file."""
    path = aglow.tui_file()
    conf = json.loads(path.read_text(encoding="utf-8"))
    conf.setdefault("days", {})[day.isoformat()] = blocks
    aglow.write_safe(path, json.dumps(conf, indent=2, ensure_ascii=False))


def status(cfg, conf, day, now=None):
    log, opt = read_log(cfg), options(cfg)
    blocks, done = aglow.day_schedule(conf, day), log.of(day)
    out = [f"{day:%A %d %B}" + (f"  ★ {log.must[day]}" if log.must.get(day) else "")]
    for b, key in zip(blocks, keys(blocks)):
        e, (what, area) = done.get(key), kind(b, opt)
        nxt, missed = carry(log, area, b["label"], day) if what == "work" and not e else ("", 0)
        out.append(f"{BOX.get(e.result, '[▶]') if e else '[ ]'} {b['start']}–{b['end']}  {b['label']}"
                   + (f"  real {dur(e.minutes)}" if e and e.measured else "")
                   + (f"  next: {nxt}" if nxt else "") + (f"  (not finished {missed} times)" if missed >= 2 else ""))
    want, (have, rough) = planned(conf, log, day, opt), real(log, day)
    out.append("hours: " + (" · ".join(f"{a} {dur(have.get(a, 0))} of {dur(want.get(a, 0))}" for a in {**want, **have}) or "none planned"))
    if g := gap(cfg, conf, log, day):
        out.append(g)
    if log.bad:
        out.append(f"{log.bad} unreadable lines in {log_path(cfg)}")
    return out


def main(argv=None):
    p = argparse.ArgumentParser(prog="aglow work", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", nargs="?", default="status", choices=["status", "start", *RESULTS, "note", "must", "late", "undo"])
    p.add_argument("text", nargs="*")
    p.add_argument("--stuck", default="")
    p.add_argument("--next", default="")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--date", type=date.fromisoformat, default=None)
    a = p.parse_args(argv)
    cfg, conf, now, text = aglow.load_config(), load_conf(), datetime.now(), " ".join(a.text)
    day = a.date or now.date()
    blocks = aglow.day_schedule(conf, day)
    try:
        if a.cmd == "status":
            print("\n".join(status(cfg, conf, day)))
        elif a.cmd == "start":
            ks = keys(blocks)
            done = read_log(cfg).of(day)
            i = next((i for i, b in enumerate(blocks) if text.lower() in b["label"].lower() and ks[i] not in done), None) if text \
                else current(blocks, now, done, options(cfg))
            if i is None:
                sys.exit("no open block like that today")
            start(cfg, blocks[i], ks[i][1], now)
            print(f"started: {blocks[i]['label']}")
        elif a.cmd in RESULTS:
            r = read_log(cfg).running
            finish(cfg, a.cmd, text, a.stuck, a.next)
            print(f"{RESULTS[a.cmd]}: {r.label}")
        elif a.cmd == "note":
            note(cfg, text)
            print("noted")
        elif a.cmd == "must":
            must(cfg, day, text)
            print(f"must-do {day}: {flat(text) or 'none'}")
        elif a.cmd == "late":
            plan = replan(blocks, now, read_log(cfg), now.date(), options(cfg))
            print("\n".join(show_plan(blocks, plan)))
            if a.yes:
                accept(cfg, now.date(), blocks, plan, save_day)
                print("saved (aglow work undo brings the old plan back)")
        elif a.cmd == "undo":
            print(undo(cfg, conf, save_day))
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
