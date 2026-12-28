"""Tests for plugins.py and place.py: loading, broken plugins, vaults, names, and that Aglow works without any."""

import asyncio
import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import aglow
import control
import night
import place
import cli
import plugins
import qwen
import work
from world import World

try:
    import tui
except ImportError:
    tui = None

TODAY = date.today()
GOOD = '''
from . import data

def setup(api):
    api.look(lambda: data.TEXT + api.options.get("who", ""), "a greeting")
    api.action("wave", lambda control, value: f"waved {value}", "wave a hand", level="hard", wait="waving")
    api.source(lambda day: f"wave on {day:%d}", area="Social", words="wave|call")
    api.signal(lambda now: [("one", "somebody waits", "Who waits?")])
    api.home(lambda day: ["## Hello", "", "hi"])
    api.brief(lambda day: ["- **Hello:** hi"])
    api.week(lambda day: ["- **Hello:** 3 times"])
    api.panel("panel", "Hello", aliases=("greeting",), text="given")
'''
PANEL = '''
from textual.binding import Binding
from textual.widgets import Static
from plate import Plate

class Hello(Plate):
    TITLE = "hello"
    ABOUT = "a greeting"
    BINDINGS = [Binding("x", "crash", "Crash")]
    can_focus = True
    text = ""
    def body(self):
        yield Static(self.text, id="hello-text")
    def reload(self):
        if self.text == "broken":
            raise ValueError("no greeting today")
    def action_crash(self):
        raise KeyError("x was pressed")
'''


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.addCleanup(lambda: [sys.modules.pop(n) for n in list(sys.modules) if n.startswith("aglow_plugin_")])

    def make(self, name, toml='title = "Hello"\nabout = "says hi"\n', code=None, **files):
        d = self.root / "plugins" / name
        d.mkdir(parents=True)
        (d / "plugin.toml").write_text(toml, encoding="utf-8")
        for file, text in {**({"plugin": code} if code else {}), **files}.items():
            (d / f"{file}.py").write_text(text, encoding="utf-8")
        return d

    def hello(self):
        return self.make("hello", code=GOOD, data='TEXT = "hi "\n', panel=PANEL)

    def reg(self, *names, **options):
        return plugins.Registry(names, [self.root / "plugins"], options)

    def use(self, reg):
        p = mock.patch.object(plugins, "_current", reg)
        p.start()
        self.addCleanup(p.stop)
        return reg


