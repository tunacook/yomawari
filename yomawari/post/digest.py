"""レポートの先頭の「まとめ」「やること」と、項目ごとの節（DESIGN.md §12「レポート構成」）。

検出・進めなかった区間・ハーネスの記録を、同じ種類ごとに 1 つの項目にまとめる。項目ごとに次のものを並べる。

- 誰が直すか: 決まった根拠で判断できるときだけ書く（ゲームが出したログならゲーム、押したあとに画面の文字が変わって
  いたのに反応しないとしたならハーネスの誤検知の見込み）。ほかは「未確定」とし、原因の判定はしない
- 数字: 回数・答えたもの・プロファイルの正解の有無・読み直した回数など、人が原因を切り分けるための手がかり
- 経過: events.jsonl から、その時刻の前後を抜き出したもの（押した操作・本文・開いた画面・流れの手順・セーブとロード）

events.jsonl がないとき（テストなど）は、検出から分かる範囲で作る。
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ..events import SEVERITIES, Issue
from ..fuzz.reading import text_changed
from . import nextstep
from .stalls import Stall, find_stalls

WHO_GAME = "ゲーム"
WHO_HARNESS = "ハーネス（誤検知の見込み）"
WHO_HARNESS_STOPPED = "ハーネス"  # ハーネスの操作が止まった（Y-01）・遠回りした（進めなかった区間）
WHO_UNKNOWN = "未確定"
SEVERITY_LABEL = {"critical": "Critical", "major": "Major", "minor": "Minor", "info": "Info", "check": "要確認"}
RANK = {s: n for n, s in enumerate((*SEVERITIES[:2], "check", *SEVERITIES[2:]))}
LOG_RULES = ("L-01", "L-06")
BUTTON_RULES = ("S-01", "S-05")  # ボタンを押しても反応しない検出。押したボタンの並びごとにまとめる
SUSPECT_NOTE_WORDS = ("不具合の可能性", "進めない可能性")
NOTHING_TO_DO = "問題は見つからなかった。やることはない"
NOTHING_FOUND = ("検出・進めなかった区間・ハーネスが不具合の可能性を書いた記録・一度も反応しなかったボタンの、"
                 "どれもなかった")
FIRST_STEPS = 3  # まとめの「まずやること」に並べる項目の数
NO_ACTION = ("ゲーム側は対応不要", "個別の対応は不要")


@dataclass
class Item:
    """やることの 1 項目。"""

    title: str
    severity: str  # critical / major / minor / info / check（要確認）
    who: str = WHO_UNKNOWN
    basis: str = ""  # who の根拠（未確定なら空）
    what: str = ""  # 起きたこと（1 行）
    count: int = 0
    place: str = "-"  # 表に載せる場所（いくつもあれば最初の 1 つと数）
    places: list[str] = field(default_factory=list)  # 項目の節に載せる場所（省かずに全部）
    numbers: list[str] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    timeline: list[str] = field(default_factory=list)
    timeline_label: str = ""
    key: tuple[str, ...] | None = None  # 検出の項目のまとめ方（item_key）。進めなかった区間などは None
    kind: str = ""  # 検出以外の項目の種類（stall / short_stalls / suspects / silent）
    stall: Stall | None = None
    next_short: str = ""  # 次にやること（表に載せる短い形。post/nextstep.py）
    next: str = ""  # 次にやること（項目の節に載せる形）


def family(label: str) -> str | None:
    """ボタンの並びの名前: "click SaveLoadUI/Page05" や "SaveLoadUI/Slot (Clone)#3" → "SaveLoadUI/Page"・"SaveLoadUI/Slot (Clone)"。
    同じ並びの、番号だけ違うボタンを 1 つの項目にまとめるため。"""
    m = re.match(r"(?:\w+ )?([^/ ]+)/(.+)$", label.strip())
    if m is None:
        return None
    name = re.sub(r"#\d+$", "", m.group(2))
    name = re.sub(r"\d+$", "", name).rstrip() or name
    return f"{m.group(1)}/{name}"


def _button_of(issue: Issue) -> str | None:
    """反応しないと検出したボタンの label（S-05 は key、S-01 は確かめた操作）。"""
    body = issue.key.split(":", 1)[1] if ":" in issue.key else ""
    if issue.rule_id == "S-05":
        return body or None
    parts = body.split("|")
    if len(parts) >= 3 and parts[1].startswith("click "):
        return parts[1][len("click "):]
    return None


def item_key(issue: Issue) -> tuple[str, ...]:
    """やることの項目のまとめ方。前回のランとの比較（post/compare.py）も、この単位で比べる。"""
    if issue.rule_id in BUTTON_RULES:
        button = _button_of(issue)
        fam = family(button) if button else None
        if fam:
            return ("button", fam)
    if issue.rule_id in LOG_RULES:
        kind = issue.evidence.get("kind") or issue.detail.strip().split("\n", 1)[0]
        return (issue.rule_id, str(kind))
    return (issue.rule_id,)


def _state_of(issue: Issue) -> dict[str, Any]:
    """検出したときの画面（state.snapshot()）。古い記録の V-03 は state にウィンドウの様子の文字を入れていたので、dict だけを使う。"""
    st = issue.evidence.get("state")
    return st if isinstance(st, dict) else {}


def place_of(issue: Issue) -> str:
    st = _state_of(issue)
    # 最後の本文のあとにコマンドが進んでいれば、スクリプトが実際にいるその行（本文のない演出の途中）
    where = issue.evidence.get("where") or st.get("command_line_id") or st.get("line_id") or st.get("scene")
    return f"`{where}`" if where else "-"


def _wall(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None


class Log:
    """events.jsonl を時刻で引けるようにしたもの。wall は同じ書式（ISO 8601、同じ時差）なので、文字のまま並べて引く。"""

    def __init__(self, events: list[dict], cfg: dict[str, Any]):
        self.events = [e for e in events if e.get("wall")]
        self.walls = [str(e["wall"]) for e in self.events]
        self.cfg = cfg

    def index(self, wall: str) -> int:
        return bisect_left(self.walls, wall)

    def around(self, wall: str, before: float, after: float) -> tuple[int, int]:
        at = _wall(wall)
        if at is None:
            return 0, 0
        lo = (at - timedelta(seconds=before)).isoformat(timespec="milliseconds")
        hi = (at + timedelta(seconds=after)).isoformat(timespec="milliseconds")
        return bisect_left(self.walls, lo), bisect_right(self.walls, hi)

    def between(self, start: str, end: str) -> tuple[int, int]:
        return bisect_left(self.walls, start), bisect_right(self.walls, end)


def _short(text: Any, n: int = 30) -> str:
    s = " ".join(re.sub(r"<[^>]*>", "", str(text or "")).split())
    return s[:n] + ("…" if len(s) > n else "")


def _full(text: Any) -> str:
    """本文・検出の文面を、字数で切らずに 1 行にする（タグを除く）。複数行の文面（スタックトレースが続くログなど）は最初の行だけ。
    レポートは人が読み、ほかのファイルを開かずに何が起きたか分かるようにするため、項目の節では切らない。"""
    first = str(text or "").strip().split("\n", 1)[0]
    return " ".join(re.sub(r"<[^>]*>", "", first).split())


def _command_shown(d: dict[str, Any], keep: list[str]) -> bool:
    """経過に載せるコマンドか。アダプタが付けた種類（kind）が、シナリオの流れを変えるもの（control）か、ゲームが足した
    もの（custom）なら載せる。コマンドの名前の付け方はアセットごとに違うので、名前では決めない（keep は、プロファイルや
    yomawari.toml で足したい名前）。"""
    return d.get("kind") in ("control", "custom") or str(d.get("name")) in keep


def timeline(log: Log, lo: int, hi: int, limit: int, launch: int | None = None) -> list[str]:
    """events.jsonl の [lo, hi) を、人が読める経過にする。同じ行が続けば「×n」にまとめ、limit 行を超えれば、
    始めの 2/3 と終わりの 1/3 を残して間を省く（limit が 0 なら省かない）。"""
    keep = list(log.cfg.get("report_timeline_commands") or [])
    rows: list[list[Any]] = []  # [時刻, 文, 回数]
    opened: set[str] = set()
    continue_muted = False  # 本文送りの入力が止められているか（変わったときだけ経過に出す）
    last_op: list[Any] | None = None

    def add(wall: str, text: str) -> list[Any]:
        if rows and rows[-1][1] == text:
            rows[-1][2] += 1
            return rows[-1]
        rows.append([wall[11:19], text, 1])
        return rows[-1]

    for e in log.events[lo:hi]:
        if launch is not None and e.get("launch") != launch:
            continue
        k, d, wall = e.get("kind"), e.get("data") or {}, str(e.get("wall"))
        if k == "op":
            tag = "（流れ）" if d.get("by") == "flow" else "（イレギュラー）" if d.get("irregular") else ""
            last_op = add(wall, f"押した `{d.get('label')}`{tag}")
        elif k == "op_result":
            if last_op is not None and not d.get("responded", d.get("screen_changed", True)) and "反応なし" not in last_op[1]:
                last_op[1] += " → 反応なし"
            last_op = None
        elif k == "line" and e.get("source") == "game":
            add(wall, f"本文 `{d.get('line_id')}`「{_full(d.get('text'))}」")
        elif k == "scene":
            add(wall, f"scene `{d.get('name')}`")
        elif k == "menu" and d.get("name") and d["name"] not in opened:
            opened.add(d["name"])
            add(wall, f"画面が開いた `{d['name']}`")
        elif k == "menu_close" and d.get("name"):
            opened.discard(d["name"])
            add(wall, f"画面が閉じた `{d['name']}`")
        elif k == "command" and d.get("name") and _command_shown(d, keep):
            target = f" {d['target']}" if d.get("target") else ""
            add(wall, f"コマンド @{d['name']}{target}（`{d.get('line_id')}`）")
        elif k == "flow":
            if d.get("flow"):
                add(wall, f"流れ「{d['flow']}」手順 {d.get('step')}: {d.get('note')}")
            elif (d.get("from") or {}).get("flow"):
                add(wall, f"流れ「{d['from']['flow']}」を終えた")
        elif k == "answer":
            picked = " → ".join(str(p) for p in d.get("picked") or [])
            known = "（プロファイルの正解に沿う）" if d.get("follows") else "（プロファイルの正解: なし）" if not d.get("known") else ""
            add(wall, f"答えた: {picked}{known}")
        elif k == "judged":
            # 先へ進んだだけでは正解と限らない（外れの数をあとで数えてバッドエンドにするゲームがある）ので、正解とは書かない
            add(wall, f"答えの判定: {'先へ進んだ（同じ質問に戻らなかった）' if d.get('right') else '外れ（同じ質問に戻った）'}")
        elif k in ("save", "load") and d.get("phase") == "start":
            add(wall, f"{'セーブ' if k == 'save' else 'ロード'} {d.get('slot')}")
        elif k == "issue":
            add(wall, f"検出 [{d.get('rule_id')}] {d.get('title')}")
        elif k == "input" and e.get("source") == "game":
            muted = d.get("advance_muted") is True
            if muted != continue_muted:
                continue_muted = muted
                add(wall, "ゲームが本文送りの入力を止めた" if muted else "ゲームが本文送りの入力を戻した")
        elif k == "window_fit":
            add(wall, "ウィンドウが画面からはみ出していたので、タイトルバーをドラッグして"
                + ("戻した" if d.get("fitted") else "戻そうとした（収まらなかった）"))
        elif k == "launch":
            add(wall, "ゲームを起動した")
        elif k == "proc_exit":
            add(wall, f"ゲームが終了した（終了コード {d.get('code')}）")
        elif k == "choices":
            add(wall, f"選択肢が出た（{len(d.get('items') or [])} 個）")
    out = [f"{t} {text}" + (f" ×{n}" if n > 1 else "") for t, text, n in rows]
    return elide(out, limit, "…（{n} 行省略）…")


def elide(rows: list[str], limit: int, mark: str) -> list[str]:
    """limit 行を超えれば、始めの 2/3 と終わりの 1/3 を残し、間を mark（{n} に省いた行の数）の 1 行にする。"""
    if len(rows) <= limit or limit <= 0:
        return rows
    head = limit * 2 // 3
    tail = limit - head
    return [*rows[:head], mark.format(n=len(rows) - head - tail), *rows[-tail:]]


def _texts_of(e: dict, menu: str) -> dict[str, str]:
    return {k: v for k, v in ((e.get("data") or {}).get("texts") or {}).items() if k.startswith(menu + "/")}


def text_changed_after(log: Log, fam: str, ratio: float) -> tuple[int, int]:
    """fam の並びのボタンを押して反応しないとされたうち、押す前と後で、同じ画面のボタンの文字が変わっていた回数と、
    比べられた回数。押す前と後に、同じボタンの文字を読めていたときだけ比べる。押したボタン自身は除き、比べたボタンの
    ratio 以上の文字が変わっていれば、変わっていたとする。"""
    menu = fam.split("/", 1)[0]
    changed = compared = 0
    events = log.events
    for i, e in enumerate(events):
        if e.get("kind") != "op":
            continue
        label = str((e.get("data") or {}).get("label") or "")
        if not label.startswith("click ") or family(label) != fam:
            continue
        silent = next((not (r.get("data") or {}).get("responded", (r.get("data") or {}).get("screen_changed", True))
                       for r in events[i + 1:i + 200] if r.get("kind") == "op_result"), False)
        if not silent:
            continue
        before = next((_texts_of(x, menu) for x in reversed(events[max(0, i - 400):i])
                       if x.get("kind") == "read_text" and _texts_of(x, menu)), {})
        after: dict[str, str] = {}
        for x in events[i + 1:i + 400]:
            if x.get("kind") == "op":
                break
            if x.get("kind") == "read_text" and _texts_of(x, menu):
                after = _texts_of(x, menu)
                break
        same = [k for k in after if k in before and not label.endswith(k.split("/", 1)[1])]
        if not same:
            continue
        compared += 1
        if text_changed({k: before[k] for k in same}, {k: after[k] for k in same}, ratio):
            changed += 1
    return changed, compared


def _before(log: Log, issue: Issue) -> list[str]:
    """最初の検出より前の、同じ起動の手がかり: 起動した時刻と、最後に始めたロード。経過の窓の外にあることが多いので、
    数字に書く（起動してすぐ、途中のセーブを読み込んで止まった、など）。"""
    started = load = None
    for e in log.events[:log.index(issue.wall)]:
        if e.get("launch") != issue.launch:
            continue
        if e.get("kind") == "launch":
            started, load = e, None
        elif e.get("kind") == "load" and (e.get("data") or {}).get("phase") == "start":
            load = e
    out = []
    if started is not None:
        at, now = _wall(str(started["wall"])), _wall(issue.wall)
        after = f"、{(now - at).total_seconds():.0f} 秒後に検出" if at and now else ""
        out.append(f"この起動を始めた時刻: {str(started['wall'])[11:19]}{after}")
    if load is not None:
        out.append(f"この起動で最後に始めたロード: {(load.get('data') or {}).get('slot')}（{str(load['wall'])[11:19]}）")
    return out


def _issue_items(issues: list[Issue], log: Log | None, cfg: dict[str, Any]) -> list[Item]:
    groups: dict[tuple[str, ...], list[Issue]] = {}
    for i in issues:
        groups.setdefault(item_key(i), []).append(i)
    items = []
    for key, members in groups.items():
        first = members[0]
        severity = min((i.severity for i in members), key=lambda s: RANK.get(s, 99))
        places = list(dict.fromkeys(p for p in (place_of(i) for i in members) if p != "-")) or ["-"]
        item = Item(title=f"[{first.rule_id}] {first.title}", severity=severity, what=_full(first.detail),
                    count=len(members), place=places[0] + (f" ほか {len(places) - 1} か所" if len(places) > 1 else ""),
                    places=places, issues=members, key=key)
        if key[0] == "button":
            rules = "・".join(sorted({i.rule_id for i in members}))
            item.title = f"[{rules}] `{key[1]}` を押しても反応しない"
            if log is not None:
                changed, compared = text_changed_after(log, key[1], float(cfg["report_text_change_ratio"]))
                if compared:
                    item.numbers.append(f"押して反応しなかったあと、同じ画面のボタンの文字が変わっていた: {changed}/{compared} 回")
                if changed and changed * 2 >= compared:
                    item.who = WHO_HARNESS
                    item.basis = (f"押したあと、同じ画面のボタンの文字が変わっていた（{changed}/{compared} 回）。"
                                  "画面は変わったのに、ハーネスが反応と見なせていない")
        elif first.rule_id in LOG_RULES:
            item.title += f": {_short(key[1], 60)}"
            item.who, item.basis = WHO_GAME, "ゲームが出したログ"
        elif first.evidence.get("dump"):
            item.who, item.basis = WHO_GAME, "クラッシュダンプがある"
        elif first.rule_id == "Y-01":
            item.who, item.basis = WHO_HARNESS_STOPPED, "ゲームは動いていたのに、ハーネスが操作していなかった"
        launches = sorted({i.launch for i in members})
        item.numbers.insert(0, f"回数: {len(members)}（起動 {', '.join(f'#{n}' for n in launches)}）")
        if log is not None:
            item.numbers += _before(log, first)
            since = str(first.evidence.get("since_wall") or "")
            if since:
                # 止まってから検出するまでのあいだは同じ操作が続くだけなので、止まり始めたところの前後を見せる
                item.numbers.append(f"止まり始めた時刻: {since[11:19]}（最初に反応しなかった操作。検出の "
                                    f"{_sec_between(since, first.wall):.0f} 秒前）")
                lo, hi = log.around(since, float(cfg["report_timeline_before_sec"]),
                                    float(cfg["report_timeline_after_sec"]))
                item.timeline_label = f"止まり始めた時刻（{since[11:19]}、起動 #{first.launch}）の前後"
            else:
                lo, hi = log.around(first.wall, float(cfg["report_timeline_before_sec"]),
                                    float(cfg["report_timeline_after_sec"]))
                item.timeline_label = f"最初の検出（{first.wall[11:19]}、起動 #{first.launch}）の前後"
            item.timeline = timeline(log, lo, hi, 0, first.launch)  # 全部。長ければ、レポートに載せるときに別のファイルへ分ける
            if first.action == "restart":
                item.numbers.append(_recovery_of(log, first))
        items.append(item)
    return items


def _sec_between(a: str, b: str) -> float:
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds()


def _recovery_of(log: Log, first: Issue) -> str:
    """再起動する検出のあと、抜け出す操作を試した結果（fuzz/loop.py の recovered / recover_failed）。"""
    lo = log.index(first.wall)
    for e in log.events[lo:]:
        d = e.get("data") or {}
        if e.get("launch") != first.launch:
            break
        if e.get("kind") in ("recovered", "recover_failed") and d.get("rule") == first.rule_id:
            ops = " → ".join(f"`{o}`" for o in d.get("ops") or []) or "（操作なし）"
            how = "抜け出せたので、再起動しなかった" if e["kind"] == "recovered" else "抜け出せなかったので、再起動した"
            return f"検出のあと: {ops} を試し、{how}"
    return "検出のあと: 抜け出す操作は試さずに再起動した（操作では戻らない検出か、抜け出す操作を試さない設定）"


def _answers(log: Log, lo: int, hi: int) -> list[str]:
    """区間のあいだに答えたものの数字: 答えた回数、選んだもの（多い順）、プロファイルの正解、当たり外れ。"""
    answers = [e["data"] for e in log.events[lo:hi] if e.get("kind") == "answer"]
    judged = [e["data"] for e in log.events[lo:hi] if e.get("kind") == "judged"]
    out = []
    if answers:
        picked = Counter(" → ".join(str(p) for p in a.get("picked") or []) for a in answers)
        out.append(f"答えた: {len(answers)} 回（" + "、".join(f"{p} ×{n}" for p, n in picked.most_common()) + "）")
        known = list(dict.fromkeys(k for a in answers for k in a.get("known") or []))
        if known:
            follows = sum(1 for a in answers if a.get("follows"))
            deliberate = sum(1 for a in answers if a.get("deliberate"))
            out.append(f"プロファイルの正解: 分かっていた（{' / '.join(known)}）。正解に沿って答えた {follows} 回"
                       + (f"、わざと外れを答えるつもりだった {deliberate} 回" if deliberate else ""))
        elif far := list(dict.fromkeys(f for a in answers for f in a.get("far") or [])):
            out.append(f"プロファイルの正解: なし（正解の {' / '.join(far)}。補う幅 answer_at_shift より遠いので使わなかった。"
                       "プロファイルの at を直すか、answer_at_shift を広げる）")
        else:
            out.append("プロファイルの正解: なし（この質問の正解はプロファイルに書いていないか、質問の行を特定できなかった）")
    if judged:
        right = sum(1 for j in judged if j.get("right"))
        out.append(f"答えの判定: 先へ進んだ {right} 回、外れ（同じ質問に戻った） {len(judged) - right} 回")
    return out


def _stall_numbers(st: Stall, log: Log | None) -> list[str]:
    out = []
    if st.ops:
        out.append(f"操作: {st.ops} 回（押しても反応しなかった {st.no_response} 回）")
        out.append("多かった操作: " + "、".join(f"`{o}` ×{c}" for o, c in st.top_ops.most_common()))
    if st.reread or st.loads:
        out.append(f"読んだことのある本文を読み直した: {st.reread} 行、ロード: {st.loads} 回")
    if st.flow_new:
        out.append(f"ゲームの流れの途中で新しく読んだ本文: {st.flow_new} 行")
    loop = st.loop()
    if loop is not None and loop[1] > 1:
        out.append(f"流れの外でいちばん多く読み直した本文の行: `{loop[0]}` を {loop[1]} 回")
    if st.loop_switches:
        out.append(f"輪に入ったとみなして「画面を見て回る」にした: {st.loop_switches} 回")
    if log is not None:
        lo, hi = log.between(st.start_wall, st.end_wall)
        steps = Counter(f"「{e['data'].get('flow')}」手順 {e['data'].get('step')}（{e['data'].get('note')}）"
                        for e in log.events[lo:hi] if e.get("kind") == "flow" and (e.get("data") or {}).get("flow"))
        if steps:
            out.append("流れの手順に入った回数: " + "、".join(f"{s} {c} 回" for s, c in steps.most_common()))
        out += _answers(log, lo, hi)
    if st.issues:
        out.append("このあいだの検出: " + "、".join(f"{r} {c} 件" for r, c in st.issues.most_common()))
    if st.restarts:
        out.append(f"このあいだの起動し直し: {st.restarts} 回")
    return out


def _minutes(sec: float) -> str:
    return f"{sec / 60:.0f} 分" if sec >= 60 else f"{sec:.0f} 秒"


def _stall_items(stalls: list[Stall], log: Log | None, cfg: dict[str, Any]) -> list[Item]:
    long = [s for s in stalls if s.sec >= float(cfg["report_stall_item_sec"])]
    short = [s for s in stalls if s not in long]
    items = []
    for st in sorted(long, key=lambda s: -s.sec):
        where = st.line_id or st.scene or "-"
        item = Item(title=f"`{where}` から {_minutes(st.sec)}進めなかった", severity="check",
                    what=f"{st.start_wall[11:19]} から{_minutes(st.sec)}、新しい本文・scene・選択肢に届かなかった。{st.ended}",
                    count=1, place=f"`{where}`" + (f"「{st.line_text}」" if st.line_text else ""),
                    numbers=_stall_numbers(st, log), kind="stall", stall=st)
        item.next_short, item.next, detour = nextstep.for_stall(st, cfg)
        if detour is not None:
            item.who, item.basis = WHO_HARNESS_STOPPED, detour
        if log is not None:
            lo, hi = log.between(st.start_wall, st.end_wall)
            item.timeline = timeline(log, max(0, lo - 1), hi, 0)
            item.timeline_label = "進めなかった区間"
        items.append(item)
    if short:
        total = sum(s.sec for s in short)
        items.append(Item(
            title=f"短く進めなかった区間 {len(short)} 件", severity="check", count=len(short), kind="short_stalls",
            what=f"{_minutes(min(s.sec for s in short))}〜{_minutes(max(s.sec for s in short))}、計 {_minutes(total)}",
            numbers=[f"{_minutes(s.sec)}: `{s.line_id or s.scene}`（{s.start_wall[11:19]} から）。{s.ended}"
                     for s in sorted(short, key=lambda s: -s.sec)]))
    return items


def _silent_item(silent: dict[str, int]) -> Item | None:
    if not silent:
        return None
    fams = Counter()
    for label, n in silent.items():
        fams[family(label) or label] += n
    return Item(title=f"一度も反応しなかったボタン {len(silent)} 個", severity="check", count=len(silent), kind="silent",
                what="押しても画面が一度も変わらなかった。ロック中・空のスロットなど仕様どおりなら問題ない",
                numbers=[f"`{f}`: 押した {n} 回" for f, n in fams.most_common()])


def build_items(issues: list[Issue], events: list[dict], cfg: dict[str, Any], notes: list[str],
                silent: dict[str, int], focus: dict[str, int] | None = None) -> list[Item]:
    """やることの項目を、重い順に。同じ重さなら、ランの目的で重点的に見るルール（focus の順）、誰が直すかが分かっている
    もの（ゲーム）、未確定、誤検知の見込みの順。"""
    focus = focus or {}
    log = Log(events, cfg) if events else None
    items = _issue_items(issues, log, cfg)
    for it in items:
        if any(i.rule_id in focus for i in it.issues):
            it.title += "（重点）"
    if events:
        items += _stall_items(find_stalls(events, float(cfg["stall_report_sec"])), log, cfg)
    suspects = [n for n in notes if any(w in n for w in SUSPECT_NOTE_WORDS)]
    if suspects:
        items.append(Item(title=f"ハーネスが不具合の可能性を書いた記録 {len(suspects)} 件", severity="check",
                          count=len(suspects), kind="suspects", what="ハーネスの推定。プロファイルが古いか、ゲームの不具合か、ハーネスの読み違いか",
                          numbers=suspects))
    s = _silent_item(silent)
    if s is not None:
        items.append(s)
    order = {WHO_GAME: 0, WHO_UNKNOWN: 1, WHO_HARNESS_STOPPED: 2, WHO_HARNESS: 3}

    def first_focus(it: Item) -> int:
        return min((focus[i.rule_id] for i in it.issues if i.rule_id in focus), default=len(focus))

    # 検出は回数の多い順。進めなかった区間・記録などは作った順（長い区間が先）
    return sorted(items, key=lambda it: (RANK.get(it.severity, 99), first_focus(it), order.get(it.who, 1),
                                         -it.count if it.issues else 0))


def last_progress(events: list[dict]) -> dict | None:
    """最後に新しく届いた本文の行（ゲームの流れの途中で読んだものを除く）。"""
    seen: set[str] = set()
    in_flow = False
    last = None
    for e in events:
        k, d = e.get("kind"), e.get("data") or {}
        if k == "flow" and e.get("source") == "harness":
            in_flow = d.get("flow") is not None
        if k == "line" and e.get("source") == "game" and d.get("line_id") is not None:
            if d["line_id"] not in seen:
                seen.add(d["line_id"])
                if not in_flow:
                    last = e
    return last


def render_top(items: list[Item], events: list[dict], duration_sec: float, launches: int, restarts: int,
               stopped: str, cfg: dict[str, Any], error_before: Any, interrupted: bool = False,
               prev_items: dict[tuple[str, ...], tuple[str, int]] | None = None,
               files: dict[str, str] | None = None) -> list[str]:
    """「まとめ」「やること」と項目ごとの節。項目がなければ、問題が見つからず、やることがないとはっきり書く。
    prev_items（前回のランの項目 → (見出し, 回数)）があれば、「やること」の表に前回の列を足す。
    files を渡せば、report_timeline_lines より長い経過は始めと終わりだけを節に載せ、全部を別のファイル（timeline/<番号>.md）に
    して files（レポートからの相対パス → 中身）に入れ、節からリンクする。渡さなければ、経過を省かずに節に全部載せる。"""
    nextstep.assign(items, cfg, error_before)
    out = ["## まとめ", ""]
    hours = duration_sec / 3600
    out.append(f"- {hours:.1f} 時間、起動 {launches} 回（再起動 {restarts} 回）。{stopped}")
    last = last_progress(events)
    if last is not None:
        d = last["data"]
        out.append(f"- 最後に新しく届いたところ: 行 `{d.get('line_id')}`「{_full(d.get('text'))}」（{str(last['wall'])[11:16]}）")
    finishes = [e for e in events if e.get("kind") == "finish_reached" and e.get("source") == "harness"]
    if finishes:
        at = "、".join(str(e.get("wall", ""))[11:16] for e in finishes)
        out.append(f"- エンディングに届いた: {len(finishes)} 回（{at}、行 `{(finishes[0].get('data') or {}).get('line_id')}`）。"
                   "そのあとの遊び直しは、次の周として、新しく届いたところを数え直した")
    stalls = find_stalls(events, float(cfg["stall_report_sec"])) if events else []
    if stalls:
        st = max(stalls, key=lambda s: s.sec)
        share = f"（ランの {st.sec / duration_sec:.0%}）" if duration_sec > 0 else ""
        out.append(f"- いちばん長く進めなかった区間: {_minutes(st.sec)}{share}、`{st.line_id or st.scene}` から。{st.ended}")
    who = Counter(it.who for it in items)
    if items:
        out.append(f"- やること {len(items)} 件（"
                   + "、".join(f"{w} {who[w]}" for w in (WHO_GAME, WHO_UNKNOWN, WHO_HARNESS_STOPPED, WHO_HARNESS) if who[w]) + "）")
    else:
        out.append(f"- {NOTHING_TO_DO}" + ("（途中で止めたので、止めるまでの範囲）" if interrupted else ""))
    out.append("")
    # 対応不要のものと、ほかの項目を先に片づけるもの（「#2 のエラーを先に直す」など）は並べない
    first = [(n, it) for n, it in enumerate(items, 1)
             if not it.next_short.startswith(NO_ACTION) and not it.next_short.startswith("#")][:FIRST_STEPS]
    if first:
        out += ["### まずやること", ""]
        out += [f"{k}. {it.next_short}: #{n} {_cell(it.title)}" for k, (n, it) in enumerate(first, 1)]
        out.append("")
    out += ["## やること", ""]
    if not items:
        return out + [f"なし。{NOTHING_FOUND}", ""]
    out += [("同じ種類の検出・区間を 1 項目にまとめ、重い順に並べた。「誰が直す」は、決まった根拠で判断できたときだけ書く"
             "（ほかは未確定）。「次にやること」は、未確定なら、何を見ればどちらか決まるかを書く（詳しくは下の節）"), ""]
    if prev_items is None:
        out += ["| # | 起きたこと | 次にやること | 重さ | 誰が直す | 回数 | 場所 |", "|---|---|---|---|---|---|---|"]
    else:
        out += ["| # | 起きたこと | 次にやること | 重さ | 誰が直す | 回数 | 前回 | 場所 |", "|---|---|---|---|---|---|---|---|"]
    for n, it in enumerate(items, 1):
        prev = ""
        if prev_items is not None:
            prev = f"{prev_mark(it, prev_items)} | "
        out.append(f"| {n} | {_cell(it.title)} | {_cell(it.next_short)} | {SEVERITY_LABEL.get(it.severity, it.severity)} | "
                   f"{it.who} | {it.count} | {prev}{_cell(it.place)} |")
    out.append("")
    for n, it in enumerate(items, 1):
        out += [f"### {n}. {it.title}", "",
                f"- 次にやること: {it.next}",
                f"- 重さ: {SEVERITY_LABEL.get(it.severity, it.severity)}",
                f"- 誰が直す: {it.who}" + (f"。根拠: {it.basis}" if it.basis else ""),
                f"- 起きたこと: {it.what}"]
        if len(it.places) > 1:
            out.append(f"- 場所（{len(it.places)} か所）: " + "、".join(it.places))
        elif it.place != "-":
            out.append(f"- 場所: {it.place}")
        if it.numbers:
            out.append("- 数字:")
            out += [f"  - {x}" for x in it.numbers]
        if it.issues:
            out.append("- 検出:")
            for i in it.issues:  # 省かずに全部並べる（省くと、どの検出が起きたかを読む人が確かめられない）
                line = f"  - {i.wall[11:19]}（起動 #{i.launch}）{place_of(i)}: {_full(i.detail)}"
                err = error_before(i)
                if err is not None:
                    line += f"。直前のエラーログ: {_full(err.detail)}"
                if i.evidence.get("recent"):
                    line += "。直前の操作: " + " → ".join(f"`{r}`" for r in i.evidence["recent"][-5:])
                out.append(line)
            first = it.issues[0]
            st = _state_of(first)
            if st:
                line = f"行 `{st.get('line_id')}`"
                if st.get("command_line_id"):
                    line = (f"行 `{st['command_line_id']}`（最後の本文は `{st.get('line_id')}`。"
                            "そのあとはコマンドだけが進んでいた）")
                out.append(f"- 最初の検出のときの画面: scene `{st.get('scene')}`、{line}、"
                           f"menu {', '.join(f'`{m}`' for m in st.get('menus') or []) or 'なし'}、"
                           f"最前面のモーダル `{st.get('top_modal')}`")
            if first.evidence.get("log"):
                out += ["- ログ抜粋:", "", "```text", str(first.evidence["log"]).rstrip("\n"), "```"]
            if first.evidence.get("dump"):
                out.append(f"- クラッシュダンプ: `{first.evidence['dump']}`")
            if first.evidence.get("looks_png"):
                out += ["- 覚えた絵（基準、左）と今回の絵（右）。小さな灰色の絵で比べている:", "",
                        f"  ![基準と今回]({first.evidence['looks_png']})"]
            snap = first.evidence.get("snapshot") or {}
            if snap:
                links = [f"[画面]({snap['png']})"] if snap.get("png") else []
                links.append(f"[状態と直前のイベント]({snap['json']})")
                if snap.get("stacks"):
                    links.append(f"[ハーネスが止まっていた場所]({snap['stacks']})")
                when = ("押す前に見た目を測ったときの画面" if first.evidence.get("snapshot_before_press")
                        else "再起動の前に残した" if first.action == "restart" else "検出したときに残した")
                out.append(f"- 最初の検出のときの状況（{when}）: {'・'.join(links)}")
            log_name = "player.log" if first.launch == 0 else f"player.{first.launch}.log"
            out.append(f"- ログ: [{log_name}]({log_name})")
        if it.timeline:
            limit = int(cfg["report_timeline_lines"])
            if files is not None and len(it.timeline) > limit > 0:
                # 長い区間は数万行になり、レポートに全部は載せられない。省いたところも人が読めるように、全部を別のファイルにする
                name = f"timeline/{n}.md"
                files[name] = "\n".join([f"# 経過: #{n} {it.title}", "", f"{it.timeline_label}。{len(it.timeline)} 行。",
                                         "", "[レポートに戻る](../report.md)", "", "```text", *it.timeline, "```", ""])
                shown = elide(it.timeline, limit, "…（{n} 行は、下の「経過の全部」に）…")
                out += [f"- 経過（{it.timeline_label}。始めと終わり）:", "", "```text", *shown, "```",
                        f"- 経過の全部（{len(it.timeline)} 行）: [{name}]({name})"]
            else:
                out += [f"- 経過（{it.timeline_label}）:", "", "```text", *it.timeline, "```"]
        out += ["", "- 判定: [ ] 正しい検出　[ ] 誤検知", ""]
    return out


def prev_mark(it: Item, prev_items: dict[tuple[str, ...], tuple[str, int]]) -> str:
    """「やること」の表の前回の列: 前回もあった検出は「継続（前回 n 回）」、なかったものは「**新規**」。検出でない項目は「—」。"""
    if it.key is None:
        return "—"
    if it.key in prev_items:
        return f"継続（前回 {prev_items[it.key][1]} 回）"
    return "**新規**"


def _cell(text: str) -> str:
    line = str(text).strip().split("\n", 1)[0].replace("|", "\\|")
    return line if len(line) <= 120 else line[:120] + "…"
