# 資料の書斎 — ローカルLLM・GUI版

論文・決算PDFの収集から、**英語等の文章の日本語翻訳・日本語要約**まで、PC内で処理します。

- 対象URLからPDFを取得し、重複・差し替えを確認。
- 本文・表・PDFページ番号を保存。
- Ollamaで原文を分割して日本語に翻訳し、根拠付きの要点を作成。
- 長い資料は要点を段階的に統合して全体を要約。
- ブラウザで原文と日本語訳、全体要約、根拠ページを確認。
- 中断や失敗の後は成功済み部分を再利用して再開。
- デスクトップ画面からPDF追加、収集・要約、取得元・モデル設定、停止、結果保存を操作。

実装言語は **Python** です。操作画面は **Tkinter / ttk**、結果レポートはHTML / CSS、設定ファイルはYAMLです。

資料取得と初回導入には通信が必要です。翻訳・要約の接続先は同じPCのOllamaに限定しており、クラウドへの切り替え処理はありません。

## 開発目的と構成

日々更新される論文・決算資料について、取得、原文抽出、日本語翻訳、要約、根拠確認をひとつの手順にまとめることを目指した学習プロジェクトです。長いPDFを分割して処理し、途中で失敗しても成功済みの処理を再利用できるようにしています。

処理は「PDF収集 → 本文・表の抽出 → 分割翻訳 → 全体要約 → 原文と結果の表示」の順に進みます。実装の構成と設計上の判断は[構成設計](docs/ARCHITECTURE.md)、実行できたテストと未検証の範囲は[検証記録](VALIDATION.md)にまとめています。

## システム概要

操作画面から資料を取り込み、Pythonで抽出・分割した文章を同じPCのOllamaへ渡す。OllamaがQwen3を動かし、日本語訳・要約を返す。資料の種類に応じて、論文なら目的・手法・結果、決算資料なら売上・利益・業績予想、一般資料なら主題・事実・根拠を整理する。

```mermaid
flowchart TD
    LOCAL["手元のPDF"] --> GET["① 収集・取り込み"]
    WEB["設定したWeb・IR・arXiv等"] --> GET
    GET --> EXTRACT["② 本文・表・ページ情報を抽出"]
    EXTRACT --> CHECK{"文字数と設定がOCR条件に該当？"}
    CHECK -->|"はい"| OCR["ページを画像化してOCRを試す"]
    CHECK -->|"いいえ"| DATA["原本・抽出文・表・警告を保存"]
    OCR --> DATA
    DATA --> LLM["③ OllamaとQwen3で日本語訳・要約"]
    LLM --> RESULT["④ 出力を検査し、根拠付き結果を保存・表示"]
```

**②のOCR判定は抽出した本文の文字数を基準とする簡易判定です。** 標準の`ocr: auto`では、ページごとの本文からNULL文字と前後の空白を除き、`len(text) < 30`ならOCRを試します。30文字以上なら埋め込み文字を使います。途中の空白・改行も文字数に含まれ、本文の正確さや網羅性を確認した結果ではありません。

| 設定・状態 | 現在の動作 |
|---|---|
| `ocr: auto` | `settings.min_page_chars`未満ならOCR（標準は30文字） |
| `ocr: always` | 文字数に関係なく各ページでOCRを試す |
| `ocr: "off"` | OCRを実行しない |
| OCRが空・実行失敗 | 元の抽出文を保持し、注意事項を記録 |
| 文字化けやヘッダーだけで30文字以上 | OCRへの自動切り替えはしない。特定の文字化けの兆候は別に警告 |

OCRは`pypdfium2`でページを画像化し、Tesseractで日本語・英語を認識します。表は`pdfplumber`で検出してCSV・JSONへ保存します。スキャン表の構造復元と図・グラフの意味の解析には未対応です。OCR結果が空でなければ本文へ採用しますが、元の抽出文との品質比較は行っていません。

部品の役割、OCR分岐図、文字数判定の限界、保存ファイルは[システム概要・構成設計](docs/ARCHITECTURE.md)に詳しく記載しています。

## GitHubから入手

このリポジトリの **Code → Download ZIP** で取得して展開するか、Gitを使います。

```bash
git clone https://github.com/maronn-hash/local-paper-prep.git
cd local-paper-prep
```

