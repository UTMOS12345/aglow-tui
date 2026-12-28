"""Pure helpers for the TUI dashboard layout (no Textual, so they are easy to test).

A layout is saved in tui.json under "dashboard":

    {"split": "columns", "groups": [
        {"size": 4, "panels": [{"name": "schedule", "size": 6}, {"name": "calendar", "size": 4}]},
        {"size": 4, "panels": [{"name": "countdown", "size": 4}]}]}

With "columns" a group is a column (its size = width, the size of a panel = height). With "rows" a group is a
row (its size = height, the size of a panel = width). Sizes are shares: 8 gets twice the room of 4.

Every function that changes something returns a NEW layout, so an old one can be kept for undo.
"""

from copy import deepcopy

SPLITS = ["columns", "rows"]
SIZE, SIZE_MAX = 4, 12     # normal and biggest share (smallest is 1)
GROUPS_MAX = 4             # columns (or rows made at the edge); more would be too narrow to read
MIN_W, MIN_H = 24, 6       # smallest panel in terminal cells; if there is no room the dashboard scrolls
WIDER = {"calendar": 33}   # panels that need more: a week has seven days
STEP = {"left": -1, "up": -1, "right": 1, "down": 1}


def panel(name, size=SIZE):
    return {"name": name, "size": size}


def default():
    return {"split": "columns", "groups": [
        {"size": SIZE, "panels": [panel("schedule"), panel("maker")]},
        {"size": SIZE, "panels": [panel("countdown"), panel("inbox")]}]}


# ---------- reading ----------

def names(layout):
    return [p["name"] for g in layout["groups"] for p in g["panels"]]


def find(layout, name):
    """(group number, place in the group), or None."""
    for g, group in enumerate(layout["groups"]):
        for i, p in enumerate(group["panels"]):
            if p["name"] == name:
                return g, i
    return None


def from_plates(plates):
    """The old setting: four names for a fixed 2x2 grid, row by row."""
    groups = [{"size": SIZE, "panels": [panel(n) for n in dict.fromkeys(plates[c:4:2])]} for c in (0, 1)]
    return {"split": "columns", "groups": groups}


