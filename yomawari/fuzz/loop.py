"""ファジングのループ（DESIGN.md §9）。

1. 通常の操作を選んで押し、画面の状態（GameState.signature）が変わるまで待つ。結果を op_result として出す
2. fuzz モードでは、ゲームのイベント（暗転の開始、本文、選択肢、セーブなど）を受けてから 0〜trigger_delay_max_sec 後に
   イレギュラー操作を差し込む。時間ベースでも irregular_prob の確率で差し込む
3. イレギュラー操作の次の通常の操作は「応答確認」として扱う（反応がなければ S-01）。
   応答確認には、同じ状態で前に反応があった操作だけを使う（空のセーブスロットなど、普段から反応しないボタンで誤検知しないように）。
   そういう操作がなければ、その回は応答確認をしない

判定（S-01 / S-02 / S-05 / C-04）は detect/engine.py が op / op_result / exit_expected イベントから行う。
ここは操作と、反応があったかどうかの記録だけをする。

ボタンの役割（DESIGN.md §9「役割の推定と判定」）は、押す前の推定を Guard（RoleBook）が持ち、押したあとの観測で確定する。
ここで確定するのは、前面のアプリの切り替わり（external）、タイトル画面の再表示（to_title）、解像度の変化（system_setting）。
終了（exit）はプロセスの終了を見ているウォッチドッグが確定する。推定だけの exit は、押して role_window_sec のうちに
終わらなければ推定を取り消す（C-04 にしない）。
"""

from __future__ import annotations

import asyncio
import dataclasses
from fnmatch import fnmatchcase
import random
import re
import threading
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..events import Event
from ..input.keys import driver_key
from ..input.pointer import InputBlocked, Pointer, PointerError, ScreenChanged
from ..sensors.screen import Shot
from ..state import GameState, Rect, Target
from .decider import Decider
from .experience import Experience, Press
from .guard import Guard
from .keyboard import DIRECTIONS, NAV, InputStyle, next_direction
from .roles import title_return_evidence
from .looks import Values, alike, brighter, brightest, dark, disabled_looks, groups, inactive, letters, masked, measure, text_inactive
from .advisor import ChoiceAdvisor
from .reading import assign, clearly_changed, text_changed, unread
from .ops import (
    Op,
    escape_candidates,
    free_point,
    irregular_candidates,
    normal_candidates,
    state_key,
)
from .flow import Answer, FlowTracker, matches, text_matches
from .resume import SaveHints, newest_slots, older_than, stamp_key
from .settings_tour import GUARDED_KEYS, SettingsTour, VolumeHold
from .rollback import EDGE_OPS, EDGE_TIMINGS, PATTERNS, RollbackWatch, Step, describe, edge_timing, step_of
from .listing import (
    MASKED, NO, OK, UNKNOWN, Goal, Ledger, Row, blind_candidates, direction, distance, moves, stuck_rows,
)

# プレイの目的（random モード）→ レポートでの呼び方
# 画面を開く操作として覚える、ボタンでない操作の種類（右クリックメニュー・Esc で開くポーズ画面など）
OPENER_KINDS = ("right_click", "key")
INTENTS = {"progress": "本編を進める", "explore": "画面を見て回る"}
# 再起動する前に、抜け出す操作を試すルール（ゲームは動いているが進まない）
RECOVERABLE = ("S-02", "S-03", "S-06")

# イレギュラー操作を差し込むきっかけにするゲームのイベント
# drag の向き → 描画領域の正規化座標での移動の向き（上へドラッグすると、下にある項目が出てくる）
DRAG = {"up": (0.0, -1.0), "down": (0.0, 1.0), "left": (-1.0, 0.0), "right": (1.0, 0.0)}



def _pick_matches(text: str | None, pattern: str) -> bool:
    """画面から読んだ文字が、プロファイルの正解の pick に当たるか。画面から読んだ文字には、前後にアイコンや枠の読み違い
    （「•No.002 …」の「•」など）が付くことがあるので、前後に余計な文字があってもよいとする
    （「•No.002 …」が "No.002*" に当たらず、正解の思い出を目標にしなかった）。"""
    return text_matches(text, (pattern, f"*{pattern}*"))


# 本文の行（line_id）の「スクリプト:行番号(.インラインの番号)」。行番号がずれた at を補うときに、同じスクリプトの近さを比べる
_LINE_ID = re.compile(r"^(.+):(\d+)(?:\.\d+)?$")


def _line_pos(line_id: str) -> tuple[str, int] | None:
    m = _LINE_ID.match(line_id)
    return (m[1], int(m[2])) if m else None


def _moved_answers(answers: tuple[Answer, ...], line: str, got: str | None,
                   shift: int) -> list[tuple[Answer, str, str]]:
    """行 line の本文 got が at_text に当たり、同じスクリプトで at から shift 行以内にある正解（at の行番号がずれたもの）。
    at がいちばん近いものだけを (正解, at, line) で返す。同じ近さで別の at の正解があれば、どちらの質問か決められないので返さない。
    ワイルドカードで書いた at は補わない。"""
    pos = _line_pos(line)
    if shift <= 0 or got is None or pos is None:
        return []
    found: list[tuple[int, Answer, str]] = []
    for a in answers:
        best: tuple[int, str] | None = None
        for p, want in zip(a.at, a.at_text):
            if any(c in p for c in "*?["):
                continue
            ap = _line_pos(p)
            if ap is None or ap[0] != pos[0]:
                continue
            d = abs(ap[1] - pos[1])
            if 0 < d <= shift and text_matches(got, (want,)) and (best is None or d < best[0]):
                best = (d, p)
        if best is not None:
            found.append((best[0], a, best[1]))
    if not found:
        return []
    near = min(d for d, _, _ in found)
    picked = [(a, p, line) for d, a, p in found if d == near]
    return picked if len({p for _, p, _ in picked}) == 1 else []


def _far_answers(answers: tuple[Answer, ...], ids: list[str], texts: dict[str, str],
                 shift: int) -> list[tuple[Answer, str, str, int]]:
    """直近の本文の行（古い順）のうち、いちばん新しい行で、同じスクリプトで at から shift 行より遠くにあり、本文が at_text に
    当たる正解を (正解, at, 行, ずれ) で返す。補う幅を超えてずれた at で、正解を使えなかったことをレポートで分かるようにするため
    （演出を足している最中のスクリプトで at が 59 行ずれ、正解の分からない質問として 6 時間答えを探した）。
    ワイルドカードで書いた at は見ない。"""
    for line in reversed(ids):
        pos, got = _line_pos(line), texts.get(line)
        if pos is None or got is None:
            continue
        found = []
        for a in answers:
            for p, want in zip(a.at, a.at_text):
                ap = None if any(c in p for c in "*?[") else _line_pos(p)
                if ap is not None and ap[0] == pos[0] and abs(ap[1] - pos[1]) > shift and text_matches(got, (want,)):
                    found.append((a, p, line, abs(ap[1] - pos[1])))
        if found:
            return found
    return []


def _nearest_answers(answers: tuple[Answer, ...], ids: list[str], texts: dict[str, str] | None = None,
                     shift: int = 0) -> tuple[tuple[Answer, ...], list[tuple[Answer, str, str, str]],
                                          list[tuple[Answer, str, str]]]:
    """直近の本文の行（古い順）のうち、いちばん新しい行で at に当たる正解。その前の行で当たるものは、前の質問の正解なので含めない
    （質問が続く場面で、前の質問の正解まで当たり、前の質問の思い出を選び続けた）。
    at_text を書いた正解は、ゲームが出したその行の本文と比べ、違えば使わずに、(正解, 行, 出た本文, at_text) を2つめに返す
    （スクリプトを直して行番号がずれ、at が隣の質問の行を指し、別の質問の正解で答え続けた）。
    at に当たる正解がない行でも、同じスクリプトで at から shift 行以内にあり、本文が at_text に当たれば、その行を質問の行とし、
    (正解, at, 行) を3つめに返す（スクリプトに行を足し引きしただけで、正解が使えなくならないため）。"""
    texts = texts or {}
    for line in reversed(ids):
        hit, stale = [], []
        for a in answers:
            k = next((i for i, p in enumerate(a.at) if fnmatchcase(line, p)), None)
            if k is None:
                continue
            got = texts.get(line)
            if a.at_text and got is not None and not text_matches(got, (a.at_text[k],)):
                stale.append((a, line, got, a.at_text[k]))
            else:
                hit.append(a)
        if hit:
            return tuple(hit), stale, []
        moved = _moved_answers(answers, line, texts.get(line), shift)
        if moved:
            return tuple(a for a, _, _ in moved), stale, moved
        if stale:
            return (), stale, []
    return (), [], []


@dataclass
class FuzzRun:
    """ラン全体で持ち越すもの（試行回数、external の使用済み、統計）。起動し直しても引き継ぐ。"""

    mode: str  # fuzz | random
    decider: Decider
    guard: Guard
    rng: random.Random
    cfg: dict[str, Any]
    response_timeout: float
    # 応答確認に使う操作の数（rules.yaml の S-01 の checks）。反応がなければ、前に反応した別の操作でもう一度確かめる
    response_checks: int = 1
    # 応答確認に使う操作は、同じ状態でこの回数以上反応したもの（rules.yaml の S-01 の probe_min_hits）
    response_min_hits: int = 1
    started: float = field(default_factory=time.monotonic)
    last_exit_t: float | None = None
    run_sec: float = 0.0  # ランの長さ（--hours）。長いランで expect_exit の間隔を延ばすのに使う
    stats: Counter[str] = field(default_factory=Counter)
    labels: set[str] = field(default_factory=set)
    recent: deque[str] = field(default_factory=lambda: deque(maxlen=10))
    responsive: set[tuple[str, str]] = field(default_factory=set)  # (状態, 操作) のうち、反応があったもの
    # (状態, 操作) ごとの、反応して別の画面に切り替えた・本文を進めた回数。応答確認に使う操作を選ぶのに使う。
    # 同じ画面の中身だけが変わった反応（ページ・タブ・スクロール）は数えない。すでにその状態だと、押しても何も起きない
    hits: Counter[tuple[str, str]] = field(default_factory=Counter)
    # 押すと切り替わる操作（トグル、押すと設定の値だけが変わるもの、ほかのボタンの文字だけが変わるページ・タブ）。
    # オンになったあとは、もう一度押しても何も起きないことがあるので、応答確認に使わない
    # （押してロードに切り替えたタブを応答確認で押し直し、S-01 にした）
    switches: set[str] = field(default_factory=set)
    # ページ・タブのボタン（label）→ 押してほかのボタンの文字が変わったときの、同じ画面のボタンの文字。いまの文字が
    # これと同じなら、そのページはもう出ていて、押しても何も起きないのが正しい（出ているページのボタンを 3 回押して、
    # 反応しないので S-05 にした）
    switch_views: dict[str, dict[str, str]] = field(default_factory=dict)
    # ページ・タブのボタン（label）→ 押して同じ画面のボタンの並びだけが変わったときの、その画面の見えているボタンの並び。
    # いまの並びがこれと同じなら、そのページはもう出ていて、押しても何も起きないのが正しい（1 ページ目のボタンは、
    # ほかのページから押すと「前へ」のボタンが消えるので反応したとし、1 ページ目が出ているときに 3 回押して S-05 にした）
    switch_lists: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # 押すと設定の値だけが変わったボタン（label）→ 変わった設定と、押したあとの値。同じ値のときに押して反応しないのは、
    # 「選ばれている値を押しても作用しない」ことを確かめた押下で、不具合としない（選ばれている
    # 言語・文字の速さの選択肢を押して S-05 にした）
    setting_effects: dict[str, dict[str, Any]] = field(default_factory=dict)
    # プロファイルの [screens.<menu>] silent（押しても反応しないのが仕様のボタン）。"<menu>/<ボタンの name>"
    silent_spec: set[str] = field(default_factory=set)
    # 反応しなくて正しい押下を確かめた回数（理由, label）。ハーネスの記録に、ボタンごとに最初の1回を書く
    expected_silent: Counter[tuple[str, str]] = field(default_factory=Counter)
    last_press: tuple[str, float] | None = None  # 最後に押したボタンの label と時刻（役割の確定に使う）
    # 押したあともゲームが動き続けた（同じ起動のうちに次の操作をした）ボタンの label。終了ボタンとはみなさない
    survived: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)  # report.md の「ハーネスの記録」に載せること
    inactive_words: list[str] = field(default_factory=list)  # rules.yaml の inactive_hints.text
    masked_chars: str = ""  # rules.yaml の inactive_hints.masked（伏せ字の文字）
    save_hints: SaveHints = field(default_factory=SaveHints)  # rules.yaml の save_hints（セーブ済みのスロット・続きから）
    resume_until: float | None = None  # 起動し直して、続きから遊ぼうとしているあいだ（この時刻まで）
    resume_why: str | None = None  # 続きから遊ぼうとしたわけ（ハーネスの記録に書く。None は起動し直した・--continue）
    # エンディング（プロファイルの [finish] at）に届いてから、まだはじめから遊び直していない。そのあいだはタイトルに
    # 戻っても起動し直しても、続きから遊ばない（DESIGN.md §9「エンディングのあとの遊び直し」）。いちばん新しいセーブは
    # エンディングの中にあるので、ロードしてはエンディングを読み、タイトルに戻ってまたロードするのを 86 分くり返した
    finished: bool = False
    # エンディングのあとタイトルに出た（戻った・起動し直した）。ここからロードせずに本文が始まったら、はじめから遊び直した
    finish_title: bool = False
    finish_loaded: bool = False  # finish_title のあとにセーブをロードした（ロードして始まった本文は、遊び直しではない）
    saved_t: float | None = None  # 最後にセーブした時刻（流れの外。ゲームが流れの中で自分でするセーブは除く）
    saved_wall: float | None = None  # saved_t と同じときの time.time()（スロットの文字の日時と比べる。起動し直しても残す）
    resume_pages: int = 0  # 続きから遊ぶあいだに、ページを送った回数
    # 続きから遊ぶあいだに見たセーブのうち、いちばん新しいもの（スロットのボタン, 文字）。自分のセーブが見つからなければこれを選ぶ
    resume_best: tuple[str, str] | None = None
    # 自分のセーブを探すのをやめ、resume_best をロードしに行くと決めたときの resume_pages（決めていなければ None）
    resume_settled: int | None = None
    slot_stems: set[str] = field(default_factory=set)  # セーブ済みと読めたスロットの名前（#N を除く）。文字を読む前の同じ名前のボタンも押さない
    resume_texts: dict[str, str | None] = field(default_factory=dict)  # 続きから遊ぶあいだに見えていたセーブ済みのスロットの文字
    resume_load: tuple[str, str | None] | None = None  # 続きから遊ぶためにロードしたスロットと文字（本文が出たら消す）
    bad_saves: dict[str, str | None] = field(default_factory=dict)  # ロードしても進めなかったスロットと文字。続きから遊ぶときに選ばない
    save_first_until: float | None = None  # 終了ボタンを試す前・区間を始める前にセーブしようとしているあいだ（この時刻まで）
    save_first_checked: float | None = None  # セーブしようとしているあいだ、最後に見た時刻（流れの途中の時間を数えないため）
    exit_unsaved: bool = False  # セーブできないまま終了を試すことにした（流れの途中では終了を試さない）
    continue_previous: bool = False  # ランの最初の起動でも続きから遊ぶ（--continue）
    # 巻き戻しのエッジケース（fuzz/rollback.py）
    rollback: RollbackWatch = field(default_factory=RollbackWatch)
    edge_sent: Counter[tuple[str, str]] = field(default_factory=Counter)  # (タイミング, 操作の種類) → 差し込んだ回数
    rollback_dead: Counter[str] = field(default_factory=Counter)  # タイミング → 差し込んだのに前の行に戻らなかった回数
    menu_opener: dict[str, Step] = field(default_factory=dict)  # 開いているモーダル → それを開いた操作
    last_step: tuple[Step, float] | None = None  # 最後に行った操作と時刻
    text_decided: set[str] = field(default_factory=set)  # 文字で押せるかを決めた並び（「ハーネスの記録」に1回書く）
    # 見た目（fuzz/looks.py）。ランのあいだ覚えておく
    dim_seen: set[str] = field(default_factory=set)  # 暗いボタンがあると記録した並び
    bright_noted: set[str] = field(default_factory=set)  # 新しく明るくなったとして先に押したボタン（ランで1回だけ）
    dim_history: dict[str, bool] = field(default_factory=dict)  # ボタン（label）→ 前に測ったとき暗かったか
    # ボタン（label）ごとの、明るさを測った回数と、そのうち半透明・灰色に見えた回数（V-07 に渡す見た目を、揺れで決めないため）
    look_seen: Counter[str] = field(default_factory=Counter)
    look_faded: Counter[str] = field(default_factory=Counter)
    newly_bright: set[str] = field(default_factory=set)  # 前は暗かったのに明るくなり、まだ押していないボタン
    screen_weights: dict[str, float] = field(default_factory=dict)  # プロファイルの [screens.<menu>] weight
    flow: FlowTracker = field(default_factory=lambda: FlowTracker([]))  # ゲームの流れ（プロファイルの [[flow]]）
    # 一覧の台帳と目標（fuzz/listing.py）。ランのあいだ覚えておく
    ledger: Ledger = field(default_factory=Ledger)
    silent: set[str] = field(default_factory=set)  # 最後に押したとき反応しなかったボタンの label
    # 反応しなかったボタン → 反応しなかったあとに見た、いちばん明るい見た目（平均・明るい部分）と、読めた文字の数。
    # 開示された（はっきり明るくなった・文字が読めるようになった）かを見て、反応しないボタンから外す（_revive）
    silent_look: dict[str, tuple[float, float]] = field(default_factory=dict)
    silent_letters: dict[str, int] = field(default_factory=dict)
    revived_noted: set[str] = field(default_factory=set)
    answered: set[str] = field(default_factory=set)  # 押して反応があったことのあるボタンの label
    miss_streak: Counter[str] = field(default_factory=Counter)  # ボタンの label → 続けて反応しなかった回数（このラン）
    # 見た目の推定（明るさ・半透明・文字）。並び → 測ったボタン、見分けられた（押せなさそうなものがあった）並び
    look_groups: dict[str, set[str]] = field(default_factory=dict)
    look_split: set[str] = field(default_factory=set)
    shot_failed: bool = False  # 画面を撮れなかった（「ハーネスの記録」に1回書く）
    # menu → それを開いたボタンの label（ハーネスがボタンを押して開いた寄り道の画面）。ここにない menu はゲームが開いたもの
    opened_by: dict[str, str] = field(default_factory=dict)
    # セーブの slot → セーブしたときの opened_by。そのセーブをロードして同じ画面が開き直したら、開いたボタンを引き継ぐ
    # （ロードが始まってから次の本文までのあいだ）
    saved_opened: dict[str, dict[str, str]] = field(default_factory=dict)
    restoring_opened: dict[str, str] = field(default_factory=dict)
    # セーブの slot → セーブしたときの直近の本文（line_ids, lines）。そのセーブをロードして本文が戻ったら、直近の本文も
    # 戻す。寄り道の話（思い出など）で読んだ本文が残ると、戻った先の質問の行が直近の本文から押し出される
    saved_lines: dict[str, tuple[list[str], list[str]]] = field(default_factory=dict)
    # ロードで開き直し、ハーネスが開いた画面として引き継いだが、読みに行くもの（_reading_due）が残っていなかった画面。
    # ハーネスが開いた画面で始まる流れ（思い出を読む）は始めない（閉じるまで）
    # このランで、セーブの画面からセーブ・ロードしたスロット。ゲームが自分でロードするセーブとして覚えない
    screen_slots: set[str] = field(default_factory=set)
    restored_idle: set[str] = field(default_factory=set)
    # 並び（looks の並びのキー）→ 押しても反応しなかったボタンの明るさ。同じような明るさのボタンも押せないとみなす
    locked_look: dict[str, tuple[float, float]] = field(default_factory=dict)
    locked_noted: set[str] = field(default_factory=set)
    # ボタン（label）→ 画面が手前にあったときに測った (位置, 明るさ)。後ろに下がったかを判定するのに使う
    look_base: dict[str, tuple[Rect, tuple[float, float]]] = field(default_factory=dict)
    behind_miss: int = 0  # 後ろに下がったとみなした画面があるあいだに、手前のものを押して続けて反応がなかった回数
    behind_refuted: set[str] = field(default_factory=set)  # 押した結果で、後ろに下がっていないと分かった menu（閉じるまで）
    behind_noted: set[str] = field(default_factory=set)  # 「後ろに下がった」と記録に書いた menu
    # ボタン → 最後に見えていたときに、見た目で押せなさそう（quiet）と見たか。見た目は見えているボタンしか測れないので、
    # 一覧の目標の順番では、画面の外へ出たボタンにこれを使う（閉じた画面のものは忘れる）
    quiet_seen: dict[str, bool] = field(default_factory=dict)
    blind_tries: Counter[str] = field(default_factory=Counter)  # menu → 向きを決めずに探した回数（開き直すと 0 に戻す）
    search_noted: set[str] = field(default_factory=set)  # 「ハーネスの記録」に書いた一覧の扱い（menu ごと）
    # 流れの手順で選ぶ候補の、同じ順位どうしの並べ方（ランの間は変えない。ランごとに変えて、いつも同じものから試さない）
    tie: dict[str, float] = field(default_factory=dict)
    # 進め方の経験（fuzz/experience.py）
    experience: Experience = field(default_factory=Experience)
    presses: deque[Press] = field(default_factory=lambda: deque(maxlen=20))  # 最近押した操作
    opened_press: dict[str, Press] = field(default_factory=dict)  # 寄り道の画面 → それを開いた操作
    # 押したら、ゲームが自分でロードするセーブ（寄り道から本編に戻るためのもの）を作り始めた操作（押したときの状態と
    # label）。寄り道の話（思い出など）に入る操作で、「本編を進める」あいだは後回しにする（_apply_side）。状態と組にするのは、
    # Enter のように、ほかの画面では本文送りにもなる操作を、どこでも後回しにしないため
    side_entries: set[tuple[str, str]] = field(default_factory=set)
    # menu → それを開いた、ボタンでない操作（右クリック・キー）の label。設定・言語の画面の開き方をたどるのにだけ使う
    # （opened_by には入れない。ゲームの流れの by や一覧の寄り道では、ゲームが開いた画面のまま扱う）
    opened_via: dict[str, str] = field(default_factory=dict)
    # (ボタン, 画面) → そのボタンを押して、その画面が開いた回数（後ろでスクリプトが進んでいなかったときだけ数える）
    opens: Counter[tuple[str, str]] = field(default_factory=Counter)
    # セーブするボタン（save_hints.save）のある画面 → その画面を開いた操作の並び（_route）。終了を試す前にセーブしようと
    # するとき、セーブするボタンが見えていなければ、この開き方を先に押す
    save_routes: dict[str, list[str]] = field(default_factory=dict)
    # プレイの目的（random モード）。起動したとき・タイトルに戻ったときに選び直す
    intent: str | None = None
    # 時間をかけても答えられなかった質問から離れて「画面を見て回る」にしている終わりの時刻（time.monotonic）
    rest_until: float | None = None
    plays: int = 0
    stopped_reason: str | None = None
    # OS が入力を受け付けなかった（画面のロック・ゲームを前面にできない）。いま続いているもの (理由, 始まりの時刻)
    blocked_since: tuple[str, float] | None = None
    # 通常のプレイの途中で、ある地点（初めて来た画面・scene）でときどき切り替える区間（purpose.py の Burst）
    burst_plan: Any = None  # Burst。None なら切り替えない
    burst_cfg: dict[str, Any] | None = None  # 区間の [fuzz] の設定
    burst: tuple[str, float, float, int] | None = None  # いまの区間 (地点, 始めた時刻, 終える時刻, 始めたときの操作数)
    burst_saved: tuple[dict[str, Any], str, str | None] | None = None  # 区間の前の (設定, mode, intent)
    burst_seen: set[str] = field(default_factory=set)  # 見たことのある地点
    bursts: list[tuple[str, float, int]] = field(default_factory=list)  # 終えた区間 (地点, 秒数, 操作数)
    burst_pending: str | None = None  # 区間を始める前にセーブしようとしている地点（セーブしたら区間を始める）
    burst_anchor: float | None = None  # 区間を始める前にセーブした time.time()（区間のあとに戻るセーブ）
    burst_loaded: str | None = None  # 区間の間に、セーブの画面からロードしたセーブ
    # 区間の間のロードで戻ったので、区間の前のセーブ（この time.time() にしたもの）へ戻ろうとしている。起動し直しても残す
    return_wall: float | None = None
    return_load_ready: bool = False  # 戻るあいだに、ロードのボタン（save_hints.resume）を押した（セーブの画面がロードの向き）
    # 本文の文脈から、どれを先に試すかを AI に聞く（fuzz/advisor.py）。None なら聞かない
    advisor: ChoiceAdvisor | None = None
    lines: deque[str] = field(default_factory=lambda: deque(maxlen=100))  # 最近の本文
    question: list[str] = field(default_factory=list)  # 流れを始めたときの、質問の前の本文
    read_lines: list[str] = field(default_factory=list)  # 流れの途中で読んだ本文
    line_ids: deque[str] = field(default_factory=lambda: deque(maxlen=100))  # 最近の本文の行（line_id）
    line_texts: dict[str, str] = field(default_factory=dict)  # 最近の本文の行 → 本文（タグを除く）。正解の at_text と比べる
    # 質問ごとの正解（DESIGN.md §9「答えの選び方」）。質問（流れの名前, 始めたときの行）→ プロファイルの answers のうち当たったもの
    ctx_answers: dict[Any, tuple[Answer, ...]] = field(default_factory=dict)
    # 質問 → 補う幅（answer_at_shift）より遠くで本文が at_text に当たった正解の説明。使わなかったが、レポートで分かるようにする
    ctx_far: dict[Any, list[str]] = field(default_factory=dict)
    wrong_left: dict[Any, int] = field(default_factory=dict)  # 質問 → この流れでまだわざと答える外れの数
    # ハーネスが開いた画面で始まる流れ（思い出を読むなど）で、最後まで読んだプロファイルの正解（読みに行くもの）。読み直さない
    answers_read: set[Answer] = field(default_factory=set)
    # (質問, ここまでに選んだものの並び) → その選ぶ手順で見えていた、正解に沿う候補。あとの手順で、正解から外れたものを
    # 選んだかを見る（_off_answer）
    answer_seen: dict[tuple[Any, tuple[str, ...]], set[str]] = field(default_factory=dict)
    off_answer_noted: set[Any] = field(default_factory=set)  # 正解から外れて選び直したことを、ハーネスの記録に書いた質問
    wrong_noted: set[Any] = field(default_factory=set)  # 正解のはずが外れだった組み合わせ（「ハーネスの記録」に書いたもの）
    wrong_given: set[Any] = field(default_factory=set)  # わざと答えた外れ (質問, 選んだものの並び)
    advice_seen: set[Any] = field(default_factory=set)
    # プロファイルの言語（DESIGN.md §9「プロファイルの言語」）。None なら合わせない
    locale: str | None = None
    locale_first: str | None = None  # ランで最初に見たゲームの言語
    locale_off: tuple[str, float] | None = None  # いまプロファイルと違う言語 (言語, 始まりの time.monotonic())
    locale_spans: list[tuple[str, float, float]] = field(default_factory=list)  # 終わったもの (言語, 始まり, 終わり)
    locale_unjudged: int = 0  # 違う言語のあいだに答えて、当たり外れを数えなかった回数
    # ウィンドウを画面に戻そうとした記録を、ハーネスの記録に書いたもの（起動, 幅, 高さ, 収まったか）
    window_fit_noted: set[tuple[int, int, int, bool]] = field(default_factory=set)
    locale_missing: bool = False  # プロファイルの言語が、ゲームの使える言語（settings の locales）になかった
    # 設定を変えに行く（fuzz/settings_tour.py）。既定は変えに行かない（watchdog が [fuzz] の設定で作る）
    tour: SettingsTour = field(default_factory=lambda: SettingsTour(0.0, 0.0, 0.0))
    input_style: InputStyle = field(default_factory=InputStyle)  # 入力の方式（--input・--input-mix。fuzz/keyboard.py）
    # 音量を変えたら、A-03 が比べる区間のあいだほかの設定を変えない（fuzz/settings_tour.py）。既定は待たない
    volume_hold: VolumeHold = field(default_factory=VolumeHold)
    # 画面の文字を読む（fuzz/reading.py）
    read_done: set[str] = field(default_factory=set)  # 画面から文字を読んだボタン（見た目が変わったら読み直す）
    # 画面 → この時刻（monotonic）まではその画面のスロットの文字を読まない（ページを替えた直後は前のページの絵が残る）
    slot_reread_at: dict[str, float] = field(default_factory=dict)
    read_look: dict[str, tuple[float, float]] = field(default_factory=dict)  # 読んだときのボタンの明るさ
    read_off: bool = False  # この OS では読めない
    read_noted: bool = False
    blocked: list[tuple[str, float, float]] = field(default_factory=list)  # 終わったもの (理由, 始まり, 終わり)。時刻は time.time()

    def block(self, reason: str, now: float) -> bool:
        """入力を受け付けなかった。新しく始まったら True。"""
        if self.blocked_since is not None and self.blocked_since[0] == reason:
            return False
        self.unblock(now)
        self.blocked_since = (reason, now)
        return True

    def unblock(self, now: float) -> tuple[str, float] | None:
        """入力を受け付けるようになった。続いていたものがあれば (理由, 秒数)。"""
        if self.blocked_since is None:
            return None
        reason, since = self.blocked_since
        self.blocked.append((reason, since, now))
        self.blocked_since = None
        return reason, now - since

    def blocked_notes(self, now: float) -> list[str]:
        spans = self.blocked + ([(*self.blocked_since, now)] if self.blocked_since else [])
        # 外部を開く操作のあとなど、すぐ戻ったものは載せない
        spans = [x for x in spans if x[2] - x[1] >= float(self.cfg["blocked_note_sec"])]
        if not spans:
            return []
        total = sum(e - s for _r, s, e in spans)
        detail = "、".join(
            f"{time.strftime('%H:%M:%S', time.localtime(s))}〜{time.strftime('%H:%M:%S', time.localtime(e))}（{r}）"
            for r, s, e in spans[-5:]
        )
        return [f"OS がゲームへの入力を受け付けず、計 {_duration(total)} 操作できなかった（{len(spans)} 回: {detail}"
                f"{' ほか' if len(spans) > 5 else ''}）。このあいだはゲームの不具合を探せていない。画面をロック・スリープ"
                "させずに回す（画面を暗くするだけにする）"]

    def looks_notes(self) -> list[str]:
        """見た目では押せるかを見分けられなかった並び（推定できなかったことを、開発者に伝える）。

        明るさ・半透明・文字のどれでも差が出なかったのに、押して反応したものとしなかったものが混じっていた並び。
        ゲームが押せないことを見た目で表していないか、ハーネスの見方では拾えない表し方（アイコン・形など）をしている。"""
        out = []
        for gkey in sorted(self.look_groups):
            if gkey in self.look_split:
                continue
            labels = self.look_groups[gkey]
            res, sil = labels & self.answered, labels & (self.silent - self.answered)
            if res and sil:
                out.append(f"`{gkey}` の並びは、見た目（明るさ・半透明・文字）では押せるかを見分けられなかった（押して反応した"
                           f" {len(res)} 個と反応しなかった {len(sil)} 個が、同じように見えた）。押して確かめて覚えた")
        return out

    def edge_notes(self) -> list[str]:
        """エッジケース（壊れやすいタイミングへの差し込み）の記録。"""
        if not self.edge_sent:
            return []
        by_t: Counter[str] = Counter()
        by_k: Counter[str] = Counter()
        for (t, k), n in self.edge_sent.items():
            by_t[EDGE_TIMINGS.get(t, t)] += n
            by_k[EDGE_OPS.get(k, k)] += n
        line = (f"エッジケース: {sum(self.edge_sent.values())} 回差し込んだ（タイミング: "
                + "、".join(f"{t} {n} 回" for t, n in by_t.most_common()) + "。操作: "
                + "、".join(f"{k} {n} 回" for k, n in by_k.most_common()) + "）")
        seq = self.rollback.best()
        out = [line]
        if seq is not None:
            text = f"巻き戻しの操作は {describe(seq)} を使った（ハーネスの操作のあとに前の行が出たもの）"
            dead = sum(self.rollback_dead.values())
            if dead:
                text += (f"。巻き戻しを差し込んだのに本文が前の行に戻らなかったのは {dead} 回（"
                         + "、".join(f"{EDGE_TIMINGS.get(t, t)} {n} 回" for t, n in self.rollback_dead.most_common())
                         + "。巻き戻せない場面なら正常。戻るはずの場面なら不具合の可能性がある）")
            out.append(text)
        else:
            out.append("巻き戻しの操作をまだ覚えていないので、エッジケースに巻き戻しは使わなかった"
                       "（ハーネスの操作のあとに前の行が出たら、その操作を巻き戻しとして覚える）")
        return out

    def settings_notes(self) -> list[str]:
        """設定を変えに行った記録と、このランで変わった設定・変わらなかった設定。"""
        return self.tour.notes(self.experience.setting_buttons) + self.volume_hold.notes()

    def burst_notes(self) -> list[str]:
        """区間（ガチャプレイ・ボタンの網羅）の記録。"""
        if self.burst_plan is None:
            return []
        if not self.bursts:
            return [f"初めて来た画面・scene {len(self.burst_seen)} か所のどこでも、区間（{self.burst_plan.mode}）を始めなかった"]
        total = sum(sec for _s, sec, _n in self.bursts)
        spots = "、".join(f"{s}（{sec:.0f} 秒・{n} 回）" for s, sec, n in self.bursts[:10])
        more = f" ほか {len(self.bursts) - 10} か所" if len(self.bursts) > 10 else ""
        return [f"通常のプレイの途中で、初めて来た {len(self.burst_seen)} か所のうち {len(self.bursts)} か所で、区間"
                f"（{self.burst_plan.mode}）に切り替えた（計 {total:.0f} 秒）: {spots}{more}"]

    def locale_notes(self, now: float) -> list[str]:
        """ゲームの言語がプロファイルの言語と違ったあいだの記録。"""
        if self.locale is None or self.locale_first is None:
            return []
        out = []
        if self.locale_missing:
            out.append(f"プロファイルの言語（{self.locale}）が、ゲームの使える言語にない。プロファイルの locale を確かめる")
        spans = self.locale_spans + ([(*self.locale_off, now)] if self.locale_off else [])
        if not spans:
            return out
        total = sum(e - s for _l, s, e in spans)
        langs = "、".join(sorted({lang for lang, _s, _e in spans}))
        text = (f"ゲームの言語がプロファイルの言語（{self.locale}）と違ったのは計 {_duration(total)}（{langs}、{len(spans)} 回）。"
                "そのあいだはプロファイルの正解と照らし合わせなかった")
        if self.locale_first != self.locale:
            text += f"。ランを始めたときの言語は {self.locale_first} だった"
        if self.locale_unjudged:
            text += f"。そのあいだに答えた {self.locale_unjudged} 回は、当たり外れを数えなかった"
        if self.locale_off is not None:
            text += ("。ランの終わりまでプロファイルの言語に戻せなかった（その言語に切り替えるボタンを、まだ押して確かめて"
                     "いないか、その画面へ行けなかった）")
        out.append(text)
        return out

    def summary(self) -> str:
        s = self.stats
        return (
            f"操作: 通常 {s['normal']} 回（反応なし {s['no_response']} 回）、イレギュラー {s['irregular']} 回、"
            f"終了を期待する操作 {s['expect_exit']} 回、外部を開く操作 {s['external']} 回、"
            f"押せなかった {s['error']} 回。押したボタン・選択肢 {len(self.labels)} 種類"
        )


