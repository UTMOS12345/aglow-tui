"""Unit tests for worker.py sandbox rules — standard library unittest only.

Task T1 from docs/night-plan.md. Every test works inside a TemporaryDirectory;
the real qwen.PRIVATE list is patched so no real user folder is ever touched.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import worker


class SandboxTestBase(unittest.TestCase):
    """A fake job with two folders inside a temp root: work (writable) and ref (readable)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.root = root
        self.work = root / "work"
        self.ref = root / "ref"
        self.work.mkdir()
        self.ref.mkdir()
        self.job = {"workdir": str(self.work), "read_dirs": [str(self.ref)], "allow_run": False}

    def tearDown(self):
        self._tmp.cleanup()


# ---------- resolve() ----------

class TestResolve(SandboxTestBase):

    def test_relative_path_resolves_inside_workdir(self):
        p = worker.resolve("a.txt", self.job)
        self.assertEqual(p, self.work / "a.txt")

    def test_absolute_path_inside_workdir_allowed_for_read(self):
        p = worker.resolve(str(self.work / "sub" / "x.txt"), self.job)
        self.assertEqual(p, self.work / "sub" / "x.txt")

    def test_absolute_path_inside_workdir_allowed_for_write(self):
        p = worker.resolve(str(self.work / "sub" / "x.txt"), self.job, write=True)
        self.assertEqual(p, self.work / "sub" / "x.txt")

    def test_read_dir_allowed_for_reading(self):
        p = worker.resolve(str(self.ref / "notes.md"), self.job)
        self.assertEqual(p, self.ref / "notes.md")

    def test_read_dir_refused_for_writing(self):
        with self.assertRaises(worker.Refused):
            worker.resolve(str(self.ref / "notes.md"), self.job, write=True)

    def test_parent_escape_refused(self):
        with self.assertRaises(worker.Refused):
            worker.resolve("../outside.txt", self.job)

    def test_symlink_pointing_outside_refused(self):
        # The link itself lives in workdir, but resolve() follows it outside → Refused.
        link = self.work / "escape"
        link.symlink_to(self.root)
        with self.assertRaises(worker.Refused):
            worker.resolve(str(link), self.job)

    def test_private_folder_refused_even_inside_workdir(self):
        # Privacy wins over the work folder: a private dir mounted inside workdir is off limits.
        private = self.root / "private"
        private.mkdir()
        inside = self.work / "private"
        inside.symlink_to(private)
        secret = private / "diary.md"
        secret.write_text("secret", encoding="utf-8")
        with mock.patch.object(worker.qwen, "PRIVATE", [str(private)]):
            with self.assertRaises(worker.Refused):
                worker.resolve(str(inside / "diary.md"), self.job)


# ---------- tool_call() ----------

