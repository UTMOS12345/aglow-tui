#!/usr/bin/env python3
"""Tests for privacy and the activity log in qwen.py (task T6).

No test starts the model server or makes HTTP calls: qwen.chat is always mocked,
and STATE/ACTIVITY are patched to temp paths so the real state folder is never touched.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import qwen


class PrivacyTest(unittest.TestCase):
    """is_private: patch qwen.PRIVATE to a temp folder; never use the real PRIVATE list."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.private = self.root / "private"
        self.private.mkdir()
        patcher = mock.patch.object(qwen, "PRIVATE", [self.private])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_folder_itself_is_private(self):
        self.assertTrue(qwen.is_private(self.private))

    def test_file_inside_is_private(self):
        f = self.private / "diary.md"
        f.write_text("secret", encoding="utf-8")
        self.assertTrue(qwen.is_private(f))

    def test_nested_file_is_private(self):
        sub = self.private / "2026" / "dec"
        sub.mkdir(parents=True)
        f = sub / "note.md"
        f.write_text("secret", encoding="utf-8")
        self.assertTrue(qwen.is_private(f))

    def test_sibling_folder_with_name_prefix_is_not_private(self):
        # "private2" must not match just because its name starts with "private"
        sib = self.root / "private2"
        sib.mkdir()
        f = sib / "note.md"
        f.write_text("open", encoding="utf-8")
        self.assertFalse(qwen.is_private(sib))
        self.assertFalse(qwen.is_private(f))

    def test_path_with_dotdot_ending_inside_private_is_private(self):
        sub = self.private / "sub"
        sub.mkdir()
        p = sub / ".." / "note.md"  # resolves to private/note.md
        self.assertTrue(qwen.is_private(p))

    def test_symlink_from_outside_into_private_is_private(self):
        link = self.root / "innocent.md"
        link.symlink_to(self.private / "diary.md")
        self.assertTrue(qwen.is_private(link))

    def test_public_path_is_not_private(self):
        f = self.root / "public.md"
        f.write_text("open", encoding="utf-8")
        self.assertFalse(qwen.is_private(f))


class SummarizePrivacyTest(unittest.TestCase):
    def test_summarize_refuses_private_file_without_touching_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            private = root / "private"
            private.mkdir()
            f = private / "diary.md"
            f.write_text("secret", encoding="utf-8")
            with mock.patch.object(qwen, "PRIVATE", [private]), \
                 mock.patch.object(qwen, "chat") as chat_mock:
                # summarize raises PermissionError for private paths (see qwen.summarize)
                with self.assertRaises(PermissionError):
                    qwen.summarize([str(f)], "")
                chat_mock.assert_not_called()


class LogActivityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"
        self.activity = self.state / "activity.jsonl"
        for name, value in (("STATE", self.state), ("ACTIVITY", self.activity)):
            patcher = mock.patch.object(qwen, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def read_lines(self):
        return [json.loads(line) for line in
                self.activity.read_text(encoding="utf-8").splitlines()]

    def test_one_call_writes_one_json_line_with_all_keys(self):
        qwen.log_activity("claude", "qwen_ask", "what happened", "done", 1.234, True)
        lines = self.read_lines()
        self.assertEqual(len(lines), 1)
        e = lines[0]
        self.assertEqual(set(e), {"time", "who", "tool", "what", "result", "secs", "ok"})
        self.assertEqual(e["who"], "claude")
        self.assertEqual(e["tool"], "qwen_ask")
        self.assertEqual(e["what"], "what happened")
        self.assertEqual(e["result"], "done")
        self.assertEqual(e["secs"], 1.2)  # round(secs, 1)
        self.assertTrue(e["ok"])
        self.assertRegex(e["time"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")

    def test_what_longer_than_300_chars_is_cut_to_300(self):
        qwen.log_activity("claude", "qwen_ask", "x" * 500, "r", 0.1, True)
        e = self.read_lines()[0]
        self.assertEqual(len(e["what"]), 300)
        self.assertEqual(e["what"], "x" * 300)

    def test_two_calls_give_two_lines(self):
        qwen.log_activity("claude", "qwen_ask", "one", "", 0.1, True)
        qwen.log_activity("claude", "qwen_status", "two", "", 0.1, True)
        lines = self.read_lines()
        self.assertEqual(len(lines), 2)
        self.assertEqual([e["tool"] for e in lines], ["qwen_ask", "qwen_status"])

    def test_unwritable_activity_does_not_raise(self):
        blocker = self.root / "blocker"  # a FILE; using it as a parent folder fails
        blocker.write_text("not a folder", encoding="utf-8")
        with mock.patch.object(qwen, "ACTIVITY", blocker / "activity.jsonl"):
            qwen.log_activity("claude", "qwen_ask", "x", "", 0.1, True)  # must not raise


class DescribeCallTest(unittest.TestCase):
    def test_ask_returns_the_prompt(self):
        self.assertEqual(qwen.describe_call("qwen_ask", {"prompt": "why is the sky blue?"}),
                         "why is the sky blue?")

    def test_summarize_shows_file_names_not_full_paths_plus_instructions(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "notes.md"
            f.write_text("x", encoding="utf-8")
            out = qwen.describe_call("qwen_summarize",
                                     {"paths": [str(f)], "instructions": "deadlines"})
        self.assertIn("notes.md", out)
        self.assertNotIn(tmp, out)  # full path must not leak
        self.assertIn("deadlines", out)

    def test_worker_start_contains_workdir(self):
        out = qwen.describe_call("qwen_worker_start",
                                 {"task": "do T6", "workdir": "/home/x/Aglow-night"})
        self.assertIn("/home/x/Aglow-night", out)
        self.assertIn("do T6", out)

    def test_worker_message_contains_job_id_and_text(self):
        out = qwen.describe_call("qwen_worker_message",
                                 {"job_id": "abc123", "text": "also test empty input"})
        self.assertIn("abc123", out)
        self.assertIn("also test empty input", out)

    def test_night_add_returns_the_line(self):
        self.assertEqual(qwen.describe_call("qwen_night_add", {"line": "ask :: hi"}), "ask :: hi")

    def test_unknown_tool_does_not_crash(self):
        out = qwen.describe_call("qwen_bogus_tool", {"action": "whatever"})
        self.assertIsInstance(out, str)
        self.assertEqual(out, "whatever")
        # and with no args at all it still returns something
        self.assertIsInstance(qwen.describe_call("qwen_bogus_tool", {}), str)


class CallToolLoggingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.activity = self.root / "state" / "activity.jsonl"
        for name, value in (("STATE", self.root / "state"), ("ACTIVITY", self.activity)):
            patcher = mock.patch.object(qwen, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_failure_logs_ok_false_and_reraises(self):
        with mock.patch.object(qwen, "_call_tool", side_effect=ValueError("boom")):
            with self.assertRaises(ValueError):
                qwen.call_tool("qwen_ask", {"prompt": "hi"})
        lines = [json.loads(l) for l in self.activity.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 1)
        e = lines[0]
        self.assertEqual(e["tool"], "qwen_ask")
        self.assertFalse(e["ok"])
        self.assertIn("ERROR", e["result"])
        self.assertIn("boom", e["result"])

    def test_success_logs_ok_true(self):
        with mock.patch.object(qwen, "_call_tool", return_value="an answer\nmore"):
            out = qwen.call_tool("qwen_ask", {"prompt": "hi"})
        self.assertEqual(out, "an answer\nmore")
        lines = [json.loads(l) for l in self.activity.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0]["ok"])
        self.assertEqual(lines[0]["result"], "an answer")  # first line only


if __name__ == "__main__":
    unittest.main()
