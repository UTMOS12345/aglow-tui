"""Tests for firstrun.py (aglow setup): what it makes, what it never touches, bad answers, and the settings it writes."""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import aglow
import firstrun
import place
import plugins
from firstrun import Stop

TODAY = date(2026, 12, 28)
CODE = Path(firstrun.__file__).resolve().parent


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / "me"
        self.home.mkdir()
        self.config = self.home / ".config/aglow-tui"
        self.settings = self.config / "config.toml"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("AGLOW_", "XDG_"))}
        for p in (mock.patch.object(place, "HOME", self.home), mock.patch.object(place, "DATA", self.home / "aglow-notes"),
                  mock.patch.object(place, "CONFIG", self.config), mock.patch.object(place, "STATE", self.home / ".cache/aglow-tui"),
                  mock.patch.object(plugins, "_current", None), mock.patch.dict(os.environ, firstrun.machine.set_home(self.home, env), clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def run_it(self, *args, answers=None):
        """(exit code, what it said). answers: what the user types; None = nobody is there."""
        out, left = io.StringIO(), list(answers or [])

        def typed(question=""):
            print(question, end="")
            if not left:
                raise EOFError
            return left.pop(0)
        with mock.patch("builtins.input", typed), mock.patch.object(sys.stdin, "isatty", lambda: answers is not None, create=True), \
                mock.patch.object(plugins, "_current", None), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = firstrun.main(list(args))
        self.left = left
        return code, out.getvalue()

    def files(self):
        return {str(p.relative_to(self.home)): p.read_text(encoding="utf-8") if p.is_file() else None for p in self.home.rglob("*")}

    def cfg(self, data=None):
        return {"paths": {k: place.expand(v, data) for k, v in place.settings()["paths"].items()}, "home": place.settings()["home"]}


class SetupTest(Base):
    def test_standard(self):
        code, said = self.run_it("--yes")
        self.assertEqual(code, 0, said)
        vault = self.home / "aglow-notes/vault"
        self.assertEqual(sorted(p.name for p in vault.iterdir()), sorted([*aglow.VAULT_FOLDERS, "Start here.md"]))
        self.assertEqual([p.name for p in self.cfg()["paths"].values() if not p.exists()], [])
        if os.name != "nt":                                            # there nobody else can open his home folder anyway
            self.assertEqual((vault / "06_Private").stat().st_mode & 0o777, 0o700)
        self.assertEqual(place.own_settings(), {})                     # only comments: everything is standard
        self.assertIn(str(CODE / "config.toml"), self.settings.read_text(encoding="utf-8"))
        self.assertIn("Start Aglow:", said)

    def test_again_changes_nothing(self):
        self.run_it("--yes")
        before = self.files()
        code, said = self.run_it("--yes")
        self.assertEqual((code, self.files()), (0, before))
        self.assertIn("Everything is there already", said)

    def test_only_what_is_missing(self):
        self.run_it("--yes")
        notes = self.home / "aglow-notes"
        (notes / "plans/Timeline.md").write_text("mine\n", encoding="utf-8")
        (notes / "vault/Start here.md").unlink()                      # deleted on purpose
        (notes / "vault/04_Sources").rmdir()
        (notes / "plans/Projects.md").unlink()
        self.settings.write_text("# mine\n[memory]\nminutes = 5\n", encoding="utf-8")
        self.assertEqual(self.run_it("--yes")[0], 0)
        self.assertEqual((notes / "plans/Timeline.md").read_text(encoding="utf-8"), "mine\n")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "# mine\n[memory]\nminutes = 5\n")
        self.assertEqual([(notes / p).exists() for p in ("vault/Start here.md", "vault/04_Sources", "plans/Projects.md")], [False, True, True])

    def test_show_makes_nothing(self):
        code, said = self.run_it("--show", "--goal", "Fair", "--date", "2099-01-02")
        self.assertEqual((code, self.files()), (0, {}))
        self.assertIn("would be made", said)
        self.assertIn('goal = "Fair"', said)

    def test_goal_is_counted_down(self):
        self.run_it("--yes", "--goal", "Win | the *fair*", "--date", "2099-01-02")
        cfg = self.cfg()
        d, = aglow.read_deadlines(cfg, TODAY)[0]
        self.assertEqual((d.start, d.star, cfg["home"]["goal"]), (date(2099, 1, 2), True, "Win the fair"))
        self.assertIn("# ⭐ Win the fair in", aglow.build_home({**cfg, "home": cfg["home"]}, TODAY))

    def test_goal_when_the_timeline_is_there(self):
        """The plans are the user's: he gets the row to copy, the file stays."""
        self.run_it("--yes")
        before = (self.home / "aglow-notes/plans/Timeline.md").read_text(encoding="utf-8")
        code, said = self.run_it("--yes", "--goal", "Fair", "--date", "2099-01-02")
        self.assertIn("| Jan 2, 2099 | goal | ⭐ Fair | A |", said)
        self.assertEqual((self.home / "aglow-notes/plans/Timeline.md").read_text(encoding="utf-8"), before)
        self.assertEqual(place.settings()["home"]["goal"], "Fair")
        (self.home / "aglow-notes/plans/Timeline.md").write_text(before + "| Jan 2, 2099 | goal | ⭐ Fair | A |\n", encoding="utf-8")
        self.assertNotIn("For you to do", self.run_it("--yes", "--goal", "Fair", "--date", "2099-01-02")[1])

    def test_goal_without_a_day(self):
        self.assertIn('write the date of "Fair"', self.run_it("--yes", "--goal", "Fair")[1])

    def test_another_folder(self):
        self.assertEqual(self.run_it("--yes", "--folder", str(self.home / "My notes"))[0], 0)
        self.assertEqual(place.own_settings(), {"notes": {"folder": "~/My notes"}})
        self.assertTrue((self.home / "My notes/vault/06_Private").is_dir())
        self.assertFalse((self.home / "aglow-notes").exists())
        self.assertEqual(place._notes(), Path("~/My notes").expanduser())
        # from now on it is the notes folder, and nobody can move it by a second setup
        with mock.patch.object(place, "DATA", self.home / "My notes"):
            self.assertIn("Everything is there already", self.run_it("--yes")[1])
            code, said = self.run_it("--yes", "--folder", str(self.home / "other"))
            self.assertEqual((code, (self.home / "other").exists()), (1, False))
            self.assertIn("already in ~/My notes/vault", said)

    def test_notes_that_are_there_already(self):
        old = self.home / "Obsidian/2024 Biology"
        (old / "My diary").mkdir(parents=True)
        (old / ".obsidian").mkdir()
        (old / "Cell.md").write_text("A cell.\n", encoding="utf-8")
        before = {k: v for k, v in self.files().items()}
        code, said = self.run_it("--yes", "--notes", str(old), "--private", "My diary")
        self.assertEqual(code, 0, said)
        self.assertEqual({k: v for k, v in self.files().items() if k.startswith("Obsidian")}, before)
        reg = plugins.Registry(place.settings()["plugins"]["on"])
        self.assertEqual((reg.on, reg.problems, reg.installed["biology"].title), (["biology"], {}, "2024 Biology"))
        self.assertEqual((reg.vaults[0].folder, reg.private()), (old, [old / "My diary"]))
        self.assertIn("Everything is there already", self.run_it("--yes", "--notes", str(old), "--private", "My diary")[1])

    def test_plugin(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('[plugins]\non = ["gone"]  # x\n', encoding="utf-8")
        self.assertEqual(self.run_it("--yes", "--plugin", "ib")[0], 0)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), '[plugins]\non = ["gone", "ib"]  # x\n')
        self.assertIn("no plugin called nothing", self.run_it("--yes", "--plugin", "nothing")[1])

    def test_own_places(self):
        """A path the user wrote himself is never made: it can be a typing mistake, or a disk that is not there."""
        (self.home / "Vault").mkdir()
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text(f'[paths]\nvault = "{self.home.as_posix()}/Vault"\ntimeline = "{self.home.as_posix()}/disk/Dates.md"\n', encoding="utf-8")
        code, said = self.run_it("--yes")
        self.assertEqual((code, (self.home / "disk").exists()), (0, False))
        self.assertIn("~/disk/Dates.md is not there", said)
        self.assertTrue((self.home / "Vault/00_Inbox").is_dir())
        self.assertFalse((self.home / "Vault/Start here.md").exists())
        self.settings.write_text(f'[paths]\nvault = "{self.home.as_posix()}/disk/Vault"\n', encoding="utf-8")
        self.assertIn("your vault ~/disk/Vault is not there", self.run_it("--yes")[1])
        self.assertFalse((self.home / "disk").exists())


    def test_a_windows_path_in_the_settings(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('[paths]\nvault = "C:\\Users\\me\\Vault"\n', encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, r"config.toml is not valid.*A path needs / or two"):
            place.own_settings()


class RefuseTest(Base):
    def no(self, part, *args):
        before = self.files()
        code, said = self.run_it("--yes", *args)
        self.assertEqual((code, self.files()), (1, before), said)
        self.assertIn(part, said)

    def test_folders(self):
        (self.home / "vault/.obsidian").mkdir(parents=True)
        (self.home / "file").write_text("x", encoding="utf-8")
        (self.home / "Aglow/system").mkdir(parents=True)
        (self.home / "Aglow/system/aglow.py").write_text("", encoding="utf-8")
        (self.home / "dead").symlink_to(self.home / "nowhere")
        for part, folder in (("whole home folder", "~"), ("not the whole disk" if os.name == "nt" else "whole home folder", "/"), ("whole home folder", str(self.home.parent)), ("Obsidian vault already", "~/vault"),
                             ("not a folder", "~/file"), ("not a folder", "~/file/notes"), ("copy of the Aglow program", "~/Aglow"),
                             ("copy of the Aglow program", "~/Aglow/notes"), ("copy of the Aglow program", str(CODE.parent / "notes")), ("not a folder", "~/dead")):
            with self.subTest(folder):
                self.no(part, "--folder", folder)

    @unittest.skipIf(getattr(os, "geteuid", lambda: 0)() == 0, "root may write everywhere, and Windows has no read-only folders")
    def test_a_folder_that_is_locked(self):
        (self.home / "locked").mkdir(mode=0o500)
        self.no("you may not write in ~/locked", "--folder", "~/locked/notes")

    def test_notes(self):
        (self.home / "old/diary").mkdir(parents=True)
        (self.home / "aglow-notes/vault/03_Knowledge").mkdir(parents=True)
        (self.home / "old/out").symlink_to(self.home)
        for part, *args in (("is not a folder", "--notes", "~/nothing"), ("whole home folder", "--notes", "~"), ("a part of it", "--notes", "~/aglow-notes/vault/03_Knowledge"),
                            ("around it", "--notes", "~/aglow-notes"), ("no folder Diry", "--notes", "~/old", "--private", "Diry"),
                            ("no folder ..", "--notes", "~/old", "--private", ".."), ("no folder out", "--notes", "~/old", "--private", "out"),
                            ("no folder .", "--notes", "~/old", "--private", "."), ("needs --notes", "--private", "x")):
            with self.subTest(args):
                self.no(part, *args)

    def test_dates(self):
        for part, *args in (("write the date like", "--goal", "x", "--date", "soon"), ("write the date like", "--goal", "x", "--date", "2099-13-01"),
                            ("over already", "--goal", "x", "--date", "2020-01-01"), ("needs --goal", "--date", "2099-01-01")):
            with self.subTest(args):
                self.no(part, *args)

    def test_settings_that_cannot_be_changed_safely(self):
        self.settings.parent.mkdir(parents=True)
        self.settings.write_text('[plugins]\non = [\n  "x",\n]\n', encoding="utf-8")
        self.no("by hand", "--plugin", "ib")

    def test_a_file_where_a_folder_should_be(self):
        (self.home / "aglow-notes/vault").mkdir(parents=True)
        (self.home / "aglow-notes/vault/00_Inbox").write_text("x", encoding="utf-8")
        self.no("not a folder")

    def test_environment_wins(self):
        with mock.patch.dict(os.environ, {"AGLOW_HOME": str(self.home / "env")}):
            self.no("AGLOW_HOME", "--folder", "~/x")

    def test_nobody_to_ask(self):
        code, said = self.run_it()
        self.assertEqual((code, self.files()), (1, {}))
        self.assertIn("use --yes", said)


class InterviewTest(Base):
    CONVERT = [""] if firstrun.machine.SYSTEM == "linux" else []          # the question about the converter: only where it runs
    def test_enter_everywhere(self):
        code, said = self.run_it(answers=["", "", "", "", *self.CONVERT, "", ""])          # folder, type, notes, goal, converter, ib, make it
        self.assertEqual((code, self.left), (0, []), said)
        self.assertTrue((self.home / "aglow-notes/vault/00_Inbox").is_dir())
        self.assertEqual(place.own_settings(), {})

    def test_everything_answered_with_mistakes(self):
        (self.home / "old/diary").mkdir(parents=True)
        code, said = self.run_it(answers=["~", "~/notes", "9", "Studnet", "", "~/oldd", "~/old", "dairy", "diary", "Fair", "someday", "2099-01-02", *self.CONVERT, "y", "y"])
        self.assertEqual((code, self.left), (0, []), said)
        self.assertEqual(place.own_settings(), {"notes": {"folder": "~/notes"}, "home": {"goal": "Fair"}, "plugins": {"on": ["ib", "old"]}})
        self.assertEqual(plugins.Registry(["old"]).private(), [self.home / "old/diary"])

    def test_a_type(self):
        code, said = self.run_it(answers=["", "3", "", "", *self.CONVERT, ""])      # folder, IB student, notes, goal, converter (ib comes with the type), make it
        self.assertEqual((code, self.left), (0, []), said)
        own = place.own_settings()
        self.assertEqual((own["screen"]["profile"], own["plugins"]["on"], "chat" in own["screen"]["views"]), ("ib", ["ib"], True))
        conf = __import__("json").loads(firstrun.aglow.tui_file().read_text(encoding="utf-8"))
        self.assertIn({"start": "16:00", "end": "18:00", "label": "IB tasks", "source": "ib"}, conf["schedule"])
        self.assertIn("dashboard and day of the type IB student", said)
        code, said = self.run_it(answers=["", "", *self.CONVERT, ""])               # again: the type is not asked a second time
        self.assertNotIn("Which type", said)

    def test_a_type_without_questions(self):
        self.assertEqual(self.run_it("--yes", "--profile", "minimal")[0], 0)
        self.assertEqual(place.own_settings()["screen"]["views"], ["schedule", "countdown", "inbox", "calendar"])
        self.assertIn("number from 1 to", self.run_it("--yes", "--profile", "moon")[1])

    def test_no_and_stopping_change_nothing(self):
        for answers in (["", "", "", "", *self.CONVERT, "", "n"], ["", ""], ["", "", "", "", *self.CONVERT, ""], ["", "4", "", "", *self.CONVERT, "", "n"]):
            with self.subTest(answers):
                code, said = self.run_it(answers=answers)
                self.assertEqual((code, self.files()), (1, {}))
                self.assertIn("nothing was changed", said)

    def test_options_are_not_asked_again(self):
        self.assertEqual(self.run_it("--goal", "Fair", "--date", "2099-01-02", "--folder", "~/n", "--plugin", "ib", answers=["", "", "y"])[0], 0)
        self.assertEqual(self.left, [])

    def test_first_start(self):
        self.assertTrue(firstrun.needed())
        self.run_it("--yes")
        self.assertFalse(firstrun.needed())
        self.settings.unlink()
        self.assertFalse(firstrun.needed())                              # the vault is there


class PartsTest(Base):
    def test_days(self):
        for text, day in (("2027-03-14", (2027, 3, 14)), ("Mar 14", (2027, 3, 14)), ("mar 14, 2028", (2028, 3, 14)), ("Aug 1", (2027, 8, 1)),
                          ("Dec 27", (2027, 12, 27)), ("Dec 28", (2026, 12, 28)), ("March 14", (2027, 3, 14))):
            self.assertEqual(firstrun.day_of(text, TODAY), date(*day), text)
        for text in ("", "14", "Mar 40", "Mar 14, 2020"):
            self.assertRaises(Stop, firstrun.day_of, text, TODAY)

    def test_the_examples_in_the_starter_files_work(self):
        """An example is not read where it stands, and gives the right thing when it is copied into the table."""
        self.run_it("--yes")
        cfg = self.cfg()
        read = {"timeline": lambda: aglow.read_deadlines(cfg, day)[0], "main_plan": lambda: aglow.read_main_today(cfg, day),
                "holiday_roadmap": lambda: aglow.read_holiday_today(cfg, day), "maker_dashboard": lambda: aglow.read_maker(cfg),
                "physics_plan": lambda: aglow.read_physics_today(cfg, date(2027, 3, 15))}
        want = {"timeline": "Science fair", "main_plan": "Write the first page", "holiday_roadmap": "Solder ten joints", "maker_dashboard": "Mount the second servo",
                "physics_plan": "Read chapter 26"}
        day = date(2027, 3, 14)
        for key, fn in read.items():
            with self.subTest(key):
                self.assertFalse(fn())
                p, text = cfg["paths"][key], cfg["paths"][key].read_text(encoding="utf-8")
                example = "\n".join(l[2:] for l in text.splitlines() if l.startswith(">"))
                p.write_text(text.replace("start:\n", "start: 2027-03-15\n", 1) + example + "\n", encoding="utf-8")
                self.assertIn(want[key], str(fn()))

    def test_every_plan_of_the_settings_has_a_starter(self):
        self.assertEqual(set(firstrun.STARTERS), set(place.settings()["paths"]) - {"vault"})

    def test_start_here_names_every_folder(self):
        self.assertEqual(re.findall(r"^\| `(\w+)`", firstrun.START_HERE, re.M), aglow.VAULT_FOLDERS)

    def test_plugin_names(self):
        for words, name in (("Biology", "biology"), ("2024 Biology", "biology"), ("Notes", "mynotes"), ("Конспекты", "mynotes"), ("ib", "myib"),
                            ("A very long name of a folder", "averylongnameofafold")):
            self.assertEqual(plugins.free_name(words), name)
        (self.config / "plugins/biology").mkdir(parents=True)
        (self.config / "plugins/mybiology").mkdir(parents=True)
        self.assertEqual(plugins.free_name("Biology"), "biology2")

    def test_notes_folder_in_the_settings(self):
        self.settings.parent.mkdir(parents=True)
        for text, folder in (("", self.home / "aglow-notes"), ("[notes]\n", self.home / "aglow-notes"), (f'[notes]\nfolder = "{self.home.as_posix()}/x y"\n', self.home / "x y")):
            self.settings.write_text(text, encoding="utf-8")
            self.assertEqual(place._notes(), folder)
        with mock.patch.dict(os.environ, {"AGLOW_HOME": "/env"}):
            self.assertEqual(place._notes(), Path("/env"))
        for bad in ('folder = "notes"', "folder = 3"):
            self.settings.write_text(f"[notes]\n{bad}\n", encoding="utf-8")
            self.assertRaisesRegex(SystemExit, "full path", place._notes)


class WholeProgramTest(Base):
    """The real programs, each in its own process, after a setup with another notes folder."""

    def env(self):
        """Almost nothing of the real one. Python does not start on Windows without SYSTEMROOT."""
        return firstrun.machine.set_home(self.home, {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ})

    def aglow(self, file, *args):
        r = subprocess.run([sys.executable, "-X", "utf8", "-I", str(CODE / file), *args], env=self.env(), capture_output=True, text=True, timeout=60, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout

    def test_everything_uses_the_folder(self):
        self.aglow("firstrun.py", "--yes", "--folder", str(self.home / "My notes"), "--goal", "Fair", "--date", "2099-01-02")
        doctor = self.aglow("doctor.py")
        self.assertNotIn("✗", doctor)
        self.assertNotRegex(doctor, r"! (path|vault|tui)")
        self.aglow("aglow.py", "capture", "an idea")
        self.aglow("aglow.py", "home")
        self.assertIn("Fair in", (self.home / "My notes/vault/Home.md").read_text(encoding="utf-8"))
        private = subprocess.run(
            [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(CODE)!r}); import qwen, json; print(json.dumps([str(p) for p in qwen.PRIVATE]))"],
            env=self.env(), capture_output=True, text=True, timeout=60, encoding="utf-8").stdout
        self.assertIn(str(self.home / "My notes/vault/06_Private"), json.loads(private))
        self.assertFalse((self.home / "aglow-notes").exists())


if __name__ == "__main__":
    unittest.main()