class TestToolCall(SandboxTestBase):

    def test_list_dir_hides_dot_git_and_marks_folders(self):
        (self.work / ".git").mkdir()
        (self.work / "sub").mkdir()
        (self.work / "a.txt").write_text("hi", encoding="utf-8")
        out = worker.tool_call("list_dir", {"path": "."}, self.job)
        self.assertNotIn(".git", out)
        self.assertIn("sub/", out)
        self.assertIn("a.txt", out)
        self.assertFalse(any(line.rstrip().endswith("/") and line.rstrip().startswith("a.txt")
                             for line in out.splitlines()))

    def test_read_file_numbers_lines_with_offset_and_limit(self):
        f = self.work / "ten.txt"
        f.write_text("\n".join(f"line {i}" for i in range(1, 11)), encoding="utf-8")
        out = worker.tool_call("read_file", {"path": "ten.txt", "offset": 3, "limit": 2}, self.job)
        self.assertIn("    3 line 3", out)
        self.assertIn("    4 line 4", out)
        self.assertNotIn("line 2", out)
        self.assertNotIn("line 5", out)

    def test_write_file_creates_missing_parent_folders(self):
        out = worker.tool_call("write_file", {"path": "deep/a/b/c.txt", "content": "hello"}, self.job)
        self.assertIn("wrote", out)
        self.assertEqual((self.work / "deep" / "a" / "b" / "c.txt").read_text(encoding="utf-8"), "hello")

    def test_edit_file_refused_when_old_missing(self):
        f = self.work / "e.txt"
        f.write_text("alpha beta", encoding="utf-8")
        with self.assertRaises(worker.Refused):
            worker.tool_call("edit_file", {"path": "e.txt", "old": "gamma", "new": "x"}, self.job)
        self.assertEqual(f.read_text(encoding="utf-8"), "alpha beta")

    def test_edit_file_refused_when_old_ambiguous(self):
        f = self.work / "e.txt"
        f.write_text("aa bb aa", encoding="utf-8")
        with self.assertRaises(worker.Refused):
            worker.tool_call("edit_file", {"path": "e.txt", "old": "aa", "new": "x"}, self.job)
        self.assertEqual(f.read_text(encoding="utf-8"), "aa bb aa")

    def test_edit_file_works_when_old_unique(self):
        f = self.work / "e.txt"
        f.write_text("aa bb aa", encoding="utf-8")
        out = worker.tool_call("edit_file", {"path": "e.txt", "old": "bb", "new": "cc"}, self.job)
        self.assertIn("edited", out)
        self.assertEqual(f.read_text(encoding="utf-8"), "aa cc aa")

    def test_run_refused_when_allow_run_false(self):
        with self.assertRaises(worker.Refused):
            worker.tool_call("run", {"command": "echo hi"}, self.job)

    def test_unknown_tool_refused(self):
        with self.assertRaises(worker.Refused):
            worker.tool_call("delete_everything", {}, self.job)


# ---------- sandbox_cmd() ----------

@unittest.skipIf(worker.machine.WINDOWS, "Windows has no sandbox for it")
class TestSandboxCmd(SandboxTestBase):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(worker.machine, "no_sandbox", lambda: ""))        # only the words are looked at

    def test_contains_unshare_net(self):
        args = worker.sandbox_cmd("echo hi", self.job)
        self.assertIn("--unshare-net", args)

    def test_workdir_mounted_read_write(self):
        args = worker.sandbox_cmd("echo hi", self.job)
        i = args.index("--bind")
        self.assertEqual(args[i + 1], self.job["workdir"])
        self.assertEqual(args[i + 2], self.job["workdir"])

    def test_home_never_read_write_mounted(self):
        args = worker.sandbox_cmd("echo hi", self.job)
        home = str(Path.home())
        for i, a in enumerate(args):
            if a == "--bind":
                self.assertNotEqual(args[i + 1], home)


    def test_without_a_sandbox_no_command_ever_runs(self):
        with mock.patch.object(worker.machine, "no_sandbox", lambda: "no sandbox here"), mock.patch.object(worker.subprocess, "run", lambda *a, **k: self.fail("it ran")):
            with self.assertRaisesRegex(worker.Refused, "no sandbox here"):
                worker.tool_call("run", {"command": "echo hi"}, {**self.job, "allow_run": True})
            with self.assertRaisesRegex(ValueError, "without running commands"):
                worker.new_job("task", self.job["workdir"], allow_run=True)

    @unittest.skipIf(os.environ.get("AGLOW_SANDBOX") or not shutil.which("bwrap"), "needs its own sandbox")
    def test_a_failure_before_a_pipe_is_a_failure(self):
        """Workers write `python3 -m unittest | tail`: the exit code must be the one of the tests, not of tail."""
        job = {**self.job, "allow_run": True}
        self.assertTrue(worker.tool_call("run", {"command": "false | tail -5"}, job).startswith("exit code 1"))
        self.assertTrue(worker.tool_call("run", {"command": "echo hi | tail -5"}, job).startswith("exit code 0"))


# ---------- agent_loop(): changes must be verified before finish ----------

