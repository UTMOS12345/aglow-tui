#!/usr/bin/env python3
"""Tests for search.py (brain search v0). Everything runs in a temp folder tree."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import search


class TempTree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vault = self.root / "vault"
        self.vault.mkdir()

    def write(self, rel, text):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class TestTokenize(TempTree):
    def test_lowercases(self):
        self.assertEqual(search.tokenize("FlipFlop"), ["flipflop"])

    def test_drops_stopwords(self):
        self.assertEqual(search.tokenize("the flipflop is a test"), ["flipflop", "test"])

    def test_drops_one_letter_words(self):
        self.assertEqual(search.tokenize("a b c flipflop"), ["flipflop"])

    def test_keeps_russian_words(self):
        self.assertEqual(search.tokenize("привет мир"), ["привет", "мир"])

    def test_splits_underscores_and_hyphens(self):
        self.assertEqual(search.tokenize("flip_flop flip-flop"), ["flip", "flop", "flip", "flop"])

    def test_keeps_digits(self):
        self.assertEqual(search.tokenize("LM317 2N3904"), ["lm317", "2n3904"])


class TestIterDocs(TempTree):
    def test_skips_git_folders(self):
        self.write("note.md", "flipflop")
        self.write(".git/secret.md", "flipflop")
        paths = list(search.iter_docs([self.vault]))
        self.assertEqual(paths, [self.vault / "note.md"])

    def test_skips_named_folders(self):
        self.write("note.md", "flipflop")
        self.write("_ARCHIVE/old.md", "flipflop")
        self.write("sub/Old/older.md", "flipflop")
        paths = list(search.iter_docs([self.vault], skip=["_ARCHIVE", "Old"]))
        self.assertEqual(paths, [self.vault / "note.md"])

    def test_skips_non_md_txt_files(self):
        self.write("note.md", "flipflop")
        self.write("pic.png", "flipflop")
        self.write("data.csv", "flipflop")
        paths = sorted(search.iter_docs([self.vault]))
        self.assertEqual(paths, [self.vault / "note.md"])

    def test_skips_big_files(self):
        self.write("small.md", "flipflop")
        self.write("big.md", "x" * (search.MAX_BYTES + 1))
        paths = list(search.iter_docs([self.vault]))
        self.assertEqual(paths, [self.vault / "small.md"])

    def test_skips_private_folders(self):
        self.write("note.md", "flipflop")
        private = self.root / "private"
        private.mkdir()
        (private / "diary.md").write_text("flipflop", encoding="utf-8")
        with mock.patch.object(search.qwen, "PRIVATE", [private]):
            paths = list(search.iter_docs([self.vault, private]))
        self.assertEqual(paths, [self.vault / "note.md"])

    def test_missing_roots_skipped_silently(self):
        self.write("note.md", "flipflop")
        paths = list(search.iter_docs([self.root / "no-such-folder", self.vault]))
        self.assertEqual(paths, [self.vault / "note.md"])


class TestIndex(TempTree):
    def test_more_mentions_rank_higher(self):
        self.write("many.md", "flipflop " * 5)
        self.write("few.md", "flipflop once")
        results = search.Index(list(search.iter_docs([self.vault]))).search("flipflop")
        self.assertEqual([p.name for p in (r[1] for r in results)], ["many.md", "few.md"])

    def test_title_boost(self):
        self.write("flipflop.md", "flipflop")  # title + 1 body mention
        self.write("other.md", "flipflop flipflop flipflop flipflop flipflop flipflop")
        results = search.Index(list(search.iter_docs([self.vault]))).search("flipflop")
        self.assertEqual(results[0][1].name, "flipflop.md")

    def test_common_term_scores_lower_than_rare(self):
        self.write("common.md", "common " * 5)
        self.write("rare.md", "rare")
        self.write("both.md", "common rare")
        results = search.Index(list(search.iter_docs([self.vault]))).search("common")
        self.assertEqual([p.name for p in (r[1] for r in results)], ["common.md", "both.md"])
        results = search.Index(list(search.iter_docs([self.vault]))).search("rare")
        self.assertEqual(results[0][1].name, "rare.md")

    def test_k_limits_results(self):
        for i in range(5):
            self.write(f"note{i}.md", "flipflop")
        results = search.Index(list(search.iter_docs([self.vault]))).search("flipflop", k=2)
        self.assertEqual(len(results), 2)

    def test_empty_query_gives_empty_list(self):
        self.write("note.md", "flipflop")
        index = search.Index(list(search.iter_docs([self.vault])))
        self.assertEqual(index.search(""), [])

    def test_all_stopword_query_gives_empty_list(self):
        self.write("note.md", "flipflop")
        index = search.Index(list(search.iter_docs([self.vault])))
        self.assertEqual(index.search("the and of"), [])

    def test_no_match_gives_empty_list(self):
        self.write("note.md", "flipflop")
        index = search.Index(list(search.iter_docs([self.vault])))
        self.assertEqual(index.search("zzzqqq"), [])

    def test_snippet_contains_query_word_and_is_short(self):
        long_line = "flipflop " + "word " * 60
        self.write("note.md", "first line\n" + long_line)
        results = search.Index(list(search.iter_docs([self.vault]))).search("flipflop")
        score, path, snip = results[0]
        self.assertIn("flipflop", snip)
        self.assertLessEqual(len(snip), 161)

    def test_snippet_picks_line_with_most_terms(self):
        self.write("note.md", "alpha only\nalpha beta gamma\ngamma only")
        snip = search.snippet((self.vault / "note.md").read_text(encoding="utf-8"), ["alpha", "beta"])
        self.assertEqual(snip, "alpha beta gamma")

    def test_snippet_empty_when_no_match(self):
        self.write("note.md", "alpha beta")
        self.assertEqual(search.snippet((self.vault / "note.md").read_text(encoding="utf-8"), ["zzz"]), "")

    def test_snippet_cut_to_160_with_ellipsis(self):
        self.write("note.md", "flipflop " + "x" * 300)
        snip = search.snippet((self.vault / "note.md").read_text(encoding="utf-8"), ["flipflop"])
        self.assertEqual(len(snip), 160)
        self.assertTrue(snip.endswith("…"))


if __name__ == "__main__":
    unittest.main()