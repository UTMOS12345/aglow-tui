#!/usr/bin/env python3
"""Tests for links.py (broken-link checker). Everything runs in a temp vault."""

import io
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import links


class TempVault(unittest.TestCase):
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


class TestNoteNames(TempVault):
    def test_names_and_paths_of_md_files(self):
        self.write("Home.md", "x")
        self.write("04_Sources/night/x.md", "x")
        names = links.note_names(self.vault)
        self.assertIn("Home", names)
        self.assertIn("04_Sources/night/x", names)
        self.assertNotIn("Home.md", names)

    def test_non_md_files_by_full_name(self):
        self.write("diagram.png", "binary-ish")
        self.assertIn("diagram.png", links.note_names(self.vault))

    def test_private_and_dot_folders_never_opened(self):
        self.write("06_Private/secret.md", "x")
        self.write(".obsidian/config.md", "x")
        names = links.note_names(self.vault)
        self.assertNotIn("secret", names)
        self.assertNotIn("config", names)


class TestBrokenLinks(TempVault):
    def test_link_to_existing_note_by_name_is_fine(self):
        self.write("Home.md", "see [[Work]]")
        self.write("Work.md", "x")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_link_to_existing_note_by_path_is_fine(self):
        self.write("Home.md", "see [[04_Sources/night/x]]")
        self.write("04_Sources/night/x.md", "x")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_missing_note_reported_with_line_number(self):
        self.write("Home.md", "first\n\nsee [[Gone]]\n")
        self.assertEqual(links.broken_links(self.vault), [("Home.md", 3, "Gone")])

    def test_alias_and_heading_resolve_to_note(self):
        self.write("Home.md", "[[Work|the job]] and [[Work#meetings]]")
        self.write("Work.md", "x")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_alias_and_heading_of_missing_note_report_target_only(self):
        self.write("Home.md", "[[Gone|alias]] and [[Gone#head]]")
        self.assertEqual(links.broken_links(self.vault),
                         [("Home.md", 1, "Gone"), ("Home.md", 1, "Gone")])

    def test_links_in_fenced_code_ignored(self):
        self.write("Home.md", "```\n[[Gone]]\n```\n")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_links_in_inline_code_ignored(self):
        self.write("Home.md", "use `[[Gone]]` in text")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_link_to_existing_image_is_fine(self):
        self.write("Home.md", "see ![[diagram.png]]")
        self.write("diagram.png", "x")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_private_folder_broken_link_not_reported(self):
        self.write("06_Private/secret.md", "[[Gone]]")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_dot_folder_broken_link_not_reported(self):
        self.write(".obsidian/config.md", "[[Gone]]")
        self.assertEqual(links.broken_links(self.vault), [])

    def test_two_broken_links_on_one_line_give_two_results(self):
        self.write("Home.md", "[[A]] and [[B]]")
        self.assertEqual(links.broken_links(self.vault),
                         [("Home.md", 1, "A"), ("Home.md", 1, "B")])

    def test_target_spaces_are_stripped(self):
        self.write("Home.md", "[[ Gone ]]")
        self.assertEqual(links.broken_links(self.vault), [("Home.md", 1, "Gone")])

    def test_relative_path_uses_forward_slashes_in_subfolder(self):
        self.write("Home.md", "see [[04_Sources/night/x]]")
        self.write("04_Sources/night/x.md", "x")
        self.assertEqual(links.broken_links(self.vault), [])


class TestMain(TempVault):
    def run_main(self):
        out = io.StringIO()
        fake_aglow = types.ModuleType("aglow")
        fake_aglow.load_config = lambda: {"paths": {"vault": self.vault}}
        with mock.patch.dict(sys.modules, {"aglow": fake_aglow}), redirect_stdout(out):
            code = links.main()
        return code, out.getvalue()

    def test_main_prints_broken_links_and_returns_zero(self):
        self.write("Home.md", "see [[Gone]]")
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Home.md:1 → [[Gone]]", out)
        self.assertIn("1 broken links in 1 notes", out)

    def test_main_prints_no_broken_links(self):
        self.write("Home.md", "see [[Work]]")
        self.write("Work.md", "x")
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("no broken links", out)


if __name__ == "__main__":
    unittest.main()