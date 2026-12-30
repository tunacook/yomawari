"""区間（burst）の前にセーブし、区間の間に古いセーブをロードしたら、区間のあとにそのセーブへ戻る（DESIGN.md §9）。"""

import time

from yomawari.config import FUZZ_DEFAULTS
from yomawari.events import Event
from yomawari.fuzz.ops import Op, normal_candidates
from yomawari.purpose import Burst, resolve

from .test_resume import CLICK, LOAD, _feed, _label, _page, _session, _show

BOOST = FUZZ_DEFAULTS["resume_factor"]
SAVE_LOAD = LOAD + [{"name": "LoadToggle", "rect": [0.2, 0.2, 0.3, 0.25]},
                    {"name": "SaveToggle", "rect": [0.3, 0.2, 0.4, 0.25]}]
TOGGLES = {"SaveLoadUI/LoadToggle": "Load", "SaveLoadUI/SaveToggle": "Save"}


def _with_burst(s, run):
    p = resolve("gacha")
    plan = Burst(**{**p.burst.__dict__, "prob": 1.0, "share": 1.0})
    run.burst_plan, run.burst_cfg = plan, plan.apply(run.cfg)
    run.started -= 1000  # ランを始めてしばらくたった


def _game(s, st, kind, **d):
    ev = Event("game", kind, d, s.launch)
    st.feed(ev)
    s.on_event(ev)


def _target(st, label):
    return next(t for t in st.targets() if t.label == label)


def _weights(s, st):
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    return {op.label: op.weight for op in s._apply_resume(cands, time.monotonic())}


def test_burst_starts_after_saving_and_returns_to_that_save_after_a_load():
    # 区間のダブルクリックの 2 回目が、開いたセーブの画面の古いスロットに当たってロードし、4 章前に戻って
    # ランの終わりまで取り戻せなかった
    s, st, run = _session(launch=1)
    _with_burst(s, run)
    run.resume_until = None  # 続きから遊ぶのは終えた
    _game(s, st, "scene", name="main/s7")
    # 区間はまだ始めず、先にセーブしようとする。終了ボタンも試さない
    assert run.burst is None and run.burst_pending == "scene `main/s7`" and run.save_first_until is not None
    assert not s._saved_for_exit(time.monotonic())
    _game(s, st, "save", slot="GameSave040", phase="start")
    assert run.burst is not None and run.burst_anchor == run.saved_wall and run.save_first_until is None
    anchor = run.burst_anchor
    # 区間の間に、セーブの画面からロードした
    s._save_screen_last = True
    _game(s, st, "load", slot="GameSave030", phase="start")
    assert run.burst_loaded == "GameSave030"
    s._end_burst("時間になった")
    assert run.return_wall == anchor and run.resume_until is not None
    assert any("区間（scene `main/s7`）の間にセーブ（GameSave030）をロードした" in n for n in run.notes)
    # ゲームの中から戻るので、本文が出ても戻るのをやめない
    s._save_screen_last = False
    _game(s, st, "line", line_id="main/s4:10.0", text="a")
    assert run.resume_until is not None


def test_burst_without_load_does_not_return():
    s, st, run = _session(launch=1)
    _with_burst(s, run)
    run.resume_until = None
    _game(s, st, "scene", name="main/s7")
    _game(s, st, "save", slot="GameSave040", phase="start")
    # 思い出から本編に戻るなど、ゲームが自分でしたロードは数えない
    _game(s, st, "load", slot="EpisodeReturn", phase="start")
    s._end_burst("時間になった")
    assert run.return_wall is None and run.resume_until is None


def test_burst_is_skipped_when_the_save_before_it_fails():
    s, st, run = _session(launch=1)
    _with_burst(s, run)
    run.resume_until = None
    _game(s, st, "scene", name="main/s7")
    s._burst_save_timeout(run.save_first_until + 1)
    assert run.burst is None and run.burst_pending is None and run.save_first_until is None
    assert any("セーブできなかったので、区間を始めなかった" in n for n in run.notes)


