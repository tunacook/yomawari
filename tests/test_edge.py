"""エッジケース: 壊れやすいタイミングへの差し込みと、巻き戻しの覚え方（fuzz/rollback.py、DESIGN.md §9「エッジケース」）。"""

import asyncio
import random

from yomawari.config import FUZZ_DEFAULTS
from yomawari.events import Event
from yomawari.fuzz.decider import RandomDecider
from yomawari.fuzz.guard import Guard
from yomawari.fuzz.loop import FuzzRun, FuzzSession
from yomawari.fuzz.ops import Op, irregular_candidates
from yomawari.fuzz.rollback import RollbackWatch, edge_timing
from yomawari.input.pointer import Pointer
from yomawari.sensors.window import ScreenRect, WindowInfo
from yomawari.state import GameState

from .test_window import FakeWindows, RecordingDriver

WHEEL = ("wheel_up", "1")
ROLLBACK_BUTTON = ("click", "BacklogUI/RollbackButton")


def _session(mode="random", **cfg):
    st = GameState()
    st.feed(Event("game", "boot", {}, 0))
    st.feed(Event("game", "resolution", {"w": 1280, "h": 720, "mode": "Windowed"}, 0))
    run = FuzzRun(mode=mode, decider=RandomDecider(random.Random(1), 0.2), guard=Guard({}), rng=random.Random(1),
                  cfg={**FUZZ_DEFAULTS, "hover_wait_sec": 0, **cfg}, response_timeout=0.1)
    windows = FakeWindows(WindowInfo(1, ScreenRect(0, 0, 1000, 500), True), front=1)
    s = FuzzSession(run, st, Pointer(windows, None, 1, st, activate_wait=0), lambda e: None, 0, lambda _: None)
    done = []

    async def fake_do(op, trigger=None):
        done.append((op.kind, op.target.label if op.target else op.arg, trigger))
        s._operated(op)
        return True

    s._do = fake_do
    return s, st, run, done


def _game(s, st, kind, **d):
    ev = Event("game", kind, d, 0)
    st.feed(ev)
    s.on_event(ev)


def test_watch_learns_operation_that_went_back_to_an_earlier_line():
    w = RollbackWatch()
    for line in ("a", "b", "c"):
        w.line(line)
    w.operated((WHEEL,))
    assert w.line("b") is True
    assert w.best() == (WHEEL,)
    # ロード・scene の切り替えを挟んで前の行が出たのは、操作による巻き戻しではない
    w.operated((("click", "TitleUI/ContinueButton"),))
    w.jumped()
    w.line("a")
    assert w.learned[(("click", "TitleUI/ContinueButton"),)] == 0


def test_rollback_button_in_backlog_is_learned_with_the_op_that_opened_it():
    # Rachel: ホイール上でバックログが開き、その巻き戻しボタンで前の行に戻る
    s, st, run, done = _session()
    for n in range(5):
        _game(s, st, "line", line_id=f"main/s1:{n}", text="t")
    s._operated(Op("wheel_up", arg=1))
    _game(s, st, "menu", name="BacklogUI", modal=True,
          buttons=[{"name": "RollbackButton", "rect": [0.8, 0.1 + 0.1 * i, 0.9, 0.15 + 0.1 * i]} for i in range(3)])
    s._operated(Op("click", st.targets()[2]))
    _game(s, st, "menu_close", name="BacklogUI")
    _game(s, st, "line", line_id="main/s1:2", text="t")
    assert run.rollback.best() == (WHEEL, ROLLBACK_BUTTON)


def test_skip_is_never_learned_as_part_of_a_rollback():
    # スキップ（キーを押し続け、_skip_read が離す）を巻き戻しの並びに入れると、差し込むときに Ctrl を押したまま離さず、
    # 次の → キーが Ctrl+→ になってデスクトップが切り替わった
    s, st, run, done = _session()
    for n in range(5):
        _game(s, st, "line", line_id=f"main/s1:{n}", text="t")
    s._operated(Op("skip", arg="ctrl"))
    _game(s, st, "menu", name="ListUI", modal=True, buttons=[{"name": "SelectButton", "rect": [0.4, 0.8, 0.6, 0.9]}])
    s._operated(Op("click", st.targets()[0]))
    _game(s, st, "menu_close", name="ListUI")
    _game(s, st, "line", line_id="main/s1:2", text="t")
    assert run.rollback.best() == (("click", "ListUI/SelectButton"),)
    s._operated(Op("skip", arg="ctrl"))
    _game(s, st, "line", line_id="main/s1:1", text="t")
    assert all(k != "skip" for seq in run.rollback.learned for k, _a in seq)


