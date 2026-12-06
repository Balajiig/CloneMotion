"""Narration -> scene timing. Segment k is spoken from the start of scene k. Scene k must hold the narration plus
PAD_MS before the next scene begins (the next scene starts `overlap` earlier when it transitions in), so

    duration_k = max(visual_k, narration_k + PAD_MS + overlap_k+1)

visual_k is the duration before alignment (kept in scenes[].visual_ms so re-running is stable). With a storyboard
target_ms (from `storyboard --duration-ms`), time added for narration is taken back from scenes with spare hold,
never below their own need, their explicit beats, or half their visual length.
"""
from __future__ import annotations

import math

PAD_MS = 300
MIN_TAIL_MS = 400          # hold kept after the last explicit beat when giving time back


def _frame(ms: float, fps: int) -> int:
    return int(math.ceil(ms * fps / 1000 - 1e-9))


def _overlap_ms(scene: dict | None) -> int:
    from engine.compose import IN_PAGE, XFADE
    tr = (scene or {}).get("params", {}).get("transition_in") or {}
    return int(tr.get("dur_ms", 0)) if tr.get("type") in IN_PAGE | set(XFADE) else 0


def visual_of(scene: dict, aligned: dict) -> int:
    """Pre-alignment duration: visual_ms while duration_ms is still what the last alignment wrote; otherwise the
    duration was edited (or redrafted) since, and the current duration is the new visual length."""
    if scene.get("visual_ms") and aligned.get(scene["id"]) == scene["duration_ms"]:
        return int(scene["visual_ms"])
    return int(scene["duration_ms"])


def align(sb: dict, narr_ms: dict[str, float], aligned: dict, fps: int = 30) -> tuple[dict, list, list[str]]:
    """Returns (storyboard, changes [[id, old_ms, new_ms]], warnings). Mutates sb in place."""
    scenes, warnings = sb["scenes"], []
    vis = [visual_of(s, aligned) for s in scenes]
    need = [0] * len(scenes)
    for k, s in enumerate(scenes):
        if s["id"] in narr_ms:
            need[k] = int(round(narr_ms[s["id"]] + PAD_MS + _overlap_ms(scenes[k + 1] if k + 1 < len(scenes) else None)))
    new_f = [max(_frame(v, fps), _frame(n, fps)) for v, n in zip(vis, need)]
    target = sb.get("target_ms")
    if target:
        overlap_f = sum(_frame(_overlap_ms(s), fps) for s in scenes[1:])
        excess = sum(new_f) - overlap_f - _frame(target, fps)
        if excess > 0:
            floor = []
            for s, v, n in zip(scenes, vis, need):
                beats = [b["t_ms"] + b["dur_ms"] for b in s["params"].get("beats", {}).values()]
                floor.append(max(_frame(n, fps), _frame(max(beats, default=0) + MIN_TAIL_MS, fps), _frame(v / 2, fps)))
            spare = [max(0, f - fl) for f, fl in zip(new_f, floor)]
            give = min(excess, sum(spare))
            if give:
                cut = [int(give * sp / sum(spare)) for sp in spare]
                rest = give - sum(cut)
                for k in sorted(range(len(spare)), key=lambda i: -(spare[i] - cut[i])):
                    if rest <= 0:
                        break
                    if cut[k] < spare[k]:
                        cut[k] += 1
                        rest -= 1
                new_f = [f - c for f, c in zip(new_f, cut)]
            if excess > give:
                warnings.append(f"narration needs {round((excess - give) * 1000 / fps)} ms more than target_ms {target}; "
                                "the video runs longer (shorten the narration or raise --duration-ms)")
    changes = []
    for s, v, f in zip(scenes, vis, new_f):
        ms = int(round(f * 1000 / fps))
        s["visual_ms"] = v
        if ms != s["duration_ms"]:
            changes.append([s["id"], s["duration_ms"], ms])
            s["duration_ms"] = ms
            tr = s["params"].get("transition_in")
            if tr and tr.get("dur_ms", 0) > ms - 50:
                tr["dur_ms"] = max(0, ms - 50)
            for b in s["params"].get("beats", {}).values():
                b["t_ms"] = min(b["t_ms"], ms - 1)
                b["dur_ms"] = min(b["dur_ms"], ms - b["t_ms"])
    return sb, changes, warnings
