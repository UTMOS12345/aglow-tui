#!/usr/bin/env python3
"""The local AI: what is there, what is missing, and which model Aglow takes.

    aglow ai               look, and list the models on this computer
    aglow ai use 2         take model 2 of the list (or: aglow ai use ~/models/some-model.gguf)
    aglow ai test          start it and ask one short question

Two programs, both optional. llama-server (llama.cpp) runs the chat model for the chat, the workers and the night.
Ollama makes the numbers for the search by meaning. Both stay on this computer. Aglow downloads nothing by itself.
"""

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow  # noqa: E402
import embed  # noqa: E402
import machine  # noqa: E402
import place  # noqa: E402
import plugins  # noqa: E402
import qwen  # noqa: E402

FITS = ["-c", "65536"]           # llama-server itself decides how much of the model goes to the graphics card
NO_CHAT = re.compile(r"^(mmproj|mtp)-|embed|rerank|-0000[2-9]-of-|-000[1-9]\d-of-", re.I)      # parts of a model, or models that can't talk
GOOD = [  # (from so much memory in GB, size of the file in GB, where, which file)
    (8, 3, "huggingface.co/ggml-org/Qwen3.5-4B-GGUF", "Qwen3.5-4B-Q4_K_M.gguf"),
    (16, 9, "huggingface.co/ggml-org/Qwen3-14B-GGUF", "Qwen3-14B-Q4_K_M.gguf"),
    (32, 32, "huggingface.co/unsloth/Qwen4-35B-A3B-GGUF", "both files with UD-IQ4_XS in the name; also needs a graphics card with 8 GB")]


def folders():
    """Where models usually are: your own folder, and those of LM Studio, llama.cpp and Hugging Face."""
    home, local = place.HOME, os.environ.get("LOCALAPPDATA")
    out = [home / "models", qwen.MODEL.parent, home / ".lmstudio/models", home / ".cache/lm-studio/models", home / ".cache/llama.cpp",
           home / ".cache/huggingface/hub", home / "Library/Caches/llama.cpp", *([Path(local) / "llama.cpp"] if local else [])]
    return [f for f in dict.fromkeys(out) if f.is_dir()]


def size(model):
    """GB of a model, all its parts together."""
    parts = model.parent.glob(re.sub(r"-00001-of-(\d+)", r"-*-of-\1", model.name)) if "-00001-of-" in model.name else [model]
    return sum(p.stat().st_size for p in parts) / 1e9


def gb(model):
    """"0.5 GB", "32 GB"."""
    n = size(model)
    return f"{n:.1f} GB" if n < 9.5 else f"{n:.0f} GB"


def models():
    """The chat models on this computer, [path]. Private folders are not looked at."""
    found = {}
    for folder in folders():
        for f in sorted(folder.rglob("*.gguf"), key=lambda f: f.as_posix().lower()):
            if not NO_CHAT.search(f.name) and f.is_file() and not qwen.is_private(f):
                found.setdefault(f.resolve(), f)
    return list(found.values())


def ollama():
    """The models of Ollama, or None when it does not run."""
    if not embed.available():
        return None
    try:
        with urllib.request.urlopen(embed.OLLAMA + "/api/tags", timeout=3) as r:
            return [m["name"] for m in json.load(r)["models"]]
    except (OSError, ValueError, KeyError):
        return None


def look():
    """Lines for him: what works, and the next step where something is missing."""
    program, there, found, own = machine.installed("llama-server"), qwen.MODEL.exists(), models(), ollama()
    out = ["Chat, workers, night:"]
    out.append("  ✓ llama-server is there" if program else "  ! llama-server is missing. Get it: "
               + ("winget install llama.cpp   (then open a new terminal)" if machine.WINDOWS else "brew install llama.cpp" if machine.MAC else "llama.cpp in your package manager, or https://github.com/ggml-org/llama.cpp/blob/master/docs/install.md"))
    out.append(f"  ✓ model {place.nice(qwen.MODEL)} ({gb(qwen.MODEL)})" if there else "  ! no model is chosen yet")
    if found:
        out.append("  models on this computer (aglow ai use NUMBER):")
        out += [f"  {'*' if f.resolve() == qwen.MODEL.resolve() else ' '} {i}  {place.nice(f)}  {gb(f)}" for i, f in enumerate(found, 1)]
    elif not there:
        memory = machine.memory()
        out.append(f"  Download a model into {place.nice(place.HOME / 'models')} (this computer has {memory:.0f} GB of memory), then: aglow ai use 1")
        out += [f"    from {least} GB of memory: {where}  → {file}, {gb} GB" for least, gb, where, file in GOOD if not memory or least <= memory + 1 or least == GOOD[0][0]]
    out += ["", "Search by meaning (without it, search takes the words only):"]
    if own is None:
        out.append(f"  ! Ollama does not run. Get it: {'winget install Ollama.Ollama' if machine.WINDOWS else 'https://ollama.com'}, then: ollama pull {embed.MODEL}")
    else:
        out.append(f"  ✓ Ollama with {embed.MODEL}" if any(m.split(":")[0] == embed.MODEL for m in own) else f"  ! Ollama runs, its model is missing: ollama pull {embed.MODEL}")
    if why := machine.no_sandbox():
        out += ["", f"Good to know: {why}."]
    if program and there:
        out += ["", "Try it: aglow ai test"]
    return out


def use(what):
    """Write this model into his settings. Returns lines for him."""
    found = models()
    if what.isdigit():
        if not 1 <= int(what) <= len(found):
            raise ValueError(f"there is no model {what} in the list: aglow ai")
        model = found[int(what) - 1]
    else:
        model = Path(what).expanduser().absolute()
    if qwen.is_private(model):
        raise ValueError("that folder is private")
    if model.suffix.lower() != ".gguf" or not model.is_file():
        raise ValueError(f"{model} is not a .gguf file")
    if NO_CHAT.search(model.name):
        raise ValueError(f"{model.name} is not a chat model, or not its first part")
    f, own = place.settings_file(), place.own_settings().get("qwen", {})
    text = place.with_value(aglow.read(f) or "", "qwen", "model", plugins.text(place.nice(model)))
    said = [f"Aglow takes {place.nice(model)} now ({gb(model)})."]
    if own.get("options", FITS) == FITS:
        text = place.with_value(text, "qwen", "options", "[" + ", ".join(map(plugins.text, FITS)) + "]")
    else:
        said.append(f"Your options stay: {' '.join(map(str, own['options']))}. If it does not start, write options = {json.dumps(FITS)} under [qwen] in {place.nice(f)}")
    f.parent.mkdir(parents=True, exist_ok=True)
    aglow.write_safe(f, text)
    if qwen.server_pid():
        said.append("The old model still runs: qwen stop")
    return [*said, "Try it: aglow ai test"]


def test():
    print("starting (the first time takes up to a minute) …", flush=True)
    print(qwen.start())
    said, meta = qwen.chat("Say hello in one short sentence.", max_tokens=200, think=False)
    print(f"{said}\n{meta}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aglow ai", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list")
    sub.add_parser("use").add_argument("model")
    sub.add_parser("test")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "test":
            test()
        else:
            print("\n".join(use(a.model) if a.cmd == "use" else look()))
    except (OSError, ValueError, RuntimeError) as e:
        print(f"aglow ai: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
