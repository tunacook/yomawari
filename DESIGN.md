# Yomawari 設計書

Unity製ノベルゲームのビルド（macOS `.app` / Windows `.exe`）を、人がゲームを見ていない間（寝ている間・外出中・仕事中・家事中など）に自動でプレイし、クラッシュ・ハング・進行不能・表示異常を検出して Markdown のレポートにまとめるハーネス。

- 正式名: Yomawari（夜回り）
- CLIコマンド: `yomawari`（エイリアス `ymw`）
- リポジトリ/パッケージ名: `yomawari`

---

## 1. 目的と前提

### 目的
ゲームを通しでプレイして、ゲーム側の実装の不具合と、人の手では再現しづらい問題を見つける。

- 人の手では再現しづらい問題とは、壊れやすいタイミング（演出・遷移・ロードの途中など）への入力、何時間も遊んだときにだけ出るもの（メモリの増加・解放漏れ）、分岐・組み合わせ・寄り道を総当たりしたときにだけ出るもの
- 土台は通しプレイ。人が遊ぶように本編を最初から最後まで進める。寄り道・イレギュラーな操作・自分のセーブのロードのように本編から離れる操作は、不具合を見つける目的があるときだけ行う（§9「ランの目的」「プレイの目的」）。目的なく離れて進めなくなると、後半の不具合を見つけられない。バックログの巻き戻しは人も使う正常な機能なので、通しプレイの中で使ってよい。別の選択肢を試す、巻き戻したあとの表示を確かめる、のように目的を持って巻き戻してもよい
- 見つけるのはゲームの不具合で、ハーネスが進め方を分からずに止まることではない。進めなかったときは、ゲームの不具合かハーネスの進め方の問題かをレポートから切り分けられるようにする（どこで何を試して進めなかったか）
- 見つけた不具合には、ゲームのリポジトリで直せるように、再現手順（操作列）と証跡（ログ・画面）を添える

### やりたいこと
- 本編を最後まで通しで進めながら、クラッシュ・ハング・進行不能・表示異常・エラーログに気づく
- 意図しない UI 操作・OS 操作を壊れやすいタイミングに差し込み、クラッシュや進行不能に気づく
- 無人で数時間〜一晩回し、終わったらレポートを読むだけで済む
- 問題を深刻度別に分類し、再現手順と証跡を添える

### 前提・決定事項
| 項目 | 決定 |
|---|---|
| 対象 | Unity エディタではなくビルド済みの `.app` / `.exe`。Development Build でもリリースビルドでも動く |
| 対象のゲームの種類 | 本文と選択肢で進むノベルゲーム。マップを移動するゲーム、ポイントアンドクリックのゲーム、アイテムインベントリのあるゲームは今のところ想定しない（要望や、開発者（tunacook）が作りたいゲームに応じて対応するかもしれない） |
| ゲーム→ハーネス | Player.log に出る `[YOMAWARI]` 接頭辞の1行JSONのみ（一方向） |
| ハーネス→ゲーム | OS レベルのマウス・キーボード入力のみ |
| ゲーム内Probe（ソケット等） | 作らない |
| 入力デバイス | 当面マウス＋キーボードのみ。ゲームパッドは後日 |
| 実行環境 | 主に M3 Mac（Apple Silicon）。Windows は後日、同じハーネスを Windows 機に置く |
| 負荷 | ローカル負荷はかけてよい |
| 通知 | 不要。完了後に Markdown を開くだけ |
| 謎解き・選択の正解 | プロファイルに書ける（`[[flow]]` の `answers`）。使うかはランの目的で決め、正解が分かっていても、わざと外れを答えてバッドエンドや外れの返事を確かめる。書いていない質問は AI に順位を付けさせて試し、見つけた正解をハーネスが覚える（§9「答えの選び方」） |
| AI | 判定と制御は原則コード（ルールベース）。AI はローカルモデル（Ollama）を補助に使う。画面を見てゲームの進め方を把握することは AI に期待しない。初めて遊ぶ人が迷わないかといった UX は、開発者が展示会や試遊の様子を見て判断する |
| ゲーム固有の仕様 | 3層で定義する。エンジンの標準部品から自動で読み取る、ハーネスがボタンの文字・名前・見た目から推定して押した結果で確定する、テストのやり方をゲームのプロファイル（設定ファイル）に書く（§9「ゲーム固有の仕様」） |
| 対象のゲームの実装 | Yomawari の概念（インターフェース、コンポーネント、属性、専用のタグなど）をゲームのコードに入れない。ゲーム側の作業はパッケージを入れることとプロファイルを置くことだけ。パッケージは、ゲームの外からは分からないこと（ボタン・選択肢の矩形と種類、本文の表示、シナリオの区切りの切り替え、エラーログなど）を、ゲームのコードに手を入れずに Player.log へ出す（§3）。同じ Unity でも、ノベルゲームのアセット（Naninovel・宴など）ごとに、シナリオの進め方・ロードで戻すもの・設定の持ち方が違う。パッケージは Unity 共通の部分と、アセットごとのアダプタに分け、アセットの違いはアダプタが吸収して、§3 の共通の意味でイベントを出す。ハーネスはどのアセットかを区別しない。ハーネスの入力は OS のマウス・キーボードだけなので、押す場所は `[YOMAWARI]` 行から得る。そのほかは、エンジンの標準部品から読み取るか、人がボタンを見て察するようにハーネスが推定し、押した結果で確定する |
| 言語 | Python 3.15+、arm64 ネイティブ、環境管理は uv |

### やらないこと（現時点）
- ゲーム内にソケット型の操作受付Probeを入れること
- 選択肢・ボタンの矩形を OCR で探すこと（矩形はログで得る。画面から読むのはボタンの文字だけ。§9「画面の文字を読む」）
- スマホ等への通知
- ゲームパッド入力（`InputDriver` の差し替え口だけ用意）
- シナリオ本文の内容の正しさの判定
- 画面を見てゲームの進め方を AI に把握させること（進め方はゲームのプロファイルに書く）
- レベルデザインや UX の調整（難しさ・分かりやすさの良し悪しの判断）。Yomawari が見つけるのは不具合で、調整は開発者が担う

---

## 2. システム構成

### システムごとの担当
| システム | 中身 |
|---|---|
| macOS標準機能 | `caffeinate`（スリープ防止）、画面収録・入力API |
| Unityビルド（C#） | ゲーム本体、`com.tunacook.yomawari` パッケージ（`[YOMAWARI]` 行の出力） |
| Pythonハーネス | ウォッチドッグ（別プロセス）、ハーネス本体（センサー、ファジング、検出器、後処理） |
| Ollama（ローカル） | テキストモデル（操作選択・任意）、画像対応モデル（画面判定・誤検知除去・再現手順の文章化） |
| ファイル | `yomawari.toml`、`rules.yaml`、Player.log、`runs/` |

### システム間のやりとり
| 経路 | 手段 |
|---|---|
| 人 → ウォッチドッグ | `yomawari run`（ラン中は `caffeinate` でスリープを防ぐ） |
| ウォッチドッグ → ゲーム | プロセス起動（`-yomawari`、`-logFile` を自動付与） |
| ゲーム → ハーネス | `YomawariLog` → Player.log → センサーがtail |
| ハーネス → ゲーム | OS入力（`pyautogui`） |
| ハーネス → ゲーム（観測） | 画面キャプチャ、ウィンドウ情報、プロセス統計 |
| ハーネス ↔ Ollama | `http://localhost:11434` へのHTTP（`httpx`） |
| 後処理 → runs/ | JSONL、証跡、`report.md`、完了後に `open` |

### ハーネス本体内部のデータの流れ
```
センサー群 ──(イベント)──> イベントバス ──┬─> 状態トラッカー ──> 戦略(Decider) ──> ガード ──> InputDriver
                                         ├─> 検出器群（rules.yaml） ──> ISSUE候補
                                         └─> events.jsonl 書き込み
```
- `asyncio` で1プロセス内に並行実行
- 検出器は戦略とは独立にイベントを購読する

---

## 3. ゲーム側: YomawariLog（C#）

ゲーム側は UPM パッケージ `com.tunacook.yomawari`（このリポジトリの `unity/com.tunacook.yomawari/`）。ゲームの `Packages/manifest.json` に Git URL を1行足すと入り、`RuntimeInitializeOnLoadMethod` で自動で始まるので、ゲームのコードからは呼ばない。ゲーム本体はこのパッケージに依存しないので、外すときは manifest の1行を消せばよい。

- `Debug.Log` で `[YOMAWARI]` 接頭辞の1行JSONを出す（Player.log に混ざって書かれる）。`LogOption.NoStacktrace` を付け、Log にスタックを付ける設定でも行にスタックを付けない
- `Application.logMessageReceived` を購読し、Error / Exception / Assert を `log_error` イベントとして出す。Player.log の本文からは Log と Error を区別できない（Stack Trace Logging の設定次第でどちらにもスタックが付く）ので、L-01 はこのイベントで判定する。対象はメインスレッドのログだけ（別スレッドの例外は後日）
- 数値は `CultureInfo.InvariantCulture` で書く（小数点がカンマになるロケールでも JSON が壊れないように）

### 共通の部分とアセットごとのアダプタ
Unity のゲームでも、ノベルゲームのアセットによって進め方が違う。Naninovel は全編を Unity の Scene 1つで動かし、スクリプトを切り替えて進める。ロードではスクリプトの再生位置だけを戻し、本文もコマンドも出し直さない。ほかのアセット（宴など）や、アセットを使わないゲームは、Scene・シナリオの切り替え方もロードで戻すものも違う。

- パッケージは2層に分ける。Unity 共通の部分（`Yomawari`）は、どのゲームでも同じ Unity の仕組み（ログ・フレーム・メモリ・uGUI）から出せるものを出す。アセットごとのアダプタ（いまは `Yomawari.Naninovel` だけ）は、そのアセットのサービス・イベントから、本文・選択肢・シナリオの区切り・セーブとロード・設定・入力の状態を出す
- イベントの意味（下の「イベント一覧」）はアセットによらず1つに決め、アダプタはアセットの振る舞いをその意味に合わせて出す。アセットの癖（ロードでは本文を出し直さない、選択肢の id が表示のたびに変わる、値の向きが逆など）は、アダプタの中で吸収する。各アダプタがどのサービスから何を出すか、アセットの癖をどう吸収したかは、下の「Naninovel のアダプタ」のように、アダプタごとの節に書く
- ハーネスは、どのアダプタが出したかを区別しない（`boot` にもアセットの名前は出さない）。アダプタが出せないイベント・フィールドは出さなくてよく、ハーネスは出ないときも動くようにする（例: アダプタが本文を出さないゲームでも、起動・ハング・エラーログは見られる）
- アダプタが吸収しきれない違いや、古いアダプタの抜けは、ハーネスがアセットを決め打ちせず、どのアセットでもありうる振る舞いとして扱う（例: 画面が先へ進んでも `scene` が変わらない → §9「ゲームの流れ」の手順の進み方）。アセットの名前・コマンド名・サービス名を、ハーネスの判定やコードの既定値に入れない（これまでに外したものは `docs/game-integration.md` §6「ハーネスから外した Naninovel の前提」）
- 新しいアセットに対応するときは、`docs/game-integration.md` §6 の「アダプタが吸収すること」を順に確かめる

### パッケージの構成
| asmdef | 中身 | 依存 |
|---|---|---|
| `Yomawari` | `YomawariFormat`（行の組み立て・エスケープ・矩形の正規化）、`YomawariLog`（boot・log_error）、`YomawariHeartbeat`、`YomawariRect`（`RectTransform` → 正規化矩形） | なし |
| `Yomawari.Tests.Editor` | EditMode テスト（ゲームの manifest の `testables` に入れると Test Runner に出る） | `Yomawari` |
| `Yomawari.Naninovel` | `YomawariNaninovel`（サービスのイベントから `scene` / `line` / `line_done` / `choices_done` / `save` / `load`）、`YomawariUiWatcher`（表示中の UI を 0.2 秒ごとに見て `menu` / `menu_close` / `choices` / `transition`）。Naninovel 1.21 以上があるときだけコンパイル（`versionDefines` + `defineConstraints`） | `Yomawari`、Naninovel、uGUI |

組み込み手順は [docs/game-integration.md](docs/game-integration.md)。Naninovel のイベントで取れないゲーム固有の UI を観察するときは、ゲームのリポジトリに小さな asmdef を作り、そこからゲームの UI を読んで `YomawariLog.Emit` を呼ぶ。ゲーム本体の asmdef からは参照しない。

### 有効化
- 起動引数 `-yomawari` があるときだけ出力する（製品版では出ない）
- リリースで消える `[Conditional]` 属性は使わず、実行時フラグで判定する

### 行フォーマット
- 1イベント＝1行。本文中の改行・引用符は必ずエスケープ
- 共通フィールド: `seq`（連番、欠落検出用）、`t`（realtimeSinceStartup）、`f`（frameCount）、`ev`
- 矩形は画面に対する正規化座標 `[x0, y0, x1, y1]`（0〜1、左上原点）。`RectTransformUtility.WorldToScreenPoint` で四隅を取り `Screen.width/height` で割る。Unity のスクリーン座標は左下原点なので y を反転する

### イベント一覧（初期）
| ev | 主なフィールド | 用途 |
|---|---|---|
| `boot` | `version`, `build_type`, `build_guid`, `unity`, `data_path` | 起動確認、ビルド取り違え検出（ビルド時刻は実行時に取れないので `build_guid` で代える）。`data_path` はセーブなどを書く場所（Unity では `Application.persistentDataPath`）。OS とビルドの設定（製品名・バンドル ID など）で決まるので、ハーネスは推測せずにこれを退避して見る（§7） |
| `heartbeat` | `fps`, `frame_max`, `gc_mem`, `mem_total`, `mem_gfx`, `audio_db`、種類ごとのメモリ（`mem_tex`, `mem_mesh`, `mem_mat`, `mem_audio`）と数（`n_tex`, `n_mesh`, `n_mat`, `n_asset`, `n_go`, `n_obj`） | 1秒ごと。ハング検出、エイジング、パフォーマンス（§10「パフォーマンス」）。`frame_max` はその1秒でいちばん長かったフレームの時間（ms）。`mem_total` / `mem_gfx` は `ProfilerRecorder` の Total Used Memory / Gfx Used Memory（バイト。読めなければ出さない）。`audio_db` はその1秒の最終出力（`AudioListener.GetOutputData` の左チャンネル）の実効値（dBFS。無音は -100）で、音量の設定が音に効いているかを見る（§10 A-03。パッケージ 0.13.0 から）。種類ごとのメモリ（バイト）と数は `ProfilerRecorder` の Texture Memory / Texture Count、Mesh Memory / Mesh Count、Material Memory / Material Count、Audio Used Memory、Asset Count、Game Object Count、Object Count で、読めるときだけ出す。Audio Used Memory 以外は development build でだけ読める。メモリが増え続けるとき（§10 R-01）、何が増えたかをレポートに書くため（パッケージ 0.21.0 から）。パッケージ 0.7.1 までは `fps` と `gc_mem` だけ |
| `command` | `name`, `kind`, `target`, `line_id` | 本文以外のシナリオのコマンド（演出・制御）を実行し始めたとき。本文は `line` で出す。`name` はシナリオに書く名前、`target` は対象（キャラ・背景・曲など。式なら出さない）。`kind` はアダプタが分かる種類で、`control`（シナリオの流れを変える: 止める・飛ぶ・戻る）、`custom`（ゲームが足したコマンド）、どちらでもなければ null。ハーネスはコマンドの名前ではなく `kind` で、経過に載せるかを決める（名前の付け方はアセットごとに違うため。`kind` は 0.17.0 から）。演出の前後でパフォーマンスが落ちないかを見る（§10 R-07・R-08）。パッケージ 0.8.0 から |
| `scene` | `name` | 進行把握。シナリオの区切り（Unity の Scene、スクリプト、ラベルなど。何を区切りにするかはアダプタが決める）が変わったとき。ロードで別の区切りに戻ったときも、ロードを終えたときに出す。ハーネスは、画面が先へ進んでも `scene` が変わらないことがあるとして扱う（§9「ゲームの流れ」の手順の進み方） |
| `line` | `label`, `line_id`, `speaker`, `text`, `printer`, `append` | 進行把握、テンポ。`label` は本文のある区切り（`scene` の `name` と同じ書き方）、`line_id` は周回・起動をまたいで同じ行を指す文字列 |
| `line_done` | `line_id` | 文字送り完了。操作の待ち合わせ |
| `choices` | `items: [{id, text, rect, locked}]` | クリック候補。並びか矩形が変わったら出し直し、選ばずに消えた（ロールバック・ロードなど）ら `items: []` を出す。選び終えた選択肢（`choices_done` の `id`）と同じ組は、ボタンが消えきるまで出さない（消えきったら忘れるので、ロールバック・ロードで出直したときは出す）。シナリオが解放されて文字を解決できないボタンは、消えたものとして出さない。Naninovel のアダプタは 0.7.0 まで、選んだあと消えていくボタンを同じ `id` で出し直し、消えたことは出さなかった。そのためハーネスは、`choices_done` の済んだ `id` を含む `choices` を、次の `scene` / `load` まで消えたものとして扱う（選んだ直後の本文のあとに出し直すことがあるので、次の `line` では忘れない。`id` は出るたびに変わるので、出直した選択肢を無視することはない） |
| `choices_done` | `id`, `index` | 選択確定。`index` は直前の `choices` の中での順番（不明なら -1） |
| `menu` | `name`, `modal`, `buttons: [{name, rect, type, role, locked, hidden, covered}]`, `scroll` | メニュー表示とクリック候補。押せるボタンの並びか矩形が変わったら出し直す。`rect` はスクロール領域（`RectMask2D` / `Mask`）と画面で切り取った見えている部分。中心が見えていないボタンは `hidden: true` にし、矩形は切り取らない（ハーネスは同じ名前のボタンを出てきた順に `#n` で数えるので、スクロールしても番号が変わらないよう隠れたボタンも並びに残す）。ボタンの文字は出さず、ハーネスが画面から読む（§9「画面の文字を読む」。`Text` / `TMP_Text` のどれか、IL2CPP で型を探せるかに頼らないため。パッケージ 0.6.0 までは `text` を出していたが、ハーネスは使わない）。`role` / `locked` / `hidden` / `covered` は該当するときだけ出す。`covered` は中心をクリックするとエンジンの当たり判定（EventSystem のレイキャスト）がほかの UI に先に当たるボタンで、ハーネスは押さない。`type` は `button` / `toggle` / `dropdown` / `slider` / `input` / `other`。`role` はエンジンの標準部品から分かる役割（`exit` / `external` / `to_title` / `system_setting` / `new_game`。§9 ガード）で、分からなければ出さない。`locked` はエンジンが押せないと分かっているもの。`scroll` はスクロール領域ごとの `{rect, up, down, left, right}`（その方向にまだ項目があるか）。開いたドロップダウンのリスト（標準の `Dropdown` / `TMP_Dropdown`）は、`name` が `<ドロップダウンの name>.List` のモーダルな `menu` として出す |
| `menu_close` | `name` | 応答確認 |
| `transition` | `phase: start/end`, `name` | 操作待ち、進行不能判定 |
| `resolution` | `w`, `h`, `mode` | 起動直後と変化時（`Update` で監視）。描画領域の位置と Retina 倍率の計算（§8）、解像度テスト |
| `input` | `muted`, `advance_muted`, `skip_muted`, `skip_keys`, `toggle_skip_keys` | 起動直後と変化時（0.2 秒ごとに監視）。`muted` はゲームが止めているプレイヤーの入力の id の並びで、id はアセットの入力の名前（レポートで見るためのもの。ハーネスの判定には使わない）。`advance_muted` は本文送りの入力が止められているか（どの入力が本文送りかはアダプタが決める。0.17.0 から）。ハーネスは、`advance_muted` が true のあいだの本文送りを S-02 に数えない。`skip_keys` は押しているあいだスキップする入力、`toggle_skip_keys` は押すたびにスキップを切り替える入力に割り当てられたキーボードのキー（Unity の Input System のキーの名前。`ctrl`・`tab` など）、`skip_muted` はスキップの入力がどちらも止められているか（0.20.0 から）。ハーネスは読んだことのある本文をスキップで送る（§9「読んだ本文をスキップで送る」）。パッケージ 0.16.0 から |
| `settings` | `locale`, `locales`, `reveal_speed`, `auto_delay`, `master_volume`, `bgm_volume`, `sfx_volume`, `voice_volume`, `voice_locale`, `skip_mode`, `font`, `font_size`, `quality`, `screen_mode`, `resolution` | 起動直後と変化時（0.2 秒ごとに監視、値は小数第 3 位まで）。ゲームの設定の値。フィールドの名前と値の決まりはアセットによらず1つで、アダプタはアセットの設定をこの名前に当てて出し、アセットにない項目は出さない。`locale` は言語タグ（`locales` は使える言語の一覧）、`reveal_speed` は本文の出る速さ（大きいほど速い）、音量は 0〜1、`resolution` は `"1280x720"`。`quality`・`screen_mode`・`resolution` は Unity 共通の値（`QualitySettings`・`Screen`）。ゲームがこのうちどれをプレイヤーに変えさせるかは、パッケージには分からないので、プロファイルの `[settings]` に書く（§9「設定を変えに行く」）。設定画面がゲーム独自の部品でも、値はアセットのサービスから読める。ハーネスは、押して値が変われば反応ありとする（設定画面の選択肢・スライダーは、押しても画面の並びが変わらない）。パッケージ 0.10.0 から |
| `selected` | `menu`, `name`, `nth` | 変化時（0.2 秒ごとに監視）。エンジンのフォーカス（`EventSystem.current.currentSelectedGameObject`）があるボタン。Enter・Space で押されるのはこのボタン。`menu` はそのボタンを含む表示中の `menu` のうちいちばん内側のもの、`nth` は `menu` の `buttons` と同じ数え方で、同じ名前のボタンの何番目か（0 から）。`menu` の外のもの・押せないものにフォーカスがあるときは `menu` と `name` を `null` にする。ハーネスは、通常の操作で押さないボタン（ガードの区分が `expect_exit` / `external` / `deny` など）にフォーカスがあるあいだ、Enter を押さない（§9「ガード」）。パッケージ 0.12.0 から |
| `save` / `load` | `slot`, `type`, `phase: start/end` | セーブ検証、分岐の巻き戻し。`type` はセーブの種類（`Normal` プレイヤーが選んだスロット / `Quick` クイックセーブ / `Auto` ゲームが自動でするセーブ）。ロードで戻った位置の `scene` は、`load` の `end` のあとに出す（上の `scene`） |
| `bgm_play` / `bgm_stop` / `voice` / `voice_stop` | `id` | 実際に鳴っている BGM・ボイスが変わったとき（0.2 秒ごとに見る）。`id` は曲・ボイスを指す文字列。再生を頼まれたときではなく、鳴っているかで出す（ボイスが最後まで鳴って終わったときも出す）。0.2 秒より短く止まってまた鳴ったものは、続けて鳴っていたものとする。音声の整合性（§10 A-01〜A-03）。パッケージ 0.13.0 から |
| `error_shown` | `kind` | ゲームがエラー表示を出した（セーブ失敗等） |
| `log_error` | `type`（Error / Exception / Assert）, `message`, `stack` | `logMessageReceived` から出す。L-01 の判定 |
| `log_warning` | `message` | `logMessageReceived` の Warning。L-06 の判定。パッケージ 0.9.0 から |

### Naninovel のアダプタ（`Yomawari.Naninovel`）
Naninovel 1.21 以上があるときだけコンパイルする。Naninovel は全編を Unity の Scene 1つで動かし、スクリプトを切り替えて進めるので、シナリオの区切りはスクリプト。

| ev | どこから出すか | 吸収した癖 |
|---|---|---|
| `scene` | `IScriptPlayer.OnExecute` のメイントラックで、再生位置（`PlaybackSpot`）のスクリプトのパスが変わったとき。`name` はスクリプトのパス | ロードでは再生位置だけが戻り、止まった位置（`@stop` など）ならコマンドを実行しない。`IStateManager.OnGameLoadFinished` でもメイントラックの再生位置を見て、スクリプトが前と違えば出す（0.17.0 から。0.16.0 までは、ロードで別のスクリプトに戻っても、次のコマンドまで出さなかった） |
| `line` | `ITextPrinterManager.OnPrintStarted`。`label` はスクリプトのパス、`line_id` は `<パス>:<行>.<インライン>` | ロードでは本文を出し直さない。ハーネスはいま、セーブを始めたときの本文の行をスロットごとに覚えて戻している（§9「答えの選び方」） |
| `command` | `IScriptPlayer.OnExecute` のメイントラック。`name` はスクリプトに書く名前（`char`・`back`・`spawn`・`bgm` など。別名があれば別名）、`target` は名前のない引数。`kind` は、`Stop`・`Goto`・`Gosub`・`Return` なら `control`、Naninovel のアセンブリの外で定義したコマンドなら `custom` | 本文の `print` もコマンドなので、`command` には出さない |
| `choices` / `choices_done` | `IChoiceHandlerManager` の選択肢のアクターと、`OnChoiceHandled` | 選択肢の `id` は表示のたびに変わる。ハーネスは選択肢を本文で数える |
| `save` / `load` | `IStateManager` の `OnGameSave*` / `OnGameLoad*` | |
| `input` | `IInputManager` の標準の入力（`Continue`・`Skip`・`ToggleSkip`・`AutoPlay`・`Rollback`・`Pause`・`ToggleUI`・`ShowBacklog`）のうち `IsMuted` が true のもの。`advance_muted` は `Continue` が止められているか。`skip_keys`・`toggle_skip_keys` は `Skip`・`ToggleSkip` に割り当てられたキーボードのキーで、Naninovel が入力を作るのと同じ入力の設定（`InputConfiguration` の `InputActions`、なければ Naninovel の既定。`ActionMaps`）から読む。組み合わせのキーとキーボード以外は出さない。Input System がなければ空。`skip_muted` は `Skip` と `ToggleSkip` がどちらも止められているか。`@processInput`、`AddMuter` で一時的に止める方法、入力の処理自体が止まっているのも含めた、実際に効いている状態。入力の割り当てがない id も止められているものとして出る | |
| `settings` | `ILocalizationManager.SelectedLocale` / `AvailableLocales`（0.11.0 から）、`ITextPrinterManager.BaseRevealSpeed` / `BaseAutoDelay`、`IAudioManager` の各音量と `VoiceLocale`、0.15.0 から `IScriptPlayer.SkipMode`（`skip_mode`。列挙の名前）、`IUIManager.FontName` / `FontSize`（`font`・`font_size`。既定は null・-1） | Naninovel の標準の設定画面にある項目がそろう。`BaseRevealSpeed` は大きいほど速いので、そのまま出す |
| `bgm_play` / `bgm_stop` / `voice` / `voice_stop` | `IAudioManager.CollectPlayedBgm` / `GetPlayedVoice`。`id` はリソースのパス | `OnPlayBgm` などは再生・停止を頼まれたときのイベントで、ボイスが最後まで鳴って終わったときには来ないので、鳴っているかを見に行く |
| `menu` の `role` | `TitleExitButton`（exit）、`ControlPanelTitleButton`（to_title）、`TitleNewGameButton`（new_game）、`GameSettingsLanguage` / `Resolution` / `ScreenMode` / `GraphicsDropdown`（system_setting） | §9「ゲーム固有の仕様」① |
| `menu` / `menu_close` / `transition` | `YomawariUiWatcher` が表示中の UI を 0.2 秒ごとに見る（`IUIManager` の UI と、表示中の uGUI の `Selectable`） | |

### Player Settings
- Use Player Log: 有効（デフォルト）
- Stack Trace Logging: Error/Exception は Script Only 以上（`log_error` の `stack` に入る）。Log / Warning は任意（スタックを付けても L-01 の判定に影響せず、`[YOMAWARI]` 行に付くスタックはハーネスが読み飛ばす）
- Development Build で IL2CPP なら「IL2CPP Stacktrace Information」を行番号付きに

---

## 4. Pythonパッケージ

### 言語に Python を選んだ理由
フェーズ1（Player.log の追跡、プロセス監視、ルール判定、レポート）はどの言語でも書ける。差が出るのはフェーズ2以降の次の3つで、どれも Python がいちばん素直に書ける。

| 用途 | Python | Go | Node（TypeScript） |
|---|---|---|---|
| 画像判定（差分、テンプレート照合、表示異常） | `opencv-python` / `numpy` をそのまま使える | gocv は cgo と OpenCV のビルドが必要 | sharp で縮小・差分はできるが、OpenCV 相当は保守が止まりがち |
| OS入力・ウィンドウ情報・スクショ | `pyautogui` / `mss`。ウィンドウ情報は pyobjc で Quartz を直接呼ぶ | robotgo（cgo）か、CoreGraphics を cgo で書く | nut.js / robotjs などネイティブアドオン頼みで、保守がまちまち |
| Ollama | 公式クライアントがある。httpx でも足りる | HTTP で足りる | 公式クライアントがある |

Go や Node の長所と、今それを重視しない理由:
- Go は1バイナリで配布でき、uv も Python も要らない。プロセス監視やタイムアウトも goroutine と context で堅く書ける。いまは手元の Mac で動かすだけで、配布の必要はまだない
- Node は非同期 I/O を素直に書け、レポートを Web の画面にするなら強い。ただし重い部分（画像と OS 入力）でネイティブアドオンの手間が上回る
- Python の弱点のうち、環境構築は uv で、型の弱さは型ヒントで補う。処理は毎秒のログと数秒おきの画像判定なので、速度は問題にならない

複数の機材に配って回したくなったら見直す。そのときも全部を書き換えず、起動と監視だけを Go にして画像判定は Python に残す分け方を先に考える。OS 差分は `platform/` と `input/` に閉じ込めてあるので、この境界で分けられる。

### 依存
`typer`, `rich`, `httpx`, `psutil`, `pyyaml`, `tomlkit`, `pyautogui`, `pyobjc-framework-Quartz` / `pyobjc-framework-Cocoa`（macOS のみ）, `mss`, `numpy`, `opencv-python`（`mss` 以降はフェーズ3から）
（`tomllib` は標準ライブラリ）

### pyproject.toml（抜粋）
```toml
[project]
name = "yomawari"
requires-python = ">=3.15"

[project.scripts]
yomawari = "yomawari.cli:main"
ymw = "yomawari.cli:main"
```
`main()` では `app(prog_name="yomawari")` としてヘルプ表示を統一する。開発時は `uv tool install --editable .`。

### ディレクトリ構成
```
yomawari/
├─ yomawari/
│   ├─ cli.py            # typer エントリポイント
│   ├─ config.py         # yomawari.toml の読み書き、ビルド解決、対話登録
│   ├─ profile.py        # ゲームのプロファイルと yomawari.toml の [guard] / [screens] / [rules] を重ねる
│   ├─ supervisor.py     # 見張り役（ウォッチドッグ）。ハーネス本体を子プロセスで動かし、落ちたら後始末する
│   ├─ watchdog.py       # ハーネス本体。ゲームの起動・再起動・時間予算・復元
│   ├─ launcher.py       # ビルド起動、.app の実行ファイル解決、引数付与
│   ├─ bus.py            # asyncio イベントバス
│   ├─ state.py          # 状態トラッカー
│   ├─ inspector.py      # yomawari inspect
│   ├─ sensors/
│   │   ├─ logtail.py    # Player.log tail、[YOMAWARI] 行と Unity の Error/Exception のパース
│   │   ├─ screen.py     # キャプチャのピクセルの見方（ボタンの明るさなど）と PNG への書き出し
│   │   ├─ frames.py     # 画面を一定の間隔で小さく撮り、frame イベントにする
│   │   ├─ looks.py      # 本文の行の絵をランをまたいで覚えて比べ、look_compare イベントにする（V-06）
│   │   ├─ window.py     # ウィンドウ矩形と、正規化座標 → 画面座標の変換（取得は platform/）
│   │   ├─ process.py    # psutil（CPU・RSS・スレッド数）と、Platform.perf_stats（GPU・マシンの状態）
│   │   └─ crash.py      # クラッシュダンプフォルダ監視
│   ├─ platform/
│   │   ├─ mac.py        # OS固有の差分（パス、権限確認、caffeinate 等）
│   │   └─ win.py
│   ├─ input/
│   │   ├─ base.py       # InputDriver インターフェース
│   │   ├─ mouse_kb.py   # pyautogui 実装
│   │   └─ pointer.py    # 状態の rect を画面座標に直して押す（前面化、押す直前の確認）
│   ├─ fuzz/
│   │   ├─ loop.py       # トリガー → 操作 → 反応の確認（op / op_result イベントを出す）
│   │   ├─ ops.py        # 操作の種類と、状態から候補を作る（UI 上の通常の操作・イレギュラー操作）
│   │   ├─ ops_os.py     # OS上の操作カタログ（フェーズ3）
│   │   ├─ guard.py      # ボタンの区分（[guard.buttons] の名前 → [guard.roles] の役割）
│   │   ├─ decider.py    # Decider: random（状態×操作の試行回数）/ local(Ollama) / jev(将来)
│   │   └─ experience.py # 経験の蓄積（集計ファイルの読み書き）と体験レポート
│   ├─ detect/
│   │   ├─ engine.py     # rules.yaml を読んで評価
│   │   ├─ perf.py       # パフォーマンス（R-01〜R-12）
│   │   └─ visual.py     # 黒画面・静止・SSIM 等の画像特徴量
│   ├─ judge/
│   │   └─ ollama_vlm.py # Judge: 画像対応モデルでの判定
│   ├─ post/
│   │   ├─ digest.py     # 重複排除、統合（「やること」の項目へのまとめ）
│   │   ├─ compare.py    # 前回のランとの比較
│   │   ├─ settings.py   # 「設定」の節（標準の設定項目ごとの扱いと、変わった回数）
│   │   ├─ coverage.py   # 「カバレッジ」の節
│   │   ├─ minimize.py   # 操作列の最小化（デルタデバッギング）
│   │   └─ report.py     # Markdown 生成
│   └─ replay.py
├─ unity/
│   └─ com.tunacook.yomawari/   # ゲーム側の UPM パッケージ（§3）
├─ rules.yaml
├─ yomawari.example.toml
├─ examples/profiles/   # ゲームのプロファイルの記述例（エンジンごと）
├─ tests/
└─ pyproject.toml
```

---

## 5. CLI

### コマンド
```bash
yomawari run [--build NAME | --build-path PATH] [--hours 8] [--purpose stuck|play|buttons|gacha|rta|aging|<足した目的>]
             [--mode fuzz|random|aging] [--seed N] [--no-open]
#   --purpose: ランの目的（§9「ランの目的」）。既定は run.purpose（play）
#   --mode: 目的の mode を上書きする。fuzz: 通常の操作 + イレギュラー操作 / random: 通常の操作のみ / aging: 操作せず観測のみ
yomawari replay <issue-id>
yomawari minimize <issue-id>
yomawari report <run-id>   # 記録（events.jsonl・run.json）から report.md を作り直す。前のものは report.prev.md に残す
yomawari builds list | add NAME PATH | edit NAME | check NAME
yomawari inspect [--build NAME] [--seconds 60] [--click MENU/BUTTON ...]   # 画面の menu とボタン名を見る。押して入力を確かめる
yomawari experience report [--build NAME] [--out PATH]   # 経験の蓄積から体験レポート（Markdown）を出す（§9「経験の蓄積」）
yomawari experience forget [--build NAME | --game NAME] [--roles] [--progress] [--flow-wrong] [--flow-right] [--yes]   # 覚えたことを消す（§9「経験の蓄積」）
yomawari doctor
yomawari prune [--days N] [--dry-run]   # 古いランを消す（§12「runs/ 構成」）。run も始めるときに同じことをする
yomawari restore
```

