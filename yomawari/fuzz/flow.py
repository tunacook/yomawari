"""ゲームの進め方（DESIGN.md §9「ゲームの流れ」）。

ゲームのプロファイルの [[flow]] に、人がこのゲームの遊び方を説明するように、ひと続きの手順を書く
（例: 「質問に答える」: 質問で思い出を選ぶ → 思い出を読む → 言葉（フラグメント）を選ぶ → この言葉で答える）。
ハーネスは、始まりの条件（start）に当てはまったら流れを追い始め、いまの手順の画面で押すボタン（press）や
本文送り（advance）、選択肢を選んで答えること（choose）の重みを上げ、流れの途中で押すと流れから外れるボタン（avoid）の重みを下げる。

手順は、いまの手順から後ろへ順に見て、最初に当てはまったものに進む（同じ画面が2回出てくる流れでも、
読んだあとの要約では「言葉を選ぶ」のように、手順の順番で区別する）。最後の手順で押して反応があれば、流れを
最後まで進めたとする。最後の手順が押す手順でない（本文を最後まで読むなど）ときは、その条件から外れたら最後まで
進めたとする。流れのどの画面・scene にも当てはまらない状態が flow_idle_sec 続いたら、途切れたとする。

試行錯誤: 同じ質問（流れを始めたときの本文の行）で流れをもう一度始めたら、前に選んだ組み合わせ（手順ごとに押した
ボタン・選んだ選択肢の並び）は外れだったとみなす。人が「この思い出のこの言葉はだめだった」と覚えるように、
組み合わせを木として覚え、まだ試していない枝を選ぶ。いまの枝（同じ思い出）にまだ試していないものが残っていれば
そちらを先に試し、すべて試し終えた枝（言葉をすべて試した思い出）は後回しにする。一度済ませれば次からは要らない
手順（思い出を読むと言葉が開示される、など）には once = true を書く。同じ選び方で一度済ませた once の手順は飛ばし、
その手順のボタンを後回しにする（once の手順は、組み合わせには数えない）。

条件は、画面（screen）・scene・選択肢が出ていること（choices）で書く。画面（screen）は、いま押せる画面（手前のモーダル、なければボタンの見えている画面）の名前で見る。ボタンの名前は
"<menu>/<name>" か "<name>" で、* などのワイルドカードを使える。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any

from ..config import ConfigError
from ..state import GameState


@dataclass(frozen=True)
class Cond:
    screen: str | None = None  # いま押せる画面の名前
    scene: str | None = None  # scene の名前（ワイルドカード可）
    by: str | None = None  # game: ゲームが開いた画面 / harness: ハーネスがボタンで開いた画面
    choices: bool = False  # 選択肢が出ている

    def match(self, state: GameState, opened_by: dict[str, str]) -> bool:
        if self.choices and not state.choices:
            return False
        if self.screen is not None:
            if self.screen not in front_screens(state):
                return False
            if self.by == "game" and self.screen in opened_by:
                return False
            if self.by == "harness" and self.screen not in opened_by:
                return False
        if self.scene is not None and not (state.scene and fnmatchcase(state.scene, self.scene)):
            return False
        return self.screen is not None or self.scene is not None or self.choices


@dataclass(frozen=True)
class Step:
    when: Cond
    press: tuple[str, ...] = ()  # 押すボタン。空で advance でもなければ、その画面のボタンならどれでもよい
    advance: bool = False  # 本文を送る
    # 選択肢を選んで答える。文字のワイルドカードを書けば、その本文の選択肢だけ（空の配列ならどれでもよい）
    choose: tuple[str, ...] | None = None
    note: str = ""
    once: bool = False  # 同じ選び方で一度済ませたら、次からは飛ばす手順
    text: tuple[str, ...] = ()  # 押すボタンを、画面に見える文字（画面から読んだもの）で書く。press と両方あればどちらか

    @property
    def targets(self) -> bool:
        """押すボタンを書いた手順か。"""
        return bool(self.press or self.text)

    @property
    def picks(self) -> bool:
        """いくつかの中から選ぶ手順か（選択肢、ワイルドカードで書いたボタン、ボタンを書いていない押す手順）。

        決まった1つのボタンを押すだけの手順（言葉を選ぶ・これにする）は、選び方が分かれないので組み合わせに数えない。
        数えると、その手順を通ったかどうか（ゲームが一覧を直接開いたなど）で、同じ組み合わせが別のものとして
        覚えられ、外れを何度も試す。"""
        if self.choose is not None:
            return True
        if self.advance:
            return False
        if not self.targets:
            return True
        return any(c in p for p in (*self.press, *self.text) for c in "*?[")

    def presses(self, label: str, name: str, text: str | None) -> bool:
        """ボタンが、この手順で押すボタンか（名前か、画面に見える文字で）。"""
        return matches(label, name, self.press) or text_matches(text, self.text)


@dataclass(frozen=True)
class Flow:
    name: str
    start: Cond
    steps: tuple[Step, ...]
    avoid: tuple[str, ...] = ()  # 流れの途中で押すと流れから外れるボタン
    avoid_text: tuple[str, ...] = ()  # 同じく、画面に見える文字で書いたもの
    answers: tuple[Answer, ...] = ()  # 質問ごとの正解（DESIGN.md §9「答えの選び方」）

    def avoids(self, label: str, name: str, text: str | None) -> bool:
        return matches(label, name, self.avoid) or text_matches(text, self.avoid_text)

    def screens(self) -> set[str]:
        return {c.screen for c in (self.start, *(s.when for s in self.steps)) if c.screen}


def _sig(step: Step) -> tuple:
    """once の手順を、流れによらず同じものと見分ける鍵（画面・scene・押すボタン）。"""
    return (step.when.screen, step.when.scene, step.press, step.text, step.advance)


def front_screens(state: GameState) -> set[str]:
    """いま押せる画面の名前。"""
    top = state.top_modal()
    if top is not None:
        return {top.name}
    return {m.name for m in state.menus.values() if m.visible_buttons and m.name not in state.behind}


def matches(target_label: str, target_name: str, patterns: tuple[str, ...]) -> bool:
    """ボタン（"<menu>/<name>#n" の label と、name）が、プロファイルに書いたボタンの名前のどれかに当てはまる。"""
    base = target_label.split("#", 1)[0]
    return any(fnmatchcase(base, p) or fnmatchcase(target_name, p) for p in patterns)


def _squash(s: str) -> str:
    return "".join(s.split())


def text_matches(text: str | None, patterns: tuple[str, ...]) -> bool:
    """画面に見える文字（画面から読んだもの）が、プロファイルに書いた文字のどれかに当てはまる（ワイルドカード可）。
    画面から読んだ文字は、行の折り返しや字間で空白が入ることがあるので、空白を除いて比べる。"""
    if not text or not patterns:
        return False
    t = _squash(text)
    return any(fnmatchcase(t, _squash(p)) for p in patterns)


def _cond(raw: Any, where: str) -> Cond:
    if not isinstance(raw, dict):
        raise ConfigError(f"{where} は表にしてください（screen / scene / by / choices）")
    unknown = sorted(set(raw) - {"screen", "scene", "by", "choices"})
    if unknown:
        raise ConfigError(f"{where}: 知らない項目です: {', '.join(unknown)}（screen / scene / by / choices）")
    by = raw.get("by")
    if by not in (None, "game", "harness"):
        raise ConfigError(f"{where}.by は game か harness にしてください: {by}")
    cond = Cond(raw.get("screen"), raw.get("scene"), by, bool(raw.get("choices", False)))
    if cond.screen is None and cond.scene is None and not cond.choices:
        raise ConfigError(f"{where} には screen・scene・choices のどれかを書いてください")
    return cond


def _names(raw: Any, where: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (raw,)
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise ConfigError(f"{where} はボタンの名前（文字列）か、その配列にしてください")
    return tuple(raw)


ANSWER_KEYS = ("at", "at_text", "pick", "press", "note", "wrong_proceeds")


@dataclass(frozen=True)
class Answer:
    """プロファイルに書いた、質問ごとの正解（DESIGN.md §9「答えの選び方」）。

    at: 質問の本文の行（line_id。ワイルドカード可）。外れへの返事のあとに出し直す質問のように、同じ質問の行が
        いくつもあるときは配列で書け、どれかに当たればその質問とする。
    pick: 選ぶ手順ごとに、選ぶものの画面に見える文字（ワイルドカード可）。画面から番号だけ・題名だけが読めることがあるので、
        1つの手順に書き方をいくつも配列で書け、どれかに当たればよい。
    press: 何も選ばずに一覧を閉じるのが正解のときなど、選ぶ手順の代わりに押すボタン（steps の press と同じ書き方）。
        pick と press は、どちらか一方だけ書く。flow の avoid に書いたボタンでも、正解として押す。
    at_text: at の行の本文（話し手の名前を除く。タグと空白は比べない。ワイルドカード可）。at が配列なら、同じ数の配列で
        at の順に書く。書いておくと、ゲームが出した at の行の本文と比べ、違えばその正解を使わない（スクリプトを直して
        行番号がずれ、at が別の行を指していても、別の質問の正解で答え続けないため）。
    wrong_proceeds: 外れても同じ質問に戻らずに先へ進む質問（外れを数えて、あとで分かれるものなど）。同じ質問の正解の
        どれかに書けばよい。同じ質問に戻らなかったことを、正解だった証としない（外れを正解と覚えず、わざと答えた外れが
        先へ進んでも、ハーネスの記録に書かない）。
    """

    at: tuple[str, ...]
    pick: tuple[str | tuple[str, ...], ...] = ()
    note: str = ""
    press: str = ""
    at_text: tuple[str, ...] = ()
    wrong_proceeds: bool = False


def _is_spelling(x: Any) -> bool:
    """pick の1つの手順: 文字か、文字の配列（書き方がいくつもあるとき）。"""
    if isinstance(x, list):
        return bool(x) and all(isinstance(s, str) and s for s in x)
    return isinstance(x, str) and bool(x)


def _answers(raw: Any, where: str) -> tuple[Answer, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError(f"{where} は {{ at = ..., pick = [...] }} の配列にしてください")
    out = []
    for i, a in enumerate(raw):
        aw = f"{where}[{i}]"
        if not isinstance(a, dict):
            raise ConfigError(f"{aw} は表にしてください")
        unknown = sorted(set(a) - set(ANSWER_KEYS))
        if unknown:
            raise ConfigError(f"{aw}: 知らない項目です: {', '.join(unknown)}（{' / '.join(ANSWER_KEYS)}）")
        at = a.get("at")
        if isinstance(at, str):
            at = [at]
        if not isinstance(at, list) or not at or not all(isinstance(x, str) and x for x in at):
            raise ConfigError(
                f"{aw}.at に質問の本文の行（line_id。例: \"main/chapter1_04:44.0\"。いくつもあるときは配列）を書いてください"
            )
        at_text = a.get("at_text", ())
        if isinstance(at_text, str):
            at_text = [at_text]
        if at_text and (not isinstance(at_text, list) or len(at_text) != len(at)
                        or not all(isinstance(x, str) and x for x in at_text)):
            raise ConfigError(f"{aw}.at_text に、at の行の本文を at と同じ数だけ書いてください（at が配列なら、同じ順の配列）")
        at_text = tuple(at_text)
        proceeds = a.get("wrong_proceeds", False)
        if not isinstance(proceeds, bool):
            raise ConfigError(f"{aw}.wrong_proceeds は true か false にしてください")
        pick, press = a.get("pick"), a.get("press")
        if (pick is None) == (press is None):
            raise ConfigError(
                f"{aw}: pick（選ぶものの文字）か press（選ぶ代わりに押すボタン）のどちらか一方を書いてください"
            )
        if press is not None:
            if not isinstance(press, str) or not press:
                raise ConfigError(f"{aw}.press に、選ぶ代わりに押すボタンの名前を書いてください（例: \"ListUI/CloseButton\"）")
            out.append(Answer(tuple(at), (), str(a.get("note", "")), press, at_text, proceeds))
            continue
        if not isinstance(pick, list) or not pick or not all(_is_spelling(x) for x in pick):
            raise ConfigError(
                f"{aw}.pick に、選ぶ手順ごとの選ぶものの文字を配列で書いてください"
                "（例: [\"No.030*\", \"屋上\"]。書き方がいくつもあれば [[\"No.030*\", \"題名\"], \"屋上\"]）"
            )
        out.append(Answer(tuple(at), tuple(tuple(x) if isinstance(x, list) else x for x in pick), str(a.get("note", "")),
                          at_text=at_text, wrong_proceeds=proceeds))
    return tuple(out)


STEP_KEYS = ("screen", "scene", "by", "choices", "press", "text", "advance", "choose", "note", "once")


def parse_flows(raw: Any) -> list[Flow]:
    """プロファイルの [[flow]] を読む。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError("flow は [[flow]] の配列にしてください")
    flows = []
    for n, f in enumerate(raw):
        where = f"flow[{n}]"
        if not isinstance(f, dict):
            raise ConfigError(f"{where} は表にしてください")
        unknown = sorted(set(f) - {"name", "start", "steps", "avoid", "avoid_text", "answers"})
        if unknown:
            raise ConfigError(f"{where}: 知らない項目です: {', '.join(unknown)}（name / start / steps / avoid / avoid_text / answers）")
        name = str(f.get("name") or f"flow{n}")
        steps = []
        for i, s in enumerate(f.get("steps") or []):
            sw = f"{where}.steps[{i}]"
            if not isinstance(s, dict):
                raise ConfigError(f"{sw} は表にしてください")
            unknown = sorted(set(s) - set(STEP_KEYS))
            if unknown:
                raise ConfigError(f"{sw}: 知らない項目です: {', '.join(unknown)}（{' / '.join(STEP_KEYS)}）")
            choose = s.get("choose")
            if choose is True:
                choose = ()
            elif choose is False:
                choose = None
            elif choose is not None:
                choose = _names(choose, f"{sw}.choose")
            # 選択肢を選ぶ手順は、条件を書かなければ「選択肢が出ている」とする
            cond_raw = {k: s[k] for k in ("screen", "scene", "by", "choices") if k in s}
            if choose is not None and not cond_raw:
                cond_raw = {"choices": True}
            when = _cond(cond_raw, sw)
            steps.append(Step(when, _names(s.get("press"), f"{sw}.press"), bool(s.get("advance", False)),
                              choose, str(s.get("note", "")), bool(s.get("once", False)),
                              _names(s.get("text"), f"{sw}.text")))
        if not steps:
            raise ConfigError(f"{where}（{name}）に steps がありません")
        answers = _answers(f.get("answers"), f"{where}.answers")
        picking = sum(1 for st in steps if st.picks and not st.once)
        for i, ans in enumerate(answers):
            if len(ans.pick) > picking:
                raise ConfigError(f"{where}.answers[{i}].pick が {len(ans.pick)} 個ありますが、選ぶ手順は {picking} 個です")
        flows.append(Flow(name, _cond(f.get("start"), f"{where}.start"), tuple(steps),
                          _names(f.get("avoid"), f"{where}.avoid"), _names(f.get("avoid_text"), f"{where}.avoid_text"),
                          answers))
    return flows


