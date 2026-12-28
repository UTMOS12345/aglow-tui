"""The dashboard in the real app, driven by key presses. Needs Textual, so run it with the project's Python:

    ../.venv/bin/python -m unittest system/test_tui.py

The vault, the hubs, tui.json and the state file are all in a temp folder; Qwen is off, and no plugin is on.
"""

import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import textual  # noqa: F401
except ModuleNotFoundError:
    tui = None
else:
    import tui

BLOCKS = [{"start": "08:00", "end": "11:00", "label": "Main", "source": ""}]


def names(app):
    return tui.dl.names(app.query_one(tui.Dashboard).plan)


@unittest.skipUnless(tui, "Textual is not installed for this Python")
class DashboardTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "vault/00_Inbox").mkdir(parents=True)
        (root / "vault/01_Daily").mkdir()
        self.conf = root / "tui.json"
        self.write({"plates": ["schedule", "countdown", "maker", "inbox"], "schedule": BLOCKS, "shortcuts": []})
        cfg = tui.aglow.load_config()
        cfg["paths"] = {k: root / k for k in cfg["paths"]}
        for target, name, value in [
                (tui, "CONF", self.conf), (tui, "STATE", root / "state.json"),
                (tui.aglow, "load_config", lambda: cfg), (tui.AglowApp, "poll_qwen", lambda s: None),
                (tui.AgentsPlate, "jobs", lambda s: []),
                (tui.control, "JOURNAL", root / "journal"), (tui.assistant, "CHATS", root / "chats"), (tui.qwen, "healthy", lambda: False),
                (tui.night, "QUEUE", root / "Night queue.md")]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)     # unittest turns it on: slow, and it prints every slow step

    def write(self, data):
        self.conf.write_text(json.dumps(data), encoding="utf-8")

    def saved(self):
        return json.loads(self.conf.read_text(encoding="utf-8"))

    def run_app(self, size=(170, 45)):
        return tui.AglowApp().run_test(size=size)

    async def add(self, pilot, name):
        await pilot.press("a")
        await pilot.pause()
        table = pilot.app.screen.query_one("#panel-list")
        table.move_cursor(row=table.get_row_index(name))
        await pilot.press("enter")
        await pilot.pause()

    async def test_every_tab_is_there_in_a_narrow_window(self):
        views = {**tui.KEYS, "convert": "-", "ib": "5"}
        for width in (200, 118, 60):
            line = tui.tab_line(views, "memory", width).plain
            self.assertLessEqual(len(line.rstrip()), width)
            self.assertIn("=:memory", line)
            for key in views.values():
                self.assertIn(f" {key}", line)
        app = tui.AglowApp()
        async with app.run_test(size=(80, 40)) as pilot:
            await pilot.pause()
            self.assertIn("1:dash", app.query_one("#tabs").render().plain)
            self.assertNotIn("2:schedule", app.query_one("#tabs").render().plain)
            await pilot.resize_terminal(150, 40)
            await pilot.pause()
            self.assertIn("2:schedule", app.query_one("#tabs").render().plain)

    async def test_empty_panels_say_what_belongs_there(self):
        app = tui.AglowApp()
        async with app.run_test(size=(150, 45)) as pilot:
            await pilot.pause()
            for name, word in (("countdown", "timeline"), ("maker", "maker_dashboard"), ("inbox", "Press a")):
                hint = app.query_one(f"#dash #p-{name} .empty") if app.query(f"#dash #p-{name}") else next(p for p in app.query(tui.PLATES[name])).query_one(".empty")
                self.assertTrue(hint.display, name)
                self.assertIn(word, hint.render().plain)
            with mock.patch.object(tui.review, "open_file") as go, mock.patch.object(app, "notify") as said:
                app.open_plan("timeline")
                self.assertIn("aglow setup", said.call_args[0][0])
                app.cfg["paths"]["timeline"].write_text("# Timeline\n", encoding="utf-8")
                app.open_plan("timeline")
            self.assertEqual(go.call_args[0][0], app.cfg["paths"]["timeline"])
            app.cfg["paths"]["maker_dashboard"].write_text("| Project | Stage | Next action | Blocked | Expected |\n|---|---|---|---|---|\n| Arm | Build | Test it | | |\n", encoding="utf-8")
            panel = next(p for p in app.query(tui.MakerPlate))
            panel.reload()
            self.assertFalse(panel.query_one(".empty").display)

    async def test_old_setting_still_works(self):
        async with self.run_app() as pilot:
            self.assertEqual(names(pilot.app), ["schedule", "maker", "countdown", "inbox"])
            self.assertIn("plates", self.saved())                   # nothing is written before he changes something

    async def test_add_calendar_and_use_it(self):
        async with self.run_app() as pilot:
            app = pilot.app
            await pilot.press("w")
            await self.add(pilot, "calendar")
            self.assertEqual(names(app), ["schedule", "calendar", "maker", "countdown", "inbox"])
            self.assertEqual(self.saved()["dashboard"], app.query_one(tui.Dashboard).plan)
            self.assertNotIn("plates", self.saved())
            await pilot.press("w")
            cal = app.query_one("#dash CalendarPlate")
            self.assertIs(app.focused, cal)                         # the new panel is ready for its own keys
            day = cal.sel
            await pilot.press("right")
            self.assertEqual((cal.sel - day).days, 1)
        async with self.run_app() as pilot:                         # and it is there after a restart
            self.assertIn("calendar", names(pilot.app))

    async def test_calendar_shape_follows_the_room(self):
        async with self.run_app() as pilot:
            await pilot.press("w")
            await self.add(pilot, "calendar")
            cal = pilot.app.query_one("#dash CalendarPlate")
            self.assertFalse(cal.has_class("stacked"))
            await pilot.press("shift+left", *["ctrl+left"] * 3)
            await pilot.pause()
            self.assertTrue(cal.has_class("stacked"))
            grid, day = cal.query_one("#cal-grid").region, cal.query_one("#cal-day").region
            self.assertGreaterEqual(day.y, grid.bottom)
            self.assertGreaterEqual(cal.size.width, 28)             # Mo … Su

    async def test_moving_does_not_rebuild_panels(self):
        async with self.run_app() as pilot:
            app = pilot.app
            await pilot.press("w")
            await self.add(pilot, "calendar")
            cal = app.query_one("#dash CalendarPlate")
            cal.action_move(40)
            day = cal.sel
            await pilot.press("shift+right", "shift+down", "v", "ctrl+down", "u", "shift+left")
            self.assertIs(app.query_one("#dash CalendarPlate"), cal)
            self.assertEqual(cal.sel, day)

    async def test_panels_are_where_the_layout_says(self):
        async with self.run_app() as pilot:
            dash = pilot.app.query_one(tui.Dashboard)
            await pilot.press("w", "shift+right", "ctrl+right", "ctrl+down")
            for press in ("ctrl+down", "v"):
                await pilot.press(press)
                await pilot.pause()
                origin = dash.content_region.offset
                for name, (x, y, w, h) in tui.dl.regions(dash.plan, *dash.size).items():
                    r = dash.tiles[name].region
                    self.assertEqual((r.x - origin.x, r.y - origin.y, r.width, r.height), (x, y, w, h), name)
                self.assertEqual([p.panel for p in dash.children if isinstance(p, tui.Plate)], tui.dl.names(dash.plan))

    async def test_remove_undo_reset(self):
        async with self.run_app() as pilot:
            app = pilot.app
            start = app.query_one(tui.Dashboard).plan
            await pilot.press("w", "d", "d", "d", "d", "d")
            self.assertEqual(names(app), [])
            self.assertTrue(app.query_one("#dash-empty").display)
            await pilot.press("up", "shift+up", "ctrl+up", "tab", "v")       # nothing there: must not crash
            await self.add(pilot, "stats")
            self.assertEqual(names(app), ["stats"])
            await pilot.press("u", "u", "u", "u", "u", "u")
            self.assertEqual(app.query_one(tui.Dashboard).plan, start)
            await pilot.press("d", "r")
            self.assertEqual(self.saved()["dashboard"], tui.dl.default())

    async def test_flip_twice_is_nothing(self):
        async with self.run_app() as pilot:
            dash = pilot.app.query_one(tui.Dashboard)
            await pilot.press("w", "shift+right")
            before = dash.plan
            await pilot.press("v")
            self.assertEqual(dash.plan["split"], "rows")
            await pilot.press("v")
            self.assertEqual(dash.plan, before)

    async def test_keys_mean_customizing_only_in_customize_mode(self):
        async with self.run_app() as pilot:
            app = pilot.app
            dash = app.query_one(tui.Dashboard)
            dash.query_one("MakerPlate DataTable").focus()
            await pilot.press("d", "v", "a", "u", "escape")          # the maker panel has no keys of its own
            self.assertEqual((dash.plan, len(app.screen_stack)), (tui.dl.default(), 1))
            await pilot.press("w")
            self.assertEqual((dash.editing, dash.picked), (True, "maker"))
            await pilot.press("right")
            self.assertEqual(dash.picked, "inbox")
            await pilot.press("7")                                   # another view ends customizing
            self.assertEqual((dash.editing, app.view), (False, "inbox"))
            await pilot.press("w")                                   # and w comes back to the dashboard
            self.assertEqual((dash.editing, app.view), (True, "dash"))

    async def test_click_chooses_a_panel(self):
        async with self.run_app() as pilot:
            dash = pilot.app.query_one(tui.Dashboard)
            await pilot.press("w")
            for name in ("inbox", "maker"):
                await pilot.click(dash.tiles[name].query_one("DataTable"))
                await pilot.pause()
                self.assertEqual(dash.picked, name)
                self.assertIs(pilot.app.focused, dash)
            await pilot.press("d")
            self.assertNotIn("maker", names(pilot.app))

    async def test_swap_skips_panels_already_there(self):
        async with self.run_app() as pilot:
            dash = pilot.app.query_one(tui.Dashboard)
            dash.query_one("SchedulePlate DataTable").focus()
            await pilot.press("right_square_bracket")
            self.assertEqual(names(pilot.app), ["agents", "maker", "countdown", "inbox"])
            await pilot.press("left_square_bracket")
            self.assertEqual(dash.plan, tui.dl.default())

    async def test_every_panel_at_once(self):
        lay = {"split": "columns", "groups": [{"size": 4, "panels": list(tui.PLATES)}]}
        self.write({"dashboard": lay, "schedule": BLOCKS, "shortcuts": []})
        async with self.run_app(size=(100, 30)) as pilot:
            dash = pilot.app.query_one(tui.Dashboard)
            self.assertEqual(names(pilot.app), list(tui.PLATES))
            self.assertGreater(dash.max_scroll_y, 0)                 # too many for the screen: it scrolls
            await pilot.press("w", "a")
            self.assertEqual(len(pilot.app.screen_stack), 1)         # nothing left to add
            await pilot.press("shift+tab")
            await pilot.pause()
            self.assertEqual(dash.picked, list(tui.PLATES)[-1])
            self.assertTrue(dash.region.contains_region(dash.tiles[dash.picked].region))    # scrolled into view
            await pilot.press("home", "tab", "w")
            await pilot.pause()
            self.assertTrue(dash.region.contains_region(dash.tiles[list(tui.PLATES)[0]].region))
            for _ in range(5):                                       # tab outside customize mode scrolls too
                await pilot.press("tab")
            await pilot.pause(0.6)
            self.assertTrue(dash.region.overlaps(pilot.app.focused.region))
            self.assertGreater(dash.scroll_y, 0)

    async def test_schedule_changed_in_the_file_meanwhile_is_kept(self):
        async with self.run_app() as pilot:
            data = self.saved()
            data["days"] = {"2026-12-28": BLOCKS}
            self.write(data)
            await pilot.press("w", "ctrl+right")
            self.assertIn("2026-12-28", self.saved()["days"])
            self.assertEqual(self.saved()["dashboard"]["groups"][0]["size"], 5)

    async def test_unknown_panel_in_the_file(self):
        lay = {"split": "columns", "groups": [{"size": 4, "panels": ["inbox", "clock"]}]}
        self.write({"dashboard": lay, "schedule": BLOCKS, "shortcuts": []})
        async with self.run_app() as pilot:
            self.assertEqual(names(pilot.app), ["inbox"])
            self.assertIn("no panel called 'clock'", [n.message for n in pilot.app._notifications])


