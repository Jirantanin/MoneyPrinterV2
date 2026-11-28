import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from producer_world_film import (  # noqa: E402
    film_filter, make_film, saturation_windows, scene_durations, world_bounds, world_scenes)


def write_wav(path: Path, seconds: float, rate: int = 8000) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\0\0" * round(seconds * rate))


def make_episode(root: Path, durs, worlds, times_js=True) -> Path:
    ep = root / "ep"
    (ep / "graphics").mkdir(parents=True)
    for i, d in enumerate(durs):
        write_wav(ep / f"scene_{i:02d}.wav", d)
    (ep / "graphics" / "worlds.py").write_text(
        "import sys\nsys.exit('worlds.py must not be imported')\n"
        f"WORLDS = {worlds}   # first and last scene\nNAMES = {{}}\n", encoding="utf-8")
    if times_js:
        scenes, t = [], 0.0
        for d in durs:
            scenes.append({"i": len(scenes), "start": round(t, 3)})
            t += d
        (ep / "graphics" / "times.js").write_text(
            "// generated\nwindow.EP_TIMES = " + json.dumps({"total": t, "scenes": scenes}) + ";\n", encoding="utf-8")
    return ep


class WorldFilmTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_bounds_come_from_worlds_literal_and_scene_wavs(self):
        ep = make_episode(self.tmp, [2.0, 1.5, 3.25, 1.0], {0: (0, 1), 1: (2, 3)})
        self.assertEqual(world_scenes(ep), {0: (0, 1), 1: (2, 3)})
        self.assertEqual(scene_durations(ep), [2.0, 1.5, 3.25, 1.0])
        self.assertEqual(world_bounds(ep), [0.0, 3.5, 7.75])

    def test_stale_times_js_stops(self):
        ep = make_episode(self.tmp, [2.0, 1.5, 3.0], {0: (0, 0), 1: (1, 2)})
        write_wav(ep / "scene_01.wav", 1.6)          # times.js still has the old length
        with self.assertRaisesRegex(SystemExit, "times.js"):
            world_bounds(ep)

    def test_worlds_with_a_gap_stop(self):
        ep = make_episode(self.tmp, [2.0, 1.5, 3.0], {0: (0, 0), 1: (2, 2)}, times_js=False)
        with self.assertRaisesRegex(SystemExit, "cover the scenes"):
            world_bounds(ep)

    def test_saturation_windows_prefer_on_screen(self):
        rows = [{"id": "x", "a": 1, "b": 2}, {"id": "y", "a": 5.0, "b": 6.0, "on_screen": [4.8, 6.4]}]
        self.assertEqual(saturation_windows(rows), [(1.0, 2.0), (4.8, 6.4)])

    def test_filter_trims_on_frame_bounds_and_ramps_the_lift(self):
        fc, _ = film_filter([88, 50], [0.0, 3.5, 5.5], 6.0, [1.0, 1.0], [])
        for part in ("trim=end_frame=88", "tpad=stop_duration=6.200", "trim=end_frame=200"):
            self.assertIn(part, fc)
        self.assertTrue(fc.endswith(";[c]null[v]"))
        fc, _ = film_filter([88, 50], [0.0, 3.5, 5.5], 6.0, [1.2, 1.4], [(1.0, 2.0)])
        self.assertIn("eq=saturation='1+((1.2000+0.2000*min(max((t-3.00)/1.0,0),1))-1)"
                      "*min(max(max(1.0-t,t-2.0),0)/0.4,1)'", fc)
        fc, _ = film_filter([88, 50], [0.0, 3.5, 5.5], 6.0, [1.2, 1.2], [])   # no windows: the lift applies everywhere
        self.assertIn(")*1':eval=frame", fc)
        with self.assertRaisesRegex(SystemExit, "has 80 frames, want 88"):
            film_filter([80, 50], [0.0, 3.5, 5.5], 6.0, [1.0, 1.0], [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
    def test_make_film_joins_worlds_with_the_outro_hold(self):
        ep = make_episode(self.tmp, [2.0, 1.52, 1.0], {0: (0, 1), 1: (2, 2)})
        for n, secs in ((0, 3.52), (1, 1.04)):       # world 1 one frame long, as record.cjs may leave it
            d = ep / "graphics" / f"world{n}"
            d.mkdir()
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                            f"testsrc=size=64x36:rate=25:duration={secs}", "-pix_fmt", "yuv420p", str(d / f"world{n}.mp4")],
                           check=True)
        self.assertEqual(make_film(ep, outro=0.4)["frames"], 88 + 25 + 10)


if __name__ == "__main__":
    unittest.main()
