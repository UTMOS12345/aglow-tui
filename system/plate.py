"""What every panel is made from, Aglow's own and those of the plugins: the class Plate, a small form and a page of text."""

import re

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import DataTable, Input, Label, Static

import place

EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\uFE0F\u200D]")


def mono(s):
    """Remove colour emoji so everything stays black and white."""
    return re.sub(r"\s{2,}", " ", EMOJI.sub("", s)).strip()


class Plate(Vertical):
    """A panel that can sit on the dashboard or fill a whole view."""
    TITLE = "plate"
    ABOUT = ""       # one line for the list of panels
    EMPTY = ""       # what stands there while its table has no rows; {file} = the file it reads
    panel = ""       # its name in the dashboard layout; empty in a full view
    can_focus = False

    def compose(self) -> ComposeResult:
        yield Label(f"┤ {self.TITLE} ├", classes="plate-title")
        if self.EMPTY:
            yield Static(classes="empty")
        yield from self.body()

    def body(self):
        yield Static()

    def on_mount(self) -> None:
        self.reload()

    def reload(self) -> None:
        pass

    def show_empty(self, file=None) -> None:
        """Call it at the end of reload(): a new user sees what belongs here instead of an empty box."""
        s = self.query_one(".empty", Static)
        s.display = self.table.row_count == 0
        if s.display:
            s.update(Text(self.EMPTY.format(file=place.nice(file) if file else "")))

    @property
    def table(self) -> DataTable:
        return self.query_one(DataTable)

    def cursor_key(self):
        t = self.table
        if t.row_count == 0:
            return None
        return t.coordinate_to_cell_key(t.cursor_coordinate).row_key.value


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
