#!/usr/bin/env python3
"""Tests for the chat assistant's checks (task T5).

Everything runs in temp folders; no real user files, no network, no model server.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import assistant


class FakeCtx:
    """Minimal context for Assistant: .cfg, .conf, .save_conf(), .reload_all()."""

    def __init__(self, tmp):
        self.cfg = {"paths": {"vault": tmp}}
        self.conf = {"shortcuts": [{"key": "n", "label": "N", "cmd": "xdg-open x"}], "schedule": []}

    def save_conf(self):
        pass

    def reload_all(self):
        pass


class SearchAppsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write_desktop(self, name, text):
        f = self.tmp / name
        f.write_text(text, encoding="utf-8")
        return f

    def test_finds_app_and_cleans_command(self):
        self.write_desktop("Telegram.desktop", "Name=Telegram\nExec=Telegram -- %u\n")
        out = assistant.search_apps("tele", dirs=[self.tmp])
        self.assertIn("Telegram → Telegram", out)
        self.assertNotIn("%u", out)
        self.assertNotIn("--", out)

    def test_nodisplay_is_skipped(self):
        self.write_desktop("Hidden.desktop", "Name=HiddenApp\nExec=hidden\nNoDisplay=true\n")
        out = assistant.search_apps("hidden", dirs=[self.tmp])
        self.assertIn("no installed app matches", out)
        self.assertNotIn("HiddenApp", out)

    def test_no_match_gives_message(self):
        self.write_desktop("Telegram.desktop", "Name=Telegram\nExec=Telegram -- %u\n")
        out = assistant.search_apps("zzzz", dirs=[self.tmp])
        self.assertIn("no installed app matches", out)

    def test_match_by_file_stem(self):
        self.write_desktop("kicad.desktop", "Name=EDA Tool\nExec=kicad\n")
        out = assistant.search_apps("kicad", dirs=[self.tmp])
        self.assertIn("EDA Tool → kicad", out)

    def test_default_dirs_used_when_dirs_is_none(self):
        # Without dirs, the real system folders are used; just make sure it does not crash.
        out = assistant.search_apps("zzzz-no-such-app-xyz")
        self.assertIn("no installed app matches", out)


class CommandProblemTests(unittest.TestCase):
    def test_empty_command(self):
        msg = assistant.command_problem("")
        self.assertIsInstance(msg, str)
        self.assertTrue(msg)

    def test_unbalanced_quotes(self):
        msg = assistant.command_problem("'unbalanced")
        self.assertIsInstance(msg, str)
        self.assertIn("quote", msg)

    def test_missing_program_mentions_case_sensitivity(self):
        msg = assistant.command_problem("definitely-not-a-program-xyz")
        self.assertIsInstance(msg, str)
        self.assertIn("case-sensitive", msg)

    def test_installed_program_is_fine(self):
        with mock.patch.object(assistant.shutil, "which", return_value="/usr/bin/thing"):
            self.assertIsNone(assistant.command_problem("thing --flag"))

    def test_sh_is_allowed(self):
        self.assertIsNone(assistant.command_problem("sh -c true"))


class PrecheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.a = assistant.Assistant(FakeCtx(self.tmp))

    def test_add_shortcut_key_must_be_one_char(self):
        msg = self.a._precheck("add_shortcut", {"key": "ab", "label": "X", "cmd": "sh -c true"})
        self.assertIsInstance(msg, str)
        self.assertIn("one character", msg)

    def test_add_shortcut_used_key(self):
        msg = self.a._precheck("add_shortcut", {"key": "n", "label": "X", "cmd": "sh -c true"})
        self.assertIsInstance(msg, str)
        self.assertIn("already used", msg)

    def test_add_shortcut_free_key_valid_command(self):
        with mock.patch.object(assistant.shutil, "which", return_value="/usr/bin/xdg-open"):
            self.assertIsNone(
                self.a._precheck("add_shortcut", {"key": "k", "label": "KiCad", "cmd": "kicad"}))

    def test_add_schedule_block_valid(self):
        self.assertIsNone(self.a._precheck(
            "add_schedule_block", {"start": "7:30", "end": "8:00", "label": "x"}))

    def test_add_schedule_block_bad_time(self):
        msg = self.a._precheck(
            "add_schedule_block", {"start": "noon", "end": "8:00", "label": "x"})
        self.assertIsInstance(msg, str)
        self.assertIn("HH:MM", msg)

    def test_start_worker_missing_folder(self):
        msg = self.a._precheck("start_worker",
                               {"task": "t", "workdir": str(self.tmp / "nope")})
        self.assertIsInstance(msg, str)
        self.assertIn("does not exist", msg)

    def test_start_worker_existing_folder(self):
        self.assertIsNone(self.a._precheck(
            "start_worker", {"task": "t", "workdir": str(self.tmp)}))


class DescribeTests(unittest.TestCase):
    def test_describe_add_shortcut(self):
        d = assistant.Assistant.describe(
            "add_shortcut", {"key": "k", "label": "KiCad", "cmd": "kicad"})
        self.assertIn("[k]", d)
        self.assertIn("KiCad", d)
        self.assertIn("kicad", d)

    def test_describe_night_add(self):
        d = assistant.Assistant.describe("night_add", {"line": "ask :: hi"})
        self.assertIn("ask :: hi", d)

    def test_describe_unknown_does_not_crash(self):
        d = assistant.Assistant.describe("frobnicate", {"x": 1})
        self.assertIsInstance(d, str)


class NeedsOkTests(unittest.TestCase):
    def test_all_changing_tools_need_ok(self):
        for name in ("add_shortcut", "delete_shortcut", "add_schedule_block",
                     "delete_schedule_block", "start_worker", "stop_worker",
                     "night_add", "night_start"):
            self.assertIn(name, assistant.NEEDS_OK)

    def test_readonly_tools_do_not_need_ok(self):
        self.assertNotIn("get_today", assistant.NEEDS_OK)
        self.assertNotIn("search_apps", assistant.NEEDS_OK)


class RunToolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.ctx = FakeCtx(self.tmp)
        self.a = assistant.Assistant(self.ctx)

    def test_run_add_shortcut_used_key(self):
        before = len(self.ctx.conf["shortcuts"])
        result = self.a._run("add_shortcut", {"key": "n", "label": "Dup", "cmd": "xdg-open x"})
        self.assertIsInstance(result, str)
        self.assertIn("already used", result)
        self.assertEqual(len(self.ctx.conf["shortcuts"]), before)

    def test_run_add_shortcut_free_key(self):
        result = self.a._run("add_shortcut", {"key": "k", "label": "KiCad", "cmd": "kicad"})
        self.assertEqual(result, "added [k]")
        self.assertIn({"key": "k", "label": "KiCad", "cmd": "kicad"}, self.ctx.conf["shortcuts"])

    def test_run_add_schedule_block_sorts(self):
        self.ctx.conf["schedule"].append({"start": "09:00", "end": "10:00", "label": "later", "source": ""})
        result = self.a._run("add_schedule_block", {"start": "7:30", "end": "8:00", "label": "early"})
        self.assertEqual(result, "added")
        self.assertEqual(self.ctx.conf["schedule"][0]["label"], "early")


if __name__ == "__main__":
    unittest.main()

class AgentTests(unittest.TestCase):
    """Coding mode, path safety, undo, context trimming and the search cap."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name).resolve() / "proj"
        self.wd.mkdir()
        (self.wd / "a.py").write_text("x = 1\ny = 2\n")
        self.a = assistant.Assistant(FakeCtx(Path(self.tmp.name)))
        self.a.set_workdir(self.wd)

    def tearDown(self):
        self.tmp.cleanup()

    def test_write_outside_workdir_refused(self):
        with self.assertRaises(assistant.Refused):
            self.a.resolve(str(self.wd.parent / "evil.py"), write=True)
        with self.assertRaises(assistant.Refused):
            self.a.resolve("../evil.py", write=True)

    def test_private_never_readable(self):
        with mock.patch.object(assistant.qwen, "PRIVATE", [self.wd]):
            with self.assertRaises(assistant.Refused):
                self.a.resolve("a.py")

    def test_no_writes_without_coding_mode(self):
        self.a.set_workdir(None)
        self.assertIn("work folder", self.a._precheck("write_file", {"path": "/tmp/x.py", "content": ""}))

    def test_git_dir_protected(self):
        with self.assertRaises(assistant.Refused):
            self.a.resolve(".git/config", write=True)

    def test_edit_needs_unique_match(self):
        self.assertIn("0 times", self.a._precheck("edit_file", {"path": "a.py", "old": "zzz", "new": "q"}))
        self.assertIsNone(self.a._precheck("edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 3"}))

    def test_edit_diff_and_undo(self):
        detail = self.a.detail("edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 3"})
        self.assertIn("-x = 1", detail)
        self.assertIn("+x = 3", detail)
        self.a._run("edit_file", {"path": "a.py", "old": "x = 1", "new": "x = 3"})
        self.a._run("write_file", {"path": "new.py", "content": "print(1)\n"})
        self.assertEqual([p.name for p in self.a.changed], ["a.py", "new.py"])
        self.a.undo_last()
        self.assertFalse((self.wd / "new.py").exists())
        self.a.undo_last()
        self.assertEqual((self.wd / "a.py").read_text(), "x = 1\ny = 2\n")

    def test_auto_approve_only_code_tools(self):
        self.a.auto = True
        self.assertTrue({"write_file", "edit_file", "run_command"} <= assistant.AUTO_OK)
        self.assertNotIn("add_shortcut", assistant.AUTO_OK)

    def test_parse_day(self):
        from datetime import date
        d = date(2026, 12, 25)
        self.assertEqual(assistant.parse_day("tomorrow", d), date(2026, 12, 26))
        self.assertEqual(assistant.parse_day("", d), d)
        self.assertEqual(assistant.parse_day("2027-01-12", d), date(2027, 1, 12))

    def test_context_shortens_old_tool_output(self):
        self.a.ask("hi")
        for i in range(30):
            self.a.messages.append({"role": "tool", "tool_call_id": str(i), "content": "x" * 6000})
        self.a.messages.append({"role": "user", "content": "last"})
        msgs = self.a.context()
        self.assertLessEqual(sum(len(m.get("content") or "") for m in msgs), assistant.CONTEXT_BUDGET + 10000)
        self.assertEqual(msgs[-1]["content"], "last")
        self.assertIn("CODING MODE", msgs[0]["content"])

    def test_search_cap_and_forced_answer(self):
        self.a.set_workdir(None)
        call = {"function": {"name": "search_notes", "arguments": '{"query": "q"}'}, "id": "1"}
        replies = iter([{"content": "", "tool_calls": [call]}] * 7 + [{"content": "final", "tool_calls": []}])
        seen_tools = []

        def fake_llm(emit=None, tools=True):
            seen_tools.append(tools)
            return next(replies)
        with mock.patch.object(self.a, "_llm", side_effect=fake_llm), \
                mock.patch.object(assistant.qwen, "start"), \
                mock.patch.object(assistant, "search_notes", return_value="hit"):
            self.a.ask("q")
            events = self.a.advance(max_rounds=8)
        self.assertEqual(seen_tools[-1], False)  # last round has no tools: it must answer
        self.assertTrue(any(e[0] == "tool" and str(e[3]).startswith("rejected") for e in events))
        self.assertEqual(events[-1], ("say", "final"))


