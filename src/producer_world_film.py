"""Join an episode's recorded graphics worlds into film/full_final.mp4, the render master.

Every value comes from the episode folder, so a new episode no longer copies and hand-edits a make_film.py:

- graphics/worlds.py: the `WORLDS = {n: (first_scene, last_scene)}` literal (parsed, never imported)
- scene_NN.wav: scene lengths, so world n starts where its first scene starts (cross-checked against graphics/times.js,
  which the world pages were recorded against)
- real_windows_src.json: the real-media windows the saturation lift leaves alone. A window's `on_screen: [a, b]`
  widens it to the photo's dissolves (default: its slot edges `a`/`b`)
- the outro hold (config `outro_hold_seconds`): the last world's last frame is cloned for it

World n starts on frame round(start_n * 25) and is cut with a hard cut on that frame (the seams are designed inside the
worlds), so no world drifts more than half a frame from the narration. The graphics files are only read.
"""
from __future__ import annotations

import ast
import json
import subprocess
import wave
from pathlib import Path

FPS = 25
CRF = 14
SAT_EDGE_RAMP = 0.4   # the lift eases out/in over this at each real-window edge, so a dissolve never shows a saturation pop
SAT_SEAM_RAMP = 1.0   # a per-world factor ramps across each seam over this, starting half of it before the seam


def episode_dir(arg: str | Path) -> Path:
    """The episode folder from an episode folder or a file in it (producer_plan.json)."""
    p = Path(arg).resolve()
    return p.parent if p.is_file() else p


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def scene_durations(ep: Path) -> list[float]:
    """Seconds of scene_00.wav, scene_01.wav, ... (rounded to ms), checked against script.json's scene count."""
    durs = []
    while (p := ep / f"scene_{len(durs):02d}.wav").exists():
        with wave.open(str(p)) as w:
            durs.append(round(w.getnframes() / w.getframerate(), 3))
    if not durs:
        raise SystemExit(f"{ep} has no scene_00.wav")
    script = ep / "script.json"
    if script.exists() and len(read_json(script)) != len(durs):
        raise SystemExit(f"script.json has {len(read_json(script))} scenes but there are {len(durs)} contiguous scene WAVs")
    return durs


def scene_starts(durs: list[float]) -> tuple[list[float], float]:
    """Film start of each scene and the narration total, summed the way the world pages' times.js sums them."""
    starts, t = [], 0.0
    for d in durs:
        starts.append(round(t, 3))
        t += d
    return starts, round(t, 3)


def world_scenes(ep: Path) -> dict[int, tuple[int, int]]:
    """The WORLDS literal of graphics/worlds.py: world number -> (first scene, last scene)."""
    path = ep / "graphics" / "worlds.py"
    if not path.exists():
        raise SystemExit(f"{path} is missing: it holds the WORLDS map (world -> first and last scene)")
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "WORLDS" for t in node.targets):
            worlds = {int(k): (int(v[0]), int(v[1])) for k, v in ast.literal_eval(node.value).items()}
            return dict(sorted(worlds.items()))
    raise SystemExit(f"{path} has no WORLDS = {{...}} literal")


def check_world_cover(worlds: dict[int, tuple[int, int]], n_scenes: int) -> None:
    """Worlds 0..N-1 must cover the scenes in order with no gap or overlap."""
    nxt = 0
    for k, (n, (a, b)) in enumerate(worlds.items()):
        if n != k or a != nxt or b < a:
            raise SystemExit(f"WORLDS must number worlds 0.. and cover the scenes in order; world {n} is ({a}, {b}), "
                             f"expected world {k} to start at scene {nxt}")
        nxt = b + 1
    if nxt != n_scenes:
        raise SystemExit(f"WORLDS ends at scene {nxt - 1} but the episode has {n_scenes} scenes")


def times_js_starts(ep: Path) -> list[float] | None:
    path = ep / "graphics" / "times.js"
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    return [float(s["start"]) for s in json.loads(text[text.index("{"):text.rindex("}") + 1])["scenes"]]


def world_bounds(ep: Path, durs: list[float] | None = None) -> list[float]:
    """Film start of each world plus the narration end (before the outro hold)."""
    durs = durs or scene_durations(ep)
    worlds = world_scenes(ep)
    check_world_cover(worlds, len(durs))
    starts, total = scene_starts(durs)
    recorded = times_js_starts(ep)
    if recorded is not None:
        off = [(i, recorded[i], starts[i]) for i in range(min(len(recorded), len(starts))) if abs(recorded[i] - starts[i]) > 0.02]
        if len(recorded) != len(starts) or off:
            raise SystemExit(f"graphics/times.js ({len(recorded)} scenes) disagrees with the scene WAVs ({len(starts)}): "
                             f"{off[:3]} (scene, times.js, WAVs); rerun graphics/times.py, then re-record the worlds it moves")
    return [starts[a] for a, _ in worlds.values()] + [total]


