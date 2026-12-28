"""The converter's screen: drafts that wait for an OK."""

import subprocess
from pathlib import Path

from rich.markdown import Markdown as RichMarkdown
from rich.text import Text
from textual import work
from textual.binding import Binding
from textual.widgets import DataTable, Static

import aglow
from plate import FormScreen, Plate, TextScreen, mono

from . import conv_output, convert


class ConvertPlate(Plate):
    """Note converter: drafts that wait for an OK. Drop files into vault/00_Inbox/convert/."""
    TITLE = "convert // notes"
    ABOUT = "note converter: drafts that wait for your OK"
    BINDINGS = [Binding("enter", "preview", "Preview", show=False), Binding("a", "approve", "Approve"),
                Binding("e", "folder", "Other folder"), Binding("r", "reject", "Write again"),
                Binding("o", "obsidian", "Obsidian"), Binding("p", "pdf", "PDF"), Binding("b", "book", "All in one PDF"),
                Binding("f", "file_book", "File all as one"),
                Binding("u", "public", "Public vault"), Binding("m", "make", "Summary/cards"),
                Binding("s", "sync", "Renew PDFs"), Binding("d", "drop", "Drop"),
                Binding("n", "convert", "Convert now")]
    DEFAULT_CSS = "#convert-info { height: auto; max-height: 14; }"
    working = was_running = False

    def body(self):
        yield DataTable(cursor_type="row")
        yield Static(id="convert-info")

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
        self.query_one("#convert-info", Static).update(t)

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
                self.decide(conv_output.make, kind, r["note"] or (str(self.path()) if self.path() else ""))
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
        if ConvertPlate.working:
            self.app.notify("the converter is already running")
            return
        ConvertPlate.working = True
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
            ConvertPlate.working = False
        self.app.call_from_thread(self.app.notify, msg, timeout=10)
        self.app.call_from_thread(self.reload)
