"""Cut an episode's finished graphics film (film/full_final.mp4) into renderer slots and write the producer timeline.

Writes asset_manifest.json, visual_timeline.json, real_windows.json and the `assets` / `chapter_cards` entries of
minimal_render_overrides.json. Everything comes from the episode folder:

- scene_NN.wav lengths plus the outro hold: the slot totals (the film must be that long)
- minimal_render_overrides.json `opening`: the sting slot (`seconds` long, at the start of scene `after_scene` + 1)
- real_windows_src.json: real-media windows {id, a, b, what} in film seconds; a window across a scene edge is split there
- real/real_media_pool.json: licences and credits, in either pool schema (see `normalize_pool_row`)
- graphics/worlds.py WORLDS: which world page each graphic slot comes from (its `prompt` provenance, so final-qc
  asset_provenance passes)

A window edge closer than MIN_SLOT to a scene edge (or the sting end) snaps onto that edge with a printed note instead of
leaving a sliver slot. Slots are cut at scene boundaries, at the sting and around each window; each piece carries crossfade
handles so the player's 1.0 s dissolve blends identical frames. Re-runnable after the film is rebuilt: pieces newer than
the film are kept.
"""
from __future__ import annotations

import json
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from producer_world_film import load_real_windows, read_json, scene_durations, scene_starts, world_bounds, world_scenes

FILM = "full_final"
PAD = 1.2          # lead clone frames before the film, so the first piece's crossfade handle has frames to read
XF = 1.0           # player crossfade; each piece gets XF / 2 of handle on both sides
MAX_HOLD = 8.0     # a slot longer than this carries a hold_reason
MIN_SLOT = 0.6
SCRIPT_NAME = "scripts/build_film_timeline.py"
GFX_HOLD = ("animated flat (look B) explainer graphic: one continuous camera move through the scene with a new event every "
            "2-4 s tied to the narration")
REAL_HOLD = "the real object stays on screen while the narration describes it; the camera keeps moving over it"


@dataclass(frozen=True)
class Slot:
    scene: int
    a: float          # scene-relative seconds
    b: float
    kind: str         # "graphic" | "sting" | "real"
    window: dict | None = None


def normalize_pool_row(row: dict, rel: Path) -> dict:
    """One real-media pool row in the canonical shape {id, subject, source_page_url, credit, license, local_path}.

    Accepts the id schema (saturn: id / subject / source_page_url / credit / local_path relative to the episode) and the
    file schema (megalodon: file / shows / page_url / credit_th, the image in real/img/, id = the file stem). local_path
    comes out relative to the repo root (`rel` is the episode folder relative to it)."""
    if "id" in row:
        local = row.get("local_path") or f"real/img/{row['id']}.jpg"
        out = {"id": row["id"], "subject": row["subject"], "source_page_url": row["source_page_url"],
               "credit": row.get("credit") or row["credit_th"], "local_path": local}
    elif "file" in row:
        out = {"id": Path(row["file"]).stem, "subject": row["shows"], "source_page_url": row["page_url"],
               "credit": row.get("credit_th") or row["credit"], "local_path": f"real/img/{row['file']}"}
    else:
        raise SystemExit(f"real_media_pool row has neither `id` nor `file`: {sorted(row)}")
    if "license" not in row:
        raise SystemExit(f"real_media_pool row {out['id']} has no license")
    local = Path(out["local_path"])
    if not local.is_absolute() and local.parts[:1] != (".mp",):
        out["local_path"] = str(rel / local)
    return {**row, **out}


def load_pool(ep: Path, rel: Path) -> dict[str, dict]:
    path = ep / "real" / "real_media_pool.json"
    rows = read_json(path) if path.exists() else []
    return {p["id"]: p for p in (normalize_pool_row(r, rel) for r in rows)}


def _snap(windows: list[dict], fixed: list[float], min_slot: float) -> tuple[list[dict], list[str]]:
    """Move each window edge that lies within min_slot of a fixed cut (scene edge, sting end) onto it."""
    out, notes = [], []
    for w in windows:
        w = {**w, "a": float(w["a"]), "b": float(w["b"])}
        for edge in ("a", "b"):
            near = min(fixed, key=lambda p: abs(p - w[edge]))
            gap = abs(near - w[edge])
            if 1e-6 < gap < min_slot:
                notes.append(f"real window {w['id']}: {edge} {w[edge]:.2f} -> {near:.2f} s, snapped onto the slot edge "
                             f"{gap:.2f} s away (a slot under {min_slot} s is not cut)")
                w[edge] = near
        if w["b"] - w["a"] < min_slot:
            raise SystemExit(f"real window {w['id']} is {w['b'] - w['a']:.2f} s after snapping; give it at least {min_slot} s")
        out.append(w)
    return out, notes


