"""The dashboard's review screens: ask the cards and the redo problem of today, and write an answer.

The rules (what is due, what an answer changes) are in memory.py; here are only the pictures and the keys.
"""

import re
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

from pygments.style import Style
from pygments.token import Comment, Keyword, Token
from rich.markdown import Markdown as RichMarkdown
from rich.syntax import PygmentsSyntaxTheme
from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Label, Static, TextArea

import memgraph
import memory


class Mono(Style):
    """Code in the black and white of the dashboard."""
    background_color = "#101010"
    styles = {Token: "#ffffff", Comment: "#9a9a9a", Keyword: "bold"}


WORDS = {1: "forgot", 2: "hard", 3: "good", 4: "easy"}


def readable(text):
    """One line of card text without LaTeX."""
    import convert
    return convert.readable(text.replace("$", ""))


def show(text):
    """Card text for the terminal: formulas as plain text, code letter by letter."""
    import convert
    parts = re.split(r"(?ms)(^ *```.*?^ *```[^\S\n]*$|`[^`\n]+`)", text)
    return RichMarkdown("".join(x if i % 2 else formulas(convert, x) for i, x in enumerate(parts)), code_theme=PygmentsSyntaxTheme(Mono))


def formulas(convert, text):
    """preview() cuts the blank lines at the ends, and code next to it needs them."""
    body = text.strip()
    if not body:
        return text
    return text[:len(text) - len(text.lstrip())] + convert.preview(body).strip() + text[len(text.rstrip()):]


def asked(c):
    """The question with its code or table."""
    return f"{c.q}\n\n{c.given}" if c.given else c.q


