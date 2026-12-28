# Plugins

A plugin is a part of Aglow that you can switch on and off. There are two kinds:

| Kind | What it is | Code |
|---|---|---|
| **Vault** | a folder of notes that Aglow may search and read, but never change | none |
| **Plugin with code** | a screen, a dashboard panel, lines in the daily note, something the chat can look at or do | Python |

One plugin can be both. All plugins are off until you switch them on.

```sh
aglow plugin list                              # what is there, what is on, what is broken
aglow plugin on ib                             # then start Aglow again
aglow plugin off ib
aglow plugin new club --vault ~/Documents/club --private diary   # a folder of notes
aglow plugin new hello                         # a small working example with code
```

Plugins that come with Aglow are in `system/plugins/`. Yours are in `~/.config/aglow-tui/plugins/`.

**The code of a plugin runs with all your rights, like any other program.** Read it before you switch it on.

## A vault

`aglow plugin new club --vault ~/Documents/club --private diary` writes this `plugin.toml`:

```toml
title = "Club"
about = "a folder of notes"
api = 1

[vault]
folder = "~/Documents/club"
private = ["diary"]   # folders in it that nobody may read
search = true         # found by the search and the chat
weight = 1.0          # 1.2 = counts more in a search, 0.8 = less
```

- The chat can search in this vault alone, by the name of the plugin (`club`).
- Nothing in Aglow writes into it.
- The `private` folders stay blocked when the plugin is off, too. If the list is not valid, the vault is not used at all.
- `aglow setup` can add a vault, too: it asks for a folder of notes that you have already.

## A plugin with code

A folder `~/.config/aglow-tui/plugins/water/` with two files. The name of the folder is the name of the plugin: 2 to 20 small letters or digits.

`plugin.toml`:

```toml
title = "Water"
about = "glasses of water today"
api = 1

[options]
goal = 8
```

`plugin.py`:

```python
def setup(api):
    file = api.state / "glasses.txt"

    def count():
        return int(file.read_text()) if file.exists() else 0

    def look():
        return f"{count()} of {api.options['goal']} glasses"

    def drink(control, value):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(str(count() + 1))
        return look()

    api.look(look, "water = glasses of water today")
    api.action("drink", drink, "count one more glass", level="do")
    api.brief(lambda day: [f"- **Water:** {look()}"])
    api.panel("panel", "Water", count=staticmethod(look))
```

`panel.py`, only loaded when the dashboard is open:

```python
from textual.widgets import Static

from plate import Plate


class Water(Plate):
    TITLE = "water"
    ABOUT = "glasses of water today"

    def body(self):
        yield Static(id="water-text")

    def reload(self):
        self.query_one("#water-text", Static).update(self.count())
```

After `aglow plugin on water` it has a screen (key 5 if it is the first plugin, then F2, F3, …), a panel for the dashboard (`w`, then `a`), a line in the daily brief, and the chat can answer "how much water?" and count a glass.

## What `api` can do

| Call | What it adds |
|---|---|
| `api.panel(file, cls, name="", view=True, aliases=(), key="", **given)` | a panel, class `cls` in `<file>.py`; `view=True` gives it a screen and a key (`key`: the one it would like, `5`, `-` or `f2` to `f12`); `given` become attributes of the class |
| `api.look(run, about, name="")` | something the chat can look at: `run()` → text |
| `api.action(name, run, about, level="ask", wait="")` | something the chat can do: `run(control, value)` → what happened |
| `api.tool(run, about, parameters, level="ask", check=None, describe=None, wait=None, name="")` | a tool of its own for the chat, when one value is not enough: `run(control, args)` → what happened |
| `api.command(run, about, name="")` | a command for the terminal, `aglow <name> …`: `run([words])` |
| `api.night(run, about, auto=None, name="")` | a task for the night shift: `run(stop, say)` → (worked, short result, report); `auto(day)` → what waits, then it is queued by itself |
| `api.vault_file(path, why="")` | a file in `99_System` that the chat may edit; with `why`: a folder where it may not write |
| `api.source(run, area, words="", name="")` | a schedule block can show `run(day)` → text; its hours count for `area` |
| `api.signal(run)` | what waits for you: `run(now)` → `[(key, text, message for the chat)]` |
| `api.home(run)`, `api.brief(run)`, `api.week(run)` | lines of Markdown in `Home.md`, the daily brief, the weekly numbers: `run(day)` → list |
| `api.check(run)` | for `aglow doctor`: `run()` → list of problems |
| `api.options`, `api.path("option")` | the settings, and a setting that is a file |
| `api.state` | your folder for working files (make it before you write) |

Names are put behind the name of the plugin: `api.action("drink", …)` in `water` becomes `water_drink`. So two plugins can't take each other's names.

**Levels of an action**

| Level | Use it for |
|---|---|
| `do` | small and harmless, runs at once |
| `ask` | everything else; the user says yes or no first |
| `hard` | sends something out, costs money or can't be taken back; always asks |

## Settings

The user changes options in `~/.config/aglow-tui/config.toml`:

```toml
[plugins]
on = ["water", "ib"]

[plugin.water]
goal = 10
```

`[plugin.<name>]` also changes the `[vault]` part: `folder`, `private`, `search`, `weight`.

## When something goes wrong

A mistake in a plugin does not stop Aglow. A panel shows its error in its own place, a line in a note says "could not be read", and `aglow plugin list` and `aglow doctor` say what happened.

`api = 1` is the version of these rules. It only grows when old plugins would stop working.

## Programs and packages it needs

```toml
[needs]
systems = ["linux"]                      # leave it out if it works everywhere: linux, windows, mac
programs = ["pandoc", "tesseract"]
packages = ["sympy"]
install = "uv sync --extra convert"      # how to get the packages

[needs.windows]                          # only what is different there (also: linux, mac)
programs = ["pandoc"]
get = "aglow convert install"            # how to get the programs
```

`aglow plugin on` and `aglow doctor` say what is missing. The plugin still starts: maybe it works without some of them.

## Tests

Put them into a folder `tests` in the plugin. `python run_tests.py water` runs them for a plugin in `system/plugins/`.

## Bigger examples to read

- `system/plugins/ib/`: a screen, an update script, lines in the notes.
- `system/plugins/convert/`: the note converter, 15,000 lines behind one small `plugin.py`: a screen, a command, a tool, a task for the night.
