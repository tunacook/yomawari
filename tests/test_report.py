"""レポートの「まとめ」「やること」と項目ごとの節（post/report.py、post/digest.py）。"""

import json
import re
from dataclasses import replace

from yomawari.events import Issue
from yomawari.post.digest import WHO_GAME, WHO_HARNESS, WHO_HARNESS_STOPPED, WHO_UNKNOWN, family
from yomawari.post.report import RunSummary, render, write_report


def _summary(**kw):
    base = dict(run_id="r", build_name="b", build_path="/b.app", started="s", ended="e", duration_sec=3600.0,
                mode="random", seed="1", launches=1, restarts=0, interrupted=False, rules_path="rules.yaml")
    return RunSummary(**{**base, **kw})


def _w(sec: float) -> str:
    return f"2026-01-01T00:{int(sec) // 60:02d}:{sec % 60:06.3f}+09:00"


def _issue(rule, severity, detail, sec, key=None, launch=0, **evidence):
    return Issue(rule, severity, f"{rule} の題", detail, key or f"{rule}:{detail}", launch, sec, _w(sec), evidence=evidence)


def _ev(sec, ev_kind, source="harness", launch=0, **data):
    return {"source": source, "kind": ev_kind, "data": data, "launch": launch, "t": sec, "wall": _w(sec)}


def _write(run_dir, events):
    (run_dir / "events.jsonl").write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n",
                                          encoding="utf-8")


def _table(text):
    return text.split("## やること", 1)[1].split("\n### ", 1)[0]


def _rows(text):
    return [r for r in _table(text).splitlines() if r.startswith("| ") and r[2:3].isdigit()]


def _section(text, n):
    return text.split(f"\n### {n}. ", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]


def test_top_sections_come_first_and_items_are_ordered_by_severity(tmp_path):
    issues = [
        _issue("R-07", "minor", "重いフレーム 1", 0),
        _issue("R-07", "minor", "重いフレーム 2", 1),
        _issue("S-02", "critical", "本文が進まない", 3, state={"scene": "main/s1", "line_id": "main/s1:10"}),
        _issue("L-01", "major", "スクリプトを読み込めない\n  at Stack.Trace", 2),
    ]
    text = render(_summary(), issues, tmp_path)
    assert text.index("## まとめ") < text.index("## やること") < text.index("### 1. ") < text.index("## ランの情報")
    rows = _rows(text)
    assert len(rows) == 3  # 同じルールの R-07 は 1 項目
    assert "[S-02]" in rows[0] and "| Critical |" in rows[0] and f"| {WHO_UNKNOWN} |" in rows[0]
    assert "`main/s1:10`" in rows[0]
    assert "[L-01]" in rows[1] and f"| {WHO_GAME} |" in rows[1]
    assert "[R-07]" in rows[2] and "| 2 |" in rows[2]
    assert "- やること 3 件（ゲーム 1、未確定 2）" in text
    s1 = _section(text, 1)
    assert "- 誰が直す: 未確定\n" in s1 and "- 判定: [ ] 正しい検出　[ ] 誤検知" in s1
    assert "最初の検出のときの画面: scene `main/s1`、行 `main/s1:10`" in s1
    assert "根拠: ゲームが出したログ" in _section(text, 2)
    assert "Stack.Trace" not in _table(text)
    assert "| 深刻度別件数 | Critical 1 Major 1 Minor 2 Info 0 |" in text


