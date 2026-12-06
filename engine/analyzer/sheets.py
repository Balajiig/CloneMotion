"""Contact sheets: 4x3 grid, <=1600 px wide, timestamp burned into every tile, <=12 tiles per sheet."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from engine.common import fmt_ms, write_atomic

COLS, ROWS, PAD, LABEL_H, MAX_W = 4, 3, 8, 22, 1600
BG, FG = (24, 24, 24), (255, 255, 255)


def pick(n: int, max_tiles: int) -> list[int]:
    """Evenly spaced sample indices, always including the first and last."""
    if n <= max_tiles:
        return list(range(n))
    return sorted({int(round(j * (n - 1) / (max_tiles - 1))) for j in range(max_tiles)})


def layout(n: int, tile_w: int, tile_h: int, cols: int = COLS, rows: int = ROWS, pad: int = PAD,
           label_h: int = LABEL_H, max_w: int = MAX_W) -> dict:
    """Pure geometry: tile size (shrunk to fit max_w) and per-page [(tile_no, x, y)]."""
    if cols * tile_w + (cols + 1) * pad > max_w:
        new_w = (max_w - (cols + 1) * pad) // cols
        tile_h, tile_w = int(round(tile_h * new_w / tile_w)), new_w
    per = cols * rows
    pages = []
    for start in range(0, n, per):
        cells = []
        for j, tile in enumerate(range(start, min(n, start + per))):
            r, c = divmod(j, cols)
            cells.append((tile, pad + c * (tile_w + pad), pad + r * (tile_h + label_h + pad)))
        pages.append(cells)
    used_rows = lambda cells: (len(cells) + cols - 1) // cols
    return {"tile_w": tile_w, "tile_h": tile_h, "sheet_w": cols * tile_w + (cols + 1) * pad,
            "sheet_h": [pad + used_rows(p) * (tile_h + label_h + pad) for p in pages], "pages": pages}


def render(samples: np.ndarray, picks: list[int], labels: list[str], out_dir: Path, quality: int = 85) -> list[Path]:
    import cv2
    _, h, w, _ = samples.shape
    lay = layout(len(picks), w, h)
    tw, th = lay["tile_w"], lay["tile_h"]
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("sheet-*.jpg"):
        old.unlink()
    paths = []
    for p, cells in enumerate(lay["pages"]):
        sheet = np.full((lay["sheet_h"][p], lay["sheet_w"], 3), BG, np.uint8)
        for tile, x, y in cells:
            img = samples[picks[tile]]
            if (tw, th) != (w, h):
                img = cv2.resize(img, (tw, th), interpolation=cv2.INTER_AREA)
            sheet[y:y + th, x:x + tw] = img
            cv2.putText(sheet, labels[tile], (x + 4, y + th + LABEL_H - 6), cv2.FONT_HERSHEY_SIMPLEX, 0.5, FG, 1,
                        cv2.LINE_AA)
        path = out_dir / f"sheet-{p + 1:02d}.jpg"
        ok, buf = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, quality])
        write_atomic(path, buf.tobytes())
        paths.append(path)
    return paths


def label(t_ms: int, seg_id: str) -> str:
    return f"{fmt_ms(t_ms)}  {seg_id}"
