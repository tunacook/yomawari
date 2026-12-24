"""ゲームの流れ（fuzz/flow.py、プロファイルの [[flow]]）。"""

import asyncio
import random
import time
import tomllib

import pytest

from yomawari.config import FUZZ_DEFAULTS, ConfigError
from yomawari.events import Event
from yomawari.fuzz.decider import RandomDecider
from yomawari.fuzz.flow import FlowTracker, parse_flows
from yomawari.fuzz.guard import Guard
from yomawari.fuzz.loop import FuzzRun, FuzzSession
from yomawari.fuzz.ops import Op, normal_candidates
from yomawari.input.pointer import Pointer
from yomawari.profile import build_spec
from yomawari.sensors.window import ScreenRect, WindowInfo
from yomawari.state import GameState

from .test_looks import _Mouse
from .test_window import FakeWindows

# Rachel の「質問に答える」（ゲームが開いた思い出の一覧で思い出を選ぶ → 読む → 言葉を選んで答える）
PROFILE = """
[[flow]]
name = "質問に答える"
start = { screen = "AlbumUI", by = "game" }
avoid = ["AlbumUI/SelectButton", "EpisodeUI/CloseEpisodeButton", "EpisodePlaying/OpenDialog"]
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*", note = "開示済みの思い出を選ぶ" },
  { screen = "EpisodeUI", press = "ReadEpisodeButton", note = "思い出を読む" },
  { scene = "episodes/*", advance = true, note = "最後まで読む" },
  { screen = "EpisodeUI", press = "ShowWordsButton", note = "言葉を選ぶ" },
  { screen = "WordListUI", press = "WordSlot*", note = "言葉を選ぶ" },
  { screen = "AnswerDialogUI", press = "AnswerButton", note = "この言葉で答える" },
]

[[flow]]
name = "選択肢で答える"
start = { choices = true }
steps = [{ choose = ["*はい*"], note = "はいと答える" }]
"""

SUMMARY = [
    {"name": "ReadEpisodeButton", "rect": [0.42, 0.76, 0.61, 0.84]},
    {"name": "ShowWordsButton", "rect": [0.64, 0.76, 0.82, 0.83]},
    {"name": "CloseEpisodeButton", "rect": [0.18, 0.77, 0.24, 0.82]},
]
LIST = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(3)]
LIST += [{"name": "SelectButton", "rect": [0.08, 0.89, 0.32, 0.94]}]


def _flows():
    return parse_flows(tomllib.loads(PROFILE)["flow"])


def _session(cfg=None):
    st = GameState()
    cfg = {**FUZZ_DEFAULTS, "hover_wait_sec": 0, **(cfg or {})}
    run = FuzzRun(mode="random", decider=RandomDecider(random.Random(1), 0.2), guard=Guard({}),
                  rng=random.Random(1), cfg=cfg, response_timeout=0.1, flow=FlowTracker(_flows()))
    windows = FakeWindows(WindowInfo(1, ScreenRect(0, 0, 1000, 500), True), front=1)
    events = []
    s = FuzzSession(run, st, Pointer(windows, None, 1, st, activate_wait=0), events.append, 0, lambda _: None)
    return s, st, run, events


def _feed(st, kind, **d):
    st.feed(Event("game", kind, d, 0))


def _weights(s, st, now=0.0):
    cands = normal_candidates(st, Guard({}), s.cfg["weights"], False)
    return {op.label: op.weight for op in s._apply_flow(cands, now)}


def test_parse_profile_and_errors():
    flows = _flows()
    assert [f.name for f in flows] == ["質問に答える", "選択肢で答える"]
    assert flows[0].steps[2].advance and flows[0].steps[2].when.scene == "episodes/*"
    assert flows[1].steps[0].when.choices and flows[1].steps[0].choose == ("*はい*",)
    spec = build_spec(tomllib.loads(PROFILE), {})
    assert len(spec.flows) == 2
    with pytest.raises(ConfigError, match="知らない項目"):
        parse_flows([{"name": "x", "start": {"screen": "A"}, "steps": [{"screen": "A", "click": "B"}]}])
    with pytest.raises(ConfigError, match="screen・scene・choices のどれか"):
        parse_flows([{"name": "x", "start": {}, "steps": [{"screen": "A"}]}])
    with pytest.raises(ConfigError, match="steps がありません"):
        parse_flows([{"name": "x", "start": {"screen": "A"}}])


def test_parse_answers():
    # 質問ごとの正解（DESIGN.md §9「答えの選び方」）。選ぶ手順（思い出・言葉）ごとに、画面に見える文字で書く
    raw = tomllib.loads(PROFILE)["flow"]
    raw[0]["answers"] = [{"at": "main/chapter1_04:44.0", "pick": ["No.030*", "屋上"], "note": "屋上の思い出"}]
    flows = parse_flows(raw)
    (ans,) = flows[0].answers
    assert ans.at == ("main/chapter1_04:44.0",) and ans.pick == ("No.030*", "屋上") and ans.note == "屋上の思い出"
    assert flows[1].answers == ()
    # 外れへの返事のあとに出し直す質問のように、同じ質問の行がいくつもあるときは配列で書ける
    raw[0]["answers"] = [{"at": ["main/chapter1_06:27.0", "main/chapter1_06:47.0"], "pick": ["No.030*", "玄関"]}]
    (ans,) = parse_flows(raw)[0].answers
    assert ans.at == ("main/chapter1_06:27.0", "main/chapter1_06:47.0")
    # 何も選ばずに一覧を閉じるのが正解の質問は、pick の代わりに押すボタンを press に書く
    raw[0]["answers"] = [{"at": "main/chapter4_04:303.0", "press": "AlbumUI/SelectButton"}]
    (ans,) = parse_flows(raw)[0].answers
    assert ans.press == "AlbumUI/SelectButton" and ans.pick == ()
    # 番号だけ・題名だけが読めることがあるので、1つの手順に書き方をいくつも書ける
    raw[0]["answers"] = [{"at": "main/chapter1_04:44.0", "pick": [["No.030*", "屋上の昼"], "屋上"]}]
    (ans,) = parse_flows(raw)[0].answers
    assert ans.pick == (("No.030*", "屋上の昼"), "屋上")
    raw[0]["answers"] = [{"at": "main/chapter1_04:44.0", "pick": [[], "屋上"]}]
    with pytest.raises(ConfigError, match="pick"):
        parse_flows(raw)

    def bad(answers):
        f = {"name": "x", "start": {"choices": True}, "steps": [{"choose": True}], "answers": answers}
        parse_flows([f])
    with pytest.raises(ConfigError, match="知らない項目"):
        bad([{"at": "a:1", "pick": ["x"], "line": "a:1"}])
    with pytest.raises(ConfigError, match="at に質問"):
        bad([{"pick": ["x"]}])
    with pytest.raises(ConfigError, match="at に質問"):
        bad([{"at": [], "pick": ["x"]}])
    with pytest.raises(ConfigError, match="at に質問"):
        bad([{"at": ["a:1", ""], "pick": ["x"]}])
    # at_text は at の行の本文。at が配列なら同じ数の配列で書く
    raw[0]["answers"] = [{"at": ["a:1", "a:5"], "at_text": ["どこ？", "違う場所"], "pick": ["x"]}]
    assert parse_flows(raw)[0].answers[0].at_text == ("どこ？", "違う場所")
    raw[0]["answers"] = [{"at": "a:1", "at_text": "どこ？", "press": "UI/Close"}]
    assert parse_flows(raw)[0].answers[0].at_text == ("どこ？",)
    with pytest.raises(ConfigError, match="at_text"):
        bad([{"at": ["a:1", "a:5"], "at_text": "どこ？", "pick": ["x"]}])
    with pytest.raises(ConfigError, match="at_text"):
        bad([{"at": "a:1", "at_text": "", "pick": ["x"]}])
    with pytest.raises(ConfigError, match="pick に"):
        bad([{"at": "a:1", "pick": []}])
    with pytest.raises(ConfigError, match="どちらか一方"):
        bad([{"at": "a:1"}])
    with pytest.raises(ConfigError, match="どちらか一方"):
        bad([{"at": "a:1", "pick": ["x"], "press": "L/Close"}])
    with pytest.raises(ConfigError, match="press に"):
        bad([{"at": "a:1", "press": ""}])
    with pytest.raises(ConfigError, match="選ぶ手順は 1 個"):
        bad([{"at": "a:1", "pick": ["x", "y"]}])


def test_follows_question_flow_and_avoids_leaving():
    s, st, run, events = _session()
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]
    # ハーネスがボタンで開いた一覧（寄り道）では始めない
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    run.opened_by["AlbumUI"] = "QuickMenuUI/ToAlbum"
    assert _weights(s, st)["click AlbumUI/SelectButton"] == click and run.flow.active is None
    # ゲームが開いた一覧（質問）: 思い出を選ぶのを優先し、「思い出を選ばない」は後回し
    del run.opened_by["AlbumUI"]
    w = _weights(s, st)
    assert run.flow.active.name == "質問に答える" and run.flow.index == 0
    # 選ぶ手順は、候補の順番の先頭（目標）だけを優先し、ほかの候補はふだんの重み
    slots = {k_: v for k_, v in w.items() if "AlbumSlot" in k_}
    goal = next(k_ for k_, v in slots.items() if v == click * k)
    assert sorted(slots.values()) == [click, click, click * k]
    assert w["click AlbumUI/SelectButton"] == pytest.approx(click * low)
    # 押しても反応しなかったスロット（ロック中）は、手順のボタンでも優先しない（目標は次の候補へ移る）
    run.silent.add(goal.removeprefix("click "))
    w = _weights(s, st)
    assert w[goal] == click and sum(1 for k_, v in w.items() if "AlbumSlot" in k_ and v == click * k) == 1
    # 要約が出た（読む前）: 「この思い出を読む」
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    w = _weights(s, st)
    assert run.flow.index == 1
    assert w["click EpisodeUI/ReadEpisodeButton"] == click * k
    assert w["click EpisodeUI/ShowWordsButton"] == click
    assert w["click EpisodeUI/CloseEpisodeButton"] == pytest.approx(click * low)
    # 思い出を読んでいる: 本文送りを優先し、「本編へ戻る」は後回し
    _feed(st, "menu_close", name="EpisodeUI")
    _feed(st, "menu_close", name="AlbumUI")
    _feed(st, "scene", name="episodes/episode_11")
    _feed(st, "menu", name="EpisodePlaying", modal=False,
          buttons=[{"name": "OpenDialog", "rect": [0, 0.0, 0.23, 0.08]}])
    _feed(st, "line", line_id="episodes/episode_11:1", text="a")
    w = _weights(s, st)
    assert run.flow.index == 2
    assert w["advance"] == FUZZ_DEFAULTS["weights"]["advance"] * k
    assert w["click EpisodePlaying/OpenDialog"] == pytest.approx(click * low)
    # 読み終えて要約に戻った: 同じ画面でも、手順の順番で「言葉を選ぶ」
    _feed(st, "menu_close", name="EpisodePlaying")
    _feed(st, "scene", name="main/chapter1_04")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    w = _weights(s, st)
    assert run.flow.index == 3
    assert w["click EpisodeUI/ShowWordsButton"] == click * k
    assert w["click EpisodeUI/ReadEpisodeButton"] == click
    # 言葉の一覧 → 確認ダイアログ → 答える
    _feed(st, "menu", name="WordListUI", modal=True, buttons=[
        {"name": "WordSlot(Clone)", "rect": [0.2, 0.2, 0.4, 0.3]},
        {"name": "ReturnButton", "rect": [0.07, 0.9, 0.13, 0.95]},
    ])
    assert _weights(s, st)["click WordListUI/WordSlot(Clone)"] == click * k
    _feed(st, "menu", name="AnswerDialogUI", modal=True, buttons=[
        {"name": "AnswerButton", "rect": [0.5, 0.6, 0.7, 0.7]},
        {"name": "AnswerCancelButton", "rect": [0.3, 0.6, 0.45, 0.7]},
    ])
    assert _weights(s, st)["click AnswerDialogUI/AnswerButton"] == click * k
    assert run.flow.index == 5
    run.flow.pressed("AnswerDialogUI/AnswerButton", "AnswerButton", True)
    assert run.flow.active is None
    assert [e.data["step"] for e in events if e.kind == "flow"] == [1, 2, 3, 4, 5, 6]
    summary = run.flow.summary()
    assert any("質問に答える」: 1 回始め、1 回最後まで進めた。いちばん先まで進んだのは手順 6/6" in n for n in summary)
    assert any("選択肢で答える」は一度も始まらなかった" in n for n in summary)


def test_choices_flow_and_breaking():
    s, st, run, _ = _session()
    _feed(st, "choices", items=[{"id": "a", "text": "はい", "rect": [0.4, 0.4, 0.6, 0.5]},
                                {"id": "b", "text": "いいえ", "rect": [0.4, 0.5, 0.6, 0.6]}])
    w = _weights(s, st)
    assert run.flow.active.name == "選択肢で答える"
    assert w["click choices/はい"] == FUZZ_DEFAULTS["weights"]["click"] * FUZZ_DEFAULTS["flow_factor"]
    assert w["click choices/いいえ"] == FUZZ_DEFAULTS["weights"]["click"]
    run.flow.pressed("choices/はい", "a", True, "はい")
    assert run.flow.active is None and run.flow.stats["選択肢で答える"].completed == 1
    # 流れのどの画面でもない状態が flow_idle_sec 続くと、途切れたとする
    _feed(st, "choices", items=[{"id": "c", "text": "いいえ", "rect": [0.4, 0.4, 0.6, 0.5]}])
    _weights(s, st, 0.0)
    _feed(st, "choices_done")
    _feed(st, "line", line_id="main/s1:1", text="a")
    _weights(s, st, 1.0)
    assert run.flow.active is not None
    _weights(s, st, 1.0 + FUZZ_DEFAULTS["flow_idle_sec"])
    assert run.flow.active is None
    assert any("途切れたところ" in n for n in run.flow.summary())


def test_flow_is_not_used_while_exploring_or_when_disabled():
    for cfg, intent in (({}, "explore"), ({"use_flow": False}, "progress")):
        s, st, run, _ = _session(cfg)
        run.intent = intent
        _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
        assert _weights(s, st)["click AlbumUI/SelectButton"] == FUZZ_DEFAULTS["weights"]["click"]
        assert run.flow.active is None


def test_flow_ending_with_reading_completes_when_leaving_it():
    flows = parse_flows(tomllib.loads("""
[[flow]]
name = "思い出を読む"
start = { screen = "AlbumUI", by = "harness" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*" },
  { scene = "episodes/*", advance = true },
]
""")["flow"])
    tracker = FlowTracker(flows)
    st = GameState()
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    tracker.update(st, {"AlbumUI": "QuickMenuUI/ToAlbum"}, 0, 10)
    _feed(st, "menu_close", name="AlbumUI")
    _feed(st, "scene", name="episodes/m1")
    _feed(st, "line", line_id="episodes/m1:1", text="a")
    assert tracker.update(st, {}, 1, 10).advance
    # 読み終えて本編に戻った
    _feed(st, "scene", name="main/s2")
    tracker.update(st, {}, 2, 10)
    assert tracker.active is None and tracker.stats["思い出を読む"].completed == 1


TRIAL = """
[[flow]]
name = "質問に答える"
start = { screen = "AlbumUI", by = "game" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*" },
  { screen = "EpisodeUI", press = "ReadEpisodeButton", once = true },
  { scene = "episodes/*", advance = true, once = true },
  { screen = "EpisodeUI", press = "ShowWordsButton" },
  { screen = "WordListUI", press = "WordSlot*" },
  { screen = "AnswerDialogUI", press = "Accept" },
]
"""
FRAGS = [{"name": "WordSlot(Clone)", "rect": [0.2 + 0.2 * i, 0.2, 0.35 + 0.2 * i, 0.3]} for i in range(2)]


def _only(st, name, buttons):
    for m in list(st.menus):
        _feed(st, "menu_close", name=m)
    _feed(st, "menu", name=name, modal=True, buttons=buttons)


def _press(s, st, run, label):
    w = _weights(s, st)
    name = label.split("/", 1)[1].split("#", 1)[0]
    run.flow.pressed(label, name, True)
    return w


def test_retrying_the_same_question_tries_other_answers():
    # 同じ質問に戻ってきたら、外れた組み合わせを避ける。同じ思い出のまだ試していない言葉を先に試し、
    # 言葉をすべて試した思い出は後回しにして、ほかの思い出へ。一度読んだ思い出は読み直さない
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(TRIAL)["flow"]))
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]
    slot = "AlbumUI/AlbumSlot (Clone)"
    frag = "WordListUI/WordSlot(Clone)"

    def ask():
        _feed(st, "scene", name="main/s6")
        _feed(st, "line", line_id="main/s6:70", text="ねぇ、どこだって？")
        _only(st, "AlbumUI", LIST)

    def answer(memory, fragment, read):
        _press(s, st, run, memory)
        _only(st, "EpisodeUI", SUMMARY)
        w = _weights(s, st)
        if read:
            assert w["click EpisodeUI/ReadEpisodeButton"] == click * k
            run.flow.pressed("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", True)
            for m in list(st.menus):
                _feed(st, "menu_close", name=m)
            _feed(st, "scene", name="episodes/m1")
            _feed(st, "line", line_id="episodes/m1:1", text="a")
            _weights(s, st)
            _feed(st, "scene", name="main/s6")
            _only(st, "EpisodeUI", SUMMARY)
            w = _weights(s, st)
        else:
            # 読んだ思い出は読み直さず、言葉を選ぶ
            assert w["click EpisodeUI/ReadEpisodeButton"] == pytest.approx(click * low)
        assert w["click EpisodeUI/ShowWordsButton"] == click * k
        run.flow.pressed("EpisodeUI/ShowWordsButton", "ShowWordsButton", True)
        _only(st, "WordListUI", FRAGS)
        w = _press(s, st, run, fragment)
        _only(st, "AnswerDialogUI", [{"name": "Accept", "rect": [0.5, 0.6, 0.7, 0.7]}])
        _press(s, st, run, "AnswerDialogUI/Accept")
        assert run.flow.active is None
        return w

    ask()
    w = _weights(s, st)
    # どれもまだ試していない: 目標（順番の先頭）の1つだけを優先する
    assert sorted(w[f"click {slot}{n}"] for n in ("", "#1", "#2")) == [click, click, click * k]
    answer(slot, frag, read=True)
    # 外れて同じ質問に戻った: 試しかけの思い出（slot）を先に、外れた言葉は後回し
    ask()
    w = _weights(s, st)
    assert w[f"click {slot}"] == click * k and w[f"click {slot}#1"] == click
    w = answer(slot, frag + "#1", read=False)
    assert w[f"click {frag}"] == pytest.approx(click * low) and w[f"click {frag}#1"] == click * k
    # 思い出 slot の言葉はすべて外れた: slot は後回しにして、ほかの思い出へ
    ask()
    w = _weights(s, st)
    assert w[f"click {slot}"] == pytest.approx(click * low)
    assert sorted(w[f"click {slot}{n}"] for n in ("#1", "#2")) == [click, click * k]
    assert run.flow.stats["質問に答える"].retried == 2
    assert any("もう一度始めた（前の組み合わせが外れだった）のは 2 回、試した組み合わせは 2 通り" in n
               for n in run.flow.summary())


