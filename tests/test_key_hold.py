"""キーを押してから離すまでの時間（input/pointer.py の key、[fuzz] key_hold_sec）。"""

import time

from yomawari.config import FUZZ_DEFAULTS
from yomawari.events import Event
from yomawari.input.pointer import Pointer
from yomawari.sensors.window import ScreenRect, WindowInfo
from yomawari.state import GameState

from .test_window import FakeWindows


class _Keys:
    def __init__(self):
        self.calls = []

    def key(self, name):
        self.calls.append(("key", name, time.monotonic()))

    def key_down(self, name):
        self.calls.append(("down", name, time.monotonic()))

    def key_up(self, name):
        self.calls.append(("up", name, time.monotonic()))


def _pointer(hold):
    windows = FakeWindows(WindowInfo(1, ScreenRect(0, 0, 1000, 500), True), front=1)
    keys = _Keys()
    st = GameState()
    st.feed(Event("game", "resolution", {"w": 2000, "h": 1000}, 0))
    return Pointer(windows, keys, 1, st, activate_wait=0, key_hold=hold), keys


def test_key_is_held_for_a_few_frames():
    # 押してすぐ離すと、押されているかをフレームごとに見るゲームの処理（Esc で画面を閉じる）が取りこぼし、Esc に
    # 反応しないとして S-01 になった。人と同じく数フレーム押してから離す
    p, keys = _pointer(0.05)
    p.key("esc", times=2)
    assert [(c[0], c[1]) for c in keys.calls] == [("down", "esc"), ("up", "esc"), ("down", "esc"), ("up", "esc")]
    assert keys.calls[1][2] - keys.calls[0][2] >= 0.05
    assert not p.held  # 押したままのキーとしては覚えない（離し忘れの後始末の対象ではない）


def test_zero_hold_presses_and_releases_at_once():
    p, keys = _pointer(0)
    p.key("esc")
    assert [(c[0], c[1]) for c in keys.calls] == [("key", "esc")]


def test_default_hold_is_a_few_frames_at_60fps():
    assert FUZZ_DEFAULTS["key_hold_sec"] >= 2 / 60
