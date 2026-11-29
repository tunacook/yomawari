"""同じ本文の行の絵を、ランをまたいで覚えて比べる（V-06 の材料。DESIGN.md §10）。

本文の行（line_id）が出て、画面が落ち着いたとき（frame の diff が小さく、行が出てから少したった）の絵を、
小さな灰色の絵（既定 48x27）にして runs/_experience/<ゲーム>.looks/ に覚える。次に同じ行に来たら、覚えた絵の
中央値（基準）と比べ、絵全体のずれ・違いの大きさ・端の帯を look_compare イベントにする。異常かどうかは
検出（V-06）が決める。カメラの揺れやパーティクルで毎回少し違う絵になるものに強いよう、基準は何回か見た絵の中央値にする。
"""

from __future__ import annotations

import hashlib
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..events import Event
from .screen import Shot


def gray(shot: Shot, w: int, h: int) -> bytes:
    """shot を w x h の灰色（1 画素 1 バイト）に縮める（範囲の平均）。"""
    r, g, b = shot.order.index("R"), shot.order.index("G"), shot.order.index("B")
    out = bytearray(w * h)
    for j in range(h):
        y0, y1 = j * shot.height // h, max(j * shot.height // h + 1, (j + 1) * shot.height // h)
        for i in range(w):
            x0, x1 = i * shot.width // w, max(i * shot.width // w + 1, (i + 1) * shot.width // w)
            total = n = 0
            for y in range(y0, y1):
                row = y * shot.bytes_per_row
                for x in range(x0, x1):
                    p = row + x * 4
                    total += 0.299 * shot.data[p + r] + 0.587 * shot.data[p + g] + 0.114 * shot.data[p + b]
                    n += 1
            out[j * w + i] = int(total / n + 0.5)
    return bytes(out)


