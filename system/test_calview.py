import unittest
from collections import namedtuple
from datetime import date

import calview as cv

D = namedtuple("D", "start end milestone star")


class TimeTest(unittest.TestCase):
    def test_fmt_24_unchanged(self):
        self.assertEqual(cv.fmt_time("18:30"), "18:30")

    def test_fmt_12(self):
        self.assertEqual(cv.fmt_time("18:30", "12"), "6:30p")
        self.assertEqual(cv.fmt_time("00:05", "12"), "12:05a")
        self.assertEqual(cv.fmt_time("12:00", "12"), "12:00p")
        self.assertEqual(cv.fmt_time("06:00", "12"), "6:00a")

    def test_duration(self):
        self.assertEqual(cv.duration("18:30", "20:25"), "1h55")
        self.assertEqual(cv.duration("15:00", "15:20"), "20m")
        self.assertEqual(cv.duration("08:00", "11:00"), "3h")
        self.assertEqual(cv.duration("22:00", "06:00"), "8h")  # past midnight


class BarTest(unittest.TestCase):
    blocks = [{"start": "06:00", "end": "08:00"}, {"start": "08:00", "end": "22:00"},
              {"start": "22:00", "end": "06:00"}]

    def test_span_ignores_overnight(self):
        self.assertEqual(cv.day_span(self.blocks), (360, 1320))

    def test_bar_position_and_width(self):
        span = (360, 1320)  # 16 h over 32 chars = 2 chars/hour
        self.assertEqual(cv.block_bar("06:00", "08:00", span, 32), "████" + "·" * 28)
        self.assertEqual(cv.block_bar("21:00", "22:00", span, 32), "·" * 30 + "██")
        for b in self.blocks:
            self.assertEqual(len(cv.block_bar(b["start"], b["end"], span, 32)), 32)

    def test_short_block_gets_one_char(self):
        self.assertEqual(cv.block_bar("15:00", "15:05", (360, 1320), 32).count("█"), 1)

    def test_overnight_block_does_not_crash(self):
        self.assertEqual(len(cv.block_bar("22:00", "06:00", (360, 1320), 32)), 32)

    def test_ruler_labels(self):
        r = cv.ruler((360, 1320), 32)
        self.assertTrue(r.startswith("06"))
        self.assertIn("21", r)


class CalendarTest(unittest.TestCase):
    ds = [D(date(2027, 1, 14), date(2027, 1, 14), "Diamond", True),
          D(date(2027, 1, 12), date(2027, 1, 30), "Fund window", False)]

    def test_month_cells_monday_first(self):
        weeks = cv.month_cells(2027, 1)  # Jan 1 2027 is a Friday
        self.assertEqual(weeks[0][:5], [0, 0, 0, 0, 1])

    def test_shift_month_wraps(self):
        self.assertEqual(cv.shift_month(2026, 12, 1), (2027, 1))
        self.assertEqual(cv.shift_month(2027, 1, -1), (2026, 12))

    def test_day_mark(self):
        self.assertEqual(cv.day_mark(self.ds, date(2027, 1, 14)), "★")
        self.assertEqual(cv.day_mark(self.ds, date(2027, 1, 20)), "•")
        self.assertEqual(cv.day_mark(self.ds, date(2027, 1, 5)), " ")

    def test_deadlines_on_range(self):
        self.assertEqual(len(cv.deadlines_on(self.ds, date(2027, 1, 14))), 2)

    def test_clamp_day(self):
        self.assertEqual(cv.clamp_day(2027, 2, 31), date(2027, 2, 28))


if __name__ == "__main__":
    unittest.main()
