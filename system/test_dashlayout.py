import json
import unittest

import dashlayout as dl

KNOWN = ["schedule", "countdown", "maker", "ib", "stats", "calendar"]


def layout(*groups, split="columns"):
    """layout(["a", "b"], ["c"]) with normal sizes."""
    return {"split": split, "groups": [{"size": 4, "panels": [dl.panel(n) for n in g]} for g in groups]}


def shape(lay):
    return [[p["name"] for p in g["panels"]] for g in lay["groups"]]


class LoadTest(unittest.TestCase):
    def test_old_plates_keep_their_places(self):
        lay, problems = dl.load({"plates": ["schedule", "countdown", "maker", "ib"]}, KNOWN)
        self.assertEqual((lay, problems), (dl.default(), []))
        spots = dl.regions(lay, 100, 40)
        self.assertEqual([spots[n][:2] for n in ("schedule", "countdown", "maker", "ib")],
                         [(0, 0), (50, 0), (0, 20), (50, 20)])

    def test_nothing_saved(self):
        self.assertEqual(dl.load({}, KNOWN), (dl.default(), []))

    def test_saved_layout_survives_json(self):
        lay = dl.resize(dl.add(dl.default(), "calendar"), "calendar", "height", 3)
        self.assertEqual(dl.load({"dashboard": json.loads(json.dumps(lay))}, KNOWN), (lay, []))

    def test_empty_dashboard_stays_empty(self):
        self.assertEqual(dl.load({"dashboard": layout(), "plates": ["ib"]}, KNOWN)[0]["groups"], [])

    def test_hand_edits_never_crash(self):
        raw = {"split": "diagonal", "groups": [
            {"size": "big", "panels": ["ib", {"name": "ib"}, {"name": "clock"}, {"name": "stats", "size": 99}, 7]},
            {"panels": None}, "x", {"size": 2, "panels": [{"name": ["ib"]}]}]}
        lay, problems = dl.load({"dashboard": raw}, KNOWN)
        self.assertEqual(lay, {"split": "columns", "groups": [
            {"size": 4, "panels": [dl.panel("ib"), dl.panel("stats", dl.SIZE_MAX)]}]})
        self.assertIn("no panel called 'clock'", problems)
        for bad in ("text", 5, [], {"groups": "no"}, {}):
            lay, problems = dl.load({"dashboard": bad}, KNOWN)
            self.assertEqual((lay, len(problems)), (dl.default(), 1), bad)


class RegionTest(unittest.TestCase):
    def test_no_gaps_and_no_overlap(self):
        lay = dl.resize(layout(["schedule", "maker", "ib"], ["countdown", "stats"]), "maker", "height", 3)
        for lay in (lay, dl.flip(lay)):
            for size in ((170, 40), (101, 37), (99, 23)):
                cells = [(x + i, y + j) for x, y, w, h in dl.regions(lay, *size).values() for i in range(w) for j in range(h)]
                self.assertEqual(len(cells), len(set(cells)))
                self.assertEqual(len(cells), size[0] * size[1])

    def test_bigger_share_is_bigger(self):
        lay = layout(["schedule"], ["ib"])
        lay["groups"][0]["size"] = 12
        self.assertEqual([r[2] for r in dl.regions(lay, 100, 40).values()], [75, 25])

    def test_smallest_size_then_it_scrolls(self):
        spots = dl.regions(layout(["schedule", "maker", "ib"]), 80, 10)
        self.assertEqual([r[3] for r in spots.values()], [dl.MIN_H] * 3)      # 18 lines in a 10 line window

    def test_calendar_keeps_room_for_a_week(self):
        lay = layout(["calendar"], ["ib"], ["maker"])
        lay["groups"][0]["size"] = 1
        self.assertEqual([r[2] for r in dl.regions(lay, 120, 40).values()], [33, 44, 43])
        self.assertEqual(dl.regions({**lay, "split": "rows"}, 120, 40)["calendar"][2], 120)

    def test_empty(self):
        self.assertEqual(dl.regions(layout(), 100, 40), {})


