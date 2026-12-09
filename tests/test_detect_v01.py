"""V-01（画面が黒・単色のまま）と、画面を小さく撮る frame イベント（sensors/frames.py）。"""

import asyncio
import dataclasses

from yomawari.detect.engine import Engine
from yomawari.events import Event
from yomawari.sensors.frames import frame_stats, ink_share, watch_frames
from yomawari.sensors.screen import Shot


def ev(kind, t, source="game", **data):
    return Event(source, kind, data, launch=0, t=t, wall=f"w{t}")


def frame(t, uniform=1.0, color=(0, 0, 0), ink=0.0):
    return ev("frame", t, source="screen", uniform=uniform, color=list(color), mean=0.0, std=0.0, diff=0.0, ink=ink)


def run(e, events):
    out = []
    for x in sorted(events, key=lambda x: x.t):
        out += e.feed(x)
    return out


def shot(pixels, w, h):
    """pixels: [(R, G, B)] を BGRA の Shot に。"""
    data = bytearray()
    for r, g, b in pixels:
        data += bytes([b, g, r, 255])
    return Shot(w, h, w * 4, bytes(data))


def test_frame_stats_uniform_color_and_diff():
    black = shot([(0, 0, 0)] * 16, 4, 4)
    data, lum = frame_stats(black, None, 0.04)
    assert data["uniform"] == 1.0 and data["color"] == [0, 0, 0] and data["mean"] == 0.0 and data["diff"] is None
    # 4 分の 1 が白: 単色の割合は 0.75、前の黒との差は明るさの平均
    mixed = shot([(255, 255, 255)] * 4 + [(0, 0, 0)] * 12, 4, 4)
    data, _ = frame_stats(mixed, lum, 0.04)
    assert data["uniform"] == 0.75 and data["color"] == [0, 0, 0] and data["diff"] == 0.25
    # 色の幅（tol）の内側の揺れは同じ色
    data, _ = frame_stats(shot([(10, 200, 30)] * 15 + [(14, 196, 30)], 4, 4), None, 0.04)
    assert data["uniform"] == 1.0 and data["color"] == [10, 200, 30]


def test_watch_frames_publishes_and_skips_failed_captures():
    shots = [shot([(0, 0, 0)] * 4, 2, 2), None, shot([(0, 0, 0)] * 4, 2, 2), shot([(0, 0, 0)] * 4, 2, 2)]
    out = []

    async def main():
        stop = asyncio.Event()

        def capture():
            if not shots:
                stop.set()
                return None
            return shots.pop(0)
        await watch_frames(capture, out.append, 0, stop, 0.0, 0.04)
    asyncio.run(main())
    # 撮れなかった回は出さず、そのあとは前と比べない
    assert [e.kind for e in out] == ["frame"] * 3 and [e.data["diff"] for e in out] == [None, None, 0.0]
    assert out[0].source == "screen" and out[0].data["size"] == [2, 2]


def test_v01_black_screen_lasting(repo_rules):
    e = Engine({"V-01": repo_rules["V-01"]})
    events = [ev("launch", 0, source="harness"), ev("line", 1, line_id="main/a:3", text="x")]
    events += [frame(t) for t in range(2, 10)]
    issues = run(e, events)
    assert [(i.rule_id, i.severity, i.evidence["line_id"]) for i in issues] == [("V-01", "major", "main/a:3")]
    assert "`main/a:3`で、画面が黒のまま、文字も何も描かれずに 3 秒続きました" in issues[0].detail
    # 同じ行では起動ごとに 1 件。起動し直したらまた出す
    assert run(e, [frame(t) for t in range(10, 20)]) == []
    again = run(e, [ev("launch", 20, source="harness"), ev("line", 21, line_id="main/a:3", text="x")]
                + [frame(t) for t in range(22, 27)])
    assert len(again) == 1


def test_v01_short_or_colored_or_not_uniform(repo_rules):
    e = Engine({"V-01": repo_rules["V-01"]})
    base = [ev("launch", 0, source="harness"), ev("line", 1, line_id="a:1", text="x")]
    # 2 秒で戻った・単色でない（本文の窓が出ている）は出さない
    events = base + [frame(2), frame(3), frame(4), frame(5, uniform=0.6), frame(6), frame(7, uniform=0.9), frame(8)]
    assert run(e, events) == []
    # 黒でない単色は色を書く
    e = Engine({"V-01": repo_rules["V-01"]})
    issues = run(e, base + [frame(t, color=(255, 255, 255)) for t in range(2, 7)])
    assert "単色（#ffffff）" in issues[0].detail


