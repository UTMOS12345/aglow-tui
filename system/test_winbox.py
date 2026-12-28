r"""Tests for winbox.py, the closed box of Windows. The attacks only run on Windows; the tables, names and the probe are checked everywhere."""

import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import machine
import winbox

HERE = Path(__file__).resolve().parent


class PartsTest(unittest.TestCase):
    def test_the_tables_have_the_size_that_windows_expects(self):
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            self.skipTest("the numbers are for 64 bit")
        for table, size in ((winbox.SidAndAttributes, 16), (winbox.SecurityCapabilities, 24), (winbox.StartupInfoEx, 112),
                            (winbox.ProcessInformation, 24), (winbox.JobLimits, 144), (winbox.JobCount, 48)):
            self.assertEqual(ctypes.sizeof(table), size, table.__name__)

    def test_names(self):
        self.assertEqual(winbox.sid_text(winbox.sid(2, 1)), "S-1-15-2-1")
        self.assertEqual(winbox.sid_text(winbox.capability("registryRead")),        # stands in the rights of every Windows registry
                         "S-1-15-3-1024-1065365936-1281604716-3511738428-1654721687-432734479-3232135806-4053264122-3456934681")

    def test_only_folders_of_programs_are_opened(self):
        home = Path.home()
        with mock.patch.dict(os.environ, {"APPDATA": str(home / "AppData/Roaming"), "LOCALAPPDATA": str(home / "AppData/Local"), "TEMP": str(home / "AppData/Local/Temp")}):
            for wide in (home, home.parent, Path(home.anchor), home / "Downloads", home / "Documents", home / "AppData", home / "AppData/Local", home / "AppData/Local/Temp"):
                self.assertTrue(winbox.too_wide(wide), wide)
                with self.assertRaises(winbox.Shut):
                    winbox.allow(wide)
            for fine in (home / "AppData/Roaming/TinyTeX", home / "AppData/Roaming/uv/python/cpython-3.13", home / "aglow-tui/.venv/Lib/site-packages"):
                self.assertFalse(winbox.too_wide(fine), fine)

    def test_which_folder_of_a_program(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(winbox, "_grant") as grant, mock.patch.object(winbox, "_knows", side_effect=lambda p, who: grant.called):
            tmp = Path(os.path.realpath(tmp))
            tex, mine = tmp / "TinyTeX/bin/windows/xelatex.exe", tmp / "Pandoc/pandoc.exe"
            with mock.patch.dict(os.environ, {"ProgramFiles": str(tmp / "Program Files")}):
                self.assertEqual(winbox.allow_program(tmp / "Program Files/ImageMagick/magick.exe"), tmp / "Program Files/ImageMagick/magick.exe")
                grant.assert_not_called()                      # everybody may read it, and a normal user can't change rights there
                for program, folder in ((tex, tmp / "TinyTeX"), (mine, tmp / "Pandoc")):
                    grant.reset_mock()
                    self.assertEqual(winbox.allow_program(program), program)
                    grant.assert_called_once_with(folder, winbox.READER, "RX")

    def test_nothing_of_the_users_environment(self):
        with mock.patch.dict(os.environ, {"SOME_API_KEY": "secret"}):
            env = winbox.environment("W", Path("programs") / "p.exe", {"X": "1"})
        self.assertNotIn("SOME_API_KEY", env)
        self.assertEqual((env["TEMP"], env["USERPROFILE"], env["X"]), ("W", "W", "1"))
        self.assertTrue(env["PATH"].startswith("programs;"))
        self.assertTrue(winbox._block({"b": "2", "A": "1"})[:].startswith("A=1\0b=2\0\0"))

    def test_the_probe_sees_an_open_box(self):
        """Without a box every try must work: a probe that notices nothing would prove nothing."""
        with tempfile.TemporaryDirectory() as tmp, socket.create_server(("127.0.0.1", 0)) as server:
            secret, work = Path(tmp) / "secret.txt", Path(tmp) / "work"
            secret.write_text("x", encoding="utf-8")
            work.mkdir()
            program = os.environ.get("ComSpec") or shutil.which("true")
            (work / "probe.py").write_text(winbox.PROBE, encoding="utf-8")
            (work / "tries.json").write_text(json.dumps([server.getsockname()[1], str(secret), str(Path.home()), program]), encoding="utf-8")
            r = subprocess.run([sys.executable, "-I", "probe.py"], cwd=work, capture_output=True, text=True, encoding="utf-8", timeout=60)
            said = json.loads(r.stdout)
            self.assertEqual((len(said), set(said.values()), (work / "inside.txt").exists()), (6, {True}, True), r.stdout + r.stderr)

    def test_a_box_that_does_not_hold_runs_nothing(self):
        for found, words in ((["read a file outside"], "read a file outside"), (None, "not tested")):
            effect = {"return_value": found} if found else {"side_effect": winbox.Shut("the box was not tested")}
            with mock.patch.dict(winbox._proved, clear=True), mock.patch.object(winbox, "tidy"), mock.patch.object(winbox, "_probe", **effect), \
                    mock.patch.object(winbox, "_run") as ran, self.assertRaisesRegex(winbox.Shut, words):
                winbox.run(["x"], ".", stdout=None, stderr=None, seconds=1)
            ran.assert_not_called()

    def test_one_proof_is_enough(self):
        with mock.patch.dict(winbox._proved, clear=True), mock.patch.object(winbox, "tidy"), mock.patch.object(winbox, "_probe", return_value=[]) as probe, \
                mock.patch.object(winbox, "_run", return_value=0):
            self.assertEqual([winbox.run(["x"], ".", stdout=None, stderr=None, seconds=1) for _ in range(3)], [0, 0, 0])
        self.assertEqual(probe.call_count, 1)

    def test_what_was_written_is_counted(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as out:
            (Path(tmp) / "a/b").mkdir(parents=True)
            (Path(tmp) / "a/b/c").write_bytes(b"x" * 1000)
            out.write(b"y" * 50)
            out.flush()
            self.assertEqual(winbox._written(tmp, (out,)), 1050)


@unittest.skipUnless(machine.WINDOWS, "the box is a part of Windows")
class BoxTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.python, _ = winbox.allow_python()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="aglow-box-test-", ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.work = self.tmp / "work"
        self.work.mkdir()

    def box(self, code, *args, seconds=30, work=None, **limits):
        """(exit code, what it said) of Python code in the box."""
        work = work or self.work
        (work / "code.py").write_text(code, encoding="utf-8")
        with tempfile.TemporaryFile() as out:
            result = winbox.run([self.python, "-I", "-S", "-B", "-X", "utf8", "code.py", *map(str, args)], work, stdout=out, stderr=out, seconds=seconds, **limits)
            self.said = os.fstat(out.fileno()).st_size
            out.seek(0)
            return result, out.read(20_000).decode("utf-8", "replace").replace("\r\n", "\n")

    def refused(self, code, *args, error="PermissionError", **limits):
        result, said = self.box(code, *args, **limits)
        self.assertEqual(result, 1, said)
        self.assertRegex(said, error)
        return said

    # ---------- what must work ----------

    def test_work_in_the_box(self):
        (self.work / "in.txt").write_text("ʻgʻ ✓", encoding="utf-8")
        result, said = self.box("import json, sys\nprint(open('in.txt', encoding='utf-8').read(), sys.argv[1:])\nopen('out.txt', 'w', encoding='utf-8').write('done ✓')\nsys.exit(7)",
                                "two words", 'a "quote"')
        self.assertEqual((result, said), (7, "ʻgʻ ✓ ['two words', 'a \"quote\"']\n"))
        self.assertEqual((self.work / "out.txt").read_text(encoding="utf-8"), "done ✓")

    def test_nothing_stays(self):
        self.box("print(1)")
        packages = Path(os.environ["LOCALAPPDATA"]) / "Packages"
        self.assertEqual([d.name for d in packages.glob(winbox.NAME + "*") if time.time() - int(d.name[len(winbox.NAME):].split(".")[0]) > 60], [])

    def test_a_program_that_is_not_there(self):
        with tempfile.TemporaryFile() as out, self.assertRaises(winbox.Shut):
            winbox.run([self.tmp / "no.exe"], self.work, stdout=out, stderr=out, seconds=5)

    # ---------- network ----------

    def test_no_network(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            port = server.getsockname()[1]
            self.refused("import socket, sys\nsocket.create_connection(('127.0.0.1', int(sys.argv[1])), timeout=4)", port, error="Error")
            self.refused("import socket, sys\nsocket.create_connection((sys.argv[1], int(sys.argv[2])), timeout=4)", socket.gethostbyname(socket.gethostname()), port, error="Error")
        self.refused("import socket\nsocket.create_connection(('1.1.1.1', 53), timeout=4)", error="Error")
        self.refused("import socket\nsocket.getaddrinfo('example.com', 80)", error="gaierror")
        self.refused("import socket\ns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)\ns.settimeout(4)\n"
                     "s.sendto(bytes.fromhex('aaaa01000001000000000000076578616d706c6503636f6d0000010001'), ('8.8.8.8', 53))\nprint(s.recv(500))", error="Error")

    # ---------- files ----------

    def test_no_file_outside(self):
        secret = self.tmp / "secret.txt"
        secret.write_text("secret", encoding="utf-8")
        for path in (secret, Path(__file__), HERE.parent / "README.md"):
            self.refused("import sys\nopen(sys.argv[1]).read()", path)
        for folder in (self.tmp, Path.home(), HERE, Path.home() / "Documents", os.environ["APPDATA"], os.environ["TEMP"]):
            if Path(folder).exists():
                self.refused("import os, sys\nprint(os.listdir(sys.argv[1]))", folder)

    def test_nothing_is_changed_outside(self):
        for folder in (self.tmp, Path.home(), self.python.parent, HERE, Path(os.environ["SystemRoot"]) / "Temp", os.environ["PUBLIC"], os.environ["ProgramData"], os.environ["ProgramFiles"]):
            self.refused("import sys\nopen(sys.argv[1] + '/aglow-box-was-here.txt', 'w')", folder)
        self.refused("import os, sys\nos.remove(sys.argv[1])", self.python.parent / "LICENSE.txt", error="Error")
        self.refused("import winreg\nwinreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\\aglow-box-was-here')")

    def test_a_short_name_gives_no_rights(self):
        """The name that LaTeX starts under: what the box may do in a folder stays the same."""
        see = "import os, sys\nprint('python.exe' in [x.lower() for x in os.listdir(sys.argv[1])])"
        with winbox.short_name(self.python.parent) as name:
            with winbox.short_name(self.python.parent) as same:                    # two notes at the same time
                self.assertEqual(name, same)
            self.assertEqual(self.box(see, name + "\\"), (0, "True\n"))
            self.refused("import sys\nopen(sys.argv[1], 'w')", name + r"\aglow-box-was-here.txt")
            self.refused("import os, sys\nos.remove(sys.argv[1])", name + r"\LICENSE.txt", error="Error")
            self.assertFalse((self.python.parent / "aglow-box-was-here.txt").exists())
            for up in (r"\..", r"\..\..", r"\Lib\..\.."):                       # not out of the folder either
                result, said = self.box("import os, sys\nprint(os.path.samefile(sys.argv[1], sys.argv[2] + chr(92)))", name + up, name)
                self.assertIn((result, said), ((0, "True\n"), (1, said)), said)
        self.refused(see, name + "\\", error="Error")                              # gone
        (self.tmp / "secret.txt").write_text("secret", encoding="utf-8")
        with winbox.short_name(self.tmp) as name:
            self.assertTrue(os.path.isfile(name + r"\secret.txt"))
            self.refused("import os, sys\nprint(os.listdir(sys.argv[1]))", name + "\\")
            self.refused("import sys\nprint(open(sys.argv[1]).read())", name + r"\secret.txt")

    def test_no_way_out_over_a_link(self):
        """A link in the work folder must not lead Aglow or the box to a file outside."""
        secret = self.tmp / "secret.txt"
        secret.write_text("secret", encoding="utf-8")
        result, said = self.box("import os, sys\nfor make in (os.link, os.symlink):\n    try:\n        make(sys.argv[1], make.__name__)\n        print('made', make.__name__)\n"
                                "    except OSError as e:\n        print('no')\n", secret)
        self.assertEqual((result, said), (0, "no\nno\n"))

    def test_one_box_does_not_see_another(self):
        other = self.tmp / "other"
        other.mkdir()
        self.assertEqual(self.box("open('mine.txt', 'w').write('x')", work=other)[0], 0)
        self.refused("import sys\nopen(sys.argv[1]).read()", other / "mine.txt")

    def test_no_names_and_keys_from_outside(self):
        with mock.patch.dict(os.environ, {"SOME_API_KEY": "secret"}):
            _, said = self.box("import os\nprint(dict(os.environ))")
        self.assertNotIn("SOME_API_KEY", said)
        self.assertNotIn(f"'{os.environ['USERPROFILE']}'".replace("\\", "\\\\"), said)

    # ---------- programs ----------

    def test_no_other_program(self):
        self.refused("import os, subprocess\nsubprocess.run([os.environ['ComSpec'], '/c', 'exit'], check=True)", error="Error")
        self.assertNotEqual(self.box("import os, sys\nsys.exit(os.system('exit 0'))")[0], 0)

    def test_programs_when_they_are_allowed_stay_inside(self):
        """LaTeX starts a second program for the PDF. That one is in the same box."""
        secret = self.tmp / "secret.txt"
        secret.write_text("secret", encoding="utf-8")
        code = "import os, subprocess, sys\nr = subprocess.run([os.environ['ComSpec'], '/c', *sys.argv[1:]], capture_output=True, text=True)\nprint(r.returncode, r.stdout.strip())"
        self.assertEqual(self.box(code, "echo", "hello", processes=8), (0, "0 hello\n"))
        self.assertNotIn("secret", self.box(code, "type", secret, processes=8)[1])
        self.assertLessEqual(self.box("import os, subprocess, sys\nn = 0\ntry:\n    while n < 40:\n        subprocess.Popen([sys.executable, '-I', '-S', '-c', 'import time; time.sleep(20)'])\n        n += 1\n"
                                      "except OSError:\n    pass\nprint(n)", processes=5)[1], "4\n")

    def test_no_look_into_other_programs(self):
        self.refused("import ctypes, sys\nk = ctypes.WinDLL('kernel32', use_last_error=True)\n"
                     "for right in (0x10, 0x1, 0x40):\n    if k.OpenProcess(right, False, int(sys.argv[1])):\n        print('opened', right)\n        sys.exit(0)\nraise PermissionError", os.getpid())

    # ---------- limits ----------

    def test_memory(self):
        self.refused("x = bytearray(900_000_000)", error="MemoryError", memory=300)

    def test_time(self):
        t = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.box("import time\ntime.sleep(60)", seconds=2)
        self.assertLess(time.monotonic() - t, 20)
        self.assertNotEqual(self.box("while True: pass", cpu=1, seconds=30)[0], 0)

    def test_too_much(self):
        self.assertEqual(self.box("while True: print('x' * 1000)", disk=2_000_000)[0], winbox.TOO_MUCH)
        self.assertLess(self.said, 500_000_000)
        self.assertEqual(self.box("f = open('big', 'w')\nwhile True: f.write('x' * 1000)", disk=2_000_000)[0], winbox.TOO_MUCH)

    def test_it_ends_with_aglow(self):
        """Aglow is killed: nothing goes on in the box."""
        go = self.tmp / "go.py"
        go.write_text(f"import sys\nsys.path.insert(0, {str(HERE)!r})\nimport tempfile, winbox\nout = tempfile.TemporaryFile()\n"
                      f"winbox.run([{str(self.python)!r}, '-I', '-S', '-c', 'import os, time; open(\"pid\", \"w\").write(str(os.getpid())); time.sleep(100)'], {str(self.work)!r}, stdout=out, stderr=out, seconds=90)",
                      encoding="utf-8")
        p = subprocess.Popen([sys.executable, "-I", str(go)])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        end = time.monotonic() + 60
        while not ((self.work / "pid").is_file() and (self.work / "pid").read_text(encoding="utf-8")) and time.monotonic() < end:
            time.sleep(0.05)
        pid = int((self.work / "pid").read_text(encoding="utf-8"))
        self.assertTrue(machine.alive(pid))
        p.kill()
        while machine.alive(pid) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertFalse(machine.alive(pid))


if __name__ == "__main__":
    unittest.main()