公開しているPDFは`examples/`の架空サンプルだけです。取り込んだ資料、生成結果、モデル本体、設定のバックアップは`.gitignore`で除外しています。自分専用の取得先や保存先を設定する場合は、`config.yaml`を`config.local.yaml`へコピーし、GUIからそのファイルを選んでください。CLIは`--config config.local.yaml`を指定します。独自の保存フォルダーを追加する場合は、そのフォルダーも`.gitignore`に追加してください。

## Windowsで始める

1. Python 3.11または3.12を用意します（Tkinterを含む通常のWindows版）。Ollamaの事前導入は不要です。
2. ZIPを展開します。`README.md`と`config.yaml`がある階層がプロジェクトのルートです。
3. `scripts/setup_windows.cmd`をダブルクリックします。Python依存・ブラウザの準備に続き、**Ollamaがなければ公式インストーラーで導入 → Ollamaの起動を確認 → 設定されたモデルを取得 → 短い文章生成の確認**まで進みます。本体・モデルの導入には数GB以上の空き容量と通信が必要です。Windowsの確認画面が出た場合は内容を確認して進めてください。
4. `start_windows.cmd`をダブルクリックすると、操作画面が開きます。
5. 「Ollama動作確認」で文章生成を確認します。「論文」「決算資料」「一般資料」を選び、「PDFを追加…」でPDFを選びます。
6. 「収集して日本語要約」を押します。進行状況は同じ画面のログに表示されます。
7. 完了後に「資料・結果」タブから資料を選び、「日本語訳・要約を読む」を押します。結果レポートがブラウザで開きます。

PDFを従来どおり`inbox/papers/`や`inbox/earnings/`へ置いても取り込めます。**起動しただけでは収集・推論を開始しません。** Ollamaをまだ導入していなくても、Python依存が導入済みなら「取得・抽出だけ」を使えます。

導入済みのOllamaと取得済みのモデルは再利用します。インストーラーは公式配布元から取得し、Windowsの署名状態と発行元を確認した後に実行します。起動中のOllamaや既存のモデルを削除・強制停止する処理はありません。起動待ちは最大60秒で、起動ログは`data_dir/ollama-setup-server.log`に保存します。HTTPSの独自接続先は自動起動の対象外です。

標準以外の設定を使う場合は、プロジェクトのルートで `scripts\setup_windows.cmd config.local.yaml` のように指定できます。GUIでは同じ設定ファイルを選択してください。署名確認・インストール・通信が失敗した場合は完了扱いにせず、原因を表示します。Windowsの実機での自動導入は未検証です。詳細は[検証記録](VALIDATION.md)を参照してください。

### 「論文」「決算資料」「一般資料」を選ぶ理由

**資料に合わせて、要約で注目する項目と取込先を切り替えるため**です。使用するLLMはどれも共通で、日本語翻訳の基本処理も共通です。

| 種類 | 要約で整理する項目 | 標準の取込先 |
|---|---|---|
| 論文 | 研究の目的、提案手法、比較対象と実験条件、主な結果、限界、開発への応用案（推論と明示） | `inbox/papers/` |
| 決算資料 | 企業名と対象期間、売上高・利益と単位、増減要因、業績予想の変更、配当、会社が示すリスク | `inbox/earnings/` |
| 一般資料 | 主題、重要な事実、根拠、注意点 | `inbox/` |

例えば研究論文を「一般資料」で読むこともできますが、実験条件や限界を整理するよう明示されなくなります。説明資料・マニュアル・種類が分からないPDFは「一般資料」を選べます。項目はモデルへの指示であり、原文に情報がない項目の生成や、全項目の出力を保証するものではありません。分類は自動判定ではなく、PDF追加時の選択を使います。既存資料の種類を選択欄だけで変更することはできません。

初期モデルは`qwen3:8b`です。PCのGPU・メモリが未確認なので、動作速度やメモリ収容は保証していません。モデルはGUIの「LLM設定・使い方」で変更して保存するか、`config.yaml`の`llm.model`で変更できます。変更後はsetupを再実行するか、`ollama pull モデル名`を実行してください。日次処理中に勝手にモデルをダウンロードすることはありません。

### GUIでできること