class RegistryTest(Base):
    def test_only_switched_on_plugins_run(self):
        self.make("quiet", code="raise SystemError('must not run')")
        self.hello()
        reg = self.reg("hello", hello={"who": "Sam"})
        self.assertEqual((sorted(reg.installed), reg.on, reg.look("hello"), reg.problems), (["hello", "quiet"], ["hello"], "hi Sam", {}))

    def test_names_carry_the_plugin(self):
        self.hello()
        reg = self.reg("hello")
        self.assertEqual((reg.names("action"), reg.names("look"), reg.names("panel")), (["hello_wave"], ["hello"], ["hello"]))

    def test_broken_plugins_are_named_and_the_others_work(self):
        self.hello()
        self.make("bad", "title = ")
        self.make("newer", "api = 99")
        self.make("crash", code="def setup(api):\n    1 / 0\n")
        self.make("level", code="def setup(api):\n    api.action('x', None, 'x', level='look')\n")
        self.make("Upper")
        self.make("inbox")
        (self.root / "plugins/empty").mkdir()
        reg = self.reg("bad", "newer", "crash", "level", "hello", "gone", "Upper", "inbox", "empty")
        self.assertEqual([p.name for p, _ in reg.loaded()], ["hello"])
        self.assertEqual(sorted(reg.problems), ["Upper", "bad", "crash", "empty", "gone", "inbox", "level", "newer"])
        self.assertIn("newer Aglow", reg.problems["newer"])
        self.assertIn("ZeroDivisionError", reg.problems["crash"])

    def test_a_hook_that_fails_costs_one_line(self):
        self.make("sad", 'title = "Sad"', "def boom(*a):\n    raise OSError('gone')\ndef setup(api):\n    api.brief(boom)\n    api.look(boom, 'x')\n    api.source(boom, 'X')\n    api.signal(boom)\n")
        self.hello()
        reg = self.reg("sad", "hello")
        self.assertEqual([lines for _, lines in reg.lines("brief", TODAY)], [["- **Sad:** could not be read, see `aglow doctor`"], ["- **Hello:** hi"]])
        self.assertIn("could not answer", reg.look("sad"))
        self.assertEqual(reg.task("sad", TODAY), "(sad could not be read)")
        self.assertEqual(len(reg.call("signal", datetime.now())), 2)
        self.assertIn("gone", reg.problems["sad"])

    def test_own_plugin_cannot_replace_one_of_aglow(self):
        self.make("hello")
        other = self.root / "own"
        (other / "hello").mkdir(parents=True)
        (other / "hello/plugin.toml").write_text('title = "Other"', encoding="utf-8")
        reg = plugins.Registry(["hello"], [self.root / "plugins", other])
        self.assertEqual(reg.installed["hello"].title, "Hello")
        self.assertIn("already a plugin", reg.problems["hello"])

    def test_words_of_aglow_are_reserved(self):
        names = {*control.VIEW_NAMES, *control.SAME_VIEW, *control.VIEWS_TEXT.split(" | "), *control.SOURCES}
        system = next(t for t in control.TOOLS if t["name"] == "system")["parameters"]["properties"]["action"]["enum"]
        names |= {a.split("_")[0] for a in system if a not in ("deadlines_file",)} | {n for n in control.NAMES if "_" not in n} | set(night.KINDS)
        names |= {*cli.AGLOW, "help"}
        self.assertEqual(names - plugins.RESERVED, set())

    def test_the_ones_that_come_with_aglow_are_fine(self):
        reg = plugins.Registry([d.name for d in (place.CODE / "plugins").iterdir() if (d / "plugin.toml").exists()], [place.CODE / "plugins"])
        reg.loaded()
        self.assertEqual(reg.problems, {n: why for n, p in reg.installed.items() if (why := p.elsewhere())})
        if tui:
            self.assertEqual(sorted(reg.panels()), sorted(reg.names("panel")))

    def test_the_core_names_no_plugin(self):
        known = "|".join(d.name for d in (place.CODE / "plugins").iterdir() if (d / "plugin.toml").exists())
        for f in place.CODE.glob("*.py"):
            if not f.name.startswith("test_") and f.name not in ("plugins.py", "world.py"):
                self.assertIsNone(re.search(rf"""aglow_plugin_|["']({known})(_\w+)?["']""", f.read_text(encoding="utf-8")), f.name)


class GuideTest(Base):
    """The example in docs/plugins.md does what the text says."""

    def setUp(self):
        super().setUp()
        text = (place.CODE.parent / "docs/plugins.md").read_text(encoding="utf-8")
        blocks = {name: re.search(rf"`{re.escape(name)}`[^\n]*:\n\n```\w+\n(.*?)```", text[text.index("## A plugin with code"):], re.S)[1]
                  for name in ("plugin.toml", "plugin.py", "panel.py")}
        self.make("water", blocks["plugin.toml"], blocks["plugin.py"], panel=blocks["panel.py"])
        p = mock.patch.object(place, "STATE", self.root / "state")
        p.start()
        self.addCleanup(p.stop)

    def test_it_works(self):
        self.use(self.reg("water", water={"goal": 10}))
        w = World(self)
        c = w.control()
        self.assertEqual(c.run("system", {"action": "water_drink"}), "1 of 10 glasses")
        self.assertEqual(control.level("system", {"action": "water_drink"}), control.DO)
        self.assertEqual(c.run("look", {"what": "water"}), "1 of 10 glasses")
        self.assertIn("- **Water:** 1 of 10 glasses", aglow.build_brief(w.cfg, TODAY))
        if tui:
            (_, panel), = plugins.current().panels().values()
            self.assertEqual((panel.TITLE, panel.count()), ("water", "1 of 10 glasses"))

    def test_every_call_is_in_the_guide(self):
        text = (place.CODE.parent / "docs/plugins.md").read_text(encoding="utf-8")
        for name in vars(plugins.Api):
            if not name.startswith("_"):
                self.assertIn(f"api.{name}(", text)