class ChangeTest(unittest.TestCase):
    def test_changes_never_touch_the_old_layout(self):
        lay, same = dl.default(), dl.default()
        dl.add(lay, "stats", "maker"), dl.remove(lay, "ib"), dl.move(lay, "ib", "left"), dl.move(lay, "ib", "up")
        dl.resize(lay, "ib", "width", 1), dl.flip(lay), dl.replace(lay, "ib", "stats")
        self.assertEqual(lay, same)

    def test_add(self):
        self.assertEqual(shape(dl.add(dl.default(), "calendar", "schedule")),
                         [["schedule", "calendar", "maker"], ["countdown", "ib"]])
        self.assertEqual(shape(dl.add(layout(["ib", "maker"], ["stats"]), "calendar")), [["ib", "maker"], ["stats", "calendar"]])
        self.assertEqual(shape(dl.add(layout(), "calendar")), [["calendar"]])
        self.assertEqual(dl.add(dl.default(), "ib"), dl.default())            # never twice

    def test_remove_drops_an_empty_column(self):
        self.assertEqual(shape(dl.remove(layout(["ib"], ["maker", "stats"]), "ib")), [["maker", "stats"]])

    def test_move_inside_a_column(self):
        self.assertEqual(shape(dl.move(dl.default(), "maker", "up")), [["maker", "schedule"], ["countdown", "ib"]])
        self.assertEqual(dl.move(dl.default(), "maker", "down"), dl.default())

    def test_move_to_the_next_column_keeps_the_height(self):
        self.assertEqual(shape(dl.move(dl.default(), "schedule", "right")), [["maker"], ["schedule", "countdown", "ib"]])
        self.assertEqual(shape(dl.move(dl.default(), "maker", "right")), [["schedule"], ["countdown", "maker", "ib"]])
        self.assertEqual(shape(dl.move(layout(["ib"], ["maker"]), "ib", "right")), [["ib", "maker"]])

    def test_move_at_the_edge_makes_a_column(self):
        self.assertEqual(shape(dl.move(dl.default(), "ib", "right")), [["schedule", "maker"], ["countdown"], ["ib"]])
        self.assertEqual(shape(dl.move(dl.default(), "maker", "left")), [["maker"], ["schedule"], ["countdown", "ib"]])
        full = layout(["ib"], ["maker"], ["stats"], ["schedule", "calendar"])
        self.assertEqual(dl.move(full, "calendar", "right"), full)            # four columns is the most
        self.assertEqual(dl.move(full, "ib", "left"), full)                   # already alone at the edge

    def test_move_in_rows(self):
        rows = layout(["ib", "maker"], ["stats"], split="rows")
        self.assertEqual(shape(dl.move(rows, "ib", "right")), [["maker", "ib"], ["stats"]])
        self.assertEqual(shape(dl.move(rows, "maker", "up")), [["maker"], ["ib"], ["stats"]])

    def test_resize(self):
        lay = dl.resize(dl.default(), "ib", "width", 1)
        self.assertEqual([g["size"] for g in lay["groups"]], [4, 5])
        lay = dl.resize(dl.default(), "ib", "height", -1)
        self.assertEqual([p["size"] for p in lay["groups"][1]["panels"]], [4, 3])
        self.assertEqual(dl.resize(layout(["ib", "maker"]), "ib", "width", 1), layout(["ib", "maker"]))
        for _ in range(20):
            lay = dl.resize(lay, "ib", "height", -1)
        self.assertEqual(lay["groups"][1]["panels"][1]["size"], 1)

    def test_neighbour(self):
        lay = layout(["schedule", "maker"], ["countdown", "stats", "ib"])
        self.assertEqual(dl.neighbour(lay, "schedule", "down"), "maker")
        self.assertIsNone(dl.neighbour(lay, "schedule", "up"))
        self.assertIsNone(dl.neighbour(lay, "schedule", "left"))
        self.assertEqual(dl.neighbour(lay, "ib", "left"), "maker")
        self.assertEqual(dl.neighbour(lay, "schedule", "right"), "countdown")

    def test_flip_keeps_places(self):
        lay = dl.resize(dl.resize(dl.default(), "ib", "width", 4), "ib", "height", 2)
        rows = dl.flip(dl.default())
        self.assertEqual(shape(rows), [["schedule", "countdown"], ["maker", "ib"]])
        self.assertEqual(dl.regions(rows, 100, 40), dl.regions(dl.default(), 100, 40))
        self.assertEqual(dl.flip(rows), dl.default())
        self.assertEqual(sorted(dl.names(dl.flip(lay))), sorted(dl.names(lay)))
        self.assertEqual(dl.flip(layout())["groups"], [])


if __name__ == "__main__":
    unittest.main()
