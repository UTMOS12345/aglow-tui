# Aglow

A second brain and command centre that runs in the terminal. One place that shows my day and finds my own notes.

![A tour of Aglow: dashboard, work log, cards, note converter, search, chat](docs/media/tour.gif)

The data in the video and the pictures is made up. The answers of the chat are really from the local model (it makes mistakes, so it shows which notes it used); only the waiting is cut.

## Try it

You need Linux and [uv](https://docs.astral.sh/uv/).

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

You get a folder for your notes (`~/aglow-notes`), plan files that explain their own format, and a settings file. If you have a folder of notes already, Aglow can search it too and never changes it.

- `system/bin/aglow help` lists all commands.
- `system/bin/aglow profile` shows the types and changes yours.
- `system/bin/aglow setup` runs the setup again. It never overwrites a file, it only adds what is missing. `setup --help` shows how to run it without questions.
- `system/bin/aglow doctor` says what is missing.
- Your settings are in `~/.config/aglow-tui/config.toml`. Only lines that differ from `system/config.toml` need to stand there, for example `[private]` folders that must never be read.

Optional: `llama-server` (llama.cpp) with a chat model, its path stands under `[qwen]` in the settings; Ollama with `nomic-embed-text`; Claude Code; `bwrap` for the command sandbox.

## The core and its plugins

The core is small and needs only Python and Textual. Parts that not everybody needs are plugins, and so are more folders of notes. All of them are off until you switch them on.

| Part | What it is | Switch it on |
|---|---|---|
| Core | dashboard, work log, cards, search, chat, night shift | always on |
| `convert` | note converter: photos, PDFs, rough text → notes | `aglow plugin on convert`, then `uv sync --extra convert` |
| `ib` | marks and tasks of the IB Diploma | `aglow plugin on ib` |
| Your notes | another folder of notes, no code needed | `aglow plugin new club --vault ~/Documents/club` |
| Your own | a panel, a command, a tool for the chat, a task for the night | `aglow plugin new hello` |

`aglow` stands for `system/bin/aglow`. How to write a plugin: [docs/plugins.md](docs/plugins.md).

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

They write into temporary folders and do not read your notes. A test that needs a program you do not have (for example `xelatex`) fails or is skipped; `aglow doctor` says which one is missing.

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