@dataclass
class FlowStats:
    started: int = 0
    completed: int = 0
    furthest: int = 0  # いちばん先まで進んだ手順（1 始まり）
    broken: list[str] = field(default_factory=list)  # 途切れた手順（直近のもの）
    retried: int = 0  # 同じ質問でもう一度始めた（前の組み合わせが外れだった）回数


Path = tuple[str, ...]  # 流れの中で選んだもの（押したボタンの label・選んだ選択肢の本文）の並び
Ctx = tuple[str, str]  # (流れの名前, 始めたときの本文の行。なければ scene)


class FlowTracker:
    """いま追っている流れと、その手順。"""

    def __init__(self, flows: list[Flow]) -> None:
        self.flows = flows
        self.active: Flow | None = None
        self.index = 0
        self.idle_since: float | None = None
        self.stats: dict[str, FlowStats] = {f.name: FlowStats() for f in flows}
        self.events: list[str] = []  # 「ハーネスの記録」向けに、流れを始めた・進めた・途切れたこと
        # 試行錯誤
        self.ctx: Ctx | None = None
        self.path: list[str] = []
        self.options: dict[tuple[Ctx, Path], set[str]] = {}  # 選んだものの並び → 次の手順で選べたもの
        self.leaves: set[tuple[Ctx, Path]] = set()  # 最後まで進めた組み合わせ
        # 最後の手順（本文を最後まで読むなど）の条件から外れて最後まで進めた (質問, 選んだものの並び)。ループが受け取って空にする
        self.read_done: list[tuple[Ctx, Path]] = []
        # (手順の中身, 選んだものの並び) で済ませた once の手順。流れの名前は入れない（同じ手順なら、どの流れで済ませても、
        # 流れの外で済ませても同じ。質問の流れで読んだ思い出を、「思い出を読む」の流れや流れの外で
        # また読んだ）
        self.done_once: set[tuple[tuple, Path]] = set()
        self.last_pick: dict[str, str] = {}  # 画面 → 流れの選ぶ手順に当たるボタンで、最後に押して反応したもの（流れの外も）
        self.ctx_seen: set[Ctx] = set()
        self.last_done: Ctx | None = None  # 最後まで進めた（答えた）ときの質問
        self.last_leaf: tuple[Ctx, Path] | None = None  # 最後まで進めた（答えた）組み合わせ
        # 外れと分かった組み合わせ（同じ質問にまた戻ってきた、その前の答え）。進め方の経験と共有し、ランをまたいで覚える
        self.wrong: set[tuple[Ctx, Path]] = set()
        self.wrong_loaded = 0  # 前のランまでに外れと分かっていた組み合わせの数
        self.wrong_now: set[tuple[Ctx, Path]] = set()  # このランで外れと分かった組み合わせ（ゲームが答えを外れと判定した）
        # 正解と分かった組み合わせ（答えたあと、同じ質問に戻らずに、ゲームが出した別の質問に着いた、その前の答え）。
        # 進め方の経験と共有し、ランをまたいで覚える（DESIGN.md §9「答えの選び方」）
        self.right: set[tuple[Ctx, Path]] = set()
        self.right_loaded = 0
        # 外れても同じ質問に戻らずに進む質問（プロファイルの正解の wrong_proceeds）。戻らなかったことを正解の証としない
        self.proceeds: set[Ctx] = set()
        self.judged: list[tuple[tuple[Ctx, Path], bool]] = []  # 答えの当たり外れが分かったもの（ループが読んで消す）
        # 答えたあと、ゲームが前に読んだ別の scene の質問に戻したもの（答え, 着いた質問, 途中の scene）。ループが読んで消す
        self.went_back: list[tuple[tuple[Ctx, Path], Ctx, list[str]]] = []
        self.scenes_after: list[str] = []  # 答えてから通った scene
        self.deliberate_wrong = 0  # 正解が分かっている質問で、わざと外れを答えた回数
        self._loaded_leaves: set[tuple[Ctx, Path]] = set()
        self.dead: set[tuple[Ctx, Path]] = set()  # 行き止まり（言葉がまだない思い出）。開示の状態で変わる
        self.lines_after = 0  # 最後まで進めてから届いた本文の行の数
        self.line_order: dict[str, int] = {}  # 本文の行 → 初めて読んだ順番（答えたあとの巻き戻しを見分ける）
        self.scene_after = False  # 答えて本文を読んだあとに scene が変わった
        self.question_at: int | None = None  # 答えた質問の始まりの行の、初めて読んだ順番
        # 本文の行 → プロファイルの正解の at。at の行番号がずれていて、本文（at_text）で補った行（ループが入れる）。
        # 同じ質問・別の質問を at で見分けるときに使う
        self.at_of: dict[str, str] = {}
        self.exhausted_noted: set[Ctx] = set()
        self.exhausted_notes: dict[Ctx, str] = {}  # 質問 → 「すべて試しても先に進めなかった」の記録
        self.solved: set[Ctx] = set()  # このランで正解した質問
        self.picked: Counter[tuple[Ctx, Path]] = Counter()  # このランで、その組み合わせを選んだ回数
        # すべて試し終えた質問で、選ぶ手順のボタンを押した回数。多すぎたら、その質問をあきらめる（abandoned）
        # （試し終えた質問で、言葉を選ぶ → 一覧へ戻るを 3 時間 15 分くり返した）
        self.exhausted_picks: Counter[Ctx] = Counter()
        self.abandoned: set[Ctx] = set()
        # 同じ質問・同じ選び方で、前の手順から手順に入った回数（その先の手順へ進めたら数え直す）。多すぎたら、その質問を
        # あきらめる（「この言葉で答える」が押しても届かず、言葉を選ぶ → 答える画面 → 戻る、を
        # 1834 回くり返した）
        self.step_entries: Counter[tuple[Ctx, int, Path]] = Counter()
        self._entry: tuple[Ctx, int, Path] | None = None  # いまの手順に入ったときの (質問, 手順, 選び方)
        # 質問ごとに、流れに沿っていた時間（秒）。長すぎたら、このランではその質問の流れに沿うのをやめる（timed_out）。
        # 思い出を読むたびに選べる言葉が増え、試し終える（exhausted）前に何時間も答え続けることがある
        # （1 つの質問で 194 分、思い出を 24 回読み、116 回答えた）
        self.question_sec: Counter[Ctx] = Counter()
        # 時間切れで離れている質問。開示の状態が変わっても戻さず、離れる時間が過ぎたらループが戻す
        self.timed_out: set[Ctx] = set()
        self.timeouts: Counter[Ctx] = Counter()
        self.blocked: Ctx | None = None  # 流れを始めようとしたが、時間切れの質問だったので始めなかった
        # 選ぶ手順のボタンを続けて押して、反応がなかった回数（反応があった・手順が変わった・流れを始め直したら数え直す）
        self.silent_picks = 0
        # 選ぶ手順のボタンがどれも反応しなかったので、流れに沿うのをやめた画面。その画面が閉じるまで、どの流れも始めない
        self.paused_screen: str | None = None
        self._charged_at: float | None = None

    @property
    def step(self) -> Step | None:
        return self.active.steps[self.index] if self.active is not None else None

    def remember(self, wrong: set[tuple[Ctx, Path]], right: set[tuple[Ctx, Path]] | None = None) -> None:
        """前のランまでに外れ・正解と分かった組み合わせを使う（同じ set に、このランで分かったものを足す）。"""
        self.wrong = wrong
        self.wrong_loaded = len(wrong)
        self.leaves |= wrong
        self._loaded_leaves = set(wrong)
        if right is not None:
            self.right = right
            self.right_loaded = len(right)

    def known_right(self, ctx: Ctx | None = None) -> list[Path]:
        """質問（いまの質問）で、正解と分かっている選んだものの並び。"""
        ctx = ctx if ctx is not None else self.ctx
        return [p for c, p in self.right if c == ctx]

    def line_seen(self, line_id: str | None = None) -> None:
        """本文の行が届いた。答えたあと、scene が変わらないまま質問の行より前の行に戻ったら、ハーネスが巻き戻した
        （バックログの巻き戻しなど）。ゲームが答えを判定して質問に戻したのではないので、当たり外れを数えない
        （正解を答えて先へ進んだあとに巻き戻し、同じ質問に着いたので正解を外れと覚え、
        ランの最後の 37 分、外れ（バッドエンド）を答え続けた）。行の前後は、初めて読んだ順で比べる
        （外れへの返事の行は、質問の行より後に初めて読む）。"""
        self.lines_after += 1
        if line_id is None:
            return
        idx = self.line_order.setdefault(line_id, len(self.line_order))
        if self.last_leaf is None or self.scene_after:
            return
        if self.question_at is not None and idx < self.question_at:
            self.rewound("scene が変わらないまま質問より前の本文に戻った（巻き戻し）")

    def scene_changed(self, name: str | None = None) -> None:
        """scene が変わった。答えてから本文を読んだあとに scene が変わったなら、そのあと前の行に戻っても、ゲームが戻した
        （バッドエンドから質問の前へ戻すなど）とみなす。答えた直後の scene の切り替え（思い出から本編へ戻る、
        バッドエンドへ進む）は数えない。"""
        if self.last_leaf is not None and name and (not self.scenes_after or self.scenes_after[-1] != name):
            self.scenes_after.append(name)
        if self.last_leaf is not None and self.lines_after > 0:
            self.scene_after = True

    def _went_back(self, answered: str, now: str) -> bool:
        """答えた質問の行（answered）のあと着いた質問の行（now）が、別の scene で、その scene を答えた質問の scene より
        先に読んでいた（ゲームが前の scene の質問に戻した）。同じ scene の前の質問に戻るのは、まとめて答え直させる
        作り（いくつかの質問の外れを数えてバッドエンドにし、最初の質問に戻すなど）があるので数えない。"""
        if ":" not in answered or ":" not in now:
            return False
        before, after = answered.rsplit(":", 1)[0], now.rsplit(":", 1)[0]
        if before == after:
            return False

        def first(scene: str) -> int | None:
            return min((i for line, i in self.line_order.items() if line.startswith(scene + ":")), default=None)

        a, b = first(before), first(after)
        return a is not None and b is not None and b < a

    def rewound(self, why: str) -> None:
        """答えたあと、ハーネスが前に戻した（巻き戻し・セーブのロード）。その答えの当たり外れは分からないので数えない。
        また同じ質問に着いても、外れへの返事のあとに戻ったのではないので、前の答えの続きとはみなさない。"""
        if self.last_leaf is None:
            return
        ctx = self.last_leaf[0]
        self.events.append(f"流れ「{ctx[0]}」の `{ctx[1]}` で答えたあと、{why}。この答えの当たり外れは数えない")
        self.last_leaf = None
        self.last_done = None

    def forget_answer(self) -> None:
        """いま答えたものの当たり外れを数えない（プロファイルと違う言語で答えたなど）。同じ質問にまた着いても、
        前の答えの続き（外れへの返事のあとに戻った）とはみなさない。"""
        self.last_leaf = None
        self.last_done = None

    def _at(self, line: str) -> str:
        """行を、プロファイルの正解の at と比べる形に。本文で補った行（at の行番号がずれている）は、補った at にする。"""
        return self.at_of.get(line, line)

    def _question_start(self, flow: Flow, line: str) -> int | None:
        """質問の始まりの行を、初めて読んだ順番で。プロファイルの正解の at に同じ質問の行が並んでいれば、そのうち
        いちばん先に読んだ行（出し直しの行で答えたとき、外れへの返事の行は出し直しの行より先に読んでいることがある）。"""
        ats = [p for a in flow.answers if any(fnmatchcase(self._at(line), q) for q in a.at) for p in a.at]
        found = [i for seen, i in self.line_order.items()
                 if seen == line or any(fnmatchcase(self._at(seen), p) for p in ats)]
        return min(found) if found else None

    def _same_question(self, flow: Flow, before: str, line: str) -> bool:
        """プロファイルの正解の at で、line が before と同じ質問の行と分かる（同じ正解の at に両方が並んでいる）。"""
        before, line = self._at(before), self._at(line)
        return any(any(fnmatchcase(line, p) for p in a.at) and any(fnmatchcase(before, p) for p in a.at)
                   for a in flow.answers)

    def _other_question(self, flow: Flow, before: str, line: str) -> bool:
        """プロファイルの正解の at で、line が before とは別の質問の行と分かる。"""
        before, line = self._at(before), self._at(line)
        here = [a.at for a in flow.answers if any(fnmatchcase(line, p) for p in a.at)]
        return bool(here) and not any(fnmatchcase(before, p) for at in here for p in at)

    def update(self, state: GameState, opened_by: dict[str, str], now: float, idle_sec: float,
               retry_lines: int = 0, step_retries: int = 0, no_start: frozenset[str] = frozenset()) -> Step | None:
        """いまの状態から、流れの始まり・手順の進み・途切れを判定し、いまの手順を返す。

        同じ質問・同じ選び方で、同じ手順に step_retries 回より多く入っても先の手順へ進めなければ、その質問をあきらめる
        （0 ならあきらめない）。no_start の画面では、ハーネスが開いた画面で始まる流れを始めない。"""
        if self.paused_screen is not None and self.paused_screen not in front_screens(state):
            self.paused_screen = None
        if self.active is None:
            if self.paused_screen is not None:
                return None
            for f in self.flows:
                if f.start.by == "harness" and f.start.screen in no_start:
                    continue
                if f.start.match(state, opened_by):
                    ctx = (f.name, state.question_at())
                    if (self.last_done is not None and self.last_done[0] == f.name
                            and (self.lines_after <= retry_lines or self._same_question(f, self.last_done[1], ctx[1]))
                            and not self._other_question(f, self.last_done[1], ctx[1])):
                        # 答えてから数行で同じ流れがまた始まった: 外れへの返事を読んで、同じ質問に戻った。
                        # 返事の行は外れ方ごとに違うので、行で見ると同じ質問が別々になり、外れを何度も試す
                        # （外れ方で 318 行目と 323 行目に分かれた）。
                        # ただし、プロファイルの正解の at で別の質問の行と分かれば、正解して次の質問に着いた
                        # （正解のあと 2〜4 行で次の質問が出て、正解を外れと覚えた）。
                        # 外れへの返事が長くても（バッドエンドを最後まで読んでから出し直す）、プロファイルの正解の同じ at に
                        # 並んだ行なら同じ質問（行の数だけで見て、外れを正解と覚え、同じ外れをもう一度答えた）。
                        # at の行番号がずれていて本文で補った行は、補った at で見る（補う前の at で見て、正解して
                        # 次の質問に着いたのを別の質問と分からず、正解を外れと覚えた）
                        ctx = self.last_done
                    if ctx in self.timed_out:
                        self.blocked = ctx  # 時間をかけても答えられなかった質問。ループがプレイの目的を変える
                        continue
                    if ctx in self.abandoned:
                        continue  # 試し終えても進めず、あきらめた質問。流れに沿わず、ふだんの操作にする
                    self.active, self.index, self.idle_since = f, 0, None
                    self.silent_picks = 0
                    self.stats[f.name].started += 1
                    self.ctx = ctx
                    self.path = []
                    self._entry = None
                    if self.ctx in self.ctx_seen:
                        self.stats[f.name].retried += 1
                    if self.last_leaf is not None and self.last_leaf[0] == self.ctx:
                        # 同じ質問に戻ってきた: 前の答えは外れだった。ランをまたいで覚える
                        # （行き止まり（言葉がまだない思い出）は、開示の状態で変わるので覚えない）
                        self.wrong.add(self.last_leaf)
                        self.wrong_now.add(self.last_leaf)
                        self.right.discard(self.last_leaf)
                        self.judged.append((self.last_leaf, False))
                    elif self.last_leaf is not None and (f.start.by == "game" or f.start.choices):
                        # 同じ質問に戻らずに、ゲームが出した別の質問（ゲームが開いた画面・選択肢で始まる流れ）に着いた:
                        # 前の答えは正解だった。ハーネスが開いた画面で始まる流れ（思い出を読み返すなど）は、
                        # 答えのあとに寄り道しただけかもしれないので数えない
                        if self._went_back(self.last_leaf[0][1], ctx[1]):
                            # 先へ進まず、前に読んだ scene の質問に戻された（バッドエンドの戻り先の誤りなど）。正解と
                            # 覚えず、ゲームの不具合の候補としてループに渡す（S-07）
                            self.went_back.append((self.last_leaf, ctx, list(self.scenes_after)))
                        else:
                            if self.last_leaf not in self.wrong and self.last_leaf[0] not in self.proceeds:
                                self.right.add(self.last_leaf)
                            self.judged.append((self.last_leaf, True))
                            self.solved.add(self.last_leaf[0])
                    self.last_leaf = None
                    self.ctx_seen.add(self.ctx)
                    break
            else:
                return None
        flow = self.active
        for i in range(self.index, len(flow.steps)):
            if self.is_done(i):
                continue  # 同じ選び方で一度済ませた手順（読んだ思い出をもう一度読む、など）は飛ばす
            if flow.steps[i].when.match(state, opened_by):
                if flow.steps[i].when.screen is None:
                    # scene だけで書いた手順（思い出を読む）は、あとの手順の画面が手前に出ていれば、そちらを先にする。
                    # scene が何をいつ出すかはエンジンごとに違い、画面が先へ進んでも scene が変わらないことがある
                    # （Naninovel のパッケージ 0.16.0 までは、思い出を読み終えてロードで要約に戻っても、次のコマンドを実行
                    # するまで scene が思い出のスクリプトのままだった。Naninovel は Unity の Scene を1つのまま、ロードで
                    # スクリプトの再生位置だけを戻すため）
                    later = next((j for j in range(i + 1, len(flow.steps))
                                  if flow.steps[j].when.screen is not None and not self.is_done(j)
                                  and flow.steps[j].when.match(state, opened_by)), None)
                    if later is not None:
                        i = later
                if i != self.index:
                    self.silent_picks = 0
                    if self._entry is not None and self._entry[1] == self.index and i > self.index:
                        self.step_entries.pop(self._entry, None)  # 前に入った手順から、先の手順へ進めた
                    self.index = i
                    if self.ctx is not None and self._enter(flow, i, step_retries):
                        return None
                st = self.stats[flow.name]
                st.furthest = max(st.furthest, i + 1)
                self.idle_since = None
                return flow.steps[i]
        last = flow.steps[-1]
        if self.index == len(flow.steps) - 1 and not last.targets and last.choose is None and last.when.screen is None:
            # 最後の手順（本文を最後まで読むなど）の条件から外れた。押して終える手順がないので、ここで最後まで進めたとする
            if self.ctx is not None:
                self.read_done.append((self.ctx, tuple(self.path)))
            self._complete("最後の手順の条件から外れた")
            return None
        # いまの手順より前の手順の画面に戻った（言葉の一覧から要約へ戻った、要約を閉じて思い出の一覧へ戻った）。
        # 人が戻って選び直すのと同じく、その手順からやり直す。選んだものの並びも、その手順の前までに戻す
        # （戻れないと、先の手順のまま思い出の一覧で何も優先せず、読む前の思い出を選び直せない）
        for j in range(self.index - 1, -1, -1):
            s = flow.steps[j]
            if s.when.screen is None or not s.when.match(state, opened_by):
                continue
            picks = self._picks_before(j)
            if s.once and (_sig(s), tuple(self.path[:picks])) in self.done_once:
                continue
            # 同じ画面に戻る手順が前にもあり、そのあいだに選ぶ手順がなければ、まだ済ませていない once の手順を先にする
            # （言葉の一覧から要約に戻ったとき、まだ読んでいない思い出なら「言葉を選ぶ」より「この思い出を読む」）
            for k in range(j):
                e = flow.steps[k]
                if (e.once and e.when.screen == s.when.screen and self._picks_before(k) == picks
                        and (_sig(e), tuple(self.path[:picks])) not in self.done_once):
                    j, s = k, e
                    break
            self.index, self.path, self.idle_since = j, self.path[:picks], None
            self._entry = None  # 前の手順へ戻るのは、入り直しとして数えない（その先の手順へまた入るときに数える）
            return s
        # 流れの始まりの画面にいるなら、まだ流れの中
        if flow.start.match(state, opened_by) or any(s.when.match(state, opened_by) for s in flow.steps[: self.index]):
            self.idle_since = None
            return None
        if self.idle_since is None:
            self.idle_since = now
        elif now - self.idle_since >= idle_sec:
            self._break(f"手順 {self.index + 1}（{flow.steps[self.index].note or flow.steps[self.index].when}）で、"
                        "流れのどの画面でもなくなった")
        return None

    def _enter(self, flow: Flow, i: int, limit: int) -> bool:
        """手順 i に前の手順から入った。同じ質問・同じ選び方で limit 回より多く入っていれば、その質問をあきらめて True。"""
        assert self.ctx is not None
        self._entry = (self.ctx, i, tuple(self.path))
        self.step_entries[self._entry] += 1
        if limit <= 0 or self.step_entries[self._entry] <= limit:
            return False
        ctx = self.ctx
        self.abandoned.add(ctx)
        self.events.append(
            f"流れ「{flow.name}」の `{ctx[1]}` で、手順 {i + 1}（{flow.steps[i].note or flow.steps[i].when}）に同じ選び方で"
            f" {limit} 回入っても先の手順へ進めなかったので、この質問では流れに沿うのをやめた（開示の状態が変わるまで。"
            "手順のボタンが押しても届かない・反応しない可能性がある）"
        )
        self._break("同じ手順に入り直し続けた")
        return True

    def _picks_before(self, i: int) -> int:
        """手順 i より前に選んだものの数（once でない、押す・選ぶ手順の数）。"""
        flow = self.active
        if flow is None:
            return 0
        return sum(1 for s in flow.steps[:i] if not s.once and s.picks)

    def is_done(self, i: int) -> bool:
        """手順 i が once で、いまの選び方で一度済ませたか。"""
        flow = self.active
        return (flow is not None and flow.steps[i].once
                and (_sig(flow.steps[i]), tuple(self.path[:self._picks_before(i)])) in self.done_once)

    def done_steps(self) -> list[Step]:
        """いまの選び方で済ませた once の手順（そのボタンは後回しにする）。"""
        flow = self.active
        return [s for i, s in enumerate(flow.steps) if self.is_done(i)] if flow is not None else []

    def offer(self, options: list[str]) -> None:
        """いまの手順で選べるもの（押しても反応しないと見込んでいるものを除く）を覚える。"""
        step = self.step
        if self.ctx is None or not options or step is None or step.once or not step.picks:
            return
        self.options.setdefault((self.ctx, tuple(self.path)), set()).update(options)

    def exhausted(self, option: str) -> bool:
        """いまの選び方に option を足した枝を、すべて試し終えたか（外れだった）。選ぶ手順でなければ見ない。"""
        step = self.step
        if self.ctx is None or step is None or not step.picks:
            return False
        return self._exhausted(self.ctx, (*self.path, option), 0)

    def spent(self) -> bool:
        """いままで選んだものの枝（いま選んでいる思い出）を、すべて試し終えたか（言葉をすべて試した、言葉が1つもない）。"""
        return self.ctx is not None and bool(self.path) and self._exhausted(self.ctx, tuple(self.path), 0)

    def dead_path(self) -> bool:
        """いままで選んだもののどこかが、行き止まり（言葉がまだない思い出など）か。"""
        return self.ctx is not None and any((self.ctx, tuple(self.path[:k])) in self.dead
                                            for k in range(1, len(self.path) + 1))

    def all_spent(self) -> bool:
        """いまの質問で、試せる組み合わせをすべて試し終えたか（ほかに選び直す道がない）。"""
        return self.ctx is not None and self._exhausted(self.ctx, (), 0)

    def abandon(self, limit: int) -> bool:
        """すべて試し終えた質問で、選ぶ手順のボタンを limit 回押しても進めなければ、その質問をあきらめる
        （開示の状態が変わるまで、その質問では流れに沿わない）。あきらめたら True。"""
        ctx = self.ctx
        if ctx is None or self.active is None or ctx not in self.exhausted_noted or self.exhausted_picks[ctx] < limit:
            return False
        self.abandoned.add(ctx)
        self.events.append(
            f"流れ「{ctx[0]}」の `{ctx[1]}` で、試せる組み合わせをすべて試したあと、選び直して {limit} 回押しても"
            "先に進めなかったので、この質問では流れに沿うのをやめた（開示の状態が変わるまで）"
        )
        self._break("試し終えた質問をあきらめた")
        return True

    def give_up_silent(self, limit: int) -> bool:
        """選ぶ手順のボタンを続けて limit 回押して、どれも反応しなければ、その画面では流れに沿うのをやめる（その画面が
        閉じるまで、どの流れも始めない）。やめたら True。limit が 0 以下ならやめない。

        開示されていない（伏せ字の）項目ばかりの一覧で、開示済みの項目を選ぶ手順に沿い、反応しない項目を 3 分押し続けた。
        閉じるボタンも Esc も押さなかったので、S-06（どの操作にも反応しない）になった。"""
        flow, step = self.active, self.step
        if limit <= 0 or flow is None or step is None or self.silent_picks < limit:
            return False
        screen = step.when.screen
        self.events.append(
            f"流れ「{flow.name}」の手順 {self.index + 1}（{step.note or step.when}）で、選ぶボタンを続けて {limit} 回押しても"
            f"反応しなかったので、{'`' + screen + '` が閉じるまで' if screen else 'しばらく'}流れに沿うのをやめた"
        )
        self.paused_screen = screen
        self.silent_picks = 0
        self._break("選ぶボタンが反応しなかった")
        return True

    def no_button(self) -> None:
        """決まったボタンを押す手順の画面に、そのボタンがない（ほかのボタンはある）。どの選び方でも先へ進めないので、
        選び方の行き止まりにはせず、この場面では流れに沿うのをやめる（開示の状態が変わるまで）。

        ゲームが思い出を読ませるために一覧を開いた場面を、質問に答える流れとみなした。言葉の画面に
        答えるボタンがなかったので、言葉ごとに行き止まりと数え、「すべて試しても先に進めなかった」と書いた。一覧を
        閉じれば先へ進む場面だった。"""
        flow, ctx = self.active, self.ctx
        if flow is None or ctx is None:
            return
        step = flow.steps[self.index]
        self.abandoned.add(ctx)
        self.events.append(
            f"流れ「{flow.name}」の `{ctx[1]}` で、手順 {self.index + 1}（{step.note or step.when}）のボタンが画面に"
            "なかったので、答える場面ではないとみなし、この場面では流れに沿うのをやめた（開示の状態が変わるまで）"
        )
        self._break("手順のボタンが画面になかった")

    def charge(self, now: float, limit: float, gap: float) -> bool:
        """いまの質問で流れに沿っている時間を数える。limit 秒を超えたら、このランではその質問の流れに沿うのをやめて
        True。gap 秒より長く呼ばれなかったあいだ（流れの外・止まっていた）は数えない。limit が 0 以下なら数えない。"""
        last, self._charged_at = self._charged_at, now
        ctx = self.ctx
        if limit <= 0 or ctx is None or self.active is None or last is None or ctx in self.timed_out:
            return False
        if 0 < now - last <= gap:
            self.question_sec[ctx] += now - last
        if self.question_sec[ctx] < limit:
            return False
        self.timed_out.add(ctx)
        self.question_sec[ctx] = 0.0  # 戻ってきたら、また limit 秒まで答える
        self.timeouts[ctx] += 1
        self.events.append(
            f"流れ「{ctx[0]}」の `{ctx[1]}` で、{limit / 60:g} 分流れに沿っても答えられなかったので、しばらくこの質問から"
            "離れ、プレイの目的を「画面を見て回る」にした（プロファイルに正解を書けば、正解に沿って答える）"
        )
        self._break("時間をかけても答えられなかった")
        return True

    def _exhausted(self, ctx: Ctx, path: Path, depth: int) -> bool:
        if (ctx, path) in self.leaves:
            return True
        opts = self.options.get((ctx, path))
        if not opts or depth > 32:
            return False
        return all(self._exhausted(ctx, (*path, o), depth + 1) for o in opts)

    def dead_end(self) -> None:
        """いまの選び方は、手順の画面で選べるものが1つもない行き止まり（外れと同じに扱う）。

        前の once の押す手順（この思い出を読む）を、この選び方でまだ済ませていなければ、行き止まりにしない
        （読む前の思い出の言葉の一覧が空なのは当たり前で、読めば言葉が開示される）。"""
        flow = self.active
        if self.ctx is None or not self.path or flow is None:
            return
        for i, s in enumerate(flow.steps[:self.index]):
            if s.once and s.targets and (_sig(flow.steps[i]), tuple(self.path[:self._picks_before(i)])) not in self.done_once:
                return
        self.leaves.add((self.ctx, tuple(self.path)))
        self.dead.add((self.ctx, tuple(self.path)))

    def forget_reveals(self, why: str) -> None:
        """ゲームの進み具合が入れ替わった（起動し直した、流れの外でセーブをロードした）。読んだ思い出（once の手順）と
        行き止まりは、開示の状態で変わるので忘れる（外れと分かった答えは、開示の状態によらないので覚えておく）。

        思い出を読んだあと起動し直して、はじめから遊んだ（開示が消えた）のに、読んだと覚えていたので
        読み直さず、言葉のない思い出で「言葉を選ぶ」と空の言葉の一覧を閉じるのを繰り返した。"""
        if not self.done_once and not self.dead:
            self.abandoned.clear()
            self.exhausted_picks.clear()
            self.step_entries.clear()
            return
        self.events.append(f"{why}ので、読んだ思い出など一度済ませた手順（{len(self.done_once)} 件）と行き止まり"
                           f"（{len(self.dead)} 件）を忘れた（開示の状態が変わるため）")
        self.leaves -= self.dead - self.wrong
        self.dead.clear()
        self.done_once.clear()
        # 開示が変われば、あきらめた質問にも新しい選び方があるかもしれない
        self.abandoned.clear()
        self.exhausted_picks.clear()
        self.step_entries.clear()

    def note_exhausted(self) -> None:
        """いまの手順で選べるものの枝を、すべて試し終えた（同じ質問で、試せる組み合わせがもうない）。"""
        if self.ctx is None or self.ctx in self.exhausted_noted:
            return
        self.exhausted_noted.add(self.ctx)
        tried = sum(1 for c, _p in self.leaves if c == self.ctx)
        note = (f"流れ「{self.ctx[0]}」の `{self.ctx[1]}` で、試せる組み合わせ（{tried} 通り）をすべて試しても先に進めなかった"
                f"（手順 {self.index + 1}。まだ開示されていないものが答えか、進めない不具合の可能性がある）")
        self.exhausted_notes[self.ctx] = note
        self.events.append(note)

    def least_picked(self, options: set[str]) -> set[str]:
        """いまの選び方に足したとき、このランで選んだ回数がいちばん少ないもの。"""
        if self.ctx is None or not options:
            return set(options)
        counts = {o: self.picked[(self.ctx, (*self.path, o))] for o in options}
        low = min(counts.values())
        return {o for o, n in counts.items() if n == low}

    def tried(self, option: str) -> bool:
        """いまの選び方に option を足した枝を、前に試しはじめたことがあるか（同じ思い出の、ほかの言葉を試すため）。"""
        step = self.step
        if self.ctx is None or step is None or not step.picks:
            return False
        p = (*self.path, option)
        return (self.ctx, p) in self.options or (self.ctx, p) in self.leaves

    def seen(self, label: str, name: str, text: str | None) -> None:
        """ボタンを押して反応があった（流れの中でも外でも）。流れの選ぶ手順に当たるボタンなら、その画面で最後に選んだもの
        として覚える。どれかの流れの once の手順のボタンなら、そのとき選んでいたもので済ませたと覚える。"""
        for flow in self.flows:
            for i, st in enumerate(flow.steps):
                if not st.targets or st.when.screen is None or not label.startswith(st.when.screen + "/"):
                    continue
                if not st.presses(label, name, text):
                    continue
                if st.once:
                    path = self._picked_before(flow, i)
                    if path is not None:
                        self.done_once.add((_sig(st), path))
                elif st.picks:
                    self.last_pick[st.when.screen] = label

    def read_before(self, label: str, name: str, text: str | None) -> bool:
        """どれかの流れの once の手順のボタンで、いま選んでいるもの（各画面で最後に選んだもの）で済ませたことがあるか
        （読んだ思い出の「この思い出を読む」）。流れの外や、once を書いていない流れでも、押すのを後回しにするのに使う。"""
        for flow in self.flows:
            for i, st in enumerate(flow.steps):
                if (st.once and st.targets and st.when.screen is not None and label.startswith(st.when.screen + "/")
                        and st.presses(label, name, text)):
                    path = self._picked_before(flow, i)
                    if path is not None and (_sig(st), path) in self.done_once:
                        return True
        return False

    def read_next(self, option: str) -> bool:
        """いまの流れの選ぶ手順で option を選ぶと、次の手順（once を書いていない、決まったボタンを押す手順）を、どれかの
        流れの once の手順として、その選び方で済ませているか（質問の流れで読んだ思い出を、「思い出を読む」で選び直す）。

        済ませた手順のボタンは後回しにする（read_before）ので、選んでも次の手順へ進めない。目標の順位を後ろにするのに使う。"""
        flow, i = self.active, self.index
        if flow is None or i + 1 >= len(flow.steps) or flow.steps[i].when.screen is None:
            return False
        nxt = flow.steps[i + 1]
        if nxt.once or not nxt.targets or nxt.picks:
            return False
        screen = flow.steps[i].when.screen
        saved = self.last_pick.get(screen)
        self.last_pick[screen] = option
        try:
            for other in self.flows:
                for k, st in enumerate(other.steps):
                    if st.once and _sig(st) == _sig(nxt):
                        path = self._picked_before(other, k)
                        if path is not None and (_sig(st), path) in self.done_once:
                            return True
            return False
        finally:
            if saved is None:
                del self.last_pick[screen]
            else:
                self.last_pick[screen] = saved

    def _picked_before(self, flow: Flow, i: int) -> Path | None:
        """流れ flow の手順 i より前の選ぶ手順で、各画面で最後に選んだものの並び。分からない手順があれば None。"""
        out: list[str] = []
        for st in flow.steps[:i]:
            if st.once or not st.picks:
                continue
            got = self.last_pick.get(st.when.screen) if st.when.screen is not None else None
            if got is None:
                return None
            out.append(got)
        return tuple(out)

    def pressed(self, label: str, name: str, responded: bool, choice_text: str | None = None,
                text: str | None = None) -> None:
        """押した結果。手順のボタン（選択肢）で反応があれば、選んだものとして覚える。最後の手順なら、最後まで進めたとする。"""
        flow, step = self.active, self.step
        if flow is not None and step is not None and step.picks and step.targets and choice_text is None and (
                step.when.screen is None or label.startswith(step.when.screen + "/")) and step.presses(label, name, text):
            self.silent_picks = 0 if responded else self.silent_picks + 1
        if flow is None or step is None or not responded:
            return
        if choice_text is None:
            # いまの手順より前の once の手順のボタン（言葉を選ぶ画面から戻って思い出を読み直したなど）も、済ませたと覚える
            for i, s in enumerate(flow.steps[:self.index]):
                if (s.once and s.targets and (s.when.screen is None or label.startswith(s.when.screen + "/"))
                        and s.presses(label, name, text)):
                    self.done_once.add((_sig(flow.steps[i]), tuple(self.path[:self._picks_before(i)])))
        if choice_text is not None:
            if step.choose is None or (step.choose and not any(fnmatchcase(choice_text, p) for p in step.choose)):
                return
            picked = choice_text
        else:
            if step.when.screen is not None and not label.startswith(step.when.screen + "/"):
                return
            if not step.targets or not step.presses(label, name, text):
                return
            picked = label
        if step.once:
            self.done_once.add((_sig(step), tuple(self.path[:self._picks_before(self.index)])))
        elif step.picks:
            # 同じ手順で選び直したら置き換える（思い出を選んで反応があったが、要約が出ずに一覧のままだったなど）
            self.path = [*self.path[:self._picks_before(self.index)], picked]
            if self.ctx is not None:
                self.picked[(self.ctx, tuple(self.path))] += 1
                if self.ctx in self.exhausted_noted:
                    self.exhausted_picks[self.ctx] += 1
        if self.index == len(flow.steps) - 1:
            self._answer(label)

    def answer_pressed(self, label: str) -> None:
        """選ぶ代わりに押すのが正解のボタン（プロファイルの answers の press。何も選ばずに一覧を閉じるなど）を押して、
        反応があった。最後の手順まで進めたときと同じく、答えたとする。押したボタンを、選んだものの並びの最後に置く。

        答えたとしないと、流れが続いたまま次の質問の画面が開き、前の質問のつもりで同じボタンを押し続ける
        （何も選ばずに閉じる質問のすぐあとの質問で、閉じるボタンを 3 分半押し続けた）。"""
        if self.active is None:
            return
        self.path = [*self.path[:self._picks_before(self.index)], label]
        if self.ctx is not None:
            self.picked[(self.ctx, tuple(self.path))] += 1
        self._answer(label)

    def _answer(self, label: str) -> None:
        flow = self.active
        assert flow is not None
        if self.ctx is not None:
            self.leaves.add((self.ctx, tuple(self.path)))
            self.last_done, self.lines_after = self.ctx, 0
            self.last_leaf = (self.ctx, tuple(self.path))
            self.scene_after = False
            self.scenes_after = []
            self.question_at = self._question_start(flow, self.ctx[1])
        self._complete(f"`{label}`")

    def _complete(self, how: str) -> None:
        assert self.active is not None
        if self._entry is not None:
            self.step_entries.pop(self._entry, None)  # 最後まで進めた（入った手順から先へ進めた）
            self._entry = None
        self.stats[self.active.name].completed += 1
        self.events.append(f"流れ「{self.active.name}」を最後まで進めた（{how}）")
        self.active = None
        self.idle_since = None

    def title_returned(self) -> None:
        if self.active is not None:
            self._break("タイトルに戻った")
        # 答えのあとタイトルに戻った（バッドエンドなど）なら、その答えの当たり外れは分からない
        self.last_leaf = None
        # タイトルからは、はじめから遊ぶかセーブをロードするので、開示の状態が変わる
        self.forget_reveals("タイトルに戻った")

    def _break(self, why: str) -> None:
        assert self.active is not None
        st = self.stats[self.active.name]
        st.broken = (st.broken + [why])[-3:]
        self.active = None
        self.idle_since = None

    def summary(self) -> list[str]:
        out = []
        for f in self.flows:
            st = self.stats[f.name]
            if not st.started:
                out.append(f"流れ「{f.name}」は一度も始まらなかった（始まりの条件: {f.start}）")
                continue
            line = (f"流れ「{f.name}」: {st.started} 回始め、{st.completed} 回最後まで進めた。"
                    f"いちばん先まで進んだのは手順 {st.furthest}/{len(f.steps)}")
            if st.furthest:
                s = f.steps[st.furthest - 1]
                line += f"（{s.note or s.when}）"
            if st.retried:
                tried = sum(1 for c, p in self.leaves - self._loaded_leaves if c[0] == f.name)
                line += f"。同じ質問でもう一度始めた（前の組み合わせが外れだった）のは {st.retried} 回、試した組み合わせは {tried} 通り"
            if st.broken:
                line += "。途切れたところ（直近）: " + " / ".join(st.broken)
            out.append(line)
        new = len(self.wrong) - self.wrong_loaded
        if self.wrong_loaded or new:
            out.append(f"流れの答えで、前のランまでに外れと分かっていた組み合わせ {self.wrong_loaded} 通りを避けた。"
                       f"このランで新しく外れと分かったのは {new} 通り（runs/_experience/<ゲーム>.json の flow_wrong に覚える）")
        if self.deliberate_wrong:
            out.append(f"正解が分かっている質問で、わざと外れを {self.deliberate_wrong} 回答えた"
                       "（バッドエンド・外れへの返事を確かめるため。ランの目的の wrong_answer_prob）")
        new_right = len(self.right) - self.right_loaded
        if self.right_loaded or new_right:
            out.append(f"流れの答えで、前のランまでに正解と分かっていた組み合わせは {self.right_loaded} 通り。"
                       f"このランで新しく正解と分かったのは {max(new_right, 0)} 通り"
                       "（runs/_experience/<ゲーム>.json の flow_right に覚える）")
        keep = ("すべて試しても", "わざと外れ", "外れのはず", "正解のはず", "当たり外れは数えない")
        # 「すべて試しても先に進めなかった」と書いたあと、同じランでその質問に正解したなら、記録に出さない。選べるものの
        # 文字をまだ読めず、プロファイルの正解と照らせないうちに書くことがある（そのすぐあとに正解したのに、不具合の
        # 可能性として「要確認」に出た）
        stale = {n for c, n in self.exhausted_notes.items() if c in self.solved}
        return out + [e for e in self.events if any(k in e for k in keep) and e not in stale]
