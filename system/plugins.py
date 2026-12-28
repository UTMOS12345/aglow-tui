#!/usr/bin/env python3
"""Plugins: parts that can be switched on and off, and vaults (folders of notes) that Aglow may read.

    aglow plugin list                       what is there, what is on
    aglow plugin on | off <name>
    aglow <command of a plugin> …           for example: aglow convert status
    aglow plugin new <name>                 a small working example in your settings folder
    aglow plugin new <name> --vault <dir> [--private <folder in it>]   a folder of notes as a plugin, no code

A plugin is a folder with a plugin.toml and, if it does more than add a vault, a plugin.py with setup(api).
Aglow's own are in system/plugins/, yours in ~/.config/aglow-tui/plugins/. How to write one: docs/plugins.md.

Rules kept here:
  - this module knows no plugin by name, and nothing in Aglow does
  - only plugins that are switched on run code; reading the list runs none
  - everything a plugin adds is called after it (ib, ib_sync), so two plugins can't take each other's names
  - a plugin that fails costs one line or one panel, never the dashboard or the daily note
  - the private folders of a vault are blocked as soon as the plugin is there, on or off
"""

import argparse
import functools
import importlib.util
import inspect
import re
import shutil
import sys
import threading
import tomllib
from collections import namedtuple
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine  # noqa: E402
import place  # noqa: E402

API = 1                                  # grows when an old plugin would no longer work
NAME = re.compile(r"[a-z][a-z0-9]{1,19}")
RESERVED = {"dash", "schedule", "countdown", "maker", "agents", "inbox", "shortcuts", "chat", "calendar", "notes", "memory", "review", "stats",
            "repeat", "work", "today", "day", "history", "deadlines", "projects", "physics", "cards", "drafts", "night", "workers",
            "dashboard", "health", "changes", "main", "skills", "daily", "sources", "plans", "chats", "home", "month", "converter",
            "refresh", "broken", "reindex", "reminder", "stop",
            "recall", "read", "links", "list", "grep", "look", "plan", "search", "shortcut", "open", "system", "worker", "aglow", "capture",
            "card", "remember", "forget", "undo", "note",                     # tools of the chat
            "setup", "doctor", "plugin", "profile", "ai", "ask", "do", "index", "help",        # commands
            "summarize"}                                                      # tasks of the night
PART = re.compile(r"[a-z][a-z0-9_]{0,19}")
LEVELS = ("look", "do", "ask", "hard")   # as in control.py: what may run without a question
LINES = ("home", "brief", "week")        # hooks that give lines of markdown

Vault = namedtuple("Vault", "name folder private search weight")
Panel = namedtuple("Panel", "name file cls view aliases key given")
Look = namedtuple("Look", "name about run")
Action = namedtuple("Action", "name about level run wait")
Source = namedtuple("Source", "name area words run")
Tool = namedtuple("Tool", "name about parameters run level check describe wait")
Command = namedtuple("Command", "name about run")
Night = namedtuple("Night", "name about run auto")
VaultFile = namedtuple("VaultFile", "name why")


class Broken(Exception):
    """The plugin can't be used. The message says why, for the user."""


