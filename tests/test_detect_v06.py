"""V-06（同じ本文の行で、前と違う絵が出た）と、本文の行の絵を覚えて比べる sensors/looks.py。"""

import dataclasses

from yomawari.config import SENSOR_DEFAULTS
from yomawari.detect.engine import Engine
from yomawari.events import Event
from yomawari.sensors.looks import LineLooks, LookStore, compare, gray, median, pair_png
from yomawari.sensors.screen import Shot

W, H = 12, 8


def img(fn):
    """fn(x, y) → 明るさ（0〜255）の灰色の絵。"""
    return bytes(fn(x, y) for y in range(H) for x in range(W))


def scene(x, y):
    # 左に暗い柱、右に明るい四角（ずれが分かる絵）
    return 30 if x < 3 else 220 if 6 <= x < 9 and 2 <= y < 6 else 120


def shot_of(g):
    """灰色の絵を、同じ大きさの BGRA の Shot に。"""
    data = bytearray()
    for v in g:
        data += bytes([v, v, v, 255])
    return Shot(W, H, W * 4, bytes(data))


def ev(kind, t, source="game", **data):
    return Event(source, kind, data, launch=0, t=t, wall=f"w{t}")


def test_gray_median_and_compare():
    base = img(scene)
    assert gray(shot_of(base), W, H) == base
    assert gray(shot_of(base), W // 2, H // 2)[0] == 30  # 2x2 の平均
    noisy = [img(lambda x, y, k=k: min(255, scene(x, y) + k)) for k in (0, 40, 2)]
    assert median(noisy) == img(lambda x, y: scene(x, y) + 2)
    # 同じ絵は差なし
    assert compare(base, base, W, H, 3, 1) == {"mad": 0.0, "shift": [0, 0], "mad_shift": 0.0, "bands": []}
    # 右に 2 ずれた絵: ずらすと合う
    moved = img(lambda x, y: scene(x - 2, y) if x >= 2 else 30)
    got = compare(base, moved, W, H, 3, 1)
    assert got["shift"] == [2, 0] and got["mad_shift"] < got["mad"] * 0.6
    # 上の端が黒い帯: 基準の上の端は一様でないので帯
    stripes = img(lambda x, y: (x * 20) % 256)
    cut = img(lambda x, y: 0 if y == 0 else (x * 20) % 256)
    assert compare(stripes, cut, W, H, 0, 1)["bands"] == ["top"]
    png = pair_png(base, moved, W, H, 2)
    assert png.startswith(b"\x89PNG") and len(png) > 50


def test_store_keeps_newest(tmp_path):
    store = LookStore(tmp_path / "g.looks", W, H, 2)
    for k in range(3):
        store.add("main/a:1", bytes([k]) * (W * H))
    assert [s[0] for s in store.load("main/a:1")] == [2, 1] and store.load("main/a:2") == []
    LookStore(tmp_path / "g.looks", W, H + 1, 2).load("main/a:1")  # 大きさを変えたら覚え直す（読めない）
    assert LookStore(tmp_path / "g.looks", W, H + 1, 2).load("main/a:1") == []


def _looks(tmp_path, published):
    cfg = {**SENSOR_DEFAULTS, "looks_min_samples": 2, "looks_settle_sec": 1.0, "looks_compares_per_visit": 2,
           "looks_band_px": 1}
    return LineLooks(LookStore(tmp_path / "g.looks", W, H, 5), published.append, cfg)


def test_line_looks_samples_when_settled_and_compares_with_baseline(tmp_path):
    out = []
    lk = _looks(tmp_path, out)
    base = shot_of(img(scene))
    calm = {"diff": 0.0}
    for visit in range(2):  # 2 回読んで覚える（まだ比べない）
        lk.on_event(ev("line", visit * 10, line_id="main/a:1", text="x"))
        lk.on_frame(base, calm, visit * 10 + 0.5, 0)  # 出てすぐは撮らない
        lk.on_frame(base, {"diff": 0.2}, visit * 10 + 2, 0)  # 動いているあいだは撮らない
        lk.on_frame(base, calm, visit * 10 + 3, 0)
    assert out == [] and len(lk.store.load("main/a:1")) == 2
    # メニューが開いているあいだは撮らない
    lk.on_event(ev("line", 30, line_id="main/a:1", text="x"))
    lk.on_event(ev("menu", 30.5, name="Menu", modal=True))
    lk.on_frame(base, calm, 32, 0)
    assert out == []
    lk.on_event(ev("menu_close", 33, name="Menu"))
    moved = shot_of(img(lambda x, y: scene(x - 2, y) if x >= 2 else 30))
    lk.on_frame(moved, calm, 34, 0)
    lk.on_frame(moved, calm, 35, 0)
    lk.on_frame(moved, calm, 36, 0)  # 1 回の訪問で比べるのは 2 回まで
    assert [e.kind for e in out] == ["look_compare"] * 2
    assert out[0].data["shift"] == [2, 0] and out[0].data["samples"] == 2 and out[0].data["visit"] == 3
    assert "samples" not in out[1].data and out[1].data["nth"] == 2
    assert lk.save_pair("main/a:1", tmp_path / "looks" / "p.png") and not lk.save_pair("main/a:9", tmp_path / "x.png")


def compare_ev(t, visit=1, **d):
    return ev("look_compare", t, source="screen", line_id="main/a:1", scene="main/a", visit=visit,
              **{"mad": 0.0, "shift": [0, 0], "mad_shift": 0.0, "bands": [], **d})


def test_v06_needs_consecutive_differences(repo_rules):
    e = Engine({"V-06": repo_rules["V-06"]})
    moved = {"mad": 0.1, "shift": [2, 0], "mad_shift": 0.02}
    # 1 回だけ違う（カメラの揺れ・パーティクル）のは出さない。違う訪問どうしは続いたとみなさない
    assert e.feed(compare_ev(1, **moved)) == [] and e.feed(compare_ev(2)) == []
    assert e.feed(compare_ev(3, visit=1, **moved)) == [] and e.feed(compare_ev(4, visit=2, **moved)) == []
    issues = e.feed(compare_ev(5, visit=2, **moved))
    assert [(i.rule_id, i.severity) for i in issues] == [("V-06", "info")]
    assert "絵全体が横 +2・縦 +0 ずれている（2 回続いた）" in issues[0].detail
    # 同じ行では起動ごとに 1 件
    assert e.feed(compare_ev(6, visit=2, **moved)) == []


def test_v06_kinds_and_ignore(repo_rules):
    e = Engine({"V-06": repo_rules["V-06"]})
    other = {"mad": 0.2, "shift": [0, 0], "mad_shift": 0.2, "bands": ["left"]}
    e.feed(compare_ev(1, **other))
    issues = e.feed(compare_ev(2, **other))
    assert "違う絵が出ている（差 20%）。端に何もない帯がある（左）" in issues[0].detail
    # ずらしても差が縮まないもの・差が小さいものは、ずれとしない
    e = Engine({"V-06": repo_rules["V-06"]})
    for t in range(3):
        assert e.feed(compare_ev(t, mad=0.05, shift=[3, 0], mad_shift=0.045)) == []
        assert e.feed(compare_ev(t, mad=0.01, shift=[3, 0], mad_shift=0.0)) == []
    rule = repo_rules["V-06"]
    e = Engine({"V-06": dataclasses.replace(rule, params={**rule.params, "ignore_lines": ["main/a"]})})
    assert e.feed(compare_ev(1, **other)) == [] and e.feed(compare_ev(2, **other)) == []


def test_v06_next_step_says_what_to_compare():
    from yomawari.post.nextstep import BY_RULE
    short, long = BY_RULE["V-06"]
    assert short == "基準の絵と今回の絵を見比べる" and "forget --looks" in long and "ignore_lines" in long