### ビルドの解決順
1. `--build-path`（その場限り、登録しない）
2. `--build NAME`
3. `yomawari.toml` の `default_build`

### 初回の対話登録
- ビルド未登録で `run` したら、対話でパスを入力させる（Finder からのドラッグ&ドロップ可）
- 入力の正規化: 前後の引用符除去、`\ ` のアンエスケープ、`~` 展開
- 検証: 存在するか / `.app` なら `Contents/Info.plist` の `CFBundleExecutable` を解決できるか / 今の OS で実行できる形式か / 起動して `boot` 行が出るか（出なければ保存はするが警告）
- 名前を尋ね（デフォルトはアプリ名の小文字）、`yomawari.toml` に保存する。`default_build` 未設定ならそれにする
- 標準入力が端末でない（launchd 等）ときは、入力を待たず終了コード2で終わる
- 表示は `rich` の `Prompt` / `Confirm`

### 実行中の表示
```
[01:23:45] mac_dev  ops 3,412  restarts 2  issues: C1 M4 m7
           last: fullscreen_toggle @ ch2_park_03
```
Ctrl+C でも、ゲーム終了・セーブ復元・途中までのレポート出力をしてから終わる。終了処理中に届いた 2 回目以降の Ctrl+C と SIGTERM は受け流す（打ち切るとレポートが出ない）。待てないときは Ctrl+\ で、ハーネス本体を待たずに止める。そのあと見張り役（§7）が、ゲームの終了・セーブの復元・記録からのレポートの作り直しをする（見張り役を使わない `--no-watchdog` では、セーブは `yomawari restore` で戻す）。中断されたランは、サマリの「終わり方」に手動か外からの停止かを書く。再起動の上限（`max_restarts`）で打ち切ったランも、予定の時間より前に終わるので、同じく「終わり方」に理由を書く（「予定どおり終わった」とは書かない）。

ハーネスの操作のループが例外で終わったら、ランを止める（再起動しない）。ゲームは動いたままなので、止めずにおくと何も押さないまま待ち、本文が進まない検出で再起動を繰り返す。ハーネスの不具合は起動し直しても同じところで起きることが多い。例外とスタックトレースは events.jsonl の `harness_error` に残し、例外の種類と場所をサマリの「終わり方」に書く。

### 終了コード
| コード | 意味 |
|---|---|
| 0 | 完了、Criticalなし |
| 1 | 完了、Criticalあり |
| 2 | ハーネス自体のエラー |

### doctor の確認項目
- Python が arm64 で動いているか（`platform.machine()`）
- ターミナルに「画面収録」「アクセシビリティ」権限があるか。なければ、親プロセスをたどって権限を付ける対象のアプリ（最初の `.app`）を特定し、手順を表示する。`--fix` で OS の確認ダイアログ（`AXIsProcessTrustedWithOptions` / `CGRequestScreenCaptureAccess`）とシステム設定の該当画面を開く
- Ollama が起動しており、設定のモデルが pull 済みか
- 登録ビルドのパスが存在するか

---

## 6. 設定ファイル

`yomawari.toml` は `.gitignore` 対象。`yomawari.example.toml` をコミットする。

```toml
default_build = "mac_dev"

[builds.mac_dev]
path = "~/Builds/MyGame_Dev/MyGame.app"
args = ["-screen-fullscreen", "0", "-screen-width", "1280", "-screen-height", "720"]
watermark_mask = { anchor = "bottom-right", w = 220, h = 40 }   # Development Build の透かし
profile = "~/work/MyGame/yomawari.profile.toml"                  # ゲームのプロファイル（§9「ゲーム固有の仕様」③）

[run]
hours = 8
purpose = "play"             # ランの目的（§9「ランの目的」）。--purpose で変えられる
seed = "auto"
open_report = true
keep_runs_days = 14
watchdog = true              # 見張り役（§7）。ハーネス本体を子プロセスで動かし、落ちたら後始末する。--no-watchdog で使わない
watchdog_hang_sec = 300      # ハーネス本体の記録（events.jsonl）がこの秒数増えなければ、固まったとみなして止める

[expect]                      # Player Settings の期待値（判定に使う）
run_in_background = false
resizable_window = true
allow_fullscreen_switch = true

[exclude]
dark_labels = ["ch1_blackout"]   # 意図的な暗転・長い静止演出

[guard.buttons]               # §9 ガード。ふつうはプロファイルに書く。ここに書くとそのマシンだけで足せる
deny = []                     # "<menu の name>/<ボタンの name>"

[fuzz]                        # §9 ファジング
op_interval_sec = 0.5         # 通常の操作の間隔
settle_sec = 0.5              # 画面が変わってから次の操作までに待つ時間
advance_point = [0.5, 0.5]    # 本文送り・右クリック・ホイールの位置（描画領域の正規化座標）
trigger_prob = 0.3            # fuzz: きっかけのイベントでイレギュラー操作を差し込む確率
edge_prob = 0.03              # random（通常のプレイ）: 壊れやすいタイミング（本文が出た直後を除く）でエッジケースの操作を差し込む確率
menu_flash_sec = 0.05         # メニューを開いてすぐ閉じる操作で、開いてから閉じるまでの時間
rollback_repeat_max = 4       # 巻き戻しのエッジケースで、続けて戻る・戻ってすぐ送るの回数の上限
rollback_menu_wait_sec = 1.0  # 覚えた巻き戻しの操作で、モーダル（バックログ）の巻き戻しボタンが出るまで待つ時間
rollback_check_sec = 2.0      # 巻き戻しを差し込んだあと、本文が前の行に戻ったかを見るまで待つ時間
trigger_delay_max_sec = 0.5   # きっかけから差し込むまでの遅延の上限（0〜この値でランダム）
irregular_prob = 0.05         # fuzz: 通常の操作の代わりにイレギュラー操作をする確率（時間ベース）
rapid_count = 10              # 連打の回数
stuck_modal_sec = 5           # ボタンのないモーダルがこの時間残ったら、Esc・右クリックで抜けようとする
stuck_escape_sec = 600        # 先へ進まないままこの時間たったら、イレギュラー操作でだけ押すボタンも 1 回ずつ押す（0 で押さない）
mute_check_sec = 60           # モーダルが開いて本文送りが止められたままこの時間たったら、1 回本文送りを押して進まないことを確かめる（ボタンのない場所を押す）
toggle_key_sec = 2            # キーを押してからこの時間のうちに出たモーダルは、抜けられないとき同じキーをもう一度押す
external_wait_sec = 3         # external のボタンを押してから前面を確かめるまで
exit_min_interval_sec = 1800  # expect_exit のボタンを押す間隔の下限（ラン開始からも数える）
save_before_exit_sec = 300    # 終了ボタンを試す前にセーブする。セーブしてからこの秒数のうちなら終了を試す（0 で使わない）
save_first_sec = 180          # セーブしようとする時間。過ぎたらセーブしないまま終了を試す
save_first_factor = 20        # セーブしようとするあいだ、セーブするボタンと空きのスロットの重みに掛ける
burst_save_first_sec = 180    # 区間（burst）を始める前にセーブしようとする時間。区間の間にロードしたら、区間のあとにこのセーブへ戻る（0 で使わない）
exit_interval_ratio = 0.25    # 長いランでは、expect_exit の間隔をランの長さのこの割合以上にする（8 時間なら 2 時間）。0 で無効
no_response_factor = 0.2      # 押して反応がなかった操作の重みに、反応がなかった回数だけ掛ける
drag_distance = 0.3           # モーダルな画面でドラッグする距離（描画領域に対する割合）
role_window_sec = 5           # ボタンを押してからこの時間内に起きたことで、そのボタンの役割を確定する（§9「役割の推定と判定」）
dim_ratio = 0.6               # 同じ種類に見えるボタンの並びで、いちばん明るいもののこの倍より暗いものを「暗い」とする（§9「画像による推定」）
dim_min_gap = 0.1             # 明るさ（0〜1）の差がこれ未満なら暗いとしない
fade_ratio = 0.6              # 明るさで差がない並びで、濃淡と鮮やかさのどちらも、いちばん大きいもののこの倍より小さいものを「半透明」とする
fade_min_gap = 0.05           # 濃淡・鮮やかさ（0〜1）の差がこれ未満なら半透明・灰色としない
grey_ratio = 0.3              # 明るさで差がない並びで、鮮やかさがいちばん大きいもののこの倍より小さいものを「灰色」とする
behind_ratio = 0.6            # 手前にあったときと比べてこの倍より暗い（明るい）ボタンを「見た目が変わった」とする（§9「手前の画面を見た目で判定する」）
behind_min_gap = 0.02         # 明るさの差がこれ未満なら変わったとしない（暗幕は暗いボタンも暗くするので小さく取る）
behind_share = 0.6            # 同じ位置のボタンのうち、この割合以上の見た目が変わった画面を、後ろに下がったとみなす
behind_move_ratio = 0.15      # 位置のずれがボタンの幅・高さのこの倍以内なら、同じ位置のボタンとして比べる（開いたあとの小さな動き）
behind_verify_misses = 2      # 後ろに下がったとみなした画面があるあいだ、手前のものを押して続けてこの回数反応がなければ、判定を取り消す
answered_miss_limit = 3       # 押して反応したことのあるボタン（前のランで先へ進んだものも）でも、続けてこの回数反応しなければ後回しにする
revive_letters = 3            # 押しても反応しなかったボタンが、読める文字がこの数以上増えたら（「？？？」が題名になった）、開示されたとして候補に戻す。はっきり明るくなったときも戻す
dim_factor = 0.05             # 暗いボタン・文字で空と分かるボタンを押す重みに掛ける（後回しにする）。1 で無効
hover_wait_sec = 0.3          # 明るさを測る前に、カーソルをボタンのない場所へ動かしてから待つ時間
blocked_wait_sec = 5          # 画面のロックなどで OS が入力を受け付けないとき、次に試すまで待つ時間
blocked_note_sec = 30         # これより長く入力を受け付けなかったときだけ「ハーネスの記録」に書く
ai_choice = true              # 正解が分からない質問で、選ぶもの（言葉・思い出・選択肢）に本文の文脈から AI（[judge]）で点数を付けさせ、点数の高い順に試す（§9「答えの選び方」）
answer_source = "profile"     # 質問の正解をどこから得るか。profile: プロファイルの answers と覚えた正解 / learn: 覚えた正解だけ。ランの目的で変える
wrong_answer_prob = 0.3       # 正解が分かっている質問で、正解の前にわざと外れを答える確率（バッドエンド・外れの返事を確かめる）。ランの目的で変える
wrong_answers_per_question = 1  # わざと外れを答えるとき、1回の流れで答える外れの数
ai_context_lines = 20         # AI に渡す、質問の前の本文の行数
answer_at_shift = 30          # プロファイルの正解の at がずれていても、同じスクリプトで at からこの行数以内の行の本文が at_text に当たれば補う（0 で補わない）
ai_timeout_sec = 60           # AI の答えを待つ時間（裏で待つので、操作は止めない）
read_text = true              # ボタンの文字を画面から読む（OCR。§9「画面の文字を読む」）
read_text_min_conf = 0.3      # 読んだ文字の確からしさ（0〜1）がこれより低ければ使わない
slot_reread_sec = 1.0        # スロットの並ぶ画面でページ・タブのボタンを押したら、スロットの文字を捨て、この秒数たってから読み直す
quiet_wait_sec = 1            # 暗い・空のボタン、押しても一度も反応しなかったボタン（反応しないと見込んでいるもの）を押したあと、反応を待つ時間
list_factor = 20              # 一覧の目標へ向かう操作（目標を押す・目標の向きへ動かす）の重みに掛ける（§9「一覧の台帳と目標」）
list_move_give_up = 6         # 目標の向きへ動かしても、続けてこの回数目標が近づかなければ、届かないとして目標から外す
list_key_give_up = 2          # 目標の向きへ方向キーで動かしても、続けてこの回数近づかなければ、その画面の一覧は以後ホイール・ドラッグで動かす
blind_search_limit = 30       # 矩形の来ない一覧で、ゲームが開いた画面の見えているものがどれも押せないとき、向きを決めずに探す回数の上限
progress_window_sec = 3       # 押してからこの時間内に、まだ見ていない本文・scene・選択肢に届いたら「進行につながった」（§9「経験の蓄積」）
progress_bonus = 5            # random モードで、押すといつも進行につながる操作の重みに掛ける（割合に応じて 1〜この値）
rewind_factor = 0.1           # random モードで、押すといつもロード・タイトル戻りで巻き戻す操作の重みに掛ける（割合に応じて 1〜この値）
intent_progress = 3           # random モードで、プレイの目的「本編を進める」を選ぶ重み（起動したとき・タイトルに戻ったときに選ぶ。最初のプレイはこれ）
intent_explore = 1            # random モードで、プレイの目的「画面を見て回る」を選ぶ重み
progress_detour_factor = 0.2  # 目的が「本編を進める」のとき、寄り道を始める操作（本文中の右クリック・ホイール上・操作のボタン）の重みに掛ける
explore_detour_factor = 3     # 目的が「画面を見て回る」のとき、寄り道を始める操作の重みに掛ける
progress_leave_factor = 5     # 目的が「本編を進める」のとき、寄り道の話から戻ってゲームが開き直した一覧で、画面を抜ける操作（Esc・右クリック）の重みに掛ける
recover_ops = 8               # S-02 / S-03 / S-06 のとき、再起動する前に抜け出す操作（Esc・右クリック・本文送り・ボタン）を試す回数
move_wait_sec = 1             # 一覧を動かす操作（ドラッグ・ホイール・方向キー）の反応を待つ時間。応答確認では S-01 の時間まで待つ
learn = true                  # random モードで、進め方の経験（進行につながった操作を優先する）を使う。ランの目的で変える
use_flow = true               # ゲームの流れ（プロファイルの [[flow]]）に沿って進める。ランの目的で変える（§9「ゲームの流れ」）
flow_factor = 20              # 流れのいまの手順で押すボタン・本文送り・選択肢の重みに掛ける
flow_avoid_factor = 0.02      # 流れの途中で押すと流れから外れるボタン（avoid）の重みに掛ける
flow_idle_sec = 10            # 流れのどの画面・scene でもない状態がこれだけ続いたら、流れが途切れたとする
flow_retry_lines = 6          # 流れを最後まで進めて（答えて）からこの行数以内に同じ流れが始まったら、同じ質問に戻ったとする
flow_exhausted_picks = 20     # 試せる組み合わせをすべて試した質問で、選ぶ手順のボタンをこの回数押しても進めなければ、その質問では流れに沿うのをやめる
flow_step_retries = 10        # 同じ質問・同じ選び方で、流れの同じ手順にこの回数より多く入っても先の手順へ進めなければ、その質問では流れに沿うのをやめる（0 でやめない）
flow_silent_picks = 8         # 流れの選ぶ手順のボタンを続けてこの回数押して、どれも反応しなければ、その画面が閉じるまで流れに沿うのをやめる（0 でやめない）
flow_question_max_sec = 1800  # 1 つの質問で流れに沿う時間の上限。超えたら、flow_question_rest_sec のあいだその質問から離れ、プレイの目的を「画面を見て回る」にする（0 で上限なし）
flow_question_rest_sec = 1800 # 時間切れの質問から離れる時間。過ぎたら「本編を進める」に戻し、その質問にもう一度答える
loop_repeat = 5               # 新しい本文・scene・選択肢に届かないまま同じ本文の行にこの回数着いたら、輪に入ったとみなし、「本編を進める」を「画面を見て回る」にする（新しいところに届いたら戻す。0 で見ない）
read_answer_factor = 20       # ハーネスが開いた画面で始まる流れ（思い出を読むなど）に、直近の本文の行に当たるプロファイルの正解（読むもの）が残っているあいだ、その画面を開く操作の重みに掛ける（1 以下で読みに行かない）
locale_factor = 20            # ゲームの言語がプロファイルの言語と違うあいだ、その言語に切り替えたことのあるボタンと、その画面を開くボタンの重みに掛ける（1 以下で戻しに行かない）
locale_miss_limit = 3         # 言語を戻しに行くあいだも、その画面で続けてこの回数反応しなかった操作には locale_factor を掛けない（0 で見ない）
settings_tour_interval_sec = 1200  # この間隔で、このランで変わった回数がいちばん少ない設定を変えに行く（0 で変えに行かない。§9「設定を変えに行く」）
settings_tour_factor = 20     # 設定を変えに行くあいだ、その設定を変えるボタンと、その画面を開くボタンの重みに掛ける
settings_tour_timeout_sec = 300  # 設定を変えに行ってから、変えられずにあきらめるまでの時間
resume_sec = 180              # ラン中にゲームを起動し直したら、この秒数のあいだ続きから遊ぼうとする（0 で使わない）
resume_factor = 20            # そのあいだ「続きから」・いちばん新しいセーブ済みのスロット・（スロットがどれも空なら）ページ送りの重みに掛ける
resume_stamp_slack_sec = 60   # 見えているいちばん新しいセーブが、このランで最後にセーブした時刻よりこの秒数以上前なら、ページを送って探す
resume_page_limit = 10        # そのとき、この回数ページを送っても見つからなければ、探すあいだに見たいちばん新しいセーブを選ぶ
resume_new_game_factor = 0    # そのあいだ「はじめから」（new_game）の重みに掛ける（0 は押さない。時間切れのあと押せる。探すあいだにセーブを見ていれば、もう resume_sec のあいだ押さない）
saved_slot_factor = 0         # 続きから遊ぶとき以外に、セーブ済みのスロット（文字に日時がある。文字を読む前の同じ名前のボタンも）の重みに掛ける（0 は押さない。Enter も押さない）
stall_report_sec = 300       # レポートの「やること」: 新しい本文・scene・選択肢にこの秒数以上届かなかった区間を載せる（0 で載せない）

[fuzz.weights]                # 通常の操作の重み
advance = 20
right_click = 1
wheel_up = 1
click = 5                     # ボタン・選択肢を押す（グループの重み。まだ押していないものから選ぶ）
move = 2                      # モーダルな画面を動かす（ドラッグ・ホイール・方向キー・Enter）
leave = 1                     # モーダルな画面を抜ける（Esc・右クリック）

[decider]
kind = "random"              # random | local | jev
model = ""

[judge]
kind = "local"               # local | none
endpoint = "http://localhost:11434"
model = "<画像対応モデル名:タグ>"
role_min_confidence = 0.7    # ボタンの見た目からの役割の推定（§9「画像による推定」）で、これ未満の答えは使わない
max_items = 10               # ランの終わりに、表示の異常の候補（V-06・V-10）の意見を聞く数の上限
timeout_sec = 120            # 1 件の意見を待つ時間
image_max_side = 1024        # 画面の写しを、長い辺がこのピクセル数になるよう縮めてから見せる
```

---

## 7. ラン・ライフサイクルとウォッチドッグ

1. 準備: セーブ（`persistentDataPath`）と設定（PlayerPrefs）を退避、テスト用初期セーブを配置、`runs/<id>/` 作成
   - セーブの場所は設定（`builds.<name>.save_dir`）、前のランでゲームが `boot` の `data_path` で教えた場所（`runs/_save_dirs.json` にビルドごとに覚える）、OS とビルドからの推測（macOS ではバンドル ID の名前のフォルダ）の順に使う。推測はビルドの設定で外れる（製品名を英語にしたビルドは、会社名/製品名のフォルダに書いた。ハーネスは書かれない方を退避して見ていたので、本物のセーブにランのセーブが書かれ、F-01 を誤って出した）
   - 起動して `boot` の `data_path` が退避した場所と違ったら、セーブが書かれる前にゲームを止め、退避した場所を戻してから教わった場所を退避し直し（`runs/<id>/save_dir_moved/backup`）、起動し直す。ゲームはまだ何も進めていないので、起動し直したあとはランの最初の起動と同じく遊ぶ（ラン中に起動し直したときのように続きから遊ばない。`--continue` なら前のランの続きから。続きから遊ぼうとして、セーブがなく 180 秒むだにした）。再起動の上限には数えない。1 ランで 1 回だけ（場所が変わり続けても起動し直し続けない）。設定で `save_dir` を決めたビルドは変えず、違うことをハーネスの記録に書く
   - `--continue` で使う前のランのセーブは、退避し直したランでは `save_dir_moved` の下のラン後の状態を使う
2. 起動: `-yomawari -logFile runs/<id>/player.log` を付けて起動し、`boot` を待つ（30秒）
3. 実行: ファジングループ。クラッシュ時は証跡回収→再起動→継続
4. 終了処理: ゲーム終了、クラッシュダンプ回収、セーブ・設定の復元
5. 後処理: 集約・最小化・画像判定・Markdown生成・`open`

見張り役（ウォッチドッグ。`supervisor.py`）: `yomawari run` は、同じコマンドをハーネス本体として子プロセスで起動し、終わるまで見張る（`run.watchdog`。`--no-watchdog` なら、このプロセスでハーネス本体を動かす）
- ハーネス本体が終了処理まで進まずに終わった（例外・kill -9・Ctrl+\）か、`events.jsonl` が `run.watchdog_hang_sec`（300 秒）増えなくなった（固まった。止めるときは SIGTERM、`quit_timeout_sec` + 20 秒待って SIGKILL）ら、見張り役が後始末をする
  - 記録で、起動して終了（`proc_exit`）していないゲームを終了させる。実行ファイルが同じか、起動した時刻が記録と 10 秒以内のプロセスだけ（pid の使い回しで、別のプロセスを止めないため）
  - 退避したセーブと設定を戻す（`restore_pending.json`）
  - 記録からレポートを作り直す（§12「レポート構成」の `yomawari report` と同じ）。何が起きて何をしたかと、ハーネス本体の例外（全文は `runs/<id>/harness_error.txt`）を「ハーネスの記録」の先頭に書く。終了コードは 2
- ハーネス本体は別のセッション（プロセスグループ）で動かす。端末の Ctrl+C は見張り役だけに届き、見張り役が子に 1 回ずつ渡す。SIGTERM・SIGHUP は SIGTERM にして渡す。Ctrl+\（SIGQUIT）では、子をすぐ止め（SIGKILL）、後始末をする
- ハーネス本体は、環境変数 `YOMAWARI_WATCHDOG_STATE` が指すファイル（`runs/_watchdog/<見張り役の pid>.json`）に、ランのディレクトリと pid、終わる前に出た例外を書く。見張り役は、ランを始めていなければ（ビルドの登録で終わったなど）後始末をしない
- ハーネス本体は端末から入力できないので、ビルドが未登録なら、見張り役が対話登録をしてから子を起動する
- ハーネス本体がしていること（下の項目）は変わらない。見張り役は、ハーネス本体を起動し直してランを続けることはしない

ハーネス本体がすること:
- ゲームの起動・再起動（ハーネス自体の異常もレポートに記録）
- 時間予算、同じ箇所で続けてクラッシュしたときの打ち切り
- 終了時のセーブ・設定の復元。異常終了したら、次回起動時に未復元を検出して復元する
- `caffeinate -dimsu -w <ハーネスの pid>` で、ランのあいだ画面とシステムのスリープを防ぐ（`platform` の `keep_awake`）
- `--display-off`（`run.display_off`）なら、ゲームが起動して `run.display_off_delay_sec` 秒後に画面を消す（macOS: `pmset displaysleepnow`。`platform` の `display_off`）。開始時に、画面が消えてからロックされるまでの時間（`sysadminctl -screenLock status`。`platform` の `screen_lock_delay`）を見て、すぐロックされる設定なら注意を出し、「ハーネスの記録」にも書く。ロック中は入力を受け付けないので、下の「操作できなかった時間」に出る
- 画面の前提: `--screen 1920x1080`（`run.screen`）なら、その大きさのウィンドウで起動し、ランのあいだは変えさせない。`--fullscreen`（`run.fullscreen`）ならボーダーレスのフルスクリーンで起動する（`--screen` があればその大きさで、なければ大きさはゲームに任せる）。決まった解像度・画面モードで遊ぶ人の環境を前提に見るため（`yomawari/screen.py`）
  - ビルドの `args` から画面の大きさ・画面モードの指定（`-screen-width` / `-screen-height` / `-screen-fullscreen` / `-window-mode` / `-popupwindow`）を外し、`-screen-fullscreen 0`（フルスクリーンなら `1`）と、大きさを決めたなら `-screen-width <w> -screen-height <h>` を付けて起動する
  - ガードで、役割 `system_setting`（画面モード・解像度などを変える）のボタンを `deny` にする（イレギュラー操作でも押さない）。設定を変えに行くときも、`screen_mode`・`resolution` は選ばない
  - ゲームの `resolution`（`w` / `h` / `mode`）を決めたもの（`mode` はウィンドウなら `Windowed`、フルスクリーンなら `FullScreenWindow`。大きさを決めていなければ `mode` だけ）と比べる。起動して最初の `resolution` から違えば、起動し直しても同じなので、ランを止める（ディスプレイより大きいウィンドウは開けない、など。「ハーネスの記録」と中断の理由に書く）。途中で変わったら（役割をまだ知らないボタンで変わった、など）、起動し直して元の大きさに戻し、「ハーネスの記録」に書く。変えたボタンは役割 `system_setting` と確定するので、以後は押さない
- 画面のロック中（`platform` の `screen_locked`）とゲームを前面にできないときは、OS が入力を受け付けない。試す間隔を `blocked_wait_sec` あけ、`blocked_note_sec` 以上続いた時間を「ハーネスの記録」に書く。`events.jsonl` には `input_blocked` / `input_resumed` を1回ずつ出す

保存場所（macOS、ビルド）:
- セーブ: ゲームが `boot` の `data_path` で教えた場所（準備の項）。教わる前の推測は `~/Library/Application Support/<バンドルID>/`（`Info.plist` の `CFBundleIdentifier`。例: `com.Company.Product`）
  - 推測は外れることがある。製品名を変えたビルドが `~/Library/Application Support/<Company>/<Product>/` に書いた。どちらに書くかはビルドの設定で変わるので、決め打ちせず `data_path` を使う
- PlayerPrefs: `~/Library/Preferences/<バンドルID>.plist`
- Player.log 既定: `~/Library/Logs/<Company>/<Product>/Player.log`
- クラッシュ: `~/Library/Logs/DiagnosticReports/*.ips`

（Windows: セーブ `%USERPROFILE%\AppData\LocalLow\<Company>\<Product>\`、PlayerPrefs `HKCU\Software\<Company>\<Product>`、クラッシュ `%TEMP%\<Company>\<Product>\Crashes\`）

Windows 対応（フェーズ7）への申し送り（セーブ・PlayerPrefs の場所）:
- セーブ: `data_path` で教わった場所を覚えて退避し、外れたら起動し直して退避し直す流れ（準備の項）は OS によらないので、そのまま使う。`platform/win.py` の `default_save_dir` は教わる前の推測（`LocalLow\<Company>\<Product>`）を返せばよい
- パスの比べ方: Unity は `data_path` を `/` 区切り（`C:/Users/.../AppData/LocalLow/...`）で出す。ハーネスは `Path` どうしで比べる（Windows のパスは区切りと大文字・小文字の違いを同じとみなす）ので、同じ場所を違うと判定して起動し直すことはないはず。実機で確かめる
- PlayerPrefs: レジストリ（`HKCU\Software\<Company>\<Product>`）にあり、`data_path` の下にない。macOS ではバンドル ID で決まり推測が当たるが、Windows では会社名・製品名から推測するので、製品名を変えたビルドなどで外れうる。`boot` に `Application.companyName` / `Application.productName` を足し、セーブの場所と同じく教わった値で退避する（足すときはパッケージ・ハーネス・§3 を同じ PR で変える）。退避・復元は `prefs_export` / `prefs_replace` をレジストリのキーの書き出し・書き戻し（`reg export` / `reg import` など）で作る

---

## 8. センサー

| センサー | 実装 | 出すイベント |
|---|---|---|
| ログ | Player.log を改行単位でtail（部分行はバッファ） | `[YOMAWARI]` 行のイベント、Unity の Error/Exception/Warning |
| 画面 | 描画領域を `frame_sample_sec`（1 秒）ごとに小さく（`frame_width` x `frame_height`、96x54）撮る。撮るのと縮めるのは `platform/` の `capture_thumb`（macOS は CoreGraphics。1 回 40 ms ほど）、数字にするのは `sensors/frames.py` | `frame`（明るさの平均・標準偏差、色の中央値、単色の割合 `uniform`、前の絵との差 `diff`、区画ごとの差のいちばん大きいもの `diff_block` とその区画 `block`、文字などの点の割合 `ink`）。小さな絵は点を間引いて縮めるので、細い文字は消える。そこで `uniform` が `frame_ink_from`（0.95）以上の回だけ、`frame_ink_width` x `frame_ink_height`（192x108）でなめらかに縮めて撮り直し、背景（明るさの中央値）と明るさが `frame_ink_delta`（0.1）以上違う点の割合を `ink` にする（ウィンドウの縁・角が写る端は数えない）。試したとき、何も描かれていない画面は 0 点、「……」だけの本文の行は 7 点ほど、本文 1 行は 90 点ほどだった |
| ウィンドウ | Quartz（`CGWindowListCopyWindowInfo`）、AppKit（前面のアプリ・前面化）。`platform/` に置く | 外枠、画面に出ているか、前面か |
| プロセス | `psutil` | 生存、終了コード、CPU、RSS、スレッド数 |
| クラッシュ | フォルダ監視 | ダンプ出現 |

座標:
- 座標はクライアント領域に対する0〜1で扱い、絶対座標をキャッシュしない
- 操作前に毎回ウィンドウ矩形を取り直し、変わっていたらキャッシュを捨てる
- 「正規化座標 → クライアント座標 → スクリーン座標」の変換は1か所にまとめる
- Retina では、キャプチャはピクセル、入力はポイント単位（2倍差）
- 描画領域の求め方: OS から取れるのはウィンドウの外枠（タイトルバー込み、ポイント）だけなので、ゲームの `resolution`（描画領域のピクセル数）と組み合わせる。倍率 = `w` / 外枠の幅、描画領域の高さ = `h` / 倍率、描画領域は外枠の下端に揃える。辻褄が合わなければ押さない
  - フルスクリーン（`mode` が `FullScreenWindow` / `ExclusiveFullScreen`）では、ゲームの画面が外枠全体に引き伸ばされているとみなす。ノッチのある画面では、ウィンドウはノッチの下（例: 1512x949 ポイント）なのに、ゲームは画面全体の解像度（3024x1964）を出し、縦横の比が合わない。外部モニタ（3360x1890 ポイントに 1920x1080）では、撮った画面のボタンの文字が引き伸ばしの位置に合うことを確かめた。ノッチのある画面で上が切れているかは、まだ確かめていない
  - フルスクリーンではメニューバー・Dock が隠れているので、下の「ウィンドウが画面からはみ出したとき」の見える範囲の確認とドラッグはしない
- 押す前に、ゲームが前面でなければ前面にする。押す直前に、押す要素が最新の状態に残っているか確かめる
- 入力を送る直前に、押せるもの（選択肢と、`menu` ごとの名前・モーダルか・見えているボタンの並び。矩形は比べない）が、操作を決めたときから変わっていないか確かめる。変わっていれば送らずに `op_skipped` を残し、次の回に今の画面で選び直す
  - 操作を決めてから入力が届くまでには、前面化の確認などで少し時間がかかる。そのあいだに選択肢が出ると、本文送りの Enter がフォーカスの当たった選択肢を、本文送りのクリックがその位置の選択肢を押してしまう（本文のない待ちのあいだに決めた本文送りが、毎回同じ選択肢を選び、同じバッドエンドをくり返した）
  - 方向キーでボタンにフォーカスを移したときは、移り終えた画面で比べる（ハーネスが一覧を動かした分は数えない）
  - イレギュラー操作は、画面の切り替わりの途中に押すのが目的なので確かめない。画面が変わり続けて送れないときは、続けて `stale_screen_skips`（3）回送らなかったら、確かめずに送る
- macOS の前面のアプリは `lsappinfo front` で調べる。`NSWorkspace.frontmostApplication` は、イベントループを回していないプロセス（このハーネス）では起動時の値のまま更新されない。前面化は `NSRunningApplication.activateWithOptions_` で足りる（System Events の AppleScript は要らない）
- ウィンドウは、画面に出ているものを優先していちばん大きいものを選ぶ。Unity のゲームは画面外に隠れたウィンドウ（500x500 など）を持つことがあり、大きさだけで選ぶと取り違える

### ウィンドウが画面からはみ出したとき
ゲームの設定でウィンドウを大きくすると、ウィンドウは左上をほぼ動かさずに広がる。画面の端に寄せて置いたウィンドウなら、右や下がディスプレイの外に出る。外に出たボタンは、マウスで押しても OS がゲームに届けない。人なら、ウィンドウを画面に戻してから続ける。

- 押す前に、ウィンドウの外枠がディスプレイの見える範囲（`platform` の `visible_area`。macOS は `NSScreen.visibleFrame` で、メニューバーと Dock を除く）に収まっているかを見る
- はみ出していれば、タイトルバー（左端の閉じる・最小化・拡大のボタンを避けた、見えている部分）をマウスでドラッグして、見える範囲に戻す。見える範囲より大きいウィンドウは、左上を揃える。ドラッグのあと `window_fit_wait_sec`（0.5 秒）待って取り直す
- 同じ大きさのウィンドウで `window_fit_tries`（3 回）戻せなければ、それ以上は試さない（OS が動かさないときに、ドラッグを続けないため）
- それでも見える範囲の外にある点は押さない。押せなかった操作（`op_error`）として扱い、「反応しない」（S-01・S-05）には数えない
- 戻そうとしたことは `window_fit` イベントに残し、レポートの「ハーネスの記録」と経過に書く
- Windows では、タスクバーを除いた見える範囲を `visible_area` で返せば、同じ処理が使える（フェーズ7で `platform/win.py` に足す）

---

## 9. ファジング

### 基本ループ
1. 通常進行（クリック送り、ランダムな選択）
2. トリガー発火 → イレギュラー操作を1つ差し込む
3. 応答確認（決まった操作に決まったイベントが返るか）
4. 異常なら証跡回収、必要なら再起動して継続

### モード
| `--mode` | 通常の操作 | イレギュラー操作 | 使いどころ |
|---|---|---|---|
| `fuzz`（既定） | する | する | 夜間の通常のラン |
| `random` | する | しない | 通常のプレイで先まで進むか、ボタンが反応するか |
| `aging` | しない | しない | 放置（タイトルや本文のまま長時間置く） |

### 状態ごとの通常の操作（フェーズ2の実装）
状態トラッカー（`state.py`）の内容から、次のように候補を作る（`fuzz/ops.py`）。

| 状態 | 候補 |
|---|---|
| 暗転・セーブ・ロードの途中（`busy`） | なし（待つ） |
| ボタンのある menu か選択肢がある | そのボタン・選択肢（モーダルがあれば最前面のモーダルのボタンだけ）。ガードの区分に従う。中心が描画領域の外にあるボタンは除く |
| ボタンのあるモーダル | 上のボタンに加えて、画面を動かす操作（ボタン全体を囲む矩形の中心から上下左右へのドラッグ、ホイール上下、方向キー、Enter）と、画面を抜ける操作（Esc、右クリック） |
| ボタンのないモーダル（暗転の幕など） | なし。`stuck_modal_sec` 残ったら Esc・右クリック・本文送りで抜けようとする。キーを押して `toggle_key_sec` のうちに出たモーダルなら、まずそのキーをもう一度押す（UI を隠すキーのように、同じキーでしか戻らない画面がある。人も、キーで変わった画面は同じキーで戻そうとする）。出る直前に押したキーがなければ、開いたあとに押したキー（Esc を除く）をもう一度押す（シナリオを移るあいだの入力を止めるパネルが開いているうちに、UI を隠すキーが押され、同じパネルが閉じずに残った）。再起動の前に抜け出す操作を試すとき（S-02 など）も、そのキーを候補に入れる |
| 本文を読んでいる途中で、操作のボタンが出ている（回想中の「本編へ戻る」など） | そのボタンと、本文送り・右クリック・ホイール上。ボタンだけにすると、本文を送らずにボタンを押してしまう。この状態とみなすのは、モーダルも選択肢もなく、ボタンの見えている menu がすべて、開いている間に本文が進んだことがあるとき（出たタイミングで推測せず、本文が進んだ結果で確かめる。確認ダイアログの間だけボタンが隠れても変えず、閉じたら忘れる）。本文が進む前に開いた画面（タイトルに戻った、ボタンで一覧を開いた）は、上の「ボタンのある menu」の扱い |
| それ以外（本文を読んでいる） | 本文送り（`advance_point` をクリック）、右クリック、ホイール上 |

- 画面の状態が変わったら `settle_sec` 待ってから操作する
- 操作のあとは、画面の状態（`GameState.signature()`: scene、行ID、本文の表示が終わったか、menu とボタンの並び、選択肢、暗転中か、ゲームの設定の値）が変わるまで、S-01 の `timeout_sec` まで待つ。変われば「反応あり」。ボタンの矩形はマウスを載せただけで変わるので比べない
- 同じ名前のボタンが複数あるとき（セーブスロットなど）は、出てきた順に `#1`、`#2` … を付けて区別する（`[guard.buttons]` は名前だけで書く）
- ボタンのあるモーダルの操作は、押す（`click`）・動かす（`move`）・抜ける（`leave`）の3グループに分け、Decider はグループを `[fuzz.weights]` で選んでから、その中の操作を選ぶ。スロットが何十個もある画面でも、スクロールやキー操作、閉じる操作が埋もれないようにするため。グループの重みには、中でいちばん試す価値の残っている操作の倍率（試行回数・反応のなさで下がる）を掛ける。ボタンを押し尽くすと、動かす・抜ける操作が選ばれやすくなる
- 画面の状態には、menu ごとの「見えている（中心が描画領域の中にある）ボタン」の並びを含める。スクロールして見えるボタンが変われば「反応あり」になる
- ボタンを押しても画面の状態が変わらなかったら、画面を撮り、同じ画面のほかのボタンの文字を読み直す（§9「画面の文字を読む」）。前に読めた文字と比べ、`response_text_change_ratio`（0.5）以上の割合がはっきり変わっていれば（数字が変わった、または文字の半分以上が違う）「反応あり」とし、`op_result` の `texts_changed` に記録する。ページを送る・タブを切り替えるボタンは、スロットの文字だけが入れ替わり、ボタンの名前の並びは変わらない（セーブ画面のページのボタンを「押しても反応しない」とした）。1 つだけ変わったものと、はっきり変わっていないもの（かぎかっこの向き、行頭の記号、伏せ字の「？？？」の読み落としなど）は読み取りの揺れとみなす（動いている一覧のボタンの読み取りの揺れを、押した答えへの反応とみなし、正解を外れと判定した）。画面全体のほか、同じ並び（番号だけ違う名前のボタン。スロットなど）ごとにも比べ、並びの中で 2 つ以上、`response_text_change_ratio` 以上がはっきり変わっていれば（数字が変わった、または文字の半分以上が違う）反応ありとする。ページのボタン・戻るボタンのように、ページを替えても文字が変わらないボタンが多い画面では、全体の割合では足りないため（セーブ画面でページを替えてスロット 9 個の文字が変わったのに、全体の 22 個の半分に届かず「反応しない」とした）。並びごとに数えるときに読み取りの揺れ（「Empty」→「Emptw」など）を数えないよう、はっきり変わったものだけにする。前に文字を読めたボタンがない画面では撮らない。押したボタンが押す前の位置から `response_moved_tolerance`（0.005）より動いていたら（ドラッグの慣性などで一覧がスクロールの途中）、文字が変わって見えるのはスクロールのせいなので撮らない（一覧が動いているあいだに押したロック中のスロットを、文字が変わったので反応したとし、そのあと反応しなかったのを S-05 にした）。一覧の項目（同じ名前のボタンが 3 つ以上並んだもの）を押したときは、同じ一覧のほかの項目の文字は比べない。一覧の項目を押しても、ほかの項目の文字は変わらない。変わって見えるのは、スクロールしたか、枠の端で一部が隠れていたときに読んだ文字が残っていたときだけである（隠れかけの項目を「No. ？？」と読んでおき、押したあとに「No.009」と読めたので反応したとし、そのあと反応しなかったのを S-05 にした）
- 文字を読んだとき（押したあとの読み直しと、画面を撮るたびの読み取りのどちらでも）、同じ並び（番号だけ違う名前のボタン）のどれかの文字が前からはっきり変わっていれば（数字が変わった、または文字の半分以上が違う）、その並びでこの回に読まなかったボタンも同じ画像から読み直す。画像から読めなかったボタンは前の文字を捨て、次に読み直す。見た目の変わったスロットだけを読むと、ほかのスロットの文字を捨てたまま残り、次のページ送りでスロット 1 つの文字しか比べられず、ページが替わったのに「反応しない」（S-05）とした。ページを替えた直後は、スロットの一部しか読めないことがある。読めなかったスロットに前のページの文字（「Empty」）が残り、空とみなして押して、セーブの入ったスロットをロードし、何章も前に戻った。文字を捨てたスロットは、読めるまで文字を読む前のスロットと同じに扱う（§6「続きから遊ぶ」。セーブ済みかもしれないので押さない）
- スロットの並ぶ画面（セーブ済みと読めたスロットのある画面）でスロットでないボタン（ページ・タブなど）を押したら、反応の有無にかかわらず、その画面のスロットの文字を捨てる。`slot_reread_sec`（1 秒）たってから画面を撮って読み直し、それまではその画面で操作を選ばずに待つ。読み直すまでは、文字を読む前のスロットと同じに扱う。ページのボタンを押して 0.3 秒で反応ありとしたとき、スロットの絵はまだ前のページのままだった。見た目が変わらないので読み直さず、前のページの「Empty」が残った。空とみなして押し、2 時間前のセーブをロードして、103 分新しいところへ進めなかった
- 反応しなくて正しい押下がある。押す前に決め、`op_result` の `expected_silent` に理由を記録する。反応しなければ「作用しないことを確かめた」として、S-05 と「一度も反応しなかったボタン」に数えず、ハーネスの記録にボタンごとに 1 回書く。押すのはやめない（作用しないことを確かめるのもテストのうち）。一覧の目標として押したなら、押し終えたので目標から外す（選ばれている値のスライダーを、明るくなった目標として押し続けた）
  - `already_set`: 押すと設定の値だけが変わったボタン（設定画面の選択肢）で、押したときに変わった値がもう選ばれている。前に押して変わった設定と値を覚えておき、いまの `settings` と比べる（選ばれている言語・文字の速さの選択肢を押して S-05 にした）
  - `already_shown`: ページ・タブのボタン（押してほかのボタンの文字が変わったボタン）で、押したときに出たページがもう出ている。押して文字が変わったときの、同じ画面のほかのボタンの文字を覚えておき、いまの文字と比べる。比べ方は上の「反応あり」と同じで、比べられる文字が 2 つ未満なら決めない（出ているページのボタンを 3 回押して S-05 にした）。一覧の項目（同じ名前のボタンが 3 つ以上並んだもの）は選ぶもので、ページ・タブのボタンとしては覚えない。動いている一覧の項目を押すと、ほかの項目の文字が読み直しで変わることがある。それを覚えたため、反応しなかった回数を数えず、押せない項目を約 9 分半で 307 回押し続けた
    - 押して同じ画面のボタンの並びだけが変わったボタン（本文・設定・ほかのボタンの文字は変わらない）も、ページ・タブのボタンとする。押したあとの、その画面の見えているボタンの並びを覚え、いまの並びが同じなら、押したときに出たページがもう出ているとする。最初・最後のページへ切り替えると、送るボタンが出たり消えたりする。1 ページ目のボタンは、ほかのページから押すと「前へ」のボタンが消えるので反応したとし、文字の記録が残らなかった。1 ページ目が出ているときに 3 回押して、S-05 にした
  - `profile`: プロファイルの `[screens.<menu>]` の `silent` に書いたボタン（§9「ゲーム固有の仕様」③）