def test_rollback_edge_replays_learned_sequence():
    s, st, run, done = _session(rollback_check_sec=0, rollback_menu_wait_sec=0)
    run.rollback.learned[(WHEEL, ROLLBACK_BUTTON)] = 1
    _game(s, st, "menu", name="BacklogUI", modal=True,
          buttons=[{"name": "RollbackButton", "rect": [0.8, 0.1, 0.9, 0.15]}])
    assert asyncio.run(s._rollback_edge("choice", run.rollback.best())) is True
    assert done[0][:2] == ("wheel_up", 1) and done[1][:2] == ("click", "BacklogUI/RollbackButton")
    assert all(t == "rollback:choice" for *_, t in done)
    # 前の行に戻らなかったことを数える（巻き戻せない場面なら正常、戻るはずなら不具合の手がかり）
    assert run.rollback_dead["choice"] == 1


def test_edge_timings_and_candidates():
    assert edge_timing("choices", {"items": []}) == "choice"
    assert edge_timing("choices", {"items": [{"id": "a"}]}) == "choices"
    assert edge_timing("load", {"phase": "end"}) == "load_end"
    assert edge_timing("transition", {"phase": "end"}) is None
    st = GameState()
    kinds = {op.kind for op in irregular_candidates(st, Guard({}), 10)}
    assert "menu_flash" in kinds and "rollback" not in kinds
    assert "rollback" in {op.kind for op in irregular_candidates(st, Guard({}), 10, rollback=True)}


def test_play_inserts_few_edges_and_not_on_every_line():
    async def run_events(mode, prob_key, prob):
        s, st, run, done = _session(mode, **{prob_key: prob, "trigger_delay_max_sec": 0})
        for n in range(5):
            _game(s, st, "line", line_id=f"main/s1:{n}", text="t")
        lines = s._trigger
        _game(s, st, "scene", name="main/s2")
        scene = s._trigger
        if scene is not None:
            await scene
        return lines, scene, run

    # 通常のプレイ（random）: 本文が出るたびには差し込まず、scene の境目などで edge_prob の確率で
    lines, scene, run = asyncio.run(run_events("random", "edge_prob", 1.0))
    assert lines is None and scene is not None
    assert sum(run.edge_sent.values()) == 1 and next(iter(run.edge_sent))[0] == "scene"
    lines, scene, run = asyncio.run(run_events("random", "edge_prob", 0.0))
    assert scene is None
    # ガチャプレイの区間（fuzz）: 本文が出たときにも trigger_prob の確率で
    lines, scene, run = asyncio.run(run_events("fuzz", "trigger_prob", 1.0))
    assert lines is not None


def test_mute_check_presses_advance_once_on_a_muted_modal():
    """モーダルが開いて本文送りが止められたまま mute_check_sec たったら、1 回だけ本文送りを押す（S-02 が確かめに使う）。
    閉じるか入力が戻ったら数え直す。"""
    s, st, run, _ = _session(mute_check_sec=60)
    _game(s, st, "menu", name="SaveMenu", modal=True,
          buttons=[{"name": "Back", "rect": [0.1, 0.1, 0.2, 0.2], "type": "button"}])
    assert s._mute_check(0.0) is None  # 入力が止められていない
    _game(s, st, "input", muted=["Continue", "Skip"], advance_muted=True)
    assert s._mute_check(10.0) is None
    assert s._mute_check(69.0) is None
    op = s._mute_check(70.0)
    assert op is not None and op.kind == "advance" and op.by == "mute_check"
    assert s._mute_check(200.0) is None  # 1 回だけ
    _game(s, st, "menu_close", name="SaveMenu")
    assert s._mute_check(201.0) is None
    _game(s, st, "menu", name="SaveMenu", modal=True,
          buttons=[{"name": "Back", "rect": [0.1, 0.1, 0.2, 0.2], "type": "button"}])
    assert s._mute_check(202.0) is None
    assert s._mute_check(262.0) is not None  # 開き直したら、また確かめる