class MemorySessionCheckpointTests(unittest.TestCase):
    def setUp(self):
        import os
        import subprocess
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name).resolve()
        self.vault, self.chats, self.wd = root / "vault", root / "chats", root / "proj"
        self.vault.mkdir()
        self.wd.mkdir()
        self.env = mock.patch.dict(os.environ, {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                                                "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
        self.env.start()
        subprocess.run(["git", "init", "-q", str(self.wd)], check=True)
        (self.wd / "a.py").write_text("v1\n")
        subprocess.run(["git", "-C", str(self.wd), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.wd), "commit", "-qm", "init"], check=True)
        self.a = assistant.Assistant(FakeCtx(self.vault))
        self.a.set_workdir(self.wd)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_remember_dedupe_and_forget(self):
        self.assertEqual(self.a.remember("My simulator is Icarus"), "remembered")
        self.assertEqual(self.a.remember("My simulator  is Icarus"), "already remembered")
        self.assertIn("- My simulator is Icarus", self.a.system_prompt())
        self.assertIn("1 line", self.a.forget("icarus"))
        self.assertNotIn("Icarus", self.a.system_prompt())

    def test_secrets_never_remembered(self):
        self.assertIn("never", self.a._precheck("remember", {"fact": "my API key is abc"}))

    def test_session_save_and_load(self):
        self.a.ask("hello there")
        self.a.messages.append({"role": "assistant", "content": "hi"})
        self.a.plan = [["step one", True]]
        self.a.save(self.chats)
        b = assistant.Assistant(FakeCtx(self.vault))
        b.load(self.a.session_id, self.chats)
        self.assertEqual(b.messages[1:], self.a.messages[1:])
        self.assertEqual(b.plan, [["step one", True]])
        self.assertEqual(b.workdir, self.wd)
        self.assertEqual(assistant.list_sessions(folder=self.chats)[0][1], "hello there")

    def test_plan_tool(self):
        out = self.a._run("plan", {"steps": ["read", "fix", "test"], "done": [1]})
        self.assertEqual(self.a.plan, [["read", True], ["fix", False], ["test", False]])
        self.assertIn("[x] read", out)

    def test_checkpoint_and_rewind(self):
        import subprocess
        self.a.ask("change things")
        self.a._run("edit_file", {"path": "a.py", "old": "v1", "new": "v2"})   # makes checkpoint #1 first
        self.a._run("write_file", {"path": "new.py", "content": "x\n"})
        self.assertEqual(len(self.a.checkpoints), 1)  # only one per turn
        status = subprocess.run(["git", "-C", str(self.wd), "status", "--porcelain"],
                                capture_output=True, text=True).stdout
        self.assertIn("a.py", status)  # his index/branch untouched: change still unstaged
        self.a.rewind()
        self.assertEqual((self.wd / "a.py").read_text(), "v1\n")
        self.assertFalse((self.wd / "new.py").exists())
        self.assertEqual(len(self.a.checkpoints), 2)  # 'before rewind' saved: rewind can be undone
        self.a.rewind(2)
        self.assertEqual((self.wd / "a.py").read_text(), "v2\n")

    def test_commit_with_message(self):
        (self.wd / "a.py").write_text("v3\n")
        self.assertEqual(self.a.commit("Bump a"), "committed: Bump a")
        self.assertEqual(self.a.commit("again"), "nothing to commit")


class ClaudeAndMentionTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name).resolve() / "proj"
        self.wd.mkdir()
        (self.wd / "a.py").write_text("print('hi')\n")
        (self.wd / "my note.md").write_text("spaced\n")
        self.a = assistant.Assistant(FakeCtx(Path(self.tmp.name)))
        self.a.set_workdir(self.wd)

    def tearDown(self):
        self.tmp.cleanup()

    def test_mentions_attach_files(self):
        out = self.a.expand_mentions('look at @a.py and @"my note.md" and @missing.py, mail me@x.com')
        self.assertIn('<file path="a.py">', out)
        self.assertIn("print('hi')", out)
        self.assertIn('<file path="my note.md">', out)
        self.assertNotIn("missing.py\">", out)
        self.assertEqual(out.count("<file "), 2)  # the email address is not a mention

    def test_private_mention_not_attached(self):
        with mock.patch.object(assistant.qwen, "PRIVATE", [self.wd / "a.py"]):
            self.assertNotIn("<file", self.a.expand_mentions("@a.py"))

    def test_models_cycle_and_think(self):
        with mock.patch.object(assistant.claude, "available", return_value=True):
            self.a.set_model("smart")
            self.assertTrue(self.a.think)
            self.a.set_model()
            self.assertEqual(self.a.model, "claude")
            self.a.set_model()
            self.assertEqual((self.a.model, self.a.think), ("fast", False))
        with self.assertRaises(assistant.Refused):
            self.a.set_model("gpt")

    def test_ask_claude_needs_ok_never_auto(self):
        self.assertIn("ask_claude", assistant.NEEDS_OK)
        self.assertNotIn("ask_claude", assistant.AUTO_OK)

    def test_claude_mode_routes_to_claude(self):
        self.a.set_workdir(None)
        self.a.model = "claude"
        self.a.ask("hello")
        with mock.patch.object(assistant.claude, "run", return_value={"text": "hi from claude", "session": "s1",
                                                                      "cost": 0.1, "turns": 1, "error": False}) as run, \
                mock.patch.object(assistant.qwen, "start") as qstart:
            events = self.a.advance()
        self.assertEqual(events[-1], ("say", "hi from claude"))
        self.assertEqual(run.call_args[0][2], "ask")     # no work folder → read-only
        qstart.assert_not_called()                        # Qwen not needed
        self.assertEqual(self.a.claude_session, "s1")
        with mock.patch.object(assistant.claude, "run", return_value={"text": "x", "session": "s1"}) as run:
            self.a.ask("again")
            self.a.advance()
        self.assertEqual(run.call_args[0][3], "s1")       # same Claude session resumed


