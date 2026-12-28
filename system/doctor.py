#!/usr/bin/env python3
"""Aglow doctor: check that all parts of Aglow are in place, so problems are found in seconds.

    aglow doctor    (or: python3 system/doctor.py)

One line per check: ✓ ok · ! warn · ✗ fail. Exit code 1 if any check fails.
"""

import json
import shutil
import sys
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aglow  # noqa: E402
import machine  # noqa: E402
import memory  # noqa: E402
import work  # noqa: E402
import night  # noqa: E402
import plugins  # noqa: E402
import qwen  # noqa: E402

ROOT = Path(__file__).resolve().parent

Check = namedtuple("Check", "level name detail")

VAULT_FOLDERS = [f for f in aglow.VAULT_FOLDERS if f != "06_Private"]      # nobody has to keep a diary
PROGRAMS = {"linux": ["llama-server", "bwrap", "fuzzel", "notify-send", "kitty", "git"], "mac": ["llama-server", "git"],
            "windows": ["llama-server", "ollama", "git", "wt"]}[machine.SYSTEM]
TUI_KEYS = ["schedule", "shortcuts"]     # "dashboard" may be missing: then the standard layout is shown


# ---------- individual checks (each may raise; run_checks turns that into a fail) ----------

def check_paths(cfg):
    """One check per entry in cfg['paths']; the vault is essential, the hubs are not."""
    checks = []
    for name, path in cfg["paths"].items():
        if Path(path).exists():
            checks.append(Check("ok", f"path {name}", str(path)))
        else:
            level = "fail" if name == "vault" else "warn"
            checks.append(Check(level, f"path {name}", f"missing: {path} (aglow setup)"))
    return checks


def check_vault_folders(cfg):
    vault = Path(cfg["paths"]["vault"])
    missing = [f for f in VAULT_FOLDERS if not (vault / f).exists()]
    if missing:
        return [Check("warn", "vault folders", "missing: " + ", ".join(missing) + " (aglow setup)")]
    return [Check("ok", "vault folders", "all present")]


def check_qwen_model():
    if Path(qwen.MODEL).exists():
        return [Check("ok", "qwen model", str(qwen.MODEL))]
    return [Check("warn", "qwen model", f"missing: {qwen.MODEL} (aglow ai)")]


def check_programs():
    checks = []
    for prog in PROGRAMS:
        found = shutil.which(prog)
        if found:
            checks.append(Check("ok", f"program {prog}", found))
        else:
            checks.append(Check("warn", f"program {prog}", "not found" + machine.how_to_get(prog)))
    return checks


def check_qwen_server():
    detail = "running" if qwen.healthy() else "stopped (starts by itself)"
    return [Check("ok", "qwen server", detail)]


def check_tui_config():
    path = aglow.tui_file()
    if not path.exists():
        return [Check("ok", "tui config", "is made when you open Aglow for the first time")]
    try:
        conf = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [Check("fail", "tui config", f"invalid JSON: {e}")]
    if not isinstance(conf, dict):
        return [Check("fail", "tui config", f"{path} holds no settings")]
    missing = [k for k in TUI_KEYS if k not in conf]
    if missing:                                      # after a setup with a type, before the first start
        return [Check("ok", "tui config", f"{path} ({', '.join(missing)}: added when you open Aglow)")]
    return [Check("ok", "tui config", str(path))]


def check_plugins():
    """What is on, what is broken, and what the plugins say about themselves."""
    reg = plugins.current()
    reg.loaded()
    checks = [Check("ok", "plugins", ", ".join(reg.on) or "none is on (aglow plugin list)")]
    checks += [Check("warn", f"vault {v.name}", f"missing: {v.folder}") for v in reg.vaults if not v.folder.is_dir()]
    checks += [Check("warn", f"plugin {n}", x) for n in reg.on for x in reg.installed[n].missing()]
    for p, found in reg.call("check"):
        checks += [Check("warn", f"plugin {p.name}", x) for x in found or []]
    return checks + [Check("warn", f"plugin {n}", why) for n, why in reg.problems.items()]


def check_night():
    checks = [Check("ok", "night shift", night.status())]
    if night.read_state().get("pid") and night.running_pid() is None:
        checks.append(Check("warn", "night shift", "last night shift crashed"))
    return checks


def check_work(cfg):
    log = work.read_log(cfg)
    if log.bad:
        return [Check("warn", "work log", f"{log.bad} unreadable line(s) in {work.log_path(cfg)}; the others are used")]
    return [Check("ok", "work log", f"{len(log.entries)} blocks" + (f", running: {log.running.label}" if log.running else ""))]


def check_memory(cfg):
    p = memory.plan(cfg)
    checks = [Check("ok", "memory", f"{sum(c.kind != 'problem' for c in p.all)} cards, {sum(c.kind == 'problem' for c in p.all)} redo problems, "
                                    f"now: {p.words or 'nothing due'}")]
    if p.bad_lines:
        checks.append(Check("warn", "memory log", f"{p.bad_lines} unreadable line(s) in {memory.log_path(cfg)}; the others are used"))
    if p.all and not (memory.UNITS / "aglow-tui-memory.timer").exists():
        checks.append(Check("warn", "memory reminder", "off (aglow review timer on)"))
    return checks


# ---------- runner ----------

def run_checks(cfg):
    """All checks, in order. A check that raises becomes a fail instead of stopping the doctor."""
    checks = []
    for name, fn in [("paths", lambda: check_paths(cfg)),
                     ("vault folders", lambda: check_vault_folders(cfg)),
                     ("qwen model", check_qwen_model),
                     ("programs", check_programs),
                     ("qwen server", check_qwen_server),
                     ("tui config", check_tui_config),
                     ("plugins", check_plugins),
                     ("night shift", check_night),
                     ("memory", lambda: check_memory(cfg)), ("work log", lambda: check_work(cfg))]:
        try:
            checks.extend(fn())
        except Exception as e:  # one broken part must not hide the others
            checks.append(Check("fail", name, f"check crashed: {e}"))
    return checks


def main():
    cfg = aglow.load_config()
    checks = run_checks(cfg)
    marks = {"ok": "✓", "warn": "!", "fail": "✗"}
    for c in checks:
        print(f"{marks[c.level]} {c.name}: {c.detail}")
    n_fail = sum(1 for c in checks if c.level == "fail")
    n_warn = sum(1 for c in checks if c.level == "warn")
    print(f"{len(checks)} checks: {len(checks) - n_fail - n_warn} ok, {n_warn} warn, {n_fail} fail")
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()