def test_same_question_after_different_wrong_replies():
    # 外れへの返事の行が外れ方ごとに違い（318 行目と 323 行目）、同じ質問が別々に覚えられた。
    # また「言葉を選ぶ」を押したときと押さずに一覧が出たときで組み合わせが分かれ、同じ外れを何度も答えた
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(TRIAL)["flow"]))
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]
    slot = "AlbumUI/AlbumSlot (Clone)"
    frag = "WordListUI/WordSlot(Clone)"

    def ask(line_ids):
        _feed(st, "scene", name="main/s6")
        for n, line_id in enumerate(line_ids):
            _feed(st, "line", line_id=line_id, text=f"返事{n}")
        _only(st, "AlbumUI", LIST)

    def answer(fragment, show_list):
        _press(s, st, run, slot)
        _only(st, "EpisodeUI", SUMMARY)
        _weights(s, st)
        if show_list:
            run.flow.pressed("EpisodeUI/ShowWordsButton", "ShowWordsButton", True)
        _only(st, "WordListUI", FRAGS)
        w = _press(s, st, run, fragment)
        _only(st, "AnswerDialogUI", [{"name": "Accept", "rect": [0.5, 0.6, 0.7, 0.7]}])
        _press(s, st, run, "AnswerDialogUI/Accept")
        assert run.flow.active is None
        return w

    ask(["main/s6:70"])
    answer(frag, show_list=True)
    ask(["main/s6:75", "main/s6:76"])  # 外れ方 A への返事
    assert run.flow.ctx == ("質問に答える", "main/s6:70")
    w = answer(frag + "#1", show_list=False)
    assert w[f"click {frag}"] == pytest.approx(click * low) and w[f"click {frag}#1"] == click * k
    ask(["main/s6:80", "main/s6:81"])  # 外れ方 B への返事
    w = _weights(s, st)
    # 思い出 slot の言葉は（言葉を選ぶを押したかどうかによらず）すべて外れた
    assert w[f"click {slot}"] == pytest.approx(click * low)
    assert sorted(w[f"click {slot}{n}"] for n in ("#1", "#2")) == [click, click * k]
    assert run.flow.stats["質問に答える"].retried == 2
    # 答えてから本文が flow_retry_lines を超えて進んだら、別の質問
    run.flow.active = None
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        s.on_event(Event("game", "line", {"line_id": f"main/s6:{100 + n}", "text": "続き"}, 0.0, 0))
    _only(st, "AlbumUI", LIST)
    _weights(s, st)
    assert run.flow.ctx[1] != "main/s6:70"


def test_all_answers_tried_is_noted():
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads("""
[[flow]]
name = "選択肢で答える"
start = { choices = true }
steps = [{ choose = true }]
""")["flow"]))
    items = [{"id": "a", "text": "はい", "rect": [0.4, 0.4, 0.6, 0.5]}, {"id": "b", "text": "いいえ", "rect": [0.4, 0.5, 0.6, 0.6]}]
    for text in ("はい", "いいえ"):
        _feed(st, "line", line_id="main/s1:5", text="行く？")
        _feed(st, "choices", items=items)
        w = _weights(s, st)
        if text == "いいえ":
            assert w["click choices/はい"] == pytest.approx(FUZZ_DEFAULTS["weights"]["click"] * FUZZ_DEFAULTS["flow_avoid_factor"])
        run.flow.pressed(f"choices/{text}", "a", True, text)
        _feed(st, "choices_done")
    _feed(st, "line", line_id="main/s1:5", text="行く？")
    _feed(st, "choices", items=items)
    w = _weights(s, st)
    # どちらも外れた: どれも同じ扱いに戻して（目標の1つだけを優先し）、記録に書く
    click = FUZZ_DEFAULTS["weights"]["click"]
    assert sorted([w["click choices/はい"], w["click choices/いいえ"]]) == [click, click * FUZZ_DEFAULTS["flow_factor"]]
    assert any("2 通り）をすべて試しても先に進めなかった" in n for n in run.flow.summary())


def test_all_wrong_answers_are_rotated_not_repeated():
    # 2 つとも外れと覚えた選択肢で、先頭の「話す」を 16 回選んでバッドエンドを繰り返した。
    # 試せる組み合わせがないときは、このランで選んだ回数の少ないものから選び直す
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads("""
[[flow]]
name = "選択肢で答える"
start = { choices = true }
steps = [{ choose = true }]
""")["flow"]))
    q = ("選択肢で答える", "main/s1:5")
    run.flow.remember({(q, ("はい",)), (q, ("いいえ",))})
    items = [{"id": "a", "text": "はい", "rect": [0.4, 0.4, 0.6, 0.5]}, {"id": "b", "text": "いいえ", "rect": [0.4, 0.5, 0.6, 0.6]}]
    boost = FUZZ_DEFAULTS["weights"]["click"] * FUZZ_DEFAULTS["flow_factor"]
    picks = []
    for n in range(4):
        _feed(st, "line", line_id="main/s1:5", text="行く？")
        # 選択肢の id は出るたびに変わる
        items = [{**it, "id": f"{it['id']}{n}"} for it in items]
        _feed(st, "choices", items=items)
        w = _weights(s, st)
        text = next(t for t in ("はい", "いいえ") if w[f"click choices/{t}"] == pytest.approx(boost))
        picks.append(text)
        run.flow.pressed(f"choices/{text}", "a", True, text)
        _feed(st, "choices_done", id=items[0 if text == "はい" else 1]["id"])
    assert sorted(picks) == ["いいえ", "いいえ", "はい", "はい"]
    assert picks[0] != picks[1] and picks[2] != picks[3]


def test_screen_step_wins_over_lingering_scene_step():
    # run 0946: 思い出を読み終えて要約に戻っても、答えるまで scene が episodes/… のまま。「思い出を読む」手順（scene だけ）に
    # とどまらず、要約・言葉の一覧・確認ダイアログの手順に進み、答えたら最後まで進めたとする（試した組み合わせも覚える）
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(TRIAL)["flow"]))
    _feed(st, "scene", name="main/s4")
    _feed(st, "line", line_id="main/s4:44", text="どこ？")
    _only(st, "AlbumUI", LIST)
    _press(s, st, run, "AlbumUI/AlbumSlot (Clone)")
    _only(st, "EpisodeUI", SUMMARY)
    _press(s, st, run, "EpisodeUI/ReadEpisodeButton")
    for m in list(st.menus):
        _feed(st, "menu_close", name=m)
    _feed(st, "scene", name="episodes/m1")
    _feed(st, "line", line_id="episodes/m1:1", text="a")
    _weights(s, st)
    assert run.flow.index == 2
    _only(st, "EpisodeUI", SUMMARY)  # scene は episodes/m1 のまま
    w = _weights(s, st)
    assert run.flow.index == 3
    assert w["click EpisodeUI/ShowWordsButton"] == FUZZ_DEFAULTS["weights"]["click"] * FUZZ_DEFAULTS["flow_factor"]
    run.flow.pressed("EpisodeUI/ShowWordsButton", "ShowWordsButton", True)
    _only(st, "WordListUI", FRAGS)
    _press(s, st, run, "WordListUI/WordSlot(Clone)#1")
    _only(st, "AnswerDialogUI", [{"name": "Accept", "rect": [0.5, 0.6, 0.7, 0.7]}])
    _press(s, st, run, "AnswerDialogUI/Accept")
    assert run.flow.active is None and run.flow.stats["質問に答える"].completed == 1
    assert len(run.flow.leaves) == 1


def test_steps_can_name_buttons_by_visible_text():
    # 手順のボタンを、GameObject の名前ではなく、画面に見える文字（画面から読んだもの）で書く。空白は除いて比べる
    flows = parse_flows(tomllib.loads("""
[[flow]]
name = "読む"
start = { screen = "EpisodeUI" }
avoid_text = ["閉じる"]
steps = [
  { screen = "EpisodeUI", text = "*読む*" },
  { scene = "episodes/*", advance = true },
]
""")["flow"])
    s, st, run, _ = _session()
    run.flow = FlowTracker(flows)
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]
    _only(st, "EpisodeUI", SUMMARY)
    st.set_read_text({"EpisodeUI/ReadEpisodeButton": "この 思い出を 読む", "EpisodeUI/CloseEpisodeButton": "閉じる",
                      "EpisodeUI/ShowWordsButton": "言葉を選ぶ"})
    w = _weights(s, st)
    assert w["click EpisodeUI/ReadEpisodeButton"] == click * k
    assert w["click EpisodeUI/ShowWordsButton"] == click
    assert w["click EpisodeUI/CloseEpisodeButton"] == pytest.approx(click * low)
    # 文字がまだ読めていないボタンは、手順のボタンとみなさない
    st.read_text.clear()
    _only(st, "EpisodeUI", SUMMARY)
    assert _weights(s, st)["click EpisodeUI/ReadEpisodeButton"] == click
    with pytest.raises(ConfigError, match="知らない項目"):
        parse_flows([{"name": "x", "start": {"screen": "A"}, "steps": [{"screen": "A"}], "avoid_txt": ["a"]}])


ONCE_PROFILE = """
[[flow]]
name = "質問に言葉で答える"
start = { screen = "AlbumUI", by = "game" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*", note = "開示済みの思い出を選ぶ" },
  { screen = "EpisodeUI", press = "ReadEpisodeButton", once = true, note = "この思い出を読む" },
  { scene = "episodes/*", advance = true, once = true, note = "最後まで読む" },
  { screen = "EpisodeUI", press = "ShowWordsButton", note = "言葉を選ぶ" },
  { screen = "WordListUI", press = "WordSlot*", note = "開示済みの言葉を選ぶ" },
]
"""
FRAG = "WordListUI/WordSlot(Clone)"
SLOT = "AlbumUI/AlbumSlot (Clone)"


def _to_fragments(s, st, run, slots):
    """質問の一覧で 1 つめの思い出を選び、言葉の一覧まで進める（読むのは済ませたものとして飛ばす）。"""
    _feed(st, "line", line_id="main/chapter2_04:323.0", text="アカウント名を選ぼう。")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    _weights(s, st)
    run.flow.pressed(SLOT, "AlbumSlot (Clone)", True)
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    _weights(s, st)
    run.flow.pressed("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", True)
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    run.flow.index = 3
    _weights(s, st)
    run.flow.pressed("EpisodeUI/ShowWordsButton", "ShowWordsButton", True)
    _feed(st, "menu", name="WordListUI", modal=True, buttons=[
        *[{"name": "WordSlot(Clone)", "rect": [0.1 + 0.15 * i, 0.4, 0.2 + 0.15 * i, 0.5]} for i in range(slots)],
        {"name": "ReturnButton", "rect": [0.07, 0.9, 0.13, 0.95]},
    ])


def test_dim_options_are_tried_after_bright_ones():
    # 「No.012 雨の日の約束」の言葉の一覧で、下の3枚（答えの「sample0101」を含む）が暗く写り、
    # 押せないとみなして選ばずに、上の3枚を試し終えたら「すべて試した」としていた。暗いものも、明るいものの次に試す
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    _to_fragments(s, st, run, 4)
    labels = [FRAG, f"{FRAG}#1", f"{FRAG}#2", f"{FRAG}#3"]
    s._dim = {labels[2], labels[3]}
    w = _weights(s, st)
    assert run.flow.index == 4
    # 明るいものを先に（目標は明るい2枚のどちらか）
    assert sorted(w[f"click {x}"] for x in labels[:2]) == [click, click * k]
    assert [w[f"click {x}"] for x in labels[2:]] == [click, click]
    # 明るい2枚は外れだった: 暗いものの番（目標は暗い2枚のどちらか）
    ctx, path = run.flow.ctx, tuple(run.flow.path)
    run.flow.leaves |= {(ctx, (*path, labels[0])), (ctx, (*path, labels[1]))}
    w = _weights(s, st)
    assert sorted(w[f"click {x}"] for x in labels[2:]) == [click, click * k]
    assert not any("すべて試しても" in e for e in run.flow.events)
    # 押して反応がなかったもの（押して確かめた）は、暗いものの番になっても選ばない
    run.silent.add(labels[3])
    assert _weights(s, st)[f"click {labels[3]}"] == click
    run.flow.leaves.add((ctx, (*path, labels[2])))
    _weights(s, st)
    assert any("すべて試しても" in e for e in run.flow.events)


def test_empty_fragment_list_is_dead_end_and_reading_is_remembered():
    # 言葉が1つも開示されていない思い出（一覧には戻るボタンだけ）を、選ぶたびに
    # 読み直していた。選べるものがない一覧は行き止まりとし、手順の順番から外れて読んだときも読んだと覚える
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    _to_fragments(s, st, run, 0)
    _weights(s, st)
    assert (run.flow.ctx, (SLOT,)) in run.flow.leaves
    # 言葉の一覧から戻って、要約で「この思い出を読む」を押した（いまの手順は言葉を選ぶ）
    run.flow.done_once.clear()
    run.flow.pressed("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", True)
    assert run.flow.is_done(1)
    # 同じ質問で同じ思い出を選び直したときも、読んだ思い出は読み直さない（「この思い出を読む」は後回し）
    run.flow.path = [SLOT]
    run.flow.index = 1
    assert run.flow.is_done(1)


def test_read_text_is_forgotten_when_menu_closes():
    # 言葉のスロットの名前は並びの番号なので、別の思い出の一覧でも同じ名前になる。閉じたら読んだ文字を忘れる
    st = GameState()
    _feed(st, "menu", name="WordListUI", modal=True,
          buttons=[{"name": "WordSlot(Clone)", "rect": [0.1, 0.4, 0.2, 0.5]}])
    st.set_read_text({FRAG: "階段", "AlbumUI/X": "No.012"})
    _feed(st, "menu_close", name="WordListUI")
    assert st.read_text == {"AlbumUI/X": "No.012"} and st.closed == {"WordListUI"}
    _feed(st, "menu", name="WordListUI", modal=True,
          buttons=[{"name": "WordSlot(Clone)", "rect": [0.1, 0.4, 0.2, 0.5]}])
    assert st.find(FRAG).text is None


def test_dim_options_wait_while_bright_one_is_off_screen():
    # 質問の一覧で、開示済みの思い出（明るい）が画面の外にあり、見えているのはロック中（暗い）
    # ものだけだった。明るいものを試し終えたと誤って、ロック中の思い出を次々に押していた。画面の外の明るいものを先に探す
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    click = FUZZ_DEFAULTS["weights"]["click"]
    slots = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(3)]
    slots.append({"name": "AlbumSlot (Clone)", "rect": [0.1, 1.3, 0.25, 1.5], "hidden": True})
    _feed(st, "line", line_id="main/chapter1_04:44.0", text="あの時——")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
    s._dim = {SLOT, f"{SLOT}#1", f"{SLOT}#2"}
    w = _weights(s, st)
    assert run.flow.index == 0
    assert [w[f"click {x}"] for x in (SLOT, f"{SLOT}#1", f"{SLOT}#2")] == [click] * 3
    assert not any("すべて試しても" in e for e in run.flow.events)


def test_going_back_restarts_from_that_step():
    # まだ読んでいない思い出で「言葉を選ぶ」を押し、空の言葉の一覧から要約・思い出の一覧へ戻った。
    # 流れが「言葉を選ぶ」のまま戻れず、思い出の一覧で何も優先せず、思い出を読まなくなった
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    _feed(st, "line", line_id="main/chapter1_04:44.0", text="あの時——")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    _weights(s, st)
    run.flow.pressed(SLOT, "AlbumSlot (Clone)", True)
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    assert _weights(s, st)["click EpisodeUI/ReadEpisodeButton"] == click * k
    # 読まずに「言葉を選ぶ」を押した。言葉の一覧は空（読む前なので当たり前）で、行き止まりにはしない
    run.flow.pressed("EpisodeUI/ShowWordsButton", "ShowWordsButton", True)
    _feed(st, "menu", name="WordListUI", modal=True,
          buttons=[{"name": "ReturnButton", "rect": [0.07, 0.9, 0.13, 0.95]}])
    _weights(s, st)
    assert run.flow.index == 4 and not run.flow.leaves
    # 要約に戻った: まだ読んでいないので「この思い出を読む」からやり直す
    _feed(st, "menu_close", name="WordListUI")
    w = _weights(s, st)
    assert run.flow.index == 1 and run.flow.path == [SLOT]
    assert w["click EpisodeUI/ReadEpisodeButton"] == click * k
    # 要約を閉じて思い出の一覧に戻った: 思い出を選ぶところからやり直す
    _feed(st, "menu_close", name="EpisodeUI")
    w = _weights(s, st)
    assert run.flow.index == 0 and run.flow.path == []
    assert sorted(w[f"click {x}"] for x in (SLOT, f"{SLOT}#1", f"{SLOT}#2")) == [click, click, click * k]
    # 一覧のまま選び直したら、選んだものを置き換える
    run.flow.pressed(f"{SLOT}#1", "AlbumSlot (Clone)", True)
    run.flow.pressed(f"{SLOT}#2", "AlbumSlot (Clone)", True)
    assert run.flow.path == [f"{SLOT}#2"]
    # 読んだ思い出の要約に、言葉の一覧から戻ったときは「言葉を選ぶ」
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    _weights(s, st)
    run.flow.pressed("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", True)
    run.flow.index = 4
    _feed(st, "menu_close", name="EpisodeUI")
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    w = _weights(s, st)
    assert run.flow.index == 3
    assert w["click EpisodeUI/ShowWordsButton"] == click * k