def test_buttons_of_the_same_row_and_warnings_of_the_same_kind_become_one_item(tmp_path):
    issues = [_issue("S-05", "major", "反応しない", n, key=f"S-05:ListUI/Page0{n}") for n in range(1, 4)]
    issues.append(_issue("S-01", "critical", "反応がありません", 5, key="S-01:入力|click ListUI/Page05|ListUI"))
    for n, where in enumerate(("s:1", "s:2", "s:1")):
        issues.append(_issue("L-06", "minor", "Warning: Failed A", 6 + n, key=f"L-06:{where}|Failed A", kind="Failed A",
                             where=where))
    issues.append(_issue("L-06", "minor", "Warning: Failed B", 9, key="L-06:t:9|Failed B", kind="Failed B", where="t:9"))
    text = render(_summary(), issues, tmp_path)
    rows = _rows(text)
    assert len(rows) == 3
    assert "[S-01・S-05] `ListUI/Page` を押しても反応しない" in rows[0] and "| Critical |" in rows[0] and "| 4 |" in rows[0]
    assert "Failed A" in rows[1] and "`s:1` ほか 1 か所" in rows[1] and "| 3 |" in rows[1]
    assert "Failed B" in rows[2]
    # 項目の節には、検出と場所を省かずに全部並べる（表は最初の場所と数だけ）
    sec = _section(text, 2)
    assert "- 場所（2 か所）: `s:1`、`s:2`" in sec and len(re.findall(r"\n  - 00:00:\d\d（起動 #0）", sec)) == 3
    assert family("click SaveUI/Slot (Clone)#3") == "SaveUI/Slot (Clone)" and family("advance") is None


def test_button_whose_screen_text_changed_is_marked_as_a_harness_false_positive(tmp_path):
    # 押すとページが切り替わる（ボタンの文字だけが変わる）のに、反応しないとした
    events = []
    for n, (before, after) in enumerate((("No.001", "No.011"), ("No.011", "No.021"), ("No.021", "No.021"))):
        t = 10.0 * n
        events += [_ev(t, "read_text", texts={"ListUI/Slot#1": before, "ListUI/Slot#2": before + "b", "ListUI/Clock": "1"}),
                   _ev(t + 1, "op", kind="click", label=f"click ListUI/Page0{n + 2}"),
                   _ev(t + 2, "op_result", responded=False),
                   _ev(t + 3, "read_text", texts={"ListUI/Slot#1": after, "ListUI/Slot#2": after + "b", "ListUI/Clock": "2"})]
    _write(tmp_path, events)
    issues = [_issue("S-05", "major", "反応しない", 2, key="S-05:ListUI/Page02")]
    text = render(_summary(), issues, tmp_path)
    assert f"| {WHO_HARNESS} |" in _rows(text)[0]
    sec = _section(text, 1)
    assert "同じ画面のボタンの文字が変わっていた: 2/3 回" in sec and "根拠: 押したあと" in sec
    # 文字が変わっていなければ未確定
    _write(tmp_path, [e for e in events if e["kind"] != "read_text"])
    assert f"| {WHO_UNKNOWN} |" in _rows(render(_summary(), issues, tmp_path))[0]