- 操作は `op`、結果は `op_result`、押せなかったときは `op_error`、押せるものが変わって送らなかったときは `op_skipped` として `events.jsonl` に残す。`op` は入力を送ったあとに残すので、ゲームのイベントより後ろに並ぶことがある
  - `op` には次を付け、行ったり来たりしたときに、どの仕組みのどの操作と競り合っていたかをあとから突き止められるようにする
    - `by`: 操作を出した仕組み（`normal` 画面ごとの通常の操作 / `list` 一覧の目標へ向かう / `flow` ゲームの流れの手順 / `blind` 向きを決めずに探す / `escape`・`recover` 抜け出す / `irregular` イレギュラー操作）
    - `goal`: 一覧の目標へ向かう操作なら目標の label
    - `why`: 重みを変えた層と倍率（`screen`・`looks`・`intent`・`resume`・`saved_slot`・`save_first`・`flow`・`list`・`list_dead`）
    - `odds`: Decider が選んだ確率と、確率の高かった候補 3 つ（`p`・`n`（候補の数）・`top`）
- キーは押してから `key_hold_sec`（0.05 秒）たってから離す。押してすぐ離すと、押して離すまでが 1 フレームに収まることがある。押されているかをフレームごとに見るゲームの処理は、それに気づかない（Esc で画面を閉じる処理が Esc を取りこぼし、反応しないとして S-01 にした）。人は数フレーム押すので、ハーネスも同じにする
- pyautogui の FailSafe（人がマウスを画面の隅に動かした）などで止まったら、以降はそのランを観測だけで続ける

### 読んだ本文をスキップで送る
人はロードして前に読んだところに戻ってきたら、スキップで送る。ハーネスも本文を送るときに、いまの行がこのランで前にも届いていれば（`GameState.reread`）、ゲームのスキップで送る（`skip_read`。ロードのたびに本文を 1 行ずつ送り直し、124 分のあいだ 3888 行を読み直した）。

- 使うのは、押しているあいだスキップするキー（パッケージの `input` の `skip_keys`。§3）。押したままにして、未読の行・選択肢・モーダルな画面が出るか、`skip_max_sec`（20 秒）たつか、`skip_idle_sec`（3 秒）のあいだ本文が届かなければ離す。押すたびに切り替えるキーは使わない。ゲームが先にスキップを止めると、もう一度押したときに逆にスキップを始めてしまうため
- スキップの方式が既読だけ（`settings` の `skip_mode` が `ReadOnly`）のときだけ使う。未読の行に来るとゲームがスキップを止めるので、新しい本文を読み飛ばさない。すべてを飛ばす方式では使わない
- スキップの入力が止められている（`skip_muted`）とき、本文送りが止められているときは使わない
- スキップしても本文が 1 行も届かなかった行では、次の行が届くまで使わず、ふつうに本文を送る。いまの行を読んでいても次の行が未読なら、ゲームはスキップを止めるため（読んだ範囲の最後の行でスキップを選び続け、何も送らないまま 14 分のあいだに 198 回、3 秒ずつ待った）
- 既読かどうかはゲームが覚えている（前のランで読んだ行も含む）。ハーネスがスキップを始めるのは、このランで読んだ行だけだが、ゲームはこのランでまだ読んでいない既読の行も飛ばす
- `op` の種類は `skip`。`op_result` に、飛ばした行の数（`skipped_lines`）と、離した理由（`stopped_by`）を残す
- キーの名前は Input System の名前から入力の送り手の名前に変える（`input/keys.py`）。分からない名前のキーは使わない

### 入力の方式
マウスで遊ぶ人とキーボードで遊ぶ人では、通る道が違う（キーで送ると本文の途中で止まる、Esc で開くメニューが右クリックと違う、など）。`--input mouse|keyboard`（`fuzz.input`）で主に使う方を選び、`--input-mix`（`fuzz.input_mix`、0〜1）で主でない方を混ぜる。既定（`mouse`、0）は、これまでどおりマウスだけ（`fuzz/keyboard.py`）。

- 操作の種類（本文送り・メニュー）は変えず、押し方だけを変える。S-02 の確かめ方や進行の学習は、操作の種類で数えているため。Decider が選んだ操作を、キーボードで押す割合（`mouse` なら `input_mix`、`keyboard` なら 1 − `input_mix`）でキーボードの押し方にする。キーで押した操作は `op` の `via` にキーを残す
  - 本文送り: `advance_keys`（Enter・Space）のどれかを押す。どのキーで本文が進むかはゲームごとに違う（Space で UI を隠すゲームもある）ので決め打ちしない。それぞれ `key_learn_tries`（3）回試し、本文（行か、本文の表示が終わったか）が変わった割合がいちばん高いキーを使う。どのキーでも進まなければ、以後の本文送りはマウスで押し、「ハーネスの記録」に書く
  - メニュー（右クリック）: `menu_keys`（Esc）のどれかを押す。本文送りと同じく、どのキーでメニューが開くかはゲームごとに違う（Esc は開いている画面を閉じるだけで、メニューは開かないゲームもある）ので決め打ちしない。それぞれ `key_learn_tries` 回試し、ボタンのある画面が開いた・閉じた割合がいちばん高いキーを使う。どのキーでも開かなければ、以後のメニューは右クリックで開き、「ハーネスの記録」に書く（キーボードで遊ぶ人がメニューを開けないかもしれない）。数えるのは、モーダルな画面が開いていない（本文を読んでいる）ときに押したものだけ。モーダルな画面の上では、ゲームがメニューを開かないことがあるため。Esc でメニューが開かないゲームで、メニューを開くたびに Esc を押し続け、設定を変えに行っても設定の画面に着けなかったことがある
  - イレギュラー操作と、ハーネスが確かめるための本文送り（`mute_check`）・抜け出す操作（`escape`・`recover`）は、決まった押し方のまま
- キーボード中心では、キーボードで押せない操作（ホイール・ドラッグ）の重みに `input_mix` を掛ける。0 なら、ほかに操作があるあいだは入れない。ただし、方向キーで動かないと分かった一覧（`list_key_give_up`。「一覧の台帳と目標」）を動かすホイール・ドラッグは、そのまま入れる
- ボタン: 方向キーでフォーカス（パッケージの `selected`。§3）を目的のボタンまで移し、`submit_key`（Enter）で押す。キーボードで遊ぶ人は、マウスのように目的のボタンへ直接は行けないため
  - 向きは、いまフォーカスのあるボタンから目的のボタンへの向きに近い方向キーから試す（目的のほうへ向かない向きは試さない）。押したら `nav_wait_sec`（0.6 秒）のうちにフォーカスが動くのを待つ。動かなかった向きは、同じボタンの上では試さない。どこにもフォーカスがなければ、上下左右を順に試す（押せばフォーカスが出るゲームがある）
  - フォーカスが着いてから Enter を押すので、フォーカスが通り過ぎたボタン（終了ボタンなど）は押さない
  - `nav_max_steps`（15）回で着かない・試せる向きがなくなったら、たどり着けなかったボタンとして覚え、そのときはマウスで押す。そのボタンは以後マウスで押す。たどり着けなかったボタンは「ハーネスの記録」に書く（キーボードで遊ぶ人が押せないかもしれないところ）
  - たどった道は `key_nav`（`target`・`path`・`reached`）として `events.jsonl` に残す
  - 選択肢（`choices`）は、まだマウスで押す（パッケージの `selected` は menu のボタンだけを出すため）
- 「ハーネスの記録」に、入力の方式、キーボードで押した操作の回数、本文送りのキーごとの「本文が進んだ回数 / 押した回数」、メニューのキーごとの「メニューが開いた・閉じた回数 / 押した回数」を書く

### イレギュラー操作（フェーズ2の実装）
連打（クリック `rapid_count` 回、Enter・Space）、右クリック、Esc、ホイール（上下3段）、ボタンのダブルクリック、`irregular_only` のボタン、メニューを開いてすぐ閉じる（右クリックの `menu_flash_sec` 後に Esc）、巻き戻し（下の「エッジケース」）。暗転・セーブの途中でも差し込む。きっかけは下の「エッジケース」のタイミングと、fuzz モードでは通常の操作の代わりに `irregular_prob` の確率。下の「UI上のイレギュラー操作」の残り（選択肢の2択ほぼ同時クリック、スキップ・オートの切り替えなど）は、ゲームごとのボタン名に頼らない形にできるものから足す

### エッジケース
人の手では狙いにくい操作を、壊れやすいタイミングに差し込み、人の手では再現しづらい問題を見つける（§1「目的」。`fuzz/rollback.py`、`fuzz/loop.py` `_maybe_edge`）。

| タイミング | きっかけ |
|---|---|
| 本文が出た直後 | `line`（fuzz モードだけ。通常のプレイでは本文が出るたびには差し込まない） |
| 選択肢が出た直後 / 選択肢を選んだ直後 | `choices`（出た）/ `choices` の空の知らせ（選んで消えた） |
| scene の境目 | `scene` |
| 演出の途中 | `transition` の開始 |
| セーブの途中 / ロードの途中 / ロードの直後 | `save` の開始 / `load` の開始 / `load` の終わり（回想を読み終えて本編に戻った直後など） |
| 流れを最後まで進めた直後 | ゲームの流れ（§9「ゲームの流れ」）の最後の手順で押して反応があった（質問に答えた直後など） |

- 差し込む操作は「イレギュラー操作」の候補から、試した回数の少ないものを選ぶ（Decider）。頻度はプレイの種類で変える
  - ガチャプレイ（`gacha` の区間。fuzz モード）では多め。上のどのタイミングでも `trigger_prob`（区間では 0.6）の確率で、0〜`trigger_delay_max_sec` 後に差し込む
  - 通常のプレイ（random モード）では少なめ。本文が出た直後を除くタイミングで、`edge_prob`（0.03）の確率で差し込む。最後まで進めることを優先する（目的 `rta` では 0）
- 巻き戻し（バックログの巻き戻しボタン、ホイール上など）はノベルゲームの正常な機能で、通しプレイの中でも使ってよい（§1）。エッジケースでは、1回戻る・続けて戻る（2〜`rollback_repeat_max` 回）・戻ってすぐ送るを繰り返す、のどれかで差し込む
  - 巻き戻しの操作はゲームごとに違うので決め打ちしない。ハーネスの操作（本文送りとスキップを除く）のあと、ロード・scene の切り替えを挟まずに読んだことのある前の行が出たら、その操作を巻き戻しとして覚える。操作がモーダルの中のボタン（バックログの巻き戻しボタン）なら、モーダルを開いた操作と合わせて2つの操作の並びとして覚える（ホイール上でバックログが開き、巻き戻しボタンで戻る、など）。スキップはモーダルを開いた操作にも数えない。スキップはキーを押し続ける操作なので、巻き戻しとして差し込むとキーを押したまま離さない（Ctrl を押したままにし、次の → キーでデスクトップが切り替わった）。ボタンは同じ名前の別の行でもよいとし、モーダルが出るまで `rollback_menu_wait_sec` 待つ
  - 覚えるまでは巻き戻しを候補にしない（通常のプレイの寄り道でバックログを開いて巻き戻しボタンを押すことがあるので、そのうち覚える）
  - 差し込んでから `rollback_check_sec` たっても前の行に戻らなければ、タイミングごとに数える。巻き戻せない場面なら正常、戻るはずの場面なら不具合の手がかり。今は検出ルールにせず、実機で様子を見てから決める
- 差し込んだあとは、操作に応答するか（S-01）を確かめる。クラッシュ・ハング・エラーログ・進めなくなることは、今のルールで見る
- 差し込んだ回数（タイミング別・操作別）、使った巻き戻しの操作、前の行に戻らなかった回数を「ハーネスの記録」に書く。`events.jsonl` には操作ごとに `op`（`trigger` にタイミング）、巻き戻しごとに `rollback_edge` を残す

### トリガー
ログイベント（`transition` 開始、`choices` 表示、`save` 開始、`line` 表示直後など）の受信から0〜500msのランダム遅延で操作を差し込む。時間ベースのランダム差し込みも併用する。タイミングの一覧は上の「エッジケース」

### UI上のイレギュラー操作
高速連打（左クリック/Enter/Space）、選択肢のダブルクリック・2択ほぼ同時クリック、フェード中のクリック/右クリック/ホイール/Esc、選択肢表示中のメニュー・バックログ・セーブ、セーブ中のロード、ロード中のタイトル戻り、スキップとオートの高速切り替え、スキップキー押しっぱなし、音声再生中のタイトル戻り、文字速度・音量の極端値、UI外クリック、ドラッグ

### OS上の操作
フォーカス喪失と復帰、最小化と復元、リサイズ・移動、フルスクリーン切替（Mac: Cmd+Ctrl+F）、Cmd+Q/閉じるボタン、セーブ中の強制終了、セーブフォルダ書き込み不可、壊れたセーブ・設定での起動、二重起動、高CPU負荷

（スリープ復帰・オーディオデバイス切替は手動チェックリストへ）

### 操作の選択（Decider）
```python
class Decider(Protocol):
    def choose(self, state: dict, candidates: list[Op]) -> list[tuple[Op, float]]: ...
```
- 初期実装は `random`。「状態×操作」の試行回数を記録し、未試行を優先する重み付きランダム（重み = `[fuzz.weights]` ÷ (1 + 試行回数) × `no_response_factor` ^ 反応がなかった回数。本文送りなど何度もする操作は減らさない）。状態はボタンのある menu の組み合わせで分け、本文の位置は含めない。試行回数は再起動しても引き継ぐ
- `local`: Ollama の小さいテキストモデル（JSONスキーマで出力を固定）
- `jev`: 将来の選択肢（TypeSafe Jev。「普通のプレイヤーがやりそうな操作」の確率が低いものを優先する使い方）

### ガード
ボタンは「押さない」のではなく、ハーネスが押したことを分かったうえで結果を確かめる操作として扱う。どの区分で扱うかは、ボタンの名前ではなく役割で決める。役割はゲームに教えてもらわず、人がボタンを見て用途を察するように文字・名前・見た目から推定し、押したときに何が起きたかを見て確定する（下の「役割の推定と判定」）。対象のゲームの実装に Yomawari の概念を持ち込まないため（§1）。エンジンの標準部品から分かる役割（§9「ゲーム固有の仕様」①）は1回目から使う。

| 役割 | 意味 | 既定の区分 |
|---|---|---|
| `exit` | 押すとゲームが終了する。確認ダイアログが出るなら、ダイアログの「はい」の側 | `expect_exit` |
| `external` | ブラウザなど、ゲームの外のアプリを開く | `external` |
| `to_title` | タイトルへ戻る | `irregular_only` |
| `system_setting` | 画面モード・解像度・言語・画質など、ゲームの外側の設定を変える | `irregular_only` |
| `new_game` | 最初から始める。本編に入る道なので通常の操作のまま | （指定なし） |
| `deny` | 課金・購入、SNS への投稿、データの送信など、マシンの外に影響が出る。推定だけで扱い、押さないので確定はしない | `deny` |

| 区分 | 扱い | 確かめること |
|---|---|---|
| （指定なし） | 通常の操作の候補 | 応答確認 |
| `expect_exit` | 終了を期待する専用の操作として押し、終わったら再起動して続ける | 終了コード 0 で終わるか。終わらなければ C-04。ハーネスが押したので C-01 にはしない |
| `external` | 1回のランで1回だけ押し、少し待ってからゲームのウィンドウを前面に戻す | ブラウザなどが前面に出たか、戻ったあとも操作が効くか。開いた URL の中身は見ない（人が確認する） |
| `irregular_only` | イレギュラー操作として差し込むときだけ押す。新しい本文・scene・選択肢が `stuck_escape_sec` 来なければ、いまの画面のものを、ほかの候補より先に 1 つずつ 1 回押す | 応答確認 |
| `deny` | 押さない。マシンの外に影響が出るもの（課金、データの送信など）だけに使う | — |

- 役割と区分の対応はハーネスの既定値で、プロファイルの `[guard.roles]` で変えられる（値は区分の名前。通常の操作にするなら `"normal"`）
- `deny` は押した結果では確定できない（押した時点で外に影響が出る）。文字・名前・見た目から推定できないものは、プロファイルの `[guard.buttons]` に `"<menu の name>/<ボタンの name>"` で書く。`[guard.buttons]` はほかの区分にも使えて、役割より優先する（覚えた役割が合わないときの上書き）
- `expect_exit` は `exit_min_interval_sec` に1回まで押す。長いランでは、間隔をランの長さの `exit_interval_ratio` 倍まで延ばす（起動し直すとタイトルから遊び直すことが多く、短い間隔で終わらせると、そのたびに進行が戻る）。終了後の再起動は `max_restarts` に数えない。押す前にセーブする（§9「終了を試す前にセーブする」）
- `external` の結果（前面のアプリが切り替わったか、ゲームを前面に戻せたか）は、レポートの「ハーネスの記録」に書く
- 進めない区間で `irregular_only` のボタンを押すのは、役割を見誤ったボタンしか先へ進む道がないとき、押さずに止まり続けないため（通常のプレイでは、イレギュラー操作を差し込むことが少なく、先へ進むボタンをタイトルへ戻るボタンと見誤ったまま、同じ画面で 5 時間進めなかった）。本当にタイトルへ戻るボタンなら、タイトルから続きを遊ぶ。押したボタンは、レポートの「ハーネスの記録」に書く
- タイトルの「ニューゲーム」は本編に入る唯一の道なので、`irregular_only` にしない（`random` で本編に進めなくなる）
- Enter・Space は、エンジンのフォーカスがあるボタン（`selected`。§3）を押す。区分のあるボタンにフォーカスがあるあいだは、通常の操作の Enter を候補に入れない。イレギュラー操作の Enter・Space の連打は、`irregular_only` のボタンにフォーカスがあるときだけ入れる（方向キーで右クリックメニューの終了ボタンにフォーカスを移し、Enter でゲームを終了して C-01 にした）。フォーカスが分からないとき（パッケージ 0.12.0 より前）は、これまでどおり入れる

- セーブの削除や上書きは指定しなくてよい（ラン前に退避し、ラン後に戻すため）
- 押す直前に、押す位置の要素が最新の状態に含まれているか確認する
- 同じ状態で同じ操作を繰り返そうとしたら次点へ

#### 役割の推定と判定
人がボタンを見て用途を察するように、押す前に文字・名前・見た目から役割を推定し、押したあとに観測した事実で確定する。推定は1回目の副作用（本編の途中でタイトルへ戻る、終了してしまうなど）を避けるために使い、確定は観測だけで行う。

推定（押す前）では、上から順に見て、最初に当てはまったものを使う。

| 手がかり | 取り方 | 例 |
|---|---|---|
| ボタンの文字 | ハーネスが、撮った画面の文字を OS の文字認識で読む（下の「画面の文字を読む」）。画像に焼き込まれた文字も読める | 「終了」「タイトルへ」 |
| ボタンの名前 | `menu` のボタンの `name`（GameObject の名前） | `QuitButton`、`ExitButton`、`WebSiteButton`、`ToTitle`、`ResolutionDropdown` |
| ドロップダウンの項目 | 開いたリストの項目の文字 | 「1920 x 1080」「フルスクリーン」 |
| ボタンの見た目 | 画面の切り抜きを、ローカルの画像モデルに見せる（下の「画像による推定」） | 文字が画像に焼き込まれたボタン、ドアや × のアイコン |

- 文字と名前は、`rules.yaml` の `role_hints` のキーワード（役割ごとの、日本語・英語などの語の一覧）で照らし合わせる。キーワードは yomawari 全体で共通に持ち、ゲームのプロファイルには書かない
- 複数の役割に当てはまったときは推定しない
- 文字で推定するのは、ボタンの名前として読める短い文字のときだけ。同じ `menu` に同じ名前のボタンが並んでいるもの（一覧のスロットなど。`Target.repeated`）と、文字（空白を除く）が `rules.yaml` の `role_hint_max_chars`（20）より長いものは、中身（題名・本文）を見せる項目で、文字の中の語は役割を表さないので、文字では推定しない（言葉の一覧で、英語の題名に "Exit" を含むスロットを `exit` と推定し、そのスロットを押さなくなった。そのスロットを一覧の目標にしたのに押せず、ほかのスロットもほとんど選ばれなくなって、質問に答えられないまま 67 分進めなかった）
- 文字・名前のキーワードからした推定は、押す前に、いまの文字・名前と推定の決まりで見直す。前のランで覚えた推定（`runs/_experience/<ゲーム>.json`）も見直し、成り立たなければ取り消して推定し直す（言語を替えて文字が変わった、推定の決まりを直した）。文字からした推定で、文字をまだ読めていないときは見直さない。押した結果からした推定は見直さない
- 推定した役割の区分で、1回目から押す（推定が `exit` なら終了の確認として、`to_title` ならイレギュラー操作のときだけ）

確定（押したあと）: 通常の操作でボタンを押してから `role_window_sec`（既定 5 秒）のうちに次のことが起きたら、そのボタンの役割として確定する。役割はボタン1つずつ（同じ名前が並ぶときは `"<menu>/<name>#<n>"`）で覚える。名前でまとめると、スロットの1つで観測したことが並び全体に効いてしまう。押したボタンは、入力を送る直前に覚える。入力を送り終えるまでのあいだにも、押した結果のイベントが届くことがある。送り終えてから覚えると、その結果を一つ前に押したボタンのものとしてしまう（設定の画面を開くボタンを、画面の設定を変えるボタンと確定した）。

| 観測したこと | 確定する役割 |
|---|---|
| プロセスが終了コード 0 で終わった（クラッシュダンプなし） | `exit` |
| 前面のアプリがゲーム以外に切り替わった | `external` |
| 起動して最初にボタンを持った、modal でない menu（タイトル画面として覚えておく。最初はボタンなしで出て、あとからボタン付きで出し直す menu も含む。タイトル画面はいちばん下の画面なので、起動の直後の右クリックで先に開いたメニューなど、modal の画面は取らない）が、本編（`line`）を挟んで再び出た | `to_title` |
| `resolution` イベントの値（`w` / `h` / `mode`）が変わった | `system_setting` |

- 終了は、ハーネスが終わると見込んで押した（`exit` の推定を確かめた）ときだけ確定する。見込んでいないのに押した直後に終了コード 0 で終わったときは、人がゲームを閉じたのかもしれないので `exit` の推定にとどめ、あとで終了の確認として押し直す。同じ起動のうちに、押したあと次の操作ができた（押しても終わらなかった）ことのあるボタンと、前のランまでに押して先へ進んだことのあるボタン（進め方の経験の `progress`）は、`exit` とみなさず「ハーネスの記録」に書く
- 推定が外れていたら観測で直す。推定が `exit` だったのに終わらなかった（「設定を終了」のような閉じるボタンだった）ときは、C-04 にせず推定を取り消す。C-04 は、観測で `exit` と確定したボタンだけに使う
- 推定がなく、観測でも何も起きなかったボタンは、通常の操作のまま
- 前にゲームの中で反応したボタン（押して画面が変わったことがある、前のランまでに押して先へ進んだ）は、押して画面が変わらず前面のアプリがゲーム以外だったときも `external` と確定しない。前に開いたブラウザなどが、あとから前面に出ていただけだから。ゲームを前面に戻し、「ハーネスの記録」に書く。`external` と確定していたボタンを押して前面のアプリが変わらなければ、確定を取り消して通常のボタンに戻す（前のランで誤って確定したものもこれで戻る）
- タイトル画面の再表示から `to_title` と確定したボタンは、どの画面をタイトル画面と見て確定したかを根拠に残す。起動してタイトル画面が分かったら、それと違う画面から確定したものを取り消す。タイトル画面を見誤っていたランの確定が、見誤りを直したあとも残り、先へ進むボタンを押さなくなるため。押して本当にタイトル画面へ戻れば、また確定する
- 1回目に推定なしで押して終了・外部アプリ・タイトル戻りが起きたら、終了なら再起動し（`max_restarts` に数えない）、ブラウザならゲームを前面に戻し、タイトルならそこから続ける。どれも夜間のファジングでは許容できる結果として扱う
- 推定と確定は経験の蓄積（§9「経験の蓄積」）に保存し、ランをまたいで使う。ビルドの `version` / `build_guid` も一緒に記録し、UI を作り直したビルドでは古い記録と区別できるようにする
- 新しく推定・確定した役割は、根拠と一緒に、そのランの `report.md`「ハーネスの記録」と体験レポートに載せる（「`TitleUI/QuitButton` は文字『終了』から `exit` と推定し、押して終了コード 0 で終わったので確定した」など）。意図しない終了（ボタンの不具合）や推定の誤りに、人が気づけるように
- 言語の切り替えのように観測できる事実に出ないものは確定できないので、推定のまま扱う。推定もつかないものは通常の操作のまま押す（押しても壊れないことを確かめるのがファジングの目的）。困るときだけ `[guard.buttons]` で区分を指定する

#### 画面の文字を読む
人がボタンの文字を読むように、ハーネスもボタンの文字を画面から読む（`fuzz/reading.py`）。UI の部品の作り（uGUI の `Text` か TextMeshPro か、独自の部品か、IL2CPP のビルドで型を探せるか）には頼らない（§1）。画像に焼き込まれた文字も読める。

- 画面が落ち着いて描画領域を撮ったとき（「画像による推定」と同じ画像）、まだ読んでいないボタンがあれば、OS の文字認識（macOS は Vision。端末の中で動き、ネットワークには出さない。`platform` の `read_text`）で画像全体の文字を読み、文字の矩形の中心が入っているボタンの文字とする。重なっているボタンでは、いちばん小さいもの（並びの中のスロット）に割り当てる。確からしさが `read_text_min_conf` 未満の文字は使わない
- 読んだボタンは、明るさが変わる（開示された、中身が入れ替わった）まで読み直さない。読んだ文字は、出し直された `menu` にも引き継ぐ
- 画面（menu）が閉じたら、その画面で読んだ文字は捨てる。ボタンの名前は並びの番号（`#n`）なので、同じ画面を次に開いたとき中身が違うことがある（開いた経路ごとに中身が変わる一覧など）
- 読んだ文字は、役割の推定（`role_hints`）と、文字で空と分かるボタン（`inactive_hints`）に使う。`events.jsonl` に `read_text` として残し、最初に読めたときに「ハーネスの記録」に例を書く
- 文字認識が使えない OS（Windows は未実装）では、ボタンは名前と見た目だけで扱い、「ハーネスの記録」にそう書く
- 文字認識が `read_text_timeout_sec`（30 秒）たっても戻らなければ、待つのをやめ、ランの残りでは読まずに名前と見た目だけで扱う。「ハーネスの記録」にそう書く。止まった文字認識は同じプロセスでまた呼んでも止まるおそれがあるので、起動し直しても読まない（macOS の Vision が戻らず、操作が 3 時間止まった）。文字認識はデーモンのスレッドで呼ぶ。`asyncio.to_thread` のスレッドだと、戻らないまま残ったとき、ランが終わってもプロセスがそのスレッドを待って終わらない
- 選択肢の本文は、アダプタがシナリオから出した文（`choices` の `text`）をそのまま使う（UI の部品ではなく、シナリオの中身なので）

#### 画像による推定
##### 明るさ（今は押せないボタン）
ゲームの UI では、ボタンを表示したまま暗くして「今は押せない」ことを表すのが一般的（アンロック前の回想・ギャラリーのスロット、セーブがないときの「つづきから」など）。押すと、押せないことを知らせる演出（震える、効果音）だけが出て、画面は変わらない。人はそれを見て明るいほうを先に押す。ハーネスも押す前に明るさを比べ、暗いものを後回しにする。