def test_flow_fills_the_ledger_then_goes_to_an_off_screen_option():
    # 質問の一覧が最後のほうで開き、見えている思い出 2 つの言葉をすべて試しても、一覧を動かさずに
    # 同じ 2 つを 1 時間試し続けた。台帳（DESIGN.md §9「一覧の台帳と目標」）では、まず見えていない項目を見にいって
    # 台帳を埋め、候補の順番の先頭（目標）へまっすぐ向かう
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    k, low, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"], FUZZ_DEFAULTS["weights"]["click"]
    lf = FUZZ_DEFAULTS["list_factor"]

    def slots(top):
        # top: 上の 2 つ（#2・#3）が見えているか。見えていなければ、上の 2 つは画面の上、下の 2 つが見えている
        y = (0.3, 1.3) if top else (-0.7, 0.3)
        out = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, y[0] + (0 if top else 1.0),
                                                              0.25 + 0.2 * i, y[0] + 0.2 + (0 if top else 1.0)]}
               for i in range(2)]
        out += [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, y[0] if top else -0.7,
                                                               0.25 + 0.2 * i, (y[0] + 0.2) if top else -0.5]}
                for i in range(2)]
        for b in out:
            cy = (b["rect"][1] + b["rect"][3]) / 2
            if not 0 <= cy <= 1:
                b["hidden"] = True
        return out

    _feed(st, "line", line_id="main/chapter2_04:323.0", text="アカウント名を選ぼう。")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots(top=False))
    w = _weights(s, st)
    # 上の 2 つがまだ見えていない: 台帳を埋めるために上へ動かす（押す目標はまだ決めない）
    assert w["wheel_up 3"] == w["drag down"] == click * lf
    assert w[f"click {SLOT}"] == w[f"click {SLOT}#1"] == click
    assert any("台帳を埋め始めた" in n for n in run.notes)
    ctx = run.flow.ctx
    run.flow.leaves |= {(ctx, (SLOT,)), (ctx, (f"{SLOT}#1",))}
    # 上へ動かした: 上の 2 つが見えた（#3 は伏せ字）
    run.masked_chars = "?？"
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots(top=True))
    st.set_read_text({f"{SLOT}#3": "？？？"})
    w = _weights(s, st)
    assert run.ledger.items[f"{SLOT}#3"].status == "masked"
    assert w[f"click {SLOT}#2"] == click * k  # 目標: まだ試していない #2（伏せ字の #3 は選ばない）
    assert w[f"click {SLOT}#3"] == click
    # 下へ戻っても、目標の #2 へ向かう（上へ動かす）
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots(top=False))
    w = _weights(s, st)
    ops = {op.label: op for op in s._apply_flow(normal_candidates(st, Guard({}), s.cfg["weights"], False), 0.0)}
    assert ops["wheel_up 3"].goal == f"{SLOT}#2" and ops["wheel_up 3"].by == "flow"
    assert w["wheel_down 3"] < click * lf
    assert w[f"click {SLOT}"] == w[f"click {SLOT}#1"] == pytest.approx(click * low)
    assert not any("すべて試しても" in e for e in run.flow.events)
    # 画面の外のものも試し終えたら（残りは伏せ字の #3 だけ）、すべて試したと記録する
    run.flow.leaves.add((ctx, (f"{SLOT}#2",)))
    _weights(s, st)
    assert any("すべて試しても" in e for e in run.flow.events)


def test_flow_goal_keeps_one_direction_and_gives_up():
    # 縦にも横にも広い思い出の一覧で、まだ試していない思い出が上にも下にも右にもあり、
    # 上下左右へ動かす操作を混ぜて候補に入れた。逆の向きへ動かして打ち消し合い、行ったり来たりした。目標は 1 つだけにし、
    # その向きへだけ動かす。続けて近づかなければ、その目標はあきらめて次の目標にする
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    click, lf = FUZZ_DEFAULTS["weights"]["click"], FUZZ_DEFAULTS["list_factor"]
    give_up = FUZZ_DEFAULTS["list_move_give_up"]
    slots = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(2)]
    slots += [{"name": "AlbumSlot (Clone)", "rect": [0.1, -0.5, 0.25, -0.3], "hidden": True},  # 上（遠い）
              {"name": "AlbumSlot (Clone)", "rect": [0.1, 1.1, 0.25, 1.3], "hidden": True},  # 下（近い）
              {"name": "AlbumSlot (Clone)", "rect": [1.25, 0.3, 1.4, 0.5], "hidden": True}]  # 右（中くらい）
    _feed(st, "line", line_id="main/chapter2_04:323.0", text="アカウント名を選ぼう。")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
    _weights(s, st)
    for item in run.ledger.items.values():
        item.shown = True  # 台帳は埋め終えた（前に見た）
    ctx = run.flow.ctx
    run.flow.leaves |= {(ctx, (SLOT,)), (ctx, (f"{SLOT}#1",))}

    def boosted():
        # 目標へ向かう操作（goal の付いた、動かす操作）
        ops = s._apply_flow(normal_candidates(st, Guard({}), s.cfg["weights"], False), 0.0)
        return {op.label for op in ops if op.goal is not None and op.target is None and not op.label.startswith("key")}

    assert boosted() == {"wheel_down 3", "drag up"}  # いちばん近い下の #3 だけ
    w = _weights(s, st)
    assert w["drag up"] == click * lf
    goal = run.ledger.goals["AlbumUI/AlbumSlot (Clone)"]
    assert goal.label == f"{SLOT}#3"
    # 下へ動かしても目標が近づかない（端で跳ね返るだけ）: give_up 回までは下のまま、そのあとは次に近い右
    # （近づかなかった手段のホイールは後回しにし、ドラッグを続ける）
    for n in range(give_up):
        now = boosted()
        assert now == {"wheel_down 3", "drag up"}, n
        s._moving = ("AlbumUI/AlbumSlot (Clone)", f"{SLOT}#3", "drag up", goal.dist)
    assert boosted() == {"drag left"}
    assert f"{SLOT}#3" in run.ledger.unreachable
    assert any("近づかなかった" in n for n in run.notes)
    # 一覧を閉じたら、届かなかった目標も忘れる
    _feed(st, "menu_close", name="AlbumUI")
    s._sync_lists()
    assert not run.ledger.unreachable and not run.ledger.goals


def test_flow_goal_remembers_quiet_look_offscreen():
    # 押しても反応しなかった思い出と同じ見た目のもの（quiet）は、見えているあいだしか分からない。
    # 目標が見えて quiet になると、画面の外の quiet でないものに目標が移り、そこへ動かすと前の目標は画面の外へ出て
    # quiet でなくなる。上下の 2 つを目標にし直し続け、100 分スクロールだけを続けた。最後に見えていたときの判定を使う
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    group = "AlbumUI/AlbumSlot (Clone)"
    view, view2 = [0.1, 0.3, 0.25, 0.5], [0.3, 0.3, 0.45, 0.5]
    above, below, right = [0.1, -0.5, 0.25, -0.3], [0.1, 1.1, 0.25, 1.3], [1.25, 0.3, 1.4, 0.5]

    def menu(rects: list[list[float]]) -> None:
        _feed(st, "menu", name="AlbumUI", modal=True, buttons=[
            {"name": "AlbumSlot (Clone)", "rect": r, **({} if r in (view, view2) else {"hidden": True})}
            for r in rects])

    def goal(visible: str, quiet: set[str]) -> str:
        s._values = {group: {visible: (0.1, 0.2)}}
        s._quiet = lambda: set(quiet)
        s._apply_flow(normal_candidates(st, Guard({}), s.cfg["weights"], False), 0.0)
        return run.ledger.goals[group].label

    _feed(st, "line", line_id="main/chapter2_04:323.0", text="アカウント名を選ぼう。")
    menu([view, view2, above, below, right])
    _weights(s, st)
    for item in run.ledger.items.values():
        item.shown = True
    ctx = run.flow.ctx
    run.flow.leaves |= {(ctx, (SLOT,)), (ctx, (f"{SLOT}#1",))}
    assert goal(SLOT, set()) == f"{SLOT}#3"  # いちばん近い下
    # 下へ動かして #3 が見えた: 反応しなかったものと同じ見た目（quiet）なので、ほかの目標にする
    menu([above, above, above, view, right])
    first = goal(f"{SLOT}#3", {f"{SLOT}#3"})
    assert first != f"{SLOT}#3"
    # その目標へ動かして見えた: それも quiet。#3 は画面の外へ出たが、最後に見たとき quiet だったので戻らず、
    # まだ見ていない残りの 1 つへ向かう
    rects = [above, above, above, below, right]
    rects[int(first.rsplit("#", 1)[1])] = view
    menu(rects)
    rest = ({f"{SLOT}#2", f"{SLOT}#4"} - {first}).pop()
    assert goal(first, {first}) == rest
    # 残りも見えて quiet: どれも quiet なので、いまの目標を変えない（見えなくなったものへ戻らない）
    rects = [above, above, above, below, right]
    rects[int(rest.rsplit("#", 1)[1])] = view
    menu(rects)
    assert goal(rest, {rest}) == rest
    # 一覧を閉じたら、覚えた見た目も忘れる
    _feed(st, "menu_close", name="AlbumUI")
    s._sync_lists()
    assert not run.quiet_seen


def test_wrong_answers_are_remembered_across_runs(tmp_path):
    # 外れと分かった組み合わせ（同じ質問にまた戻ってきた、その前の答え）を runs/_experience に覚え、次のランで避ける。
    # 最後の答え（そのあと同じ質問に戻らなかった）は正解かもしれないので覚えない
    from yomawari.fuzz.experience import Experience

    slot = "AlbumUI/AlbumSlot (Clone)"
    frag = "WordListUI/WordSlot(Clone)"
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]
    path = tmp_path / "game.json"

    def new_run():
        s, st, run, _ = _session()
        run.flow = FlowTracker(parse_flows(tomllib.loads(TRIAL)["flow"]))
        exp = Experience(path)
        run.flow.remember(exp.flow_wrong)
        return s, st, run, exp

    def ask(s, st):
        _feed(st, "scene", name="main/s6")
        _feed(st, "line", line_id="main/s6:70", text="ねぇ、どこだって？")
        _only(st, "AlbumUI", LIST)

    def answer(s, st, run, fragment):
        _press(s, st, run, slot)
        _only(st, "EpisodeUI", SUMMARY)
        _weights(s, st)
        run.flow.pressed("EpisodeUI/ShowWordsButton", "ShowWordsButton", True)
        _only(st, "WordListUI", FRAGS)
        w = _press(s, st, run, fragment)
        _only(st, "AnswerDialogUI", [{"name": "Accept", "rect": [0.5, 0.6, 0.7, 0.7]}])
        _press(s, st, run, "AnswerDialogUI/Accept")
        return w

    s, st, run, exp = new_run()
    ask(s, st)
    answer(s, st, run, frag)
    ask(s, st)  # 同じ質問に戻った: 前の答えは外れ
    answer(s, st, run, frag + "#1")  # これが正解だった（このあと同じ質問に戻らない）
    exp.save()
    assert exp.flow_wrong == {(("質問に答える", "main/s6:70"), (slot, frag))}

    s, st, run, exp = new_run()
    ask(s, st)
    w = answer(s, st, run, frag + "#1")
    assert w[f"click {frag}"] == pytest.approx(click * low) and w[f"click {frag}#1"] == click * k
    assert any("前のランまでに外れと分かっていた組み合わせ 1 通りを避けた" in n for n in run.flow.summary())


def test_flow_step_ops_are_not_worn_down_by_repeats():
    # 同じ質問に答え直すたびに同じボタンを押すので、押した回数で重みを下げると、
    # 答え直すほどドラッグ・Esc などの寄り道が増えた。流れの手順の操作は回数で下げない
    s, st, run, events = _session()
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    cands = normal_candidates(st, Guard({}), s.cfg["weights"], False)
    out = {op.label: op for op in s._apply_flow(cands, 0.0)}
    slot = next(op for op in out.values() if op.goal is not None)  # 手順の目標の思い出
    assert not slot.novelty and slot.by == "flow"
    assert out["click AlbumUI/SelectButton"].novelty  # 手順の外のボタンは今までどおり
    dec = run.decider
    for _ in range(50):
        dec.tries[("k", slot.label)] += 1
    assert dec.weight("k", slot) == slot.weight


def test_spent_choice_goes_back_instead_of_reopening_empty_list():
    # 言葉のない思い出で、「言葉を選ぶ」と空の言葉の一覧を閉じるのを繰り返した。
    # 選んだ思い出を試し終えたら（行き止まり）、流れから外れるボタン（要約を閉じる）で思い出の一覧へ戻るのを優先する
    s, st, run, _ = _session()
    profile = ONCE_PROFILE.replace('by = "game" }', 'by = "game" }\navoid = ["EpisodeUI/CloseEpisodeButton"]', 1)
    run.flow = FlowTracker(parse_flows(tomllib.loads(profile)["flow"]))
    k, low, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"], FUZZ_DEFAULTS["weights"]["click"]
    _to_fragments(s, st, run, 0)
    _weights(s, st)
    assert run.flow.spent()
    _feed(st, "menu_close", name="WordListUI")
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    w = _weights(s, st)
    assert run.flow.index == 3
    assert w["click EpisodeUI/CloseEpisodeButton"] == click * k
    assert w["click EpisodeUI/ShowWordsButton"] == click
    # 試し終えていない思い出なら、今までどおり「言葉を選ぶ」を優先し、要約を閉じるのは後回し
    run.flow.leaves.clear()
    w = _weights(s, st)
    assert w["click EpisodeUI/ShowWordsButton"] == click * k
    assert w["click EpisodeUI/CloseEpisodeButton"] == pytest.approx(click * low)


def test_reveals_are_forgotten_when_progress_is_replaced():
    # 思い出を読んだあと起動し直して、はじめから遊んだ（開示が消えた）のに、読んだと覚えていた
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    _to_fragments(s, st, run, 0)
    _weights(s, st)
    tr = run.flow
    dead = (tr.ctx, (SLOT,))
    wrong = (tr.ctx, (f"{SLOT}#1", FRAG))
    tr.leaves.add(wrong)
    tr.wrong.add(wrong)
    assert tr.done_once and dead in tr.leaves
    # 流れの中のロード（思い出から本編に戻る）では忘れない
    s.on_event(Event("game", "load", {"slot": "EpisodeReturn", "phase": "start"}, 0))
    assert tr.done_once and dead in tr.leaves
    # 流れの外でも、ゲームが自分でロードしたセーブ（流れの外で読んだ思い出から本編に戻る）では忘れない
    # （忘れると、戻るたびに同じ思い出を読み直した）
    tr.active = None
    s.on_event(Event("game", "load", {"slot": "EpisodeReturn", "phase": "start"}, 0))
    assert tr.done_once and dead in tr.leaves
    # 流れの外で、セーブの画面で選んだセーブをロードしたら、読んだ思い出と行き止まりを忘れる。外れと分かった答えは覚えておく
    # ゲームが自分でロードしたと覚えたセーブでも、セーブの画面で選んだなら同じ
    run.experience.internal_saves.add("GameSave004")
    s._save_screen_at = time.monotonic()
    s.on_event(Event("game", "load", {"slot": "GameSave004", "phase": "start"}, 0))
    assert not tr.done_once and dead not in tr.leaves and wrong in tr.leaves
    assert any("GameSave004" in e and "忘れた" in e for e in tr.events)


def test_reveals_are_forgotten_when_save_screen_load_happens_inside_flow():
    # 思い出を読んでいる途中（流れの中）に、読む前のセーブをセーブの画面からロードした。読んだと覚えたままにしたので、
    # 言葉のない思い出で「言葉を選ぶ」と空の言葉の一覧を閉じるのを繰り返した
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    _to_fragments(s, st, run, 0)
    _weights(s, st)
    tr = run.flow
    assert tr.active is not None and tr.done_once
    s._save_screen_at = time.monotonic()
    s.on_event(Event("game", "load", {"slot": "GameAutoSave001", "phase": "start"}, 0))
    assert not tr.done_once
    assert any("GameAutoSave001" in e and "忘れた" in e for e in tr.events)


def test_answered_option_that_keeps_missing_is_no_longer_favored():
    # 前に押して読めた思い出のサムネが、起動し直してロードしたあとはロックされていた。押して反応した
    # ことがあるので「反応しないボタン」とせず、暗いものの番で流れの選び方として優先し続け、反応しないまま押し続けた
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(ONCE_PROFILE)["flow"]))
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    _to_fragments(s, st, run, 2)
    labels = [FRAG, f"{FRAG}#1"]
    s._dim = {labels[1]}
    ctx, path = run.flow.ctx, tuple(run.flow.path)
    run.flow.leaves.add((ctx, (*path, labels[0])))  # 明るいほうは外れだった
    run.answered.add(labels[1])
    run.silent.add(labels[1])
    run.miss_streak[labels[1]] = 1
    assert _weights(s, st)[f"click {labels[1]}"] == click * k  # 1回反応しなかっただけなら、まだ選ぶ
    run.miss_streak[labels[1]] = FUZZ_DEFAULTS["answered_miss_limit"]
    assert _weights(s, st)[f"click {labels[1]}"] == click  # 続けて反応しなければ、選ばない


def test_flow_records_its_factor_on_ops():
    # 流れが重みを変えた操作には、why に ("flow", 倍率) が残る（events.jsonl の op で、なぜ選ばれたかを見る）
    s, st, run, _ = _session()
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    cands = normal_candidates(st, Guard({}), s.cfg["weights"], False)
    ops = {op.label: op for op in s._apply_flow(cands, 0.0)}
    goal = next(op for op in ops.values() if op.goal is not None)
    assert goal.why == (("flow", k),) and goal.target.name == "AlbumSlot (Clone)"
    assert ops["click AlbumUI/SelectButton"].why == (("flow", low),)