def plan_slots(durs: list[float], windows: list[dict], *, outro: float, opening: float = 0.0, open_scene: int | None = None,
               min_slot: float = MIN_SLOT) -> tuple[list[Slot], list[str]]:
    """Slots per scene: the sting, the real windows (split at scene edges) and graphics between them.

    The last scene also carries the outro hold. Returns (slots in film order, snap notes)."""
    starts, _ = scene_starts(durs)
    last = len(durs) - 1
    lens =[durs[i] + (outro if i == last else 0.0) for i in range(len(durs))]
    ends = [starts[i] + lens[i] for i in range(len(durs))]
    fixed = starts + [ends[-1]]
    if opening and open_scene is not None:
        fixed.append(starts[open_scene] + opening)
    windows, notes = _snap(windows, fixed, min_slot)

    real = defaultdict(list)
    for w in sorted(windows, key=lambda w: w["a"]):
        for i in range(len(durs)):
            a, b = max(w["a"], starts[i]), min(w["b"], ends[i])
            if b - a > 0.05:
                real[i].append((round(a - starts[i], 3), round(b - starts[i], 3), w))

    slots = []
    for i in range(len(durs)):
        d = lens[i]
        cur, cuts = 0.0, []
        if i == open_scene and opening:
            cuts.append(Slot(i, 0.0, opening, "sting"))
            cur = opening
        for a, b, w in real[i]:
            if a < cur - 1e-6:
                raise SystemExit(f"scene {i}: real window {w['id']} at {a} overlaps the previous slot (ends {cur})")
            if a - cur > 1e-6:
                cuts.append(Slot(i, cur, a, "graphic"))
            cuts.append(Slot(i, a, b, "real", w))
            cur = b
        if d - cur > 1e-6:
            cuts.append(Slot(i, cur, d, "graphic"))
        short = [(c.kind, c.a, c.b) for c in cuts if c.b - c.a < min_slot]
        if short:
            raise SystemExit(f"scene {i}: slot shorter than {min_slot} s {short}; two real windows (or a window and the sting) "
                             f"sit too close: move one edge")
        slots += cuts
    return slots, notes


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def probe_seconds(path: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                capture_output=True, text=True, check=True).stdout.strip())


def _padded(film: Path, outro: float) -> Path:
    out = film.parent / "pieces" / f"{film.stem}_pad.mp4"
    tail = PAD + outro + 0.5
    if not out.exists() or out.stat().st_mtime < film.stat().st_mtime:
        out.parent.mkdir(exist_ok=True)
        _run(["ffmpeg", "-y", "-v", "error", "-i", str(film), "-vf",
              f"tpad=start_duration={PAD}:start_mode=clone:stop_duration={tail}:stop_mode=clone,fps=25",
              "-c:v", "libx264", "-crf", "15", "-preset", "medium", "-pix_fmt", "yuv420p", "-an", str(out)])
    return out


def _cut(src: Path, abs_from: float, length: float) -> Path:
    out = src.parent / f"p_{int(round(abs_from * 100)):+07d}_{int(round(length * 100)):05d}.mp4"
    if not out.exists() or out.stat().st_mtime < src.stat().st_mtime:
        _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{abs_from + PAD:.3f}", "-i", str(src), "-t", f"{length:.3f}",
              "-vf", "fps=25", "-c:v", "libx264", "-crf", "15", "-preset", "medium", "-pix_fmt", "yuv420p", "-an", str(out)])
    return out


def _provider(p: dict) -> str:
    if "nasa" in p["license"].lower():
        return "official_media"
    return "wikimedia_commons" if "commons.wikimedia" in p["source_page_url"] else "manual_verified_media"


def _cast_file(ep: Path) -> str | None:
    """The shared cast script of the world pages (graphics/ep.js, ep3d.js, ...), not dated backups like ep.before_x.js."""
    found = sorted(p.name for p in (ep / "graphics").glob("ep*.js") if "." not in p.stem)
    return found[0] if found else None