def open_file(path, obsidian=True):
    """obsidian = False: a note outside the vault, Obsidian would not find it."""
    target = f"obsidian://open?path={quote(str(path))}" if obsidian and str(path).endswith(".md") else str(path)
    subprocess.Popen(["xdg-open", target], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class AnswerScreen(ModalScreen):
    """He writes the answer in his own words. Returns the text, or None."""
    BINDINGS = [Binding("ctrl+s", "save", "Save", priority=True), Binding("escape", "leave", "Cancel", priority=True)]

    def __init__(self, card):
        super().__init__()
        self.card, self.warned = card, False

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal wide"):
            yield Label("> your answer, in your own words", classes="modal-title")
            with VerticalScroll(id="asked"):
                yield Static(show(asked(self.card)))
            yield TextArea(self.card.body, id="answer", tab_behavior="indent")
            yield Label("ctrl+s: save · esc: cancel · one idea per card · formulas as $...$ · code between ``` lines", id="answer-hint", classes="hint")

    def on_mount(self) -> None:
        self.query_one("#answer", TextArea).focus()

    def action_save(self) -> None:
        text = self.query_one("#answer", TextArea).text.strip()
        if text:
            self.dismiss(text)
        else:
            self.query_one("#answer-hint", Label).update("Nothing written yet.")

    def action_leave(self) -> None:
        if self.query_one("#answer", TextArea).text.strip() != self.card.body and not self.warned:
            self.warned = True
            self.query_one("#answer-hint", Label).update("Not saved! ctrl+s: save · esc again: throw it away")
            return
        self.dismiss(None)


class ReviewScreen(ModalScreen):
    """Today's cards, then the redo problem. Every answer is in the log before the next one is shown."""
    BINDINGS = [Binding("space", "turn", "Answer"), Binding("escape", "close", "Close"), Binding("u", "undo", "Undo"),
                Binding("o", "note", "Note"), Binding("f", "picture", "Picture"), Binding("m", "more", "10 min more"),
                *[Binding(str(g), f"grade({g})", w) for g, w in WORDS.items()],
                *[Binding(k, f"mark('{r}')", r) for k, r in (("y", "ok"), ("h", "hint"), ("x", "fail"))],
                *[Binding(k.lower(), f"why('{k}')", k) for k in memory.LETTERS]]

    def __init__(self, cfg, extra=0, only=""):
        super().__init__()
        self.cfg, self.extra, self.only = cfg, extra, only
        self.item = self.result = self.picture = None
        self.turned, self.said, self.done = False, "", []       # done: log entries of this session, for undo
        self.start = time.monotonic()

    def compose(self) -> ComposeResult:
        with Vertical(classes="modal wide", id="review"):
            yield Label("", id="review-title", classes="modal-title")
            with VerticalScroll():
                yield Static(id="review-q")
                yield Static(id="review-a")
            yield Static(id="review-said")
            yield Label("", id="review-keys", classes="hint")

    def on_mount(self) -> None:
        self.ask_next()
        self.set_interval(1, self.title_line)

    # ---------- what is on the screen ----------

    def ask_next(self) -> None:
        self.plan = memory.plan(self.cfg, extra=self.extra, only=self.only)
        queue = self.plan.cards + self.plan.problems
        self.item = queue[0] if queue else None
        self.turned, self.result, self.picture, self.start = False, None, None, time.monotonic()
        self.draw()

    def draw(self) -> None:
        c, answer = self.item, ""
        if c is None:
            question, keys = self.the_end()
        elif c.kind == "problem":
            question, keys = self.problem(c)
        else:
            question = show(asked(c))
            if self.turned:
                answer = show("---\n" + c.body)
                back = {g: memgraph.span(n) if n else "today" for g, n in memory.choices(self.cfg, self.plan, c).items()}
                keys = (f"1 forgot or wrong ({back[1]}) · 2 right, but hard ({back[2]}) · 3 good ({back[3]}) · 4 at once ({back[4]})\n"
                        "( ) = when it comes back · o: note · u: undo")
            else:
                keys = ("on paper, about 5 min · " if c.kind == "explain" else "answer first, on paper if it is a formula · ") + "space: show the answer · esc: stop"
        self.query_one("#review-q", Static).update(question)
        self.query_one("#review-a", Static).update(answer)
        self.query_one("#review-said", Static).update(Text(self.said, style="bold"))
        self.query_one("#review-keys", Label).update(keys)
        self.title_line()

    def problem(self, c):
        task, self.picture = memory.statement(self.cfg, c)
        text = f"**{c.q}**\n\n" + "\n\n".join(x for x in (c.body, "*In the note:* " * bool(c.body and task) + task) if x)
        stage = self.plan.redos.get(c.id, memory.Redo()).stage
        if stage == len(memory.GAPS) - 1:
            text += "\n\n**Last round: take a different problem with the same idea.** " + (c.similar or "Choose one from Zhou, Irodov or Kalda.")
        if self.result:
            keys = "why? " + " · ".join(f"{k} {w}" for k, w in memory.LETTERS.items())
        else:
            keys = "solve it on paper, 15 min · y: solved alone · h: needed a hint · x: not solved" + (
                " · f: picture" if self.picture else "") + (" · o: the note, with the solution" if c.source else "") + " · esc: stop"
        return show(text), keys

    def the_end(self):
        p = self.plan
        t = Text("Done for today.\n\n", style="bold")
        t.append(f"{p.answered} answers, {p.solved} problem{'s' * (p.solved != 1)} today.\n", style="")
        if p.later:
            t.append(f"{p.later} more cards are due. They come first tomorrow, or press m for 10 minutes more.\n", style="")
        if p.waiting > 10:
            t.append(f"{p.waiting} problems wait: use your next review Sunday to clear them.\n", style="")
        if p.stuck:
            t.append(f"{len(p.stuck)} cards don't stick. Rewrite them (key e in the list).\n", style="")
        if p.write:
            t.append(f"No new card is ready. Write one answer ({p.drafts[0].topic}): key e in the list.\n", style="")
        t.append("\nThe next days\n", style="bold")
        whole = memory.plan(self.cfg) if self.only else p
        t += memgraph.coming(memory.forecast(self.cfg, whole, 30), p.today, 100, 25, 8, readable, done=bool(p.answered or p.solved))
        return t, "esc: close" + (" · m: 10 minutes more" if p.later else "") + (" · u: undo" if self.done else "")

    def title_line(self) -> None:
        c, p = self.item, self.plan
        if c is None:
            line = "> memory"
        else:
            line = f"> {c.kind} · {c.topic} · {p.words} left, about {p.minutes} min"
            if c.kind in ("problem", "explain"):
                line += f" · {int(time.monotonic() - self.start) // 60}:{int(time.monotonic() - self.start) % 60:02d}"
        self.query_one("#review-title", Label).update(line)

    # ---------- keys ----------

    def is_card(self):
        return self.item is not None and self.item.kind != "problem"

    def action_turn(self) -> None:
        if self.is_card() and not self.turned:
            self.turned, self.said = True, ""
            self.draw()

    def action_grade(self, g) -> None:
        if not (self.is_card() and self.turned):
            return
        back = memory.choices(self.cfg, self.plan, self.item)[g]
        self.done.append(memory.grade(self.cfg, self.item, g, time.monotonic() - self.start))
        self.said = f"Next time in {memgraph.span(back)}." if back else (
            "It comes back today. You didn't know the formula? Write a simple fact card for it (key a in the list).")
        self.ask_next()

    def action_mark(self, result) -> None:
        if self.item is None or self.is_card() or self.result:
            return
        if result != "ok":
            self.result = result
            self.draw()
            return
        self.save(result)

    def action_why(self, why) -> None:
        if self.result:
            self.save(self.result, why)

    def save(self, result, why="") -> None:
        c = self.item
        n, called = memory.mark(self.cfg, c, result, why, time.monotonic() - self.start, cards=self.plan.all)
        self.done.append(n)
        r = memory.plan(self.cfg).redos[c.id]
        if r.done:
            self.said = "Three ✓ in a row: it is yours. From now on it belongs to your Saturday mixed sets."
        else:
            self.said = f"It comes back on {r.due:%a %d %b}."
            if called:
                self.said += f" {len(called)} card{'s' * (len(called) != 1)} tomorrow."
            elif why in ("I", "K"):
                self.said += f" There is no {'clue' if why == 'I' else 'fact'} card for it yet: write one (key a in the list)."
        self.ask_next()

    def action_undo(self) -> None:
        if self.result:                     # only the letter is missing: go one step back
            self.result = None
            self.draw()
        elif self.done:
            memory.undo(self.cfg, self.done.pop())
            self.said = "Taken back."
            self.ask_next()

    def action_more(self) -> None:
        if self.item is None and self.plan.later:
            self.extra += 10
            self.said = ""
            self.ask_next()

    def action_note(self) -> None:
        if self.item and (self.turned or not self.is_card()) and (f := memory.note_file(self.cfg, self.item)):
            open_file(f, Path(self.cfg["paths"]["vault"]) in f.parents)

    def action_picture(self) -> None:
        if self.picture:
            open_file(self.picture)

    def action_close(self) -> None:
        self.dismiss(len(self.done))
