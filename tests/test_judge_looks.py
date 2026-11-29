"""表示の異常の候補に、画像モデルの 2 つ目の意見を聞く（judge/looks.py）と、レポートの「要目視」。"""

import json

from yomawari.events import Issue
from yomawari.judge import looks as judge
from yomawari.judge.ollama import OllamaError
from yomawari.post.report import RunSummary, render


def _issue(rule, sec, line, **evidence):
    wall = f"2026-01-01T00:00:{sec:02d}+09:00"
    return Issue(rule, "info", f"{rule} の題", f"`{line}` で違う", f"{rule}:{line}", 0, float(sec), wall,
                 evidence={"line_id": line, **evidence})


def _summary():
    return RunSummary(run_id="r", build_name="b", build_path="/b.app", started="s", ended="e", duration_sec=60.0,
                      mode="random", seed="1", launches=1, restarts=0, interrupted=False, rules_path="rules.yaml")


def test_ask_all_sends_images_and_writes_answers(tmp_path):
    (tmp_path / "looks").mkdir()
    (tmp_path / "looks" / "a.png").write_bytes(b"pair")
    (tmp_path / "snapshots").mkdir()
    (tmp_path / "snapshots" / "a.png").write_bytes(b"big")
    issues = [
        _issue("V-06", 1, "s:1", looks_png="looks/a.png", snapshot={"png": "snapshots/a.png"}),
        _issue("V-10", 2, "s:2", snapshot={"png": "snapshots/a.png"}),
        _issue("V-10", 3, "s:3"),  # 画像がないものは聞かない
        _issue("V-01", 4, "s:4", snapshot={"png": "snapshots/a.png"}),  # 対象のルールでない
    ]
    asked = []

    def ask(prompt, images):
        asked.append((prompt, images))
        if len(asked) == 2:
            raise OllamaError("つながらない")
        return {"verdict": "broken", "confidence": "high", "reason": "右がずれている"}
    rows = judge.ask_all(issues, tmp_path, ask, "m", 10, shrink=lambda p: b"small")
    # 並べた絵と、縮めた画面の写しを見せる
    assert [a[1] for a in asked] == [[b"pair", b"small"], [b"small"]]
    assert "前の絵（左）と今回の絵（右）" in asked[0][0] and "今回の画面そのもの" in asked[1][0]
    assert rows[0]["verdict"] == "broken" and "つながらない" in rows[1]["error"] and len(rows) == 2
    assert json.loads((tmp_path / "judge.json").read_text(encoding="utf-8")) == rows
    # 上限より多い候補は聞かない
    rows = judge.ask_all(issues, tmp_path, lambda p, i: {"verdict": "normal", "confidence": "low", "reason": "-"}, "m", 1)
    assert rows[0]["verdict"] == "normal" and "judge_max_items 1" in rows[1]["error"]


def test_review_section_lists_candidates_in_detection_order(tmp_path):
    (tmp_path / "events.jsonl").write_text("", encoding="utf-8")
    a = _issue("V-06", 1, "s:1", looks_png="looks/a.png")
    b = _issue("V-10", 2, "s:2", snapshot={"png": "snapshots/b.png", "json": "snapshots/b.json"})
    c = _issue("V-10", 3, "s:3", snapshot={"png": "snapshots/c.png", "json": "snapshots/c.json"})
    rows = [{"key": judge.key_of(a), "verdict": "normal", "confidence": "high", "reason": "自然", "model": "qwen"},
            {"key": judge.key_of(b), "verdict": "broken", "confidence": "low", "reason": "欠けている", "model": "qwen"},
            {"key": judge.key_of(c), "error": "聞けなかった: x", "model": "qwen"}]
    (tmp_path / "judge.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    text = render(_summary(), [a, b, c], tmp_path)
    sec = text.split("## 要目視", 1)[1].split("\n## ", 1)[0]
    lines = [ln for ln in sec.splitlines() if ln.startswith("| #")]
    assert "`qwen`" in sec and "重さや判定には使っていない" in sec and "「問題なさそう」でも画像を見る" in sec
    # 意見の順ではなく、検出の順（意見は外れることがあり、壊れているものを後ろに回さないため）
    assert ["`s:1`" in lines[0], "`s:2`" in lines[1], "`s:3`" in lines[2]] == [True, True, True]
    assert "問題なさそう（確か） | 自然" in lines[0] and "壊れて見える（自信なし） | 欠けている" in lines[1]
    assert "聞けなかった: x" in lines[2]
    # 候補がなければ節を出さない。意見がなければ、聞いていないと書く
    assert "## 要目視" not in render(_summary(), [], tmp_path)
    (tmp_path / "judge.json").unlink()
    assert "聞いていない" in render(_summary(), [a], tmp_path)