def test_timeline_around_the_first_detection(tmp_path):
    events = [_ev(0, "launch"), _ev(1, "line", "game", line_id="a:1", text="<b>はじめ</b>"),
              *[_ev(2 + n * 0.1, "op", kind="advance", label="advance") for n in range(3)],
              _ev(3, "op", kind="click", label="click ListUI/Close"), _ev(3.5, "op_result", responded=False),
              _ev(4, "menu", "game", name="ListUI"), _ev(4.1, "menu", "game", name="ListUI"),
              _ev(5, "command", "game", name="goto", kind="control", target="b", line_id="a:2"),
              _ev(5.1, "command", "game", name="print", line_id="a:3"),
              _ev(6, "load", "game", slot="Save1", phase="start"),
              _ev(7, "line", "game", launch=1, line_id="z:1", text="別の起動"),
              _ev(100, "line", "game", line_id="a:9", text="ずっとあと")]
    _write(tmp_path, events)
    text = render(_summary(), [_issue("S-02", "critical", "進まない", 8)], tmp_path)
    sec = _section(text, 1)
    assert "- 経過（最初の検出（00:00:08、起動 #0）の前後）:" in sec
    # 経過の窓の外になりやすい、起動とロードは数字に書く
    assert "この起動を始めた時刻: 00:00:00、8 秒後に検出" in sec and "この起動で最後に始めたロード: Save1（00:00:06）" in sec
    timeline = sec.split("```text\n", 1)[1].split("\n```", 1)[0].splitlines()
    assert timeline == [
        "00:00:00 ゲームを起動した",
        "00:00:01 本文 `a:1`「はじめ」",
        "00:00:02 押した `advance` ×3",
        "00:00:03 押した `click ListUI/Close` → 反応なし",
        "00:00:04 画面が開いた `ListUI`",
        "00:00:05 コマンド @goto b（`a:2`）",
        "00:00:06 ロード Save1",
    ]
    # 長い経過は、節には始めと終わりだけを載せ、全部を別のファイル（timeline/<番号>.md）にしてリンクする。
    # 省いたところも、人がレポートからたどって読めるように
    _write(tmp_path, [_ev(n, "line", "game", line_id=f"a:{n}", text="x") for n in range(30)])
    summary, issues = _summary(report_cfg={"report_timeline_lines": 6}), [_issue("S-02", "critical", "x", 29)]
    write_report(summary, issues, tmp_path)
    sec = _section((tmp_path / "report.md").read_text(encoding="utf-8"), 1)
    assert "…（24 行は、下の「経過の全部」に）…" in sec and "`a:28`" in sec and "`a:29`" in sec
    assert "- 経過の全部（30 行）: [timeline/1.md](timeline/1.md)" in sec
    full = (tmp_path / "timeline" / "1.md").read_text(encoding="utf-8")
    assert all(f"`a:{n}`" in full for n in range(30)) and "[レポートに戻る](../report.md)" in full
    # 作り直すと前の経過のファイルは消える。行数の上限より短ければ、節に全部を載せてファイルを作らない
    write_report(_summary(report_cfg={"report_timeline_lines": 40}), issues, tmp_path)
    assert not (tmp_path / "timeline").exists()
    assert "`a:15`" in _section((tmp_path / "report.md").read_text(encoding="utf-8"), 1)
    # 書き出す先を渡さなければ、省かずに節に全部載せる
    sec = _section(render(summary, issues, tmp_path), 1)
    assert "省略" not in sec and all(f"`a:{n}`" in sec for n in range(30))


def test_long_stall_is_an_item_with_answers_and_short_ones_are_merged(tmp_path):
    q = {"flow": "質問", "question": "s:5"}
    events = [_ev(0, "launch"), _ev(1, "line", "game", line_id="s:5", text="どれ？")]
    for n in range(3):
        t = 100.0 + n * 400
        events += [_ev(t, "flow", flow="質問", step=1, note="一覧を開く"),
                   _ev(t + 1, "answer", **q, picked=["カード #2"], known=["カード #1"], follows=False,
                       deliberate=n == 0, locale_off=False),
                   _ev(t + 2, "judged", **q, picked=["カード #2"], right=n == 2),
                   _ev(t + 3, "flow", flow=None, **{"from": {"flow": "質問", "step": 3}})]
    events += [_ev(2000, "line", "game", line_id="s:6", text="次"), _ev(2400, "line", "game", line_id="s:7", text="次の次"),
               _ev(2800, "heartbeat")]
    _write(tmp_path, events)
    text = render(_summary(report_cfg={"stall_report_sec": 300, "report_stall_item_sec": 1000}), [], tmp_path)
    rows = _rows(text)
    assert "`s:5` から 33 分進めなかった" in rows[0] and "| 要確認 |" in rows[0]
    assert "短く進めなかった区間 2 件" in rows[1]
    sec = _section(text, 1)
    assert "答えた: 3 回（カード #2 ×3）" in sec
    assert "プロファイルの正解: 分かっていた（カード #1）。正解に沿って答えた 0 回、わざと外れを答えるつもりだった 1 回" in sec
    assert "答えの判定: 先へ進んだ 1 回、外れ（同じ質問に戻った） 2 回" in sec
    # 先へ進んだだけでは正解とは書かない（外れの数をあとで数えてバッドエンドにするゲームがある）
    assert "正解 1 回" not in sec and "正解（先へ進んだ）" not in text
    assert "流れの手順に入った回数: 「質問」手順 1（一覧を開く） 3 回" in sec
    assert "答えた: カード #2" in sec  # 経過にも出る
    assert "- 経過（進めなかった区間）:" in sec
    # 長い区間は、始めと終わりだけを節に載せる。見出しに「始めと終わり」を重ねない
    write_report(_summary(report_cfg={"stall_report_sec": 300, "report_stall_item_sec": 1000,
                                      "report_timeline_lines": 6}), [], tmp_path)
    sec = _section((tmp_path / "report.md").read_text(encoding="utf-8"), 1)
    assert "- 経過（進めなかった区間。始めと終わり）:" in sec and "始めと終わり。始めと終わり" not in sec
    assert "- いちばん長く進めなかった区間: 33 分（ランの 56%）、`s:5` から" in text
    # 操作しないモードでは、進まないのが正常
    assert "分進めなかった" not in _table(render(_summary(mode="aging", report_cfg={"stall_report_sec": 300}), [], tmp_path))


