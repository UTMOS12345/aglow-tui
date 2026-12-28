#!/usr/bin/env python3
"""The agent changes Aglow's own program, safely: in a copy, tested, and merged only after his y.

    start   git worktree next to this one (<folder>-agent) on a new branch agent/<task>, made from Aglow's main branch
    check   all tests run in the sandbox (no network, home folder hidden); the result belongs to exactly this state of the files
    merge   commit in the copy, merge into Aglow's checkout, remove the copy. Refused when the tests did not pass for this
            state, or when Aglow has uncommitted changes in the same files
    drop    remove the copy; the branch stays as refs/aglow/dropped/<branch> so that nothing is lost by mistake
"""

import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine  # noqa: E402
import worker  # noqa: E402

HOME = Path.home()
MAIN = Path(__file__).resolve().parents[1]
FOLDER = MAIN.with_name(MAIN.name + "-agent")
PARTS = 4                 # so many test files run at the same time
LIMIT = 300               # seconds for all tests


class Refused(Exception):
    pass


def git(folder, *args, check=True):
    r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=120, encoding="utf-8")
    if check and r.returncode:
        raise Refused(f"git {args[0]}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout.rstrip("\n")


class Copy:
    def __init__(self, main, folder, branch):
        self.main, self.folder, self.branch = Path(main), Path(folder), branch
        self.passed = None                       # the tree that passed the tests
        self.untested = []                       # test files that can't run in the sandbox (they need LaTeX or a sandbox of their own)

    @classmethod
    def open(cls, task, main=None, folder=None):
        if why := machine.no_sandbox():
            raise Refused(f"{why}, and a change of Aglow must pass its tests first")
        main, folder = Path(main or MAIN), Path(folder or FOLDER)
        if folder.exists():
            branch = git(folder, "rev-parse", "--abbrev-ref", "HEAD")
            if not branch.startswith("agent/"):
                raise Refused(f"{folder} exists and is not mine")
            return cls(main, folder, branch)     # go on where a closed dashboard left it
        name = re.sub(r"[^a-z0-9]+", "-", task.lower())[:40].strip("-") or "change"
        branch = f"agent/{datetime.now():%m%d-%H%M}-{name}"
        git(main, "worktree", "add", "-q", "-b", branch, str(folder), "HEAD")
        return cls(main, folder, branch)

    def tree(self):
        """An id of the files as they are now (tracked and new)."""
        git(self.folder, "add", "-A")
        return git(self.folder, "write-tree")

    def stat(self):
        git(self.folder, "add", "-A")
        return git(self.folder, "diff", "--cached", "--stat", self.base()) or "no change"

    def base(self):
        return git(self.folder, "merge-base", "HEAD", git(self.main, "rev-parse", "HEAD"))

    def tested(self):
        return self.passed is not None and self.passed == self.tree()

    @staticmethod
    def words(file):
        """What `python -m unittest` needs for a test file; the tests of a plugin stand in its own folder."""
        return file.stem if file.parent.name == "system" else f"discover -s plugins/{file.parents[1].name}/tests -p {file.name}"

    def check(self, cancelled=lambda: False):
        tree = self.tree()
        files = sorted([*(self.folder / "system").glob("test_*.py"), *(self.folder / "system/plugins").glob("*/tests/test_*.py")], key=lambda f: -f.stat().st_size)
        if not files:
            raise Refused("no tests found in system/")
        python, reads = "python3", []
        venv = self.main / ".venv"
        if (venv / "bin/python").exists():       # with Textual: the screens are tested too
            python, reads = str(venv / "bin/python"), [str(venv), str((venv / "bin/python").resolve().parents[1])]
            reads += [str(p) for p in {Path(l.split("=", 1)[1].strip()).parent for l in (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines() if l.startswith("home")}]
        job = {"workdir": str(self.folder), "read_dirs": list(dict.fromkeys(reads))}

        def run(file):
            if cancelled():
                return 1, "stopped by him"
            # each file in its own process: one file's fakes can't break another one
            where = f"{python} -W ignore -m unittest {self.words(file)}"
            cmd = f"export HOME=$(mktemp -d) PYTHONDONTWRITEBYTECODE=1; cd system && {where} 2>&1 | tail -n 40"       # /tmp of the sandbox: nothing they write stays
            try:
                r = subprocess.run(worker.sandbox_cmd(cmd, job), capture_output=True, text=True, timeout=LIMIT, encoding="utf-8")
            except subprocess.TimeoutExpired:
                return 1, f"stopped after {LIMIT} s: {file.stem}"
            return r.returncode, r.stdout + r.stderr
        with ThreadPoolExecutor(PARTS) as pool:
            results = list(pool.map(run, files))
        n = sum(int(m[1]) for _, out in results for m in [re.search(r"Ran (\d+) test", out)] if m)
        bad = [out for code, out in results if code]
        if bad:
            return f"tests FAILED ({n} ran). Fix this, then check again:\n" + "\n".join(b[-2500:] for b in bad)
        if self.tree() != tree:
            left = git(self.folder, "diff", "--name-only", tree, self.tree()).splitlines()
            return f"the tests passed, but they changed files in the copy: {', '.join(left[:6])}. Tests must write into a temp folder; remove these files, then check again"
        self.passed = tree
        self.untested = sorted(self.words(f) for f, (_, out) in zip(files, results) if re.search(r"Ran 0 tests", out))
        return f"{'all ' * (not self.untested)}{n} tests passed\n{self.stat()}{self.gap()}"

    def gap(self):
        """What nobody has tested yet; he must see it before he says y."""
        if not self.untested:
            return ""
        return (f"\nNOT tested, these can't run in the sandbox: {', '.join(self.untested)}. After the merge: "
                f"cd {MAIN}/system && " + " && ".join(f"python3 -m unittest {x}" for x in self.untested))

    def merge(self):
        if not self.tested():
            raise Refused("run check first: only a tested change goes into Aglow")
        git(self.folder, "add", "-A")
        if git(self.folder, "status", "--porcelain"):
            title = self.branch.split("/", 1)[1].split("-", 2)[-1].replace("-", " ").capitalize()
            git(self.folder, "commit", "-q", "-m", f"{title}\n\nMade by the Aglow agent in the chat, tested, approved by hand.")
        changed = set(git(self.folder, "diff", "--name-only", self.base(), "HEAD").splitlines())
        if not changed:
            raise Refused("nothing changed in the copy")
        dirty = {l[3:].strip('"') for l in git(self.main, "status", "--porcelain").splitlines()}
        if both := changed & dirty:
            raise Refused(f"Aglow has changes that are not committed in the same files: {', '.join(sorted(both)[:5])}. Commit them first")
        r = subprocess.run(["git", "-C", str(self.main), "merge", "--no-edit", self.branch], capture_output=True, text=True, timeout=120, encoding="utf-8")
        if r.returncode:
            subprocess.run(["git", "-C", str(self.main), "merge", "--abort"], capture_output=True, timeout=60)
            raise Refused("Aglow changed in the same lines meanwhile; nothing was merged")
        self.remove()
        git(self.main, "branch", "-d", self.branch, check=False)
        return f"merged into Aglow: {', '.join(sorted(changed)[:8])}. Restart the dashboard (q, then aglow) to see it.{self.gap()}"

    def drop(self):
        git(self.folder, "add", "-A")
        if git(self.folder, "status", "--porcelain"):
            git(self.folder, "commit", "-q", "-m", "dropped by hand")
        git(self.main, "update-ref", f"refs/aglow/dropped/{self.branch.split('/', 1)[1]}", self.branch)
        self.remove()
        git(self.main, "branch", "-D", self.branch, check=False)
        return "the copy is gone; Aglow was not changed"

    def remove(self):
        git(self.main, "worktree", "remove", "--force", str(self.folder))
