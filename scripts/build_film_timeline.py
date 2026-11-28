"""Cut an episode's film/full_final.mp4 into renderer slots (src/producer_film_timeline.py).

  python scripts/build_film_timeline.py --episode .mp/<ep>               cut pieces, write asset_manifest.json,
                                                                           visual_timeline.json, real_windows.json and
                                                                           the assets of minimal_render_overrides.json
  python scripts/build_film_timeline.py --episode .mp/<ep> --slots-only  print the slot plan only (no video read, no
                                                                           file written): check real windows early

Inputs: scene WAVs + outro hold (totals), minimal_render_overrides.json `opening` (sting), real_windows_src.json,
real/real_media_pool.json (id or file schema), graphics/worlds.py (world of each graphic slot). A window edge within
0.6 s of a scene edge snaps onto it with a printed note.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from make_world_film import outro_hold  # noqa: E402
from producer_film_timeline import GFX_HOLD, build_timeline, episode_slots  # noqa: E402
from producer_world_film import episode_dir, scene_starts  # noqa: E402


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--episode", required=True, help="episode folder (or its producer_plan.json)")
    ap.add_argument("--outro-hold", type=float, help="seconds of outro hold (default: config outro_hold_seconds)")
    ap.add_argument("--graphic-hold-reason", default=GFX_HOLD, help="hold_reason for graphic slots over 8 s (name the look)")
    ap.add_argument("--slots-only", action="store_true", help="print the slot plan, write nothing")
    a = ap.parse_args()
    ep, outro = episode_dir(a.episode), outro_hold(a.outro_hold)
    if a.slots_only:
        slots, notes, durs = episode_slots(ep, outro=outro)
        starts, total = scene_starts(durs)
        for note in notes:
            print("note:", note)
        for s in slots:
            label = s.window["id"] if s.window else ""
            print(f"s{s.scene:02d} {starts[s.scene] + s.a:8.2f}-{starts[s.scene] + s.b:8.2f}  {s.b - s.a:6.2f} s  {s.kind:7s} {label}")
        print(f"{len(slots)} slots ({sum(s.kind == 'real' for s in slots)} real); total {total + outro:.2f} s")
        return
    r = build_timeline(ep, outro=outro, root=ROOT, graphic_hold_reason=a.graphic_hold_reason)
    print(f"{r['slots']} slots ({r['real']} real), {r['distinct']} distinct; total {r['total']:.2f} s")
    print("policy:", r["policy"].get("summary"))
    print("violations:", r["policy"].get("violations"), "review:", r["policy"].get("review_warnings"))


if __name__ == "__main__":
    main()