class ClaudeParseTests(unittest.TestCase):
    def test_parse_events(self):
        import claude
        self.assertEqual(claude.parse('{"type":"system","subtype":"init","session_id":"abc"}'), [("session", "abc")])
        self.assertEqual(claude.parse('{"type":"stream_event","event":{"type":"content_block_delta",'
                                      '"delta":{"type":"text_delta","text":"ok"}}}'), [("delta", "ok")])
        tool = claude.parse('{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Read",'
                            '"input":{"file_path":"/x"}}]}}')
        self.assertEqual(tool, [("tool", "Read", {"file_path": "/x"})])
        res = claude.parse('{"type":"result","result":"done","session_id":"abc","total_cost_usd":0.2}')
        self.assertEqual(res[0][1]["text"], "done")
        self.assertEqual(claude.parse("not json"), [])

    def test_read_only_mode_has_no_edit_tools(self):
        import claude
        cmd = claude.command("t", "/tmp", "ask")
        self.assertNotIn("Edit", cmd)
        self.assertNotIn("Write", cmd)
        self.assertIn("default", cmd)
        for folder in claude.qwen.PRIVATE:  # private folders are blocked by rule, not only by the prompt
            self.assertIn(f"Read(/{folder}/**)", cmd)
        cmd = claude.command("t", "/tmp", "edit", session="s")
        self.assertIn(f"Read(/{claude.qwen.PRIVATE[0]}/**)", cmd)
        self.assertIn("Edit", cmd)
        self.assertEqual(cmd[cmd.index("--resume") + 1], "s")
