"""Tests for conv_phone.py: a real server on this machine only, a fake drop folder."""

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from pack import PACK

from aglow_plugin_convert import conv_common as cc
from aglow_plugin_convert import conv_phone as ph
from aglow_plugin_convert import convert

JPG = b"\xff\xd8\xff\xe0" + b"x" * 500


class PhoneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.drop = root / "drop"
        for k, v in {"STATE": root / "state", "DROP": self.drop}.items():
            p = mock.patch.object(cc, k, v)
            p.start()
            self.addCleanup(p.stop)
        self.started = []
        p = mock.patch("builtins.print")
        p.start()
        self.addCleanup(p.stop)
        self.s = ph.server("key123", 0, convert_now=lambda: self.started.append(1) or "Started.", host="127.0.0.1")
        threading.Thread(target=self.s.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.s.shutdown(), self.s.server_close()))

    def ask(self, path, data=None):
        url = f"http://127.0.0.1:{self.s.server_address[1]}/{path}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, method="GET" if data is None else "POST"), timeout=5) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_photos_arrive_in_order_and_all_at_once(self):
        for name in ("image.jpg", "image.jpg"):
            self.assertEqual(self.ask(f"key123/file?name=Optics%20notes&file={name}", JPG)[0], 200)
        self.assertFalse(self.drop.exists())                                     # not before all are there
        self.assertEqual(self.ask("key123/done?name=Optics%20notes", b"")[0], 200)
        self.assertEqual(sorted(p.name for p in (self.drop / "Optics notes").iterdir()), ["001 image.jpg", "002 image.jpg"])
        self.ask("key123/file?name=Optics%20notes&file=b.pdf", b"%PDF-1.7 ...")
        self.ask("key123/done?name=Optics%20notes", b"")
        self.assertEqual((self.drop / "Optics notes/003 b.pdf").read_bytes(), b"%PDF-1.7 ...")

    def test_nothing_without_the_key(self):
        for path in ("", "state", "wrong/state", "key1234/state"):
            self.assertEqual(self.ask(path)[0], 404)
        self.assertEqual(self.ask("wrong/convert", b"")[0], 404)
        self.assertEqual(self.started, [])

    def test_names_and_files_that_are_refused_or_made_safe(self):
        self.assertEqual(self.ask("key123/file?name=x&file=run.sh", b"#!/bin/sh")[0], 400)
        self.assertEqual(self.ask("key123/file?name=x&file=a.jpg", b"MZ not a photo")[0], 400)
        self.assertEqual(self.ask("key123/done?name=x", b"")[0], 400)
        self.assertEqual(self.ask("key123/file?name=../../etc&file=../../../.ssh/k.jpg", JPG)[0], 200)
        self.ask("key123/done?name=../../etc", b"")
        self.assertEqual([p.relative_to(self.drop).as_posix() for p in self.drop.rglob("*.jpg")], ["etc/001 k.jpg"])
        self.assertEqual([ph.safe_name(x) for x in ("Test: optics/1", "..", ".hidden", "")], ["Test optics 1", "Untitled note", "hidden", "Untitled note"])

    def test_page_state_and_start(self):
        code, html = self.ask("key123/")
        self.assertEqual((code, "Take or choose photos" in html), (200, True))
        cc.write_json(cc.STATE / "jobs/a/job.json", {"id": "a", "title": "Waves", "created": "1", "status": "ready", "notes": [{"title": "secret", "status": "ready"}]})
        with mock.patch.object(convert.machine, "alive", lambda pid: True):
            convert.tell({"id": "b", "title": "Optics", "stage": "check"}, "checking “x” (3 of 5)")
            state = json.loads(self.ask("key123/state")[1])
        self.assertEqual(state["now"], "66 %: Optics, checking “x” (3 of 5)")
        self.assertEqual(state["jobs"], [{"title": "Waves", "state": "draft ready, look at it on the laptop (1 notes)"}])
        self.assertEqual((self.ask("key123/convert", b"")[1], self.started), ("Started.", [1]))


if __name__ == "__main__":
    unittest.main()