def test_item_lists_every_issue_and_answer(tmp_path):
    # 検出の一覧と、区間の「答えた」「流れの手順」は、省かずに全部並べる（「ほか n 件」にしない）
    issues = [_issue("L-06", "minor", f"Warning: Failed A{n}", n, key="L-06:s:1|Failed A", kind="Failed A", where="s:1")
              for n in range(8)]
    q = {"flow": "質問", "question": "s:5"}
    events = [_ev(0, "launch"), _ev(1, "line", "game", line_id="s:5", text="どれ？")]
    for n in range(7):
        events += [_ev(100.0 + n * 100, "flow", flow="質問", step=n, note=f"手順{n}"),
                   _ev(101.0 + n * 100, "answer", **q, picked=[f"カード #{n}"], known=[], follows=None,
                       deliberate=False, locale_off=False)]
    events += [_ev(2000, "line", "game", line_id="s:6", text="次"), _ev(2800, "heartbeat")]
    _write(tmp_path, events)
    text = render(_summary(report_cfg={"stall_report_sec": 300, "report_stall_item_sec": 1000}), issues, tmp_path)
    assert not re.search(r"ほか \d|、ほか）", text)
    assert text.count("Warning: Failed A") >= 8 and "Failed A7" in text
    assert "カード #6 ×1" in text and "「質問」手順 6（手順6） 1 回" in text
    # 本文・検出の文面は、項目の節で字数で切らない
    long = "あ" * 80
    _write(tmp_path, [_ev(0, "launch"), _ev(1, "line", "game", line_id="s:1", text=long), _ev(2, "heartbeat")])
    text = render(_summary(), [_issue("V-08", "minor", "検出の文面" + "い" * 150 + "\n  at Stack.Trace", 1)], tmp_path)
    assert f"「{long}」" in text and "検出の文面" + "い" * 150 in text and "Stack.Trace" not in _section(text, 1).split("- 検出:")[1].split("\n- ")[0]


def test_stall_answers_say_the_profile_at_was_too_far(tmp_path):
    # 補う幅より遠くで本文が at_text に当たった正解は、「正解なし」の理由として、ずれと直し方を書く
    q = {"flow": "質問", "question": "s:67"}
    far = ["at `s:8.0` の本文（at_text）が `s:67.0` にあった（59 行ずれ）"]
    events = [_ev(0, "launch"), _ev(1, "line", "game", line_id="s:67", text="どれ？")]
    for n in range(3):
        events.append(_ev(100.0 + n * 400, "answer", **q, picked=["カード #2"], known=[], far=far, follows=None,
                          deliberate=False, locale_off=False))
    events += [_ev(2000, "line", "game", line_id="s:68", text="次"), _ev(2800, "heartbeat")]
    _write(tmp_path, events)
    sec = _section(render(_summary(report_cfg={"stall_report_sec": 300, "report_stall_item_sec": 1000}), [], tmp_path), 1)
    assert ("プロファイルの正解: なし（正解の at `s:8.0` の本文（at_text）が `s:67.0` にあった（59 行ずれ）。補う幅 answer_at_shift "
            "より遠いので使わなかった。プロファイルの at を直すか、answer_at_shift を広げる）") in sec


