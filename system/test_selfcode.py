#!/usr/bin/env python3
"""The agent changes Aglow's code: only tested changes get in, and nothing he has open is touched."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import selfcode

GOOD = "import unittest\nimport thing\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        self.assertEqual(thing.double(2), 4)\n"


@unittest.skipIf(selfcode.machine.WINDOWS, "its tests need a sandbox")
class SelfCodeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.main, self.folder = root / "main", root / "copy"
        (self.main / "system").mkdir(parents=True)
        (self.main / "system/thing.py").write_text("def double(x):\n    return x + x\n", encoding="utf-8")
        (self.main / "system/test_thing.py").write_text(GOOD, encoding="utf-8")
        (self.main / "note.md").write_text("his note\n", encoding="utf-8")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@t")
        self.commit()
        # the sandbox itself is tested with the worker; here the command runs directly in the copy, in the same shell
        self.enterContext(mock.patch.object(selfcode.machine, "no_sandbox", lambda: ""))
        self.assertIn("pipefail", " ".join(selfcode.worker.sandbox_cmd("x", {"workdir": "/tmp", "read_dirs": []})))
        self.enterContext(mock.patch.object(selfcode.worker, "sandbox_cmd", side_effect=lambda cmd, job: ["bash", "-o", "pipefail", "-c", f"cd '{job['workdir']}' && {cmd}"]))
        self.copy = selfcode.Copy.open("Make it faster!", self.main, self.folder)

    def test_never_without_a_sandbox(self):
        with mock.patch.object(selfcode.machine, "no_sandbox", lambda: "no sandbox here"), self.assertRaisesRegex(selfcode.Refused, "no sandbox here"):
            selfcode.Copy.open("x", self.main, self.folder.with_name("other"))

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.main), *a], check=True, capture_output=True, text=True, encoding="utf-8").stdout

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def write(self, text, name="thing.py"):
        (self.folder / "system" / name).write_text(text, encoding="utf-8")

    def test_tested_change_gets_in(self):
        self.write("def double(x):\n    return 2 * x\n")
        self.assertIn("all 1 tests passed", self.copy.check())
        self.assertIn("merged", self.copy.merge())
        self.assertIn("2 * x", (self.main / "system/thing.py").read_text(encoding="utf-8"))
        self.assertFalse(self.folder.exists())
        self.assertNotIn("agent/", self.git("branch"))

    def test_files_cannot_disturb_each_other(self):
        self.write("import unittest\nimport thing\nthing.double = None\n\n\nclass A(unittest.TestCase):\n    def test_a(self):\n        pass\n", "test_a.py")
        self.assertIn("all 2 tests passed", self.copy.check())

    def test_what_tests_leave_behind_never_gets_in(self):
        self.write("import unittest\nfrom pathlib import Path\n\n\nclass H(unittest.TestCase):\n    def test_h(self):\n        (Path.home() / 'litter').write_text('x')\n", "test_h.py")
        self.assertIn("all 2 tests passed", self.copy.check())                            # the home folder of a test is thrown away
        self.assertFalse((self.folder / "litter").exists())
        self.write("import unittest\nfrom pathlib import Path\n\n\nclass H(unittest.TestCase):\n    def test_h(self):\n        Path('litter').write_text('x')\n", "test_h.py")
        self.assertIn("system/litter", self.copy.check())
        with self.assertRaisesRegex(selfcode.Refused, "check first"):
            self.copy.merge()

    def test_says_what_it_could_not_test(self):
        self.write("import unittest\n\n\ndef setUpModule():\n    raise unittest.SkipTest('runs outside the worker sandbox')\n\n\nclass S(unittest.TestCase):\n    def test_s(self):\n        pass\n", "test_s.py")
        said = self.copy.check()
        self.assertTrue(said.startswith("1 tests passed"), said)          # not "all"
        self.assertRegex(said, r"NOT tested.*: test_s\. After the merge")
        self.assertIn("unittest test_s", self.copy.merge())

    def test_untested_or_failing_stays_out(self):
        self.write("def double(x):\n    return 2 * x\n")
        with self.assertRaisesRegex(selfcode.Refused, "check first"):
            self.copy.merge()
        self.write("def double(x):\n    return 3 * x\n")
        self.assertIn("FAILED", self.copy.check())
        with self.assertRaisesRegex(selfcode.Refused, "check first"):
            self.copy.merge()
        self.write("def double(x):\n    return 2 * x\n")
        self.copy.check()
        self.write("def double(x):\n    return 5 * x\n")                 # changed again after the tests
        with self.assertRaisesRegex(selfcode.Refused, "check first"):
            self.copy.merge()
        self.assertIn("x + x", (self.main / "system/thing.py").read_text(encoding="utf-8"))

    def test_his_open_changes_are_safe(self):
        self.write("def double(x):\n    return 2 * x\n")
        self.copy.check()
        (self.main / "note.md").write_text("his note, longer\n", encoding="utf-8")          # another file: fine
        (self.main / "system/thing.py").write_text("def double(x):\n    return x + x  # his\n", encoding="utf-8")
        with self.assertRaisesRegex(selfcode.Refused, "system/thing.py"):
            self.copy.merge()
        self.assertIn("# his", (self.main / "system/thing.py").read_text(encoding="utf-8"))
        self.git("checkout", "system/thing.py")
        self.copy.merge()
        self.assertEqual((self.main / "note.md").read_text(encoding="utf-8"), "his note, longer\n")

    def test_clash_with_new_commits(self):
        self.write("def double(x):\n    return 2 * x\n")
        self.copy.check()
        (self.main / "system/thing.py").write_text("def double(x):\n    return x * 2.0\n", encoding="utf-8")
        self.commit()
        with self.assertRaisesRegex(selfcode.Refused, "same lines"):
            self.copy.merge()
        self.assertIn("2.0", (self.main / "system/thing.py").read_text(encoding="utf-8"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_drop_keeps_a_way_back(self):
        self.write("new = 1\n", "new.py")
        self.copy.drop()
        self.assertFalse(self.folder.exists())
        self.assertFalse((self.main / "system/new.py").exists())
        ref = self.git("for-each-ref", "--format=%(refname)", "refs/aglow/dropped").strip()
        self.assertIn("new = 1", self.git("show", f"{ref}:system/new.py"))

    def test_goes_on_with_an_open_copy_but_never_with_a_strange_folder(self):
        self.write("half = 1\n", "half.py")
        again = selfcode.Copy.open("something else", self.main, self.folder)
        self.assertEqual(again.branch, self.copy.branch)
        self.assertTrue((self.folder / "system/half.py").exists())
        strange = self.folder.parent / "strange"
        strange.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "other", str(strange)], check=True)
        subprocess.run(["git", "-C", str(strange), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        with self.assertRaisesRegex(selfcode.Refused, "not mine"):
            selfcode.Copy.open("x", self.main, strange)


if __name__ == "__main__":
    unittest.main()
