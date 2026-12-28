"""Tests for conv_common.py: the nightly budget and the personal-data filter."""

import multiprocessing
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc


def take_twenty(state):
    cc.STATE, cc.OPTIONS["web_checks"] = state, 50
    return sum(cc.budget_take("web_checks") for _ in range(20))


class Budget(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.object(cc, "STATE", Path(tmp.name) / "state"), mock.patch.dict(cc.OPTIONS, web_checks=50)):
            p.start()
            self.addCleanup(p.stop)

    def test_cap(self):
        self.assertTrue(cc.budget_take("web_checks", 49))
        self.assertFalse(cc.budget_take("web_checks", 2))
        self.assertEqual(cc.budget_left("web_checks"), 1)

    def test_a_night_goes_from_noon_to_noon(self):
        self.assertEqual(cc.budget_day(datetime(2026, 12, 26, 3)), cc.budget_day(datetime(2026, 12, 25, 22)))
        self.assertNotEqual(cc.budget_day(datetime(2026, 12, 26, 13)), cc.budget_day(datetime(2026, 12, 26, 11)))

    def test_two_processes_never_spend_more_than_the_cap(self):
        with multiprocessing.get_context("spawn").Pool(6) as pool:
            self.assertEqual(sum(pool.map(take_twenty, [cc.STATE] * 6, chunksize=1)), 50)
        self.assertEqual(cc.budget_left("web_checks"), 0)


class Personal(unittest.TestCase):
    def test_phones_and_mails_are_found_but_constants_are_not(self):
        for text in ("call +998 90 123 45 67", "90 123 45 67 8", "+299 792 458", "write to someone@example.org"):
            self.assertTrue(cc.personal_hits(text), text)
        for text in ("c = 299 792 458 m/s", "9 192 631 770 Hz", "1350 lines per mm", "6.022 140 76 e23", "in 1905 and 1915"):
            self.assertEqual(cc.personal_hits(text), [], text)


if __name__ == "__main__":
    unittest.main()