def test_read_memory_is_remembered_across_flows_and_outside_them():
    # 質問の流れで読んだ思い出（once の手順）は、ほかの流れ（once を書いていない「思い出を読む」）や流れの外でも
    # 読み直さない（episode_11 を 4 回、7021 を 3 回読んだ）
    flows = parse_flows(tomllib.loads("""
[[flow]]
name = "質問"
start = { screen = "AlbumUI", by = "game" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*" },
  { screen = "EpisodeUI", press = "ReadEpisodeButton", once = true },
  { screen = "EpisodeUI", press = "ShowWordsButton" },
]

[[flow]]
name = "思い出を読む"
start = { screen = "AlbumUI", by = "harness" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*" },
  { screen = "EpisodeUI", press = "ReadEpisodeButton" },
]
""")["flow"])
    tr = FlowTracker(flows)
    read = ("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", None)
    # 流れの外で思い出 #1 を選んで読んだ
    tr.seen("AlbumUI/AlbumSlot (Clone)#1", "AlbumSlot (Clone)", None)
    assert not tr.read_before(*read)
    tr.seen(*read)
    assert tr.read_before(*read)
    # ほかの思い出を選んだら、まだ読んでいない
    tr.seen("AlbumUI/AlbumSlot (Clone)#2", "AlbumSlot (Clone)", None)
    assert not tr.read_before(*read)
    # #1 に戻れば読んだもの
    tr.seen("AlbumUI/AlbumSlot (Clone)#1", "AlbumSlot (Clone)", None)
    assert tr.read_before(*read)
    # 質問の流れの中でも、同じ選び方なら済ませたとみなす（流れの名前を鍵に入れない）
    tr.active, tr.index, tr.path = flows[0], 1, ["AlbumUI/AlbumSlot (Clone)#1"]
    assert tr.is_done(1)
    # 「思い出を読む」の選ぶ手順では、読んだ思い出を選んでも次の「読む」へ進めない（読み直さないので）。選ぶ前に分かる。
    # 質問の流れでは、読む手順（once）を飛ばして言葉へ進めるので、選んでよい
    tr.active, tr.index, tr.path = flows[1], 0, []
    assert tr.read_next("AlbumUI/AlbumSlot (Clone)#1") and not tr.read_next("AlbumUI/AlbumSlot (Clone)#2")
    assert tr.last_pick["AlbumUI"] == "AlbumUI/AlbumSlot (Clone)#1"  # 試しに選んだものを覚えたままにしない
    tr.active, tr.index = flows[0], 0
    assert not tr.read_next("AlbumUI/AlbumSlot (Clone)#1")


ANSWER_PROFILE = """
[[flow]]
name = "選択肢で答える"
start = { choices = true }
steps = [{ choose = [], note = "選択肢で答える" }]
answers = [{ at = "main/s1:1*", pick = ["いいえ"], note = "いいえが正解" }]
"""
YES_NO = [{"id": "a", "text": "はい", "rect": [0.4, 0.4, 0.6, 0.5]},
          {"id": "b", "text": "いいえ", "rect": [0.4, 0.5, 0.6, 0.6]}]


def _answer_session(cfg):
    s, st, run, _ = _session({"ai_context_lines": 3, **cfg})
    run.flow = FlowTracker(parse_flows(tomllib.loads(ANSWER_PROFILE)["flow"]))
    return s, st, run


def _line(s, st, line_id, text):
    # 本文の行は、状態とハーネスの両方に流す（ハーネスは行を覚えて、プロファイルの正解の質問と照らす）
    ev = Event("game", "line", {"line_id": line_id, "text": text}, 0)
    st.feed(ev)
    s.on_event(ev)


def _ask_yes_no(s, st, line_id="main/s1:10"):
    _feed(st, "choices_done")
    _line(s, st, line_id, "どうする？")
    _feed(st, "choices", items=YES_NO)


def _choose(s, run, text, cid):
    run.flow.pressed(f"choices/{text}", cid, True, text)
    s._answered()


def test_profile_answer_is_tried_first():
    # プロファイルの正解（質問の行が at に当たる）を、ほかの候補より先に選ぶ
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    low = FUZZ_DEFAULTS["flow_avoid_factor"]
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    _ask_yes_no(s, st)
    w = _weights(s, st)
    assert w["click choices/いいえ"] == click * k and w["click choices/はい"] == pytest.approx(click * low)
    # 行が当たらない質問では、正解が分からない
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    _ask_yes_no(s, st, "main/s2:10")
    _weights(s, st)
    assert s._answer_options({"はい", "いいえ"}, {"はい": "はい", "いいえ": "いいえ"}) is None
    # answer_source が learn なら、プロファイルの正解を使わない
    s, st, run = _answer_session({"wrong_answer_prob": 0.0, "answer_source": "learn"})
    _ask_yes_no(s, st)
    _weights(s, st)
    assert s._answer_options({"はい", "いいえ"}, {"はい": "はい", "いいえ": "いいえ"}) is None


def test_profile_answer_with_stale_at_is_not_used():
    # スクリプトを直して行番号がずれ、at が隣の質問の行を指し、別の質問の正解で答え続けた。
    # at_text を書いておけば、ゲームが出した at の行の本文と比べ、違えばその正解を使わずに記録する
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    for at_text, used in (("どう　する？", True), ("どう*", True), ("行く？", False)):
        profile = ANSWER_PROFILE.replace('note = "いいえが正解"', f'at_text = "{at_text}", note = "いいえが正解"')
        s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
        run.flow = FlowTracker(parse_flows(tomllib.loads(profile)["flow"]))
        _ask_yes_no(s, st)
        w = _weights(s, st)
        stale = [n for n in run.notes if "at_text" in n]
        if used:
            assert w["click choices/いいえ"] == click * k and not stale
        else:
            assert s._answer_options({"はい", "いいえ"}, {"はい": "はい", "いいえ": "いいえ"}) is None
            assert stale == ["プロファイルの正解（いいえが正解）の at `main/s1:10` の本文が「どうする？」で、at_text「行く？」と違う"
                             "ので、この正解を使わなかった（スクリプトを直して行番号がずれたなどで、at が古い可能性がある）"]


def test_profile_answer_with_moved_at_uses_the_line_whose_text_matches():
    # スクリプトに行を足して質問の行がずれても、同じスクリプトで at から answer_at_shift 行以内の行の本文が at_text に当たれば、
    # その行を質問の行として正解を使い、ずれていたことを記録する
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    profile = ANSWER_PROFILE.replace('at = "main/s1:1*", pick = ["いいえ"], note = "いいえが正解"',
                                     'at = "main/s1:8.0", at_text = "どうする？", pick = ["いいえ"], note = "いいえが正解"')
    for line_id, shift, used in (("main/s1:10.0", 30, True), ("main/s1:10.0", 1, False), ("main/s1:10.0", 0, False),
                                 ("main/s2:10.0", 30, False)):
        s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0, "answer_at_shift": shift})
        run.flow = FlowTracker(parse_flows(tomllib.loads(profile)["flow"]))
        _ask_yes_no(s, st, line_id)
        w = _weights(s, st)
        moved = [n for n in run.notes if "ずれている" in n]
        if used:
            assert w["click choices/いいえ"] == click * k
            assert moved == ["プロファイルの正解（いいえが正解）の at `main/s1:8.0` の本文（at_text）が `main/s1:10.0` にあったので、"
                             "その行を質問の行として正解を使った（スクリプトの行がずれている。プロファイルの at を直すとよい）"]
        else:
            assert s._answer_options({"はい", "いいえ"}, {"はい": "はい", "いいえ": "いいえ"}) is None and not moved


def test_profile_answer_moved_beyond_shift_is_reported():
    # 演出を足している最中のスクリプトで at が answer_at_shift より大きくずれ、正解の分からない質問として
    # 答えを探し続けた。レポートには「正解なし」としか出ず、ずれが原因だと分からなかった。
    # 補う幅より遠くで本文が at_text に当たれば、正解は使わずに、ずれていることを記録と答えのイベントに残す
    profile = ANSWER_PROFILE.replace('at = "main/s1:1*", pick = ["いいえ"], note = "いいえが正解"',
                                     'at = "main/s1:8.0", at_text = "どうする？", pick = ["いいえ"], note = "いいえが正解"')
    for line_id, shift, source, far in (("main/s1:67.0", 30, "profile", True), ("main/s1:67.0", 59, "profile", False),
                                        ("main/s2:67.0", 30, "profile", False), ("main/s1:67.0", 30, "learn", False)):
        s, st, run, events = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0, "answer_at_shift": shift,
                                       "answer_source": source})
        run.flow = FlowTracker(parse_flows(tomllib.loads(profile)["flow"]))
        _ask_yes_no(s, st, line_id)
        _weights(s, st)
        notes = [n for n in run.notes if "より遠い" in n]
        if far:
            assert s._answer_options({"はい", "いいえ"}, {"はい": "はい", "いいえ": "いいえ"}) is None
            assert notes == ["プロファイルの正解（いいえが正解）の at `main/s1:8.0` の本文（at_text）が `main/s1:67.0` にあったが、"
                             "59 行ずれていて answer_at_shift（30 行）より遠いので、正解を使わなかった"
                             "（プロファイルの at を直すか、answer_at_shift を広げる）"]
            _choose(s, run, "はい", "a")
            answer = [e.data for e in events if e.kind == "answer"][-1]
            assert answer["known"] == [] and answer["far"] == ["at `main/s1:8.0` の本文（at_text）が `main/s1:67.0` にあった（59 行ずれ）"]
        else:
            assert not notes


def test_moved_at_picks_the_nearest_and_gives_up_on_a_tie():
    # 同じ本文の質問がいくつもあるときは、いちばん近い at の正解を使う。同じ近さで別の at があれば補わない。
    # at に当たる正解があれば、そちらを先に使う
    from yomawari.fuzz.flow import Answer
    from yomawari.fuzz.loop import _nearest_answers
    near = Answer(("a:8.0",), ("x",), at_text=("どこ？",))
    far = Answer(("a:14.0",), ("y",), at_text=("どこ？",))
    texts = {"a:10.0": "どこ？"}
    hit, stale, moved = _nearest_answers((near, far), ["a:10.0"], texts, 30)
    assert hit == (near,) and moved == [(near, "a:8.0", "a:10.0")] and not stale
    tie = Answer(("a:12.0",), ("y",), at_text=("どこ？",))
    assert _nearest_answers((near, tie), ["a:10.0"], texts, 30) == ((), [], [])
    exact = Answer(("a:10.0",), ("z",), at_text=("どこ？",))
    assert _nearest_answers((near, exact), ["a:10.0"], texts, 30) == ((exact,), [], [])
    # ワイルドカードの at は補わない
    wild = Answer(("a:8*",), ("w",), at_text=("どこ？",))
    assert _nearest_answers((wild,), ["a:10.0"], texts, 30) == ((), [], [])


def test_deliberate_wrong_answer_then_the_right_one():
    # wrong_answer_prob の確率で、正解の前にわざと外れを答える。外れは wrong_answers_per_question 回まで、そのあと正解
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _answer_session({"wrong_answer_prob": 1.0})
    _ask_yes_no(s, st)
    w = _weights(s, st)
    assert w["click choices/はい"] == click * k and w["click choices/いいえ"] == click
    _choose(s, run, "はい", "a")
    assert any("わざと外れを 1 回答えた" in n for n in run.flow.summary())
    # 外れへの返事を読んで、同じ質問に戻った: 今度は正解
    _feed(st, "choices_done")
    _line(s, st, "main/s1:11", "ちがうよ")
    _feed(st, "choices", items=YES_NO)
    w = _weights(s, st)
    # 外れと分かった「はい」は後回し
    assert w["click choices/いいえ"] == click * k and w["click choices/はい"] == pytest.approx(click * low)
    assert (("選択肢で答える", "main/s1:10"), ("はい",)) in run.flow.wrong
    # 正解は、このランで一度答えて試し終えた枝でも選ぶ（タイトルから遊び直したなど）
    _choose(s, run, "いいえ", "b")
    assert (("選択肢で答える", "main/s1:10"), ("いいえ",)) in run.flow.leaves
    s.cfg["wrong_answer_prob"] = 0.0
    run.wrong_left.clear()  # タイトルに戻ったときと同じ
    run.flow.title_returned()
    _ask_yes_no(s, st)
    w = _weights(s, st)
    assert w["click choices/いいえ"] == click * k


def test_answer_judged_wrong_is_not_picked_again_even_if_it_looks_right():
    # 正解に沿うはずの答えのあと同じ質問に戻ったら（照らし方を誤った・プロファイルの正解が古い）、このランでは選び直さず、
    # 「ハーネスの記録」に書く（外れの言葉を正解とみなして 199 回答えた）
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    _ask_yes_no(s, st)
    w = _weights(s, st)
    assert w["click choices/いいえ"] == click * k
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    _line(s, st, "main/s1:11", "ちがうよ")
    _feed(st, "choices", items=YES_NO)
    w = _weights(s, st)
    assert w["click choices/はい"] == click * k and w["click choices/いいえ"] < click
    # どちらも外れなら、選んだ回数の少ないものから選び直す（記録は組み合わせごとに1回）
    _choose(s, run, "はい", "a")
    _feed(st, "choices_done")
    _line(s, st, "main/s1:12", "ちがうよ")
    _feed(st, "choices", items=YES_NO)
    _weights(s, st)
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    _line(s, st, "main/s1:13", "ちがうよ")
    _feed(st, "choices", items=YES_NO)
    _weights(s, st)
    notes = [n for n in run.flow.summary() if "正解のはずの答え（いいえ）" in n]
    assert len(notes) == 1 and "このランでは選び直さない" in notes[0]
    # 前のランまでに外れと覚えただけ（このランでは判定されていない）なら、正解に沿うものを選ぶ
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    run.flow.wrong.add((("選択肢で答える", "main/s1:10"), ("いいえ",)))
    _ask_yes_no(s, st)
    w = _weights(s, st)
    assert w["click choices/いいえ"] == click * k


def test_right_answer_is_learned_and_unexpected_progress_is_noted():
    # 答えたあと、同じ質問に戻らずに、ゲームが出した別の質問に着いたら、その答えを正解として覚える。
    # わざと答えた外れでそうなったら、「ハーネスの記録」に書く（プロファイルの正解が古いか、ゲームの判定の不具合）
    s, st, run = _answer_session({"wrong_answer_prob": 1.0})
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "はい", "a")
    _feed(st, "choices_done")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"main/s2:{n}", "つづき")
    _feed(st, "choices", items=YES_NO)
    _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s2:6")
    assert (("選択肢で答える", "main/s1:10"), ("はい",)) in run.flow.right
    notes = run.flow.summary()
    assert any("外れのはずの答え（はい）のあと、同じ質問に戻らずに先へ進んだ" in n for n in notes)
    assert any("このランで新しく正解と分かったのは 1 通り" in n for n in notes)


def test_unexpected_progress_is_not_noted_without_a_profile_answer():
    # プロファイルに正解のない質問で、経験で正解と覚えた答え（はい）と違う答え（いいえ）を答えて先へ進んだ。どちらを
    # 選んでも進む選択肢かもしれないので、「外れのはずの答え」としてハーネスの記録に書かず、正解として覚える
    s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 1.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(ANSWER_PROFILE.replace(
        'answers = [{ at = "main/s1:1*", pick = ["いいえ"], note = "いいえが正解" }]\n', ''))["flow"]))
    q = ("選択肢で答える", "main/s1:10")
    run.flow.right.add((q, ("はい",)))
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "いいえ", "b")
    assert (q, ("いいえ",)) in run.wrong_given
    _feed(st, "choices_done")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"main/s2:{n}", "つづき")
    _feed(st, "choices", items=YES_NO)
    _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s2:6")
    assert (q, ("いいえ",)) in run.flow.right
    assert not any("外れのはずの答え" in n for n in run.flow.summary())


def test_wrong_answer_that_proceeds_is_not_learned_as_right_nor_noted():
    # 外れても同じ質問に戻らずに進む質問（プロファイルの正解の wrong_proceeds）。わざと答えた外れが先へ進んでも、
    # 正解と覚えず、ハーネスの記録にも書かない
    s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 1.0})
    profile = ANSWER_PROFILE.replace('note = "いいえが正解" }', 'note = "いいえが正解", wrong_proceeds = true }')
    assert profile != ANSWER_PROFILE
    run.flow = FlowTracker(parse_flows(tomllib.loads(profile)["flow"]))
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "はい", "a")
    _feed(st, "choices_done")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"main/s2:{n}", "つづき")
    _feed(st, "choices", items=YES_NO)
    _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s2:6")
    assert (("選択肢で答える", "main/s1:10"), ("はい",)) not in run.flow.right
    assert not any("外れのはずの答え" in n for n in run.flow.summary())
    with pytest.raises(ConfigError):
        parse_flows(tomllib.loads(ANSWER_PROFILE.replace('note = "いいえが正解" }', 'wrong_proceeds = "yes" }'))["flow"])


def test_answer_is_not_judged_after_returning_to_title():
    # 答えのあとタイトルに戻った（バッドエンドなど）なら、当たり外れは分からないので覚えない
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "いいえ", "b")
    run.flow.title_returned()
    _feed(st, "choices_done")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"main/s2:{n}", "つづき")
    _feed(st, "choices", items=YES_NO)
    _weights(s, st)
    assert not run.flow.right


TWO_QUESTIONS = """
[[flow]]
name = "選択肢で答える"
start = { choices = true }
steps = [{ choose = [], note = "選択肢で答える" }]
answers = [
  { at = ["main/s1:10", "main/s1:11"], pick = ["いいえ"] },
  { at = "main/s1:20", pick = ["はい"] },
]
"""


def _scene(s, st, name):
    ev = Event("game", "scene", {"name": name}, 0)
    st.feed(ev)
    s.on_event(ev)


def test_next_question_right_after_an_answer_is_another_question():
    # 正解のあと数行（flow_retry_lines 以内）で次の質問が出ても、プロファイルの at で別の質問と分かれば、同じ質問に
    # 戻ったとはみなさない（正解のあと 2〜4 行で次の質問が出て、正解を外れと覚えた）
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(TWO_QUESTIONS)["flow"]))
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    _line(s, st, "main/s1:19", "では次")
    _line(s, st, "main/s1:20", "これは？")
    _feed(st, "choices", items=YES_NO)
    w = _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s1:20")
    assert (("選択肢で答える", "main/s1:10"), ("いいえ",)) in run.flow.right
    assert not run.flow.wrong
    assert w["click choices/はい"] == click * k  # 次の質問の正解
    assert not any("正解のはずの答え" in n for n in run.flow.summary())
    # 外れへの返事の行（同じ質問の at）や、at に書いていない行なら、今までどおり同じ質問に戻ったとみなす
    for line in ("main/s1:11", "main/s1:15"):
        s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
        run.flow = FlowTracker(parse_flows(tomllib.loads(TWO_QUESTIONS)["flow"]))
        _ask_yes_no(s, st)
        _weights(s, st)
        _choose(s, run, "はい", "a")
        _ask_yes_no(s, st, line)
        _weights(s, st)
        assert run.flow.ctx == ("選択肢で答える", "main/s1:10")
        assert (("選択肢で答える", "main/s1:10"), ("はい",)) in run.flow.wrong


MOVED_QUESTIONS = """
[[flow]]
name = "選択肢で答える"
start = { choices = true }
steps = [{ choose = [], note = "選択肢で答える" }]
answers = [
  { at = "main/s1:12", at_text = "どうする？", pick = ["いいえ"] },
  { at = "main/s1:22", at_text = "これは？", pick = ["はい"] },
]
"""


