"""進めない区間で、イレギュラー操作でだけ押すボタンも押す（fuzz/loop.py の _stuck_escape）。"""

import asyncio
import time

from yomawari.events import Event

from .test_fuzz import _locale_session
from .test_looks import CFG

# 先へ進むボタンと、セーブ画面を開くボタンだけがある画面。先へ進むボタンを、前のランでタイトルへ戻るボタンと確定していた
_STORY = {"name": "StoryUI", "modal": False, "buttons": [
    {"name": "Next", "rect": [0.8, 0.85, 0.9, 0.9]},
    {"name": "Save", "rect": [0.8, 0.75, 0.9, 0.8]},
]}


def _game(s, st, kind, **d):
    ev = Event("game", kind, d, 0)
    st.feed(ev)
    s.on_event(ev)


def _session(sec):
    st, run, s = _locale_session("ja-JP")
    run.cfg = {**CFG, "irregular_prob": 0, "stuck_escape_sec": sec}
    run.guard.book.confirm("StoryUI/Next", "to_title", "タイトル画面（TitleUI）が再び出た")
    st.feed(Event("game", "boot", {}, 0))
    _game(s, st, "menu", name="TitleUI", modal=False, buttons=[{"name": "Start", "rect": [0.1, 0.1, 0.2, 0.2]}])
    _game(s, st, "menu_close", name="TitleUI")
    _game(s, st, "line", line_id="s1:1", text="本文")
    _game(s, st, "menu", **_STORY)
    done = []

    async def do(op, **k):
        done.append(op.label)
        return True

    async def look():
        return None

    s._do, s._look = do, look
    return st, run, s, done


def _step(s):
    s._sig = None
    asyncio.run(s._step())  # 画面が変わった（落ち着くのを待つ）
    time.sleep(float(s.cfg["settle_sec"]) + 0.01)
    asyncio.run(s._step())


def test_stuck_presses_irregular_only_button_once_per_stretch():
    st, run, s, done = _session(600)
    st.last_progress_t = time.monotonic() - 601
    _step(s)
    assert done == ["click StoryUI/Next"]
    assert any("`StoryUI/Next` を押した" in n for n in run.notes)
    # 同じ区間では 2 回目は押さない（ほかの候補に戻る）
    _step(s)
    assert done[1] != "click StoryUI/Next"
    # 進んだあと、また止まれば押し直す
    st.last_progress_t = time.monotonic() - 601
    _step(s)
    assert done[2] == "click StoryUI/Next"


def test_not_stuck_does_not_press_irregular_only_button():
    for sec, ago in ((600, 10), (0, 10_000)):  # まだ時間がたっていない・0 で押さない
        st, run, s, done = _session(sec)
        st.last_progress_t = time.monotonic() - ago
        for _ in range(5):
            _step(s)
        assert "click StoryUI/Next" not in done