| 画面・ボタン | 動作 |
|---|---|
| PDFを追加 | 種類に合う有効なlocal取得元へコピー。同名の別PDFは別名で保持 |
| 収集して日本語要約 | 有効な取得元から取得→抽出→翻訳→全体要約。LLM設定がOFFなら抽出まで |
| 取得・抽出だけ | Ollamaを使わずにPDFの取得・抽出 |
| 取得済みを要約・再開 | Webへ再取得せず、最新取得版の資料を翻訳・要約 |
| 処理を停止 | 現在の通信・PDF処理の区切りで停止。成功済みの翻訳を保持 |
| 資料・結果 | 最新版の資料、状態、翻訳済み件数を表示。選んだ1件だけの要約も可能 |
| 抽出文を確認 | 選択した資料の本文・表・注意事項を、ページごとの別ウィンドウで表示。要約前・要約失敗時も利用可能 |
| 要約を保存 / 日本語訳を保存 | 完了済みのMarkdownを任意の場所へコピー |
| 取得元 | URL・arXiv検索式・ローカルフォルダーの追加、編集、有効化、無効化 |
| LLM設定・使い方 | モデル名、接続先、待ち時間、CPU実行を変更・保存。軽量・CPU設定も選択可能 |
| 設定ファイルを選ぶ | `config.demo.yaml`等へ切り替え。保存先もその設定に従う |

取得元の種類は`pdf`（直接PDF）、`html`（一覧ページ）、`browser`（JavaScript表示）、`rss`、`arxiv`、`local`です。arXivの検索式の例は`cat:cs.CL AND all:"retrieval augmented generation"`です。GUIは既存の高度な設定項目を保持します。詳細なブラウザ用セレクター・OCR・入力容量はYAMLでも調整できます。

GUIから設定を保存すると、直前の内容を`config.yaml.bak`などへ退避します。YAMLのコメント・書式は再整形されます。別のエディターで設定が変わっていた場合は上書きを止めます。「再読込」してから編集してください。取得元から削除しても保存済みPDF・要約は消しません。

停止は即時の強制終了ではありません。現在の通信は設定したタイムアウトまで待つ場合があります。処理中に画面を閉じる場合も、停止完了を待ちます。モデルや設定を変えなければ、通常の再開で検証済みキャッシュを再利用します。

### 抽出した文章を別ウィンドウで確認する

1. 「実行」タブで「取得・抽出だけ」を実行します。すでに抽出済みなら、この手順は不要です。
2. 「資料・結果」タブで確認したい資料を1件選び、一覧の下にある**「抽出文を確認」**を押します。
3. 別ウィンドウで「前のページ」「次のページ」またはページ選択欄を使い、本文を確認します。

ウィンドウ内の「抽出した本文」「抽出した表」「注意事項」を切り替えられます。本文は保存された文章と改行をそのまま表示し、閲覧専用です。「このページの本文をコピー」でコピーでき、「原文PDFを開く」で原本と照合できます。元の操作画面も同時に使えます。

ページ番号はPDFの先頭を1とする番号です。抽出方法（埋め込み文字／OCR）、本文の文字数、注意事項の件数を表示します。**表示する文字数は保存された最終本文の長さで、OCR前に30文字未満か判定した文字数とは異なる場合があります。** 警告がなくても抽出品質を保証するものではありません。

Ollamaの起動・翻訳の完了は不要です。要約に失敗していても、PDF抽出が成功していれば確認できます。抽出結果がない・壊れている・抽出失敗になっている場合は、再抽出の案内を表示します。表示は開いた時点の保存内容なので、再抽出後はウィンドウを開き直してください。

0.3.2からこの機能だけ更新する場合は、アプリを閉じ、更新版ZIPの`paperprep/`フォルダーを現在使っている同名フォルダーへ上書きコピーします。依存ライブラリの追加はありません。`config.yaml`・`config.cpu.yaml`・`data/`・`inbox/`はそのまま残し、いつもの起動ファイルから開きます。

### すでに前版を使っている場合

