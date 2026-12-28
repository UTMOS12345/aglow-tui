"""Tests for profiles.py: the ready-made types, switching between them, and what must never be lost."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import aglow
import dashlayout as dl
import place
import plugins
import profiles

try:
    import tui
except ImportError:
    tui = None

MINE = [{"start": "06:00", "end": "07:00", "label": "Swim", "source": ""}]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for target, name, new in ((place, "CONFIG", self.root), (plugins, "_current", None)):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict("os.environ")
        p.start()
        self.addCleanup(p.stop)
        __import__("os").environ.pop("AGLOW_TUI_CONFIG", None)
        self.tui, self.conf = self.root / "tui.json", self.root / "config.toml"

    def use(self, name):
        plugins._current = None
        return "\n".join(profiles.use(name))

    def own(self, name, text):
        (self.root / "profiles").mkdir(exist_ok=True)
        (self.root / "profiles" / f"{name}.toml").write_text(text, encoding="utf-8")


class TypeTest(Base):
    def test_the_types_of_aglow(self):
        good, bad = profiles.installed()
        self.assertEqual((list(good), bad), (["minimal", "student", "ib", "maker", "full"], {}))
        views = set(tui.KEYS) if tui else None
        for p in good.values():
            self.assertTrue(p.about and p.schedule, p.name)
            self.assertEqual([p.schedule[-1]["label"], p.dashboard["groups"][0]["panels"][0]["name"]], ["Sleep", "schedule"])
            starts = [b["start"] for b in p.schedule]
            self.assertEqual(starts, sorted(starts), p.name)
            if tui:
                self.assertLessEqual(set(p.views), views - {"dash"}, p.name)
                self.assertLessEqual(set(dl.names(p.dashboard)), {*tui.PLATES, *p.plugins}, p.name)
                self.assertLessEqual({b["source"] for b in p.schedule}, {"", "main", "skills", "physics", *p.plugins})

    def test_own_types_and_mistakes(self):
        self.own("music", 'title = "Music"\nviews = ["schedule"]\ndashboard = [["schedule"]]\nschedule = ["09:00-10:30 Piano · scales"]\n')
        self.own("student", 'title = "Mine"\n')
        for name, text, why in (("one", 'schedule = ["9-10 Piano"]', "is not like"), ("two", 'views = "all"', "list of texts"), ("three", "dashboard = [[]]", "list of columns"),
                                ("four", "x = ", "Invalid"), ("five", "title = 3", "must be texts"), ("six", 'schedule = ["25:00-26:00 Piano"]', "is not like")):
            self.own(name, text)
            with self.assertRaisesRegex(profiles.Broken, why):
                profiles.find(name)
        good, bad = profiles.installed()
        self.assertEqual(good["music"].schedule, [{"start": "09:00", "end": "10:30", "label": "Piano · scales", "source": ""}])
        self.assertEqual((good["student"].title, len(bad)), ("Student", 7))
        self.assertIn("Music", self.use("music"))


class UseTest(Base):
    def test_from_type_to_type(self):
        said = self.use("ib")
        self.assertIn("ib is on now", said)
        self.assertEqual((profiles.current(), place.settings()["plugins"]["on"]), ("ib", ["ib"]))
        said = self.use("maker")                                     # ib came with the old type, so it goes with it
        self.assertIn("ib is off now", said)
        self.assertNotIn("yours stays", said)
        data = json.loads(self.tui.read_text(encoding="utf-8"))
        self.assertEqual((data["schedule"], data["dashboard"]), (profiles.find("maker").schedule, profiles.find("maker").dashboard))
        self.use("full")
        self.assertEqual(place.settings()["screen"]["views"], [])

    def test_nothing_of_his_is_lost(self):
        self.conf.write_text('# mine\n[plugins]\non = ["ib"]  # school\n\n[home]\ngoal = "Fair"\n', encoding="utf-8")
        board = {"split": "rows", "groups": [{"size": 3, "panels": [dl.panel("inbox", 2)]}]}
        old = {"dashboard": board, "schedule": MINE, "shortcuts": [{"key": "x"}], "days": {"2027-01-01": MINE}, "other": 1}
        self.tui.write_text(json.dumps(old), encoding="utf-8")
        said = self.use("maker")
        new = json.loads(self.tui.read_text(encoding="utf-8"))
        self.assertEqual({k: new[k] for k in ("schedule", "shortcuts", "days", "other")}, {k: old[k] for k in ("schedule", "shortcuts", "days", "other")})
        self.assertIn("yours stays", said)
        self.assertEqual(json.loads((self.root / "tui.json.before").read_text(encoding="utf-8")), old)
        text = self.conf.read_text(encoding="utf-8")
        self.assertTrue(all(x in text for x in ("# mine", "# school", 'goal = "Fair"')), text)
        self.assertEqual(place.settings()["plugins"]["on"], ["ib"])                 # he switched it on himself, not a type

    def test_a_file_that_cannot_be_read_changes_nothing(self):
        for text in ("{broken", "[1, 2]"):
            self.tui.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(profiles.Broken, "nothing was changed"):
                self.use("student")
            self.assertEqual((self.tui.read_text(encoding="utf-8"), self.conf.exists()), (text, False))

    def test_a_missing_plugin(self):
        self.own("space", 'plugins = ["rocket"]')
        with self.assertRaisesRegex(profiles.Broken, "needs the plugin rocket"):
            self.use("space")
        self.assertFalse(self.conf.exists() or self.tui.exists())

    def test_the_example_in_the_guide(self):
        text = (place.CODE.parent / "docs/types.md").read_text(encoding="utf-8")
        self.own("music", text.split("```toml\n")[1].split("```")[0])
        self.assertIn("Music", self.use("music"))
        p = profiles.find("music")
        self.assertEqual((len(p.schedule), p.schedule[1]["source"], dl.names(p.dashboard)), (4, "main", ["schedule", "countdown", "repeat"]))
        for name in profiles.installed()[0]:
            self.assertTrue(name == "music" or f"| `{name}` |" in text, name)

    def test_terminal(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            codes = profiles.main(["use", "student"]), profiles.main([]), profiles.main(["use", "moon"])
        self.assertEqual(codes, (0, 0, 1))
        self.assertIn("* student", out.getvalue())
        self.assertIn("There are: minimal, student", err.getvalue())


@unittest.skipUnless(tui, "Textual is not installed for this Python")
class ScreenTest(unittest.IsolatedAsyncioTestCase):
    async def test_every_type_opens_and_shows_only_its_screens(self):
        from test_tui import DashboardTest
        __import__("asyncio").get_running_loop().set_debug(False)
        self.write = lambda data: self.conf.write_text(json.dumps(data), encoding="utf-8")
        DashboardTest.setUp(self)
        cfg = tui.aglow.load_config()
        for target, attr, new in ((tui.qwen, "start", lambda *a: self.fail("a test must not start the model")), (tui.ChatPlate, "wake", lambda s: None)):
            p = mock.patch.object(target, attr, new)
            p.start()
            self.addCleanup(p.stop)
        for name, p in profiles.installed()[0].items():
            with self.subTest(name):
                self.conf.write_text(profiles.new_tui(p, None)[0], encoding="utf-8")
                cfg["screen"] = {"profile": name, "views": p.views}
                app = tui.AglowApp()
                async with app.run_test(size=(140, 42)) as pilot:
                    await pilot.pause()
                    self.assertEqual(list(app.views), [v for v in tui.KEYS if v == "dash" or not p.views or v in p.views])
                    self.assertEqual([x for x in app.conf_problems if "ib" not in x], [])
                    for view, key in tui.KEYS.items():
                        app.set_focus(None)                    # the text box of the chat would take the key
                        await pilot.press(tui.key_name(key))
                        await pilot.pause()
                        self.assertEqual(app.view == view, view in app.views, view)
                    self.assertTrue(app.is_running)
                    app.memory_line = "2 cards"
                    app.tick()
                    top = str(app.query_one("#status").render())
                    self.assertEqual(("QWEN" in top, "2 cards" in top), (name != "minimal", name not in ("minimal", "maker")), top)
                    self.assertEqual(bool(app.check_action("toggle_qwen", ())), name != "minimal")
                    if "maker" not in app.views:
                        with self.assertRaisesRegex(tui.control.Refused, "is hidden"):
                            app.ui_view("maker")
                self.assertIn("shortcuts", json.loads(self.conf.read_text(encoding="utf-8")))        # what the type does not say is filled in


if __name__ == "__main__":
    unittest.main()