def test_next_question_right_after_an_answer_is_another_question_when_at_moved():
    # スクリプトの行がずれて、どちらの質問の at も本文（at_text）で補っているときも、補った at で別の質問と分かれば、
    # 正解のあと数行で着いた次の質問を、同じ質問に戻ったとはみなさない（補う前の at で見て、正解を外れと覚えた）
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(MOVED_QUESTIONS)["flow"]))
    _ask_yes_no(s, st)
    w = _weights(s, st)
    assert w["click choices/いいえ"] == click * k  # ずれた at を補って、正解を使った
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    _line(s, st, "main/s1:19", "では次")
    _line(s, st, "main/s1:20", "これは？")
    _feed(st, "choices", items=YES_NO)
    w = _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s1:20")
    assert (("選択肢で答える", "main/s1:10"), ("いいえ",)) in run.flow.right
    assert not run.flow.wrong
    assert w["click choices/はい"] == click * k  # 次の質問の正解
    # 外れたあと、同じ質問の行に戻ったなら、今までどおり同じ質問に戻ったとみなす
    s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(MOVED_QUESTIONS)["flow"]))
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "はい", "a")
    _ask_yes_no(s, st)
    _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s1:10")
    assert (("選択肢で答える", "main/s1:10"), ("はい",)) in run.flow.wrong


def test_long_reply_to_a_wrong_answer_returns_to_the_same_question_by_profile_at():
    # 外れへの返事が長くても（バッドエンドを最後まで読んでから、別の行で同じ選択肢を出し直す）、プロファイルの正解の
    # 同じ at に並んだ行なら同じ質問に戻ったとみなす（行の数だけで見て、外れを正解と覚え、同じ外れをもう一度答えた）
    s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(TWO_QUESTIONS)["flow"]))
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "はい", "a")
    _feed(st, "choices_done")
    _scene(s, st, "ending/bad")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"ending/bad:{n}", "外れのつづき")
    _ask_yes_no(s, st, "main/s1:11")
    _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s1:10")
    assert (("選択肢で答える", "main/s1:10"), ("はい",)) in run.flow.wrong
    assert not run.flow.right
    assert not any("同じ質問に戻らずに先へ進んだ" in n for n in run.flow.summary())


def test_answer_is_not_judged_after_harness_rewinds_before_the_question():
    # 答えたあと、scene が変わらないまま質問より前の行に戻った（巻き戻し）・流れの外でセーブをロードしたなら、
    # また同じ質問に着いても外れとしない（正解を答えて先へ進んでから巻き戻し、正解を外れと覚えた）
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    _line(s, st, "main/s1:8", "まえ")
    _line(s, st, "main/s1:9", "まえ")
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    _line(s, st, "main/s1:30", "正解のつづき")
    _line(s, st, "main/s1:8", "まえ")  # 巻き戻し
    _ask_yes_no(s, st)
    w = _weights(s, st)
    assert not run.flow.wrong and not run.flow.right
    assert w["click choices/いいえ"] == click * k
    assert any("巻き戻し" in n and "当たり外れは数えない" in n for n in run.flow.summary())
    # 流れの外でセーブをロードした
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    ev = Event("game", "load", {"slot": "GameSave001", "phase": "start"}, 0)
    st.feed(ev)
    s.on_event(ev)
    _ask_yes_no(s, st)
    _weights(s, st)
    assert not run.flow.wrong
    assert any("セーブ（GameSave001）をロードした" in n for n in run.flow.summary())
    # 出し直しの行（at の2つ目）で始めた質問で、外れへの返事に、出し直しの行より先に読んだ行が出ても、巻き戻しではない
    # （質問の始まりは、at の行のうちいちばん先に読んだもの）
    s, st, run, _ = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(TWO_QUESTIONS)["flow"]))
    _line(s, st, "main/s1:10", "どうする？")
    _line(s, st, "main/s1:12", "ちがうよ")
    _ask_yes_no(s, st, "main/s1:11")
    _weights(s, st)
    _choose(s, run, "はい", "a")
    _ask_yes_no(s, st, "main/s1:12")  # 返事（出し直しの行より先に読んだ行）のあと、同じ質問に戻った
    _weights(s, st)
    assert (("選択肢で答える", "main/s1:11"), ("はい",)) in run.flow.wrong



def test_answer_is_not_judged_after_harness_rolls_back_onto_the_question_line():
    # 答えて先へ進んだあと、ハーネスの操作（バックログの巻き戻し）で質問の行そのものに戻ったなら、外れとしない。
    # 本文送りのあとに質問の行に戻ったなら、ゲームが戻したので外れとする
    def run_case(op):
        s, st, run = _answer_session({"wrong_answer_prob": 0.0})
        _line(s, st, "main/s1:9", "まえ")
        _ask_yes_no(s, st)
        _weights(s, st)
        _choose(s, run, "いいえ", "b")
        _feed(st, "choices_done")
        _line(s, st, "main/s1:30", "つづき")
        _line(s, st, "main/s1:31", "つづき")
        s._operated(op)
        _ask_yes_no(s, st)  # 質問の行（main/s1:10）に戻った
        _weights(s, st)
        return run

    run = run_case(Op("wheel_up", arg=1))
    assert not run.flow.wrong
    assert any("巻き戻し" in n and "当たり外れは数えない" in n for n in run.flow.summary())
    run = run_case(Op("advance"))
    assert (("選択肢で答える", "main/s1:10"), ("いいえ",)) in run.flow.wrong

def test_answer_is_not_judged_after_harness_rolls_back_into_another_scene():
    # 答えたあと、巻き戻しになったことのある操作で別の scene（その前に見たバッドエンド）に戻り、ゲームのボタンで
    # 質問に戻ったなら、外れとしない。同じ操作でも、巻き戻しになったことがなければ今までどおり外れとする
    def run_case(learned):
        s, st, run = _answer_session({"wrong_answer_prob": 0.0})
        if learned:
            run.rollback.learned[(("wheel_up", "1"),)] += 1
        _line(s, st, "main/s1:9", "まえ")
        _ask_yes_no(s, st)
        _weights(s, st)
        _choose(s, run, "いいえ", "b")
        _feed(st, "choices_done")
        _line(s, st, "main/s1:30", "つづき")
        s._operated(Op("wheel_up", arg=1))
        _scene(s, st, "ending/bad")
        _line(s, st, "ending/bad:1", "おしまい")
        _scene(s, st, "main/s1")
        _line(s, st, "main/s1:9", "まえ")
        _ask_yes_no(s, st)
        _weights(s, st)
        return run

    run = run_case(True)
    assert not run.flow.wrong
    assert any("別の scene" in n and "当たり外れは数えない" in n for n in run.flow.summary())
    run = run_case(False)
    assert (("選択肢で答える", "main/s1:10"), ("いいえ",)) in run.flow.wrong


def test_game_sending_back_before_the_question_is_still_a_wrong_answer():
    # 答えて本文を読んだあとに scene が変わって質問の前に戻った（バッドエンドからゲームのボタンで戻す）なら、
    # ゲームが外れと判定したので、今までどおり外れと覚える
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    _line(s, st, "main/s1:9", "まえ")
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "はい", "a")
    _feed(st, "choices_done")
    _scene(s, st, "ending/bad")  # 答えた直後の切り替えは数えない
    _line(s, st, "ending/bad:1", "おしまい")
    _scene(s, st, "main/s1")
    _line(s, st, "main/s1:9", "まえ")
    _ask_yes_no(s, st)
    _weights(s, st)
    assert (("選択肢で答える", "main/s1:10"), ("はい",)) in run.flow.wrong
    # 答えた直後に scene が変わっただけ（思い出から本編へ戻る）なら、そのあとの巻き戻しは数えない
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    _line(s, st, "main/s1:9", "まえ")
    _ask_yes_no(s, st)
    _weights(s, st)
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    _scene(s, st, "main/s1")
    _line(s, st, "main/s1:30", "正解のつづき")
    _line(s, st, "main/s1:9", "まえ")  # 巻き戻し
    _ask_yes_no(s, st)
    _weights(s, st)
    assert not run.flow.wrong


def test_learned_answer_is_used_when_source_is_learn():
    # answer_source が learn なら、覚えた正解（flow_right）だけを使う
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _answer_session({"wrong_answer_prob": 0.0, "answer_source": "learn"})
    run.flow.right.add((("選択肢で答える", "main/s9:1"), ("はい",)))
    _ask_yes_no(s, st, "main/s9:1")
    w = _weights(s, st)
    low = FUZZ_DEFAULTS["flow_avoid_factor"]
    assert w["click choices/はい"] == click * k and w["click choices/いいえ"] == pytest.approx(click * low)


def test_profile_answer_by_visible_text_and_press_answer():
    # pick は、選ぶものの画面に見える文字で照らす。press は、選ぶ代わりに押すボタン（avoid に書いたものでも押す）
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]

    def ask(answers):
        s, st, run, _ = _session({"wrong_answer_prob": 0.0})
        doc = tomllib.loads(PROFILE)
        doc["flow"][0]["answers"] = answers
        run.flow = FlowTracker(parse_flows(doc["flow"]))
        _feed(st, "scene", name="main/s6")
        _line(s, st, "main/s6:70", "ねぇ、どこだって？")
        _only(st, "AlbumUI", LIST)
        st.set_read_text({f"{SLOT}#1": "No.002 屋上 の 昼", SLOT: "No.001 教室", f"{SLOT}#2": "No.003 公園"})
        return _weights(s, st)

    w = ask([{"at": "main/s6:7*", "pick": ["*屋上の*", "空"]}])
    assert w[f"click {SLOT}#1"] == click * k
    assert w[f"click {SLOT}"] == pytest.approx(click * low) and w[f"click {SLOT}#2"] == pytest.approx(click * low)
    w = ask([{"at": "main/s6:7*", "press": "AlbumUI/SelectButton"}])
    assert w["click AlbumUI/SelectButton"] == click * k
    w = ask([])
    assert w["click AlbumUI/SelectButton"] == pytest.approx(click * low)


def test_right_answers_are_remembered_across_runs(tmp_path):
    from yomawari.fuzz.experience import Experience

    path = tmp_path / "game.json"
    exp = Experience(path)
    tr = FlowTracker(_flows())
    tr.remember(exp.flow_wrong, exp.flow_right)
    tr.right.add((("選択肢で答える", "main/s1:10"), ("いいえ",)))
    exp.save()
    exp = Experience(path)
    assert exp.flow_right == {(("選択肢で答える", "main/s1:10"), ("いいえ",))}
    tr = FlowTracker(_flows())
    tr.remember(exp.flow_wrong, exp.flow_right)
    assert tr.known_right(("選択肢で答える", "main/s1:10")) == [("いいえ",)]
    assert any("前のランまでに正解と分かっていた組み合わせは 1 通り" in n for n in tr.summary())


def test_profile_answer_survives_ocr_noise_and_goes_before_filling_the_ledger():
    # 画面から読んだ文字の前後のごみ（「•」など）があっても正解に当て、正解が見えていれば台帳を埋め終えるのを待たずに
    # そこへ向かう（「•No.002 …」が "No.002*" に当たらず、正解が見えているのに一覧を見て回った）
    from yomawari.fuzz.flow import Answer

    s, st, run, _ = _session({"wrong_answer_prob": 0.0})
    doc = tomllib.loads(ONCE_PROFILE)
    doc["flow"][0]["answers"] = [{"at": "main/chapter2_04:3*", "pick": ["No.002*", "空"]}]
    run.flow = FlowTracker(parse_flows(doc["flow"]))
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    slots = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(2)]
    slots += [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, -0.7, 0.25 + 0.2 * i, -0.5], "hidden": True}
              for i in range(2)]
    _line(s, st, "main/chapter2_04:323.0", "どこだっけ？")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
    st.set_read_text({SLOT: "No.001 教室", f"{SLOT}#1": "•No.002 屋上 の 昼"})
    w = _weights(s, st)
    assert run.ledger.unshown(next(iter(s._rows.values())))  # 画面の外の 2 つはまだ見ていない
    low = FUZZ_DEFAULTS["flow_avoid_factor"]
    assert w[f"click {SLOT}#1"] == click * k and w[f"click {SLOT}"] == pytest.approx(click * low)
    # 前に選んだ思い出の文字が番号なしでしか読めていない（読み落とし）: いまの手順の文字だけで照らす
    run.flow.path = [f"{SLOT}#1"]
    st.set_read_text({SLOT: "No.001 教室", f"{SLOT}#1": "屋上の昼"})
    run.ledger.items[f"{SLOT}#1"].text = "屋上の昼"
    run.ledger.items[f"{SLOT}#1"].readings = ["屋上の昼"]
    assert s._answer_options({FRAG, f"{FRAG}#1"}, {FRAG: "海", f"{FRAG}#1": "空"}) == {f"{FRAG}#1"}
    # 前に選んだものが正解の思い出と読めれば、その思い出の正解だけ（ほかの思い出の正解の言葉は使わない）
    run.ctx_answers[run.flow.ctx] = (Answer(("x",), ("No.002*", "空")), Answer(("x",), ("No.009*", "海")))
    run.ledger.items[f"{SLOT}#1"].text = "No.002 屋上の昼"
    assert s._answer_options({FRAG, f"{FRAG}#1"}, {FRAG: "海", f"{FRAG}#1": "空"}) == {f"{FRAG}#1"}


def _album_question(pick):
    """思い出の一覧で、正解の pick を書いた質問に着いたところ。"""
    s, st, run, _ = _session({"wrong_answer_prob": 0.0})
    doc = tomllib.loads(ONCE_PROFILE)
    doc["flow"][0]["answers"] = [{"at": "main/chapter2_04:3*", "pick": pick}]
    run.flow = FlowTracker(parse_flows(doc["flow"]))
    slots = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(3)]
    _line(s, st, "main/chapter2_04:323.0", "どこだっけ？")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
    return s, st, run


def test_known_answer_not_found_yet_looks_through_the_list_before_picking():
    # 正解が分かっている質問で、正解に沿う候補がまだ見つからない: 見えている候補は押さず、一覧を見終えてから選ぶ。
    # 正解の思い出は、開示される前に読んだ伏せ字のまま台帳に残っていることがある（一覧を見ている
    # 途中で、見えていた別の思い出を押した。正解の思い出は画面の外にあり、見にいけば読み直せた）
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    low, lf = FUZZ_DEFAULTS["flow_avoid_factor"], FUZZ_DEFAULTS["list_factor"]
    s, st, run, _ = _session({"wrong_answer_prob": 0.0})
    doc = tomllib.loads(ONCE_PROFILE)
    doc["flow"][0]["answers"] = [{"at": "main/chapter2_04:3*", "pick": ["No.002*", "空"]}]
    run.flow = FlowTracker(parse_flows(doc["flow"]))
    run.masked_chars = "?？"

    def slots(top_shown):
        out = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.6, 0.25 + 0.2 * i, 0.8]} for i in range(2)]
        y = 0.3 if top_shown else -0.7
        out += [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, y, 0.25 + 0.2 * i, y + 0.2]} for i in range(2)]
        for b in out[2:]:
            if not top_shown:
                b["hidden"] = True
        return out

    _line(s, st, "main/chapter2_04:323.0", "どこだっけ？")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots(top_shown=False))
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "No.003"})
    _weights(s, st)
    # 画面の外の #2 は、開示される前に伏せ字と読んだまま
    run.ledger.items[f"{SLOT}#2"].text = "No.0 ？"
    run.ledger.items[f"{SLOT}#2"].status = "masked"
    w = _weights(s, st)
    assert w[f"click {SLOT}"] == pytest.approx(click * low) and w[f"click {SLOT}#1"] == pytest.approx(click * low)
    assert w["wheel_up 3"] == w["drag down"] == click * lf  # 見えていない項目を見にいく
    # 見にいった: #2 は開示されていて、正解の思い出と読めた
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots(top_shown=True))
    st.set_read_text({f"{SLOT}#2": "No.002 屋上の昼", f"{SLOT}#3": "No.004"})
    w = _weights(s, st)
    assert run.ledger.items[f"{SLOT}#2"].status == "unknown"
    assert w[f"click {SLOT}#2"] == click * k
    assert w[f"click {SLOT}"] == pytest.approx(click * low)


def test_known_answer_not_in_the_whole_list_picks_freely():
    # 一覧を見終えても正解に沿う候補がない（まだ開示されていない）: これまでどおり、見えている候補から選ぶ
    click = FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _album_question(["No.009*", "空"])
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "No.002", f"{SLOT}#2": "No.003"})
    w = _weights(s, st)
    assert not run.ledger.unshown(next(iter(s._rows.values())))
    assert max(w[f"click {SLOT}"], w[f"click {SLOT}#1"], w[f"click {SLOT}#2"]) >= click


def test_profile_answer_matches_any_spelling_and_any_past_reading():
    # 番号が読めず題名だけ読めた思い出も、書き方を並べておけば正解に当たる
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    low = FUZZ_DEFAULTS["flow_avoid_factor"]
    s, st, run = _album_question([["No.002*", "屋上の昼"], "空"])
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "屋上の昼", f"{SLOT}#2": "No.003"})
    w = _weights(s, st)
    # 正解へ向かう間、ほかの思い出は押さない
    assert w[f"click {SLOT}#1"] == click * k
    assert w[f"click {SLOT}"] == pytest.approx(click * low) and w[f"click {SLOT}#2"] == pytest.approx(click * low)
    # 前は番号が読めて、いまは題名だけ読める: 前に読んだ文字で当たる
    s, st, run = _album_question(["No.002*", "空"])
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "No.002", f"{SLOT}#2": "No.003"})
    _weights(s, st)
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "屋上の昼", f"{SLOT}#2": "No.003"})
    w = _weights(s, st)
    assert run.ledger.items[f"{SLOT}#1"].text == "屋上の昼"
    assert w[f"click {SLOT}#1"] == click * k


