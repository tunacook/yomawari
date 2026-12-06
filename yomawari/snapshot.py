"""再起動の前に、そのときの状況（画面の写しと、ハーネスが知っているゲームの状態）をランのフォルダに残す。

再起動すると画面は消えるので、検証が終わってから原因を調べられるように、検出した時点で残す（
画面のボタンがどれも反応しなくなった原因を、ログからは調べられなかった）。
"""

from __future__ import annotations

import asyncio
import io
import json
import sys
import threading
import traceback
from pathlib import Path
from typing import Any

from .sensors.screen import Shot, to_png
from .state import GameState

DIR_NAME = "snapshots"


def state_summary(state: GameState) -> dict[str, Any]:
    """ゲームの状態のうち、止まった原因を調べるのに要るもの。"""
    menus = sorted(state.menus.values(), key=lambda m: m.order)
    return {
        "scene": state.scene,
        "line": state.line,
        "line_done": state.line_done,
        "command_line": state.command_line,
        "menus": [
            {"name": m.name, "modal": m.modal, "order": m.order,
             "buttons": [{"name": b.name, "nth": b.nth, "rect": list(b.rect), "text": b.text, "type": b.type,
                          "locked": b.locked, "hidden": b.hidden, "covered": b.covered} for b in m.buttons]}
            for m in menus
        ],
        "choices": [{"name": c.name, "rect": list(c.rect), "text": c.text} for c in state.choices],
        "selected": state.selected,
        "muted": sorted(state.muted),
        "advance_muted": state.advance_muted,
        "transitions": sorted(state.transitions),
        "saving": state.saving,
        "loading": state.loading,
        "read_text": dict(state.read_text),
    }


def harness_stacks() -> str:
    """ハーネスのいまのスタック（スレッドごとと、イベントループの待っているタスクごと）。ハーネスの操作が止まったとき、
    どこで待っていたかを残す（操作も操作の結果も出ないまま 10 分止まり、どこで止まったかを調べられなかった）。"""
    frames = sys._current_frames()
    out: list[str] = []
    for th in threading.enumerate():
        frame = frames.get(th.ident) if th.ident is not None else None
        if frame is None:
            continue
        out.append(f"## スレッド {th.name}{'（daemon）' if th.daemon else ''}")
        out += [line.rstrip("\n") for line in traceback.format_stack(frame)]
        out.append("")
    try:
        tasks = sorted(asyncio.all_tasks(), key=lambda t: t.get_name())
    except RuntimeError:  # イベントループの外から呼ばれた
        tasks = []
    for task in tasks:
        buf = io.StringIO()
        task.print_stack(file=buf)
        out.append(f"## タスク {task.get_name()}")
        out += buf.getvalue().rstrip("\n").splitlines()
        out.append("")
    return "\n".join(out)


def take(run_dir: Path, name: str, info: dict[str, Any], state: GameState, shot: Shot | None,
         stacks: str | None = None) -> dict[str, str]:
    """run_dir/snapshots/<name>.json（状態）と <name>.png（画面の写し。撮れなければなし）を書く。stacks があれば
    <name>_stacks.txt（ハーネスのスタック）も書く。戻り値はランのフォルダからの相対パス（json / png / stacks）。"""
    d = run_dir / DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    out: dict[str, str] = {}
    if shot is not None:
        (d / f"{name}.png").write_bytes(to_png(shot))
        out["png"] = f"{DIR_NAME}/{name}.png"
    body = {**info, "state": state_summary(state)}
    (d / f"{name}.json").write_text(json.dumps(body, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    out["json"] = f"{DIR_NAME}/{name}.json"
    if stacks:
        (d / f"{name}_stacks.txt").write_text(stacks, encoding="utf-8")
        out["stacks"] = f"{DIR_NAME}/{name}_stacks.txt"
    return out
