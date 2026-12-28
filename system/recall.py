#!/usr/bin/env python3
"""Recall: the whole second brain for the agent. Finds passages (not only files) by meaning and by words.

    recall.py "what did I decide about the slit" [--where engineering] [--since 2026-12-20]

On top of embed.py (vectors) and search.py (BM25):
  passages   the paragraph itself, with file, line, headings and date, so an answer needs no second look
  where      one part of the brain: daily, inbox, sources, cards, plans, chats, and your own under [search.areas]
  dates      since/until, from the file name, the frontmatter or the file's time
  trust      plans and his own notes count more than night drafts, old weekly reports and prompts
  names      open a note by its name, the way [[links]] do
  links      what a note links to and what links to it
  chats      his earlier talks with the agent

A changed note never makes him wait: the old index answers and is renewed in the background.
Private folders are never read (qwen.is_private, as everywhere).
"""

import argparse
import json
import re
import sys
import threading
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow   # noqa: E402
import embed   # noqa: E402
import qwen    # noqa: E402
import search  # noqa: E402

HOME = Path.home()
CHATS = qwen.STATE / "chats"
PASSAGE = 900             # characters of one passage
SEARCH = aglow.load_config().get("search", {})
WHERE = {                 # name -> pieces of the path; your own ones stand under [search.areas] in the settings
    "daily": ["/01_Daily/", "/05_Reviews/"],
    "inbox": ["/00_Inbox/"],
    "sources": ["/04_Sources/"],
    "cards": ["/02_Areas/Memory/"],
    "plans": ["/plans/"],
    **SEARCH.get("areas", {}),
}
TRUST = [                 # the first piece that fits; 1.0 = normal
    *((piece, float(w)) for piece, w in SEARCH.get("trust", {}).items()),
    ("/plans/", 1.2), ("/02_Areas/", 1.15), ("/01_Daily/", 1.05), ("/04_Sources/night/", 0.75), ("/00_Inbox/night-", 0.7), ("/99_System/", 0.7)]
WEEKLY = re.compile(SEARCH["dated_reports"] + r"(\d{4}-\d\d-\d\d)") if SEARCH.get("dated_reports") else None   # of these only the newest counts
DAY = re.compile(r"(?<!\d)(\d{4}-\d\d-\d\d)(?!\d)")
LINK = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")
HEAD = re.compile(r"^(#{1,6})\s+(.*\S)")


class NotFound(Exception):
    pass


def short(path):
    return str(path).replace(str(HOME), "~")


def in_place(path, where):
    """Is this file in that part of the brain? `where` is a name from WHERE, a folder or a piece of the path."""
    if not where:
        return True
    text = Path(path).as_posix()
    pieces = WHERE.get(where.lower().strip())
    if pieces is None:
        pieces = [Path(where).expanduser().as_posix().rstrip("/")]
    return any(p.lower() in text.lower() for p in pieces)


def day_of(path, text=None):
    """The day a note belongs to: its name, its frontmatter, or when the file changed."""
    m = DAY.search(Path(path).stem)
    if not m and text:
        head = embed.FRONTMATTER.match(text)
        m = re.search(r"^(?:date|created):\s*(\d{4}-\d\d-\d\d)", head[0], re.M) if head else None
    if m:
        try:
            return date.fromisoformat(m[1])
        except ValueError:
            pass
    try:
        return date.fromtimestamp(Path(path).stat().st_mtime)
    except OSError:
        return date.min


def trust(path, newest_report=""):
    text = Path(path).as_posix()
    if m := WEEKLY and WEEKLY.search(text):
        return 1.1 if m[1] == newest_report else 0.7          # an old weekly report has old numbers
    return next((w for piece, w in TRUST if piece in text), 1.0)


def trail(text, at):
    """The headings above a line: 'Finance › Cash flow'."""
    out, level = [], 7
    for line, deep, title in reversed([h for h in outline(text) if h[0] <= at]):
        if deep < level:
            level = deep
            out.append(re.sub(r"[*`]", "", title))
    return " › ".join(reversed(out[:3]))


def best_chunk(parts, terms):
    """The chunk that has most of the different words; short words count less."""
    def score(item):
        low = item[1].lower()
        return sum(min(len(t), 8) for t in terms if t in low), -item[0]
    return max(parts, key=score, default=None)


