#!/usr/bin/env python3
"""Tests for the agent: its checks, the loop, who is asked, coding mode, Claude.

Everything runs in temp folders; no real user files, no network, no model server.
"""

import json
import tempfile
import threading
import time
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import assistant
import control
import recall
from world import TODAY, World


class FakeCtx(control.FileCtx):
    """The terminal context with all its files in a temp folder."""

    def __init__(self, tmp):
        folder = Path(tmp) / ".ctx"
        folder.mkdir(exist_ok=True)
        (folder / "tui.json").write_text(json.dumps({"shortcuts": [{"key": "n", "label": "N", "cmd": "xdg-open x"}], "schedule": []}), encoding="utf-8")
        super().__init__({"paths": {"vault": Path(tmp)}}, folder / "tui.json")


def agent(tmp):
    return assistant.Assistant(FakeCtx(tmp), recall.Brain([Path(tmp)], [], max_age=0), control.Journal(Path(tmp) / ".ctx" / "journal"))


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
        with mock.patch.object(control.shutil, "which", return_value="/usr/bin/thing"):
            self.assertIsNone(assistant.command_problem("thing --flag"))

    def test_sh_is_allowed(self):
        self.assertIsNone(assistant.command_problem("sh -c true"))


class PrecheckTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.a = agent(self.tmp)

    def test_add_shortcut_key_must_be_one_char(self):
        msg = self.a._precheck("shortcut", {"action": "add", "key": "ab", "label": "X", "cmd": "sh -c true"})
        self.assertIsInstance(msg, str)
        self.assertIn("one character", msg)

    def test_add_shortcut_used_key(self):
        msg = self.a._precheck("shortcut", {"action": "add", "key": "n", "label": "X", "cmd": "sh -c true"})
        self.assertIsInstance(msg, str)
        self.assertIn("already used", msg)

    def test_add_shortcut_free_key_valid_command(self):
        with mock.patch.object(control.shutil, "which", return_value="/usr/bin/xdg-open"):
            self.assertIsNone(
                self.a._precheck("shortcut", {"action": "add", "key": "k", "label": "KiCad", "cmd": "kicad"}))

    def test_add_schedule_block_valid(self):
        self.assertIsNone(self.a._precheck(
            "schedule", {"action": "add", "start": "7:30", "end": "8:00", "label": "x"}))

    def test_add_schedule_block_bad_time(self):
        msg = self.a._precheck(
            "schedule", {"action": "add", "start": "noon", "end": "8:00", "label": "x"})
        self.assertIsInstance(msg, str)
        self.assertIn("HH:MM", msg)

    def test_start_worker_missing_folder(self):
        msg = self.a._precheck("worker",
                               {"action": "start", "task": "t", "folder": str(self.tmp / "nope")})
        self.assertIsInstance(msg, str)
        self.assertIn("does not exist", msg)

    def test_start_worker_existing_folder(self):
        self.assertIsNone(self.a._precheck(
            "worker", {"action": "start", "task": "t", "folder": str(self.tmp)}))


class DescribeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a = agent(tmp.name)

    def test_describe_add_shortcut(self):
        d = self.a.describe(
            "shortcut", {"action": "add", "key": "k", "label": "KiCad", "cmd": "kicad"})
        self.assertIn("[k]", d)
        self.assertIn("KiCad", d)
        self.assertIn("kicad", d)

    def test_describe_night_add(self):
        d = self.a.describe("night", {"action": "add", "task": "ask :: hi"})
        self.assertIn("ask :: hi", d)

    def test_describe_unknown_does_not_crash(self):
        d = self.a.describe("frobnicate", {"x": 1})
        self.assertIsInstance(d, str)


