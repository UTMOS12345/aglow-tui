"""Tests for ai.py: which models are found, and what `aglow ai use` writes."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ai
import place


class AiTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.models = self.root / "models"
        for name, size in (("Small-Q4.gguf", 3), ("big/Big-00001-of-00002.gguf", 2), ("big/Big-00002-of-00002.gguf", 4), ("big/mmproj-F16.gguf", 1),
                           ("nomic-embed-text.gguf", 1), ("mtp-Small.gguf", 1), ("secret/Mine.gguf", 1), ("notes.txt", 1)):
            f = self.models / name
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x" * size)
        for target, name, new in ((place, "HOME", self.root), (place, "CONFIG", self.root / "conf"), (ai.qwen, "MODEL", self.root / "none.gguf"), (ai.qwen, "PRIVATE", [self.models / "secret"]),
                                  (ai.qwen, "server_pid", lambda: None), (ai, "ollama", lambda: None)):
            p = mock.patch.object(target, name, new)
            p.start()
            self.addCleanup(p.stop)

    def test_what_is_found(self):
        found = ai.models()
        self.assertEqual([f.name for f in found], ["Big-00001-of-00002.gguf", "Small-Q4.gguf"])
        self.assertEqual([round(ai.size(f) * 1e9) for f in found], [6, 3])
        for size, text in ((0.491, "0.5 GB"), (3.0, "3.0 GB"), (32.04, "32 GB")):
            with mock.patch.object(ai, "size", lambda f: size):
                self.assertEqual(ai.gb(found[0]), text)

    def test_take_one_from_the_list(self):
        (self.root / "conf").mkdir()
        (self.root / "conf/config.toml").write_text('# mine\n[home]\ngoal = "Fair"\n', encoding="utf-8")
        said = ai.use("1")
        own = place.own_settings()
        self.assertEqual(own["qwen"], {"model": "~/models/big/Big-00001-of-00002.gguf", "options": ["-c", "65536"]})
        self.assertEqual((own["home"]["goal"], "# mine" in place.settings_file().read_text(encoding="utf-8")), ("Fair", True))
        self.assertIn("aglow ai test", said[-1])
        ai.use(str(self.models / "Small-Q4.gguf"))
        self.assertEqual(place.own_settings()["qwen"]["model"], "~/models/Small-Q4.gguf")

    def test_his_own_options_stay(self):
        (self.root / "conf").mkdir()
        (self.root / "conf/config.toml").write_text('[qwen]\noptions = ["-ngl", "20"]\n', encoding="utf-8")
        self.assertTrue(any("-ngl 20" in x for x in ai.use("2")))
        self.assertEqual(place.own_settings()["qwen"]["options"], ["-ngl", "20"])

    def test_what_is_no_model(self):
        for what, why in (("7", "no model 7"), (str(self.models / "notes.txt"), "not a .gguf"), (str(self.models / "gone.gguf"), "not a .gguf"),
                          (str(self.models / "big/mmproj-F16.gguf"), "not a chat model"), (str(self.models / "big/Big-00002-of-00002.gguf"), "first part"),
                          (str(self.models / "secret/Mine.gguf"), "private")):
            with self.assertRaisesRegex(ValueError, why):
                ai.use(what)
        self.assertFalse((self.root / "conf").exists())

    def test_look_says_the_next_step(self):
        with mock.patch.object(ai.machine, "installed", lambda p: False):
            said = "\n".join(ai.look())
        self.assertIn("llama-server is missing", said)
        self.assertIn("1  ~/models/big/Big-00001-of-00002.gguf", said)
        self.assertIn("ollama pull nomic-embed-text", said)
        self.assertNotIn("Mine", said)
        with mock.patch.object(ai, "models", list), mock.patch.object(ai.machine, "memory", lambda: 8):
            said = "\n".join(ai.look())
        self.assertIn("Qwen3.5-4B", said)
        self.assertNotIn("35B", said)                          # too big for this computer
        with mock.patch.object(ai.qwen, "MODEL", self.models / "Small-Q4.gguf"), mock.patch.object(ai, "ollama", lambda: ["nomic-embed-text:latest"]), \
                mock.patch.object(ai.machine, "installed", lambda p: True):
            said = "\n".join(ai.look())
        self.assertIn("* 2  ~/models/Small-Q4.gguf", said)
        self.assertEqual((said.count("✓"), "Try it" in said), (3, True))

    def test_terminal(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual((ai.main([]), ai.main(["use", "9"])), (0, 1))
        self.assertIn("no model 9", err.getvalue())


if __name__ == "__main__":
    unittest.main()
