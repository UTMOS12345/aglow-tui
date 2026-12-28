#!/usr/bin/env python3
"""Tests for doctor.py (aglow doctor). Everything runs in a temp folder; nothing real is touched."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import doctor  # noqa: E402


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.vault = root / "vault"
        self.vault.mkdir()
        # a fake config with every path present, except where a test says otherwise
        self.cfg = {"paths": {
            "vault": self.vault,
            "timeline": root / "timeline.md",
            "holiday_roadmap": root / "roadmap.md",
            "maker_dashboard": root / "dashboard.md",
            "main_plan": root / "plan.md",
        }}
        for name, path in self.cfg["paths"].items():
            if name != "vault":
                path.write_text("x", encoding="utf-8")
        # every vault folder present
        for f in doctor.VAULT_FOLDERS:
            (self.vault / f).mkdir()
        # a model file that exists
        self.model = root / "model.gguf"
        self.model.write_text("x", encoding="utf-8")
        # a fake ROOT with a valid tui.json
        self.root = root / "system"
        self.root.mkdir()
        (self.root / "tui.json").write_text(json.dumps(
            {"plates": [], "schedule": [], "shortcuts": []}), encoding="utf-8")
        # neutral patches: all programs found, server healthy, night idle and not crashed
        self.patch("doctor.shutil.which", mock.Mock(return_value="/usr/bin/prog"))
        self.patch("doctor.qwen.MODEL", self.model)
        self.patch("doctor.qwen.healthy", mock.Mock(return_value=True))
        self.patch("doctor.aglow.tui_file", lambda: self.root / "tui.json")
        self.patch("doctor.night.status", mock.Mock(return_value="idle · 0 queued"))
        self.patch("doctor.night.read_state", mock.Mock(return_value={}))
        self.patch("doctor.night.running_pid", mock.Mock(return_value=None))

    def patch(self, target, value):
        p = mock.patch(target, value)
        m = p.start()
        self.addCleanup(p.stop)
        return m

    def by_name(self, checks, name):
        return [c for c in checks if c.name == name]

    # ---------- paths ----------

    def test_existing_path_is_ok(self):
        checks = doctor.check_paths(self.cfg)
        self.assertEqual(len(checks), len(self.cfg["paths"]))
        self.assertTrue(all(c.level == "ok" for c in checks))

    def test_missing_vault_is_fail(self):
        self.cfg["paths"]["vault"] = self.vault / "nope"
        checks = doctor.check_paths(self.cfg)
        vault = self.by_name(checks, "path vault")
        self.assertEqual([c.level for c in vault], ["fail"])

    def test_missing_hub_is_warn(self):
        self.cfg["paths"]["timeline"] = self.cfg["paths"]["timeline"].parent / "gone.md"
        checks = doctor.check_paths(self.cfg)
        self.assertEqual([c.level for c in self.by_name(checks, "path timeline")], ["warn"])

    # ---------- vault folders ----------

    def test_vault_folders_all_present_ok(self):
        checks = doctor.check_vault_folders(self.cfg)
        self.assertEqual([c.level for c in checks], ["ok"])

    def test_missing_vault_folders_listed(self):
        (self.vault / "02_Areas").rmdir()
        (self.vault / "99_System").rmdir()
        checks = doctor.check_vault_folders(self.cfg)
        self.assertEqual([c.level for c in checks], ["warn"])
        self.assertIn("02_Areas", checks[0].detail)
        self.assertIn("99_System", checks[0].detail)
        self.assertNotIn("00_Inbox", checks[0].detail)

    # ---------- qwen model ----------

    def test_model_present_ok(self):
        self.assertEqual([c.level for c in doctor.check_qwen_model()], ["ok"])

    def test_model_missing_warns(self):
        with mock.patch.object(doctor.qwen, "MODEL", self.tmp.name + "/gone.gguf"):
            self.assertEqual([c.level for c in doctor.check_qwen_model()], ["warn"])

    # ---------- programs ----------

    def test_program_found_ok(self):
        checks = doctor.check_programs()
        self.assertEqual(len(checks), len(doctor.PROGRAMS))
        self.assertTrue(all(c.level == "ok" for c in checks))

    def test_program_missing_warn(self):
        with mock.patch.object(doctor.shutil, "which",
                               mock.Mock(side_effect=lambda p: None if p == "llama-server" else "/bin/" + p)):
            checks = doctor.check_programs()
        self.assertEqual([c.level for c in self.by_name(checks, "program llama-server")], ["warn"])
        self.assertEqual([c.level for c in self.by_name(checks, "program git")], ["ok"])

    # ---------- qwen server ----------

    def test_server_running(self):
        with mock.patch.object(doctor.qwen, "healthy", mock.Mock(return_value=True)):
            c = doctor.check_qwen_server()[0]
        self.assertEqual((c.level, c.detail), ("ok", "running"))

    def test_server_stopped(self):
        with mock.patch.object(doctor.qwen, "healthy", mock.Mock(return_value=False)):
            c = doctor.check_qwen_server()[0]
        self.assertEqual((c.level, c.detail), ("ok", "stopped (starts by itself)"))

    # ---------- tui config ----------

    def test_tui_valid_ok(self):
        self.assertEqual([c.level for c in doctor.check_tui_config()], ["ok"])

    def test_tui_missing_is_normal_before_the_first_start(self):
        (self.root / "tui.json").unlink()
        self.assertEqual([c.level for c in doctor.check_tui_config()], ["ok"])

    def test_tui_invalid_json_fail(self):
        (self.root / "tui.json").write_text("{not json", encoding="utf-8")
        self.assertEqual([c.level for c in doctor.check_tui_config()], ["fail"])

    def test_tui_missing_keys_are_added_at_the_first_start(self):
        (self.root / "tui.json").write_text('{"schedule": []}', encoding="utf-8")          # as `aglow setup --profile student` leaves it
        check = doctor.check_tui_config()[0]
        self.assertEqual((check.level, "shortcuts: added when you open" in check.detail), ("ok", True))

    def test_tui_without_settings_fail(self):
        (self.root / "tui.json").write_text("[1, 2]", encoding="utf-8")
        self.assertEqual([c.level for c in doctor.check_tui_config()], ["fail"])

    # ---------- night shift ----------

    def test_night_idle_ok(self):
        checks = doctor.check_night()
        self.assertEqual([c.level for c in checks], ["ok"])
        self.assertEqual(checks[0].detail, "idle · 0 queued")

    def test_night_crashed_warn(self):
        with mock.patch.object(doctor.night, "read_state", mock.Mock(return_value={"pid": 4242})), \
             mock.patch.object(doctor.night, "running_pid", mock.Mock(return_value=None)):
            checks = doctor.check_night()
        self.assertEqual([c.level for c in checks], ["ok", "warn"])
        self.assertIn("crashed", checks[1].detail)

    def test_night_pid_set_but_running_ok(self):
        with mock.patch.object(doctor.night, "read_state", mock.Mock(return_value={"pid": 4242})), \
             mock.patch.object(doctor.night, "running_pid", mock.Mock(return_value=4242)):
            checks = doctor.check_night()
        self.assertEqual([c.level for c in checks], ["ok"])

    # ---------- run_checks ----------

    def test_run_checks_order(self):
        checks = doctor.run_checks(self.cfg)
        names = [c.name for c in checks]
        self.assertEqual(names[:len(self.cfg["paths"])],
                         [f"path {n}" for n in self.cfg["paths"]])
        self.assertEqual(names[len(self.cfg["paths"]):],
                         ["vault folders", "qwen model", *[f"program {p}" for p in doctor.PROGRAMS],
                          "qwen server", "tui config", "plugins", "night shift", "memory", "work log"])

    def test_work_log(self):
        self.assertEqual([c.level for c in doctor.check_work(self.cfg)], ["ok"])
        doctor.work.log_path(self.cfg).parent.mkdir(parents=True, exist_ok=True)
        doctor.work.log_path(self.cfg).write_text("broken\n", encoding="utf-8")
        self.assertEqual([c.level for c in doctor.check_work(self.cfg)], ["warn"])

    def test_memory(self):
        self.patch("doctor.memory.UNITS", self.root)
        self.patch("doctor.memory.qwen.STATE", self.root)
        self.assertEqual([c.level for c in doctor.check_memory(self.cfg)], ["ok"])
        doctor.memory.add(self.cfg, "Physics", "Which question is this one", "an answer")
        doctor.memory.log_path(self.cfg).write_text("broken\n", encoding="utf-8")
        self.assertEqual([(c.level, c.name) for c in doctor.check_memory(self.cfg)],
                         [("ok", "memory"), ("warn", "memory log"), ("warn", "memory reminder")])

    def test_crashing_check_becomes_fail(self):
        with mock.patch.object(doctor, "check_vault_folders",
                               mock.Mock(side_effect=RuntimeError("boom"))):
            checks = doctor.run_checks(self.cfg)
        crashed = self.by_name(checks, "vault folders")
        self.assertEqual([c.level for c in crashed], ["fail"])
        self.assertIn("boom", crashed[0].detail)
        # the other checks still ran
        self.assertTrue(self.by_name(checks, "qwen model"))

    def test_check_level_values(self):
        c = doctor.Check("warn", "x", "y")
        self.assertEqual(c.level, "warn")
        self.assertEqual(c.name, "x")
        self.assertEqual(c.detail, "y")


if __name__ == "__main__":
    unittest.main()