def test_error_log_just_before_is_shown_as_the_clue(tmp_path):
    log = _issue("L-01", "major", "スクリプトを読み込めない\n  at Stack.Trace", 0)
    hit = _issue("S-02", "critical", "本文が進まない", 90)

    def clue(issues, **kw):
        return "直前のエラーログ: スクリプトを読み込めない" in _section(render(_summary(**kw), issues, tmp_path), 1)

    assert clue([log, hit])
    far = _issue("S-02", "critical", "本文が進まない", 121)
    assert not clue([log, far])
    assert not clue([log, _issue("S-02", "critical", "本文が進まない", 90, launch=1)])
    assert clue([log, far], suspect_error_window_sec=180)  # 窓は設定で変えられる


def test_notes_and_silent_buttons_are_gathered(tmp_path):
    notes = ["操作: 10 回", "巻き戻せなかった。戻るはずの場面なら不具合の可能性がある", "一覧で押せるものが見つからなかった（進めない可能性がある）"]
    text = render(_summary(harness_notes=notes, silent_buttons={"ListUI/Slot#1": 2, "ListUI/Slot#2": 1}), [], tmp_path)
    rows = _rows(text)
    assert "ハーネスが不具合の可能性を書いた記録 2 件" in rows[0] and "一度も反応しなかったボタン 2 個" in rows[1]
    assert "操作: 10 回" not in _section(text, 1) and "巻き戻せなかった" in _section(text, 1)
    assert "`ListUI/Slot`: 押した 3 回" in _section(text, 2)
    assert "| `ListUI/Slot#1` | 2 |" in text  # 下の節にはボタンごとに残す


def test_no_items_and_table_safe_text(tmp_path):
    text = render(_summary(), [], tmp_path)
    assert "- 問題は見つからなかった。やることはない\n" in text
    assert "## やること\n\nなし。検出・進めなかった区間" in text and "| # |" not in text
    stopped = render(_summary(interrupted=True, stop_reason="手動で中断した"), [], tmp_path)
    assert "- 問題は見つからなかった。やることはない（途中で止めたので、止めるまでの範囲）" in stopped
    issues = [_issue("V-07", "minor", "a|b", 0), _issue("V-08", "minor", "x" * 300, 0)]
    issues[0].title = "題|縦線"
    text = render(_summary(), issues, tmp_path)
    assert "題\\|縦線" in _table(text)
    # 表のセルは短くし、項目の節には文面を字数で切らずに全部出す（レポートだけで何が起きたか分かるように）
    assert "x" * 121 not in _table(text) and "x" * 300 in text.split("## ランの情報")[0]


def test_summary_says_how_the_run_was_stopped(tmp_path):
    summary = replace(_summary(), interrupted=True, stop_reason="手動で中断した（Ctrl+C）", planned_hours=8.0)
    text = render(summary, [], tmp_path)
    assert "| 終わり方 | 手動で中断した（Ctrl+C）。予定の 8 時間より前に止めた" in text
    assert "- 1.0 時間、起動 1 回（再起動 0 回）。手動で中断した（Ctrl+C）" in text
    assert "（中断）" in text
    assert "終わり方" not in render(_summary(), [], tmp_path)


def test_place_uses_command_line_after_last_text(tmp_path):
    # 本文のない演出の途中で検出したら、場所はスクリプトが実際にいるコマンドの行。最後の本文の行も添える
    state = {"scene": "main/b", "line_id": "main/a:10.0", "command_line_id": "main/b:19.0", "menus": [], "top_modal": None}
    text = render(_summary(), [_issue("S-02", "critical", "進まない", 0, state=state)], tmp_path)
    assert "`main/b:19.0`" in _rows(text)[0] and "main/a:10.0" not in _rows(text)[0]
    assert "行 `main/b:19.0`（最後の本文は `main/a:10.0`。" in text
    state = {**state, "command_line_id": None}
    text = render(_summary(), [_issue("S-02", "critical", "進まない", 0, state=state)], tmp_path)
    assert "`main/a:10.0`" in _rows(text)[0] and "行 `main/a:10.0`、" in text