class VaultTest(Base):
    def setUp(self):
        super().setUp()
        self.notes = self.root / "Physics notes"
        (self.notes / "diary").mkdir(parents=True)
        (self.notes / "Friction.md").write_text("# Friction\n\nThe friction angle is arctan of mu.\n", encoding="utf-8")
        (self.notes / "diary/secret.md").write_text("friction flamingo\n", encoding="utf-8")
        self.toml = f'title = "Physics"\n[vault]\nfolder = "{self.notes.as_posix()}"\nprivate = ["diary"]\nweight = 1.3\n'

    def test_settings_get_the_folder(self):
        self.make("science", self.toml)
        cfg = self.reg("science").extend({"search": {"roots": ["~/x"], "areas": {}}, "agent": {"hubs": []}})
        self.assertEqual(cfg["search"], {"roots": ["~/x", str(self.notes)], "areas": {"science": [f"{self.notes.as_posix()}/"]}, "trust": {f"{self.notes.as_posix()}/": 1.3}})
        self.assertEqual(cfg["agent"]["hubs"], [str(self.notes)])

    def test_off_means_not_searched_but_still_private(self):
        self.make("science", self.toml)
        reg = self.reg()
        self.assertEqual((reg.extend({})["search"], reg.vaults, reg.private()), ({}, [], [self.notes / "diary"]))

    def test_private_folder_behind_a_link(self):
        link = self.root / "link"
        link.symlink_to(self.notes)
        self.make("science", self.toml.replace(self.notes.as_posix(), link.as_posix()))
        with mock.patch.object(qwen, "PRIVATE", self.reg("science").private()):
            self.assertTrue(qwen.is_private(link / "diary/secret.md"))
            self.assertTrue(qwen.is_private(self.notes / "diary/secret.md"))
            self.assertFalse(qwen.is_private(self.notes / "Friction.md"))

    def test_a_private_list_that_is_not_clear_stops_the_vault(self):
        for bad in ('"diary"', "[1]", '[""]', "true"):
            with self.subTest(bad):
                self.make("science", self.toml.replace('["diary"]', bad))
                reg = self.reg("science")
                self.assertEqual((reg.vaults, "private must be" in reg.problems["science"]), ([], True))
                __import__("shutil").rmtree(self.root / "plugins/science")

    def test_the_user_says_where_it_is(self):
        self.make("science", 'title = "Physics"\n[vault]\nfolder = ""\nprivate = ["diary"]\n')
        self.assertEqual(self.reg("science").vaults, [])
        vault, = self.reg("science", science={"folder": str(self.notes)}).vaults
        self.assertEqual((vault.folder, vault.private), (self.notes, [self.notes / "diary"]))

    def test_the_agent_reads_it_and_never_writes_there(self):
        self.make("science", self.toml)
        w, reg = World(self), self.use(self.reg("science"))
        with mock.patch.object(qwen, "PRIVATE", [*qwen.PRIVATE, *reg.private()]):
            c = w.control()
            self.assertIn("arctan of mu", c.run("read_file", {"path": str(self.notes / "Friction.md")}))
            for path in ("diary/secret.md", "diary"):
                self.assertRaisesRegex(control.Refused, "private", c.readable, self.notes / path)
            self.assertRaises(control.Refused, c.writable, self.notes / "Friction.md")


