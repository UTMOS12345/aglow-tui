# Types

A type is a ready-made Aglow: which screens you see, the dashboard, the day and the plugins. The first setup asks for one.

```sh
aglow profile                # the types, a * stands at yours
aglow profile use student    # then start Aglow again
```

| Type | Screens | For |
|---|---|---|
| `minimal` | dashboard, schedule, deadlines, inbox, calendar | a quiet start, no AI, nothing more to install |
| `student` | + chat, cards | school day, homework, exams |
| `ib` | + marks and tasks (plugin `ib`) | the IB Diploma |
| `maker` | dashboard, schedule, deadlines, projects, workers, inbox, shortcuts, chat, calendar | building things, code in the background |
| `full` | all of them | everything, as in the video |

## What changes and what stays

Taking a type writes `[screen]` and `[plugins]` in `~/.config/aglow-tui/config.toml`, and the dashboard and schedule in `tui.json` beside it.

- Your notes, logs, cards and shortcuts stay.
- A schedule that you have changed stays, too.
- A dashboard that you have changed is copied to `tui.json.before` first.
- Plugins you switched on yourself stay on. Those that only came with the old type go off.
- A hidden screen is not gone: add its name to `views` under `[screen]`, or take the type `full`.

## Your own type

Write `~/.config/aglow-tui/profiles/music.toml`, then `aglow profile use music`. It is one file, so you can give it to a friend.

```toml
title = "Music"
about = "practice every day, concerts as deadlines"
plugins = []
views = ["schedule", "countdown", "inbox", "calendar", "memory"]
dashboard = [["schedule"], ["countdown", "repeat"]]      # columns, and the panels in each from top to bottom
schedule = [
    "08:30-15:00 School",
    "16:00-17:00 Piano | main",                          # | main: shows the task of today from your main plan
    "19:00-19:30 Theory | physics",                      # | physics: the study plan · | skills: the skills plan
    "22:30-07:00 Sleep",
]
```

Only `title` is really needed. No `views` means all screens, no `dashboard` the normal one, no `schedule` leaves the schedule as it is.