一覧の項目（下の「一覧の台帳と目標」）では、ここで決めた見た目（暗い・半透明・灰色・押せなかったものと同じ見た目・新しく明るくなった）は、台帳で `未確認` の項目のどれを先に見るか・押すかの順番にだけ使う。押した結果で決まった `押せた`・`押せない` は、見た目では変えない（見た目の判定が揺れるたびに、押すものが入れ替わらないように）。

- 画面が落ち着くたびに（`signature` が変わって `settle_sec` たったら）、同じ画面（`menu`）の中で同じ種類に見えるボタンの並び（同じ名前、または同じ大きさのもの）が3つ以上あれば、描画領域をキャプチャして、ボタンごとに明るさを測る
- 撮る前に、カーソルをボタンのない場所（描画領域の隅）へ動かして `hover_wait_sec` 待つ。カーソルがボタンの上に残っていると、ホバーの演出でそのボタンだけ明るく写り、ほかがすべて暗いと判定してしまう
- 比べる相手は、同じときに撮った画像の中の、同じ並びでいちばん明るいもの。ランのあいだに見たいちばん明るいものとは比べない。半透明の UI（右クリックメニューなど）は後ろの絵で明るさが変わるので、別のときに撮ったものと比べるとどのボタンも暗いと判定してしまう。見えている並びがすべて同じ暗さ（ロック中の回想ばかり）のときは暗いと判定できないが、画面の外は「一覧の台帳と目標」で見にいく
- 前に見たときは暗かったのに明るくなったボタンで、同じ並びにまだ暗いものがあるものは、新しくアンロックされたものとして、台帳の `未確認` の項目の中で先に押す（押したら外す。ランで1回だけ）。人が「さっき手に入れた回想だ」と気づいて探しに行くのと同じ。「ハーネスの記録」にも書く。文字で空と分かるもの（`inactive_hints`。空のセーブスロットなど）は、明るさが揺れて明るく見えても、明るくなったとしない
- 明るさは2通りで測る。平均の明るさ（画像ごと暗くしたボタン）と、明るい部分（明るい方から 1/10 の点）の明るさ（背景が透けていて、文字だけ灰色にしたボタン）。どちらかが、並びでいちばん明るいものの `dim_ratio` 倍より暗く、差が `dim_min_gap` 以上なら「暗い」とする
- 押せない（disabled）ボタンの見せ方は、ゲームごとの決まりより UI デザインの一般的な定石に従うことが多い。ハーネスはその定石から推定し、ゲームの実装（部品の透明度の値など）は読まない。定石は3つで、上から順に見る。2・3 を見るのは明るさで差がない並びだけ（暗いもののある並びに、明るさの違う絵柄のボタンが混じっていても、色で二重に判定しないため）
  1. 暗くする: 上の明るさ
  2. 不透明度を下げる: 後ろの絵が透けて混ざるので、濃淡（明るさの標準偏差）と鮮やかさ（RGB の最大と最小の差の平均）がどちらも小さく写る。どちらも並びでいちばん大きいものの `fade_ratio` 倍より小さく、差が `fade_min_gap` 以上なら「半透明」。スクリーンショットからは透明度そのものは測れないので、見え方で推定する
  3. 色を抜く（グレーアウト）: 濃淡は残るが色がない。鮮やかさが並びでいちばん大きいものの `grey_ratio` 倍より小さく、差が `fade_min_gap` 以上なら「灰色」。並びがもともと色のないボタン（いちばん鮮やかなものとの差が `fade_min_gap` 未満）なら灰色としない
  - 2・3 は半透明の画面の後ろの絵や、サムネイルの絵柄でも、たまたまそう見えることがある。押す順番を後回しにするのには 1 回の見え方で使うが、「押せないように見えるのに押せた」（V-07）には、そのランで続けてそう見えたものだけを使う（ボタンごとに、測った回数とそう見えた回数を数える）

  半透明・灰色のボタンは、暗いボタンと同じく後回しにし、V-07 の対象にする。どの見せ方で判定したかは「ハーネスの記録」と `looks` イベント（`disabled_looks`）に残す
- 見た目（明るさ・半透明・灰色・文字）のどれでも差が出なかったのに、押して反応したものとしなかったものが混じっていた並びは、ランの終わりに「ハーネスの記録」に「見た目では押せるかを見分けられなかった」と書く（ゲームが押せないことを見た目で表していないか、ハーネスの見方では拾えない表し方（鍵のアイコン・形など）をしている）。画面を撮れなかった（画面収録の権限がないなど）ときも、見た目で推定できなかったと1回書く
- 暗いボタンは、押す重みに `dim_factor` を掛ける（後回しにするだけで、押さなくはしない）。押しても反応しなければ、ほかのボタンと同じく「一度も反応しなかったボタン」に載り、S-05 にはならない
- 押せないように見えるのに押したら別の画面が出たら V-07（§10）。見た目は押せないのに別の画面に進むこと自体が不具合（アンロック前の回想が開ける、など）。暗いボタンも後回しにしたうえで押すのは、これを確かめるため
  - V-07 の対象は、押せないときの一般的な見せ方（半透明・灰色）か伏せ字で押せないと見たボタンだけ。ほかより暗いだけのボタンは後回しにするが V-07 にしない。暗い＝押せないかはデザイン次第で、絵柄やサムネイルが暗いだけのことがあるため
  - 押せないことを知らせる演出（震える、効果音、ボタンのない通知）は不具合にしない。そのため「画面の状態が変わった」（`signature`）ではなく、ボタンのある `menu` かモーダルの `menu` が開いた・閉じた、または `scene` が変わったときだけを「別の画面が出た」とする
  - 押してセーブが始まったとき（`save` の `phase: start`）は V-07 にしない。空きのセーブスロットはサムネイルがなくセーブ済みのスロットより暗く写るが、押してセーブするのが正しい操作のため
- 明るさはルールの判定（V-07）にも使うが、AI ではなくピクセルの計算なので、§1 の「Critical は AI の判定から出さない」には当たらない。誤って暗いと判定したときの影響を考え、Major にとどめる
- 暗いボタンがあった並びは、ランで1回だけ「ハーネスの記録」に書く。測った明るさと判定は、判定をあとから確かめられるよう `looks` イベントとして `events.jsonl` に残す
- 暗いボタンと文字で「空」と分かるボタンは、押したあと反応を `quiet_wait_sec`（1 秒）だけ待つ（ふつうは S-01 の `timeout_sec` の 5 秒）。何も起きないことを確かめるだけなので待ちすぎない。S-05 でも数えない（セーブ画面では反応した空のスロットが、ロード画面で反応しないのは正常）
- 押しても一度も反応しなかったボタン（ロック中のスロットなど）を押し直すときも、`quiet_wait_sec` だけ待ち、押す重みに `dim_factor` を掛ける。一度も反応したことがないので S-05 の対象でもない。一度でも反応したことのあるボタンは、反応しなくなったか（S-05）を確かめるので今までどおり待つ。前のランまでに押して先へ進んだボタン（タイトルの「はじめから」など）は、このランで反応しなかったことしかなくても `dim_factor` を掛けない（画面が切り替わる途中に押して反応しなかっただけのことがある）
  - このランで反応したボタンも、前のランまでに先へ進んだボタンも、続けて `answered_miss_limit`（3）回反応しなければ、ほかの反応しないボタンと同じに後回しにする（流れの手順の選び方の候補からも外す）。ゲームの進み具合が変わって、いまは押せなくなっていることがあるため。反応すれば数え直す
  - 反応しなかったボタンがそのあと開示されたら、反応しないボタンから外し、台帳の `押せない` も `未確認` に戻す（流れの手順の選び方の候補と一覧の目標に戻る）。人も、さっき押せなかった項目の題名が読めるようになっていれば、もう一度押す。「ハーネスの記録」にも書く。開示されたとみなすのは次のどちらか
    1. 画面から読める文字（英字・かな・漢字。伏せ字の文字・数字・記号は数えない）が、反応しなかったときより `revive_letters`（3）文字以上増え、伏せ字の文字が残っていない（「？？？」が題名になった）
    2. 反応しなかったあとに見たいちばん明るい見た目より、平均と明るい部分のどちらでも `dim_ratio` / `dim_min_gap` の基準ではっきり明るくなった
- 文字で「空」と分かるボタン（空のセーブ・ロードのスロットの「Empty」など。`rules.yaml` の `inactive_hints`）も、暗いボタンと同じく後回しにするが、押さなくはしない（セーブ画面では空きにセーブするのが正しい操作のため）。文字だけの判定なので V-07 には使わない
- 並びに伏せ字（「？？？」など）のボタンがあれば、その並びは明るさではなく文字で押せるかを決める。人は、サムネイルの下が「？？？」なら未開放、題名が書いてあれば開放済みと読み、サムネイルの絵の暗さでは決めない
  - 伏せ字の文字は `rules.yaml` の `inactive_hints.masked`。英数字・空白・番号に使う記号（「No.021」など）を除いた残りが伏せ字だけ、または伏せ字が2文字以上で残りの半分以上なら伏せ字とする（OCR が「？」の一部を読み違えることがあるため）。題名の終わりの「？」1文字は伏せ字としない
  - 伏せ字のボタンは暗いボタンと同じ扱い（後回し、V-07 の対象）、文字を読めて伏せ字でないボタンは暗くても押せる扱い、文字を読めていないボタンは明るさで決める
  - 並びに伏せ字のボタンがなければ、今までどおり明るさで決める（灰色にして押せないことを示すボタンは、文字はそのままのことが多いため）
- AI は使わない（速く、答えが揺れないため）。キャプチャできない（画面収録の権限がないなど）ときは、明るさなしで続ける

##### 手前の画面を見た目で判定する
ゲームが「モーダル」と知らせる印や画面を開いた順番は、ゲームの内部の振る舞いで、見えている画面と一致するとは限らない（一覧の上に要約が出たのに要約はモーダルと知らされず、後ろの一覧のスロットを押し続ける、など）。人は、ボタンの位置は変わらないのに見た目がまとめて変わった画面（暗幕がかかって暗くなった、別のパネルが重なった）を「後ろに下がった」とみなし、手前に出てきたものから次の操作を探す。ハーネスも画面から判定する。

- 画面が落ち着いて明るさを測るたびに（「画像による推定」と同じ撮影）、ボタンの明るさを、その画面が手前にあったときに同じ位置で測った明るさと比べる。`behind_ratio` 倍より暗い（または明るい）、かつ差が `behind_min_gap` 以上のボタンを「見た目が変わった」とし、比べられたボタン（3つ以上）のうち `behind_share` 以上が変わった画面を、後ろに下がったとする
- 後ろに下がった画面は、押す候補・探す対象・手前のモーダルから外す。手前に出てきたもの（ほかの画面のボタンや選択肢など）がないときは、後ろに下がったとはしない（背景が動いて半透明のボタンの見た目が変わっただけで、押せるものがなくならないように）
- 後ろの画面のボタンも測り続け、見た目が元に戻れば手前に戻ったとする。スクロールで位置が変わったボタンは比べない。ずれがボタンの幅・高さの `behind_move_ratio`（0.15）倍以内なら同じ位置とする（開いたあとの小さな動きの途中で測っても比べられるように）。比べられるものが3つに満たなければ、前の判定を残す
- 見た目での判定は、押した結果で確かめる。後ろに下がったとみなした画面があるあいだに、手前のもの（ほかの画面のボタン・選択肢）を押して続けて `behind_verify_misses`（2）回反応がなければ、その画面は実は手前で入力を受けていたとして判定を取り消し、その画面が閉じるまで後ろに下がったとはしない（スライドして出てくる途中のメニューを測って誤ると、押しても画面が変わらず、測り直すきっかけもないため）
- 後ろに下がったと判定したことは、画面ごとに1回「ハーネスの記録」に書く

##### 一覧の台帳と目標（画面の外を探す）
回想・ギャラリー・セーブのように、同じ種類のボタンがスクロール領域に並ぶ画面は、どのエンジンのゲームにもある。人はこういう一覧をまず一通り眺めて「どれが開いていて、どれが伏せ字か」を覚え、選ぶものを決めたら、そこまでまっすぐスクロールして押す。押して反応がなければ「これは押せない」と覚え、次の候補へ向かう。ハーネスも一覧ごとに台帳を持ち、押すものを目標として1つ決めて、そこへ向かう（`fuzz/listing.py`）。

この形にしたのは、一覧を動かす操作を出す仕組みが複数あり、操作のたびにそれぞれが候補を出して重み付きのランダムで選ぶと、逆の向きが交互に選ばれて一覧の中を行ったり来たりするため（動かせば中身は動くので、反応がないとしてあきらめることもない）。また、押せるかを毎回の見た目から決め直すと、判定が揺れるたびに押す候補が入れ替わるため。

- 一覧: 同じ画面（`menu`）で、同じ名前のボタンが3つ以上あるもの（「明るさ」の並びと同じ）。ゲームはスクロールで隠れた項目の矩形も送ってくる（`hidden`）ので、すべての項目の位置が分かる。表示される範囲は、`menu` の `scroll` の矩形（なければ描画領域）
- 台帳: 項目（label、`<menu>/<name>#n`）ごとに、次を覚える
  - 位置: 最後に受け取った矩形。スクロールすると全部の項目が同じだけずれるので、見えていない項目へどちらにどれだけ動かせばよいかが分かる
  - 文字: 見えたときに画面から読んだ文字（「画面の文字を読む」）。読むたびに番号だけ・題名だけと変わるので、画面を開いているあいだに読んだ文字はすべて覚え、どれかで正解に当たればよいとする。画面を閉じたら、前の手順で選んだものを照らすために、最後に読んだ文字だけを残す。次に開いたときは同じ label に別の項目が入っていることがあり、前に読んだ文字が残ると、その文字で別の項目を正解とみなしてしまうため。開き直して同じボタンが 3 つより少なくなった（一覧でなくなった）ときも、台帳にある項目なら文字を書き換える（項目が 1 つの一覧で台帳を更新せず、前に読んだ文字のまま、正解を選んだのに外れを選んだとみなし、答えを取り消し続けた）
  - 押せるか: `未確認`・`押せた`（押して反応があった）・`押せない`・`伏せ字`（文字が伏せ字。押さずに押せないとみなす）。`押せない` は、押して続けて `answered_miss_limit` 回反応がなかったもの。一度も反応したことのない項目（前のランで先へ進んだものも含めて）は、1回反応がなければ押せないとする（「明るさ」の節の、反応しなかったボタンの扱いと同じ）。押した結果で決まった状態を正とし、見た目で変えない。明るさ・半透明・灰色・同じ見た目のもの（「明るさ」の節）は、`未確認` の項目のどれを先に見るか・押すかの順番にだけ使う
  - 台帳は、画面を閉じてもランの間は label ごとに覚えておく（開き直すたびに一から見直さない）。ただし、読めた文字が前と違えば（中身が入れ替わった）その項目を `未確認` に戻す。ゲームの進み具合が入れ替わったとき（起動し直した、タイトルに戻った、流れの外でロードした）は、開示の状態が変わるので `押せた`・`押せない` を `未確認` に戻す（「ゲームの流れ」の `once` と同じ）
- 目標: 一覧ごとに押す項目を1つ決める。決め方は、そのときの目的による
  - ゲームの流れの手順で選ぶとき: 「答えの選び方」の順番で、まだ試していない候補のうち先頭のもの。`押せない`・`伏せ字` は飛ばす
  - 候補の文字がまだ分からない（読めていない項目がある）とき、または流れの外のとき: 台帳を埋める。`未確認` で文字を読めていない項目のうち、いちばん近いもの（今の表示範囲から動かす距離が短いもの）を目標にして、見えるところまで動かす（押さない）。見えたら文字を読み、次へ
  - ゲームが開いた画面で押せそうなもの（`押せた`、または見た目で押せそうな `未確認`）がない: `未確認` の項目を、見た目で押せそうなものから順に、いちばん近いものを目標にして押して確かめる
  - ハーネスがボタンで開いた寄り道の画面: 台帳を一通り埋めたら目標を持たない（押せるものがないのが正常なこともあるため）。画面のほかのボタン（閉じるなど）はふだんどおり押す
- 目標へ向かう: 目標が見えていて押せる（`covered` でない）なら押す。見えていなければ、目標の矩形と表示範囲から向きを計算して、その向きへ動かす（下にあれば、ホイールを下へ・上へドラッグ・下キー）。縦と横の両方にはみ出していれば、縦を先に合わせる
  - 動かしたあと、画面が落ち着いてから、目標の矩形が表示範囲に近づいたかを見る。近づかなかった手段（一覧が受け付けない方向キーなど）は、その画面では後回しにする。どの手段でも続けて `list_move_give_up`（6）回近づかなければ、目標に届かないとしてその画面を閉じるまで目標から外し、次の目標を決める
  - 方向キーで続けて `list_key_give_up`（2）回近づかなければ、その画面の一覧は以後ホイール・ドラッグで動かす（どの項目にもフォーカスがないと、方向キーで一覧が動かないゲームがある）。キーボード中心（`--input keyboard`）でも、この画面のホイール・ドラッグには混ぜる割合を掛けない。方向キーで近づかなかった回数は `list_move_give_up` に数えない。ハーネスの記録に書く（キーボードで遊ぶ人が一覧の先を見られないかもしれない）
  - 目標を持っている間は、その一覧を動かすほかの操作（モーダルでいつも試すドラッグ・ホイール・方向キー）を候補に入れない。目標へ向かう操作には `list_factor`（20）を掛け、試行回数で重みを下げない。一覧の外のボタン（閉じる・決定など）は、ふだんの重み（流れの `avoid` など）のまま候補に残す
  - 目標を押したら、結果を台帳に書き、次の目標を決め直す
  - 目標は、押すか届かないと分かるまで変えない。動かすたびに近さが変わるので、近さで決め直すと逆の向きの項目へ目標が入れ替わって行き来する。見にいっている途中・押しにいっている途中の項目は、見えるか押すまで続ける。流れの目標は、順番の先頭と同じ順位（近さより前の並べ方が同じ）のうちは変えない。見た目で押せそうか（暗い・押せなかったものと同じ見た目）は見えている項目しか測れないので、画面の外へ出た項目には最後に見えていたときの判定を使う（いまの判定だけで並べると、目標が見えて押せなさそうと分かるたびに、画面の外の測っていない項目へ目標が移り、上下へ行き来し続ける。閉じた画面の判定は忘れる）
- ページ送りの一覧（矩形が来ず、「次へ」ボタンでめくる一覧）は、台帳は今見えている項目だけで作り、ページ送りのボタンはふつうのボタンとして押す。矩形が来ず、ページ送りのボタンも見つからない一覧で、ゲームが開いた画面の見えている項目がどれも押せないときだけ、向きを決めずにすべての向きへ動かして探す（試行回数で重みを下げ、`blind_search_limit` 回まで）
- 誰が開いた画面か: 押したボタンに反応してボタンのある `menu` かモーダルが新しく出たら、その `menu` を寄り道として、開いたボタンと一緒に覚える（閉じたら忘れる）。押す前からあって後ろにあっただけの画面（要約を閉じたら、後ろにあった一覧が手前になった）は、押したボタンで開いたとしない
- 台帳を埋め始めた・終えたこと、目標に届かなかったこと、ゲームが開いた画面で押せるものが見つからなかったことを「ハーネスの記録」に書く。台帳（項目ごとの文字と押せるか）は、画面を閉じたときに `events.jsonl` に `listing` として残す
- 押す操作・動かす操作には、どの仕組みが出した操作か（`by`）と一覧の目標（`goal`）を `op` に残す（§9「状態ごとの通常の操作」）

##### 役割
画面から文字が読めない（アイコンだけのボタン）、またはキーワードに当てはまらないボタンだけ、見た目から推定する。

- 初めて見たボタンの矩形を、画面のキャプチャ（§8）から少し余白を付けて切り抜き、ローカルの画像モデル（Ollama。`[judge]` のモデル）に、役割の候補（`exit` / `external` / `to_title` / `system_setting` / `new_game` / `deny` / `none`）から1つを JSON で答えさせる。画面の中での位置づけが分かるように、同じ画面のほかのボタンの切り抜きも並べて渡す
- 確信度が `[judge] role_min_confidence` 未満なら推定しない
- 1つのボタンにつき1回だけ問い合わせ、結果は経験の蓄積に保存する（ビルドが変わったら問い合わせ直す）。問い合わせはファジングを止めずに裏で行い、答えが出るまでは推定なしとして扱う
- AI の答えは推定にだけ使う。確定は観測で行い、AI の答えから Critical は出さない（§1、§11）
- キャプチャ（フェーズ3）と Ollama の呼び出し（フェーズ5）を使うので、それらと一緒に実装する。それまでは文字と名前による推定だけで動かす

### 応答確認
イレギュラー操作の後に毎回、決まった操作（例: メニューを開く→`menu`、閉じる→`menu_close`、クリック→`line`/`line_done`）をして、一定時間内にイベントが返るか確認する。

フェーズ2の実装では、ゲームごとのボタン名に頼らずに済むよう、イレギュラー操作の次の通常の操作を応答確認として扱い、画面の状態が変わらなければ S-01 とする。
- 画面を動かす操作（方向キー・Enter・ドラッグ・ホイール）は使わない。結果がフォーカスやスクロール位置で変わり、正常でも反応しないことがあるため（設定画面のトグルにフォーカスがあるときの Enter など）
- 同じ状態で前に反応があった操作だけを使う。空のセーブスロット、ロックされた回想、押せないロールバックなど、普段から反応しないボタンで S-01 を出さないため。そういう操作がまだなければ、その回は応答確認をしない（止まっていれば S-02 が拾う）
- 前に反応があった操作でも、いま押しても反応しないと見込んでいるボタン（暗い、文字で空と分かる）は使わない
- 最前面の画面をゲームが開いたとき（ハーネスの操作で開いたのでないとき）は、ハーネスが開いた同じ名前の画面とは別の状態として数える。同じ画面でも、ゲームが開いたときはモードが違い、効く操作が違うことがある。メニューから開いた一覧は Esc で閉じるが、質問でゲームが開いた同じ一覧は答えを選ぶまで Esc で閉じない。メニューから開いたときに反応した Esc で質問の一覧を確かめ、S-01 にした（ゲームは止まっていなかった）
  - ボタンを押して開いた画面でも、押す前から最前面のモーダルの後ろでスクリプトのコマンドが進んでいて、そのボタンでその画面が開いたことがこのランでまだなければ、ゲームが開いた画面とする。右クリックのメニューの後ろで質問のコマンドが進み、オートのボタンでメニューを閉じたら質問の一覧が出た。オートのボタンで開いた一覧とみなしてメニューから開いた一覧と分けず、そのとき反応した Esc で確かめて S-01 にした。前にそのボタンで開いたことがあれば（メニューから一覧を開くボタンなど）、後ろでスクリプトが進んでいても、そのボタンで開いたとする
- 押すと切り替わるもの（`type` が `toggle` のボタンと、押したら設定の値だけが変わり画面は切り替わらなかったボタンと、押したら同じ画面のほかのボタンの文字だけが変わったページ・タブのボタン）は使わない。オンになったあとは、もう一度押しても何も起きない（押してロードに切り替えたタブを応答確認で押し直し、ほかに前に反応した操作もなかったので S-01 としてゲームを止めた。セーブ画面で表示中のページのボタンを押し直したときも同じだった）
- 反応がなければ、すぐには S-01 としない。同じ状態で前に反応があった別の操作で、S-01 の `checks`（2）回まで確かめ、どれにも反応がないときだけ S-01 とする。状態は最前面の画面の名前で分けるので、同じ画面でも、モード・スクロール位置・スロットの中身によって、前に反応した操作がいまは何も起こさないことがある（すでに選ばれているタブ、端までスクロールした一覧のスクロールバー、空きのスロットで、S-01 の 4 件がすべて誤検知だった）。もう一度確かめる回の `op_result` には `recheck` を、最後の回には先に反応がなかった操作（`verify_tried`）を記録する
- 応答確認で反応がなかった操作は、その状態では応答確認に使わない（前の操作の結果がたまたま遅れて届き、反応したと覚えたものもここで外れる）
- 応答確認を待っている間に別のイレギュラー操作が入ったら判定しない
- 待っている間にスクリプトのコマンド（`command`）が届いていれば、画面の状態が変わらなくても S-01 としない。本文のない演出（背景の切り替えと待ちが続くところなど）では本文送りが効かないのが正常で、ゲームは止まっていない。本当に止まっていればコマンドも進まない。`op_result` の `commands_ran` に記録する

### ゲーム固有の仕様
ゲームごとの画面の仕様（押せない条件、役割、スクロール、ドロップダウンなど）は、誰がその情報を得るかで3つの層に分ける。上の層で足りるものは下の層に書かない。対象のゲームのコードには Yomawari の概念（インターフェース、コンポーネント、属性など）を入れず（§1）、ゲーム側の作業はパッケージを入れることとプロファイル（設定ファイル）を置くことだけにする。

3層の分け方はエンジンに依存しない。ハーネスが受け取るのは §3 の形式のイベントだけで、どのエンジンが出したかは区別しない。エンジンごとに作るのは ① を担うゲーム側の部分で、yomawari の対象（§1）は Unity 製のゲームなので、いま実装するのは Unity 版（UPM パッケージ）だけ。Unity 版の中も、Unity 共通の部分と、ノベルゲームのアセットごとのアダプタに分ける（いまは Naninovel だけ。§3「共通の部分とアセットごとのアダプタ」）。ほかのエンジンの考え方は `docs/game-integration.md` §6（未検証）に置く。

| 層 | 置くもの | 定義する場所 | 例 |
|---|---|---|---|
| ① エンジンの標準 UI から自動で読み取る | エンジン・アセットの標準 UI 部品から分かること | エンジンごとのパッケージと、アセットごとのアダプタ（§3。ゲームごとの作業なし） | スクロール領域による切り取り、ボタンの種類（Unity 共通）、Naninovel の標準の終了ボタン・設定のドロップダウンの役割（Naninovel のアダプタ） |
| ② 推定し、押した結果で確定する | ゲームのコードしか知らないことを、人がボタンを見て察するように推定し、押した結果で確かめる | ハーネス（経験の蓄積に保存） | 自作の終了ボタンは押すと終了する。回想一覧のロック中のスロットは押しても反応しない |
| ③ テストのやり方 | どう遊び、何を許容するか | ゲームのプロファイル（ゲームのリポジトリでコミットする設定ファイル） | 画面ごとの重み、押してはいけないボタン、既知で無害なエラー |

#### どの層に置くかの決め方
ゲームの仕様に出会ったら（例: 回想一覧で、サムネイルの下が「？？？」なら未開放）、上から順に問い、最初に当てはまった層に置く。

1. エンジンの標準部品から分かるか → ①（パッケージ）
2. 初めて遊ぶ人が、説明されなくても画面から察せるか → ②（ハーネスが推定し、押した結果で確かめる）。多くのゲームに共通する見せ方（「？？？」の伏せ字、「空き」「Empty」、灰色のボタン、「終了」「タイトルへ」の文字など）は、ゲームの名前を入れずに、ハーネスの既定（`rules.yaml` の `inactive_hints` / `role_hints` など）に置く。「？？？」の伏せ字はここに当たるので、`inactive_hints.masked` に置き、プロファイルには書かない
3. 人も遊び方を教わらないと分からないか、テストの方針か → ③（ゲームのプロファイル）。遊び方のサイクル（`[[flow]]`）、押してはいけないもの、許容するエラー、画面の重み

- ② に置くか迷ったら、「ほかのゲームにも同じ見せ方がありうるか」で決める。ありうるなら、そのゲームの例をきっかけに ② の既定に語や文字を足す（ゲームの名前は入れない）
- そのゲームだけの独自の見せ方で ② の既定から外れるもの（独自の記号で未開放を示すなど）は、プロファイルから ② の既定に足せる口を作って ③ に書く（いまはその口はない。必要なゲームが出たら作る）
- どの層でも、ゲームのコードに Yomawari のための実装は入れない（§1）

#### ① エンジンの標準 UI から自動で読み取る
以下は Unity 版（UPM パッケージ）の内容。uGUI と TextMeshPro の標準部品（とそれを継承した部品）は Unity 共通の部分が読み、アセットの標準部品（Naninovel の終了ボタンなど）はそのアセットのアダプタが読む（§3）。扱えるのはこれだけ。自作の部品、UI Toolkit、標準部品を継承していないアセットの UI は対象外で、② で覚えるか ③ で補う。あるゲームで通っても、ほかのゲームで通るとは限らない。

| 対象 | ① で読み取る部品 | ① で拾えないとき |
|---|---|---|
| スクロールで隠れた項目 | `ScrollRect`、`RectMask2D`、`Mask` | ハーネスは、モーダルな画面ではいつもドラッグ・ホイール・方向キーを試し（§9「状態ごとの通常の操作」）、中心が描画領域の外のボタンは押さない。マスクで隠れているが描画領域の中にあるボタンは、① でしか除けない |
| ボタンの種類 | `Button`、`Toggle`、`Dropdown` / `TMP_Dropdown`、`Slider`、`InputField` / `TMP_InputField` | `other` になる。押しても並びが変わらないものは、② で「反応しないボタン」として後回しにされる |
| ボタンの役割 | アダプタが知っているアセットの標準部品。Naninovel のアダプタでは `TitleExitButton`（exit）、`ControlPanelTitleButton`（to_title）、`TitleNewGameButton`（new_game）、`GameSettingsLanguage` / `Resolution` / `ScreenMode` / `GraphicsDropdown`（system_setting） | ② で推定し、押した結果で確定する |
| 開いたドロップダウンのリスト | `Dropdown` / `TMP_Dropdown` が開いたときに作るリスト（非公開のフィールド `m_Dropdown`。`Dropdown` には開いているかを返す公開の口がないため） | 押しても反応しないボタンとして扱われる |

- ボタンの矩形を、祖先の `RectMask2D` / `Mask` の矩形と画面で切り取る。中心が見えていないボタンは `hidden` にし、ハーネスは押さない（スクロールで隠れた項目を押して、別の要素に当たるのを防ぐ）
- ボタンの中心に EventSystem のレイキャストを当て、ほかの UI に先に当たるボタンは `covered` にする。ハーネスは押さず、S-05 の対象にもしない。どの画面がいちばん上かを、表示された順番ではなく、実際にクリックが当たるかで決めるため（Order in Layer の大きい画面の下になったメニューのボタンを押し続けて、S-05 を誤検知しないように）
- ボタンがすべて `covered` のモーダルは、いちばん手前のモーダルとしない。そのモーダルに向けた動かす・抜ける操作（Esc など）もしない（見えないメニューに方向キー・Enter・Esc を送ると、見えないまま項目が選ばれて進めなくなることがある）
- ボタンの一部が `covered` のモーダルより後に出た、モーダルでない画面に、`covered` でないボタンが見えているなら、その画面を手前の画面とする（ゲームがモーダルの印を付け忘れた、上に重なった画面）。モーダルのボタンがどれも覆われていなければ、あとから出た画面（文字の枠など）があってもモーダルを手前とする。閉じずに出し直された（動かした・ボタンが変わった）ときは、出た順番を変えない
- `ScrollRect` ごとに、表示される範囲（`rect`）と、どの方向にまだ項目があるかを `scroll` で出す。ハーネスは、一覧の目標が表示範囲に入っているか・どちらへ動かせばよいかを、この `rect` で決める（§9「一覧の台帳と目標」）
- ボタンの種類（`type`）を出す。押しても `menu` の並びが変わらない種類（`toggle` / `dropdown` / `slider` / `input`）は、S-05 の対象から種類で外す
- `Dropdown` / `TMP_Dropdown`（とそれを継承した部品）が開いている間は、リストの項目を `<ドロップダウンの name>.List` のモーダルな `menu` として出し、閉じたら `menu_close` を出す（パッケージ 0.14.0 から）。元の画面の `menu` からは、リストの項目とスクロール領域を除く。ハーネスは項目を選ぶか、リストの外を押して閉じる。リストが開いたことを「反応あり」とみなす
- `locked` は、エンジン・アセットが押せないと分かっているとき（Naninovel のアダプタでは選択肢の `Locked`）だけ出す

#### ② 推定し、押した結果で確定する
ゲームのコードしか知らないこと（このボタンは終了する、このスロットはロック中で押しても何も起きない）は、ゲームに伝えてもらわず、ハーネスが推定し、押した結果で確かめる。

- 役割: §9 ガード「役割の推定と判定」。ボタンの文字・名前・見た目から推定し、終了・外部アプリ・タイトルへ・画面の設定を、押したあとに観測した事実で確定する
- 押しても反応しないボタン: 同じ状態で押して反応がなかった操作は、`no_response_factor` で後回しにする（§9「操作の選択」）。一度も反応したことのないボタンは S-05 の対象にしない（§10）。ロック中のスロット、空のセーブスロット、押しても並びが変わらない自作の部品は、どれもこれで扱える
- 覚えたことは経験の蓄積（§9「経験の蓄積」）に保存し、体験レポートで開発者が確かめられるようにする

#### ③ ゲームのプロファイル
テストのやり方は、ゲームのリポジトリに置く `yomawari.profile.toml` に書いてチームで共有する。`yomawari.toml`（マシンごと、コミットしない）からは参照だけをする。

```toml
# yomawari.toml
[builds.mac_dev]
path = "~/Builds/MyGame_Dev/MyGame.app"
profile = "~/work/MyGame/yomawari.profile.toml"
```

```toml
# MyGame/yomawari.profile.toml
locale = "ja-JP"                        # プロファイルの言語（下の「プロファイルの言語」）。表より前に書く

[guard.roles]                           # 役割ごとの区分を、既定値から変えるときだけ書く
# to_title = "normal"                   # 例: タイトルへ戻るのも通常の操作にする

[guard.buttons]                         # 推定できない deny と、推定・確定した役割の上書き
# deny = ["TitleUI/ShopButton"]

[screens.GalleryUI]                     # menu の name ごと
weight = 0.5                            # この画面のボタンの重みに掛ける
silent = ["AutoSlot"]                   # 押しても反応しないのが仕様のボタンの name（反応しなくても検出しない）

[rules.L-01]                            # rules.yaml のパラメータのうち、ゲーム固有のもの
ignore_patterns = ["<既知で無害なエラーの正規表現>"]

[[flow]]                                # ゲームの流れ（下の「ゲームの流れ」）
name = "質問に答える"
start = { screen = "ClueListUI", by = "game" }
avoid = ["ClueDetailUI/CloseButton"]
steps = [
  { screen = "ClueListUI", press = "ClueSlot*", note = "開示済みの手がかりを選ぶ" },
  { screen = "ClueDetailUI", press = "ReadButton", note = "手がかりを読む" },
  { scene = "clues/*", advance = true, note = "最後まで読む（答えの候補が開示される）" },
  { screen = "ClueDetailUI", press = "ChooseAnswerButton", note = "答えを選ぶ" },
  { screen = "AnswerListUI", press = "AnswerSlot*", note = "開示済みの答えを選ぶ" },
  { screen = "ConfirmUI", press = "OkButton", note = "この答えにする" },
]
answers = [                             # 質問ごとの正解（§9「答えの選び方」）。使うかはランの目的の answer_source で決める
  { at = "main/chapter1:12*", at_text = "どこで見つけたんだっけ？", pick = ["No.003*", "鍵*"], note = "3 番目の手がかりの「鍵」" },
]
```