class NeedsOkTests(unittest.TestCase):
    """The old list of actions that needed his OK: the ones that can't simply be taken back still do."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a = agent(tmp.name)

    def test_all_changing_tools_need_ok(self):
        changing = [("shortcut", {"action": "add", "key": "k", "label": "x", "cmd": "true"}), ("shortcut", {"action": "remove", "key": "n"}),
                    ("schedule", {"action": "add", "label": "x", "start": "8:00", "end": "9:00", "every_day": True}), ("schedule", {"action": "remove", "label": "x"}),
                    ("worker", {"action": "start", "task": "t", "folder": "/tmp"}), ("worker", {"action": "stop", "job": "1"}),
                    ("night", {"action": "add", "task": "work ~/x run :: y"}), ("night", {"action": "start"}),
                    ("write_file", {"path": "x", "content": ""}), ("edit_file", {}), ("run_command", {"command": "ls"}), ("ask_claude", {"task": "t"})]
        for name, args in changing:
            self.assertTrue(self.a.must_ask(name, args), (name, args))
        self.a.trust = "ask"                       # the old way: every change asks
        for name, args in changing + [("schedule", {"action": "add", "label": "x", "start": "8:00", "end": "9:00"}), ("night", {"action": "add", "task": "ask :: x"}),
                                      ("capture", {"text": "x"}), ("remember", {"fact": "x"})]:
            self.assertTrue(self.a.must_ask(name, args), (name, args))

    def test_readonly_tools_do_not_need_ok(self):
        for trust in control.TRUST:
            self.a.trust = trust
            self.assertFalse(self.a.must_ask("look", {"what": "today"}))
            self.assertFalse(self.a.must_ask("search_apps", {"query": "x"}))


class RunToolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.a = agent(self.tmp)
        self.ctx = self.a.ctx

    def test_run_add_shortcut_used_key(self):
        before = len(self.ctx.conf["shortcuts"])
        result = self.a._safe_run("shortcut", {"action": "add", "key": "n", "label": "Dup", "cmd": "xdg-open x"})
        self.assertIsInstance(result, str)
        self.assertIn("already used", result)
        self.assertEqual(len(self.ctx.conf["shortcuts"]), before)

    def test_run_add_shortcut_free_key(self):
        self.enterContext(mock.patch.object(control.shutil, "which", return_value="/usr/bin/kicad"))
        result = self.a._run("shortcut", {"action": "add", "key": "k", "label": "KiCad", "cmd": "kicad"})
        self.assertIn("added [k]", result)
        self.assertIn({"key": "k", "label": "KiCad", "cmd": "kicad"}, self.ctx.conf["shortcuts"])

    def test_run_add_schedule_block_sorts(self):
        self.ctx.conf["schedule"].append({"start": "09:00", "end": "10:00", "label": "later", "source": ""})
        self.ctx.stores["conf"].write_text(json.dumps(self.ctx.conf), encoding="utf-8")
        result = self.a._run("schedule", {"action": "add", "start": "7:30", "end": "8:00", "label": "early"})
        self.assertIn("early", result)
        self.assertEqual(self.ctx.conf["schedule"][0]["label"], "later")          # his template is not touched for one day
        day = control.aglow.day_schedule(self.ctx.conf, TODAY)
        self.assertEqual([b["label"] for b in day], ["early", "later"])


class AgentTests(unittest.TestCase):
    """Coding mode, path safety, undo, context trimming and the search cap."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name).resolve() / "proj"
        self.wd.mkdir()
        (self.wd / "a.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        self.a = agent(Path(self.tmp.name))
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
        self.assertEqual((self.wd / "a.py").read_text(encoding="utf-8"), "x = 1\ny = 2\n")

    def test_auto_approve_only_code_tools(self):
        self.a.auto = True
        self.assertTrue({"write_file", "edit_file", "run_command"} <= assistant.AUTO_OK)
        self.assertFalse(self.a.must_ask("run_command", {"command": "ls"}))
        self.assertTrue(self.a.must_ask("shortcut", {"action": "add"}))
        self.assertFalse(assistant.AUTO_OK & control.NAMES.keys() if isinstance(control.NAMES, dict) else assistant.AUTO_OK & set(control.NAMES))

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
        call = {"function": {"name": "recall", "arguments": '{"query": "q%d"}'}, "id": "1"}
        call_n = lambda i: {**call, "function": {**call["function"], "arguments": call["function"]["arguments"] % i}}  # noqa: E731
        replies = iter([{"content": "", "tool_calls": [call_n(i)]} for i in range(7)] + [{"content": "final", "tool_calls": []}])
        seen_tools = []

        def fake_llm(emit=None, tools=True):
            seen_tools.append(tools)
            return next(replies)
        with mock.patch.object(self.a, "_llm", side_effect=fake_llm), \
                mock.patch.object(assistant.qwen, "start"), \
                mock.patch.object(control.Control, "_recall", return_value="hit") as search:
            self.a.ask("q")
            events = self.a.advance(max_rounds=8)
        self.assertEqual(seen_tools[-1], False)  # last round has no tools: it must answer
        self.assertTrue(any(e[0] == "tool" and str(e[3]).startswith("rejected") for e in events))
        self.assertEqual(search.call_count, assistant.SEARCHES)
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
        (self.wd / "a.py").write_text("v1\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(self.wd), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(self.wd), "commit", "-qm", "init"], check=True)
        self.a = agent(self.vault)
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
        b = agent(self.vault)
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
                                capture_output=True, text=True, encoding="utf-8").stdout
        self.assertIn("a.py", status)  # his index/branch untouched: change still unstaged
        self.a.rewind()
        self.assertEqual((self.wd / "a.py").read_text(encoding="utf-8"), "v1\n")
        self.assertFalse((self.wd / "new.py").exists())
        self.assertEqual(len(self.a.checkpoints), 2)  # 'before rewind' saved: rewind can be undone
        self.a.rewind(2)
        self.assertEqual((self.wd / "a.py").read_text(encoding="utf-8"), "v2\n")

    def test_commit_with_message(self):
        (self.wd / "a.py").write_text("v3\n", encoding="utf-8")
        self.assertEqual(self.a.commit("Bump a"), "committed: Bump a")
        self.assertEqual(self.a.commit("again"), "nothing to commit")


class ClaudeAndMentionTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.wd = Path(self.tmp.name).resolve() / "proj"
        self.wd.mkdir()
        (self.wd / "a.py").write_text("print('hi')\n", encoding="utf-8")
        (self.wd / "my note.md").write_text("spaced\n", encoding="utf-8")
        self.a = agent(Path(self.tmp.name))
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
        for trust in control.TRUST:
            self.a.trust = trust
            self.a.auto = True
            self.a.allow("ask_claude", {"task": "t"})
            self.assertTrue(self.a.must_ask("ask_claude", {"task": "t"}))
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
        self.assertEqual(run.call_args[0][2], "agent")    # it runs Aglow, as Qwen does
        rules = assistant.claude.command("t", "/tmp", "agent", mcp="{}")
        self.assertNotIn("read-only: do not", rules[rules.index("--append-system-prompt") + 1])
        self.assertNotIn("Edit", rules)                   # but files only through Aglow's tools
        qstart.assert_not_called()                        # Qwen not needed
        self.assertEqual(self.a.claude_session, "s1")
        with mock.patch.object(assistant.claude, "run", return_value={"text": "x", "session": "s1"}) as run:
            self.a.ask("again")
            self.a.advance()
        self.assertEqual(run.call_args[0][3], "s1")       # same Claude session resumed
        self.a.read_only = True                           # `aglow ask`
        with mock.patch.object(assistant.claude, "run", return_value={"text": "x", "session": "s1"}) as run:
            self.a.ask("again")
            self.a.advance()
        self.assertEqual(run.call_args[0][2], "ask")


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
            self.assertIn(f"Read(/{claude.posix(folder)}/**)", cmd)
        cmd = claude.command("t", "/tmp", "edit", session="s")
        self.assertIn(f"Read(/{claude.posix(claude.qwen.PRIVATE[0])}/**)", cmd)
        self.assertIn("Edit", cmd)
        self.assertEqual(cmd[cmd.index("--resume") + 1], "s")


def call(name, cid="1", **args):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


class LoopTests(unittest.TestCase):
    """The agent in a small second brain; the model's answers are written by the test."""

    def setUp(self):
        self.w = World(self)
        self.a = assistant.Assistant(self.w.ctx, self.w.brain, self.w.journal)
        self.enterContext(mock.patch.object(assistant.qwen, "start"))
        self.sent = []

    def turn(self, text, *replies):
        """replies: a text, or a list of tool calls"""
        replies = iter(replies)

        def llm(emit=None, tools=True):
            self.sent.append(self.a.context())
            x = next(replies)
            return {"content": x if isinstance(x, str) else "", "tool_calls": [] if isinstance(x, str) else x}
        self.enterContext(mock.patch.object(self.a, "_llm", side_effect=llm))
        if text is not None:
            self.a.ask(text)
        return self.a.advance()

    def test_question_gets_passages_at_once(self):
        live = []
        self.enterContext(mock.patch.object(self.a, "_llm", side_effect=lambda *a, **k: self.sent.append(self.a.context()) or {"content": "arctan of mu", "tool_calls": []}))
        self.a.ask("What is the angle between N and the total force?")
        self.a.advance(emit=live.append)
        said = self.sent[0][-1]["content"]
        self.assertIn("arctan of mu", said)
        self.assertRegex(said, r"^\[\w{3} \d\d \w{3} \d{4}, \d\d:\d\d")                          # the time goes with the message, not into the system prompt
        self.assertEqual(live[0][0], "found")
        self.assertNotIn("now", self.sent[0][-1])
        self.assertEqual(self.a.said(), "What is the angle between N and the total force?")

    def test_deadline_questions_get_the_days_counted(self):
        self.turn("when is the space camp deadline?", "in 2 days")
        self.assertIn("Counted now", self.sent[0][-1]["content"])
        self.assertIn("2 days left", self.sent[0][-1]["content"])

    def test_system_prompt_stays_the_same(self):
        before = self.a.system_prompt()
        self.turn("add gym at 17", [call("schedule", action="add", label="Gym", start="17", end="18")], "done")
        self.assertEqual(self.a.system_prompt(), before)
        self.assertIn("never the full solution", before)
        self.assertIn("Never bring them up", before)

    def test_small_change_runs_at_once_and_goes_back(self):
        events = self.turn("add gym at 17", [call("schedule", action="add", label="Gym", start="17", end="18")], "Gym is at 17:00.")
        self.assertEqual([e[0] for e in events], ["tool", "say"])
        self.assertIn("Gym", self.a.control.see_day({}))
        self.assertIn("taken back", self.a.take_back())
        self.assertNotIn("Gym", self.a.control.see_day({}))
        self.assertIn("I undid your change", self.a.messages[-1]["content"])

    def test_big_change_asks_and_no_means_no(self):
        steps = [call("schedule", "1", action="remove", label="Lunch"), call("capture", "2", text="lunch moved")]
        events = self.turn("remove lunch", steps)
        self.assertEqual(events[-1][0], "confirm")
        self.assertEqual(len(self.a.pending), 2)                       # what comes after the question waits too
        events, more = self.a.answer(False)
        self.assertFalse(more)
        self.assertIn("Lunch", self.a.control.see_day({}))
        self.assertIn("Don't offer it again", self.a.messages[-2]["content"])
        self.assertNotIn("lunch moved", self.w.read(f"00_Inbox/{TODAY}.md"))
        self.assertEqual([m["tool_call_id"] for m in self.a.messages if m["role"] == "tool"], ["1", "2"])

    def test_yes_runs_the_rest_too(self):
        self.turn("remove lunch", [call("schedule", "1", action="remove", label="Lunch"), call("capture", "2", text="lunch moved")])
        events, more = self.a.answer(True)
        self.assertEqual((len(events), more), (2, False))
        self.assertNotIn("Lunch", self.a.control.see_day({}))
        self.assertIn("lunch moved", self.w.read(f"00_Inbox/{TODAY}.md"))

    def test_always_is_only_for_this_kind(self):
        self.turn("remove lunch", [call("schedule", "1", action="remove", label="Lunch")])
        self.a.answer(True, always=True)
        self.assertFalse(self.a.must_ask("schedule", {"action": "remove", "label": "Main"}))
        self.assertTrue(self.a.must_ask("schedule", {"action": "add", "every_day": True}))
        self.a.allow("aglow_code", {"action": "merge"})
        self.assertTrue(self.a.must_ask("aglow_code", {"action": "merge"}))         # never for the hard ones
        self.a.reset()
        self.assertTrue(self.a.must_ask("schedule", {"action": "remove", "label": "Main"}))

    def test_a_number_answers_his_question(self):
        for reply, expected in [("Which one: 2 or 3?", True), ("1. Main\n2. Physics", True), ("Gym is at 17:00.", False), ("", False)]:
            self.a.messages = [{"role": "assistant", "content": reply}]
            self.assertEqual(self.a.expects_answer(), expected, reply)
        self.assertTrue(self.a.can_allow("schedule", {"action": "remove"}))
        self.assertFalse(self.a.can_allow("aglow_code", {"action": "merge"}))
        self.assertFalse(self.a.can_allow("ask_claude", {"task": "x"}))

    def test_looking_around_ends(self):
        events = self.turn("x", *([call("list_dir", path=str(self.w.vault), n=i)] for i in range(assistant.LOOKS + 1)), "I could not find it")
        self.assertIn("Stop here", events[assistant.LOOKS][3])
        self.assertFalse(str(events[assistant.LOOKS - 1][3]).startswith("rejected"))

    def test_learning_questions_bring_the_rule_along(self):
        self.turn("why is a longer wire easier to stretch?", "What stays the same for each metre of it?")
        self.assertIn("do NOT explain", self.sent[-1][-1]["content"])
        self.turn("when did I write about the ladder?", "today")
        self.assertNotIn("do NOT explain", self.sent[-1][-1]["content"])

    def test_same_call_twice_is_stopped(self):
        again = call("look", what="projects")
        events = self.turn("look", [again], [again], "ok")
        self.assertIn("already did exactly this", events[1][3])
        events = self.turn("x", [call("look", what="inbox")], [call("inbox", action="tick", item="tape")], [call("look", what="inbox")], "ok")
        self.assertFalse([e for e in events if e[0] == "tool" and str(e[3]).startswith("rejected")])     # after a change it may look again

    def test_bad_calls_go_back_to_the_model(self):
        events = self.turn("x", [{"id": "1", "function": {"name": "schedule", "arguments": "{broken"}}], [call("fly", to="moon")], "sorry")
        self.assertTrue(all(str(e[3]).startswith("rejected") for e in events[:2]))
        self.assertIn("there is no tool fly", events[1][3])

    def test_ask_changes_nothing(self):
        self.a.read_only = True
        events = self.turn("capture this", [call("capture", text="x y z")], "I can only look")
        self.assertIn("read-only", events[0][3])
        self.assertNotIn("x y z", self.w.read(f"00_Inbox/{TODAY}.md"))

    def test_stop_leaves_a_chat_that_can_go_on(self):
        def llm(emit=None, tools=True):
            self.a.cancel = True
            return {"content": "", "tool_calls": [call("capture", text="should not happen")]}
        self.a.ask("x")
        with mock.patch.object(self.a, "_llm", side_effect=llm):
            events = self.a.advance()
        self.assertEqual(events[-1], ("say", "(stopped)"))
        self.assertEqual(self.a.messages[-1]["role"], "tool")
        self.assertNotIn("should not happen", self.w.read(f"00_Inbox/{TODAY}.md"))

    def test_routines_bring_their_facts(self):
        for name, facts in [("/morning", ["Main", "Send the space camp form"]), ("/evening", ["buy black tape", "What went well?"]), ("/inbox", ["the summer school"]), ("/week", ["space camp"])]:
            text = self.a.routine(name)
            for f in facts:
                self.assertIn(f, text, name)
            self.assertNotIn("flamingo", text)
        self.a.ask(self.a.routine("/evening"), shown="/evening")
        self.assertEqual(self.a.title(), "/evening")
        self.assertFalse(self.a.control.his_words("Open inbox items"))          # the routine's text is not his words

    def test_a_file_in_the_words_of_windows(self):
        with mock.patch.object(assistant.machine, "WINDOWS", True):
            words = __import__("importlib").util.spec_from_file_location("assistant_on_windows", assistant.__file__)
            other = __import__("importlib").util.module_from_spec(words)
            words.loader.exec_module(other)
        self.assertEqual([m[1] or m[2] for m in other.MENTION.finditer(r'see @C:\Users\me\a.md and @"C:\my notes\b.md", mail me@x.org')], [r"C:\Users\me\a.md", r"C:\my notes\b.md"])

    def test_mentioned_files_are_not_his_words(self):
        self.w.write("00_Inbox/a.md", "You were very productive today")
        self.a.ask(f"look at @{self.w.vault}/00_Inbox/a.md")
        self.assertIn("very productive", self.a.messages[-1]["content"])
        self.assertFalse(self.a.control.his_words("You were very productive today"))

    def test_saved_chat_keeps_what_he_said(self):
        self.turn("What is the angle between N and the total force?", "arctan of mu")
        self.a.save(self.w.root / "chats")
        b = assistant.Assistant(self.w.ctx, self.w.brain, self.w.journal)
        b.load(self.a.session_id, self.w.root / "chats")
        self.assertEqual((b.title(), b.said()), (self.a.title(), self.a.said()))
        self.assertIn("angle between N", self.a.control.run("recall", {"query": "angle total force", "where": "chats"}))

    def test_new_chats_within_one_second(self):
        ids = [self.a.session_id]
        for _ in range(3):
            self.a.reset()
            ids.append(self.a.session_id)
        self.assertEqual(len(set(ids)), 4)
        self.assertEqual(sorted(ids), ids)

    def test_which_messages_are_searched(self):
        yes = ["What did I write about friction?", "when is the contest deadline", "Explain the ladder problem to me", "Что я писал про трение?"]
        no = ["add gym at 17", "ok do it", "what's on today?", "/week", "show my grades please", "yes", "what did you change?", "show me my calendar please"]
        self.assertEqual([x for x in yes if not assistant.wants_notes(x)], [])
        self.assertEqual([x for x in no if assistant.wants_notes(x)], [])


class ClaudeToolsTests(unittest.TestCase):
    """Claude's calls follow the same rules."""

    def setUp(self):
        self.w = World(self)
        self.a = assistant.Assistant(self.w.ctx, self.w.brain, self.w.journal)
        self.events = []
        self.a.emit = self.events.append

    def test_reading_and_changing(self):
        self.assertIn("Main", self.a.tool_for_claude("look", {"what": "day"}))
        self.assertEqual("captured", self.a.tool_for_claude("capture", {"text": "from claude"}))
        self.assertIn("from claude", self.w.read(f"00_Inbox/{TODAY}.md"))
        self.assertEqual(self.w.journal.entries()[0]["by"], "claude")
        self.assertIn("only read", self.a.tool_for_claude("capture", {"text": "x"}, full=False))
        self.assertIn("off limits", self.a.tool_for_claude("note", {"action": "create", "note": "x", "folder": "06_Private", "text": "y"}))
        self.assertFalse((self.w.vault / "06_Private/x.md").exists())

    def ask_for(self, yes, always=False):
        out = []
        t = threading.Thread(target=lambda: out.append(self.a.tool_for_claude("schedule", {"action": "remove", "label": "Lunch"})))
        t.start()
        until = time.time() + 5
        while not self.a.waiting and time.time() < until:
            time.sleep(0.01)
        self.assertEqual(self.events[-1][0], "confirm")
        self.a.decide(yes, always)
        t.join(5)
        return out[0]

    def test_waits_for_his_answer(self):
        self.assertIn("declined", self.ask_for(False))
        self.assertIn("Lunch", self.a.control.see_day({}))
        self.ask_for(True, always=True)
        self.assertNotIn("Lunch", self.a.control.see_day({}))
        self.assertIsNone(self.a.waiting)
        self.assertFalse(self.a.must_ask("schedule", {"action": "remove", "label": "Lunch", "date": str(TODAY + timedelta(days=1))}))

    def test_stop_while_it_waits(self):
        threading.Timer(0.1, lambda: setattr(self.a, "cancel", True)).start()
        self.assertIn("declined", self.a.tool_for_claude("schedule", {"action": "remove", "label": "Lunch"}))
        self.assertIsNone(self.a.waiting)

    def test_claude_turn_gives_it_the_tools(self):
        with mock.patch.object(assistant.claude, "run", return_value={"text": "ok", "session": "s"}) as run:
            self.a.claude_turn("task", full=True)
        self.assertIn("mcpServers", run.call_args[1]["mcp"])
        self.assertIn("never the full solution", run.call_args[1]["extra"])
        names = {t["name"] for t in assistant.FOR_CLAUDE}
        self.assertTrue({"recall", "look", "schedule", "note", "undo"} <= names)
        self.assertNotIn("aglow_code", names)


if __name__ == "__main__":
    unittest.main()