def test_learned_answer_stands_in_until_the_profile_answer_is_read():
    # プロファイルの文字に当たる候補がなければ、覚えた正解で照らす。外れと分かった並びは使わない
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _album_question(["No.009*", "空"])
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "No.002", f"{SLOT}#2": "No.003"})
    w = _weights(s, st)
    ctx = run.flow.ctx
    options = {SLOT, f"{SLOT}#1", f"{SLOT}#2"}
    assert s._answer_options(options, {}) == set()
    run.flow.right.add((ctx, (f"{SLOT}#2",)))
    assert s._answer_options(options, {}) == {f"{SLOT}#2"}
    w = _weights(s, st)
    assert w[f"click {SLOT}#2"] == click * k
    run.flow.wrong.add((ctx, (f"{SLOT}#2",)))
    assert s._answer_options(options, {}) == set()
    # プロファイルの文字に当たる候補が読めれば、そちらを使う
    run.flow.wrong.clear()
    st.set_read_text({SLOT: "No.009", f"{SLOT}#1": "No.002", f"{SLOT}#2": "No.003"})
    _weights(s, st)
    assert s._answer_options(options, {}) == {SLOT}


def test_answers_of_earlier_questions_are_not_used():
    # 質問が続く場面で、直近の本文に前の質問の行が残っていても、いちばん新しい行で当たる正解だけを使う
    def ask(*lines):
        s, st, run, _ = _session({"wrong_answer_prob": 0.0})
        doc = tomllib.loads(ONCE_PROFILE)
        doc["flow"][0]["answers"] = [
            {"at": "main/chapter3:10.0", "pick": ["No.001*", "海"]},
            {"at": "main/chapter3:10.0", "pick": ["No.003*", "山"]},
            {"at": "main/chapter3:20.0", "pick": ["No.002*", "空"]},
        ]
        run.flow = FlowTracker(parse_flows(doc["flow"]))
        for n, line in enumerate(lines):
            _line(s, st, line, f"本文{n}")
        slots = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(3)]
        _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
        st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "No.002", f"{SLOT}#2": "No.003"})
        _weights(s, st)
        return s._answer_options({SLOT, f"{SLOT}#1", f"{SLOT}#2"}, {})

    assert ask("main/chapter3:10.0") == {SLOT, f"{SLOT}#2"}  # 同じ行に書いた正解はどちらも使う
    assert ask("main/chapter3:10.0", "main/chapter3:15.0", "main/chapter3:20.0") == {f"{SLOT}#1"}
    # 質問の行のあとに本文が少し続いても（外れへの返事など）、その質問の正解のまま
    assert ask("main/chapter3:10.0", "main/chapter3:11.0") == {SLOT, f"{SLOT}#2"}


EXHAUST = """
[[flow]]
name = "質問に言葉で答える"
start = { screen = "AlbumUI", by = "game" }
avoid = ["WordUI/ReturnButton"]
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*", note = "思い出を選ぶ" },
  { screen = "EpisodeUI", press = "ShowWordsButton", note = "言葉を選ぶ" },
  { screen = "WordListUI", press = "WordSlot*", note = "言葉を選ぶ" },
  { screen = "WordUI", press = "AnswerButton", note = "この言葉で答える" },
  { screen = "AnswerDialogUI", press = "Accept", note = "答えを決める" },
]
"""


def test_exhausted_note_is_dropped_when_the_question_is_solved_later():
    # 「すべて試しても先に進めなかった」と書いたあと、同じランでその質問に正解したら、記録に出さない
    # （選べるものの文字を読めないうちに書き、そのすぐあとに正解したのに「要確認」に出た）
    s, st, run = _answer_session({"wrong_answer_prob": 0.0})
    for text, cid in (("はい", "a"), ("いいえ", "b")):
        _ask_yes_no(s, st, "main/s2:10")  # プロファイルに正解のない質問
        _weights(s, st)
        _choose(s, run, text, cid)
        _feed(st, "choices_done")
    _ask_yes_no(s, st, "main/s2:10")
    _weights(s, st)
    assert any("すべて試しても" in n for n in run.flow.summary())
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"main/s2:{20 + n}", "つづき")
    _ask_yes_no(s, st, "main/s2:40")  # 別の質問に着いた: 前の答えで先へ進めた
    _weights(s, st)
    assert not any("すべて試しても" in n for n in run.flow.summary())


def test_exhausted_question_answers_again_then_gives_up():
    # 試せる組み合わせ（思い出 1 つ・言葉 1 つ）をすべて試した質問で、言葉を選ぶ → 「この言葉で答える」の
    # 画面で、選んでいる思い出の枝を試し終えたとして一覧へ戻るボタンを優先し、言葉を選び直す、を 3 時間 15 分くり返した。
    # ほかに道がなければ戻らずに答え直し、選び直しが flow_exhausted_picks 回に届いたら、その質問をあきらめる
    s, st, run, _ = _session({"flow_exhausted_picks": 4})
    run.flow = FlowTracker(parse_flows(tomllib.loads(EXHAUST)["flow"]))
    tr = run.flow
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    slot, frag = "AlbumUI/AlbumSlot (Clone)", "WordListUI/WordSlot(Clone)"
    word_ui = [{"name": "AnswerButton", "rect": [0.5, 0.6, 0.7, 0.7]}, {"name": "ReturnButton", "rect": [0.1, 0.9, 0.2, 0.95]}]

    def ask():
        _feed(st, "line", line_id="main/s3:40.0", text="どこだって？")
        _only(st, "AlbumUI", [LIST[0]])

    def to_word_ui():
        _press(s, st, run, slot)
        _only(st, "EpisodeUI", SUMMARY)
        _press(s, st, run, "EpisodeUI/ShowWordsButton")
        _only(st, "WordListUI", [FRAGS[0]])
        _press(s, st, run, frag)
        _only(st, "WordUI", word_ui)
        return _weights(s, st)

    ask()
    _weights(s, st)
    to_word_ui()
    _press(s, st, run, "WordUI/AnswerButton")
    _only(st, "AnswerDialogUI", [{"name": "Accept", "rect": [0.5, 0.6, 0.7, 0.7]}])
    _press(s, st, run, "AnswerDialogUI/Accept")
    ask()  # 外れて同じ質問に戻った: 組み合わせはもうない
    _weights(s, st)
    assert tr.all_spent()
    w = to_word_ui()
    assert any("試せる組み合わせ（1 通り）をすべて試しても" in e for e in tr.events)
    # 戻らずに答える（前は一覧へ戻るボタンを優先していた）
    assert w["click WordUI/AnswerButton"] == click * k
    assert w["click WordUI/ReturnButton"] < click
    # 一覧へ戻って選び直すのが続いても、上限であきらめる
    while tr.active is not None and tr.exhausted_picks[tr.ctx] < 4:
        _only(st, "WordListUI", [FRAGS[0]])
        _press(s, st, run, frag)
        _only(st, "WordUI", word_ui)
    w = _weights(s, st)
    assert tr.active is None and tr.ctx in tr.abandoned
    assert w["click WordUI/AnswerButton"] == click and w["click WordUI/ReturnButton"] == click
    assert any("流れに沿うのをやめた" in e for e in tr.events)
    # 同じ質問に戻っても、流れは始めない
    ask()
    _weights(s, st)
    assert tr.active is None
    # 開示の状態が変わったら（流れの外でセーブの画面からロードした）、もう一度流れに沿う
    s._save_screen_last = True
    s.on_event(Event("game", "load", {"slot": "GameSave004", "phase": "start"}, 0))
    _weights(s, st)
    assert tr.active is not None and not tr.abandoned



def test_question_time_cap_switches_to_explore():
    """1 つの質問で流れに沿った時間が flow_question_max_sec を超えたら、このランではその質問の流れに沿わず、
    「画面を見て回る」に変える（思い出を読むたびに言葉が増え、1 つの質問で 194 分答え続けた）。"""
    s, st, run, events = _session({"flow_question_max_sec": 60.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(EXHAUST)["flow"]))
    run.intent = "progress"
    tr = run.flow

    def ask():
        _feed(st, "line", line_id="main/s3:40.0", text="どこだって？")
        _only(st, "AlbumUI", [LIST[0]])

    ask()
    for t in range(0, 60, 5):
        _weights(s, st, float(t))
        assert tr.active is not None
    _weights(s, st, 100.0)  # 止まっていたあいだ（flow_idle_sec より長い間）は数えない
    assert tr.active is not None and tr.question_sec[tr.ctx] == 55.0
    _weights(s, st, 105.0)
    q = ("質問に言葉で答える", "main/s3:40.0")
    assert tr.active is None and q in tr.timed_out
    assert run.intent == "explore" and run.rest_until == 105.0 + FUZZ_DEFAULTS["flow_question_rest_sec"]
    assert any(e.kind == "intent" and e.data["intent"] == "explore" for e in events)
    assert any("しばらくこの質問から離れ" in e for e in tr.events)
    # 離れているあいだは、開示の状態が変わっても（ロードした）、同じ質問に着いても（起動し直して「本編を進める」を選んだ）、
    # 流れは始めずに「画面を見て回る」にする
    s.on_event(Event("game", "load", {"slot": "GameSave004", "phase": "start"}, 0))
    run.intent = "progress"
    ask()
    _weights(s, st, 200.0)
    assert tr.active is None and run.intent == "explore"
    # 離れる時間が過ぎたら「本編を進める」に戻し、その質問にもう一度答える
    _weights(s, st, run.rest_until)
    assert run.intent == "progress" and run.rest_until is None and not tr.timed_out
    ask()
    _weights(s, st, run.rest_until or 2000.0)
    assert tr.active is not None and tr.ctx == q


STUCK = """
[[flow]]
name = "質問に答える"
start = { screen = "WordListUI", by = "game" }
steps = [
  { screen = "WordListUI", press = "WordSlot*" },
  { screen = "WordUI", press = "AnswerButton" },
  { screen = "AnswerDialogUI", press = "Accept" },
]
"""


def test_flow_gives_up_when_entering_the_same_step_again_and_again():
    # 「この言葉で答える」が押しても届かず（画面の外）、言葉を選ぶ → 答える画面 → 戻る、を 1834 回
    # くり返した。同じ選び方で同じ手順に入り直し続けたら、その質問をあきらめる
    tracker = FlowTracker(parse_flows(tomllib.loads(STUCK)["flow"]))
    st = GameState()
    _feed(st, "line", line_id="main/s1:5", text="どれ？")
    _feed(st, "menu", name="WordListUI", modal=True, buttons=FRAGS)

    def around() -> None:
        assert tracker.update(st, {}, 0, 10, step_retries=3) is not None  # 言葉の一覧（手順 1）
        tracker.pressed("WordListUI/WordSlot(Clone)", "WordSlot(Clone)", True)
        _feed(st, "menu", name="WordUI", modal=True, buttons=[{"name": "AnswerButton", "rect": [0.3, 0.8, 0.9, 0.9]}])
        tracker.update(st, {}, 0, 10, step_retries=3)  # 答える画面（手順 2）に入る
        _feed(st, "menu_close", name="WordUI")  # 答えるボタンが届かず、Esc で一覧へ戻った

    for _ in range(3):
        around()
        assert tracker.active is not None
    around()
    assert tracker.active is None and ("質問に答える", "main/s1:5") in tracker.abandoned
    assert any("手順 2" in e and "3 回入っても" in e for e in tracker.events)
    # あきらめた質問では、流れを始め直さない
    assert tracker.update(st, {}, 0, 10, step_retries=3) is None


def test_flow_step_entries_reset_when_moving_on():
    # 先の手順へ進めたら数え直す（答えて外れ、同じ組み合わせを選び直すのは、手順の入り直しとしては数えない）
    tracker = FlowTracker(parse_flows(tomllib.loads(STUCK)["flow"]))
    st = GameState()
    _feed(st, "line", line_id="main/s1:5", text="どれ？")
    _feed(st, "menu", name="WordListUI", modal=True, buttons=FRAGS)
    for _ in range(5):
        tracker.update(st, {}, 0, 10, step_retries=2)
        tracker.pressed("WordListUI/WordSlot(Clone)", "WordSlot(Clone)", True)
        _feed(st, "menu", name="WordUI", modal=True, buttons=[{"name": "AnswerButton", "rect": [0.3, 0.8, 0.9, 0.9]}])
        tracker.update(st, {}, 0, 10, step_retries=2)
        _feed(st, "menu", name="AnswerDialogUI", modal=True, buttons=[{"name": "Accept", "rect": [0.4, 0.6, 0.6, 0.7]}])
        tracker.update(st, {}, 0, 10, step_retries=2)  # 手順 3 へ進めた
        tracker.pressed("AnswerDialogUI/Accept", "Accept", True)  # 答えた（外れて、同じ質問に戻る）
        _feed(st, "menu_close", name="AnswerDialogUI")
        _feed(st, "menu_close", name="WordUI")
    assert not tracker.abandoned


def test_load_restores_the_line_of_the_save():
    # 思い出から質問の画面に戻るロードでは本文が出ない。セーブしたときの本文の行に戻し、質問をその行で数えて、
    # プロファイルの正解と照らし合わせる（思い出の最後の行を質問の行として数え、正解が使えなかった）
    s, st, run, _ = _session({"wrong_answer_prob": 0.0})
    doc = tomllib.loads(ONCE_PROFILE)
    doc["flow"][0]["answers"] = [{"at": "main/chapter2_04:323.0", "pick": ["No.002*", "空"]}]
    run.flow = FlowTracker(parse_flows(doc["flow"]))

    def game(kind, **d):
        ev = Event("game", kind, d, 0)
        st.feed(ev)
        s.on_event(ev)

    _line(s, st, "main/chapter2_04:323.0", "どこだっけ？")
    game("save", slot="Return", type="Normal", phase="start")
    game("save", slot="Return", type="Normal", phase="end")
    for i in range(FUZZ_DEFAULTS["ai_context_lines"] + 2):
        _line(s, st, f"episodes/ep1:{10 + i}.0", f"思い出の {i} 行目")
    game("load", slot="Return", type="Normal", phase="start")
    assert st.line["line_id"] == f"episodes/ep1:{10 + FUZZ_DEFAULTS['ai_context_lines'] + 1}.0"
    game("load", slot="Return", type="Normal", phase="end")
    assert st.line["line_id"] == "main/chapter2_04:323.0" and st.line_restored
    assert list(run.line_ids)[-1] == "main/chapter2_04:323.0" and run.lines[-1] == "どこだっけ？"
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    _weights(s, st)
    assert run.flow.ctx == ("質問に言葉で答える", "main/chapter2_04:323.0")
    assert run.ctx_answers[run.flow.ctx]
    # セーブしていないスロットのロードでは、行を変えない
    _line(s, st, "episodes/ep1:30.0", "別の行")
    game("load", slot="Other", type="Normal", phase="start")
    game("load", slot="Other", type="Normal", phase="end")
    assert st.line["line_id"] == "episodes/ep1:30.0" and not st.line_restored


def _known_answer_question(pick):
    """思い出の一覧で、正解の pick を書いた質問に着いたところ（要約を閉じるボタンは流れから外れる操作）。"""
    s, st, run, _ = _session({"wrong_answer_prob": 0.0})
    doc = tomllib.loads(ONCE_PROFILE)
    doc["flow"][0]["avoid"] = ["EpisodeUI/CloseEpisodeButton"]
    doc["flow"][0]["answers"] = [{"at": "main/chapter2_04:3*", "pick": pick}]
    run.flow = FlowTracker(parse_flows(doc["flow"]))
    slots = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(3)]
    _line(s, st, "main/chapter2_04:323.0", "どこだっけ？")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "No.002", f"{SLOT}#2": "No.003"})
    _weights(s, st)
    return s, st, run


def test_picking_off_the_known_answer_goes_back_to_pick_again():
    # 正解の思い出が見えていたのに、ふだんの操作で別の思い出を押した: そのまま答えに進まず、要約を閉じて選び直す
    # （正解へ向かう途中で別の思い出を押し、その思い出の言葉で答えた）
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _known_answer_question(["No.002*", "空"])
    run.flow.pressed(f"{SLOT}#2", "AlbumSlot (Clone)", True)
    _only(st, "EpisodeUI", SUMMARY)
    w = _weights(s, st)
    assert w["click EpisodeUI/CloseEpisodeButton"] == click * k
    assert w["click EpisodeUI/ReadEpisodeButton"] < click * k and w["click EpisodeUI/ShowWordsButton"] < click * k
    assert any("正解に沿う `No.002` が見えていたのに `No.003` を選んでいた" in n for n in run.notes)
    # 正解の思い出を選んでいれば、そのまま進める
    s, st, run = _known_answer_question(["No.002*", "空"])
    run.flow.pressed(f"{SLOT}#1", "AlbumSlot (Clone)", True)
    _only(st, "EpisodeUI", SUMMARY)
    w = _weights(s, st)
    assert w["click EpisodeUI/ReadEpisodeButton"] == click * k
    assert w["click EpisodeUI/CloseEpisodeButton"] < click * k
    assert not any("正解に沿う" in n for n in run.notes)


def test_picking_by_enter_on_the_focused_slot_counts_as_picking_it():
    # 一覧の思い出を、フォーカスがあるところで Enter を押して選んだ。押したボタンのない操作でも、フォーカスのあった
    # 思い出を選んだとする（選んだ思い出が答えの並びに入らず、正解の思い出の言葉で答えたのを外れのはずの答えと記録した）
    def enter(focus):
        s, st, run = _known_answer_question(["No.002*", "空"])
        mouse = _Mouse()
        mouse.key = lambda name: _only(st, "EpisodeUI", SUMMARY)  # Enter で要約が開く
        s.pointer.driver = mouse
        _feed(st, "resolution", w=2000, h=1000)
        if focus is not None:
            _feed(st, "selected", menu="AlbumUI", name="AlbumSlot (Clone)", nth=focus)
        asyncio.run(s._normal(Op("key", arg="enter"), "modal:AlbumUI", False))
        return run.flow.path

    assert enter(1) == [f"{SLOT}#1"]
    assert enter(None) == []  # フォーカスが分からなければ、何も選んでいない


def test_known_answer_answered_earlier_in_the_run_is_not_spent():
    # ランの序盤に正しく答えた質問へ、何時間もあとに戻った。正解の組み合わせは試し終えた枝として覚えていたので、
    # 正解の言葉を選ぶ手順では選び（正解は試し終えた枝でも選ぶ）、その先の手順では試し終えたとして戻る、を
    # くり返して流れから外れ、1 時間進めなかった。正解に沿う枝は、このランで外れと判定されていなければ試し終えたとしない
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _known_answer_question(["No.002*", "空"])
    run.flow.pressed(f"{SLOT}#1", "AlbumSlot (Clone)", True)
    tr = run.flow
    tr.options[(tr.ctx, (f"{SLOT}#1",))] = {FRAG}
    tr.leaves.add((tr.ctx, (f"{SLOT}#1", FRAG)))  # 序盤に答えた
    assert tr.spent()
    _only(st, "EpisodeUI", SUMMARY)
    w = _weights(s, st)
    assert w["click EpisodeUI/ReadEpisodeButton"] == click * k
    assert w["click EpisodeUI/CloseEpisodeButton"] < click * k
    # このランで外れと判定された正解（プロファイルの正解が古いなど）なら、これまでどおり戻る
    tr.wrong_now.add((tr.ctx, (f"{SLOT}#1", FRAG)))
    w = _weights(s, st)
    assert w["click EpisodeUI/CloseEpisodeButton"] == click * k


