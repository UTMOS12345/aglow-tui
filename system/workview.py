"""The dashboard's work screens: finish a block, a new plan when he is late, the evening diary.

The rules and the log are in work.py; here are only the pictures and the keys.
"""

import re
from datetime import datetime, timedelta

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Label, Static, TextArea

import aglow
import work

MARK = {"done": "[x]", "part": "[/]", "no": "[-]", "": "▶▶"}


def near(text, base):
    """'21:05' -> the moment closest to `base` (a block can go past midnight)."""
    m = re.fullmatch(r"\s*([01]?\d|2[0-3])[:.]?([0-5]\d)\s*", text)
    if not m:
        raise ValueError("a time like 17:40")
    t = base.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
    return min((t + timedelta(days=d) for d in (-1, 0, 1)), key=lambda x: abs(x - base))


class FinishScreen(ModalScreen):
    """How did it go? One key and up to three short lines. Returns a dict for work.finish / work.record, or None."""
    BINDINGS = [Binding("escape", "leave", "Cancel", priority=True), Binding("ctrl+s", "save", "Save", priority=True)]
    LINES = (("did", "did: what is there now that was not there before?"), ("stuck", "stuck: where, and why? (empty = nowhere)"),
             ("next", "next: the first small step of the next block"))

    def __init__(self, label, at, until, planned, todo=""):
        super().__init__()
        self.label, self.at, self.until, self.planned, self.todo, self.result = label, at, until, planned, todo, ""

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal", id="finish"):
            yield Label(f"> {self.label}", classes="modal-title", markup=False)
            yield Static(id="finish-head")
            yield ResultLine(id="result")
            for name, hint in self.LINES:
                yield Input(placeholder=hint, id=f"w_{name}")
            yield Input(value=f"{self.at:%H:%M}", id="w_at")
            yield Input(value=f"{self.until:%H:%M}", id="w_until")
            yield Label("", id="finish-hint", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#w_at").border_title, self.query_one("#w_until").border_title = "from", "until"
        self.draw()
        self.query_one(ResultLine).focus()

    def draw(self, say="") -> None:
        t = Text()
        try:
            at, until = self.times()
            t.append(f"{at:%H:%M} → {until:%H:%M}  {work.dur((until - at).total_seconds() / 60)}", style="bold")
        except ValueError as e:
            say = say or str(e)
        t.append(f"   plan {work.dur(self.planned)}" if self.planned else "")
        if self.todo:
            t.append(f"\n{aglow.shorten(self.todo, 140)}", style="dim")
        self.query_one("#finish-head", Static).update(t)
        self.query_one(ResultLine).show(self.result)
        self.query_one("#finish-hint", Label).update(
            say or ("enter: next line, the last one saves · ctrl+s: save now · tab: correct the times" if self.result
                    else "d done · p partly · n not done"))

    def times(self):
        at = near(self.query_one("#w_at", Input).value, self.at)
        until = near(self.query_one("#w_until", Input).value, self.until)
        if until < at:
            raise ValueError("the end is before the start")
        return at, until

    def choose(self, result) -> None:
        self.result = result
        self.draw()
        self.query_one("#w_did" if result != "no" else "#w_stuck").focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id in ("w_at", "w_until"):
            self.draw()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        order = ["w_did", "w_stuck", "w_next"]
        if event.input.id in order[:2]:
            self.query_one(f"#{order[order.index(event.input.id) + 1]}").focus()
        else:
            self.action_save()

    def action_save(self) -> None:
        if not self.result:
            self.query_one(ResultLine).focus()
            self.draw()
            return
        try:
            at, until = self.times()
        except ValueError as e:
            self.draw(str(e))
            return
        self.dismiss({"result": self.result, "at": at, "until": until,
                      **{n: self.query_one(f"#w_{n}", Input).value.strip() for n, _ in self.LINES}})

    def action_leave(self) -> None:
        self.dismiss(None)


class ResultLine(Static):
    """[d]one / [p]artly / [n]ot done."""
    can_focus = True
    BINDINGS = [Binding("d,enter", "pick('done')", "Done"), Binding("p", "pick('part')", "Partly"), Binding("n", "pick('no')", "Not done")]

    def show(self, result) -> None:
        t = Text()
        for key, name in work.RESULTS.items():
            t.append(f" {name[0]} {name} ", style="reverse bold" if key == result else "")
            t.append("  ")
        self.update(t)

    def action_pick(self, result) -> None:
        self.screen.choose(result)


class ReplanScreen(ModalScreen):
    """The new plan for the rest of the day, before it is saved. Returns True or None."""
    BINDINGS = [Binding("enter,y", "yes", "Take it"), Binding("escape,n", "no", "Keep the old one")]

    def __init__(self, before, plan, unlogged=()):
        super().__init__()
        self.before, self.plan, self.unlogged = before, plan, unlogged

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal wide"):
            yield Label("> a new plan for the rest of today", classes="modal-title")
            with VerticalScroll():
                yield Static(self.picture())
            yield Label("enter: take it (u brings the old plan back) · esc: keep the old one", classes="hint")

    def picture(self):
        t = Text()
        for row in work.show_plan(self.before, self.plan):
            t.append(row + "\n", style="bold" if row.startswith("→") else "underline" if row.startswith("  no time") else "dim" if row[2:3].isdigit() else "")
        if self.unlogged:
            t.append(f"\nPlanned again, because they are not logged: {', '.join(self.unlogged)}.\n"
                     "Did you do one of them? esc, choose it in the schedule and press enter.", style="italic")
        return t

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(None)


class DiaryScreen(ModalScreen):
    """The evening: the day in numbers, two questions, tomorrow's must-do, free words. Returns what to save, or None."""
    BINDINGS = [Binding("ctrl+s", "save", "Save", priority=True), Binding("ctrl+r", "private", "Private", priority=True),
                Binding("escape", "leave", "Cancel", priority=True)]
    FIELDS = (("well", "went well"), ("change", "change tomorrow"), ("must", "tomorrow's must-do, only one"))

    def __init__(self, summary, values, kept, tomorrow=""):
        super().__init__()
        self.tomorrow = tomorrow
        self.summary, self.values, self.kept, self.warned = summary, values, kept, False      # kept: words that could not be saved

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal wide", id="diary"):
            yield Label("> diary", classes="modal-title")
            with VerticalScroll(id="diary-day"):
                yield Static(self.summary)
            for name, _ in self.FIELDS:
                yield Input(value=self.kept.get(name, self.values.get(name, "")), id=f"d_{name}")
            yield TextArea(self.kept.get("text", ""), id="d_text")
            yield Label("", id="diary-hint", classes="hint")

    def on_mount(self) -> None:
        for name, title in self.FIELDS:
            self.query_one(f"#d_{name}").border_title = title
        self.query_one("#d_must").border_subtitle = self.tomorrow
        self.query_one("#d_text").border_title = "diary"
        self.hint()
        first = next((n for n, _ in self.FIELDS if not self.values.get(n)), None)
        self.query_one(f"#d_{first}" if first else "#d_text").focus()

    def hint(self, say="") -> None:
        self.query_one("#diary-hint", Label).update(
            say or "ctrl+s: save in the daily note (Claude and Qwen can read it)\n"
                   "ctrl+r: diary text into 06_Private instead (nobody but you reads it) · tab: next · esc: cancel")

    def read(self):
        return {n: self.query_one(f"#d_{n}", Input).value.strip() for n, _ in self.FIELDS} | {
            "text": self.query_one("#d_text", TextArea).text.strip()}

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self.focus_next()

    def action_save(self) -> None:
        self.dismiss({**self.read(), "private": False})

    def action_private(self) -> None:
        self.dismiss({**self.read(), "private": True})

    def action_leave(self) -> None:
        now = self.read()
        if not self.warned and (now["text"] or any(now[n] != self.values.get(n, "") for n, _ in self.FIELDS)):
            self.warned = True
            self.hint("Not saved! ctrl+s: save · ctrl+r: private · esc again: throw it away")
            return
        self.dismiss(None)


# ---------- pictures ----------

def bar(have, want, width):
    """█ = done, ░ = still planned, ▓ = more than planned."""
    top = max(have, want, 1)
    a, b = round(min(have, want) / top * width), round(max(have, want) / top * width)
    return "█" * a + ("▓" if have > want else "░") * (b - a) + " " * (width - b)


def hours(want, have, width, rough=False):
    """One line per area: planned and real."""
    t = Text()
    room = max(8, width - 32)
    longest = max([*want.values(), *have.values()], default=0)
    for area in sorted({*want, *have}, key=lambda a: -want.get(a, 0)):
        w, h = want.get(area, 0), have.get(area, 0)
        size = max(1, round(max(w, h) / longest * room)) if longest else 1
        t.append(f" {area:<12}", style="bold")
        t.append(f"{bar(h, w, size):<{room}} ")
        t.append(f"{'~' if rough and h else ''}{work.dur(h)} of {work.dur(w)}\n", style="bold" if h else "dim")
    return t


def today(cfg, conf, log, day, width):
    """Planned and real of one day, and what is open."""
    opt, done, blocks = work.options(cfg), log.of(day), aglow.day_schedule(conf, day)
    want, (have, rough) = work.planned(conf, log, day, opt), work.real(log, day)
    t = hours(want, have, width, rough) if want or have else Text(" no work planned\n", style="dim")
    for e in done.values():
        if e.area not in ("", "rest"):
            t.append(f" {MARK[e.result]} {e.label}", style="" if e.result else "bold")
            said = " · ".join(f"{n}: {x}" for n, x in (("did", e.did), ("stuck", e.stuck), ("next", e.next)) if x)
            t.append(f"  {said}\n" if said else "\n", style="dim")
    open_ = [b["label"] for b, k in zip(blocks, work.keys(blocks)) if k not in done and work.kind(b, opt)[0] == "work"]
    if open_:
        t.append(f" not logged: {', '.join(open_)}\n", style="dim")
    return t


def panel(cfg, conf, log, day, width):
    """The panel `work`: today, this week, how long things really take."""
    t = Text(" TODAY · real of planned\n", style="bold")
    t += today(cfg, conf, log, day, width)
    monday, opt = day - timedelta(days=day.weekday()), work.options(cfg)
    want, have, any_rough = {}, {}, False
    for i in range(day.weekday() + 1):
        d = monday + timedelta(days=i)
        if not log.day(d):
            continue
        for area, m in work.planned(conf, log, d, opt).items():
            want[area] = want.get(area, 0) + m
        real, rough = work.real(log, d)
        any_rough |= rough
        for area, m in real.items():
            have[area] = have.get(area, 0) + m
    t.append("\n THIS WEEK · days with a log\n", style="bold")
    t += hours(want, have, width, any_rough) if have else Text(" nothing logged yet: b starts a block\n", style="dim")
    slow = [f"{a} ×{u:.1f}" for a in sorted({e.area for e in log.entries}) if (u := work.usual(log, a, day))]
    if slow:
        t.append(f"\n real time against the plan: {' · '.join(slow)}\n")
    return t


def topline(log, blocks, now, opt):
    """What the top bar says about the block of now, or ""."""
    if r := log.running:
        gone = (now - r.at).total_seconds() / 60
        late = "!" if r.planned and gone > r.planned else ""
        return f"▶ {aglow.shorten(r.label, 34)} {work.dur(gone)}/{work.dur(r.planned)}{late} (b)"
    done, m = log.of(now.date()), now.hour * 60 + now.minute
    for b, key in zip(blocks, work.keys(blocks)):
        s, e = work.span(b)
        if s + 5 <= m < e and key not in done and work.kind(b, opt)[0] == "work":
            return f"○ {aglow.shorten(b['label'], 34)} since {b['start']} (b start, l late)"
    return ""
