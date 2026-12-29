"""yomawari.toml の読み書き、ビルドの解決、対話でのビルド登録。"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.items import Table

ENV_CONFIG = "YOMAWARI_CONFIG"
CONFIG_NAME = "yomawari.toml"

# [run] の既定値。yomawari.example.toml と揃える
RUN_DEFAULTS: dict[str, Any] = {
    "hours": 8.0,
    "purpose": "play",  # ランの目的（yomawari/purpose.py）。--purpose で変えられる
    "seed": "auto",
    "open_report": True,
    "keep_runs_days": 14,
    "max_restarts": 20,
    "quit_timeout_sec": 10.0,
    "display_off": False,  # ゲームが起動したあと、画面（ディスプレイ）を消す（macOS: pmset displaysleepnow）。--display-off
    "display_off_delay_sec": 10.0,  # ゲームが起動してから画面を消すまでの時間
    "continue": False,  # ランの最初の起動から、前のランのセーブの続きを遊ぶ（既定ははじめから）。--continue
    # ランの画面の前提: 「1920x1080」なら、その大きさのウィンドウで起動し、ランのあいだは変えさせない（空なら決めない）。--screen
    "screen": "",
    "fullscreen": False,  # ボーダーレスのフルスクリーンで起動し、ランのあいだは変えさせない（screen があればその大きさで）。--fullscreen
    # 見張り役（ウォッチドッグ）: ハーネス本体を子プロセスで動かし、落ちたら後始末する。--no-watchdog で使わない
    "watchdog": True,
    "watchdog_hang_sec": 300.0,  # ハーネス本体の記録（events.jsonl）がこの秒数増えなければ、固まったとみなして止める
}
SENSOR_DEFAULTS: dict[str, Any] = {
    "log_poll_sec": 0.1,
    "log_flush_sec": 0.5,
    "process_poll_sec": 1.0,
    # GPU 使用率などの測定（外のコマンドを使う）を待つ上限。戻らなければその回は諦め、ゲームの生存の確認を続ける
    "perf_stats_timeout_sec": 10.0,
    "crash_poll_sec": 2.0,
    "tick_sec": 0.5,
    # 画面を小さく撮って frame イベントにする間隔（表示の異常の検出 V-01 などが使う）。0 で撮らない
    "frame_sample_sec": 1.0,
    "frame_width": 96,  # 小さく撮る絵の大きさ（ピクセル）
    "frame_height": 54,
    "frame_uniform_tol": 0.04,  # 単色とみなす色の幅（0〜1。frame の uniform）
    # 単色に見えた（uniform が frame_ink_from 以上）ときだけ、この大きさでなめらかに撮り直し、文字などの点を数える（frame の ink）
    "frame_ink_from": 0.95,
    "frame_ink_width": 192,
    "frame_ink_height": 108,
    "frame_ink_delta": 0.1,  # 背景と明るさがこれ以上違う点を、文字などの点とみなす（0〜1）
    # 本文の行の絵を、ランをまたいで覚えて比べる（V-06。sensors/looks.py）。runs/_experience/<ゲーム>.looks/ に覚える
    "looks_width": 48,  # 覚える灰色の絵の大きさ（ピクセル）
    "looks_height": 27,
    "looks_keep": 5,  # 1 行で覚える絵の数（新しい順）。基準はその中央値
    "looks_min_samples": 3,  # 覚えた絵がこの数より少ない行は比べない
    "looks_settle_sec": 1.5,  # 行が出てからこの秒数たち、
    "looks_settle_diff": 0.01,  # 前の frame との差（diff）がこれ以下なら、画面が落ち着いたとみなして撮る
    "looks_compares_per_visit": 3,  # 1 回その行にいるあいだに比べる回数の上限（違いが続くかを見る）
    "looks_max_shift": 3,  # 絵全体のずれを探す幅（覚える絵のピクセル）
    "looks_band_px": 2,  # 端の帯を見る幅（覚える絵のピクセル）
}

# [fuzz] の既定値（DESIGN.md §9）。yomawari.example.toml と揃える
FUZZ_DEFAULTS: dict[str, Any] = {
    "op_interval_sec": 0.5,
    "settle_sec": 0.5,
    "advance_point": [0.5, 0.5],
    "trigger_prob": 0.3,
    # random モード（通常のプレイ）で、壊れやすいタイミング（選択肢の直後、scene の境目、演出の途中、セーブ・ロード、
    # 質問に答えた直後。本文が出るたびには差し込まない）に、エッジケースの操作を差し込む確率。fuzz モードは trigger_prob
    "edge_prob": 0.03,
    "menu_flash_sec": 0.05,  # メニューを開いてすぐ閉じる操作で、開いてから閉じるまでの時間
    # 巻き戻しのエッジケース: 続けて戻る・戻ってすぐ送るの回数の上限、モーダル（バックログ）の巻き戻しボタンが出るまで待つ時間、
    # 差し込んだあと本文が前の行に戻ったかを見るまで待つ時間
    "rollback_repeat_max": 4,
    "rollback_menu_wait_sec": 1.0,
    "rollback_check_sec": 2.0,
    "trigger_delay_max_sec": 0.5,
    "irregular_prob": 0.05,
    "rapid_count": 10,
    "stuck_modal_sec": 5.0,
    # 新しい本文・scene・選択肢がこの秒数来なければ、いまの画面のイレギュラー操作でだけ押すボタン（タイトルへ戻るなど）を、
    # 区間ごとに 1 つずつ 1 回押す。役割を見誤ったボタンしか先へ進む道がないとき、押さずに止まり続けないため。0 で押さない
    "stuck_escape_sec": 600.0,
    # モーダルな画面が開いていて、本文送りの入力が止められたままこの秒数たったら、1 回だけ本文送りを押して、進まないことを
    # 確かめる（S-02 は、確かめたあとはモーダルが閉じるまで数えない。rules.yaml の S-02 muted_idle_sec より短くする）
    "mute_check_sec": 60.0,
    # キーを押してからこの秒数のうちに出たモーダルは、そのキーで出たとみなす（抜けられないとき、同じキーをもう一度押す）
    "toggle_key_sec": 2.0,
    "external_wait_sec": 3.0,
    "exit_min_interval_sec": 1800.0,
    # 終了ボタンを試す前にセーブする（起動し直したら続きから遊べるように）。セーブしてからこの秒数のうちなら終了を試す（0 で使わない）
    "save_before_exit_sec": 300.0,
    "save_first_sec": 180.0,  # セーブしようとする時間。過ぎたらセーブしないまま終了を試す
    "save_first_factor": 20.0,  # セーブしようとするあいだ、セーブするボタンと空きのスロットの重みに掛ける
    # 区間（purpose の burst）を始める前に、この秒数のあいだセーブしようとする。セーブできたら区間を始め、区間の間にセーブの
    # 画面からロードしたら、区間のあとにそのセーブへ戻る。セーブできなければ、その区間は始めない（0 で使わない。前に
    # セーブせずに区間を始め、戻らない）
    "burst_save_first_sec": 180.0,
    # 長いランでは、expect_exit の間隔をランの長さのこの割合以上にする（起動し直すたびに最初から遊び直すので、
    # 8 時間のランで 30 分ごとに終わらせると先へ進めない）。0 で無効
    "exit_interval_ratio": 0.25,
    "no_response_factor": 0.2,
    "drag_distance": 0.3,
    "role_window_sec": 5.0,
    # 同じ名前のボタンが並ぶとき、いちばん明るいものの dim_ratio 倍より暗く、差が dim_min_gap 以上のものを「暗い」とし、
    # 押す重みに dim_factor を掛ける（DESIGN.md §9「画像による推定」）。dim_factor = 1 で無効
    "dim_ratio": 0.6,
    "dim_min_gap": 0.1,
    # 明るさでは差がない並びで、濃淡（明るさの標準偏差）と鮮やかさのどちらも、いちばん大きいものの fade_ratio 倍より
    # 小さく、差が fade_min_gap 以上のもの（半透明に見えるもの）も「暗い」と同じに扱う（DESIGN.md §9「画像による推定」）
    "fade_ratio": 0.6,
    "fade_min_gap": 0.05,
    # 同じく、鮮やかさだけがいちばん大きいものの grey_ratio 倍より小さいもの（色を抜いた、灰色のもの）も「暗い」と同じに扱う
    "grey_ratio": 0.3,
    # 半透明・灰色の見た目を「押せない見た目」として V-07 に渡すのは、そのランで測った回のこの割合以上でそう見えたもの
    # （この回数以上測ったもの）だけ。後ろの絵や絵柄で、たまたまそう見えることがある
    "disabled_look_min_share": 0.8,
    "disabled_look_min_seen": 3,
    # 画面の見た目から、後ろに下がった画面を判定する（DESIGN.md §9「手前の画面を見た目で判定する」）。ボタンの位置が
    # 変わらないのに、手前にあったときと比べて behind_ratio 倍より暗い（明るい）、かつ差が behind_min_gap 以上になった
    # ボタンが behind_share 以上ある画面は、後ろに下がったとみなす。暗幕は暗いボタンも暗くするので、差は小さく取る
    "behind_ratio": 0.6,
    "behind_min_gap": 0.02,
    "behind_share": 0.6,
    # 手前にあったときと位置を比べるとき、ずれがボタンの幅・高さのこの倍以内なら同じ位置とする（開いたあとの小さな動き）
    "behind_move_ratio": 0.15,
    # 後ろに下がったとみなした画面があるあいだ、手前のものを押して続けてこの回数反応がなければ、判定を取り消す
    # （開いている途中で測って誤って後ろとした画面が、実は手前で入力を受けていた）
    "behind_verify_misses": 2,
    # 押して反応したことのあるボタンでも、続けてこの回数反応しなければ、反応しないボタンとして後回しにする
    "answered_miss_limit": 3,
    # 押しても反応しなかったボタンが、そのあと開示されたら（反応しなかったあとに見たいちばん明るい見た目より dim_ratio /
    # dim_min_gap の基準で明るくなった、または読める文字が revive_letters 文字以上増えた）、反応しないボタンから外して候補に戻す
    "revive_letters": 3,
    "dim_factor": 0.05,
    # 操作を決めてから入力を送るまでに、押せるもの（選択肢・ボタンのある画面）が変わっていれば送らずに選び直す。
    # 画面が変わり続けて送れないときは、続けてこの回数送らなかったら、確かめずに送る
    "stale_screen_skips": 3,
    # 読んだことのある本文（このランで前にも届いた行）は、ゲームのスキップ（押しているあいだスキップするキー）で送る。
    # スキップの方式が既読だけ（skip_mode が ReadOnly）のときだけ。未読の行・選択肢・画面が出るか、skip_max_sec たつか、
    # skip_idle_sec のあいだ本文が届かなければ離す（DESIGN.md §9「読んだ本文をスキップで送る」）
    "skip_read": True,
    "skip_max_sec": 20.0,
    "skip_idle_sec": 3.0,
    "hover_wait_sec": 0.3,  # 明るさを測る前に、カーソルをボタンのない場所へ動かしてから待つ時間（ホバーの演出が戻るまで）
    "blocked_wait_sec": 5.0,
    # ウィンドウがディスプレイの見える範囲からはみ出したら（ゲームの設定でウィンドウを大きくした、など）、タイトルバーを
    # ドラッグして戻す。ドラッグしたあとウィンドウを取り直すまで待つ秒数と、同じ大きさのウィンドウで戻そうとする回数
    "window_fit_wait_sec": 0.5,
    # キーを押してから離すまでの秒数。人と同じく数フレーム押す（押してすぐ離すと、押されているかをフレームごとに見る
    # ゲームの処理が取りこぼす）
    "key_hold_sec": 0.05,
    "window_fit_tries": 3,
    "blocked_note_sec": 30.0,  # これより長く入力を受け付けなかったときだけ「ハーネスの記録」に書く  # 画面のロックなどで OS が入力を受け付けないとき、次に試すまで待つ時間
    "ai_choice": True,  # 流れの手順で選ぶもの（言葉・思い出・選択肢）を、本文の文脈から AI に点数を付けさせて先に試す
    "ai_context_lines": 20,  # AI に渡す、質問の前の本文の行数
    # プロファイルの正解の at に当たる行がなくても、同じスクリプトで at からこの行数以内の行の本文が at_text に当たれば、
    # その行を質問の行とする（スクリプトに行を足し引きして行番号がずれた at を補う。0 で補わない）
    "answer_at_shift": 30,
    "saved_lines_slots": 50,  # セーブしたときの直近の本文を覚えておくセーブの数（ロードしたら直近の本文も戻す）
    "ai_timeout_sec": 60.0,  # AI の答えを待つ時間（裏で待つので、操作は止めない）
    "read_text": True,  # ボタンの文字を画面から読む（OCR。DESIGN.md §9「画面の文字を読む」）
    "read_text_min_conf": 0.3,  # 読んだ文字の確からしさ（0〜1）がこれより低ければ使わない
    "read_text_timeout_sec": 30.0,  # 文字の読み取りがこの秒数で戻らなければ、このランでは読むのをやめる（操作を止めないため）
    # スロットの並ぶ画面でスロットでないボタン（ページ・タブ）を押したら、スロットの文字を捨て、この秒数たってから読み直す
    "slot_reread_sec": 1.0,
    # 押しても画面の並びが変わらなかったとき、同じ画面のボタンのこの割合以上の文字が変われば反応ありとする（ページ送りなど）
    "response_text_change_ratio": 0.5,
    # 押したボタンが押す前の位置からこれ（正規化座標）より動いていたら、一覧がスクロールの途中とみて、文字の変化を反応としない
    "response_moved_tolerance": 0.005,
    "quiet_wait_sec": 1.0,  # 暗い・空のボタン、押しても一度も反応しなかったボタン（反応しないと見込んでいるもの）を押したあと、反応を待つ時間
    # 一覧の目標へ向かう操作（目標を押す・目標の向きへ動かす）の重みに掛ける（DESIGN.md §9「一覧の台帳と目標」。fuzz/listing.py）。
    # 重みは [fuzz.weights] click × 画面の重み × list_factor。試行回数で下げない
    "list_factor": 20.0,
    "list_move_give_up": 6,  # 目標の向きへ動かしても、続けてこの回数目標が近づかなければ、届かないとして目標から外す
    "list_key_give_up": 2,  # 目標の向きへ方向キーで動かしても、続けてこの回数近づかなければ、その画面の一覧は以後ホイール・ドラッグで動かす
    # 矩形が来ず、ページ送りのボタンも見つからない一覧で、ゲームが開いた画面の見えているものがどれも押せないとき、
    # 向きを決めずに動かして探す回数の上限（開き直すと数え直す）
    "blind_search_limit": 30,
    # 進め方の経験（DESIGN.md §9「経験の蓄積」）。押してから progress_window_sec のうちに、まだ見ていない本文・scene・選択肢に
    # 届いたら「進行につながった」、ロードかタイトル戻りが始まったら「巻き戻した」と数え、random モードで重みに掛ける
    "progress_window_sec": 3.0,
    "progress_bonus": 5.0,  # 押すといつも進行につながる操作の重みに掛ける（割合に応じて 1〜この値）
    "rewind_factor": 0.1,  # 押すといつも巻き戻す操作の重みに掛ける（割合に応じて 1〜この値）
    # プレイの目的（random モード）。起動したときとタイトルに戻ったときに、重みで1つ選ぶ（ランの最初のプレイは progress）。
    # progress: 本編を先へ進める（寄り道を減らし、進め方の経験を使う）、explore: 画面を見て回る（寄り道を増やす）
    "intent_progress": 3.0,
    "intent_explore": 1.0,
    # 寄り道を始める操作（本文を読んでいるときの右クリック・ホイール上、本文中に出ている操作のボタン）の重みに掛ける
    "progress_detour_factor": 0.2,
    # 「本編を進める」あいだ、寄り道の話から戻ってゲームが開き直した一覧が出ていれば、画面を抜ける操作（Esc・右クリック）の
    # 重みに掛ける
    "progress_leave_factor": 5.0,
    "explore_detour_factor": 3.0,
    # S-02 / S-03（ゲームは動いているが進まない）のとき、再起動する前に、抜け出す操作をこの回数まで試す
    "recover_ops": 8,
    # 一覧を動かす操作（ドラッグ・ホイール・方向キー）の反応を待つ時間。効けば見た目がすぐ変わる。応答確認では S-01 の時間まで待つ
    "move_wait_sec": 1.0,
    # random モードで、進め方の経験（進行につながった操作を優先する）を使う。目的（purpose）で変える
    "learn": True,
    # ゲームの流れ（プロファイルの [[flow]]。fuzz/flow.py）に沿って進める。目的（purpose）で変える
    "use_flow": True,
    "flow_factor": 20.0,  # いまの手順で押すボタン・本文送り・選択肢の重みに掛ける
    # ハーネスが開いた画面で始まる流れ（思い出を読むなど）に、直近の本文の行に当たるプロファイルの正解（読みに行くもの）が
    # 残っているあいだ、その画面を開く操作の重みに掛ける（1 以下で読みに行かない）
    "read_answer_factor": 20.0,
    "flow_avoid_factor": 0.02,  # 流れの途中で押すと流れから外れるボタン（avoid）の重みに掛ける
    "flow_idle_sec": 10.0,  # 流れのどの画面・scene でもない状態がこれだけ続いたら、流れが途切れたとする
    "flow_retry_lines": 6,  # 流れを最後まで進めて（答えて）からこの行数以内に同じ流れが始まったら、同じ質問に戻ったとする
    # 試せる組み合わせをすべて試した質問で、選ぶ手順のボタンをこの回数押しても進めなければ、その質問では流れに沿うのをやめる
    "flow_exhausted_picks": 20,
    # 同じ質問・同じ選び方で、流れの同じ手順にこの回数より多く入っても先の手順へ進めなければ、その質問をあきらめる
    # （手順のボタンが押しても届かない・反応しないときに、同じ手順をくり返し続けない）。0 であきらめない
    "flow_step_retries": 10,
    # 流れの選ぶ手順のボタンを続けてこの回数押して、どれも反応しなければ、その画面が閉じるまで流れに沿うのをやめる
    # （開示されていない項目ばかりの一覧で、反応しない項目を押し続けない）。0 でやめない
    "flow_silent_picks": 8,
    # 1 つの質問で流れに沿う時間の上限（秒）。超えたら、このランではその質問の流れに沿うのをやめ、プレイの目的を
    # 「画面を見て回る」にする（DESIGN.md §9「ゲームの流れ」）。0 で上限なし
    "flow_question_max_sec": 1800.0,
    # 時間切れの質問から離れて「画面を見て回る」にする時間（秒）。過ぎたら「本編を進める」に戻し、その質問にもう一度答える
    "flow_question_rest_sec": 1800.0,
    # 新しい本文・scene・選択肢に届かないまま同じ本文の行にこの回数着いたら、輪に入ったとみなし、「本編を進める」のプレイを
    # 「画面を見て回る」にする（新しいところに届いたら戻す）。0 で見ない
    "loop_repeat": 5,
    # ゲームの言語がプロファイルの言語（locale）と違うあいだ、押してプロファイルの言語に切り替えたことのあるボタンと、
    # その画面を開くボタンの重みに掛ける（DESIGN.md §9「プロファイルの言語」）。1 以下なら戻しに行かない
    "locale_factor": 20.0,
    # 言語を戻しに行くあいだも、その画面で続けてこの回数反応しなかった操作には locale_factor を掛けない（0 で見ない）
    "locale_miss_limit": 3,
    # 設定を変えに行く（DESIGN.md §9「設定を変えに行く」）。この間隔で、このランで変わった回数がいちばん少ない設定を
    # 変えに行く（0 で変えに行かない）。設定を変えるボタンと、その画面を開くボタンの重みに settings_tour_factor を掛け、
    # settings_tour_timeout_sec のうちに変えられなければあきらめる
    "settings_tour_interval_sec": 1200.0,
    "settings_tour_factor": 20.0,
    "settings_tour_timeout_sec": 300.0,
    # 質問の正解をどこから得るか（DESIGN.md §9「答えの選び方」）。profile: プロファイルの answers と覚えた正解 /
    # learn: 覚えた正解だけ。目的（purpose）で変える
    "answer_source": "profile",
    "wrong_answer_prob": 0.3,  # 正解が分かっている質問で、正解の前にわざと外れを答える確率。目的（purpose）で変える
    "wrong_answers_per_question": 1,  # わざと外れを答えるとき、1つの質問で答える外れの数（そのあと正解を答える）
    # 続きから遊ぶ（fuzz/resume.py）。ラン中にゲームを起動し直したら、この秒数のあいだ「続きから」のボタン・いちばん新しい
    # セーブ済みのスロット・（見えているスロットがどれも空なら）ページを送るボタンの重みに resume_factor を、「はじめから」に
    # resume_new_game_factor を掛ける。0 にすると使わない。「はじめから」は、そのあいだ押さない（resume_sec たてば押せる。
    # 0.05 のとき、タイトルで 1.7% の「はじめから」を引き、1.3 時間ぶんの進みを最初からやり直した）。
    # ただし探すあいだにセーブを見ていれば、もう resume_sec のあいだ、そのいちばん新しいものをロードしに行く
    "resume_sec": 180.0,
    "resume_factor": 20.0,
    "resume_new_game_factor": 0.0,
    # 続きから遊ぶとき、見えているいちばん新しいセーブが、このランで最後にセーブした時刻よりこの秒数以上前なら、
    # ほかのページに自分のセーブがあるとして、ページを送って探す。resume_page_limit 回送っても見つからなければ、探すあいだに見たいちばん新しいセーブを選ぶ
    "resume_stamp_slack_sec": 60.0,
    "resume_page_limit": 10,
    # 続きから遊ぶとき以外に、セーブ済みのスロット（文字に日時がある）の重みに掛ける。0 なら押さない（自分のセーブのロードは
    # 目的があるときだけにする）。ロードとの行き来を試す目的（stuck）や、画面のボタンを網羅的に押す区間では 1 にする
    "saved_slot_factor": 0.0,
    # レポートの「やること」: 新しい本文・scene・選択肢にこの秒数以上届かなかった区間を載せる。0 で載せない
    "stall_report_sec": 300.0,
    "suspect_error_window_sec": 120.0,  # レポートの項目: 検出のこの秒数前までのエラーログを、手がかりとして並べる
    # レポートの項目の「経過」: 検出の前後この秒数の記録（押した操作・本文・開いた画面など）を抜き出す。レポートの節にはこの行数まで載せ、超えた分は timeline/ のファイルに全部書いてリンクする
    "report_timeline_before_sec": 30.0,
    "report_timeline_after_sec": 5.0,
    "report_timeline_lines": 40,
    # 「経過」に、アダプタが流れを変える（control）・ゲームが足した（custom）と種類を付けたコマンドのほかに載せる、
    # コマンドの名前。名前の付け方はアセットごとに違うので、既定では名前で載せない
    "report_timeline_commands": [],
    # 進めなかった区間のうち、この秒数以上のものは 1 つずつ項目にする。短いものはまとめて 1 項目にする
    "report_stall_item_sec": 900.0,
    # 進めなかった区間で、読んだ本文のうち読み直しがこの割合以上で、ロードがこの回数以上なら、ハーネスの遠回りとする
    "report_detour_reread_share": 0.8,
    "report_detour_min_loads": 3,
    # 進めなかった区間で、流れ（思い出を読むなど）の中で新しく読んだ本文がこの行数以上で、読んだ本文のうちこの割合以上なら、
    # ハーネスが流れの中で新しい本文を読んでいたとする（ゲーム側の対応は不要と書く）。行数が 0 なら見ない
    "report_flow_read_min_lines": 100,
    "report_flow_read_share": 0.5,
    # 進めなかった区間で、流れの外で同じ本文の行をこの回数以上読み直していたら、ハーネスが同じところをくり返したとする
    # （ゲーム側の対応は不要と書く）。0 で見ない
    "report_loop_min_repeats": 20,
    # ボタンを押しても反応しないと検出したとき、押す前と後で読めた同じ画面のボタンのうち、この割合（0〜1）以上の文字が
    # 変わっていれば、「画面の文字が変わっていた（ハーネスの誤検知の見込み）」とする。時計など 1 つだけ変わるものは数えない
    "report_text_change_ratio": 0.5,
    # 入力の方式（fuzz/keyboard.py）: mouse（マウス中心）/ keyboard（キーボード中心）と、主でない方を混ぜる割合（0〜1）。
    # --input・--input-mix。本文送り・メニューのキーは、どれで本文が進むか・メニューが開くかを試して覚える
    "input": "mouse",
    "input_mix": 0.0,
    "advance_keys": ["enter", "space"],
    "menu_keys": ["esc"],
    "key_learn_tries": 3,
    "submit_key": "enter",  # フォーカスのあるボタンを押すキー
    "nav_wait_sec": 0.6,  # 方向キーを押してから、フォーカスが動くのを待つ時間（パッケージは 0.2 秒ごとに selected を出す）
    "nav_max_steps": 15,  # ボタンへ方向キーでたどるときの、押す回数の上限
    "weights": {"advance": 20, "right_click": 1, "wheel_up": 1, "click": 5, "move": 2, "leave": 1},
}
GUARD_KINDS = ("expect_exit", "external", "irregular_only", "deny")
# ボタンの役割（menu の role）→ 区分の既定値（DESIGN.md §9 ガード）。"normal" は通常の操作。yomawari.example.toml と揃える
GUARD_ROLE_DEFAULTS: dict[str, str] = {
    "exit": "expect_exit",
    "external": "external",
    "to_title": "irregular_only",
    "system_setting": "irregular_only",
    "new_game": "normal",
    "deny": "deny",
}


class ConfigError(ValueError):
    pass


@dataclass
class BuildConfig:
    name: str
    path: Path
    args: list[str] = field(default_factory=list)
    company: str | None = None
    product: str | None = None
    save_dir: Path | None = None
    prefs_domain: str | None = None
    initial_save: Path | None = None
    profile: Path | None = None  # ゲームのプロファイル（yomawari.profile.toml）
    registered: bool = True  # --build-path でその場限りに使うものは False


def normalize_path_input(text: str) -> Path:
    """Finder からのドラッグ&ドロップや手入力のパスを正規化する。"""
    s = text.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        s = s[1:-1]
    s = re.sub(r"\\(.)", r"\1", s)  # "\ " などのアンエスケープ
    s = s.rstrip("/") or "/"
    return Path(os.path.expanduser(s))


def find_config_path(option: Path | None) -> Path:
    if option is not None:
        return option.expanduser()
    env = os.environ.get(ENV_CONFIG)
    if env:
        return Path(env).expanduser()
    return Path.cwd() / CONFIG_NAME


class Config:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()
        self.base_dir = self.path.parent
        if self.path.exists():
            try:
                self.doc = tomlkit.parse(self.path.read_text(encoding="utf-8"))
            except Exception as e:  # tomlkit の例外型は多岐にわたる
                raise ConfigError(f"{self.path} を読めません: {e}") from e
        else:
            self.doc = tomlkit.document()

    @property
    def exists(self) -> bool:
        return self.path.exists()

    def _rel(self, value: str) -> Path:
        p = Path(os.path.expanduser(value))
        return p if p.is_absolute() else self.base_dir / p

    @property
    def runs_dir(self) -> Path:
        return self._rel(str(self.doc.get("runs_dir", "runs")))

    @property
    def rules_path(self) -> Path:
        return self._rel(str(self.doc.get("rules", "rules.yaml")))

    @property
    def default_build(self) -> str | None:
        v = self.doc.get("default_build")
        return str(v) if v else None

    def section(self, name: str, defaults: dict[str, Any]) -> dict[str, Any]:
        raw = self.doc.get(name, {})
        out = dict(defaults)
        for k, v in raw.items():
            if k in defaults:
                out[k] = v.unwrap() if hasattr(v, "unwrap") else v
        return out

    @property
    def run(self) -> dict[str, Any]:
        return self.section("run", RUN_DEFAULTS)

    @property
    def sensors(self) -> dict[str, Any]:
        return self.section("sensors", SENSOR_DEFAULTS)

    @property
    def fuzz(self) -> dict[str, Any]:
        out = self.section("fuzz", FUZZ_DEFAULTS)
        out["weights"] = {**FUZZ_DEFAULTS["weights"], **dict(out["weights"])}
        return out

    @property
    def purposes(self) -> dict[str, Any]:
        """[purpose.<名前>] の上書き（yomawari/purpose.py）。"""
        raw = self.doc.get("purpose", {})
        return raw.unwrap() if hasattr(raw, "unwrap") else dict(raw)

    @property
    def judge(self) -> dict[str, Any]:
        raw = self.doc.get("judge", {})
        return raw.unwrap() if hasattr(raw, "unwrap") else dict(raw)

    def build_names(self) -> list[str]:
        return list(self.doc.get("builds", {}).keys())

    def get_build(self, name: str) -> BuildConfig:
        builds = self.doc.get("builds", {})
        if name not in builds:
            raise ConfigError(f"ビルド '{name}' は登録されていません")
        raw = builds[name].unwrap()
        if "path" not in raw:
            raise ConfigError(f"builds.{name} に path がありません")

        def opt_path(key: str) -> Path | None:
            return self._rel(raw[key]) if raw.get(key) else None

        return BuildConfig(
            name=name,
            path=Path(os.path.expanduser(raw["path"])),
            args=[str(a) for a in raw.get("args", [])],
            company=raw.get("company"),
            product=raw.get("product"),
            save_dir=opt_path("save_dir"),
            prefs_domain=raw.get("prefs_domain"),
            initial_save=opt_path("initial_save"),
            profile=opt_path("profile"),
        )

    def resolve_build(self, build: str | None, build_path: Path | None) -> BuildConfig | None:
        """--build-path > --build > default_build の順で解決する。未登録なら None。"""
        if build_path is not None:
            p = normalize_path_input(str(build_path))
            return BuildConfig(name=p.stem.lower(), path=p, registered=False)
        name = build or self.default_build
        if name is None:
            return None
        return self.get_build(name)

    def set_build(self, name: str, path: Path, args: list[str] | None = None) -> None:
        if "builds" not in self.doc:
            builds = tomlkit.table(is_super_table=True)
            self.doc["builds"] = builds
        builds = self.doc["builds"]
        if name in builds:
            builds[name]["path"] = str(path)
            if args is not None:
                builds[name]["args"] = args
        else:
            t: Table = tomlkit.table()
            t["path"] = str(path)
            t["args"] = args or []
            builds[name] = t
        if not self.default_build:
            # default_build は先頭に置く
            items = list(self.doc.items())
            self.doc.clear()
            self.doc["default_build"] = name
            for k, v in items:
                if k != "default_build":
                    self.doc[k] = v

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(tomlkit.dumps(self.doc), encoding="utf-8")


def stdin_is_tty() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False