class Plugin:
    def __init__(self, folder, options=None):
        self.folder, self.name = Path(folder), Path(folder).name
        if not NAME.fullmatch(self.name):
            raise Broken("the folder name must be 2 to 20 small letters or digits and begin with a letter")
        if self.name in RESERVED:
            raise Broken(f"{self.name} is one of Aglow's own words, please rename the folder")
        try:
            m = tomllib.loads((self.folder / "plugin.toml").read_text(encoding="utf-8"))
        except OSError as e:
            raise Broken(f"no readable plugin.toml ({type(e).__name__})") from None
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise Broken(f"plugin.toml is not valid: {e}") from None
        if not isinstance(m.get("api", API), int) or m.get("api", API) > API:
            raise Broken(f"it needs a newer Aglow (plugin api {m.get('api')}, here {API})")
        self.title, self.about = str(m.get("title") or self.name), str(m.get("about") or "")
        vault = m.get("vault") if isinstance(m.get("vault"), dict) else {}
        self.options = place.merged({**vault, **m.get("options", {})}, options or {})
        self.vault = self._vault() if vault else None
        needs = m.get("needs") if isinstance(m.get("needs"), dict) else {}
        here = needs.get(machine.SYSTEM)                          # [needs.windows]: what is different there
        self.needs = {**needs, **(here if isinstance(here, dict) else {})}

    def elsewhere(self):
        """"works only on Linux" when this plugin can't run on this system, else ""."""
        systems = self.needs.get("systems", [])
        return "" if not systems or machine.SYSTEM in systems else "works only on " + " and ".join({"linux": "Linux", "mac": "macOS", "windows": "Windows"}.get(x, x) for x in systems)

    def missing(self):
        """What it needs and this computer has not: [text]. It may work without some of it."""
        out, packages = [], [x for x in self.needs.get("packages", []) if not any(any((place.CODE.parent / ".venv").glob(g)) for g in (f"lib*/python3*/site-packages/{x}", f"Lib/site-packages/{x}"))]
        if programs := [x for x in self.needs.get("programs", []) if not machine.installed(x)]:
            out.append("programs that are not there: " + ", ".join(programs) + (f". Install them with: {self.needs['get']}" if self.needs.get("get") else ""))
        if packages:
            out.append(f"Python packages that are not there: {', '.join(packages)}" + (f". Install them with: {self.needs['install']}" if self.needs.get("install") else ""))
        return out

    def _vault(self):
        o = self.options
        if not o.get("folder"):
            return None                      # the plugin works without it until the user names a folder
        private = o.get("private", [])
        if not isinstance(private, list) or not all(isinstance(p, str) and p.strip() for p in private):
            raise Broken('private must be a list of folder names, like ["diary"]')     # never guess here
        try:
            weight = float(o.get("weight", 1.0))
        except (TypeError, ValueError):
            raise Broken("weight must be a number") from None
        folder = place.expand(o["folder"]).resolve()      # a link must not lead around the private folders
        return Vault(self.name, folder, [(folder / p).resolve() for p in private], bool(o.get("search", True)), weight)

    @property
    def package(self):
        return f"aglow_plugin_{self.name}"

    def module(self, file="plugin"):
        """plugin.py is a package, so its other files are `from . import data`."""
        name = self.package if file == "plugin" else f"{self.package}.{file}"
        old = sys.modules.get(name)
        if old and Path(old.__file__).parent == self.folder:
            return old
        spec = importlib.util.spec_from_file_location(name, self.folder / f"{file}.py",
                                                      submodule_search_locations=[str(self.folder)] if file == "plugin" else None)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod
        try:
            spec.loader.exec_module(mod)
        except BaseException:
            sys.modules.pop(name, None)
            raise
        return mod