def _size(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return max(1, min(SIZE_MAX, round(value))) if ok else SIZE


def load(conf, known):
    """(layout, problems) from tui.json. The file can be edited by hand, so nothing in it may crash the TUI."""
    raw, problems = conf.get("dashboard"), []
    if raw is None and isinstance(conf.get("plates"), list):
        raw = from_plates([p for p in conf["plates"] if isinstance(p, str)])
    if raw is None:
        return default(), problems
    if not isinstance(raw, dict) or not isinstance(raw.get("groups"), list):
        return default(), ["dashboard in tui.json is not readable, showing the standard one"]
    groups, seen = [], set()
    for g in raw["groups"]:
        panels = []
        for p in (g.get("panels") if isinstance(g, dict) and isinstance(g.get("panels"), list) else []):
            p = {"name": p} if isinstance(p, str) else p
            name = p.get("name") if isinstance(p, dict) else None
            if not isinstance(name, str) or name not in known:
                problems.append(f"no panel called {name!r}")
            elif name not in seen:
                seen.add(name)
                panels.append(panel(name, _size(p.get("size"))))
        if panels:
            groups.append({"size": _size(g.get("size")), "panels": panels})
    split = raw.get("split") if raw.get("split") in SPLITS else "columns"
    return {"split": split, "groups": groups}, problems


# ---------- where everything goes on the screen ----------

def shares(total, sizes, least):
    """Split `total` cells by size; nobody gets less than their `least`, even if the sum is then more than `total`."""
    out, free, room = list(least), set(range(len(sizes))), total
    while free:
        whole = sum(sizes[i] for i in free)
        small = {i for i in free if room * sizes[i] / whole < least[i]}
        if not small:
            break
        free -= small
        room -= sum(least[i] for i in small)
    done = used = 0
    for i in sorted(free):
        done += sizes[i]
        end = round(room * done / whole)
        out[i], used = end - used, end
    return out


def regions(layout, width, height):
    """{name: (x, y, width, height)} in terminal cells."""
    out, groups = {}, layout["groups"]
    cols = layout["split"] == "columns"
    across, along = (width, height) if cols else (height, width)
    wide = [[WIDER.get(p["name"], MIN_W) for p in g["panels"]] for g in groups]
    least = [max(w) if cols else MIN_H for w in wide]
    a = 0
    for group, thick, w in zip(groups, shares(across, [g["size"] for g in groups], least), wide):
        b = 0
        for p, long in zip(group["panels"], shares(along, [p["size"] for p in group["panels"]],
                                                   [MIN_H] * len(w) if cols else w)):
            out[p["name"]] = (a, b, thick, long) if cols else (b, a, long, thick)
            b += long
        a += thick
    return out


# ---------- moving around ----------

def _inside(layout, direction):
    """Does this direction stay inside a group (up/down in a column, left/right in a row)?"""
    return (direction in ("up", "down")) == (layout["split"] == "columns")


def _middle(group, i):
    """Middle of panel i as a part (0-1) of its group."""
    sizes = [p["size"] for p in group["panels"]]
    return (sum(sizes[:i]) + sizes[i] / 2) / sum(sizes)


def neighbour(layout, name, direction):
    """The panel next to `name` in that direction, or None at the edge."""
    g, i = find(layout, name)
    step = STEP[direction]
    if _inside(layout, direction):
        panels = layout["groups"][g]["panels"]
        return panels[i + step]["name"] if 0 <= i + step < len(panels) else None
    if not 0 <= g + step < len(layout["groups"]):
        return None
    group, at = layout["groups"][g + step], _middle(layout["groups"][g], i)
    return min((abs(_middle(group, j) - at), j, p["name"]) for j, p in enumerate(group["panels"]))[2]


# ---------- changing ----------

def add(layout, name, near=None):
    """Put a new panel after `near`, or at the end of the group with the fewest panels."""
    new = deepcopy(layout)
    if name in names(new):
        return new
    at = find(new, near) if near else None
    if at:
        new["groups"][at[0]]["panels"].insert(at[1] + 1, panel(name))
    elif new["groups"]:
        min(new["groups"], key=lambda g: len(g["panels"]))["panels"].append(panel(name))
    else:
        new["groups"].append({"size": SIZE, "panels": [panel(name)]})
    return new


def remove(layout, name):
    new = deepcopy(layout)
    for g in new["groups"]:
        g["panels"] = [p for p in g["panels"] if p["name"] != name]
    new["groups"] = [g for g in new["groups"] if g["panels"]]
    return new


def replace(layout, name, other):
    """Show another panel in the same place."""
    new = deepcopy(layout)
    g, i = find(new, name)
    new["groups"][g]["panels"][i]["name"] = other
    return new


def move(layout, name, direction):
    """Inside a group: swap with the next panel. Across: go into the next column (row), or start a new one at the edge."""
    new = deepcopy(layout)
    groups, (g, i), step = new["groups"], find(new, name), STEP[direction]
    panels = groups[g]["panels"]
    if _inside(new, direction):
        if 0 <= i + step < len(panels):
            panels[i], panels[i + step] = panels[i + step], panels[i]
        return new
    at = _middle(groups[g], i)
    if 0 <= g + step < len(groups):
        target = groups[g + step]
        place = sum(_middle(target, j) < at for j in range(len(target["panels"])))
        target["panels"].insert(place, panels.pop(i))
        if not panels:
            groups.pop(g)
    elif len(panels) > 1 and len(groups) < GROUPS_MAX:
        groups.insert(g + (step > 0), {"size": SIZE, "panels": [{**panels.pop(i), "size": SIZE}]})
    return new


def resize(layout, name, side, step):
    """Make a panel wider/taller (`side` = "width" or "height"). A width in columns belongs to the whole column."""
    new = deepcopy(layout)
    g, i = find(new, name)
    group = new["groups"][g]
    whole = (side == "width") == (new["split"] == "columns")
    row = new["groups"] if whole else group["panels"]
    if len(row) > 1:                             # alone it already has all the room
        one = group if whole else group["panels"][i]
        one["size"] = max(1, min(SIZE_MAX, one["size"] + step))
    return new


def flip(layout):
    """Columns <-> rows. Panels stay about where they are: what was side by side stays side by side."""
    old = layout["groups"]
    groups = []
    for i in range(max((len(g["panels"]) for g in old), default=0)):
        having = [g for g in old if i < len(g["panels"])]
        groups.append({"size": _size(sum(g["panels"][i]["size"] for g in having) / len(having)),
                       "panels": [panel(g["panels"][i]["name"], g["size"]) for g in having]})
    return {"split": SPLITS[1 - SPLITS.index(layout["split"])], "groups": groups}