def call(name, cid="1", **args):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


@unittest.skipUnless(tui, "Textual is not installed for this Python")
class ChatTest(unittest.IsolatedAsyncioTestCase):
    """View 9 in the real app; the model's answers are written by the test."""

    def setUp(self):
        from world import World
        self.w = World(self)
        self.replies, self.sent, self.woken, self.pid = [], [], [], 7

        def llm(asst, emit=None, tools=True):
            self.sent.append(asst.context())
            x = self.replies.pop(0)
            if isinstance(x, str):
                for piece in x.split(" "):
                    emit and emit(("delta", piece + " "))
                return {"content": x, "tool_calls": []}
            return {"content": "", "tool_calls": x}
        for target, name, value in [
                (tui, "CONF", self.w.conf), (tui, "STATE", self.w.state), (tui.AglowApp, "poll_qwen", lambda s: None), (tui.AgentsPlate, "jobs", lambda s: []), (tui.control, "JOURNAL", self.w.root / "journal"),
                (tui.assistant, "CHATS", self.w.root / "chats"), (tui.qwen, "healthy", lambda: True), (tui.qwen, "start", lambda *a: None),
                (tui.assistant.recall, "Brain", lambda *a, **k: self.w.brain), (tui.assistant.Assistant, "_llm", llm),
                (tui.qwen, "server_pid", lambda: self.pid), (tui.assistant.Assistant, "warm_up", lambda s: self.woken.append(self.pid))]:
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)

    @contextlib.asynccontextmanager
    async def chat(self, size=(150, 50)):
        async with tui.AglowApp().run_test(size=size) as pilot:
            await pilot.press("9")
            self.pilot, self.p = pilot, pilot.app.query_one(tui.ChatPlate)
            await self.until(lambda: self.p.known is not None)
            yield pilot

    async def until(self, ready, what=""):
        for _ in range(200):
            await self.pilot.pause(0.02)
            if ready():
                return
        self.fail(f"waited 4 s for {what or ready}")

    async def say(self, text, *replies):
        self.replies += replies
        n = len(self.p.asst.messages)
        box = self.pilot.app.query_one("#chatin")
        box.focus()
        box.load_text(text)
        await self.pilot.press("enter")
        await self.until(lambda: not self.p.busy and (len(self.p.asst.messages) > n or not replies), text)

    def shown(self):
        from rich.console import Console
        out = []
        for x in self.pilot.app.query_one("#chat-msgs").children:
            c = Console(width=140, record=True, file=io.StringIO())
            c.print(x._Static__content if hasattr(x, "_Static__content") else x.render())
            out.append(c.export_text())
        return "\n".join(out)

    async def test_briefing_with_numbers(self):
        async with self.chat() as pilot:
            text = self.shown()
            self.assertIn("Good ", text)
            self.assertIn("Send the space camp form", text)
            self.assertIn("2 open inbox items", text)
            self.assertIs(pilot.app.focused, pilot.app.query_one("#chatin"))
            n = next(i for i, s in enumerate(self.p.signals, 1) if s.key == "inbox")
            await self.say(str(n), "Two items: tape, the summer school. What do you want?")
            self.assertIn("buy black tape", self.sent[0][-1]["content"])         # the routine brought the items
            await self.say("1", "ok, tape it is")                                # now a number is an answer
            self.assertTrue(self.sent[1][-1]["content"].endswith("1"))

    async def test_change_is_seen_everywhere_and_goes_back(self):
        async with self.chat() as pilot:
            await self.say("add gym at 17", [call("schedule", action="add", label="Gym", start="17", end="18")], "Gym is at 17:00.")
            self.assertIn("✔", self.shown())
            self.assertTrue(any(b["label"] == "Gym" for b in tui.aglow.day_schedule(pilot.app.conf, tui.date.today())))
            self.assertIn("CHANGED TODAY", str(pilot.app.query_one("#chat-side").render()))
            await self.say("/undo")
            self.assertFalse(any(b["label"] == "Gym" for b in tui.aglow.day_schedule(pilot.app.conf, tui.date.today())))
            self.assertIn("taken back", self.shown())

    async def test_one_key_answers(self):
        async with self.chat() as pilot:
            await self.say("remove lunch", [call("schedule", action="remove", label="Lunch")])
            self.assertIn("approve?", self.shown())
            self.replies.append("ok, it stays")
            await pilot.press("n")                                               # no enter
            await self.until(lambda: not self.p.busy and not self.p.asst.pending and not self.replies)
            self.assertIn("Lunch", self.w.conf.read_text(encoding="utf-8"))
            await self.say("remove lunch really", [call("schedule", action="remove", label="Lunch")])
            self.replies.append("gone")
            await pilot.press("a")
            await self.until(lambda: not self.p.busy and not self.replies)
            self.assertNotIn("Lunch", [b["label"] for b in tui.aglow.day_schedule(pilot.app.conf, tui.date.today())])
            await pilot.press("n", "o")                                          # no question: they are letters again
            self.assertEqual(pilot.app.query_one("#chatin").text, "no")

    async def test_hard_question_has_no_always(self):
        async with self.chat():
            await self.say("open x.org", [call("open", what="https://x.org")])
            self.assertIn("this one always asks", self.shown())
            self.assertNotIn("don't ask again", self.shown())

    async def test_claude_asks_in_the_middle_of_its_turn(self):
        def claude_run(prompt, cwd, mode, session, emit=None, cancelled=None, mcp=None, extra=""):
            asst = self.p.asst
            emit(("delta", "I will remove it. "))
            said = asst.tool_for_claude("schedule", {"action": "remove", "label": "Lunch"})
            return {"text": said, "session": "s"}
        async with self.chat() as pilot:
            self.p.asst.model = "claude"
            with mock.patch.object(tui.assistant.claude, "run", claude_run):
                box = pilot.app.query_one("#chatin")
                box.load_text("remove lunch")
                await pilot.press("enter")
                await self.until(lambda: self.p.asst.waiting and box.one_key)
                self.assertTrue(self.p.busy)
                await pilot.press("y")
                await self.until(lambda: not self.p.busy)
            self.assertNotIn("Lunch", [b["label"] for b in tui.aglow.day_schedule(pilot.app.conf, tui.date.today())])

    async def test_views_and_panels(self):
        async with self.chat() as pilot:
            await self.say("show me the calendar", [call("open", what="calendar")], "There it is.")
            self.assertEqual(pilot.app.view, "calendar")
            self.assertIsNot(pilot.app.focused, pilot.app.query_one("#chatin"))   # it does not take the keys away from the other view
            await pilot.press("9")
            await self.say("put the inbox on the dashboard", [call("dashboard", action="add", panel="inbox")], "Done.")
            self.assertIn("inbox", names(pilot.app))
            await self.say("take it away", [call("dashboard", action="remove", panel="inbox")], "Done.")
            self.assertNotIn("inbox", names(pilot.app))
            self.assertIn("panels", tui.control.Control(pilot.app, self.w.brain).ctx.ui_panels())

    async def test_view_names_are_the_real_ones(self):
        self.assertEqual(set(tui.control.VIEW_NAMES), {*tui.VIEWS, "review"})
        self.assertLessEqual(set(tui.control.SAME_VIEW.values()), set(tui.VIEWS))

    async def test_the_clock_of_a_block(self):
        async with self.chat() as pilot:
            await self.say("I start Main now", [call("work", action="start", label="Main")], "The clock runs.")
            self.assertEqual(pilot.app.work.running.label, "Main")
            self.assertRegex(str(pilot.app.query_one("#chat-side").render()), r"clock\s+0m Main")
            await self.say("/undo")
            self.assertIsNone(pilot.app.work.running)

    async def test_commands(self):
        async with self.chat() as pilot:
            for cmd, seen in [("/trust", "full"), ("/trust ask", "every change asks"), ("/trust foo", "/trust ask"), ("/changes", "nothing"), ("/help", "/evening"),
                              ("/memory", "nothing remembered"), ("/self", "usage"), ("/undo", "nothing to undo")]:
                await self.say(cmd)
                self.assertIn(seen, self.shown().split("›")[-1], cmd)
            self.assertEqual(self.p.asst.trust, "ask")
            with mock.patch.object(tui.control.Control, "see_health", return_value="all fine"):
                await self.say("/health")
                await self.until(lambda: "all fine" in self.shown())
            await self.say("/view inbox")
            self.assertEqual(pilot.app.view, "inbox")

    async def test_qwen_is_woken_once_for_each_start(self):
        async with self.chat() as pilot:
            await self.until(lambda: self.woken == [7])
            await pilot.press("escape", "1", "9", *"hello")
            await pilot.pause(0.1)
            self.assertEqual(self.woken, [7])
            self.pid = 8                                                         # it had stopped after 15 idle minutes
            pilot.app.query_one("#chatin").load_text("")
            await pilot.press(*"hello")
            await self.until(lambda: self.woken == [7, 8])

    async def test_as_a_small_panel_on_the_dashboard(self):
        lay = {"split": "columns", "groups": [{"size": 6, "panels": ["chat"]}, {"size": 6, "panels": ["schedule"]}]}
        self.w.conf.write_text(json.dumps({**json.loads(self.w.conf.read_text(encoding="utf-8")), "dashboard": lay}), encoding="utf-8")
        async with tui.AglowApp().run_test(size=(240, 45)) as self.pilot:
            await self.pilot.pause(0.2)
            small = self.pilot.app.query_one("#dash").query_one(tui.ChatPlate)
            self.assertGreater(small.size.width, 100)
            self.assertFalse(small.query_one("#chat-side").display)

    async def test_reopen_a_chat(self):
        async with self.chat():
            await self.say("add gym at 17", [call("schedule", action="add", label="Gym", start="17", end="18")], "Gym is at 17:00.")
            await self.say("/new")
            self.assertEqual(self.p.asst.messages, [])
            await self.say("/resume 1")
            self.assertIn("Gym is at 17:00", self.shown())
            self.assertIn("add gym at 17", self.shown())

    async def test_an_error_does_not_end_the_chat(self):
        async with self.chat():
            self.replies = []                                                    # the model "crashes"
            box = self.pilot.app.query_one("#chatin")
            box.load_text("hello there my friend")
            await self.pilot.press("enter")
            await self.until(lambda: "error:" in self.shown() and not self.p.busy)
            await self.say("hello again", "Hi.")
            self.assertIn("Hi.", self.shown())

    async def test_narrow_window(self):
        async with self.chat(size=(80, 24)) as pilot:
            await self.say("hello", "Hi.")
            self.assertGreater(pilot.app.query_one("#chat-msgs").size.width, 70)
            self.assertFalse(pilot.app.query_one("#chat-side").display)
            await pilot.resize_terminal(150, 40)
            await pilot.pause()
            self.assertTrue(pilot.app.query_one("#chat-side").display)


if __name__ == "__main__":
    unittest.main()