class Api:
    """What setup(api) gets. Every name is the plugin's own name, or that name + "_" + yours."""

    def __init__(self, plugin):
        self.plugin, self.name, self.title, self.folder, self.options = plugin, plugin.name, plugin.title, plugin.folder, plugin.options
        self.state = place.STATE / "plugins" / plugin.name        # for working files; make it when you need it
        self.parts = {k: [] for k in ("panel", "look", "action", "tool", "source", "command", "night", "file", "signal", "check", *LINES)}

    def _name(self, name):
        if name and not PART.fullmatch(name):
            raise Broken(f"{name!r} is not a good name: small letters, digits and _")
        return f"{self.name}_{name}" if name else self.name

    def path(self, option):
        """An option that is a file or folder, or None if it is empty."""
        value = self.options.get(option)
        return place.expand(value) if value else None

    def panel(self, file, cls, name="", view=True, aliases=(), key="", **given):
        """A panel for the dashboard: class `cls` (a plate.Plate) in <file>.py. view: it also gets a whole screen and a key.
        key: the key it would like, "-" or one of PANEL_KEYS; it gets another one if that is taken.
        given: values the class gets as attributes, e.g. your data."""
        self.parts["panel"].append(Panel(self._name(name), file, cls, view, tuple(aliases), key, given))

    def look(self, run, about, name=""):
        """Something the agent can look at: run() -> text."""
        self.parts["look"].append(Look(self._name(name), about, run))

    def action(self, name, run, about, level="ask", wait=""):
        """Something the agent can do: run(control, value) -> what happened. level: do = small and harmless,
        ask = he says y/n first, hard = always asks (leaves the computer, costs money, can't be taken back)."""
        if level not in LEVELS[1:]:
            raise Broken(f"level must be one of {', '.join(LEVELS[1:])}")
        self.parts["action"].append(Action(self._name(name or "run"), about, level, run, wait))

    def tool(self, run, about, parameters, level="ask", check=None, describe=None, wait=None, name=""):
        """A tool of its own for the agent, when an action with one value is not enough. run(control, args) -> what happened.
        parameters: {name: text about it, or a list of allowed words}; the first one must be given. level: one of LEVELS, or
        level(args) -> one of them. check(control, args) -> why it can't work, or None, before he is asked.
        describe(args) -> one line for the y/n question. wait: {action: text while it runs}."""
        if not callable(level) and level not in LEVELS:
            raise Broken(f"level must be one of {', '.join(LEVELS)}")
        props = {k: {"type": "string", **({"enum": list(v)} if isinstance(v, (list, tuple)) else {"description": v} if v else {})} for k, v in parameters.items()}
        schema = {"type": "object", "properties": props, "required": list(props)[:1]}
        self.parts["tool"].append(Tool(self._name(name), about, schema, run, level, check, describe, wait or {}))

    def command(self, run, about, name=""):
        """A command for the terminal, `aglow <name> …`: run([words]) -> exit code (None = 0)."""
        self.parts["command"].append(Command(self._name(name), about, run))

    def night(self, run, about, auto=None, name=""):
        """A task for the night shift, the line `- [ ] <name> :: …` in the queue. run(stop, say) -> (worked, short result, Markdown
        for the report); stop() -> True when the time is up, say(text): what it is doing. auto(day) -> what waits, as a text, and "" for nothing:
        then the night shift queues it by itself."""
        self.parts["night"].append(Night(self._name(name), about, run, auto))

    def vault_file(self, path, why=""):
        """A file or folder in the vault that belongs to this plugin. why: the agent may not write there, and is told this.
        Without why it is a file in 99_System that the agent may edit."""
        self.parts["file"].append(VaultFile(path, why))

    def source(self, run, area, words="", name=""):
        """A block of the schedule can show run(day) -> text. Hours count for `area`, also for blocks with these words (a|b)."""
        re.compile(words)
        self.parts["source"].append(Source(self._name(name), area, words, run))

    def signal(self, run):
        """What waits for him: run(now) -> [(key, text, what he can send to the agent)]."""
        self.parts["signal"].append(run)

    def check(self, run):
        """For `aglow doctor`: run() -> list of problems, empty = fine."""
        self.parts["check"].append(run)

    def home(self, run):
        """Lines of Home.md: run(day) -> list."""
        self.parts["home"].append(run)

    def brief(self, run):
        """Lines of the daily brief: run(day) -> list."""
        self.parts["brief"].append(run)

    def week(self, run):
        """Lines of the weekly numbers: run(monday) -> list."""
        self.parts["week"].append(run)


def folders():
    return [place.CODE / "plugins", place.CONFIG / "plugins"]


