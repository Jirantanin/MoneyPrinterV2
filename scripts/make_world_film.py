"""Join an episode's graphics worlds (graphics/world<N>/world<N>.mp4) into film/full_final.mp4 (src/producer_world_film.py).

  python scripts/make_world_film.py --episode .mp/<ep> [--sat 1.1 | --sat-worlds 1.15,1.4,1.4,1.35,1.4,1.2] [--dry-run]

World bounds come from graphics/worlds.py WORLDS and the scene WAVs, the outro hold from config, and the real-media
windows the saturation lift leaves alone from real_windows_src.json (`on_screen: [a, b]` widens a window to its
dissolves). Decide --sat from scripts/palette_qc.py on the --sat 1 film. --dry-run prints the ffmpeg command only.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from producer_world_film import episode_dir, make_film  # noqa: E402


def outro_hold(value: float | None) -> float:
    if value is not None:
        return value
    try:
        from config import get_podcast_outro_hold_seconds
        return get_podcast_outro_hold_seconds()
    except FileNotFoundError:
        print("config.json not found: outro hold 6.0 s (the config default)")
        return 6.0


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--episode", required=True, help="episode folder (or its producer_plan.json)")
    ap.add_argument("--sat", type=float, default=1.0, help="saturation lift on the drawn picture (default 1.0 = none)")
    ap.add_argument("--sat-worlds", help="one factor per world, comma-separated (overrides --sat); ramps across each seam over 1 s")
    ap.add_argument("--outro-hold", type=float, help="seconds of last-frame hold (default: config outro_hold_seconds)")
    ap.add_argument("--out", type=Path, help="output file (default film/full_final.mp4)")
    ap.add_argument("--dry-run", action="store_true", help="print the ffmpeg command, encode nothing")
    a = ap.parse_args()
    sat_worlds = [float(x) for x in a.sat_worlds.split(",")] if a.sat_worlds else None
    r = make_film(episode_dir(a.episode), outro=outro_hold(a.outro_hold), sat=a.sat, sat_worlds=sat_worlds, out=a.out,
                  dry_run=a.dry_run)
    if a.dry_run:
        print(" ".join(f'"{x}"' if " " in x or "'" in x else x for x in r["command"]))


if __name__ == "__main__":
    main()