class InAglowTest(Base):
    def setUp(self):
        super().setUp()
        self.hello()
        self.w, self.r = World(self), self.use(self.reg("hello"))
        self.c = self.w.control()

    def test_agent_tools(self):
        t = {x["name"]: x for x in control.tools()}
        self.assertIn("hello", t["look"]["parameters"]["properties"]["what"]["enum"])
        self.assertIn("hello = a greeting", t["look"]["description"])
        self.assertIn("hello_wave", t["system"]["parameters"]["properties"]["action"]["enum"])
        self.assertIn("hello", t["schedule"]["parameters"]["properties"]["source"]["enum"])
        self.assertNotIn("hello", str(control.TOOLS))
        self.assertEqual(control.tools(), control.tools())        # a changing prompt would make every answer slow

    def test_look_and_action_with_its_level(self):
        self.assertEqual(self.c.run("look", {"what": "hello"}), "hi ")
        call = {"action": "hello_wave", "value": "twice"}
        self.assertEqual((control.level("system", call), control.waits("hello_wave"), self.c.describe("system", call)), (control.HARD, "waving", "wave a hand"))
        self.assertEqual(self.c.run("system", call), "waved twice")
        self.assertRaises(control.Refused, self.c.run, "system", {"action": "other_wave"})

    def test_signals_and_notes(self):
        self.assertIn(("hello-one", "somebody waits", "Who waits?"), [tuple(s) for s in self.c.signals(datetime.combine(TODAY, datetime.min.time()).replace(hour=12))])
        self.assertIn("## Hello", aglow.build_home(self.w.cfg, TODAY))
        self.assertIn("- **Hello:** hi", aglow.build_brief(self.w.cfg, TODAY))
        self.assertIn("- **Hello:** 3 times", aglow.render_week(self.w.cfg, TODAY))

    def test_hours_count_for_its_area(self):
        opt = work.options({})
        for label, source, area in (("Anything", "hello", "Social"), ("Call grandma", "", "Social"), ("Main", "main", "Main")):
            self.assertEqual(work.kind({"label": label, "source": source}, opt), ("work", area))

    def test_without_plugins(self):
        self.use(self.reg())
        self.assertEqual([t["name"] for t in control.tools()], [t["name"] for t in control.TOOLS])
        self.assertNotIn("Hello", aglow.build_home(self.w.cfg, TODAY))
        self.assertIn("look at one of", self.c.run("look", {"what": "hello"}))


