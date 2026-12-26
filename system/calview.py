"""Pure helpers for the TUI calendar view and schedule formats (no Textual, so they are easy to test)."""

import calendar
from datetime import date

FORMATS = ["list", "blocks"]  # schedule formats, cycled with `v`
CLOCKS = ["24", "12"]         # clock style, toggled with `t`


def minutes(hhmm):
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m


def fmt_time(hhmm, clock="24"):
    """'18:30' → '18:30' (24 h) or '6:30p' (12 h)."""
    if clock != "12":
        return hhmm
    h, m = map(int, hhmm.split(":"))
    suffix = "a" if h < 12 else "p"
    return f"{(h % 12) or 12}:{m:02d}{suffix}"


def duration(start, end):
    """'1h30', '45m', '2h'. A block ending before it starts runs past midnight."""
    d = (minutes(end) - minutes(start)) % (24 * 60)
    h, m = divmod(d, 60)
    if not h:
        return f"{m}m"
    return f"{h}h{m:02d}" if m else f"{h}h"


def day_span(blocks):
    """(first start, last end) in minutes, ignoring a block that runs past midnight (sleep)."""
    day = [b for b in blocks if minutes(b["end"]) > minutes(b["start"])]
    if not day:
        return 0, 24 * 60
    return min(minutes(b["start"]) for b in day), max(minutes(b["end"]) for b in day)


def block_bar(start, end, span, width=32, track="·"):
    """A bar showing where a block sits in the day, e.g. '···████·······'. The track is not a space,
    because tables strip leading spaces."""
    lo, hi = span
    s, e = minutes(start), minutes(end)
    if e <= s:          # past midnight: draw it to the end of the day
        e = hi
    s, e = max(s, lo), min(e, hi)
    total = max(1, hi - lo)
    a = round((s - lo) / total * width)
    b = max(a + 1, round((e - lo) / total * width))
    b = min(b, width)
    return track * a + "█" * (b - a) + track * (width - b)


def ruler(span, width=32, clock="24"):
    """Hour labels above the bars: every 3 hours."""
    lo, hi = span
    line = [" "] * (width + 6)
    first = (lo + 179) // 180 * 180
    for t in range(first, hi + 1, 180):
        pos = round((t - lo) / max(1, hi - lo) * width)
        label = fmt_time(f"{t // 60:02d}:00", clock).replace(":00", "")
        for i, ch in enumerate(label):
            if pos + i < len(line):
                line[pos + i] = ch
    return "".join(line).rstrip()


def month_cells(year, month):
    """Weeks of the month (Monday first); 0 = a day of another month."""
    return calendar.Calendar(firstweekday=0).monthdayscalendar(year, month)


def shift_month(year, month, step):
    m = month - 1 + step
    return year + m // 12, m % 12 + 1


def deadlines_on(deadlines, day):
    """Deadlines whose date range covers `day`."""
    return [d for d in deadlines if d.start <= day <= d.end]


def day_mark(deadlines, day):
    """'★' if a starred deadline falls on the day, '•' for any other deadline, ' ' if none."""
    hits = deadlines_on(deadlines, day)
    if any(d.star for d in hits):
        return "★"
    return "•" if hits else " "


def clamp_day(year, month, day):
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))