def test_return_loads_the_save_before_the_burst_and_not_a_newer_one(monkeypatch):
    anchor = time.mktime((2026, 12, 20, 2, 59, 8, 0, 0, -1))
    monkeypatch.setattr(time, "time", lambda: anchor + 300)
    s, st, run = _session(launch=1)
    run.resume_until = None
    run.return_wall = anchor
    s._start_return()
    page = _page({_label(0): "1. 2026-12-20 02:59:08 C", _label(1): "2. 2026-12-20 03:01:40 A",
                  _label(2): "3. 2026-12-20 02:31:26 B"})
    _show(st, "SaveLoadUI", SAVE_LOAD, {**page, **TOGGLES})
    # セーブの画面はセーブの向きで開いていることがある。ロードのボタンを押すまで、スロットは押さない
    w = _weights(s, st)
    assert not any(label.startswith("click SaveLoadUI/SaveLoadSlot") for label in w)
    assert w["click SaveLoadUI/LoadToggle"] == CLICK * BOOST
    s._operated(Op("click", target=_target(st, "SaveLoadUI/LoadToggle")))
    assert run.return_load_ready
    # 区間の前のセーブを押す。区間のあとにできた新しいセーブ（話の戻ったところ）と、古いセーブは押さない
    w = _weights(s, st)
    assert w[f"click {_label(0)}"] == CLICK * BOOST
    assert f"click {_label(1)}" not in w and f"click {_label(2)}" not in w
    # セーブのボタンを押したら、また向きが分からなくなる
    s._operated(Op("click", target=_target(st, "SaveLoadUI/SaveToggle")))
    assert not run.return_load_ready
    # ロードしたら戻るのを終える
    s._operated(Op("click", target=_target(st, "SaveLoadUI/LoadToggle")))
    s._save_screen_last = True
    _game(s, st, "load", slot="GameSave040", phase="start")
    assert run.return_wall is None and run.resume_until is None
    assert any("区間の前にセーブしたところへ戻ろうとした: セーブ（GameSave040）をロードした" in n for n in run.notes)


def test_return_presses_only_the_save_before_the_burst_once_it_is_visible(monkeypatch):
    # 区間の前のセーブが見えているページで、ページ番号のボタンを押してほかのページへ飛び、探し直すうちに探すページの数を
    # 使い切って、4 時間前のセーブをロードした
    anchor = time.mktime((2026, 12, 20, 2, 59, 8, 0, 0, -1))
    monkeypatch.setattr(time, "time", lambda: anchor + 300)
    s, st, run = _session(launch=1)
    run.resume_until = None
    run.return_wall = anchor
    s._start_return()
    pages = [{"name": f"Page0{i}", "rect": [0.3 + 0.05 * i, 0.92, 0.34 + 0.05 * i, 0.96]} for i in range(2, 5)]
    page = _page({_label(0): "1. 2026-12-20 02:59:08 C", _label(1): "2. 2026-12-20 02:31:26 B"})
    _show(st, "SaveLoadUI", SAVE_LOAD + pages,
          {**page, **TOGGLES, **{f"SaveLoadUI/Page0{i}": f"0{i}" for i in range(2, 5)}})
    # ロードのボタンを押すまでは、ロードのボタンだけを押す
    assert set(_weights(s, st)) == {"click SaveLoadUI/LoadToggle"}
    s._operated(Op("click", target=_target(st, "SaveLoadUI/LoadToggle")))
    # 押したら、区間の前のセーブとロードのボタンだけを押す（ページ番号・戻る・ほかのスロットは押さない）
    assert set(_weights(s, st)) == {f"click {_label(0)}", "click SaveLoadUI/LoadToggle"}


def test_return_pages_when_only_newer_saves_are_visible(monkeypatch):
    anchor = time.mktime((2026, 12, 20, 2, 59, 8, 0, 0, -1))
    monkeypatch.setattr(time, "time", lambda: anchor + 300)
    s, st, run = _session(launch=1)
    run.resume_until = None
    run.return_wall = anchor
    s._start_return()
    run.return_load_ready = True
    page = _page({_label(0): "1. 2026-12-20 03:01:40 A"})
    _show(st, "SaveLoadUI", SAVE_LOAD, {**page, **TOGGLES})
    w = _weights(s, st)
    assert w["click SaveLoadUI/NextPageButton"] == CLICK * BOOST and f"click {_label(0)}" not in w


