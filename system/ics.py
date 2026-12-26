#!/usr/bin/env python3
"""Export timeline deadlines as an iCalendar (.ics) file for Google Calendar.

    ics.py    writes <vault>/99_System/deadlines.ics (all-day events, 3-day alarm for ⭐ milestones)
"""

import hashlib
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow  # noqa: E402

MAX_LINE = 75  # RFC 5545: lines SHOULD NOT exceed 75 octets; we count characters


def escape(text):
    """iCalendar text escaping: backslash, semicolon, comma, newline."""
    return (text.replace("\\", "\\\\")
                .replace(";", "\\;")
                .replace(",", "\\,")
                .replace("\n", "\\n"))


def fold(line):
    """Split a long line into lines of at most 75 characters.

    Continuation lines start with one space. Counting characters (not bytes)
    means multi-byte characters are never split.
    """
    if len(line) <= MAX_LINE:
        return line
    out = [line[:MAX_LINE]]
    rest = line[MAX_LINE:]
    while len(rest) > MAX_LINE - 1:
        out.append(" " + rest[:MAX_LINE - 1])
        rest = rest[MAX_LINE - 1:]
    if rest:
        out.append(" " + rest)
    return "\r\n".join(out)


def _uid(deadline):
    key = deadline.start.isoformat() + deadline.milestone
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + "@aglow"


def build_ics(deadlines, stamp):
    """Build the whole calendar as one string with CRLF line endings.

    `stamp` is a datetime used for DTSTAMP; each deadline becomes one VEVENT
    with an all-day DTSTART and an exclusive DTEND (end + 1 day).
    """
    lines = ["BEGIN:VCALENDAR",
             "VERSION:2.0",
             "PRODID:-//Aglow//deadlines//EN",
             "X-WR-CALNAME:Aglow deadlines"]
    dtstamp = stamp.strftime("%Y%m%dT%H%M%SZ")
    for d in deadlines:
        uid = _uid(d)
        event = [f"BEGIN:VEVENT",
                 f"UID:{uid}",
                 f"DTSTAMP:{dtstamp}",
                 f"DTSTART;VALUE=DATE:{d.start.strftime('%Y%m%d')}",
                 f"DTEND;VALUE=DATE:{(d.end + timedelta(days=1)).strftime('%Y%m%d')}",
                 f"SUMMARY:{escape(d.milestone)}",
                 "DESCRIPTION:From MIT_Goals_Timeline.md §1 (Aglow). Edit the timeline\\, not this event.",
                 "TRANSP:TRANSPARENT"]  # shows as free: never blocks the routine
        if d.star:
            event += ["BEGIN:VALARM",
                      "ACTION:DISPLAY",
                      f"DESCRIPTION:{escape(d.milestone)}",
                      "TRIGGER:-P3D",
                      "END:VALARM"]
        event.append("END:VEVENT")
        lines += event
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines)


def main():
    cfg = aglow.load_config()
    today = date.today()
    deadlines, _ = aglow.read_deadlines(cfg, today)
    deadlines = [d for d in deadlines if d.end >= today]
    out = cfg["paths"]["vault"] / "99_System" / "deadlines.ics"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_ics(deadlines, datetime.now()), encoding="utf-8", newline="")
    print(f"{out} ({len(deadlines)} deadlines)")


if __name__ == "__main__":
    sys.exit(main())