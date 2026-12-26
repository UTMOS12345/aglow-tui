import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import embed


def fake_post(calls):
    """A fake Ollama: the vector says which topic words a text contains."""
    topics = ["flip", "capacitor", "serializer"]

    def post(body):
        calls.append(len(body["input"]))
        return {"embeddings": [[1.0 + (t in s.lower()) * 5 for t in topics] for s in body["input"]]}
    return post


class ChunkTest(unittest.TestCase):
    def test_frontmatter_dropped_and_line_numbers(self):
        text = "---\ntags: [x]\n---\n# Title\n\nFirst paragraph is here.\n\nSecond paragraph text.\n"
        parts = embed.chunks(text)
        self.assertTrue(all("tags:" not in c for _, c in parts))
        self.assertEqual(parts[0][0], 4)  # '# Title' is line 4

    def test_long_text_is_split(self):
        text = "\n\n".join(f"Paragraph {i} " + "word " * 60 for i in range(20))
        parts = embed.chunks(text)
        self.assertGreater(len(parts), 3)
        self.assertTrue(all(len(c) <= embed.CHUNK + 10 for _, c in parts))

    def test_heading_starts_new_chunk(self):
        parts = embed.chunks("Intro text long enough.\n\n## Part two\n\nMore text in part two.")
        self.assertEqual(len(parts), 2)
        self.assertTrue(parts[1][1].startswith("## Part two"))

    def test_huge_paragraph_hard_split(self):
        parts = embed.chunks("x" * (embed.CHUNK * 3))
        self.assertGreaterEqual(len(parts), 3)

    def test_tiny_chunks_dropped(self):
        self.assertEqual(embed.chunks("hi"), [])


class VectorTest(unittest.TestCase):
    def test_pack_roundtrip(self):
        v = [0.25, -1.5, 3.0]
        self.assertEqual(list(embed.unpack(embed.pack(v))), v)

    def test_normalize(self):
        n = embed.normalize([3.0, 4.0])
        self.assertAlmostEqual(embed.dot(n, n), 1.0)

    def test_query_and_document_prefixes(self):
        seen = []
        embed.embed(["a"], "query", lambda b: seen.append(b["input"][0]) or {"embeddings": [[1.0]]})
        embed.embed(["a"], "document", lambda b: seen.append(b["input"][0]) or {"embeddings": [[1.0]]})
        self.assertEqual(seen, ["search_query: a", "search_document: a"])

    def test_batches(self):
        calls = []
        embed.embed(["t"] * (embed.BATCH * 2 + 1), "document", fake_post(calls))
        self.assertEqual(calls, [embed.BATCH, embed.BATCH, 1])


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "vault"
        self.root.mkdir()
        self.idx = Path(self.tmp.name) / "idx.json"
        (self.root / "ff.md").write_text("A flip flop stores one bit on the clock edge.\n")
        (self.root / "cap.md").write_text("A capacitor stores charge between two plates.\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_update_then_semantic_finds_right_note(self):
        calls = []
        data, n = embed.update([self.root], path=self.idx, post=fake_post(calls))
        self.assertEqual(n, 2)
        res = embed.semantic("how does a capacitor work", data, k=2, post=fake_post(calls))
        self.assertEqual(res[0][1].name, "cap.md")

    def test_unchanged_files_not_reembedded(self):
        calls = []
        embed.update([self.root], path=self.idx, post=fake_post(calls))
        calls.clear()
        _, n = embed.update([self.root], path=self.idx, post=fake_post(calls))
        self.assertEqual((n, calls), (0, []))

    def test_changed_file_reembedded_and_deleted_dropped(self):
        calls = []
        embed.update([self.root], path=self.idx, post=fake_post(calls))
        f = self.root / "ff.md"
        f.write_text("Now this note is about a serializer in DRF.\n")
        os.utime(f, (1, 1))
        (self.root / "cap.md").unlink()
        data, n = embed.update([self.root], path=self.idx, post=fake_post(calls))
        self.assertEqual(n, 1)
        self.assertEqual([Path(k).name for k in data["files"]], ["ff.md"])

    def test_private_folder_never_indexed(self):
        priv = self.root / "06_Private"
        priv.mkdir()
        (priv / "secret.md").write_text("A flip flop secret diary entry here.\n")
        with mock.patch.object(embed.qwen, "PRIVATE", [priv.resolve()]):
            data, _ = embed.update([self.root], path=self.idx, post=fake_post([]))
        self.assertFalse(any("06_Private" in k for k in data["files"]))

    def test_corrupt_index_is_ignored(self):
        self.idx.write_text("{not json")
        self.assertEqual(embed.load(self.idx)["files"], {})


class FuseTest(unittest.TestCase):
    def test_both_lists_rank_first(self):
        a, b, c = Path("a.md"), Path("b.md"), Path("c.md")
        sem = [(0.9, a, 1, "a text"), (0.8, b, 1, "b text")]
        kw = [(5.0, b, "b words"), (4.0, c, "c words")]
        res = embed.fuse(sem, kw, k=3)
        self.assertEqual(res[0][1], b)
        self.assertEqual(res[0][3], "both")
        self.assertEqual({r[3] for r in res}, {"both", "meaning", "words"})

    def test_hybrid_falls_back_without_ollama(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "n.md").write_text("flip flop note text\n")
            with mock.patch.object(embed, "available", return_value=False):
                res, note = embed.hybrid("flip", roots=[Path(d)], skip=())
        self.assertEqual(res[0][3], "words")
        self.assertIn("keyword", note)


if __name__ == "__main__":
    unittest.main()
