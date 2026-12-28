#!/usr/bin/env python3
"""Brain search v0: keyword search over all Aglow notes, ranked with BM25. Pure standard library.

    aglow search flipflop inductor
    search.py flipflop inductor
"""

import fnmatch
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qwen  # noqa: E402  (for the privacy rule)

STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "is", "are", "was", "be",
        "it", "this", "that", "with", "as", "at", "by", "from", "not", "no", "but", "if", "so",
        "do", "does", "i", "you", "my", "your", "we"}

NO_TEXT = {"node_modules", "__pycache__", "venv"}
MAX_BYTES = 2_000_000  # files larger than this are skipped
K1, B = 1.5, 0.75
WORD = re.compile(r"[^\W_]+", re.UNICODE)


def tokenize(text):
    """Lowercase words (letters or digits, any language), no stopwords, no 1-letter words."""
    return [w for w in WORD.findall(text.lower()) if len(w) >= 2 and w not in STOP]


def iter_docs(roots, skip=()):
    """Yield .md/.txt files under roots, skipping dot-folders, folders named in skip (old plans,
    archives), big files and private paths."""
    skip = set(skip)
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in skip]
            for d in list(dirnames):
                if qwen.is_private(Path(dirpath) / d):
                    dirnames.remove(d)
            for name in filenames:
                path = Path(dirpath) / name
                if not name.lower().endswith((".md", ".txt")):
                    continue
                try:
                    if path.stat().st_size > MAX_BYTES:
                        continue
                except OSError:
                    continue
                if qwen.is_private(path):
                    continue
                yield path


def grep(root, pattern, glob=None, per_file=5, limit=80, seconds=30):
    """["file:line: text"] for a regex in all text files under root. Small letters find big ones, too. Hidden and private folders
    are not entered. Slower than ripgrep, but there on every computer."""
    flags = 0 if any(c.isupper() for c in pattern) else re.I
    try:
        wanted = re.compile(pattern, flags)
    except re.error:
        wanted = re.compile(re.escape(pattern), flags)
    root, out, end = Path(root), [], time.monotonic() + seconds

    def files():
        if root.is_file():
            yield root
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in NO_TEXT and not qwen.is_private(Path(folder) / d))
            yield from (Path(folder) / n for n in sorted(names) if not n.startswith("."))
    for f in files():
        if len(out) >= limit or time.monotonic() > end:
            break
        if glob and not (fnmatch.fnmatch(f.name, glob) or f.is_relative_to(root) and fnmatch.fnmatch(f.relative_to(root).as_posix(), glob)):
            continue
        try:
            if f.stat().st_size > MAX_BYTES or qwen.is_private(f) or b"\0" in (data := f.read_bytes())[:8000]:
                continue
        except OSError:
            continue
        hits = [f"{f}:{n}:{line[:200]}" for n, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1) if wanted.search(line[:2000])]
        out += hits[:per_file]
    return out[:limit]


def snippet(path_text, terms):
    """The line with the most query terms, stripped, cut to 160 chars; '' if no line matches."""
    best, best_hits = "", 0
    for line in path_text.splitlines():
        line = line.strip()
        if not line:
            continue
        hits = sum(1 for t in terms if t in line.lower())
        if hits > best_hits:
            best, best_hits = line, hits
    if not best:
        return ""
    return best if len(best) <= 160 else best[:159] + "…"


class Index:
    """BM25 index over a list of file paths."""

    def __init__(self, paths):
        self.docs = []  # (path, length, Counter of terms)
        self.df = Counter()
        for path in paths:
            try:
                text = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            counts = Counter(tokenize(text))
            # title boost: the file name counts as 3 extra copies of its tokens
            stem = Path(path).stem
            title = Counter()
            for part in re.split(r"[_\-\s]+", stem):
                title.update(tokenize(part))
            for term, n in title.items():
                counts[term] += 3 * n
            length = sum(counts.values())
            self.docs.append((Path(path), length, counts))
            for term in counts:
                self.df[term] += 1
        self.avg_len = (sum(d[1] for d in self.docs) / len(self.docs)) if self.docs else 0.0

    def search(self, query, k=10):
        terms = tokenize(query)
        if not terms or not self.docs:
            return []
        n = len(self.docs)
        scores = []
        for path, length, counts in self.docs:
            score = 0.0
            for term in terms:
                tf = counts.get(term, 0)
                if not tf:
                    continue
                df = self.df.get(term, 0)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / self.avg_len))
            if score > 0:
                scores.append((score, path))
        scores.sort(key=lambda x: -x[0])
        out = []
        for score, path in scores[:k]:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            out.append((score, path, snippet(text, terms)))
        return out


def main():
    t0 = time.time()
    query = " ".join(sys.argv[1:])
    import aglow
    conf = aglow.load_config()["search"]
    roots = [aglow.place.expand(r) for r in conf["roots"]]
    index = Index(iter_docs(roots, conf.get("skip", ())))
    results = index.search(query, k=10)
    if not results:
        print("no results")
    else:
        for score, path, snip in results:
            print(f"{score:.1f}  {path.expanduser().as_posix().replace(str(Path.home()), '~')}  — {snip}")
    print(f"{len(index.docs)} documents, search took {time.time() - t0:.2f}s")


if __name__ == "__main__":
    main()