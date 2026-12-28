# Aglow

A second brain and command centre that runs in the terminal. One place that shows my day and finds my own notes.

![A tour of Aglow: dashboard, work log, cards, note converter, search, chat](docs/media/tour.gif)

The data in the video and the pictures is made up. The answers of the chat are really from the local model (it makes mistakes, so it shows which notes it used); only the waiting is cut.

## Try it

You need [uv](https://docs.astral.sh/uv/) and git, on Linux or Windows. On Windows, get both like this and then open a new terminal:

```powershell
winget install astral-sh.uv Git.Git
```

Then, on both:

```sh
git clone https://github.com/UTMOS12345/aglow-tui
cd aglow-tui
uv run demo.py
```

The demo uses a temporary folder with invented notes and plans. It does not read your notes. Press `?` for help and `q` to quit.

| Try this | Keys |
|---|---|
| Start the block of now, write a line into its log | `b`, then `i` |
| Answer a card that is due | `=`, then `enter`, `space`, `3` |
| Read a note that the converter made from rough text | `-`, then `enter` |
| Search | `/`, then `why can the arm not lift more` |
| Build your own dashboard | `w`, then `shift` + arrows |

## Pick your type

Not everybody needs everything. The first setup asks which type fits you, and `aglow profile use …` changes it later. Your notes stay as they are.

| Type | What you get | Try it with made-up data |
|---|---|---|
| **Minimal** | your day, deadlines and an inbox; no AI | `uv run demo.py minimal` |
| **Student** | + cards, work log, chat | `uv run demo.py student` |
| **IB student** | + marks, tasks and the score you need | `uv run demo.py ib` |
| **Maker** | projects, work log, workers that code in the background | `uv run demo.py maker` |
| **Full** | every screen | `uv run demo.py full` |

![Four types: minimal, student, IB student, maker](docs/media/types.png)

A type is one small file, so you can make your own and share it: [docs/types.md](docs/types.md).

## What it does

| | |
|---|---|
| **Dashboard and work log**<br>Today's blocks, deadlines and projects, read from plain Markdown files. `b` starts and ends a block, and Aglow keeps the log.<br><br>![Dashboard](docs/media/dashboard.png) | **Cards**<br>Questions and problems come back shortly before you would forget them (FSRS). You write the answers yourself.<br><br>![Cards](docs/media/memory.png) |
| **Chat agent**<br>Knows your notes, plans and logs. Small changes can be taken back with `/undo`, big ones need your yes.<br><br>![Chat](docs/media/chat.png) | **Note converter** (plugin)<br>Photos, PDFs and rough text become clean notes. Facts are checked, and nothing is filed without your yes.<br><br>![Converter](docs/media/note.png) |
| **Search**<br>Finds notes by meaning (local embeddings through Ollama) and by keywords. Without Ollama it uses keywords only.<br><br>![Search](docs/media/search.png) | **Night shift**<br>Works through a queue of tasks with a local model while you sleep: summaries, drafts, code with tests in a sandbox. In the morning a report waits in the inbox. |

The dashboard, calendar, cards, work log and keyword search work without any AI model.

## Use it with your own notes

Clone it and start it. The first start asks a few questions, shows what it will make, and makes it only after your yes:

```sh
system/bin/aglow
```

On Windows: `system\bin\aglow`. All commands below are the same there.

You get a folder for your notes (`~/aglow-notes`), plan files that explain their own format, and a settings file. If you have a folder of notes already, Aglow can search it too and never changes it.

- `system/bin/aglow help` lists all commands.
- `system/bin/aglow profile` shows the types and changes yours.
- `system/bin/aglow setup` runs the setup again. It never overwrites a file, it only adds what is missing. `setup --help` shows how to run it without questions.
- `system/bin/aglow doctor` says what is missing.
- Your settings are in `~/.config/aglow-tui/config.toml`. Only lines that differ from `system/config.toml` need to stand there, for example `[private]` folders that must never be read.

Optional: the local AI (next part), Claude Code, and on Linux `bwrap`, the sandbox for commands of the AI.

## The local AI

Everything without AI works from the start. For the chat, the workers, the night shift and the search by meaning you need two free programs. Both run only on your computer:

| Program | For | Windows | Linux |
|---|---|---|---|
| `llama-server` (llama.cpp) | chat, workers, night shift | `winget install llama.cpp` | your package manager, or [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/docs/install.md) |
| Ollama (2 GB), then `ollama pull nomic-embed-text` | search by meaning | `winget install Ollama.Ollama` | [ollama.com](https://ollama.com) |

On Windows, open a new terminal after the installation.

```sh
aglow ai            # what is there, what is missing, and which model fits this computer
aglow ai use 1      # take a model from the list
aglow ai test       # start it and ask one question
```

Aglow downloads nothing by itself: `aglow ai` shows where to get a model (from 3 GB) and finds the ones you have, also those of LM Studio and llama.cpp. `llama-server` decides by itself how much of the model goes to the graphics card.

## Linux and Windows

| | Linux | Windows |
|---|---|---|
| Dashboard, work log, cards, search, chat, night shift, `ib` | yes | yes |
| Workers read and edit files | yes | yes |
| Workers and the chat run commands, `/self` | yes, in a sandbox | not yet: it is switched off |
| Note converter (`convert`) | yes, in a sandbox (bubblewrap) | yes, in a sandbox (AppContainer, a part of Windows) |
| Reminder for cards | systemd timer | Task Scheduler |

GitHub tests every change on a clean Linux and a clean Windows: all tests, and the dashboard in a real terminal. The installation of both AI programs and a first answer were tested on Windows, too, but on a computer without a graphics card. The note converter is tested on Windows from the installation to the finished PDF; the reading of photos by an AI was only tried on Linux. macOS and WSL are not tested. If something breaks, please open an issue with what `aglow doctor` says.

## The core and its plugins

The core is small and needs only Python and Textual. Parts that not everybody needs are plugins, and so are more folders of notes. All of them are off until you switch them on.

| Part | What it is | Switch it on |
|---|---|---|
| Core | dashboard, work log, cards, search, chat, night shift | always on |
| `convert` | note converter: photos, PDFs, rough text → notes | `aglow plugin on convert`, then `uv sync --extra convert` and [its programs](#the-note-converter) |
| `ib` | marks and tasks of the IB Diploma | `aglow plugin on ib` |
| Your notes | another folder of notes, no code needed | `aglow plugin new club --vault ~/Documents/club` |
| Your own | a panel, a command, a tool for the chat, a task for the night | `aglow plugin new hello` |

`aglow` stands for `system/bin/aglow` (Windows: `system\bin\aglow`). How to write a plugin: [docs/plugins.md](docs/plugins.md).

### The note converter

It needs pandoc, LaTeX, ImageMagick, Poppler and Tesseract. On Linux take them from your package manager, with `bwrap` and `rsvg-convert`. On Windows Aglow can get them:

```sh
aglow plugin on convert
uv sync --extra convert
aglow convert install       # Windows: shows what is missing and installs it after your yes (about 250 MB)
aglow doctor
```

Calculations that the AI writes, and LaTeX with its pictures, run in a sandbox: no internet, none of your files, limits for time and memory. On Windows it is an AppContainer, as in web browsers. Before it is used, a small program inside tries to get out; if that works, nothing is run. [winbox.py](system/winbox.py) explains it.

## How it works

![Architecture](docs/media/architecture.png)

| Layer | What was used |
| :--- | :--- |
| Data | Markdown files + JSON for state |
| Interface | Textual TUI, terminal commands, AI chat |
| Local AI | Qwen 35B on llama.cpp (~35 tokens/s), `nomic-embed-text` on Ollama |
| Search | Meaning (vectors) + keywords (BM25) |
| Book search | SQLite with full-text search (FTS5) |
| Agents | Sandboxed workers, night queue, MCP server for Claude |

## Privacy

The local model, embeddings and search run on your computer. Two parts can send something out: the Claude mode of the chat, and the note converter. The converter can use Claude to read pages and check facts, and looks up single facts on Wikipedia with a few search words.

## Tests

```sh
uv run --all-extras run_tests.py              # all tests, about 25 s
uv run --all-extras run_tests.py memory ib    # only some of them
```

They write into temporary folders and do not read your notes. If a plugin needs a program you do not have (for example `xelatex`), its tests are left out, and the first line says so.

The pictures and the video are made by `uv run --all-extras docs/record.py`.

## How it was made

I designed the structure and tech stack of Aglow and how it should work, and I use it in everyday life. **Most of the code was written with AI** (a combination of Claude and a local Qwen model).

## Todo

- [x] Faster search with Python's built-in `math.sumprod`
- [x] Safer writes: a crash leaves the old note or the new one, never half of it
- [x] Run the tests in parallel
- [ ] Move the notes index from JSON to SQLite

## Licence

MIT