def test_issue_whose_state_is_not_a_screen_does_not_break_the_report(tmp_path):
    # 古い記録の V-03 は、証拠の state にウィンドウの様子の文字を入れていた。画面の状態（dict）でなければ場所は「-」
    issues = [_issue("V-03", "major", "前面に戻らない", 1, state="前面に戻らない")]
    text = render(_summary(), issues, tmp_path)
    assert "[V-03]" in _rows(text)[0]
    assert "最初の検出のときの画面" not in _section(text, 1)


def test_timeline_uses_what_the_adapter_says_not_engine_names():
    # コマンドの名前の付け方や、本文送りの入力の名前はアセットごとに違う。経過に載せるかは、アダプタが付けた
    # command の kind と、input の advance_muted で決める（名前では決めない）
    from yomawari.post.digest import Log, timeline

    def ev(i, ev_kind, **d):
        return {"wall": f"2026-11-20T10:00:{i:02d}.000+09:00", "kind": ev_kind, "data": d, "source": "game", "launch": 0}

    events = [
        ev(1, "command", name="stop", kind="control", line_id="a:1.0"),
        ev(2, "command", name="Level", kind="custom", line_id="a:2.0"),
        ev(3, "command", name="char", kind=None, line_id="a:3.0"),
        ev(4, "command", name="Wait", line_id="a:4.0"),  # 種類がない: 大文字で始まっていても載せない
        ev(5, "command", name="bgm", line_id="a:5.0"),
        ev(6, "input", muted=["Continue"]),  # 入力の名前だけでは、本文送りが止められたとしない
        ev(7, "input", muted=["Next"], advance_muted=True),
    ]
    rows = timeline(Log(events, {"report_timeline_commands": ["bgm"]}), 0, len(events), 40)
    assert [r for r in rows if "コマンド" in r] == [
        "10:00:01 コマンド @stop（`a:1.0`）", "10:00:02 コマンド @Level（`a:2.0`）", "10:00:05 コマンド @bgm（`a:5.0`）"]
    assert [r for r in rows if "入力" in r] == ["10:00:07 ゲームが本文送りの入力を止めた"]


def test_restart_item_shows_where_it_got_stuck_and_how_recovery_went(tmp_path):
    # 検出は止まってから 2 分後なので、検出の前後は同じ操作が続くだけ。止まり始めたところの前後と、検出のあとに
    # 抜け出す操作を試した結果を項目に出す
    events = [_ev(10, "menu", source="game", name="ScreenUI", buttons=[]),
              _ev(15, "op_result", label="click ScreenUI/A", responded=False),
              _ev(140, "issue"),
              _ev(150, "recover_failed", rule="S-06", ops=["key esc", "right_click"])]
    _write(tmp_path, events)
    i = _issue("S-06", "critical", "反応しない", 140, since_wall=_w(15))
    i = replace(i, action="restart")
    text = render(_summary(), [i], tmp_path)
    sec = _section(text, 1)
    assert "- 止まり始めた時刻: 00:00:15（最初に反応しなかった操作。検出の 125 秒前）" in sec.replace("  - ", "- ")
    assert "経過（止まり始めた時刻（00:00:15、起動 #0）の前後）" in sec
    assert "画面が開いた `ScreenUI`" in sec
    assert "検出のあと: `key esc` → `right_click` を試し、抜け出せなかったので、再起動した" in sec


