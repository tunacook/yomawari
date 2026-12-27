"""レポートの「カバレッジ」の節（post/coverage.py）。"""

from yomawari.post.coverage import collect, render


def g(kind, n, **data):
    return {"source": "game", "kind": kind, "data": data, "launch": 0, "t": n, "wall": f"2026-11-15T01:00:{n:02d}"}


def h(kind, n, **data):
    return {"source": "harness", "kind": kind, "data": data, "launch": 0, "t": n, "wall": f"2026-11-15T01:00:{n:02d}"}


def btn(name):
    return {"name": name, "rect": [0.1, 0.1, 0.2, 0.2], "type": "button"}


EVENTS = [
    h("launch", 0, pid=1),
    g("menu", 1, name="TitleUI", modal=False, buttons=[btn("Start"), btn("Settings")]),
    h("op", 2, label="click TitleUI/Start"),
    g("menu_close", 3, name="TitleUI"),
    g("scene", 4, name="main/a"),
    g("line", 5, label="main/a", line_id="main/a:1"),
    h("op", 6, label="advance"),
    g("line", 7, label="main/a", line_id="main/a:2"),
    g("line", 8, label="main/a", line_id="main/a:1"),  # 読み直した行は 1 つに数える
    g("menu", 9, name="PauseUI", modal=True, buttons=[btn("Slot"), btn("Slot"), btn("Close")]),
    h("op", 10, label="click PauseUI/Slot#1"),
    h("op", 11, label="click PauseUI/Slot#1"),
    h("op", 12, label="key esc"),
    g("menu_close", 13, name="PauseUI"),
    g("choices", 14, items=[{"text": "はい"}, {"text": "いいえ"}]),
    h("op", 15, label="click choices/はい"),
    g("line", 16, label="main/a", line_id="main/a:3"),  # 選んだ選択肢の行が choices_done より先に届く
    g("choices", 17, items=[]),
    g("choices_done", 18, index=0),
    h("op", 19, label="advance"),
    g("scene", 20, name="main/b"),
]


def test_collect():
    cov = collect(EVENTS)
    assert cov.scenes == {"main/a": 4.0, "main/b": 20.0}
    assert {k: len(v) for k, v in cov.lines.items()} == {"main/a": 3}
    assert cov.menus["PauseUI"].buttons == {"PauseUI/Slot", "PauseUI/Slot#1", "PauseUI/Close"}
    assert cov.menus["PauseUI"].pressed == {"PauseUI/Slot#1"}
    assert cov.pairs == {
        ("本文", "click TitleUI/Start"): 1,  # モーダルでない画面は状態に入れない
        ("本文", "advance"): 2,
        ("PauseUI", "click PauseUI/Slot#1"): 2,
        ("PauseUI", "key esc"): 1,
        ("選択肢", "click choices/はい"): 1,
    }
    assert cov.choices == {("はい", "いいえ"): {0}}


def test_choices_cleared_by_load():
    events = [g("choices", 1, items=[{"text": "A"}, {"text": "B"}]), g("load", 2, slot="s", phase="start"),
              h("op", 3, label="advance")]
    assert collect(events).pairs == {("本文", "advance"): 1}


def test_render():
    out = "\n".join(render(EVENTS, {}))
    assert "scene: 2 個、本文の行: 3 行" in out
    assert "選択肢: 1 種類が出て、選んだのはのべ 1 通り" in out
    assert "画面: 2 個。ボタン 5 個のうち、押したのは 2 個" in out
    assert "| `PauseUI` | 3 | 1 | `PauseUI/Close`, `PauseUI/Slot` |" in out
    assert "| `main/a` | 3 | 0:00:04 |" in out
    assert "| `本文` | 2 | 3 |" in out
    assert "choices" not in out.split("### 画面とボタン")[1].split("###")[0]  # 選択肢はボタンの表に出さない


def test_render_lists_everything_and_empty():
    # 表を行数の上限で切ると、着いた順の後のほう（どこまで進んだか）が「ほか n 個」に隠れる。
    # scene・画面・状態の表と押していないボタンは、省かずに全部載せる
    events = [g("scene", n, name=f"s{n}") for n in range(40)]
    events += [g("menu", 40 + n, name=f"M{n}", modal=True, buttons=[btn(f"B{k}") for k in range(7)]) for n in range(35)]
    events += [h("op", 80 + n, label="advance") for n in range(35)]
    out = "\n".join(render(events, {}))
    assert "ほか" not in out
    assert "| `s39` | 0 |" in out and "| `M34` | 7 | 0 |" in out and "`M0/B6`" in out
    assert render([h("launch", 0, pid=1)], {}) == []


def _listing(n, items):
    return h("listing", n, menu="GalleryUI", items=items)


def test_unlock_lists_count_opened_and_still_masked():
    # 伏せ字の項目がある一覧は、伏せ字と読めたあとに題名が読めたものを「開いた」、最後まで伏せ字のものを「伏せ字のまま」と数える。
    # 番号だけの読み取り（題名を読み落とした）では変えない。セーブのスロットのように伏せ字のない一覧は出さない
    events = EVENTS + [
        _listing(21, {"GalleryUI/Slot": ["No.001 夕焼け", "未確認"], "GalleryUI/Slot#1": ["No.002 ？？？", "伏せ字"],
                      "GalleryUI/Slot#2": ["No.003 ？？？", "伏せ字"], "GalleryUI/Slot#3": ["No.004 ？？？", "伏せ字"]}),
        _listing(22, {"GalleryUI/Slot": ["No.001 夕焼け", "押せた"], "GalleryUI/Slot#1": ["No.002 海辺の駅", "押せた"],
                      "GalleryUI/Slot#2": ["No.003", "未確認"], "GalleryUI/Slot#3": ["No.004", "未確認"]}),
        _listing(23, {"GalleryUI/Slot#3": ["No.004 夜の校舎", "未確認"]}),
        h("listing", 24, menu="SaveUI", items={"SaveUI/Slot": ["No.001 Empty", "未確認"], "SaveUI/Slot#1": ["2026", "押せた"]}),
    ]
    cov = collect(events, 3, "？")
    assert cov.unlocks["GalleryUI/Slot"] == {
        "GalleryUI/Slot": [False, False, "No.001 夕焼け"],
        "GalleryUI/Slot#1": [True, False, "No.002 海辺の駅"],
        "GalleryUI/Slot#2": [True, True, "No.003 ？？？"],  # 番号だけの読み取りでは、開いたとしない
        "GalleryUI/Slot#3": [True, False, "No.004 夜の校舎"],
    }
    text = "\n".join(render(events, {"revive_letters": 3, "masked_chars": "？"}))
    assert "| `GalleryUI/Slot` | 4 | 1 | 2 | 1 |" in text
    assert "- `GalleryUI/Slot` でこのランで開いた: `GalleryUI/Slot#1`「No.002 海辺の駅」, `GalleryUI/Slot#3`「No.004 夜の校舎」" in text
    assert "- `GalleryUI/Slot` で伏せ字のまま: `GalleryUI/Slot#2`「No.003 ？？？」" in text
    assert "SaveUI" not in text.split("### アンロックの一覧")[1].split("###")[0]


def test_no_unlock_section_without_masked_items():
    assert "### アンロックの一覧" not in "\n".join(render(EVENTS, {}))
