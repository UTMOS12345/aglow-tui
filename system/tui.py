#!/usr/bin/env python3
"""Aglow TUI — black & white command centre.

Views:  1 dash · 2 schedule · 3 deadlines · 4 maker · 5 ib · 6 agents (live) · 7 inbox · 8 shortcuts · 9 chat · 0 calendar · - notes · = memory
Global: space shortcut menu · / brain search · c capture · r refresh · s qwen on/off · h Home.md · ? help · q quit
Work:   b start the block of now, or end it (done / partly / not, then did · stuck · next) · i one line into the log
        l late: a new plan for the rest of today (you see it first) · j diary, in the evening
Dash:   tab moves between panels · [ ] show another panel in this place · w customize:
        arrows choose a panel · shift+arrows move it · ctrl+arrows change its size · a add (calendar, stats…)
        d remove · v columns/rows · u undo · r standard layout · w done   (saved by itself)
Plates: x tick/untick · a add · d delete · enter open/run   (where it makes sense)
Sched:  enter start or end the chosen block (one that is over: write it down) · x only tick it · m today's must-do ★
        u take the last line of the log back (also a new plan) · v list/blocks format · t 24 h / 12 h clock
Cal:    arrows move the day · , . month back/forward · g today   (★ starred deadline, • deadline, ◦ redo problem)
IB:     u update from ManageBac (about 2 min) · l show/hide old late tasks   (weight = the whole category · aim = average needed from now on)
Notes:  enter preview · o Obsidian · p PDF · a approve · e other folder · r write again · u public vault · d drop · n convert now
Memory: enter start today's review (on a question without an answer: write it) · a new card · p new redo problem · e write/rewrite the answer
        s one subject only (list and review), again = the next one · k Qwen checks new answers · o the file in Obsidian
        m 10 minutes more · t time of the reminder · g the graphs
        (the curve = how well you still know the chosen card: ▲ reviews, △ the next one · for the dashboard: w, a, "repeat")
Agents: n new job · m message the selected worker · k stop it · enter full report
Chat:   the agent: it knows all notes and runs Aglow for you ("tick the first block", "fetch new grades", "add a card about …", "undo")
        1-9 take a proposal · y n a answer a question · /morning /evening /inbox /week routines · /undo · /help all commands · esc leave the input
"""

import asyncio
import json
import os
import random
import re
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.geometry import NULL_OFFSET, NULL_SPACING, Region
from textual.layout import Layout, WidgetPlacement
from textual.screen import ModalScreen
from textual.theme import Theme
from rich.markdown import Markdown as RichMarkdown
from rich.theme import Theme as RichTheme
from textual.message import Message
from textual.widgets import ContentSwitcher, DataTable, Footer, Input, Label, RichLog, Static, TextArea

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow  # noqa: E402
import qwen  # noqa: E402
import worker  # noqa: E402
import assistant  # noqa: E402
import control  # noqa: E402
import night  # noqa: E402
import search  # noqa: E402
import calview  # noqa: E402
import dashlayout as dl  # noqa: E402
import embed  # noqa: E402
import fsrs  # noqa: E402
import convert  # noqa: E402
import memgraph  # noqa: E402
import memory  # noqa: E402
import review  # noqa: E402
import work as worklog  # noqa: E402  (textual has a `work` too)
import workview  # noqa: E402
import threading

CONF = aglow.tui_file()
STATE = qwen.STATE / "tui_state.json"

BANNER = [" ▄▀█ █▀▀ █   █▀█ █ █ █", " █▀█ █▄█ █▄▄ █▄█ ▀▄▀▄▀"]

DEFAULTS = {
    "dashboard": dl.default(),
    "schedule": [
        {"start": "07:30", "end": "08:00", "label": "Wake · breakfast · /morning", "source": ""},
        {"start": "08:00", "end": "11:00", "label": "Main", "source": "main"},
        {"start": "11:00", "end": "12:00", "label": "Break · lunch", "source": ""},
        {"start": "12:00", "end": "14:00", "label": "Skills", "source": "skills"},
        {"start": "14:00", "end": "15:30", "label": "School", "source": "ib"},
        {"start": "15:30", "end": "19:00", "label": "Free", "source": ""},
        {"start": "19:30", "end": "20:15", "label": "Study", "source": "physics"},
        {"start": "21:45", "end": "22:15", "label": "Log + reflection", "source": ""},
        {"start": "22:30", "end": "06:45", "label": "Sleep", "source": ""},
    ],
    "shortcuts": [
        {"key": "n", "label": "Nandgame", "cmd": "xdg-open https://nandgame.com"},
        {"key": "h", "label": "HDLBits", "cmd": "xdg-open https://hdlbits.01xz.net"},
        {"key": "a", "label": "Main plan", "cmd": "xdg-open ~/'aglow-notes/plans/Main plan.md'"},
        {"key": "t", "label": "Timeline", "cmd": "xdg-open ~/aglow-notes/plans/Timeline.md"},
        {"key": "o", "label": "Obsidian: Aglow Home", "cmd": "xdg-open 'obsidian://open?path='$HOME/aglow-notes/vault/Home.md"},
        {"key": "c", "label": "Claude in my notes", "cmd": "kitty -d ~/aglow-notes claude"},
        {"key": "g", "label": "GitHub", "cmd": "xdg-open https://github.com"},
    ],
}

QUOTES = [
    "What I cannot create, I do not understand. — Feynman",
    "Ever tried. Ever failed. Try again. Fail better. — Beckett",
    "Model it, build it, calibrate it, explain it. — al-Farghani rule",
    "Never trust one source. — al-Biruni rule",
    "Solve the whole class of problems. — al-Khwarizmi rule",
    "One in, one out. — timeline §10b",
]

MONO = Theme(
    name="aglow-mono", dark=True,
    primary="#ffffff", secondary="#9a9a9a", accent="#ffffff",
    foreground="#d8d8d8", background="#000000", surface="#000000", panel="#0c0c0c",
    success="#ffffff", warning="#ffffff", error="#ffffff", boost="#1a1a1a",
)


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    aglow.write_safe(path, json.dumps(data, indent=2, ensure_ascii=False))


EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\uFE0F\u200D]")


def mono(s):
    """Remove colour emoji so everything stays black and white."""
    return re.sub(r"\s{2,}", " ", EMOJI.sub("", s)).strip()


def hm(s):
    h, m = map(int, s.split(":"))
    return h * 60 + m


