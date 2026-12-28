"""A panel: the class every panel of the dashboard is made from, Aglow's own and those of the plugins."""

import re

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.widgets import DataTable, Label, Static

EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF\u2300-\u23FF\uFE0F\u200D]")


def mono(s):
    """Remove colour emoji so everything stays black and white."""
    return re.sub(r"\s{2,}", " ", EMOJI.sub("", s)).strip()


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