class Brain:
    """One per program: keeps the index in memory."""

    def __init__(self, roots=None, skip=None, max_age=300):
        self.searcher = embed.Searcher(roots, skip, max_age)
        self.busy = threading.Lock()
        self.vault = None

    @property
    def roots(self):
        return self.searcher.roots

    @property
    def note(self):
        return self.searcher.note

    # ---------- the index ----------

    def refresh(self):
        """Ready at once: words are always new, vectors come from the saved index and are renewed in the background."""
        import time
        s = self.searcher
        if s.time and time.time() - s.time < s.max_age:
            return
        s.bm25 = search.Index(search.iter_docs(s.roots, s.skip))
        if not s.time:
            data = embed.load()
            s.vecs = embed.flat(data) or None
        s.time = time.time()
        s.note = "" if s.vecs else "words only: no index of meanings yet"
        threading.Thread(target=self._renew, daemon=True).start()

    def _renew(self):
        if not self.busy.acquire(blocking=False):
            return
        try:
            if embed.available():
                data, _ = embed.update(self.searcher.roots, self.searcher.skip)
                self.searcher.vecs = embed.flat(data) or None
                self.searcher.note = ""
            else:
                self.searcher.note = "Ollama is not running: words and old vectors only"
        except (OSError, ValueError, KeyError):
            self.searcher.note = "the index of meanings could not be renewed"
        finally:
            self.busy.release()

    # ---------- search ----------

    def search(self, query, where=None, since=None, until=None, k=6, per_file=2):
        """[{path, line, head, text, day, how}], best first."""
        if (where or "").lower().strip() == "chats":
            return self.chats(query, since, until, k)
        self.refresh()
        s = self.searcher
        days = {}

        def fits(p):
            if not in_place(p, where):
                return False
            if since or until:
                if p not in days:
                    days[p] = day_of(p, _read(p)[:600])
                return (not since or days[p] >= since) and (not until or days[p] <= until)
            return True
        terms = search.tokenize(query)
        words = [(p, r) for r, (_, p, _) in enumerate(x for x in s.bm25.search(query, k=400 if where or since or until else 40)
                                                       if fits(x[1]))][:40]
        meaning = []
        if s.vecs:
            try:
                q = embed.embed([query], "query")[0]
                allowed = {}
                scored = []
                for path, line, _, vec in s.vecs:
                    if path not in allowed:
                        allowed[path] = fits(path)
                    if allowed[path]:
                        scored.append((embed.dot(q, vec), path, line))
                scored.sort(key=lambda x: -x[0])
                meaning = scored[:40]
            except (OSError, ValueError):
                s.note = "Ollama is not answering: words only"
        reports = [m[1] for p, _ in words if (m := WEEKLY and WEEKLY.search(str(p)))] + [m[1] for _, p, _ in meaning if (m := WEEKLY and WEEKLY.search(str(p)))]
        newest = max(reports, default="")
        score, how = {}, {}
        in_words = dict(words)
        for rank, (_, p, line) in enumerate(meaning):
            score[p, line] = 1 / (30 + rank) + (0.6 / (30 + in_words[p]) if p in in_words else 0)
            how[p, line] = "meaning"
        texts = {}
        for p, rank in words:
            texts[p] = _read(p)
            hit = best_chunk(embed.chunks(texts[p]), terms)
            if hit:
                key = (p, hit[0])
                score[key] = score.get(key, 0) + 1 / (30 + rank)
                how[key] = "both" if key in how else "words"
        ranked = sorted(score, key=lambda key: -score[key] * trust(key[0], newest))
        out, seen = [], {}
        for p, line in ranked:
            if seen.get(p, 0) >= per_file:
                continue
            text = texts.get(p) or _read(p)
            part = next((c for ln, c in embed.chunks(text) if ln == line), None)
            if part is None:                                    # the note changed since it was indexed
                part = (best_chunk(embed.chunks(text), terms) or (1, ""))[1]
            if not part or any(part == x["text"] for x in out):
                continue
            seen[p] = seen.get(p, 0) + 1
            out.append({"path": p, "line": line, "head": trail(text, line), "text": part[:PASSAGE],
                        "day": days.get(p) or day_of(p, text[:600]), "how": how[p, line]})
            if len(out) >= k:
                break
        return out

    def chats(self, query, since=None, until=None, k=4, folder=None):
        """What he and the agent said before."""
        terms, out = search.tokenize(query), []
        for f in sorted(Path(folder or CHATS).glob("*.json"), reverse=True)[:300]:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                day = datetime.fromisoformat(d["saved"]).date()
            except (OSError, ValueError, KeyError):
                continue
            if (since and day < since) or (until and day > until):
                continue
            said = [("he" if m["role"] == "user" else "agent", " ".join((m.get("content") or "").split())) for m in d.get("messages", [])
                    if m.get("role") in ("user", "assistant") and (m.get("content") or "").strip()]
            points = [sum(t in text.lower() for t in terms) for _, text in said]
            if not points or not max(points):
                continue
            i = points.index(max(points))
            text = "\n".join(f"{who}: {t[:350]}" for who, t in said[max(0, i - 1):i + 2])
            out.append((max(points), {"path": f, "line": 1, "head": d.get("title", ""), "text": text[:PASSAGE], "day": day, "how": "chat"}))
        out.sort(key=lambda x: (-x[0], -x[1]["day"].toordinal()))
        return [x for _, x in out[:k]]

    # ---------- names and links ----------

    def notes(self):
        return [p for p in search.iter_docs(self.searcher.roots, self.searcher.skip)]

    def find(self, name):
        """The file of a note named like in a [[link]]. NotFound lists what is close."""
        want = re.sub(r"^\[\[|\]\]$", "", name.strip()).split("|")[0].split("#")[0].strip().removesuffix(".md").lower()
        if not want:
            raise NotFound("which note?")
        every = self.notes()
        for test in (lambda p: p.stem.lower() == want, lambda p: want in p.stem.lower(),
                     lambda p: str(p.with_suffix("")).lower().endswith("/" + want),
                     lambda p: set(search.tokenize(want)) <= set(search.tokenize(p.stem + " " + p.parent.name)) and search.tokenize(want)):
            hits = [p for p in every if test(p)]
            if len(hits) == 1:
                return hits[0]
            if hits:
                hits.sort(key=lambda p: (-trust(p), len(p.stem)))
                if hits[0].stem.lower() == want and trust(hits[0]) > trust(hits[1]):
                    return hits[0]
                raise NotFound(f"{len(hits)} notes fit “{name}”: " + " · ".join(short(p) for p in hits[:6]))
        raise NotFound(f"no note is called “{name}”")

    def links(self, path):
        """(names it links to, files that link to it)"""
        path = Path(path)
        out = list(dict.fromkeys(m[1].strip() for m in LINK.finditer(_read(path))))
        name, back = path.stem.lower(), []
        for p in self.notes():
            if p != path and any(m[1].strip().split("/")[-1].lower() == name for m in LINK.finditer(_read(p))):
                back.append(p)
        return out, back


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def outline(text):
    """[(line number, level, heading)]"""
    out, code = [], False
    for i, line in enumerate(text.splitlines(), 1):
        if line.startswith("```"):
            code = not code
        elif not code and (m := HEAD.match(line)):
            out.append((i, len(m[1]), m[2]))
    return out