def test_return_opens_the_save_screen_by_its_first_step():
    s, st, run = _session(launch=1)
    run.resume_until = None
    run.return_wall = time.time() - 60
    run.save_routes = {"QuickMenuUI": ["right_click", "QuickMenuUI/ToSave"]}
    s._start_return()
    cands = [Op("advance"), Op("right_click")]
    out = {op.label: op.weight for op in s._apply_resume(cands, time.monotonic())}
    plain = {op.label: op.weight for op in cands}
    assert out["right_click"] == plain["right_click"] * BOOST and out["advance"] == plain["advance"]


def test_relaunch_while_returning_still_looks_for_the_save_before_the_burst(monkeypatch):
    anchor = time.mktime((2026, 12, 20, 2, 59, 8, 0, 0, -1))
    monkeypatch.setattr(time, "time", lambda: anchor + 300)
    s, st, run = _session(launch=1)
    run.return_wall = anchor  # 戻る途中で起動し直した
    s._start_resume()
    assert run.resume_until is not None and run.return_wall == anchor
    _feed(st, "menu", name="TitleUI", modal=False, buttons=[])
    page = _page({_label(0): "1. 2026-12-20 03:01:40 A", _label(1): "2. 2026-12-20 02:59:08 C"})
    _show(st, "SaveLoadUI", SAVE_LOAD, {**page, **TOGGLES})
    s._operated(Op("click", target=_target(st, "SaveLoadUI/LoadToggle")))
    w = _weights(s, st)
    assert w[f"click {_label(1)}"] == CLICK * BOOST and f"click {_label(0)}" not in w


def test_save_first_turns_pages_when_no_empty_slot_is_visible():
    s, st, run = _session(launch=1)
    run.resume_until = None
    run.save_first_until = time.monotonic() + 100
    full = {_label(i): f"{i + 1}. 2026-12-20 01:0{i}:00" for i in range(9)}
    run.slot_stems.add("SaveLoadUI/SaveLoadSlot (Clone)")
    _show(st, "SaveLoadUI", SAVE_LOAD, {**full, **TOGGLES, "SaveLoadUI/NextPageButton": ">"})
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    w = {op.label: op.weight for op in s._apply_save_first(cands)}
    assert w["click SaveLoadUI/NextPageButton"] == CLICK * FUZZ_DEFAULTS["save_first_factor"]
    # 空きが見えていれば、ページは送らずに空きを押す
    full[_label(3)] = "4. Empty"
    _show(st, "SaveLoadUI", SAVE_LOAD, {**full, **TOGGLES, "SaveLoadUI/NextPageButton": ">"})
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    w = {op.label: op.weight for op in s._apply_save_first(cands)}
    assert w["click SaveLoadUI/NextPageButton"] == CLICK
    assert w[f"click {_label(3)}"] == CLICK * FUZZ_DEFAULTS["save_first_factor"]


def test_autosave_is_not_the_save_before_the_burst():
    # 区間の始まりとゲームのオートセーブが重なり、それを区間の前のセーブとした。区間の間に古いセーブをロードすると、
    # オートセーブは話の戻ったところで書き換わり、そこへ「戻って」元のところへ届くまで 2 時間かかった
    s, st, run = _session(launch=1)
    _with_burst(s, run)
    run.resume_until = None
    _game(s, st, "scene", name="main/s7")
    assert run.burst_pending == "scene `main/s7`"
    _game(s, st, "save", slot="GameAutoSave001", type="Auto", phase="start")
    assert run.burst is None and run.burst_pending == "scene `main/s7`" and run.save_first_until is not None
    # 自分でセーブしたら、区間を始める
    _game(s, st, "save", slot="GameSave040", type="Normal", phase="start")
    assert run.burst is not None and run.burst_pending is None and run.burst_anchor == run.saved_wall
