#!/usr/bin/env python3
"""Brain search v1: search notes by meaning (local embeddings via Ollama) mixed with BM25 keywords.

    aglow index                 build / update the embedding index (only changed files are re-embedded)
    aglow search <words>        hybrid search (meaning + keywords); falls back to keywords if Ollama is down
    embed.py --semantic <words> meaning only (for testing)

Everything stays on this machine: Ollama on 127.0.0.1:11434, model `nomic-embed-text`.
Private folders are never read (same rules as search.py).
"""

import base64
import json
import math
import re
import sys
import time
import urllib.request
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow   # noqa: E402  (safe writing)
import machine  # noqa: E402  (locks)
import qwen    # noqa: E402  (STATE folder, privacy rules)
import search  # noqa: E402  (file walking, BM25)

OLLAMA = "http://127.0.0.1:11434"
MODEL = "nomic-embed-text"
INDEX = qwen.STATE / "embed-index.json"
CHUNK = 900        # characters per chunk (about 200 tokens)
BATCH = 32
RRF_K = 60         # reciprocal-rank fusion constant
FRONTMATTER = re.compile(r"\A---\n.*?\n---\n", re.S)


# ---------- chunks ----------

def chunks(text):
    """Split a note into chunks of up to CHUNK chars on paragraph boundaries.
    Returns [(first line number, chunk text)]. Frontmatter is dropped; headings start new chunks."""
    m = FRONTMATTER.match(text)
    offset = text[:m.end()].count("\n") if m else 0
    body = text[m.end():] if m else text
    out, cur, cur_line = [], [], None
    line_no = offset
    for para in re.split(r"(\n\s*\n)", body):
        n_lines = para.count("\n")
        if not para.strip():
            line_no += n_lines
            continue
        starts_heading = para.lstrip().startswith("#")
        size = sum(len(p) for p in cur)
        if cur and (size + len(para) > CHUNK or starts_heading):
            out.append((cur_line, "".join(cur).strip()))
            cur, cur_line = [], None
        if cur_line is None:
            cur_line = line_no + 1
        while len(para) > CHUNK:  # one huge paragraph (a table, code): hard split
            out.append((cur_line, para[:CHUNK].strip()))
            para = para[CHUNK:]
        cur.append(para + "\n\n")
        line_no += n_lines
    if cur:
        out.append((cur_line, "".join(cur).strip()))
    return [(ln, c) for ln, c in out if len(c) >= 20]


# ---------- vectors ----------

def pack(vec):
    return base64.b64encode(array("f", vec).tobytes()).decode()


def unpack(s):
    a = array("f")
    a.frombytes(base64.b64decode(s))
    return a


def normalize(vec):
    n = sum(x * x for x in vec) ** 0.5 or 1.0
    return [x / n for x in vec]


def dot(a, b):
    return math.sumprod(a, b)


def embed(texts, kind="document", post=None):
    """Embed texts with Ollama. nomic-embed-text wants a task prefix. Returns normalized vectors."""
    prefix = "search_query: " if kind == "query" else "search_document: "
    post = post or _post
    out = []
    for i in range(0, len(texts), BATCH):
        batch = [prefix + t for t in texts[i:i + BATCH]]
        out += [normalize(v) for v in post({"model": MODEL, "input": batch, "truncate": True})["embeddings"]]
    return out


def _post(body):
    req = urllib.request.Request(OLLAMA + "/api/embed", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)


def available():
    if not machine.listens(int(OLLAMA.rsplit(":", 1)[1])):
        return False
    try:
        with urllib.request.urlopen(OLLAMA + "/api/version", timeout=2):
            return True
    except OSError:
        return False


# ---------- index ----------

def load(path=None):
    path = path or INDEX
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("model") == MODEL and data.get("version") == 1:
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "model": MODEL, "files": {}}


def save(data, path=None):
    path = Path(path or INDEX)
    path.parent.mkdir(parents=True, exist_ok=True)
    aglow.write_safe(path, json.dumps(data))


def update(roots, skip=(), path=None, post=None, log=None):
    """Re-embed only new or changed files; drop files that are gone. Returns (index, n_embedded_files).
    One program at a time: a second one waits, then finds the work done instead of doing it again."""
    lock_file = Path(path or INDEX).with_suffix(".lock")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with machine.locked(lock_file):                # the TUI, the night shift and the converter can overlap
        return _update(roots, skip, path, post, log)


def _update(roots, skip, path, post, log):
    data = load(path)
    files = data["files"]
    seen, todo = set(), []
    for p in search.iter_docs(roots, skip):
        key = str(p)
        seen.add(key)
        try:
            st = p.stat()
        except OSError:
            continue
        old = files.get(key)
        if old and old["mtime"] == st.st_mtime and old["size"] == st.st_size:
            continue
        todo.append((key, p, st))
    for key in [k for k in files if k not in seen]:
        del files[key]
    for n, (key, p, st) in enumerate(todo, 1):
        text = p.read_text(encoding="utf-8", errors="replace")
        parts = chunks(text)
        vecs = embed([f"{p.stem}\n{c}" for _, c in parts], "document", post) if parts else []
        files[key] = {"mtime": st.st_mtime, "size": st.st_size,
                      "chunks": [{"line": ln, "text": c[:300], "vec": pack(v)} for (ln, c), v in zip(parts, vecs)]}
        if log and (n % 25 == 0 or n == len(todo)):
            log(f"embedded {n}/{len(todo)} files")
            save(data, path)  # keep progress if stopped half way
    if todo or len(files) != len(seen):
        save(data, path)
    return data, len(todo)