@unittest.skipUnless(tui, "Textual is not installed for this Python")
class ScreenTest(Base, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        asyncio.get_running_loop().set_debug(False)

    def app(self, reg):
        from test_tui import DashboardTest
        self.use(reg)
        self.write = lambda data: self.conf.write_text(__import__("json").dumps(data), encoding="utf-8")
        DashboardTest.setUp(self)
        return tui.AglowApp()

    async def test_view_key_panel_and_a_crash(self):
        self.hello()
        app = self.app(self.reg("hello"))
        async with app.run_test(size=(150, 45)) as pilot:
            self.assertIn(" 5:hello ", app.query_one("#tabs").render().plain)
            await pilot.press("5")
            await pilot.pause()
            self.assertEqual((app.view, app.query_one("#hello #hello-text").render().plain), ("hello", "given"))
            self.assertEqual(app.ui_view("greeting"), "he sees the view hello now")
            await pilot.press("x")                               # an error in the plugin's own key
            await pilot.pause()
            self.assertTrue(app.is_running)
            self.assertIn("x was pressed", self.use(app.plugins).problems["hello"])
            self.assertIn("is on", await app.ui_dashboard("add", "hello"))

    async def test_a_key_that_the_plugin_would_like(self):
        for name, key in (("one", ""), ("two", "f3"), ("three", "f3"), ("four", "1")):          # "1" belongs to Aglow
            self.make(name, code=f"def setup(api):\n    api.panel('panel', 'Hello', key={key!r})\n", panel=PANEL)
        app = self.app(self.reg("one", "two", "three", "four"))
        async with app.run_test(size=(150, 45)) as pilot:
            self.assertEqual([app.views[n] for n in ("one", "two", "three", "four")], ["5", "f3", "-", "f2"])
            await pilot.press("f3")
            await pilot.pause()
            self.assertEqual(app.view, "two")
            await pilot.press("minus")
            await pilot.pause()
            self.assertEqual(app.view, "three")

    async def test_a_panel_that_cannot_reload_or_load(self):
        self.make("hello", code=GOOD.replace('text="given"', 'text="broken"'), data='TEXT = ""\n', panel=PANEL)
        self.make("worse", code="def setup(api):\n    api.panel('nothing', 'X')\n")
        app = self.app(self.reg("hello", "worse"))
        async with app.run_test(size=(150, 45)) as pilot:
            await pilot.press("5")
            await pilot.pause()
            self.assertEqual((app.view, "worse" in app.views), ("hello", False))
            self.assertIn("no greeting today", app.plugins.problems["hello"])
            self.assertIn("FileNotFoundError", app.plugins.problems["worse"])

    async def test_keys_of_aglow_stay_the_same(self):
        app = self.app(self.reg())
        async with app.run_test(size=(150, 45)) as pilot:
            for key, view in (("6", "agents"), ("5", "agents"), ("equals_sign", "memory"), ("1", "dash")):
                await pilot.press(key)
                await pilot.pause()
                self.assertEqual(app.view, view)


DEEP = '''
def setup(api):
    def wave(control, a):
        if a["action"] == "crash":
            raise OSError("no hand")
        return f"waved at {a['who']}"

    def tonight(day):
        if api.options.get("tired"):
            raise ValueError("too tired")
        return "3 friends"
    api.tool(wave, "Wave at somebody.", {"action": ["wave", "crash", "send"], "who": "a name"}, check=lambda control, a: None if a.get("who") else "who?",
             level=lambda a: "do" if a["action"] == "wave" else "hard" if a["action"] == "send" else "nonsense", describe=lambda a: f"wave at {a['who']}", wait={"send": "sending"})
    api.command(lambda words: print("hi", *words), "says hi")
    api.night(lambda stop, say: (not stop(), "waved", "# Report"), "waves at night", auto=tonight)
    api.vault_file("99_System/Friends.md")
    api.vault_file("00_Inbox/friends", "these belong to the waving plugin")
'''


class DeepTest(Base):
    """What a big plugin needs: a tool of its own, a command, a task for the night, files in the vault."""

    def setUp(self):
        super().setUp()
        self.make("hello", code=DEEP)
        self.w = World(self)
        self.c = self.w.control()

    def test_a_tool(self):
        self.use(self.reg("hello"))
        schema = next(t for t in control.tools() if t["name"] == "hello")["parameters"]
        self.assertEqual((schema["required"], schema["properties"]["action"]["enum"][0], schema["properties"]["who"]["description"]), (["action"], "wave", "a name"))
        call = {"action": "wave", "who": "Ana"}
        self.assertEqual((self.c.problem("hello", call), self.c.run("hello", call), self.c.describe("hello", call)), (None, "waved at Ana", "wave at Ana"))
        self.assertEqual(self.c.problem("hello", {"action": "wave"}), "who?")
        self.assertEqual([control.level("hello", {"action": a}) for a in ("wave", "send", "crash")], [control.DO, control.HARD, control.HARD])
        with self.assertRaisesRegex(control.Refused, "Hello: no hand"):
            self.c.run("hello", {"action": "crash", "who": "Ana"})
        self.assertIn("hello", control.names())
        self.assertEqual(control.waits("send"), "sending")

    def test_off_means_gone(self):
        self.use(self.reg())
        self.assertNotIn("hello", control.names())
        self.assertEqual(control.level("hello", {"action": "wave"}), control.HARD)
        self.assertEqual(self.c.run("hello", {"action": "wave", "who": "Ana"}), "unknown tool hello")
        self.assertIsNone(night.match("- [ ] hello :: x"))
        for f in ("99_System/Friends.md", "99_System/Other.md"):
            self.assertRaises(control.Refused, self.c.writable, self.w.vault / f)

    def test_files_in_the_vault(self):
        self.use(self.reg("hello"))
        self.c.writable(self.w.vault / "99_System/Friends.md")
        self.assertRaises(control.Refused, self.c.writable, self.w.vault / "99_System/Other.md")
        with self.assertRaisesRegex(control.Refused, "belong to the waving plugin"):
            self.c.writable(self.w.vault / "00_Inbox/friends/a.md")

    def test_a_task_for_the_night(self):
        self.use(self.reg("hello"))
        with mock.patch.object(night, "STATE", self.root / "night/state.json"):
            line, = night.plugin_tasks(date(2026, 12, 26))
            self.assertEqual((line, night.match(line)[1], night.check("hello", "")), ("- [ ] hello :: (auto hello Dec 26) 3 friends", "hello", None))
            self.assertIn("no files", night.check("hello", "a.md"))
            self.assertEqual(night.run_task("hello", "", "x", TODAY), (True, "waved", None, "# Report"))
            self.assertFalse(night.run_task("hello", "", "x", TODAY, datetime(2020, 1, 1))[0])       # the time is up
        reg = self.use(self.reg("hello", hello={"tired": True}))
        self.assertEqual(night.plugin_tasks(TODAY), [])
        self.assertIn("too tired", reg.problems["hello"])

    def test_a_command(self):
        self.use(self.reg("hello"))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual((plugins.run(["hello", "you"]), plugins.run(["moon"])), (0, 1))
            plugins.show_commands()
            self.use(self.reg())
            self.assertEqual(plugins.run(["hello"]), 1)
        self.assertEqual(out.getvalue(), "hi you\n  aglow hello          says hi\n")
        self.assertIn("no command moon", err.getvalue())
        self.assertIn("aglow plugin on hello", err.getvalue())

    def test_one_that_only_works_on_another_system(self):
        self.make("moonish", 'title = "M"\n[needs]\nsystems = ["moon"]\n', "raise SystemExit('it ran')")
        reg = self.reg("moonish")
        reg.loaded()
        self.assertEqual((reg.on, reg.problems), ([], {"moonish": "works only on moon"}))
        self.make("here", f'title = "H"\n[needs]\nsystems = ["{plugins.machine.SYSTEM}"]\n')
        self.assertEqual(self.reg("here").on, ["here"])

    def test_what_is_missing(self):
        self.make("fetchy", f'title = "H"\n[needs]\nprograms = ["other-program"]\n[needs.{plugins.machine.SYSTEM}]\nprograms = ["no-such-program"]\nget = "aglow x install"\n')
        self.assertEqual(self.reg().installed["fetchy"].missing(), ["programs that are not there: no-such-program. Install them with: aglow x install"])
        self.make("needy", 'title = "N"\n[needs]\nprograms = ["git", "no-such-program"]\npackages = ["no_such_package"]\ninstall = "uv sync"\n')
        said = self.reg().installed["needy"].missing()
        self.assertEqual(said, ["programs that are not there: no-such-program", "Python packages that are not there: no_such_package. Install them with: uv sync"])


class TerminalTest(Base):
    def setUp(self):
        super().setUp()
        for name, value in (("CONFIG", self.root / "config"), ("STATE", self.root / "state")):
            p = mock.patch.object(place, name, value)
            p.start()
            self.addCleanup(p.stop)

    def run_it(self, *args):
        out = io.StringIO()
        with mock.patch.object(plugins, "_current", None), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return plugins.main(list(args)), out.getvalue()

    def test_new_on_list_off(self):
        self.assertEqual(self.run_it("new", "hello")[0], 0)
        self.assertIn("Start Aglow again", self.run_it("on", "hello")[1])
        self.assertRegex(self.run_it("list")[1], r"on   hello")
        self.assertEqual(place.settings()["plugins"]["on"], ["hello"])
        reg = plugins.Registry(["hello"])
        self.assertEqual((reg.look("hello"), reg.problems), ("Hello from hello", {}))     # the example works
        self.run_it("off", "hello")
        self.assertEqual(place.settings()["plugins"]["on"], [])

    def test_new_vault(self):
        notes = self.root / ("My 'best' notes" if os.name == "nt" else 'My "best" notes')
        notes.mkdir()
        self.assertEqual(self.run_it("new", "mine", "--vault", str(notes))[0], 0)
        self.run_it("on", "mine")
        self.assertEqual(plugins.Registry(["mine"]).vaults[0].folder, notes)

    def test_mistakes(self):
        for args in (("on", "nothing"), ("new", "Bad Name"), ("new", "inbox"), ("new", "ib"), ("new", "x1", "--vault", str(self.root / "nowhere"))):
            self.assertEqual(self.run_it(*args)[0], 1, args)
        self.assertFalse((place.CONFIG / "plugins").exists())

    def test_own_settings_keep_their_comments(self):
        f = place.settings_file()
        f.parent.mkdir(parents=True)
        f.write_text('# mine\n[plugins]  # here\non = []   # none yet\n\n[memory]\nminutes = 5\n', encoding="utf-8")
        self.run_it("on", "ib")
        self.assertEqual(f.read_text(encoding="utf-8"), '# mine\n[plugins]  # here\non = ["ib"]   # none yet\n\n[memory]\nminutes = 5\n')
        self.assertEqual((place.settings()["memory"]["minutes"], place.settings()["memory"]["retention"]), (5, 0.9))

    def test_a_list_over_several_lines_is_not_destroyed(self):
        f = place.settings_file()
        f.parent.mkdir(parents=True)
        text = '[plugins]\non = [\n  "ib",\n]\n'
        f.write_text(text, encoding="utf-8")
        self.assertEqual(self.run_it("off", "ib")[0], 1)
        self.assertEqual(f.read_text(encoding="utf-8"), text)


if __name__ == "__main__":
    unittest.main()
