"""続きから遊ぶ・セーブ済みのスロット（fuzz/resume.py、DESIGN.md §9「続きから遊ぶ」）。"""

import dataclasses
import random
import time
from pathlib import Path

import pytest

from yomawari.config import FUZZ_DEFAULTS
from yomawari.events import Event
from yomawari.fuzz.decider import RandomDecider
from yomawari.fuzz.guard import Guard
from yomawari.fuzz.loop import FuzzRun, FuzzSession
from yomawari.fuzz.looks import load_inactive_words
from yomawari.fuzz.ops import Op, normal_candidates, state_key
from yomawari.fuzz.resume import load_save_hints, newest_slots, older_than, stamp_key
from yomawari.fuzz.roles import RoleBook, load_role_hints
from yomawari.input.pointer import Pointer
from yomawari.sensors.window import ScreenRect, WindowInfo
from yomawari.state import GameState

from .test_window import FakeWindows

RULES = Path(__file__).resolve().parent.parent / "rules.yaml"
CLICK = FUZZ_DEFAULTS["weights"]["click"]
BOOST, LOW = FUZZ_DEFAULTS["resume_factor"], FUZZ_DEFAULTS["resume_new_game_factor"]

# Rachel のタイトルとロード画面（実際のランで読んだ文字）
TITLE = [{"name": n, "rect": [0.3, 0.3 + 0.08 * i, 0.5, 0.36 + 0.08 * i]}
         for i, n in enumerate(["NewGameButton", "ContinueButton", "SettingsButton"])]