def episode_rel(ep: Path, root: Path) -> Path:
    """The episode folder as the renderer resolves it: relative to the repo root (.mp/<episode> outside it)."""
    try:
        return ep.resolve().relative_to(root.resolve())
    except ValueError:
        return Path(".mp") / ep.name


def _opening(overrides: dict) -> tuple[float, int | None]:
    op = overrides.get("opening") or {}
    if not op.get("seconds"):
        return 0.0, None
    return float(op["seconds"]), int(op["after_scene"]) + 1


def episode_slots(ep: Path, *, outro: float) -> tuple[list[Slot], list[str], list[float]]:
    """plan_slots on the episode's own files (no video read): (slots, snap notes, scene lengths)."""
    durs = scene_durations(ep)
    overrides_path = ep / "minimal_render_overrides.json"
    opening, open_scene = _opening(read_json(overrides_path) if overrides_path.exists() else {})
    slots, notes = plan_slots(durs, load_real_windows(ep), outro=outro, opening=opening, open_scene=open_scene)
    return slots, notes, durs


def build_timeline(ep: Path, *, outro: float, root: Path, graphic_hold_reason: str = GFX_HOLD,
                   now: str | None = None) -> dict:
    """Cut the pieces and write the four timeline files. Returns a summary."""
    from producer_visual_policy import visual_policy_report

    now = now or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    rel = episode_rel(ep, root)
    plan = read_json(ep / "producer_plan.json")
    script = read_json(ep / "script.json")
    pool = load_pool(ep, rel)
    overrides_path = ep / "minimal_render_overrides.json"
    overrides = read_json(overrides_path) if overrides_path.exists() else {}

    slots, notes, durs = episode_slots(ep, outro=outro)
    for note in notes:
        print("note:", note)
    starts, narration = scene_starts(durs)
    last = len(durs) - 1
    unknown = sorted({s.window["id"] for s in slots if s.kind == "real" and s.window["id"] not in pool})
    if unknown:
        raise SystemExit(f"real windows name ids that are not in real/real_media_pool.json: {unknown}")

    film = ep / "film" / f"{FILM}.mp4"
    length = probe_seconds(film)
    if not outro - 0.08 <= length - narration <= outro + 1.0:
        raise SystemExit(f"{film.name} is {length:.3f} s; want the scene WAVs ({narration:.3f} s) plus the {outro} s outro hold")

    world_st = world_bounds(ep, durs)[:-1]
    n_worlds = len(world_scenes(ep))
    cast = _cast_file(ep)
    src = _padded(film, outro)
    entries, usage, asset_overrides, per_scene = [], defaultdict(list), {}, defaultdict(int)
    for k, s in enumerate(slots):
        sc = script[s.scene]
        span_len = round(s.b - s.a, 3)
        ai = per_scene[s.scene]
        per_scene[s.scene] += 1
        xin = 0.0 if k == 0 else XF
        xout = 0.0 if k + 1 == len(slots) else XF
        path = _cut(src, starts[s.scene] + s.a - xin / 2, span_len + xin / 2 + xout / 2 + 0.2)
        asset_overrides[path.name] = {"zoom": [1, 1]}
        base = {"scene_index": s.scene, "asset_index": ai, "scene_title": sc["scene_title"],
                "section_index": int(sc["section_index"]), "slot_duration_seconds": span_len,
                "asset_plan_id": f"{sc['producer_asset_plan_id']}S{ai:02d}", "accessed_date": now[:10], "media_type": "video",
                "local_path": str(rel / path.relative_to(ep)), "presentation_fit": "cover", "in_frame_qualification": True,
                "visual_qualification": "", "credit": ""}
        span = f"{starts[s.scene] + s.a:.2f}-{starts[s.scene] + s.b:.2f} s"
        wn = max(n for n, s0 in enumerate(world_st) if s0 <= starts[s.scene] + s.a + 1e-6)
        if s.kind == "real":
            p = pool[s.window["id"]]
            key = f"real:{s.window['id']}"
            e = {**base, "status": "generated", "provider": "local_reframe", "derived_from_provider": _provider(p),
                 "timeline_role": "real_media_in_graphic", "title": f"{p['subject']} (film {span})",
                 "fulfilled_by": "real photo composed full-frame inside the graphics, credit burned in on screen",
                 "source_file": p["local_path"], "source_url": p["source_page_url"], "attribution": p["credit"],
                 "license_note": p["license"], "generated_or_illustrative": False,
                 "what_viewer_sees": s.window.get("what", "")}
            reason = REAL_HOLD
        else:
            sting = s.kind == "sting"
            key = "graphic:sting" if sting else f"graphic:s{s.scene:02d}"
            shared = f" (shared cast graphics/{cast})" if cast else ""
            e = {**base, "status": "generated", "provider": "remotion_graphic", "timeline_role": "explanatory_graphic",
                 "title": f"flat graphic {'sting' if sting else f's{s.scene:02d}'} (film {span})",
                 "fulfilled_by": f"graphics/ (worlds 0-{n_worlds - 1}) recorded with doc_renderer/gfx_kit/record.cjs (25 fps), "
                                 "joined with designed seams (scripts/make_world_film.py), cut at slot boundaries with "
                                 "crossfade handles",
                 "generated_or_illustrative": False, "license_note": "original graphic made for this episode",
                 "prompt": (f"original code-drawn graphic, not AI-generated: graphics/world{wn}/page.html{shared} "
                            f"recorded to graphics/world{wn}/world{wn}.mp4 and joined into film/{FILM}.mp4")}
            reason = graphic_hold_reason
        if span_len > MAX_HOLD + 1e-6:
            e["hold_reason"] = reason
        e.update(visual_repeat_key=key, bytes=path.stat().st_size,
                 decision_reason=f"Producer slot plan ({SCRIPT_NAME}): scene, sting and real-media windows of the finished film.")
        usage[key].append(s.scene)
        entries.append(e)

    problems = []
    for i, d in enumerate(durs):
        got = sum(e["slot_duration_seconds"] for e in entries if e["scene_index"] == i)
        want = d + (outro if i == last else 0)
        if abs(got - want) > 0.03:
            problems.append(f"scene {i}: slots {got:.3f} vs {want:.3f}")
    if problems:
        raise SystemExit("; ".join(problems))

    report = visual_policy_report(entries, policy=plan["visual_rules"]["source_policy"])
    curation = {"script": SCRIPT_NAME, "slot_count": len(entries), "distinct_visuals": len(usage), "film": f"{FILM}.mp4"}
    (ep / "asset_manifest.json").write_text(json.dumps({
        "schema_version": 1, "stage": "asset_production_producer_timeline", "created_at": now, "status": "review",
        "dry_run": False, "entries": entries, "visual_policy": report, "warnings": [], "producer_curation": curation},
        ensure_ascii=False, indent=2), encoding="utf-8")
    timeline = {"schema_version": 1, "stage": "visual_timeline_producer", "created_at": now, "status": "review",
                "episode_dir": str(rel), "scene_count": len(script), "asset_count": len(entries), "visual_policy": report,
                "warnings": [], "errors": [], "producer_curation": curation, "scenes": []}
    for i, d in enumerate(durs):
        mine = [e for e in entries if e["scene_index"] == i]
        timeline["scenes"].append({
            "scene_index": i, "section_number": script[i]["section_index"], "scene_title": script[i]["scene_title"],
            "duration_seconds": round(d + (outro if i == last else 0), 3), "asset_count": len(mine),
            "slot_duration_seconds": [e["slot_duration_seconds"] for e in mine],
            "slots": [{"scene_index": e["scene_index"], "asset_index": e["asset_index"], "duration_seconds": e["slot_duration_seconds"],
                       "local_path": e["local_path"], "provider": e["provider"], "timeline_role": e["timeline_role"],
                       "visual_repeat_key": e["visual_repeat_key"], "bytes": e["bytes"],
                       **({"hold_reason": e["hold_reason"]} if e.get("hold_reason") else {})} for e in mine]})
    (ep / "visual_timeline.json").write_text(json.dumps(timeline, ensure_ascii=False, indent=2), encoding="utf-8")
    overrides["assets"] = dict(sorted(asset_overrides.items()))
    overrides.pop("end_card", None)
    overrides["chapter_cards"] = False
    overrides_path.write_text(json.dumps(overrides, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (ep / "real_windows.json").write_text(json.dumps(
        [{"scene": s.scene, "id": s.window["id"], "abs_start": round(starts[s.scene] + s.a, 3),
          "abs_end": round(starts[s.scene] + s.b, 3)} for s in slots if s.kind == "real"], indent=1), encoding="utf-8")
    n_real = sum(1 for e in entries if e["provider"] == "local_reframe")
    return {"slots": len(entries), "real": n_real, "distinct": len(usage), "total": round(narration + outro, 2),
            "notes": notes, "policy": report}