def test_picking_another_while_the_known_answer_is_not_shown_goes_on():
    # 正解の思い出がまだ一覧にない（伏せ字・まだ開示されていない）: ほかの思い出を選んでも、外れとみなさず進める
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run = _known_answer_question(["No.009*", "空"])
    run.flow.pressed(f"{SLOT}#2", "AlbumSlot (Clone)", True)
    _only(st, "EpisodeUI", SUMMARY)
    w = _weights(s, st)
    assert w["click EpisodeUI/ReadEpisodeButton"] == click * k
    assert not run.answer_seen


NO_BUTTON_PROFILE = """
[[flow]]
name = "質問に言葉で答える"
start = { screen = "AlbumUI", by = "game" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*", note = "開示済みの思い出を選ぶ" },
  { screen = "EpisodeUI", press = "ShowWordsButton", note = "言葉を選ぶ" },
  { screen = "WordListUI", press = "WordSlot*", note = "開示済みの言葉を選ぶ" },
  { screen = "WordUI", press = "AnswerButton", note = "この言葉で答える" },
]
"""
RETURN = {"name": "ReturnButton", "rect": [0.07, 0.9, 0.13, 0.95]}
ANSWER = {"name": "AnswerButton", "rect": [0.4, 0.8, 0.6, 0.85]}


def _to_word(word_buttons):
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(NO_BUTTON_PROFILE)["flow"]))
    _line(s, st, "main/s6:70", "ねぇ、どこだって？")
    _only(st, "AlbumUI", LIST)
    _press(s, st, run, SLOT)
    _only(st, "EpisodeUI", SUMMARY)
    _press(s, st, run, "EpisodeUI/ShowWordsButton")
    _only(st, "WordListUI", [*FRAGS, RETURN])
    _press(s, st, run, FRAG)
    _only(st, "WordUI", word_buttons)
    return s, st, run, _weights(s, st)


def test_answer_button_missing_means_not_a_question():
    # 言葉の画面に答えるボタンがない（ゲームが思い出を読ませるために一覧を開いた場面）: 言葉ごとに行き止まりと数えず、
    # この場面では流れに沿うのをやめる（言葉を 6 つ選んでは戻り、「すべて試しても先に進めなかった」と書いた）
    s, st, run, w = _to_word([RETURN])
    ctx = ("質問に言葉で答える", "main/s6:70")
    assert run.flow.active is None and ctx in run.flow.abandoned
    assert not any(c == ctx for c, _p in run.flow.leaves)
    assert any("ボタンが画面になかったので、答える場面ではないとみなし" in e for e in run.flow.events)
    assert not any("すべて試しても" in e or "可能性" in e for e in run.flow.events)
    # 答えるボタンがあれば、これまでどおり押す
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run, w = _to_word([RETURN, ANSWER])
    assert run.flow.active is not None and run.flow.index == 3
    assert w["click WordUI/AnswerButton"] == click * k
    # 画面がまだボタンを並べていない（ボタンが 1 つもない）ときは、ないとみなさない
    s, st, run, w = _to_word([])
    assert run.flow.active is not None and not run.flow.abandoned


def test_deliberate_wrong_answer_may_use_a_combination_known_to_be_wrong():
    # わざと外れを答えるとき、選んだ思い出の言葉がどれも外れと分かっていても、試し終えたとは書かず、戻らずに答える
    # （正解が分かっている質問で「すべて試しても先に進めなかった」と書き、言葉を選んでは戻るのを
    # 1 分半続けた）
    k, click = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["weights"]["click"]
    s, st, run, _ = _session({"wrong_answer_prob": 1.0})
    doc = tomllib.loads(TRIAL)
    doc["flow"][0]["answers"] = [{"at": "main/s6:7*", "pick": ["No.002*", "空"]}]
    run.flow = FlowTracker(parse_flows(doc["flow"]))
    ctx = ("質問に答える", "main/s6:70")
    run.flow.remember({(ctx, (SLOT, FRAG)), (ctx, (SLOT, f"{FRAG}#1"))})  # 前のランまでに外れと分かっていた
    _feed(st, "scene", name="main/s6")
    _line(s, st, "main/s6:70", "ねぇ、どこだって？")
    _only(st, "AlbumUI", LIST)
    st.set_read_text({SLOT: "No.001", f"{SLOT}#1": "No.002", f"{SLOT}#2": "No.003"})
    _press(s, st, run, SLOT)
    assert run.wrong_left[ctx] > 0
    _only(st, "EpisodeUI", SUMMARY)
    _weights(s, st)
    run.flow.pressed("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", True)
    run.flow.index = 3
    _press(s, st, run, "EpisodeUI/ShowWordsButton")
    _only(st, "WordListUI", FRAGS)
    st.set_read_text({FRAG: "海", f"{FRAG}#1": "山"})
    w = _press(s, st, run, FRAG)
    assert max(w[f"click {FRAG}"], w[f"click {FRAG}#1"]) == click * k
    _only(st, "AnswerDialogUI", [{"name": "Accept", "rect": [0.5, 0.6, 0.7, 0.7]}])
    w = _weights(s, st)
    assert w["click AnswerDialogUI/Accept"] == click * k
    assert not any("すべて試しても" in e for e in run.flow.events)


def test_flow_ending_with_reading_completes_when_loaded_back_to_the_story():
    # 思い出を読み終えると、ゲームがロードで本編の質問の位置（@stop）に戻り、一覧と要約を開き直す。
    # Naninovel はスクリプトの再生位置だけを戻してコマンドを実行しないので、パッケージ 0.16.0 までは scene を出さず、
    # 最後の手順（思い出のスクリプトで本文を送る）の条件から外れなかった。流れは前の手順（この思い出を読む）へ戻り、
    # 思い出を読み直し続けた。パッケージ 0.17.0 からは、ロードを終えたときに戻った先のスクリプトを scene で出す
    flows = parse_flows(tomllib.loads("""
[[flow]]
name = "思い出を読む"
start = { screen = "AlbumUI", by = "harness" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*" },
  { screen = "EpisodeUI", press = "ReadEpisodeButton" },
  { scene = "episodes/*", advance = true },
]
""")["flow"])
    tracker = FlowTracker(flows)
    st = GameState()
    opened = {"AlbumUI": "QuickMenuUI/ToAlbum"}
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    tracker.update(st, opened, 0, 10)
    tracker.pressed("AlbumUI/AlbumSlot (Clone)", "AlbumSlot (Clone)", True)
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    assert tracker.update(st, opened, 1, 10).press == ("ReadEpisodeButton",)
    tracker.pressed("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", True)
    for m in ("EpisodeUI", "AlbumUI"):
        _feed(st, "menu_close", name=m)
    _feed(st, "scene", name="episodes/m1")
    _feed(st, "menu", name="EpisodePlaying", modal=False, buttons=[])
    _feed(st, "line", line_id="episodes/m1:1", text="a")
    assert tracker.update(st, {}, 2, 10).advance
    # 読み終えて、ゲームがロードで本編に戻り、一覧と要約を開き直した
    _feed(st, "menu_close", name="EpisodePlaying")
    _feed(st, "load", slot="Return", phase="start")
    _feed(st, "load", slot="Return", phase="end")
    _feed(st, "scene", name="main/s2")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    _feed(st, "menu", name="EpisodeUI", modal=True, buttons=SUMMARY)
    assert tracker.update(st, {}, 3, 10) is None
    assert tracker.active is None and tracker.stats["思い出を読む"].completed == 1


def test_press_answer_completes_the_question():
    # 何も選ばずに閉じるのが正解の質問（answers の press）で閉じるボタンを押しても、答えたとしなかった。
    # 流れが続いたまま、すぐあとの別の質問の一覧が開き、前の質問のつもりで閉じるボタンを押し続けた（ゲームは同じ質問に戻る）
    import asyncio

    from yomawari.fuzz.ops import Op

    from .test_looks import _Mouse

    s, st, run, events = _session({"wrong_answer_prob": 0.0})
    doc = tomllib.loads(PROFILE)
    doc["flow"][0]["answers"] = [
        {"at": "main/s6:10.0", "press": "AlbumUI/SelectButton"},
        {"at": "main/s6:30.0", "pick": ["No.002*", "空"]},
    ]
    run.flow = FlowTracker(parse_flows(doc["flow"]))
    st.feed(Event("game", "resolution", {"w": 2000, "h": 1000}, 0))
    s.pointer = Pointer(FakeWindows(WindowInfo(1, ScreenRect(0, 0, 1000, 500), True), front=1), _Mouse(), 1, st,
                        activate_wait=0)
    s.pointer.driver.click = lambda *a, **k: _feed(st, "menu_close", name="AlbumUI")  # 押すと一覧が閉じる
    k, low = FUZZ_DEFAULTS["flow_factor"], FUZZ_DEFAULTS["flow_avoid_factor"]
    click = FUZZ_DEFAULTS["weights"]["click"]
    texts = {SLOT: "No.001 教室", f"{SLOT}#1": "No.002 屋上"}

    _line(s, st, "main/s6:10.0", "あの時、何と答えたっけ")
    _only(st, "AlbumUI", LIST[:2] + LIST[3:])
    st.set_read_text(texts)
    assert _weights(s, st)["click AlbumUI/SelectButton"] == click * k
    close = next(t for t in st.targets() if t.name == "SelectButton")
    asyncio.run(s._normal(Op("click", close), "modal:AlbumUI", False))
    assert run.flow.active is None  # 答えた
    assert [e.data["picked"] for e in events if e.kind == "answer"] == [["AlbumUI/SelectButton"]]
    assert [e.data["follows"] for e in events if e.kind == "answer"] == [True]

    # すぐあとの別の質問: 前の質問の閉じるボタンではなく、この質問の正解の思い出を選ぶ
    _line(s, st, "main/s6:20.0", "そうだ、何も言わなかった")
    _line(s, st, "main/s6:30.0", "あれは、確か……")
    _only(st, "AlbumUI", LIST[:2] + LIST[3:])
    st.set_read_text(texts)
    w = _weights(s, st)
    assert run.flow.ctx == ("質問に答える", "main/s6:30.0")
    assert w["click AlbumUI/SelectButton"] == pytest.approx(click * low)
    assert w[f"click {SLOT}#1"] == click * k
    assert run.flow.right == {(("質問に答える", "main/s6:10.0"), ("AlbumUI/SelectButton",))}


def test_read_flow_picks_an_unread_memory_before_read_ones():
    # 質問の流れで読んだ思い出を、「思い出を読む」で選び直すと、「この思い出を読む」は後回しにするので読まずに流れが切れる。
    # 同じ思い出を選び直しては言葉の一覧を見て戻る、を 32 分くり返した。まだ読んでいない思い出を目標にする
    profile = PROFILE.replace('{ screen = "EpisodeUI", press = "ReadEpisodeButton", note = "思い出を読む" }',
                              '{ screen = "EpisodeUI", press = "ReadEpisodeButton", once = true, note = "思い出を読む" }')
    profile += """
[[flow]]
name = "思い出を読む"
start = { screen = "AlbumUI", by = "harness" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*", note = "選ぶ" },
  { screen = "EpisodeUI", press = "ReadEpisodeButton", note = "読む" },
]
"""
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(profile)["flow"]))
    read = ("EpisodeUI/ReadEpisodeButton", "ReadEpisodeButton", None)
    for slot in ("AlbumUI/AlbumSlot (Clone)", "AlbumUI/AlbumSlot (Clone)#1"):  # 2 つは読んだ
        run.flow.seen(slot, "AlbumSlot (Clone)", None)
        run.flow.seen(*read)
    run.opened_by["AlbumUI"] = "QuickMenuUI/ToAlbum"
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    cands = normal_candidates(st, Guard({}), s.cfg["weights"], False)
    ops = {op.label: op for op in s._apply_flow(cands, 0.0)}
    assert run.flow.active is not None and run.flow.active.name == "思い出を読む"
    goal = next(op for op in ops.values() if op.goal is not None)
    assert goal.target.label == "AlbumUI/AlbumSlot (Clone)#2"


READING = """
[[flow]]
name = "思い出を読む"
start = { screen = "AlbumUI", by = "harness" }
steps = [
  { screen = "AlbumUI", press = "AlbumSlot*", note = "思い出を選ぶ" },
  { scene = "episodes/*", advance = true, note = "最後まで読む" },
]
answers = [
  { at = ["ending/bad:1.0", "ending/bad:9.0"], pick = ["No.002*"], note = "輪を抜けるのに読む 1" },
  { at = ["ending/bad:1.0", "ending/bad:9.0"], pick = ["No.003*"], note = "輪を抜けるのに読む 2" },
]
"""
MENU = [{"name": "ToAlbum", "rect": [0.1, 0.1, 0.3, 0.2]}, {"name": "ToSave", "rect": [0.1, 0.3, 0.3, 0.4]}]


def test_reading_answers_are_read_one_by_one_while_in_the_loop():
    # 条件を満たすまで自動でバッドエンドに戻すゲーム: プロファイルに書いた、輪を抜けるのに読む思い出を、ハーネスが開いた
    # 一覧から 1 つずつ読みに行く（同じバッドエンドを 98 分くり返し、読む必要のある思い出を最後まで読まなかった）
    s, st, run, _ = _session({"wrong_answer_prob": 1.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(READING)["flow"]))
    run.intent = "explore"  # 輪に入って「画面を見て回る」にしたあと
    click, k = FUZZ_DEFAULTS["weights"]["click"], FUZZ_DEFAULTS["read_answer_factor"]

    def reading_weights():
        cands = normal_candidates(st, Guard({}), s.cfg["weights"], False)
        return {op.label: op.weight for op in s._apply_reading(s._apply_flow(cands, 0.0))}

    # 一覧の開き方を覚えていなければ、何もしない
    _line(s, st, "ending/bad:9.0", "なんだったっけ。")
    _feed(st, "menu", name="MenuUI", modal=True, buttons=MENU)
    assert reading_weights()["click MenuUI/ToAlbum"] == click
    # 前にハーネスが一覧を開いた操作の並びを覚えていれば、それを押しにいく
    run.experience.screen_routes["AlbumUI"] = ["right_click", "MenuUI/ToAlbum"]
    w = reading_weights()
    assert w["click MenuUI/ToAlbum"] == click * k and w["click MenuUI/ToSave"] == click
    # 直近の本文の行が at に当たらなければ、読みに行かない
    _line(s, st, "main/s1:1.0", "a")
    s.cfg["ai_context_lines"] = 1
    assert reading_weights()["click MenuUI/ToAlbum"] == click
    _line(s, st, "ending/bad:1.0", "……")

    # 一覧を開いた: まだ読んでいない正解の思い出を選ぶ（わざと外れを選ばない）
    slots = [{"name": "AlbumSlot (Clone)", "rect": [0.1 + 0.2 * i, 0.3, 0.25 + 0.2 * i, 0.5]} for i in range(3)]
    _feed(st, "menu_close", name="MenuUI")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
    run.opened_by["AlbumUI"] = "MenuUI/ToAlbum"
    st.set_read_text({SLOT: "No.001 教室", f"{SLOT}#1": "No.002 屋上", f"{SLOT}#2": "No.003 公園"})
    w = reading_weights()
    assert run.flow.active is not None and run.wrong_left.get(run.flow.ctx, 0) == 0
    goal = [o for o in (f"click {SLOT}#1", f"click {SLOT}#2") if w[o] == click * FUZZ_DEFAULTS["flow_factor"]]
    assert len(goal) == 1 and w[f"click {SLOT}"] < click  # 目標はどちらかの正解の思い出（外れの思い出は選ばない）

    # No.002 を最後まで読んだ: 読んだものとして覚え、次は No.003 だけを選ぶ
    run.flow.pressed(f"{SLOT}#1", "AlbumSlot (Clone)", True)
    _feed(st, "menu_close", name="AlbumUI")
    _feed(st, "scene", name="episodes/m2")
    reading_weights()
    _feed(st, "scene", name="ending/bad")
    reading_weights()
    assert [a.note for a in run.answers_read] == ["輪を抜けるのに読む 1"]
    assert any("輪を抜けるのに読む 1" in n and "最後まで読んだ" in n for n in run.notes)
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=slots)
    run.opened_by["AlbumUI"] = "MenuUI/ToAlbum"
    w = reading_weights()
    assert w[f"click {SLOT}#2"] == click * FUZZ_DEFAULTS["flow_factor"] and w[f"click {SLOT}#1"] < click

    # どちらも読んだら、もう読みに行かない（「画面を見て回る」のあいだは流れにも沿わない）
    run.answers_read |= set(run.flow.flows[0].answers)
    _feed(st, "menu_close", name="AlbumUI")
    run.flow.active = None
    _feed(st, "menu", name="MenuUI", modal=True, buttons=MENU)
    assert s._reading_due() is None and reading_weights()["click MenuUI/ToAlbum"] == click