- `answers` の `at` は質問の本文の行（`line_id`。ワイルドカード可）。外れへの返事のあとに出し直す質問のように、同じ質問の行がいくつもあるときは配列で書く
  - 流れを始めたときの直近 `ai_context_lines` 行のうち、いちばん新しい行で当たったものを、その質問の正解とする。外れへの返事で質問の行が少しずれることがあるので、最後の行だけでは比べない。それより前の行で当たるものは前の質問の正解なので使わない
  - 正解がいくつもある質問は、同じ `at` で `answers` を並べる
  - `at_text` には `at` の行の本文を書く（話し手の名前を除く。タグと空白は比べない。ワイルドカード可。`at` が配列なら、同じ数の配列で `at` の順に書く）。書くかは任意。書いておくと、ハーネスは `at` に当たった行で、ゲームが出した本文と比べ、違えばその正解を使わずに、正解の分からない質問として答えを探す。違ったことは、ハーネスが不具合の可能性を書いた記録としてレポートに残す。スクリプトを直すと行番号がずれ、`at` が隣の質問の行を指して、別の質問の正解で答え続けるため。
    - `at` に当たる正解がない行でも、同じスクリプトで `at` から `answer_at_shift` 行（既定 30）以内にあり、本文が `at_text` に当たれば、その行を質問の行として正解を使う。スクリプトに行を足し引きしただけで、正解が使えなくならないため。`at` はおおよその位置になり、本文（エンジンによらずアダプタが出す）で確かめる。いちばん近い `at` を使い、同じ近さで別の `at` があればどちらの質問か決められないので補わない。ワイルドカードで書いた `at` は補わない。補ったことは「ハーネスの記録」に書く（プロファイルの `at` を直すため）。同じ本文の質問がいくつもあるときは、`at` に当たる行を先に使う
    - `wrong_proceeds = true` は、外れても同じ質問に戻らずに先へ進む質問に書く（外れを数えて、あとで分かれるものなど）。同じ質問の正解のどれかに書けばよい。ハーネスは、答えたあと同じ質問に戻らなかったことを正解の証としているので、書かないと外れを正解と覚え、わざと答えた外れが先へ進んだことを、プロファイルの正解が古い可能性として「ハーネスの記録」に書く
    - `answer_at_shift` 行より遠くで本文が `at_text` に当たったときは、正解を使わない（離れた別の質問の行を取り違えないため）。代わりに、ずれた行の数を「ハーネスの記録」に書き、その質問で進めなかった区間の「プロファイルの正解」にも、正解がなかった理由として書く。`at` を直すか `answer_at_shift` を広げればよいと、レポートから分かるようにするため（演出を足している最中のスクリプトで `at` が 59 行ずれ、「正解なし」としか出ないまま 6 時間答えを探した）
    - シナリオを変えたときに `at` が古くなっていないかは、ゲーム側の CI で、`at` の行の本文と `at_text` を比べて確かめるとよい（シナリオのファイルの読み方はエンジンごとに違うので、ハーネスには入れない）
  - アダプタによっては、ロードで本文（`line`）を出さないまま、セーブしたところに戻る（Naninovel のアダプタなど。§3）。ハーネスは `save` を始めたときの本文の行をスロットごとに覚え、同じスロットの `load` を終えたら、その行をいまの行と直近の本文に戻す（思い出から質問の画面に戻ったときに、思い出の最後の行を質問の行として数えないため）。セーブのファイルは残るので、起動し直しても覚えている。ハーネスがセーブを見ていないスロット（前のランのセーブなど）のロードでは戻さない
- `pick` は、選ぶ手順（ワイルドカードで書いたボタン・選択肢）ごとに、選ぶものの画面に見える文字（ボタンは画面から読んだ文字、選択肢は本文。空白を除いて比べる。ワイルドカード可）を順に書く。ビルドで並びが変わっても合うように、label（`#n`）ではなく文字で書く。画面から番号だけ・題名だけが読めることがあるので、1つの手順に書き方をいくつも配列で書け（`[["No.003*", "古い鍵"], "鍵*"]`）、どれかに当たればよい
- 何も選ばずに一覧を閉じるのが正解の質問は、`pick` の代わりに `press`（選ぶ手順の代わりに押すボタン。`steps` の `press` と同じ書き方）を書く。`avoid` に書いたボタンでも、正解として押す。押して反応があれば、最後の手順まで進めたときと同じく答えたとして流れを終える（押したボタンを、選んだものの並びとして覚える）。流れを続けると、すぐあとの別の質問の一覧で、前の質問のつもりで同じボタンを押し続けるため
- プロファイルに書くのはテストの方針（役割ごとの押し方、画面ごとの重み、押してはいけないもの、許容するエラー）だけ。ボタンの役割や押せる条件は ① と ② で分かるので書かない。名前を書くのは `[screens.<menu>]` と `[guard.buttons]` だけで、ゲームの中の名前はなるべく増やさない
- エンジンごとの記述例（Unity + Naninovel、ティラノスクリプト、Ren'Py）は `examples/profiles/` に置く
- 読む順: `rules.yaml` / コードの既定値 → プロファイル → `yomawari.toml`（あとのものが上書き。配列は足し合わせる）。`yomawari.toml` に同じ節（`[guard.*]`・`[screens.*]`・`[rules.*]`）を書けば、そのマシンだけで足せる
- `[screens.<menu>]` の `silent` は、押しても反応しないのが仕様のボタン（セーブ画面のオートセーブの枠など）。ハーネスは押すのをやめず、反応しなければ「作用しないことを確かめた」として、S-05 と「一度も反応しなかったボタン」に数えない（`op_result` の `expected_silent` が `profile`）。押した結果からは、ロード画面では反応しセーブ画面では反応しない、のような枠を見分けられないため、プロファイルに書く
- `[finish]` の `at` には、届いたらゲームを最後まで遊んだとみなす本文の行・scene（`line_id` か `label`。ワイルドカード可）を書く。コマンドの行（`command` の `line_id`）にも当てる。本文を出さずにコマンドだけで終わるエンディング（体験版の終わりに「つづく」の絵を出してタイトルに戻るなど）を書けるようにするため。どこが最後のエンディングかは、人も遊び終えるまで分からないので、プロファイルに書く（「どの層に置くかの決め方」の 3）。書かなければ、エンディングのあとの遊び直しも 1 周目の続きとして数える（下の「エンディングのあとの遊び直し」）
- プロファイルに書けるのは `locale`・`[guard.roles]`・`[guard.buttons]`・`[screens.<menu>]`（`weight`・`silent`）・`[rules.<ID>]`・`[[flow]]`（`answers` を含む）・`[settings]`（`offered`）・`[finish]`（`at`）だけ。知らない節・項目・役割・区分、`rules.yaml` にないルールやパラメータは、書き間違いで黙って効かないのを防ぐためにエラーにする
- 画面を動かす手段（ドラッグ・方向キーなど）はプロファイルに書かない。モーダルな画面では、ハーネスがいつも試す
- `rules.yaml` には、どのゲームにも共通の判定基準だけを残す。S-05 は種類（`type`）で除く（`ignore_types`）。`ignore_patterns` の名前の既定値（`Toggle` など）は、`type` を出さない古いパッケージのビルド向けで、パッケージが `type` を出すようになったら消す
- 謎解きや選択の正解は `[[flow]]` の `answers` にだけ書く。`steps` は遊び方のサイクル（どの画面で何をすると次に進むか）を書くもので、正解は書かない。正解を書いても、ランの目的によっては使わず（`answer_source = "learn"`）、使うときもわざと外れを答える（`wrong_answer_prob`）。正解だけで最短に進むと、バッドエンドや外れの返事を確かめられないため

#### エンディングのあとの遊び直し
エンディングに届いても、ランは止めない。人が最後まで遊んだあとと同じく、タイトルからはじめから遊び直す（ハーネスの操作はふだんどおり）。1 回のランで最後まで届くようになると、遊び直しでは読んだ本文しか出ないので、レポートでは毎回、エンディングのあとの時間が「進めなかった区間」として出ていた。

- プロファイルの `[finish] at` に当たる行に入るたびに、`events.jsonl` に `finish_reached`（`line_id`・何回目か）を残す。当たる行が続くあいだは残さない。当たらないコマンドの行では、エンディングを出たとしない（scene で書いたとき、その scene のコマンドの行は scene の名前に当たらないため）
- レポートの「進めなかった区間」は、`finish_reached` から先を次の周として、新しく届いたところを数え直す（§12）。次の周で本当に止まったら、ふだんどおり区間として出す
- まとめに、エンディングに届いた回数・時刻・行を書く
- 「最後に新しく届いたところ」は、周をまたいで、ランの中で初めて届いた行のまま数える
- エンディングに届いたら、はじめから遊び直すまで（タイトルに出てから、ロードせずに本文が始まるまで）、タイトルに戻っても起動し直しても続きから遊ばない（§9「続きから遊ぶ」）。そのあいだに区間などでセーブをロードしても同じにする
  - いちばん新しいセーブはエンディングの中にある（エンディングの初めにゲームが自動でセーブする。ハーネスもエンディングの途中でセーブする）。続きから遊ぶとそのセーブをロードし、エンディングを読んでまたタイトルに戻る。これを 86 分くり返した
  - `finish_reached` は当たる行が続くあいだ 1 回しか残らないので、ロードしてエンディングに戻っても残らない。これを見て決めると、2 回目からはエンディングのあとと分からない

#### プロファイルの言語
設定の値（言語・本文の出る速さ・音量・ウィンドウの大きさなど）は、プロファイルに書かない。値はパッケージがエンジンの標準のサービスから読んで `settings`・`resolution` で出し（①）、どのボタンが設定を変えるかは、押して値が変わったかでハーネスが確かめる（②）。ゲームがどの項目をプレイヤーに変えさせるか（`[settings]`。下の「設定を変えに行く」）と、プロファイル自身の言語（`locale`）はプロファイルに書く。`answers` の `pick` などの文字を何語で書いたかは、プロファイルにしか分からないため。

- ゲームの言語（`settings` の `locale`）が `locale` と違うあいだは、プロファイルの正解を使わず、答えの当たり外れも数えない（選んだものの文字を、正解の文字と比べられないため。わざと外れを答える数も減らさない）。覚えた外れ・正解（§9「経験の蓄積」）にも足さない
- ボタンを押して `locale` が変わったら、そのボタン（label）と切り替わった言語、その画面を開いたボタンの並び（`opened_by` をたどる）を、経験（`runs/_experience/<ゲーム>.json` の `locale`）に覚える
- 違う言語のあいだは、`locale` に切り替えたことのあるボタンの重みに `locale_factor`（20）を掛ける。その画面が出ていなければ、その画面を開くボタン（開くまでの画面のボタンも。いちばん外側の画面を右クリック・キーで開いたなら、その操作も。下の「設定を変えに行く」）に掛ける。ただし、押すと開く画面がもう出ている操作には掛けない（右クリックで開いたメニューが出ているのに右クリックを優先し、メニューを閉じては開くのをくり返した。メニューの上に開いた画面では右クリックが効かず、押し続けて S-06 にした）。その画面で続けて `locale_miss_limit`（3）回反応しなかった操作にも掛けない。掛けた操作は反応がなくても重みを下げないので、右クリックの効かない画面で右クリックを押し続けた。まだ押して確かめていなければ、戻しに行かない。区間（ガチャプレイ・ボタンの網羅）のあいだは、言語を変えるのも試したいことなので戻さない
- ゲームの使える言語（`settings` の `locales`）に `locale` がなければ、戻しに行かず、「ハーネスの記録」に書く
- 違う言語だった時間と言語、ランを始めたときの言語、そのあいだに答えて当たり外れを数えなかった回数、ランの終わりまで戻せなかったことを、「ハーネスの記録」に書く
- ときどき設定画面を開いて値を変えにいくのは、下の「設定を変えに行く」

#### 設定を変えに行く
人は遊ぶ途中で、タイトル画面のサブメニューや、プレイ中のメニューから設定画面を開き、文字の速さや音量を変える。設定を変えたあとに落ちる・固まる・値が次の起動に残らない、といった不具合は、設定画面を開く回数が少ないランダムな操作だけでは見つけにくい（設定画面のボタンは押していたが、タイトル画面から設定画面を開いたのは 4 回だけで、変わらなかった設定もあった）。そこで、決まった間隔で「この設定を変えに行く」という目標を立てる（`fuzz/settings_tour.py`）。

- どのボタンが設定を変えるかは、プロファイルに書かない（上の「プロファイルの言語」と同じ）。押して `settings` の値だけが変わった（画面は変わらなかった）ボタンと、変わった設定・押したあとの値、その画面を開いた操作の並び（`opened_by` をたどる）を、経験（`runs/_experience/<ゲーム>.json` の `settings`）に覚える。右クリックメニューのように、いちばん外側の画面を右クリック・Esc などのボタンでない操作で開いたときは、その操作（`right_click`、`key esc`）を並びの先頭に入れる。ボタンでない操作で開いた画面は `opened_via` に覚え、`opened_by` には入れない（ゲームの流れの `by` や一覧の寄り道では、今までどおりゲームが開いた画面として扱う）。開き方は、入り口（並びの最初のボタン。タイトル画面から・プレイ中のメニューから）ごとに1つずつ、新しいものを覚える
- ゲームがどの設定をプレイヤーに変えさせるかは、プロファイルの `[settings]` の `offered` に、`settings` の値の名前で書く（例: `offered = ["locale", "reveal_speed", "master_volume", "bgm_volume", "sfx_volume", "screen_mode", "resolution"]`）。値はどのゲームでもエンジンにあるので、画面を見ても、まだボタンを見つけていないのか、ゲームがあえて外したのかは区別できない。これはゲームの作り方の方針で、人も教わらないと分からない（「どの層に置くかの決め方」の 3）。書かなかった標準の項目は、ゲームがあえて外したものとして扱う。`[settings]` を書かなければ、ゲームが値を出した項目をすべて変えさせるものとして扱う（書かないゲームは今までどおり）。
  - 変えに行くのは `offered` の項目だけ。「ハーネスの記録」の「一度も変わらなかった設定」も `offered` の項目だけを挙げる（外した項目は、ボタンがなくて当然）
  - 画面モード・解像度・画質を変えるボタンは、ガードで `system_setting`（イレギュラー操作でだけ押す）になり、ふだんは押さない（ウィンドウの大きさが変わると、ボタンが画面の外に出るなど、ほかの検出の邪魔になる）。これらの項目が `offered` にあれば、変えに行くときだけ、`system_setting` と推定・確定したボタン（`[guard.roles]` や `[guard.buttons]` で `deny` にしたものは除く）を候補に入れて押しにいく。まだ何を変えるか覚えていないボタンも押す。候補に入れるのは、変えに行く設定のために押すボタンだけで、ほかの画面の設定のボタンは通常の操作としても押さない（解像度を変えに行くあいだに、フルスクリーンのボタンを通常の操作で押し、ハーネスが何も押せなくなった）。変わったら、変えに行くのを終えずに、そのランで最初に見た値に戻しにいく（戻す値にすると覚えたボタン、なければまだ押していないボタン、その設定を変えると覚えていない画面の設定のボタンの順に押す。選ばれている値のボタンは押さない。ウィンドウで始めたランでフルスクリーンにしたあと、ウィンドウに戻すボタンを覚えておらず、フルスクリーンのボタンを押し続けた）。押していなくても、値がもう元の値なら戻し終えたとみなす（起動し直すと、ゲームは保存した元の値で立ち上がる。変わった知らせが押したあとの待ち時間より遅れて届くこともある）。戻した回数と戻せなかった回数を「ハーネスの記録」に書く
  - 押すとほかの設定もまとめて変わると分かったボタン（設定のリセットなど）は、ほかに押すものがないときだけ押す。変えに行くたびに音量・言語なども変わり、A-03 などが比べる区間を崩すため。何を変えるかまだ分からないボタンは、覚えるために押す。ただし、その画面が開いているのに出ていないボタン（台帳に残っている、前のビルドの画面にあったものなど）は選ばない（それを先に選び、出ているボタンを押さないまま時間切れになった）
  - 起動の引数で画面の大きさを渡していれば（`[builds.<名前>] args` の `-screen-width` など）、起動し直すと引数の値に戻るので、F-03 はその値を比べない（§10）
  - `--screen`（`run.screen`）で画面を決めたランでは、解像度・画面モードを変えに行かない（下の「画面の前提」）
  - `offered` にあるのにゲームが値を出していない項目（パッケージが古い、名前の書き間違い）は、「ハーネスの記録」に書く
  - レポートの「設定」の節に、標準の項目ごとの扱い（変えさせる・外した）と、このランで変わった回数・最後の値を表で出す（§12）。外した項目が変わっていたら、外したはずの設定を変える口が残っているかもしれないので挙げる
- `settings_tour_interval_sec`（1200 秒）ごとに、覚えたボタンで変えられる設定のうち、このランで変わった回数（巡回のほかの押下で変わったものも数える）がいちばん少ないものを選び、変えに行く。`events.jsonl` に `settings_tour`（`result`: `start` / `gave_up`）を残す
- 変えに行くあいだは、その設定を変えるボタンの重みに `settings_tour_factor`（20）を掛ける。押せば今と違う値になるボタンだけに掛け、選ばれている値のボタンには掛けない（押しても変わらない。画面モードを変えに行き、選ばれているフルスクリーンのボタンを押し続けた）。画面モード・解像度・画質で、今と違う値にすると覚えたボタンがなければ、その設定を変えると覚えていない画面の設定のボタンに掛ける。覚えた効き目は押したときに変わった設定だけなので、押したときにもうその値なら残らない（解像度のボタンは画面モードもウィンドウにするが、ウィンドウのときに押して覚えたので、解像度しか覚えていなかった）。その画面が出ていなければ、覚えた開き方の操作（入り口すべての分）に掛ける。ただし、押すと開く画面がもう出ている操作には掛けない（右クリックで開いたメニューが出ているのに右クリックも優先し、メニューを閉じては開くのをくり返して、時間切れになった）。開き方の最初の一歩がボタンでない操作（右クリック・キー）で、押しても反応がなかったら、変えに行くのを終えるまで、同じ状態（最前面の画面）ではその操作に掛けない。その一歩が効くのは、開き方を覚えたときの画面だけのことがある（セーブの画面などが開いているあいだに、効かない右クリックを押し続け、時間切れまで使っていた）
- その設定が変わったら終える。`settings_tour_timeout_sec`（300 秒）のうちに変えられなければあきらめ、「ハーネスの記録」に書く
- 区間（ガチャプレイ・ボタンの網羅）、ゲームの流れの途中、言語を戻しているあいだ、続きから遊ぶあいだは、変えに行かない（言語を戻すほうを先にする。続きから遊ぶほうを先にする）
- 変えたあとは、ふだんどおり遊び続ける。落ちる・固まる・エラーが出るのは、C・H・S・L 系のルールで見る。次の起動に値が残っているかは F-03 で見る
- 「ハーネスの記録」に、変えに行った回数・変えられた回数・あきらめた設定、変えたときの入り口、このランで変わった設定と回数、一度も変わらなかった設定（変えるボタンを見つけていないものは、そう書く）を書く
- 値が本文に効いているかは、文字の速さを V-08、言語を V-09 で見る（§10）。設定を変えに行ったときだけでなく、ランの中で値が変わったときはいつも見る
  - 文字の速さ: 本文の1文字あたりの表示時間（`line` から `line_done` まで。ハーネスが途中で操作した行と短い行は除く）を、`reveal_speed` の値ごとに集めて比べる。値が大きいほど速い（§3 の `settings` の決まり。アダプタがこの向きに合わせて出す）。実際のランでは、0 で約 17〜19 ms、0.5 で約 7〜9 ms、0.75 で約 4 ms、1 で 0 ms（一度に出る）だった
  - 言語: 切り替えたあとの本文の最初の数行で、いちばん多い文字の種類（かな・漢字・ハングル・ラテン文字・キリル文字）が、その言語の見込みに当たるかを見る。見込みは `rules.yaml` の V-09 `scripts` に言語タグごとに書く
  - 音量で音が変わるかは、パッケージが出す最終出力の大きさ（`heartbeat` の `audio_db`）で見る（§10 A-03）。全体と BGM の音量だけで、効果音・ボイスの音量は見ない
  - A-03 は、比べる区間（変える前の `window_sec` と、変えて `settle_sec` たってからの `window_sec`）にほかの設定が変わると判定しない。そこでハーネスは、音量（全体・BGM）が変わってから `settle_sec + window_sec` のあいだ、設定を変えると覚えたボタンを押さず、イレギュラーな操作もしない。設定が変わってから `window_sec` のあいだは、音量を変えるボタンを押さない。待つ長さは `rules.yaml` の A-03 から決め、A-03 がなければ待たない。待った回数は「ハーネスの記録」に書く（音量が 61 回変わったのに、ほかの設定を続けて変えていたため、A-03 が判定できたのは 1 回だけだった）

#### ゲームの流れ
ゲームには、本編を読み進めるだけでは分からない遊び方のサイクルがある（例: 本編で質問が出る → 手がかりの一覧から開示済みのものを選ぶ → 読むと答えの候補が開示される → 候補から選んで答える）。ハーネスは画面ごとにボタンを試すので、それぞれの画面は動かせても、サイクルを最後まで回さずに途中で本編へ戻ってループすることがある。人がゲームの遊び方を説明するように、プロファイルの `[[flow]]` に手順を書いてハーネスに渡す（`fuzz/flow.py`）。

| 項目 | 内容 |
|---|---|
| `name` | 流れの名前（レポートに出す） |
| `start` | 流れが始まる条件。`screen`（いま押せる画面の名前）・`scene`（scene の名前、ワイルドカード可）・`choices`（選択肢が出ている）・`by`（`game`: ゲームが開いた画面 / `harness`: ハーネスがボタンで開いた画面）を組み合わせる |
| `steps` | 手順の配列。条件（`start` と同じ項目）と、そこでする操作を書く。`press`（押すボタンの名前。`<menu>/<name>` か `<name>`、ワイルドカード可）、`text`（押すボタンを画面に見える文字で書く。ハーネスが画面から読んだ文字と、空白を除いて比べる。ワイルドカード可。`press` と両方書けばどちらかに当てはまるもの。どちらも書かなければその画面のボタンならどれでもよい）、`advance = true`（本文を送る）、`choose`（選択肢を選んで答える。`true` ならどれでもよく、文字のワイルドカードを書けばその選択肢。条件を書かなければ「選択肢が出ている」）、`once = true`（同じ選び方で一度済ませれば、次からは要らない手順。下の「試行錯誤」）、`note`（説明。レポートに出す） |
| `avoid` | 流れの途中で押すと流れから外れるボタン（名前） |
| `avoid_text` | 同じく、画面に見える文字で書いたもの |

- ボタンはできるだけ画面に見える文字（`text` / `avoid_text`）で書く。人が遊び方を説明するときと同じ書き方で、作りの都合で変わる GameObject の名前に頼らないため。文字のないボタン（アイコンだけ）や画面から読めないボタンは、名前（`press` / `avoid`）で書く。文字がまだ読めていないボタンは、`text` の手順のボタンとみなさない
- 流れを追っている間は、いまの手順の操作の重みに `flow_factor`（20）を、`avoid` のボタンに `flow_avoid_factor`（0.02）を掛ける。一覧の中から選ぶ手順は、下の「答えの選び方」で順番を決め、「一覧の台帳と目標」の目標としてそこへ向かう。台帳で `押せない`・`伏せ字` の項目は選ばない。選ぶ手順（選択肢も）で `flow_factor` を掛けるのは目標だけで、正解が分からない質問では、ほかの候補はふだんの重みのまま（試し終えた候補は `flow_avoid_factor`）
- 手順のボタンを Enter で押したとき（エンジンのフォーカスのあるボタンを押す。§3 `selected`）も、そのボタンを押したとして、選んだものの並びに入れる。入れないと、一覧の項目を Enter で選んだ質問で、正解に沿う答えを外れのはずの答えとしてハーネスの記録に書く
- 手順は、いまの手順から後ろへ順に見て、最初に条件に当てはまったものに進む。同じ画面が2回出てくる流れ（読む前と読んだあとの画面）も、手順の順番で区別する
- 後ろの手順のどれにも当てはまらず、いまの手順より前の手順の画面に戻っていたら、人が戻って選び直すのと同じく、その手順からやり直す。選んだものの並びも、その手順の前までに戻す。同じ画面に戻る手順が前にもあり、そのあいだに選ぶ手順がなければ、まだ済ませていない `once` の手順を先にする（まだ読んでいない手がかりの画面に戻ったら、「答えを選ぶ」ではなく「読む」）
- 条件が `scene` だけの手順（思い出を最後まで読むなど）に当てはまっても、あとの手順の画面が手前に出ていれば、そちらを先にする。`scene` を何でいつ出すかはエンジンごとに違い（§3）、画面が先へ進んでも `scene` が変わらないことがあるため
- 同じ手順で選び直したら（選んで反応があったが、次の画面が出ずに一覧のままだった）、選んだものを置き換える
- 流れの始まりの画面にいる間は、流れの中とする
- 最後の手順で押して反応があれば、最後まで進めたとする。最後の手順が押す手順でない（`advance` で本文を最後まで読むなど）ときは、その条件から外れたら最後まで進めたとする。流れのどの画面・scene にも当てはまらない状態が `flow_idle_sec`（10 秒）続くか、タイトルに戻ったら、途切れたとする

##### 試行錯誤
流れを始めたときの本文の行（なければ scene）を「質問」とし、同じ質問で流れをもう一度始めたら、前に選んだ組み合わせは外れだったとみなす（正解ならゲームは先へ進み、同じ質問には戻らない）。人が「この手がかりのこの答えはだめだった」と覚えて次を試すのと同じ。

同じ質問かどうかの見分け方:
- 流れを最後まで進めて（答えて）から `flow_retry_lines`（6）行以内に同じ流れがまた始まったら、行が違っても同じ質問とする。外れへの返事は外れ方ごとに違う行なので、行だけで見ると同じ質問が別々になるため
- ただし、流れを始めた行が、プロファイルの正解の `at` で前の質問とは別の質問の行と分かるときは、別の質問とする（正解のあと数行で次の質問が出る場面で、正解を外れと覚えないように）
- 逆に、`flow_retry_lines` より多く読んでから同じ流れが始まっても、始めた行と前の質問の行が、プロファイルの同じ正解の `at` に並んでいれば、同じ質問とする（外れへの返事がバッドエンドのように長く、読み終えてから別の行で同じ選択肢を出し直す場面で、外れを正解と覚えないように）
- この 2 つの見分けでは、`at` の行番号がずれていて本文（`at_text`）で補った行（§9「答えの選び方」）は、補った `at` の行として見る（補う前の `at` で見ると、正解して着いた次の質問も、どの `at` にも当たらないので、同じ質問に戻ったとみなして正解を外れと覚えた）
- 答えたあと、ハーネスが前に戻したら、その答えの当たり外れを数えない。前に戻したとみなすのは、scene が変わらないまま質問の行より前の行を読んだ（巻き戻し）とき、流れの外でセーブをロードしたとき、または本文送り・スキップでない操作（バックログの巻き戻しなど）のすぐあとに前の行に戻ったとき。最後の場合は、巻き戻した先が質問の行そのものでもよい（正解を答えて先へ進んだあと、バックログで質問の行に巻き戻したのを、外れて同じ質問に戻ったとみなしていた）。また、これまでに巻き戻しになった操作の並びのすぐあとに scene が変わったときも、前に戻したとみなす。巻き戻した先がその前に見た別の scene（バッドエンドなど）のことがあるからだ。この先の行は初めて見た順番では前の行と限らない
  - 行の前後は、初めて読んだ順で比べる。質問の行は、プロファイルの正解の `at` に同じ質問の行が並んでいれば、そのうちいちばん先に読んだもの（出し直しの行で答えたとき、外れへの返事の行を出し直しの行より先に読んでいることがある）
  - 答えて本文を読んだあとに scene が変わったら（バッドエンドからゲームのボタンで質問の前に戻すなど）、ゲームが戻したとみなし、今までどおり外れとする

組み合わせは、選ぶ手順（選択肢、ワイルドカードで書いたボタン）で押したボタン・選んだ選択肢の並びで、木として覚える。各手順で選べたもの（押しても反応しないと分かっているものを除く）も覚える。決まった1つのボタンを押すだけの手順（答えを選ぶ・これにする）は、選び方が分かれないので数えない（数えると、その手順を通ったかどうかで同じ組み合わせが別のものになる）。

- 選べるもの（候補）は、手順の画面の一覧の台帳で決める。`押せない`・`伏せ字` は選ばない。`未確認` も候補にし、押して確かめる。見えているか画面の外か（`hidden`）では分けない（台帳に位置があり、目標としてそこへ向かうため）。試す順は下の「答えの選び方」で決め、順番が同じなら、見た目で押せそうなもの（暗くない・押せなかったものと同じ見た目でない）を先に試す。人も、明るいものが外れなら暗いものも試す（絵柄が暗いだけで選べる候補が答えのこともある）。「試せる組み合わせをすべて試した」は、`未確認` の候補もすべて試してから判断する
- 手順の画面がいちばん手前に出ているのに、その手順で選べるものが1つもない（答えの候補がまだ1つも開示されていない）ときは、いまの選び方を行き止まり（外れと同じ）として覚える。ただし、前の `once` の押す手順（読む）をその選び方でまだ済ませていなければ、行き止まりにしない（読む前に候補が空なのは当たり前で、読めば開示される）
- 選ばずに決まったボタンを押す手順で、手順の画面がいちばん手前に出ていてほかのボタンはあるのに、手順のボタンがないときは、どの選び方でも先へ進めない（答える場面ではない。ゲームが思い出を読ませるために一覧を開いたなど）。選び方の行き止まりにはせず、その場面（質問）では流れに沿うのをやめ、「ハーネスの記録」に書く。開示の状態が変わったら戻す。画面がまだボタンを1つも並べていないときは、ないとみなさない
- すべて試し終えた枝（その下で選べたものをすべて最後まで試した）は、`flow_avoid_factor` を掛けて後回しにする
- 試しかけの枝（前に選んで、まだ試していないものが残っている）があれば、読み直す手間を減らすため、ほかの枝より先にその下の候補を「答えの選び方」の順番で試す
- `flow_factor` を掛けた手順の操作（手順のボタン・本文送り・選択肢）は、Decider の試行回数で重みを下げない（`novelty` を外す）。同じ質問に答え直すたびに同じボタンを押すので、回数で下げると答え直すほど流れの優先が薄れ、手順の外の操作（ドラッグ・Esc など）が増えるため。同じ組み合わせを繰り返さないことは、この試行錯誤で見る
- `once` の手順（読むと候補が開示されるので、一度読んだものは読み直さない）
  - 同じ選び方で一度済ませたら飛ばし、その手順のボタンに `flow_avoid_factor` を掛ける。`once` の手順で押したものは組み合わせに数えない。「同じ選び方」は、その手順より前に選んだものだけで見る（同じ手がかりなら、どの答えを選んだあとでも読み直さない）。いまの手順より前の `once` の手順のボタンを押したとき（答えの一覧から戻って読んだなど）も、済ませたと覚える
  - 済ませた `once` の手順は、流れの名前によらず、手順の中身（画面・押すボタン）と選んだものの並びで覚える。流れの外でも、流れの選ぶ手順に当たるボタンを押して反応したら、その画面で最後に選んだものとして覚え、どれかの流れの `once` の手順のボタンを押したら、そのとき選んでいたもので済ませたと覚える。ほかの流れ（`once` を書いていないもの）や流れの外でも、いま選んでいるもので済ませた `once` の手順のボタンには `flow_avoid_factor` を掛ける
  - 選ぶ手順で目標を決めるときは、選ぶと次の手順（`once` を書いていない、決まったボタンを押す手順）が済ませた `once` の手順と同じになるもの（質問の流れで読んだ思い出を、「思い出を読む」の流れで選ぶ）を後回しにする。済ませた手順のボタンは後回しにするので、選んでも次の手順へ進めず、流れが切れては同じものを選び直す（読んだ思い出を選んでは言葉の一覧を見て戻る、を 32 分くり返した）
- いま選んでいるものの枝を試し終えた（候補をすべて試した、候補が空の行き止まり）のに、その先の決まったボタンの手順か、選べるものが1つもない手順の画面にいるときは、手順の操作を優先せず、流れから外れるボタン（`avoid`。閉じる・一覧に戻る）に `flow_factor` を掛けて前の手順へ戻る。人が一覧に戻って選び直すのと同じ
- 起動し直したとき、タイトルに戻ったとき、流れの外でセーブをロードしたとき（流れの中のロードは除く）、セーブの画面で選んだセーブをロードしたとき（流れの中でも）は、ゲームの進み具合が入れ替わって開示の状態が変わるので、済ませた `once` の手順と行き止まりを忘れる。外れと分かった答えは開示の状態によらないので覚えておく。ゲームが自分でロードしたセーブ（§9「続きから遊ぶ」の、セーブの画面に残らないセーブ。流れの外で読んだ思い出から本編に戻るなど）は、セーブの画面で選んだのでなければ除く。開示の状態は変わらず、忘れると戻るたびに同じ思い出を読み直すため（同じ思い出を 5 回読んだ）
- 外れと分かった組み合わせ（同じ質問にまた戻ってきた、その前の答え）は、`runs/_experience/<ゲーム>.json` の `flow_wrong` に覚え、次のランでも外れとして扱う
  - 選択肢は、押して画面が変わっただけでは答えとせず、ゲームがその選択肢を選んだと知らせたとき（`choices_done` の `id`）だけ答えたとする
  - 最後の答え（そのあと同じ質問に戻らなかったもの）は外れとして覚えない（別の質問に着けば、下の「答えの選び方」で正解として `flow_right` に覚える）。行き止まりも開示の状態で変わるので覚えない
  - ボタンは label（`<menu>/<name>#n`）で覚えるので、一覧の並びが変わるビルドでは外れの記録が合わなくなる（そのときは `yomawari experience forget --flow-wrong` で消す）
  - 「ハーネスの記録」に、前のランまでの外れを避けた数と、このランで新しく外れと分かった数を書く
- その手順で選べるもののすべての枝を（画面の外も含めて）試し終えたら、どれも同じ重みに戻し、「ハーネスの記録」に「試せる組み合わせをすべて試しても先に進めなかった」と書く（まだ開示されていないものが答えか、進めない不具合）。そのあとは、同じものを選び続けないよう、このランで選んだ回数の少ないものから選び直す。書いたあと、同じランでその質問に正解したら、この記録はレポートに出さない（選べるものの文字をまだ読めず、プロファイルの正解と照らせないうちに書くことがある）
  - 選び直したあとは、その先の手順でも戻らずに答える。ふだんは、選んでいる思い出の枝を試し終えたら一覧へ戻ってほかの思い出を選ぶが、ほかに道がないのに戻ると、選ぶ手順でまた選び直してその先でまた戻る、をくり返す（言葉を選ぶ画面と答える画面のあいだを 3 時間 15 分くり返した）
  - 選び直して選ぶ手順のボタンを `flow_exhausted_picks`（20）回押しても進めなければ、その質問をあきらめ、流れに沿わずにふだんの操作にする。「ハーネスの記録」にも書く。開示の状態が変わったら（起動し直した、流れの外でセーブをロードした、タイトルに戻った）、新しい選び方があるかもしれないので、もう一度流れに沿う
  - 1 つの質問で流れに沿った時間が `flow_question_max_sec`（1800 秒）を超えたら、`flow_question_rest_sec`（1800 秒）のあいだその質問から離れ、プレイの目的を「画面を見て回る」にする（ロードや画面の網羅で、ほかの場所を試す）。思い出を読むたびに選べるものが増えると、試し終える前に何時間も答え続けることがあるため（1 つの質問で 194 分、ランの 40% を使った）。離れているあいだは、開示の状態が変わっても戻さず、同じ質問に着いても流れに沿わない（「本編を進める」のプレイなら「画面を見て回る」にする）。時間が過ぎたら「本編を進める」に戻し、その質問にもう一度、`flow_question_max_sec` まで答える。思い出を読み進めて答えが見つかることがあるため（同じランで、44 分かけて答えられた質問があった）。時間は流れに沿っているあいだだけ数える。「ハーネスの記録」に書く。プロファイルに正解を書けば、正解に沿って答えるので、この上限にはかかりにくい
  - 同じ質問・同じ選び方で、同じ手順に前の手順から `flow_step_retries`（10）回より多く入っても、その先の手順へ進めない（最後まで進めない）ときも、その質問をあきらめる。手順のボタンが押しても届かない・反応しないと、選ぶ → 手順の画面 → 戻る、をくり返し続けるため（1834 回くり返した）。前の手順へ戻るのは入り直しとして数えず、先の手順へ進めたら数え直す
  - 選ぶ手順のボタンを続けて `flow_silent_picks`（8）回押して、どれも反応しなければ、その画面が閉じるまで流れに沿わない（どの流れも始めない）。開示されていない項目ばかりの一覧で、開示済みの項目を選ぶ手順に沿うと、反応しない項目だけを押し続けるため（3 分押し続け、閉じる操作を押さないまま S-06 になった）。反応があったら・手順が変わったら数え直す。次にその画面が開いたら、また流れに沿う