def _slot_stem(label: str) -> str:
    """同じ名前のボタンの番号（#N）を除いた名前。"""
    return re.sub(r"#\d+$", "", label)


def _presses(op: Op, labels: set[str]) -> bool:
    """op が labels のボタンを押すか。Enter はフォーカスのあるボタンを押すので、labels が見えている画面では押すものとする。"""
    if not labels:
        return False
    return op.label == "key enter" or (op.target is not None and op.target.label in labels)


def _pressed_key(op: Op) -> str | None:
    """op で押すキー。key・rapid_key の操作と、キーボードで押す本文送り・メニュー・ボタン（via_key。fuzz/keyboard.py）。
    キーを押した直後に出たモーダルを、同じキーで戻すために覚える（_track_toggle）。"""
    if op.kind in ("key", "rapid_key") and op.arg is not None:
        return str(op.arg)
    if op.via_key is not None and op.via_key != NAV:
        return op.via_key
    return None


async def in_daemon_thread(fn: Callable[..., Any], *args: Any) -> Any:
    """fn をデーモンのスレッドで呼んで待つ。

    asyncio.to_thread のスレッドは、プロセスの終了のときに Python が終わるのを待つ。戻らない呼び出しがあると、
    ランが終わってもプロセスが終わらない（画面の文字の読み取りが戻らず、終了で止まり続けた）。
    デーモンのスレッドは終了のときに待たれない。待つのをやめた（asyncio.wait_for で打ち切った）あとに戻っても、結果は捨てる。
    """
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[Any] = loop.create_future()

    def deliver(setter: Callable[[Any], None], value: Any) -> None:
        def put() -> None:
            if not fut.done():
                setter(value)
        try:
            loop.call_soon_threadsafe(put)
        except RuntimeError:
            pass  # イベントループがもう閉じている

    def work() -> None:
        try:
            res = fn(*args)
        except BaseException as e:  # noqa: BLE001  呼び出し元へそのまま渡す
            deliver(fut.set_exception, e)
        else:
            deliver(fut.set_result, res)

    threading.Thread(target=work, name=f"yomawari-{getattr(fn, '__name__', 'call')}", daemon=True).start()
    return await fut