def load_real_windows(ep: Path) -> list[dict]:
    """real_windows_src.json rows ({id, a, b, ...} in film seconds), sorted by start; [] when the file is absent."""
    path = ep / "real_windows_src.json"
    rows = read_json(path) if path.exists() else []
    for w in rows:
        if not float(w["a"]) < float(w["b"]):
            raise SystemExit(f"real window {w.get('id')} has a >= b ({w['a']}, {w['b']})")
    return sorted(rows, key=lambda w: float(w["a"]))


def saturation_windows(windows: list[dict]) -> list[tuple[float, float]]:
    """Where a photo is on screen, dissolves included: `on_screen` when given, else the window's a/b."""
    return [tuple(float(x) for x in (w.get("on_screen") or (w["a"], w["b"]))) for w in windows]


def film_filter(world_frames: list[int], bounds: list[float], outro: float, sat_worlds: list[float],
                windows: list[tuple[float, float]], fps: int = FPS) -> tuple[str, list[str]]:
    """The ffmpeg filter_complex that trims world n to its frame span, holds the last frame for the outro, concats, and
    lifts saturation per world outside the real windows. Returns (filter, one report line per world)."""
    n = len(world_frames)
    if len(bounds) != n + 1:
        raise SystemExit(f"{n} world videos but {len(bounds) - 1} world bounds")
    if len(sat_worlds) != n:
        raise SystemExit(f"--sat-worlds needs {n} values, got {len(sat_worlds)}")
    frame = [round(s * fps) for s in bounds]
    fc, lines = "", []
    for k, have in enumerate(world_frames):
        want = frame[k + 1] - frame[k]
        if not want <= have <= want + 1:
            raise SystemExit(f"world{k}.mp4 has {have} frames, want {want} (or {want + 1}); re-record it over its scene span")
        hold = round(outro * fps) if k == n - 1 else 0
        pad = f",tpad=stop_duration={outro + 0.2:.3f}:stop_mode=clone" if hold else ""
        fc += f"[{k}:v]settb=AVTB,fps={fps},format=yuv420p,setsar=1{pad},trim=end_frame={want + hold},setpts=PTS-STARTPTS[v{k}];"
        lines.append(f"world{k}: {have} frames -> {want + hold} (starts on frame {frame[k]} = {frame[k] / fps:.2f} s)")
    fc += "".join(f"[v{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=0[c]"
    if any(abs(x - 1.0) > 1e-6 for x in sat_worlds):
        mask = "*".join(f"min(max(max({a}-t,t-{b}),0)/{SAT_EDGE_RAMP},1)" for a, b in windows) or "1"
        s = f"{sat_worlds[0]:.4f}" + "".join(
            f"+{sat_worlds[k] - sat_worlds[k - 1]:.4f}*min(max((t-{bounds[k] - SAT_SEAM_RAMP / 2:.2f})/{SAT_SEAM_RAMP},0),1)"
            for k in range(1, n))
        fc += f";[c]eq=saturation='1+(({s})-1)*{mask}':eval=frame[v]"
        lines.append(f"saturation per world {sat_worlds} outside the real-media windows {windows}")
    else:
        fc += ";[c]null[v]"
    return fc, lines


def video_frames(path: Path) -> int:
    return int(subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=nb_frames",
                                        "-of", "csv=p=0", str(path)]).decode().strip())


def make_film(ep: Path, *, outro: float, sat: float = 1.0, sat_worlds: list[float] | None = None, out: Path | None = None,
              dry_run: bool = False) -> dict:
    """Write film/full_final.mp4 (or `out`); with dry_run, only print and return the ffmpeg command."""
    bounds = world_bounds(ep)
    files = [ep / "graphics" / f"world{k}" / f"world{k}.mp4" for k in range(len(bounds) - 1)]
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise SystemExit(f"missing world recordings: {missing}")
    factors = sat_worlds or [sat] * len(files)
    fc, lines = film_filter([video_frames(f) for f in files], bounds, outro, factors,
                            saturation_windows(load_real_windows(ep)))
    out = out or ep / "film" / "full_final.mp4"
    cmd = ["ffmpeg", "-v", "error", "-y"] + [a for f in files for a in ("-i", str(f))] + [
        "-filter_complex", fc, "-map", "[v]", "-c:v", "libx264", "-crf", str(CRF), "-preset", "medium", "-pix_fmt", "yuv420p",
        str(out)]
    want = round(bounds[-1] * FPS) + round(outro * FPS)
    for line in lines:
        print(line)
    result = {"command": cmd, "filter": fc, "bounds": bounds, "want_frames": want, "out": str(out)}
    if dry_run:
        return result
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(cmd)
    got = video_frames(out)
    print(f"{out}: {got} frames = {got / FPS:.2f} s (want {want} = {want / FPS:.2f} s)")
    if got != want:
        raise SystemExit(f"{out.name} has {got} frames, want {want}")
    return {**result, "frames": got}
