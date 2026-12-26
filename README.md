# Aglow

A second brain and command centre that runs in the terminal. One place that shows my day and finds my own notes.

![The dashboard with demo data](docs/dashboard.png)

## Try it

You need Linux and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/UTMOS12345/aglow-tui
cd aglow-tui
uv run demo.py
```

The demo uses a temporary folder with invented notes and plans. It does not read your files. Press `?` for help and `q` to quit.

## What it does

- **Dashboard:** today's schedule, deadlines, projects and school tasks, read from plain Markdown files
- **Search:** finds notes by meaning (local embeddings through Ollama) and by keywords; without Ollama it uses keywords only
- **Chat agent:** reads your notes, gives hints instead of answers for learning questions, and asks before it changes anything
- **Night shift:** works through a queue of tasks with a local model while you sleep
- **Note converter:** turns photos, PDFs and rough text into clean notes that wait for your approval

The dashboard, calendar and keyword search work without any AI model.

## Use it with your own notes

Clone it, then edit `system/config.toml`: set the paths to your vault and plan files, your `goal`, and any `[private]` folders that must never be read. Start it with `system/bin/aglow`.

Optional: `llama-server` with a Qwen model (path in `system/qwen.py`), Ollama with `nomic-embed-text`, Claude Code, `bwrap` for the command sandbox.

## Privacy

The local model, embeddings and search run on your computer. Two parts can send text to a cloud service: the Claude mode of the chat, and the note converter, which can use Claude to read pages and check facts.

## Tests

```sh
cd system && uv run python -m unittest
```

## How it was made

I decide what Aglow does and how it should work, and I use it every day. **Most of the code was written with AI** (Claude, with a local Qwen model for smaller tasks).

## Licence

MIT
