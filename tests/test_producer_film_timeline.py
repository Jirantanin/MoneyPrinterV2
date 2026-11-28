import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from producer_film_timeline import _cast_file, episode_rel, normalize_pool_row, plan_slots  # noqa: E402

REL = Path(".mp") / "podcast_v2_x"


def kinds(slots):
    return [(s.scene, round(s.a, 2), round(s.b, 2), s.kind) for s in slots]


class PlanSlotsTests(unittest.TestCase):
    def test_sting_windows_split_at_scene_edges_and_outro_on_the_last_scene(self):
        durs = [10.0, 8.0, 6.0]
        wins = [{"id": "p", "a": 2.0, "b": 4.0}, {"id": "q", "a": 15.0, "b": 20.0}]
        slots, notes = plan_slots(durs, wins, outro=6.0, opening=3.0, open_scene=1)
        self.assertEqual(notes, [])
        self.assertEqual(kinds(slots), [(0, 0, 2, "graphic"), (0, 2, 4, "real"), (0, 4, 10, "graphic"),
                                        (1, 0, 3, "sting"), (1, 3, 5, "graphic"), (1, 5, 8, "real"),
                                        (2, 0, 2, "real"), (2, 2, 12, "graphic")])
        self.assertAlmostEqual(sum(s.b - s.a for s in slots), sum(durs) + 6.0)

    def test_window_edges_near_a_scene_edge_snap_with_a_note(self):
        durs = [10.0, 8.0]
        # p starts 0.3 s into the scene; q crosses into scene 1 by 0.3 s: both would leave a sliver slot
        slots, notes = plan_slots(durs, [{"id": "p", "a": 0.3, "b": 5.0}, {"id": "q", "a": 6.0, "b": 10.3}], outro=0.0)
        self.assertEqual(kinds(slots), [(0, 0, 5, "real"), (0, 5, 6, "graphic"), (0, 6, 10, "real"), (1, 0, 8, "graphic")])
        self.assertEqual(len(notes), 2)
        self.assertIn("p: a 0.30 -> 0.00", notes[0])
        self.assertIn("q: b 10.30 -> 10.00", notes[1])
        slots, notes = plan_slots(durs, [{"id": "r", "a": 4.0, "b": 9.6}], outro=0.0)   # stops 0.4 s short of the edge
        self.assertEqual(kinds(slots)[1], (0, 4, 10, "real"))
        self.assertIn("0.40 s away", notes[0])

    def test_window_near_the_sting_end_snaps(self):
        slots, notes = plan_slots([10.0], [{"id": "p", "a": 3.2, "b": 6.0}], outro=0.0, opening=3.0, open_scene=0)
        self.assertEqual(kinds(slots)[:2], [(0, 0, 3, "sting"), (0, 3, 6, "real")])
        self.assertEqual(len(notes), 1)

    def test_windows_too_close_or_overlapping_still_stop(self):
        with self.assertRaisesRegex(SystemExit, "too close"):
            plan_slots([10.0], [{"id": "p", "a": 2.0, "b": 4.0}, {"id": "q", "a": 4.3, "b": 6.0}], outro=0.0)
        with self.assertRaisesRegex(SystemExit, "overlaps"):
            plan_slots([10.0], [{"id": "p", "a": 2.0, "b": 5.0}, {"id": "q", "a": 4.0, "b": 6.0}], outro=0.0)


class PoolAndPathTests(unittest.TestCase):
    def test_both_pool_schemas_normalize_to_one_shape(self):
        saturn = {"id": "PIA17172", "local_path": "real/img/PIA17172.jpg", "subject": "Earth smiled",
                  "source_page_url": "https://photojournal.jpl.nasa.gov/catalog/PIA17172", "credit": "NASA/JPL-Caltech/SSI",
                  "credit_th": "ภาพ: NASA", "license": "NASA public domain"}
        megalodon = {"file": "01_tooth.jpg", "shows": "ฟัน", "page_url": "https://collections.nmnh.si.edu/x",
                     "credit_th": "ภาพ: Smithsonian / CC0", "license": "CC0"}
        a, b = normalize_pool_row(saturn, REL), normalize_pool_row(megalodon, REL)
        for k in ("id", "subject", "source_page_url", "credit", "license", "local_path"):
            self.assertIn(k, a)
            self.assertIn(k, b)
        self.assertEqual(a["credit"], "NASA/JPL-Caltech/SSI")
        self.assertEqual(a["local_path"], str(REL / "real/img/PIA17172.jpg"))
        self.assertEqual((b["id"], b["subject"], b["credit"]), ("01_tooth", "ฟัน", "ภาพ: Smithsonian / CC0"))
        self.assertEqual(b["local_path"], str(REL / "real/img/01_tooth.jpg"))
        with self.assertRaisesRegex(SystemExit, "neither"):
            normalize_pool_row({"name": "x"}, REL)

    def test_cast_file_and_episode_rel(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            g = root / "ep" / "graphics"
            g.mkdir(parents=True)
            for name in ("ep.before_limbgate_20261119.js", "ep3d.js", "wcommon.js"):
                (g / name).write_text("", encoding="utf-8")
            self.assertEqual(_cast_file(root / "ep"), "ep3d.js")
            self.assertEqual(episode_rel(root / "ep", root), Path("ep"))
            self.assertEqual(episode_rel(root / "ep", root / "elsewhere"), Path(".mp") / "ep")


if __name__ == "__main__":
    unittest.main()