def test_screen_reopened_by_loading_the_save_keeps_the_harness_as_opener():
    # ハーネスが開いた一覧から思い出を読み、ゲームがセーブをロードして一覧に戻した。ゲームが開いた一覧として質問の流れを
    # 始めず、ハーネスが開いた一覧として「思い出を読む」を続ける（輪を抜けるのに読む思い出の代わりに、関係のない
    # 思い出を読んだ）
    profile = PROFILE + READING
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(profile)["flow"]))

    def game(kind, **d):
        ev = Event("game", kind, d, 0)
        st.feed(ev)
        s.on_event(ev)

    def started():
        s._apply_flow(normal_candidates(st, Guard({}), s.cfg["weights"], False), 0.0)
        return run.flow.active.name if run.flow.active is not None else None

    _line(s, st, "ending/bad:1.0", "……")
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    run.opened_by["AlbumUI"] = "MenuUI/ToAlbum"
    assert started() == "思い出を読む"
    game("save", slot="EpisodeReturn", phase="start")
    game("menu_close", name="AlbumUI")
    game("scene", name="episodes/m2")
    s._sync_lists()
    run.flow.active = None
    assert "AlbumUI" not in run.opened_by
    # 読み終えて、ゲームがセーブをロードし、一覧を開き直した
    game("load", slot="EpisodeReturn", phase="start")
    game("scene", name="ending/bad")
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    assert run.opened_by.get("AlbumUI") == "MenuUI/ToAlbum"
    assert started() == "思い出を読む"

    # 本文が出たあとに開いた一覧や、ハーネスが開いていなかったときのセーブのロードでは、ゲームが開いた一覧のまま
    game("menu_close", name="AlbumUI")
    s._sync_lists()
    run.flow.active = None
    game("load", slot="EpisodeReturn", phase="start")
    _line(s, st, "ending/bad:1.0", "……")
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    assert "AlbumUI" not in run.opened_by
    game("menu_close", name="AlbumUI")
    s._sync_lists()
    game("save", slot="GameSave001", phase="start")
    game("load", slot="GameSave001", phase="start")
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    assert "AlbumUI" not in run.opened_by

    # 読みに行くものが残っていなければ、「思い出を読む」は始めない（思い出から戻るたびに「思い出を読む」が始まり、
    # 読んだことのある思い出を続けて読んだ）。ゲームが開いた一覧としても扱わず、質問の流れも始めない（質問が出て
    # いないのに質問の流れを始め、答えるボタンのない画面で途切れたあと、読んだことのある思い出を続けて読んだ）
    game("menu_close", name="AlbumUI")
    s._sync_lists()
    run.answers_read |= set(next(f for f in run.flow.flows if f.name == "思い出を読む").answers)
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    run.opened_by["AlbumUI"] = "MenuUI/ToAlbum"
    game("save", slot="EpisodeReturn", phase="start")
    game("menu_close", name="AlbumUI")
    s._sync_lists()
    run.flow.active = None
    run.intent = "progress"  # 「画面を見て回る」のあいだは、質問の流れに沿わない（沿わないと、始めないことを確かめられない）
    game("load", slot="EpisodeReturn", phase="start")
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    assert run.opened_by.get("AlbumUI") == "MenuUI/ToAlbum"
    assert started() is None
    # 閉じたら忘れる。次にゲームが開いた一覧は、質問の流れを始める
    game("menu_close", name="AlbumUI")
    s._sync_lists()
    assert run.restored_idle == set()
    _line(s, st, "ending/bad:2.0", "どこだっけ？")
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    run.intent = "progress"  # 本文が出たので、目的を選び直していた
    assert started() == "質問に答える"


def test_loading_the_save_restores_recent_lines_for_reading_answers():
    # バッドエンドの質問の行から一覧を開いて長い思い出を読み、ゲームがセーブをロードしてバッドエンドに戻した。直近の本文が
    # 思い出の本文で埋まり、質問の行が見えなくなったので、読みに行くものは残っていないとした。開き直した一覧で
    # 「思い出を読む」を始めず、読む必要のある思い出が残っているのに、読んだことのある思い出を読み直して 21 分進めなかった。
    # セーブをロードしたら、直近の本文もセーブしたときに戻す
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(PROFILE + READING)["flow"]))
    run.intent = "progress"

    def game(kind, **d):
        ev = Event("game", kind, d, 0)
        st.feed(ev)
        s.on_event(ev)

    def started():
        s._apply_flow(normal_candidates(st, Guard({}), s.cfg["weights"], False), 0.0)
        return run.flow.active.name if run.flow.active is not None else None

    _line(s, st, "ending/bad:1.0", "……")
    _line(s, st, "ending/bad:5.0", "あの子は何を考えていたんだろう。")
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    run.opened_by["AlbumUI"] = "MenuUI/ToAlbum"
    assert started() == "思い出を読む"
    game("save", slot="EpisodeReturn", phase="start")
    game("save", slot="EpisodeReturn", phase="end")
    game("menu_close", name="AlbumUI")
    game("scene", name="episodes/m2")
    s._sync_lists()
    run.flow.active = None
    # 思い出を最後まで読んだ（直近の本文の行数より長い）。読んだ思い出は、読みに行くものではなかった
    for i in range(int(s.cfg["ai_context_lines"]) + 5):
        _line(s, st, f"episodes/m2:{i}.0", f"思い出の本文 {i}")
    # ゲームがセーブをロードしてバッドエンドに戻し、一覧を開き直した
    game("load", slot="EpisodeReturn", phase="start")
    game("load", slot="EpisodeReturn", phase="end")
    game("scene", name="ending/bad")
    assert list(run.line_ids)[-2:] == ["ending/bad:1.0", "ending/bad:5.0"]
    assert s._reading_due() is not None
    game("menu", name="AlbumUI", modal=True, buttons=LIST)
    assert run.restored_idle == set()
    assert started() == "思い出を読む"


def test_harness_opening_a_reading_start_screen_remembers_the_route(tmp_path):
    # ハーネスが開いた画面で始まる流れの始まりの画面を開いたら、その開き方を経験に覚える（読みに行くときに押しにいく）
    import asyncio

    from yomawari.fuzz.experience import Experience
    from yomawari.fuzz.ops import Op

    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(READING)["flow"]))
    run.experience = Experience(tmp_path / "exp.json")

    async def open_menu(op):
        _feed(st, "menu", name="MenuUI", modal=True, buttons=MENU)
        return True

    s._do = open_menu
    asyncio.run(s._normal(Op("right_click"), "reading", False))

    async def open_album(op):
        _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
        return True

    s._do = open_album
    target = {t.label: t for t in st.targets()}["MenuUI/ToAlbum"]
    asyncio.run(s._normal(Op("click", target), "modal:MenuUI", False))
    assert run.experience.screen_routes == {"AlbumUI": ["right_click", "MenuUI/ToAlbum"]}


def test_reading_route_head_is_not_pushed_under_a_modal_dialog():
    # 道順の先頭の右クリック・キーは、本文を読んでいる画面から外側の画面を開いた操作。ほかの modal な画面が手前に出ている
    # あいだは効かないので、優先しない（バッドエンドの確認のダイアログが開いたまま、右クリックを 35 分押し続けた）
    s, st, run, _ = _session()
    run.flow = FlowTracker(parse_flows(tomllib.loads(READING)["flow"]))
    run.intent = "explore"
    run.experience.screen_routes["AlbumUI"] = ["right_click", "MenuUI/ToAlbum"]
    k = FUZZ_DEFAULTS["read_answer_factor"]

    def right_click():
        cands = normal_candidates(st, Guard({}), s.cfg["weights"], False)
        base = next(op.weight for op in cands if op.label == "right_click")
        return next(op.weight for op in s._apply_reading(cands) if op.label == "right_click") / base

    _line(s, st, "ending/bad:9.0", "なんだったっけ。")
    assert right_click() == k
    _feed(st, "menu", name="ConfirmDialog", modal=True,
          buttons=[{"name": "Yes", "rect": [0.3, 0.5, 0.45, 0.6]}, {"name": "No", "rect": [0.55, 0.5, 0.7, 0.6]}])
    assert right_click() == 1.0
    # 道順の途中の画面（右クリックで開いた画面）が手前なら、その画面のボタンは優先する
    _feed(st, "menu_close", name="ConfirmDialog")
    _feed(st, "menu", name="MenuUI", modal=True, buttons=MENU)
    cands = normal_candidates(st, Guard({}), s.cfg["weights"], False)
    w = {op.label: op.weight for op in s._apply_reading(cands)}
    assert w["click MenuUI/ToAlbum"] == FUZZ_DEFAULTS["weights"]["click"] * k


def test_progress_reset_is_published_when_the_progress_is_swapped():
    # 起動し直した・タイトルに戻った・流れの外でセーブをロードしたら、progress_reset を出す（S-05 が数え直す）
    s, st, run, events = _session()
    s._forget_progress("起動し直した")
    s._forget_ledger("タイトルに戻った")
    assert [e.data["why"] for e in events if e.kind == "progress_reset"] == ["起動し直した", "タイトルに戻った"]


def _sent_back_session():
    s, st, run, events = _session({"ai_context_lines": 3, "wrong_answer_prob": 0.0})
    run.flow = FlowTracker(parse_flows(tomllib.loads(ANSWER_PROFILE.replace(
        'answers = [{ at = "main/s1:1*", pick = ["いいえ"], note = "いいえが正解" }]\n', ''))["flow"]))

    def scene(name):
        ev = Event("game", "scene", {"name": name}, 0)
        st.feed(ev)
        s.on_event(ev)

    for n in range(5):
        _line(s, st, f"main/s1:{n}", "前の章")
    scene("main/s2")
    for n in range(5):
        _line(s, st, f"main/s2:{n}", "この章")
    _ask_yes_no(s, st, "main/s2:10")
    _weights(s, st)
    _choose(s, run, "はい", "a")
    _feed(st, "choices_done")
    return s, st, run, events, scene


def test_game_sending_back_to_an_earlier_scene_question_is_reported():
    # 外れの選択肢からバッドエンドに入り、「シナリオに戻る」で別のバッドエンドを経て、前の章の質問まで戻された
    # （戻り先の設定の誤り）。正解と覚えず、went_back を出す（S-07）
    s, st, run, events, scene = _sent_back_session()
    q = ("選択肢で答える", "main/s2:10")
    scene("ending/bad1")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"ending/bad1:{n}", "バッドエンド")
    scene("ending/bad2")
    _line(s, st, "ending/bad2:1", "別のバッドエンド")
    scene("main/s1")
    _ask_yes_no(s, st, "main/s1:3")
    _weights(s, st)
    assert (q, ("はい",)) not in run.flow.right
    back = [e.data for e in events if e.kind == "went_back"]
    assert back == [{"flow": "選択肢で答える", "question": "main/s2:10", "picked": ["はい"], "back_to": "main/s1:3",
                     "scenes": ["ending/bad1", "ending/bad2", "main/s1"]}]

    from yomawari.detect.engine import Engine

    from .conftest import scaled_rules

    issues = Engine(scaled_rules(1.0)).feed(next(e for e in events if e.kind == "went_back"))
    assert [i.rule_id for i in issues] == ["S-07"]
    assert "main/s1:3" in issues[0].detail and "ending/bad2" in issues[0].detail
    assert issues[0].evidence["where"] == "main/s2:10"  # レポートの「場所」は答えた質問


def test_going_to_an_earlier_question_in_the_same_scene_or_a_new_scene_is_not_sent_back():
    # 同じ scene の前の質問に戻る（いくつかの質問をまとめて答え直させる作り）と、新しい scene の質問へ進むのは数えない
    # （同じ scene で前の行に戻ったのは巻き戻しとして、当たり外れも数えない）
    s, st, run, events, scene = _sent_back_session()
    _line(s, st, "main/s2:11", "つづき")
    _ask_yes_no(s, st, "main/s2:3")
    _weights(s, st)
    assert not [e for e in events if e.kind == "went_back"]
    s, st, run, events, scene = _sent_back_session()
    scene("main/s3")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"main/s3:{n}", "つづき")
    _ask_yes_no(s, st, "main/s3:10")
    _weights(s, st)
    assert (("選択肢で答える", "main/s2:10"), ("はい",)) in run.flow.right
    assert not [e for e in events if e.kind == "went_back"]


def test_question_shown_before_any_line_of_the_returned_scene_is_placed_in_that_scene():
    # バッドエンドから「シナリオに戻る」で質問の手前へ戻ると、本文より先に選択肢が出た。前の scene（バッドエンド）の
    # 行を質問の場所とし、答えたあと同じ scene の次の質問に着いたのを、前の場面の質問に戻されたとした（S-07）
    s, st, run, events, scene = _sent_back_session()
    scene("ending/bad1")
    for n in range(FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"ending/bad1:{n}", "バッドエンド")
    scene("main/s2")
    _feed(st, "command", name="stop", line_id="main/s2:9")
    _feed(st, "choices", items=YES_NO)
    _weights(s, st)
    assert run.flow.ctx == ("選択肢で答える", "main/s2:9")
    _choose(s, run, "いいえ", "b")
    _feed(st, "choices_done")
    for n in range(11, 11 + FUZZ_DEFAULTS["flow_retry_lines"] + 1):
        _line(s, st, f"main/s2:{n}", "つづき")
    _ask_yes_no(s, st, "main/s2:30")
    _weights(s, st)
    assert not [e for e in events if e.kind == "went_back"]


def test_menu_opened_late_by_right_click_is_the_first_step_of_the_route():
    # 右クリックのあと、ほかの変化で応答ありとした時点では右クリックメニューがまだ出ていなかった。メニューの開き方を
    # 覚えず、思い出の一覧を開く道順から右クリックが抜け、バッドエンドの輪で一覧を読みに行く操作を優先できなかった。
    # 右クリック・キーを押した直後に新しく開いた画面は、その操作で開いたとする
    s, st, run, _ = _session()
    s._opener = (time.monotonic(), "right_click")
    s.on_event(Event("game", "menu", {"name": "MenuUI", "modal": True, "buttons": MENU}, 0))
    assert run.opened_via["MenuUI"] == "right_click"
    run.opened_by["AlbumUI"] = "MenuUI/ToAlbum"
    assert s._route("AlbumUI") == ["right_click", "MenuUI/ToAlbum"]
    # 前から開いていた画面が出し直されただけなら、直前の右クリックで開いたとしない
    s, st, run, _ = _session()
    s.on_event(Event("game", "menu", {"name": "MenuUI", "modal": True, "buttons": MENU}, 0))
    s._opener = (time.monotonic(), "right_click")
    s.on_event(Event("game", "menu", {"name": "MenuUI", "modal": True, "buttons": MENU}, 0))
    assert "MenuUI" not in run.opened_via
    # 時間がたってから出た画面も、右クリックで開いたとしない
    s, st, run, _ = _session()
    s._opener = (time.monotonic() - 60, "right_click")
    s.on_event(Event("game", "menu", {"name": "MenuUI", "modal": True, "buttons": MENU}, 0))
    assert "MenuUI" not in run.opened_via
    # キーを押した直後でも、同じフレームでコマンドを実行して開いた画面は、スクリプトが開いたもの
    s, st, run, _ = _session()
    s._opener = (time.monotonic(), "key esc")
    s.on_event(Event("game", "command", {"name": "stop", "line_id": "s1:2", "f": 100}, 0))
    s.on_event(Event("game", "menu", {"name": "MenuUI", "modal": True, "buttons": MENU, "f": 100}, 0))
    assert "MenuUI" not in run.opened_via
    # コマンドのあと、別のフレームで開いた画面は、これまでどおりキーで開いたとする
    s, st, run, _ = _session()
    s._opener = (time.monotonic(), "key esc")
    s.on_event(Event("game", "command", {"name": "wait", "line_id": "s1:2", "f": 100}, 0))
    s.on_event(Event("game", "menu", {"name": "MenuUI", "modal": True, "buttons": MENU, "f": 130}, 0))
    assert run.opened_via["MenuUI"] == "key esc"


def test_screen_route_is_not_shortened_by_a_missed_first_step():
    # 覚えた道順の後ろの部分だけ（最初の右クリックが抜けた）なら、覚えた道順を残す。別の開き方なら新しいほうを覚える
    from yomawari.fuzz.experience import Experience

    e = Experience()
    e.screen_opened("AlbumUI", ["right_click", "MenuUI/ToAlbum"])
    e.screen_opened("AlbumUI", ["MenuUI/ToAlbum"])
    assert e.screen_routes["AlbumUI"] == ["right_click", "MenuUI/ToAlbum"]
    e.screen_opened("AlbumUI", ["key esc", "MenuUI/ToAlbum"])
    assert e.screen_routes["AlbumUI"] == ["key esc", "MenuUI/ToAlbum"]
    e.screen_opened("AlbumUI", ["TitleUI/ToAlbum"])
    assert e.screen_routes["AlbumUI"] == ["TitleUI/ToAlbum"]


def test_flow_pauses_on_a_screen_whose_pick_buttons_do_not_respond():
    # 開示されていない（伏せ字の）項目ばかりの一覧で、開示済みの項目を選ぶ手順に沿い、反応しない項目を 3 分押し続けた。
    # 閉じる操作を押さなかったので、S-06（どの操作にも反応しない）になった。続けて反応しなければ、その画面が閉じるまで
    # 流れに沿わない
    tracker = FlowTracker(_flows())
    st = GameState()
    _feed(st, "line", line_id="main/s1:5", text="どれ？")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    assert tracker.update(st, {}, 0, 10) is not None
    for i in range(3):
        tracker.pressed(f"AlbumUI/AlbumSlot (Clone)#{i}", "AlbumSlot (Clone)", False)
    # 反応があれば数え直す。手順のボタンでないもの（選ばずに閉じる）は数えない
    tracker.pressed("AlbumUI/AlbumSlot (Clone)#1", "AlbumSlot (Clone)", True)
    tracker.pressed("AlbumUI/SelectButton", "SelectButton", False)
    for i in range(3):
        tracker.pressed(f"AlbumUI/AlbumSlot (Clone)#{i}", "AlbumSlot (Clone)", False)
    assert not tracker.give_up_silent(4) and tracker.active is not None
    tracker.pressed("AlbumUI/AlbumSlot (Clone)", "AlbumSlot (Clone)", False)
    assert tracker.give_up_silent(4) and tracker.active is None
    assert any("続けて 4 回押しても反応しなかった" in e and "`AlbumUI` が閉じるまで" in e for e in tracker.events)
    # 同じ画面が開いているあいだは、流れを始め直さない
    assert tracker.update(st, {}, 0, 10) is None and tracker.active is None
    # 画面が閉じたら、次に開いたときにまた流れに沿う
    _feed(st, "menu_close", name="AlbumUI")
    assert tracker.update(st, {}, 0, 10) is None
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    assert tracker.update(st, {}, 0, 10) is not None and tracker.silent_picks == 0


def test_flow_silent_picks_is_applied_in_the_loop():
    # ループは flow_silent_picks の回数で流れに沿うのをやめ、手順のボタンを優先しなくなる
    s, st, run, _ = _session({"flow_silent_picks": 2})
    _feed(st, "line", line_id="main/s1:5", text="どれ？")
    _feed(st, "menu", name="AlbumUI", modal=True, buttons=LIST)
    w = _weights(s, st)
    assert w["click AlbumUI/AlbumSlot (Clone)"] > w["click AlbumUI/SelectButton"]
    run.flow.pressed("AlbumUI/AlbumSlot (Clone)", "AlbumSlot (Clone)", False)
    run.flow.pressed("AlbumUI/AlbumSlot (Clone)#1", "AlbumSlot (Clone)", False)
    w = _weights(s, st)
    assert run.flow.active is None and run.flow.paused_screen == "AlbumUI"
    assert w["click AlbumUI/AlbumSlot (Clone)"] <= w["click AlbumUI/SelectButton"]