class Registry:
    """The plugins of this program. names: the ones that are on."""

    def __init__(self, names=(), where=None, options=None):
        self.installed, self.problems, self.apis = {}, {}, None
        self.lock, options = threading.RLock(), options or {}
        for root in where if where is not None else folders():
            for d in sorted(p for p in Path(root).glob("*") if p.is_dir() and p.name[0] not in "._"):
                if d.name in self.installed:
                    self.problems[d.name] = f"{d} is not used: there is already a plugin called {d.name}"
                    continue
                try:
                    self.installed[d.name] = Plugin(d, options.get(d.name))
                except Broken as e:
                    self.problems[d.name] = str(e)
        names = [n for n in names if isinstance(n, str)] if isinstance(names, (list, tuple)) else []
        self.on = [n for n in dict.fromkeys(names) if n in self.installed and not self.installed[n].elsewhere()]
        for n in names:
            if n not in self.installed:
                self.problems.setdefault(n, "it is switched on but not there")
            elif why := self.installed[n].elsewhere():
                self.problems.setdefault(n, why)

    # ----- vaults: only the plugin.toml is needed, no code runs

    @property
    def vaults(self):
        return [self.installed[n].vault for n in self.on if self.installed[n].vault]

    def private(self):
        """Folders nobody may read, of every plugin that is there: switching one off must not open its diary."""
        return [f for p in self.installed.values() if p.vault for f in p.vault.private]

    def extend(self, cfg):
        """The vaults in Aglow's settings: searched, a part of the brain with its own name, read-only for the agent."""
        s, agent = cfg.setdefault("search", {}), cfg.setdefault("agent", {})
        for v in self.vaults:
            path, piece = str(v.folder), v.folder.as_posix() + "/"
            if v.search and path not in s.setdefault("roots", []):
                s["roots"] = [*s["roots"], path]
            s["areas"] = {v.name: [piece], **s.get("areas", {})}
            if v.weight != 1.0:
                s["trust"] = {piece: v.weight, **s.get("trust", {})}
            agent["hubs"] = [*agent.get("hubs", []), path]
        return cfg

    # ----- code

    def loaded(self):
        """[(plugin, its api)] with setup() done. Runs once; a plugin that fails is left out and named in problems."""
        with self.lock:
            if self.apis is None:
                self.apis = []
                for n in self.on:
                    p = self.installed[n]
                    if not (p.folder / "plugin.py").exists():
                        continue
                    api = Api(p)
                    try:
                        p.module().setup(api)
                    except Exception as e:
                        self.failed(p, e)
                        continue
                    self.apis.append((p, api))
            return self.apis

    def failed(self, plugin, e):
        self.problems[plugin.name] = str(e) if isinstance(e, Broken) else f"{type(e).__name__}: {e}"[:200]

    def parts(self, kind):
        out = {}
        for p, api in self.loaded():
            for part in api.parts[kind]:
                out.setdefault(part.name, (p, part))
        return out

    def names(self, kind):
        return list(self.parts(kind))

    def aliases(self):
        return {a: part.name for _, part in self.parts("panel").values() if part.view for a in part.aliases}

    def call(self, kind, *args):
        """[(plugin, answer)] of a hook. A plugin that fails is named in problems and answers None."""
        out = []
        for p, api in self.loaded():
            for run in api.parts[kind]:
                try:
                    out.append((p, run(*args)))
                except Exception as e:
                    self.failed(p, e)
                    out.append((p, None))
        return out

    def lines(self, kind, day):
        """[(plugin, lines)]: a failed one says so in its place."""
        return [(p, [f"- **{p.title}:** could not be read, see `aglow doctor`"] if got is None else [str(x) for x in got])
                for p, got in self.call(kind, day)]

    def waiting(self, day):
        """[(name, text)]: tasks of plugins that the night shift adds by itself. One that fails adds nothing."""
        out = []
        for name, (p, part) in self.parts("night").items():
            try:
                if text := part.auto(day) if part.auto else "":
                    out.append((name, text))
            except Exception as e:
                self.failed(p, e)
        return out

    def look(self, name):
        p, part = self.parts("look")[name]
        try:
            return str(part.run())
        except Exception as e:
            self.failed(p, e)
            return f"the plugin {p.name} could not answer: {type(e).__name__}: {e}"

    def task(self, name, day):
        """What a block with this source is about today, or ""."""
        p, part = self.parts("source")[name]
        try:
            return str(part.run(day) or "")
        except Exception as e:
            self.failed(p, e)
            return f"({p.name} could not be read)"

    def panels(self):
        """{name: (panel, class)} for the dashboard, guarded. Needs Textual."""
        out = {}
        for name, (p, part) in self.parts("panel").items():
            try:
                cls = guarded(getattr(p.module(part.file), part.cls), p, self)
                for key, value in part.given.items():
                    setattr(cls, key, value)
                out[name] = part, cls
            except Exception as e:
                self.failed(p, e)
        return out