class FuzzSession:
    """1回の起動ぶんの操作。"""

    def __init__(
        self,
        run: FuzzRun,
        state: GameState,
        pointer: Pointer,
        publish: Callable[[Event], None],
        launch: int,
        on_expect_exit: Callable[[bool], None],
        first: bool | None = None,
    ) -> None:
        self.run = run
        self.state = state
        self.pointer = pointer
        self.publish = publish
        self.launch = launch
        # ランの最初の起動とみなすか（既定は起動 #0）。セーブの場所が違って起動し直したときは、ゲームがまだ何も進めて
        # いないので、最初の起動と同じく扱う（起動し直したとみなして続きから遊ぼうとし、
        # セーブがなく 180 秒むだにした）
        self.first = launch == 0 if first is None else first
        self.on_expect_exit = on_expect_exit
        self._lock = asyncio.Lock()
        self._verify_next = False
        self._verify_tried: list[str] = []  # いまの応答確認で、押しても反応がなかった操作
        self._verify_retry: str | None = None  # ほかに確かめる操作がないので、もう一度押して確かめる操作
        # スキップしても本文が 1 行も届かなかったときの GameState.lines_total（次の行が届くまで、スキップせずに本文送りで押す）
        self._skip_stuck: int | None = None
        # 見た目を測ったときの画面の写し（いちばん新しいもの）。押す前の見た目を、検出の証拠に残すため（V-07）
        self.look_shot: Any = None
        self._irregular_t = -1.0
        self._sig: Any = None
        self._sig_t = 0.0
        self._modal_since: float | None = None
        # モーダルが開いて本文送りが止められてからの時刻と、そのあいだに本文送りで確かめたか（S-02。_mute_check）
        self._mute_since: float | None = None
        self._mute_checked = False
        self._mute_epoch = 0  # 確かめたときの GameState.mute_epoch
        # 最後に、セーブ済みのスロットが並んだ画面か、続きから遊ぶボタンを押した時刻と、直前の操作がそうだったか
        # （そのあとのロードは人が選んだもの）
        self._save_screen_at: float | None = None
        self._save_screen_last = False
        # キーで出し入れする画面（UI を隠すキーなど）。ボタンのないモーダルが、出る直前に押したキーでしか閉じないことがある
        self._key_ops: deque[tuple[float, str]] = deque(maxlen=5)  # 最近押したキー (押し終えた時刻, キー)
        self._modal_open: set[str] = set()  # 開いているモーダル（menu・menu_close から）
        self._open_menus: set[str] = set()  # 開いている画面（menu・menu_close から）
        self._opener: tuple[float, str] | None = None  # 最後に押した、画面を開くことのある右クリック・キー (時刻, label)
        self._command_frame: Any = None  # 最後にゲームがコマンドを実行したフレーム（_track_opened_via）
        self._command_t: float | None = None  # 最後にゲームがコマンドを実行した時刻（_script_behind）
        self._toggle_keys: dict[str, str] = {}  # モーダル → それが出る直前（toggle_key_sec 以内）に押したキー
        self._toggle_tried: set[str] = set()  # 抜けられないときに、出る直前に押したキーをもう一度押したモーダル
        self._modal_opened_at: dict[str, float] = {}  # 開いているモーダル → 開いた時刻（_toggle_op）
        self._trigger: asyncio.Task[None] | None = None
        self._exiting = False
        self._pressed: str | None = None  # この起動で最後に押したボタン（次のボタンを押せたら、押しても終わらなかったもの）
        self._looked: Any = None  # 見た目を比べたときの signature
        self._dim: set[str] = set()
        # 暗いもののうち、押せないときの一般的な見せ方（半透明・灰色）か伏せ字で押せないと見たもの（V-07 の対象）。
        # 明るさの差だけでは入れない（絵柄・サムネイルが暗いだけのことがあり、暗い＝押せないかはデザイン次第のため）
        self._disabled: set[str] = set()
        self._values: dict[str, Values] = {}  # 最後に撮った画像での、並びごとのボタンの明るさ
        self._blind: dict[str, list[str]] = {}  # 向きを決めずに探す操作の label → その menu
        self._list_row: dict[str, str] = {}  # 一覧の目標へ向かう操作の label → その一覧（Row.key）
        self._rows: dict[str, Row] = {}  # いまの一覧（Row.key → Row）
        self._flow_press: tuple[str, ...] = ()  # いまの手順で、選ぶ代わりに押すのが正解のボタン（プロファイルの answers の press）
        # 目標へ向かって動かした操作の結果を、次に画面が落ち着いたときに確かめる: (一覧, 目標, 操作の label, 動かす前の距離)
        self._moving: tuple[str, str, str, float] | None = None
        self._odds: tuple[str, dict[str, Any]] | None = None  # Decider が最後に選んだ操作の label と確率
        # 操作を決めたときの state.ui_seq と、入力を送る直前に押せるものが変わっていて、続けて送らなかった回数
        self._decided_ui: int | None = None
        self._stale_skips = 0
        self._title_returns = state.title_returns
        self._title_menu: str | None = None  # 役割の確定を見直したときのタイトル画面（_observe）
        # 進めない区間で押した、イレギュラー操作でだけ押すボタン（_stuck_escape）。区間は最後に進んだ時刻で見分ける
        self._escape_since: float | None = None
        self._escape_pressed: set[str] = set()
        self._resolution_changes = state.resolution_changes
        # 選んだ選択肢（選択肢の本文の並び → 押した操作と、そのときまでに来た scene の数）。選んだあと scene が変わって、
        # ロードせずに同じ選択肢へ戻ってきたら、その選択肢は回り道（バッドエンドなど）として巻き戻しに数える（_choice_back）
        self._choice_picks: dict[str, tuple[Press, int]] = {}
        # 新しいところに届いてから、同じ本文の行に着いた回数（輪に入ったかを見る。_loop_check）
        self._loop_hits: Counter[str] = Counter()
        self._loop_explore = False  # 輪に入ったので「画面を見て回る」にした（新しいところに届いたら戻す）
        self._scenes = 0
        self._play_start = 0  # このプレイを始めたときに届いていた本文・scene・選択肢の数
        # 再起動の前に抜け出す操作を試している間: {"rule", "left", "since", "ops", "on_fail"}
        self._recovery: dict[str, Any] | None = None
        self._choose_intent("起動した")
        self._start_resume()
        if not self.first:
            self._forget_progress("起動し直した")
            run.decider.forget_last()

    # --- イベント（バスから同期で呼ばれる） ---

    @property
    def cfg(self) -> dict[str, Any]:
        """いまの [fuzz] の設定（区間（burst）の間は、区間の設定）。"""
        return self.run.cfg

    def _on_save_screen(self, op: Op) -> bool:
        """op が、続きから遊ぶボタンか、セーブ済みのスロットが並んだ画面の上の操作か。"""
        hints = self.run.save_hints
        if op.target is not None and hints.resume(op.target):
            return True
        name = op.target.menu if op.target is not None else None
        menu = self.state.menus.get(name) if name is not None else self.state.top_modal()
        # 文字を読む前でも、セーブ済みと読めたことのあるスロットの並びがあれば、セーブの画面（開いたばかりのセーブの画面で
        # Enter を連打してロードし、ゲームが自分でロードしたセーブとして覚えた）
        return menu is not None and any(hints.saved(b) or _slot_stem(b.label) in self.run.slot_stems
                                        for b in menu.buttons)

    def _from_save_screen(self) -> bool:
        """いま始まったロードは、セーブ済みのスロットが並んだ画面の上や続きから遊ぶボタンの操作から始まったか
        （直前の操作か、progress_window_sec のうちの操作）。"""
        at, window = self._save_screen_at, float(self.cfg["progress_window_sec"])
        return self._save_screen_last or (at is not None and time.monotonic() - at <= window)

    def _note_internal_save(self, slot: Any) -> None:
        """ロードが始まった。直前の操作も、progress_window_sec のうちの操作も、セーブ済みのスロットが並んだ画面の上や続きから
        遊ぶボタンでなければ、ゲームが自分でロードしたセーブ（セーブの画面のスロットに残らない）として覚える（ランをまたいで
        経験に残す）。スロットを押してからロードが始まるまで、暗転などで数秒かかることがあるので、直前の操作も見る。"""
        if not slot or self._from_save_screen() or str(slot) in self.run.screen_slots:
            return
        exp = self.run.experience
        if str(slot) not in exp.internal_saves:
            exp.internal_saves.add(str(slot))
            self.run.notes.append(f"セーブ `{slot}` は、セーブの画面で選ばずにゲームがロードしたので、セーブの画面に残らない"
                                  f"セーブとして覚えた。終了を試す前のセーブに数えない（起動 #{self.launch}）")

    def _note_screen_slot(self, slot: str, kind: str) -> None:
        """セーブの画面からセーブ・ロードしたスロットは、セーブの画面に残るセーブ。前にゲームが自分でロードするセーブとして
        覚えていたら、覚え直す（区間の間に、開いたばかりのセーブの画面で Enter を連打してロードし、セーブ済みのスロットを
        まだ読んでいなかったので、ゲームが自分でロードしたセーブとして覚えた。区間のあとに戻らず、63 分進めなかった。
        覚えたセーブはランをまたいで残り、そのスロットへのセーブを終了を試す前のセーブにも数えなくなった）。"""
        run = self.run
        run.screen_slots.add(slot)
        if slot in run.experience.internal_saves:
            run.experience.internal_saves.discard(slot)
            what = "セーブ" if kind == "save" else "ロード"
            run.notes.append(f"セーブ `{slot}` は、セーブの画面から{what}したので、ゲームが自分でロードするセーブとして"
                             f"覚えていたのを取り消した（起動 #{self.launch}）")

    def _note_side_entry(self, slot: str) -> None:
        """ゲームが自分でロードするセーブ（寄り道から本編に戻るためのもの）を作り始めた。progress_window_sec のうちに押した
        最後の操作を、寄り道の話（思い出など）に入る操作として覚える。セーブの画面の上の操作は除く（自分でセーブした）。"""
        run = self.run
        if self._from_save_screen():
            return
        now, window = time.monotonic(), float(self.cfg["progress_window_sec"])
        press = next((p for p in reversed(run.presses) if now - p.t <= window), None)
        if press is None or (press.key, press.label) in run.side_entries:
            return
        run.side_entries.add((press.key, press.label))
        run.notes.append(f"`{press.label.removeprefix('click ')}` を押したら、ゲームが本編に戻るためのセーブ `{slot}` を作って"
                         f"ほかの話に入ったので、寄り道の話に入るボタンとして覚えた。「本編を進める」あいだは後回しにする"
                         f"（起動 #{self.launch}）")

    def recent_press(self, now: float | None = None) -> str | None:
        """role_window_sec のうちに押したボタンの "<menu>/<name>"。なければ None。"""
        lp = self.run.last_press
        now = time.monotonic() if now is None else now
        if lp is None or now - lp[1] > float(self.cfg["role_window_sec"]):
            return None
        return lp[0]

    # --- ある地点でときどき切り替える区間（ガチャプレイ・ボタンの網羅） ---

    def _spot(self, ev: Event) -> None:
        """初めて来た画面（ボタンのある menu）・scene なら、確率 prob で区間を始める（同じ地点では1回だけ）。"""
        run = self.run
        plan = run.burst_plan
        if plan is None or run.burst is not None or run.burst_cfg is None:
            return
        if ev.kind == "menu" and ev.data.get("buttons"):
            spot = f"画面 `{ev.data.get('name')}`"
        elif ev.kind == "scene" and ev.data.get("name"):
            spot = f"scene `{ev.data.get('name')}`"
        else:
            return
        if spot in run.burst_seen:
            return
        run.burst_seen.add(spot)
        now = time.monotonic()
        used = sum(sec for _s, sec, _n in run.bursts)
        if used + plan.sec > plan.share * max(now - run.started + plan.sec, plan.sec):
            return  # ランのうち区間に使ってよい割合を超える。先へ進めるのを優先する
        if run.rng.random() >= plan.prob:
            return
        if run.burst_pending is not None or run.return_wall is not None:
            return  # 前の区間の前のセーブ・区間のあとの戻りが終わっていない
        if float(self.cfg["burst_save_first_sec"]) > 0 and run.save_hints.save_text + run.save_hints.save_name:
            # 先にいまのところでセーブし、セーブしたら区間を始める（_on_burst_saved）。区間の間に古いセーブをロードして
            # 話が戻ったら、区間のあとにこのセーブへ戻る（区間のダブルクリックの 2 回目が、開いたセーブの画面の古い
            # スロットに当たってロードし、4 章前に戻ってランの終わりまで取り戻せなかった）
            run.burst_pending = spot
            run.save_first_until, run.save_first_checked = now + float(self.cfg["burst_save_first_sec"]), now
            return
        self._begin_burst(spot, now)

    def _begin_burst(self, spot: str, now: float) -> None:
        run = self.run
        plan = run.burst_plan
        assert plan is not None
        run.burst_loaded = None
        run.burst_saved = (run.cfg, run.mode, run.intent)
        run.cfg, run.mode = run.burst_cfg, plan.mode
        if plan.intent is not None:
            run.intent = plan.intent
        ops = run.stats["normal"] + run.stats["irregular"]
        run.burst = (spot, now, now + plan.sec, ops)
        self.publish(Event("harness", "burst", {"phase": "start", "spot": spot, "sec": plan.sec, "mode": plan.mode},
                           self.launch))

    def _end_burst(self, why: str, ended: bool = False) -> None:
        run = self.run
        if run.burst is None or run.burst_saved is None:
            return
        spot, started, _until, ops0 = run.burst
        sec = time.monotonic() - started
        ops = run.stats["normal"] + run.stats["irregular"] - ops0
        run.cfg, run.mode, intent = run.burst_saved
        if run.burst_plan is not None and run.burst_plan.intent is not None:
            run.intent = intent
        run.burst, run.burst_saved = None, None
        run.bursts.append((spot, sec, ops))
        self.publish(Event("harness", "burst", {"phase": "end", "spot": spot, "sec": round(sec, 1), "ops": ops,
                                                "why": why}, self.launch))
        loaded, anchor = run.burst_loaded, run.burst_anchor
        run.burst_loaded, run.burst_anchor = None, None
        if loaded is None or anchor is None:
            return
        # 区間の間にセーブの画面からロードした。話が前に戻っているかもしれないので、区間の前のセーブへ戻る。起動が終わったなら、
        # 次の起動で続きから遊ぶときに、そのセーブより新しいスロットを選ばない（_apply_resume）
        run.return_wall = anchor
        at = time.strftime("%H:%M:%S", time.localtime(anchor))
        run.notes.append(f"区間（{spot}）の間にセーブ（{loaded}）をロードしたので、区間の前にセーブしたところ（{at}）へ"
                         f"戻ろうとした（起動 #{self.launch}）")
        if ended:
            return
        self._start_return()

    def _start_return(self) -> None:
        """区間の前にセーブしたところ（return_wall）へ、セーブの画面からロードして戻る。続きから遊ぶときと同じく、スロットの
        文字の日時でセーブを探す（_apply_resume）。return_wall より新しいスロットは、区間の間・あとにできたものなので選ばない。"""
        run = self.run
        if float(self.cfg["resume_sec"]) <= 0:
            run.return_wall = None
            return
        run.resume_until = time.monotonic() + float(self.cfg["resume_sec"])
        run.resume_pages = 0
        run.resume_texts = {}
        run.resume_best, run.resume_settled = None, None
        run.return_load_ready = False

    def _on_burst_saved(self, slot: Any) -> None:
        """区間を始める前のセーブができた。区間を始める。"""
        run = self.run
        spot = run.burst_pending
        assert spot is not None
        run.burst_pending = None
        run.burst_anchor = run.saved_wall
        run.notes.append(f"区間（{spot}）を始める前にセーブした（{slot}、起動 #{self.launch}）")
        self._begin_burst(spot, time.monotonic())

    def _burst_save_timeout(self, now: float) -> None:
        """区間を始める前に burst_save_first_sec のあいだセーブできなければ、その区間は始めない（戻るところがないまま
        古いセーブをロードすると、取り戻せない）。"""
        run = self.run
        if run.burst_pending is None or run.save_first_until is None or now < run.save_first_until:
            return
        run.notes.append(f"区間（{run.burst_pending}）を始める前に {float(self.cfg['burst_save_first_sec']):g} 秒セーブしようと"
                         f"したが、セーブできなかったので、区間を始めなかった（起動 #{self.launch}）")
        run.burst_pending = None
        run.save_first_until = None

    def _remember_line(self, d: dict[str, Any]) -> None:
        """本文を覚える（AI に文脈として渡す。行はプロファイルの正解の質問と照らす）。"""
        text = " ".join(re.sub(r"<[^>]*>", "", str(d.get("text") or "")).split())  # <br> などのタグは詰める
        if d.get("line_id") is not None:
            line_id = str(d["line_id"])
            self.run.line_ids.append(line_id)
            texts = self.run.line_texts
            texts.pop(line_id, None)
            texts[line_id] = text
            while len(texts) > 200:
                del texts[next(iter(texts))]
            self._note_moved_at(line_id, text)
        if not text:
            return
        speaker = d.get("speaker")
        line = f"{speaker}「{text}」" if speaker else text
        self.run.lines.append(line)
        if self.run.flow.active is not None and len(self.run.read_lines) < 200:
            self.run.read_lines.append(line)

    def _note_moved_at(self, line_id: str, text: str) -> None:
        """プロファイルの正解の at に当たらない行で、本文が近くの at の at_text に当たれば、その at を流れの追跡に覚えさせる
        （at の行番号がずれていても、答えたあとに着いた質問が同じ質問か別の質問かを at で見分けるため）。"""
        tracker, shift = self.run.flow, int(self.cfg["answer_at_shift"])
        for flow in tracker.flows:
            if any(fnmatchcase(line_id, p) for a in flow.answers for p in a.at):
                return
        for flow in tracker.flows:
            moved = _moved_answers(flow.answers, line_id, text, shift)
            if moved:
                tracker.at_of[line_id] = moved[0][1]
                return

    def _observe(self, ev: Event) -> None:
        """タイトル画面の再表示と解像度の変化を、直前に押したボタンの役割として確定する。"""
        if ev.launch != self.launch:
            return
        if self.state.title_menu is not None and self.state.title_menu != self._title_menu:
            self._title_menu = self.state.title_menu
            self.run.guard.book.drop_other_titles(self._title_menu)
        if self.state.title_returns != self._title_returns:
            self._title_returns = self.state.title_returns
            key = self.recent_press()
            if key is not None:
                self.run.guard.book.confirm(key, "to_title", title_return_evidence(str(self.state.title_menu)))
            self._credit("rewind")
            self.run.flow.title_returned()
            self.run.wrong_left.clear()  # 次にまた同じ質問に着いたら、わざと外れを答えるかを決め直す
            self._forget_ledger("タイトルに戻った")
            self._end_play()
            self._choose_intent("タイトルに戻った")
            self._resume_after_title()
        if self.state.resolution_changes != self._resolution_changes:
            self._resolution_changes = self.state.resolution_changes
            key = self.recent_press()
            if key is not None:
                self.run.guard.book.confirm(key, "system_setting", f"解像度・画面モードが {self.state.resolution} に変わった")

    def _progress(self, ev: Event) -> None:
        """まだ見ていない本文・scene・選択肢に届いたら進行、ロードが始まったら巻き戻しとして、直前の操作に数える。"""
        if ev.launch != self.launch:
            return
        d = ev.data
        place = None
        if ev.kind == "line" and d.get("line_id") is not None:
            place = f"line:{d.get('line_id')}"
        elif ev.kind == "scene" and d.get("name"):
            place = f"scene:{d.get('name')}"
        elif ev.kind == "choices" and d.get("items"):
            # 選択肢の id は表示のたびに変わるので、本文で表す
            place = "choices:" + "|".join(str(c.get("text")) for c in d["items"] if isinstance(c, dict))
            self._choice_back(place)
        if ev.kind == "scene":
            self._scenes += 1
        elif ev.kind == "load" and d.get("phase") == "start":
            self._choice_picks.clear()  # ロードで選択肢の前に戻ったのは、選んだ選択肢のせいではない
        if self.run.resume_until is not None:
            if ev.kind == "load" and d.get("phase") == "start":
                label = self.recent_press()
                if label is not None and label in self.run.resume_texts:
                    self.run.resume_load = (label, self.run.resume_texts[label])
                self._end_resume(f"セーブ（{d.get('slot')}）をロードした")
            elif ev.kind == "line" and self.run.return_wall is None:
                # 区間のあとに戻るときは、ゲームの中から戻るので、本文が出ていても続ける
                self._end_resume("本文が始まった（ロードせずに始めた）")
        if ev.kind == "line":
            # ロードしたセーブから本文が出た。このセーブからは進める
            self.run.resume_load = None
        if ev.kind == "load" and d.get("phase") == "start":
            self._note_internal_save(d.get("slot"))
            if self.run.burst is not None and self._from_save_screen():
                self.run.burst_loaded = str(d.get("slot"))
        if (ev.kind == "load" and d.get("phase") == "start"
                and (self._from_save_screen()
                     or (self.run.flow.active is None and str(d.get("slot")) not in self.run.experience.internal_saves))):
            # 流れの外でセーブをロードした（続きから遊ぶ・ロードの行き来）。流れの中のロード（思い出から本編に戻る）と、
            # ゲームが自分でロードしたセーブ（流れの外で読んだ思い出から本編に戻る）は除く。ゲームが自分でロードしても、
            # 開示の状態は変わらない。忘れると、流れの外で読んだ思い出を、戻るたびに読み直した（同じ思い出を 5 回読んだ）。
            # ゲームが自分でロードしたと覚えたセーブでも、セーブの画面で選んでロードしたなら忘れる。流れの中でも同じ
            # （思い出を読んでいる途中に、読む前のセーブをセーブの画面からロードしたのに、読んだと覚えたままにしたので、
            # 言葉のない思い出で「言葉を選ぶ」と空の言葉の一覧を閉じるのを 38 分繰り返した）
            self._forget_progress(f"セーブ（{d.get('slot')}）をロードした")
        if ev.kind == "load" and d.get("phase") == "start" and self.run.flow.active is None:
            # 答えたあとにロードしたなら、また同じ質問に着いても、ゲームが外れと判定したのではない
            self.run.flow.rewound(f"セーブ（{d.get('slot')}）をロードした")
        if ev.kind in ("save", "load") and d.get("phase") == "start" and d.get("slot") and self._from_save_screen():
            self._note_screen_slot(str(d.get("slot")), ev.kind)
        if ev.kind == "save" and d.get("phase") == "start" and str(d.get("slot")) in self.run.experience.internal_saves:
            self._note_side_entry(str(d.get("slot")))
        if (ev.kind == "save" and d.get("phase") == "start" and self.run.flow.active is None
                and self.run.resume_until is None and str(d.get("slot")) not in self.run.experience.internal_saves):
            # ゲームが自分でロードするセーブ（寄り道から本編に戻るためのものなど）は、セーブの画面のスロットに残らないので、
            # 続きから遊ぶときに探せない。終了を試す前のセーブに数えない（そのセーブを数えて終了を試し、
            # 起動し直したら自分のセーブが見つからず、10 分前のオートセーブに戻った）
            self.run.saved_t = time.monotonic()
            self.run.saved_wall = time.time()
            self.run.exit_unsaved = False
            if self.run.save_first_until is not None and self.run.burst_pending is not None:
                # 区間の前のセーブは、ゲームのオートセーブでは足りない。オートセーブのスロットは、区間の間・あとにゲームが
                # 自動でセーブするたびに書き換わるので、区間の間に古いセーブをロードすると、話の戻ったところのセーブに
                # なり、戻る先が残らない（区間の始まりとオートセーブが重なり、区間の間のロードで 1 章前に戻ったあと、
                # 書き換わったオートセーブへ「戻り」、元のところへ届くまで 2 時間かかった）
                if d.get("type") != "Auto":
                    self.run.save_first_until = None
                    self._on_burst_saved(d.get("slot"))
            elif self.run.save_first_until is not None:
                self.run.save_first_until = None
                self.run.notes.append(f"終了ボタンを試す前にセーブした（{d.get('slot')}、起動 #{self.launch}）")
        new = place is not None and self.run.experience.reach(place)
        if new:
            self._credit("progress")
        elif ev.kind == "load" and d.get("phase") == "start":
            self._credit("rewind")
        if place is not None:
            self._loop_check(place, new, ev.kind == "line")

    def _loop_check(self, place: str, new: bool, line: bool) -> None:
        """新しい本文・scene・選択肢に届かないまま、同じ本文の行に loop_repeat 回着いたら、輪に入ったとみなす。
        「本編を進める」のプレイなら「画面を見て回る」にして、寄り道（メニュー・一覧など）で輪を抜ける手を探す。

        条件を満たすまで自動でバッドエンドに戻すゲームでは、バッドエンドの終わりのボタンで条件の手前に戻り、読み進めると
        また同じバッドエンドに入る。選択肢も質問もないので、選択肢の回り道（_choice_back）や質問の時間切れでは抜けられず、
        寄り道を減らす「本編を進める」のままだと、条件を満たしに行く操作（回想を読むなど）をほとんど選ばない
        （同じバッドエンドを 300 回あまり、112 分くり返した）。新しいところに届いたら「本編を進める」に戻す。
        流れ（質問に答えるなど）のあいだは数えず、流れが始まったら数え直す（_note_flow）。"""
        run = self.run
        if new:
            self._loop_hits.clear()
            if self._loop_explore:
                self._loop_explore = False
                if run.intent == "explore" and run.burst is None and float(self.cfg["intent_progress"]) > 0:
                    self._set_intent("progress", "輪を抜けて新しいところに届いた")
            return
        limit = int(self.cfg["loop_repeat"])
        if not line or limit <= 0 or run.flow.active is not None:
            return
        self._loop_hits[place] += 1
        if self._loop_hits[place] < limit or run.intent != "progress" or run.burst is not None:
            return
        self._loop_hits.clear()
        self._loop_explore = True
        where = place.split(":", 1)[1]
        run.notes.append(f"新しいところに届かないまま、同じ本文の行 `{where}` に {limit} 回着いたので、輪に入ったとみなし、"
                         f"プレイの目的を「画面を見て回る」にした（起動 #{self.launch}。新しいところに届いたら「本編を進める」に戻す）")
        self._set_intent("explore", f"同じ本文の行 `{where}` に {limit} 回着いた（輪に入った）", loop=True)

    def _choice_back(self, place: str) -> None:
        """選んだ選択肢のあと、scene が変わってからロードせずに同じ選択肢へ戻ってきた: その選択肢は回り道。

        バッドエンドの本文も、まだ見ていない本文なので進行に数える。そのままだと、次から回り道の選択肢を優先してしまう
        （バッドエンドに入る選択肢が、ほかの選択肢より進行の割合が高くなっていた。バッドエンドの
        終わりのボタンで選択肢の前に戻れるゲームでは、ロードせずに同じ選択肢へ戻ってくる）。進行の数を取り消し、巻き戻しに
        数える。同じ scene の中で戻ってきたもの（巻き戻しの操作など）は数えない。"""
        pick = self._choice_picks.pop(place, None)
        if pick is None or pick[1] == self._scenes:
            return
        press = pick[0]
        self.run.experience.detour(press)
        note = (f"選択肢 `{press.label.removeprefix('click ')}` を選んだあと、ほかの場面を通って同じ選択肢に戻ってきたので、"
                f"回り道として後回しにする（起動 #{self.launch}）")
        if not any(note.split("（起動")[0] in n for n in self.run.notes):
            self.run.notes.append(note)

    def _credit(self, kind: str) -> None:
        """progress_window_sec のうちに押した最後の操作と、いま開いている寄り道の画面を開いた操作に数える。"""
        run = self.run
        now = time.monotonic()
        window = float(self.cfg["progress_window_sec"])
        presses = [p for p in run.presses if now - p.t <= window][-1:]
        presses += [p for name, p in run.opened_press.items() if name in self.state.menus and p not in presses]
        run.experience.credit(presses, kind)

    def _keep_opener(self, ev: Event) -> None:
        """ハーネスが開いた画面のままセーブし、ゲームがそのセーブをロードして同じ画面を開き直したら、ハーネスが開いた
        画面として引き継ぐ（ハーネスが開いた一覧から思い出を読み、ゲームが一覧に戻したら、ゲームが開いた一覧として
        質問の流れを始め、輪を抜けるのに読む思い出の代わりに関係のない思い出を 20 分読んだ）。

        読みに行くもの（_reading_due）が残っているあいだは、ハーネスが開いた画面で始まる流れ（思い出を読む）を続けて
        始められる。残っていなければ、その流れは始めない（restored_idle）。"""
        run, d = self.run, ev.data
        if ev.kind == "save" and d.get("phase") == "start" and d.get("slot"):
            run.saved_opened[str(d["slot"])] = dict(run.opened_by)
            run.saved_lines.pop(str(d["slot"]), None)  # 新しいほうを後ろに置く（古いものから消す）
            run.saved_lines[str(d["slot"])] = (list(run.line_ids), list(run.lines))
            while len(run.saved_lines) > int(self.cfg["saved_lines_slots"]):
                del run.saved_lines[next(iter(run.saved_lines))]
        elif ev.kind == "load" and d.get("phase") == "start":
            run.restoring_opened = dict(run.saved_opened.get(str(d.get("slot")), {}))
        elif ev.kind == "line":
            run.restoring_opened = {}
        elif ev.kind == "menu" and (name := str(d.get("name"))) in run.restoring_opened:
            opener = run.restoring_opened.pop(name)
            due = self._reading_due()
            if name not in run.opened_by and not (due is not None and due[0].start.screen == name):
                # 読みに行くもの（プロファイルの正解）が残っていなければ、「思い出を読む」は始めない。始めると、思い出から
                # 戻るたびに「思い出を読む」が始まり、読んだことのある思い出を続けて読んだ（20 分〜30 分、新しいところへ
                # 進まなかった）。ゲームが開いた画面としても扱わない。質問が出ていないのに質問の流れを始め、答える
                # ボタンのない言葉の画面で流れが途切れたあと、一覧から読んだことのある思い出を続けて読んだ（21 分）
                run.restored_idle.add(name)
            run.opened_by.setdefault(name, opener)

    def on_event(self, ev: Event) -> None:
        if ev.source == "harness" and ev.kind == "finish_reached":
            # はじめから遊び直すまで、続きから遊ばない（_resume_after_title、_start_resume）
            self.run.finished, self.run.finish_title = True, False
        if ev.source == "game":
            if ev.launch == self.launch:
                self._note_started_over(ev)
                self._keep_opener(ev)
            self._observe(ev)
            self._progress(ev)
            if ev.launch == self.launch:
                self._watch_rollback(ev)
            if ev.launch == self.launch:
                self._spot(ev)
            if ev.kind == "load" and ev.launch == self.launch and self.state.line_restored:
                # ロードでセーブしたときの本文に戻った。直近の本文もセーブしたときに戻す。長い思い出を読んでバッドエンドに
                # 戻ったとき、直近の本文が思い出の本文で埋まって質問の行が見えず、読みに行くものは残っていないとした。
                # 読む必要のある思い出が残っているのに、読んだことのある思い出を読み直して 21 分進めなかった
                saved = self.run.saved_lines.get(str(ev.data.get("slot")))
                if saved is not None:
                    self.run.line_ids.clear()
                    self.run.line_ids.extend(saved[0])
                    self.run.lines.clear()
                    self.run.lines.extend(saved[1])
                # 質問の画面に戻ったなら、その質問の行を直近の本文に入れて、プロファイルの正解と照らし合わせられるように
                # する（本文の行として数えはしない）。セーブしたときの最後の行と同じなら、重ねて入れない
                line = self.state.line or {}
                if not (self.run.line_ids and str(line.get("line_id")) == self.run.line_ids[-1]):
                    self._remember_line(line)
            if ev.kind == "line" and ev.launch == self.launch:
                self._remember_line(ev.data)
                line_id = ev.data.get("line_id")
                self.run.flow.line_seen(str(line_id) if line_id is not None else None)
            elif ev.kind == "scene" and ev.launch == self.launch:
                self.run.flow.scene_changed(str(ev.data.get("name") or "") or None)
        if ev.source != "game" or ev.launch != self.launch:
            return
        self._track_toggle(ev)
        self._track_opened_via(ev)
        timing = edge_timing(ev.kind, ev.data)
        if timing is not None:
            self._maybe_edge(timing)

    def _track_opened_via(self, ev: Event) -> None:
        """右クリック・キーを押した直後（toggle_key_sec のうち）に新しく開いた画面に、その操作を開き方として覚える
        （run.opened_via）。押したあとの応答の判定（_normal）でも覚えるが、ほかの変化で応答ありとした時点では画面がまだ
        出ていないことがある。思い出の一覧を開く道順から最初の右クリックが抜け、バッドエンドの輪で一覧を
        読みに行く操作を優先できず、同じバッドエンドを 15 分くり返した。"""
        name = str(ev.data.get("name"))
        if ev.kind == "command":
            self._command_frame = ev.data.get("f")
            self._command_t = time.monotonic()
            return
        if ev.kind == "menu_close":
            self._open_menus.discard(name)
            return
        if ev.kind != "menu" or name in self._open_menus:
            return
        self._open_menus.add(name)
        if self._command_frame is not None and ev.data.get("f") == self._command_frame:
            # 同じフレームでコマンドを実行していた: スクリプトが開いた画面。直前のキーで開いたとしない（Esc で右クリックの
            # メニューを閉じた 1.4 秒後に、スクリプトが質問の一覧を開いた。Esc で開いた画面とみなして、ゲームが開いた画面と
            # 分けず、前にハーネスが開いた一覧で反応した Esc で応答を確かめて S-01 にした）
            return
        if (self._opener is not None and name not in self.run.opened_by and name not in self.run.opened_via
                and ev.data.get("buttons") and time.monotonic() - self._opener[0] <= float(self.cfg["toggle_key_sec"])):
            self.run.opened_via[name] = self._opener[1]

    def _track_toggle(self, ev: Event) -> None:
        """キーを押した直後に出たモーダルに、そのキーを覚える。ボタンがないまま抜けられなければ、同じキーをもう一度押す
        （人も、キーを押して画面が変わったら、同じキーで戻そうとする。スペースで UI を隠す機能が、
        スペースの連打のあと隠れたままになり、Esc・右クリック・本文送りでは戻らなかった）。"""
        name = str(ev.data.get("name"))
        if ev.kind == "menu_close":
            self._modal_open.discard(name)
            self._modal_opened_at.pop(name, None)
            self._toggle_keys.pop(name, None)
            self._toggle_tried.discard(name)
        elif ev.kind == "menu" and not ev.data.get("modal"):
            self._modal_open.discard(name)
            self._modal_opened_at.pop(name, None)
        elif ev.kind == "menu" and name not in self._modal_open:
            self._modal_open.add(name)
            now = time.monotonic()
            self._modal_opened_at[name] = now
            keys = [k for t, k in self._key_ops if now - t <= float(self.cfg["toggle_key_sec"])]
            if keys:
                self._toggle_keys[name] = keys[-1]
                self._toggle_tried.discard(name)

    def _toggle_op(self, by: str) -> Op | None:
        """いちばん上のボタンのないモーダルが、出る直前に押したキーで出ていれば、そのキーを押す操作。

        出る直前に押したキーがなければ、開いたあとに押したキー（Esc は抜ける操作に入っているので除く）。すでに開いていた
        モーダルが、キーで切り替えた状態のまま残ることがある（シナリオを移るあいだの入力を止めるパネルが開いているうちに、
        スペースの連打で UI を隠す機能が入り、同じパネルが閉じずに残った。出る直前のキーがないので、スペースをもう一度
        押さず、Esc・右クリック・本文送りでは戻らないまま S-02 にして再起動した）。"""
        top = self.state.top_modal()
        if top is None or top.buttons:
            return None
        key = self._toggle_keys.get(top.name)
        since = self._modal_opened_at.get(top.name)
        if key is None and since is not None:
            after = [k for t, k in self._key_ops if t >= since and k != "esc"]
            key = after[-1] if after else None
        return Op("key", arg=key, by=by) if key is not None else None

    def _maybe_edge(self, timing: str) -> None:
        """壊れやすいタイミングに、狙って行うのが難しい操作（エッジケース）を差し込む。fuzz モード（ガチャプレイの区間など）は
        trigger_prob、random モード（通常のプレイ）は edge_prob の確率で（本文が出るたびには差し込まない）。"""
        run = self.run
        if run.mode == "fuzz":
            prob = float(self.cfg["trigger_prob"])
        elif run.mode == "random" and timing != "line":
            prob = float(self.cfg["edge_prob"])
        else:
            return
        if prob <= 0 or self._exiting or run.resume_until is not None:
            return
        if self._trigger is not None and not self._trigger.done():
            return
        if run.rng.random() >= prob:
            return
        delay = run.rng.uniform(0, float(self.cfg["trigger_delay_max_sec"]))
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._trigger = loop.create_task(self._delayed_irregular(delay, timing))

    async def _delayed_irregular(self, delay: float, trigger: str) -> None:
        await asyncio.sleep(delay)
        await self._irregular(trigger)

    # --- ループ ---

    async def loop(self, stop: asyncio.Event) -> None:
        interval = float(self.cfg["op_interval_sec"])
        try:
            while not stop.is_set() and not self._exiting and self.run.stopped_reason is None:
                await self._step()
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                except TimeoutError:
                    pass
        finally:
            if self._trigger is not None:
                self._trigger.cancel()
            self._end_burst("起動が終わった", ended=True)
            if self.run.burst_pending is not None:
                self.run.burst_pending, self.run.save_first_until = None, None
            self._end_play()

    def _ready(self) -> bool:
        return self.state.booted and self.state.resolution is not None

    async def _step(self) -> None:
        if not self._ready():
            return
        now = time.monotonic()
        self._track_locale(now)
        self._step_tour(now)
        self.run.volume_hold.observe(self.state.settings, now)
        if self.run.burst is not None and now >= self.run.burst[2]:
            self._end_burst("時間になった")
        self._burst_save_timeout(now)
        sig = self.state.signature()
        if sig != self._sig:
            # 画面が変わった直後は、アニメーションが落ち着くまで待つ
            self._sig, self._sig_t = sig, now
            return
        if now - self._sig_t < float(self.cfg["settle_sec"]):
            return
        if any(t > now and m in self.state.menus for m, t in self.run.slot_reread_at.items()):
            return  # ページを替えたスロットの文字を読み直すまで待つ（_forget_slot_texts）。待つあいだにほかのボタンを押さない
        if sig != self._looked:
            self._looked = sig
            await self._look()
        if self._recovery is not None:
            await self._recover_step()
            return
        if self.run.mode == "fuzz" and self.run.rng.random() < float(self.cfg["irregular_prob"]):
            await self._irregular("random")
            return

        decided_ui = self.state.ui_seq  # 候補を作る画面（入力を送る直前に、押せるものが変わっていないかを比べる）
        allow_exit = now - (self.run.last_exit_t or self.run.started) >= self._exit_interval()
        if allow_exit:
            allow_exit = self._saved_for_exit(now)
        cands = normal_candidates(
            self.state, self.run.guard, self.cfg["weights"], allow_exit, self.run.screen_weights,
            self._factors(),
        )
        if cands:
            cands += self._list_ops(cands)
        cands = self._apply_intent(cands)
        cands = self._apply_side(cands)
        cands = self._apply_resume(cands, now)
        cands = self._apply_save_first(cands)
        cands = self._apply_flow(cands, now)
        cands = self._apply_locale(cands)
        cands = self._apply_reading(cands)
        cands = self._apply_tour(cands)
        cands = self.run.volume_hold.apply(cands, self.run.experience.setting_buttons, now)
        cands = self._one_mover(cands)
        cands = self.run.input_style.scale(cands)
        cands = self._stuck_escape(cands, now)
        top = self.state.top_modal()
        if top is not None and not top.buttons and not self.state.busy:
            self._modal_since = self._modal_since or now
            if now - self._modal_since >= float(self.cfg["stuck_modal_sec"]):
                cands = escape_candidates()
                toggle = self._toggle_op("escape")
                if toggle is not None and top.name not in self._toggle_tried:
                    # 出る直前に押したキーを、まず 1 回だけ押す。戻らなければ、ほかの抜け方と一緒に試す
                    self._toggle_tried.add(top.name)
                    self.run.notes.append(f"ボタンのないモーダル `{top.name}` から抜けられなかったので、出る直前に押したキー"
                                          f" `{toggle.arg}` をもう一度押した（起動 #{self.launch}）")
                    cands = [toggle]
                elif toggle is not None:
                    cands.append(toggle)
        else:
            self._modal_since = None
        check = self._mute_check(now)
        if check is not None:
            cands = [check]
        key = state_key(self.state)
        verify = False
        if self._verify_next:
            known = self._verify_candidates(cands, self._response_key(key))
            if known:
                cands, verify = known, True
        op = self.run.decider.choose(key, cands)
        if op is None:
            return  # 暗転中などで押せない。応答確認は次に押せるときまで持ち越す
        if op.by == "stuck" and op.target is not None:
            self._escape_pressed.add(op.target.label)
            self.run.notes.append(f"新しい本文・scene・選択肢が {self.cfg['stuck_escape_sec']:g} 秒来なかったので、イレギュラー"
                                  f"操作でだけ押す `{op.target.label}` を押した（起動 #{self.launch}）")
        if op.kind == "advance" and op.by == "normal" and not verify:
            skip = self._skip_key()
            if skip is not None:
                await self._skip_read(skip)
                return
        self._odds = (op.label, getattr(self.run.decider, "last_odds", {}))
        self._verify_next = False
        self._decided_ui = decided_ui
        op = self.run.input_style.convert(op, self.run.rng)
        if op.via_key == NAV:
            nav = await self._navigate(op)
            if nav is None:
                return  # 押す前にウィンドウが出ていない・前面にできないなど
            op = nav
            # 方向キーで一覧を動かすと、見えているボタンの並びが変わる。ハーネスが動かした分なので、移り終えた画面で比べる
            self._decided_ui = self.state.ui_seq
        if op.kind == "expect_exit":
            await self._expect_exit(op)
        elif op.kind == "external":
            await self._external(op)
        else:
            await self._normal(op, key, verify)

    def _mute_check(self, now: float) -> Op | None:
        """モーダルな画面が開いていて、ゲームが本文送りの入力を止めたまま mute_check_sec たったら、1 回だけ本文送りを押す。

        メニューを開いているあいだに本文送りを止めるのは仕様なので、S-02 は、本文送りを押しても進まないことを確かめたあとは、
        モーダルが閉じるまで数えない（ロード・設定の画面にいるだけで S-02 を出し、再起動した）。
        人もメニューを開いたまま本文を送ろうとすることがあるので、押して確かめる。モーダルが閉じるか、入力が戻ったら数え直す。
        人が本文を送ろうとするときはボタンのない場所を押すので、advance_point にボタンがあれば、ボタンのない場所を押す
        （ロードの画面で advance_point にあったセーブのスロットを押し、古いセーブをロードした）。
        ボタンのない場所がなければ、押さずに確かめたことにしない。
        """
        st = self.state
        # 入力が戻ってから止め直されたら、数え直す。S-02 は入力が戻ったときに確かめたことを取り消すので、操作の合間に戻って
        # 止め直されたのを見逃すと、確かめ直さないまま検出される（スキップのボタンを押した結果を
        # 待つあいだの 3 秒だけ入力が戻り、そのあと思い出の一覧で本文送りを押さないまま 120 秒たって S-02 になった）
        if st.top_modal() is None or not st.advance_muted or st.mute_epoch != self._mute_epoch:
            self._mute_since, self._mute_checked = None, False
            self._mute_epoch = st.mute_epoch
            if st.top_modal() is None or not st.advance_muted:
                return None
        if self._mute_since is None:
            self._mute_since = now
        if self._mute_checked or st.busy or now - self._mute_since < float(self.cfg["mute_check_sec"]):
            return None
        self._mute_checked = True
        ax, ay = (float(v) for v in self.cfg["advance_point"])
        prefer = (ax, ay)
        point = free_point(st, prefer)
        if point is None:
            top = st.top_modal()
            self.run.notes.append(f"モーダル `{top.name if top else ''}` の上で本文送りを確かめようとしたが、"
                                  f"ボタンのない場所がなかったので押さなかった（起動 #{self.launch}）")
            return None
        return Op("advance", by="mute_check", point=None if point == prefer else point)

    # --- プレイの目的 ---

    def _choose_intent(self, why: str) -> None:
        """プレイの目的を選ぶ（random モード）。ランの最初のプレイは、「本編を進める」の重みが 0 でなければそれにする。"""
        run = self.run
        if run.burst is not None and run.burst_plan is not None and run.burst_plan.intent is not None:
            return  # 区間の間は、区間の目的（画面を見て回る）のまま
        if run.mode != "random":
            run.intent = None
            return
        if run.plays == 0 and float(self.cfg["intent_progress"]) > 0:
            intent = "progress"
        else:
            names = list(INTENTS)
            intent = run.rng.choices(names, weights=[float(self.cfg[f"intent_{n}"]) for n in names])[0]
        run.plays += 1
        run.intent = intent
        self._play_start = len(run.experience.reached)
        self.publish(Event("harness", "intent", {"intent": intent, "play": run.plays, "why": why}, self.launch))

    def _leave_question(self, now: float, timed_out: bool) -> None:
        """時間をかけても答えられなかった質問に着いた。flow_question_rest_sec のあいだ、その質問から離れる。
        「本編を進める」のプレイなら、先へ進めないので「画面を見て回る」に変える（ロードや画面の網羅で、ほかの場所を試す。
        DESIGN.md §9「ゲームの流れ」）。"""
        run = self.run
        if timed_out:
            run.rest_until = now + float(self.cfg["flow_question_rest_sec"])
        if run.intent != "progress" or run.burst is not None:
            return
        self._set_intent("explore", "時間をかけても答えられなかった質問から離れる")

    def _back_to_question(self) -> None:
        """質問から離れる時間が過ぎた。その質問にもう一度、流れに沿って答える（思い出を読み進めて、答えが見つかることがある。
        44 分かけて答えられた質問があった）。"""
        run = self.run
        run.rest_until = None
        run.flow.timed_out.clear()
        if run.intent == "explore" and run.burst is None and float(self.cfg["intent_progress"]) > 0:
            self._set_intent("progress", "質問から離れる時間が過ぎた")

    def _set_intent(self, intent: str, why: str, loop: bool = False) -> None:
        """loop: 輪に入ったので変えた（レポートで、進めなかった区間の手がかりにする）。"""
        run = self.run
        self._end_play()
        run.plays += 1
        run.intent = intent
        self._play_start = len(run.experience.reached)
        data: dict[str, Any] = {"intent": intent, "play": run.plays, "why": why}
        if loop:
            data["loop"] = True
        self.publish(Event("harness", "intent", data, self.launch))

    def _end_play(self) -> None:
        """プレイの目的と、そのあいだに新しく届いた本文・scene・選択肢の数を「ハーネスの記録」に書く。"""
        run = self.run
        if run.intent is None:
            return
        reached = len(run.experience.reached) - self._play_start
        run.notes.append(
            f"プレイ {run.plays}（起動 #{self.launch}）: 目的「{INTENTS[run.intent]}」。"
            f"新しく届いた本文・scene・選択肢 {reached} 件"
        )
        run.intent = None

    def _apply_flow(self, cands: list[Op], now: float) -> list[Op]:
        """ゲームの流れ（プロファイルの [[flow]]）に沿って、いまの手順の操作を優先し、流れから外れる操作を後回しにする。

        「画面を見て回る」プレイと、use_flow が false の目的（buttons / gacha）では使わない。押しても反応しないと
        見込んでいるボタン（暗い・ロック中と同じ見た目）は、手順のボタンでも優先しない（一覧から開示済みを探すため）。
        """
        run, cfg = self.run, self.cfg
        tracker = run.flow
        self._flow_press = ()
        if run.rest_until is not None and now >= run.rest_until:
            self._back_to_question()
        if not tracker.flows or not cfg["use_flow"] or (run.intent == "explore" and self._reading_due() is None):
            # 「画面を見て回る」のあいだは流れに沿わない。ただし、読みに行くもの（プロファイルの正解）が残っていれば沿う
            # （輪に入って「画面を見て回る」にしたあと、輪を抜けるのに読む思い出を選べなかった）
            return cands
        before = (tracker.active.name if tracker.active else None, tracker.index)
        step = tracker.update(self.state, run.opened_by, now, float(cfg["flow_idle_sec"]),
                              int(cfg["flow_retry_lines"]), int(cfg["flow_step_retries"]),
                              no_start=frozenset(run.restored_idle))
        after = (tracker.active.name if tracker.active else None, tracker.index)
        if tracker.abandon(int(cfg["flow_exhausted_picks"])):
            step, after = None, (None, tracker.index)
        if tracker.give_up_silent(int(cfg["flow_silent_picks"])):
            step, after = None, (None, tracker.index)
        if step is not None and self._step_button_missing(step):
            tracker.no_button()
            step, after = None, (None, tracker.index)
        for ctx, path in tracker.read_done:
            self._read_answered(ctx, path)
        tracker.read_done.clear()
        timed_out = tracker.charge(now, float(cfg["flow_question_max_sec"]), float(cfg["flow_idle_sec"]))
        if timed_out:
            step, after = None, (None, tracker.index)
        if after != before:
            self._note_flow(before, after)
        blocked, tracker.blocked = tracker.blocked, None
        if timed_out or blocked is not None:
            self._leave_question(now, timed_out)
            if run.intent == "explore":
                return cands
        self._judged()
        flow = tracker.active
        if flow is None:
            # 流れの外でも、読んだ思い出（どれかの流れの once の手順を、いま選んでいるもので済ませた）は読み直さない
            low = float(cfg["flow_avoid_factor"])
            return [op.scaled("flow", low) if self._read_before(op.target) else op for op in cands]
        self._sync_lists()
        if before[0] is None:
            # 流れを始めた（同じ質問に戻ってきたときも）: 質問の前の本文を覚え、途中で読んだ本文を数え直す
            run.question = list(run.lines)[-int(cfg["ai_context_lines"]):]
            run.read_lines = []
            self._start_question(flow)
        boost, low = float(cfg["flow_factor"]), float(cfg["flow_avoid_factor"])
        # 選べるもの（候補）: 選択肢は見えているもの、ボタンは手順の画面の一覧の台帳（画面の外の項目も含む。目標として
        # そこへ向かうため）。押しても反応しないと分かっているもの（押せない・伏せ字、押して反応がなかった、文字で空と
        # 分かる）は選ばない。見た目だけで押せなさそうと見たもの（暗い、反応しなかったものと同じ見た目）は、順番を後ろにする
        # （人も、明るいものが外れなら暗いものも試す。絵柄が暗いだけで選べるものがある）
        quiet = self._quiet() | run.silent
        sure = (run.silent - self._trusted()) | inactive(self.state.targets(), run.inactive_words, run.masked_chars)
        done = tracker.done_steps()
        row, options, texts = self._step_options(step, cands, sure)
        tracker.offer(sorted(options))
        if (step is not None and step.targets and not options
                and (top := self.state.top_modal()) is not None and top.name == step.when.screen):
            # 手順の画面が出ているのに、選べるものが1つもない（言葉がまだ1つも開示されていない思い出など）。
            # この選び方は行き止まりとして、ほかの選び方を試す
            tracker.dead_end()
        # 試行錯誤: すべて試し終えた枝（外れだった組み合わせ）は後回し
        fresh = {o for o in options if not tracker.exhausted(o)}
        known = self._answer_options(options, texts)  # 正解が分かっている質問なら、正解に沿う候補
        wrong = run.wrong_left.get(tracker.ctx, 0) > 0  # 正解の前に、わざと外れを答える
        if known and not wrong:
            # 正解は、このランで一度答えて試し終えた枝でも選ぶ（タイトルから遊び直して同じ質問に着いたなど）。ただし、この
            # ランでゲームが外れと判定したものは選び直さない。正解の照らし方を誤ったとき（読んだ文字の取り違え、プロファイルの
            # 正解が古い）に、同じ外れを答え続けないため（同じ外れを 199 回答えた）
            fresh |= {o for o in known if (tracker.ctx, (*tracker.path, o)) not in tracker.wrong_now}
        elif known and wrong and fresh <= known and options - known:
            # わざと外れを答えるのに、まだ答えたことのない外れがない: 外れと分かっているもののうち、選んだ回数の少ないもの
            fresh = tracker.least_picked(options - known)
        if known and not wrong and step is not None and step.picks and tracker.ctx is not None:
            ok = {o for o in known if (tracker.ctx, (*tracker.path, o)) not in tracker.wrong_now}
            if ok:
                run.answer_seen[(tracker.ctx, tuple(tracker.path))] = ok
        off = not wrong and self._off_answer()
        press_ans = self._press_answer() if step is not None and step.picks and not wrong else ()
        self._flow_press = press_ans
        if options and not fresh:
            if not wrong:
                # わざと外れを答えるときは、外れと分かっている組み合わせも答えてよいので、試し終えたとは書かない
                # （選んだ思い出の言葉が、どれも前のランまでに外れと分かっていたので、正解が分かって
                # いる質問で「すべて試しても先に進めなかった」と書いた）
                tracker.note_exhausted()
            # 試せる組み合わせをすべて試した。ほかの道もないので、このランで選んだ回数の少ないものから選び直す
            # （同じものを選び続けない。2 つとも外れと覚えた選択肢で、先頭の「話す」を 16 回選んだ）
            fresh = tracker.least_picked(options)
        # いま選んでいるもの（思い出）の枝を試し終えた（言葉をすべて試した、言葉の一覧が空の行き止まり）のに、
        # その先の決まったボタン（言葉を選ぶ）の手順か、選べるものが1つもない手順の画面にいる。人が一覧に戻って選び直すように、
        # 手順の操作は優先せず、流れから外れるボタン（要約を閉じる・一覧に戻る）を優先して前の手順へ戻る
        # （言葉のない思い出で、「言葉を選ぶ」と空の言葉の一覧を閉じるのを繰り返した）
        # ただし、質問の組み合わせをすべて試し終えていて、ほかに選び直す道がないときは戻らずに答え直す（上の least_picked）。
        # 戻ると、選ぶ手順でまた選び直し、その先でまた戻る、をくり返す
        # （言葉を選ぶ → 「この言葉で答える」の画面から一覧へ戻る、を 3 時間 15 分くり返した）
        spent = (step is not None and tracker.spent() and not tracker.all_spent()
                 and (not step.picks or not options))
        if spent and not wrong and self._on_answer():
            # 正解に沿う枝は、このランで一度答えて試し終えていても戻らない。選ぶ手順では正解を選び直す（上の fresh）ので、
            # その先で戻ると、選んでは戻るをくり返す（ランの序盤に正しく答えた質問へ何時間もあとに戻り、正解の言葉を
            # 選んでは「答えを決める」をやめて戻り、流れから外れて 1 時間進めなかった）
            spent = False
        if wrong and spent and not tracker.dead_path():
            # わざと外れを答える: 外れと分かっている枝でも、そのまま答える（行き止まりの枝だけ戻る）。戻ると、同じ思い出の
            # 言葉を選んでは戻る、をくり返す（外れを答えるまでに、言葉を選んでは戻るのを 1 分半続けた）
            spent = False
        # 正解が分かっている質問で、正解に沿う候補が見えていたのに別のものを選んでいた（正解へ向かう途中で、ふだんの操作で
        # 別の項目を押した）。そのまま答えに進まず、試し終えた枝と同じく前の手順へ戻って選び直す
        spent = spent or (off and step is not None)
        goal = None if spent or press_ans else self._flow_goal(row, fresh, quiet, texts, known, wrong)
        # 正解が分かっている質問で、正解に沿う候補がまだ見つからないまま台帳を埋めている: 見えている候補は押さず、一覧を
        # 見終えてから選ぶ（一覧を見ている途中で、見えていた別の思い出を押した。正解の思い出は、
        # 開示される前に読んだ伏せ字のまま台帳に残っていて、見にいけば読み直せた）
        searching = (goal is None and not spent and not wrong and known is not None and not known
                     and row is not None and bool(run.ledger.unshown(row)))
        out = []
        for op in cands:
            t = op.target
            f = 1.0
            o = self._option_of(step, t)
            if press_ans and t is not None and t.kind == "button" and matches(t.label, t.name, press_ans):
                f = boost  # 選ばずに押すのが正解のボタン（avoid に書いたものでも押す）
            elif t is not None and flow.avoids(t.label, t.name, t.text):
                f = boost if spent else low
            elif spent:
                pass
            elif t is not None and t.kind == "button" and (any(
                    s.when.screen == t.menu and s.targets and s.presses(t.label, t.name, t.text) for s in done)
                    or self._read_before(t)):
                f = low  # 同じ選び方で一度済ませた手順のボタン（読んだ思い出をもう一度読む）
            elif step is not None and op.kind == "advance" and step.advance:
                f = boost
            elif o is not None and step is not None and step.picks:
                # 選ぶ手順: 目標（決めた順番の先頭）だけを優先する。正解が分からなければ、ほかの候補はふだんの重み。試し終えたものは後回し
                # 正解が分かっている質問（わざと外れを答えるときを除く）では、ほかの候補も後回しにする。目標へ動かしている途中で
                # 別の候補を押さないように（正解へ向かう途中で、見えていた別の思い出を押して読み始めた）
                f = boost if o == goal else (low if o in options and (o not in fresh or (known and not wrong) or searching)
                                             else 1.0)
            elif o is not None:
                f = boost  # 決まったボタンの手順（この思い出を読む・言葉を選ぶ・答えを決める）
            if f >= boost and not spent:
                # 流れの手順の操作は、同じ質問に答え直すたびに同じボタン（言葉を選ぶ・この言葉で答える・答えを決める）を押す。
                # 押した回数で重みを下げる（novelty）と、答え直すほど流れの優先が薄れ、ドラッグ・Esc などの寄り道が増える
                # （「この言葉で答える」を 45 回押したあとは、手順の外の操作のほうが多くなった）。
                # 同じ組み合わせを繰り返さないことは、試行錯誤（exhausted・tried）で見る
                op = dataclasses.replace(op, novelty=False, by="flow", goal=o if o == goal else None)
            out.append(op.scaled("flow", f))
        if row is not None:
            # 手順の画面の一覧は、流れが目標を決める（ほかの目標へ向かう操作は使わない）。候補の文字がそろうまでは、
            # 台帳を埋める（まだ見えていない項目を見にいく）
            out = [op for op in out if not (op.group == "list" and self._list_row.get(op.label) == row.key)]
            unshown = run.ledger.unshown(row)
            cur = run.ledger.goals.get(row.key)
            filling = goal is None and bool(unshown) and not spent
            self._note_fill(row, filling)
            if goal is not None:
                out += self._toward(row, goal, "flow")
            elif filling:
                # 見にいっている途中の項目を続ける（近さで入れ替えると、逆の向きへ動かして行き来する）
                keep = cur.label if cur is not None and cur.purpose == "fill" and cur.label in unshown else None
                out += self._toward(row, keep or run.ledger.nearest(row, unshown), "flow", "fill")
        return out

    # --- プロファイルの言語（DESIGN.md §9「プロファイルの言語」） ---

    def _locale_off(self) -> bool:
        """ゲームの言語が、プロファイルの言語と違う（正解の文字と照らし合わせられない）。"""
        have = (self.state.settings or {}).get("locale")
        return self.run.locale is not None and isinstance(have, str) and have != self.run.locale

    def _track_locale(self, now: float) -> None:
        """プロファイルの言語と違う言語だったあいだを数える（「ハーネスの記録」に書く）。"""
        run = self.run
        settings = self.state.settings or {}
        have = settings.get("locale")
        if run.locale is None or not isinstance(have, str):
            return
        if run.locale_first is None:
            run.locale_first = have
            locales = settings.get("locales")
            if isinstance(locales, list) and locales and run.locale not in locales:
                run.locale_missing = True
        if run.locale_off is not None and run.locale_off[0] != have:
            lang, since = run.locale_off
            run.locale_spans.append((lang, since, now))
            run.locale_off = None
        if have != run.locale and run.locale_off is None:
            run.locale_off = (have, now)

    def _locale_switched(self, t: Target, locale: str) -> None:
        """ボタンを押して、ゲームの言語が切り替わった。そのボタンと、その画面を開いたボタンの並びを覚える
        （ランをまたいで、経験に覚える）。"""
        run = self.run
        route = self._route(t.menu)
        known = run.experience.locale_buttons.get(t.label)
        run.experience.locale_switched(t.label, locale, route)
        if known != locale:
            run.notes.append(f"`{t.label}` を押すとゲームの言語が {locale} に切り替わったので、言語を戻すのに使う"
                             + (f"（この画面は {' → '.join(f'`{r}`' for r in route)} で開いた）" if route else ""))

    def _route(self, menu: str) -> list[str]:
        """その画面（menu）を開いた操作の並び（外側の画面から順に）。ボタンの label のほか、いちばん外側の画面を
        右クリック・キーで開いたなら、その操作の label（"right_click" など）が先頭に入る。ゲームが開いた画面なら空。"""
        route: list[str] = []
        seen: set[str] = set()
        while menu in self.run.opened_by and menu not in seen:
            seen.add(menu)
            opener = self.run.opened_by[menu]
            route.insert(0, opener)
            menu = opener.split("/", 1)[0]
        if menu in self.run.opened_via:
            route.insert(0, self.run.opened_via[menu])
        return route

    # --- 設定を変えに行く（DESIGN.md §9「設定を変えに行く」、fuzz/settings_tour.py） ---

    def _tour_paused(self) -> bool:
        """区間・ゲームの流れの途中・言語を戻しているあいだ・続きから遊ぶあいだは、設定を変えに行かない
        （起動し直した直後、ロードする前にタイトルから設定の画面へ行った）。"""
        run = self.run
        return run.burst is not None or run.flow.active is not None or run.resume_until is not None or (
            self._locale_off() and not run.locale_missing)

    def _step_tour(self, now: float) -> None:
        run = self.run
        run.tour.observe(self.state.settings, now)
        if self._tour_paused():
            return
        target = run.tour.target
        run.tour.step(now, run.experience.setting_buttons, run.rng, run.guard.setting_labels())
        if run.tour.target is not None and run.tour.target != target:
            self.publish(Event("harness", "settings_tour", {"key": run.tour.target, "result": "start"}, self.launch))
        elif target is not None and run.tour.target is None:
            self.publish(Event("harness", "settings_tour", {"key": target, "result": "gave_up"}, self.launch))
            run.notes.append(f"設定 {target} を変えに行ったが、{run.tour.timeout:g} 秒のうちに変えられなかった"
                             "（設定の画面の開き方を覚えていない・その画面に変えるボタンが出ていない、など）")

    def _apply_tour(self, cands: list[Op]) -> list[Op]:
        if self._tour_paused():
            return cands
        run, exp = self.run, self.run.experience
        guarded = run.guard.setting_labels() if run.tour.target in GUARDED_KEYS else set()
        added: set[str] = set()
        if guarded and not self.state.busy:
            # ガードがイレギュラー操作でだけ押す、画面の設定を変えるボタンも、変えに行くときは候補に入れる
            present = {op.target.label for op in cands if op.target is not None}
            w = float(self.cfg["weights"]["click"])
            extra = [Op("click", t, weight=w, novelty=True, group="button")
                     for t in self.state.targets()
                     if t.label in guarded and t.label not in present and not t.locked]
            added = {op.target.label for op in extra if op.target is not None}
            cands = cands + extra
        out = run.tour.apply(cands, set(self.state.menus), self.state.settings,
                             exp.setting_buttons, exp.setting_routes, guarded, state_key(self.state))
        # 足したボタンのうち、変えに行く設定のために押すもの（by="settings"）だけを残す。ほかは通常の操作として押さない
        # （解像度を変えに行くあいだに、フルスクリーンのボタンを通常の操作で押した）
        return [op for op in out if op.by == "settings" or op.target is None or op.target.label not in added]

    def _apply_locale(self, cands: list[Op]) -> list[Op]:
        """ゲームの言語がプロファイルの言語と違うあいだ、その言語に切り替えたことのあるボタンと、その画面を開くボタンを
        優先する（区間のあいだは戻さない。区間の中で言語を変えるのも、ガチャプレイで試したいことなので）。"""
        run = self.run
        f = float(self.cfg["locale_factor"])
        if f <= 1.0 or run.burst is not None or run.locale_missing or not self._locale_off():
            return cands
        exp = run.experience
        buttons = {label for label, tag in exp.locale_buttons.items() if tag == run.locale}
        if not buttons:
            return cands
        menus = {label.split("/", 1)[0] for label in buttons}
        route: set[str] = set()
        if not any(m in self.state.menus for m in menus):
            # 言語を切り替える画面が出ていない: その画面を開くボタン（開くまでの画面のボタンも）を押しにいく。
            # 開く画面がもう出ている操作は押さない（右クリックで開いたメニューが出ているのに右クリックを優先し、メニューを
            # 閉じては開くのをくり返した。メニューの上に開いたセーブの画面では右クリックが効かず、2 分押し続けて S-06 にした）
            for m in menus:
                steps = list(exp.locale_routes.get(m, ()))
                for i, step in enumerate(steps):
                    opens = steps[i + 1].split("/", 1)[0] if i + 1 < len(steps) else m
                    if opens not in self.state.menus:
                        route.add(step)
        # この画面で続けて locale_miss_limit 回反応しなかった操作には掛けない。掛けた操作は回数で重みを下げないので、
        # 右クリックの効かない画面（右クリックで開いたメニューの上の画面）で右クリックを 38 分押し続けた
        limit, key = int(self.cfg["locale_miss_limit"]), state_key(self.state)
        misses = getattr(run.decider, "misses", None) or {}
        out = []
        for op in cands:
            t = op.target
            if ((t is not None and t.kind == "button" and (t.label in buttons or t.label in route)) or (
                    t is None and op.label in route)) and not (limit > 0 and misses.get((key, op.label), 0) >= limit):
                op = dataclasses.replace(op, novelty=False, by="locale").scaled("locale", f)
            out.append(op)
        return out

    def _reading_due(self) -> tuple[Any, list[Answer]] | None:
        """ハーネスが開いた画面で始まる流れ（思い出を読むなど）のうち、直近の本文の行がプロファイルの正解の at に当たり、
        まだ最後まで読んでいない正解（読みに行くもの）が残っているもの。(流れ, 残っている正解)。なければ None。

        条件を満たすまで自動でバッドエンドに戻すゲームでは、人はバッドエンドの手がかりを見て、読むものを読みに行く。
        正解をプロファイルに書けば、ハーネスも読みに行く（同じバッドエンドを 98 分くり返し、そのあいだに読みに行った
        思い出は 7 つだけで、読む必要のある思い出を最後まで読まなかった）。"""
        run, cfg = self.run, self.cfg
        if cfg["answer_source"] != "profile" or self._locale_off() or float(cfg["read_answer_factor"]) <= 1.0:
            return None
        ids = list(run.line_ids)[-int(cfg["ai_context_lines"]):]
        for flow in run.flow.flows:
            if flow.start.by != "harness" or flow.start.screen is None or not flow.answers:
                continue
            hit, _, _ = _nearest_answers(flow.answers, ids, run.line_texts, int(cfg["answer_at_shift"]))
            left = [a for a in hit if a.pick and a not in run.answers_read]
            if left:
                return flow, left
        return None

    def _apply_reading(self, cands: list[Op]) -> list[Op]:
        """読みに行くもの（_reading_due）が残っていて、その流れの始まりの画面が出ていなければ、その画面を開く操作
        （ハーネスが前にその画面を開いた操作の並び。経験に覚える）の重みに read_answer_factor を掛ける。"""
        run = self.run
        if run.burst is not None or run.flow.active is not None or not self.cfg["use_flow"]:
            return cands
        due = self._reading_due()
        if due is None:
            return cands
        screen = due[0].start.screen
        route = set(run.experience.screen_routes.get(screen, ()))
        if not route or screen in self.state.menus:
            return cands
        f = float(self.cfg["read_answer_factor"])
        # 道順の先頭の右クリック・キーは、本文を読んでいる画面から外側の画面を開いた操作。ほかの modal な画面が手前に
        # 出ているあいだは効かないので、優先しない（バッドエンドの確認のダイアログが開いたまま、右クリックを押し続けた）
        head = self.state.top_modal() is None
        out = []
        for op in cands:
            t = op.target
            if (t is not None and t.kind == "button" and t.label in route) or (
                    t is None and head and op.label in route):
                op = dataclasses.replace(op, novelty=False, by="reading").scaled("reading", f)
            out.append(op)
        return out

    def _read_answered(self, ctx: Any, path: tuple[str, ...]) -> None:
        """ハーネスが開いた画面で始まる流れを最後まで進めた（思い出を最後まで読んだ）。選んだものが当たるプロファイルの
        正解（読みに行くもの）を、読んだものとして覚える。"""
        run = self.run
        flow = next((f for f in run.flow.flows if f.name == ctx[0]), None)
        if flow is None or flow.start.by != "harness":
            return
        for a in run.ctx_answers.get(ctx, ()):
            if (a.pick and a not in run.answers_read and len(path) >= len(a.pick)
                    and all(self._picked(path[k], a.pick[k]) for k in range(len(a.pick)))):
                run.answers_read.add(a)
                shown = " → ".join(self._text_of(p) or p for p in path)
                run.notes.append(f"流れ「{ctx[0]}」で、プロファイルの正解{f'（{a.note}）' if a.note else ''}の {shown} を最後まで"
                                 f"読んだ（起動 #{self.launch}）")

    def _read_before(self, t: Target | None) -> bool:
        return t is not None and t.kind == "button" and self.run.flow.read_before(t.label, t.name, t.text)

    def _option_of(self, step: Any, t: Target | None) -> str | None:
        """いまの手順で選べるもの（ボタンの label・選択肢の本文）か。当てはまらなければ None。"""
        if step is None or t is None:
            return None
        if t.kind == "choice" and step.choose is not None:
            ok = not step.choose or any(fnmatchcase(t.text or "", p) for p in step.choose)
            return (t.text or t.label) if ok else None
        if (t.kind == "button" and step.when.screen == t.menu
                and (step.presses(t.label, t.name, t.text) if step.targets
                     else not (step.advance or step.choose is not None))):
            return t.label
        return None

    def _step_button_missing(self, step: Any) -> bool:
        """決まったボタンを押す手順（選ばない手順）で、手順の画面が手前に出ていてほかのボタンはあるのに、手順のボタンが
        1つもない（押せる場面ではない）。画面がまだボタンを並べていないとき（ボタンが1つもない）は、ないとみなさない。"""
        if step.picks or not step.targets or step.choose is not None or step.when.screen is None:
            return False
        top = self.state.top_modal()
        if top is None or top.name != step.when.screen or not top.buttons:
            return False
        return not any(step.presses(b.label, b.name, b.text) for b in top.buttons)

    def _step_options(self, step: Any, cands: list[Op], sure: set[str]) -> tuple[Row | None, set[str], dict[str, str]]:
        """手順で選べるもの（候補）。(手順の画面の一覧, 候補, 候補の文字)。

        選択肢は見えているもの。ボタンを選ぶ手順は、手順の画面の一覧の台帳から（画面の外の項目も含む）。台帳で押せない・
        伏せ字、届かなかったもの、押せないと分かっているもの（sure）、ゲームが押せないと伝えたもの（locked）は除く。"""
        run = self.run
        texts: dict[str, str] = {}
        if step is None:
            return None, set(), texts
        if step.choose is not None or not step.picks:
            # 選択肢、または決まったボタンを押す手順: 見えているもの
            for op in cands:
                o = self._option_of(step, op.target)
                if o is not None and op.target is not None and o not in sure:
                    texts[o] = o
            return None, set(texts), texts
        row = next((r for r in self._rows.values() if r.menu == step.when.screen and (not step.targets or any(
            step.presses(label, run.ledger.items[label].name, run.ledger.items[label].text) for label in r.labels))), None)
        menu = self.state.menus.get(step.when.screen)
        buttons = {b.label: b for b in menu.buttons} if menu is not None else {}
        out: set[str] = set()
        labels = list(row.labels) if row is not None else [b.label for b in menu.visible_buttons] if menu else []
        for label in labels:
            b = buttons.get(label)
            item = run.ledger.items.get(label)
            if b is None or b.locked or label in sure or label in run.ledger.unreachable:
                continue
            if row is None and not b.visible:
                continue
            if item is not None and item.status in (NO, MASKED):
                continue
            if step.targets and not step.presses(label, b.name, b.text):
                continue
            out.add(label)
            if b.text:
                texts[label] = b.text
        return row, out, texts

    def _flow_goal(self, row: Row | None, fresh: set[str], quiet: set[str], texts: dict[str, str],
                   known: set[str] | None = None, wrong: bool = False) -> str | None:
        """選ぶ手順の目標: まだ試していない候補を、次の順に並べた先頭。
        0. 正解が分かっている質問なら、正解に沿うもの（わざと外れを答えるときは、正解に沿わないもの）
        1. 選んでも次の手順が済ませたもので進めないもの（読んだ思い出を「思い出を読む」で選ぶ）でないもの
        2. いまの枝で試しかけのもの（同じ思い出の、ほかの言葉を試す） 3. 本文の文脈にいちばん合うと AI が答えたもの
        4. 見た目で押せそうなもの（暗くない・押せなかったものと同じ見た目でない） 5. 表示範囲から近いもの
        6. ランごとに決めた順（いつも同じものから試さない）。
        一覧の台帳を埋めている間（まだ見えていない項目がある）は、目標を決めない（候補の文字をそろえてから決める）。"""
        run, tracker = self.run, self.run.flow
        if not fresh:
            return None
        if row is not None and run.ledger.unshown(row) and not (known and not wrong and fresh & known):
            # 正解に沿う候補が見えていれば、台帳を埋め終えるのを待たずにそこへ向かう
            return None
        going = {o for o in fresh if tracker.tried(o)}
        favored = self._advice(going or fresh, texts)
        for o in fresh:
            run.tie.setdefault(o, run.rng.random())
        # 見た目で押せなさそうか（quiet）は、見えているボタンしか測れない（暗い、押しても反応しなかったものと同じ見た目）。
        # 画面の外へ出たボタンは、最後に見えていたときの判定を使う。いまの判定だけで並べると、目標が見えて quiet になる
        # たびに、画面の外の quiet でないものに目標が移り、逆の向きへ動かして行き来し続ける
        # （一覧の上下にある 2 つを目標にし直し続け、100 分スクロールだけを続けた）
        measured = {label for values in self._values.values() for label in values}
        for o in fresh & measured:
            run.quiet_seen[o] = o in quiet

        def is_quiet(o: str) -> bool:
            return o in quiet if o in measured else run.quiet_seen.get(o, o in quiet)

        # 選んでも次の手順へ進めないもの: 質問の流れで読んだ思い出は、「思い出を読む」で選んでも「この思い出を読む」を
        # 後回しにするので読まない。手順が進まないまま流れが切れ、同じ思い出を選び直していた（読んだ思い出を選んでは
        # 言葉の一覧を見て戻る、を 32 分くり返した）。まだ読んでいない思い出を先に選ぶ
        read = {o for o in fresh if tracker.read_next(o)}

        def rank(o: str) -> tuple:
            near = distance(run.ledger.items[o].rect, row.view) if row is not None and o in run.ledger.items else 0.0
            answer = (o in known) == wrong if known is not None else False
            return (answer, o in read, o not in going if going else False, o not in favored, is_quiet(o), near,
                    run.tie[o])
        best = min(fresh, key=rank)
        # いまの目標が、順番の先頭と同じ順位（近さより前の項目）のままなら、目標を変えない。動かすたびに近さが変わって
        # 目標が入れ替わると、逆の向きへ動かして行き来するため
        cur = run.ledger.goals.get(row.key) if row is not None else None
        if cur is not None and cur.by == "flow" and cur.label in fresh and rank(cur.label)[:5] == rank(best)[:5]:
            return cur.label
        return best

    def _start_question(self, flow: Any) -> None:
        """流れを始めた: プロファイルの正解のうち、この質問のもの（流れを始めたときの直近 ai_context_lines 行のうち、いちばん
        新しい行で at に当たるもの）を覚え、正解が分かっていれば、わざと外れを答えるかを決める（DESIGN.md §9「答えの選び方」）。"""
        run, cfg, ctx = self.run, self.cfg, self.run.flow.ctx
        if ctx is None:
            return
        if flow.answers:
            ids = list(run.line_ids)[-int(cfg["ai_context_lines"]):]
            hit, stale, moved = _nearest_answers(flow.answers, ids, run.line_texts, int(cfg["answer_at_shift"]))
            for a, at, line in moved:
                note = (f"プロファイルの正解{f'（{a.note}）' if a.note else ''}の at `{at}` の本文（at_text）が `{line}` に"
                        f"あったので、その行を質問の行として正解を使った（スクリプトの行がずれている。プロファイルの at を直すとよい）")
                if note not in run.notes:
                    run.notes.append(note)
            for a, line, got, want in stale:
                note = (f"プロファイルの正解{f'（{a.note}）' if a.note else ''}の at `{line}` の本文が「{got}」で、at_text"
                        f"「{want}」と違うので、この正解を使わなかった（スクリプトを直して行番号がずれたなどで、at が古い可能性がある）")
                if note not in run.notes:
                    run.notes.append(note)
            if hit:
                # 外れへの返事のあとに同じ質問に戻ったときは、質問の行が直近にないことがあるので、前に当たったものを使う
                run.ctx_answers[ctx] = hit
                if any(a.wrong_proceeds for a in hit):
                    run.flow.proceeds.add(ctx)
            elif not stale and ctx not in run.ctx_answers and cfg["answer_source"] == "profile":
                far = _far_answers(flow.answers, ids, run.line_texts, int(cfg["answer_at_shift"]))
                if far:
                    run.ctx_far[ctx] = [f"at `{at}` の本文（at_text）が `{line}` にあった（{d} 行ずれ）" for _, at, line, d in far]
                for a, at, line, d in far:
                    note = (f"プロファイルの正解{f'（{a.note}）' if a.note else ''}の at `{at}` の本文（at_text）が `{line}` に"
                            f"あったが、{d} 行ずれていて answer_at_shift（{cfg['answer_at_shift']} 行）より遠いので、正解を使わなかった"
                            f"（プロファイルの at を直すか、answer_at_shift を広げる）")
                    if note not in run.notes:
                        run.notes.append(note)
        if (ctx not in run.wrong_left and not self._locale_off() and flow.start.by != "harness"
                and (self._profile_answers() or run.flow.known_right())):
            prob = float(cfg["wrong_answer_prob"])
            run.wrong_left[ctx] = int(cfg["wrong_answers_per_question"]) if prob > 0 and run.rng.random() < prob else 0

    def _profile_answers(self) -> tuple[Answer, ...]:
        """いまの質問の、プロファイルの正解（answer_source が profile のときだけ）。"""
        if self.cfg["answer_source"] != "profile" or self._locale_off():
            return ()  # 違う言語のあいだは、プロファイルの文字と照らし合わせられない
        answers = self.run.ctx_answers.get(self.run.flow.ctx, ())
        flow = self.run.flow.active
        if flow is not None and flow.start.by == "harness":
            # ハーネスが開いた画面で始まる流れ（思い出を読む）の正解は、読みに行くもの。最後まで読んだものは選び直さない
            answers = tuple(a for a in answers if a not in self.run.answers_read)
        return answers

    def _text_of(self, o: str) -> str | None:
        """選んだもの（ボタンの label・選択肢の本文）の画面に見える文字。"""
        item = self.run.ledger.items.get(o)
        if item is not None and item.text:
            return item.text
        for menu in self.state.menus.values():
            for b in menu.buttons:
                if b.label == o:
                    return b.text
        return None if "#" in o else o  # label でなければ選択肢の本文

    def _picked(self, o: str, pick: str | tuple[str, ...], shown: str | None = None) -> bool:
        """選んだもの（の、いま見えている文字とこれまでに読んだ文字のどれか）が、pick の1つの手順に当たるか。
        同じ項目でも読むたびに番号だけ・題名だけと変わるので、最後に読んだ文字だけでは比べない。"""
        item = self.run.ledger.items.get(o)
        seen = (shown, self._text_of(o), *(item.readings if item is not None else ()))
        spellings = (pick,) if isinstance(pick, str) else pick
        return any(_pick_matches(t, s) for t in seen for s in spellings)

    def _answer_options(self, options: set[str], texts: dict[str, str]) -> set[str] | None:
        """いまの手順の候補のうち、正解に沿うもの。正解が分からない質問なら None。

        プロファイルの正解は、ここまでに選んだものの文字が pick の前の手順と合うときに、いまの手順の pick の文字で照らす。
        プロファイルに正解がないか、書いた文字に当たる候補がまだない（文字を読めていない）なら、覚えた正解（flow_right）の並びで
        照らす（answer_source が learn なら、いつも）。"""
        tracker = self.run.flow
        path = tuple(tracker.path)
        depth = len(path)
        answers = self._profile_answers()
        if answers:
            out: set[str] = set()
            loose: set[str] = set()
            for a in answers:
                if len(a.pick) <= depth:
                    continue
                hit = {o for o in options if self._picked(o, a.pick[depth], texts.get(o))}
                if all(self._picked(path[k], a.pick[k]) for k in range(depth)):
                    out |= hit
                else:
                    loose |= hit
            # 前に選んだものの文字が読めていない・読み違えた（思い出の番号が欠けたなど）ときは、いまの手順の文字だけで照らす
            if out or loose:
                return out or loose
        # プロファイルの正解を読めていないときの代わりなので、外れと分かった並び（ビルドで番号が変わったなど）は使わない
        learned = [r for r in tracker.known_right() if not answers or (tracker.ctx, r) not in tracker.wrong]
        if learned:
            return {o for o in options if any(len(r) > depth and r[:depth] == path and r[depth] == o for r in learned)}
        return set() if answers else None

    def _on_answer(self) -> bool:
        """いままで選んだものが、正解の組み合わせ（の途中まで）に沿うか。その先でこのランにゲームが外れと判定したものが
        あれば、沿うとしない（正解の照らし方を誤ったとき、同じ外れを答え続けないため）。"""
        tracker = self.run.flow
        ctx, path = tracker.ctx, tuple(tracker.path)
        if ctx is None or not path:
            return False
        if any(c == ctx and p[:len(path)] == path for c, p in tracker.wrong_now):
            return False
        answers = self._profile_answers()
        if answers:
            return any(len(a.pick) >= len(path) and all(self._picked(p, a.pick[k]) for k, p in enumerate(path))
                       for a in answers)
        return any(r[:len(path)] == path for r in tracker.known_right())

    def _off_answer(self) -> bool:
        """正解が分かっている質問で、前の選ぶ手順で正解に沿う候補が見えていたのに、別のものを選んでいるか。

        正解の思い出へ方向キーで向かったが一覧が動かず、ふだんの操作で別の思い出を押した。流れは
        その思い出のまま言葉を選び、正解が分かっている質問に外れを答えた（正解に沿う候補がないと、自由に選ぶため）。
        正解がまだ見えていない（伏せ字・まだ開示されていない）選ぶ手順では、覚えていないので外れとみなさない。"""
        run, tracker = self.run, self.run.flow
        ctx, path = tracker.ctx, tuple(tracker.path)
        if ctx is None:
            return False
        for k in range(len(path)):
            seen = run.answer_seen.get((ctx, path[:k]))
            if seen and path[k] not in seen:
                if ctx not in run.off_answer_noted:
                    run.off_answer_noted.add(ctx)
                    run.notes.append(f"流れ「{ctx[0]}」の `{ctx[1]}` で、正解に沿う `{self._text_of(sorted(seen)[0]) or sorted(seen)[0]}`"
                                     f" が見えていたのに `{self._text_of(path[k]) or path[k]}` を選んでいたので、答えに進まず"
                                     "戻って選び直した")
                return True
        return False

    def _press_answer(self) -> tuple[str, ...]:
        """選ばずに押すのが正解のボタン（プロファイルの answers の press）。"""
        return tuple(a.press for a in self._profile_answers() if a.press)

    def _is_answer(self, ctx: Any, path: tuple[str, ...]) -> bool:
        answers = self.run.ctx_answers.get(ctx, ()) if self.cfg["answer_source"] == "profile" else ()
        if answers:
            return any((len(a.pick) == len(path) and all(self._picked(p, a.pick[k]) for k, p in enumerate(path)))
                       or (a.press and len(path) == 1 and matches(path[0], path[0].rsplit("/", 1)[-1], (a.press,)))
                       for a in answers)
        return path in self.run.flow.known_right(ctx)

    def _answered(self) -> None:
        """流れを最後まで進めた（答えた）。わざと外れを答えるつもりで、正解でないものを答えたら、外れの残りを減らす。"""
        run, tracker = self.run, self.run.flow
        leaf = tracker.last_leaf
        if leaf is not None:
            self._note_answer(*leaf)
        if leaf is not None and self._locale_off():
            # プロファイルと違う言語で答えた: 選んだものの文字が正解の文字と比べられないので、当たり外れを数えない
            # （英語で答えた外れのはずの答えを、外れと照らし合わせられずに「先へ進んだ」と記録した）
            run.locale_unjudged += 1
            tracker.forget_answer()
            return
        if leaf is None or run.wrong_left.get(leaf[0], 0) <= 0 or self._is_answer(*leaf):
            return
        run.wrong_left[leaf[0]] -= 1
        run.wrong_given.add(leaf)
        tracker.deliberate_wrong += 1

    def _note_answer(self, ctx: Any, path: tuple[str, ...]) -> None:
        """答えたことを events.jsonl に残す。レポートで、質問ごとに何を答えたか・プロファイルの正解が分かっていたかを
        数えるため（DESIGN.md §12「レポート構成」）。"""
        run = self.run
        answers = run.ctx_answers.get(ctx, ()) if self.cfg["answer_source"] == "profile" else ()
        known = [a.note or " → ".join(p if isinstance(p, str) else " / ".join(p) for p in a.pick) or a.press
                 for a in answers]
        self.publish(Event("harness", "answer", {
            "flow": ctx[0], "question": ctx[1], "picked": [self._text_of(p) or p for p in path],
            "known": known,  # プロファイルに書いた、この質問の正解（なければ空）
            # 補う幅より遠くで本文が at_text に当たった正解（使わなかった）。正解なしの理由をレポートに書く
            "far": run.ctx_far.get(ctx, []) if self.cfg["answer_source"] == "profile" and not answers else [],
            "follows": self._is_answer(ctx, path) if answers else None,  # 選んだものがプロファイルの正解に沿うか
            "deliberate": run.wrong_left.get(ctx, 0) > 0,  # わざと外れを答えるつもりだった
            "locale_off": self._locale_off(),
        }, self.launch))

    def _judged(self) -> None:
        """答えの当たり外れが分かった。わざと答えた外れなのに先へ進んだら、また正解に沿うはずの答えなのに同じ質問に
        戻ったら、「ハーネスの記録」に書く（後者は、同じ組み合わせで1回だけ）。"""
        run, tracker = self.run, self.run.flow
        for (ctx, path), right in tracker.judged:
            shown = " → ".join(self._text_of(p) or p for p in path)
            self.publish(Event("harness", "judged", {
                "flow": ctx[0], "question": ctx[1], "picked": [self._text_of(p) or p for p in path], "right": right,
            }, self.launch))
            # 外れのはずと分かるのは、プロファイルに正解を書いた質問だけ。経験で正解と覚えたものしかない質問では、
            # ほかの答えも正解かもしれない（どちらを選んでも進む選択肢で、覚えていない方を外れのはずとして記録に書いた）
            if right and (ctx, path) in run.wrong_given and ctx not in tracker.proceeds and run.ctx_answers.get(ctx):
                tracker.events.append(
                    f"流れ「{ctx[0]}」の `{ctx[1]}` で、外れのはずの答え（{shown}）のあと、同じ質問に戻らずに先へ進んだ"
                    "（プロファイルの正解が古いか、ゲームの判定の不具合の可能性がある）")
            elif (not right and (ctx, path) not in run.wrong_given and (ctx, path) not in run.wrong_noted
                    and self._is_answer(ctx, path)):
                run.wrong_noted.add((ctx, path))
                tracker.events.append(
                    f"流れ「{ctx[0]}」の `{ctx[1]}` で、正解のはずの答え（{shown}）のあと、同じ質問に戻った。この組み合わせは"
                    "このランでは選び直さない（プロファイルの正解が古いか、ハーネスが選んだものの文字を読み違えたか、ゲームの判定"
                    "の不具合の可能性がある）")
        tracker.judged.clear()
        for (ctx, path), back, scenes in tracker.went_back:
            # 答えたあと、ゲームが前に読んだ別の scene の質問に戻した。ハーネスはロードも巻き戻しもしていない
            # （していれば答えの当たり外れを数えないので、ここへ来ない）。S-07 が検出にする
            self.publish(Event("harness", "went_back", {
                "flow": ctx[0], "question": ctx[1], "picked": [self._text_of(p) or p for p in path],
                "back_to": back[1], "scenes": scenes,
            }, self.launch))
        tracker.went_back.clear()

    def _advice(self, pick: set[str], texts: dict[str, str]) -> set[str]:
        """先に試す候補のうち、本文の文脈にいちばん合うと AI が答えたもの。答えがまだ・聞かない目的なら空。"""
        run, tracker = self.run, self.run.flow
        if run.advisor is None or not self.cfg["ai_choice"] or len(pick) < 2 or tracker.ctx is None:
            return set()
        texts = {o: t for o, t in texts.items() if o in pick}
        if len(texts) < 2:
            return set()  # 文字の分からない候補（アイコンだけなど）は比べられない
        key = (tracker.ctx, tracker.index, tuple(tracker.path))
        scores = run.advisor.scores(key, run.question, run.read_lines, texts)
        if not scores:
            return set()
        best = max(scores.values())
        favored = {o for o, v in scores.items() if v == best and v > 0}
        seen = (key, tuple(sorted(texts.items())))
        if seen not in run.advice_seen:
            run.advice_seen.add(seen)
            self.publish(Event("harness", "advice", {
                "flow": tracker.ctx[0], "question": tracker.ctx[1], "step": tracker.index + 1,
                "scores": {texts[o]: scores.get(o) for o in texts}, "favored": sorted(texts[o] for o in favored),
            }, self.launch))
        return favored

    def _note_flow(self, before: tuple[str | None, int], after: tuple[str | None, int]) -> None:
        """流れを始めた・手順を進めたことを events.jsonl に残す（「ハーネスの記録」には、ランの終わりにまとめて書く）。"""
        tracker = self.run.flow
        step = tracker.step
        if after[0] and not before[0]:
            # 流れ（質問に答える・回想を読むなど）が始まったら、輪の数え直し。質問は外れのたびに同じ行に戻るが、
            # 答えを探しているあいだは輪ではない（答えられない質問は flow_question_max_sec で離れる）
            self._loop_hits.clear()
        self.publish(Event("harness", "flow", {
            "flow": after[0], "step": after[1] + 1 if after[0] else None,
            "note": step.note if step else None, "from": {"flow": before[0], "step": before[1] + 1},
        }, self.launch))

    def _apply_intent(self, cands: list[Op]) -> list[Op]:
        """寄り道を始める操作（本文を読んでいるときの右クリック・ホイール上、本文中に出ている操作のボタン）の重みを、
        目的に合わせて変える。「本編を進める」なら減らし、「画面を見て回る」なら増やす。"""
        intent = self.run.intent
        if intent is None or self.state.top_modal() is not None:
            return cands
        f = float(self.cfg[f"{intent}_detour_factor"])
        hud = self.state.reading_with_buttons()

        def detour(op: Op) -> bool:
            if op.kind in ("right_click", "wheel_up"):
                return True
            return hud and op.target is not None and op.target.kind == "button"

        return [op.scaled("intent", f) if detour(op) else op for op in cands]

    def _apply_side(self, cands: list[Op]) -> list[Op]:
        """「本編を進める」あいだは、寄り道の話（思い出など）に入る操作（side_entries）の重みに progress_detour_factor を
        掛ける。寄り道の話を読み終えると、ゲームはその話を選んだ一覧に戻すので、減らさないと一覧から次の話を選び続け、
        本編に戻らない（一覧から読んだことのある思い出を 6 つ続けて読み、22 分本編に戻らなかった）。ゲームの流れの
        あいだと、読みに行くもの（_reading_due）があるあいだは減らさない（流れと読みに行く操作が、要る話を選ぶ）。

        同じあいだ、寄り道の話から戻ってゲームが開き直した一覧（restored_idle）が出ていれば、画面を抜ける操作
        （Esc・右クリック）の重みに progress_leave_factor を掛ける。人も読み終えて一覧に戻されたら、一覧を閉じて
        本編に戻る。掛けないと、一覧の中の画面（要約・かけらなど）を開いては閉じ、ときどき読んだことのある思い出を
        読み直して、19 分本編に戻らなかった（話に入るボタンを減らしても、要約を開き直すたびに 2 割ほど選んだ）。"""
        run = self.run
        if (run.intent != "progress" or run.burst is not None
                or run.flow.active is not None or self._reading_due() is not None):
            return cands
        side = float(self.cfg["progress_detour_factor"])
        leave = float(self.cfg["progress_leave_factor"]) if run.restored_idle & set(self.state.menus) else 1.0
        key = state_key(self.state)
        out: list[Op] = []
        for op in cands:
            if (key, op.label) in run.side_entries:
                op = op.scaled("side", side)
            elif op.group == "leave":
                op = op.scaled("leave", leave)
            out.append(op)
        return out

    # --- 続きから遊ぶ（fuzz/resume.py） ---

    def _start_resume(self) -> None:
        """ラン中にゲームを起動し直したら（終了ボタンを確かめた・再起動した）、人がするように続きから遊ぶ。
        ロードするか本文が始まるか、resume_sec たったら終える。ランの最初の起動では、はじめから遊ぶ
        （--continue なら、最初の起動でも前のランのセーブの続きを遊ぶ）。"""
        run = self.run
        run.resume_load = None
        if not self.first and run.finished:
            self._start_over("起動し直した")
            return
        if (self.first and not run.continue_previous) or float(self.cfg["resume_sec"]) <= 0:
            run.return_wall = None
            return
        self._begin_resume(None)

    def _resume_after_title(self) -> None:
        """起動したままタイトルに戻ったら（イレギュラー操作でタイトルへ戻るボタンを押したなど）、起動し直したときと同じく
        続きから遊ぶ。人もうっかりタイトルに戻ったら「続きから」で自分のセーブをロードする。続きから遊ばないと、
        セーブ済みのスロットは押さない（saved_slot_factor）ので、残る道が「はじめから」だけになる（終盤でタイトルに戻り、
        はじめから遊び直して、ランの終わりまでの 2 時間 45 分、読んだ本文を読み直した）。
        エンディングのあとに戻ったときは、はじめから遊び直す（「エンディングのあとの遊び直し」）。このランでまだセーブして
        いなければ、そのときあるセーブは前のランや人が遊んだものなので、続きから遊ばない（ランの最初の起動と同じ）。"""
        run = self.run
        if run.finished:
            self._start_over("タイトルに戻った")
            return
        if run.saved_wall is None or run.resume_until is not None or float(self.cfg["resume_sec"]) <= 0:
            return
        run.resume_load = None
        self._begin_resume("タイトルに戻ったので")

    def _start_over(self, why: str) -> None:
        """エンディングのあとにタイトルに出た。続きから遊ばずに、はじめから遊び直す。ロードせずに本文が始まるまで続ける
        （_note_started_over）。そのあいだにロードしてエンディングに戻っても、またタイトルに出たら同じにする。"""
        run = self.run
        run.return_wall = None
        noted = run.finish_title
        run.finish_title, run.finish_loaded = True, False
        if not noted:
            run.notes.append(f"エンディングのあとに{why}ので、続きから遊ばずに、はじめから遊び直す（起動 #{self.launch}）")

    def _note_started_over(self, ev: Event) -> None:
        """エンディングのあとタイトルに出てから、ロードせずに本文が始まった（はじめから遊び直した）。"""
        run = self.run
        if not run.finished or not run.finish_title:
            return
        if ev.kind == "load" and ev.data.get("phase") == "start":
            run.finish_loaded = True
        elif ev.kind == "line" and not run.finish_loaded:
            run.finished = run.finish_title = False

    def _begin_resume(self, why: str | None) -> None:
        run = self.run
        run.resume_why = why
        run.resume_until = time.monotonic() + float(self.cfg["resume_sec"])
        run.resume_pages = 0
        run.resume_texts = {}
        run.resume_best, run.resume_settled = None, None
        # 区間のあとに戻る途中で起動し直したなら（return_wall が残る）、続きから遊ぶときも区間の前のセーブを探す
        run.return_load_ready = False

    def _end_resume(self, how: str) -> None:
        run = self.run
        run.resume_until = None
        if run.return_wall is not None:
            run.return_wall = None
            run.notes.append(f"区間の前にセーブしたところへ戻ろうとした: {how}（起動 #{self.launch}）")
            return
        why = run.resume_why or ("前のランの続きから遊ぶ（--continue）ので" if self.first else "起動し直したので")
        run.notes.append(f"{why}続きから遊ぼうとした: {how}（起動 #{self.launch}）")

    def _note_best(self, saved: list[Target]) -> None:
        """見えているセーブ済みのスロットから、続きから遊ぶあいだに見たいちばん新しいセーブ（resume_best）を更新する。"""
        run = self.run
        texts = {t.label: t.text for t in saved if t.text}
        if not texts:
            return
        pool: dict[str, str | None] = dict(texts)
        if run.resume_best is not None:
            pool["\0best"] = run.resume_best[1]
        top = newest_slots(pool, time.time(), float(self.cfg["resume_stamp_slack_sec"]))
        if top and "\0best" not in top:
            label = sorted(top)[0]
            run.resume_best = (label, str(texts[label]))

    def _settle_resume(self, why: str) -> None:
        """自分のセーブを探すのをやめ、探すあいだに見たいちばん新しいセーブをロードしに行く。"""
        run = self.run
        assert run.resume_best is not None
        run.resume_settled = run.resume_pages
        label, text = run.resume_best
        run.notes.append(f"続きから遊ぶとき、{why}ので、探したうちでいちばん新しいセーブ（`{label}`「{text}」）を"
                         f"ロードしに行った（起動 #{self.launch}）")

    def _apply_resume(self, cands: list[Op], now: float) -> list[Op]:
        """続きから遊ぶあいだは、「続きから」のボタンと、いちばん新しいセーブ済みのスロットを先に押し、「はじめから」を
        後回しにする。見えているスロットがどれも空（文字で分かる）なら、ページを送るボタンを先に押す。
        続きから遊ぶとき以外は、セーブ済みのスロットに saved_slot_factor を掛ける（既定 0 で押さない。自分のセーブのロードは
        目的があるときだけにする。いまの章から前の章のセーブをロードして 12 分やり直した）。"""
        run, hints = self.run, self.run.save_hints
        if run.resume_until is not None and now >= run.resume_until:
            if run.resume_best is not None and run.resume_settled is None:
                # 時間切れでも、探すあいだにセーブを見ていれば、はじめから遊ばずにそのうちいちばん新しいものをロードしに行く。
                # 時間切れのあとはセーブ済みのスロットを押さない（saved_slot_factor）ので、残る道が「はじめから」だけになる
                # （自分のセーブを探して 180 秒たち、はじめから遊んで自動セーブを上書きし、以降の起動は
                # どれも前半から読み直した）。もう resume_sec のあいだ続け、それでもロードできなければ終える
                run.resume_until = now + float(self.cfg["resume_sec"])
                self._settle_resume(f"{float(self.cfg['resume_sec']):g} 秒のうちに自分のセーブが見つからなかった")
            else:
                self._end_resume(f"{float(self.cfg['resume_sec']):g} 秒のうちにロードも本文の始まりもなかった")
        targets =[op.target for op in cands if op.target is not None and op.target.kind == "button"]
        saved = [t for t in targets if hints.saved(t)]
        run.slot_stems.update(_slot_stem(t.label) for t in saved)
        # 文字を読む前のスロットは、セーブ済みかどうか分からない。ページを送った直後に押して古いセーブをロードしないように、
        # セーブ済みと同じように扱う（文字は画面が落ち着けば読める）
        unread = {t.label for t in targets if not t.text and _slot_stem(t.label) in run.slot_stems}
        # 日時と読めないが数字の多いスロットも、セーブ済みかもしれないので押さない（SaveHints.garbled）
        unread |= {t.label for t in targets if hints.garbled(t) and _slot_stem(t.label) in run.slot_stems}
        if run.resume_until is None:
            low = float(self.cfg["saved_slot_factor"])
            labels = {t.label for t in saved} | unread
            if not labels or low == 1.0:
                return cands
            if low <= 0:
                return [op for op in cands if not _presses(op, labels)]
            return [op.scaled("saved_slot", low)
                    if op.target is not None and op.target.label in labels else op for op in cands]
        boost, low = float(self.cfg["resume_factor"]), float(self.cfg["resume_new_game_factor"])
        # ロードしても進めなかったセーブ（同じスロットに同じ文字）は選ばない。選ぶと、起動し直すたびに同じところで止まる
        # （止まった状態でセーブしたスロットを 14 回ロードし、再起動の上限で打ち切った）
        bad = {t.label for t in saved if t.label in run.bad_saves and run.bad_saves[t.label] == t.text}
        saved = [t for t in saved if t.label not in bad]
        slack = float(self.cfg["resume_stamp_slack_sec"])
        returning = run.return_wall is not None
        if returning:
            # 区間のあとに戻るあいだは、区間の前のセーブより新しいスロット（区間の間・あとにできた、話の戻ったところの
            # セーブ）を選ばない。日時の読めないスロットも選ばない
            assert run.return_wall is not None
            limit_wall = run.return_wall + slack
            later = {t.label for t in saved if (k := stamp_key(t.text)) is None or not older_than(k, limit_wall, 0.0)}
            bad |= later
            saved = [t for t in saved if t.label not in later]
        run.resume_texts = {t.label: t.text for t in saved}
        newest = newest_slots({t.label: t.text for t in saved}, time.time(), slack) or (
            set() if returning else {t.label for t in saved})
        # 選ばないセーブは、ページを送るかを決めるときは空のスロットと同じに扱う
        empty = inactive(targets, run.inactive_words, run.masked_chars) | bad
        # 文字を読めたのに日時がないスロットも、ロードするセーブではない。空を表す語（Empty）の読み違いで空と分からない
        # スロットが1つでもあると、ページを送らずに「はじめから」を押す（9 個のうち 2 個を
        # 「Emply」と読み、セーブのある 3 ページ目以降を探さなかった）
        empty |= {t.label for t in targets if t.text and not hints.saved(t)}
        paging = not saved and bool(stuck_rows(self.state, empty))
        self._note_best(saved)
        has_next = any(hints.next_page(t) for t in targets)
        # 最後のページでは、ページを送るボタンが消える。人は 1 ページ目に戻って、めくり直す（最後のページのあと、ほかの
        # ページ番号へ飛んでからめくり、区間の前のセーブのある 2 ページ目を見ないまま、17 分前のセーブをロードした）
        # 同じ名前が並ぶボタン（スロット）は、文字が「1」と読めても 1 ページ目に戻るボタンではない
        repeated = {n for n, c in Counter(t.name for t in targets).items() if c > 1}

        def turn(t: Target) -> bool:
            return hints.next_page(t) if has_next else (t.name not in repeated and hints.first_page(t))

        can_turn = any(turn(t) for t in targets)
        limit = int(self.cfg["resume_page_limit"])
        if run.resume_settled is None and run.resume_best is not None and run.resume_pages >= limit:
            # ページを送り尽くしても自分のセーブが見つからない。いま見えているページのものより、探すあいだに見た
            # いちばん新しいセーブのほうが近い
            self._settle_resume(f"{limit} 回ページを送っても自分のセーブが見つからなかった")
        if run.resume_settled is not None and run.resume_best is not None:
            label, text = run.resume_best
            if any(t.label == label and stamp_key(t.text) == stamp_key(text) for t in saved):
                newest, paging = {label}, False
            elif can_turn and run.resume_pages < run.resume_settled + limit:
                # 見えていなければ、ページを送ってそのセーブのあるページまで戻る。もう resume_page_limit 回送っても
                # 見えなければ、見えているいちばん新しいセーブでよいとする
                newest, paging = set(), True
        # 次のページも 1 ページ目に戻るボタンもなければ探せないので、見えているものでよいとする
        elif saved and can_turn and self._older_than_own_save(newest, {t.label: t.text for t in saved},
                                                              run.return_wall if returning else run.saved_wall):
            # 見えているセーブは、どれもこのランで最後にセーブしたときより古い。人は自分がどこにセーブしたかを覚えていて、
            # ほかのページを探す（22:44 に 16 番へセーブしたのに、起動し直したあと 1 ページ目の
            # 22:00 のセーブをロードし、44 分前に戻った）
            newest, paging = set(), True
        if paging:
            # ページを送って探すと決めたら、一覧の探索（台帳を埋める・向きを決めずに探す）はしない。起動し直した直後は
            # 台帳が空で、空のスロットが一覧の目標（重み list_factor）になり、ページ送りより先に選ばれる
            # （ページを送ると決めたのに、空のスロットを押す一覧の探索が 97% で選ばれ、ページを
            # 一度も送らないまま「はじめから」を押した）
            cands = [op for op in cands if op.by not in ("list", "blind")]
            # 探すあいだは、ページを送るボタンだけを押して 1 ページずつ見る。人は自分のセーブを探すとき、ページを順に
            # めくる。ほかのボタンも候補に残すと、ページ番号のボタンで飛んだり画面を出たりして、見ていないページが残る
            # （11 ページのうち、自分のセーブのある 2 ページ目だけ一度も開かないまま 180 秒たった）
            nexts = [op for op in cands
                     if op.kind == "click" and op.target is not None and op.target.kind == "button"
                     and turn(op.target)]
            if nexts:
                cands = nexts
        # いちばん新しいセーブ以外は押さない。一覧の探索（list）の重みで古いセーブを選ぶと、何章も戻る
        # （15:58 のセーブがあるのに 14:54 のセーブをロードし、5 章戻って 30 分やり直した）
        stale = ({t.label for t in saved} - newest) | unread | bad
        if returning and not run.return_load_ready:
            # ゲームの中のセーブの画面は、セーブの向きで開いていることがある。その向きでスロットを押すと、戻るセーブを
            # いまのところで上書きしてしまうので、ロードのボタン（save_hints.resume）を押すまでスロットを押さない
            stale |= {t.label for t in saved} | {t.label for t in targets if _slot_stem(t.label) in run.slot_stems}
        out = []
        for op in cands:
            if _presses(op, stale):
                continue
            t = op.target
            f = 1.0
            if t is not None and t.kind == "button":
                if t.label in newest or hints.resume(t) or (paging and turn(t)):
                    f = boost
                elif run.guard.book.role_of(t) == "new_game":
                    f = low
            out.append(op.scaled("resume", f))
        texts = {t.label: t.text for t in saved}

        def sought(label: str) -> bool:
            """探していたセーブか: 区間のあとに戻るなら区間の前のセーブ、探すのをやめたなら選んだセーブ（_settle_resume）。"""
            key = stamp_key(texts.get(label))
            if key is None:
                return False
            best = run.resume_best
            if run.resume_settled is not None and best is not None and label == best[0] and key == stamp_key(best[1]):
                return True
            return run.return_wall is not None and not older_than(key, run.return_wall, slack)

        target = {label for label in newest - unread - bad if sought(label)}
        if target and not paging:
            # 探していたセーブが見えていれば、そのスロットとロードのボタンだけを押す。人は自分のセーブを見つけたら、
            # ほかのページへ行かずにそれを押す。ほかのボタンを残すと、ページ番号のボタンでほかのページへ飛び、また探し直す
            # （区間の前のセーブが見えているページで 4 回ページ番号を押し、探すページの数を使い切って、4 時間前の
            # セーブをロードした。読み直しに 3 時間かかった）
            keep = [op for op in out if op.target is not None
                    and (op.target.label in target or hints.resume(op.target))]
            if keep:
                out = keep
        if returning and not saved and not any(hints.resume(t) for t in targets):
            # ロードのボタンが見えていなければ、セーブの画面を開いたときの開き方の最初の一歩（右クリックなど）を先に押す
            out = self._boost_route_heads(out, boost, "resume")
        return out

    def _older_than_own_save(self, newest: set[str], texts: dict[str, str | None], own: float | None) -> bool:
        """見えているいちばん新しいセーブが、このランで最後にセーブした時刻より古いか（resume_page_limit 回ページを送っても
        見つからなければ、見えているものでよいとする）。own は探すセーブの時刻（最後にセーブした時刻か、区間のあとに戻るなら
        区間の前のセーブの時刻）。"""
        run = self.run
        if own is None or not newest or run.resume_pages >= int(self.cfg["resume_page_limit"]):
            return False
        slack = float(self.cfg["resume_stamp_slack_sec"])
        keys = [k for label in newest if (k := stamp_key(texts.get(label))) is not None]
        if not keys or not all(older_than(k, own, slack) for k in keys):
            return False
        at = time.strftime("%H:%M:%S", time.localtime(own))
        what = "区間の前にセーブした" if run.return_wall is not None else "最後にセーブした"
        note = (f"続きから遊ぶとき、見えているセーブがどれも{what}時刻（{at}）より古かったので、ページを送って探した"
                f"（起動 #{self.launch}）")
        if note not in run.notes:
            run.notes.append(note)
        return True

    # --- 終了を試す前にセーブする ---

    def _saved_for_exit(self, now: float) -> bool:
        """終了ボタンを試してよいか。起動し直したら続きから遊べるように、save_before_exit_sec のうちにセーブしていなければ、
        先に save_first_sec のあいだセーブしようとする（22 分セーブしないまま終了ボタンを試し、
        起動し直したらロードするセーブがなく、はじめから遊び直した）。流れの途中（質問に答えているあいだ）は待つ。"""
        run, fresh = self.run, float(self.cfg["save_before_exit_sec"])
        if run.burst_pending is not None or run.return_wall is not None:
            # 区間の前にセーブしようとしているあいだ・区間のあとに戻るあいだは、終了を試さない（セーブしようとする時間は
            # _burst_save_timeout で数える）
            return False
        if fresh <= 0 or run.resume_until is not None:
            return True
        if run.exit_unsaved and run.flow.active is not None:
            # セーブできないまま終了を試すことにしたが、流れの途中では試さない（流れが終わるのを待つ）
            return False
        if run.saved_t is not None and now - run.saved_t <= fresh:
            return True
        if run.save_first_until is None:
            if run.flow.active is not None:
                return False
            run.save_first_until, run.save_first_checked = now + float(self.cfg["save_first_sec"]), now
            return False
        if run.flow.active is not None:
            # 流れの途中の時間は数えない。流れの操作が先に選ばれてセーブの操作は選ばれず、流れの途中で時間切れになって
            # 終了を試した（流れの外にいた一瞬に数え始め、そのあとずっと流れの途中で、一度もセーブ
            # しないまま流れの途中で終了を試し、約 2 時間前のセーブに戻った）
            run.save_first_until += now - (now if run.save_first_checked is None else run.save_first_checked)
            run.save_first_checked = now
            return False
        run.save_first_checked = now
        if now < run.save_first_until:
            return False
        run.notes.append(f"終了ボタンを試す前に {float(self.cfg['save_first_sec']):g} 秒セーブしようとしたが、セーブできなかった"
                         f"（起動 #{self.launch}。起動し直したら、はじめから遊ぶことがある）")
        run.save_first_until = None
        run.saved_t = now  # あきらめた。次の終了の間隔まで、セーブしようとしない
        run.exit_unsaved = True
        return True

    def _apply_save_first(self, cands: list[Op]) -> list[Op]:
        """セーブしようとするあいだは、セーブするボタン（save_hints.save）と、それがある画面の空きのスロット（文字で空と
        分かるもの）を先に押す。セーブするボタンが見えていなければ、前にそのボタンを見た画面の開き方（右クリックなど）を
        先に押す。一覧の台帳を埋める・一覧の目標へ向かう操作はしない（セーブしようとした 180 秒の
        大半を、本文の履歴の一覧を動かすのに使い、セーブできないまま終了を試した。起動し直したら scene の始めの自動セーブ
        まで戻った）。"""
        run, hints = self.run, self.run.save_hints
        targets = [op.target for op in cands if op.target is not None and op.target.kind == "button"]
        menus = {t.menu for t in targets if hints.save(t)}
        for menu in menus:
            route = self._route(menu)
            if route:
                run.save_routes[menu] = route
        if run.save_first_until is None:
            return cands
        if run.flow.active is not None:
            # 流れの途中は、セーブしようとする時間を数えない（_saved_for_exit）のと同じく、セーブの操作も優先しない。
            # 優先すると、流れの画面の上で反応しない右クリックを押し続け、時間も数えないので終わらない
            # （一覧の画面の上で 30 分に 329 回、45 分に 289 回、右クリックを押し続けた）
            return cands
        cands = [op for op in cands if op.by != "list"] or cands
        boost = float(self.cfg["save_first_factor"])
        if menus:
            empty = inactive([t for t in targets if t.menu in menus], run.inactive_words, run.masked_chars)
            # 見えているスロットに空きがなければ、ページを送って空きのあるページを探す（区間の前のたびにセーブするので、
            # 1 ページ目が埋まる）
            # 文字を読む前のスロットがあるあいだは、空きかどうか分からないので送らない
            unread = any(not t.text for t in targets if t.menu in menus and _slot_stem(t.label) in run.slot_stems)
            paging = not unread and not any(t.label in empty for t in targets)
            return [op.scaled("save_first", boost)
                    if op.target is not None and op.target.kind == "button" and op.target.menu in menus
                    and (hints.save(op.target) or op.target.label in empty or (paging and hints.next_page(op.target)))
                    else op for op in cands]
        return self._boost_routes(cands, boost, "save_first")

    def _boost_routes(self, cands: list[Op], boost: float, by: str) -> list[Op]:
        """セーブの画面の開き方（save_routes）の操作の重みに boost を掛ける。"""
        steps = {label for route in self.run.save_routes.values() for label in route}
        # 開き方の最初の一歩の右クリック・キーは、本文を読んでいる画面から外側の画面を開いた操作。ほかの modal な画面が
        # 手前に出ているあいだは効かないので、優先しない（設定の画面が開いたまま、右クリックを押し続けた）
        head = self.state.top_modal() is None
        out = []
        for op in cands:
            t = op.target
            # 開き方の最初の一歩が右クリック・キーなら、その操作（ボタンでない）も押しにいく
            if (t is not None and t.kind == "button" and t.label in steps) or (
                    t is None and head and op.label in steps):
                op = dataclasses.replace(op, novelty=False, by=by).scaled(by, boost)
            out.append(op)
        return out

    def _boost_route_heads(self, cands: list[Op], boost: float, by: str) -> list[Op]:
        """セーブの画面の開き方の最初の一歩のうち、ボタンでない操作（右クリック・キー）だけの重みに boost を掛ける。途中の
        ボタン（右クリックメニューのセーブなど）は、セーブの向きで開くことがあるので押しにいかない（ロードのボタンは
        save_hints.resume で押しにいく）。"""
        heads = {route[0] for route in self.run.save_routes.values() if route}
        if self.state.top_modal() is not None:
            return cands
        return [dataclasses.replace(op, novelty=False, by=by).scaled(by, boost)
                if op.target is None and op.label in heads else op for op in cands]

    # --- 巻き戻しのエッジケース（fuzz/rollback.py） ---

    def _operated(self, op: Op) -> None:
        """ハーネスが操作した。本文送りのほかは、次に前の行が出たら巻き戻しとして覚えるために控える。"""
        run = self.run
        if run.return_wall is not None and op.target is not None and op.target.kind == "button":
            # 戻るあいだに押したロードのボタン・セーブのボタンで、セーブの画面の向きを覚える（_apply_resume）
            if run.save_hints.resume(op.target):
                run.return_load_ready = True
            elif run.save_hints.save(op.target):
                run.return_load_ready = False
        step = step_of(op)
        run.last_step = (step, time.monotonic())
        if op.kind in ("advance", "skip"):
            # スキップは、キーを押し続けて _skip_read が離す操作。巻き戻しの並びに入れると、差し込むときにキーを押したまま
            # 離さない（Ctrl を押したままにし、次の → キーが Ctrl+→ になってデスクトップが切り替わり、ゲームのウィンドウが
            # 画面から消えたまま 7 時間操作できなかった）
            return
        top = self.state.top_modal()
        if op.target is not None and top is not None and op.target.menu == top.name and top.name in run.menu_opener:
            run.rollback.operated((run.menu_opener[top.name], step))  # モーダル（バックログ）を開いた操作と合わせて
        else:
            run.rollback.operated((step,))

    def _watch_rollback(self, ev: Event) -> None:
        """本文の行の順番を追い、巻き戻しを差し込むタイミングを見る。"""
        run, d = self.run, ev.data
        if ev.kind == "menu" and d.get("modal") and d.get("name") not in run.menu_opener:
            last = run.last_step
            if (last is not None and last[0][0] != "skip"
                    and time.monotonic() - last[1] <= float(self.cfg["progress_window_sec"])):
                run.menu_opener[str(d.get("name"))] = last[0]
        elif ev.kind == "menu_close":
            run.menu_opener.pop(str(d.get("name")), None)
        elif ev.kind == "line" and d.get("line_id") is not None:
            # 本文送り・スキップでない操作（バックログの巻き戻しなど）のあとに、前の行に戻った: ハーネスが巻き戻した。
            # 答えたあとなら、その答えの当たり外れは数えない。巻き戻した先が質問の行そのものだと、flow の line_seen
            # （質問より前の行に戻ったら巻き戻し）では分からない（正解を答えて先へ進んだあと、バックログで質問の行に
            # 巻き戻し、正解を外れとして試せる組み合わせをすべて試し、25 分進めなかった）
            by_harness = (run.rollback.pending is not None and run.last_step is not None
                          and run.last_step[0][0] not in ("advance", "skip"))
            if run.rollback.line(str(d["line_id"])) and by_harness and run.flow.lines_after > 0:
                run.flow.rewound("ハーネスの操作のあとに前の本文に戻った（巻き戻し）")
        elif ev.kind in ("scene", "load"):
            # 巻き戻しになったことのある操作のすぐあとに scene が変わった: バックログで前の scene に巻き戻した。
            # 戻った先は初めて見た順番では前の行と限らないので、上の行の順番では分からない（答えたあと、バックログで
            # その前に見たバッドエンドの scene に巻き戻し、ゲームのボタンで質問に戻ったのを外れとした）
            if ev.kind == "scene" and run.rollback.pending_is_rollback() and run.flow.lines_after > 0:
                run.flow.rewound("ハーネスの巻き戻しの操作のあとに別の scene に移った")
            run.rollback.jumped()

    async def _rollback_edge(self, timing: str, seq: tuple[Step, ...]) -> bool:
        """巻き戻しを差し込む。1回戻る・続けて戻る・戻ってすぐ送るを繰り返す、のどれかで。"""
        run = self.run
        pattern = run.rng.choice(list(PATTERNS))
        times = 1 if pattern == "single" else run.rng.randint(2, max(2, int(self.cfg["rollback_repeat_max"])))
        before = run.rollback.rewinds
        sent = 0
        for _ in range(times):
            if self._exiting or not await self._replay(seq, timing):
                break
            sent += 1
            if pattern == "bounce":
                await self._do(Op("advance", irregular=True), trigger=f"rollback:{timing}")
        if not sent:
            return False
        await asyncio.sleep(float(self.cfg["rollback_check_sec"]))
        rewound = run.rollback.rewinds > before
        if not rewound:
            run.rollback_dead[timing] += 1
        self.publish(Event("harness", "rollback_edge", {
            "timing": timing, "pattern": pattern, "times": sent, "ops": describe(seq), "rewound": rewound,
        }, self.launch))
        return True

    async def _replay(self, seq: tuple[Step, ...], timing: str) -> bool:
        """覚えた巻き戻しの操作の並びを行う。ボタンは同じ名前のもの（バックログの別の行でもよい）を、出るまで少し待って押す。"""
        for kind, arg in seq:
            if arg is not None and "/" in arg:
                wait_until = time.monotonic() + float(self.cfg["rollback_menu_wait_sec"])
                found: list[Target] = []
                while True:
                    found = [t for t in self.state.targets() if t.label.split("#", 1)[0] == arg]
                    if found or time.monotonic() >= wait_until:
                        break
                    await asyncio.sleep(0.05)
                if not found:
                    return False
                op = Op(kind, self.run.rng.choice(found), irregular=True)
            else:
                value: str | int | None = int(arg) if arg is not None and arg.isdigit() else arg
                op = Op(kind, arg=value, irregular=True)
            if not await self._do(op, trigger=f"rollback:{timing}"):
                return False
        return True

    # --- 再起動の前に抜け出す ---

    def recover(self, rule: str, on_fail: Callable[[], None]) -> bool:
        """S-02 / S-03 / S-06 のとき、再起動する前に、抜け出す操作を recover_ops 回まで試す。試せないときは False。"""
        if rule not in RECOVERABLE:
            return False
        if int(self.cfg["recover_ops"]) <= 0 or self._exiting:
            self._blame_resume_save(rule)
            return False

        def fail() -> None:
            self._blame_resume_save(rule)
            on_fail()

        if self._recovery is None:
            self._recovery = {
                "rule": rule, "left": int(self.cfg["recover_ops"]), "since": self.state.last_progress_t,
                "ops": [], "on_fail": fail,
            }
        return True

    def _blame_resume_save(self, rule: str) -> None:
        """続きから遊ぶためにロードしたあと、本文が1行も出ないまま進めなくなって再起動するなら、そのセーブを覚えて、
        このランで続きから遊ぶときに選ばない。"""
        run = self.run
        if run.resume_load is None:
            return
        label, text = run.resume_load
        run.resume_load = None
        run.bad_saves[label] = text
        # このランで最後にセーブしたのがこのセーブなら、ほかのページに自分のセーブを探しに行かない
        key = stamp_key(text)
        if run.saved_wall is not None and key is not None and \
                not older_than(key, run.saved_wall, float(self.cfg["resume_stamp_slack_sec"])):
            run.saved_wall = None
        run.notes.append(f"続きから遊ぶためにロードしたセーブ（{label}「{text}」）のあと、本文が出ないまま {rule} で"
                         f"再起動するので、このランでは続きから遊ぶときにこのセーブを選ばない（起動 #{self.launch}）")
        self.publish(Event("harness", "bad_save", {"label": label, "text": text, "rule": rule}, self.launch))

    async def _recover_step(self) -> None:
        r = self._recovery
        assert r is not None
        if self.state.last_progress_t != r["since"]:
            # 本文・scene・選択肢が来た。抜け出せたので再起動しない
            self._recovery = None
            ops = " → ".join(f"`{o}`" for o in r["ops"]) or "（操作なし）"
            self.run.notes.append(f"{r['rule']} のあと、{ops} で抜け出せたので、再起動しなかった（起動 #{self.launch}）")
            self.publish(Event("harness", "recovered", {"rule": r["rule"], "ops": r["ops"]}, self.launch))
            return
        if r["left"] <= 0:
            self._recovery = None
            ops = " → ".join(f"`{o}`" for o in r["ops"])
            self.run.notes.append(f"{r['rule']} のあと、{ops} を試しても抜け出せなかったので、再起動した（起動 #{self.launch}）")
            self.publish(Event("harness", "recover_failed", {"rule": r["rule"], "ops": r["ops"]}, self.launch))
            r["on_fail"]()
            return
        # 押せるもの（ガードに従う）と、Esc・右クリック・本文送りを、同じ重みで順に試す。同じ名前のボタン（一覧の項目）は
        # まとめて 1 つに数える（53 個の項目と同じ重みにしたので、試した 8 回がすべて項目で、Esc を一度も押さずに再起動した）
        allow_exit = False
        cands = normal_candidates(self.state, self.run.guard, self.cfg["weights"], allow_exit, None, None)
        cands += [Op("key", arg="esc", by="recover"), Op("right_click", by="recover"), Op("advance", by="recover")]
        toggle = self._toggle_op("recover")
        if toggle is not None:
            cands.append(toggle)
        seen: dict[str, Op] = {}
        for op in cands:
            if op.kind in ("click", "key", "right_click", "advance", "drag", "wheel_down", "wheel_up"):
                group = op.label.split("#", 1)[0] if op.target is not None else None
                seen.setdefault(op.label, dataclasses.replace(op, weight=1.0, novelty=True, group=group, by="recover", why=()))
        key = "recover:" + state_key(self.state)
        op = self.run.decider.choose(key, list(seen.values()))
        if op is None:
            r["left"] = 0
            return
        r["left"] -= 1
        r["ops"].append(op.label)
        await self._normal(op, key, False)

    def _stuck_escape(self, cands: list[Op], now: float) -> list[Op]:
        """新しい本文・scene・選択肢が stuck_escape_sec 来なければ、いまの画面のイレギュラー操作でだけ押すボタンを、
        区間ごとに 1 つずつ 1 回押す（ほかの候補より先に）。

        役割を見誤ったボタン（先へ進むボタンをタイトルへ戻るボタンと確定した）しか先へ進む道がないと、通常のプレイでは
        そのボタンをほとんど押さず、同じ画面で 5 時間進めなかった。本当にタイトルへ戻るボタンなら、タイトルから続きを遊ぶ。
        """
        sec = float(self.cfg["stuck_escape_sec"])
        since = self.state.last_progress_t
        if sec <= 0 or since is None or now - since < sec or self.run.burst is not None or self._exiting:
            return cands
        if since != self._escape_since:
            self._escape_since, self._escape_pressed = since, set()
        guard = self.run.guard
        extra = [Op("click", t, by="stuck", why=(("stuck", round(now - since)),)) for t in self.state.targets()
                 if not t.locked and t.label not in self._escape_pressed and guard.kind_of(t) == "irregular_only"]
        return extra or cands

    def _exit_interval(self) -> float:
        """expect_exit のボタンを押す間隔。exit_min_interval_sec か、長いランではランの長さの exit_interval_ratio 倍。"""
        return max(float(self.cfg["exit_min_interval_sec"]),
                   self.run.run_sec * float(self.cfg.get("exit_interval_ratio", 0.0)))

    # --- 一覧の台帳と目標（fuzz/listing.py） ---

    def _sync_lists(self) -> None:
        """台帳をいまの画面に合わせる。閉じた画面の台帳を events.jsonl に残し、閉じた寄り道を忘れる。"""
        run = self.run
        for name in [n for n in run.opened_by if n not in self.state.menus]:
            del run.opened_by[name]  # 閉じた
            run.restored_idle.discard(name)
            run.opened_press.pop(name, None)
        for name in [n for n in run.opened_via if n not in self.state.menus]:
            del run.opened_via[name]
        for menu in run.ledger.closed(set(self.state.menus)):
            for label in [k for k in run.quiet_seen if k.split("/", 1)[0] == menu]:
                del run.quiet_seen[label]
            records = run.ledger.records(menu)
            if records:
                self.publish(Event("harness", "listing", {"menu": menu, "items": records}, self.launch))
        self._rows = {r.key: r for r in run.ledger.sync(self.state, run.masked_chars)}
        self._check_moving()

    def _check_moving(self) -> None:
        """目標へ向かって動かしたあと、目標が表示範囲に近づいたかを見る。近づかなかった手段は後回しにし、どの手段でも
        続けて list_move_give_up 回近づかなければ、目標に届かないとして、その画面を閉じるまで目標から外す。"""
        if self._moving is None:
            return
        run = self.run
        key, label, how, before = self._moving
        self._moving = None
        row, goal, item = self._rows.get(key), run.ledger.goals.get(key), run.ledger.items.get(label)
        if row is None or goal is None or goal.label != label or item is None:
            return
        now = distance(item.rect, row.view)
        goal.dist = now
        if now < before - 1e-3 or self._visible(label):
            goal.misses = 0
            run.ledger.dead.pop((row.menu, how), None)
            return
        goal.misses += 1
        run.ledger.dead[(row.menu, how)] += 1
        if self._keyless_list(row.menu, how):
            goal.misses = 0  # 方向キーで近づかなかった回数は、ホイール・ドラッグで試す回数に入れない
            return
        if goal.misses >= int(self.cfg["list_move_give_up"]):
            run.ledger.unreachable.add(label)
            del run.ledger.goals[key]
            run.ledger.filling.discard(key)
            self._note_search(row.menu, f"`{row.key}` の一覧で、目標の `{label}` へ {goal.misses} 回動かしても近づかなかった"
                                        "ので、届かないとして、ほかの項目を目標にした", final=False, tag="unreachable")

    def _visible(self, label: str) -> bool:
        menu = self.state.menus.get(label.split("/", 1)[0])
        return menu is not None and any(b.label == label and b.visible for b in menu.buttons)

    def _list_pressed(self, label: str, responded: bool) -> None:
        """押した結果を台帳に書き、押した項目が目標なら、次の目標を決め直す。"""
        run = self.run
        # 押して反応したことのあるもの（前のランで先へ進んだものも）は、続けて answered_miss_limit 回反応しなければ押せない。
        # 一度も反応したことのないものは、1回で押せないとする（_quiet と同じ）
        known = label in run.answered or label in run.experience.progressed_targets()
        limit = int(self.cfg["answered_miss_limit"]) if known else 1
        run.ledger.pressed(label, responded, run.miss_streak[label], limit)
        self._drop_list_goal(label)

    def _drop_list_goal(self, label: str) -> None:
        """押した項目が一覧の目標なら外す（次の目標は _list_ops で決め直す）。"""
        goals = self.run.ledger.goals
        for key, goal in list(goals.items()):
            if goal.label == label:
                del goals[key]

    def _list_ops(self, cands: list[Op]) -> list[Op]:
        """流れの外で、一覧ごとに目標を決め、そこへ向かう操作（DESIGN.md §9「一覧の台帳と目標」）。

        目標の決め方（上から順に、当てはまったもの）:
        1. 前は暗かったのに明るくなった（新しくアンロックされた）項目があれば、それを押しにいく
        2. 画面を開いてからまだ見えていない項目があれば、台帳を埋める（いちばん近いものを見えるところまで動かす。押さない）
        3. ハーネスがボタンで開いた寄り道の画面なら、目標を持たない（押せるものがないのが正常なこともあるため）
        4. ゲームが開いた画面で、見えている項目に押せそうなもの（押せた、または見た目で押せそうな未確認）がなければ、
           画面の外の押せたもの → 見た目で押せそうな未確認 → 未確認、の順にいちばん近いものを押しにいく
        矩形が来ず、ページ送りのボタンも見つからない一覧（画面の外の項目がない）で、ゲームが開いた画面の見えている項目が
        どれも押せないときだけ、向きを決めずにすべての向きへ動かして探す（blind_search_limit 回まで）。"""
        run = self.run
        self._sync_lists()
        self._blind, self._list_row = {}, {}
        quiet = self._quiet() | run.silent
        ops: list[Op] = []
        for key, row in self._rows.items():
            goal = self._pick_goal(row, quiet)
            if goal is None:
                run.ledger.goals.pop(key, None)
                continue
            ops += self._toward(row, goal, "list", run.ledger.goals[key].purpose)
        offscreen = {r.menu for r in self._rows.values() if any(not self._visible(label) for label in r.labels)}
        for menu, _name, point in stuck_rows(self.state, quiet):
            if menu in offscreen or menu in run.opened_by:
                continue
            if run.blind_tries[menu] >= int(self.cfg["blind_search_limit"]):
                self._note_search(menu, f"`{menu}` はゲームが開いた画面で、見えている項目がどれも押せず、すべての向きへ"
                                        f"{run.blind_tries[menu]} 回動かしても押せるものが見つからなかった（進めない可能性がある）")
                continue
            self._note_search(menu, f"`{menu}` はゲームが開いた画面で、見えている項目がどれも押せず、画面の外の項目も"
                                    "分からないので、すべての向きへ動かして押せるものを探した", final=False)
            w = float(self.cfg["weights"]["click"]) * run.screen_weights.get(menu, 1.0)
            for op in blind_candidates(point, w):
                ops.append(op)
                self._blind.setdefault(op.label, []).append(menu)
        return ops

    def _pick_goal(self, row: Row, quiet: set[str]) -> str | None:
        """流れの外での、一覧の目標（_list_ops の 1〜4）。決めたら ledger.goals に置く（同じ目標なら近づき具合を引き継ぐ）。"""
        run, ledger = self.run, self.run.ledger
        usable = [label for label in row.labels if label not in ledger.unreachable
                  and ledger.items[label].status not in (NO, "masked")]
        bright = [label for label in usable if label in run.newly_bright]
        unshown = ledger.unshown(row)
        cur = ledger.goals.get(row.key)
        keep = cur.label if cur is not None and cur.by == "list" else None
        if keep in usable and cur is not None and cur.purpose == "pick" and keep not in run.silent:
            return keep  # 押しにいっている途中の目標は、押すまで続ける（見えて押せるようになったら押す）
        # いまの目標が同じ組にあれば続ける（近さで入れ替えると、逆の向きへ動かして行き来する）
        label, purpose = (keep if keep in bright else ledger.nearest(row, bright)), "pick"
        if label is None and keep in unshown:
            label, purpose = keep, "fill"  # 見にいっている途中の項目を続ける
        if label is None and unshown:
            label, purpose = ledger.nearest(row, unshown), "fill"
        self._note_fill(row, label is not None and purpose == "fill")
        if label is None and row.menu in run.opened_by:
            self._note_search(row.menu, f"`{row.menu}` は `{run.opened_by[row.menu]}` で開いた寄り道の画面なので、台帳を"
                                        "埋めたら目標を持たない（押せるものがないのが正常なこともあるため）", tag="detour")
        if label is None and row.menu not in run.opened_by:
            visible = [lb for lb in usable if self._visible(lb)]
            if not any(ledger.items[lb].status == OK or lb not in quiet for lb in visible):
                hidden = [lb for lb in usable if not self._visible(lb)]
                for group in ([lb for lb in hidden if ledger.items[lb].status == OK],
                              [lb for lb in hidden if lb not in quiet],
                              [lb for lb in usable if ledger.items[lb].status == UNKNOWN and lb not in run.silent]):
                    # いまの目標が同じ組にあれば続ける（近さで入れ替えると、逆の向きへ動かして行き来する）
                    label = keep if keep in group else ledger.nearest(row, group)
                    if label is not None:
                        break
                if label is None:
                    self._note_search(row.menu, f"`{row.menu}` はゲームが開いた画面だが、`{row.key}` の一覧に押せるものが"
                                                "見つからなかった（進めない可能性がある）", tag="nothing")
        if label is None:
            return None
        goal = ledger.goals.get(row.key)
        if goal is None or goal.label != label:
            ledger.goals[row.key] = Goal(label, purpose, "list", distance(ledger.items[label].rect, row.view))
        return label

    def _note_fill(self, row: Row, filling: bool) -> None:
        """台帳を埋め始めた・埋め終えたことを「ハーネスの記録」に書く（画面ごとに1回ずつ）。"""
        ledger = self.run.ledger
        if filling and row.key not in ledger.filling:
            ledger.filling.add(row.key)
            self._note_search(row.menu, f"`{row.key}` の一覧で、見えていない項目を見にいき、台帳を埋め始めた",
                              final=False, tag="fill")
        elif not filling and row.key in ledger.filling and not ledger.unshown(row):
            ledger.filling.discard(row.key)
            self._note_search(row.menu, f"`{row.key}` の一覧の台帳を埋め終えた（{len(row.labels)} 項目）", tag="fill")

    def _keyless_list(self, menu: str, how: str) -> bool:
        """一覧の目標へ方向キーで動かしても、続けて list_key_give_up 回近づかなかったら、その画面は以後ホイール・ドラッグで
        動かす（一覧が開いた直後はどの項目にもフォーカスがなく、方向キーでは一覧が動かなかった。
        キーボード中心ではホイール・ドラッグを入れないので、画面の外にある質問の正解の項目に届かず、別の項目で答えた）。
        いま画面を keyless_lists に入れたら True。"""
        style = self.run.input_style
        if not how.startswith("key ") or menu in style.keyless_lists:
            return False
        if self.run.ledger.dead[(menu, how)] < int(self.cfg["list_key_give_up"]):
            return False
        style.keyless_lists.add(menu)
        self.run.notes.append(f"`{menu}` の一覧は、方向キー（{how.split(' ', 1)[1]}）で {self.run.ledger.dead[(menu, how)]} 回"
                              f"動かしても目標が近づかなかったので、以後ホイール・ドラッグで動かす（起動 #{self.launch}。"
                              "キーボードで遊ぶ人が一覧の先を見られないかもしれない）")
        return True

    def _toward(self, row: Row, label: str, by: str, purpose: str | None = None) -> list[Op]:
        """目標へ向かう操作。見えていて押せるなら押し（押すのが目的のとき）、見えていなければ向きを計算してそちらへ動かす。
        流れの目標（by が flow）を押す操作は、_apply_flow が手順のボタンとして重みを付けるので、ここでは出さない。"""
        run, ledger = self.run, self.run.ledger
        goal = ledger.goals.get(row.key)
        if purpose is None:
            purpose = goal.purpose if goal is not None and goal.label == label else "pick"
        if goal is None or goal.label != label or goal.by != by or goal.purpose != purpose:
            goal = ledger.goals[row.key] = Goal(label, purpose, by, distance(ledger.items[label].rect, row.view))
        factor = float(self.cfg["list_factor"])
        w = float(self.cfg["weights"]["click"]) * run.screen_weights.get(row.menu, 1.0)
        if self._visible(label):
            if goal.purpose == "fill" or by == "flow":
                return []  # 見えた（文字は画面が落ち着いたときに読む）。流れの目標は _apply_flow が押す
            menu = self.state.menus[row.menu]
            t = next(b for b in menu.buttons if b.label == label)
            op = Op("click", t, weight=w, group="list", by="list", goal=label).scaled("list", factor)
            self._list_row[op.label] = row.key
            return [op]
        d = direction(ledger.items[label].rect, row.view)
        if d is None:
            return []
        low = float(self.cfg["no_response_factor"])
        keyless = row.menu in run.input_style.keyless_lists
        out = []
        for op in moves(row, d, w, label, by):
            if keyless:
                if op.kind == "key":
                    continue  # 方向キーでは動かなかった画面
                op = dataclasses.replace(op, mouse_needed=True)
            op = op.scaled("list", factor).scaled("list_dead", low ** ledger.dead[(row.menu, op.label)])
            self._list_row[op.label] = row.key
            out.append(op)
        return out

    def _one_mover(self, cands: list[Op]) -> list[Op]:
        """目標を持っている一覧があれば、その画面を動かすほかの操作（モーダルでいつも試すドラッグ・ホイール・方向キー）を
        候補に入れない（目標と逆の向きへ動かして打ち消し合わないように）。Enter は動かす操作ではないので残す。
        目標を押す操作がある一覧の、ほかの項目を押す操作（ふだんの重み）はそのまま残す。"""
        if not any(op.goal is not None and op.target is None for op in cands):
            return cands
        return [op for op in cands if op.group != "move" or op.label == "key enter"]

    def _forget_progress(self, why: str) -> None:
        """ゲームの進み具合が入れ替わった（起動し直した、流れの外でセーブをロードした）。"""
        self.run.flow.forget_reveals(why)
        self._forget_ledger(why)

    def _forget_ledger(self, why: str) -> None:
        """ゲームの進み具合が入れ替わった（起動し直した、タイトルに戻った、流れの外でセーブをロードした）。一覧の台帳の
        中身を忘れ、progress_reset を出す（S-05 は、前に反応したボタンを数え直す。はじめから遊び直すと、前に開けた
        思い出がまたロックされ、押しても反応しないのが正しい）。"""
        self.publish(Event("harness", "progress_reset", {"why": why}, self.launch))
        n = self.run.ledger.forget_progress()
        if n:
            self.publish(Event("harness", "listing_reset", {"why": why, "items": n}, self.launch))

    def _note_search(self, menu: str, text: str, final: bool = True, tag: str = "") -> None:
        """探し方を「ハーネスの記録」に書く。menu・行動（tag）ごとに、始めたときと終えたときの1回ずつ。"""
        key = f"{menu}:{tag}:{'end' if final else 'start'}"
        if key in self.run.search_noted:
            return
        self.run.search_noted.add(key)
        self.run.notes.append(f"{text}（起動 #{self.launch}）")

    def _trusted(self) -> set[str]:
        """押して反応したことのあるボタン（このランで反応した、前のランまでに押して先へ進んだ）のうち、続けて反応しなかった
        回数が answered_miss_limit 未満のもの。1回反応しなかっただけでは、反応しないボタンとして後回しにしない。

        続けて何度も反応しなければ、いまは押せない（ゲームの進み具合が変わって、開示済みだった思い出がロックされているなど）
        として、ほかのボタンと同じに後回しにする（前に押して読めた思い出のサムネが、起動し直してロード
        したあとはロックされていて、反応しないのに約 7 分で 227 回押し続けた）。"""
        run = self.run
        limit = int(self.cfg["answered_miss_limit"])
        return {label for label in run.answered | run.experience.progressed_targets()
                if run.miss_streak[label] < limit}

    def _menu_buttons(self, menu: str) -> tuple[str, ...] | None:
        """その画面の見えているボタンの並び（label）。画面が出ていなければ None。"""
        m = self.state.menus.get(menu)
        return tuple(b.label for b in m.visible_buttons) if m is not None else None

    def _expected_silent(self, t: Target | None) -> str | None:
        """押しても反応しないのが正しい押下か。プロファイルの silent に書いたボタンは profile、押すと設定の値だけが
        変わるボタンで、その値がもう選ばれているときは already_set、ページ・タブのボタンで、押したときに出たページが
        もう出ているときは already_shown。押すのはやめない（作用しないことを確かめる）。"""
        if t is None or t.kind != "button":
            return None
        if t.key in self.run.silent_spec:
            return "profile"
        effect = self.run.setting_effects.get(t.label)
        now = self.state.settings or {}
        if effect and all(now.get(k) == v for k, v in effect.items()):
            return "already_set"
        shown = self.run.switch_lists.get(t.label)
        if shown is not None and self._menu_buttons(t.menu) == shown:
            return "already_shown"
        view = self.run.switch_views.get(t.label)
        if view:
            texts = {k: v for k, v in self.state.read_text.items() if k in view}
            # 比べられる文字が 2 つ未満なら決めない（1 つだけでは、読み取りの揺れと区別できない）
            if len(texts) >= 2 and not text_changed(view, texts, float(self.cfg["response_text_change_ratio"])):
                return "already_shown"
        return None

    def _confirm_silent(self, reason: str, t: Target) -> None:
        run = self.run
        run.expected_silent[(reason, t.label)] += 1
        if run.expected_silent[(reason, t.label)] > 1:
            return
        if reason == "profile":
            why = "プロファイルの silent に書いてある"
        elif reason == "already_shown":
            why = "押すと出るページ（ほかのボタンの文字か並び）がもう出ていた"
        else:
            why = ("押すと選ばれる設定の値（" + "、".join(f"{k}={v}" for k, v in run.setting_effects[t.label].items())
                   + "）がもう選ばれていた")
        run.notes.append(f"`{t.label}` は{why}ので、押して作用しないことを確かめた（反応しなくても検出しない。"
                         f"起動 #{self.launch}）")

    def _quiet(self) -> set[str]:
        """押しても反応しないと見込んでいるボタン（暗い、文字で空と分かる、押しても一度も反応しなかったもの・それと
        同じ見た目のもの）の label。一度も反応しなかったボタンは S-05 の対象でないので、押し直しても待つ時間は短くてよい。"""
        # 前のランまでに押して先へ進んだボタン（タイトルの「はじめから」など）は、1回反応しなかっただけでは後回しにしない
        # （画面が切り替わる途中に押して反応しなかったなど。起動直後に「はじめから」を1回押して反応せず、
        # 以後ほとんど押さずに、設定やロード画面の開け閉めを 4 分続けた）
        silent = self.run.silent - self._trusted()
        return (self._dim | self._locked_alike() | silent
                | inactive(self.state.targets(), self.run.inactive_words, self.run.masked_chars))

    def _verify_behind(self, target: Target, responded: bool) -> None:
        """後ろに下がったとみなした画面があるあいだに手前のものを押した結果で、見た目での判定を確かめる。続けて
        behind_verify_misses 回反応がなければ、その画面は実は手前で入力を受けていた（開いている途中で測った、など）として
        判定を取り消す。押しても画面が変わらないと測り直すきっかけもないので、押した結果で直す。"""
        run, state = self.run, self.state
        run.behind_refuted &= set(state.menus)
        behind = {name for name in state.behind if name in state.menus and name != target.menu}
        if not behind or responded:
            run.behind_miss = 0
            return
        run.behind_miss += 1
        if run.behind_miss < int(self.cfg["behind_verify_misses"]):
            return
        run.behind_miss = 0
        run.behind_refuted |= behind
        state.behind -= behind
        run.notes.append(
            f"{'・'.join(f'`{m}`' for m in sorted(behind))} を見た目から後ろに下がったとみなしたが、手前のものを続けて "
            f"{self.cfg['behind_verify_misses']} 回押しても反応がなかったので、手前で入力を受けているとして判定を取り消した"
            f"（起動 #{self.launch}）"
        )

    def _judge_behind(self, measured: dict[str, Values], rects: dict[str, Rect]) -> None:
        """画面の見た目から、後ろに下がった画面を判定する。

        人は、ボタンの位置は変わらないのに見た目がまとめて変わった（暗幕がかかって暗くなった、別のパネルが重なった）
        画面を「後ろに下がった」とみなし、手前に出てきたものから次の操作を探す。ハーネスも、手前にあったときに測った
        明るさ（位置ごと）と比べ、同じ位置のボタンのうち behind_share 以上が、同じような明るさでなくなった（behind_ratio /
        behind_min_gap で判定）画面を後ろに下がったとし、押す候補から外す。見た目が元に戻れば、手前に戻ったとする。
        同じ位置で比べられるボタンが3つに満たないときは、前の判定を残す。手前に出てきたもの（ほかの画面の見えている
        ボタン・選択肢）がなければ、後ろに下がったとはしない（背景が動いて半透明のボタンの見た目が変わっただけのときに、
        押せるものがなくならないように）。"""
        run = self.run
        ratio, gap = float(self.cfg["behind_ratio"]), float(self.cfg["behind_min_gap"])
        share = float(self.cfg["behind_share"])
        compared: Counter[str] = Counter()
        changed: Counter[str] = Counter()
        by_menu: dict[str, dict[str, tuple[float, float]]] = {}
        for gkey, values in measured.items():
            menu = gkey.split("/", 1)[0]
            for label, v in values.items():
                by_menu.setdefault(menu, {})[label] = v
                base = run.look_base.get(label)
                if base is None or not _same_place(base[0], rects[label], float(self.cfg["behind_move_ratio"])):
                    continue  # 手前にあったときに、同じ位置で測っていない（スクロールした）
                compared[menu] += 1
                changed[menu] += not alike(v, base[1], ratio, gap)
        run.behind_refuted &= set(self.state.menus)
        behind = {name for name in self.state.behind if name in self.state.menus}
        for menu, values in by_menu.items():
            ahead = bool(self.state.choices) or any(
                m.visible_buttons for name, m in self.state.menus.items() if name != menu and name not in behind
            )
            if compared[menu] >= 3:
                if menu in run.behind_refuted:
                    behind.discard(menu)  # 押した結果で、手前にあると分かっている（閉じるまで）
                elif changed[menu] / compared[menu] >= share and ahead:
                    if menu not in behind and menu not in run.behind_noted:
                        run.behind_noted.add(menu)
                        run.notes.append(
                            f"`{menu}` のボタンが、位置は変わらないのに見た目がまとめて変わった（{changed[menu]}/"
                            f"{compared[menu]} 個。暗くなった・ほかのものが重なった）ので、後ろに下がったとみなし、"
                            f"手前に出てきた画面を操作した（起動 #{self.launch}）"
                        )
                    behind.add(menu)
                else:
                    behind.discard(menu)
            if menu not in behind:
                for label, v in values.items():
                    run.look_base[label] = (rects[label], v)
        self.state.behind = behind

    def _note_silent(self, t: Target, responded: bool) -> None:
        """押した結果で、反応しなかったときの見た目と文字を覚える（反応したら忘れる）。"""
        run = self.run
        if responded:
            run.silent_look.pop(t.label, None)
            run.silent_letters.pop(t.label, None)
            return
        look = next((values[t.label] for values in self._values.values() if t.label in values), None)
        if look is not None:
            old = run.silent_look.get(t.label)
            run.silent_look[t.label] = look if old is None else (max(old[0], look[0]), max(old[1], look[1]))
        item = run.ledger.items.get(t.label)
        text = t.text or (item.text if item is not None else None)
        run.silent_letters[t.label] = max(run.silent_letters.get(t.label, 0), letters(text, run.masked_chars))

    def _revive_by_look(self, values: Values) -> None:
        """反応しなかったボタンが、反応しなかったあとに見たいちばん明るい見た目より、はっきり明るくなったら開示されたとみなす。
        そうでなければ、いちばん明るい見た目を更新する（後ろの絵の揺れで少しずつ明るく見えても、何度も戻さないように）。"""
        run = self.run
        ratio, gap = float(self.cfg["dim_ratio"]), float(self.cfg["dim_min_gap"])
        for label, v in values.items():
            if label not in run.silent:
                continue
            old = run.silent_look.get(label)
            if old is not None and brighter(v, old, ratio, gap):
                self._revive(label, f"明るくなった（{old[1]:.2f} → {v[1]:.2f}）")
            else:
                run.silent_look[label] = v if old is None else (max(old[0], v[0]), max(old[1], v[1]))

    def _revive_by_text(self) -> None:
        """反応しなかったボタンの、画面から読める文字が増えた（「？？？」が題名になった）ら開示されたとみなす。"""
        run = self.run
        need = int(self.cfg["revive_letters"])
        for t in self.state.targets():
            if t.kind != "button" or t.label not in run.silent or not t.text:
                continue
            n = letters(t.text, run.masked_chars)
            before = run.silent_letters.get(t.label, 0)
            # 伏せ字の文字が残っていれば、まだ開示されていない（後ろの本文を一緒に読んだだけ）
            if n - before >= need and not any(c in run.masked_chars for c in t.text):
                self._revive(t.label, f"文字が読めるようになった（「{t.text}」）")

    def _revive(self, label: str, why: str) -> None:
        """押しても反応しなかったボタンが、そのあと開示された。反応しないボタンから外し、押せるかを未確認に戻して、
        流れの候補・一覧の目標に入れ直す（開示前に押して反応しなかった思い出「No.012」が、
        質問の時点では開示されていたのに候補から外れたままで、「試せる組み合わせをすべて試した」で止まった）。"""
        run = self.run
        run.silent.discard(label)
        run.silent_look.pop(label, None)
        run.silent_letters.pop(label, None)
        run.miss_streak.pop(label, None)
        item = run.ledger.items.get(label)
        if item is not None and item.status == NO:
            item.status = UNKNOWN
        run.ledger.unreachable.discard(label)
        if label not in run.revived_noted:
            run.revived_noted.add(label)
            run.notes.append(f"`{label}` は押しても反応しなかったが、そのあと{why}ので、開示されたとみなして"
                             f"押せるものに戻した（起動 #{self.launch}）")

    def _locked_alike(self) -> set[str]:
        """押しても反応しなかったボタンと同じような明るさのボタン。人が1つ押してみて「この見た目は開示されていない」と
        覚え、同じ見た目のものは押さずに、ほかを探しにいくように。

        比べる相手は、同じ画像に写っている、反応しなかったボタン。写っていなければ、その並びで最後に反応しなかった
        ボタンを測ったときの明るさ（同じ画面の同じ並びなので、後ろの絵はほぼ変わらない）。"""
        run = self.run
        ratio, gap = float(self.cfg["dim_ratio"]), float(self.cfg["dim_min_gap"])
        out: set[str] = set()
        for gkey, values in self._values.items():
            refs = [v for label, v in values.items() if label in run.silent]
            if not refs and gkey in run.locked_look:
                refs = [run.locked_look[gkey]]
            if not refs:
                continue
            alikes = {
                label for label, v in values.items()
                if label not in run.silent and any(alike(v, r, ratio, gap) for r in refs)
            }
            if alikes and gkey not in run.locked_noted:
                run.locked_noted.add(gkey)
                run.notes.append(
                    f"`{gkey}` の並びで、押しても反応しなかったボタンと同じ見た目のもの（{len(alikes)} 個）も押せないと"
                    f"みなし、押さずにほかを探した（起動 #{self.launch}）"
                )
            out |= alikes
        return out

    def _factors(self) -> dict[str, float]:
        """ボタン（label）ごとに、押す重みに掛けるもの。"""
        out: dict[str, float] = {}
        low = float(self.cfg["dim_factor"])
        for label in self._quiet():
            out[label] = low
        return out

    async def _look(self) -> None:
        """画面が落ち着いたら、同じ種類に見えるボタンの並びの明るさを比べ、暗いものを覚える（押す順番を後回しにする）。

        比べる相手は、同じときに撮った画像の中の、同じ並びでいちばん明るいもの。ランのあいだに見たいちばん明るいものとは
        比べない（半透明の UI は後ろの絵で明るさが変わり、別のときに撮ったものとは比べられないため）。
        前は暗かったのに、ほかに暗いものが残っている並びで明るくなったボタン（新しくアンロックされたもの）は、ランで1回だけ先に押す。
        """
        self._dim, self._disabled, self._values = set(), set(), {}
        # 後ろに下がったと判定した画面のボタンも測る（手前に戻ってきたかを見るため）
        targets = self.state.targets() + [
            b for name in sorted(self.state.behind) if name in self.state.menus
            for b in self.state.menus[name].visible_buttons
        ]
        run = self.run
        looks = float(self.cfg["dim_factor"]) < 1 and bool(groups(targets))  # 同じ種類に見えるボタンが並んでいる
        reading = bool(self.cfg["read_text"]) and not run.read_off
        if not looks and not (reading and unread(self.state.targets(), run.read_done)):
            return
        try:
            shot = await asyncio.to_thread(self.pointer.capture, float(self.cfg["hover_wait_sec"]))
        except PointerError:
            return
        finally:
            self._drain_fits()
        if shot is None:
            # 画面収録の権限がないなど。見た目なしで続ける
            if not run.shot_failed:
                run.shot_failed = True
                run.notes.append(f"画面を撮れなかった（画面収録の権限がないなど）ので、ボタンの見た目（明るさ・半透明・文字）で"
                                 f"押せるかを推定できなかった。押して確かめた（起動 #{self.launch}）")
            return
        self.look_shot = shot
        measured = measure(targets, shot) if looks else {}
        if reading:
            await self._read_text(shot, measured)
            self._revive_by_text()
        if not looks:
            return
        record: dict[str, Any] = {}
        texts = {t.label: t.text for t in targets if t.text}
        self._judge_behind(measured, {t.label: t.rect for t in targets})
        for gkey, values in measured.items():
            if gkey.split("/", 1)[0] in self.state.behind:
                continue  # 後ろの画面は、手前の画面の影で暗く見えるので、暗い・明るいを判定しない
            ref = brightest(values)
            dk = dark(values, ref, float(self.cfg["dim_ratio"]), float(self.cfg["dim_min_gap"]))
            fade: dict[str, str] = {}
            if not dk:
                # 明るさでは差がない。押せないときのほかの一般的な見せ方（半透明・灰色）をしているものを、暗いものと同じに扱う
                fade = disabled_looks(targets, list(values), shot, float(self.cfg["fade_ratio"]),
                                      float(self.cfg["grey_ratio"]), float(self.cfg["fade_min_gap"]))
                dk = set(fade)
            dk = self._by_text(gkey, values, dk, texts)
            # 測った回数を数える（Counter.update に辞書を渡すと値を回数として足すので、ボタンの名前だけを渡す）
            run.look_seen.update(values.keys())
            run.look_faded.update(fade.keys())
            run.look_groups.setdefault(gkey, set()).update(values)
            if dk:
                run.look_split.add(gkey)
            self._dim |= dk
            self._disabled |= dk & (set(fade) | {label for label in dk if masked(texts.get(label), run.masked_chars)})
            self._values[gkey] = values
            self._revive_by_look(values)
            # 並びがすべて同じ明るさなら、暗い・明るいは分からないので、前の記録を残す
            for label in values if dk else ():
                now = label in dk
                # 文字で空と分かるもの（空のセーブスロットなど）は、明るさが揺れて明るく見えても先に押さない
                # （空のスロットを「明るくなった」として次々に先に押し、ロード画面で空のスロットを押し続けた）
                empty = text_inactive(texts.get(label), run.inactive_words, run.masked_chars)
                if run.dim_history.get(label) and not now and label not in run.bright_noted and not empty:
                    run.bright_noted.add(label)
                    run.newly_bright.add(label)
                    run.notes.append(f"`{label}` は前に見たときは暗かったのに明るくなったので、一覧の目標にして先に押す（起動 #{self.launch}）")
                run.dim_history[label] = now
            if dk and gkey not in run.dim_seen:
                run.dim_seen.add(gkey)
                kinds = {"faded": "半透明に見える", "grey": "色を抜いた（灰色の）"}
                what = ("明るさでは差がなかったが、" + "・".join(kinds[k] for k in sorted(set(fade.values()))) + "ボタン"
                        if fade and dk == set(fade) else "いちばん明るいものより暗いボタン")
                run.notes.append(f"`{gkey}` の並びで、{what}（{len(dk)}/{len(values)} 個）を後回しにした（起動 #{self.launch}）")
            record[gkey] = {
                "ref": [round(ref[0], 3), round(ref[1], 3)],
                "buttons": {k: [round(v[0], 3), round(v[1], 3), k in dk] for k, v in values.items()},
            }
            if fade:
                record[gkey]["disabled_looks"] = dict(sorted(fade.items()))
        if record:
            # 明るさの判定をあとから確かめられるように残す（events.jsonl）
            self.publish(Event("harness", "looks", {"groups": record}, self.launch))

    def _by_text(self, gkey: str, values: Values, dk: set[str], texts: dict[str, str]) -> set[str]:
        """並びに伏せ字（「？？？」）のボタンがあれば、その並びは明るさではなく文字で押せるかを決める。

        人は、サムネイルの下が「？？？」なら未開放、題名が書いてあれば開放済みと読み、サムネイルの暗さでは決めない
        （絵そのものが暗いものがある）。伏せ字のものを暗い扱い（V-07 の対象）にし、文字を読めて伏せ字でないものは
        暗くても押せる扱いにする。文字を読めていないものは明るさで決める。並びに伏せ字のものが1つもなければ、
        明るさで決める（灰色にして押せないことを示すボタンは、文字はそのままのことが多いため）。「空き」などの語
        （inactive_hints.text）はきっかけにしない（空きのスロットを押して何かが開くのは正しい動作のことがあり、
        V-07 に使わないため。後回しにするのは _quiet でする）。"""
        run = self.run
        named = [label for label in values if label in texts]
        off = {label for label in named if masked(texts[label], run.masked_chars)}
        if not off:
            return dk
        out = (dk - set(named)) | off
        if gkey not in run.text_decided:
            run.text_decided.add(gkey)
            run.notes.append(
                f"`{gkey}` の並びは、伏せ字（「{texts[sorted(off)[0]]}」）で開いていないものが分かるので、明るさではなく文字で"
                f"押せるかを決めた（伏せ字 {len(off)} 個、文字を読めて押せる {len(set(named) - off)} 個）（起動 #{self.launch}）"
            )
        return out

    async def _texts_changed(self, pressed: Target) -> bool:
        """押しても画面の並びが変わらなかったとき、同じ画面のほかのボタンの文字を読み直し、押す前に読んだ文字から
        変わったか。ページを送る・タブを切り替えるボタンは、スロットの文字だけが入れ替わり、ボタンの名前の並びは
        変わらない（セーブ画面のページのボタンを、押してページが替わったのに「反応しない」とした）。
        前に文字を読めたボタンがなければ、撮らずに False を返す。

        押したボタンが押す前の位置から動いていたら（一覧がスクロールの途中）、文字が変わって見えるのはスクロールの
        せいなので、撮らずに False を返す（ドラッグの慣性で一覧が動いているあいだに押したロック中のスロットを、文字が
        変わったので反応したとし、そのあと反応しなかったのを S-05 にした）。"""
        run = self.run
        if not self.cfg["read_text"] or run.read_off:
            return False
        now = next((t for t in self.state.targets() if t.label == pressed.label), None)
        if now is not None and any(abs(a - b) > float(self.cfg["response_moved_tolerance"])
                                   for a, b in zip(now.rect, pressed.rect)):
            return False
        # 一覧の項目を押したときは、同じ一覧のほかの項目の文字を比べない。一覧の項目を押しても、ほかの項目の文字は
        # 変わらない。変わって見えるのは、スクロールしたか、枠の端で一部が隠れていたときに読んだ文字が残っていたとき
        # （隠れかけの項目を「No. ？？」と読んでおき、押したあとに「No.009」と読めたので反応したとし、そのあと反応
        # しなかったのを S-05 にした）
        siblings = next((set(r.labels) for r in self._rows.values() if pressed.label in r.labels), set())
        others = [t for t in self.state.targets()
                  if t.kind == "button" and t.menu == pressed.menu and t.label != pressed.label and t.visible
                  and t.label in self.state.read_text and t.label not in siblings]
        read = getattr(self.pointer.platform, "read_text", None)
        if not others or read is None:
            return False
        try:
            shot = await asyncio.to_thread(self.pointer.capture, float(self.cfg["hover_wait_sec"]))
        except PointerError:
            return False
        finally:
            self._drain_fits()
        if shot is None:
            return False
        boxes = await self._ocr(read, shot)
        if boxes is None:
            return False
        after = assign(boxes, others, float(self.cfg["read_text_min_conf"]))
        before = {t.label: self.state.read_text[t.label] for t in others}
        changed = text_changed(before, after, float(self.cfg["response_text_change_ratio"]))
        if after:
            after = self._refresh_stale_rows(after, boxes)
            self.state.set_read_text(after)
            self.publish(Event("harness", "read_text", {"tried": len(others), "texts": after, "after": pressed.label},
                               self.launch))
        return changed

    def _forget_slot_texts(self, menu: str) -> None:
        """スロットの並ぶ画面で、スロットでないボタン（ページ・タブ）を押した。スロットの文字は入れ替わったかもしれないので
        捨て、slot_reread_sec たってから読み直す。読み直すまでは、文字を読む前のスロットと同じに扱う（セーブ済みかもしれない
        ので押さない）。ページのボタンを押して 0.3 秒で反応ありとしたとき、スロットの絵はまだ前のページのままで、
        見た目が変わらないので読み直さず、前のページの「Empty」が残った。空とみなして押し、2 時間前のセーブを
        ロードして、103 分新しいところへ進めなかった。"""
        run = self.run
        labels = {t.label for t in self.state.targets() if t.menu == menu and _slot_stem(t.label) in run.slot_stems}
        if not labels:
            return
        self.state.forget_read_text(labels)
        run.read_done -= labels
        run.slot_reread_at[menu] = time.monotonic() + float(self.cfg["slot_reread_sec"])
        self._looked = None  # 待ったあと、画面を撮って読み直す

    def _refresh_stale_rows(self, texts: dict[str, str], boxes: Any) -> dict[str, str]:
        """読めた文字が前の文字からはっきり変わった並び（番号だけ違う名前のボタン。ページを替えたスロットなど）では、
        この回に読まなかったボタンも同じ画像から読み直し、texts に足して返す。画像から読めなかったボタンは前の文字を
        捨て、次に読み直す。

        ページを替えた直後は、スロットの一部しか読めないことがある。読めなかったスロットに前のページの文字（「Empty」）が
        残り、空とみなして押して、セーブの入ったスロットをロードし、何章も前に戻った。文字を捨てたスロットは、
        読めるまで文字を読む前のスロットと同じに扱う（セーブ済みかもしれないので押さない）。

        同じ画像から読み直すのは、見た目の変わったスロットだけを読むと、ほかのスロットの文字を捨てたまま残り、
        次のページ送りでスロット 1 つの文字しか比べられず、ページが替わったのに「反応しない」としたため。"""
        old = self.state.read_text
        rows = {_slot_stem(k) for k, v in texts.items() if k in old and clearly_changed(old[k], v)}
        if not rows:
            return texts
        stale = [t for t in self.state.targets()
                 if t.kind == "button" and t.label in old and t.label not in texts and _slot_stem(t.label) in rows]
        if not stale:
            return texts
        # ほかのボタンの文字を拾わないよう、この回に読んだボタンと合わせて割り当てる
        read = [t for t in self.state.targets() if t.label in texts]
        fresh = {k: v for k, v in assign(boxes, read + stale, float(self.cfg["read_text_min_conf"])).items()
                 if k not in texts}
        gone = {t.label for t in stale} - fresh.keys()
        if gone:
            self.state.forget_read_text(gone)
            self.run.read_done -= gone
        return texts | fresh

    async def _ocr(self, read: Callable[[Shot], Any], shot: Shot) -> Any:
        """画面の文字を読む（OS の文字認識）。read_text_timeout_sec で戻らなければ、このランでは読むのをやめて None を返す。

        macOS の Vision が戻らず、操作が 3 時間止まった。止まった文字認識は同じプロセスでまた呼んでも
        止まるおそれがあるので、起動し直しても読まない。戻らないスレッドが終了を止めないよう、デーモンのスレッドで呼ぶ。
        """
        timeout = float(self.cfg["read_text_timeout_sec"])
        try:
            return await asyncio.wait_for(in_daemon_thread(read, shot), timeout)
        except asyncio.TimeoutError:
            self.run.read_off = True
            self.run.notes.append(f"画面の文字の読み取りが {timeout:g} 秒たっても戻らなかったので、このランの残りでは文字を読まず、"
                                  f"ボタンは名前と見た目だけで扱った（起動 #{self.launch}）")
            return None

    async def _read_text(self, shot: Shot, measured: dict[str, Values]) -> None:
        """ボタンの文字を、撮った画像から読む（fuzz/reading.py）。読んだボタンは、見た目が変わるまで読み直さない。"""
        run = self.run
        if self.state.closed:
            # 閉じた画面で読んだ文字は捨てる（同じ名前のボタンでも、次に開いたときは中身が違うことがある）
            prefixes = tuple(name + "/" for name in self.state.closed)
            run.read_done = {label for label in run.read_done if not label.startswith(prefixes)}
            run.read_look = {k: v for k, v in run.read_look.items() if not k.startswith(prefixes)}
            self.state.closed.clear()
        ratio, gap = float(self.cfg["dim_ratio"]), float(self.cfg["dim_min_gap"])
        now = {label: v for values in measured.values() for label, v in values.items()}
        for label, v in now.items():
            old = run.read_look.get(label)
            if old is not None and not alike(v, old, ratio, gap):
                run.read_done.discard(label)  # 見た目が変わった（開示された・中身が入れ替わった）ので読み直す
        mono = time.monotonic()
        run.slot_reread_at = {m: t for m, t in run.slot_reread_at.items() if t > mono and m in self.state.menus}
        todo = [t for t in unread(self.state.targets(), run.read_done)
                if not (t.menu in run.slot_reread_at and _slot_stem(t.label) in run.slot_stems)]
        if not todo:
            return
        read = getattr(self.pointer.platform, "read_text", None)
        boxes = await self._ocr(read, shot) if read is not None else None
        if boxes is None:
            if run.read_off:
                return  # 読み取りが戻らなかった（_ocr が記録した）
            run.read_off = True
            run.notes.append(f"画面の文字を読めない（この OS では未対応、または文字認識が使えない）ので、ボタンは名前と"
                             f"見た目だけで扱った（起動 #{self.launch}）")
            return
        texts = assign(boxes, todo, float(self.cfg["read_text_min_conf"]))
        for t in todo:
            run.read_done.add(t.label)
            if t.label in now:
                run.read_look[t.label] = now[t.label]
        if texts:
            texts = self._refresh_stale_rows(texts, boxes)
            self.state.set_read_text(texts)
            if not run.read_noted:
                run.read_noted = True
                run.notes.append(f"ボタンの文字を画面から読んだ（例: "
                                 f"{', '.join(f'`{k}` 「{v}」' for k, v in list(texts.items())[:3])}）（起動 #{self.launch}）")
        self.publish(Event("harness", "read_text", {"tried": len(todo), "texts": texts}, self.launch))

    def _steady_disabled(self, label: str, text: str | None) -> bool:
        """押せない見た目（V-07 に渡す disabled_look）が、揺れでなく続いているか。

        伏せ字（「？？？」）は文字で分かるので、そのまま押せない見た目とする。半透明・灰色は、後ろの絵や絵柄で変わる
        （半透明の右クリックメニューで、背景によって 1 つのボタンだけ薄く見えた。サムネイルの並びで、色の少ない絵が灰色に
        見えた）。本当に押せない見せ方なら、見るたびにそう見えるので、このランで測った回の disabled_look_min_share 以上で
        そう見えたもの（disabled_look_min_seen 回以上測ったもの）だけにする（V-07 の誤検知 8 件は、
        どれも半分未満の回でしかそう見えていなかった。そのうち右クリックメニューのボタンは、押せないのが仕様ではなかった）。"""
        if label not in self._disabled:
            return False
        if masked(text, self.run.masked_chars):
            return True
        seen = self.run.look_seen[label]
        return (seen >= int(self.cfg["disabled_look_min_seen"])
                and self.run.look_faded[label] >= seen * float(self.cfg["disabled_look_min_share"]))

    def _script_behind(self) -> bool:
        """いちばん上のモーダルが開いてから、ゲームがスクリプトのコマンドを実行したか（画面の後ろで話が進んでいる）。"""
        top = self.state.top_modal()
        since = self._modal_opened_at.get(top.name) if top is not None else None
        return since is not None and self._command_t is not None and self._command_t >= since

    def _response_key(self, key: str) -> str:
        """反応を数える状態（run.responsive・run.hits）。いちばん上の画面をゲームが開いたときは、ハーネスが開いた同じ
        画面と分ける。同じ画面でも、ゲームが開いたときはモードが違い、効く操作が違うことがある（メニューから開いた
        一覧は Esc で閉じるが、質問でゲームが開いた同じ一覧は、答えを選ぶまで Esc で閉じない。メニューから開いたときに
        反応した Esc で、質問の一覧の応答を確かめて S-01 にした。ゲームは止まっていなかった）。"""
        top = self.state.top_modal()
        if top is not None and top.name not in self.run.opened_by and top.name not in self.run.opened_via:
            return f"{key}（ゲームが開いた）"
        return key

    def _verify_candidates(self, cands: list[Op], key: str) -> list[Op]:
        """応答確認に使える操作: 同じ状態で前に反応があったもの。

        画面を動かす操作（方向キー・Enter・ドラッグ・ホイール。一覧を探す操作も）は、フォーカスやスクロール位置で
        結果が変わるので使わない。いま押しても反応しないと見込んでいるボタン（暗い、文字で空と分かる）と、
        この応答確認ですでに反応がなかった操作も使わない（セーブで反応したスロットを、
        ロードの画面で空きのスロットとして押して S-01 にした）。押すと切り替わるもの（トグル、押すと設定の値だけが
        変わるもの）も使わない。すでにオンなら、押しても何も起きない。
        同じ状態で response_min_hits 回以上反応したものだけを使う。1 回反応しただけの操作は、たまたま画面が変わったのと
        重なっただけのことがある（バックログで 1 回だけ反応とみなした右クリックで確かめ、S-01 にした）。
        数えるのは、別の画面に切り替えたか、本文を進めた反応だけ（run.hits）。同じ画面の中身だけを変えた操作
        （ページ・タブ・スクロール）は、すでにその状態だと押しても何も起きない（セーブの画面で、表示中のページのボタンで
        確かめて S-01 にした。ゲームは動いていた）。
        _verify_retry の操作は、反応がなかったあとでも（押しても反応しないと見込むようになっていても）、もう一度押すために使う。"""
        quiet = self._quiet()
        return [op for op in cands
                if op.group not in ("move", "list", "search")
                and op.label not in self.run.switches and not (op.target is not None and op.target.type == "toggle")
                and (op.label == self._verify_retry or (
                    (key, op.label) in self.run.responsive and op.label not in self._verify_tried
                    and self.run.hits[(key, op.label)] >= self.run.response_min_hits
                    and not (op.target is not None and op.target.label in quiet)))]

    def _recheck(self, op: Op, key: str, verify: bool, responded: bool, commands_ran: bool, interfered: bool) -> bool:
        """応答確認の操作に反応がなかったら、前に反応があった別の操作で、もう一度確かめるか（そのときは S-01 を出さない）。

        同じ画面でも、モード・スクロール位置・スロットの中身で、前に反応した操作が今は何も起こさないことがある
        （すでに選ばれているタブ、端までスクロールした一覧のスクロールバー、空きのスロット）。
        反応がなかった操作は、この状態では応答確認に使わない。
        ほかに使える操作がなければ、同じ操作をもう一度押して確かめる（1 回だけ）。画面が開く演出のあいだは入力を受けない
        ゲームがあり、開いてすぐに押すと反応しない。もう一度押すときは、1 回目で timeout_sec 待ったあとなので、演出は
        終わっている（開いて 1 秒のバックログで、それまで 8 回とも反応した Esc に反応がなく、S-01 にした）。"""
        if not verify:
            return False
        if responded:
            self._verify_tried = []
            self._verify_retry = None
            return False
        self.run.responsive.discard((key, op.label))
        self._verify_tried.append(op.label)
        retried = op.label == self._verify_retry
        self._verify_retry = None
        if commands_ran or interfered or len(self._verify_tried) >= self.run.response_checks:
            return False
        cands = normal_candidates(self.state, self.run.guard, self.cfg["weights"], False)
        rkey = self._response_key(state_key(self.state))
        if not self._verify_candidates(cands, rkey):
            if retried:
                return False
            self._verify_retry = op.label
            if not self._verify_candidates(cands, rkey):
                self._verify_retry = None
                return False
        self._verify_next = True
        return True

    async def _normal(self, op: Op, key: str, verify: bool) -> None:
        before = self.state.signature()
        screens_before = self.state.screens()
        menus_before = set(self.state.menus)
        saves_before = self.state.saves
        commands_before = self.state.commands
        settings_before = self.state.settings_changes
        values_before = dict(self.state.settings or {})
        locale_before = values_before.get("locale")
        expected = self._expected_silent(op.target)
        line_before = (self.state.line, self.state.line_done)
        reading_before = self.state.top_modal() is None
        buttoned_before = self._buttoned_menus()
        menu_before = self._menu_buttons(op.target.menu) if op.target is not None else None
        behind = self._script_behind()
        # 反応しないと見込んでいるボタンは、何も起きないことを確かめるだけなので、待つ時間を短くする
        quiet = op.target is not None and (op.target.label in self._quiet() or expected is not None)
        # Enter はフォーカスのあるボタンを押す。流れの手順には、そのボタンを押したとして渡す（一覧の思い出を Enter で
        # 選ぶと、選んだ思い出が答えの並びに入らず、正解の思い出の言葉で答えたのを外れのはずの答えと記録した）
        focused = (self.state.selected_target() if op.kind == "key" and op.target is None
                   and op.arg == self.run.input_style.submit_key else None)
        started = time.monotonic()
        rkey = self._response_key(key)
        press = Press(key, op.label, started)
        self.run.presses.append(press)
        if not await self._do(op):
            self.run.presses.remove(press)
            return
        self.run.experience.pressed(key, op.label)
        if op.target is not None and op.target.menu == "choices" and self.state.choices:
            place = "choices:" + "|".join(str(c.text) for c in self.state.choices)
            self._choice_picks[place] = (press, self._scenes)
        timeout = self.run.response_timeout
        if quiet:
            timeout = min(timeout, float(self.cfg["quiet_wait_sec"]))
        if op.group in ("move", "list", "search") and op.target is None and not verify:
            # 一覧を動かす操作は、効けば見た目がすぐ変わる（応答確認のときは S-01 の時間まで待つ）
            timeout = min(timeout, float(self.cfg["move_wait_sec"]))
        while time.monotonic() - started < timeout:
            if self.state.signature() != before:
                break
            await asyncio.sleep(0.05)
        waited = time.monotonic() - started
        responded = self.state.signature() != before
        texts_changed = False
        if op.kind == "advance" and op.via_key is not None:
            self._key_advanced(op.via_key, (self.state.line, self.state.line_done) != line_before)
        if op.kind == "right_click" and op.via_key is not None and reading_before:
            self._key_menu(op.via_key, self._buttoned_menus() != buttoned_before)
        if not responded and op.target is not None and op.target.kind == "button":
            texts_changed = responded = await self._texts_changed(op.target)
        if not responded and op.target is not None and op.target.kind == "button":
            await self._check_front(op.target.label)
        # 別の画面に切り替わったか（ボタンのある menu・モーダルが開いた／閉じた、scene が変わった）。V-07 が使う
        screen_changed = responded and self.state.screens() != screens_before
        self.run.stats["normal"] += 1
        self.run.decider.feedback(key, op, responded)
        if op.target is not None or focused is not None:
            t = op.target or focused
            assert t is not None
            done = sum(st.completed for st in self.run.flow.stats.values())
            tracker = self.run.flow
            before = (tracker.active.name if tracker.active else None, tracker.index)
            # 選択肢は、画面が変わっただけでなく、ゲームがその選択肢を選んだと知らせたとき（choices_done）だけ、答えたとする
            picked = responded and (t.kind != "choice" or self.state.chosen == t.name)
            if (picked and t.kind == "button" and self._flow_press and tracker.active is not None
                    and matches(t.label, t.name, self._flow_press)):
                tracker.answer_pressed(t.label)  # 選ぶ代わりに押すのが正解のボタンで答えた
            else:
                tracker.pressed(t.label, t.name, picked, t.text if t.kind == "choice" else None,
                                t.text if t.kind == "button" else None)
            if sum(st.completed for st in tracker.stats.values()) > done:
                self._note_flow(before, (None, 0))  # 最後まで進めた（events.jsonl に流れの終わりを残す）
                self._answered()
                self._maybe_edge("answer")
        if responded:
            self.run.responsive.add((rkey, op.label))
            if screen_changed or (self.state.line, self.state.line_done) != line_before:
                self.run.hits[(rkey, op.label)] += 1
            # ほかのボタンの文字だけが変わった（ページ・タブを切り替えた）ものも、選ばれているものを押し直すと何も起きない
            # （セーブ画面で、表示中のページのボタンを応答確認で押し、S-01 にした）
            # 押して同じ画面のボタンの並びだけが変わった（本文も設定も変わらない）。最初・最後のページへ切り替えると、
            # 送るボタンが出たり消えたりする
            listed = (op.target is not None and not screen_changed and not texts_changed
                      and (self.state.line, self.state.line_done) == line_before
                      and self.state.settings_changes == settings_before
                      and menu_before is not None and (now_list := self._menu_buttons(op.target.menu)) is not None
                      and now_list != menu_before and op.target.label not in self.run.ledger.items)
            if op.target is not None and (op.target.type == "toggle" or texts_changed or listed or (
                    self.state.settings_changes != settings_before and not screen_changed)):
                self.run.switches.add(op.label)
            if listed:
                assert op.target is not None
                self.run.switch_lists[op.target.label] = self._menu_buttons(op.target.menu) or ()
            # 一覧の項目は選ぶもので、ページ・タブのボタンではない。動いている一覧の項目を押すと、ほかの項目の文字が
            # 読み直しで変わることがある。覚えると「ページがもう出ている」として反応しなかった回数を数えず、押せない
            # 項目を約 9 分半で 307 回押し続けた
            if op.target is not None and texts_changed and op.target.label not in self.run.ledger.items:
                menu = op.target.menu
                self.run.switch_views[op.target.label] = {
                    k: v for k, v in self.state.read_text.items() if k.split("/", 1)[0] == menu and k != op.target.label}
            if op.target is not None and self.state.settings_changes != settings_before and not screen_changed:
                now = self.state.settings or {}
                effect = {k: v for k, v in now.items() if k != "locales" and values_before.get(k) != v}
                self.run.setting_effects[op.target.label] = effect
                if op.target.kind == "button" and effect:
                    self.run.experience.setting_changed(op.target.label, effect, self._route(op.target.menu))
        else:
            self.run.stats["no_response"] += 1
            if op.by == "settings" and op.target is None:
                self.run.tour.dead.add((key, op.label))
        if self.state.settings_changes != settings_before:
            now = self.state.settings or {}
            changed = {k for k, v in now.items() if k != "locales" and values_before.get(k) != v}
            route = self._route(op.target.menu) if op.target is not None else []
            self.run.tour.changed(changed, route[0] if route else None, time.monotonic(), now)
        if op.target is not None:
            self._verify_behind(op.target, responded)
        if expected is not None and not responded and op.target is not None:
            self._confirm_silent(expected, op.target)
            # 反応しなくて正しい押下でも、一覧の目標なら押し終えたので外す。押せる・押せないは台帳に書かない
            # （選ばれている音量のスライダーを、明るくなった目標として 46 回押し続けた）
            self._drop_list_goal(op.target.label)
        elif op.target is not None and op.target.kind == "button":
            (self.run.silent.discard if responded else self.run.silent.add)(op.target.label)
            self._note_silent(op.target, responded)
            if responded:
                self.run.flow.seen(op.target.label, op.target.name, op.target.text)
            if self.run.resume_until is not None and (self.run.save_hints.next_page(op.target)
                                                      or self.run.save_hints.first_page(op.target)):
                # 送れなかった押下も 1 回と数える（最後のページで送れないボタンを、時間切れまで押し続けないように）。
                # 1 ページ目に戻る押下も 1 回と数える
                self.run.resume_pages += 1
            if responded:
                self.run.miss_streak.pop(op.target.label, None)
            else:
                self.run.miss_streak[op.target.label] += 1
            self._list_pressed(op.target.label, responded)
            if responded:
                self.run.answered.add(op.target.label)
            if not responded:
                for gkey, values in self._values.items():
                    if op.target.label in values:
                        self.run.locked_look[gkey] = values[op.target.label]
        if responded and op.target is not None:
            # ボタンで開いた画面は寄り道（一覧の目標の決め方を変える）。押す前から開いていた画面（ボタンのない・モーダルで
            # ない状態で後ろに残っていて、ボタン付きで出し直されたもの）は、押したボタンで開いたとしない
            # （思い出を読むあいだボタンなしで残っていた、ゲームが開いた思い出の一覧を、要約を閉じたら
            # 「要約を閉じるボタンで開いた寄り道」とみなした）
            for name in self.state.screens()[1] - screens_before[1]:
                if name in self.state.menus and name not in menus_before:
                    if behind and not self.run.opens[(op.target.label, name)]:
                        # 押す前から、開いていた画面の後ろでスクリプトが進んでいた。そのボタンでこの画面が開いたことが
                        # まだなければ、スクリプトが開いた画面とする（右クリックのメニューの後ろで質問のコマンドが進み、
                        # オートのボタンでメニューを閉じたら質問の一覧が出た。オートのボタンで開いた一覧とみなして、
                        # メニューから開いた一覧と分けず、そのとき反応した Esc で応答を確かめて S-01 にした）
                        continue
                    if not behind:
                        self.run.opens[(op.target.label, name)] += 1
                    self.run.opened_by[name] = op.target.label
                    self.run.restored_idle.discard(name)
                    self.run.opened_press[name] = press
                    self.run.blind_tries.pop(name, None)
                    if any(f.start.by == "harness" and f.start.screen == name for f in self.run.flow.flows):
                        # ハーネスが開いた画面で始まる流れの始まりの画面: 開き方を覚え、読みに行くときに使う（_apply_reading）
                        self.run.experience.screen_opened(name, self._route(name))
        if responded and op.target is None and op.kind in OPENER_KINDS and op.group not in ("move", "list", "search"):
            # 右クリック・キーで開いた画面（右クリックメニューなど）。設定・言語の画面の開き方の最初の一歩にする
            for name in self.state.screens()[1] - screens_before[1]:
                if name in self.state.menus and name not in menus_before:
                    self.run.opened_via[name] = op.label
        if op.target is not None and op.target.kind == "button" and _slot_stem(op.target.label) not in self.run.slot_stems:
            self._forget_slot_texts(op.target.menu)
        if op.group == "search":
            for menu in self._blind.get(op.label, []):
                self.run.blind_tries[menu] += 1
        if op.goal is not None and op.target is None and op.label in self._list_row:
            # 目標へ向かって動かした。近づいたかは、次に画面が落ち着いたときに見る（_check_moving）
            key = self._list_row[op.label]
            row, item = self._rows.get(key), self.run.ledger.items.get(op.goal)
            if row is not None and item is not None:
                self._moving = (key, op.goal, op.label, distance(item.rect, row.view))
        locale_now = (self.state.settings or {}).get("locale")
        if (op.target is not None and op.target.kind == "button" and isinstance(locale_now, str)
                and locale_before is not None and locale_now != locale_before):
            self._locale_switched(op.target, locale_now)
        hb_age = time.monotonic() - self.state.last_game_t if self.state.last_game_t is not None else None
        commands_ran = self.state.commands != commands_before
        interfered = self._irregular_t >= started
        recheck = self._recheck(op, rkey, verify, responded, commands_ran, interfered)
        tried_before = self._verify_tried[:-1] if verify and not responded else []
        self.publish(
            Event(
                "harness", "op_result",
                {
                    **op.to_json(),
                    "target": op.target.label if op.target else None,  # 同じ名前のボタンは #n で分けて数える
                    "type": op.target.type if op.target else None,
                    "dim": bool(op.target and op.target.label in self._dim),
                    "disabled_look": bool(op.target and self._steady_disabled(op.target.label, op.target.text)),
                    "screen_changed": screen_changed,
                    "saved": self.state.saves != saves_before,  # 押してセーブが始まった（空きのスロットにセーブした）
                    # 押してゲームの設定（settings）が変わった。変わった後の値は settings
                    "settings_changed": self.state.settings_changes != settings_before,
                    "settings": self.state.settings if self.state.settings_changes != settings_before else None,
                    # 待っているあいだに、スクリプトのコマンドが進んだ（本文のない演出の途中。S-01 はゲームが止まったとしない）
                    "commands_ran": commands_ran,
                    "quiet": quiet,
                    # 反応しなくて正しい押下（profile: プロファイルの silent、already_set: 選ばれている設定の値）。
                    # 反応がなくても S-05・「一度も反応しなかったボタン」に数えない
                    "expected_silent": expected,
                    # 画面の並びは変わらなかったが、同じ画面のボタンの文字が変わった（ページ送り・タブの切り替えなど）
                    "texts_changed": texts_changed,
                    "responded": responded,
                    "waited": round(waited, 3),
                    "verify": verify,
                    # 反応がなかったので、別の操作でもう一度確かめる（S-01 はそちらで判定する）
                    "recheck": recheck,
                    # この応答確認で、先に押して反応がなかった操作
                    "verify_tried": tried_before,
                    "interfered": interfered,
                    "heartbeat_age": hb_age,
                    "recent": list(self.run.recent),
                    "state": self.state.snapshot(),
                },
                self.launch,
            )
        )

    async def _navigate(self, op: Op) -> Op | None:
        """ボタンを方向キーでたどる（fuzz/keyboard.py）。フォーカスが着いたら submit_key で押す操作を、着かなければ、
        たどり着けなかったボタンとして覚えてマウスで押す操作を返す。キーを押せなければ None。"""
        assert op.target is not None
        style = self.run.input_style
        label = op.target.label
        wait = float(self.cfg["nav_wait_sec"])
        tried: dict[str | None, set[str]] = {}
        path: list[str] = []
        reached = False
        for _ in range(int(self.cfg["nav_max_steps"])):
            cur = self.state.selected_target()
            if cur is not None and cur.label == label:
                reached = True
                break
            here = cur.label if cur is not None else None
            seen = tried.setdefault(here, set())
            if cur is None:
                # どのボタンにもフォーカスがない: 押せばフォーカスが出るゲームがあるので、順に試す
                key = next((k for k in DIRECTIONS if k not in seen), None)
            else:
                key = next_direction(cur.rect, op.target.rect, seen)
            if key is None:
                break
            seen.add(key)
            path.append(key)
            before = self.state.selected
            try:
                await asyncio.to_thread(self.pointer.key, key)
                self._key_ops.append((time.monotonic(), key))
            except PointerError:
                return None
            started = time.monotonic()
            while self.state.selected == before and time.monotonic() - started < wait:
                await asyncio.sleep(0.05)
        style.navigated(label, reached)
        self.publish(Event("harness", "key_nav", {"target": label, "path": path, "reached": reached}, self.launch))
        if reached:
            return dataclasses.replace(op, via_key=style.submit_key)
        self.run.notes.append(f"`{label}` に方向キーでたどり着けなかった（{' → '.join(path) or 'フォーカスが出ない'}。"
                              f"起動 #{self.launch}）。以後このボタンはマウスで押す")
        return dataclasses.replace(op, via_key=None)

    def _key_advanced(self, key: str, worked: bool) -> None:
        """本文送りをキーで押した結果を覚える。どのキーでも本文が進まなければ、以後はマウスで押す。"""
        style = self.run.input_style
        style.advanced(key, worked)
        if style.gave_up():
            self.run.notes.append(f"本文送りのキー（{'・'.join(style.advance_keys)}）を {style.learn_tries} 回ずつ押したが"
                                  f"本文が進まなかったので、以後の本文送りはマウスで押す（起動 #{self.launch}。"
                                  "yomawari.toml の [fuzz] advance_keys で変えられる）")

    def _buttoned_menus(self) -> frozenset[str]:
        """ボタンのある画面の名前。メニューのキーが効いたかを見る（ボタンのないパネル・通知が出ただけでは数えない）。"""
        return frozenset(m.name for m in self.state.menus.values() if m.buttons)

    def _key_menu(self, key: str, worked: bool) -> None:
        """メニューをキーで押した結果を覚える。どのキーでもメニューが開かなければ、以後は右クリックする。"""
        style = self.run.input_style
        style.menu_pressed(key, worked)
        if style.menu_gave_up():
            self.run.notes.append(f"メニューのキー（{'・'.join(style.menu_keys)}）を、本文を読んでいるときに "
                                  f"{style.learn_tries} 回ずつ押したがメニューが開かなかったので、以後のメニューは右クリックで"
                                  f"開く（起動 #{self.launch}。キーボードで遊ぶ人がメニューを開けないかもしれない。"
                                  "yomawari.toml の [fuzz] menu_keys で変えられる）")

    async def _irregular(self, trigger: str) -> None:
        if not self._ready() or self._exiting:
            return
        if self.run.volume_hold.holding(time.monotonic()):
            return  # 音量を変えた直後は、イレギュラーな操作で設定を変えない（A-03 の比べる区間）
        key = "irregular:" + state_key(self.state)
        run = self.run
        seq = run.rollback.best()
        cands = irregular_candidates(self.state, run.guard, int(self.cfg["rapid_count"]), seq is not None)
        op = run.decider.choose(key, cands)
        if op is None:
            return
        self._irregular_t = time.monotonic()
        if op.kind == "rollback":
            assert seq is not None
            done = await self._rollback_edge(trigger, seq)
        elif op.kind == "menu_flash":
            # メニューを開いてすぐ閉じる（開く途中で閉じる）
            done = await self._do(Op("right_click", irregular=True), trigger=trigger)
            if done:
                await asyncio.sleep(float(self.cfg["menu_flash_sec"]))
                await self._do(Op("key", arg="esc", irregular=True), trigger=trigger)
        else:
            done = await self._do(op, trigger=trigger)
        if done:
            run.stats["irregular"] += 1
            run.edge_sent[(trigger, op.kind)] += 1
            self._verify_next = True
            self._verify_tried = []
            self._verify_retry = None

    async def _check_front(self, key: str) -> None:
        """押しても画面が変わらなかったボタン。ゲームの外のアプリが前面に出ていたら external と確定し、ゲームを前面に戻す。"""
        front = await asyncio.to_thread(self.pointer.platform.frontmost_pid)
        if front is None or front == self.pointer.pid:
            return
        if key in self.run.answered or key in self.run.experience.progressed_targets():
            # 前にゲームの中で反応したボタン。ほかのアプリ（前に開いた Web サイトのブラウザなど）が、あとから前面に出ていた
            # だけなので、external とはしない（ロード画面の「戻る」「次のページ」を external と確定し、
            # 1回のランで1回しか押さなくなって、ロード画面から抜けにくくなった）。ゲームを前面に戻し、押し直せるようにする
            try:
                await asyncio.to_thread(self.pointer.ensure_front)
            except PointerError:
                pass
            self.run.notes.append(f"`{key}` を押したとき、ほかのアプリが前面に出ていた（前にゲームの中で反応したボタンなので"
                                  f" external とはせず、ゲームを前面に戻した。起動 #{self.launch}）")
            self._verify_next = True
            self._verify_tried = []
            self._verify_retry = None
            return
        self.run.guard.book.confirm(key, "external", "前面のアプリがゲーム以外に切り替わった")
        self.run.guard.use_external(key)
        try:
            await asyncio.to_thread(self.pointer.ensure_front)
            back = True
        except PointerError:
            back = False
        self.publish(Event("harness", "external", {"target": key, "front_changed": True, "back": back}, self.launch))
        self._verify_next = True
        self._verify_tried = []
        self._verify_retry = None

    async def _expect_exit(self, op: Op) -> None:
        assert op.target is not None
        # 押す前に知らせる（押した直後に終わっても、ハーネスの終了操作として扱われるように）
        self.on_expect_exit(True)
        self._exiting = True
        if self.run.guard.book.is_estimate(op.target):
            await self._exit_probe(op)
            return
        if await self._do(op):
            self.run.stats["expect_exit"] += 1
            self.run.last_exit_t = time.monotonic()
            self.publish(Event("harness", "exit_expected", {"target": op.target.key if op.target else None}, self.launch))
        else:
            self.on_expect_exit(False)
            self._exiting = False

    async def _exit_probe(self, op: Op) -> None:
        """推定だけの exit を押す。終われば（ウォッチドッグが）確定、role_window_sec のうちに終わらなければ推定を取り消す。"""
        assert op.target is not None
        if await self._do(op):
            self.run.stats["expect_exit"] += 1
            self.run.last_exit_t = time.monotonic()
            await asyncio.sleep(float(self.cfg["role_window_sec"]))
            # ここまで来たら終わっていない（終われば、このセッションごと止められる）
            self.run.guard.book.cancel(op.target.label, f"{self.cfg['role_window_sec']:g} 秒たってもゲームが終わらなかった")
        self.on_expect_exit(False)
        self._exiting = False

    async def _external(self, op: Op) -> None:
        assert op.target is not None
        self.run.guard.use_external(op.target.label)
        if not await self._do(op):
            return
        self.run.stats["external"] += 1
        await asyncio.sleep(float(self.cfg["external_wait_sec"]))
        front = await asyncio.to_thread(self.pointer.platform.frontmost_pid)
        changed = front is not None and front != self.pointer.pid
        if changed:
            self.run.guard.book.confirm(op.target.label, "external", "前面のアプリがゲーム以外に切り替わった")
        else:
            # external と確定していたのに、押しても前面のアプリが変わらなかった（誤って確定していた）。ふつうのボタンに戻す
            self.run.guard.book.revoke(op.target.label, "external", "前面のアプリが変わらなかった")
        try:
            await asyncio.to_thread(self.pointer.ensure_front)
            back = True
        except PointerError:
            back = False
        self.publish(
            Event("harness", "external", {"target": op.target.label, "front_changed": changed, "back": back}, self.launch)
        )
        self._verify_next = True
        self._verify_tried = []
        self._verify_retry = None

    def _drain_fits(self) -> None:
        """ウィンドウが画面からはみ出していて、タイトルバーをドラッグして戻そうとした記録を、イベントとハーネスの記録にする。
        ゲームの設定でウィンドウを大きくすると、左上を動かさずに広がって、右や下のボタンが画面の外に出ることがある
        （画面の右下に置いたウィンドウを 1600x900 にして、下のボタンが押せずに 222 分進めなかった）。"""
        pointer = self.pointer
        fits = getattr(pointer, "fits", None)
        if not fits:
            return
        for f in fits:
            def box(r: Any) -> list[float]:
                return [round(r.x), round(r.y), round(r.w), round(r.h)]

            self.publish(Event("harness", "window_fit", {
                "before": box(f.before), "after": box(f.after) if f.after is not None else None,
                "visible": box(f.visible), "fitted": f.fitted,
            }, self.launch))
            key = (self.launch, round(f.before.w), round(f.before.h), f.fitted)
            if key in self.run.window_fit_noted:
                continue
            self.run.window_fit_noted.add(key)
            size = f"{f.before.w:.0f}x{f.before.h:.0f}"
            self.run.notes.append(
                f"ゲームのウィンドウ（{size} ポイント）がディスプレイの見える範囲からはみ出していたので、タイトルバーをドラッグして"
                + ("戻した" if f.fitted else "戻そうとしたが、収まらなかった（見える範囲の外のボタンは押さない）")
                + f"（起動 #{self.launch}）")
        fits.clear()

    async def _do(self, op: Op, trigger: str | None = None) -> bool:
        """op を実行して op イベントを出す。押せなければ op_error を出して False。"""
        blocked = False
        pressed = _pressed_key(op)
        if pressed is not None:
            # 連打の途中で画面が出ることがあるので、押し始める前にも覚える（押し終えたら時刻を更新する）
            self._key_ops.append((time.monotonic(), pressed))
        # 押しているあいだにロードが始まることがあるので、押す前に覚える
        self._save_screen_last = self._on_save_screen(op)
        if self._save_screen_last:
            self._save_screen_at = time.monotonic()
        decided, self._decided_ui = self._decided_ui, None
        # 操作を決めてから入力を送るまでに、押せるもの（選択肢・ボタンのある画面）が変わっていれば送らない。
        # イレギュラー操作は、画面の切り替わりの途中に押すのが目的なので確かめない。画面が変わり続けて送れないときは、
        # 続けて stale_screen_skips 回送らなかったら、確かめずに送る
        guard = decided is not None and not op.irregular and self._stale_skips < int(self.cfg["stale_screen_skips"])
        async with self._lock:
            # 押したボタンは、入力を送る前に覚える（役割の確定に使う）。入力を送り終えるまでのあいだにも、押した結果の
            # イベントが届く。送り終えてから覚えると、解像度を変えるボタンの結果を一つ前に押したボタンのものとし、設定の
            # 画面を開くボタンを画面の設定を変えるボタンと確定した。ふだんの操作で押さなくなり、設定を変えに行けなかった
            before = self.run.last_press
            if op.target is not None and op.target.kind == "button":
                self.run.last_press = (op.target.label, time.monotonic())
            try:
                try:
                    self.pointer.expect_ui = decided if guard else None
                    pos = await asyncio.to_thread(self._input, op)
                except ScreenChanged as e:
                    self.run.last_press = before
                    self._stale_skips += 1
                    self.publish(Event("harness", "op_skipped", {**op.to_json(), "why": str(e)}, self.launch))
                    return False
                finally:
                    self.pointer.expect_ui = None
                    self._drain_fits()
                self._stale_skips = 0
            except InputBlocked as e:
                self.run.last_press = before
                self.run.stats["error"] += 1
                if self.run.block(str(e), time.time()):
                    self.publish(Event("harness", "input_blocked", {**op.to_json(), "error": str(e)}, self.launch))
                blocked = True
            except PointerError as e:
                self.run.last_press = before
                self.run.stats["error"] += 1
                self.publish(Event("harness", "op_error", {**op.to_json(), "error": str(e)}, self.launch))
                return False
            except Exception as e:  # pyautogui の FailSafe（人がマウスを画面の隅に動かした）など
                self.run.last_press = before
                self.run.stopped_reason = f"{type(e).__name__}: {e}"
                self.publish(Event("harness", "op_stopped", {**op.to_json(), "error": self.run.stopped_reason}, self.launch))
                return False
        if blocked:
            # 人が画面を戻すまで続くので、試す間隔をあける（何千回も試して events.jsonl を埋めないように）
            await asyncio.sleep(float(self.cfg["blocked_wait_sec"]))
            return False
        resumed = self.run.unblock(time.time())
        if resumed is not None:
            self.publish(Event("harness", "input_resumed", {"reason": resumed[0], "sec": round(resumed[1], 1)},
                               self.launch))
        self.run.recent.append(op.label)
        if pressed is not None:
            self._key_ops.append((time.monotonic(), pressed))
        self._operated(op)
        if op.target is None and op.kind in OPENER_KINDS and op.group not in ("move", "list", "search"):
            self._opener = (time.monotonic(), op.label)
        if op.target is not None:
            self.run.labels.add(op.target.label)
            self.run.newly_bright.discard(op.target.label)
            if op.target.kind == "button":
                if self._pressed is not None:
                    self.run.survived.add(self._pressed)
                self._pressed = op.target.label
                self.run.last_press = (op.target.label, time.monotonic())  # 押し終えた時刻から role_window_sec を数える
        data: dict[str, Any] = {**op.to_json(), "trigger": trigger, "pos": pos}
        if self._odds is not None and self._odds[0] == op.label and trigger is None:
            data["odds"] = self._odds[1]  # 選ばれた確率と、確率の高かった候補（どの候補と競り合っていたか）
        self._odds = None
        self.publish(Event("harness", "op", data, self.launch))
        return True

    def _skip_key(self) -> str | None:
        """読んだことのある本文をスキップで送れるなら、押し続けるキー（入力の送り手の名前）。送れなければ None。

        人は、前に読んだところに戻ってきたら、スキップで送る（ロードのたびに本文を 1 行ずつ送り直し、
        124 分のあいだ 3888 行を読み直した）。いまの行がこのランで前にも届いていて、スキップの方式が既読だけ（未読の行に
        来るとゲームがスキップを止める）、スキップの入力が止められておらず、押しているあいだスキップするキーが分かるときだけ。
        押すたびに切り替えるキーは使わない（ゲームが先にスキップを止めると、もう一度押したときに逆にスキップを始めてしまう）。
        スキップしても本文が 1 行も届かなかった行では、次の行が届くまでスキップしない。いまの行を読んでいても、次の行が
        未読ならゲームはスキップを止める（読んだ範囲の最後の行でスキップを選び続け、何も送らないまま
        14 分のあいだに 198 回、3 秒ずつ待った）。"""
        st = self.state
        if not bool(self.cfg["skip_read"]) or not st.reread or st.skip_muted or st.advance_muted:
            return None
        if self._skip_stuck == st.lines_total:
            return None
        if (st.settings or {}).get("skip_mode") != "ReadOnly":
            return None
        if st.choices or st.top_modal() is not None or st.busy:
            return None
        for name in st.skip_keys:
            key = driver_key(name)
            if key is not None:
                return key
        return None

    async def _skip_read(self, key: str) -> None:
        """スキップのキーを押し続け、未読の行・選択肢・画面が出るか、時間がたったら離す。op と op_result を出す。"""
        op = Op("skip", arg=key, by="skip")
        st = self.state
        lines0, commands0, sig0 = st.lines_total, st.commands, st.signature()
        started = time.monotonic()
        self._decided_ui = None
        if not await self._do(op):
            return
        last_line, seen, why = started, lines0, "時間"
        try:
            while True:
                await asyncio.sleep(0.1)
                now = time.monotonic()
                if st.lines_total != seen:
                    seen, last_line = st.lines_total, now
                if st.lines_total > lines0 and not st.reread:
                    why = "未読の行"
                    break
                if st.choices:
                    why = "選択肢"
                    break
                if st.top_modal() is not None:
                    why = "画面"
                    break
                if now - started >= float(self.cfg["skip_max_sec"]):
                    break
                if now - last_line >= float(self.cfg["skip_idle_sec"]):
                    why = "本文が届かない"
                    break
        finally:
            self.pointer.key_up(key)  # 止められても必ず離す
        lines = st.lines_total - lines0
        if lines == 0:
            self._skip_stuck = st.lines_total
        self.run.stats["skip"] += 1
        self.publish(Event("harness", "op_result", {
            **op.to_json(), "target": None, "responded": lines > 0 or st.signature() != sig0, "screen_changed": False,
            "commands_ran": st.commands != commands0, "waited": round(time.monotonic() - started, 3),
            "verify": False, "recheck": False, "verify_tried": [], "interfered": False,
            "skipped_lines": lines, "stopped_by": why, "recent": list(self.run.recent), "state": st.snapshot(),
        }, self.launch))

    def _input(self, op: Op) -> tuple[float, float] | None:
        p = self.pointer
        ax, ay = (float(v) for v in self.cfg["advance_point"])
        k = op.kind
        if k == "skip":
            p.key_down(str(op.arg))  # 離すのは _skip_read
            return None
        if k in ("advance", "right_click", "click") and op.via_key is not None:
            p.key(op.via_key)  # キーボードで押す（fuzz/keyboard.py）。ボタンは、方向キーでフォーカスを移してから
            return None
        if k in ("click", "expect_exit", "external"):
            assert op.target is not None
            return p.click(op.target)
        if k == "double_click":
            assert op.target is not None
            return p.click(op.target, clicks=2)
        if k == "advance":
            return p.click_at(*(op.point or (ax, ay)))
        if k == "rapid_click":
            return p.click_at(ax, ay, clicks=int(op.arg or 1))
        if k == "right_click":
            return p.click_at(ax, ay, button="right")
        px, py = op.point or (ax, ay)
        if k == "wheel_up":
            return p.scroll_at(px, py, int(op.arg or 1))
        if k == "wheel_down":
            return p.scroll_at(px, py, -int(op.arg or 1))
        if k == "drag":
            dx, dy = DRAG[str(op.arg)]
            d = float(self.cfg["drag_distance"])
            return p.drag(px, py, px + dx * d, py + dy * d)
        if k == "key":
            p.key(str(op.arg))
            return None
        if k == "rapid_key":
            p.key(str(op.arg), times=int(self.cfg["rapid_count"]))
            return None
        raise ValueError(f"未知の操作です: {k}")


def _same_place(a: Rect, b: Rect, ratio: float) -> bool:
    """同じ位置のボタンとみなせる: ずれが、ボタンの幅・高さの ratio 倍以内（開いたあとの小さな動きは同じ位置とする）。"""
    w, h = max(a[2] - a[0], 1e-6), max(a[3] - a[1], 1e-6)
    return (abs(a[0] - b[0]) <= w * ratio and abs(a[2] - b[2]) <= w * ratio
            and abs(a[1] - b[1]) <= h * ratio and abs(a[3] - b[3]) <= h * ratio)


def _duration(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600} 時間 {sec % 3600 // 60} 分" if sec >= 3600 else f"{sec // 60} 分 {sec % 60} 秒"
