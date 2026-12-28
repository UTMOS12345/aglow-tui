#!/usr/bin/env python3
"""Run the tests of Aglow and of its plugins, several at a time:

    uv run --all-extras run_tests.py              all of them
    uv run --all-extras run_tests.py memory ib    only files and plugins with these words

Every test writes into a temporary folder. Your notes and settings are not read.
"""

import ast
import importlib.util
import os
import re
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

SYSTEM = Path(__file__).resolve().parent / "system"
sys.path.insert(0, str(SYSTEM))
import machine  # noqa: E402

PIECE = 14_000          # a bigger file is tested in several parts at the same time (bytes for one part)


def part(file, i, n):
    """Every n-th test of one file, in this process."""
    sys.path[:0] = [str(SYSTEM), str(file.parent)]
    os.chdir(SYSTEM)

    def flat(suite):
        for x in suite:
            yield from flat(x) if isinstance(x, unittest.TestSuite) else [x]
    tests = list(flat(unittest.defaultTestLoader.loadTestsFromName(file.stem)))[i::n]
    result = unittest.TextTestRunner(verbosity=0).run(unittest.TestSuite(tests))
    return 0 if result.wasSuccessful() else 1


def cannot_run(plugin):
    """Why the tests of this plugin can't run here: another system, or something it needs is not there."""
    needs = tomllib.loads((plugin / "plugin.toml").read_text(encoding="utf-8")).get("needs", {})
    needs = {**needs, **needs.get(machine.SYSTEM, {})}
    if machine.SYSTEM not in needs.get("systems", [machine.SYSTEM]):
        return "it does not work on this system"
    gone = [p for p in needs.get("programs", []) if not machine.installed(p)] + [p for p in needs.get("packages", []) if not importlib.util.find_spec(p)]
    return "missing " + ", ".join(gone) if gone else ""


def main(words):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")           # Windows: an error with a ✓ in it must be shown, too
    away = {d: why for d in SYSTEM.glob("plugins/*") if (d / "plugin.toml").exists() and (why := cannot_run(d))}
    files = [f for f in [*SYSTEM.glob("test_*.py"), *SYSTEM.glob("plugins/*/tests/test_*.py")]
             if (not words or any(w in f.relative_to(SYSTEM).as_posix() for w in words)) and not any(d in f.parents for d in away)]
    for d, why in away.items():
        print(f"the tests of the plugin {d.name} are left out: {why}")
    if not files:
        print("no test file with " + " or ".join(words))
        return 1
    jobs = []
    for f in files:
        tests = sum(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef)) and x.name.startswith("test") for x in ast.walk(ast.parse(f.read_text(encoding="utf-8"))))
        n = max(1, min(6, f.stat().st_size // PIECE + 1, tests))
        jobs += [(f, i, n) for i in range(n)]
    jobs.sort(key=lambda j: -j[0].stat().st_size / j[2])
    t0, ran, skipped, bad = time.time(), 0, 0, []
    tempfile.tempdir = os.path.realpath(tempfile.gettempdir())             # Windows: the long name, not C:\\Users\\ALEXAN~1
    with tempfile.TemporaryDirectory(prefix="aglow-tests-", ignore_cleanup_errors=True) as tmp, ThreadPoolExecutor(max(2, (os.cpu_count() or 4) * 2 // 3)) as pool:
        env = {**os.environ, "AGLOW_HOME": f"{tmp}/notes", "AGLOW_CONFIG": f"{tmp}/config", "AGLOW_STATE": f"{tmp}/state", **dict.fromkeys(("TMPDIR", "TEMP", "TMP"), tempfile.tempdir)}
        env.pop("AGLOW_TUI_CONFIG", None)

        def run(job):
            f, i, n = job
            t = time.time()
            try:
                r = subprocess.run([sys.executable, "-X", "utf8", "-W", "ignore", __file__, "--part", str(f), str(i), str(n)], env=env, capture_output=True, text=True, timeout=300, encoding="utf-8")
                return job, r.returncode, r.stdout + r.stderr, time.time() - t
            except subprocess.TimeoutExpired:
                return job, 1, "stopped after 300 s", 300
        for (f, i, n), code, out, took in pool.map(run, jobs):
            ran += int((re.findall(r"^Ran (\d+) test", out, re.M) or [0])[-1])
            skipped += int((re.findall(r"skipped=(\d+)", out) or [0])[-1])
            if code:
                bad.append(f.stem)
                print(f"\n=== {f.relative_to(SYSTEM)}\n{out[-6000:]}")
    print(f"{ran} tests in {len(files)} files, {time.time() - t0:.0f} s" + (f", {skipped} skipped" if skipped else "")
          + (f"\nFAILED: {', '.join(sorted(set(bad)))}" if bad else "\nall passed"))
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--part"]:
        sys.exit(part(Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])))
    sys.exit(main(sys.argv[1:]))
