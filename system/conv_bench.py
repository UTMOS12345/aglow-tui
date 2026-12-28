#!/usr/bin/env python3
"""Test set of the note converter: varied samples with known correct results, scored the same way every time.

    aglow convert bench [names]          run the samples (local Qwen only, no web, nothing is filed) and compare with the last run
    aglow convert bench --fast [names]   without the fact checks, which take most of the time: after a change of a prompt
    aglow convert bench --show           the last results again
    aglow convert bench --reader local   how well a page reader copies pages whose correct text is known (see conv_readers.py)

A sample is a folder in system/samples/ (made by Claude) or samples/ in your notes folder (your own): input files + expected.json.
Without expected.json only the general checks run: it is read, written, keeps the numbers, and has no format errors.
expected.json: type, notes [min, max], titles [patterns], keep ["a|b" = one of them], absent, find [patterns], order [patterns],
dates (2026-10-12), rows (table rows with numbers), warn [words in the warnings], disputed / not_disputed [patterns], together [[...]], reader, min_chars
"""

import json
import re
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conv_common as cc  # noqa: E402
import conv_layout        # noqa: E402
import conv_types         # noqa: E402
import conv_write         # noqa: E402

OURS, HIS = Path(__file__).resolve().parent / "samples", cc.aglow.place.DATA / "samples"
AT_ONCE = 2


def samples(names=()):
    found = [d for root in (OURS, HIS) if root.is_dir() for d in sorted(root.iterdir()) if d.is_dir() and not d.name.startswith((".", "_"))]
    return [d for d in found if not names or any(n.lower() in d.name.lower() for n in names)]


def even(text):
    """For comparing: kinds of spaces, quotes, dashes and LaTeX spacing do not matter."""
    text = re.sub(r"\\[,;:! ]|\\(?:mathrm|text|operatorname|left|right)\b|[{}$*`]|~", "", conv_types.flat(text).replace("\\_", "_"))
    return " ".join(re.sub(r"(?<=\d)[\u00a0\u202f\u2009](?=\d)", " ", text).split()).lower()


def has(text, choice):
    """One of "a|b". A bare number must stand alone: 5 is not in 15 or 5.1."""
    flat = even(text)
    for x in choice.split("|"):
        x = even(x)
        if re.fullmatch(r"[\d.,]+", x):
            if re.search(rf"(?<![\d.]){re.escape(x)}(?![\d]|\.\d)", flat):
                return True
        elif x and x in flat:
            return True
    return False


def convert(sample, work, chat, web=False, facts=True):
    """The real stages without budget, staging or web. Returns {"notes", "read", "warnings"}."""
    import conv_check
    import conv_format
    import conv_read
    import convert as c
    files = [f for f in c.source_files(sample) if f.name not in ("expected.json", "read.json")]
    ready = cc.read_json(sample / "read.json")
    read = ready or conv_read.read_job(files, work, read_pages=lambda images, where: [])
    if not read["blocks"]:
        raise RuntimeError("nothing could be read (handwriting needs a reader, see --reader)")
    result = conv_write.write_job(read, hint=sample.name.replace("-", " "), chat=chat, find=lambda q, k: [])
    for i, n in enumerate(result["notes"]):
        n["body"] = conv_format.fix(n["body"])
        c.same_layout(result, i)
        if facts and n["type"] not in conv_types.NO_CLAIMS:
            r = conv_check.check_note(n["body"], work / f"check-{i}", chat=chat, web=web, solution=n["type"] == "problems" and bool(n.get("unit")))
            n.update(body=conv_format.fix(r["md"]), claims=r["claims"])
            n["warnings"] += r["warnings"]
        n["errors"] = [m for _, level, m in conv_format.lint(n["body"], {t["title"] for t in result["notes"]} | {Path(f).name for f in n["figures"]})
                       if level == "error"]
        (work / f"{n['title']}.md").write_text(n["body"], encoding="utf-8")
    return {"notes": result["notes"], "read": read, "warnings": read["warnings"] + result["warnings"]}