##### 答えの選び方
選ぶ手順で何をどの順に試すか（`fuzz/loop.py` の `_flow_goal` まわり）。開示された候補が増えると組み合わせが増え、ほぼランダムに試すと迷走する（外れるたびにバッドエンドを読んで戻るので、1 回の外れに数分かかる）。人は、答えが分かっていればそれを選び、分からなければ質問を読んで見当をつけ、もっともらしい順に試し、正解を覚える。ハーネスも、質問ごとに試す順番を先に決めてから試す。

- 質問ごとの正解は2つから得る。どちらもなければ「正解が分からない質問」
  - プロファイルに書いた正解（`[[flow]]` の `answers`。§9「③ ゲームのプロファイル」）
  - 前のランまでにハーネスが覚えた正解（`runs/_experience/<ゲーム>.json` の `flow_right`）
    - 答えたあと、同じ質問に戻らずに、ゲームが出した別の質問（ゲームが開いた画面（`by = "game"`）か選択肢で始まる流れ）に着いたら、その答えを正解として覚える。ただし、着いた質問が前に読んだ別の `scene` のもの（ゲームが前の場面へ戻した）なら、正解とせず S-07 にする。ハーネスが開いた画面で始まる流れ（読み返すなど）は、答えのあとに寄り道しただけかもしれないので数えない
    - 同じ質問に戻らないまま流れが終わった（ランが終わった、別の流れが始まらなかった）だけのときや、答えのあとタイトルに戻ったときは、バッドエンドからタイトルに戻ったなどと見分けがつかないので覚えない
    - 覚えた正解があとで外れと分かったら（同じ質問に戻った）、正解から外す
    - 正解は選んだものの label の並びで覚える。`flow_wrong` と同じく、一覧の並びが変わるビルドでは合わなくなるので、そのときは `yomawari experience forget --flow-right` で消す
- どちらを使うかは、ランの目的の `answer_source` で決める（§9「ランの目的」）
  - `profile`: プロファイルの正解を使う。プロファイルに書いていない質問は、覚えた正解を使う
  - `learn`: プロファイルの正解は使わず、覚えた正解だけを使う（答えを探す過程そのものを試す）
- 正解が分かっている質問では、選ぶ手順ごとに、正解に沿う候補を順番の先頭にする
  - プロファイルの正解は、ここまでに選んだものの画面に見える文字が `pick` の前の手順と合うときに、いまの手順の `pick` の文字で照らす（わざと外れた枝の先では、正解が分からない質問として選ぶ）
  - 画面から読んだ文字には、前後にアイコンや枠の読み違い（「•No.002 …」の「•」など）が付くことがあるので、`pick` は前後に余計な文字があっても当たるとする。同じ項目でも読むたびに番号だけ・題名だけと変わるので、画面を開いてから読んだ文字のどれかが当たればよいとする（閉じたら最後に読んだ文字だけを残す。「一覧の台帳と目標」）
  - 前に選んだものの文字が読めていない・読み違えたために、どの正解の `pick` の前の手順とも合わないときは、いまの手順の `pick` の文字だけで照らす。プロファイルに書いた文字に当たる候補がまだない（文字を読めていない）ときは、覚えた正解（`flow_right`）のうち、外れと分かっていないものの並びで照らす
  - 正解に沿う候補があれば（わざと外れを答えるときを除く）、ほかの候補を `flow_avoid_factor` で後回しにし、目標へ動かしている途中で別の候補を押さない。正解に沿う候補が見えていれば、一覧の台帳を埋め終えるのを待たずに目標にする
  - 正解に沿う候補がまだ見つからず、一覧の台帳を埋めている（まだ見えていない項目がある）あいだは、見えている候補も `flow_avoid_factor` で後回しにし、一覧を見終えてから選ぶ。正解の項目は、開示される前に読んだ伏せ字のまま台帳に残っていることがあり、見にいけば読み直せるため。見終えても正解に沿う候補がなければ、正解が分からない質問と同じように選ぶ
  - それでも、正解に沿う候補が見えていた選ぶ手順で別のものを選んでいたら（目標へ動かせず、ふだんの操作で別の項目を押したなど）、そのまま答えに進まない。試し終えた枝と同じく、流れから外れるボタン（`avoid`。要約を閉じるなど）を優先して前の手順へ戻り、選び直す。質問ごとに1回「ハーネスの記録」に書く。正解に沿う候補がまだ見えていない選ぶ手順（伏せ字・まだ開示されていない）では、ほかのものを選んでも外れとみなさない
  - 正解は、このランで一度答えて試し終えた枝でも選ぶ（タイトルから遊び直して同じ質問に着いたなど）。ただし、このランでゲームが外れと判定したもの（答えたあと同じ質問に戻った）は、正解に沿うと見えても選び直さず、組み合わせごとに1回「ハーネスの記録」に書く（プロファイルの正解が古いか、選んだものの文字を読み違えたか、ゲームの判定の不具合）。正解の照らし方を誤ったときに、同じ外れを答え続けないため。前のランまでに外れと覚えただけのもの（`flow_wrong`）では避けない（label で覚えているので、ビルドで並びが変わると合わないため）
  - 正解に沿う枝は、その先の手順でも、試し終えた枝として前の手順へ戻らない。選ぶ手順では正解を選び直すので、その先で戻ると、選んでは戻るをくり返す（ランの序盤に正しく答えた質問へ何時間もあとに戻り、正解の言葉を選んでは答えを決めずに戻り、流れから外れて 1 時間進めなかった）。その枝の下で、このランにゲームが外れと判定したものがあれば、これまでどおり戻る
  - `press` の正解は、選ぶ手順の画面でそのボタンに `flow_factor` を掛け、一覧の目標は決めない
- わざと外れを答える: 正解に沿って最短で進むだけでは、バッドエンドや外れへの返事を確かめられない。正解が分かっている質問でも、ランの目的の `wrong_answer_prob` の確率で、正解の前に外れを答える
  - 外れは、外れと分かっている組み合わせ（`flow_wrong`）とまだ答えたことのない組み合わせのうち、まだ答えたことのないもの（前のランまでを含めて）を先に選ぶ（ランを重ねるほど、外れの返事やバッドエンドを広く確かめられる）
  - 外れと分かっている組み合わせも答えてよいので、選ぶ手順の候補がどれも外れと分かっていても「すべて試しても先に進めなかった」とは書かず、選んだ回数の少ないものを選ぶ。その先の手順でも、試し終えた枝として前の手順へ戻らずに答える（行き止まりの枝だけは戻る）
  - 1つの質問で、1回の流れにつき外れは `wrong_answers_per_question` 回まで。そのあと正解を答える
  - わざと外れを答えるかは、その質問で流れを初めて始めたときに決め、外れへの返事のあと同じ質問に戻っても決め直さない（タイトルに戻ったら決め直す）
  - わざと外れを答えたことは「ハーネスの記録」に書く。外れの返事が出なかった（外れのはずなのに先へ進んだ）ら、その質問と答えを「ハーネスの記録」に書く（プロファイルの正解が古いか、ゲームの判定の不具合）。書くのはプロファイルに正解を書いた質問だけ。経験で正解と覚えた答えしかない質問では、ほかの答えも正解かもしれないので書かず、正解として覚える（どちらを選んでも進む選択肢で、覚えていない方を外れのはずとして書いた）
- 正解が分からない質問: 選べる候補（台帳で `押せない`・`伏せ字` でないもの）の文字がすべて分かってから（台帳を埋めてから）、質問の前の本文（流れを始めたときの直近 `ai_context_lines` 行）と、流れの途中で読んだ本文と一緒に、候補をすべてローカルのモデル（`[judge]` の Ollama）に渡し、候補ごとに理由と 0〜10 の点数を付けさせる。点数の高い順に試す（同点はランダム）。外れた組み合わせは試行錯誤で除き、次の候補へ進む
  - 問い合わせは裏のスレッドで行い、答えが出るまでは、見た目で押せそうなもの・近いものから順に試す（操作を止めない）。同じ質問・同じ手順・同じ候補の組では聞き直さない（候補が増えたら聞き直す）
  - AI の答えは試す順番にだけ使う。外れたら次の候補へ進むので、AI が間違えても進める。正解・不正解や不具合の判定には使わない（§1）
  - 文字の分からない候補（アイコンだけ）は、文字の分かる候補のあとに試す。文字の分かる候補が2つ未満なら聞かない
  - 目的ごとに `ai_choice` で切り替える（`buttons` / `gacha` は false。そもそも流れを使わない）。点数は `events.jsonl` に `advice` として残し、「ハーネスの記録」に聞いた回数と例を書く
  - 実機の確認（qwen2.5vl:7b）: 4つの候補で聞くと、答えは5〜6秒で出た。場所を問う質問で、場所の候補の2つに 8 点を付け、ほかは 0 点だった。絞り込みには使えるが、1つに決めるほどではない
- 決めた順番の先頭（まだ試していないもの）を、その手順の一覧の目標にする（「一覧の台帳と目標」）。選択肢なら、その選択肢を選ぶ

ゲームの流れは、「画面を見て回る」プレイ（「プレイの目的」）と、`use_flow` が false の目的（`buttons` / `gacha`。「ランの目的」）では使わない。

流れを始めた・手順を進めたことは `events.jsonl` に `flow` として残す。ランの終わりに、流れごとに、始めた回数・最後まで進めた回数・いちばん先まで進んだ手順・途切れたところ・同じ質問でもう一度始めた回数と試した組み合わせの数を「ハーネスの記録」に書く。

### 経験の蓄積
進め方は、ハーネスがランを重ねて覚える（AI は使わず、回数を数えるだけ）。質問の正解はプロファイルにも書けるが（§9「答えの選び方」）、書いていない質問の正解もハーネスが覚える。1回目のランは総当たりで遅いが、2回目からは分かっている道を速く進める。記録は、ゲームの開発者がプレイ体験を見直す材料としても読めるようにする。

#### 記録するもの
| 記録 | ハーネスの使い道 | 開発者に分かること |
|---|---|---|
| 状態（`state_key`）× 操作ごとの、押した回数・進行につながった回数・巻き戻した回数（下の「進行と巻き戻し」）（実装済み） | 進行につながった操作を優先し、巻き戻した操作を後回しにする | 押せそうに見えて反応しないボタンが多い画面 |
| 選択肢ごとの回り道（選んだあと別の `scene` を通り、ロードせずに同じ選択肢へ戻ってきた。バッドエンドの終わりのボタンで選択肢の前に戻るゲームなど）（実装済み） | 回り道だった選択肢は、進行の数を取り消して巻き戻しに数え、次から後回しにする（バッドエンドの本文もまだ見ていない本文なので、そのままでは進行に数えて優先してしまう）。同じ `scene` の中で戻ってきたもの（巻き戻しの操作）と、ロードで戻ったものは数えない。まだ選んでいない選択肢を先に選ぶのは、押した回数の重み（novelty）でしている | バッドエンドに入る選択肢（「ハーネスの記録」に書く） |
| 質問で選ぶ画面（ボタンのある menu）で、進行につながるまでの試行回数と、選んだボタンの内訳 | 正解だったボタンを優先する | 謎解きの難しさ、間違えやすい選択肢 |
| ゲームの流れで外れと分かった組み合わせ（質問の本文の行ごとの、選んだものの並び。§9「試行錯誤」）（実装済み） | 次のランで同じ質問に答えるとき、外れた組み合わせを避ける。わざと外れを答えるときは、まだ答えたことのない外れを先に選ぶ | 間違えやすい質問 |
| ゲームの流れで正解と分かった組み合わせ（答えたあと、同じ質問に戻らずに別の質問に着いた。選んだものの label と画面の文字） | 次のランで、正解が分かっている質問として扱う（§9「答えの選び方」） | 質問ごとの正解（プロファイルの `answers` と食い違えば、どちらかが古い） |
| ゲームの言語を切り替えたボタンと、切り替わった言語、その画面を開いたボタンの並び（§9「プロファイルの言語」）（実装済み） | ゲームの言語がプロファイルの言語と違うあいだ、そのボタンを押しにいって戻す | — |
| 設定の値だけが変わったボタンと、変わった設定・押したあとの値、その画面を開いたボタンの並び（入り口ごと。§9「設定を変えに行く」）（実装済み） | 設定を変えに行くときに、そのボタンと開き方を押しにいく | — |
| 画面（menu）に入ってから抜けるまでの操作の数と時間 | — | 抜け方が見つけにくい画面（ボタンが多いなど） |
| ボタンの役割（推定とその根拠、押した結果で確定したもの。§9「役割の推定と判定」） | 区分（`expect_exit` など）を決める | 意図しない終了・タイトル戻りが起きるボタン、用途が見た目から分かりにくいボタン（推定が外れた・つかなかったもの） |
| 一度も反応しなかったボタン | S-05 の対象から外す | 押せそうに見えて何も起きないボタン |
| scene ごとの、ランの開始からの到達時間と操作の数 | — | 長い章、止まりやすい箇所 |
| 本文送りに反応しなかった行と、待たされた時間 | — | 送れない演出、テンポの悪い箇所 |

- ゲームは UI 名・ボタン名・`line_id` で識別する。UI を変えたあとも古いビルドの記録と区別できるよう、記録には、どのビルド（`boot` の `version` / `build_guid`）で得たものかを付ける
- Decider の重み: まだ試していない操作を先に試す（今の試行回数の重み）。試したあとは、経験から決めた倍率を掛ける（下の「進行と巻き戻し」）。fuzz モードでは、いつもの道に偏らないよう掛けない（ロードの不具合を探す操作も残す）

#### 進行と巻き戻し
- 進行: 押してから `progress_window_sec` 以内に、このランでまだ見ていない本文の行（`line_id`）・`scene`・選択肢（id は表示のたびに変わるので本文で識別する）に届いた。ロードで戻った先や、ロードのあとに読み直す行は、もう見たものなので数えない（「新しい `line` が来た」だけで数えると、ロードも進行に数えてしまう）
- 巻き戻し: ロードが始まった（`load` の `phase: start`）、またはタイトル画面に戻った
- どちらも、起きる前 `progress_window_sec` のうちに押した最後の操作と、いま開いている寄り道の画面（§9「一覧の台帳と目標」）を開いた操作に数える。右クリックメニューの「ロード」→ スロット、のように2回押して起きたことも、両方に数える。1つの操作には、進行・巻き戻しをそれぞれ1回だけ数える
- 重みに掛ける倍率: `(1 + (progress_bonus - 1) × 進行の割合) × (1 - (1 - rewind_factor) × 巻き戻しの割合)`。割合は、押した回数に対する数。いつも進む操作は `progress_bonus` 倍、いつも巻き戻す操作は `rewind_factor` 倍になる
- `report.md` の「ハーネスの記録」には、本文送り（`reading` の `advance`）以外で初めて進行につながった操作を載せる（「状態 `modal:GalleryUI` で `click GalleryUI/Slot (Clone)#12` を押すと先に進んだので、次から優先する」）
- 選択肢の行き先は、選んだあとに最初に来た `scene`（タイトルや終了も含む）で記録する

#### ランの目的
デバッグで見たいものはランごとに違う（進行不能、ボタンの不具合、連打で落ちる操作、最短で進めたときの不具合…）。`yomawari run --purpose <名前>` でランの目的を選び、操作のモード・`[fuzz]` の設定・レポートで先に見せるルールをまとめて変える（`yomawari/purpose.py`）。指定がなければ `[run] purpose`（既定 `play`）。`--mode` を指定すれば、目的の mode より優先する。

| 目的 | mode | `[fuzz]` の上書き | レポートで先に見せるルール（focus） |
|---|---|---|---|
| `play`（通常のプレイ。既定） | random | 「本編を進める」だけ（`intent_explore` 0）。進め方の経験を使う。質問はプロファイルの正解で答え（`answer_source` "profile"）、ときどきわざと外れを答える（`wrong_answer_prob` 0.3） | なし |
| `stuck`（進行不能を探す） | random | プレイの目的を半々（`intent_progress` 1、`intent_explore` 1）にして、本編を進めつつ寄り道と行き来もする。進行不能を見逃さないよう、進めなくなったら抜け出す操作を試さずに記録して再起動する（`recover_ops` 0）。セーブ済みのスロットも押し、ロードとの行き来を試す（`saved_slot_factor` 1）。質問はプロファイルの正解を使わず、AI の順位で試して答えを探す（`answer_source` "learn"） | S-02, S-03, S-01, H-01 |
| `buttons`（ボタンの不具合） | random | 通常のプレイ（`play` と同じ）で進めながら、初めて来た画面・scene で、ときどき区間に切り替える。区間（`burst`: 60 秒、確率 0.3、ランの半分まで）は「画面を見て回る」にして、経験とゲームの流れ、AI で選ぶことを使わず（`learn` / `use_flow` / `ai_choice` false）、暗いボタンも押し（`dim_factor` 0.3）、ボタンを押す重みを上げる（`weights.click` 10）。区間ではセーブ済みのスロットも押す（`saved_slot_factor` 1） | S-05, V-07, S-01 |
| `gacha`（ガチャプレイ） | random | 通常のプレイで進めながら、初めて来た画面・scene で、ときどき区間に切り替える。区間（`burst`: 60 秒、確率 0.3、ランの半分まで）は fuzz モードにして、イレギュラーな操作と、反応を待たずに次を押す操作を多めにする（`irregular_prob` 0.3、`trigger_prob` 0.6。§9「エッジケース」のどのタイミングでも、巻き戻し・メニューの開け閉めも含めて差し込む）。経験とゲームの流れ、AI で選ぶことを使わない。セーブ済みのスロットも押す（`saved_slot_factor` 1） | C-01〜04, H-01, L-01 |
| `rta`（最短で進める） | random | 「本編を進める」だけ。進行につながった操作を強く優先し（`progress_bonus` 20）、巻き戻しを避け（`rewind_factor` 0.02）、寄り道をほとんどしない（`progress_detour_factor` 0.05）。質問はプロファイルの正解で答え、わざと外れを答えない（`wrong_answer_prob` 0）。エッジケースは差し込まない（`edge_prob` 0） | S-02, S-03 |
| `aging`（放置） | aging | なし（操作しない） | H-01, L-01, C-01, R-01, R-03 |

- `yomawari.toml` の `[purpose.<名前>]` で、組み込みの目的を上書きしたり、新しい目的を足したりできる（`description` / `mode` / `focus` / `fuzz` / `burst`）。`fuzz` は `[fuzz]` に重ねる（`weights` は項目ごと）
- 区間（`burst`）: 人がガチャプレイやボタンの網羅をするときは、まず普通に遊んで先へ進め、「ここで試そう」と思った地点でその場を集中して触る。ハーネスも、通常のプレイの途中で初めて来た画面（ボタンのある `menu`）・scene に来たら、確率 `prob` で、その場で `sec` 秒だけ区間の設定（`mode`、`intent`、`fuzz` の上書き。目的の `fuzz` に重ねる）に切り替え、時間が来たら通常のプレイに戻す。同じ地点では1回だけ。区間に使った時間がランの `share` を超えるときは、先へ進めるのを優先して始めない（ランの始めは区間に使える時間がまだないので、最初の区間は少し進めてから）
  - 区間の間に `intent` を書けば、プレイの目的をそれにする（`explore`: 画面を見て回る）。区間の間にタイトルに戻っても、プレイの目的を選び直さない
  - 区間の間に見つけた指摘は、詳細に「（区間 fuzz の間: 画面 `ShopUI`）」と付け、`evidence.burst` に地点を残す。区間を始めた・終えたことは `events.jsonl` に `burst` として残し、「ハーネスの記録」に、どの地点で何秒・何回操作したかを書く
  - 書ける項目: `sec`（長さ）/ `prob`（初めての地点で始める確率）/ `share`（ランのうち区間に使ってよい割合）/ `mode`（`fuzz` / `random`）/ `intent`（`progress` / `explore`）/ `fuzz`
  - 区間を始める前に、いまのところでセーブする。区間ではセーブ済みのスロットも押し、イレギュラーな操作のダブルクリックの 2 回目が、1 回目で開いたセーブの画面の古いスロットに当たることもある。古いセーブをロードすると話が何章も前に戻り、ランの終わりまで取り戻せなかった。人も雑に触る前にはセーブしておく
    - ゲームのオートセーブ（`save` の `type` が `Auto`）は、区間の前のセーブに数えない。オートセーブのスロットはゲームが自動でセーブするたびに書き換わるので、区間の間に古いセーブをロードすると、話の戻ったところのセーブになる（区間の始まりとオートセーブが重なり、区間の間のロードで 1 章前に戻ったあと、書き換わったオートセーブへ戻り、元のところへ届くまで 2 時間かかった）
    - 始めると決めたら、`burst_save_first_sec`（180 秒）のあいだ、終了ボタンを試す前と同じようにセーブしようとする（下の「終了を試す前にセーブする」の `save_first_factor`）。セーブできたら区間を始める。セーブできなければ、その区間は始めず、「ハーネスの記録」に書く。セーブしようとするあいだは、終了ボタンを試さない
    - セーブの画面に空きのスロットが見えなければ、ページを送って空きを探す（区間のたびにセーブするので、1 ページ目が埋まる）
    - 区間の間に、セーブの画面からロードしたら（ゲームが自分でしたロードは数えない）、区間が終わったあと、区間の前のセーブへ戻る。続きから遊ぶとき（下の「続きから遊ぶ」）と同じく、スロットの文字の日時でセーブを探し、`resume_sec`（180 秒）のあいだ、ロードするまで続ける。ゲームの中から戻るので、本文が出ても続ける
    - 戻るときは、区間の前のセーブより新しいスロット（`resume_stamp_slack_sec` を足した時刻より新しいもの）と、日時の読めないスロットを選ばない。区間の間とあとにゲームが自動でしたセーブは、話の戻ったところのセーブで、いちばん新しいので、続きから遊ぶときのままだとそれを選ぶため
    - ゲームの中のセーブの画面はセーブの向きで開いていることがある。その向きでスロットを押すと、戻るセーブをいまのところで上書きしてしまう。そこで、ロードのボタン（`save_hints.resume`。右クリックメニューやセーブの画面の「Load」）を押すまで、スロットは押さない。セーブするボタンを押したら、また押さない。ロードのボタンが見えていなければ、セーブの画面を開いたときの最初の一歩（右クリックなど）を先に押す
    - 戻る途中で起動し直したら、続きから遊ぶときも、区間の前のセーブを同じように探す
- レポートの「サマリ」に目的とその説明、重点的に見るルールを載せる。深刻度ごとに、focus のルールの指摘を focus の順で先に並べ、見出しに「（重点）」を付ける
- 「本編を進める」の重みが 0 の目的（`[purpose.<名前>.fuzz]` で `intent_progress` を 0 にしたもの）は、ランの最初のプレイから「画面を見て回る」にする
- `learn` が false の目的では、random モードでも進め方の経験を重みに掛けない（経験の記録は続ける）

#### プレイの目的
人のテストプレイは、「今回は本編を先へ進める」「今回はメニューを一通り触る」のように目的を持って遊ぶ。ハーネスも random モードでは、起動したときとタイトルに戻ったとき（1回の「プレイ」の始まり）に、目的を1つ選ぶ。夜間のランは起動が1回だけのことが多いので、ランの最初のプレイは「本編を進める」にする。ただし、ランの目的で `intent_progress` が 0 のときは重みどおりに選ぶ。fuzz モードでは選ばない。

| 目的 | 選ぶ重み | 操作の選び方 |
|---|---|---|
| `progress`（本編を進める） | `intent_progress`（3） | 寄り道を始める操作（本文を読んでいるときの右クリック・ホイール上、本文中に出ている操作のボタン）の重みに `progress_detour_factor`（0.2）を掛ける。寄り道の話（思い出など）に入る操作にも、同じ係数を掛ける。押したあと、ゲームが自分でロードするセーブ（`internal_saves`。寄り道から本編に戻るためのもの）を作り始めた操作を、押したときの状態と組にして、そのランのあいだ覚える。話を読み終えると、ゲームはその話を選んだ一覧に戻すので、掛けないと一覧から次の話を選び続け、本編に戻らなかった（読んだことのある思い出を 6 つ続けて読み、22 分本編に戻らなかった）。状態と組にするのは、Enter のように本文送りにもなる操作を、ほかの画面で後回しにしないため。セーブの画面の上の操作は覚えない。話から戻って、ハーネスが開いた一覧をゲームが開き直したら、その一覧が出ているあいだは、画面を抜ける操作（Esc・右クリック）の重みに `progress_leave_factor`（5）を掛ける。人も読み終えて一覧に戻されたら、一覧を閉じて本編に戻る。掛けないと、一覧の中の画面を開いては閉じ、ときどき読んだことのある思い出を読み直して、19 分本編に戻らなかった。ゲームの流れのあいだと、読みに行くもの（「輪を抜けるのに読むもの」）があるあいだは掛けない。進め方の経験（上の「進行と巻き戻し」）を使う |
| `explore`（画面を見て回る） | `intent_explore`（1） | 寄り道を始める操作の重みに `explore_detour_factor`（3）を掛ける。進め方の経験は使わない（寄り道やロードも試す） |

- モーダル（右クリックメニューなど）の中の操作は、目的で変えない
- プレイが終わったら（タイトルに戻った・起動が終わった）、目的と、そのあいだに新しく届いた本文・`scene`・選択肢の数を「ハーネスの記録」に書く。`events.jsonl` には選んだときに `intent` を残す
- 輪に入ったら、「本編を進める」を「画面を見て回る」にする。新しい本文・`scene`・選択肢に届かないまま、同じ本文の行に `loop_repeat`（5）回着いたら、輪に入ったとみなす。条件を満たすまで自動でバッドエンドに戻すゲームでは、バッドエンドの終わりのボタンで条件の手前に戻り、読み進めるとまた同じバッドエンドに入る。選択肢も質問もないので、選択肢の回り道や質問の時間切れでは抜けられない。寄り道を減らす「本編を進める」のままだと、条件を満たしに行く操作（回想を読むなど）をほとんど選ばない（同じバッドエンドを 300 回あまり、112 分くり返した）。ゲーム固有の名前は使わず、新しいところに届いたかと同じ行に着いた回数だけで決める。質問は外れのたびに同じ行に戻るので、流れ（§9「ゲームの流れ」）のあいだは数えず、流れが始まったら数え直す（答えられない質問は `flow_question_max_sec` で離れる）。新しいところに届いたら「本編を進める」に戻す。切り替えたことは「ハーネスの記録」に書く
- 輪を抜けるのに読むものが決まっているゲーム（決まった思い出を読み切るまで、同じバッドエンドに入り直す）では、読むものをプロファイルの、ハーネスが開いた画面で始まる流れ（`start` の `by = "harness"`。思い出を読むなど）の `answers` に書ける。人がバッドエンドの手がかりを見て、読むものを読みに行くのと同じ。「画面を見て回る」にしただけでは、読みに行く操作をほとんど選ばない（同じバッドエンドを 98 分くり返し、そのあいだに読んだ思い出は 7 つだけで、読む必要のある思い出を最後まで読まなかった）
  - 直近の本文の行（`ai_context_lines`）が `at` に当たり、まだ最後まで読んでいない `pick` が残っているあいだ、その流れの始まりの画面が出ていなければ、ハーネスが前にその画面を開いた操作の並び（経験の `"screens"` に覚える。いちばん外側の画面を右クリック・キーで開いたなら、その操作も）の重みに `read_answer_factor`（20）を掛ける。右クリック・キーは、本文を読んでいる画面からいちばん外側の画面を開いた操作なので、ほかの modal な画面（確認のダイアログなど）が手前に出ているあいだは掛けない（効かない右クリックを押し続けないように）
  - 右クリック・キーで開いた画面は、押したあとの応答の判定で覚えるほか、押した直後（`toggle_key_sec`）に新しく開いた画面にも、その操作を開き方として覚える。ほかの変化で応答ありとした時点では、画面がまだ出ていないことがある（一覧を開く道順から最初の右クリックが抜け、輪のあいだ一覧を開きに行けず、同じバッドエンドを 15 分くり返した）。ただし、ゲームがコマンドを実行したのと同じフレームで開いた画面は、スクリプトが開いたものなので、直前のキーで開いたとは覚えない（Esc で右クリックのメニューを閉じた直後にスクリプトが質問の一覧を開き、キーで開いた画面とみなして、ゲームが開いた画面と分けずに応答を確かめ、S-01 にした）。覚えた道順の後ろの部分だけの並び（最初の右クリックが抜けたもの）では、覚えた道順を置き換えない
  - 「画面を見て回る」のあいだも、読むものが残っていれば流れに沿う。流れでは、まだ読んでいない `pick` に当たるものを選ぶ。わざと外れは選ばない（読むものに外れはない）
  - 流れの最後の手順（本文を最後まで読む）の条件から外れて流れを最後まで進めたら、選んだものに当たる `pick` を読んだものとし、このランでは選び直さない。読んだことは「ハーネスの記録」に書く
  - 読み終えたあと、ゲームが読む前のセーブをロードして始まりの画面を開き直したら（思い出から一覧へ戻すなど）、ハーネスが開いた画面として引き継ぐ。読むものがまだ残っていれば、続けて読みに行く。読むものが残っていなければ、その画面を閉じるまで、ハーネスが開いた画面で始まる流れ（「思い出を読む」）は始めない（始めると、思い出から戻るたびに「思い出を読む」が始まり、読んだことのある思い出を続けて読んで、20〜30 分新しいところへ進まなかった）。読むものが残っていないときも、ゲームが開いた画面としては扱わない（質問が出ていないのに質問の流れを始め、答えるボタンのない画面で流れが途切れたあと、一覧から読んだことのある思い出を続けて読み、21 分新しいところへ進まなかった）。セーブしたときにハーネスが開いていた画面（`opened_by`）を slot ごとに覚え、そのセーブのロードが始まってから次の本文が出るまでに開いた同じ画面に当てる。引き継がないと、ゲームが開いた画面として質問の流れ（`by = "game"`）が始まり、読むものの代わりに関係のない思い出を読む（輪を抜けるまで 34 分かかり、そのうち 20 分は関係のない思い出を読んでいた）
  - 読むものが残っているかは、直近の本文の行で決める。そのため、セーブをロードして本文がセーブしたときに戻ったら、直近の本文もセーブしたときに戻す。セーブを始めたときの直近の本文を slot ごとに覚えておく（新しいほうから `saved_lines_slots`（50）個）。戻さないと、長い思い出を読んでバッドエンドへ戻ったときに、直近の本文が思い出の本文で埋まり、質問の行が見えなくなる（読むものは残っていないとして開き直した一覧で読みに行かず、読んだことのある思い出を読み直して 21 分進めなかった）

#### 続きから遊ぶ
人はゲームを閉じて開き直したら、タイトルで「続きから」を選び、ロード画面でいちばん新しいセーブを選んで続きを遊ぶ。本編を進めているあいだは、古いセーブをロードして前の場面に戻ることはしない。ハーネスも同じようにする（`fuzz/resume.py`）。

- ボタンの文字（画面から読んだもの）と名前で見る。キーワードは `rules.yaml` の `save_hints` に置き、yomawari 全体で共通に持つ。セーブ済みのスロット（`stamp`。文字に日時がある。正規表現）、続きから遊ぶボタン（`resume`）、ページを送るボタン（`next_page`）、1 ページ目に戻るボタン（`first_page`）、セーブするボタン（`save`。下の「終了を試す前にセーブする」）。`resume` / `next_page` の照らし合わせ方は `role_hints` と同じ。`first_page` の文字はボタンの文字の全体と同じときだけ当てはめる（「01」が空のスロットの「No.01 Empty」に当たらないように）
- ラン中にゲームを起動し直したら（2回目以降の起動）、`resume_sec`（180 秒）のあいだ、次の重みを変える
  - 「続きから」のボタンと、見えているセーブ済みのスロットのうちいちばん新しいものに `resume_factor`（20）を掛ける
  - 「はじめから」（役割 `new_game`）に `resume_new_game_factor`（0。そのあいだは押さない）を掛ける
  - 見えているセーブ済みのスロットがなく、同じ種類のボタンの並びがどれも空（`inactive_hints`）か、文字を読めたのに日時がないなら、ページを送るボタンに `resume_factor` を掛ける（空を表す語を OCR が読み違えても、ページを送れるように）
- スロットの新しさは文字の日時で比べる
  - 日付が OCR で崩れて読めないスロットが1つでもあれば、どれも時刻だけで、今から何秒前か（24 時間で一周する）で比べる。日付の読めたものが読めなかったものよりいつも新しくなったり、時刻の大小で比べて日付をまたいだランで前日のセーブを選んだりしないため
  - 日付としてありえない読み（月が 13 以上など。「2026-14-06」）は、日付が読めなかったものとする
  - 日付まで読めて、今より `resume_stamp_slack_sec`（60 秒）以上あとの日時は崩れた読みとして比べない。セーブは今より新しくならない。時刻の区切りを読み違えると、日付のあとの数字を時刻と取り、今より何時間もあとのセーブとして選ぶことがある
- 起動し直したら、Decider の「同じ画面で直前と同じ操作を続けて選ばない」の記録を消す（前の起動で選んだ操作は直前ではない。消さないと、前の起動で押した「続きから」が候補から外れる）
- 人は自分がどこにセーブしたかを覚えている。このランでセーブしていれば（流れの外。ゲームが流れの中で自分でするセーブは除く）その時刻を覚えておき、見えているいちばん新しいセーブがそれより `resume_stamp_slack_sec`（60 秒）以上前なら、自分のセーブはほかのページにあるとして、そのスロットは先に押さず、ページを送るボタンに `resume_factor` を掛ける。`resume_page_limit`（10）回送っても見つからなければ、探すあいだに見たいちばん新しいセーブ（下の「自分のセーブが見つからないとき」）を選ぶ。日付が読めないスロットは、最後にセーブした時刻から何秒前か（24 時間で一周する）で比べ、少しあと（`resume_stamp_slack_sec` のうち）の時刻は古いとしない
- 起動したままタイトルに戻ったとき（イレギュラー操作でタイトルへ戻るボタンを押したなど）も、起動し直したときと同じく続きから遊ぶ。人もうっかりタイトルに戻ったら「続きから」で自分のセーブをロードする
  - 続きから遊ばないと、セーブ済みのスロットは押さない（`saved_slot_factor`）ので、残る道が「はじめから」だけになる。終盤でタイトルに戻ったあと「はじめから」を選び、ランの終わりまでの 2 時間 45 分、読んだ本文を読み直した
  - エンディング（`[finish] at`）に届いたあとは、続きから遊ばない。はじめから遊び直す（「エンディングのあとの遊び直し」）
  - このランでまだセーブしていなければ、続きから遊ばない。そのときにあるセーブは前のランや人が遊んだもので、ランの最初の起動と同じ扱いにする
