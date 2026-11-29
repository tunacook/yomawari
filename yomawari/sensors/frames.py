"""ゲームの画面を一定の間隔で小さく撮り、画面の見え方の数字を frame イベントにする（DESIGN.md §8「センサー」）。

表示の異常の検出（V-01 など。DESIGN.md §10）が使う。撮るのは platform（OS ごと）で、ここは OS を意識せずにピクセルだけを見る。
全体を縮めた小さな絵（既定 96x54）だけを見るので、文字の細部は見えないが、黒一色・単色や、絵全体の変わり方は分かる。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from ..events import Event
from .screen import Shot

BLOCKS_X, BLOCKS_Y = 8, 6  # 前の絵との差を区画ごとに見る分け方


def frame_stats(shot: Shot, prev: list[float] | None, tol: float) -> tuple[dict[str, Any], list[float]]:
    """小さく撮った絵の数字と、次に比べるための明るさの並び（0〜1）。

    - mean / std: 明るさの平均・標準偏差（0〜1）
    - color: 色ごとの中央値（[R, G, B]、0〜255）。単色のときの色
    - uniform: color から各色 tol（0〜1）以内の点の割合。1 に近いほど単色
    - diff: 前に撮った絵との、明るさの差の平均（0〜1）。前がない・大きさが違えば None
    - diff_block / block: 絵を横 8・縦 6 に分けた区画ごとの差の平均のうち、いちばん大きいものと、その区画（[横, 縦]、
      左上が [0, 0]）。画面の一部だけが大きく変わったのが分かる。前がなければ None
    """
    r, g, b = shot.order.index("R"), shot.order.index("G"), shot.order.index("B")
    w, h, stride, data = shot.width, shot.height, shot.bytes_per_row, shot.data
    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    lum: list[float] = []
    for y in range(h):
        row = y * stride
        for x in range(w):
            p = row + x * 4
            cr, cg, cb = data[p + r], data[p + g], data[p + b]
            rs.append(cr)
            gs.append(cg)
            bs.append(cb)
            lum.append((0.299 * cr + 0.587 * cg + 0.114 * cb) / 255.0)
    n = len(lum)
    if n == 0:
        return {"mean": None, "std": None, "color": None, "uniform": None, "diff": None}, []
    color = [sorted(c)[n // 2] for c in (rs, gs, bs)]
    lim = tol * 255
    same = sum(1 for i in range(n) if abs(rs[i] - color[0]) <= lim and abs(gs[i] - color[1]) <= lim
               and abs(bs[i] - color[2]) <= lim)
    mean = sum(lum) / n
    std = (sum((v - mean) ** 2 for v in lum) / n) ** 0.5
    diff = diff_block = block = None
    if prev is not None and len(prev) == n:
        d = [abs(a - c) for a, c in zip(lum, prev)]
        diff = round(sum(d) / n, 4)
        sums = [[0.0, 0] for _ in range(BLOCKS_X * BLOCKS_Y)]
        for y in range(h):
            by = y * BLOCKS_Y // h
            for x in range(w):
                cell = sums[by * BLOCKS_X + x * BLOCKS_X // w]
                cell[0] += d[y * w + x]
                cell[1] += 1
        k, (total, cnt) = max(enumerate(sums), key=lambda kv: kv[1][0] / kv[1][1] if kv[1][1] else 0.0)
        diff_block, block = round(total / cnt, 4) if cnt else 0.0, [k % BLOCKS_X, k // BLOCKS_X]
    return {"mean": round(mean, 4), "std": round(std, 4), "color": color, "uniform": round(same / n, 4),
            "diff": diff, "diff_block": diff_block, "block": block}, lum


async def watch_frames(
    capture: Callable[[], Shot | None],
    publish: Callable[[Event], None],
    launch: int,
    stop: asyncio.Event,
    interval: float,
    tol: float,
    on_shot: Callable[[Shot, dict[str, Any], float, int], None] | None = None,
) -> None:
    """interval 秒ごとに capture() で小さく撮り、frame イベントを出す。撮れなかった回（ウィンドウが見えない・
    画面収録の権限がないなど）は出さず、次に撮れたときは前の絵と比べない（diff を None にする）。
    on_shot(絵, frame の数字, 時刻, 起動) を渡せば、frame を出したあとに呼ぶ（本文の行の絵を覚えて比べる。sensors/looks.py）。"""
    prev: list[float] | None = None
    while not stop.is_set():
        try:
            shot = await asyncio.to_thread(capture)
        except Exception:
            shot = None
        if shot is None:
            prev = None
        else:
            data, prev = frame_stats(shot, prev, tol)
            data["size"] = [shot.width, shot.height]
            ev = Event("screen", "frame", data, launch)
            publish(ev)
            if on_shot is not None:
                on_shot(shot, data, ev.t, launch)
        try:
            await asyncio.wait_for(stop.wait(), interval)
        except asyncio.TimeoutError:
            pass