def test_restart_item_says_when_recovery_worked(tmp_path):
    _write(tmp_path, [_ev(100, "issue"), _ev(110, "recovered", rule="S-02", ops=["advance"])])
    i = replace(_issue("S-02", "critical", "本文が進まない", 100), action="restart")
    assert "検出のあと: `advance` を試し、抜け出せたので、再起動しなかった" in _section(render(_summary(), [i], tmp_path), 1)


def test_harness_idle_is_fixed_by_the_harness(tmp_path):
    issues = [_issue("Y-01", "info", "ハーネスが 10 分なにも操作していません", 600, key="Y-01:idle"),
              _issue("S-02", "critical", "本文が進まない", 3)]
    text = render(_summary(), issues, tmp_path)
    rows = _rows(text)
    assert "[Y-01]" in rows[1] and f"| {WHO_HARNESS_STOPPED} |" in rows[1]
    assert "- やること 2 件（未確定 1、ハーネス 1）" in text
    assert "根拠: ゲームは動いていたのに、ハーネスが操作していなかった" in _section(text, 2)


def test_items_say_what_to_do_next_and_the_top_lists_the_first_steps(tmp_path):
    # レポートを見た開発者が、項目ごとに次に何をすればよいか分かるようにする（ゲームを直す・プロファイルを直す・
    # yomawari に渡す）。原因が同じ項目は、先に片づける項目の番号を書き、「まずやること」には並べない
    issues = [
        _issue("L-01", "major", "Error: スクリプトのラベルがない", 1),
        _issue("S-02", "critical", "本文が進まない", 3),
        _issue("S-02", "critical", "本文が進まない", 4),
        _issue("R-07", "minor", "重いフレーム", 5),
    ]
    text = render(_summary(), issues, tmp_path)
    rows = _rows(text)
    assert "[S-02]" in rows[0] and "| #2 のエラーを先に直す |" in rows[0]
    assert "[L-01]" in rows[1] and "| ゲーム: エラーを直す |" in rows[1]
    top = text.split("### まずやること", 1)[1].split("## やること", 1)[0]
    assert "1. ゲーム: エラーを直す: #2 [L-01]" in top and "[S-02]" not in top
    assert "- 次にやること: 2/2 回で、直前にゲームがエラーを出していた" in _section(text, 1)


def test_stall_of_rereading_is_the_harness_detour():
    from collections import Counter

    from yomawari.post.nextstep import for_stall
    from yomawari.post.stalls import Stall

    cfg = {"report_detour_reread_share": 0.8, "report_detour_min_loads": 3, "report_loop_min_repeats": 20,
           "report_flow_read_min_lines": 100, "report_flow_read_share": 0.5}
    st = Stall("s", "e", 7440, 0, "a", "a:1", "", "`advance` のあと、新しいところへ進んだ", reread=3888, loads=21, flow_new=96)
    short, long, detour = for_stall(st, cfg)
    assert detour and short.startswith("ゲーム側は対応不要") and "ロードを 21 回" in long
    # 進めなくなる検出があれば、そちらを先に見る。重いフレーム・警告は区間の原因にならないので見ない
    st.issues = Counter({"R-07": 5, "S-02": 1})
    short, _, detour = for_stall(st, cfg)
    assert detour is None and short == "このあいだの検出（S-02）を先に見る"
    st.issues = Counter({"R-07": 5})
    assert for_stall(st, cfg)[2]
    # 読み直しが少なければ遠回りとしない
    st.reread, st.flow_new = 100, 40
    short, _, detour = for_stall(st, cfg)
    assert detour is None and short == "経過を見て、進めなかった理由を判断する"


