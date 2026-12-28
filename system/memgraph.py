"""Graphs of the memory system for the terminal: black and white, as rich Text, for any width.

The numbers come from memory.py. Nothing here changes a file.
"""

import statistics
from collections import Counter
from datetime import date, timedelta

from rich.text import Text

import fsrs
import memory

LEVELS = (("strong", "█"), ("learning", "▓"), ("weak", "▒"), ("new", "░"), ("no answer", "·"))
DOTS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))      # the eight dots of a braille letter, row by row
SPARK = "▁▂▃▄▅▆▇█"
GRADES = {1: "forgot", 2: "hard", 3: "good", 4: "easy"}
MARKS = {"ok": "✓ alone", "hint": "with a hint", "fail": "× not solved"}
TARGET = 0.9


def span(days):
    """2 days, 7 weeks, 5 months"""
    for size, name in ((365, "year"), (60, "month"), (21, "week"), (0, "day")):
        if days >= size:
            n = round(days / {"year": 365, "month": 30.4, "week": 7, "day": 1}[name])
            return f"{n} {name}{'s' * (n != 1)}"


def bar(share, width):
    """A solid bar in eighths of a letter."""
    n = round(max(0, min(1, share)) * width * 8)
    return "█" * (n // 8) + ("▏▎▍▌▋▊▉"[n % 8 - 1] if n % 8 else "")


def meter(share, width=5):
    """██▌░░ 53%"""
    solid = bar(share, width)
    return f"{solid}{'░' * (width - len(solid))} {100 * share:.0f}%"


def cut(text, width):
    return text if len(text) <= width else text[:max(0, width - 1)].rstrip() + "…"


# ---------- what comes on which day ----------

def coming(days, today, width, limit, rows=14, readable=str, done=False):
    """One row per day: minutes as a bar (cards solid, problems grey), then what it is. done = he has reviewed today."""
    t, shown = Text(no_wrap=True), days[:rows]
    if not any(d.cards or d.problems for d in shown):
        nxt = next((d for d in days if d.cards or d.problems), None)
        return t.append(f" Nothing for {(nxt.day - today).days} days. Next: {nxt.day:%a %b %d}, {contents(nxt, readable, max(8, width - 40))}\n" if nxt
                        else " Nothing planned yet. A question is planned as soon as it has your answer.\n", style="dim")
    most = max([limit] + [d.seconds / 60 for d in shown])
    room = max(6, min(24, (width - 20) // (2 if width >= 56 else 1)))
    for d in shown:
        now, busy = d.day == today, d.cards or d.problems
        t.append(f" {'today' if now else d.day.strftime('%a %b %d'):<11}", style="bold" if now else "" if busy else "dim")
        if d.rest or not busy:
            t.append(("rest day" if d.rest else "✓ done" if now and done else "·") + "\n", style="dim")
            continue
        cards = cards_minutes(d)
        part = d.seconds / 60 - cards
        a = bar(cards / most, room)
        b = "▒" * max(1, round(part / most * room)) if d.problems else ""
        t.append(a + b)
        t.append(" " * (room - len(a + b)) + f" {max(1, round(d.seconds / 60)):>3} min", style="bold" if now else "")
        if (left := width - room - 22) >= 8:
            t.append("  " + contents(d, readable, left), style="" if now else "dim")
        t.append("\n")
    if width >= 48:
        t.append(" █ cards  ▒ problem · if every answer is right\n", style="dim")
    return t


def contents(day, readable=str, width=999):
    """2 cards: CS, Physics · Kalda PR 5; without the subjects if there is no room for them"""
    n, topics = len(day.cards), sorted({c.topic for c in day.cards})
    cards, problems = f"{n} card{'s' * (n != 1)}", [readable(c.q) for c in day.problems]
    full = " · ".join([f"{cards}: {', '.join(topics)}"] * bool(n) + problems)
    return full if len(full) <= width else cut(" · ".join([cards] * bool(n) + problems), width)


def cards_minutes(day):
    """The minutes of the cards alone: a problem has a fixed size next to them."""
    if not day.cards:
        return 0
    size = memory.SECONDS
    total = sum(size[c.kind] for c in day.cards + day.problems)
    return day.seconds / 60 * sum(size[c.kind] for c in day.cards) / total


# ---------- the forgetting curve ----------

def plot(f, x0, x1, width, height, y0, y1):
    """The line y = f(x) as rows of braille letters. A jump is drawn as an upright line."""
    grid, last = [[0] * width for _ in range(height)], None
    for i in range(2 * width):
        y = f(x0 + (x1 - x0) * i / (2 * width - 1))
        if y is None:
            last = None
            continue
        r = round((y1 - max(y0, min(y1, y))) / (y1 - y0) * (4 * height - 1))
        for q in range(min(r, r if last is None else last), max(r, r if last is None else last) + 1):
            grid[q // 4][i // 2] |= DOTS[q % 4][i % 2]
        last = r
    return [[chr(0x2800 + c) if c else " " for c in row] for row in grid]


def curve(past, due, today, width, height=7):
    """How the memory of one card fades and comes back. past = [(day, grade, strength)] with real or planned reviews."""
    past = past[-8:]
    start = past[0][0]
    gap = max(1, (due - past[-1][0]).days)
    end = max(due + timedelta(days=max(1, gap // 2)), today + timedelta(days=1), start + timedelta(days=6))
    total = (end - start).days

    def f(x):
        seen = [(d, s) for d, _, s in past if (d - start).days <= x]
        return fsrs.recall(x - (seen[-1][0] - start).days, seen[-1][1])
    low = min((f((d - start).days - 0.01) for d, _, _ in past if d > start), default=1)      # just before each review
    low = max(0.0, min(0.8, int(min(low, f(total)) * 10) / 10))
    inner = max(12, width - 7)
    grid = plot(f, 0, total, inner, height, low, 1.0)
    col = lambda d: max(0, min(inner - 1, round((d - start).days / total * (inner - 1))))
    goal, now = round((1 - TARGET) / (1 - low) * (height - 1)), col(today)
    t = Text(no_wrap=True)
    for r, row in enumerate(grid):
        label = 1 - (1 - low) * r / (height - 1)
        t.append(f" {100 * label:>3.0f}% " if r in (0, height - 1) or r == goal else "      ", style="dim")
        for c, ch in enumerate(row):
            if ch != " ":
                t.append(ch, style="bold" if c <= now and past[0][0] <= today else "")
            else:
                t.append("│" if c == now else "┈" if r == goal else " ", style="dim")
        t.append("\n")
    marks, names = [" "] * inner, [" "] * inner
    for d, g, _ in past:
        marks[col(d)] = "×" if g == 1 else "▲"
    marks[col(due)] = "△"
    for d, word in ((due, f"{due:%b %d}"), (today, "today"), (start, f"{start:%b %d}")):       # the most useful label first
        at = max(0, min(inner - len(word), col(d) - len(word) // 2))
        if all(x == " " for x in names[max(0, at - 1):at + len(word) + 1]):
            names[at:at + len(word)] = word
    t.append("      " + "".join(marks) + "\n")
    t.append("      " + "".join(names).rstrip() + "\n", style="dim")
    return t


def dream(today, retention=TARGET, reviews=3):
    """The plan of a card that is right every time: (past, due)."""
    past, day, s, d = [], today, *fsrs.first(3)
    for i in range(reviews):
        if i:
            s, d = fsrs.review(s, d, 3, gap)
        past.append((day, 3, s))
        gap = fsrs.interval(s, retention)
        day += timedelta(days=gap)
    return past, day


def path(p, c, width):
    """The four stations of a problem."""
    r, due = p.redos.get(c.id, memory.Redo()), memory.redo_day(p, c)
    words = ["start", "redo 1", "redo 2", "redo 3"]
    oks = [d for d, mark, _ in r.past if mark == "ok"][-r.stage:] if r.stage else []
    misses = [d for d, mark, _ in r.past if mark != "ok"]
    tried, day = bool(misses or c.first), due
    if tried:
        dates, here = [f"{misses[-1]:%b %d}" if misses else c.first.split()[0]] + [f"{d:%b %d}" for d in oks], r.stage + 1
    elif oks:                                                    # solved at the first try: the redo after 3 days is not needed
        dates, here = [f"{oks[0]:%b %d}", "not needed"] + [f"{d:%b %d}" for d in oks[1:]], r.stage + 1
    else:
        dates, here, day = [memory.when(due, p.today), "if missed"], 0, max(due, p.today) + timedelta(days=memory.GAPS[1])
    for i in range(len(dates), 4):
        dates.append(memory.when(day, p.today) if i == here else f"~{day:%b %d}")
        if i < 3:
            day = max(day, p.today) + timedelta(days=memory.GAPS[i])
    step = max(9, min(20, (width - 2) // 4))
    t = Text(no_wrap=True)
    t.append(" ")
    for i in range(4):
        t.append("●" if i < here else "◉" if i == here else "○", style="bold")
        if i < 3:
            t.append(("━" if i < here - 1 else "╌") * (step - 1), style="" if i < here - 1 else "dim")
    t.append("\n ")
    for w in words:
        t.append(f"{w:<{step}}")
    t.append("\n ")
    for d in dates:
        t.append(f"{cut(d, step - 1):<{step}}", style="dim")
    t.append("\n")
    if r.past:
        t.append(" so far: " + " · ".join(f"{d:%b %d} {MARKS[m]}{f' ({w})' if w else ''}" for d, m, w in r.past[-4:]) + "\n", style="dim")
    return t


def card(p, c, width, height=7, retention=TARGET):
    """The graph of the chosen card or problem, with one sentence."""
    if c.kind == "problem":
        t = Text(" yours: three ✓ in a row\n" if memory.redo_day(p, c) is None else f" next: {memory.when(memory.redo_day(p, c), p.today)}\n", style="bold")
        return t + path(p, c, width)
    st = p.states.get(c.id)
    if st is None:
        past, due = dream(p.today, retention)
        gaps = [span((b[0] - a[0]).days) for a, b in zip(past, past[1:])] + [span((due - past[-1][0]).days)]
        t = Text(f" the plan, if you know it each time: again after {' → '.join(gaps)} → …\n", style="bold")
        return t + curve(past, due, p.today, width, height)
    now = fsrs.recall((p.today - st.last).days, st.s)
    t = Text(f" {100 * now:.0f} % known today · next: {memory.when(st.due, p.today)}\n", style="bold")
    t += curve(st.past, st.due, p.today, width, height)
    return t.append(" so far: " + " → ".join(f"{d:%b %d} {GRADES[g]}" for d, g, _ in st.past[-5:]) + "\n", style="dim")


# ---------- what he knows ----------

def know(p, width, order=()):
    """One bar per subject: every card is somewhere between no answer and strong."""
    t, topics, all_levels = Text(no_wrap=True), {}, Counter()
    for c in p.all:
        if c.kind != "problem":
            lv = memory.level(p, c)
            topics.setdefault(c.topic, []).append((lv, p.states.get(c.id)))
            all_levels[lv] += 1
    if not topics:
        return t
    name = min(14, max(map(len, topics)))
    room = max(8, min(40, width - name - 9))
    place = {x: i for i, x in enumerate(order)}
    for topic, cards in sorted(topics.items(), key=lambda x: (place.get(x[0], len(place)), -len(x[1]), x[0])):
        count = Counter(lv for lv, _ in cards)
        cells = fill([count[lv] for lv, _ in LEVELS], room)
        t.append(f" {cut(topic, name):<{name}} ")
        for (_, ch), n in zip(LEVELS, cells):
            t.append(ch * n)
        known = [fsrs.recall((p.today - st.last).days, st.s) for _, st in cards if st]
        t.append(f" {100 * statistics.mean(known):>3.0f}%\n" if known else "   –\n", style="bold")
    words = [f"{ch} {lv} {all_levels[lv]}" for lv, ch in LEVELS if all_levels[lv]]
    line = ""
    for w in words:
        if len(line) + len(w) + 2 > width - 2 and line:
            t.append(f" {line}\n", style="dim")
            line = ""
        line += ("  " if line else "") + w
    return t.append(f" {line}\n", style="dim")


def fill(counts, room):
    """Share out the cells of a bar; nothing that exists disappears."""
    total = sum(counts)
    cells = [max(1, round(n / total * room)) if n else 0 for n in counts]
    while sum(cells) != room:
        i = max(range(len(cells)), key=lambda k: cells[k])
        cells[i] += 1 if sum(cells) < room else -1
    return cells


# ---------- what he did ----------

def days_done(p):
    """day -> minutes"""
    kinds, out = {c.id: c.kind for c in p.all}, Counter()
    for e in p.log:
        out[e["day"]] += min(e.get("s") or 0, 4 * memory.SECONDS.get(kinds.get(e["id"]), 900)) / 60
    return out


def heat(p, width, weeks=26):
    """A square per day, one column per week, like the green wall of GitHub. It grows from 12 weeks to half a year."""
    done = days_done(p)
    since = (p.today - min(done, default=p.today)).days // 7 + 2
    weeks = max(4, min(weeks, max(12, since), (width - 6) // 2))
    monday = p.today - timedelta(days=p.today.weekday() + 7 * (weeks - 1))
    head = [" "] * (2 * weeks + 3)
    for w in range(weeks):
        d = monday + timedelta(days=7 * w)
        if (d.day <= 7 or w == 0) and all(x == " " for x in head[max(0, 2 * w - 1):2 * w + 3]):
            head[2 * w:2 * w + 3] = f"{d:%b}"
    t = Text(no_wrap=True)
    t.append("     " + "".join(head).rstrip() + "\n", style="dim")
    for i in range(7):
        t.append(f" {'Mo Tu We Th Fr Sa Su'.split()[i]}  ", style="dim")
        for w in range(weeks):
            d = monday + timedelta(days=7 * w + i)
            if d > p.today:
                break
            m = done.get(d)
            t.append(("·" if m is None else "░" if m < 3 else "▒" if m < 8 else "▓" if m < 16 else "█") + " ",
                     style="dim" if m is None else "bold" if d == p.today else "")
        t.append("\n")
    return t


def weeks_known(p, weeks=8):
    """Remembered % of the last weeks, None for a week without old cards."""
    monday = p.today - timedelta(days=p.today.weekday())
    out = []
    for w in reversed(range(weeks)):
        a = monday - timedelta(days=7 * w)
        right, asked = memory.remembered(p.log, a, a + timedelta(days=7))
        out.append(right / asked if asked else None)
    return out


def did(p, width, readable=str, last=6):
    """The wall of days, remembered % per week, the mistake letters and the last answers."""
    t = heat(p, width)
    if not p.log:
        return t.append(" Every day with a review gets a square. The first one is yours today.\n", style="dim")
    known = weeks_known(p)
    if any(k is not None for k in known):
        line = "".join("·" if k is None else SPARK[min(7, int(max(0, k - 0.5) / 0.5 * 7.99))] for k in known)
        latest = next(k for k in reversed(known) if k is not None)
        t.append(f" remembered  {line}  {100 * latest:.0f} %  ")
        t.append("(8 weeks, aim 90)\n" if width >= 46 else "\n", style="dim")
    letters = Counter(e["why"] for e in p.log if e.get("why") and e["day"] > p.today - timedelta(days=56))
    for k, n in letters.most_common(3):
        t.append(f" {k} {'■' * min(n, 12)} {n}  ")
        t.append(cut(memory.LETTERS[k], width - 10 - min(n, 12)) + "\n", style="dim")
    names = {c.id: c for c in p.all}
    t.append(" last answers\n", style="bold")
    for e in [e for e in reversed(p.log) if e["id"] in names][:last]:
        good = e.get("g", 0) > 1 or e.get("mark") == "ok"
        word = GRADES[e["g"]] if "g" in e else {"ok": "solved", "hint": "hint", "fail": "missed"}[e["mark"]]
        t.append(f" {e['day']:%b %d} {'✓' if good else '×'} {word:<6} ", style="" if good else "bold")
        t.append(cut(readable(names[e["id"]].q), width - 18) + "\n", style="dim")
    return t


def headline(p, rest, reminder=""):
    """The one line on top."""
    levels = Counter(memory.level(p, c) for c in p.all if c.kind != "problem")
    n = memory.streak(p, rest)
    right, asked = memory.remembered(p.log, p.today - timedelta(days=27), p.today + timedelta(days=1))
    t = Text(no_wrap=True)
    t.append(f" {p.words + f' · {p.minutes} min' if p.words else 'nothing due'} ", style="reverse bold")
    for x in (f"streak {n} day{'s' * (n != 1)}", f"{levels['strong']} strong", f"{levels['learning']} learning",
              f"{levels['weak']} weak" if levels["weak"] else "", f"remembered {100 * right // asked} %" if asked else "", reminder):
        if x:
            t.append(f"  │  {x}")
    return t