def test_v01_restarts_when_the_color_changes(repo_rules):
    """暗転のあとに、別の色の幕がかかり始めた 1 枚を、幕が開いたと知らされる前に撮っても、同じ単色として続けて数えない。"""
    e = Engine({"V-01": repo_rules["V-01"]})
    base = [ev("launch", 0, source="harness"), ev("line", 1, line_id="a:1", text="x")]
    dark = [frame(2 + 1.15 * i, uniform=0.9996, color=(29, 28, 29)) for i in range(3)]
    gray = frame(5.45, uniform=0.9996, color=(126, 125, 126))
    curtain = [gray, ev("menu", 5.5, name="Curtain", modal=True, buttons=[])]
    assert run(e, base + dark + curtain) == []
    # 色の小さな揺れは同じ色。書く色は単色が始まったときの色
    e = Engine({"V-01": repo_rules["V-01"]})
    events = base + dark + [frame(5.45, uniform=0.9996, color=(40, 40, 39)), frame(6.6, uniform=0.9996, color=(29, 28, 29))]
    issues = run(e, events)
    assert len(issues) == 1 and issues[0].evidence["color"] == [29, 28, 29] and "#1d1c1d" in issues[0].detail


def test_v01_skips_screens_with_text_or_without_ink(repo_rules):
    """黒い背景に本文・サブタイトルだけの画面は、小さな絵では単色に見えるが、文字が描かれているので数えない。"""
    e = Engine({"V-01": repo_rules["V-01"]})
    base = [ev("launch", 0, source="harness"), ev("line", 1, line_id="a:1", text="x")]
    # 「……」だけの行でも、大きめに撮り直した絵では点が残る（18000 点のうち 7 点ほど）
    assert run(e, base + [frame(t, uniform=0.999, ink=0.0004) for t in range(2, 10)]) == []
    # 撮り直せなかった（ink がない）回は、確かめられないので数えない
    e = Engine({"V-01": repo_rules["V-01"]})
    assert run(e, base + [frame(t, ink=None) for t in range(2, 10)]) == []
    # 何も描かれていなければ出す
    e = Engine({"V-01": repo_rules["V-01"]})
    issues = run(e, base + [frame(t, uniform=0.999, ink=0.0) for t in range(2, 10)])
    assert len(issues) == 1 and issues[0].evidence["ink"] == 0.0


def test_ink_share_counts_points_unlike_the_background_inside_the_edges():
    w, h = 96, 54
    px = [(29, 29, 29)] * (w * h)
    assert ink_share(shot(px, w, h), 0.1) == 0.0
    # 端（ウィンドウの縁・角）の点は数えない
    edge = list(px)
    for x in range(w):
        edge[x] = (200, 200, 200)
    assert ink_share(shot(edge, w, h), 0.1) == 0.0
    # 中ほどの白い点は数える。背景との差が delta 未満の点は数えない
    inner = list(px)
    for x in range(10, 20):
        inner[27 * w + x] = (255, 255, 255)
    inner[30 * w + 40] = (40, 40, 40)
    share = ink_share(shot(inner, w, h), 0.1)
    assert share == round(10 / ((w - 4) * (h - 4)), 5)


def test_watch_frames_recaptures_only_when_uniform():
    flat, busy = shot([(0, 0, 0)] * 4, 2, 2), shot([(255, 255, 255)] * 2 + [(0, 0, 0)] * 2, 2, 2)
    fine = shot([(0, 0, 0)] * 96 * 54, 96, 54)
    shots = [flat, busy, flat]
    details = []
    out = []

    async def main():
        stop = asyncio.Event()

        def capture():
            if not shots:
                stop.set()
                return None
            return shots.pop(0)

        def detail():
            details.append(1)
            return fine if len(details) == 1 else None
        await watch_frames(capture, out.append, 0, stop, 0.0, 0.04, detail=detail, detail_from=0.95)
    asyncio.run(main())
    # 単色の回だけ撮り直す。撮り直せなければ ink は None
    assert len(details) == 2 and [e.data.get("ink", "-") for e in out] == [0.0, "-", None]