TITLE_TEXT = {"TitleUI/NewGameButton": "START", "TitleUI/ContinueButton": "CONTINUE", "TitleUI/SettingsButton": "SETTINGS"}
SLOTS = [{"name": "SaveLoadSlot (Clone)", "rect": [0.35 + 0.15 * (i % 3), 0.3 + 0.1 * (i // 3),
                                                  0.48 + 0.15 * (i % 3), 0.38 + 0.1 * (i // 3)]} for i in range(9)]
LOAD = SLOTS + [{"name": "NextPageButton", "rect": [0.8, 0.5, 0.85, 0.55]},
                {"name": "PreviousPageButton", "rect": [0.15, 0.5, 0.2, 0.55]},
                {"name": "ReturnButton", "rect": [0.45, 0.85, 0.55, 0.9]}]


def _label(i):
    return "SaveLoadUI/SaveLoadSlot (Clone)" + (f"#{i}" if i else "")


def _session(launch, cont=False, first=None):
    st = GameState()
    cfg = {**FUZZ_DEFAULTS, "hover_wait_sec": 0}
    run = FuzzRun(mode="random", decider=RandomDecider(random.Random(1), 0.2),
                  guard=Guard({}, None, RoleBook(load_role_hints(RULES))), rng=random.Random(1), cfg=cfg,
                  response_timeout=0.1, inactive_words=load_inactive_words(RULES), save_hints=load_save_hints(RULES),
                  continue_previous=cont)
    run.plays = 1 if launch else 0
    windows = FakeWindows(WindowInfo(1, ScreenRect(0, 0, 1000, 500), True), front=1)
    events = []
    s = FuzzSession(run, st, Pointer(windows, None, 1, st, activate_wait=0), events.append, launch, lambda _: None,
                    first=first)
    return s, st, run


def _feed(st, kind, **d):
    st.feed(Event("game", kind, d, 0))


def _show(st, name, buttons, texts):
    for m in list(st.menus):
        _feed(st, "menu_close", name=m)
    _feed(st, "menu", name=name, modal=True, buttons=buttons)
    st.set_read_text(texts)


def _weights(s, st, now):
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    return {op.label: op.weight for op in s._apply_resume(cands, now)}


def test_stamp_key_reads_date_and_time():
    assert stamp_key("16. 2026-11-06 10:46:59") == (2026, 11, 6, 10, 46, 59)
    # 日付が OCR で崩れたら時刻だけ
    assert stamp_key("16. 2026511-06 10:46:59") == (0, 0, 0, 10, 46, 59)
    assert stamp_key("1. Empty") is None


def test_relaunch_continues_from_newest_save():
    # 終了ボタンを確かめて起動し直したあと、ロード画面の 1 ページ目がどれも空で、はじめから始めた
    s, st, run = _session(launch=1)
    now = 0.0
    assert run.resume_until is not None
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    w = _weights(s, st, now)
    assert w["click TitleUI/ContinueButton"] == CLICK * BOOST
    assert w["click TitleUI/NewGameButton"] == pytest.approx(CLICK * LOW)
    assert w["click TitleUI/SettingsButton"] == CLICK
    # 1 ページ目はどれも空: ページを送る
    _show(st, "SaveLoadUI", LOAD, {_label(i): f"{i + 1}. Empty" for i in range(9)})
    w = _weights(s, st, now)
    assert w == {"click SaveLoadUI/NextPageButton": CLICK * BOOST}  # 探すあいだは、ページを送るボタンだけを押す
    # 2 ページ目にセーブがある: いちばん新しいものを先に押す
    texts = {_label(i): f"{i + 10}. Empty" for i in range(9)}
    texts[_label(4)] = "14. 2026-11-06 10:20:00"
    texts[_label(6)] = "16. 2026-11-06 10:46:59"
    _show(st, "SaveLoadUI", LOAD, texts)
    w = _weights(s, st, now)
    assert w[f"click {_label(6)}"] == CLICK * BOOST
    assert f"click {_label(4)}" not in w  # 古いセーブは押さない
    assert w["click SaveLoadUI/NextPageButton"] == CLICK
    # ロードしたら終える
    s.on_event(Event("game", "load", {"slot": "GameSave016", "phase": "start"}, 1))
    assert run.resume_until is None
    assert any("セーブ（GameSave016）をロードした" in n for n in run.notes)


def test_relaunch_pages_even_when_empty_is_misread():
    # 空のスロット 9 個のうち 2 個を「Emply」と読み、どれも空と分からずにページを送らなかった。
    # 文字を読めたのに日時がないスロットは、ロードするセーブではないので、ページを送る
    s, st, run = _session(launch=1)
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    w = _weights(s, st, 0.0)
    assert w["click TitleUI/NewGameButton"] == 0  # 続きから遊ぶあいだは、はじめからを押さない
    texts = {_label(i): f"{i + 1}. Empty" for i in range(9)}
    texts[_label(6)], texts[_label(7)] = "7. Emply", "8. Emply"
    _show(st, "SaveLoadUI", LOAD, texts)
    w = _weights(s, st, 0.0)
    assert w["click SaveLoadUI/NextPageButton"] == CLICK * BOOST
    # 日時のあるスロットが見えていれば、ページを送らずにそれを押す
    texts[_label(7)] = "8. 2026-11-11 14:37:55"
    _show(st, "SaveLoadUI", LOAD, texts)
    w = _weights(s, st, 0.0)
    assert w[f"click {_label(7)}"] == CLICK * BOOST
    assert w["click SaveLoadUI/NextPageButton"] == CLICK


def test_first_launch_and_timeout_do_not_resume():
    s, st, run = _session(launch=0)
    assert run.resume_until is None
    s, st, run = _session(launch=1)
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    w = _weights(s, st, run.resume_until + 1)
    assert w["click TitleUI/NewGameButton"] == CLICK  # セーブが見つからないまま時間がたったら、はじめからも選ぶ
    assert run.resume_until is None
    assert any("ロードも本文の始まりもなかった" in n for n in run.notes)


def _title(st):
    """起動して最初のタイトル（モーダルでない、最初にボタンを持った menu）。"""
    _feed(st, "menu", name="TitleUI", modal=False, buttons=TITLE)
    st.set_read_text(TITLE_TEXT)


def _back_to_title(s, st):
    """本編を読んだあとタイトルに戻る（state と session の両方に流す）。"""
    for kind, d in (("menu_close", {"name": "TitleUI"}), ("line", {"line_id": "s1:1"}),
                    ("menu", {"name": "TitleUI", "modal": False, "buttons": TITLE})):
        ev = Event("game", kind, d, s.launch)
        st.feed(ev)
        s.on_event(ev)


def test_title_return_resumes_like_relaunch():
    # 終盤でイレギュラー操作からタイトルに戻り、セーブ済みのスロットを押さないまま「はじめから」を選び、
    # ランの終わりまで読んだ本文を読み直した。起動したままタイトルに戻っても、続きから遊ぶ
    s, st, run = _session(launch=0)
    _title(st)
    run.saved_wall = time.time() - 60
    _back_to_title(s, st)
    assert run.resume_until is not None
    w = _weights(s, st, 0.0)
    assert w["click TitleUI/ContinueButton"] == CLICK * BOOST
    assert w["click TitleUI/NewGameButton"] == pytest.approx(CLICK * LOW)
    s.on_event(Event("game", "load", {"slot": "GameSave006", "phase": "start"}, 0))
    assert run.resume_until is None
    assert any("タイトルに戻ったので続きから遊ぼうとした" in n for n in run.notes)


def test_title_return_without_own_save_or_after_ending_starts_over():
    # このランでまだセーブしていなければ、そのときのセーブは前のランや人のもの。続きから遊ばない
    s, st, run = _session(launch=0)
    _title(st)
    _back_to_title(s, st)
    assert run.resume_until is None
    # エンディングのあとタイトルに戻ったら、はじめから遊び直す（DESIGN.md §9「エンディングのあとの遊び直し」）
    run.saved_wall = time.time() - 60
    s.on_event(Event("harness", "finish_reached", {"line_id": "end:1", "count": 1}, 0))
    _back_to_title(s, st)
    assert run.resume_until is None
    assert _weights(s, st, 0.0)["click TitleUI/NewGameButton"] == CLICK
    # 遊び直しの途中でまたタイトルに戻ったら、続きから遊ぶ
    _back_to_title(s, st)
    assert run.resume_until is not None


def _game(s, st, kind, **d):
    ev = Event("game", kind, d, s.launch)
    st.feed(ev)
    s.on_event(ev)


def test_no_resume_into_ending_until_started_over():
    # いちばん新しいセーブはエンディングの中にある。ロードしてはエンディングを読み、タイトルに戻ってまたロードするのを
    # 86 分くり返した（エンディングに届いた知らせは、エンディングの行が続くあいだ 1 回しか出ない）。
    # エンディングに届いたら、はじめから遊び直すまで、タイトルに戻っても起動し直しても続きから遊ばない
    s, st, run = _session(launch=0)
    _title(st)
    run.saved_wall = time.time() - 60
    _game(s, st, "menu_close", name="TitleUI")
    _game(s, st, "line", line_id="end:1")
    s.on_event(Event("harness", "finish_reached", {"line_id": "end:1", "count": 1}, 0))
    _game(s, st, "menu", name="TitleUI", modal=False, buttons=TITLE)
    assert run.resume_until is None
    # 区間などでエンディングの中のセーブをロードし、またエンディングを読んでタイトルに戻った
    _game(s, st, "menu_close", name="TitleUI")
    _game(s, st, "load", slot="GameAutoSave001", phase="start")
    _game(s, st, "line", line_id="end:2")
    _game(s, st, "menu", name="TitleUI", modal=False, buttons=TITLE)
    assert run.resume_until is None
    assert sum("エンディングのあとにタイトルに戻った" in n for n in run.notes) == 1
    # 起動し直しても、はじめから遊ぶ
    s2 = FuzzSession(run, st, s.pointer, lambda _: None, 1, lambda _: None)
    assert run.resume_until is None
    # はじめから遊び直した（ロードせずに本文が始まった）あとは、タイトルに戻ったら続きから遊ぶ
    _game(s2, st, "menu_close", name="TitleUI")
    _game(s2, st, "line", line_id="s1:1")
    assert not run.finished
    _game(s2, st, "menu", name="TitleUI", modal=False, buttons=TITLE)
    assert run.resume_until is not None


def test_relaunch_for_save_dir_plays_like_the_first_launch():
    # セーブの場所が違って起動し直した起動 #1 を、ラン中に起動し直したとみなして続きから遊ぼうとし、
    # セーブがなく 180 秒むだにした。ゲームはまだ何も進めていないので、最初の起動と同じく、はじめから遊ぶ
    s, st, run = _session(launch=1, first=True)
    assert run.resume_until is None
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    w = _weights(s, st, 0.0)
    assert w["click TitleUI/NewGameButton"] == CLICK
    # --continue なら、最初の起動と同じく前のランの続きから遊ぶ
    s, st, run = _session(launch=1, cont=True, first=True)
    assert run.resume_until is not None
    s.on_event(Event("game", "load", {"slot": "GameSave016", "phase": "start"}, 1))
    assert any("前のランの続きから遊ぶ（--continue）ので" in n for n in run.notes)


def test_continue_option_resumes_on_first_launch():
    # --continue: 前のランが終わりまで届かなかったとき、はじめから遊び直さずにその先を見る
    s, st, run = _session(launch=0, cont=True)
    assert run.resume_until is not None
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    w = _weights(s, st, 0.0)
    assert w["click TitleUI/ContinueButton"] == CLICK * BOOST
    assert w["click TitleUI/NewGameButton"] == pytest.approx(CLICK * LOW)
    s.on_event(Event("game", "load", {"slot": "GameSave016", "phase": "start"}, 0))
    assert run.resume_until is None
    assert any("前のランの続きから遊ぶ（--continue）ので" in n for n in run.notes)


def test_saved_slots_are_not_pressed_without_purpose():
    # 本編の途中で前の章のセーブをロードし、いまの章から戻って 12 分やり直した。
    # 通常のプレイでは、自分のセーブのロードは続きから遊ぶときだけにする
    s, st, run = _session(launch=0)
    texts = {_label(i): f"{i + 1}. Empty" for i in range(9)}
    texts[_label(6)] = "7. 2026-11-06 10:46:59"
    _show(st, "SaveLoadUI", LOAD, texts)
    for intent in ("progress", "explore"):
        run.intent = intent
        w = _weights(s, st, 0.0)
        assert f"click {_label(6)}" not in w and w[f"click {_label(5)}"] > 0
    # ロードとの行き来を試す目的（stuck）では押す
    s.cfg["saved_slot_factor"] = 1.0
    assert _weights(s, st, 0.0)[f"click {_label(6)}"] == CLICK


def test_slot_whose_date_was_read_upside_down_is_not_pressed():
    # 数字だけの日時の行を上下逆さまに読み（「2026-12-05 14:30:41」→「IF:OS：FI 90-81-9808」）、日時と読めないので
    # 空のスロットとみなして押し、何章も前のセーブを 6 回ロードした。数字の多いスロットは、セーブ済みかもしれないとして押さない
    s, st, run = _session(launch=0)
    texts = {_label(i): f"{i + 1}. Empty" for i in range(9)}
    texts[_label(6)] = "7. 2026-11-06 10:46:59"
    texts[_label(4)] = "5. IF:OS：FI 90-81-9808 chapter"
    texts[_label(3)] = "4. Emptyl"  # 空の語の読み違い。数字が少ないので空とみなしてよい
    _show(st, "SaveLoadUI", LOAD, texts)
    w = _weights(s, st, 0.0)
    assert f"click {_label(4)}" not in w
    assert w[f"click {_label(3)}"] > 0 and w[f"click {_label(5)}"] > 0
    # 続きから遊ぶときも、どれより新しいか分からないので押さない
    s, st, run = _session(launch=1)
    _show(st, "SaveLoadUI", LOAD, _page({_label(1): "2. 2026-11-06 10:00:00", _label(2): "3. 80:00:11 90-11-9202"}))
    labels = {op.label for op in s._apply_resume(normal_candidates(st, s.run.guard, s.cfg["weights"], False), 0.0)}
    assert f"click {_label(2)}" not in labels and f"click {_label(1)}" in labels


def test_slot_not_reread_after_page_change_keeps_no_old_text():
    # ページを替えた直後にスロットの一部しか読めず、読めなかったスロットに前のページの文字（「Empty」）が残った。
    # 空とみなして押し、セーブの入ったスロットをロードして何章も前に戻った。読めなかったスロットの古い文字は捨てる
    s, st, run = _session(launch=0)
    _show(st, "SaveLoadUI", LOAD, {_label(i): f"No.{i + 10:03d} Empty" for i in range(9)}
          | {_label(8): "No.018 2026-11-06 10:46:59"})
    # 前のページへ戻った。スロット 0〜5 は読めたが、6・7 は読めなかった（どちらもセーブが入っている）
    texts = {_label(i): f"No.{i + 1:03d} 2026-11-05 1{i}:00:00" for i in range(6)}
    st.set_read_text(s._refresh_stale_rows(texts, []))
    w = _weights(s, st, 0.0)
    assert f"click {_label(6)}" not in w and f"click {_label(7)}" not in w
    assert _label(6) not in run.read_done  # 次に読み直す
    # 揺れただけ（数字が同じで、文字の半分以上は同じ）なら、ほかのスロットの文字は残す
    s, st, run = _session(launch=0)
    _show(st, "SaveLoadUI", LOAD, {_label(i): f"No.{i + 10:03d} Empty" for i in range(9)}
          | {_label(8): "No.018 2026-11-06 10:46:59"})
    texts = {_label(0): "No.010 Emptyl"}
    st.set_read_text(s._refresh_stale_rows(texts, []))
    assert _weights(s, st, 0.0)[f"click {_label(6)}"] > 0


def test_newest_slot_compares_time_only_when_some_date_is_unreadable():
    # 「8.2026 1F06 14:51:52」（日付が崩れた）より「9. 2026-1-06 12:58:58」を選び、前の章に戻った
    texts = {"a": "6. 2026-0-06 12:58:22", "b": "8.2026 1F06 14:51:52", "c": "9. 2026-1-06 12:58:58", "d": "7. Empty"}
    assert newest_slots(texts, time.mktime((2026, 11, 6, 15, 0, 0, 0, 0, -1))) == {"b"}
    assert newest_slots({"a": "1. 2026-11-05 23:00:00", "b": "2. 2026-11-06 01:00:00"}) == {"b"}
    assert newest_slots({"d": "7. Empty"}) == set()


def test_impossible_time_is_not_a_save_stamp():
    # 数字だけの日時の行を上下逆さまに「80:00:11 90-11-9202」と読んだ。時刻を 24 時間で一周させて比べると「08:00:11」になり、
    # 前日のセーブより新しいとして選ぶことがある。時刻としてありえないものは日時としない
    assert stamp_key("3. 80:00:11 90-11-9202") is None
    assert stamp_key("3. 12:67:00") is None
    assert stamp_key("3. 80:00 12:30:00") == (0, 0, 0, 12, 30, 0)  # ありえる時刻が後ろにあれば、そちらを使う
    now = time.mktime((2026, 11, 6, 9, 0, 0, 0, 0, -1))
    assert newest_slots({"a": "2. 2026-11-05 10:00:00", "b": "3. 80:00:11 90-11-9202"}, now) == {"a"}


def test_stamp_later_than_now_is_not_the_newest_save():
    # 「02:18:17」の区切りを読み違えた「02-18:17」から時刻を「18:17」と取り、今より 15 時間あとのセーブとして選んで、
    # 10 分前のセーブを置いて 4 章前のセーブをロードした。セーブは今より新しくならない
    now = time.mktime((2026, 12, 19, 3, 23, 11, 0, 0, -1))
    texts = {"a": "No.002 2026-12-19 03:12:30 本文", "b": "No.007 2026-12-19 02-18:17 本文",
             "c": "No.004 2026-12-19 00:50:42 本文"}
    assert newest_slots(texts, now) == {"a"}
    # 少しあと（slack のうち）なら、時計のずれとしてセーブとみなす
    assert newest_slots({"a": "No.002 2026-12-19 03:12:30", "d": "No.009 2026-12-19 03:23:40"}, now, 60) == {"d"}


SAVE_FACTOR = FUZZ_DEFAULTS["save_first_factor"]
RCLICK = [{"name": n, "rect": [0.4, 0.3 + 0.06 * i, 0.5, 0.35 + 0.06 * i]}
          for i, n in enumerate(["ToSave", "ToLoad", "ToTitle", "ToExit", "CloseButton"])]
RCLICK_TEXT = {"QuickMenuUI/ToSave": "Save", "QuickMenuUI/ToLoad": "Load", "QuickMenuUI/ToTitle": "Title",
               "QuickMenuUI/ToExit": "Exit", "QuickMenuUI/CloseButton": "back"}


def _save_weights(s, st):
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    return {op.label: op.weight for op in s._apply_save_first(s._apply_resume(cands, 0.0))}


def test_saves_before_trying_exit_button():
    # 22 分セーブしないまま終了ボタンを試し、起動し直したらロードするセーブがなく、はじめから遊び直した
    s, st, run = _session(launch=0)
    now = 1000.0
    assert not s._saved_for_exit(now) and run.save_first_until == now + FUZZ_DEFAULTS["save_first_sec"]
    # 右クリックメニュー: 「Save」を先に押す
    _show(st, "QuickMenuUI", RCLICK, RCLICK_TEXT)
    w = _save_weights(s, st)
    assert w["click QuickMenuUI/ToSave"] == CLICK * SAVE_FACTOR
    assert w["click QuickMenuUI/ToLoad"] == CLICK
    # セーブ画面: セーブのタブと空きのスロットを先に押す。セーブ済みのスロットは押さない（上書きしない）
    buttons = SLOTS[:3] + [{"name": "SaveToggle", "rect": [0.2, 0.2, 0.3, 0.25]},
                           {"name": "ReturnButton", "rect": [0.45, 0.85, 0.55, 0.9]}]
    texts = {_label(0): "1. Empty", _label(1): "2. 2026-11-06 16:01:40", _label(2): "3.Empty",
             "SaveLoadUI/SaveToggle": "SAVE", "SaveLoadUI/ReturnButton": "RETURN"}
    _show(st, "SaveLoadUI", buttons, texts)
    w = _save_weights(s, st)
    assert w["click SaveLoadUI/SaveToggle"] == CLICK * SAVE_FACTOR
    assert w[f"click {_label(0)}"] == CLICK * SAVE_FACTOR and w[f"click {_label(2)}"] == CLICK * SAVE_FACTOR
    assert f"click {_label(1)}" not in w and w["click SaveLoadUI/ReturnButton"] == CLICK
    # セーブしたら終了を試す
    s.on_event(Event("game", "save", {"slot": "GameSave001", "phase": "start"}, 0))
    assert run.save_first_until is None and any("終了ボタンを試す前にセーブした（GameSave001" in n for n in run.notes)
    assert s._saved_for_exit(time.monotonic())


def test_save_first_opens_the_menu_where_the_save_button_was_seen():
    """セーブするボタンが見えていなければ、前にそのボタンを見た画面の開き方（右クリックなど）を先に押す。一覧の台帳を
    埋める操作はしない（180 秒の大半を本文の履歴の一覧を動かすのに使い、セーブできなかった）。"""
    s, st, run = _session(launch=0)
    # 右クリックで開いたメニューにセーブするボタンがあった（セーブしようとしていなくても覚える）
    run.opened_via["QuickMenuUI"] = "right_click"
    _show(st, "QuickMenuUI", RCLICK, RCLICK_TEXT)
    _save_weights(s, st)
    assert run.save_routes == {"QuickMenuUI": ["right_click"]}
    # 本文を読んでいるとき: セーブしようとしていなければ、右クリックはそのまま
    _feed(st, "menu_close", name="QuickMenuUI")
    plain = _save_weights(s, st)
    assert not s._saved_for_exit(1000.0)
    w = _save_weights(s, st)
    assert w["right_click"] == plain["right_click"] * SAVE_FACTOR and w["advance"] == plain["advance"]
    # 一覧の操作は外す。ほかの操作が残らなければ外さない
    cands = [Op("drag", arg="down", by="list"), Op("right_click"), Op("key", arg="esc")]
    out = s._apply_save_first(cands)
    assert [op.label for op in out] == ["right_click", "key esc"] and out[0].by == "save_first"
    only = [Op("drag", arg="down", by="list")]
    assert s._apply_save_first(only) == only


def test_save_first_gives_up_and_skips_inside_flow_saves():
    s, st, run = _session(launch=0)
    # ゲームが流れの中で自分でするセーブ（思い出を読む前の EpisodeReturn など）は数えない
    run.flow.active = object()
    s.on_event(Event("game", "save", {"slot": "EpisodeReturn", "phase": "start"}, 0))
    assert run.saved_t is None
    assert not s._saved_for_exit(0.0) and run.save_first_until is None  # 流れの途中は待つ
    run.flow.active = None
    assert not s._saved_for_exit(0.0)
    assert s._saved_for_exit(run.save_first_until + 1)  # セーブできないまま時間がたったら、終了を試す
    assert any("セーブできなかった" in n for n in run.notes)


def test_save_the_game_loads_by_itself_is_not_counted_before_exit(tmp_path):
    """セーブの画面で選ばずにゲームがロードしたセーブ（寄り道から本編に戻るためのものなど）は、セーブの画面に残らないので、
    終了を試す前のセーブに数えない。ランをまたいで覚える（数えて終了を試し、起動し直したら自分の
    セーブが見つからなかった）。"""
    from yomawari.fuzz.experience import Experience
    path = tmp_path / "game.json"
    s, st, run = _session(launch=0)
    run.experience = Experience(path)
    # 本文送りのあと、ゲームが自分でロードした
    s._save_screen_at = None
    s.on_event(Event("game", "load", {"slot": "ReturnPoint", "phase": "start"}, 0))
    assert run.experience.internal_saves == {"ReturnPoint"}
    assert any("`ReturnPoint`" in n and "数えない" in n for n in run.notes)
    # そのセーブは数えない。セーブの画面のスロットへのセーブは数える
    assert not s._saved_for_exit(1000.0)
    s.on_event(Event("game", "save", {"slot": "ReturnPoint", "phase": "start"}, 0))
    assert run.saved_t is None and run.save_first_until is not None
    s.on_event(Event("game", "save", {"slot": "GameSave007", "phase": "start"}, 0))
    assert run.saved_t is not None and run.save_first_until is None
    run.experience.save()
    assert Experience(path).internal_saves == {"ReturnPoint"}


def test_load_chosen_on_the_save_screen_is_not_internal():
    """セーブ済みのスロットが並んだ画面の上の操作や、続きから遊ぶボタンのあとのロードは、人が選んだもの（覚えない）。
    スロットを押した操作のほか、画面の上の本文送り・キーでロードが始まっても同じ。"""
    s, st, run = _session(launch=0)
    texts = {_label(i): (f"{i + 1}. 2026-11-06 10:0{i}:00" if i < 2 else f"{i + 1}. Empty") for i in range(9)}
    _show(st, "SaveLoadUI", LOAD, texts)
    for op in (Op("click", target=st.find("SaveLoadUI/SaveLoadSlot (Clone)", 1)), Op("advance"), Op("key", arg="enter")):
        assert s._on_save_screen(op)
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    assert s._on_save_screen(Op("click", target=st.find("TitleUI/ContinueButton", 0)))
    assert not s._on_save_screen(Op("click", target=st.find("TitleUI/SettingsButton", 0)))
    s._save_screen_at = time.monotonic()
    s.on_event(Event("game", "load", {"slot": "GameSave002", "phase": "start"}, 0))
    # 暗転などで、押してからロードが始まるまで時間がかかっても、直前の操作がセーブの画面の上なら覚えない
    s._save_screen_at, s._save_screen_last = time.monotonic() - 60, True
    s.on_event(Event("game", "load", {"slot": "GameSave001", "phase": "start"}, 0))
    assert run.experience.internal_saves == set()


def test_unread_save_screen_load_is_not_internal_and_screen_saves_undo_it(tmp_path):
    # 区間の間に、開いたばかりのセーブの画面で Enter を連打してロードした。スロットの文字をまだ読んでいなかったので、
    # ゲームが自分でロードしたセーブとして覚え、区間のあとに戻らず 63 分進めなかった。覚えたセーブはランをまたいで残った
    from yomawari.fuzz.experience import Experience
    path = tmp_path / "game.json"
    s, st, run = _session(launch=0)
    run.experience = Experience(path)
    _show(st, "SaveLoadUI", LOAD, _page({_label(1): "2. 2026-11-06 10:01:00"}))
    _weights(s, st, 0.0)  # セーブ済みのスロットの並びを見た
    _show(st, "SaveLoadUI", LOAD, {})  # 開き直したばかりで、まだ読んでいない
    assert s._on_save_screen(Op("key", arg="enter"))
    # 前のランで間違えて覚えたセーブは、セーブの画面からセーブ・ロードしたら取り消す
    run.experience.internal_saves |= {"GameSave057", "GameSave003", "ReturnPoint"}
    s._save_screen_at, s._save_screen_last = time.monotonic(), True
    s.on_event(Event("game", "save", {"slot": "GameSave057", "phase": "start"}, 0))
    s.on_event(Event("game", "load", {"slot": "GameSave003", "phase": "start"}, 0))
    assert run.experience.internal_saves == {"ReturnPoint"}
    assert any("`GameSave057`" in n and "取り消した" in n for n in run.notes)
    # このランでセーブの画面から扱ったスロットは、あとで画面の外からロードが始まっても覚えない
    s._save_screen_at, s._save_screen_last = None, False
    s.on_event(Event("game", "load", {"slot": "GameSave057", "phase": "start"}, 0))
    assert "GameSave057" not in run.experience.internal_saves
    run.experience.save()
    assert Experience(path).internal_saves == {"ReturnPoint"}
    run.experience.internal_saves.clear()
    run.experience.save()
    assert "internal_saves" not in path.read_text(encoding="utf-8")  # 空になったら消す


def test_save_first_does_not_count_time_inside_flow():
    # 流れの外にいた一瞬にセーブしようとし始め、そのあとずっと流れの途中だった。流れの操作が先に
    # 選ばれて一度もセーブしないまま時間切れになり、流れの途中で終了を試して、約 2 時間前のセーブに戻った
    s, st, run = _session(launch=0)
    limit = FUZZ_DEFAULTS["save_first_sec"]
    assert not s._saved_for_exit(0.0) and run.save_first_until == limit
    run.flow.active = object()
    assert not s._saved_for_exit(10.0)
    assert not s._saved_for_exit(limit + 100.0)  # 流れの途中は時間切れにしない
    run.flow.active = None
    assert not s._saved_for_exit(limit + 101.0)  # 流れの途中だった 0〜limit+100 秒は数えない
    assert not s._saved_for_exit(limit + 100.0 + limit - 1)
    assert s._saved_for_exit(limit + 100.0 + limit)  # 流れの外で limit 秒たったら、あきらめて終了を試す
    assert any("セーブできなかった" in n for n in run.notes)


def test_save_first_does_not_press_save_steps_inside_flow():
    # 流れの途中（一覧の画面）で、セーブを開く右クリックを優先して押し続けた。一覧の上では右クリックが
    # 反応せず、流れの途中は時間を数えないので、30 分に 329 回押した
    s, st, run = _session(launch=0)
    run.opened_via["QuickMenuUI"] = "right_click"
    _show(st, "QuickMenuUI", RCLICK, RCLICK_TEXT)
    _save_weights(s, st)
    _feed(st, "menu_close", name="QuickMenuUI")
    plain = _save_weights(s, st)
    assert not s._saved_for_exit(1000.0)
    run.flow.active = object()
    w = _save_weights(s, st)
    assert w["right_click"] == plain["right_click"]
    # セーブ画面が出ていても、流れの途中はセーブのボタンを優先しない
    _show(st, "QuickMenuUI", RCLICK, RCLICK_TEXT)
    w = _save_weights(s, st)
    assert w["click QuickMenuUI/ToSave"] == CLICK
    # 流れが終われば、またセーブしようとする
    run.flow.active = None
    w = _save_weights(s, st)
    assert w["click QuickMenuUI/ToSave"] == CLICK * SAVE_FACTOR


def test_save_first_does_not_push_the_right_click_under_another_screen():
    # セーブを開く右クリックは、本文を読んでいる画面から右クリックメニューを開いた操作。ほかの modal な画面（設定の画面など）が
    # 手前に出ているあいだは効かないので、優先しない（設定の画面が開いたまま、右クリックを 62 回押し続けた）
    s, st, run = _session(launch=0)
    run.opened_via["QuickMenuUI"] = "right_click"
    _show(st, "QuickMenuUI", RCLICK, RCLICK_TEXT)
    _save_weights(s, st)
    _feed(st, "menu_close", name="QuickMenuUI")
    assert not s._saved_for_exit(1000.0)
    _show(st, "SettingsUI", [{"name": "Option", "rect": [0.3, 0.3, 0.4, 0.35]},
                             {"name": "BackButton", "rect": [0.45, 0.85, 0.55, 0.9]}], {})
    plain = {op.label: op.weight for op in normal_candidates(st, s.run.guard, s.cfg["weights"], False)}
    w = _save_weights(s, st)
    assert w["right_click"] == plain["right_click"]
    # 設定の画面を閉じて本文に戻れば、また右クリックを優先する
    _feed(st, "menu_close", name="SettingsUI")
    plain = {op.label: op.weight for op in normal_candidates(st, s.run.guard, s.cfg["weights"], False)}
    assert _save_weights(s, st)["right_click"] == plain["right_click"] * SAVE_FACTOR


def test_exit_without_save_waits_for_flow_to_end():
    # セーブできないまま終了を試すことにしても、流れの途中では試さない。セーブしたら、流れの途中でも今までどおり試せる
    s, st, run = _session(launch=0)
    assert not s._saved_for_exit(0.0)
    assert s._saved_for_exit(run.save_first_until + 1)
    run.flow.active = object()
    assert not s._saved_for_exit(run.saved_t + 1)
    run.flow.active = None
    assert s._saved_for_exit(run.saved_t + 2)
    s.on_event(Event("game", "save", {"slot": "GameSave001", "phase": "start"}, 0))
    run.flow.active = object()
    assert s._saved_for_exit(time.monotonic())


def test_stamp_key_treats_impossible_date_as_unreadable():
    # 「8.2026-14-06 22:00:43」と読めた。月が 14 では、ほかのどれより新しくなってしまう
    assert stamp_key("8.2026-14-06 22:00:43") == (0, 0, 0, 22, 0, 43)


def test_relaunch_looks_for_own_save_on_other_pages(monkeypatch):
    # 22:44 に 16 番（2 ページ目）へセーブしたのに、起動し直したあと 1 ページ目の 22:00 のセーブを
    # ロードして 44 分前に戻った。自分が最後にセーブした時刻より古いセーブしか見えなければ、ページを送って探す
    saved_at = time.mktime((2026, 11, 6, 22, 44, 9, 0, 0, -1))
    # 日付の読めないスロットは時刻だけで今から何秒前かを比べるので、今をセーブの少しあとに決める（テストを 22:00〜22:44 ごろに
    # 走らせると、日付の読めない 22:00 のセーブが、22:44 のセーブより新しいと見なされて落ちた）
    monkeypatch.setattr(time, "time", lambda: saved_at + 60)
    s, st, run = _session(launch=1)
    run.saved_wall = saved_at
    page1 = {_label(i): f"{i + 1}. Empty" for i in range(9)}
    page1[_label(4)] = "5.2026-11-06 22:00:47"
    page1[_label(7)] = "8.2026-14-06 22:00:43"
    _show(st, "SaveLoadUI", LOAD, page1)
    w = _weights(s, st, 0.0)
    assert w["click SaveLoadUI/NextPageButton"] == CLICK * BOOST
    assert f"click {_label(4)}" not in w and f"click {_label(7)}" not in w  # 古いセーブは押さない
    assert any("22:44:09" in n and "ページを送って探した" in n for n in run.notes)
    # 2 ページ目に自分のセーブがある: それを先に押す
    page2 = {_label(i): f"{i + 10}. Empty" for i in range(9)}
    page2[_label(1)] = "11.2026-11-06 22:10:27"
    page2[_label(6)] = "16.2026-11-06 22:44:09"
    _show(st, "SaveLoadUI", LOAD, page2)
    w = _weights(s, st, 0.0)
    assert w[f"click {_label(6)}"] == CLICK * BOOST and f"click {_label(1)}" not in w
    assert w["click SaveLoadUI/NextPageButton"] == CLICK
    # ページを送り尽くしても見つからなければ、探すあいだに見たいちばん新しいもの（2 ページ目の 22:44:09）をロードしに行く
    _show(st, "SaveLoadUI", LOAD, page1)
    run.resume_pages = FUZZ_DEFAULTS["resume_page_limit"]
    w = _weights(s, st, 0.0)
    assert w == {"click SaveLoadUI/NextPageButton": CLICK * BOOST}
    # それも見えないまま、もう resume_page_limit 回送ったら、見えているいちばん新しいものでよい
    run.resume_pages = 2 * FUZZ_DEFAULTS["resume_page_limit"]
    w = _weights(s, st, 0.0)
    assert w[f"click {_label(4)}"] == CLICK * BOOST
    # このランでセーブしていなければ、今までどおり見えているいちばん新しいもの
    s, st, run = _session(launch=1)
    _show(st, "SaveLoadUI", LOAD, page1)
    assert _weights(s, st, 0.0)[f"click {_label(4)}"] == CLICK * BOOST


MIDNIGHT_PAGE1 = {"a": "1.202611F091 23:29:00", "b": "6. 2026-11-10 00:49:24", "c": "31.2026-1510 01:00:48"}


def test_newest_slot_across_midnight_with_unreadable_date():
    # 日付が崩れた前日 23:29 のセーブを、時刻の大小で当日 00:49・01:00 のセーブより新しいとして
    # 3 回ロードし、本編のかなり前に戻った。今から何秒前かで比べる
    now = time.mktime((2026, 11, 10, 1, 1, 16, 0, 0, -1))
    assert newest_slots(MIDNIGHT_PAGE1, now) == {"c"}
    assert newest_slots({"a": MIDNIGHT_PAGE1["a"], "b": MIDNIGHT_PAGE1["b"]}, now) == {"b"}


def test_older_than_across_midnight_with_unreadable_date():
    saved = time.mktime((2026, 11, 10, 1, 1, 7, 0, 0, -1))
    assert older_than((0, 0, 0, 23, 29, 0), saved, 60.0)  # 前日 23:29 は 1 時間 32 分前
    assert not older_than((0, 0, 0, 1, 0, 48), saved, 60.0)  # 19 秒前（slack のうち）
    assert not older_than((0, 0, 0, 1, 1, 30), saved, 60.0)  # 少しあと
    assert older_than((0, 0, 0, 0, 49, 24), saved, 60.0)


def test_relaunch_after_midnight_looks_for_own_save(monkeypatch):
    # 01:01:07 に 4 ページ目へセーブして起動し直した。1 ページ目には前日 23:29（日付が崩れた）と当日 00:49 のセーブしか
    # 見えない: どちらも押さず、ページを送って探す
    monkeypatch.setattr(time, "time", lambda: time.mktime((2026, 11, 10, 1, 1, 18, 0, 0, -1)))
    s, st, run = _session(launch=1)
    run.saved_wall = time.mktime((2026, 11, 10, 1, 1, 7, 0, 0, -1))
    _show(st, "SaveLoadUI", LOAD, _page({_label(0): MIDNIGHT_PAGE1["a"], _label(5): MIDNIGHT_PAGE1["b"]}))
    w = _weights(s, st, 0.0)
    assert w["click SaveLoadUI/NextPageButton"] == CLICK * BOOST
    assert f"click {_label(0)}" not in w and f"click {_label(5)}" not in w
    # 探し尽くしたら、見えているうちで新しい当日 00:49 を選ぶ（前日 23:29 ではない）
    run.resume_pages = FUZZ_DEFAULTS["resume_page_limit"]
    w = _weights(s, st, 0.0)
    assert w[f"click {_label(5)}"] == CLICK * BOOST and f"click {_label(0)}" not in w


def test_relaunch_forgets_last_choice_on_title():
    # 前の起動のタイトルで「続きから」を押したので、次の起動では「直前と同じ操作」として
    # 「続きから」が候補から外れ、「はじめから」を押した。起動し直したら直前の操作を忘れる
    s, st, run = _session(launch=1)
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    cands = s._apply_resume(normal_candidates(st, run.guard, s.cfg["weights"], False), 0.0)
    cont = next(op for op in cands if op.label == "click TitleUI/ContinueButton")
    # 同じ起動の中では、今までどおり直前と同じ操作を続けて選ばない
    run.decider._last["title"] = cont.label
    assert run.decider.choose("title", cands).label != cont.label
    run.decider._last["title"] = cont.label
    FuzzSession(run, st, s.pointer, lambda _: None, 2, lambda _: None)
    assert not run.decider._last
    # 忘れたあとは「続きから」が候補に残り、resume_factor の重みでほぼ選ばれる
    picks = [run.decider.choose("title", cands).label for _ in range(1)]
    assert picks == [cont.label]


def _page(saved):
    texts = {_label(i): f"{i + 1}. Empty" for i in range(9)}
    texts.update(saved)
    return texts


def test_resume_never_presses_an_older_save_even_with_list_weight():
    # 一覧の探索の重みが付いていても、いちばん新しいセーブ以外は候補に残さない
    s, st, run = _session(launch=1)
    _show(st, "SaveLoadUI", LOAD, _page({_label(1): "2. 2026-11-06 10:00:00", _label(2): "3. 2026-11-06 11:00:00"}))
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    cands = [op.scaled("list", 20.0) if op.target is not None and op.target.label == _label(1) else op for op in cands]
    labels = {op.label for op in s._apply_resume(cands, 0.0)}
    assert f"click {_label(1)}" not in labels and f"click {_label(2)}" in labels


def test_resume_pages_instead_of_filling_list_ledger():
    # 起動し直したあと、見えているセーブは自分の最後のセーブより古く、ページを送ると決めたのに、
    # 一覧の探索（台帳を埋める）が空のスロットを目標にして 97% で選ばれ、ページを一度も送らないまま「はじめから」を押した
    s, st, run = _session(launch=1)
    run.saved_wall = time.mktime((2026, 11, 10, 12, 27, 17, 0, 0, -1))
    _show(st, "SaveLoadUI", LOAD, _page({_label(4): "2026-115101 10:14:39"}))
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    empty = next(op for op in cands if op.target is not None and op.target.label == _label(1))
    cands.append(dataclasses.replace(empty, by="list", group="list", goal=_label(1)).scaled("list", 20.0))
    cands.append(Op("drag", arg="down", weight=CLICK, by="blind", group="search"))
    out = s._apply_resume(cands, 0.0)
    assert not [op for op in out if op.by in ("list", "blind")]
    assert {op.label: op.weight for op in out} == {"click SaveLoadUI/NextPageButton": CLICK * BOOST}
    # ページを送らないとき（見えているセーブが新しい）は、一覧の探索をそのまま残す
    s, st, run = _session(launch=1)
    _show(st, "SaveLoadUI", LOAD, _page({_label(4): "5. 2026-11-10 10:14:39"}))
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    cands.append(Op("drag", arg="down", weight=CLICK, by="list", group="list", goal=_label(8)))
    assert [op for op in s._apply_resume(cands, 0.0) if op.by == "list"]


PAGED = LOAD + [{"name": f"Page{i:02d}", "rect": [0.2 + 0.05 * i, 0.9, 0.24 + 0.05 * i, 0.95]} for i in range(1, 6)]


def test_resume_search_only_turns_pages_in_order():
    # 自分のセーブを探すあいだ、ページ番号のボタンで飛んだり画面を出たりして、自分のセーブのある
    # 2 ページ目だけ一度も開かないまま時間切れになり、はじめから遊び直した。探すあいだは、ページを送るボタンだけを押す
    s, st, run = _session(launch=1)
    run.saved_wall = time.mktime((2026, 11, 6, 22, 44, 9, 0, 0, -1))
    _show(st, "SaveLoadUI", PAGED, _page({_label(4): "5. 2026-11-06 22:00:47"}))
    cands = normal_candidates(st, s.run.guard, s.cfg["weights"], False)
    cands.append(Op("key", arg="esc", weight=CLICK))
    assert [op.label for op in s._apply_resume(cands, 0.0)] == ["click SaveLoadUI/NextPageButton"]
    # 自分のセーブが見えたら、それを押す（ほかの候補も戻る）
    _show(st, "SaveLoadUI", PAGED, _page({_label(6): "16. 2026-11-06 22:44:09"}))
    w = _weights(s, st, 0.0)
    assert w[f"click {_label(6)}"] == CLICK * BOOST and "click SaveLoadUI/Page02" in w
    # ページを送り尽くして、見えているいちばん新しいものでよいとしたら、ほかの候補も戻る
    _show(st, "SaveLoadUI", PAGED, _page({_label(4): "5. 2026-11-06 22:00:47"}))
    run.resume_pages = FUZZ_DEFAULTS["resume_page_limit"]
    _weights(s, st, 0.0)  # 見たうちでいちばん新しい 22:44:09 のページへ送りに行く
    run.resume_pages = 2 * FUZZ_DEFAULTS["resume_page_limit"]
    w = _weights(s, st, 0.0)
    assert w[f"click {_label(4)}"] == CLICK * BOOST and "click SaveLoadUI/Page02" in w


def test_page_press_forgets_slot_texts_until_reread():
    # ページのボタンを押して 0.3 秒で反応ありとしたとき、スロットの絵はまだ前のページのままで、読み直さなかった。
    # 前のページの「Empty」が残ったスロットを空とみなして押し、2 時間前のセーブをロードして 103 分進めなかった
    import asyncio

    from .test_looks import CFG, _Mouse
    s, st, run = _session(launch=0)
    run.cfg.update({**CFG, "read_text": False})
    windows = FakeWindows(WindowInfo(1, ScreenRect(0, 0, 1000, 500), True), front=1)
    s.pointer = Pointer(windows, _Mouse(), 1, st, activate_wait=0)
    s.pointer.driver.click = lambda *a, **k: None
    st.feed(Event("game", "resolution", {"w": 2000, "h": 1000}, 0))
    _show(st, "SaveLoadUI", PAGED, _page({_label(4): "5. 2026-11-06 22:00:47"}))
    _weights(s, st, 0.0)  # セーブ済みのスロットを見た（スロットの並びと分かる）
    empty = {_label(i): f"No.{i + 73:03d} Empty" for i in range(9)}
    _show(st, "SaveLoadUI", PAGED, empty)
    assert f"click {_label(0)}" in _weights(s, st, 0.0)  # 空のスロットは押せる
    page1 = next(t for t in st.targets() if t.name == "Page01")
    asyncio.run(s._normal(Op("click", page1), "modal:SaveLoadUI", False))
    # 前のページの文字は捨て、読み直すまで押さない
    assert not any(st.read_text.get(_label(i)) for i in range(9))
    w = _weights(s, st, 0.0)
    assert not any(f"click {_label(i)}" in w for i in range(9))
    assert run.slot_reread_at["SaveLoadUI"] > time.monotonic()
    # 読み直すまでは、ほかのボタンも押さずに待つ
    st.feed(Event("game", "boot", {"version": "t"}, 0))
    assert s._ready()
    s._sig, s._sig_t = st.signature(), 0.0
    taken = []

    async def look():
        taken.append(1)

    s._look = look
    asyncio.run(s._step())
    assert not taken
    # 待ったあとは、画面を撮って読み直す
    run.slot_reread_at["SaveLoadUI"] = time.monotonic() - 1
    asyncio.run(s._step())
    assert taken


ELEVEN = SLOTS + [{"name": f"Page{i:02d}", "rect": [0.1 + 0.06 * i, 0.9, 0.14 + 0.06 * i, 0.95]} for i in range(1, 12)]
ELEVEN_TEXT = {f"SaveLoadUI/Page{i:02d}": f"{i:02d}" for i in range(1, 12)}


def test_resume_search_goes_back_to_first_page_after_last_page():
    # セーブの画面が 6 ページ目で開き、11 ページ目まで送ると、ページを送るボタンが消えた。そこでページ番号の 3 ページ目へ
    # 飛んでから送り、区間の前のセーブのある 2 ページ目を見ないまま回数の上限になって、17 分前のセーブをロードした。
    # 最後のページでは 1 ページ目に戻る
    s, st, run = _session(launch=1)
    run.saved_wall = time.mktime((2026, 11, 6, 22, 44, 9, 0, 0, -1))
    nxt = {"name": "Next", "rect": [0.8, 0.5, 0.85, 0.55]}
    prev = {"name": "Previous", "rect": [0.15, 0.5, 0.2, 0.55]}
    page6 = {**ELEVEN_TEXT, **_page({_label(4): "50. 2026-11-06 22:00:47"})}
    _show(st, "SaveLoadUI", ELEVEN + [prev, nxt], page6)
    assert _weights(s, st, 0.0) == {"click SaveLoadUI/Next": CLICK * BOOST}  # 送るボタンがあれば、今までどおり送る
    last = {**ELEVEN_TEXT, **{_label(i): f"No.{i + 91:03d} Empty" for i in range(9)}}
    _show(st, "SaveLoadUI", ELEVEN + [prev], last)
    assert _weights(s, st, 0.0) == {"click SaveLoadUI/Page01": CLICK * BOOST}
    # 1 ページ目からは、また送るボタンで順にめくる
    page1 = {**ELEVEN_TEXT, **_page({_label(2): "3. 2026-11-06 21:00:00"})}
    _show(st, "SaveLoadUI", ELEVEN + [nxt], page1)
    assert _weights(s, st, 0.0) == {"click SaveLoadUI/Next": CLICK * BOOST}


def test_first_page_button_is_not_a_slot():
    # 空のスロットの文字が「No.01 Empty」や「1」と読めても、1 ページ目に戻るボタンではない
    s, st, run = _session(launch=1)
    run.saved_wall = time.mktime((2026, 11, 6, 22, 44, 9, 0, 0, -1))
    last = {**ELEVEN_TEXT, **{_label(i): f"No.{i + 91:03d} Empty" for i in range(9)},
            _label(0): "No.01 Empty", _label(1): "1"}
    _show(st, "SaveLoadUI", ELEVEN, last)
    run.resume_best = (_label(4), "5. 2026-11-06 22:00:47")  # 前のページで見たセーブがある
    assert _weights(s, st, 0.0) == {"click SaveLoadUI/Page01": CLICK * BOOST}
    # 文字を読む前でも、名前で分かる
    hints = load_save_hints(RULES)
    _show(st, "SaveLoadUI", ELEVEN, {})
    assert [t.label for t in st.targets() if hints.first_page(t)] == ["SaveLoadUI/Page01"]


def test_next_page_without_response_counts_toward_page_limit():
    # 最後のページで送れないボタンを、時間切れまで押し続けない
    import asyncio

    from .test_looks import CFG, _Mouse
    s, st, run = _session(launch=1)
    run.cfg.update({**CFG, "read_text": False})
    windows = FakeWindows(WindowInfo(1, ScreenRect(0, 0, 1000, 500), True), front=1)
    s.pointer = Pointer(windows, _Mouse(), 1, st, activate_wait=0)
    s.pointer.driver.click = lambda *a, **k: None
    st.feed(Event("game", "resolution", {"w": 2000, "h": 1000}, 1))
    _show(st, "SaveLoadUI", LOAD, _page({}))
    nxt = next(t for t in st.targets() if t.name == "NextPageButton")
    asyncio.run(s._normal(Op("click", nxt), "modal:SaveLoadUI", False))
    assert run.resume_pages == 1


def test_resume_timeout_loads_newest_save_seen_instead_of_new_game():
    # 自分のセーブを探して 180 秒たち、時間切れのあとはセーブ済みのスロットを押さないので
    # 「はじめから」を押し、自動セーブを上書きして、以降の起動はどれも前半から読み直した。
    # 探すあいだに見たいちばん新しいセーブをロードしに行く
    s, st, run = _session(launch=1)
    run.saved_wall = time.mktime((2026, 11, 6, 22, 44, 9, 0, 0, -1))
    page1 = _page({_label(4): "5. 2026-11-06 22:00:47", _label(2): "3. 2026-11-06 21:00:00"})
    page3 = {_label(i): f"{i + 19}. Empty" for i in range(9)}
    page3[_label(1)] = "20. 2026-11-06 22:10:27"
    _show(st, "SaveLoadUI", LOAD, page1)
    _weights(s, st, 0.0)
    _show(st, "SaveLoadUI", LOAD, page3)
    assert _weights(s, st, 0.0) == {"click SaveLoadUI/NextPageButton": CLICK * BOOST}  # まだ自分のセーブを探す
    assert run.resume_best == (_label(1), page3[_label(1)])
    # 時間切れ: はじめからではなく、見たうちでいちばん新しい 22:10:27 をロードしに行く。時間を延ばす
    end = run.resume_until
    _show(st, "SaveLoadUI", LOAD, page1)
    w = _weights(s, st, end + 1)
    assert run.resume_until == pytest.approx(end + 1 + FUZZ_DEFAULTS["resume_sec"])
    assert any("自分のセーブが見つからなかった" in n and "22:10:27" in n for n in run.notes)
    assert w == {"click SaveLoadUI/NextPageButton": CLICK * BOOST}  # 見えていないので、そのページまで送る
    _show(st, "SaveLoadUI", LOAD, page3)
    w = _weights(s, st, end + 2)
    assert w[f"click {_label(1)}"] == CLICK * BOOST
    # タイトルに戻っても、「はじめから」は押さない
    _show(st, "TitleUI", TITLE, TITLE_TEXT)
    assert _weights(s, st, end + 3)["click TitleUI/NewGameButton"] == pytest.approx(CLICK * LOW)
    # 延ばした時間でもロードできなければ、今までどおり終える
    _weights(s, st, run.resume_until + 1)
    assert run.resume_until is None
    assert any("ロードも本文の始まりもなかった" in n for n in run.notes)


def test_resume_timeout_without_any_save_seen_ends_as_before():
    s, st, run = _session(launch=1)
    _show(st, "SaveLoadUI", LOAD, _page({}))
    _weights(s, st, 0.0)
    _weights(s, st, run.resume_until + 1)
    assert run.resume_until is None and run.resume_best is None


def test_settings_tour_waits_while_resuming():
    # 起動し直した直後、ロードする前に、設定を変えに行ってタイトルから設定の画面を開いた
    s, st, run = _session(launch=1)
    assert s._tour_paused()
    s.on_event(Event("game", "load", {"slot": "GameSave016", "phase": "start"}, 1))
    assert run.resume_until is None and not s._tour_paused()


def test_resume_accepts_visible_save_when_there_is_no_next_page():
    # 探すページがなければ、見えているいちばん新しいセーブでよい（はじめから遊び直すより近い）
    s, st, run = _session(launch=1)
    run.saved_wall = time.mktime((2026, 11, 6, 22, 44, 9, 0, 0, -1))
    no_next = [b for b in LOAD if b["name"] != "NextPageButton"]
    _show(st, "SaveLoadUI", no_next, _page({_label(4): "5. 2026-11-06 22:00:47"}))
    assert _weights(s, st, 0.0)[f"click {_label(4)}"] == CLICK * BOOST


STUCK_PAGE = {_label(4): "5. 2026-11-11 22:00:00", _label(8): "9. 2026-11-11 23:32:38"}


def _resume_load(s, run, label, launch):
    """続きから遊ぶあいだに label のスロットを押して、ロードが始まった。"""
    run.last_press = (label, time.monotonic())
    s.on_event(Event("game", "load", {"slot": "GameSave", "phase": "start"}, launch))


def test_relaunch_skips_save_that_stalled_after_loading():
    # 止まった状態でセーブしたスロットを、起動し直すたびにいちばん新しいセーブとしてロードし、
    # 本文が出ないまま S-02 で再起動するのを 14 回くり返して、再起動の上限で打ち切った
    s, st, run = _session(launch=1)
    _show(st, "SaveLoadUI", LOAD, _page(STUCK_PAGE))
    assert _weights(s, st, 0.0)[f"click {_label(8)}"] == CLICK * BOOST
    _resume_load(s, run, _label(8), 1)
    assert run.resume_load == (_label(8), STUCK_PAGE[_label(8)])
    restarted = []
    assert s.recover("S-02", lambda: restarted.append(1))
    s._recovery["on_fail"]()  # 抜け出せずに再起動する
    assert restarted == [1] and run.bad_saves == {_label(8): STUCK_PAGE[_label(8)]}
    assert any("このセーブを選ばない" in n for n in run.notes)
    # 次の起動では、そのセーブを選ばず、次に新しいセーブを選ぶ
    s = FuzzSession(run, st, s.pointer, lambda _: None, 2, lambda _: None)
    w = _weights(s, st, 0.0)
    assert f"click {_label(8)}" not in w and w[f"click {_label(4)}"] == CLICK * BOOST
    # 同じスロットにセーブし直されたら（文字が変わったら）、また選べる
    _show(st, "SaveLoadUI", LOAD, _page({**STUCK_PAGE, _label(8): "9. 2026-11-11 23:50:00"}))
    assert _weights(s, st, 0.0)[f"click {_label(8)}"] == CLICK * BOOST


def test_save_with_lines_after_loading_is_not_blamed():
    # ロードしたあと本文が出たなら、そのあとで止まっても、セーブのせいではない
    s, st, run = _session(launch=1)
    s.cfg["recover_ops"] = 0
    _show(st, "SaveLoadUI", LOAD, _page(STUCK_PAGE))
    _weights(s, st, 0.0)
    _resume_load(s, run, _label(8), 1)
    s.on_event(Event("game", "line", {"line_id": "x:1.0", "text": "a"}, 1))
    assert not s.recover("S-02", lambda: None)
    assert run.bad_saves == {}


def test_blamed_own_save_does_not_send_resume_to_other_pages():
    # 止まったセーブが、このランで最後にセーブしたものなら、それより新しい自分のセーブを探してページを送らない
    s, st, run = _session(launch=1)
    s.cfg["recover_ops"] = 0
    run.saved_wall = time.mktime((2026, 11, 11, 23, 32, 38, 0, 0, -1))
    _show(st, "SaveLoadUI", LOAD, _page(STUCK_PAGE))
    _weights(s, st, 0.0)
    _resume_load(s, run, _label(8), 1)
    assert not s.recover("S-02", lambda: None)
    assert run.saved_wall is None
    s = FuzzSession(run, st, s.pointer, lambda _: None, 2, lambda _: None)
    w = _weights(s, st, 0.0)
    assert w[f"click {_label(4)}"] == CLICK * BOOST and w["click SaveLoadUI/NextPageButton"] == CLICK


def test_unread_slots_are_not_pressed_after_saved_ones_were_seen():
    # 実機: ページを送った直後、文字を読む前のスロットを押して、古いセーブをロードした
    s, st, run = _session(launch=0)
    _show(st, "SaveLoadUI", LOAD, _page({_label(6): "7. 2026-11-06 10:46:59"}))
    _weights(s, st, 0.0)
    _show(st, "SaveLoadUI", LOAD, {})  # 次のページ。文字はまだ読めていない
    w = _weights(s, st, 0.0)
    assert not [k for k in w if "SaveLoadSlot" in k]
    assert w["click SaveLoadUI/NextPageButton"] > 0
    # 読めたら、空のスロットは押せる
    _show(st, "SaveLoadUI", LOAD, _page({}))
    assert _weights(s, st, 0.0)[f"click {_label(5)}"] > 0


def test_unread_slots_are_pressable_before_any_saved_slot_was_seen():
    s, st, run = _session(launch=0)
    _show(st, "SaveLoadUI", LOAD, {})
    assert _weights(s, st, 0.0)[f"click {_label(5)}"] > 0


def test_enter_is_not_used_while_saved_slots_are_visible():
    # 実機: セーブ画面でフォーカスのあるスロットを Enter で押し、古いセーブをロードした
    s, st, run = _session(launch=0)
    _show(st, "SaveLoadUI", LOAD, _page({_label(6): "7. 2026-11-06 10:46:59"}))
    assert "key enter" not in _weights(s, st, 0.0)
    _show(st, "SaveLoadUI", LOAD, _page({}))
    assert "key enter" in _weights(s, st, 0.0)  # 空のスロットだけなら使う


def test_button_that_starts_a_side_story_is_put_off_while_progressing():
    """押したら、ゲームが本編に戻るためのセーブ（自分でロードするもの）を作り始めたボタンは、寄り道の話（思い出など）に
    入るボタン。読み終えると、ゲームはその話を選んだ一覧に戻すので、「本編を進める」あいだは後回しにする
    （一覧から読んだことのある話を続けて読み、本編に戻らなかった）。"""
    from yomawari.fuzz.experience import Press
    s, st, run = _session(launch=0)
    run.experience.internal_saves.add("ReturnPoint")
    run.intent = "progress"
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=[
        {"name": "StartButton", "rect": [0.1, 0.1, 0.3, 0.2], "type": "button"},
        {"name": "CloseButton", "rect": [0.7, 0.1, 0.9, 0.2], "type": "button"}])
    start = Op("click", target=st.find("EpisodeUI/StartButton", 0))
    close = Op("click", target=st.find("EpisodeUI/CloseButton", 0))
    assert start.label == "click EpisodeUI/StartButton"
    assert s._apply_side([start, close]) == [start, close]  # まだ覚えていない
    key = state_key(st)
    run.presses.append(Press(key, start.label, time.monotonic()))
    s._save_screen_at = None
    s.on_event(Event("game", "save", {"slot": "ReturnPoint", "phase": "start"}, 0))
    assert run.side_entries == {(key, start.label)}
    assert any("`EpisodeUI/StartButton`" in n and "寄り道の話に入るボタン" in n for n in run.notes)
    out = s._apply_side([start, close])
    assert out[0].weight == pytest.approx(start.weight * float(run.cfg["progress_detour_factor"]))
    assert out[0].why[-1][0] == "side" and out[1] == close
    # 「画面を見て回る」あいだと、ゲームの流れのあいだは減らさない
    run.intent = "explore"
    assert s._apply_side([start]) == [start]
    run.intent, run.flow.active = "progress", object()
    assert s._apply_side([start]) == [start]
    run.flow.active = None
    # ほかのセーブ（セーブの画面のスロット）を作ったボタンは覚えない
    run.presses.append(Press(key, "click EpisodeUI/CloseButton", time.monotonic()))
    s.on_event(Event("game", "save", {"slot": "GameSave007", "phase": "start"}, 0))
    assert run.side_entries == {(key, start.label)}
    # Enter で話に入ったら、その画面の Enter だけを後回しにする（本文を読んでいるときの Enter は本文送り）
    enter = Op("key", arg="enter")
    run.presses.append(Press(key, enter.label, time.monotonic()))
    s.on_event(Event("game", "save", {"slot": "ReturnPoint", "phase": "start"}, 0))
    assert s._apply_side([enter])[0].weight < enter.weight
    _feed(st, "menu", name="EpisodeUI", modal=False, buttons=[])
    _feed(st, "line", line_id="story/s1:1", text="本文")
    assert state_key(st) != key and s._apply_side([enter]) == [enter]


def test_leaving_is_preferred_in_a_list_reopened_after_a_side_story():
    """寄り道の話（思い出など）から戻って、ゲームがハーネスの開いた一覧を開き直したら、「本編を進める」あいだは画面を
    抜ける操作（Esc・右クリック）を優先する（一覧の中の画面を開いては閉じ、読んだことのある話を読み直して、19 分本編に
    戻らなかった）。"""
    s, st, run = _session(launch=0)
    run.intent = "progress"

    def game(kind, **d):
        ev = Event("game", kind, d, 0)
        st.feed(ev)
        s.on_event(ev)

    buttons = [{"name": "Item", "rect": [0.1, 0.1, 0.3, 0.2], "type": "button"}]
    esc, rclick = Op("key", arg="esc", group="leave"), Op("right_click", group="leave")
    game("menu", name="AlbumUI", modal=True, buttons=buttons)
    run.opened_by["AlbumUI"] = "MenuUI/ToAlbum"
    item = Op("click", target=st.find("AlbumUI/Item", 0), group="button")
    # ハーネスが開いただけの一覧では、抜ける操作を変えない
    assert s._apply_side([esc, rclick, item]) == [esc, rclick, item]
    game("save", slot="EpisodeReturn", phase="start")
    game("menu_close", name="AlbumUI")
    s._sync_lists()
    game("load", slot="EpisodeReturn", phase="start")
    game("menu", name="AlbumUI", modal=True, buttons=buttons)
    assert run.restored_idle == {"AlbumUI"}
    f = float(run.cfg["progress_leave_factor"])
    out = s._apply_side([esc, rclick, item])
    assert out[0].weight == pytest.approx(esc.weight * f) and out[0].why[-1] == ("leave", f)
    assert out[1].weight == pytest.approx(rclick.weight * f) and out[2] == item
    # 一覧の中で開いた画面（要約など）が手前にあっても、一覧が出ているあいだは同じ
    game("menu", name="SummaryUI", modal=True, buttons=buttons)
    assert s._apply_side([esc])[0].weight == pytest.approx(esc.weight * f)
    # 「画面を見て回る」あいだは変えない
    run.intent = "explore"
    assert s._apply_side([esc]) == [esc]
    run.intent = "progress"
    # 一覧を閉じたら戻す
    game("menu_close", name="SummaryUI")
    game("menu_close", name="AlbumUI")
    s._sync_lists()
    assert s._apply_side([esc]) == [esc]
