"""V-10（何も起きていないのに画面が変わった）と、frame の区画ごとの差。"""

import dataclasses

from yomawari.detect.engine import Engine
from yomawari.events import Event
from yomawari.sensors.frames import frame_stats
from yomawari.sensors.screen import Shot


def ev(kind, t, source="game", **data):
    return Event(source, kind, data, launch=0, t=t, wall=f"w{t}")


def frame(t, diff=0.0, block=0.0, at=(7, 0)):
    return ev("frame", t, source="screen", uniform=0.1, diff=diff, diff_block=block, block=list(at))


def run(e, events):
    out = []
    for x in sorted(events, key=lambda x: x.t):
        out += e.feed(x)
    return out


def test_frame_stats_finds_the_block_that_changed():
    w, h = 16, 12
    black = Shot(w, h, w * 4, bytes([0, 0, 0, 255]) * (w * h))
    _, lum = frame_stats(black, None, 0.04)
    # 右上の区画（横 7・縦 0。16x12 を 8x6 に分けると 2x2）だけ白くする
    data = bytearray(black.data)
    for y in range(2):
        for x in range(14, 16):
            p = (y * w + x) * 4
            data[p:p + 3] = b"\xff\xff\xff"
    got, _ = frame_stats(Shot(w, h, w * 4, bytes(data)), lum, 0.04)
    assert got["block"] == [7, 0] and got["diff_block"] == 1.0 and got["diff"] == round(4 / (w * h), 4)
    first, _ = frame_stats(black, None, 0.04)
    assert first["diff_block"] is None and first["block"] is None


BASE = [ev("launch", 0, source="harness"), ev("line", 1, line_id="main/a:5", text="x")]


def test_v10_change_without_anything_that_then_settles(repo_rules):
    e = Engine({"V-10": repo_rules["V-10"]})
    events = BASE + [frame(t) for t in range(2, 6)] + [frame(6, 0.05, 0.6), frame(7), frame(8)]
    issues = run(e, events)
    assert [(i.rule_id, i.severity, i.evidence["line_id"]) for i in issues] == [("V-10", "info", "main/a:5")]
    assert "画面の右上が変わり（区画の差 60%）、そのまま落ち着きました" in issues[0].detail
    assert issues[0].t == 6  # 変わった frame の時刻


def test_v10_skips_explained_or_animated_changes(repo_rules):
    quiet = [frame(t) for t in range(2, 6)]
    change = [frame(6, 0.05, 0.6), frame(7), frame(8)]
    # 直前にゲームがコマンドを知らせた・ハーネスが操作した
    for busy in (ev("command", 5.5, name="back"), ev("op", 4.5, source="harness", label="advance"),
                 ev("menu", 5.2, name="M", modal=True)):
        assert run(Engine({"V-10": repo_rules["V-10"]}), BASE + quiet + [busy] + change) == []
    # 音・生存の知らせは、何か起きたとみなさない
    e = Engine({"V-10": repo_rules["V-10"]})
    assert len(run(e, BASE + quiet + [ev("heartbeat", 5.5), ev("bgm_play", 5.6, name="x")] + change)) == 1
    # 変わったあとも動き続ける（アニメーション）
    animated = [frame(6, 0.05, 0.6), frame(7, 0.05, 0.4), frame(8)]
    assert run(Engine({"V-10": repo_rules["V-10"]}), BASE + quiet + animated) == []
    # 区画の差が小さい
    assert run(Engine({"V-10": repo_rules["V-10"]}), BASE + quiet + [frame(6, 0.01, 0.1), frame(7), frame(8)]) == []
    # 遷移のあいだ・ゲームが何も出す前・前面にないとき
    assert run(Engine({"V-10": repo_rules["V-10"]}),
               BASE + [ev("transition", 1.5, name="f", phase="start")] + quiet + change) == []
    assert run(Engine({"V-10": repo_rules["V-10"]}), [ev("launch", 0, source="harness")] + quiet + change) == []
    away = ev("proc_stats", 5.5, source="proc", sys={"front": False})
    assert run(Engine({"V-10": repo_rules["V-10"]}), BASE + quiet + [away] + change) == []
    rule = repo_rules["V-10"]
    ignored = Engine({"V-10": dataclasses.replace(rule, params={**rule.params, "ignore_lines": ["main/a:*"]})})
    assert run(ignored, BASE + quiet + change) == []


def test_v10_skips_changes_while_the_game_waits(repo_rules):
    """ゲームが wait で秒数を決めて待つあいだ（通知を順に入れ替えて見せるなど）は、何か起きているとみなす。"""
    late = [frame(t) for t in range(2, 12)] + [frame(12, 0.05, 0.6), frame(13), frame(14)]
    # 1 秒目から 9 秒待つ: 10 秒目まで待っていて、12 秒目の変化は待ち終わりから quiet_sec（2 秒）経っていない
    assert run(Engine({"V-10": repo_rules["V-10"]}), BASE + [ev("command", 1, name="wait", target="9.0")] + late) == []
    # 待ち終わってから quiet_sec より後の変化は数える
    later = [frame(t) for t in range(2, 16)] + [frame(16, 0.05, 0.6), frame(17), frame(18)]
    assert len(run(Engine({"V-10": repo_rules["V-10"]}), BASE + [ev("command", 1, name="wait", target="9.0")]
                   + later)) == 1
    # 入力を待つ（秒数でない）ときは、画面が止まっているので延ばさない
    assert len(run(Engine({"V-10": repo_rules["V-10"]}), BASE + [ev("command", 1, name="wait", target="i")]
                   + late)) == 1


def test_v10_once_per_line_per_launch(repo_rules):
    e = Engine({"V-10": repo_rules["V-10"]})
    events = BASE + [frame(t) for t in range(2, 6)] + [frame(6, 0.05, 0.6), frame(7), frame(8)]
    events += [frame(t) for t in range(9, 13)] + [frame(13, 0.05, 0.6), frame(14), frame(15)]
    assert len(run(e, events)) == 1


def test_v10_next_step():
    from yomawari.post.nextstep import BY_RULE
    short, long = BY_RULE["V-10"]
    assert short == "画面の写しを見て、勝手に変わったか判断する" and "ignore_lines" in long