def guarded(cls, plugin, registry):
    """The panel class, but an error in it is shown instead of ending the app. Wrapped where it is written, because Textual
    calls on_mount & co. of every class in the family, not only of the last one."""
    def wrap(fn, name):
        def failed(self, e):
            registry.failed(plugin, e)
            if self.is_attached and getattr(self, "said", None) != str(e):
                self.said = str(e)            # once, not every minute
                self.app.notify(f"{plugin.title}: {type(e).__name__}: {e}"[:200], severity="error")
        if inspect.iscoroutinefunction(fn):
            @functools.wraps(fn)
            async def safe(self, *a, **k):
                try:
                    return await fn(self, *a, **k)
                except Exception as e:
                    failed(self, e)
        elif name == "body":
            @functools.wraps(fn)
            def safe(self, *a, **k):
                try:
                    return list(fn(self, *a, **k))
                except Exception as e:
                    failed(self, e)
                    from textual.widgets import Static
                    return [Static(f"{plugin.title} could not be shown: {type(e).__name__}", markup=False)]
        else:
            @functools.wraps(fn)
            def safe(self, *a, **k):
                try:
                    return fn(self, *a, **k)
                except Exception as e:
                    failed(self, e)
        safe.aglow_guard = True
        return safe
    for name, fn in list(vars(cls).items()):
        if inspect.isfunction(fn) and not hasattr(fn, "aglow_guard") and re.match(r"(on_|_on_|action_|watch_)|(reload|body)$", name):
            setattr(cls, name, wrap(fn, name))
    return cls


_current = None
_making = threading.Lock()


def options(name):
    """The settings of a plugin that comes with Aglow, for code that runs without setup()."""
    return Plugin(place.CODE / "plugins" / name, place.settings().get("plugin", {}).get(name)).options


def current():
    """The plugins switched on in the settings. Chosen when Aglow starts: a change needs a restart."""
    global _current
    with _making:
        if _current is None:
            s = place.settings()
            _current = Registry(s.get("plugins", {}).get("on", []), options=s.get("plugin", {}))
        return _current


# ---------- terminal ----------

TOML = '''title = {title}
about = "one line about it"
api = 1
'''
VAULT = '''title = {title}
about = "a folder of notes"
api = 1

[vault]
folder = {folder}
private = {private}          # folders in it that nobody may read, e.g. ["diary"]
search = true         # found by the search and the agent
weight = 1.0          # 1.2 = counts more in a search, 0.8 = less
'''
CODE = '''"""{title}: a plugin for Aglow. See docs/plugins.md."""


def setup(api):
    api.look(lambda: "Hello from {name}", "{name} = a greeting")
    api.brief(lambda day: [f"- **{title}:** hello, it is {{day:%A}}"])
'''


def text(s):
    """A TOML string."""
    import json
    return json.dumps(str(s), ensure_ascii=False)


def switch(name, on):
    """Write it into the user's own settings file."""
    import aglow
    now = place.settings().get("plugins", {}).get("on", [])
    new = [*[n for n in now if n != name], *([name] if on else [])]
    f = place.settings_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    old = f.read_text(encoding="utf-8") if f.exists() else ""
    aglow.write_safe(f, place.with_value(old, "plugins", "on", "[" + ", ".join(map(text, new)) + "]"))


def vault_folder(folder, private=(), searched=()):
    """(folder, private folders in it) of a folder of notes, checked. A private folder that is not there is an error:
    a typing mistake must not leave a diary open. searched: folders that Aglow searches already."""
    f = Path(folder).expanduser().resolve()
    if not f.is_dir():
        raise Broken(f"{folder} is not a folder")
    if place.HOME.resolve().is_relative_to(f):
        raise Broken("please choose the folder with your notes, not your whole home folder")
    for r in (Path(r).resolve() for r in searched):
        if f.is_relative_to(r) or r.is_relative_to(f):
            raise Broken(f"Aglow searches {r} already, and {f} is " + ("the same folder" if f == r else "a part of it" if f.is_relative_to(r) else "around it"))
    for p in private:
        inside = (f / p).resolve()
        if inside == f or not inside.is_relative_to(f) or not inside.is_dir():
            raise Broken(f"there is no folder {p} in {f}")
    return f, list(private)