別フォルダーへこのZIPを展開し、前版の`data/`、`inbox/`、編集した`config.yaml`を残してください。プログラムとスクリプトを更新し、既存の仮想環境で依存を更新します。**新しい標準config.yamlで自分の取得元設定を上書きしないでください。**

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[browser]"
.\start_windows.cmd
```

セットアップがブラウザの導入に失敗した場合でも、手元のPDFを使う機能は利用できます。モデル取得の前にOllamaの起動を確認します。

### Ollamaが異常終了した場合（Windows）

`llama-server process has terminated` / `0xe06d7363`は推論プロセスの異常終了です。コードだけで原因は確定できません。`server.log`に`ggml_vulkan: device lost`があればVulkan経由のGPU処理で障害が起きています。GPUドライバー等の調査と、CPUでの切り分けを行います。

**0.3.1から復旧版へ更新する場合：** アプリを閉じ、GitHubの「Code → Download ZIP」を別フォルダーへ展開してください。その中の`paperprep/`と`scripts/`を、いま使っているプロジェクトの同名フォルダーへ上書きコピーします。依存ライブラリは変更していません。`config.yaml`・`data/`・`inbox/`・`.venv/`はそのまま残します。

1. メモリを多く使うほかのアプリを閉じます。
2. `scripts/recover_cpu_windows.cmd`をダブルクリックします。
3. 元の設定と同じフォルダーに`config.cpu.yaml`を作成し、既存のPDF保存先・取得元を引き継ぎます。元の設定は書き換えません。
4. `qwen3:1.7b`がなければ取得し、GPUへのオフロードを無効にしたCPU設定で短い文章生成を試します。成功後、その設定で操作画面を開きます。
5. 「取得済みを要約・再開」、または「資料・結果」で1件選択して要約を試します。

次回も`recover_cpu_windows.cmd`を使うか、操作画面の「設定ファイル → 選ぶ」で`config.cpu.yaml`を選択します。通常の`start_windows.cmd`は元の`config.yaml`を開きます。カスタム設定の場合は`recover_cpu_windows.cmd "設定ファイルのパス"`で指定できます。

復旧設定はモデル`qwen3:1.7b`、`num_gpu: 0`、入力容量8192、出力上限2048、入力予算4096バイト、分割500文字、待ち時間1200秒です。[モデル本体は約1.4GB](https://ollama.com/library/qwen3:1.7b)で、実行には追加のメモリが必要です。CPUは低速で、小型モデルの翻訳・数値・根拠の品質は個別確認が必要です。元の8Bモデルは削除しません。

復旧用設定がすでにある場合は再利用します。復旧設定のモデル・CPU指定等を編集済みの場合は上書きせず停止するため、別名へ保存してから再実行してください。モデルや分割設定の変更時は、以前の生成結果を残して新しく翻訳・要約します。

GUIの「軽量・CPU設定を保存」は**選択中の設定ファイル**を変更し、直前の内容を`.bak`へ保存します。モデルは取得しないため、未取得ならセットアップをその設定で再実行してください。「CPUのみで実行する」のチェックを外して保存するとGPU自動選択に戻せます（軽量モデルや入力容量はそのままです）。

CPUでも失敗する場合は、表示されたエラーと[Ollamaログ](https://docs.ollama.com/troubleshooting)を確認してください。Windowsの標準ログは`%LOCALAPPDATA%\Ollama\server.log`、このアプリが起動したサーバーのログは`data_dir/ollama-setup-server.log`です。GPU再利用の調査には[公式ハードウェア要件](https://docs.ollama.com/gpu)とドライバー情報を確認します。復旧処理はドライバー・Windowsの環境変数・セキュリティ設定を変更しません。

**短い生成テストの成功は、長いPDF全体の処理や品質を保証しません。Windows実機・実モデルでの復旧成功は未検証です。**

### サンプルで試す

プロジェクトのルートでPowerShellを開いて実行します。

GUIでは設定ファイルの「選ぶ」から`config.demo.yaml`を開き、動作確認後に「収集して日本語要約」を押して試せます。

```powershell
.\.venv\Scripts\python.exe -m paperprep doctor --config config.demo.yaml
.\.venv\Scripts\python.exe -m paperprep run --config config.demo.yaml
Start-Process .\demo-data\index.html
```

サンプルは架空の英語論文と英日混在の決算PDFです。実在の企業・研究の情報ではありません。デモ設定も初期モデルは`qwen3:8b`なので、モデルを変更した場合は`config.demo.yaml`も変更してください。

### macOS / Linux

[Ollama](https://ollama.com/download)を導入・起動した後、プロジェクトのルートで実行します。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[browser]'
.venv/bin/python -m playwright install chromium
ollama pull qwen3:8b
.venv/bin/python -m paperprep doctor
.venv/bin/python -m paperprep run --config config.demo.yaml
```

`demo-data/index.html`をブラウザで開きます。LinuxでOllamaが起動していない場合は、別の端末で`ollama serve`を実行します。

GUIは`.venv/bin/python -m paperprep gui`で起動します。TkinterがないLinux環境では、ディストリビューションの`python3-tk`等を導入してください。画面のない環境では従来のCLIを使います。