- ロードが始まるか、本文が始まる（ロードせずに始めた）か、`resume_sec` たったら終え、どうなったかを「ハーネスの記録」に書く。セーブが1つもなければ、ページを送っても見つからず、時間がたてば「はじめから」の重みが元に戻る
- 自分のセーブが見つからないとき: 続きから遊ぶあいだに見たセーブのうち、いちばん新しいもの（スロットのボタンと文字。日時の比べ方は上と同じ）を覚えておく。`resume_page_limit` 回ページを送っても自分のセーブが見つからないか、`resume_sec` たっても見つからないときは、自分のセーブを探すのをやめ、覚えたセーブをロードしに行く。時間切れのあとはセーブ済みのスロットを押さない（`saved_slot_factor`）ので、そのまま終えると残る道が「はじめから」だけになり、何章も前から遊び直すため
  - 覚えたセーブが見えていればそれを押す。見えていなければページを送り、もう `resume_page_limit` 回送っても見えなければ、見えているいちばん新しいセーブでよいとする
- 探していたセーブ（区間のあとに戻るときは区間の前のセーブ、探すのをやめたあとは覚えたセーブ）が見えていれば、そのスロットとロードのボタンだけを押す。人は自分のセーブを見つけたら、ほかのページへ行かずにそれを押す。ほかのボタンを残すと、ページ番号のボタンでほかのページへ飛んで探し直す（区間の前のセーブが見えているページで、ページ番号のボタンを 4 回押してほかのページへ飛んだ。探すページの数を使い切り、4 時間前のセーブをロードして、読み直しに 3 時間かかった）
  - `resume_sec` たって決めたときは、もう `resume_sec` のあいだ続ける。それでもロードできなければ終える
  - 決めたら「ハーネスの記録」に書く
- ランの最初の起動では使わない（そのときにあるセーブは前のランや人が遊んだもので、このランの続きではない）
  - ただし `--continue`（`run.continue`）なら、前のラン（同じビルドのいちばん新しいラン）が終わったときのセーブ（`runs/<id>/backup/after_run*/save`。ラン中のセーブは、ランの終わりにここへ移され、本物のセーブが戻される）を、テスト用初期セーブの代わりにセーブの場所に置き、最初の起動でも同じようにしてその続きから遊ぶ。前のランが終わりまで届かなかったとき、序盤を毎晩読み直さずにその先を見るため
  - 既定ははじめから（序盤の不具合も毎回見るため）。前のランのセーブが見つからなければ、はじめから遊ぶ（そのときにあるのは人のセーブで、前のランの続きではない）
- 続きから遊ぶあいだは、いちばん新しいセーブ以外のスロットを候補から外す。一覧の探索（`list_factor`）の重みが付いていても押さない。ページを送るボタンがなければ探せないので、見えているいちばん新しいセーブを選ぶ
- 続きから遊ぶためにロードしたあと、本文が1行も出ないまま S-02 / S-03 で再起動するなら、そのセーブ（スロットのボタンと、そのときの文字）を覚えておく。このランで続きから遊ぶときは、そのセーブを選ばない
  - 進めない状態でセーブしたスロットがいちばん新しいと、起動し直すたびにそれをロードして同じところで止まり、再起動の上限まで同じことをくり返すため
  - 選ばないセーブは、ページを送るかを決めるときは空のスロットと同じに扱う。同じスロットの文字が変われば（セーブし直された）、また選ぶ
  - そのセーブがこのランで最後にセーブしたものなら、覚えておいた最後のセーブの時刻を消す（見えているほかのセーブを古いとして、ページを送って探し続けないように）
  - 選ばないことにしたら「ハーネスの記録」に書く
- ページを送って探すと決めたら（見えているスロットがどれも空、または見えているセーブが自分の最後のセーブより古い）、一覧の探索（`by` が `list`・`blind` の操作）を候補から外す。起動し直した直後は一覧の台帳が空で、空のスロットが一覧の目標になり、ページ送りより先に選ばれてしまうため。ページを送らないとき（スクロールで並ぶ一覧など）は、一覧の探索を残す
- ページを送って探すあいだは、ページを送るボタンだけを押す。人は自分のセーブを探すとき、ページを順にめくる。ほかのボタンも候補に残すと、ページ番号のボタンで飛んだり画面を出たりして、見ていないページが残る。押しても送れなかったときも 1 回と数える（最後のページで送れないボタンを、時間切れまで押し続けないため）
  - 最後のページでは、ページを送るボタンが消える。そのときは 1 ページ目に戻るボタン（`first_page`）を押し、また順にめくる。同じ名前が並ぶボタン（スロット）は、文字が「1」と読めても 1 ページ目に戻るボタンとしない。1 ページ目に戻る押下もページを送った 1 回と数える。ほかのページ番号のボタンへ飛ぶと、そこより前のページを見ないまま回数の上限に届く（セーブの画面が 6 ページ目で開き、11 ページ目のあと 3 ページ目へ飛んでめくり、区間の前のセーブのある 2 ページ目を見ないまま、17 分前のセーブをロードした）
- 続きから遊ぶあいだは、設定を変えに行かない（上の「設定を変えに行く」）。ロードする前に設定の画面へ寄り道しないため
- セーブ済みと読めたスロットと同じ名前（`#N` を除く）のボタンは、文字を読む前もセーブ済みと同じように扱い、セーブ済みか読むまで押さない。Enter はフォーカスのあるボタンを押すので、これらのスロットが見えている画面では使わない
- 続きから遊ぶとき以外は、セーブ済みのスロットの重みに `saved_slot_factor`（0）を掛ける。0 なら押さない。通常のプレイでは最後まで遊ぶことを目指し、自分のセーブのロードは目的があるときだけにする（セーブ画面では、セーブ済みのスロットへの上書きもせず、空きのスロットにセーブする）。ロードとの行き来で進めなくなる経路を探す目的（`stuck`）と、画面のボタンを網羅的に押す区間（`buttons` / `gacha` の区間）では 1 にする
- 日時と読めなくても、数字が `save_hints.stamp_digits`（`rules.yaml`。6）個以上あるスロットは、セーブ済みかもしれないとして、文字を読む前のスロットと同じに扱う（続きから遊ぶときも、どれより新しいか分からないので押さない）。数字だけの日時の行は、上下を取り違えて読むことがある（0・1・8 は逆さまでも同じ形で、6 と 9 は入れ替わる。「2026-12-06 18:49:22」を「28:67:81 90-21-9802」と読んだ）。日時と読めないので空のスロットとみなして押し、何章も前のセーブを何度もロードして、新しいところへ届かない区間が 1 時間を超えた。空のスロットの文字（空を表す語の読み違いを含む）には、スロットの番号くらいしか数字がない

#### 終了を試す前にセーブする
人はゲームを閉じる前にセーブする。ハーネスも、終了ボタン（`expect_exit`）を試す前にセーブし、起動し直したら続きから遊べるようにする。

- 終了ボタンを押す間隔がたっても、`save_before_exit_sec`（300 秒）のうちにセーブしていなければ、終了ボタンはまだ候補に入れない。`save_first_sec`（180 秒）のあいだ、セーブするボタン（`rules.yaml` の `save_hints.save`。右クリックメニューの「Save」、セーブ画面のセーブのタブなど。セーブ済みのスロットは除く）と、それがある画面の空きのスロット（文字で空と分かるもの）の重みに `save_first_factor`（20）を掛ける。セーブ済みのスロットへの上書きはしない（`saved_slot_factor`）
  - セーブするボタンが見えていなければ、前にそのボタンを見た画面の開き方（その画面を開いた右クリック・キー・ボタンの並び。設定の画面の開き方と同じたどり方）の操作に `save_first_factor` を掛ける。開き方は、セーブしようとしていないときも、セーブするボタンを見るたびに覚える（ランのあいだ）。開き方の最初の一歩の右クリック・キーは、ほかの modal な画面（設定の画面など）が手前に出ているあいだは掛けない（効かない右クリックを押し続けないように）
  - そのあいだは、一覧の台帳を埋める・一覧の目標へ向かう操作をしない（ほかに操作がなければする）。人もセーブしようとしているときは、一覧を眺めない
- セーブが始まったら（`save` の `phase: start`）、終了ボタンを試せるようにし、「ハーネスの記録」に書く。ゲームが流れの中で自分でするセーブと、続きから遊ぶあいだのセーブは数えない
- ゲームが自分でロードするセーブ（寄り道から本編に戻るためのものなど）も数えない。セーブの画面のスロットに残らないので、起動し直したときに探せないため。ロードが始まったとき、直前の操作も `progress_window_sec` のうちの操作も、セーブ済みのスロットが並んだ画面の上や続きから遊ぶボタン（`save_hints.resume`）でなければ、そのセーブの名前を集計ファイルの `internal_saves` に覚え、「ハーネスの記録」に書く（スロットを押してからロードが始まるまで暗転などで数秒かかることがあるので、直前の操作も見る）。ランをまたいで覚える
  - セーブ済みのスロットが並んだ画面には、文字を読む前でも、セーブ済みと読めたことのあるスロットの並び（`#N` を除いた名前が同じもの）がある画面を含める。開いたばかりのセーブの画面で Enter を連打してロードし、スロットをまだ読んでいなかったので、ゲームが自分でロードしたセーブとして覚えた。区間のあとに戻らず、63 分新しいところへ進めなかった
  - セーブの画面からセーブ・ロードしたスロットは、セーブの画面に残るセーブである。`internal_saves` に覚えていたら取り消し、「ハーネスの記録」に書く。このランのあいだは、画面の外からロードが始まっても覚えない（間違えて覚えたセーブはランをまたいで残り、そのスロットへのセーブも終了を試す前のセーブに数えなくなる）
- 流れの途中（質問に答えているあいだ）は、セーブしようとし始めない（流れが終わるのを待つ）。セーブしようとし始めたあとに流れが始まったら、流れの途中の時間は `save_first_sec` に数えない（流れの操作が先に選ばれ、セーブの操作は選ばれないため）。流れの途中は、セーブするボタンやセーブの画面を開く操作（右クリックなど）の重みも上げない（流れの画面の上では右クリックが反応しないことがあり、時間も数えないので、反応しない操作を押し続けるため）
- `save_first_sec`（流れの外の時間）のうちにセーブできなければ、セーブしないまま終了を試し、「ハーネスの記録」に書く。そのときも流れの途中では終了を試さず、流れが終わってから試す（次にセーブしたら、今までどおり）

#### 保存場所と見せ方
- 集計ファイル（機械向け）: `runs/_experience/<ゲーム>.json`。ボタンの役割は `roles`、進行と巻き戻しは `progress`、ゲームの流れで外れと分かった組み合わせは `flow_wrong`、正解と分かった組み合わせは `flow_right`、ゲームが自分でロードするセーブの名前は `internal_saves`（§9「終了を試す前にセーブする」）に入れる。`<ゲーム>` はプロファイルがあればそのファイルの親ディレクトリ名（ゲームのリポジトリ名）、なければビルドの名前（`[builds.<名前>]`。ラン開始時に読むので、`boot` を待たずに決まるもの）。ランをまたいで足し合わせる。ハーネスはラン開始時に読み、ラン終了時に書く
- 覚えたことを消す: ハーネスの仕様が大きく変わったときや、ボタンの並びが変わるビルドで覚えたことが合わなくなったら、人がランの合間に消す（ランのたびに消すと、ランをまたいで覚える意味がなくなる）
  - `yomawari experience forget`: 節（`--roles` / `--progress` / `--flow-wrong` / `--flow-right`）を選んで消す。何も選ばなければファイルごと消す。消すものと件数を見せて確かめる（端末でなければ `--yes` が要る）
  - `yomawari run --forget`: ランを始める前に、そのゲームで覚えたことをすべて消す（定時実行でも使えるように確かめない）。消したことを「ハーネスの記録」に書く
  - どちらも、消す前に `<ゲーム>.json.bak-<日時>` に写す（戻すときは、写しの名前を `<ゲーム>.json` に戻す）。`<ゲーム>` は `--build`（既定は `default_build`）からラン開始時と同じ方法で決めるか、`--game` で直接指定する
- 体験レポート（人向け、Markdown）: `yomawari experience report` で、集計ファイルから画面ごと・scene ごと・選択肢ごとにまとめて出す。既定の出力先は `runs/_experience/<ゲーム>_report.md`
- 毎回の `report.md` には、そのランで新しく分かったこと（初めて進行につながった選択画面の操作、初めて到達した scene など）だけを載せる
- 区切りのよいところ（マイルストーンなど）で、体験レポートだけをゲームのリポジトリにコミットして開発者と共有する（例: `<ゲームのリポジトリ>/docs/yomawari/experience.md`）。集計ファイルはランのたびに変わるので、コミットしない
- 体験レポートの冒頭に、次の注意を必ず書く: 「これは自動の総当たりの記録で、プレイヤーの行動データではない。ハーネスは見た目を見ずに、試していない操作から押している。『抜け方が見つけにくい』は『ボタンが多くて総当たりに時間がかかる』という意味で、見た目で分かるかどうかは測っていない。人が見直す場所の手がかりとして使う」

#### 設定
`[fuzz]` の `progress_window_sec` / `progress_bonus` / `rewind_factor`、`resume_sec` / `resume_factor` / `resume_new_game_factor` / `saved_slot_factor`（§6）。

### 猶予期間
操作の種類ごとに、直後の画面系・進行系ルールの判定を止める時間を `rules.yaml` で設定する（例: リサイズ2秒）。

---

## 10. 検出ルール

`rules.yaml` で定義し、検出エンジンがそれを読んで評価する。閾値・除外・猶予期間はコードに書かない。ルールは今後追加・変更する前提。

### 深刻度
| 深刻度 | 意味 |
|---|---|
| Critical | プレイ継続不能、またはデータ消失 |
| Major | 継続可能だが明らかな不具合 |
| Minor | 軽微 |
| Info | 判定材料、ハーネス自身の不調 |

### 初期ルール
| ID | 条件 | 深刻度 |
|---|---|---|
| C-01 | ハーネスが終了させていないのにプロセス消滅、または終了コード≠0。ハーネスがボタンを押してから `role_window_sec` 以内に終了コード 0 で終わったものは除く（そのボタンを `exit` と推定または確定し、「ハーネスの記録」に書く。§9「役割の推定と判定」） | Critical |
| C-02 | クラッシュダンプ出現 | Critical |
| C-03 | 起動から30秒以内に `boot` なし | Critical |
| C-04 | 終了操作から10秒経ってもプロセスが残る（観測で `exit` と確定したボタン、または `[guard.buttons]` の `expect_exit` のときだけ。推定だけのボタンでは、推定を取り消す） | Major |
| H-01 | プロセス生存中にハートビートが10秒途絶（CPU使用率を付記） | Critical |
| S-01 | 応答確認のイベントが5秒以内に来ない（ハートビートは生存。待っている間にスクリプトのコマンドが進んでいれば出さない。反応がなければ別の操作で2回まで確かめる。確かめに使うのは、同じ状態で2回以上反応して、別の画面に切り替えたか本文を進めた操作だけ（`probe_min_hits`。1回だけの反応は、たまたま画面が変わったのと重なっただけのことがある。ページ・タブ・スクロールのように同じ画面の中身だけを変える操作は、すでにその状態だと押しても何も起きない）。ほかに確かめる操作がなければ、同じ操作をもう一度押す（画面が開く演出のあいだは入力を受けないゲームがあるため）。3件の誤検知から） | Critical |
| S-02 | 本文表示中に10回クリックしても `line`/`choices`/`scene` が来ない（反応のないクリックは S-01 の `timeout_sec` ずつ待つので約50秒）。進めなくなった原因の操作が「直前の操作」から押し出されるので、本文送りを続ける前の操作も載せる。ゲームが本文送りの入力を止めているあいだ（`input` の `muted` に `Continue` がある。入力を止めた演出など）のクリックは数えない。人もそのあいだにクリックするので、ハーネスは押すのをやめない。かわりに、入力が止められたまま、スクリプトのコマンド・本文も `muted_idle_sec`（120 秒）来なければ検出する（入力の戻し忘れ）。ただし、モーダルな画面（メニューなど）が開いているあいだに本文送りを押して、進まないことを確かめたあとは、ボタンのあるモーダルが開いているあいだ数えない（メニューを開いているあいだに本文送りを止めるのは仕様。ロードから設定の画面へ移るように、モーダルからモーダルへ移るあいだも数えない）。ボタンのないモーダル（暗転の幕・UI を隠すパネルなど）しか開いていなければ、人が閉じる手立てがないので数え、ボタンのあるモーダルがなくなったときから `muted_idle_sec` スクリプトが進まなければ検出する（UI を隠すパネルが閉じないまま 15 分進まなかったのに、確かめたあとだったので検出しなかったことがある）。どのモーダルの上で確かめたかでも、いちばん上のモーダルでも決めない。ボタンのあるモーダルの上に、ボタンのないパネルが一瞬出ることがあり、確かめたあとにボタンのあるモーダルが開くこともあるため。ボタンがあるかは、ゲームの `menu` の `buttons` で見る（開いてから一度でもボタンを持ったモーダルを、`menu_close` まで「ボタンのあるモーダル」とする）。ハーネスは、モーダルが開いて入力が止められたまま `mute_check_sec`（60 秒）たつと、1 回だけ本文送りを押して確かめる（`advance_point` にボタンがあれば、ボタンのない場所を押す。ボタンのない場所がなければ押さない）。入力が戻ってまた止められたら、ハーネスが操作の合間に見ていなくても、`input` の知らせで気づいて確かめ直す（入力が戻ると、確かめたことは取り消されるため）。すべて閉じたら、そこから数え直す。操作の結果でモーダルがなくなっても、`modal_gap_sec`（1 秒）のうちにモーダルな画面が開いたら、すべて閉じたとはみなさない（画面から画面へ移るとき、前の画面がモーダルでなくなってから次の画面が開くまで、一瞬モーダルがなくなる）。ハーネスが入力を送れなかった（ゲームのウィンドウが画面に出ていない・前面にできない。V-03 で見る）あいだは、確かめられないので数えず、最後に送れなかったときから数え直す | Critical |
| S-03 | `transition` 開始から10秒で終了が来ない | Critical |
| S-04 | 同じ行IDの並びが繰り返されるだけ（K回以上）。タイトルに戻って最初から読み直すのと区別する方法を決めてから実装する | Major |
| S-05 | 同じ状態で前に反応したボタンが、押しても反応しない回が3回続く（トグル・ドロップダウンなど押しても並びが変わらない種類は除く）。一度も反応したことのないボタン（ロック中のスロットなど、押しても何も起きないのが仕様のもの）は対象にせず、レポートの「一度も反応しなかったボタン」に一覧で載せる。ゲームの進み具合が入れ替わったら（起動し直した・タイトルに戻った・流れの外でセーブをロードした。ハーネスが `progress_reset` を出す）、前に反応したことを数え直す（はじめから遊び直して、前に開けた思い出がまたロックされたのに、押しても反応しないとした） | Major |
| S-06 | ハーネスの通常の操作が、続けてどれも反応しない状態が 120 秒以上・10 回以上続いた（ハートビートは生存）。反応した操作、本文・`scene`・選択肢・コマンドで数え直す。イレギュラー操作と、反応しないのが仕様の押下は数えない。ゲームが入力を受けなくなった証拠として、反応しなかった操作のうち、このランで前に反応したことのあるボタンのクリックが 3 回以上あるときだけ出す（右クリックが何も起こさない画面で右クリックを続けた、ロック中のスロットを押し続けた、はゲームの不具合ではない）。S-05 はボタン 1 つずつを見て再起動しないので、画面のボタンがどれも反応しなくなっても押し続けていた（2 つのボタンを 5 時間 20 分、12101 回押した）。過去のラン（2026-11-08〜11-21）に当てて、この 1 件だけが出ることを確かめた | Critical |
| S-07 | 質問に答えたあと、同じ質問に戻らず、前に読んだ別の `scene` の質問に着いた（ハーネスはロードも巻き戻しもしていない。していれば答えの当たり外れを数えないので判定しない）。流れ（§9「ゲームの流れ」）が、答えのあと別の質問に着いたときに、着いた質問の `scene` を答えた質問の `scene` より先に読んでいたら `went_back` を出し、その答えを正解と覚えない。同じ `scene` の前の質問に戻るのは、いくつかの質問をまとめて答え直させる作りがあるので数えない。質問の場所は、ふつうは最後の本文の行にする。`scene` が変わって本文より先に質問が出たときは、その `scene` で実行したコマンドの行（なければ `scene`）にする（バッドエンドから質問の手前へ戻ると本文より先に選択肢が出て、バッドエンドの行を質問の場所とし、次の質問を前の場面の質問に戻されたとした）（外れの選択肢からバッドエンドに入り、「シナリオに戻る」で別のバッドエンドを経て前の章の質問まで戻され、読み直しに 1 時間半かかったのを、「ハーネスの記録」に原因の候補を並べるだけで、どこへ戻されたかを書かなかった） | Major |
| Y-01 | ゲームは生きている（ハートビートが来ている）のに、ハーネスが 600 秒なにも操作していない（操作・操作の結果・押せなかった操作のどれも出ていない）。ハーネスの操作のループが止まった印。入力を送れなかった（画面のロックなど。`input_blocked`）あとは、次の操作まで見ない（その時間は「ハーネスの記録」に残る。画面のロックで 1 時間 37 分操作できなかった）。操作がないとどの検出も出ず、レポートではゲームの進めなかった区間に見えるため（画面の文字の読み取りが戻らず、操作が 3 時間止まった）。このランで一度も操作していなければ見ない（`aging`）。画面の写しと状態と、ハーネスがどこで待っていたか（スタック。`stacks: true`）を残してから再起動する。レポートの「誰が直す」は「ハーネス」 | Info |
| L-01 | `log_error` イベント（Error / Exception / Assert）。L-03 で判定するものは除く | Major（直後にS系ならCriticalに統合） |
| L-02 | TextMeshPro の、フォント（とフォールバック）にない文字の警告。フォントと文字の組ごとに1件。L-06 では数えない（フェーズ2で先に入れた） | Minor |
| L-03 | リソース（シナリオ・画像・音声・プレハブなど）の読み込みに失敗したというログ（エラーか警告）。文面のパターンは `rules.yaml`。読み込めなかったものごとに1件。L-01・L-06 では数えない（フェーズ2で先に入れた） | Major |
| L-04 | 同じ種類の警告（L-06 と同じく、名前と数値を伏せた文面）が1分間に100回以上。種類ごとに起動につき1件（フェーズ2で先に入れた） | Minor |
| L-05 | `[YOMAWARI]` の seq 欠落（起動ごとに 0 から数える。起動ごとに1件にまとめる）（フェーズ2で先に入れた） | Info |
| L-06 | `log_warning` イベント（Warning）。場所は文面（`spot_patterns`）から読み、読めなければ直前の `line` / `command` の行にする。レポートの「やること」では、名前と数値を伏せた種類ごとに 1 項目にする。L-02・L-03 で判定するものは除く | Minor |
| V-01 | 画面（`frame`）が黒・単色（`uniform` が `uniform_share`（0.98）以上）で、文字も何も描かれていない（`ink` が `ink_share`（0.0002）未満）まま `min_sec`（3 秒）以上続いた。黒い背景に本文やサブタイトルだけを出す画面は、小さな絵では文字がほとんど消えて単色に見えるが、文字が描かれているので数えない。背景の読み込みに失敗して本文だけが出た画面も、絵では `@back` の黒い背景と見分けられないので数えない。`ink` がない（撮り直せなかった）回も数えない。`transition` のあいだ、押せるボタンのない modal の画面（`menu` の `modal` が true で `buttons` が空）が開いているあいだ、セーブのロードのあいだ、ゲームが秒数を決めて待つあいだ（`command` の `wait` の秒数のあいだ）、起動してからゲームが最初の本文か画面（`line`・`menu`・`choices`）を出すまで（スプラッシュなど）は数えない。秒数を決めた待ちは、ゲームが意図して画面を見せている時間で、章の終わりに暗転して数秒待つ演出を数えたため。描く処理が止まっていれば、待ち終わったあとも単色が続くので、そこから数える。ウィンドウが前面にない・画面に出ていない・画面のロック中・画面が消えているあいだも数えない（`proc_stats` のマシンの状態で見る。ほかのアプリや消えた画面を撮っているため）。意図して黒く止める演出は、プロファイルの `[rules.V-01] ignore_lines` に本文の行か `scene`（ワイルドカード可）を書く。単色でも、色が単色の始まりから `color_step`（24。RGB の各成分の差の最大）より変わったら、そこから数え直す。暗転の演出のあとに、幕間へ移る白い幕がかかり始めた灰色の 1 枚を、ゲームが幕を開いたと知らせる前（40ms 前）に撮り、暗転と合わせて 3 秒続いたとしたため。レポートに書く色は、単色が始まったときの色にする。ボタンのない modal の画面は、ゲームが独自に作った幕（暗転）とみなす。パッケージが `transition` と分かるのはエンジンの遷移・ロード画面だけで、独自の幕で暗転して次のスクリプトを読み込む数秒を数えたため。幕が閉じたままになる不具合は、進めなかった区間で見る。同じ本文の行では起動ごとに1件（フェーズ2の途中で先に入れた） | Major |
| V-02 | 新しい `line` が来たのに画面差分がほぼゼロ | Major |
| V-03 | ハーネスが前面にしようとした（`input_blocked`・`op_error`）のに、ゲームのウィンドウが画面に出ていない（最小化など）か、前面に戻らないまま `min_sec` 続く。画面のロック中・スリープ中は数えない。前面にいたアプリが分かれば、その名前を証拠と文に入れる（OS の認証ダイアログなどと切り分ける）。起動ごとに1件（フェーズ2で先に入れた）。検出したらゲームを起動し直す。ハーネスは操作できないまま待つだけになり、7 時間止まったことがある（押したままの Ctrl で次の → キーが Ctrl+→ になり、デスクトップが切り替わった）。起動し直したウィンドウは、いまのデスクトップに出る。ゲームを止めるときは、ハーネスが押したままのキーも離す | Major |
| V-04 | `resolution` イベントの大きさと、OS から見たウィンドウの大きさが合わないまま `min_sec` 続く。ウィンドウの外枠（ポイント）に、そのディスプレイの倍率（Retina なら 2）を掛けて比べる。高さは、外枠からタイトルバーの分（`title_max_pt` まで）を引く。見るのは `modes` のモード（既定はウィンドウモード）と `larger_modes` のモード（フルスクリーン）。フルスクリーンは、ゲームが小さく描いて引き伸ばすのは正常なので、ウィンドウ（外枠 × 倍率）より大きく描いているときだけ出す。はみ出した部分が切れて見えず、ハーネスが押す位置もずれる（ノッチのある Mac のフルスクリーンで、ウィンドウがノッチの帯の下に置かれ、モニター全体の高さで描いたゲームの下の端が切れたことがある）。解像度ごとに起動につき1件（フェーズ2で先に入れた） | Major |
| V-05 | ログの選択肢・ボタン矩形の中心が、描画領域の外に3秒以上とどまる。出入りのアニメーションの途中、スクロールする画面（`scroll` のある menu）、マスクで隠れたボタン（`hidden`）、`scroll` を出さない古いパッケージの menu は除く（フェーズ2で先に入れた） | Major |
| V-06 | 同じ本文の行で、覚えた絵（基準）と違う絵が、その行にいるあいだ `consecutive`（2）回続いた。本文の行が出て `looks_settle_sec`（1.5 秒）たち、`frame` の `diff` が `looks_settle_diff`（0.01）以下になったら（モーダルな画面・選択肢・遷移・ロードのあいだと、ウィンドウが前面にないときは除く）、灰色の小さな絵（`looks_width` x `looks_height`、48x27）にして `runs/_experience/<ゲーム>.looks/` に新しい順に `looks_keep`（5）枚まで覚える（`sensors/looks.py`）。覚えた絵が `looks_min_samples`（3）枚以上あれば、その画素ごとの中央値を基準にして比べ、`look_compare` を出す（1 回その行にいるあいだに `looks_compares_per_visit`（3）回まで）。次のどれかを違いとみなす。絵全体が `shift_px`（2）以上ずれていて、ずらすと差が `shift_gain`（0.6）倍以下に縮む（立ち絵・背景がずれた）。ずらさずに重ねた差が `diff_mad`（0.12）以上（違う絵が出た）。今回だけ端が一様（カメラが切れて、端に何もない帯がある）。基準を中央値にし、続いたときだけ出すのは、カメラの揺れ・パーティクルで毎回少し違う絵になるものを出さないため。絵や演出を変えたビルドでも出るので、異常かどうかは人が決める。基準と今回の絵を並べた画像（`looks/`）と、今回の画面の写しを残し、レポートに貼る。変えてよい行はプロファイルの `[rules.V-06] ignore_lines` に書く。まとめて覚え直すときは `yomawari experience forget --looks`。同じ本文の行では起動ごとに1件（フェーズ2の途中で先に入れた。Ollama の 2 つ目の意見はまだ） | Info（候補） |
| V-07 | 同じ種類に見えるボタンの並びで、押せないときの一般的な見せ方（半透明・灰色）か伏せ字で押せないように見えるボタンを押したら、別の画面が出た（ボタンのある `menu` かモーダルが開いた・閉じた、`scene` が変わった。§9「画像による推定」）。ほかより暗いだけでは出さない。押せないことを知らせる演出（震える、ボタンのない通知）と、押してセーブが始まったもの（空きのセーブスロットは暗く写る）は除く。半透明・灰色はそのランで測った回の `disabled_look_min_share`（0.8）以上でそう見えたものだけ（`disabled_look_min_seen`（3）回以上測ったもの。伏せ字は文字で分かるのでそのまま）。後ろの絵や絵柄で、たまたまそう見えることがある（誤検知の 8 件は、どれも半分未満の回でしかそう見えていなかった。そのうち右クリックメニューのボタンは、押せないのが仕様ではなかった）。判断できるように、押す前に見た目を測ったときの画面を残す（`rules.yaml` の `snapshot: before_press`）。ボタンごとに1回 | Major |
| V-08 | 文字の速さ（`reveal_speed`）の設定が本文に効いていない。本文の1文字あたりの表示時間を、言語（`locale`）と値の組ごとに集め（ハーネスが途中で操作した行・短い行は除く）、同じ言語の中で、大きい値（速い）の中央値が、小さい値より 20% 以上短くなっていない。値ごとに 30 行たまったら比べる（10 行では、短い行ばかりだと比がばらつき、効いている設定を効いていないと出した）。小さい値がもともと速い（1文字 2 ms 未満。スキップ中の行が多いなど）ときは判定しない。言語の違う行どうしは比べない（英語の行は日本語の行より1文字あたりが短く、遅い値の英語の行と速い値の日本語の行を比べて、効いている設定を効いていないと出した）（フェーズ2で先に入れた。§9「設定を変えに行く」） | Major |
| V-09 | 言語（`locale`）を切り替えたのに、そのあとの本文の最初の5行のうち4行以上が、その言語の文字（`rules.yaml` の `scripts`）で出ていない。見込みを書いていない言語は判定しない（フェーズ2で先に入れた。§9「設定を変えに行く」） | Major |
| V-10 | ゲームが何も知らせず（音・ログ・生存の知らせを除く）、ハーネスも操作していない（`quiet_sec`（2 秒）のあいだ）のに、画面の一部（`frame` の区画。横 8・縦 6 に分けたもの）が `block_diff`（0.25）以上変わり、そのあと `settle_frames`（2）回、落ち着いたまま（`diff` が `settle_diff`（0.01）以下）だった。描いたものが勝手に消えた・入れ替わった印。ずっと動いている演出（パーティクル・アニメーション）は、そのあと落ち着かないので数えない。ゲームが `wait` コマンドで秒数を決めて待つあいだも、待ち終わるまで何か起きているとみなして数えない（待つあいだに、通知を順に入れ替えて見せる画面があった）。暗転・遷移・ロードのあいだ、起動してからゲームが最初の本文か画面を出すまで、ウィンドウが前面にないとき・画面のロック中・画面が消えているときは数えない。変わってよい行はプロファイルの `[rules.V-10] ignore_lines` に書く。今回の画面の写しを残す。同じ本文の行では起動ごとに1件（フェーズ2の途中で先に入れた） | Info（候補） |
| A-01 | BGM が 2 つ以上、`min_sec`（5 秒）以上重なって鳴り続ける（前の BGM を止めずに次の BGM を鳴らした）。止めて次へ移るフェードは、止めた時点で外れるので数えない。重なった組ごとに起動につき1件（フェーズ2で先に入れた） | Major |
| A-02 | タイトルに戻った（起動して最初にボタンを持って出た menu が、閉じたあとまた出た）あとも、戻る前に鳴り始めたボイスが `min_sec`（5 秒）以上鳴り続ける。BGM の重なりは A-01 で見る。起動につき1件（フェーズ2で先に入れた） | Minor |
| A-03 | `master_volume`・`bgm_volume` を変えたのに、出力の大きさ（`heartbeat` の `audio_db`）の変わり方が、見込み（20·log10(後 / 前) dB。0 は `min_volume` として数える）の `effect_ratio`（0.3）未満。見込みが `min_change_db`（6 dB）以上のときだけ、変える前の `window_sec`（5 秒）と、変えて `settle_sec`（1.5 秒）たってからの `window_sec` の中央値で比べる。そのあいだに BGM・ボイス・ほかの設定が変わったとき、音が `silent_db`（-60 dB）未満のとき、heartbeat が `min_samples`（3）回に足りないとき、BGM が鳴っていないときの `bgm_volume`（効果音だけが鳴っていて、BGM の音量では出力が変わらない）は判定しない。前後どちらかの `window_sec` で音の大きさの幅（最大 − 最小）が見込みの `max_spread_ratio`（0.5）倍を超えたときも判定しない。効果音などで揺れていると、変わった量を測れないからだ（約 -3 dB 下がったのを、±3 dB の揺れの中で -0.9 dB と測って出した）。見込みに対する割合にしたのは、消音（見込み -40 dB）のように大きく変わるときは、揺れていても判定できるようにするため。効果音・ボイスの音量は、ほかの音と分けられないので見ない。設定ごとに起動につき1件（フェーズ2で先に入れた。§9「設定を変えに行く」） | Major |
| F-01 | `save`（`phase: end`）が来たのに、セーブの場所（ゲームが `boot` で教えた `data_path` か `builds.<name>.save_dir`。§7）の下に、そのセーブを始めたあとに更新されたファイルが1つもない。ファイルの名前の付け方はゲームごとに違うので、どのファイルかは問わない。ハーネスがセーブの終わりから `check_after_sec` 待って見て `save_file` イベントを出し、それで判定する（フェーズ2で先に入れた） | Critical |
| F-02 | セーブ中強制終了→再起動後のロードで例外、またはスロット消失 | Critical |
| F-03 | 設定を変えたあと、正常に終わって（ハーネスが止めた場合も含む）起動し直したら、最初の `settings` が前の起動の終わりの値と違う。比べるのは、前の起動で最後に設定の画面（押して設定の値だけが変わったボタンのある menu）を閉じたときの値。ゲームが自分で終わったときに開いたままだったなら、最後の値でもよい（設定を保存するのは画面を閉じたときというゲームが多い）。前の起動が落ちた・`on_detect: restart` の問題で終わったときと、ハーネスが止めたときに設定の画面が開いたままだったときは比べない（保存する前に止めている）。まだ設定の画面と分かっていなくても、開いてから設定の値が変わったモーダルな画面が開いていれば、設定の画面とみなす（言語を押した直後に画面が変わってハーネスが起動し直し、押した結果を見ていなかったので設定の画面と分からず、最後の値と比べて検出した）。起動の引数で決まる値（`-screen-width` / `-screen-height` → `resolution`、`-screen-fullscreen` / `-window-mode` / `-popupwindow` → `screen_mode`、`-screen-quality` → `quality`。`[builds.<名前>] args`）は、ゲームが保存した値ではないので、その起動では比べない（フェーズ2で先に入れた。§9「設定を変えに行く」） | Major |
| F-04 | 書き込み不可フォルダでセーブ→クラッシュ（`error_shown` で継続できれば合格） | Critical |
| R-01 | メモリ（RSS・Total Used Memory）の下限（5 分ごとの最小）が、60 分以上下がらずに 200MB 以上増え続けた（解放されないまま増え続ける）。パッケージが種類ごとのメモリと数を出していれば、増え続けた区間の最初と最後の 5 分の下限を比べ、何がどれだけ増えたかを書く（増えたメモリの多い順。1MB 未満・数が変わらないものは書かない）。C# のヒープ（`gc_mem`）も種類のひとつとして並べる。製品版のビルドで読める種類は C# のヒープと音声だけなので、そのときは C# のヒープの増え方だけを書き、ほかの内訳は分からないと書く（音声が 0 のまま変わらないのを見て「どれもほとんど変わらなかった」と書き、何も増えていないように読めた）。C# のヒープが増えていれば、参照が残ったままの C# のオブジェクトから調べ始められる。増えていなければ、ほかのところから調べ始める。何が解放されていないかを調べる手がかりにするため | Major |
| R-02 | 遷移中・起動や scene の直後以外で、FPS が 20 未満の状態が 10 秒以上続いた | Major |
| R-03 | スレッド数が増え続ける（10 分間で 20 以上増え、途中でほとんど減らない） | Major |
| R-04 | ゲームの CPU 使用率が、そのランの中央値より大きく（+50 ポイント以上かつ 2 倍以上）上がったまま 3 秒以上続いた | Major |
| R-05 | FPS が、そのランのふだんの値（中央値）より 20% 以上落ちたまま 5 秒以上続いた（そのときの GPU・CPU を内容に書く）。ふだんの値は 300 秒分のサンプルがたまってから決める。同じ落ち込みで R-02 にも当たるときは R-05 の 1 件にする | Major |
| R-06 | 欠番（メモリが急に増えて戻らない。短いあいだのメモリの増減は見ないことにしたので消した） | - |
| R-07 | 100ms 以上かかったフレームが、同じ本文の行か、同じ演出のコマンドの直後に 2 回以上出た。1 回の重いフレームは 1 件にする。重いフレームのあと 3 秒の FPS の中央値が、ふだんより 20% 以上落ちていれば Major、そうでなければ Minor（1 フレームだけ詰まり、FPS はほとんど変わらない） | Minor / Major |
| R-08 | 同じ演出のコマンドと対象（`@spawn Rain` など）の実行後数秒の値が、実行前より悪い（FPS が 30% 以上落ちる、CPU 使用率が大きく上がる、GPU 使用率が大きく上がり FPS も落ちる）ことが 2 回以上あった。前後のどちらかに、遷移中・ロード中・起動や scene の直後のサンプルがあれば、切り替えの負荷と見分けられないので数えない。同じときに実行したコマンドが同じ悪化に当たったら 1 件にまとめる | Major |
| R-09 | ランの終わりに、scene ごとの中央値が、ラン全体より悪い（FPS が 25% 以上低い、CPU 使用率が大きく高い、GPU 使用率が大きく高く FPS も低い） | Major |
| R-10 | ランの終わりに、scene ごとの値と、演出のコマンドごとの実行前後の差が、同じビルド名・同じマシン・同じ画面（大きさと画面モード）の前回までのランより悪くなった（GPU は FPS も落ちたときだけ。メモリは見ない） | Major |
| R-11 | GPU をほとんど使わずに（15% 以下）、ゲームの CPU 使用率が 1 コア分（100%）以上の状態が 10 秒以上続いた（描画以外の処理が重い） | Major |
| R-12 | 起動ごとに、起動し始め（計り始めて 5 分たってからの 5 分間）より終わり（最後の 15 分）のほうが、FPS の中央値が 10% 以上低く、Total Used Memory の下限も 200MB 以上多い（終わりまでに解放されていない）。メモリが増えただけでは出さない。30 分より短い起動は見ない。ランの終わりに判定する | Minor |