def flat(data):
    """All chunks as [(Path, line, text, vector)] with vectors unpacked once."""
    return [(Path(key), c["line"], c["text"], unpack(c["vec"]))
            for key, f in data["files"].items() for c in f["chunks"]]


def semantic(query, data, k=10, post=None, vecs=None):
    """Best chunk per file by cosine similarity: [(score, Path, line, snippet)]."""
    q = embed([query], "query", post)[0]
    best = {}
    for path, line, text, v in (vecs if vecs is not None else flat(data)):
        s = dot(q, v)
        if s > best.get(path, (-2,))[0]:
            best[path] = (s, line, text)
    ranked = sorted(best.items(), key=lambda kv: -kv[1][0])[:k]
    return [(s, path, line, snip) for path, (s, line, snip) in ranked]


def fuse(sem, kw, k=10):
    """Reciprocal-rank fusion of semantic [(score, Path, line, snip)] and BM25 [(score, Path, snip)] results.
    Returns [(fused score, Path, snippet, how)] where how is 'meaning', 'words' or 'both'."""
    score, snip, how = {}, {}, {}
    for rank, (_, p, line, s) in enumerate(sem):
        score[p] = score.get(p, 0) + 1 / (RRF_K + rank + 1)
        snip[p] = " ".join(s.split())[:160]
        how[p] = "meaning"
    for rank, (_, p, s) in enumerate(kw):
        score[p] = score.get(p, 0) + 1 / (RRF_K + rank + 1)
        if s:
            snip[p] = s
        how[p] = "both" if p in how else "words"
    ranked = sorted(score, key=lambda p: -score[p])[:k]
    return [(score[p] * 1000, p, snip.get(p, ""), how[p]) for p in ranked]


def config():
    conf = aglow.load_config().get("search", {})
    return [aglow.place.expand(r) for r in conf.get("roots", [])], conf.get("skip", ())


class Searcher:
    """Keeps the BM25 index and the unpacked vectors in memory (the TUI reuses one); refreshes after max_age s."""

    def __init__(self, roots=None, skip=None, max_age=300):
        if roots is None:
            roots, skip = config()
        self.roots, self.skip, self.max_age = roots, tuple(skip or ()), max_age
        self.time, self.note = 0.0, ""

    def refresh(self, force=False):
        if not force and time.time() - self.time < self.max_age:
            return
        self.bm25 = search.Index(search.iter_docs(self.roots, self.skip))
        self.vecs, self.note = None, ""
        if not available():
            self.note = "Ollama is not running: keyword search only"
        else:
            data, n = update(self.roots, self.skip)
            if not data["files"]:
                self.note = "no embedding index yet: run `aglow index`"
            else:
                self.vecs = flat(data)
                self.note = f"re-embedded {n} changed notes" if n else ""
        self.time = time.time()

    def search(self, query, k=10):
        """Meaning + keywords: [(score, Path, snippet, how)]. Falls back to BM25 when Ollama is down."""
        self.refresh()
        kw = self.bm25.search(query, k=30)
        if not self.vecs:
            return [(s, p, snip, "words") for s, p, snip in kw[:k]]
        try:
            sem = semantic(query, None, k=30, vecs=self.vecs)
        except OSError:
            self.note = "Ollama stopped answering: keyword search only"
            return [(s, p, snip, "words") for s, p, snip in kw[:k]]
        return fuse(sem, kw, k)


def hybrid(query, k=10, roots=None, skip=None):
    """One-shot hybrid search. Returns (results, note)."""
    s = Searcher(roots, skip)
    res = s.search(query, k)
    return res, s.note


def main():
    args = sys.argv[1:]
    home = str(Path.home())
    if args[:1] == ["--index"]:
        if not available():
            print("Ollama is not running (systemctl start ollama)")
            return 1
        roots, skip = config()
        t0 = time.time()
        data, n = update(roots, skip, log=print)
        n_chunks = sum(len(f["chunks"]) for f in data["files"].values())
        print(f"index: {len(data['files'])} notes, {n_chunks} chunks · re-embedded {n} · {time.time() - t0:.1f}s")
        return 0
    if args[:1] == ["--semantic"]:
        roots, skip = config()
        data, _ = update(roots, skip)
        for s, p, line, snip in semantic(" ".join(args[1:]), data):
            print(f"{s:.3f}  {str(p).replace(home, '~')}:{line}  — {' '.join(snip.split())[:120]}")
        return 0
    t0 = time.time()
    results, note = hybrid(" ".join(args))
    for s, p, snip, how in results:
        print(f"{s:5.1f} {how:7}  {str(p).replace(home, '~')}  — {snip}")
    if not results:
        print("no results")
    print(f"{note + ' · ' if note else ''}search took {time.time() - t0:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
