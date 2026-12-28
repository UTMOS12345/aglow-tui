"""The demo with made-up data must work: a visitor of the repository starts it first."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOOK = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import demo
demo.enter(demo.build(Path(sys.argv[2])), sys.argv[3])
import aglow, memory, place, plugins, qwen, work
from datetime import date
cfg = aglow.load_config()
reg = plugins.current()
reg.loaded()
convert = None
if "convert" in reg.on:
    from aglow_plugin_convert import convert
staged = convert.staged() if convert else []
print(json.dumps({"home": str(place.DATA), "problems": reg.problems, "on": sorted(reg.on), "drafts": [n["title"] for _, n in staged],
                  "cards": len(memory.load(cfg)), "blocks": len(work.read_log(cfg).finished if hasattr(work.read_log(cfg), "finished") else work.read_events(cfg)[0]),
                  "deadlines": len(aglow.read_deadlines(cfg, date.today())[0]), "model": str(qwen.MODEL), "text": not convert or convert.note_path(*staged[0]).exists()}))
"""


class DemoTest(unittest.TestCase):
    def test_everything_is_there_and_nothing_is_real(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, model = Path(tmp).resolve() / "home", Path(tmp).resolve() / "model.gguf"
            home.mkdir()
            model.touch()
            r = subprocess.run([sys.executable, "-c", LOOK, str(ROOT), str(home), str(model)], capture_output=True, text=True, timeout=60, encoding="utf-8")
            self.assertEqual(r.returncode, 0, r.stderr[-1500:])
            here = ["convert"] if sys.platform != "darwin" else []         # the converter has no sandbox there
            x = json.loads(r.stdout.splitlines()[-1])
            self.assertEqual((x["home"], x["problems"], x["on"]), (str(home / "aglow-notes"), {}, [*here, "ib", "telescope"]))
            self.assertEqual((x["drafts"], x["text"], x["model"]), (["Pendulum lab - measuring g"] if here else [], True, str(model)))
            self.assertGreaterEqual(x["cards"], 8)
            self.assertGreaterEqual(x["blocks"], 10)
            self.assertEqual(x["deadlines"], 4)

    def test_pictures_of_the_readme_are_there(self):
        import re
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        files = re.findall(r"\]\((?!http)([^)#]+)\)", text)
        self.assertGreater(len(files), 5)
        self.assertEqual([f for f in files if not (ROOT / f).exists()], [])


if __name__ == "__main__":
    unittest.main()