def run_detached(cmd):
    subprocess.Popen(cmd, shell=True, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ───────────────────────── modal screens ─────────────────────────

class FormScreen(ModalScreen):
    """Generic small form: fields = [(name, placeholder)]. Returns dict or None."""
    BINDINGS = [Binding("escape", "cancel", "Cancel")]

    def __init__(self, title, fields):
        super().__init__()
        self.title_text, self.fields = title, fields

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal"):
            yield Label(f"> {self.title_text}", classes="modal-title")
            for name, ph in self.fields:
                yield Input(placeholder=ph, id=f"f_{name}")
            yield Label("enter: next/save · esc: cancel", classes="hint")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        inputs = list(self.query(Input))
        i = inputs.index(event.input)
        if i < len(inputs) - 1:
            inputs[i + 1].focus()
        else:
            self.dismiss({n: self.query_one(f"#f_{n}", Input).value.strip() for n, _ in self.fields})

    def action_cancel(self) -> None:
        self.dismiss(None)


class TextScreen(ModalScreen):
    BINDINGS = [Binding("escape", "close", "Close"), Binding("q", "close", "Close")]

    def __init__(self, title, body):
        super().__init__()
        self.title_text, self.body = title, body

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal wide"):
            yield Label(f"> {self.title_text}", classes="modal-title")
            with VerticalScroll():
                yield Static(self.body)
            yield Label("esc: close", classes="hint")

    def action_close(self) -> None:
        self.dismiss(None)


class LeaderScreen(ModalScreen):
    """Shortcut menu: press a key to run it."""
    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(self, shortcuts):
        super().__init__()
        self.shortcuts = shortcuts

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal"):
            yield Label("> shortcuts", classes="modal-title")
            t = Text()
            for s in self.shortcuts:
                t.append(f" [{s['key']}] ", style="reverse bold")
                t.append(f" {s['label']}\n")
            if not self.shortcuts:
                t.append("no shortcuts yet — view 8, press a")
            yield Static(t)
            yield Label("press a key · esc: close · edit in view 8", classes="hint")

    def on_key(self, event) -> None:
        for s in self.shortcuts:
            if event.key == s["key"] or event.character == s["key"]:
                run_detached(s["cmd"])
                self.app.notify(f"run: {s['label']}")
                event.stop()
                self.dismiss(None)
                return

    def action_close(self) -> None:
        self.dismiss(None)


class SearchScreen(ModalScreen):
    """Brain search: type words or a question, enter. Meaning (local embeddings) + keywords (BM25)."""
    BINDINGS = [Binding("escape", "close", "Close"), Binding("o", "open_file", "Open file", show=False)]
    SEARCHER = None  # shared embed.Searcher: index kept in memory, refreshed after 5 minutes

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal wide"):
            yield Label("> brain search", classes="modal-title")
            yield Input(placeholder="words or a question, e.g. why is the plate field half of the gap field", id="q")
            yield DataTable(id="hits", cursor_type="row")
            yield Static("", id="snip")
            yield Label("enter: search / read · o: open file · tab: results · esc: close", classes="hint")

    def on_mount(self) -> None:
        self.results = []
        self.query_one("#hits", DataTable).add_columns("match", "file")
        self.query_one("#q", Input).focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.query_one("#snip", Static).update("searching…")
        self.run_search(event.value.strip())

    @work(thread=True, exclusive=True)
    def run_search(self, q) -> None:
        if SearchScreen.SEARCHER is None:
            SearchScreen.SEARCHER = embed.Searcher()
        sr = SearchScreen.SEARCHER
        res = sr.search(q, k=20) if q else []
        self.app.call_from_thread(self.show, res, len(sr.bm25.docs), sr.note)

    def show(self, res, n, note="") -> None:
        self.results = res
        t = self.query_one("#hits", DataTable)
        t.clear()
        home = str(Path.home())
        for score, path, _, how in res:
            t.add_row(how, str(path).replace(home, "~"))
        msg = f"{len(res)} hits in {n} notes" if res else f"no results ({n} notes)"
        self.query_one("#snip", Static).update(msg + (f" · {note}" if note else ""))
        if res:
            t.focus()

    def selected(self):
        t = self.query_one("#hits", DataTable)
        if self.results and t.cursor_row is not None and t.cursor_row < len(self.results):
            return self.results[t.cursor_row]
        return None

    def on_data_table_row_highlighted(self, event) -> None:
        r = self.selected()
        if r:
            self.query_one("#snip", Static).update(mono(r[2]) or "")

    def on_data_table_row_selected(self, event) -> None:
        r = self.selected()
        if r:
            text = r[1].read_text(encoding="utf-8", errors="replace")
            self.app.push_screen(TextScreen(r[1].name, text[:20000]))

    def action_open_file(self) -> None:
        r = self.selected()
        if r:
            subprocess.Popen(["xdg-open", str(r[1])], start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.app.notify(f"opened {r[1].name}")

    def action_close(self) -> None:
        self.dismiss(None)


class PanelScreen(ModalScreen):
    """Choose a panel for the dashboard. Returns its name."""
    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(self, panels):
        super().__init__()
        self.panels = panels

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal"):
            yield Label("> add a panel", classes="modal-title")
            yield DataTable(cursor_type="row", id="panel-list")
            yield Label("enter: add · esc: close", classes="hint")

    def on_mount(self) -> None:
        t = self.query_one(DataTable)
        t.add_columns("Panel", "Shows")
        for name in self.panels:
            t.add_row(Text(name, style="bold"), PLATES[name].ABOUT, key=name)
        t.focus()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.dismiss(event.row_key.value)

    def action_close(self) -> None:
        self.dismiss(None)


# ───────────────────────── plates ─────────────────────────

class Plate(Vertical):
    """A panel that can sit on the dashboard or fill a whole view."""
    TITLE = "plate"
    ABOUT = ""       # one line for the list of panels
    panel = ""       # its name in the dashboard layout; empty in a full view
    can_focus = False

    def compose(self) -> ComposeResult:
        yield Label(f"┤ {self.TITLE} ├", classes="plate-title")
        yield from self.body()

    def body(self):
        yield Static()

    def on_mount(self) -> None:
        self.reload()

    def reload(self) -> None:
        pass

    @property
    def table(self) -> DataTable:
        return self.query_one(DataTable)

    def cursor_key(self):
        t = self.table
        if t.row_count == 0:
            return None
        return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value


def plan_detail(cfg, source, today, rest=False):
    """What the plans say about a block today."""
    if source in ("main", "skills", "physics") and rest:
        return "rest day — off"
    if source == "main":
        a = aglow.read_main_today(cfg, today)
        return f"{a['do']} ({a['hours']} h) · done when: {a['check']}" if a else "—"
    if source == "skills":
        s = aglow.read_holiday_today(cfg, today)
        return s["do"] if s else "—"
    if source == "physics":
        p = aglow.read_physics_today(cfg, today)
        return f"{p['do']} (week {p['week']}, {p['topic']})" if p else "—"
    if source == "ib":
        ib = aglow.read_ib(cfg, today)
        return aglow.ib_next(ib) if ib else "IB data not found"
    return ""


class SchedulePlate(Plate):
    TITLE = "schedule // today"
    ABOUT = "today's blocks: start, end, tick them off"
    BINDINGS = [Binding("x", "tick", "Tick"), Binding("m", "must", "Must-do"),
                Binding("u", "undo", "Undo"), Binding("a", "add", "Add block"),
                Binding("d", "delete", "Delete block"), Binding("v", "format", "Format"),
                Binding("t", "clock", "12/24 h")]
    cols = follow = None         # follow: the row of now and the blocks when the cursor was put there

    def body(self):
        yield Static(id="day-bar")
        yield DataTable(cursor_type="row", zebra_stripes=False)

    def on_mount(self) -> None:
        self.reload()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.app.start_or_end(int(event.row_key.value))

    def action_format(self) -> None:
        f = self.app.conf.get("schedule_format", "list")
        self.app.conf["schedule_format"] = calview.FORMATS[(calview.FORMATS.index(f) + 1) % len(calview.FORMATS)] \
            if f in calview.FORMATS else "list"
        self.app.save_conf()
        self.app.notify(f"schedule format: {self.app.conf['schedule_format']}")
        self.app.reload_all()

    def action_clock(self) -> None:
        self.app.conf["clock"] = "12" if self.app.conf.get("clock", "24") == "24" else "24"
        self.app.save_conf()
        self.app.reload_all()

    def reload(self) -> None:
        app, today = self.app, date.today()
        now = datetime.now().hour * 60 + datetime.now().minute
        rest = any("Rest day" in l for l in aglow.render_today(app.cfg, today))
        t, at = self.table, self.cursor_key()
        blocks, opt, log = aglow.day_schedule(app.conf, today), worklog.options(app.cfg), app.work
        done, must = log.of(today), log.must.get(today, "")
        fmt, clock = app.conf.get("schedule_format", "list"), app.conf.get("clock", "24")
        span = calview.day_span(blocks)
        cols = (" ", "Time", calview.ruler(span, 32, clock) or "Day", "Len", "Block") if fmt == "blocks" \
            else (" ", "Time", "Block", "Task")
        if cols != self.cols:
            t.clear(columns=True)
            t.add_columns(*cols)
            self.cols = cols
        else:
            t.clear()
        row = 0
        for i, (b, key) in enumerate(zip(blocks, worklog.keys(blocks))):
            s, e = hm(b["start"]), hm(b["end"])
            current = (s <= now < e) if s < e else (now >= s or now < e)
            past = (e <= now) if s < e else False
            entry = done.get(key)
            mark = workview.MARK[entry.result] if entry else ("▷ " if current else "[ ]")
            style = "bold underline" if current else ("dim" if past or entry and entry.result else "")
            if entry and entry.result == "done":
                style = "dim strike" if not current else style
            when = Text(f"{calview.fmt_time(b['start'], clock)}–{calview.fmt_time(b['end'], clock)}", style=style)
            label = Text(("★ " if worklog.is_must(b, must, opt) else "") + b["label"], style=style + " bold" if style != "dim strike" else style)
            if fmt == "blocks":
                if entry and entry.measured:
                    label.append(f"  {worklog.dur(entry.minutes)}", style="bold not strike")
                t.add_row(Text(mark, style=style), when,
                          Text(calview.block_bar(b["start"], b["end"], span, 32), style=style),
                          Text(calview.duration(b["start"], b["end"]), style=style), label, key=str(i))
            else:
                t.add_row(Text(mark, style=style), when, label, Text(aglow.shorten(self.words(b, entry, today, rest), 90),
                                                                     style="dim" if style == "dim strike" else style), key=str(i))
            row = i if current else row
        shown = [b["label"] for b in blocks]
        if at is not None and self.follow != (int(at), shown) and self.follow and self.follow[1] == shown:
            t.move_cursor(row=int(at))                        # he moved the cursor: a reload every minute leaves it there
        else:
            self.follow = (row, shown)
            t.move_cursor(row=row)
        # day progress bar between first start and 22:30
        start, end = hm(blocks[0]["start"]) if blocks else 0, hm("22:30")
        frac = min(1, max(0, (now - start) / max(1, end - start)))
        n_done = len([e for e in done.values() if e.result == "done"])
        bar = "█" * int(frac * 30) + "░" * (30 - int(frac * 30))
        self.query_one("#day-bar", Static).update(
            Text(f" day {bar} {int(frac * 100):>3}%   blocks done {n_done}/{len(blocks)}", style="bold"))

    def words(self, b, entry, today, rest):
        """The last column: what he did, or what to do."""
        if entry and entry.result:
            said = [f"{name}: {x}" for name, x in (("did", entry.did), ("stuck", entry.stuck), ("next", entry.next)) if x]
            return " · ".join([worklog.dur(entry.minutes)] * entry.measured + said)
        return self.app.block_task(b, today, rest)

    def action_tick(self) -> None:
        key = self.cursor_key()
        if key is None:
            return
        app, blocks = self.app, aglow.day_schedule(self.app.conf, date.today())
        b, name = blocks[int(key)], worklog.keys(blocks)[int(key)]
        entry = app.work.of(date.today()).get(name)
        if entry and entry.result:
            app.log_work(worklog.untick, entry, say=f"unticked: {b['label']}")
        elif entry:
            app.log_work(worklog.finish, "done", say=f"done: {b['label']} → logged")
        else:
            app.log_work(worklog.record, b, name[1], say=f"done: {b['label']} → logged")

    def action_must(self) -> None:
        if (key := self.cursor_key()) is None:
            return
        label, today = aglow.day_schedule(self.app.conf, date.today())[int(key)]["label"], date.today()
        off = self.app.work.must.get(today) == label
        self.app.log_work(worklog.must, today, "" if off else label, say="no must-do" if off else f"★ {label}")

    def action_undo(self) -> None:
        self.app.read_schedule()
        self.app.notify(worklog.undo(self.app.cfg, self.app.conf, self.app.save_day))
        self.app.reload_all()

    def action_add(self) -> None:
        def done(r):
            if not r:
                return
            try:
                hm(r["start"]), hm(r["end"])
            except ValueError:
                self.app.notify("times must be HH:MM", severity="error")
                return
            if not r["label"]:
                return
            src = r["source"] if r["source"] in ("main", "skills", "physics", "ib") else ""
            self.app.read_schedule()
            aglow.day_schedule(self.app.conf).append({"start": r["start"], "end": r["end"], "label": r["label"], "source": src})
            aglow.day_schedule(self.app.conf).sort(key=lambda b: hm(b["start"]))
            self.app.save_conf()
            self.app.reload_all()
        self.app.push_screen(FormScreen("add schedule block", [
            ("start", "start HH:MM"), ("end", "end HH:MM"), ("label", "label, e.g. Gym"),
            ("source", "auto task (optional): main / skills / physics / ib")]), done)

    def action_delete(self) -> None:
        key = self.cursor_key()
        if key is None:
            return
        b = aglow.day_schedule(self.app.conf).pop(int(key))
        self.app.save_conf()
        self.app.notify(f"deleted block: {b['label']}")
        self.app.reload_all()


class CountdownPlate(Plate):
    TITLE = "countdown // deadlines"
    ABOUT = "coming deadlines from the timeline"
    BINDINGS = [Binding("f", "filter", "Only ⭐")]
    only_star = False

    def body(self):
        yield DataTable(cursor_type="row")

    def on_mount(self) -> None:
        self.table.add_columns("T-", "Date", "Milestone")
        self.reload()

    def reload(self) -> None:
        today = date.today()
        deadlines, err = aglow.read_deadlines(self.app.cfg, today)
        t = self.table
        t.clear()
        for d in [d for d in deadlines if d.end >= today and (d.star or not self.only_star)][:40]:
            n = (d.start - today).days
            style = "bold underline" if n <= 7 else ("bold" if d.star else ("" if n <= 30 else "dim"))
            name = mono(d.milestone)
            t.add_row(Text(aglow.days_label(d, today), style=style, justify="right"),
                      Text(("≈" if d.approx else "") + d.start.strftime("%b %d"), style=style),
                      Text(("★ " if d.star else "  ") + aglow.shorten(name, 100), style=style))
        if err:
            t.add_row("—", "—", err)

    def action_filter(self) -> None:
        self.only_star = not self.only_star
        self.reload()


class MakerPlate(Plate):
    TITLE = "maker // projects"
    ABOUT = "engineering projects and their next action"

    def body(self):
        yield DataTable(cursor_type="row")

    def on_mount(self) -> None:
        self.table.add_columns("Project", "Stage", "Next action", "Expected")
        self.reload()

    def reload(self) -> None:
        t = self.table
        t.clear()
        for r in aglow.read_maker(self.app.cfg):
            top = "TOP" in r["project"].upper()
            name = re.sub(r"\s*\(.*?\)", "", r["project"])
            st = "bold" if top else ""
            t.add_row(Text(("★ " if top else "  ") + name, style=st), Text(r["stage"], style=st),
                      Text(aglow.shorten(r["next"], 70), style=st), Text(aglow.shorten(r["expected"], 40), style="dim"))


class IBPlate(Plate):
    """Tasks (coming, late, waiting for a mark) on top, marks and targets per subject below."""
    TITLE = "ib // school"
    ABOUT = "school tasks, marks and targets"
    BINDINGS = [Binding("u", "app.ib_sync", "Update from ManageBac"), Binding("l", "old", "Old late tasks")]
    show_old = False

    def body(self):
        yield Static(id="ib-head")
        yield DataTable(cursor_type="row", id="ib-tasks")
        yield DataTable(cursor_type="row", id="ib-marks")

    def on_mount(self) -> None:
        self.table.add_columns("In", "Due", "Subject", "Weight", "Aim", "Task")
        self.query_one("#ib-marks", DataTable).add_columns("Subject", "Now", "Grade", "Marked", "Score from now on")
        self.reload()

    def action_old(self) -> None:
        self.show_old = not self.show_old
        self.reload()

    def reload(self) -> None:
        ib = aglow.read_ib(self.app.cfg, date.today())
        tasks, marks = self.table, self.query_one("#ib-marks", DataTable)
        head = self.query_one("#ib-head", Static)
        tasks.clear()
        marks.clear()
        if ib is None:
            head.update("updating from ManageBac…" if self.app.ib_syncing else "IB data not found · u update")
            return
        line = Text(f" {ib['total']}/{ib['out_of']} est. · {len(ib['coming'])} coming · "
                    f"{len(ib['waiting'])} waiting for a mark", style="bold")
        if ib["late"]:
            line.append(f" · {len(ib['late'])} LATE", style="bold reverse")
        if self.app.ib_syncing:
            line.append(" · UPDATING…", style="bold reverse")
        else:
            line.append(f" · synced {ib['synced'][5:] or '?'}{' OLD, PRESS u' if ib['stale'] else ''}",
                        style="bold reverse" if ib["stale"] else "dim")
        if ib["old"]:
            line.append(f" · l: {len(ib['old'])} old", style="dim")
        head.update(line)

        def add(rows, label, style):
            for r in rows:
                st = style(r)
                tasks.add_row(*(Text(c, style=st) for c in (
                    label(r), ("≈" if r["approx"] else "") + r["due"].strftime("%b %d"), r["subject"],
                    aglow.ib_weight(r), aglow.ib_aim(r), mono(r["title"]))))

        add(ib["late"], lambda r: "late", lambda r: "bold reverse")
        add(ib["coming"], lambda r: "today" if r["days"] == 0 else f"{r['days']}d",
            lambda r: "bold underline" if r["days"] <= 3 else ("bold" if r["days"] <= 7 else ""))
        add(ib["waiting"], lambda r: "mark?", lambda r: "dim")
        if self.show_old:
            add(ib["old"], lambda r: f"{r['days']}d", lambda r: "dim")
        for s in ib["subjects"]:
            behind = s["need"] is not None and s["percent"] is not None and s["need"] > s["percent"]
            marks.add_row(*(Text(c, style="bold" if behind else "") for c in (
                s["subject"], "—" if s["percent"] is None else f"{s['percent']:.0f}%", str(s["grade"] or "?"),
                "—" if s["coverage"] is None else f"{s['coverage']:.0f}%", aglow.ib_goal(s))))


class AgentsPlate(Plate):
    TITLE = "agents // qwen + workers (live)"
    ABOUT = "Qwen workers, live"
    BINDINGS = [Binding("enter", "open", "Report", show=False), Binding("m", "message", "Message"),
                Binding("k", "stop", "Stop job"), Binding("n", "new", "New job")]
    sel = None
    _sig = None

    def body(self):
        yield Static(id="qwen-line")
        yield DataTable(cursor_type="row", id="jobs")
        yield Label("── manager log: what Claude tells Qwen ──", classes="live-title")
        yield RichLog(id="mgr", wrap=False, markup=False, highlight=False)
        yield Label("── live: selected job ──", classes="live-title")
        yield RichLog(id="live", wrap=True, markup=False, highlight=False)

    def on_mount(self) -> None:
        self.table.add_columns("By", "Job", "Status", "Steps")
        self.reload()

    def jobs(self):
        out = []
        for d in sorted(worker.JOBS.glob("*"))[::-1][:20]:
            try:
                out.append(json.loads((d / "job.json").read_text()))
            except (OSError, ValueError):
                pass
        return out

    def reload(self) -> None:
        state = self.app.qwen_state
        dot = {"running": "●", "starting": "◐"}.get(state.split()[0], "○")
        line = Text(f" QWEN {dot} {state.upper()}   n new · m message · k stop · enter report", style="bold")
        line.append(f"\n NIGHT  {night.status()}", style="bold" if night.running_pid() else "dim")
        self.query_one("#qwen-line", Static).update(line)
        jobs = self.jobs()
        sig = [(j["id"], j["status"], j.get("steps")) for j in jobs]
        if sig != self._sig:  # only rebuild when something changed (keeps the cursor still)
            self._sig = sig
            t = self.table
            t.clear()
            for j in jobs:
                active = j["status"] in ("running", "queued")
                st = "bold" if active else ("dim" if j["status"] == "done" else "bold underline")
                by = {"claude": "claude", "chat": "chat", "tui": "you", "night": "night"}.get(j.get("origin"), "cli")
                t.add_row(Text(by, style=st),
                          Text(("▶ " if j["status"] == "running" else "  ") + aglow.shorten(j["task"], 60), style=st),
                          Text(j["status"], style=st), f"{j.get('steps', 0)}/{j['max_steps']}", key=j["id"])
            if self.sel is None and jobs:
                running = next((j for j in jobs if j["status"] == "running"), jobs[0])
                self.sel = running["id"]
            ids = [j["id"] for j in jobs]
            if self.sel in ids:
                t.move_cursor(row=ids.index(self.sel))
        self.show_live()
        self.show_manager()

    def show_manager(self, force=False):
        f = qwen.ACTIVITY
        mtime = f.stat().st_mtime if f.exists() else 0
        if not force and mtime == getattr(self, "_mgr_mtime", None):
            return
        self._mgr_mtime = mtime
        log = self.query_one("#mgr", RichLog)
        log.clear()
        lines = f.read_text(encoding="utf-8").splitlines()[-40:] if f.exists() else []
        if not lines:
            log.write(Text("nothing yet — when Claude (in Claude Code) asks Qwen or runs workers, it shows here",
                           style="dim"))
        verbs = {"qwen_ask": "ask", "qwen_summarize": "summarize", "qwen_status": "server",
                 "qwen_worker_start": "START JOB", "qwen_worker_status": "check", "qwen_worker_message": "MESSAGE",
                 "qwen_worker_stop": "STOP JOB", "night_start": "NIGHT START", "night_end": "NIGHT END",
                 "night_ask": "night ask", "night_summarize": "night sum", "night_work": "night job",
                 "qwen_night_add": "QUEUE NIGHT", "qwen_night_status": "night?"}
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            verb = verbs.get(e["tool"], e["tool"])
            loud = verb.isupper()
            row = Text()
            row.append(e["time"][11:16] + " ", style="dim")
            row.append(f"{e['who']}→qwen ", style="bold")
            row.append(f"{verb:<10}", style="bold underline" if loud else "bold")
            row.append(aglow.shorten(" ".join(e["what"].split()), 80))
            if e.get("secs"):
                row.append(f"  {e['secs']}s", style="dim")
            if not e.get("ok", True):
                row.append("  FAILED", style="bold reverse")
            log.write(row)

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.row_key and event.row_key.value != self.sel:
            self.sel = event.row_key.value
            self.show_live(force=True)

    def show_live(self, force=False):
        live = self.query_one("#live", RichLog)
        if not self.sel:
            live.clear()
            live.write(Text("no jobs yet — press n to start one, or ask in chat (9)", style="dim"))
            return
        entries = worker.transcript(self.sel, 60)
        key = (self.sel, len(entries), entries[-1] if entries else None)
        if not force and key == getattr(self, "_live_key", None):
            return
        self._live_key = key
        live.clear()
        for e in entries:
            step = f"{e.get('step', 0):>3} "
            if "user" in e:
                who = {"claude": "claude", "chat": "chat"}.get(e.get("from"), "you")
                live.write(Text(f"{step}{who}> " + e["user"], style="bold reverse"))
            elif "say" in e:
                live.write(Text(step + "qwen> " + e["say"], style="italic"))
            else:
                arg = e.get("args", {})
                what = arg.get("path") or arg.get("command") or ""
                live.write(Text(f"{step}{e['tool']:<10} {what}", style="bold"))
                if e.get("out"):
                    first = e["out"].strip().splitlines()
                    if first:
                        live.write(Text("     " + aglow.shorten(first[0], 140), style="dim"))
        res = worker.JOBS / self.sel / "result.md"
        if res.exists():
            live.write(Text("── report ──", style="bold"))
            live.write(Text(res.read_text().strip()))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_open()

    def action_open(self) -> None:
        if self.sel:
            self.app.push_screen(TextScreen(f"job {self.sel}", worker.show(self.sel, tail=30)))

    def action_message(self) -> None:
        if not self.sel:
            return
        jid = self.sel

        def done(r):
            if r and r.get("text"):
                worker.send_message(jid, r["text"], sender="you")
                self.app.notify("message sent — the worker reads it before its next step")
                self.show_live(force=True)
        self.app.push_screen(FormScreen(f"message to worker {jid[:24]}…", [("text", "e.g. also add a test for empty input")]), done)

    def action_stop(self) -> None:
        if self.sel:
            worker.request_stop(self.sel)
            self.app.notify("stop requested — it stops before its next step")

    def action_new(self) -> None:
        def done(r):
            if not r or not r.get("task") or not r.get("dir"):
                return
            try:
                jid = worker.new_job(r["task"], r["dir"], [], r.get("run", "").lower().startswith("y"), 40, origin="tui")
            except (ValueError, OSError) as e:
                self.app.notify(str(e), severity="error")
                return
            self.sel = jid
            self._sig = None
            self.app.notify(f"started {jid}")
            self.reload()
        self.app.push_screen(FormScreen("new worker job", [
            ("task", "task with a 'done when', e.g. write tests for x.py until they pass"),
            ("dir", "work folder, e.g. ~/Coding/myproject"),
            ("run", "allow sandboxed commands (tests)? y/n")]), done)


class ChatInput(TextArea):
    """Multi-line chat box: enter sends · shift+enter / ctrl+j new line · tab completes @file ·
    ↑ on the first line / ↓ on the last line walk the message history."""

    class Submitted(Message):
        def __init__(self, value):
            super().__init__()
            self.value = value

    class Complete(Message):
        pass

    class History(Message):
        def __init__(self, step):
            super().__init__()
            self.step = step

    one_key = False              # True while a question waits: y, n or a is enough, without enter

    async def _on_key(self, event) -> None:
        key = event.key
        if self.one_key and key in ("y", "n", "a") and not self.text:
            event.stop(); event.prevent_default()
            self.post_message(self.Submitted(key))
            return
        if key == "enter":
            event.stop(); event.prevent_default()
            self.post_message(self.Submitted(self.text))
            return
        if key in ("shift+enter", "ctrl+j"):
            event.stop(); event.prevent_default()
            self.insert("\n")
            return
        if key == "tab":
            event.stop(); event.prevent_default()
            self.post_message(self.Complete())
            return
        row = self.cursor_location[0]
        if key == "up" and row == 0:
            event.stop(); event.prevent_default()
            self.post_message(self.History(-1))
            return
        if key == "down" and row == self.document.line_count - 1:
            event.stop(); event.prevent_default()
            self.post_message(self.History(1))
            return
        await super()._on_key(event)


class ChatPlate(Plate):
    """The agent: streamed replies, tool steps, questions with y/n, coding mode, and a sidebar with what is going on."""
    TITLE = "aglow // agent"
    ABOUT = "talk to the Aglow agent"
    BINDINGS = [Binding("escape", "unfocus", "Leave chat", show=False),
                Binding("ctrl+k", "stop", "Stop reply"),
                Binding("ctrl+o", "model", "Model")]
    HELP = [("1-9", "take a proposal"), ("/brief", "what waits for me"), ("/morning", "set today's focus"), ("/evening", "wrap-up, reflection"),
            ("/inbox", "empty the inbox"), ("/week", "look back, plan"), ("/undo [n]", "take back changes"), ("/changes", "what it changed"),
            ("/trust [m]", "ask / normal / full"), ("/memory", "what I remember"), ("/health", "check Aglow"),
            ("/self <task>", "change Aglow's code"),
            ("/cd <dir>", "coding mode (/cd: off)"), ("/auto", "auto-approve edits"), ("/diff", "git diff"),
            ("/rewind [n]", "back to checkpoint"), ("/commit [msg]", "git commit"),
            ("/model [m]", "fast/smart/claude"), ("/claude <task>", "ask Claude Code"), ("/claude-edit", "Claude edits"), ("/review", "Claude review of the diff"),
            ("/sessions", "saved chats"), ("/resume [n]", "reopen a chat"), ("/new", "fresh chat"),
            ("@file  tab", "attach a file"), ("shift+enter", "new line"), ("ctrl+k", "stop reply"), ("ctrl+o", "next model")]
    LOUD = ("night-", "drafts", "ib-")        # new signals that he hears about in any view

    def body(self):
        with Horizontal(id="chat-wrap"):
            with Vertical(id="chat-left"):
                yield VerticalScroll(id="chat-msgs")
                yield Static(id="chat-suggest")
                yield Static(id="chat-status")
                yield ChatInput(id="chatin", soft_wrap=True, show_line_numbers=False, compact=True,
                                placeholder="ask or tell me anything · @file attaches · /help for commands")
            yield Static(id="chat-side")

    def on_mount(self) -> None:
        self.asst = assistant.Assistant(self.app)
        self.busy, self.cur, self.buf, self.thinking, self.doing = False, None, "", 0, ""
        self.history, self.hpos = [], 0
        self.suggestions, self.files_cache = [], (None, 0.0, [])
        self.signals, self.known = [], None
        self.warm, self.warming = None, False     # warm = the server (pid) that has read the instructions
        self.refresh_side()
        self.watch_signals()
        self.set_interval(60, self.watch_signals)

    def on_resize(self, event) -> None:
        self.set_class(event.size.width < 100, "slim")         # no sidebar: in a narrow window the talk needs the room

    # ---------- what waits for him ----------

    @work(thread=True, exclusive=True, group="signals")
    def watch_signals(self) -> None:
        try:
            found = self.asst.control.signals()
        except Exception as e:                    # never stops the dashboard
            found = [control.Signal("broken", f"the briefing could not be made: {e}", "/health")]
        self.app.call_from_thread(self.got_signals, found)

    def got_signals(self, found) -> None:
        first, self.signals = self.known is None, found
        if first:
            self.brief()
        else:
            for x in found:
                if x.key not in self.known and x.key.startswith(self.LOUD):
                    self.note(f"  ● {x.text}")
                    if self.app.view != "chat":
                        self.app.notify(f"{x.text} (9)")
        self.known = {x.key for x in found} | (self.known or set())
        self.refresh_side()

    def brief(self) -> None:
        """Made by code, so it is there at once: the time, the block, what waits, each with a number to take it."""
        hour = datetime.now().hour
        t = Text(f"Good {'morning' if 4 <= hour < 12 else 'afternoon' if hour < 18 else 'evening'}.\n", style="bold")
        t.append(f"{self.asst.control.line()}\n", style="dim")
        if focus := aglow.read_focus(self.app.cfg, date.today()):         # from the note: the app may still be starting
            items = [re.sub(r"^[-*\d.)\s]+|\*\*", "", l) for l in focus if re.match(r"\d\.", l)]
            if items:
                t.append("focus: ", style="bold")
                t.append(aglow.shorten(" · ".join(re.split(r"[:(]", i)[0].strip() for i in items), 100) + "\n")
        for i, x in enumerate(self.signals[:9], 1):
            t.append(f" {i} " if x.ask else " · ", style="bold reverse" if x.ask else "dim")
            t.append(f" {mono(x.text)}\n")
        t.append("a number takes it · or just say what you need · /help", style="dim")
        self.add(Static(t, classes="m-brief"))

    # ---------- drawing ----------

    def add(self, widget):
        box = self.query_one("#chat-msgs", VerticalScroll)
        box.mount(widget)
        kids = list(box.children)
        for old in kids[:-300]:
            old.remove()
        box.scroll_end(animate=False)
        return widget

    def note(self, text):
        self.add(Static(Text(text, style="dim"), classes="m-note"))

    def refresh_side(self) -> None:
        a = self.asst
        st = a.stats
        s = Text()

        def head(title):
            s.append(f"{title}\n", style="bold")

        def row(k, v, strong=False):
            s.append(f" {k:<7}", style="dim")
            s.append(f"{aglow.shorten(v, 25)}\n", style="bold" if strong else "")
        try:
            cur, nxt = a.control.now_and_next()
        except (KeyError, ValueError):
            cur = nxt = None
        head("NOW")
        row("block", f"{cur['label']} –{cur['end']}" if cur else "none")
        if run := self.app.work.running:
            row("clock", f"{worklog.dur((datetime.now() - run.at).total_seconds() / 60)} {run.label}", True)
        if nxt:
            row("next", f"{nxt['start']} {nxt['label']}")
        if must := self.app.work.must.get(date.today()):
            row("must", f"★ {must}")
        if self.signals:
            head("\nWAITS FOR YOU")
            for i, x in enumerate(self.signals[:7], 1):
                s.append(f" {i} " if x.ask else " · ", style="bold")
                s.append(f"{aglow.shorten(mono(x.text), 29)}\n", style="dim")
        if a.plan:
            done = sum(d for _, d in a.plan)
            head(f"\nPLAN {done}/{len(a.plan)}")
            for step, d in a.plan[:12]:
                s.append(" ✔ " if d else " ○ ", style="bold" if not d else "dim")
                s.append(f"{aglow.shorten(step, 29)}\n", style="dim strike" if d else "")
        try:
            changes = [e for e in a.control.journal.entries(12) if e["when"][:10] == date.today().isoformat() and not e.get("undone")]
        except OSError:
            changes = []
        if changes:
            head(f"\nCHANGED TODAY {len(changes)}")
            for e in changes[:4]:
                s.append(f" {aglow.shorten(e['what'], 32)}\n", style="dim")
        if a.checkpoints:
            head(f"\nCHECKPOINTS {len(a.checkpoints)}")
            for i, (_, label, when) in enumerate(a.checkpoints[-3:], len(a.checkpoints) - min(3, len(a.checkpoints)) + 1):
                s.append(f" #{i} {when} ", style="bold")
                s.append(f"{aglow.shorten(label, 22)}\n", style="dim")
        if a.changed:
            head("\nFILES CHANGED")
            for f in a.changed[-8:]:
                s.append(f" {aglow.shorten(f.name, 30)}\n")
        head("\nSESSION")
        row("model", {"fast": "qwen fast", "smart": "qwen smart", "claude": "CLAUDE"}[a.model], a.model == "claude")
        row("trust", {"ask": "asks for every change", "normal": "asks for big changes", "full": "FULL: asks rarely"}[a.trust], a.trust == "full")
        if a.workdir:
            row("code", assistant.short(a.workdir), True)
            row("auto", "ON" if a.auto or a.in_copy() else "off", a.auto)
        if st["tps"]:
            row("speed", f"{st['tps']:.0f} t/s · {st['tools']} tools")
        if a.claude_calls:
            row("claude", f"{a.claude_calls} calls ≈${a.claude_cost:.2f}")
        head("\nCOMMANDS")
        for k, v in self.HELP[:12] + [("/help", "all of them")]:
            s.append(f" {k:<13}", style="bold")
            s.append(f"{v}\n", style="dim")
        self.query_one("#chat-side", Static).update(s)
        q = "on" if qwen.healthy() else "starts when you type"
        if a.waiting or a.pending:
            state = "waiting for you: y / n / a"
        elif self.busy:
            state = self.doing or (f"thinking… {self.thinking / 1000:.1f}k" if self.thinking and not self.buf else "working…")
        else:
            state = "ready"
        mode = f"code {assistant.short(a.workdir)}" if a.workdir else "aglow"
        self.query_one("#chat-status", Static).update(Text(
            f" ● {state}   ·  {a.model}  ·  {mode}  ·  trust {a.trust}"
            f"  ·  qwen {q}", style="bold" if self.busy or a.pending else "dim"))
        self.query_one("#chatin", ChatInput).one_key = bool(a.waiting or a.pending)

    def agent_event(self, e) -> None:
        kind = e[0]
        if kind == "delta":
            if self.cur is None:
                self.buf = ""
                self.cur = self.add(Static(classes="m-ai"))
            self.buf += e[1]
            self.cur.update(Text(self.buf))
            self.query_one("#chat-msgs", VerticalScroll).scroll_end(animate=False)
            return
        if kind == "thinking":
            self.thinking = e[1]
            if e[1] % 400 < 8:
                self.refresh_side()
            return
        if kind == "found":
            names = list(dict.fromkeys(h["path"].stem for h in e[1]))
            self.add(Static(Text(f"  ⌕ {aglow.shorten(' · '.join(names), 100)}", style="dim"), classes="m-tool"))
            return
        if kind == "doing":
            self.doing = e[1] + "…"
            self.refresh_side()
            return
        if kind == "say":
            if self.cur is None:
                self.cur = self.add(Static(classes="m-ai"))
            self.cur.update(RichMarkdown(e[1]))
            self.cur, self.buf = None, ""
            return
        self.cur, self.buf, self.doing = None, "", ""
        if kind == "speaker":
            self.add(Static(Text(f"◆ {e[1]}", style="bold"), classes="m-speaker"))
            return
        if kind == "tool":
            self.show_tool(*e[1:])
        elif kind == "confirm":
            self.show_confirm(e[1], e[2] if len(e) > 2 else "")
        self.refresh_side()

    def show_tool(self, name, args, result) -> None:
        from rich.console import Group
        from rich.syntax import Syntax
        if name == "plan":
            plan = self.asst.plan
            self.add(Static(Text(f"  ☰ plan  {sum(d for _, d in plan)}/{len(plan)} done", style="dim"),
                            classes="m-tool"))
            return
        res = str(result or "")
        ok = not res.startswith(("ERROR", "rejected", "declined", "He declined"))
        ours = name in control.NAMES
        line = Text()
        if ours and ok and control.level(name, args) != control.LOOK:       # something changed: say what, in one line
            line.append("  ✔ ", style="bold")
            line.append(aglow.shorten(" ".join(res.split("\n", 1)[0].split()), 110))
            self.add(Static(line, classes="m-tool"))
            return
        arg = " ".join(str(v) for v in args.values() if not isinstance(v, (list, dict))) if ours else str(next(iter(args.values()), "") if args else "")
        arg = assistant.short(arg, self.asst.workdir).replace("\n", " ")
        line.append("  ⚙ " if ok else "  ✗ ", style="bold" if ok else "bold reverse")
        line.append(f"{name} ", style="bold")
        line.append(aglow.shorten(arg, 70), style="dim")
        head = res.splitlines()[0] if res else ""
        if name == "recall" and ok:
            names = dict.fromkeys(Path(m[1]).stem for m in re.finditer(r"(?m)^\[(.+?):\d+ · ", res))
            head = " · ".join(names) or head
        line.append(f"  → {aglow.shorten(head, 80 if ours else 60)}", style="dim")
        parts = [line]
        if name == "run_command" and ok:
            tail = [l for l in res.splitlines()[1:] if l.strip()][-10:]
            if tail:
                parts.append(Text("\n".join("    │ " + aglow.shorten(l, 110) for l in tail), style="dim"))
        if name in ("edit_file", "write_file") and ok and getattr(self.asst, "last_diff", ""):
            parts.append(Syntax(self.asst.last_diff, "diff", theme="ansi_dark", background_color="default"))
        self.add(Static(Group(*parts), classes="m-tool"))

    def show_confirm(self, desc, detail) -> None:
        from rich.console import Group
        from rich.syntax import Syntax
        parts = [Text(f" approve?  {desc} ", style="bold reverse")]
        if detail:
            if detail.startswith("---") or detail.startswith("@@"):
                parts.append(Syntax(detail, "diff", theme="ansi_dark", background_color="default"))
            else:
                parts.append(Text(detail, style="dim"))
        name, args = self.asst.waiting["call"] if self.asst.waiting else self.asst.pending[0][1:]
        always = " · a yes, and don't ask again for this kind in this chat" if self.asst.can_allow(name, args) else " (this one always asks)"
        parts.append(Text(" y yes · n no" + always, style="bold"))
        self.add(Static(Group(*parts), classes="m-confirm"))

    def set_busy(self, busy) -> None:
        self.busy = busy
        if not busy:
            self.thinking, self.doing = 0, ""
        inp = self.query_one("#chatin", ChatInput)
        inp.placeholder = ("working… ctrl+k stops" if busy else
                           "approve?  y / n / a" if self.asst.pending else
                           "ask or tell me anything · @file attaches · /help for commands")
        self.refresh_side()
        if not busy and self.app.focused is None and self.app.view == "chat":      # he may be in another view by now
            inp.focus()

    # ---------- input ----------

    def on_chat_input_submitted(self, event: ChatInput.Submitted) -> None:
        text, a = event.value.strip(), self.asst
        box = self.query_one("#chatin", ChatInput)
        if a.waiting and text.lower() in ("y", "yes", "n", "no", "a", "all"):       # Claude is in the middle of its turn
            box.clear()
            self.add(Static(Text(f"› {text}"), classes="m-user"))
            a.decide(text.lower()[0] in "ya", text.lower()[0] == "a")
            box.one_key = False
            return
        if not text or self.busy:
            return
        box.clear()
        self.show_suggestions([])
        if a.pending:
            k = text.lower()
            if k not in ("y", "yes", "n", "no", "a", "all"):
                self.note("  answer y, n or a first")
                return
            self.add(Static(Text(f"› {text}"), classes="m-user"))
            self.run_turn("answer", k.startswith(("y", "a")), k.startswith("a"))
            return
        self.history.append(text)
        self.hpos = len(self.history)
        if re.fullmatch(r"[1-9]", text) and int(text) <= len(self.signals) and self.signals[int(text) - 1].ask and not a.expects_answer():
            text = self.signals[int(text) - 1].ask
        if text.startswith("/") and self.command(text):
            self.refresh_side()
            return
        self.add(Static(Text(text), classes="m-user"))
        a.ask(text)
        self.run_turn("ask")

    def command(self, text) -> bool:
        a = self.asst
        cmd, _, arg = text.partition(" ")
        arg = arg.strip()
        if cmd in ("/morning", "/evening", "/inbox", "/week"):
            self.add(Static(Text(text), classes="m-user"))
            try:
                a.ask(a.routine(cmd) + (f"\n\nHe adds: {arg}" if arg else ""), shown=text)
            except (control.Refused, OSError, ValueError, KeyError) as e:
                self.note(f"  ✗ {e}")
                return True
            self.run_turn("ask")
        elif cmd == "/brief":
            self.known = None
            self.watch_signals()
        elif cmd == "/changes":
            self.note("\n".join("  " + l for l in a.control.see_changes({"n": arg if arg.isdigit() else 12}).splitlines()) + "\n  /undo [n] takes back the last ones")
        elif cmd == "/trust":
            if arg and arg not in control.TRUST:
                self.note("  /trust ask (every change asks) · normal (big changes ask) · full (only what can't be taken back asks)")
                return True
            a.trust = arg or control.TRUST[(control.TRUST.index(a.trust) + 1) % len(control.TRUST)]
            self.note("  trust → " + {"ask": "ask: every change asks y/n", "normal": "normal: small changes run at once (/undo), big ones ask y/n",
                                      "full": "full: only publishing, throwing away, Claude's limits, web pages and code merges ask y/n"}[a.trust]
                      + "\n  (for always: trust in [agent] of your config.toml)")
        elif cmd == "/health":
            self.note("  checking…")
            self.check_health()
        elif cmd in ("/view", "/review-cards"):
            self.app.show_view("review" if cmd == "/review-cards" else arg)
        elif cmd == "/self":
            if not arg:
                self.note("  usage: /self <what should change in Aglow>\n  it works in a copy, runs all tests, and asks you before anything reaches Aglow")
                return True
            self.add(Static(Text(text), classes="m-user"))
            self.run_turn("self", task=arg)
        elif cmd == "/model":
            try:
                self.note("  model → " + a.set_model(arg or None))
            except assistant.Refused as e:
                self.note(f"  ✗ {e}")
        elif cmd in ("/claude", "/claude-edit", "/review"):
            if cmd == "/review":
                task = ("Review the uncommitted changes in this folder (git diff, and new files in git status). "
                        "List real bugs and risks first, most serious first, with file:line. Be brief." +
                        (f" Focus: {arg}" if arg else ""))
            elif not arg:
                self.note(f"  usage: {cmd} <task>")
                return True
            else:
                task = arg
            if cmd == "/claude-edit" and not a.workdir:
                self.note("  /claude-edit needs a work folder (/cd <folder>)")
                return True
            if cmd == "/review" and not a.is_repo():
                self.note("  /review needs a git work folder (/cd <repo>)")
                return True
            self.add(Static(Text(text), classes="m-user"))
            self.run_turn("claude", task=task, mode="edit" if cmd == "/claude-edit" else "ask")
        elif cmd == "/new":
            a.reset()
            self.query_one("#chat-msgs", VerticalScroll).remove_children()
            self.known = None                     # the briefing again
            self.watch_signals()
        elif cmd == "/think":
            self.note("  model → " + a.set_model("fast" if a.model == "smart" else "smart"))
        elif cmd == "/auto":
            a.auto = not a.auto
            self.note("  auto-approve ON: file edits and sandboxed commands in the work folder run without asking"
                      if a.auto else "  auto-approve off: every change asks y/n")
        elif cmd in ("/cd", "/code"):
            try:
                self.note("  " + a.set_workdir(arg or None))
            except assistant.Refused as e:
                self.note(f"  ✗ {e}")
        elif cmd == "/undo":
            self.note("  " + a.take_back(int(arg) if arg.isdigit() else 1).replace("\n", "\n  "))
        elif cmd == "/diff":
            if not a.workdir:
                self.note("  no work folder (/cd <folder>)")
            else:
                from rich.syntax import Syntax
                r = subprocess.run(["git", "-C", str(a.workdir), "diff"], capture_output=True, text=True)
                out = r.stdout.strip() or r.stderr.strip() or "no changes"
                self.add(Static(Syntax(out[:12000], "diff", theme="ansi_dark", background_color="default"),
                                classes="m-tool"))
        elif cmd == "/sessions":
            rows = [x for x in assistant.list_sessions() if x[0] != a.session_id]
            if not rows:
                self.note("  no saved chats yet")
            else:
                self.note("\n".join(f"  {i:>2}  {saved[5:16].replace('T', ' ')}  {title}"
                                     + (f"  [{assistant.short(wd)}]" if wd else "")
                                     for i, (_, title, saved, wd) in enumerate(rows, 1))
                          + "\n  /resume <n> to reopen")
        elif cmd == "/resume":
            rows = [x for x in assistant.list_sessions() if x[0] != a.session_id]
            try:
                sid = rows[int(arg or 1) - 1][0]
            except (ValueError, IndexError):
                self.note("  no such chat (see /sessions)")
                return True
            a.save()
            note = a.load(sid)
            self.query_one("#chat-msgs", VerticalScroll).remove_children()
            self.replay()
            self.note(f"── reopened: {a.title()} ──" + (f"\n  {note}" if note else ""))
        elif cmd == "/memory":
            lines = [l for l in a.memory_text().splitlines() if l.startswith("- ")]
            self.note(("\n".join("  " + l for l in lines) if lines else "  nothing remembered yet")
                      + f"\n  (file: vault/{assistant.MEMORY_NAME}; edit it freely)")
        elif cmd == "/rewind":
            try:
                self.note("  " + a.rewind(int(arg) if arg else None))
            except (assistant.Refused, ValueError, IndexError) as e:
                self.note(f"  ✗ {e}")
        elif cmd == "/commit":
            self.run_commit(arg)
        elif cmd == "/help":
            self.note("\n".join(f"  {k:<14}{v}" for k, v in self.HELP))
        else:
            return False  # not a command: send it as a message
        return True

    def replay(self) -> None:
        """Redraw a loaded chat: messages and compact tool steps (results are not shown again)."""
        for m in self.asst.messages[1:]:
            if m["role"] == "user":
                if not m.get("code"):
                    self.add(Static(Text(m.get("said") or m["content"]), classes="m-user"))
            elif m["role"] == "assistant":
                for c in m.get("tool_calls") or []:
                    self.add(Static(Text(f"  ⚙ {c['function']['name']}", style="dim"), classes="m-tool"))
                if m.get("content"):
                    self.add(Static(RichMarkdown(m["content"]), classes="m-ai"))

    @work(thread=True, exclusive=True, group="health")
    def check_health(self) -> None:
        try:
            out = self.asst.control.see_health({})
        except Exception as e:
            out = f"✗ {e}"
        self.app.call_from_thread(self.note, "\n".join("  " + l for l in out.splitlines()))

    @work(thread=True, group="commit")
    def run_commit(self, message) -> None:
        call = self.app.call_from_thread
        call(self.note, "  committing…" if message else "  writing a commit message…")
        try:
            out = self.asst.commit(message or None)
        except (assistant.Refused, OSError) as e:
            out = f"✗ {e}"
        call(self.note, "  " + out)

    def on_chat_input_history(self, event: ChatInput.History) -> None:
        if not self.history:
            return
        self.hpos = max(0, min(len(self.history), self.hpos + event.step))
        box = self.query_one("#chatin", ChatInput)
        box.load_text(self.history[self.hpos] if self.hpos < len(self.history) else "")
        box.move_cursor(box.document.end)

    def action_model(self) -> None:
        try:
            self.note("  model → " + self.asst.set_model())
        except assistant.Refused as e:
            self.note(f"  ✗ {e}")
        self.refresh_side()

    # ---------- @file completion ----------

    def file_list(self):
        """Paths to offer after @: the work folder's files, or the vault + Aglow code (relative to the notes folder)."""
        import os
        import time as _t
        base = self.asst.workdir or aglow.place.DATA
        key, when, files = self.files_cache
        if key == base and _t.time() - when < 60:
            return files
        skip = {".git", "node_modules", "__pycache__", "sim_build", "build", ".venv", "venv", ".obsidian",
                "_ARCHIVE", "06_Private", "jobs", ".cache"}
        out = []
        for root, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if d not in skip and not d.startswith(".")]
            for n in names:
                if not n.startswith(".") and not n.endswith((".pyc", ".png", ".jpg", ".pdf", ".svg")):
                    out.append(os.path.relpath(os.path.join(root, n), base))
            if len(out) > 5000:
                break
        out.sort(key=len)
        self.files_cache = (base, _t.time(), out)
        return out

    def mention_at_cursor(self):
        box = self.query_one("#chatin", ChatInput)
        row, col = box.cursor_location
        line = box.document.get_line(row)[:col]
        m = re.search(r'@"?([^"\s]*)$', line)
        return (m, row, col) if m else (None, row, col)

    @work(thread=True, exclusive=True, group="warm")
    def warm_up(self) -> None:
        try:
            self.asst.warm_up()
            self.warm = qwen.server_pid()
        except (OSError, RuntimeError, ValueError):
            pass                                  # the real message will say what is wrong
        finally:
            self.warming = False

    def wake(self) -> None:
        """He opened the chat or types: start Qwen and let it read its instructions, once for each start of the server
        (it stops itself after 15 idle minutes, and the first reading after a start takes most of a minute)."""
        pid = qwen.server_pid()
        if self.warming or self.busy or self.asst.model == "claude" or (pid and pid == self.warm):
            return
        self.warming = True
        self.warm_up()

    def on_text_area_changed(self, event) -> None:
        if len(self.query_one("#chatin", ChatInput).text) in (3, 4):
            self.wake()
        m, _, _ = self.mention_at_cursor()
        if not m:
            self.show_suggestions([])
            return
        q = m.group(1).lower()
        files = self.file_list()
        hits = [f for f in files if Path(f).name.lower().startswith(q)] + \
               [f for f in files if q in f.lower() and not Path(f).name.lower().startswith(q)]
        self.show_suggestions(hits[:6])

    def show_suggestions(self, hits) -> None:
        self.suggestions = hits
        box = self.query_one("#chat-suggest", Static)
        box.display = bool(hits)
        if hits:
            t = Text()
            for i, h in enumerate(hits):
                t.append(" tab › " if i == 0 else "       ", style="bold" if i == 0 else "dim")
                t.append(h + ("\n" if i < len(hits) - 1 else ""), style="bold" if i == 0 else "")
            box.update(t)

    def on_chat_input_complete(self, event: ChatInput.Complete) -> None:
        m, row, col = self.mention_at_cursor()
        if not (m and self.suggestions):
            return
        choice = self.suggestions[0]
        token = f'@"{choice}" ' if " " in choice else f"@{choice} "
        box = self.query_one("#chatin", ChatInput)
        box.replace(token, (row, col - len(m.group(0))), (row, col))
        self.show_suggestions([])

    def action_stop(self) -> None:
        if self.busy:
            self.asst.cancel = True
            self.note("  stopping…")

    @work(thread=True, exclusive=True, group="chat")
    def run_turn(self, kind, yes=False, always=False, task="", mode="ask") -> None:
        call = self.app.call_from_thread
        call(self.set_busy, True)
        uses_qwen = kind != "claude" and self.asst.model != "claude"
        if uses_qwen and not qwen.healthy():
            call(self.note, "  (starting qwen: up to a minute the first time)")
        emit = lambda e: call(self.agent_event, e)  # noqa: E731
        try:
            if kind == "claude":
                a = self.asst
                a.cancel, a.emit = False, emit
                if not a.messages:
                    a.messages.append({"role": "system", "content": ""})
                a.messages.append({"role": "user", "content": f"(asked Claude Code) {task}", "said": task})
                a.turn_checkpoint = False
                text = a.claude_turn(task, mode)
                a.messages.append({"role": "assistant", "content": f"(Claude Code answered) {text}"})
                emit(("say", text))
            elif kind == "self":
                a = self.asst
                emit(("doing", "making a copy of Aglow's code"))
                if a.control.coder is None:
                    a.set_workdir(None)
                    said = a._safe_run("aglow_code", {"action": "start", "task": task})
                    emit(("tool", "aglow_code", {"action": "start"}, said))
                    if said.startswith("ERROR"):
                        raise RuntimeError(said)
                a.ask(f"Change Aglow itself: {task}\nThe copy is ready and coding mode is on in it. Look at the code first, make the smallest change that does it, "
                      f"add or fix a test, then aglow_code check, then aglow_code merge.", shown=task)
                a.advance(emit=emit)
            elif kind == "answer":
                events, more = self.asst.answer(yes, always, emit)
                for e in events:
                    emit(e)
                if not more:
                    self.asst.advance(emit=emit)
            else:
                self.asst.advance(emit=emit)
        except Exception as e:
            emit(("say", f"error: {e}"))
        try:
            self.asst.save()
        except OSError:
            pass
        call(self.set_busy, False)
        call(self.watch_signals)

    def action_unfocus(self) -> None:
        self.app.set_focus(None)


class InboxPlate(Plate):
    TITLE = "inbox // captures"
    ABOUT = "captured ideas and tasks"
    BINDINGS = [Binding("x", "tick", "Tick"), Binding("a", "add", "Capture")]

    def body(self):
        yield DataTable(cursor_type="row")

    def on_mount(self) -> None:
        self.table.add_columns(" ", "Day", "Time", "Note")
        self.reload()

    def items(self):
        out = []
        for f in sorted((self.app.cfg["paths"]["vault"] / "00_Inbox").glob("*.md"))[::-1]:
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines()):
                m = re.match(r"- \[( |x)\] (\d\d:\d\d)?\s*(.*)", line)
                if m:
                    out.append((f, i, m.group(1) == "x", m.group(2) or "", m.group(3)))
        return out

    def reload(self) -> None:
        t = self.table
        t.clear()
        for f, i, done, tm, text in self.items():
            st = "dim strike" if done else ""
            t.add_row(Text("[x]" if done else "[ ]", style=st), Text(f.stem[5:], style=st),
                      Text(tm, style=st), Text(text, style=st), key=f"{f}::{i}")

    def action_tick(self) -> None:
        key = self.cursor_key()
        if not key:
            return
        path, idx = key.rsplit("::", 1)
        p = Path(path)
        lines = p.read_text(encoding="utf-8").splitlines()
        l = lines[int(idx)]
        lines[int(idx)] = l.replace("- [ ]", "- [x]", 1) if l.startswith("- [ ]") else l.replace("- [x]", "- [ ]", 1)
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.app.reload_all()

    def action_add(self) -> None:
        self.app.action_capture()