def section(text, heading):
    """(first line, last line) of the part under a heading (any piece of it), or None."""
    heads, want = outline(text), re.sub(r"[\W_]+", " ", heading).strip().lower()
    for same in (True, False):
        for n, (line, level, title) in enumerate(heads):
            t = re.sub(r"[\W_]+", " ", title).strip().lower()
            if want and (t == want if same else want in t):
                end = next((ln - 1 for ln, lv, _ in heads[n + 1:] if lv <= level), len(text.splitlines()))
                return line, end
    return None


def show(hits, note=""):
    """Hits as text for a model: every passage names its place, and is framed as data."""
    if not hits:
        return "nothing found" + (f" ({note})" if note else "")
    out = []
    for h in hits:
        out.append(f"[{short(h['path'])}:{h['line']} · {h['day']:%Y-%m-%d}{' · ' + h['head'] if h['head'] else ''}]\n{h['text']}")
    return "\n\n".join(out) + (f"\n\n({note})" if note else "")


def main():
    p = argparse.ArgumentParser(prog="recall", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("query", nargs="+")
    p.add_argument("--where")
    p.add_argument("--since", type=date.fromisoformat)
    p.add_argument("--until", type=date.fromisoformat)
    p.add_argument("-k", type=int, default=5)
    a = p.parse_args()
    b = Brain()
    print(show(b.search(" ".join(a.query), a.where, a.since, a.until, a.k), b.note))


if __name__ == "__main__":
    main()