def free_name(words):
    """A name for a new plugin, made from the name of a folder."""
    base = re.sub(r"^[0-9]+|[^a-z0-9]", "", words.lower())[:20]
    for name in (base, f"my{base or 'notes'}"[:20], *(f"{(base or 'notes')[:17]}{n}" for n in range(2, 1000))):
        if NAME.fullmatch(name) and name not in RESERVED and not any((root / name).exists() for root in folders()):
            return name
    raise Broken("no free name for the plugin")


def create(name, vault=None, private=(), title=None):
    if not NAME.fullmatch(name):
        raise Broken("a name is 2 to 20 small letters or digits and begins with a letter")
    if name in RESERVED:
        raise Broken(f"{name} is one of Aglow's own words, take another name")
    if any((root / name).exists() for root in folders()):
        raise Broken(f"there is already a plugin called {name}")
    if vault is not None:
        vault, private = vault_folder(vault, private)
    d = place.CONFIG / "plugins" / name
    d.mkdir(parents=True)
    title = title or name.capitalize()
    (d / "plugin.toml").write_text((VAULT.format(title=text(title), folder=text(vault), private="[" + ", ".join(map(text, private)) + "]") if vault else TOML.format(title=text(title))), encoding="utf-8")
    if not vault:
        (d / "plugin.py").write_text(CODE.format(title=title, name=name), encoding="utf-8")
    return d


def run(argv):
    """`aglow <word> …` when the word is no command of Aglow itself."""
    reg, (word, *rest) = current(), argv
    commands = reg.parts("command")
    if word in commands:
        return commands[word][1].run(rest) or 0
    if word in reg.installed and word not in reg.on:
        print(f"{word} is a plugin that is off: aglow plugin on {word}", file=sys.stderr)
    elif word in reg.problems:
        print(f"the plugin {word} does not work: {reg.problems[word]}", file=sys.stderr)
    else:
        print(f"aglow: there is no command {word}: aglow help", file=sys.stderr)
    return 1


def show_commands():
    for name, (_, part) in current().parts("command").items():
        print(f"  aglow {name:<14} {part.about}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aglow plugin", description="Switch parts of Aglow on and off, and add folders of notes.")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("list")
    for c in ("on", "off"):
        sub.add_parser(c).add_argument("name")
    sub.add_parser("commands")
    new = sub.add_parser("new")
    new.add_argument("name")
    new.add_argument("--vault", metavar="FOLDER", help="a folder of notes; needs no code")
    new.add_argument("--private", metavar="NAME", action="append", default=[], help="a folder in it that nobody may read (can be repeated)")
    a = ap.parse_args(argv)
    reg = current()
    try:
        if a.cmd == "new":
            if a.private and not a.vault:
                raise Broken("--private needs --vault")
            d = create(a.name, a.vault, a.private)
            print(f"made {d}\nlook at the files, then: aglow plugin on {a.name}")
        elif a.cmd in ("on", "off"):
            if a.cmd == "on" and a.name not in reg.installed:
                raise Broken(reg.problems.get(a.name) or f"there is no plugin called {a.name}: aglow plugin list")
            if a.cmd == "on" and (why := reg.installed[a.name].elsewhere()):
                raise Broken(f"{reg.installed[a.name].title} {why}")
            switch(a.name, a.cmd == "on")
            own = a.cmd == "on" and place.CODE not in reg.installed[a.name].folder.parents and (reg.installed[a.name].folder / "plugin.py").exists()
            print(f"{a.name} is {a.cmd}. Start Aglow again to see it." + ("\nIts code runs with all your rights: only use plugins you trust." if own else ""))
            for x in reg.installed[a.name].missing() if a.cmd == "on" else []:
                print(f"It wants {x}")
        elif a.cmd == "commands":
            show_commands()
        else:
            reg.loaded()
            for n, p in reg.installed.items():
                print(f"{'on ' if n in reg.on else 'off'}  {n:<12} {p.about}" + (f"  [{p.vault.folder}]" if p.vault else ""))
            for n, why in reg.problems.items():
                print(f"!    {n:<12} {why}")
    except (Broken, OSError, ValueError) as e:
        print(f"aglow plugin: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    # one copy of this module: a plugin that imports it must see the same registry
    sys.modules["plugins"] = sys.modules["__main__"]
    sys.exit(run(sys.argv[2:]) if sys.argv[1:2] == ["run"] and sys.argv[2:] else main())
