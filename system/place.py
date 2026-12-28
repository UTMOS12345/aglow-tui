"""Where Aglow keeps its things, and the settings. Knows nothing about the rest of Aglow; everything else may import it.

    notes and plans   ~/aglow-notes           (another folder: `folder` under [notes] in your settings, or AGLOW_HOME)
    settings          ~/.config/aglow-tui     (AGLOW_CONFIG): config.toml, tui.json, plugins/
    working files     ~/.cache/aglow-tui      (AGLOW_STATE): indexes, chats, undo journal

system/config.toml has the standard settings. Your own config.toml only needs the lines that differ.
"""

import os
import re
import tomllib
from pathlib import Path

if os.name == "nt":        # one name for each folder: C:\\Users\\Alexander and C:\\Users\\ALEXAN~1 are the same, and a folder can stand on a network disk
    os.environ["USERPROFILE"] = os.path.realpath(Path.home())
CODE = Path(__file__).resolve().parent
HOME = Path.home()
NOTES = "~/aglow-notes"


def _folder(variable, xdg, standard):
    if os.environ.get(variable):
        return Path(os.environ[variable]).expanduser()
    base = os.environ.get(xdg, "") if xdg else ""
    return (Path(base) if Path(base).is_absolute() else HOME / standard) / "aglow-tui" if xdg else HOME / standard


CONFIG = _folder("AGLOW_CONFIG", "XDG_CONFIG_HOME", ".config")
STATE = _folder("AGLOW_STATE", "XDG_CACHE_HOME", ".cache")


def settings_file():
    return CONFIG / "config.toml"


def own_settings():
    """What the user's own file says. A broken one is an error with its name in it, never silently ignored."""
    f = settings_file()
    if not f.exists():
        return {}
    try:
        return tomllib.loads(f.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        path = " A path needs / or two \\\\ there, not one \\." if b"\\" in f.read_bytes() else ""
        raise SystemExit(f"{f} is not valid: {e}.{path}") from None


def _notes():
    own = own_settings().get("notes")
    folder = own.get("folder") if isinstance(own, dict) else None
    if os.environ.get("AGLOW_HOME") or not folder:
        return _folder("AGLOW_HOME", None, "aglow-notes")
    if not isinstance(folder, str) or not Path(folder).expanduser().is_absolute():
        raise SystemExit(f"{settings_file()}: folder under [notes] must be a full path, like ~/aglow-notes")
    return Path(folder).expanduser()


DATA = _notes()


def expand(path, data=None):
    """A path from the settings. ~/aglow-notes means the notes folder, wherever it is."""
    text = str(path).replace("~\\", "~/", 1)
    if text == NOTES or text.startswith(NOTES + "/"):
        return (data or DATA) / text[len(NOTES):].lstrip("/")
    return Path(text).expanduser()


def nice(path):
    """~/x instead of /home/me/x."""
    path = Path(path)
    return f"~/{path.relative_to(HOME).as_posix()}" if path != HOME and path.is_relative_to(HOME) else str(path)


def merged(base, own):
    """The standard settings with the user's own on top, section by section."""
    out = dict(base)
    for key, value in own.items():
        out[key] = merged(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def settings():
    """All settings: the standard ones with the user's own on top."""
    with open(CODE / "config.toml", "rb") as f:
        return merged(tomllib.load(f), own_settings())


def with_value(text, section, key, value):
    """The text of a settings file with one value set; comments and all other lines stay. value: ready TOML, e.g. '"20:30"'.
    ValueError when it can't be done without breaking something (a list over several lines, say)."""
    new = _with_value(text, section, key, value)
    try:
        if tomllib.loads(new).get(section, {}).get(key) == tomllib.loads(f"x = {value}")["x"]:
            return new
    except tomllib.TOMLDecodeError:
        pass
    raise ValueError(f"please change {key} under [{section}] in {settings_file()} by hand")


def _with_value(text, section, key, value):
    lines = text.splitlines()
    head = next((i for i, l in enumerate(lines) if re.match(rf"\s*\[{re.escape(section)}\]\s*(#.*)?$", l)), None)
    if head is None:
        return "\n".join([*lines, *([""] if lines else []), f"[{section}]", f"{key} = {value}"]) + "\n"
    end = next((i for i in range(head + 1, len(lines)) if re.match(r"\s*\[", lines[i])), len(lines))
    for i in range(head + 1, end):
        if m := re.match(rf"(\s*{re.escape(key)}\s*=\s*)(\"[^\"]*\"|\[[^\]]*\]|[^#\s]+)(.*)$", lines[i]):
            lines[i] = m[1] + value + m[3]
            break
    else:
        lines.insert(head + 1, f"{key} = {value}")
    return "\n".join(lines) + "\n"