def median(samples: list[bytes]) -> bytes:
    """画素ごとの中央値。"""
    n = len(samples)
    return bytes(sorted(s[k] for s in samples)[n // 2] for k in range(len(samples[0])))


def _mad(a: bytes, b: bytes, w: int, h: int, dx: int, dy: int) -> float:
    """a を (dx, dy) ずらして b と重ねたところの、明るさの差の平均（0〜1）。重ならない縁は数えない。"""
    total = n = 0
    for y in range(max(0, dy), min(h, h + dy)):
        ra, rb = (y - dy) * w, y * w
        for x in range(max(0, dx), min(w, w + dx)):
            total += abs(a[ra + x - dx] - b[rb + x])
            n += 1
    return total / n / 255.0 if n else 1.0


def _strip(img: bytes, w: int, h: int, edge: str, px: int) -> list[int]:
    if edge == "top":
        return list(img[: px * w])
    if edge == "bottom":
        return list(img[(h - px) * w:])
    xs = range(px) if edge == "left" else range(w - px, w)
    return [img[y * w + x] for y in range(h) for x in xs]


def _flat(values: list[int]) -> tuple[float, float]:
    m = sum(values) / len(values)
    return m / 255.0, (sum((v - m) ** 2 for v in values) / len(values)) ** 0.5 / 255.0


def compare(base: bytes, cur: bytes, w: int, h: int, max_shift: int, band_px: int) -> dict[str, Any]:
    """基準 base と今回 cur を比べる。

    - mad: ずらさずに重ねたときの明るさの差の平均（0〜1）
    - shift / mad_shift: いちばん合う絵全体のずれ（[dx, dy]、絵のピクセル。右・下が正）と、そのときの差
    - bands: 今回は端（band_px の幅）が一様なのに、基準ではそうでない端（カメラが切れて、端に何もない帯がある）
    """
    mad0 = _mad(base, cur, w, h, 0, 0)
    best = (mad0, 0, 0)
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            if dx or dy:
                m = _mad(base, cur, w, h, dx, dy)
                if m < best[0]:
                    best = (m, dx, dy)
    bands = []
    for edge in ("top", "bottom", "left", "right"):
        cm, cs = _flat(_strip(cur, w, h, edge, band_px))
        bm, bs = _flat(_strip(base, w, h, edge, band_px))
        if cs < 0.01 and bs >= 0.03 and abs(cm - bm) >= 0.05:
            bands.append(edge)
    return {"mad": round(mad0, 4), "shift": [best[1], best[2]], "mad_shift": round(best[0], 4), "bands": bands}


def pair_png(base: bytes, cur: bytes, w: int, h: int, scale: int = 4) -> bytes:
    """基準（左）と今回（右）を並べた灰色の PNG。あいだに白い線を引く。"""
    gap = 2
    width, height = (w * 2) * scale + gap, h * scale
    rows = bytearray()
    for y in range(height):
        rows += b"\x00"
        sy = y // scale
        line = bytearray()
        for img in (base, cur):
            for x in range(w):
                line += bytes([img[sy * w + x]]) * scale
            if img is base:
                line += b"\xff" * gap
        rows += line

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


class LookStore:
    """本文の行ごとの絵（灰色、w x h）を、新しい順に keep 枚まで覚える。1 行 1 ファイル（名前は line_id のハッシュ）。"""

    def __init__(self, root: Path, w: int, h: int, keep: int) -> None:
        self.root, self.w, self.h, self.keep = root, w, h, keep

    def _path(self, line: str) -> Path:
        return self.root / (hashlib.sha1(line.encode("utf-8")).hexdigest()[:20] + ".bin")

    def load(self, line: str) -> list[bytes]:
        try:
            data = self._path(line).read_bytes()
        except OSError:
            return []
        size = self.w * self.h
        if not data or len(data) % size:
            return []  # 大きさを変えた: 覚え直す
        return [data[i:i + size] for i in range(0, len(data), size)]

    def add(self, line: str, img: bytes) -> None:
        samples = [img, *self.load(line)][: self.keep]
        self.root.mkdir(parents=True, exist_ok=True)
        self._path(line).write_bytes(b"".join(samples))


class LineLooks:
    """本文の行の絵を覚えて比べ、look_compare イベントを出す（ハーネスの中で、frame を撮るたびに呼ぶ）。"""

    def __init__(self, store: LookStore, publish: Callable[[Event], None], cfg: dict[str, Any]) -> None:
        self.store, self.publish = store, publish
        self.settle_sec = float(cfg["looks_settle_sec"])
        self.settle_diff = float(cfg["looks_settle_diff"])
        self.min_samples = int(cfg["looks_min_samples"])
        self.per_visit = int(cfg["looks_compares_per_visit"])
        self.max_shift = int(cfg["looks_max_shift"])
        self.band_px = int(cfg["looks_band_px"])
        self.last_pair: dict[str, tuple[bytes, bytes]] = {}  # 行 → 最後に比べた (基準, 今回)
        self._reset()

    def _reset(self) -> None:
        self.line: str | None = None
        self.scene: str | None = None
        self.line_t = 0.0
        self.visit = 0
        self.sampled = False
        self.compared = 0
        self.base: bytes | None = None
        self.modals: set[str] = set()
        self.transitions: set[str] = set()
        self.loading = False
        self.away = False
        self.choices = False

    def on_event(self, ev: Event) -> None:
        d = ev.data
        if ev.kind == "launch":
            self._reset()
        elif ev.kind == "proc_stats":
            sysd = d.get("sys") or {}
            self.away = bool(sysd.get("locked") or sysd.get("asleep") or sysd.get("front") is False
                             or sysd.get("on_screen") is False)
        elif ev.source != "game":
            return
        elif ev.kind == "line" and d.get("line_id") is not None:
            self.line, self.line_t = str(d["line_id"]), ev.t
            self.visit += 1
            self.sampled, self.compared, self.base = False, 0, None
        elif ev.kind == "scene" and d.get("name"):
            self.scene, self.line = str(d["name"]), None
        elif ev.kind == "menu" and d.get("name"):
            if d.get("modal"):
                self.modals.add(str(d["name"]))
            else:
                self.modals.discard(str(d["name"]))
        elif ev.kind == "menu_close" and d.get("name"):
            self.modals.discard(str(d["name"]))
        elif ev.kind == "choices":
            self.choices = bool(d.get("items"))
        elif ev.kind == "transition":
            (self.transitions.add if d.get("phase") == "start" else self.transitions.discard)(str(d.get("name")))
        elif ev.kind == "load":
            self.loading = d.get("phase") == "start"

    def on_frame(self, shot: Shot, stats: dict[str, Any], t: float, launch: int) -> None:
        """撮った絵。本文を読んでいて画面が落ち着いていれば、覚えて、基準があれば比べる。"""
        diff = stats.get("diff")
        if (self.line is None or diff is None or diff > self.settle_diff or t - self.line_t < self.settle_sec
                or self.modals or self.transitions or self.loading or self.away or self.choices):
            return
        if self.sampled and (self.base is None or self.compared >= self.per_visit):
            return
        cur = gray(shot, self.store.w, self.store.h)
        if not self.sampled:
            self.sampled = True
            samples = self.store.load(self.line)
            self.base = median(samples) if len(samples) >= self.min_samples else None
            self.store.add(self.line, cur)
            n = len(samples)
        else:
            n = None
        if self.base is None:
            return
        self.compared += 1
        self.last_pair[self.line] = (self.base, cur)
        data = {"line_id": self.line, "scene": self.scene, "visit": self.visit, "nth": self.compared,
                **compare(self.base, cur, self.store.w, self.store.h, self.max_shift, self.band_px)}
        if n is not None:
            data["samples"] = n
        self.publish(Event("screen", "look_compare", data, launch))

    def save_pair(self, line: str, path: Path) -> bool:
        pair = self.last_pair.get(line)
        if pair is None:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pair_png(pair[0], pair[1], self.store.w, self.store.h))
        return True