def make_output(kind, note):
    import conv_output
    return conv_output.make(kind, note)


class NotesPlate(Plate):
    """Note converter: drafts that wait for an OK. Drop files into vault/00_Inbox/convert/."""
    TITLE = "notes // converter"
    ABOUT = "note converter: drafts that wait for your OK"
    BINDINGS = [Binding("enter", "preview", "Preview", show=False), Binding("a", "approve", "Approve"),
                Binding("e", "folder", "Other folder"), Binding("r", "reject", "Write again"),
                Binding("o", "obsidian", "Obsidian"), Binding("p", "pdf", "PDF"), Binding("b", "book", "All in one PDF"),
                Binding("f", "file_book", "File all as one"),
                Binding("u", "public", "Public vault"), Binding("m", "make", "Summary/cards"),
                Binding("s", "sync", "Renew PDFs"), Binding("d", "drop", "Drop"),
                Binding("n", "convert", "Convert now")]
    working = was_running = False

    def body(self):
        yield DataTable(cursor_type="row")
        yield Static(id="notes-info")

    def on_mount(self) -> None:
        self.table.add_columns("Note", "Type", "Goes to", "Checked", "⚠", "Gaps", "AI")
        self.reload()
        self.set_interval(3, self.watch_progress)
        self.sync_filed(False)                      # filed notes that changed: PDF and copy again, in the background

    def watch_progress(self) -> None:
        p = convert.progress()
        if p or self.was_running:
            if self.was_running and not p:
                self.reload()
            self.show_info()
        self.was_running = bool(p)

    def reload(self) -> None:
        t, row = self.table, self.table.cursor_row
        t.clear()
        self.rows = {f"{j['id']}::{n['n']}": (j, n) for j, n in convert.staged()}
        for key, (j, n) in self.rows.items():
            t.add_row(Text(aglow.shorten(n["title"], 46), style="bold"), Text(n.get("type") or "–", style="dim"),
                      Text(("+ " if n["merge"] else "") + aglow.shorten(n["target"].replace("03_Knowledge/", ""), 34)),
                      Text(aglow.shorten(n["checked"], 44), style="dim"), str(len(n["disputed"]) or ""),
                      str(n["gaps"] or ""), str(n["added"] or ""), key=key)
        if self.rows:
            t.move_cursor(row=min(row, len(self.rows) - 1))
        self.show_info()

    def current(self):
        return self.rows.get(self.cursor_key() or "")

    def show_info(self) -> None:
        t = Text()
        cur = self.current()
        if cur:
            _, n = cur
            for c in n["disputed"]:
                t.append(f"\n ⚠ {convert.readable(c['claim'])}\n", style="bold")
                t.append(f"   {convert.readable(c.get('note', ''))} ({convert.short_source(c.get('source'))})\n")
            for w in (n["problems"] + n["warnings"])[:6]:
                t.append(f" · {mono(w)}\n", style="dim")
        busy = [j for j in convert.jobs() if j["status"] in convert.OPEN]
        fresh = convert.fresh_entries()
        t.append("\n")
        for j in busy:
            what = j["status"] + (f" ({j['stage']})" if j["status"] == "running" and j.get("stage") else "")
            t.append(f" {j['title']}: {what}" + (f": {aglow.shorten(j['error'], 90)}" if j.get("error") else "") + "\n")
        if fresh:
            t.append(f" new in the drop folder: {aglow.shorten(', '.join(fresh), 100)}  (n converts now, or wait for the night shift)\n")
        if not (busy or fresh or self.rows):
            t.append(" Nothing here. Put photos, PDFs, web pages or notes into vault/00_Inbox/convert/ (one folder = one note).\n")
        if p := convert.progress():
            full = p["percent"] * 30 // 100
            t.append(f" {'█' * full}{'░' * (30 - full)} {p['percent']} %  {aglow.shorten(p['title'], 40)}: {mono(p['what'])}\n", style="bold")
        t.append(f" Claude tonight: {convert.cc.budget_left('claude_pages')} pages{convert.facts_line()}", style="dim")
        self.query_one("#notes-info", Static).update(t)

    def on_data_table_row_highlighted(self, event) -> None:
        self.show_info()

    def on_data_table_row_selected(self, event) -> None:
        self.action_preview()

    def path(self):
        cur = self.current()
        return convert.note_path(*cur) if cur else None

    def action_preview(self) -> None:
        p = self.path()
        if p and p.exists():
            self.app.push_screen(TextScreen(p.stem, RichMarkdown(convert.preview(p.read_text(encoding="utf-8")))))

    def open(self, target) -> None:
        subprocess.Popen(["xdg-open", str(target)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def action_obsidian(self) -> None:
        from urllib.parse import quote
        if self.path():
            self.open("obsidian://open?path=" + quote(str(self.path())))

    def action_pdf(self) -> None:
        cur = self.current()
        if cur and cur[1].get("pdf"):
            self.open(self.path().parent / "pdf" / cur[1]["pdf"])
        elif cur:
            self.app.notify("this draft has no PDF (see its warnings)", severity="warning")

    def action_book(self) -> None:
        cur = self.current()
        file = ((cur[0].get("book") or {}).get("file") if cur else None) or ""
        if file and Path(file).is_file():
            self.open(file)
        elif cur:
            self.app.notify("only a notebook with several notes has one PDF for all", severity="warning")

    @work(thread=True, group="notes")
    def decide(self, fn, *args, **kw) -> None:
        try:
            msg, level = fn(*args, **kw), "information"
        except Exception as e:  # a refusal is shown, never a crash
            msg, level = str(e), "error"
        self.app.call_from_thread(self.app.notify, msg, severity=level, timeout=8)
        self.app.call_from_thread(self.reload)

    def number(self):
        """The note's number in `aglow convert status` (exact, also when two titles are alike)."""
        keys = [f"{j['id']}::{n['n']}" for j, n in convert.staged()]
        key = self.cursor_key()
        return str(keys.index(key) + 1) if key in keys else None

    def ask(self, title, field, hint, then) -> None:
        num = self.number()
        if num:
            self.app.push_screen(FormScreen(title, [(field, hint)]),
                                 lambda r: then(num, r[field]) if r is not None else None)

    def action_approve(self) -> None:
        cur = self.current()
        if not cur:
            return
        n = cur[1]
        what = f"add to {n['target']}" if n["merge"] else f"file in {n['target']}"
        extra = f" · {len(n['disputed'])} disputed fact(s) stay marked" if n["disputed"] else ""
        self.ask(f"{what}?{extra}", "ok", "y = yes",
                 lambda num, v: self.decide(convert.approve, num) if v.lower() in ("y", "yes") else None)

    def action_file_book(self) -> None:
        cur = self.current()
        if not (cur and cur[0].get("notebook")):
            self.app.notify("only a notebook with several notes can be filed as one", severity="warning")
            return
        job = cur[0]
        bad = sum(len(n["disputed"]) for n in job["notes"])
        self.app.push_screen(FormScreen(f"file “{job['title']}” as ONE note + PDF + .tex? · {bad} disputed fact(s) stay marked", [("ok", "y = yes"), ("public", "also copy to the public vault? y = yes, empty = no")]),
                             lambda r: self.decide(self.file_and_publish, job["id"], r["public"].lower() in ("y", "yes"))
                             if r and r["ok"].lower() in ("y", "yes") else None)

    @staticmethod
    def file_and_publish(jid, public):
        done = convert.approve_book(jid)
        try:
            return done + ("\n" + convert.publish_book(jid, convert.PUBLIC_BOOKS) if public else "")
        except Exception as e:
            return f"{done}\nnot copied to the public vault: {e}"

    @work(thread=True, group="sync", exclusive=True)
    def sync_filed(self, now) -> None:
        said = []
        try:
            done = convert.sync(log=said.append, now=now)
        except Exception as e:                      # never stops the dashboard
            done, said = [], [f"renewing filed notes: {e}"]
        for line in [f"renewed: {', '.join(done)}"] * bool(done) + [s.strip() for s in said if "!" in s or "tick it" in s or "renewing" in s]:
            self.app.call_from_thread(self.app.notify, line, timeout=8)
        if now and not done and not said:
            self.app.call_from_thread(self.app.notify, "all filed notes are up to date")

    def action_sync(self) -> None:
        self.sync_filed(True)

    def action_make(self) -> None:
        def go(r):
            if r and r["kind"]:
                kind = next((k for k in ("summary", "cards", "practice") if k.startswith(r["kind"].lower())), r["kind"])
                self.app.notify(f"making {kind}: the local Qwen needs about a minute")
                self.decide(make_output, kind, r["note"] or (str(self.path()) if self.path() else ""))
        self.app.push_screen(FormScreen("make more from a note", [("kind", "summary, cards or practice"), ("note", "which note? empty = the selected draft")]), go)

    def action_folder(self) -> None:
        self.ask("file in which folder?", "to", "e.g. 03_Knowledge/Physics",
                 lambda num, v: self.decide(convert.approve, num, to=v) if v else None)

    def action_reject(self) -> None:
        self.ask("write it again: what should change?", "why", "e.g. keep my order, split into two notes",
                 lambda num, v: self.decide(convert.reject, num, v) if v else None)

    def action_public(self) -> None:
        self.ask("copy to the public vault: which numbered folder?", "to", "e.g. 04 Lessons",
                 lambda num, v: self.decide(convert.approve, num, public=v) if v else None)

    def action_drop(self) -> None:
        self.ask("throw this draft away? (your originals stay)", "ok", "y = yes",
                 lambda num, v: self.decide(convert.drop, num) if v.lower() in ("y", "yes") else None)

    def action_convert(self) -> None:
        if NotesPlate.working:
            self.app.notify("the converter is already running")
            return
        NotesPlate.working = True
        self.app.notify("converting: this uses Qwen and tonight's Claude budget")
        self.run_convert()

    @work(thread=True, group="convert")
    def run_convert(self) -> None:
        try:
            done = convert.run_all(log=lambda s: self.app.call_from_thread(self.show_info))
            msg = f"{sum(len(j['notes']) for j in done if j['status'] == 'ready')} draft(s) ready" if done else "nothing new to convert"
        except Exception as e:
            msg = f"converter: {e}"
        finally:
            NotesPlate.working = False
        self.app.call_from_thread(self.app.notify, msg, timeout=10)
        self.app.call_from_thread(self.reload)


class ShortcutsPlate(Plate):
    TITLE = "shortcuts // space + key"
    ABOUT = "your space + key shortcuts"
    BINDINGS = [Binding("a", "add", "Add"), Binding("d", "delete", "Delete"),
                Binding("enter", "run", "Run", show=False)]

    def body(self):
        yield DataTable(cursor_type="row")

    def on_mount(self) -> None:
        self.table.add_columns("Key", "Label", "Command")
        self.reload()

    def reload(self) -> None:
        t = self.table
        t.clear()
        for i, s in enumerate(self.app.conf["shortcuts"]):
            t.add_row(Text(f"[{s['key']}]", style="bold"), s["label"], Text(s["cmd"], style="dim"), key=str(i))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        self.action_run()

    def action_run(self) -> None:
        key = self.cursor_key()
        if key is not None:
            s = self.app.conf["shortcuts"][int(key)]
            run_detached(s["cmd"])
            self.app.notify(f"run: {s['label']}")

    def action_add(self) -> None:
        def done(r):
            if not r or not r["key"] or not r["cmd"]:
                return
            if len(r["key"]) != 1 or any(s["key"] == r["key"] for s in self.app.conf["shortcuts"]):
                self.app.notify("key must be ONE character and not used yet", severity="error")
                return
            self.app.conf["shortcuts"].append({"key": r["key"], "label": r["label"] or r["cmd"], "cmd": r["cmd"]})
            self.app.save_conf()
            self.app.reload_all()
            self.app.notify(f"added: space {r['key']} → {r['label'] or r['cmd']}")
        self.app.push_screen(FormScreen("add shortcut", [
            ("key", "one key, e.g. k"), ("label", "label, e.g. KiCad"),
            ("cmd", "command, e.g. kicad  ·  xdg-open https://…  ·  kitty -d ~/dir nvim")]), done)

    def action_delete(self) -> None:
        key = self.cursor_key()
        if key is not None:
            s = self.app.conf["shortcuts"].pop(int(key))
            self.app.save_conf()
            self.app.notify(f"deleted: {s['label']}")
            self.app.reload_all()


class StatsPlate(Plate):
    TITLE = "stats"
    ABOUT = "days to the goal, streak, blocks done, Qwen savings"

    def body(self):
        yield Static(id="stats")

    def reload(self) -> None:
        app = self.app
        t = Text()
        t.append(f" T-{app.goal_days:>3} DAYS  ", style="reverse bold")
        t.append(f"  to {self.app.cfg['home'].get('goal') or 'your goal'}\n\n")
        t.append(f" inbox open ....... {aglow.inbox_count(app.cfg)}\n")
        t.append(f" log streak ....... {app.streak()} day(s)\n")
        done = sum(e.result == "done" for e in app.work.of(date.today()).values())
        t.append(f" blocks done today  {done}/{len(aglow.day_schedule(app.conf))}\n")
        saved, qt, by = qwen.savings(7)
        t.append(f" qwen saved (7d) .. ~{saved / 1000:.1f}k claude tokens\n", style="bold")
        t.append(f"   {sum(n for n, _ in by.values())} calls · qwen did {qt / 1000:.0f}k tokens (estimate)\n\n", style="dim")
        t.append(f" > {app.quote}", style="dim italic")
        self.query_one("#stats", Static).update(t)


class CalendarPlate(Plate):
    """Month view: deadlines from the timeline (★ starred, • other) + the chosen day's blocks."""
    TITLE = "calendar"
    ABOUT = "month with deadlines, and the blocks of the chosen day"
    can_focus = True
    BINDINGS = [Binding("left", "move(-1)", "Day", show=False), Binding("right", "move(1)", "Day", show=False),
                Binding("up", "move(-7)", "Week", show=False), Binding("down", "move(7)", "Week", show=False),
                Binding("comma", "month(-1)", "Month back"), Binding("full_stop", "month(1)", "Month fwd"),
                Binding("g", "today", "Today")]

    def body(self):
        with Horizontal():
            yield Static(id="cal-grid", classes="cal-grid")
            with VerticalScroll():
                yield Static(id="cal-day")

    def on_mount(self) -> None:
        self.sel = date.today()
        self.reload()

    def on_resize(self) -> None:
        self.set_class(self.size.width < 62, "stacked")   # narrow: the day goes under the month

    def reload(self) -> None:
        if not hasattr(self, "sel"):
            self.sel = date.today()
        self.deadlines, _ = aglow.read_deadlines(self.app.cfg, date.today())
        self.render_grid()
        self.render_day()

    def render_grid(self) -> None:
        today, sel = date.today(), self.sel
        t = Text()
        t.append(f" {sel:%B %Y}\n", style="bold")
        t.append(" Mo  Tu  We  Th  Fr  Sa  Su\n", style="dim")
        for week in calview.month_cells(sel.year, sel.month):
            for d in week:
                if not d:
                    t.append("    ")
                    continue
                day = date(sel.year, sel.month, d)
                mark = calview.day_mark(self.deadlines, day)
                if mark == " " and any(x.day == day and x.problems for x in self.app.memory_days):
                    mark = "◦"
                style = "bold" if mark != " " else ""
                if day == today:
                    style += " underline"
                if day == sel:
                    style = "reverse bold"
                t.append(f"{d:>3}{mark}", style=style.strip())
            t.append("\n")
        upcoming = [x for x in self.deadlines if x.end >= today][:1]
        if upcoming:
            n = upcoming[0]
            t.append(f"\n next: {n.start:%b %d} ", style="bold")
            t.append(aglow.shorten(mono(n.milestone), 34))
        sync = STATE.parent / "calendar-sync.json"
        if sync.exists():
            n_ev = len(load_json(sync, {}).get("events", {}))
            t.append(f"\n google: 'Aglow Deadlines' · {n_ev} synced", style="dim")
        self.query_one("#cal-grid", Static).update(t)

    def render_day(self) -> None:
        sel = self.sel
        t = Text()
        t.append(f"{sel:%A %d %B %Y}\n", style="bold underline")
        hits = calview.deadlines_on(self.deadlines, sel)
        t.append("\ndeadlines\n", style="bold")
        if hits:
            for d in hits:
                span = f" (until {d.end:%b %d})" if d.end != d.start else ""
                t.append(f" {'★' if d.star else '•'} {mono(d.milestone)}{span}\n")
        else:
            t.append(" none\n", style="dim")
        if plan := next((x for x in self.app.memory_days if x.day == sel), None):
            what = memgraph.contents(plan, review.readable)
            t.append("\nrepeat\n", style="bold")
            t.append(f" {what} · {max(1, round(plan.seconds / 60))} min\n" if what else " rest day\n" if plan.rest else " nothing\n",
                     style="" if what else "dim")
        own = sel.isoformat() in self.app.conf.get("days", {})
        blocks = aglow.day_schedule(self.app.conf, sel)
        clock = self.app.conf.get("clock", "24")
        t.append(f"\nschedule{'' if own else ' (everyday template)'}\n", style="bold")
        logged = self.app.work.of(sel)
        for b, key in zip(blocks, worklog.keys(blocks)):
            t.append(f" {workview.MARK[logged[key].result] if key in logged else '   '}" if logged else "")
            t.append(f" {calview.fmt_time(b['start'], clock):>6}–{calview.fmt_time(b['end'], clock):<6} {b['label']}\n")
        self.query_one("#cal-day", Static).update(t)

    def action_move(self, step: int) -> None:
        self.sel = self.sel + timedelta(days=step)
        self.render_grid()
        self.render_day()

    def action_month(self, step: int) -> None:
        y, m = calview.shift_month(self.sel.year, self.sel.month, step)
        self.sel = calview.clamp_day(y, m, self.sel.day)
        self.render_grid()
        self.render_day()

    def action_today(self) -> None:
        self.sel = date.today()
        self.render_grid()
        self.render_day()


class MemoryGraphs(VerticalScroll):
    """What comes on which day · what he knows · what he did."""

    def compose(self):
        yield Static(classes="graphs")

    def on_resize(self) -> None:
        self.draw()

    def draw(self) -> None:
        p, w, t = self.app.memory_plan, max(30, self.scrollable_content_region.width - 1), Text()
        opt = memory.options(self.app.cfg)
        t.append(" COMING · when to repeat what\n", style="bold")
        t += memgraph.coming(self.app.memory_days, p.today, w, opt["minutes"] + 15 * opt["problems_per_day"], 14, review.readable,
                             done=bool(p.answered or p.solved))
        if p.drafts:
            t.append(f" + {len(p.drafts)} question{'s' * (len(p.drafts) != 1)} without your answer, one a day is enough\n", style="dim")
            if p.write:
                t.append(f" next to write: {p.drafts[0].topic} (e)\n", style="bold")
        t.append("\n WHAT YOU KNOW\n", style="bold")
        t += memgraph.know(p, w, opt["order"])
        t.append("\n YOUR DAYS\n", style="bold")
        t += memgraph.did(p, w, review.readable)
        self.query_one(".graphs", Static).update(t)


class RepeatPlate(Plate):
    """The graphs of the memory system as a panel for the dashboard."""
    TITLE = "repeat // what, when, how well"
    ABOUT = "graphs: what to repeat on which day, what you know, your streak"
    BINDINGS = [Binding("enter", "app.view('memory')", "Cards")]

    def body(self):
        yield Static(classes="memory-top")
        yield MemoryGraphs()

    def reload(self) -> None:
        self.query_one(".memory-top", Static).update(self.app.memory_head())
        self.query_one(MemoryGraphs).draw()


class MemoryPlate(Plate):
    """Cards and redo problems, the forgetting curve of the chosen one, and the graphs. The answers are not shown here."""
    TITLE = "memory // cards + redo problems"
    ABOUT = "cards and redo problems, with the curve of the chosen one"
    BINDINGS = [Binding("enter", "go", "Start", show=False), Binding("a", "add", "New card"), Binding("p", "problem", "Redo problem"),
                Binding("e", "write", "Edit answer"), Binding("s", "subject", "Subject"), Binding("k", "check", "Qwen check"), Binding("o", "obsidian", "Obsidian"),
                Binding("m", "more", "10 min more"), Binding("t", "remind", "Reminder"), Binding("g", "graphs", "Graphs")]
    WIDE = 120                  # cells for the list and the graphs side by side
    checking = False
    only = ""                   # one subject, or all

    def body(self):
        yield Static(classes="memory-top")
        with Horizontal():
            with Vertical(classes="memory-list"):
                yield DataTable(cursor_type="row")
                yield Static(id="memory-info")
            yield MemoryGraphs()

    def on_mount(self) -> None:
        self.reload()

    def on_resize(self) -> None:
        wide = self.size.width >= self.WIDE
        self.set_class(not wide, "narrow")
        if wide and self.has_class("only-graphs"):
            self.remove_class("only-graphs")
        self.reload()

    def action_graphs(self) -> None:
        if self.has_class("narrow"):
            self.toggle_class("only-graphs")
            (self.query_one(MemoryGraphs) if self.has_class("only-graphs") else self.table).focus()
        else:
            self.query_one(MemoryGraphs).focus()       # both are visible: the arrows scroll the graphs now

    def reload(self) -> None:
        t, row = self.table, self.table.cursor_row
        t.clear(columns=True)
        topics = memory.subjects(self.app.cfg)
        self.only = self.only if self.only in topics else ""
        p = self.plan = memory.plan(self.app.cfg, only=self.only) if self.only else self.app.memory_plan
        self.checks = memory.read_checks()
        now = {c.id: i for i, c in enumerate(p.cards + p.problems)}
        room = (self.size.width or 100) - 4
        room = room * 3 // 5 if room + 4 >= self.WIDE else room
        cols = {"When": 12, "Subject": max(map(len, topics), default=0), "Kind": 7, "Card": 0, "Knows": 10, "Hard": 5, "Qwen": 5}
        verdicts = {c.id: self.checks[c.text_hash]["verdict"] for c in p.all if c.kind != "problem" and c.body and c.text_hash in self.checks}
        for name, used in (("Subject", len(topics) > 1 and not self.only), ("Knows", p.states or p.redos), ("Hard", p.states), ("Qwen", verdicts)):
            if not used:
                del cols[name]
        free = lambda: room - 4 - sum(n + 2 for n in cols.values())
        for name in ("Hard", "Kind", "Qwen"):           # the question needs the room more
            if free() < 34:
                cols.pop(name, None)
        t.add_columns(*cols)
        asked = max(20, free())
        queue = {c.id: i for i, c in enumerate(p.drafts)}
        place = {**queue, **now}

        def rank(c):
            st = p.states.get(c.id) or p.redos.get(c.id)
            return (0 if c.id in now else 1 if c.draft else 2 if c in p.stuck else 3 if not getattr(st, "done", False) else 4,
                    place.get(c.id, 0), (st and st.due) or date.max)
        self.cards = {c.id: c for c in sorted(p.all, key=rank) if not self.only or c.topic == self.only}
        for c in self.cards.values():
            st = p.states.get(c.id)
            cells = {
                "When": Text("now" if c.id in now else memory.status_word(p, c),
                             style="bold" if c.id in now or c.draft and not queue[c.id] else "dim" if c.draft else ""),
                "Subject": Text(c.topic), "Kind": Text(c.kind, style="dim"),
                "Card": Text(memgraph.cut(review.readable(c.q), asked), style="dim" if c.draft and queue[c.id] else ""),
                "Knows": memgraph.meter(fsrs.recall((p.today - st.last).days, st.s)) if st else "✓" * p.redos[c.id].stage if c.id in p.redos else "",
                "Hard": f"{st.d:.0f}/10" if st else "",
                "Qwen": Text({"fine": "✓", "look again": "look!", "not sure": "?"}.get(verdicts.get(c.id), ""), style="dim")}
            t.add_row(*(cells[name] for name in cols), key=c.id)
        if self.cards:
            t.move_cursor(row=min(row, len(self.cards) - 1))
        head = Text(no_wrap=True)
        if self.only:
            head.append(f" only {self.only} (s) ", style="underline bold").append("  ")
        self.query_one(".memory-top", Static).update(head.append_text(self.app.memory_head()))
        self.query_one(MemoryGraphs).draw()
        self.show_info()

    def current(self):
        return self.cards.get(self.cursor_key() or "")

    def show_info(self) -> None:
        p, c, t = self.plan, self.current(), Text()
        more = [x for x in (f"{p.answered} answered today" if p.answered else "", f"{p.later} more over today's time (m)" if p.later else "",
                            f"{p.waiting} problems waiting" if p.waiting > len(p.problems) else "",
                            f"next to write: {p.drafts[0].topic} (e)" if p.write else "",
                            f"{p.bad_lines} unreadable lines in the log" if p.bad_lines else "") if x]
        t.append(f" {'enter: start' if p.words else 'Nothing due now.'}{''.join(' · ' + x for x in more)}\n", style="dim")
        if c:
            t.append(f"\n {review.readable(c.q)}\n", style="bold")
            if c.given:
                t.append("".join(f"   {x}\n" for x in c.given.splitlines() if not x.startswith("```")))
            if c.draft:
                t.append(" No answer yet. Try it on paper, then press e and write it in your own words.\n", style="dim")
            if c in p.stuck:
                t.append(" You keep forgetting this one. Make it simpler or split it, then it starts again.\n", style="dim")
            for x in memory.look(self.app.cfg, c, p.all):
                t.append(f" · {x}\n", style="dim")
            if hint := self.checks.get(c.text_hash, {}).get("hint"):
                t.append(f" Qwen: {hint}\n")
            high = self.size.height
            if high >= 26:                              # a small panel on the dashboard needs its rows for the list
                wide = self.query_one("#memory-info").size.width or 60
                t.append("\n")
                t += memgraph.card(p, c, min(wide - 1, 110), 7 if high >= 36 else 5, memory.options(self.app.cfg)["retention"])
        elif not self.cards:
            t.append("\n No cards yet. a: write the first one.\n")
        self.query_one("#memory-info", Static).update(t)

    def action_remind(self) -> None:
        def done(r):
            if r is None:
                return
            try:
                self.app.notify(memory.set_reminder(self.app.cfg, r["at"]))
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                self.app.notify(str(e), severity="error", timeout=10)
            self.app.reload_all()
        now = memory.reminder(self.app.cfg)
        self.app.push_screen(FormScreen(f"reminder, now {now or 'off'}", [("at", "time, e.g. 20:30 · empty = off · esc = no change")]), done)

    def on_data_table_row_highlighted(self, event) -> None:
        self.show_info()

    def on_data_table_row_selected(self, event) -> None:
        self.action_go()

    def start(self, extra=0) -> None:
        self.app.push_screen(review.ReviewScreen(self.app.cfg, extra, self.only), lambda _: self.app.reload_all())

    def action_go(self) -> None:
        c = self.current()
        if c and c.draft:
            self.action_write()
        elif self.plan.words:
            self.start()
        else:
            self.app.notify("nothing due now" + (f" in {self.only}" if self.only else "") + (" · m: 10 minutes more" if self.plan.later else ""))

    def action_more(self) -> None:
        self.start(10)

    def action_subject(self) -> None:
        """All subjects -> the first one -> the next one … -> all."""
        round_ = ["", *memory.subjects(self.app.cfg)]
        self.only = round_[(round_.index(self.only) + 1) % len(round_)] if self.only in round_ else ""
        self.reload()
        self.table.move_cursor(row=0)

    def subject(self):
        """The subject of a new card or problem, if he doesn't type one."""
        cur = self.current()
        return self.only or (cur.topic if cur else "Physics")

    def write_answer(self, c) -> None:
        def done(text):
            if text is None:
                return
            try:
                memory.answer(self.app.cfg, c.id, text)
            except (ValueError, OSError) as e:
                self.app.notify(str(e), severity="error", timeout=10)
                return
            self.app.notify("saved" if qwen.healthy() else "saved · k: Qwen checks it now, otherwise tonight")
            self.app.reload_all()
            if qwen.healthy():
                self.run_check()
        self.app.push_screen(review.AnswerScreen(c), done)

    def action_write(self) -> None:
        if c := self.current():
            self.write_answer(c)

    def action_add(self) -> None:
        usual = self.subject()

        def done(r):
            if not r or not r["q"]:
                return
            try:
                kind = r["kind"].lower() or "hard"
                if kind not in memory.CARD_KINDS:
                    raise ValueError(f"the kind is one of {', '.join(memory.CARD_KINDS)}")
                c = memory.add(self.app.cfg, r["topic"] or usual, r["q"], "", kind, memory.link(r["source"]))
            except (ValueError, OSError) as e:
                self.app.notify(str(e), severity="error", timeout=10)
                return
            self.app.reload_all()
            self.write_answer(c)
        self.app.push_screen(FormScreen("new card", [
            ("q", "question: when, why, which … (one idea)"), ("kind", "hard (enter) · clue · fact · explain"),
            ("source", "from: Note#Idea 7, or ~/file.md#Heading (may stay empty)"), ("topic", f"subject, old or new (enter: {usual})")]), done)

    def action_problem(self) -> None:
        usual = self.subject()

        def done(r):
            if not r or not r["q"]:
                return
            try:
                m = re.fullmatch(r"([xh×])\s*([kiat])", r["how"].strip().lower())
                if r["how"] and not m:
                    raise ValueError("how it went: x or h and a letter, e.g. x I · empty = not tried yet")
                c = memory.add(self.app.cfg, r["topic"] or usual, r["q"], "", "problem", memory.link(r["source"]), ideas=memory.link(r["ideas"]))
                called = memory.mark(self.app.cfg, c, "hint" if m[1] == "h" else "fail", m[2].upper(), first=True)[1] if m else []
            except (ValueError, OSError) as e:
                self.app.notify(str(e), severity="error", timeout=10)
                return
            self.app.notify(("comes back in 3 days" if m else "on the list, due now") + (f" · {len(called)} card(s) tomorrow" if called else ""))
            self.app.reload_all()
        self.app.push_screen(FormScreen("redo problem", [
            ("q", "problem, e.g. Zhou W3 no. 4: … or: merge sort in C, from memory"), ("how", "how did it go? x I · h A … (K I A T) · empty: not tried yet"),
            ("ideas", "ideas in it: Note#Idea 7, Note#Idea 8 (may stay empty)"), ("source", "where it stands: Note#PR 5 – … (may stay empty)"),
            ("topic", f"subject (enter: {usual})")]), done)

    def action_check(self) -> None:
        todo = len(memory.unchecked(self.plan.all))
        if not todo:
            self.app.notify("no new answers to check")
        elif self.checking:
            self.app.notify("Qwen is already reading them")
        else:
            self.app.notify(f"Qwen reads {todo} answer(s)…")
            self.run_check()

    @work(thread=True, exclusive=True, group="cards")
    def run_check(self) -> None:
        MemoryPlate.checking = True
        try:
            done = memory.check(self.app.cfg, memory.load(self.app.cfg))
            odd = sum(r["verdict"] != "fine" for _, r in done)
            msg, level = f"{len(done)} answer(s) checked" + (f", look again at {odd}" if odd else ""), "information"
        except Exception as e:  # Qwen may be off or busy; the cards work without it
            msg, level = f"Qwen could not check: {e}", "error"
        finally:
            MemoryPlate.checking = False
        self.app.call_from_thread(self.app.notify, msg, severity=level, timeout=8)
        self.app.call_from_thread(self.app.reload_all)

    def action_obsidian(self) -> None:
        c = self.current()
        if c:
            review.open_file(c.path)


class WorkPlate(Plate):
    """Planned and real hours, and what he wrote."""
    TITLE = "work // real of planned"
    ABOUT = "real hours against the plan, today and this week"

    def body(self):
        with VerticalScroll():
            yield Static(id="work-now")

    def on_resize(self) -> None:
        self.reload()

    def reload(self) -> None:
        app = self.app
        self.query_one("#work-now", Static).update(
            workview.panel(app.cfg, app.conf, app.work, date.today(), max(40, self.content_size.width - 2)))


PLATES = {"schedule": SchedulePlate, "countdown": CountdownPlate, "maker": MakerPlate,
          "ib": IBPlate, "agents": AgentsPlate, "inbox": InboxPlate,
          "shortcuts": ShortcutsPlate, "stats": StatsPlate, "chat": ChatPlate, "calendar": CalendarPlate,
          "notes": NotesPlate, "memory": MemoryPlate, "repeat": RepeatPlate, "work": WorkPlate}
VIEWS = ["dash", "schedule", "countdown", "maker", "ib", "agents", "inbox", "shortcuts", "chat", "calendar", "notes", "memory"]


class Tiles(Layout):
    """Puts the panels where dashlayout.py says (a Textual layout, so scrolling and focus know their real places)."""
    name = "tiles"

    def arrange(self, parent, children, size, greedy=True):
        spots = dl.regions(parent.plan, size.width, size.height)
        hint = Region(0, 2, size.width, 1)
        return [WidgetPlacement(Region(*spots[w.panel]) if isinstance(w, Plate) else hint, NULL_OFFSET, NULL_SPACING, w)
                for w in children if not isinstance(w, Plate) or w.panel in spots]


class Dashboard(Container):
    """The panels of view 1, placed by dashlayout.py. `w` turns on customize mode; the keys here work only in it.
    Panels are never rebuilt when they move, so a chat or a chosen calendar day stays as it is."""
    BINDINGS = [
        Binding("w,escape,enter", "done", "Done", key_display="w"),
        Binding("a", "add", "Add panel"), Binding("d,delete", "remove", "Remove", key_display="d"),
        Binding("v", "flip", "Columns/rows"), Binding("u", "undo", "Undo"), Binding("r", "reset", "Standard"),
        Binding("tab", "next(1)", show=False), Binding("shift+tab", "next(-1)", show=False),
        *[Binding(d, f"pick('{d}')", show=False) for d in dl.STEP],
        *[Binding(f"shift+{d}", f"move('{d}')", show=False) for d in dl.STEP],
        *[Binding(f"ctrl+{d}", f"resize('{d}')", show=False) for d in dl.STEP],
    ]
    KEYS = {"done", "add", "remove", "flip", "undo", "reset", "next", "pick", "move", "resize"}
    HINT = ("arrows choose · shift+arrows move · ctrl+arrows size · a add · d remove · v columns/rows · "
            "u undo · r standard · w done")

    def __init__(self, layout, **kw):
        super().__init__(**kw)
        self.plan, self.editing, self.picked, self.before, self.flipped = layout, False, None, [], (None, None)
        self.tiling = Tiles()

    @property
    def layout(self):
        return self.tiling

    def make(self, name):
        p = PLATES[name]()
        p.panel = name
        return p

    def compose(self) -> ComposeResult:
        yield Static("The dashboard is empty: press w, then a to add a panel.", id="dash-empty")
        for name in dl.names(self.plan):
            yield self.make(name)

    def on_mount(self) -> None:
        self.mark()

    def on_resize(self) -> None:
        self.mark()

    # ---------- drawing ----------

    @property
    def tiles(self):
        return {p.panel: p for p in self.children if isinstance(p, Plate)}

    def panel_of(self, widget):
        """The panel a widget belongs to, or None."""
        return next((a.panel for a in widget.ancestors_with_self if isinstance(a, Plate) and a.parent is self), None) \
            if widget else None

    def mark(self) -> None:
        """Show which panel is chosen and how big each one is (only in customize mode)."""
        spots = dl.regions(self.plan, *self.size)
        for name, p in self.tiles.items():
            p.set_class(self.editing and name == self.picked, "picked")
            p.border_subtitle = "{} {}x{}".format(name, *spots[name][2:]) if self.editing and name in spots else None
        self.query_one("#dash-empty").display = not spots
        self.set_class(self.editing, "editing")

    async def show(self, layout, picked=None) -> None:
        """Change to another layout: only panels that are new or gone are built or removed."""
        self.plan, want = layout, dl.names(layout)
        for name, p in self.tiles.items():
            if name not in want:
                await p.remove()
        for name in want:
            if name not in self.tiles:
                await self.mount(self.make(name))
        tiles, last = self.tiles, self.query_one("#dash-empty")
        for name in want:                       # tab goes through the panels in the order of the layout
            self.move_child(tiles[name], after=last)
            last = tiles[name]
        self.picked = picked if picked in want else (self.picked if self.picked in want else next(iter(want), None))
        self.mark()
        self.refresh(layout=True)
        if self.editing and self.picked:        # its new place is known only after the next drawing
            self.call_after_refresh(tiles[self.picked].scroll_visible, animate=False)

    async def change(self, layout, picked=None) -> bool:
        """A change he made: can be undone, and is saved at once."""
        if layout == self.plan:
            return False
        self.before.append((self.plan, self.picked))
        await self.show(layout, picked)
        self.app.save_dashboard(self.plan)
        return True

    # ---------- customize mode ----------

    def check_action(self, action, parameters):
        return self.editing if action in self.KEYS else super().check_action(action, parameters)

    def set_editing(self, on) -> None:
        self.editing = self.can_focus = on
        if on:
            self.before = []
            self.picked = self.panel_of(self.screen.focused) or next(iter(dl.names(self.plan)), None)
            self.focus()
        self.mark()
        self.refresh_bindings()
        self.app.update_tabs()

    def on_descendant_focus(self, event) -> None:
        if self.editing:                        # a click on a table: choose its panel, but keep the keys here
            self.pick(self.panel_of(event.widget))
            self.focus()

    def on_click(self, event) -> None:
        if self.editing:
            self.pick(self.panel_of(self.screen.get_widget_at(event.screen_x, event.screen_y)[0]))

    def pick(self, name) -> None:
        if name:
            self.picked = name
            self.mark()
            self.tiles[name].scroll_visible(animate=False)

    def action_done(self) -> None:
        self.set_editing(False)
        self.app.focus_first(self.tiles.get(self.picked))

    def action_pick(self, direction) -> None:
        if self.picked:
            self.pick(dl.neighbour(self.plan, self.picked, direction))

    def action_next(self, step) -> None:
        if self.picked:
            order = dl.names(self.plan)
            self.pick(order[(order.index(self.picked) + step) % len(order)])

    async def action_move(self, direction) -> None:
        if self.picked:
            await self.change(dl.move(self.plan, self.picked, direction))

    async def action_resize(self, direction) -> None:
        if self.picked:
            side = "width" if direction in ("left", "right") else "height"
            if not await self.change(dl.resize(self.plan, self.picked, side, dl.STEP[direction])):
                self.app.notify(f"the {side} can't change more here")

    async def action_remove(self) -> None:
        if self.picked:
            gone = self.picked
            near = next((n for d in dl.STEP if (n := dl.neighbour(self.plan, gone, d))), None)
            await self.change(dl.remove(self.plan, gone), near)
            self.app.notify(f"removed: {gone} · u brings it back")

    def action_add(self) -> None:
        async def done(name):
            if name:
                await self.change(dl.add(self.plan, name, self.picked), name)
        missing = [n for n in PLATES if n not in dl.names(self.plan)]
        if missing:
            self.app.push_screen(PanelScreen(missing), done)
        else:
            self.app.notify("every panel is already on the dashboard")

    async def action_flip(self) -> None:
        old = self.plan
        back = self.flipped[1] if self.flipped[0] == old else dl.flip(old)   # pressing v twice changes nothing
        await self.change(back)
        self.flipped = (back, old)

    async def action_undo(self) -> None:
        if self.before:
            await self.show(*self.before.pop())
            self.app.save_dashboard(self.plan)
        else:
            self.app.notify("nothing to undo")

    async def action_reset(self) -> None:
        if await self.change(dl.default()):
            self.app.notify("standard layout · u brings yours back")

    async def swap(self, name, step) -> None:
        """Show the next panel that is not on the dashboard in the place of `name`."""
        order, used = list(PLATES), dl.names(self.plan)
        at = order.index(name)
        other = next((n for k in range(1, len(order)) if (n := order[(at + k * step) % len(order)]) not in used), None)
        if other is None:
            self.app.notify("every panel is already on the dashboard")
            return
        await self.change(dl.replace(self.plan, name, other), other)
        if not self.editing:
            self.app.focus_first(self.tiles[other])
        self.app.notify(f"{name} → {other}")


def view_key(i):
    return {10: "minus", 11: "equals_sign"}.get(i) or str((i + 1) % 10)  # views 1-9, then 0, then -, then =


# ───────────────────────── app ─────────────────────────

class AglowApp(App):
    TITLE = "AGLOW"
    CSS = """
    Screen { background: #000000; color: #d8d8d8; }
    #topbar { height: 3; padding: 0 1; background: #000000; }
    #banner { width: 26; color: #ffffff; text-style: bold; }
    #status { width: 1fr; content-align: right middle; color: #d8d8d8; }
    #tabs { height: 1; padding: 0 1; color: #8a8a8a; }
    ContentSwitcher { height: 1fr; }
    #dash { padding: 0 1; overflow: auto; }
    #dash-empty { width: 1fr; height: 1; margin-top: 2; text-align: center; color: #9a9a9a; }
    .editing Plate { border: dashed #5a5a5a; border-subtitle-color: #9a9a9a; }
    .editing Plate.picked { border: heavy #ffffff; border-subtitle-color: #ffffff; border-subtitle-style: bold; }
    #panel-list { height: auto; max-height: 14; }
    .full { padding: 0 1; }
    Plate { border: solid #3a3a3a; height: 1fr; padding: 0 1; background: #000000; }
    Plate:focus-within { border: heavy #ffffff; }
    .plate-title { color: #ffffff; text-style: bold; margin-bottom: 0; }
    .cal-grid { width: 34; }
    CalendarPlate.stacked Horizontal { layout: vertical; }
    CalendarPlate.stacked .cal-grid { height: auto; margin-bottom: 1; }
    #notes-info { height: auto; max-height: 14; }
    #memory-info { height: auto; max-height: 70%; }
    .memory-top { height: 1; margin-bottom: 1; }
    .memory-list { width: 3fr; }
    MemoryPlate MemoryGraphs { width: 2fr; border-left: solid #2a2a2a; }
    MemoryGraphs { height: 1fr; scrollbar-size-vertical: 1; }
    MemoryGraphs:focus { border-left: solid #ffffff; }
    MemoryPlate.narrow MemoryGraphs { display: none; }
    MemoryPlate.only-graphs .memory-list { display: none; }
    MemoryPlate.only-graphs MemoryGraphs { display: block; width: 1fr; }
    #asked { height: auto; max-height: 50%; }
    #asked Static { height: auto; }
    #answer { height: 1fr; min-height: 6; background: #000000; border: tall #5a5a5a; }
    #review-said { height: auto; }
    #review-keys, #answer-hint { width: 100%; height: auto; }
    #finish Input, #diary Input { margin: 0; border-title-color: #9a9a9a; }
    #finish #result { height: 1; margin: 1 0; }
    #finish #result:focus { background: #1a1a1a; }
    #diary { height: 90%; }
    #diary-day { height: 1fr; margin-bottom: 1; }
    #finish-hint { width: 100%; height: auto; }
    #d_text { height: 7; background: #000000; border: tall #5a5a5a; border-title-color: #9a9a9a; }
    #d_text:focus { border: tall #ffffff; }
    #diary-hint { width: 100%; height: auto; }
    CalendarPlate:focus { border-left: tall #ffffff; }
    DataTable { height: 1fr; background: #000000; }
    DataTable > .datatable--header { background: #000000; color: #ffffff; text-style: bold underline; }
    DataTable > .datatable--cursor { background: #ffffff; color: #000000; text-style: bold; }
    DataTable > .datatable--even-row { background: #070707; }
    .modal { width: 76; height: auto; max-height: 80%; border: heavy #ffffff; background: #000000; padding: 1 2; }
    .modal.wide { width: 110; height: 80%; }
    ModalScreen { align: center middle; background: #000000 70%; }
    .modal-title { text-style: bold reverse; padding: 0 1; margin-bottom: 1; }
    .hint { color: #707070; margin-top: 1; }
    Input { background: #000000; border: tall #5a5a5a; color: #ffffff; }
    Input:focus { border: tall #ffffff; }
    Footer { background: #000000; color: #9a9a9a; }
    Footer > .footer--key { background: #ffffff; color: #000000; }
    #ib-marks { height: auto; max-height: 60%; border-top: solid #2a2a2a; }
    #jobs { height: 2fr; }
    #mgr { height: 2fr; background: #000000; }
    .live-title { color: #8a8a8a; }
    #live { height: 3fr; background: #000000; border-top: solid #2a2a2a; }
    #chat-wrap { height: 1fr; }
    #chat-left { width: 1fr; }
    #chat-msgs { height: 1fr; background: #000000; scrollbar-size-vertical: 1; }
    #chat-status { height: 1; color: #aaaaaa; }
    #chatin { height: auto; min-height: 3; max-height: 10; border: tall #555555; background: #000000; }
    #chatin:focus { border: tall #ffffff; }
    #chat-suggest { display: none; height: auto; max-height: 6; background: #111111; padding: 0 1; }
    .m-speaker { padding: 0 1; margin: 1 0 0 0; }
    #chat-side { display: none; width: 36; padding: 0 1; border-left: solid #444444; }
    .full #chat-side { display: block; }
    .full .slim #chat-side { display: none; }
    .m-user { border-left: thick #ffffff; padding: 0 1; margin: 1 0 0 0; background: #151515; text-style: bold; }
    .m-ai { padding: 0 1 0 2; margin: 1 0 0 0; }
    .m-tool { padding: 0 0 0 1; color: #bbbbbb; }
    .m-confirm { border: round #ffffff; padding: 0 1; margin: 1 0 0 0; }
    .m-note { padding: 0 1; }
    .m-brief { padding: 0 1; margin: 0 0 1 0; }
    """
    BINDINGS = [Binding(view_key(i), f"view('{v}')", v, show=False) for i, v in enumerate(VIEWS)] + [
        Binding("b", "block", "Start/end block"),
        Binding("i", "note", "Log line"),
        Binding("l", "late", "Late"),
        Binding("j", "diary", "Diary"),
        Binding("space", "leader", "Shortcuts"),
        Binding("c", "capture", "Capture"),
        Binding("r", "refresh", "Refresh"),
        Binding("s", "toggle_qwen", "Qwen"),
        Binding("h", "home", "Home.md"),
        Binding("slash", "search", "Search"),
        Binding("w", "customize", "Customize"),
        Binding("left_square_bracket", "swap(-1)", "Swap", show=False),
        Binding("right_square_bracket", "swap(1)", "Swap", show=False),
        Binding("question_mark", "help", "Help"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self):
        super().__init__()
        self.cfg = aglow.load_config()
        self.conf = load_json(CONF, None) or json.loads(json.dumps(DEFAULTS))
        self.conf["dashboard"], self.conf_problems = dl.load(self.conf, PLATES)
        self.conf.pop("plates", None)            # the old 2x2 setting, now part of "dashboard"
        for k, v in DEFAULTS.items():
            self.conf.setdefault(k, v)
        if not CONF.exists():
            self.save_conf()
        self.state = load_json(STATE, {})
        self.qwen_state = "checking"
        self.ib_syncing = False
        self.quote = random.choice(QUOTES)
        self.goal_days = 0
        self.memory_line = ""
        self.view = "dash"

    def save_conf(self):
        save_json(CONF, self.conf)

    def save_dashboard(self, layout):
        """Write only the layout, so a schedule changed in the file meanwhile (by Claude, say) is kept."""
        self.conf["dashboard"] = layout
        disk = load_json(CONF, None) or dict(self.conf)
        disk["dashboard"] = layout
        disk.pop("plates", None)
        save_json(CONF, disk)

    # ---------- for the agent (control.py) ----------

    @property
    def stores(self):
        return {"conf": CONF}

    def adopt(self, store, data):
        """The agent changed tui.json on the disk: go on with the new data."""
        self.conf = {**DEFAULTS, **data, "dashboard": self.conf["dashboard"]}

    def ui(self, what, **args):
        """Called from the agent's thread; returns what happened, or raises control.Refused."""
        return self.call_from_thread(getattr(self, f"ui_{what}"), **args)

    def ui_view(self, name):
        name = control.SAME_VIEW.get(name, name)
        if name == "review":
            if not (self.memory_plan.cards or self.memory_plan.problems):
                return "nothing to review now"
            self.push_screen(review.ReviewScreen(self.cfg), lambda _: self.reload_all())
            return "the review is open"
        if name not in VIEWS:
            raise control.Refused(f"there is no view {name}; there are {', '.join(VIEWS)}")
        self.action_view(name)
        return f"he sees the view {name} now"

    def show_view(self, name):
        try:
            self.ui_view(name.lower().strip())
        except control.Refused as e:
            self.notify(str(e), severity="warning")

    def ui_panels(self):
        return "panels: " + "; ".join(f"{n} ({p.ABOUT})" for n, p in PLATES.items())

    async def ui_dashboard(self, action, panel=""):
        dash = self.query_one(Dashboard)
        panel = control.SAME_VIEW.get(panel, panel)
        if action == "reset":
            await dash.change(dl.default())
            return "the standard layout is back (in the dashboard: w, then u brings the old one back)"
        if panel not in PLATES:
            raise control.Refused(f"there is no panel {panel}. {self.ui_panels()}")
        there = panel in dl.names(dash.plan)
        if there == (action == "add"):
            return f"{panel} {'is already' if there else 'is not'} on the dashboard"
        await dash.change(dl.add(dash.plan, panel) if action == "add" else dl.remove(dash.plan, panel))
        return f"{panel} {'is on' if action == 'add' else 'is gone from'} the dashboard now"

    # ---------- the plan of a day ----------

    def save_day(self, day, blocks):
        """One day's blocks into the file, everything else as it is there."""
        disk = load_json(CONF, None) or dict(self.conf)
        disk.setdefault("days", {})[day.isoformat()] = blocks
        save_json(CONF, disk)
        self.conf["days"] = disk["days"]

    def read_schedule(self):
        """Take over blocks that were changed in the file (by Claude, or `aglow work late`)."""
        disk = load_json(CONF, None) or {}
        for k in ("schedule", "days"):
            if k in disk:
                self.conf[k] = disk[k]

    # ---------- layout ----------

    def compose(self) -> ComposeResult:
        self.work = worklog.read_log(self.cfg)
        self.read_memory()                       # the panels need it when they are mounted
        with Horizontal(id="topbar"):
            yield Static("\n".join(BANNER), id="banner")
            yield Static(id="status")
        yield Static(id="tabs")
        with ContentSwitcher(initial="dash"):
            yield Dashboard(self.conf["dashboard"], id="dash")
            for v in VIEWS[1:]:
                with Vertical(id=v, classes="full"):
                    yield PLATES[v]()
        yield Footer()

    def on_mount(self) -> None:
        self.register_theme(MONO)
        self.console.push_theme(RichTheme({  # Rich draws markdown headings, links and code in colour by default
            **{f"markdown.h{i}": "bold underline" if i < 3 else "bold" for i in range(1, 7)},
            "markdown.code": "bold", "markdown.link": "underline", "markdown.link_url": "underline",
            "markdown.block_quote": "none", "markdown.item.bullet": "bold", "markdown.item.number": "bold",
            "markdown.table.header": "bold", "markdown.table.border": "dim", "markdown.hr": "dim"}))
        self.theme = "aglow-mono"
        self.update_tabs()
        self.tick()
        self.reload_all()
        self.poll_qwen()
        self.set_interval(1, self.tick)
        self.set_interval(5, self.poll_qwen)
        self.set_interval(60, self.reload_all)
        self.set_interval(2, self.live_tick)
        self.focus_first()
        for problem in self.conf_problems:
            self.notify(problem, severity="warning", timeout=10)

    def live_tick(self):
        """Fast refresh for the live agent views while a worker is active."""
        for p in self.query(AgentsPlate):
            p.show_manager()
        if any(j.get("status") in ("running", "queued") for p in self.query(AgentsPlate) for j in p.jobs()[:3]):
            for p in self.query(AgentsPlate):
                p.reload()

    def focus_first(self, container=None):
        container = container or self.query_one(f"#{self.view}")
        targets = list(container.query(DataTable)) or list(container.query(Input)) or list(container.query(TextArea)) or \
            [p for p in container.query(Plate) if p.can_focus] or ([container] if container.can_focus else [])
        if targets:
            targets[0].focus()

    def update_tabs(self):
        t = Text()
        if self.query_one(Dashboard).editing:
            t.append(" CUSTOMIZE ", style="reverse bold")
            self.query_one("#tabs", Static).update(t.append(f" {Dashboard.HINT}"))
            return
        for i, v in enumerate(VIEWS):
            label = f" {view_key(i).replace('minus', '-').replace('equals_sign', '=')}:{v} "
            t.append(label, style="reverse bold" if v == self.view else "")
            t.append(" ")
        self.query_one("#tabs", Static).update(t)

    def tick(self):
        today = date.today()
        deadlines, _ = aglow.read_deadlines(self.cfg, today) if self.goal_days == 0 else ([], None)
        goal = self.cfg["home"].get("goal", "")
        main = next((d for d in deadlines if goal and goal in d.milestone), None)
        if main:
            self.goal_days = (main.start - today).days
        dot = {"running": "●", "starting": "◐"}.get(self.qwen_state.split()[0], "○")
        s = Text()
        s.append(f"T-{self.goal_days}d {goal}", style="bold")
        s.append(f"  │  QWEN {dot} {self.qwen_state}  │  ")
        if self.memory_line:
            s.append(f"{self.memory_line} (=)  │  ")
        s.append(datetime.now().strftime("%a %d %b  %H:%M:%S"), style="bold")
        focus = getattr(self, "focus", [])
        now = workview.topline(self.work, aglow.day_schedule(self.conf, today), datetime.now(), worklog.options(self.cfg))
        if now:
            s.append(f"\n{now}", style="bold reverse" if self.work.running else "bold")
            if must := self.work.must.get(today):
                s.append(f"  │  ★ {aglow.shorten(must, 50)}")
        elif focus:
            items = [re.sub(r"^[-*\d.)\s]+|\*\*", "", l) for l in focus if not l.startswith("#")]
            s.append("\nfocus » ", style="bold")
            s.append(aglow.shorten(" · ".join(i for i in items if i), 110))
        else:
            s.append("\n// no focus yet: /morning in the chat (9) · space = shortcuts · ? = help", style="dim")
        for w in self.query("#status"):             # gone already when the clock ticks while the app closes
            w.update(s)

    # ---------- data ----------

    def reload_all(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            self.call_from_thread(self.reload_all)
            return
        self.focus = aglow.read_focus(self.cfg, date.today())
        self.read_schedule()
        self.work = worklog.read_log(self.cfg)
        self.read_memory()
        for p in self.query(Plate):
            if p.is_mounted:                     # a panel that was just added loads by itself
                p.reload()

    def read_memory(self) -> None:
        """The plan and the coming weeks, once for all panels."""
        p = self.memory_plan = memory.plan(self.cfg)
        self.memory_days = memory.forecast(self.cfg, p, 42)
        self.memory_line = f"{p.words} · {p.minutes} min" if p.words else ""

    def memory_head(self):
        at = memory.reminder(self.cfg)
        return memgraph.headline(self.memory_plan, lambda d: memory.resting(self.cfg, d), f"reminder {at}" if at else "reminder off (t)")

    def streak(self) -> int:
        daily = self.cfg["paths"]["vault"] / "01_Daily"
        logged = set()
        for f in daily.glob("*.md"):
            body = f.read_text(encoding="utf-8").split("## Log", 1)[-1].split("## Reflection")[0]
            if any(l.strip("- ").strip() and not l.startswith("<!--") for l in body.splitlines()[1:]):
                logged.add(f.stem)
        n, d = 0, date.today()
        if d.isoformat() not in logged:
            d = date.fromordinal(d.toordinal() - 1)
        while d.isoformat() in logged:
            n += 1
            d = date.fromordinal(d.toordinal() - 1)
        return n

    @work(thread=True, exclusive=True, group="poll")
    def poll_qwen(self) -> None:
        state = qwen.status().split(" (")[0].split(" on ")[0]
        if state != self.qwen_state:
            self.qwen_state = state
            self.call_from_thread(lambda: [p.reload() for p in self.query(AgentsPlate)])

    # ---------- actions ----------

    def action_view(self, name: str) -> None:
        dash = self.query_one(Dashboard)
        if dash.editing:
            dash.set_editing(False)
        self.view = name
        self.query_one(ContentSwitcher).current = name
        self.update_tabs()
        self.focus_first()
        if name == "chat":
            self.query_one("#chat").query_one(ChatPlate).wake()

    def action_customize(self) -> None:
        if self.view != "dash":
            self.action_view("dash")
        self.query_one(Dashboard).set_editing(True)

    async def action_swap(self, step: int) -> None:
        dash = self.query_one(Dashboard)
        name = dash.picked if dash.editing else dash.panel_of(self.focused)
        if self.view == "dash" and name:
            await dash.swap(name, step)

    def action_leader(self) -> None:
        self.push_screen(LeaderScreen(self.conf["shortcuts"]))

    def action_capture(self) -> None:
        def done(r):
            if r and r.get("text"):
                aglow.capture(self.cfg, r["text"], date.today())
                self.notify(f"captured: {aglow.shorten(r['text'], 50)}")
                self.reload_all()
        self.push_screen(FormScreen("capture to inbox", [("text", "idea, task, part to buy…")]), done)

    # ---------- work log and diary (work.py, workview.py) ----------

    def log_work(self, do, *args, say="", **kw) -> bool:
        """Write something into the work log and show it everywhere."""
        try:
            do(self.cfg, *args, **kw)
        except (ValueError, OSError) as e:
            self.notify(str(e), severity="error")
            return False
        if say:
            self.notify(say)
        self.reload_all()
        self.tick()
        return True

    def block_task(self, b, today, rest=False) -> str:
        """What to do in a block: his own "next" first, then the plan."""
        what, area = worklog.kind(b, worklog.options(self.cfg))
        step, missed = worklog.carry(self.work, area, b["label"], today) if what == "work" else ("", 0)
        out = [f"next: {step}"] * bool(step) + [f"not finished {missed}×: smaller, or drop it?"] * (missed >= 2)
        return mono(" · ".join(out + [x for x in [plan_detail(self.cfg, b.get("source", ""), today, rest)] if x]))

    def action_block(self) -> None:
        self.start_or_end()

    def start_or_end(self, index=None) -> None:
        """End the running block (then start the chosen one), or start: the chosen one, else the block of now."""
        now, today, opt = datetime.now(), date.today(), worklog.options(self.cfg)
        self.read_schedule()
        self.work = worklog.read_log(self.cfg)
        blocks = aglow.day_schedule(self.conf, today)
        names = worklog.keys(blocks)
        if index is not None and index >= len(blocks):
            return
        if run := self.work.running:
            until = now
            if (now - run.at).total_seconds() / 60 > run.planned + 180:            # he forgot the clock
                until = run.at + timedelta(minutes=run.planned)
            same = index is None or (run.day == today and names[index] == (run.label, run.k))

            def ended(r):
                if r and self.log_work(worklog.finish, say=f"{worklog.RESULTS[r['result']]}: {run.label}", **r) and not same:
                    self.start_or_end(index)
            b = next((b for b, name in zip(blocks, names) if name == (run.label, run.k)), None)
            self.push_screen(workview.FinishScreen(run.label, run.at, until, run.planned, self.block_task(b, run.day) if b else ""), ended)
            return
        done = self.work.of(today)
        if index is None:
            index = worklog.current(blocks, now, done, opt)
            if index is None:
                self.notify("no open work block left today · in the schedule: a adds one")
                return
        b, (label, k) = blocks[index], names[index]
        entry = done.get((label, k))
        if entry and entry.result == "done":
            self.notify(f"already done: {label} · x takes it back")
        elif worklog.kind(b, opt)[0] == "fixed":
            self.log_work(worklog.record, b, k, say=f"done: {label}")
        elif not entry and worklog.span(b)[1] <= now.hour * 60 + now.minute:       # over: write it down
            at, until = (datetime.combine(today, datetime.min.time()) + timedelta(minutes=m) for m in worklog.span(b))

            def written(r):
                if r:
                    if r["result"] == "no":
                        r["at"] = r["until"] = None
                    self.log_work(worklog.record, b, k, say=f"logged: {label}", **r)
            self.push_screen(workview.FinishScreen(label, at, until, worklog.length(b), self.block_task(b, today)), written)
        else:
            self.log_work(worklog.start, b, k, say=f"started: {label}")

    def action_note(self) -> None:
        def done(r):
            if r and r["text"]:
                self.log_work(worklog.note, r["text"], say="in the log")
        run = self.work.running
        self.push_screen(FormScreen("log line" + (f" · {run.label}" if run else ""),
                                    [("text", "what just happened: an idea, a problem, a number…")]), done)

    def action_late(self) -> None:
        now, today, opt = datetime.now(), date.today(), worklog.options(self.cfg)
        self.read_schedule()
        self.work = worklog.read_log(self.cfg)
        blocks, done = aglow.day_schedule(self.conf, today), self.work.of(today)
        plan = worklog.replan(blocks, now, self.work, today, opt)
        if plan.after == blocks and not plan.cut:
            self.notify("you are on time: nothing has to move")
            return
        gone = [b["label"] for b, key in zip(blocks, worklog.keys(blocks))
                if key not in done and worklog.kind(b, opt)[0] == "work" and worklog.span(b)[1] <= now.hour * 60 + now.minute]

        def take(yes):
            if yes:
                self.log_work(worklog.accept, today, blocks, plan, self.save_day, say="new plan · u in the schedule brings the old one back")
        self.push_screen(workview.ReplanScreen(blocks, plan, gone), take)

    def action_diary(self, kept=None) -> None:
        day = memory.learning_day()                       # after midnight it is still yesterday's evening
        after = day + timedelta(days=1)
        self.work = worklog.read_log(self.cfg)
        well, change = (worklog.flat(x) for x in worklog.answers(self.cfg, day))
        old = {"well": well, "change": change, "must": self.work.must.get(after, "")}
        head = Text().append(f"{day:%A %d %B}\n", style="bold underline")
        head += workview.today(self.cfg, self.conf, self.work, day, 90)
        want = worklog.planned(self.conf, self.work, after, worklog.options(self.cfg))
        plan = worklog.gap(self.cfg, self.conf, self.work, after) or " · ".join(f"{a} {worklog.dur(m)}" for a, m in want.items())

        def save(r):
            if not r:
                return
            try:
                if (r["well"], r["change"]) != (well, change):
                    worklog.reflect(self.cfg, day, r["well"], r["change"])
                if r["must"] != old["must"]:
                    worklog.must(self.cfg, after, r["must"])
                if r["text"]:
                    worklog.private(self.cfg, r["text"]) if r["private"] else worklog.diary(self.cfg, r["text"], day=day)
            except OSError as e:
                self.notify(f"not saved: {e}", severity="error", timeout=20)
                self.action_diary(r)                      # his words must not be lost: show them again
                return
            self.notify("saved" + (" · the text is private" if r["private"] and r["text"] else ""))
            self.reload_all()
        self.push_screen(workview.DiaryScreen(head, old, kept or {}, plan), save)

    def action_refresh(self) -> None:
        self.goal_days = 0
        self.reload_all()
        self.notify("refreshed")

    @work(thread=True, exclusive=True, group="qwen")
    def action_toggle_qwen(self) -> None:
        try:
            if qwen.healthy():
                self.call_from_thread(self.notify, "stopping qwen…")
                msg = qwen.stop()
            else:
                self.call_from_thread(self.notify, "starting qwen (up to a minute)…")
                msg = qwen.start()
            self.call_from_thread(self.notify, f"qwen: {msg}")
        except Exception as e:
            self.call_from_thread(self.notify, f"qwen error: {e}", severity="error")

    def action_ib_sync(self) -> None:
        if self.ib_syncing:
            self.notify("the IB update is already running")
            return
        self.ib_syncing = True
        self.notify("updating from ManageBac, about 2 minutes. You can keep working")
        self.reload_ib()
        self.ib_sync()

    def reload_ib(self) -> None:
        for p in self.query(IBPlate):
            p.reload()

    @work(group="ib")
    async def ib_sync(self) -> None:
        """Run the user's own school sync script. It writes to a log file, so it also survives quitting Aglow."""
        try:
            script, log = self.cfg["paths"]["ib_sync"], qwen.STATE / "ib-sync.log"
            before = aglow.ib_synced(self.cfg)
            log.parent.mkdir(parents=True, exist_ok=True)
            with open(log, "w") as out:
                # no waits between retries: he is watching and can press u again
                proc = await asyncio.create_subprocess_exec(
                    str(script), stdin=asyncio.subprocess.DEVNULL, stdout=out, stderr=out,
                    start_new_session=True, env={**os.environ, "MB_RETRY_DELAYS": ""})
            code = await proc.wait()
            ok, msg = aglow.ib_sync_result(code, log.read_text(errors="replace"), before, aglow.ib_synced(self.cfg))
        except (OSError, KeyError) as e:
            ok, msg = False, f"IB sync could not start: {e}"
        finally:
            self.ib_syncing = False
        ib = aglow.read_ib(self.cfg, date.today()) if ok else None
        if ib:
            msg += f" · est. {ib['total']}/{ib['out_of']} · {aglow.ib_next(ib)}"
        self.notify(msg, severity="information" if ok else "error", timeout=8 if ok else 20)
        self.reload_all()

    def action_home(self) -> None:
        home = self.cfg["paths"]["vault"] / "Home.md"
        home.write_text(aglow.build_home(self.cfg, date.today()), encoding="utf-8")
        aglow.write_daily(self.cfg, date.today())
        self.notify("Home.md + daily note updated")

    def action_search(self) -> None:
        self.push_screen(SearchScreen())

    def action_help(self) -> None:
        self.push_screen(TextScreen("help", __doc__ + f"\nConfig (dashboard, schedule, shortcuts): {CONF}\n"))


if __name__ == "__main__":
    AglowApp().run()