def test_mute_check_again_after_input_comes_back_between_steps():
    # 確かめたあと、操作の結果を待つあいだに入力が戻ってすぐ止め直された。S-02 は入力が戻ったときに
    # 確かめたことを取り消すので、ハーネスも数え直して、また確かめる
    s, st, run, _ = _session(mute_check_sec=60)
    _game(s, st, "menu", name="SaveMenu", modal=True,
          buttons=[{"name": "Back", "rect": [0.1, 0.1, 0.2, 0.2], "type": "button"}])
    _game(s, st, "input", muted=["Continue"], advance_muted=True)
    assert s._mute_check(0.0) is None
    assert s._mute_check(60.0) is not None
    # ハーネスが状態を見ないあいだに、入力が戻ってまた止められた
    _game(s, st, "input", muted=[], advance_muted=False)
    _game(s, st, "input", muted=["Continue"], advance_muted=True)
    assert s._mute_check(61.0) is None
    assert s._mute_check(120.0) is None
    assert s._mute_check(121.0) is not None
    # 止められたままの知らせが続いても、数え直さない
    _game(s, st, "input", muted=["Continue", "Skip"], advance_muted=True)
    assert s._mute_check(300.0) is None


def test_mute_check_clicks_where_no_button_is():
    """本文送りの位置（advance_point）にボタンがあれば、ボタンのない場所を押す。人も本文を送るときはボタンを押さない
    （ロードの画面で、真ん中にあったセーブのスロットを押して古いセーブをロードした）。"""
    s, st, run, _ = _session(mute_check_sec=60)
    drv = RecordingDriver()
    windows = FakeWindows(WindowInfo(1, ScreenRect(100, 50, 1280, 748), True), front=1)
    s.pointer = Pointer(windows, drv, 1, st, activate_wait=0)
    slot = [0.3, 0.35, 0.55, 0.6]  # 本文送りの位置（0.5, 0.5）を覆うスロット
    _game(s, st, "menu", name="LoadMenu", modal=True,
          buttons=[{"name": "Slot", "rect": slot, "type": "button"},
                   {"name": "Back", "rect": [0.0, 0.0, 0.1, 0.1], "type": "button"}])
    _game(s, st, "input", muted=["Continue"], advance_muted=True)
    s._mute_check(0.0)
    op = s._mute_check(60.0)
    assert op is not None and op.kind == "advance" and op.point is not None
    x, y = op.point
    assert not (slot[0] <= x <= slot[2] and slot[1] <= y <= slot[3])
    s._input(op)
    (cx, cy, button, _), = drv.clicks
    assert button == "left" and (cx, cy) == s.pointer.area().to_screen(x, y)


def test_mute_check_does_not_click_when_buttons_cover_the_screen():
    s, st, run, _ = _session(mute_check_sec=60)
    _game(s, st, "menu", name="LoadMenu", modal=True,
          buttons=[{"name": "Slot", "rect": [0.0, 0.0, 1.0, 1.0], "type": "button"}])
    _game(s, st, "input", muted=["Continue"], advance_muted=True)
    s._mute_check(0.0)
    assert s._mute_check(60.0) is None
    assert s._mute_check(120.0) is None  # 押せなかったときも、閉じるまで確かめ直さない
    assert any("ボタンのない場所がなかった" in n for n in run.notes)


def test_mute_check_keeps_advance_point_when_it_is_free():
    s, st, run, _ = _session(mute_check_sec=60)
    _game(s, st, "menu", name="SaveMenu", modal=True,
          buttons=[{"name": "Back", "rect": [0.1, 0.1, 0.2, 0.2], "type": "button"}])
    _game(s, st, "input", muted=["Continue"], advance_muted=True)
    s._mute_check(0.0)
    op = s._mute_check(60.0)
    assert op is not None and op.point is None  # これまでどおり advance_point を押す
