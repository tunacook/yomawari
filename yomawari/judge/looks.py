"""表示の異常の候補（V-06・V-10）に、ローカルの画像モデル（Ollama）の 2 つ目の意見を聞く（DESIGN.md §11）。

ランが終わってから、検出のときに残した画像（基準と今回を並べた絵・画面の写し）を見せて、壊れて見えるかを聞く。
答えは runs/<id>/judge.json に書き、レポートの「要目視」に出す。判定はしない（Critical は AI から出さない。
候補の重さも変えない）。人がどれから見るかの手がかりにする。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..events import Issue
from .ollama import OllamaError

FILE_NAME = "judge.json"
RULES = ("V-06", "V-10")

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["broken", "normal", "unknown"]},
        "confidence": {"type": "string", "enum": ["high", "low"]},
        "reason": {"type": "string"},
    },
    "required": ["verdict", "confidence", "reason"],
}

# 候補のほとんどは正常（絵や演出を変えた・動く演出）なので、はっきりした根拠がなければ normal か unknown と答えさせる。
# 「変わった」とだけ伝えると、普通の画面も壊れて見えると答えた（回想の要約の画面を「右上が欠けている」と答えた）
_ANSWER = (
    "多くの場合、画面は正常です。表示が壊れているとはっきり言える根拠（立ち絵・背景が途中で切れている、画面の端に何も"
    "描かれていない帯がある、文字や UI が重なって崩れている、ありえない位置にずれている）が画像に見えるときだけ broken と"
    "答え、そうでなければ normal、判断できなければ unknown と答えてください。暗い画面・ぼかし・演出としての変化は正常です。"
    "verdict: broken / normal / unknown。confidence: high / low。"
    "reason: 日本語で 1 文、根拠として画像のどこに何が見えたか（broken でなければ、なぜ正常と見たか）。"
)
PROMPTS = {
    "V-06": (
        "ノベルゲームの画面の検査です。1 枚目は、同じ場面の前の絵（左）と今回の絵（右）を、小さな灰色の絵にして並べたもの"
        "です。2 枚目があれば、今回の画面そのものです。今回の画面の表示が壊れているかを見てください。" + _ANSWER
    ),
    "V-10": "ノベルゲームの画面の検査です。今回の画面そのものです。表示が壊れているかを見てください。" + _ANSWER,
}


def candidates(issues: list[Issue]) -> list[Issue]:
    """意見を聞く候補（V-06・V-10 で、画像が残っているもの）。"""
    return [i for i in issues if i.rule_id in RULES
            and (i.evidence.get("looks_png") or (i.evidence.get("snapshot") or {}).get("png"))]


def _key(i: Issue) -> str:
    return f"{i.key}@{i.wall}"


def ask_all(issues: list[Issue], run_dir: Path, ask: Callable[[str, list[bytes]], dict[str, Any]], model: str,
            max_items: int, shrink: Callable[[Path], bytes | None] | None = None) -> list[dict[str, Any]]:
    """候補ごとに ask(質問, 画像) で意見を聞き、judge.json に書く。聞けなかったもの（つながらないなど）は error を残す。
    max_items より多い候補は聞かない（ランの終わりを長く待たせないため）。画面の写しは shrink で小さくしてから見せる。"""
    out: list[dict[str, Any]] = []
    for n, i in enumerate(candidates(issues)):
        row: dict[str, Any] = {"key": _key(i), "rule_id": i.rule_id, "wall": i.wall, "model": model}
        if n >= max_items:
            row["error"] = f"候補が多いため聞かなかった（judge_max_items {max_items} 件まで）"
            out.append(row)
            continue
        images: list[bytes] = []
        looks = i.evidence.get("looks_png")
        if looks:
            try:
                images.append((run_dir / looks).read_bytes())
            except OSError:
                pass
        snap = (i.evidence.get("snapshot") or {}).get("png")
        if snap:
            path = run_dir / snap
            data = shrink(path) if shrink is not None else None
            if data is None:
                try:
                    data = path.read_bytes()
                except OSError:
                    data = None
            if data is not None:
                images.append(data)
        if not images:
            row["error"] = "画像を読めなかった"
            out.append(row)
            continue
        prompt = PROMPTS[i.rule_id]
        try:
            ans = ask(prompt, images)
            row.update({k: str(ans.get(k, "")) for k in ("verdict", "confidence", "reason")})
        except OllamaError as e:
            row["error"] = f"聞けなかった: {e}"
        out.append(row)
    (run_dir / FILE_NAME).write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def load(run_dir: Path) -> dict[str, dict[str, Any]]:
    """judge.json を、候補の鍵 → 意見 にして読む。なければ空。"""
    try:
        rows = json.loads((run_dir / FILE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(r.get("key")): r for r in rows if isinstance(r, dict)}


def key_of(i: Issue) -> str:
    return _key(i)
