"""Tests for machine.py: what differs between the systems. Most run on every system; some look at the Windows words from Linux."""

import ast
import contextlib
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

import aglow
import claude
import cli
import machine
import memory
import place
import qwen

HERE = Path(__file__).resolve().parent
LINUX_ONLY = re.compile(r"\bfcntl\b|\bkillpg\b|os\.kill\(|os\.exec|/proc/|start_new_session|\[\"(xdg-open|notify-send|systemd-inhibit)\"|os\.(getuid|geteuid|setsid|fork)\b|SIGKILL")


def child(code, *args, **kw):
    return subprocess.Popen([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(HERE)!r}); import machine, time, pathlib\n{code}", *map(str, args)], **kw)


def wait_for(test, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        if test():
            return True
        time.sleep(0.05)
    return False


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def windows(self, **more):
        """The words of Windows, looked at from any system."""
        for name, new in {"WINDOWS": True, "MAC": False, "SYSTEM": "windows", **more}.items():
            self.enterContext(mock.patch.object(machine, name, new))


class RuleTest(unittest.TestCase):
    """What Windows can't do stands in machine.py. The sandboxes are different on purpose: they stand in worker.py, winbox.py and the converter."""

    def files(self):
        return [f for f in [*HERE.glob("*.py"), *HERE.glob("plugins/*/**/*.py"), HERE.parent / "demo.py", HERE.parent / "run_tests.py"] if f.name != Path(__file__).name]

    def test_nobody_else_uses_what_only_linux_has(self):
        for f in self.files():
            if f.name.startswith("test_") or f.name == "machine.py":
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(LINUX_ONLY.search(line), f"{f.name}:{n}: {line.strip()}")

    def test_every_text_has_an_encoding(self):
        """Without one Windows takes the old alphabet of the country, and every ✓ and → breaks."""
        for f in self.files():
            for c in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                if not isinstance(c, ast.Call) or "encoding" in (words := {k.arg: k.value for k in c.keywords}):
                    continue
                name = c.func.attr if isinstance(c.func, ast.Attribute) else getattr(c.func, "id", "")
                where = f"{f.name}:{c.lineno}"
                self.assertFalse(name == "read_text" and not c.args or name == "write_text" and len(c.args) == 1, where)
                self.assertFalse(getattr(words.get("text"), "value", None) is True and name in ("run", "Popen"), where)
                if isinstance(c.func, ast.Name) and name == "open":
                    self.assertIn("b", str(getattr(c.args[1], "value", "")) if len(c.args) > 1 else "", where)


class FileTest(Base):
    def test_one_at_a_time_also_between_programs(self):
        lock, ready, go = self.root / "x.lock", self.root / "ready", self.root / "go"
        p = child("with machine.locked(sys.argv[1]):\n    pathlib.Path(sys.argv[2]).touch()\n    while not pathlib.Path(sys.argv[3]).exists(): time.sleep(0.02)", lock, ready, go)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        self.assertTrue(wait_for(ready.exists))
        with self.assertRaises(machine.Busy), machine.locked(lock, wait=False):
            self.fail("two at once")
        threading.Timer(0.3, go.touch).start()
        with machine.locked(lock):                          # waits until the other one is done
            self.assertTrue(go.exists())
        with machine.locked(lock, wait=False):              # and it is free again
            pass

    def test_a_dead_program_holds_nothing(self):
        lock, ready = self.root / "x.lock", self.root / "ready"
        p = child("with machine.locked(sys.argv[1]):\n    pathlib.Path(sys.argv[2]).touch()\n    time.sleep(60)", lock, ready)
        self.assertTrue(wait_for(ready.exists))
        p.kill()
        p.wait()
        with machine.locked(lock):
            pass

    def test_a_locked_file_can_be_read(self):
        f = self.root / "log"
        f.write_text("text", encoding="utf-8")
        with machine.locked(f):
            self.assertEqual(f.read_text(encoding="utf-8"), "text")

    def test_a_file_somebody_reads_is_replaced_all_the_same(self):
        note = self.root / "note.md"
        note.write_text("old", encoding="utf-8")
        reader = open(note, encoding="utf-8")
        threading.Timer(0.3, reader.close).start()
        aglow.write_safe(note, "new ✓\n")
        self.assertEqual((note.read_bytes(), [f.name for f in self.root.iterdir()]), ("new ✓\n".encode(), ["note.md"]))
        reader.close()

    def test_patience(self):
        calls = []

        def locked():
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError
            return "text"
        with mock.patch.object(machine, "WINDOWS", True):
            self.assertEqual((machine.patient(locked), len(calls)), ("text", 3))
            with self.assertRaises(PermissionError):
                machine.patient(mock.Mock(side_effect=PermissionError), 0.05)
        calls.clear()
        with mock.patch.object(machine, "WINDOWS", False), self.assertRaises(PermissionError):         # elsewhere no means no
            machine.patient(locked)

    def test_the_line_ends_of_a_file_stay(self):
        a, b = self.root / "a.py", self.root / "b.py"
        a.write_bytes(b"x = 1\r\ny = 2\r\n")
        machine.write_like(a, a.read_text(encoding="utf-8").replace("1", "3"))
        machine.write_like(b, "x = 1\n")
        self.assertEqual((a.read_bytes(), b.read_bytes()), (b"x = 3\r\ny = 2\r\n", b"x = 1\n"))

    def test_links_to_files(self):
        f = self.root / "a note.md"
        self.assertEqual(machine.from_link(memory.FILE.search(f"[x]({f.as_uri()}#Part)")[1]), f)

    def test_other_names_of_a_private_folder(self):
        self.windows()
        for p in (r"\\?\C:\Users\me\notes\06_Private\x.md", r"\\localhost\C$\Users\me\x.md"):
            self.assertTrue(machine.strange(p), p)
        self.assertFalse(machine.strange(r"C:\Users\me\x.md"))
        odd = mock.Mock(**{"resolve.return_value": mock.MagicMock(__str__=lambda s: r"\\?\C:\x", **{"is_relative_to.return_value": False})})
        self.assertTrue(qwen.is_private(odd))


class ProcessTest(Base):
    def test_found_again_and_never_another_one(self):
        file = self.root / "pid"
        p = child("time.sleep(60)", "the-word")
        self.addCleanup(lambda: (p.kill(), p.wait()))
        machine.note_pid(file, p.pid)
        self.assertTrue(wait_for(lambda: machine.running(file, "the-word") == p.pid))
        self.assertTrue(machine.alive(p.pid))
        if machine.WINDOWS:                                 # the same number, but it began at another time
            file.write_text(f"{p.pid} 12345", encoding="utf-8")
            self.assertIsNone(machine.running(file, "the-word"))
            machine.note_pid(file, p.pid)
        else:
            self.assertIsNone(machine.running(file, "another-word"))
        machine.end(p.pid)
        self.assertTrue(wait_for(lambda: machine.running(file, "the-word") is None))
        p.wait()
        self.assertFalse(machine.alive(p.pid))

    def test_no_process(self):
        for x in (None, 0, -1, "12", 2 ** 22 + 1):
            self.assertFalse(machine.alive(x), x)
        for text in ("", "x", "999999999", "999999999 None"):
            (self.root / "pid").write_text(text, encoding="utf-8")
            self.assertIsNone(machine.running(self.root / "pid", "python"))
        self.assertIsNone(machine.running(self.root / "nothing", "python"))
        self.assertTrue(machine.alive(os.getpid()))

    def test_it_goes_on_when_aglow_is_closed(self):
        done, code = self.root / "done", "import pathlib, sys, time; time.sleep(1); pathlib.Path(sys.argv[1]).write_text('✓', encoding='utf-8')"
        p = child(f"machine.detached([sys.executable, '-c', {code!r}, sys.argv[1]])", done)
        self.assertEqual(p.wait(20), 0)
        self.assertFalse(done.exists())
        self.assertTrue(wait_for(done.exists))

    def test_what_it_says_goes_into_the_file(self):
        with open(self.root / "log", "wb") as out:
            machine.detached([sys.executable, "-c", "import sys; print('one', flush=True); print('two', file=sys.stderr)"], out).wait(20)
        self.assertEqual((self.root / "log").read_text(encoding="utf-8").split(), ["one", "two"])

    def test_the_end_of_a_group(self):
        file = self.root / "pids"
        p = child("import subprocess, os\nc = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                  "pathlib.Path(sys.argv[1]).write_text(f'{os.getpid()} {c.pid} .', encoding='utf-8')\ntime.sleep(60)", file, **machine.APART)
        self.assertTrue(wait_for(lambda: file.exists() and file.read_text(encoding="utf-8").endswith(".")))
        machine.end(p.pid, group=True)
        p.wait(20)
        inner = int(file.read_text(encoding="utf-8").split()[1])
        file.write_text(str(inner), encoding="utf-8")
        self.assertTrue(wait_for(lambda: not machine.alive(inner) or machine.running(file, "python") is None))
        machine.end(p.pid, group=True)                       # gone already: nothing to do

    def test_a_port(self):
        import socket
        with socket.create_server(("127.0.0.1", 0)) as s:
            port = s.getsockname()[1]
            self.assertTrue(machine.listens(port))
        t = time.monotonic()
        self.assertFalse(machine.listens(port))
        self.assertLess(time.monotonic() - t, 1)

    def test_our_own_programs(self):
        r = subprocess.run(machine.python(HERE / "cli.py", "j", "--help"), capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("capture", r.stdout)


class WordTest(Base):
    def test_words_of_a_command(self):
        self.assertEqual(machine.words("open 'a b.md' c"), ["open", "a b.md", "c"])
        self.windows()
        self.assertEqual(machine.words(r'work "C:\my code\repo" run'), ["work", r"C:\my code\repo", "run"])
        self.assertEqual(machine.words("open " + machine.quoted(r"C:\Users\O'Brien x\a.md")), ["open", r"C:\Users\O'Brien x\a.md"])
        self.assertEqual(machine.terminal(r"C:\my notes", "claude"), r'wt -d "C:\my notes" claude')
        self.assertIn("winget install llama.cpp", machine.how_to_get("llama-server"))
        self.assertRaises(ValueError, machine.words, 'open "x')

    def test_programs_that_are_not_in_the_path(self):
        self.windows()
        for folder in ("local/Pandoc", "files/ImageMagick-7.1.1-Q16", "files/ImageMagick-7.1.2-Q16", "roaming/TinyTeX/bin/windows",
                       "local/Microsoft/WinGet/Packages/oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe/poppler-26.09.0/Library/bin"):
            (self.root / folder).mkdir(parents=True)
        for file in ("local/Pandoc/pandoc.exe", "files/ImageMagick-7.1.1-Q16/magick.exe", "files/ImageMagick-7.1.2-Q16/magick.exe", "roaming/TinyTeX/bin/windows/tlmgr.bat",
                     "local/Microsoft/WinGet/Packages/oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe/poppler-26.09.0/Library/bin/pdftotext.exe"):
            (self.root / file).touch()
        self.enterContext(mock.patch.object(machine.shutil, "which", return_value=None))
        self.enterContext(mock.patch.object(machine, "_path_now", return_value=""))
        (self.root / "local/Microsoft/WinGet/Packages/oschwartz10612.Poppler_Microsoft.Winget.Source_8wekyb3d8bbwe/poppler-26.09.0/Library/bin/pdftoppm.exe").touch()
        self.enterContext(mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.root / "local"), "APPDATA": str(self.root / "roaming"), "ProgramFiles": str(self.root / "files")}))
        found = {x: Path(machine.program(x)).relative_to(self.root).as_posix() if machine.program(x) else None for x in ("pandoc", "magick", "tlmgr", "pdftotext", "tesseract", "git")}
        self.assertEqual((found["pandoc"], found["magick"], found["tlmgr"]), ("local/Pandoc/pandoc.exe", "files/ImageMagick-7.1.2-Q16/magick.exe", "roaming/TinyTeX/bin/windows/tlmgr.bat"))
        self.assertTrue(found["pdftotext"].endswith("Library/bin/pdftotext.exe"))
        self.assertEqual((found["tesseract"], found["git"], machine.tool("git"), machine.installed("pandoc")), (None, None, "git", True))

    def test_poppler_from_one_folder(self):
        """Git for Windows has an old pdftotext in the PATH. With the real one installed it must not be taken."""
        self.windows()
        (self.root / "poppler").mkdir()
        for name in ("pdftoppm.exe", "pdftotext.exe"):
            (self.root / "poppler" / name).touch()
        self.enterContext(mock.patch.object(machine, "_path_now", return_value=""))
        there = {"pdftotext": "C:/Git/pdftotext.exe", "pdftoppm": str(self.root / "poppler/pdftoppm.exe")}
        self.enterContext(mock.patch.object(machine.shutil, "which", lambda x, path=None: there.get(x)))
        self.assertEqual((machine.program("pdftotext"), machine.program("pdfinfo")), (str(self.root / "poppler/pdftotext.exe"), None))

    @unittest.skipUnless(machine.WINDOWS, "the list stands in the registry of Windows")
    def test_the_list_of_folders_now(self):
        self.assertIn("system32", machine._path_now().lower())

    @unittest.skipUnless(machine.WINDOWS, "only Windows looks for programs in the current folder")
    def test_no_program_from_the_current_folder(self):
        (self.root / "planted.exe").write_bytes(b"MZ")
        for path in ("", ";", ".", ";;C:\\nowhere;", "sub"):
            with contextlib.chdir(self.root), mock.patch.dict(os.environ, {"PATH": path}), mock.patch.object(machine, "_path_now", return_value=path):
                self.assertIsNone(machine.program("planted"), path)
        with mock.patch.dict(os.environ, {"PATH": str(self.root)}):
            self.assertEqual(Path(machine.program("planted")).stem, "planted")

    def test_a_second_name(self):
        for i, windows in enumerate((False, True)):
            with mock.patch.object(machine, "WINDOWS", windows):
                file, name = self.root / f"-x {i}.txt", self.root / f"safe{i}.txt"
                file.write_text("text", encoding="utf-8")
                machine.second_name(file, name)
                self.assertEqual(name.read_text(encoding="utf-8"), "text")
                name.unlink()
                self.assertTrue(file.exists())
        with mock.patch.object(machine, "WINDOWS", True), mock.patch.object(os, "link", side_effect=OSError):
            machine.second_name(file, name)
            self.assertEqual(name.read_text(encoding="utf-8"), "text")

    def test_open_on_windows(self):
        self.windows()
        opened, note = [], self.root / "a.md"
        note.touch()
        self.enterContext(mock.patch.object(os, "startfile", opened.append, create=True))
        for target in (note, "https://example.org/x.exe", "obsidian://open?path=C%3A%5Cx.md", self.root):
            self.assertTrue(machine.open_target(target))
        self.assertEqual(opened, [str(note), "https://example.org/x.exe", "obsidian://open?path=C%3A%5Cx.md", str(self.root)])
        for bad in ("run.exe", "x.BAT", "y.lnk", "z.ps1"):             # a file the search has found is shown, never run
            opened.clear()
            machine.open_target(self.root / bad)
            self.assertEqual(opened, [str(self.root)], bad)
        opened.clear()
        machine.shell(f'open "{self.root / "KiCad.lnk"}"')               # his own shortcut may start a program
        machine.shell("xdg-open https://example.org")
        self.assertEqual(opened, [str(self.root / "KiCad.lnk"), "https://example.org"])

    def test_no_program_to_open_it(self):
        self.windows()
        started = []
        self.enterContext(mock.patch.object(os, "startfile", mock.Mock(side_effect=OSError), create=True))
        self.enterContext(mock.patch.object(machine, "detached", lambda cmd, **kw: started.append(cmd)))
        (self.root / "a.md").touch()
        self.assertEqual((machine.open_target(self.root / "a.md"), started), (True, [["notepad", str(self.root / "a.md")]]))
        self.assertFalse(machine.open_target("obsidian://x"))

    def test_open_elsewhere(self):
        started = []
        self.enterContext(mock.patch.object(machine, "WINDOWS", False))
        self.enterContext(mock.patch.object(machine, "detached", lambda cmd, **kw: started.append((cmd, kw))))
        machine.shell("open https://example.org")
        machine.shell("kitty -d ~/x nvim")
        self.assertEqual(started, [(["open" if machine.MAC else "xdg-open", "https://example.org"], {}), ("kitty -d ~/x nvim", {"shell": True})])
        with mock.patch.object(machine, "detached", mock.Mock(side_effect=FileNotFoundError)):
            self.assertFalse(machine.open_target("https://example.org"))      # no xdg-open: said, not a crash

    def test_a_title_never_becomes_code(self):
        self.windows(can_notify=lambda: True)
        with mock.patch.object(machine.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(machine.notify("$(calc)", "`x`; rm"))
        self.assertNotIn("calc", " ".join(run.call_args.args[0]))
        self.assertEqual(run.call_args.kwargs["env"]["AGLOW_TITLE"], "$(calc)")

    def test_the_private_rules_of_claude(self):
        """docs of Claude Code: C:\\Users\\alice is /c/Users/alice there, with // in front for a whole path."""
        self.assertEqual(claude.posix(r"C:\Users\me\06_Private"), "/c/Users/me/06_Private")
        self.assertEqual(claude.posix("/home/me/06_Private"), "/home/me/06_Private")
        with mock.patch.object(claude.qwen, "PRIVATE", [r"C:\Users\me\06_Private"]):
            self.assertEqual(claude.private_rules(), ["Read(//c/Users/me/06_Private/**)", "Edit(//c/Users/me/06_Private/**)"])

    def test_claude_on_windows(self):
        self.windows()
        self.assertNotIn("a secret & prompt", claude.command("a secret & prompt", "/tmp"))
        for found, good in ((r"C:\x\claude.exe", True), (r"C:\x\claude.CMD", False), (None, False)):
            with mock.patch.object(claude.shutil, "which", return_value=found):
                self.assertEqual(claude.available(), good, found)

    def test_no_sandbox_no_commands(self):
        self.windows()
        self.assertIn("sandbox of Linux", machine.no_sandbox())


class ReminderTest(Base):
    def test_the_task_of_windows(self):
        self.windows()
        self.enterContext(mock.patch.object(place, "CONFIG", self.root))
        calls = []

        def run(*a):
            calls.append(a[0])
            if a[0] == "/Create":
                self.text = Path(a[-1]).read_text(encoding="utf-16")
        cfg = {"memory": {"remind": "20:30"}}
        self.assertIsNone(memory.reminder(cfg))
        self.assertIn("every day at 20:30", memory.timer(cfg, True, run))
        self.assertEqual(memory.reminder(cfg), "20:30")
        tree = ElementTree.fromstring(self.text.split("?>", 1)[1])
        get = lambda name: next(e.text for e in tree.iter() if e.tag.endswith("}" + name))
        self.assertTrue(get("StartBoundary").endswith("T20:30:00"))
        self.assertTrue(get("Arguments").endswith("memory.py remind") or get("Arguments").endswith('memory.py" remind'), get("Arguments"))
        self.assertEqual((get("StartWhenAvailable"), get("DisallowStartIfOnBatteries")), ("true", "false"))
        self.assertEqual(memory.timer(cfg, False, run), "reminder off")
        self.assertIsNone(memory.reminder(cfg))
        self.assertEqual(calls, ["/Create", "/Delete"])
        with self.assertRaises(OSError):                    # Windows says no: it does not count as on
            memory.timer(cfg, True, mock.Mock(side_effect=OSError))
        self.assertEqual((memory.reminder(cfg), list(self.root.iterdir())), (None, []))


class StarterTest(unittest.TestCase):
    def test_words(self):
        for typed, want in {("aglow",): ("tui.py", []), ("aglow", "work", "done"): ("work.py", ["done"]), ("aglow", "do", "x y"): ("assistant.py", ["--do", "x y"]),
                            ("aglow", "convert", "status"): ("plugins.py", ["run", "convert", "status"]), ("aglow", "ai", "use", "2"): ("ai.py", ["use", "2"]),
                            ("j",): ("aglow.py", ["today"]), ("j", "buy", "a servo"): ("aglow.py", ["capture", "buy a servo"]), ("j", "daily"): ("aglow.py", ["daily"]),
                            ("qwen", "ask", "why?"): ("qwen.py", ["ask", "why?"]), ("qwen", "work", "x", "--dir", "y"): ("worker.py", ["new", "x", "--dir", "y"]),
                            ("qwen", "jobs"): ("worker.py", ["list"]), ("qwen", "night", "start"): ("night.py", ["start"]), ("qwen",): ("qwen.py", [])}.items():
            self.assertEqual(cli.command(typed[0], list(typed[1:])), want, typed)

    def test_every_program_is_there_and_in_the_help(self):
        for word, (file, *_) in [*cli.AGLOW.items(), *cli.QWEN.items()]:
            self.assertTrue((HERE / file).is_file(), file)
        for word in cli.AGLOW:
            self.assertIn(f"  aglow {word} ", cli.HELP)

    def test_a_starter_for_each_system(self):
        for name in ("aglow", "qwen", "j"):
            unix, windows = (HERE / "bin" / name).read_bytes(), (HERE / "bin" / f"{name}.cmd").read_bytes()
            self.assertIn(f'cli.py" {name} "$@"'.encode(), unix)
            self.assertIn(f'cli.py" {name} %*\r\n'.encode(), windows)
            self.assertNotIn(b"\r", unix)
            self.assertNotIn(b"\n", windows.replace(b"\r\n", b""))

    def test_with_the_packages(self):
        with mock.patch.object(machine, "WINDOWS", False):
            self.assertEqual(cli.line("tui.py", [])[0], "uv")
            self.assertEqual(cli.line("work.py", ["done"])[0], sys.executable)
        with mock.patch.object(machine, "WINDOWS", True):          # uv has started this program already
            self.assertEqual(cli.line("tui.py", [])[:4], [sys.executable, "-X", "utf8", "-I"])


@unittest.skipUnless(sys.platform == "win32", "only there")
class RealWindowsTest(Base):
    """Things no other system can stand in for."""

    def test_the_planner_takes_the_task(self):
        name, file = f"Aglow test {os.getpid()}", self.root / "t.xml"
        file.write_text(machine.daily_task("20:30", [machine.quiet_python(), "-c", "pass"]), encoding="utf-16")
        r = subprocess.run(["schtasks", "/Create", "/F", "/TN", name, "/XML", str(file)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(subprocess.run(["schtasks", "/Query", "/TN", name], capture_output=True).returncode, 0)
        self.assertEqual(subprocess.run(["schtasks", "/Delete", "/F", "/TN", name], capture_output=True).returncode, 0)

    def test_memory_and_sleep(self):
        self.assertGreater(machine.memory(), 1)
        machine.stay_awake()

    def test_a_note_that_another_program_has_locked(self):
        """Really locked: opened without sharing, as some sync programs do."""
        import ctypes
        note = self.root / "note.md"
        note.write_text("his text\n", encoding="utf-8")
        k = ctypes.windll.kernel32
        k.CreateFileW.restype, k.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        handle = k.CreateFileW(str(note), 0x80000000, 0, None, 3, 0, None)
        self.assertIsNone(aglow.read(note))
        with self.assertRaises(PermissionError):
            aglow.write_safe(note, "one line\n")
        threading.Timer(0.1, lambda: k.CloseHandle(handle)).start()
        self.assertEqual(aglow.read(note), "his text\n")            # waits a moment

    def test_a_notification(self):
        self.assertTrue(machine.can_notify())
        self.assertIsInstance(machine.notify("Aglow ✓", "a test"), bool)

    def test_the_starters(self):
        r = subprocess.run([str(HERE / "bin/aglow.cmd"), "help"], capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertIn("aglow setup", r.stdout, r.stderr)

    def test_the_short_name_of_a_private_folder(self):
        import ctypes
        folder, name = self.root / "a folder with a long name/06_Private", ctypes.create_unicode_buffer(500)
        folder.mkdir(parents=True)
        (folder / "diary.md").touch()
        ctypes.windll.kernel32.GetShortPathNameW(str(folder), name, 500)
        with mock.patch.object(qwen, "PRIVATE", [folder]):
            for text in (name.value, str(folder).upper(), str(folder).replace("\\", "/"), "\\\\?\\" + str(folder), str(folder / "../06_PRIVATE.")):
                self.assertTrue(qwen.is_private(Path(text) / "diary.md"), text)
        r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(HERE)!r}); import place; print(place.HOME)"], capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, "USERPROFILE": str(Path(name.value).parent)})
        self.assertEqual(r.stdout.strip(), str(folder.parent), r.stderr)

    def test_a_short_name_of_a_folder_is_the_same_folder(self):
        self.assertTrue(Path(str(self.root).upper()).resolve() == self.root)


if __name__ == "__main__":
    unittest.main()