class TestVerifiedBeforeFinish(SandboxTestBase):

    def test_finish_is_held_while_the_piped_tests_fail(self):
        def step(name, **args):
            return {"content": "", "cut": False, "tool_calls": [
                {"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
        left = [step("write_file", path="a.py", content="x"), step("run", command="python3 -m unittest | tail"),
                step("finish", report="too early"), step("run", command="python3 -m unittest | tail"),
                step("finish", report="now it works")]
        codes = [1, 0]

        def shell(cmd, **kw):       # the shell answers as with pipefail: first the tests fail, then they pass
            self.assertIn("pipefail", cmd)
            return subprocess.CompletedProcess(cmd, codes.pop(0), "out", "")
        (self.root / "job.json").write_text("{}", encoding="utf-8")
        stats = {"qwen_tokens": 0, "qwen_made": 0, "read_chars": 0, "changed": [], "last_run": None}
        with mock.patch.object(worker, "llm", lambda *a: left.pop(0)), mock.patch.object(worker.subprocess, "run", shell), \
                mock.patch.object(worker.machine, "no_sandbox", lambda: ""):
            report = worker.agent_loop({**self.job, "allow_run": True, "task": "t", "max_steps": 5}, self.root, stats)
        self.assertEqual(report, "now it works")


# ---------- agent_loop(): asked to stop ----------

class TestStop(SandboxTestBase):

    def stopped(self, *who):
        (self.root / "job.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(worker, "JOBS", self.root.parent):
            worker.request_stop(self.root.name, *who)
        report = worker.agent_loop({**self.job, "task": "t", "max_steps": 3}, self.root, {})
        return report, json.loads((self.root / "job.json").read_text(encoding="utf-8"))["unfinished"]

    def test_the_report_says_who_stopped_it_and_that_it_is_unfinished(self):
        self.assertEqual(self.stopped()[1], "stopped by the user")
        report, why = self.stopped("the night shift (time was up)")
        self.assertIn("Stopped by the night shift (time was up) before finishing", report)
        self.assertIn("time was up", why)


# ---------- agent_loop(): a reply that hits the token limit ----------

class TestCutOffReply(SandboxTestBase):

    def run_loop(self, *replies):
        job = {**self.job, "task": "t", "max_steps": len(replies)}
        (self.root / "job.json").write_text("{}", encoding="utf-8")
        self.calls, left = [], list(replies)

        def llm(messages, stats=None, think=True):
            self.calls.append((think, [dict(m) for m in messages]))
            return left.pop(0)
        stats = {"qwen_tokens": 0, "qwen_made": 0, "read_chars": 0, "changed": [], "last_run": None}
        with mock.patch.object(worker, "llm", llm):
            return worker.agent_loop(job, self.root, stats)

    @staticmethod
    def call(name, args):
        return {"id": "1", "type": "function", "function": {"name": name, "arguments": args}}

    def test_next_step_is_small_and_without_long_thinking(self):
        half = {"content": "", "cut": True, "tool_calls": [self.call("write_file", '{"path": "a.py", "cont')]}
        done = {"content": "", "cut": False, "tool_calls": [self.call("finish", '{"report": "ok"}')]}
        self.assertEqual(self.run_loop(half, done), "ok")
        self.assertEqual([think for think, _ in self.calls], [True, False])
        last = self.calls[1][1]
        self.assertIn("cut off", last[-1]["content"])
        self.assertFalse(any(m.get("tool_calls") for m in last))  # the half call is not kept or run
        self.assertEqual(list(self.work.iterdir()), [])

    def test_thinking_comes_back_afterwards(self):
        cut = {"content": "", "cut": True}
        talk = {"content": "hm", "cut": False}
        done = {"content": "", "cut": False, "tool_calls": [self.call("finish", '{"report": "ok"}')]}
        self.run_loop(cut, talk, done)
        self.assertEqual([think for think, _ in self.calls], [True, False, True])


if __name__ == "__main__":
    unittest.main()