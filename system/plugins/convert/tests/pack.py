"""Loads the converter for its tests. Import it before everything of aglow_plugin_convert."""

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE.parents[1]) not in sys.path:
    sys.path.insert(0, str(HERE.parents[1]))
import plugins  # noqa: E402

PACK = plugins.Plugin(HERE).module()
for file in sorted(HERE.glob("conv*.py")):
    importlib.import_module(f"{PACK.__name__}.{file.stem}")