### パフォーマンス（R-01〜R-12）
メモリや CPU・GPU の使用率が大きく上がるところ、FPS が有意に悪くなるところを見つける。閾値はルールの `params` と、`rules.yaml` の `perf`（共通の設定）に置く。R-07 の Minor と R-12 を除き、どれも Major（実機で回しながら、閾値と深刻度を調整する）。

- GPU は、FPS が落ちていなければ使っても構わない。GPU の上がり方は FPS も落ちたときだけ問題にする（R-08〜R-10）
- FPS そのものがふだんより有意に落ちたら、GPU・CPU の使い方によらず問題にし、そのときの GPU・CPU を原因の手がかりとして書く（R-05）
- GPU をほとんど使わずに CPU ばかり使っているのは、描画以外の処理が重いので問題にする（R-11）
- メモリは、短いあいだの増減（読み込みで増えて、あとで解放される）は見ない。問題にするのは次の2つだけ
  - 下限（一定時間ごとの最小）が下がらずに増え続けるとき（R-01）。読み込みのたびの増加は、しばらくすると解放されて下限が戻ることがあるので、見る長さは 60 分にする
  - 起動しているあいだに FPS が落ち、メモリも解放されないまま増えていたとき（R-12）
- R-12 は、長く起動しているあいだに重くなっていく（実害がある）かを、起動ごとに起動し始めと終わりを比べて見る
  - メモリの増え幅だけでは出さず、FPS も落ちているときだけ出す。メモリはキャッシュや読み込み済みの素材で増えるのがふつうで、M3 Mac のようにメモリに余裕があれば、200MB 増えても遊ぶ人に見える影響はない
  - メモリの終わりの値は、終わりの 15 分の、5 分ごとの下限のうちいちばん低いもの（途中で増えても、終わりまでに解放されて下がっていれば増えたとしない）
  - 起動し始めは、起動の直後（タイトル画面で、本編を読み込む前なので低い）でなく、計り始めて 5 分たってからの値にする
  - メモリは Total で見る。RSS は macOS のメモリ圧縮などで大きく上下し、増え方の目安にならないため
  - FPS が落ちただけの区間は R-02・R-05 で見るので、R-12 は Minor の手がかりにする
  - レポートの「パフォーマンス」に、起動ごとの FPS とメモリの始めと終わりの値（RSS も参考に）を表で出す（R-12 に当たらなくても出す）

- 計るもの
  - ゲームから（`heartbeat`、1秒ごと）: FPS、その1秒でいちばん長かったフレーム、Total Used Memory、Gfx Used Memory（GPU 側のメモリ）
  - ハーネスから（`proc_stats`、`process_poll_sec` ごと）: ゲームのプロセスの CPU 使用率（1 コアを 100%）・GPU 使用率・RSS・スレッド数と、マシンの状態。macOS の GPU 使用率は、IOKit の `AGXDeviceUserClient`（`ioreg` で見えるもの）にあるプロセスごとの `accumulatedGPUTime`（GPU を使った累計時間）の差を経過時間で割る（sudo は要らない）。GPU の値とメモリの逼迫度（`kern.memorystatus_vm_pressure_level`）は、`ioreg`・`sysctl` を子プロセスで起こさず、IOKit と `sysctlbyname` を直接呼んで読む。数秒ごとに測るので、子プロセスで起こすと 9 時間のランで数万回の fork になり、GPU を使うハーネスを fork した子プロセスが OS の中で止まったことがある（下の `perf_stats_timeout_sec` の経緯）。Windows では、Windows 対応のときに決める。V-03・V-04 のために、ゲームのウィンドウが画面に出ているか・前面か（前面でなければ、前面にいるアプリの名前とバンドル ID）、ウィンドウの外枠（ポイント）と、そのディスプレイの倍率も記録する。GPU 使用率とマシンの状態の測定は外のコマンドを使うので、生存の確認とは分けて待ち、`perf_stats_timeout_sec` 待っても戻らなければその回は諦め、戻るまで次を測らない（`perf_stuck` を 1 回出し、「ハーネスの記録」に書く）。測定のために起こした子プロセスが起動の途中で OS の中で止まり、生存の確認まで止まって、ハーネスが Quit で閉じたゲームの終了に気づかず、起動し直さないまま止まったことがある
  - 1秒ごとのサンプルに、そのときの場所（scene・本文の行・遷移中か・直前に実行した演出のコマンド）を付ける
- ふだんの値と比べない時間: 起動（`boot`）から `warmup_sec`（読み込み・シェーダーのコンパイル）。遷移中・ロード中と、scene が変わった・遷移やロードが終わったあと `settle_sec`（R-02・R-04・R-05・R-07・R-09 で）。演出のコマンドの前後を比べる R-08 は、場面転換の重さを見るため遷移中も比べる
- ゲーム以外が原因と思われる時間は、判定から外す（ふだんの値の中央値にも入れない）。外した時間は問題として出さず、計測の当てにならなかった時間が分かるよう、理由ごとの合計時間だけを「ハーネスの記録」に書く
  - ほかのプロセスの負荷: マシン全体の CPU か GPU のうち、ゲーム以外の分が閾値を超えている
  - ハーネスが AI（Ollama）に問い合わせている（GPU を取り合う）
  - 熱で性能が落ちている（`NSProcessInfo.thermalState` が serious 以上）
  - メモリが逼迫している（`kern.memorystatus_vm_pressure_level` が warning 以上）か、スワップが増えている
  - 画面が消えている、画面がロックされている、ゲームが前面にない・ウィンドウが隠れている（macOS が描画を間引くため）
  - スリープの前後（計測の間隔が空いた）
  - ゲームの CPU・GPU はプロセス単位で測るので、ほかのプロセスの負荷では外さない（それ以外の理由では外す）
  - OS 上の操作（リサイズ・フルスクリーン切替など。フェーズ3）を入れたら、その直後も外す
- 比べる相手は3つ
  - そのランのふだんの値（中央値）と比べて、急に上がった・落ちたところ（R-02・R-04・R-05・R-07）
  - 演出のコマンド（場面転換・キャラクター・演出パーツ）の実行前後（R-07・R-08）。1 回だけなら偶然のことがあるので、同じコマンドと対象で 2 回以上出たときだけ出す。1 回の悪化（重いフレーム・CPU の上昇など）に当てはまる行・コマンドが複数あっても 1 件にし、ほかは本文に並べる。同じ場所（同じ行のコマンド）をまた通って同じ悪化が出ても、別の件にしない
  - 場所ごとに、同じランのほかの場所（R-09）と、前回までのラン（R-10）。ランごとに scene ごとの値（FPS の中央値と下位 1%、CPU・GPU の中央値と最大、メモリの最大。メモリはレポートの表に載せるだけで比べない）と、演出のコマンドごとの前後の差の平均を `runs/<ラン>/perf.json` に残し、同じビルド名・同じマシン（機種名）・同じ画面の直近 `history_runs` 回と比べる。マシンが違うと性能が違うので比べない。画面（ゲームの `resolution` の大きさと画面モード）が違うと描く画素の数が違うので、これも比べない。ランの画面は、いちばん長く使った画面（サンプルの数がいちばん多い画面）として `perf.json` の `screen` に残す。残していなかったころのランは、`events.jsonl` の `resolution` から求める（内蔵の画面いっぱいのフルスクリーンで回し、1280x720 のウィンドウで回した前回までと比べて出した）。コマンドは、今回と前回のどちらも `min_cmd_runs` 回以上実行したものだけ比べ、今回の変化そのものも悪い（FPS が `ratio` 以上落ちる、CPU・GPU が `cpu_add`・`gpu_add` ポイント以上上がる）ときだけ出す
- レポートの「パフォーマンス」の節には、次を載せる
  - scene ごとの表（前回までの FPS の中央値も並べる）
  - 起動ごとのメモリと FPS の表（起動し始めと終わりの FPS の中央値と、メモリの下限とその差。R-12 と同じ取り方で、RSS も参考に並べる。短い起動は「-」）
  - 演出のコマンドごとの実行前後の差（差の大きい順に、全部）

### 運用ルール
- 統合: 同時間帯のISSUEは原因側にまとめる（L-01直後のS-01は1件のCriticalとし、スタックを添付）
- 重複排除キー: ルールID＋行ID（または例外の型＋スタック先頭）。発生回数を表示
- ハーネス自身の不調（キャプチャ失敗、ログ読み漏れ）はレポート末尾の「実行環境」欄に分ける
- 再起動の前に抜け出す: S-02・S-03・S-06（ゲームは動いているが進まない）では、すぐには再起動しない。再起動すると本編の最初からやり直しになり、それまでの進み具合を失うため。押せるボタン（ガードに従う）と Esc・右クリック・本文送りを、試行回数で回しながら `recover_ops` 回まで試し（同じ名前のボタンは、一覧の項目のように数が多くても 1 つに数える。項目の数だけ重みを持たせると、試す回数のほとんどが項目になり、Esc を一度も押さずに再起動した）、本文・`scene`・選択肢が来たら再起動しない。検出（ISSUE）はどちらでも残し、抜け出せた操作か、試しても抜け出せずに再起動したことを「ハーネスの記録」に書く。異常終了（C-01）・起動しない（C-03）・ハング（H-01）は、操作では戻らないのですぐ再起動する
- 再起動の前に状況を残す: 再起動する検出（`on_detect: restart`）では、検出した時点（抜け出す操作を試す前）に、画面の写し（PNG）と、ハーネスが知っているゲームの状態・直前のイベントを `runs/<id>/snapshots/<時刻>_<ルール>_<起動>.png` / `.json` に書く（`snapshot.py`）。状態は scene・本文・開いている画面とボタン（位置・文字・種類）・選択肢・フォーカス（`selected`）・止められている入力・遷移・セーブ中かどうかなど。直前のイベントはハートビートなど毎秒来るものを除いた最後の 80 件。再起動すると画面は消えるので、検証が終わってから原因を調べられるようにする（画面のボタンがどれも反応しなくなった原因を、ログからは調べられなかった）。検出の証拠（`snapshot`）とレポートの項目から辿れる。レポートの項目にはほかに、抜け出す操作を試した結果（試した操作と、抜け出せたか・再起動したか。`recovered` / `recover_failed`）を書く。止まり始めた時刻が分かる検出（S-06 の `since_wall`）では、止まり始めた時刻と、その前後の経過を出す（検出は止まってから 2 分後なので、検出の前後は同じ操作が続くだけになる）。画面はゲームを操作しているとき（ファジング）だけ撮る。rules.yaml の `stacks` が true のルール（Y-01）では、ハーネスのスタック（スレッドごとと、イベントループの待っているタスクごと）も `<時刻>_<ルール>_<起動>_stacks.txt` に書き、レポートの項目から「ハーネスが止まっていた場所」として辿れる（操作も操作の結果も出ないまま 10 分止まり、どこで止まったかを調べられなかった）

---

## 11. 画像判定（Judge）

```python
class Judge(Protocol):
    def judge(self, shots: list[Path], context: dict) -> Verdict: ...
```

- 操作のタイミングに影響しないよう、ラン中ではなく後処理でまとめて実行する。例外は、ボタンの見た目からの役割の推定（§9「画像による推定」）で、ラン中に裏で問い合わせる（ボタン1つにつき1回）
- 対象: V-06候補、V-01の閾値付近、イレギュラー操作直後、他ルールのISSUE候補、少数のランダム抽出
- 入力: 対象スクショ（長辺1024px程度、透かしマスク）、ログ矩形からの切り出し（本文枠・選択肢）、ベースライン（あれば）、ログ由来の期待値（scene, label, expected_text_visible, speaker, choices_count, menu_open, transition, resolution, last_operation）
- Ollama `/api/chat` に `images`（base64）、`format`（JSONスキーマ）、`temperature: 0`
- 出力スキーマ: `screen_state`, `text_window`, `choices_visible`, `ui_overlap`, `out_of_bounds`, `tofu_or_boxes`, `vs_baseline`, `confidence`（各項目に unknown / not_applicable を用意）
- モデルの答えは Python のルールで深刻度に変換する。Critical は画像判定から出さない
- `confidence: low` は「要目視」欄へ
- 表示の異常の候補（V-06・V-10）の 2 つ目の意見（`judge/looks.py`。実装済み）: ランが予定どおり終わったら、検出のときに残した画像（V-06 は基準と今回を並べた絵と画面の写し、V-10 は画面の写し。写しは長い辺を `image_max_side` に縮める）を見せ、`verdict`（broken / normal / unknown）・`confidence`・`reason` を答えさせる。候補は `max_items`（10）件まで。答えは `runs/<id>/judge.json` に書き、レポートの「要目視」に出す。聞いているあいだ `events.jsonl` が増えず、見張り役が固まったとみなさないよう、先にレポートを書いてから聞き、レポートを書き直す。途中で止めたランでは聞かない
  - 候補のほとんどは正常なので、はっきりした根拠がなければ normal か unknown と答えさせる。「画面の一部が変わった」と伝えると、普通の画面（回想の要約）も壊れて見えると答えた
  - 意見はどちら向きにも外れる。`qwen2.5vl:7b` で試したとき、正常な画面 2 枚は normal と答えたが、左右に黒い帯を足して文字が切れた画面も normal（high）と答えた。そのため、意見は重さや判定に使わず、要目視の並び順にも使わない
- Major判定は全体画像と切り出し画像で二重確認し、一致した場合のみ確定
- 日本語本文の読み取り・照合はさせない（文字の有無・欠け・豆腐まで）
- モデル名とタグを固定し、レポートに記録

---

## 12. 後処理とレポート

- 重複排除、統合（「やること」の項目へのまとめ。下の「レポート構成」）、前回のランとの比較（新規/解消/継続。下の「レポート構成」）。既知の問題を `baseline.json` に覚えて区別するのは未実装
- 失敗した操作列の最小化（デルタデバッギング: 半分ずつ外して再生し、再現する限り削る）
- 画像判定による誤検知除去、再現手順の文章化（ローカルLLM）
- `report.md` を深刻度別に出力し、`open`（Windowsは `os.startfile`）

### レポート構成
`yomawari report <run-id>` で、記録から `report.md` を作り直せる。ハーネスは、ランの始めと終わりに `RunSummary` を `run.json` に書く（シード・目的・ハーネスの記録・一度も反応しなかったボタンなど、`events.jsonl` にないもの）。検出は `events.jsonl` の `issue` から読む。前の `report.md` は `report.prev.md` に残す。終了処理まで進まなかったラン（`run.json` が始めのままか、ない）は、`events.jsonl` から分かる範囲で埋める。やることの項目・進めなかった区間・性能の節は記録から作り直し、残っていないものはレポートの「ハーネスの記録」に書く。

レポートは、先頭で「何が起きて、誰が何をすればよいか」が分かるようにし、そのあとに経過のログを置く（`post/digest.py`）。

1. まとめ: 実行時間・起動回数・終わり方、最後に新しく届いた本文の行、エンディングに届いた回数（プロファイルの `[finish]` を書いたとき。§9「エンディングのあとの遊び直し」）、いちばん長く進めなかった区間、やることの件数（誰が直すかの内訳）
   - まずやること: やることの表の上から `FIRST_STEPS`（3）件の「次にやること」を、項目の番号と並べる。対応が要らないものと、ほかの項目を先に片づけるもの（「#2 のエラーを先に直す」）は並べない
   - やることが 1 つもなければ、「問題は見つからなかった。やることはない」と書く（途中で止めたランは、止めるまでの範囲だと添える）。「やること」の節にも、なにもなかったことを書く
2. やること: 検出・進めなかった区間・ハーネスの記録・一度も反応しなかったボタンを、同じ種類ごとに 1 項目にまとめ、重い順の表にする。列は、起きたこと・次にやること・重さ・誰が直す・回数・前回・場所
   - 前回: 前回のラン（同じビルドの、このランより前に始めたいちばん新しいラン。`events.jsonl` があり、途中で止めていないもの（`run.json` の `interrupted` が偽）。始めてすぐ手で止めたランと比べると、続いている検出がすべて「新規」になる）にも同じ項目（下のまとめ方で同じもの）の検出があれば「継続（前回 n 回）」、なければ「新規」。検出でない項目は「—」。前回のランがなければ列を出さない（`post/compare.py`）
   - ランの情報の「前回比」に、前回のランの名前・検出の項目の数・実行時間と、新規・継続・出なくなった項目の数を書く。前回は出て今回は出なかった項目は、ランの情報のあとの「前回から出なくなったもの」の節に、前回の回数と並べる（直ったのか、そこまで行かなかったのかは区別しない）
   - まとめ方: S-01・S-05（ボタンが反応しない）は、押したボタンの並び（番号を除いた名前。`Page01`〜`Page10` は 1 つ）ごと。L-01・L-06 はログの種類ごと。ほかはルールごと。`stall_report_sec`（300 秒）以上の進めなかった区間は、`report_stall_item_sec`（900 秒）以上なら 1 区間ずつ、短いものは 1 項目にまとめる
   - 並べ方: 重さ（Critical・Major・要確認・Minor・Info）、ランの目的で重点的に見るルール、誰が直すか（ゲーム・未確定・誤検知の見込み）、回数の順
   - 誰が直すか: 決まった根拠で判断できるときだけ書き、根拠も添える。ほかは「未確定」とし、原因の判定はしない
     - ゲーム: ゲームが出したログ（L-01・L-06）、クラッシュダンプがある
     - ハーネス: ハーネスの操作が止まった（Y-01）。進めなかった区間で、読んだ本文のうち読み直しが `report_detour_reread_share`（0.8）以上で、ロードが `report_detour_min_loads`（3）回以上（ハーネスが既読をやり直す遠回りをしていた。ゲーム側の対応は不要）。または、質問に答えるなどの流れの外で、同じ本文の行を `report_loop_min_repeats`（20）回以上読み直していた（条件を満たすまで自動でバッドエンドに戻すゲームで、同じバッドエンドをくり返した。ロードはほとんどしないので、読み直しとロードの条件にはかからない。ゲーム側の対応は不要）。または、思い出を読むなどの流れの中で新しく読んだ本文が `report_flow_read_min_lines`（100）行以上で、読んだ本文の `report_flow_read_share`（0.5）以上（本編の新しいところには届いていないが、ハーネスが流れの中でまだ読んでいない本文を読んでいた。ゲーム側の対応は不要）
     - ハーネス（誤検知の見込み）: 反応しないとしたボタンを押す前と後で、同じ画面のボタン（押したボタンを除く）の `report_text_change_ratio`（0.5）以上の文字が変わっていた回数が、比べられた回数の半分以上（ページの切り替えなど、文字だけが変わる画面）
   - 「場所」は、検出したときの最後の本文の行。ただし、そのあとにスクリプトのコマンドが進んでいれば、最後に実行したコマンドの行にし、項目の「最初の検出のときの画面」に最後の本文の行も添える（`GameState.snapshot()` の `command_line_id`。本文のない演出の途中で検出したとき、前の場面の最後の本文の行を場所にしないため）
3. 項目ごとの節: 次にやること・重さ・誰が直す（根拠）・起きたこと・場所に続けて、人が原因を切り分けるための数字と経過を並べる
   - 次にやること（`post/nextstep.py`）: レポートを読んだ開発者が、ゲームを直すのか、プロファイルを直すのか、yomawari に渡すのかを、項目ごとに切り分け直さなくてよいようにする（これまでのレポートは起きたことだけを書いていて、次に何をすればよいか分からなかった）。表には短い形を、節には詳しい形を書く。文言はゲームに依らない
     - 誰が直すかが分かっているもの: 直す側と手がかり（ゲームのエラーは、ログの文面とスタックトレースから直す。警告は、直さないならプロファイルの `[rules.L-06] ignore_patterns` に書く。誤検知の見込みは yomawari に渡す）
     - 同じ起動の直前にゲームのエラーログがあった検出（半分以上の回）: そのエラーの項目の番号を挙げ、先にそれを直す
     - 反応しない・進まない検出（S 系）: 画面の写しと経過を見て、ゲームが入力を受けていなかったか判断する。止まっていたら経過の最後の操作で再現してゲームを直し、止まっていなければ yomawari に渡す
     - 設定・音・性能など: ルールごとに、手で確かめる方法か、調べる道具（メモリのスナップショットなど）を書く
     - 進めなかった区間: このあいだに進めなくなる種類の検出（S・C・H 系、Y-01）があればそれを先に見る。遠回り（上の「誰が直すか」）ならゲーム側は対応不要。ランの終わりまで進めなかったら、行き止まりか、先へ進む操作（選択肢の正解など）をプロファイルに書くかを判断する
     - ハーネスが不具合の可能性を書いた記録は、プロファイルの正解が古くないか確かめる。一度も反応しなかったボタンは、仕様ならプロファイルの `[screens.<menu>] silent` に書く
   - 検出の数字: 回数と起動、同じ起動で検出より前の起動時刻と最後に始めたロード（起動してすぐ途中のセーブを読み込んで止まった、などが経過の窓の外でも分かるように）
   - 場所: 表には最初の場所と数（「ほか n か所」）だけを載せ、項目の節には場所を省かずに全部並べる
   - 項目の節では、検出の文面・本文・エラーログを字数で切らない（複数行のログは最初の行）。表のセルだけは短く切る。レポートは人が読み、ほかのファイルを開かずに何が起きたかと次にやることが分かるようにするため
   - 検出の一覧（全部）: 同じ起動で `suspect_error_window_sec`（120 秒）前までのエラーログ（L-01）があれば、手がかりとして添える。直前の操作も添える
   - 進めなかった区間の数字: 操作の数と反応しなかった数、多かった操作、読んだことのある本文を読み直した行の数とロードの回数、ゲームの流れ（§9）の手順に入った回数、答えた回数と選んだもの、プロファイルの正解が分かっていたか・正解に沿って答えた回数・わざと外れを答えるつもりだった回数、答えの当たり外れ（同じ質問に戻ったら「外れ」、戻らなければ「先へ進んだ」。外れの数をあとで数えてバッドエンドにするゲームもあるので、先へ進んだだけでは「正解」と書かない）、このあいだの検出と起動し直し。答えたものは、ハーネスが `events.jsonl` に残す `answer`（流れを最後まで進めたとき）と `judged`（当たり外れが分かったとき）から数える
   - 経過: `events.jsonl` から、検出なら最初の検出の `report_timeline_before_sec`（30 秒）前から `report_timeline_after_sec`（5 秒）後まで、進めなかった区間ならその始めから終わりまでを抜き出す。押した操作（反応しなかったもの）、本文、scene、開いた・閉じた画面、流れを変えるコマンドとゲームが足したコマンド（`command` の `kind` が `control`・`custom`。ほかに `report_timeline_commands` に書いた名前）、流れの手順、答えたものと判定、セーブとロード、検出、起動と終了を並べる。同じ行が続けば「×n」にまとめる。`report_timeline_lines`（40 行）を超えれば、節には始めと終わりだけを載せ、経過の全部を別のファイル（`runs/<id>/timeline/<項目の番号>.md`）に書き出して節からリンクする。長い区間は数万行になってレポートに全部は載せられないが、省いたところも人がレポートからたどって読めるようにするため。レポートを作り直すときは、前の `timeline/` を消してから書く
   - ゲームの流れの途中で届いた新しい本文（質問に答えるために読む回想など）は、先へ進んだとはみなさない（1 つの質問で止まっていたのが、読むたびに短い区間に切れないように）。そのため、流れを最後まで進めたときも `events.jsonl` に `flow`（`flow` が null）を残す
4. ランの情報（ビルド・開始と終了・目的・モードとシード・深刻度別件数・前回比）、パフォーマンス、一度も反応しなかったボタン（ボタンごと）、実行環境とハーネスの記録
5. 設定（`post/settings.py`）: §3 の `settings` の項目ごとに、プロファイルの `[settings] offered` での扱い（変えさせる・外した。書いていなければ —）、このランで変わった回数（起動ごとに数える）、最後の値。変えさせるのに一度も変わらなかった項目と、外したのに変わった項目を挙げる（§9「設定を変えに行く」）。ゲームが `settings` を出していなければ節ごと出さない
6. カバレッジ（`post/coverage.py`）: このランで着いた scene と本文の行（同じ行は 1 つ）、出た選択肢と選んだもの、出た画面のボタンと押したボタン、試した「状態×操作」の組の数。ゲームの全体の大きさはハーネスに分からないので、割合ではなく数で出す
   - アンロックの一覧: 伏せ字（`inactive_hints.masked`）の項目がある一覧（回想・ギャラリーなど）ごとに、一覧の台帳（`listing`）の項目を数える。伏せ字と読めたことがあり、そのあと題名（伏せ字の文字がなく、読める文字が `revive_letters` 文字以上）が読めたものを「このランで開いた」、最後に読めたときも伏せ字だったものを「伏せ字のまま」とし、どちらも項目と読んだ文字を並べる。伏せ字のままの項目は、取れない不具合か、まだそこまで遊んでいないかを人が見る。番号だけの読み取りでは変えない。伏せ字の項目の題名の部分を読み落とすと番号だけになり、それで開いたとすると、開いていない項目も数えてしまう（1 つの一覧で、開いた数が 2 倍に見えた）
   - scene ごとに、表示した本文の行の数と初めて着いた時刻を、着いた順に並べる
   - 画面ごとに、出たボタン（同じ名前の 2 つめから `#n`）・押したボタン・押していないボタン（全部）を、押していないものの多い順に並べる。ボタンを出さない画面（選択肢など）は除く
   - 状態は、操作したときにいちばん上に開いていたモーダルな画面。なければ、選択肢が出ていれば「選択肢」、出ていなければ「本文」。いつも出ているモーダルでない画面は、本文を読んでいるあいだも出ているので状態に入れない。選択肢は、空の `choices`・ロード・scene の切り替えで消えたとみなす（選んだ選択肢の本文の行と空の `choices` が `choices_done` より先に届く）
   - 表は省かずに全部載せる。scene は着いた順に並べるので、省くとどこまで進んだかが隠れるため
   - ランをまたいだ集計（`coverage.json`）は未実装
7. 要目視: 表示の異常の候補（V-06・V-10）を検出の順に並べ、画像モデルの 2 つ目の意見（§11）を添える。異常かどうかは、どれも人が項目の節の画像を見て決める。意見の順に並べないのは、意見が外れたときに壊れているものを後ろに回さないため。項目ごとの節のあと、ランの情報の前に置く

項目ごとに正誤のチェック欄を付け、判定精度の検証データとして蓄積できるようにする。

### runs/ 構成
```
runs/
├─ 2026-10-18_0100_mac_dev/
│   ├─ events.jsonl
│   ├─ player.log
│   ├─ shots/            # ISSUE_<ルールID>_step<番号>.png
│   ├─ crash/
│   ├─ saves/            # 問題発生直前のセーブ
│   ├─ looks/            # V-06 の基準の絵と今回の絵を並べたもの（<時刻>_<起動>.png）
│   └─ report.md
├─ _experience/
│   ├─ <ゲーム>.json     # ランをまたいで覚えたこと（ボタンの役割・進め方・流れの答えなど）
│   └─ <ゲーム>.looks/   # 本文の行ごとの灰色の小さな絵（V-06 の基準。1 行 1 ファイル）
├─ coverage.json         # ラン間で引き継ぐ状態×操作の試行回数
└─ baseline.json         # 既知ISSUEのシグネチャ
```
古いランは `run.keep_runs_days`（日。0 なら消さない）で消す。`yomawari run` が始めるときに、ランのディレクトリの名前にある開始日時から数えて、それより経ったランを消し、消したものを「ハーネスの記録」に書く。`yomawari prune`（`--dry-run` で表示だけ）でも消せる。ランの名前の形でないもの（`_experience` など）とファイルは消さない。古くても、未復元のセーブ退避があるラン（`restore_pending.json` が指す。ユーザーの本物のセーブが入っている）と、ビルドごとのいちばん新しいラン（`--continue` のセーブ）は残す

---

## 13. macOS実行時の注意

- 画面がロックされると OS 入力もキャプチャも動かない。ラン中は自動ロック・スクリーンセーバーを止め、ログインしたままにする
- ゲームウィンドウは最前面・非遮蔽が前提。実行中はその Mac をほかの作業に使えない
- ターミナル（または実行元）に「画面収録」「アクセシビリティ」権限が必要
- Python は arm64 ネイティブで動かす。x86_64 Python が Rosetta で動くと、依存ライブラリのアーキテクチャが食い違う
- Steamworks 組み込み済みビルドでは、`SteamAPI_RestartAppIfNecessary` により Steam 経由で再起動され、プロセスを見失うことがある。ビルドの隣に `steam_appid.txt` を置くか、`-yomawari` 時は無効化する
- フルスクリーンは Fullscreen Window（ボーダーレス）でテストする。切り替えアニメーション中はキャプチャが途切れるので、矩形が安定するまで待つ

---

## 14. 実装フェーズ

1. 骨組み: `pyproject.toml`、CLI（`run`/`builds`/`doctor`）、`yomawari.toml` と対話登録、ランチャ（`.app` 解決）、Player.log tail、`boot`/`heartbeat` の受信、C-01〜03・H-01・L-01、最小限の `report.md`、セーブ退避と復元
2. ファジング: イベントバス・状態トラッカー、`InputDriver`（マウス・キーボード）、座標変換、UI操作カタログ、`random` Decider、ガード、応答確認、S系ルール、`rules.yaml` エンジン。続けて、ゲーム固有の仕様の3層（パッケージの自動読み取り、押した結果から役割を覚える、ゲームのプロファイル）と、経験の蓄積・体験レポート
3. 画面とOS操作: `mss` キャプチャとリングバッファ、V-01〜05、OS操作カタログ、F系・A系ルール（R系（パフォーマンス）、L-02〜L-05、V-03〜V-05・V-08・V-09、F-01・F-03、A-01〜A-03 はフェーズ2の途中で先に入れた。V-01・V-06・V-10 もフェーズ2の途中で先に入れた。フェーズ3に残るルールは V-02、F-02・F-04）
4. 再現: `events.jsonl` からの `replay`、`minimize`、前回比較、重複排除・統合（前回比較と、重複排除・統合（「やること」の項目へのまとめ）は先に入れた）
5. 画像判定: Ollama Judge、V-06、誤検知除去、要目視欄、再現手順の文章化、ボタンの見た目からの役割の推定（§9）
6. 無人運転: ウォッチドッグの別プロセス化、`schedule install`（launchd plist生成）、`caffeinate`、古いランの削除（`caffeinate` と古いランの削除、ウォッチドッグの別プロセス化は先に入れた。`schedule install` は入れないことにした）
7. 後日: Windows対応、`local`/`jev` Decider、ゲームパッド（`InputDriver` 追加と `ui_focus`/`input_device` イベント）

各フェーズで、ゲームなしでも動くテスト（Player.log のサンプルを流し込むモックゲーム）を用意する。

---

## 15. 未確定事項

- ゲームのシナリオ実装の方式（自作か、既存のノベルエンジンか）。`YomawariLog.Emit` の呼び出し箇所が変わる
- 画像対応モデルとテキストモデルの具体的な選定（Macのメモリ量次第）
- ベースラインスクショの更新タイミング（手動承認か自動か）
- 意図的な暗転・静止演出ラベルの洗い出し