def test_stall_of_reading_new_lines_in_a_flow_needs_no_game_fix():
    # 本編の途中で、思い出を読む流れに入り、まだ読んでいない思い出を 24 分読んでいた。ゲームは進めていたのに、
    # 「経過を見て判断する」とだけ書き、2000 行の経過を手で読まないと分からなかった
    from collections import Counter

    from yomawari.post.nextstep import for_stall
    from yomawari.post.stalls import Stall

    cfg = {"report_detour_reread_share": 0.8, "report_detour_min_loads": 3, "report_loop_min_repeats": 20,
           "report_flow_read_min_lines": 100, "report_flow_read_share": 0.5}
    st = Stall("s", "e", 1440, 0, "a", "a:1", "", "`advance` のあと、新しいところへ進んだ", reread=430, loads=6,
               flow_new=455, flows=Counter({"読む": 5}))
    short, long, why = for_stall(st, cfg)
    assert short == "ゲーム側は対応不要（ハーネスが流れの中で新しい本文を読んでいた）"
    assert "「読む」の中で、まだ読んでいない本文を 455 行読んでいた（読んだ本文の 51%）" in long and why
    # 流れの中で読んだ行が少なければ、ゲームが進めない状態だったかもしれないので判断を書かない
    st.flow_new = 50
    st.reread = 20
    assert for_stall(st, cfg)[2] is None
    st.flow_new, st.reread = 455, 600  # 読み直しのほうが多い
    assert for_stall(st, cfg)[2] is None
    st.reread = 430
    assert for_stall(st, {**cfg, "report_flow_read_min_lines": 0})[2] is None  # 0 で見ない


def test_stall_of_the_same_lines_over_and_over_is_the_harness_detour(tmp_path):
    # 条件を満たすまで自動でバッドエンドに戻すゲームで、同じバッドエンドを 300 回あまりくり返した。ロードはほとんどしないので、
    # 読み直しとロードの条件にはかからない。流れの外で同じ行を何度も読み直していれば、ハーネスがくり返したと書く
    events = [_ev(0, "launch"), _ev(1, "line", "game", line_id="s:1", text="前")]
    t = 10.0
    for n in range(25):
        events += [_ev(t, "line", "game", line_id="s:1", text="前"), _ev(t + 1, "scene", "game", name="end"),
                   _ev(t + 2, "line", "game", line_id="end:1", text="終わり")]
        if n == 5:
            events.append(_ev(t + 3, "intent", intent="explore", play=2, why="輪", loop=True))
        t += 100
    events += [_ev(t, "line", "game", line_id="s:2", text="先"), _ev(t + 10, "heartbeat")]
    _write(tmp_path, events)
    cfg = {"stall_report_sec": 300, "report_stall_item_sec": 1000}
    text = render(_summary(report_cfg=cfg), [], tmp_path)
    row = _rows(text)[0]
    assert "ゲーム側は対応不要（ハーネスが同じところをくり返した）" in row and "| ハーネス |" in row
    sec = _section(text, 1)
    assert "根拠: 同じ本文の行を 24 回読み直していた" in sec
    assert "流れの外でいちばん多く読み直した本文の行: `s:1` を 24 回" in sec
    assert "輪に入ったとみなして「画面を見て回る」にした: 1 回" in sec
    # 質問に答える流れの中の読み直し（外れのたびに同じ質問に戻る）は数えない
    flowed = [events[0], events[1]]
    for n in range(25):
        b = 10.0 + n * 100
        flowed += [_ev(b, "flow", flow="質問", step=1, note="答える"), _ev(b + 1, "line", "game", line_id="s:1", text="前"),
                   _ev(b + 2, "flow", flow=None, **{"from": {"flow": "質問", "step": 1}})]
    flowed += [_ev(t, "line", "game", line_id="s:2", text="先"), _ev(t + 10, "heartbeat")]
    _write(tmp_path, flowed)
    assert "くり返した" not in _rows(render(_summary(report_cfg=cfg), [], tmp_path))[0]


def test_looks_pair_is_shown_in_the_item(tmp_path):
    # V-06 は、覚えた絵（基準）と今回の絵を並べた画像を節に貼る。人が見て、ずれているか決めるため
    _write(tmp_path, [_ev(0, "launch"), _ev(1, "line", "game", line_id="s:1", text="x")])
    sec = _section(render(_summary(), [_issue("V-06", "info", "ずれ", 2, looks_png="looks/000002_0.png")], tmp_path), 1)
    assert "![基準と今回](looks/000002_0.png)" in sec
