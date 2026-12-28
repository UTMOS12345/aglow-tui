"""The IB screen."""

from rich.text import Text
from textual.binding import Binding
from textual.widgets import DataTable, Static
from textual.worker import get_current_worker

from plate import Plate, mono

from . import school


class IBPlate(Plate):
    """Tasks (coming, late, waiting for a mark) on top, marks and targets per subject below."""
    TITLE = "ib // school"
    ABOUT = "school tasks, marks and targets"
    BINDINGS = [Binding("u", "sync", "Update"), Binding("l", "old", "Old late tasks")]
    DEFAULT_CSS = "#ib-marks { height: auto; max-height: 60%; border-top: solid #2a2a2a; }"
    show_old = False
    school = None                # set by plugin.py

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

    def action_sync(self) -> None:
        if not self.school.script:
            self.app.notify("no sync script: sync under [plugin.ib] in your settings", severity="warning")
        elif self.school.running.locked():
            self.app.notify("the update is already running")
        else:
            self.app.notify("updating from the school's site, about 2 minutes. You can keep working")
            self.run_worker(self.sync, thread=True, group="ib")

    def sync(self) -> None:
        """In a thread. The script goes on by itself when Aglow is closed."""
        self.set_timer(0.1, self.reload)
        ok, said = self.school.sync(lambda: get_current_worker().is_cancelled)
        self.app.call_from_thread(self.synced, ok, said)

    def synced(self, ok, said) -> None:
        self.app.notify(said, severity="information" if ok else "error", timeout=8 if ok else 20)
        self.app.reload_all()

    def reload(self) -> None:
        ib = self.school.read()
        tasks, marks = self.table, self.query_one("#ib-marks", DataTable)
        head = self.query_one("#ib-head", Static)
        tasks.clear()
        marks.clear()
        if ib is None:
            head.update("updating…" if self.school.running.locked() else "IB data not found · u update")
            return
        line = Text(f" {ib['total']}/{ib['out_of']} est. · {len(ib['coming'])} coming · "
                    f"{len(ib['waiting'])} waiting for a mark", style="bold")
        if ib["late"]:
            line.append(f" · {len(ib['late'])} LATE", style="bold reverse")
        if self.school.running.locked():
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
                    school.weight(r), school.aim(r), mono(r["title"]))))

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
                "—" if s["coverage"] is None else f"{s['coverage']:.0f}%", school.goal_text(s))))
