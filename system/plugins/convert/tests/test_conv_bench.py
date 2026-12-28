"""Tests for conv_bench.py: the scoring, with made-up results (no model)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_bench as b
from aglow_plugin_convert import conv_common as cc


def out(body, title="Pendulum", kind="lab", source="", warnings=(), errors=()):
    return {"notes": [{"title": title, "body": body, "type": kind, "warnings": list(warnings), "errors": list(errors)}],
            "read": {"blocks": [{"text": source or body, "reader": "file"}]}, "warnings": []}


class BenchTests(unittest.TestCase):
    def failed(self, result, want, **kw):
        return [what for what, ok in b.judge(result, want, **kw) if not ok]

    def test_a_number_must_stand_alone(self):
        self.assertTrue(b.has("It is $5\\,\\mathrm{m}$.", "5"))
        for text in ("15 m", "5.1 m", "0.5 m", "52 m"):
            self.assertFalse(b.has(text, "5"), text)
        self.assertTrue(b.has("He said “no”", 'x|"no"'))

    def test_what_is_judged(self):
        good = out("Length 0.40 m, then the result $g = 9.8$.")
        self.assertEqual(self.failed(good, {"type": "lab", "notes": [1, 1], "keep": ["9.8|9,8"], "order": ["length", "result"], "absent": ["€"]}), [])
        self.assertEqual(self.failed(good, {"type": "essay", "notes": [2, 3], "keep": ["7"], "order": ["result", "length"], "absent": ["LENGTH"]}),
                         ["type is essay", "2–3 notes", "has “7”", "without “LENGTH”", "in the right order"])
        lost = out("nothing", source="1.27 1.56 1.79 2.01")
        self.assertEqual(self.failed(lost, {}), ["at most a tenth of the numbers missing"])
        self.assertEqual(self.failed(out("x", errors=["bad link"]), {}), ["no format errors"])

    def test_disputed_facts_only_count_when_facts_were_checked(self):
        want = {"disputed": ["340"], "not_disputed": ["1480"]}
        seen = out("> [!warning] Disputed fact\n> About: 340 m/s\n> The source says 343.\n\nText")
        self.assertEqual(self.failed(seen, want), [])
        self.assertEqual(self.failed(out("Text"), want), ["sees the mistake 340"])
        self.assertEqual(self.failed(out("Text"), want, facts=False), [])

    def test_a_run_is_compared_with_the_last_run_of_the_same_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "samples/one").mkdir(parents=True)
            (root / "samples/one/expected.json").write_text(json.dumps({"keep": ["42"]}), encoding="utf-8")
            asked = []

            def convert(sample, work, chat, facts=True):
                asked.append(facts)
                if len(asked) == 1:
                    raise RuntimeError("broken")
                return out("It is 42.")
            with mock.patch.object(cc, "STATE", root / "state"), mock.patch.object(b, "OURS", root / "samples"), \
                    mock.patch.object(b, "HIS", root / "none"), mock.patch.object(b, "convert", convert):
                now = iter(["1", "2", "3"])
                with mock.patch.object(b, "datetime") as clock:
                    clock.now.return_value.__format__ = lambda self, spec: next(now)
                    clock.now.return_value.isoformat.return_value = "2026-12-26T18:00:00"
                    first = b.run(chat=1, log=lambda s: None, facts=False)
                    second = b.run(chat=1, log=lambda s: None, facts=False)
                    full = b.run(chat=1, log=lambda s: None)
                self.assertIn("RuntimeError: broken", first)
                self.assertIn("3 of 3 checks passed (100 %), +3 against the run of 2026-12-26 18:00", second)
                self.assertNotIn("against", full)
                self.assertRaises(cc.Refused, b.run, ["nothing"], 1)
        self.assertEqual(asked, [False, False, True])

    def test_every_sample_can_be_used(self):
        for d in b.samples():
            want = cc.read_json(d / "expected.json")
            self.assertTrue(want and want.get("about") and want.get("type"), d.name)
            self.assertTrue([f for f in d.iterdir() if f.name != "expected.json"], d.name)


if __name__ == "__main__":
    unittest.main()