## 使えるコマンド

`.venv`内のPythonで実行してください。以下の`python`はその実行ファイルを意味します。

| コマンド | 動作 |
|---|---|
| `python -m paperprep gui` | 操作画面を開く |
| `python -m paperprep doctor` | Ollama接続・モデルの存在を確認し、選択中の設定で短いJSON生成を試す |
| `python -m paperprep run` | 取得・抽出・翻訳・要約をまとめて実行 |
| `python -m paperprep prepare` | PDFの取得と抽出まで。LLMを呼ばない |
| `python -m paperprep summarize` | 取得済みの最新資料を翻訳・要約。外部サイトへ再取得しない |
| `python -m paperprep summarize --document 資料ID` | 指定資料だけ処理 |
| `python -m paperprep status` | 資料ID・抽出状況を一覧表示 |

`--config 設定ファイル`で設定を変更できます。`--force`は成功済み処理も再実行します。通常の再開では付けないでください。

## LLM設定

```yaml
llm:
  enabled: true
  base_url: "http://127.0.0.1:11434"
  model: "qwen3:8b"
  num_gpu: null
  num_ctx: 16384
  num_predict: 4096
  temperature: 0
  timeout_seconds: 600
  retries: 2
  unit_chars: 1000
  input_budget_bytes: 7000
  keep_alive: "5m"
```

- `enabled: false`ならrunは前処理までです。summarizeを明示すると生成を実行します。
- `unit_chars`は1回の翻訳に渡す文字数です。長文・メモリ不足・打ち切りの場合は小さくしてください。
- `num_predict`は1回の出力トークン上限です。全文翻訳と要点を出すための容量を確保します。
- `num_ctx`はモデルが対応する範囲に設定します。長くすると必要なメモリが増えます。
- `num_gpu: null`はOllamaの自動選択、`0`はCPUのみです。CPUへの切り替えだけでは、大きなモデルによるRAM使用量は減りません。
- 入力はUTF-8バイト数で保守的に制限します。モデル専用トークナイザーによる正確な計測ではありません。入力予算＋出力上限＋余裕2048がnum_ctx以内となる設定が必要です。
- 思考出力に対応するモデルでは`think: false`を指定して翻訳の出力容量を確保します。
- 設定可能な接続先はlocalhost / 127.0.0.1 / ::1です。外部プロキシ・リダイレクト・クラウドモデルは使いません。

モデル変更・原文変更・処理設定変更時は別の結果として生成します。モデル名が同じでもdigestが変われば再生成します。

## Webから資料を収集する

`config.yaml`のsourcesを設定して対象を`enabled: true`にします。対象企業・分野が未指定なので、初期状態ではローカルPDF取込だけを有効にしています。

| type | 用途 | 主な設定 |
|---|---|---|
| local | 手元のPDF | path、glob、kind |
| pdf | 特定のPDF URL・差し替え監視 | url、title |
| html | 通常のIR一覧ページ | url、include_regex、encoding |
| browser | JavaScriptで表示されるページ | url、link_selector、wait_selector |
| rss | PDFリンク付きRSS/Atom | url |
| arxiv | 新規・改訂論文をAPIで取得 | query、lookback_days、max_items |

`kind: paper`は論文、`kind: earnings`は決算向けの要約項目を使用します。企業IRのURL例は実際の取得先へ置き換えてください。ブラウザ方式は初期表示された対象PDFリンクを取得します。ページ送り・ログイン・CAPTCHA・独自のボタン操作等は追加対応が必要です。

ボタンしかない場合は`download_selector`を指定できます。対象ボタンの表示名は一意である必要があります。通常リンクの自動判定対象は`.pdf`またはarXivの`/pdf/`形式です。RSSが記事URLしか提供しない場合は本文ページからPDFを推測しません。

arXivは前回成功日時から重複1日を含めて更新日順に遡ります。取得上限に達した場合や取得失敗時は成功日時を進めません。IR一覧やRSSの掲載範囲を超える過去資料を自動で取り戻す機能はありません。利用条件・アクセス間隔に合わせて設定してください。

## PDF・OCR・原文確認

本文・罫線表はpdfplumberで抽出します。ページ番号はPDF先頭を1とする物理ページで、紙面の印刷番号とは異なる場合があります。sourceの`columns: 2`で本文を左右の列に分けられますが、全幅の見出し・表が混ざるページでは確認が必要です。