def test_v01_skips_transition_load_boot_away_and_ignored(repo_rules):
    def fresh(rules=None):
        rule = repo_rules["V-01"]
        return Engine({"V-01": dataclasses.replace(rule, params={**rule.params, **(rules or {})})})
    blacks = [frame(t) for t in range(2, 10)]
    # 起動してから、ゲームが本文か画面を出すまで（スプラッシュ）は数えない
    assert run(fresh(), [ev("launch", 0, source="harness")] + blacks) == []
    shown = [ev("launch", 0, source="harness"), ev("line", 1, line_id="a:1", text="x")]
    # 暗転・遷移とセーブのロードのあいだは数えない
    assert run(fresh(), shown + [ev("transition", 1.5, name="fade", phase="start")] + blacks) == []
    assert run(fresh(), shown + [ev("load", 1.5, slot="s", phase="start")] + blacks) == []
    # 押せるボタンのない modal の画面（ゲームが独自に作った幕）が開いているあいだは数えない。閉じてから min_sec 続けば数える
    # （独自の幕で暗転して次のスクリプトを読み込む 4 秒を、何も描かれていないと数えた）
    curtain = ev("menu", 1.5, name="Curtain", modal=True, buttons=[])
    assert run(fresh(), shown + [curtain] + blacks) == []
    closed = run(fresh(), shown + [curtain, ev("menu_close", 5.5, name="Curtain")] + blacks)
    assert [i.t for i in closed] == [6]
    # ボタンのある modal や、ボタンのない modal でない画面は幕とみなさない
    for m in (ev("menu", 1.5, name="Dialog", modal=True, buttons=[{"name": "OK"}]),
              ev("menu", 1.5, name="Hud", modal=False, buttons=[])):
        assert len(run(fresh(), shown + [m] + blacks)) == 1
    # 幕だった画面にボタンが出たら、幕ではなくなる
    assert len(run(fresh(), shown + [curtain, ev("menu", 1.6, name="Curtain", modal=True, buttons=[{"name": "OK"}])]
                   + blacks)) == 1
    # ロードが終わったら数える
    assert len(run(fresh(), shown + [ev("load", 1.5, slot="s", phase="start"), ev("load", 5.5, slot="s", phase="end")]
                   + blacks)) == 1
    # ウィンドウが前面にない・画面が消えているあいだは数えない
    away = ev("proc_stats", 1.5, source="proc", sys={"front": False})
    assert run(fresh(), shown + [away] + blacks) == []
    asleep = ev("proc_stats", 1.5, source="proc", sys={"asleep": True})
    assert run(fresh(), shown + [asleep] + blacks) == []
    # プロファイルの ignore_lines に書いた行・scene は数えない
    assert run(fresh({"ignore_lines": ["a:*"]}), shown + blacks) == []
    assert run(fresh({"ignore_lines": ["ending/*"]}), shown + [ev("scene", 1.5, name="ending/x")] + blacks) == []


def test_v01_next_step_says_what_to_look_at():
    from yomawari.post.nextstep import BY_RULE
    short, long = BY_RULE["V-01"]
    assert short == "画面を見て、何も描かれていなかったか判断する" and "ignore_lines" in long


def test_v01_not_counted_while_the_game_waits_for_seconds(repo_rules):
    """章の終わりに暗転して、ゲームが秒数を決めて待つ（3 秒 + 1 秒 + 6 秒）演出を、単色のまま止まったとした。
    待つあいだは数えず、待ち終わっても単色が続けば数える。"""
    base = [ev("launch", 0, source="harness"), ev("line", 1, line_id="a:1", text="x")]
    waits = [ev("command", 2, name="wait", target="3.0"), ev("command", 5, name="wait", target="1.0"),
             ev("command", 6, name="wait", target="6.0")]
    e = Engine({"V-01": repo_rules["V-01"]})
    assert run(e, base + waits + [frame(t + 0.5) for t in range(2, 12)]) == []
    # 待ち終わったあとも単色が続いた
    e = Engine({"V-01": repo_rules["V-01"]})
    issues = run(e, base + waits + [frame(t + 0.5) for t in range(2, 16)])
    assert len(issues) == 1 and issues[0].evidence["sec"] >= 3
    # 入力を待つ（秒数でない）ときは数える
    e = Engine({"V-01": repo_rules["V-01"]})
    assert len(run(e, base + [ev("command", 2, name="wait", target="i")] + [frame(t) for t in range(2, 8)])) == 1