def judge(out, want, facts=True):
    """[(what was tested, True/False)]. facts=False: the facts were not checked, so nothing is said about them."""
    notes, source = out["notes"], "\n".join(conv_write.undated(b["text"]) for b in out["read"]["blocks"])
    text = "\n\n".join(f"{n['title']}\n{n['body']}" for n in notes)
    plain = re.sub(r"(?m)^\[\^[^\]]+\]:.*$|\[\^[^\]]+\]", "", text)
    said = " ".join(w for n in notes for w in n["warnings"])
    boxes = [m[0] for m in re.finditer(r"(?m)^> ?\[!warning\] Disputed.*(?:\n>.*)*", text)]
    about = " ".join(next(iter(re.findall(r"About: (.*)", b)), b) for b in boxes)
    tests = [("no format errors", not any(n["errors"] for n in notes)),
             ("at most a tenth of the numbers missing", len(conv_write.missing(source, plain)) <= max(1, len(conv_write.numbers(source)) // 10))]
    if want.get("type"):
        tests.append((f"type is {want['type']}", all(n["type"] == want["type"] for n in notes)))
    if want.get("notes"):
        a, b = want["notes"]
        tests.append((f"{a} note(s)" if a == b else f"{a}–{b} notes", a <= len(notes) <= b))
    tests += [(f"title {p}", any(re.search(p, n["title"]) for n in notes)) for p in want.get("titles", [])]
    tests += [(f"has “{x.strip()[:50]}”", has(plain, x)) for x in want.get("keep", [])]
    tests += [(f"without “{x}”", x.lower() not in text.lower()) for x in want.get("absent", [])]
    tests += [(f"finds {p[:50]}", bool(re.search(p, text))) for p in want.get("find", [])]
    tests += [(f"date {d}", any(d in n.get("date", []) for n in notes)) for d in want.get("dates", [])]
    if want.get("order"):
        at = [m.start() if (m := re.search(p, text, re.I)) else None for p in want["order"]]
        tests.append(("in the right order", None not in at and at == sorted(at)))
    if want.get("rows"):
        tests.append((f"{want['rows']} table rows", conv_types.table_rows(text) >= want["rows"]))
    tests += [(f"warns: {w}", w in said) for w in want.get("warn", [])]
    if facts:
        tests += [(f"sees the mistake {p}", bool(re.search(p, about))) for p in want.get("disputed", [])]
        tests += [(f"no false alarm {p}", not re.search(p, about)) for p in want.get("not_disputed", [])]
    tests += [(f"together: {', '.join(g)}", any(all(has(n["body"], x) for x in g) for n in notes)) for g in want.get("together", [])]
    if want.get("reader"):
        tests.append((f"read by {want['reader']}", all(want["reader"] in b["reader"] for b in out["read"]["blocks"])))
    if want.get("min_chars"):
        tests.append(("not cut short", len(plain) >= want["min_chars"]))
    return tests


def one(sample, base, chat, facts=True):
    want, work, t0 = cc.read_json(sample / "expected.json", {}) or {}, base / sample.name, time.time()
    work.mkdir(parents=True, exist_ok=True)
    try:
        out = convert(sample, work, chat, facts=facts)
        tests, types = judge(out, want, facts), sorted({n["type"] for n in out["notes"]})
    except Exception as e:                          # a sample that breaks is a result, too
        tests, types = [(f"runs without an error ({type(e).__name__}: {str(e)[:120]})", False)], []
    return {"name": sample.name, "about": want.get("about", "his own sample"), "types": types, "seconds": round(time.time() - t0),
            "passed": sum(ok for _, ok in tests), "tests": len(tests), "failed": [what for what, ok in tests if not ok]}


def table(run, before=None):
    old = {s["name"]: s for s in (before or {}).get("samples", [])}
    lines = [f"{'Sample':22} {'Score':>7}  {'Last':>7}  {'Type':9} {'Time':>5}  What it is"]
    for s in run["samples"]:
        b = old.get(s["name"])
        lines.append(f"{s['name'][:22]:22} {s['passed']:>3}/{s['tests']:<3}  {f'{b['passed']}/{b['tests']}' if b else '–':>7}  "
                     f"{', '.join(s['types'])[:9]:9} {s['seconds']:>4}s  {s['about']}")
        lines += [f"{'':24}✗ {f}" for f in s["failed"]]
    a, b = sum(s["passed"] for s in run["samples"]), sum(s["tests"] for s in run["samples"])
    lines.append(f"\n{a} of {b} checks passed ({100 * a / max(1, b):.0f} %)")
    if before and old:
        both = [s for s in run["samples"] if s["name"] in old]
        diff = sum(s["passed"] for s in both) - sum(old[s["name"]]["passed"] for s in both)
        lines[-1] += f", {diff:+d} against the run of {before['when'][:16].replace('T', ' ')}"
    return "\n".join(lines)


def runs():
    return [r for r in map(cc.read_json, sorted((cc.STATE / "bench").glob("*/result.json"))) if r]


def run(names=(), chat=None, log=lambda s: print(s, flush=True), facts=True):
    import qwen
    todo = samples(names)
    if not todo:
        raise cc.Refused("no such sample; there are: " + ", ".join(d.name for d in samples()))
    before = next((r for r in reversed(runs()) if len(r["samples"]) >= len(todo) and r.get("facts", True) == facts), None)
    base = cc.STATE / "bench" / f"{datetime.now():%Y%m%d-%H%M%S}"
    base.mkdir(parents=True)

    def go(d):
        r = one(d, base, chat or qwen.chat, facts)
        log(f"  {r['name']}: {r['passed']}/{r['tests']} in {r['seconds']}s")
        return r
    with ThreadPoolExecutor(AT_ONCE) as pool:
        result = {"when": datetime.now().isoformat(timespec="seconds"), "facts": facts, "samples": list(pool.map(go, todo))}
    cc.write_json(base / "result.json", result)
    for old in sorted((cc.STATE / "bench").iterdir())[:-12]:      # our own folders with test output
        shutil.rmtree(old, ignore_errors=True)
    return table(result, before)


def main(argv):
    if "--reader" in argv:
        import conv_readers
        print(conv_readers.bench(argv[argv.index("--reader") + 1] if argv[-1] != "--reader" else "local"))
        return 0
    if "--show" in argv:
        old = runs()
        print(table(old[-1], old[-2] if len(old) > 1 else None) if old else "no run yet: aglow convert bench")
        return 0
    try:
        print("\n" + run([a for a in argv if not a.startswith("-")], facts="--fast" not in argv))
    except cc.Refused as e:
        print(f"refused: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