画像PDFのOCRにはTesseract本体とeng/jpnの言語データが必要です。Ubuntuの例：

```bash
sudo apt install tesseract-ocr tesseract-ocr-eng tesseract-ocr-jpn
```

Windowsの導入先は[Tesseractの案内](https://tesseract-ocr.github.io/tessdoc/Installation.html)を参照してください。必要ならsettingsに`tesseract_cmd`を設定します。

図・グラフの意味理解、画像表の構造化、複雑なレイアウトの完全復元は未対応です。OCRや図を含む資料でも読み取れた文章は翻訳・要約しますが、確認事項を画面に残します。本文も表も読み取れない資料は生成しません。

## 結果と検査

`data/index.html`が資料一覧です。生成結果は次の場所にあります。

`data/documents/<資料ID>/<PDFハッシュ>/llm/<処理ID>/`

| ファイル | 内容 |
|---|---|
| report.html | 全体要約・根拠リンク・原文と日本語訳を並べた画面 |
| translation_ja.md | 抽出した本文の日本語訳と表の翻訳 |
| summary_ja.md | 資料全体の日本語要約 |
| result.json | 要約、根拠、警告、モデル・版情報 |
| u*.json | 処理ごとの翻訳と根拠付き要点。再開に使用 |
| reduce_*.json | 段階的な統合要約。再開に使用 |

原文PDF、抽出テキスト、表CSV、ページ情報、前処理の依頼JSONは、その上のPDFハッシュのフォルダーに残ります。同じURLでPDFが差し替わると新しい版を保存します。別URL・別sourceの同内容PDFは出典ごとに保持します。

JSON形式、出力の正常終了、引用が原文に存在すること、日本語出力、数値の追加・欠落の一部を検査します。失敗時は再試行し、最後まで成功しなければ完成扱いにしません。数字を漢数字へ置き換えただけの場合も検査にかかることがあるため、プロンプトでは原文の数値表記を保つよう指示しています。

**機械検査は、翻訳の完全性や意味の正確さを保証しません。** 単位・期間・否定表現・因果関係などは原文を確認してください。全文翻訳の対象はPDFから抽出できた本文です。表の訳は付録として分け、本文と重複する場合があります。要約の内容選択はモデルに依存します。

接続失敗や中断後は、同じrunまたはsummarizeを実行してください。検証済みの処理単位は再利用します。日次の新規実行が失敗したときは、以前の結果を最新成功として表示しません。旧結果自体は処理ID別に残ります。

## 毎日実行する

Windowsでは手動で成功した後、PowerShellで登録します。

```powershell
.\scripts\install_daily_windows.ps1 -At '07:00'
```

PCの現地時間で実行します。現在のユーザーがログインしている間に実行する設定です。電源オフからの起動はできません。スリープ復帰はPC設定に依存します。登録後はrunが収集から翻訳・要約まで実行します。同時実行を防ぐロックがあります。

Linux/macOSでは`crontab -e`で例として次を登録します（絶対パスを変更）。

```cron
0 7 * * * /bin/bash /absolute/path/local-paper-prep/scripts/run_daily.sh >> /absolute/path/local-paper-prep/daily.log 2>&1
```

cronは停止中の実行を自動的に取り戻しません。取得先の保持期間も考慮してください。このZIPを作成した時点では、利用者のPCへのタスク登録は行っていません。

## 前処理版から更新する

`data/`、`inbox/`、自分の`config.yaml`は残し、プログラムを更新して仮想環境内で`pip install -e '.[browser]'`を実行します。設定ファイルにllmがない場合は初期設定が使われます。前処理済みデータには`python -m paperprep summarize`で翻訳・要約を追加できます。既存データは元の配置のまま使ってください。

## 検証範囲

自動テストはOllama互換のローカルHTTPテストサーバーを使います。本物の推論モデルによる翻訳品質テストとは異なります。詳しくは`VALIDATION.md`を参照してください。

```bash
.venv/bin/python -m pip install -e '.[dev,browser]'
.venv/bin/python -m unittest discover -s tests -v
```

## 参考

- [Ollama Chat API](https://docs.ollama.com/api/chat)
- [Ollama Structured Outputs](https://docs.ollama.com/capabilities/structured-outputs)
- [pdfplumber](https://github.com/jsvine/pdfplumber)
- [Playwright Downloads](https://playwright.dev/python/docs/downloads)
- [arXiv API](https://info.arxiv.org/help/api/user-manual.html)
