# dev ワークフローのゲートとコミット

dev ワークフローの「どこで何を根拠に分岐し、どこで誰がコミットするか」を、コードを根拠に整理した解説です。仕様（機能仕様の各章）ではなく、実装を読み解くための資料です。

## この文書が対象とするコード

ゲートとコミットの仕組みは、マージ前の PR の積み重ねで変わっています。この文書は、次の 2 つの先端のコミットを読んで書きました。行番号はすべてこのコミットでの値です。

| リポジトリ | 対象のコミット | 内容 |
|---|---|---|
| vuoi-config（`~/.config/vuoi`） | `a75bd6d`（PR #44 の先端） | #40 工程ラベル → #41 観点の規模による絞り込み → #42 skipped → #43 未実施の記録 → #44 途中コミットの範囲。#40〜#44 は main に未マージで、順に積み重なっている |
| chevuoi | `cbe5b15`（PR #51 の先端） | #50 工程の進み具合 → #51 コマンドの受け渡しと skipped の返却。どちらも main に未マージ |

以下、vuoi-config のファイルは `workflows/dev/...`、chevuoi のファイルは `src/...` と書きます。main だけを読むと、`record_baseline`・`perspective_scope`・`skipped`・`commit_own_changes` は見つかりません（main の `git_ops.py` には、作業ツリーの全変更をコミットする `_commit_all` しかありません）。

## 要点

- **ゲートは 6 種類あり、どれも終了コードか git の結果だけで合否を決めます。** テストゲート（`test_gate`）・差分ゲート（`diff_gate`）・観点別テストのゲート（`<観点>__gate`）・網羅確認（`coverage_gate`）・ミューテーションテスト（`mutation_gate`）・再現テスト（`red_gate`）です。観点の選択（`perspective_scope`）と再現テストの改変の確認（`repro_tamper_check`）も、LLM を使わない決定的なノードです。
- **落ちたときの扱いはゲートごとに違います。** テストゲートと網羅確認は上限（`max_test_rounds`、既定 2）に達すると `blocked` で終わります。ミューテーションテストは上限に達しても止めず、残りを指摘対応へ渡します。再現テストは上限に達すると「一部未確認（partial）」として先へ進みます。
- **コマンドが未登録のゲートは、止めずに飛ばします。** 飛ばした事実は各フェーズの状態（`*_status`）に `skipped` として残り、要約の時点で `phases/skipped.py` が state の `skipped` 一覧にまとめます。ホストはそれを要約の本文とは別の欄で返します。テストゲートだけは例外で、コマンドが未設定なら飛ばさずに `blocked` で止めます。
- **ワークフロー自身が積むコミットは 2 つだけです。** 実装のスナップショット（`mutation_snapshot`）と、再現テストの証跡（`red_gate` の中）です。どちらも `commit_own_changes` を通し、開始時点の変更（`record_baseline` が記録したパス）を除いてコミットします。開始時点の変更を記録できなかった回は、どちらもコミットしません。
- **残りのコミット・push・PR 作成はホストの責務です。** ただしホストがコミットするのはカード経由の実行（`vuoi run`）だけで、`vuoi exec` と MCP の `start` はコミットも PR 作成もしません。

## 全体像

工程のつながりと、ゲート・コミットの位置を図にします。六角形が決定的なゲート、四角が Claude を呼ぶノード、円柱がコミットを積む場所です。観点別テストは観点の数だけ同じ形を繰り返すので、1 つにまとめて描いています。

```mermaid
flowchart TD
  start([開始]) --> RB[/record_baseline<br>開始時点の変更を記録/]
  RB --> PI[plan_implement<br>設計と実装]
  PI -->|blocked| END1([終了: blocked])
  PI --> TG{{test_gate}}
  TG -->|失敗・上限未満| FIX[fix] --> TG
  TG -->|失敗・上限到達| GU[give_up] --> END2([終了: blocked])
  TG -->|"通過（stage が空）"| DG{{diff_gate}}
  TG -->|"通過（stage = reviewed）"| RTC{{repro_tamper_check}}
  DG -->|差分なし| SUM[summarize]
  DG -->|差分あり| PS{{perspective_scope<br>変更の規模で観点を選ぶ}}

  subgraph PERS [観点別テスト（観点ごとに繰り返す）]
    W[write<br>設計表とテスト] -->|"該当しない・省略・未実施"| NEXT((次の観点))
    W -->|該当する| PG{{gate}}
    PG -->|失敗| PF[fix] --> PG
    PG -->|"通過（written）"| PR[review<br>新規セッション] --> PA[apply] --> PG
    PG -->|"通過（applied）"| NEXT
  end

  PS --> W
  PG -->|失敗・上限到達| GU
  NEXT --> CG{{coverage_gate}}
  CG -->|"通過・未登録"| MG{{mutation_gate}}
  CG -->|不足・上限未満| CF[coverage_fill] --> CT{{coverage_tests}}
  CT -->|通過| CG
  CT -->|失敗| CX[coverage_fix] --> CT
  CT -->|失敗・上限到達| GU
  CG -->|不足・上限到達| CGU[coverage_give_up] --> END3([終了: blocked])
  MG -->|"生存なし・未登録・実行エラー・上限到達"| SNAP[(mutation_snapshot<br>コミット 1: 実装のスナップショット)]
  MG -->|生存あり・上限未満| MF[mutation_fill] --> MT{{mutation_tests}}
  MT -->|通過| MG
  MT -->|失敗| MX[mutation_fix] --> MT
  MT -->|失敗・上限到達| GU
  SNAP --> TSR[test_self_review<br>新規セッション] --> CR["code_review<br>/code-review"] --> RR[review_repro<br>振り分けと再現テスト]
  RR -->|再現テストなし| AR[apply_review<br>指摘対応]
  RR -->|再現テストあり| RG{{red_gate}}
  RG -->|"確かめられないものあり・上限未満"| RR
  RG -->|"確定（confirmed / partial / skipped）"| EV[(コミット 2: 再現テストの証跡<br>条件つき)]
  EV --> AR
  AR -->|"stage = reviewed"| TG
  RTC --> SUM --> END4([終了: 要約と skipped を返す])
  END4 -.-> HOST[(ホスト: コミット・push・PR 作成<br>カード経由の実行のみ)]
```

図の根拠は `workflows/dev/workflow.py:183-288`（`build` のエッジ）と、観点別テストの `workflows/dev/phases/perspective.py:601-645`（`after_write`・`after_gate` とエッジ）です。`mutation_check = false` の場合は、網羅確認のあとに `mutation_gate` と `mutation_snapshot` を通らず、`test_self_review` へ直接進みます（`workflow.py:138` の `after_coverage`）。このとき実装のスナップショットは積まれません。

同じグラフから自動生成した図が vuoi-config の `docs/workflows/dev.md` にあります。そちらはノードとエッジを機械的に並べたもので、この図はゲートとコミットの位置が分かるように書き直したものです。

## ゲートに共通する仕組み

### State と回数の数え方

全ノードは 1 つの State（`workflows/dev/state.py`）を読み書きします。ゲートの判定に関わる主なキーは次のとおりです。

| キー | 意味 | 誰が書くか |
|---|---|---|
| `test_output` | 直近のテストの失敗出力。空なら通過 | `test_gate` |
| `test_rounds` | テストゲートで失敗した回数 | `test_gate` が加算し、工程の切り替わりで 0 に戻す |
| `stage` | `""` = 実装直後、`"reviewed"` = レビュー対応後（レビューを飛ばした回も含む） | `diff_gate`（差分なし）・`apply_review` |
| `blocked` | 空でなければ撤退理由 | 各ノード |
| `coverage_status` / `mutation_status` / `repro_status` | 各フェーズの結果。`skipped` はコマンド未登録 | 各ゲート |
| `baseline_changes` | 開始時点で変更されていたパス。`None` は記録できなかった | `record_baseline` |
| `skipped` | 飛ばした工程の一覧 | `summarize` |

上限はすべて `max_test_rounds`（`workflows/dev/workflow.toml:11`、既定 2）を共有し、判定はどれも「回数 `>=` 上限」です。既定の 2 では次の動きになります。

- テストゲート: 1 回目の失敗で `fix` を 1 回挟み、2 回目の失敗で撤退します。
- 網羅確認・ミューテーションテスト: 測定は最大 2 回、テストを補う回は 1 回です（`mutation.py:105-106` のコメントにも明記されています）。
- 再現テスト: 確認は最大 2 回、書き直しは 1 回です。

`test_rounds` を 0 に戻す場所は、観点の `write`・`apply`、`coverage_fill`、`mutation_fill`、`apply_review` です。工程ごとに試行回数を仕切り直すためです。

### blocked の伝わり方

Claude を呼ぶノードは `env.run_claude`（`workflows/dev/env.py`）を通します。runner が失敗すると `{"blocked": "runner 失敗: ..."}` を返し、直後の条件分岐が `blocked` を見て `END` へ進めます。ゲートが自分で `blocked` を立てるのは、テストゲートのコマンド未設定と、上限到達時の `give_up` / `coverage_give_up` だけです。

例外として、テストのセルフレビュー・`/code-review`・観点のレビューは、失敗しても `blocked` にしません。「実行できなかった」という文字列を state に入れて先へ進みます（`phases/review.py:69-72`、`:92-94`、`phases/perspective.py:562-577`）。

### コマンドの実行

ゲートはどれも `gates._run_command`（`gates.py:103`）か、その薄い包みの `_run_test_command`（`gates.py:95`）でコマンドを実行します。タイムアウトと起動失敗は例外にせず、終了コード `None` の失敗として返します。例外がノードの外へ漏れると、ホストがカード単位のエラーとして終わらせ、修正の試行も撤退理由の記録も行われないためです（`gates.py:113-116` の docstring）。

## ゲートごとの説明

### テストゲート（test_gate / fix / give_up）

プロジェクトのテストコマンドを順に実行し、すべて終了コード 0 なら通過とするゲートです。`gates.make_test_gate`（`gates.py:166`）が作り、同じ関数から 4 か所のゲートを作っています。

| 置き場所 | 追加で実行するコマンド | 根拠 |
|---|---|---|
| `test_gate`（実装直後とレビュー対応後） | `stage == "reviewed"` のときだけ、観点に必要なコマンド（E2E など） | `workflow.py` の `test_gate` ノード |
| `<観点>__gate` | その観点に必要なコマンド（あれば） | `perspective.py` の `command_gates` |
| `coverage_tests` / `mutation_tests` | 観点に必要なコマンドすべて | `workflow.py` の `coverage_tests`・`mutation_tests` ノード |

| 項目 | 内容 |
|---|---|
| 入力 | `ctx.project.test_commands`（config.toml の `[projects.<tag>].test_commands`）と追加のコマンド、`test_timeout_sec`（既定 1800 秒） |
| 判定の条件 | コマンドを順に実行し、最初に非 0（タイムアウト・起動失敗を含む）になった時点で失敗（`gates.py:192-201`） |
| 通ったとき | `test_output` を空にする。`after_test`（`gates.py:207-217`）は、`stage` が空なら `passed`（→ `diff_gate`）、`"reviewed"` なら `reviewed`（→ `repro_tamper_check` → `summarize`）を返す |
| 落ちたとき | `test_rounds` を 1 増やし、失敗出力（末尾 8000 文字）を `test_output` に入れる。上限未満なら `fix` へ、上限に達したら `give_up` へ進む。`give_up`（`gates.py:220-227`）は「テストが N 回連続で失敗」と出力の先頭 500 文字を `blocked` に入れて終わる |
| 飛ばしたとき | 飛ばさない。`test_commands` が未設定なら、通過扱いにせず `blocked` で止める（`gates.py:184-190`）。「ゲートを通ったように見える PR を出さない」ため |

`fix`（`phases/implement.py:61`）は Claude にテストの失敗を直させるノードです。期待値・アサーションの書き換え、skip の追加を禁止し、通せないなら報告に切り替えさせます。テストが通ったかどうかは `fix` の報告では判断せず、必ず `test_gate` に戻して再実行します（`workflow.py` の `g.add_edge("fix", "test_gate")`）。

### 差分ゲート（diff_gate と has_changes）

レビュー対象の差分があるかを確かめるゲートです（`gates.py:230-253`）。

| 項目 | 内容 |
|---|---|
| 入力 | `ctx.has_changes()`。ホストが束縛した判定関数を呼ぶ |
| 判定の条件 | `has_changes()` が真なら差分あり |
| 通ったとき | 何も書かずに `perspective_scope` へ進む（`workflow.py:204-213`） |
| 落ちたとき（差分なし） | `_skip_review`（`gates.py:155`）で `stage = "reviewed"` にし、`review`・`test_review`・`mutation` に `NO_DIFF_REASON` を入れて `summarize` へ進む。観点別テスト・網羅確認・ミューテーションテスト・レビューをすべて飛ばす |
| 飛ばしたとき | 飛ばさない。判定できない場合はホスト側の例外がそのまま伝わる |

ワークフローは git を自分で叩かず、判定を `has_changes()` に一本化しています。ホストが「変更なし」として PR を作らない条件と、レビューを飛ばす条件をずらさないためです。差分ゼロの回に `/code-review` を走らせると、直前にマージされた他人の PR（`git diff HEAD~1`）を読んで無関係な指摘を返す、という問題が背景にあります（`gates.py:234-239` の docstring）。

`has_changes()` の中身は、実行の経路によって違います。

| 経路 | 判定 | 根拠 |
|---|---|---|
| カード経由（`vuoi run`） | 未コミットの変更があるか、またはベースブランチとの差分（`rev-list --count --right-only <base>...HEAD`）が 1 以上か | `src/chevuoi/application/usecases/process_card_usecase.py:172`、`src/chevuoi/infrastructure/git/git_worktree_manager.py:133-153` |
| `vuoi exec` / MCP の `start` | `git status --porcelain --untracked-files=all` が空でないか。コミット済みの差分は数えない | `src/chevuoi/application/usecases/exec_usecase.py:115` |
| ホストの束縛外（`vuoi workflow run` など） | 警告を出して常に真 | `src/vuoi_sdk/__init__.py:213-233` |

exec の経路では、開始前からユーザーの未コミットの変更があると、`has_changes()` は常に真になります。この場合 `diff_gate` はレビューを飛ばしません。`docs/spec/cli.md` はこれを「レビューが 1 回余分に走るだけなので許容する」と明記しています。

`diff_gate` で止めた回は、`skipped` に「観点別テスト・網羅確認・ミューテーションテスト・レビュー: 差分が無いため実施していない」の 1 行だけが入ります（`phases/skipped.py:33-35`）。`review` の値が `NO_DIFF_REASON` かどうかで、この回を見分けています。

### 観点の選択（perspective_scope）

ゲートではありませんが、観点別テストのどの観点を行うかを決める決定的なノードです（`perspective.py:287-309`、PR #41 で追加）。

| 項目 | 内容 |
|---|---|
| 入力 | 設定 `perspective_scale`（`workflow.toml:46-49`）。ベースブランチ（`origin/HEAD`・`origin/main`・`main`・`origin/master`・`master` の順に、merge-base を取れた最初のもの）からの、テスト以外の変更行数 |
| 判定の条件 | 変更行数を上から順に段の `max_lines` と比べ、最初に収まった段の観点だけを行う（`select_perspectives`、`perspective.py:270`）。既定では 50 行以下なら組み合わせと例外、300 行以下なら境界値を足し、それを超えたら 6 観点すべて |
| 結果 | `perspective_selected`（行う観点名のリスト）と `perspective_scale`（判断の説明）を state に入れる |
| 絞らないとき | 段が未設定・観点が無い・行数を測れない・どの段も超える、のいずれかなら `None`（すべて行う）。測れないときに絞らないのは安全側に倒すため |

行数は `measure_change_lines`（`perspective.py:228`）が `git diff --numstat` と追跡外ファイルの行数から数えます。テストのファイル（`tests/`・`test_*.py`・`*_test.*` など）と `test_design_dir` 配下は数えません。テストを足すほど観点が増える、という循環を避けるためです。

### 観点別テストのゲート（<観点>__write / gate / review / apply）

観点ごとに「作成 → ゲート → レビュー → 対応 → ゲート」を回すフェーズです（`perspective.py:468-646`）。分岐の起点は `write` で、ゲートの合否は `gate_step` が決めます。

`write` は Claude を呼ぶ前に、次の 2 つを決定的に確かめます（`perspective.py:506-526`）。

1. `perspective_selected` に含まれない観点は、Claude を呼ばずに「省略」と記録して次の観点へ進む
2. 観点がコマンドを必要とし（定義ファイルの先頭に `<!-- vuoi-commands: e2e_commands -->` がある）、対象プロジェクトのコマンドが未登録なら、Claude を呼ばずに「該当しない（〜未登録のため実行できない）」と記録して次へ進む

Claude を呼んだあとは、出力の `vuoi-perspective` ブロックを正規表現で読み、分岐を決めます（`parse_verdict`・`parse_executed`、`perspective.py:312-341`）。

| 出力 | 記録（`perspective_log`） | 行き先 |
|---|---|---|
| `applies: no` | 該当しない（理由） | 次の観点 |
| `applies: yes`、`executed: no` | 未実施（テストを実行できなかった: 理由） | 次の観点 |
| `applies: yes`（`executed` が yes または無い） | この時点では記録しない | `gate` |
| ブロックが無い・`applies` が読めない | 「該当する」とみなす | `gate` |

ブロックが読めないときに「該当する」とみなすのは、読み違えてゲートとレビューを丸ごと飛ばすのを防ぐためです。

`gate_step`（`perspective.py:588-599`）の表は次のとおりです。

| 項目 | 内容 |
|---|---|
| 入力 | プロジェクトのテストコマンドと、その観点に必要なコマンド |
| 判定の条件 | `test_gate` と同じ |
| 通ったとき | `perspective_stage` が `written` なら `review` へ、`applied` なら「実施（レビュー済み / レビュー未実施）」と記録して次の観点へ（`after_gate`、`perspective.py:606-614`） |
| 落ちたとき | 上限未満なら観点の `fix` へ、上限に達したら共通の `give_up` へ進み、`blocked` で終わる |
| 飛ばしたとき | 観点ごと飛ばす（上の「省略」「該当しない」「未実施」）。ゲートだけを飛ばす経路は無い |

「実施」の記録は、指摘対応後のゲートを通過した時点で書きます（PR #43）。対応の直後に書くと、そのあとのゲートで落ち続けて撤退した観点まで「実施」になってしまうためです。

### 網羅確認（coverage_gate）

新規コードの分岐網羅を、コマンドの終了コードで判定するゲートです（`phases/coverage.py:46-84`）。

| 項目 | 内容 |
|---|---|
| 入力 | `coverage_commands`（タグ → コマンド。config.toml の `[workflow_defaults.coverage_commands]`、または exec の `--workflow-command coverage=...`）。環境変数 `VUOI_COVERAGE_DIR` に worktree の外の一時ディレクトリを渡す |
| 判定の条件 | 終了コード 0 なら通過。基準（新規コードの分岐 100%）はコマンド側の `diff-cover --fail-under=100` が表す |
| 通ったとき | `coverage_status = "passed"`。ミューテーションテスト（無効なら `test_self_review`）へ |
| 落ちたとき | `coverage_rounds` を 1 増やす。上限未満なら `coverage_fill`（Claude が仕様から導いたテストを補う）→ `coverage_tests`（テストゲート）→ もう一度 `coverage_gate`。上限に達したら `coverage_give_up` が `blocked` で終える |
| 飛ばしたとき | コマンドが未登録なら `coverage_status = "skipped"` にして、通過と同じ行き先へ進む。`skipped` に「網羅確認: coverage_commands に <tag> のコマンドが未登録」が入る |

網羅確認では、タイムアウトや起動失敗も「不足」と同じ扱いになります。`_run_test_command` が真偽値しか返さないためで、ミューテーションテストのように「実行できなかった」を区別していません。

### ミューテーションテスト（mutation_gate）

テストが仕様の破れを検出できるかを、mutmut などのツールで確かめるゲートです（`phases/mutation.py:68-111`）。

| 項目 | 内容 |
|---|---|
| 入力 | `mutation_commands`（タグ → コマンド）、`mutation_timeout_sec`（既定 3600 秒）。環境変数 `VUOI_MUTATION_DIR` に一時ディレクトリを渡す |
| 判定の条件 | 終了コードで 3 通りに分ける。0 = 生存なし、1 = 生存あり、それ以外・打ち切り = 実行エラー |
| 通ったとき（0） | `mutation_status = "passed"` → `mutation_snapshot` |
| 落ちたとき（1） | `mutation_rounds` を 1 増やす。上限未満なら `mutation_fill` → `mutation_tests` → もう一度 `mutation_gate`。上限に達しても止めず、`mutation_snapshot` へ進み、残った生存ミュータントを `apply_review` へ渡す（`mutation_report_section`） |
| 実行エラー | `mutation_status = "error"`。テストを補っても直らないので、補わせずに `mutation_snapshot` へ |
| 飛ばしたとき | コマンドが未登録なら `mutation_status = "skipped"` → `mutation_snapshot`。設定 `mutation_check = false` なら、ゲートもスナップショットも通らない |

上限に達しても `blocked` にしないのは、等価ミュータント（振る舞いが変わらない変異）をテストで倒せないためです。止めると先へ進めなくなります。

`skipped` には、未登録なら「コマンドが未登録」、無効なら「設定 mutation_check が false」、実行エラーなら「確認できていない」とその理由が入ります（`skipped.py:49-57`）。上限まで生存が残った `survived` は、確認はしたので `skipped` に入りません。

### 再現テスト（review_repro / red_gate / repro_tamper_check）

レビューで見つかった挙動の不具合について、直す前に「修正前に落ちる再現テスト」を書かせ、本当に落ちることを確かめるフェーズです（`phases/repro.py`）。

`review_repro`（`repro.py:117-175`）は Claude が 2 系統のレビューの指摘を振り分け、挙動の不具合にだけ再現テストを書きます。テスト ID は `vuoi-repro` ブロックで報告させ、`parse_repro_ids` が読みます。ID が 1 つも無ければ `red_gate` を通らず `apply_review` へ進みます（`after_review_repro`、`repro.py:178-181`）。

`red_gate`（`repro.py:184-241`）の表は次のとおりです。

| 項目 | 内容 |
|---|---|
| 入力 | `repro_commands`（タグ → `{tests}` を含むコマンド）、テスト ID の一覧 |
| 判定の条件 | ID ごとにコマンドを実行する。終了コード 1（pytest の「テストが失敗した」）だけを「落ちた（再現できた）」とみなす。0 は「修正前なのに通った」、それ以外（収集エラーなど）は「テストが走らなかった」として問題に数える |
| 通ったとき（すべて落ちた） | `repro_status = "confirmed"`。条件を満たせば証跡コミットを積み（後述）、`apply_review` へ |
| 落ちたとき（問題がある） | 上限未満なら `repro_feedback` に問題を入れ、`review_repro` に書き直させる。上限に達したら `repro_status = "partial"` とし、確かめられたものだけで証跡コミットを積んで `apply_review` へ |
| 飛ばしたとき | コマンドが未登録なら `repro_status = "skipped"` で、回数も数えずコミットもせず `apply_review` へ。`skipped` に「再現テストが修正前に落ちることの確認: repro_commands に <tag> のコマンドが未登録」が入る |

`red_gate` は `blocked` を立てません。確かめられなかった再現テストは、要約に「確かめられなかったもの」として書かせます（`repro_lines`）。

`repro_tamper_check`（`repro.py:297-310`）は、要約の直前に証跡コミットと作業ツリーを `git diff --name-only` で比べ、再現テストのファイルが書き換えられていないかを調べます。分岐はせず、書き換えがあれば要約に「注意」として書かせるだけです。修正の過程で、通すために再現テストを弱める失敗を見えるようにするためです。

### 飛ばした工程の一覧（skipped）

`skipped_steps`（`phases/skipped.py:22-66`）は、要約の時点で各フェーズの状態と観点の実施状況から、飛ばした工程の一覧を決定的に作ります（PR #42）。`summarize` が state の `skipped` に入れ、ホストは `_to_skipped`（`src/chevuoi/infrastructure/workflows/langgraph_executor.py:101`）で読み、exec の JSON と MCP の `status` で要約とは別の欄として返します。

| 一覧に入るもの | 一覧に入らないもの |
|---|---|
| 差分ゲートで止めた回（1 行にまとめる） | LLM が「該当しない」と判断した観点（判断であって飛ばしたわけではない） |
| 設定 `perspectives` が空 | ミューテーションテストで上限まで生存が残った回（確認はした） |
| 観点の「省略」「未実施」「コマンド未登録」 | 再現テストを 1 件も書かなかった回 |
| 網羅確認の `skipped` と、`passed` 以外 | 観点のレビュー・テストのセルフレビュー・`/code-review` を実行できなかった回 |
| ミューテーションテストの無効・`skipped`・実行エラー | |
| 再現テストの `skipped` と `partial` | |

`blocked` で終わった回は `summarize` を通らないので、`skipped` は空のままです。

## コミットの分担

### 誰がいつコミットするか

| コミット | 誰が | いつ | 対象 | フック |
|---|---|---|---|---|
| 実装のスナップショット | ワークフロー（`mutation_snapshot`） | ミューテーションテストのあと、レビューの前 | 開始時点の変更を除く、ワークフローの変更すべて | 通す |
| 再現テストの証跡 | ワークフロー（`red_gate`） | 再現テストが落ちることを確かめた直後、修正の前 | 同上 | 通さない（`--no-verify`） |
| 残りの変更 | ホスト（`GhPullRequestPublisher.publish`） | ワークフローが終わったあと、カード経由・`outcome = "pr"`・`blocked` なし・差分あり のとき | `git add -A` で作業ツリーのすべて | 通す |

ワークフローがコミットするのは、再現テストの証跡を「実装をコミット済みの状態に、再現テストだけを足したコミット」として履歴に残すためです。そのために、先に実装をスナップショットとして切り出します（`mutation.py:30-33` の docstring）。

### 開始時点の変更を除外する仕組み（record_baseline と commit_own_changes）

PR #44 で、ワークフローのコミットにユーザーの変更を混ぜない仕組みが入りました。

1. **記録する。** 最初のノード `record_baseline`（`phases/implement.py:17-33`）が、`git status --porcelain=v1 -z --untracked-files=all` で変更されているパスを集め、`baseline_changes` に入れます（`git_ops.changed_paths`、`git_ops.py:40-58`）。リネームは新旧の両方を記録します。git が失敗したら `None` を入れます。
2. **差し引く。** コミットの直前に、その時点の変更パスから `baseline_changes` を差し引いたものを対象にします（`git_ops.commit_own_changes`、`git_ops.py:61-107`）。開始前から変更があったファイルをワークフローも変えた場合は、ユーザーの変更と切り分けられないので対象外とし、未コミットのまま残します。
3. **パスを限ってコミットする。** `git add -A -- <パス>` と `git commit -- <パス>` で対象のパスだけをコミットします。ユーザーが開始前にステージしていた変更を、インデックスごと巻き込まないためです。パスは `:(literal)` を付けて渡し、`*` や `[` をパターンとして解釈させません。
4. **記録できなければコミットしない。** `baseline_changes` が `None` なら `BASELINE_UNKNOWN` を返し、コミットしません。

`commit_own_changes` の結果は 4 種類です。

| 結果 | 意味 |
|---|---|
| `committed` | コミットした |
| `no_changes` | 対象の変更が無いのでコミットしていない（空コミットを残さない） |
| `git_failed` | git が失敗した。`no_changes` と区別するのは、コミットできていないのに「無かった」と読み違えないため |
| `baseline_unknown` | 開始時点の変更を記録できなかったのでコミットしていない |

### 実装のスナップショット（mutation_snapshot）

`mutation_snapshot`（`mutation.py:194-212`）は、レビューの前に実装の成果（補ったテストを含む）をコミットします。失敗しても止めず、警告をログに残すだけです。コミットできなければ作業ツリーが未コミットのまま残り、再現テストの証跡が積まれないだけで済みます。

コミットの表題は `_snapshot_message`（`mutation.py:162-182`）が決めます。カードから来た実行（入力に `タイトル:` の行がある）ならカード名を使い、それ以外（MCP の `start` などのブリーフ）なら「実装のスナップショット: <最初のファイル> ほか N 件」とします。ブリーフの見出し（「# 目的」など）を表題にしないための処理です（PR #44）。

### 再現テストの証跡コミット（red_gate の中）

証跡コミットを積む条件は、`red_gate` で確かめられた再現テストが 1 つ以上あり、かつ `repro_clean_base` が真であることです（`repro.py:224-238`）。

`repro_clean_base` は `review_repro` の初回、Claude を呼ぶ前に決まります（`repro.py:142-145`）。開始時点の変更を除いたワークフローの変更が 1 つも無い、つまり実装がスナップショットでコミット済みのときだけ真になります。スナップショットに失敗した回、`mutation_check = false` でスナップショットを積まない回、開始時点の変更を記録できなかった回は偽になり、証跡コミットは積みません。

証跡コミットは `--no-verify` で積みます。落ちるテストをコミットする工程なので、テストを走らせる pre-commit フックに拒まれるためです。コミットできたら短縮 SHA を `repro_commit` に入れ、`repro_tamper_check` と要約で使います。

### ホストの終端処理

ホストのコミット・PR 作成は、カード経由の実行だけで行います。

| 経路 | 終端処理 | 根拠 |
|---|---|---|
| カード経由（`vuoi run`） | `blocked` ならコメントだけ。`outcome = "pr"` で差分ありなら `git add -A` → `git commit`（表題はカード名、本文は要約）→ `git push` → `gh pr create`（既存の PR があれば再利用） | `process_card_usecase.py:191-215`、`gh_pull_request_publisher.py:17-38` |
| `vuoi exec` / MCP の `start` | コミットも PR 作成もしない。結果の `changed_files`（実行後の `git status --porcelain`）と `changed_before`（開始時点の同じもの）を返し、呼び出し元が決める | `exec_usecase.py`、`exec_run_usecase.py:134` |

カード経由では、ワークフローが積んだコミットもホストの `has_changes` が「ベースブランチとの差分」として数えるので、成果は失われません。`blocked` で終わった回は、それまでに積んだスナップショットや証跡のコミットが worktree のブランチに残り、push はされません。

exec / MCP の経路では、ワークフローが積んだコミットは今の作業ツリーのブランチに残ります。コミット済みのファイルは `changed_files` に現れないので、結果の JSON だけを見るとワークフローが変えたファイルの一部が見えません。

`changed_before`（ホスト側）と `baseline_changes`（ワークフロー側）は、どちらも「開始時点の未コミットの変更」ですが、別々に実装されています。前者は `git status --porcelain` の各行（状態の記号つき）、後者は `-z` で読んだパスの一覧です。

## フロー制御に LLM を使わない原則の守られ方

README の基本原則 1 は「『次に何をするか』『合格か不合格か』は必ず決定的なルールで判断する」です。dev ワークフローでは、分岐ごとに次の材料で判断しています。

| 分岐 | 判断の材料 | LLM の関与 |
|---|---|---|
| `test_gate` / 観点の `gate` / `coverage_tests` / `mutation_tests` | テストコマンドの終了コード | なし |
| `fix` を挟むか撤退するか | `test_rounds` と `max_test_rounds` | なし |
| `diff_gate` | ホストの `has_changes()`（git） | なし |
| `perspective_scope` | git から数えた変更行数と設定の段 | なし |
| 観点の `write` のあと | `vuoi-perspective` ブロックの `applies` / `executed` を正規表現で読む | 該当するか・実行できたかは LLM の判断。読めないときは安全側（該当する）に倒す |
| `coverage_gate` | コマンドの終了コード | なし |
| `mutation_gate` | コマンドの終了コード（0 / 1 / それ以外） | なし |
| `review_repro` のあと | `vuoi-repro` ブロックにテスト ID があるか | どの指摘を不具合として再現テストを書くかは LLM の振り分け |
| `red_gate` | テスト ID ごとの終了コード（1 だけを再現とみなす） | なし |
| `repro_tamper_check` | git の差分 | なし（分岐もしない） |
| 各 Claude ノードのあと | `blocked` の有無（runner の失敗） | なし |
| ホストの終端処理 | `outcome` × 差分の有無 × `blocked` の有無 | なし |

LLM に任せているのは成果物と判断の材料（テスト・振り分け・該当するかの申告）で、それを読む側の分岐は決定的です。テストが通ったかを LLM の報告で判断する箇所はありません。`fix`・`apply_review`・`coverage_fill`・`mutation_fill` のあとは、必ずコマンドを再実行するゲートに戻します。

一方で、観点の `applies` と `review_repro` の振り分けは、LLM の判断が行き先を左右します。前者は後段のテストのセルフレビューで「該当しない」の妥当性を確かめさせ、後者は `red_gate` で再現テストが本当に落ちるかを機械的に検算しています。

## 仕様とコードの食い違い・気になる点

どちらが正しいかはこの文書では決めません。確認していただきたい点として挙げます。

1. **ワークフローがコミットするかどうか。** `docs/spec/workflow-engine.md` の「ワークフローが返すもの・ホストが行う終端処理」は「ワークフローは……コミット・PR 作成・カード移動は行いません」と書いています。dev ワークフローは実装のスナップショットと再現テストの証跡をコミットします。`workflow.py:7-10` の docstring はこれを例外として明記していますが、仕様の側に例外の記述はありません。MCP の説明文（`src/chevuoi/interfaces/mcp/server.py` の `INSTRUCTIONS`）の「変更は作業ツリーに未コミットで残る」も、dev ワークフローを使った実行では成り立ちません。
2. **`has_changes()` がコミット済みの差分を含むか。** `docs/spec/workflow-engine.md` の `has_changes()` の説明と `src/vuoi_sdk/__init__.py:213` の docstring は「ベースブランチとの差分＝コミット済みの成果も含む」と書いています。exec / MCP の経路の判定（`exec_usecase.py:115`）は未コミットの変更だけを見ます。`docs/spec/cli.md` は exec の判定を正しく説明しているので、仕様書どうしで記述が分かれている状態です。`workflow.py:9-10` の「ホストはベースブランチとの差分も成果として数える」も、カード経由の実行にだけ当てはまります。
3. **`docs/spec/gate-review.md` のレビューの仕組みが実装に無い。** 所見の形式（`blocker` / `major` / `minor`）、合否の判定ルール、所見の凍結、所見の機械検証、発振検知、`needs_human` での終了のいずれも、dev ワークフローにも chevuoi の `src/` にも見当たりません。dev ワークフローのレビューは 1 周だけで、指摘の振り分けは `review_repro` の Claude が行います。また同じ章の「実行ログは試行ごとに保存」に対し、dev ワークフローは直近の失敗出力（`test_output`）だけを保持します。タイムアウト 30 分は `test_timeout_sec = 1800` と一致します。
4. **`max_test_rounds` の意味。** `workflow.toml:11` のコメントは「同じゲートで連続失敗を許す回数（超えたら blocked で終了）」です。コードの判定は `test_rounds >= max_rounds`（`gates.py:213`）なので、既定の 2 では 2 回目の失敗で撤退します。「超えたら」と読むと 3 回目で撤退するように読めます。
5. **`apply_review` のプロンプトの記述。** `phases/review.py:124` は「テストはこの後ホストが再実行する」と Claude に伝えています。実際に再実行するのはワークフローの `test_gate` です。
6. **README の「唯一の例外は入口の triage」。** 前節のとおり、観点の `applies` と `review_repro` の振り分けは LLM の判断が行き先を決めます。「LLM は分類候補を出力するだけ」の範囲に入ると読むか、例外が増えていると読むかは判断が必要です。
7. **レビューを実行できなかった回が `skipped` に入らない。** テストのセルフレビュー・`/code-review`・観点のレビューが失敗した回は、要約の本文には書かせますが、`skipped` の一覧には入りません（`skipped.py` が見ていない）。網羅確認などと同じく別の欄で目立たせるべきかは、設計の判断です。
8. **開始時点から変更があったファイルを、ワークフローも変えた場合。** そのファイルはスナップショットにも証跡にも入らず、未コミットで残ります。一方、`repro_clean_base` の判定（`own_changes`）もそのファイルを数えないので、証跡コミットは積まれます。このとき証跡コミットを取り出した状態と、`red_gate` が実際にテストを走らせた作業ツリーとは、そのファイルの分だけ食い違います。exec / MCP の経路で、ユーザーの変更があるファイルに実装が及んだときに起こりえます。
9. **変更の規模に開始時点の変更も数える。** `measure_change_lines` はベースブランチからの差分をすべて数えるので、exec / MCP の経路ではユーザーの未コミットの変更も規模に入ります。`baseline_changes` は差し引いていません。

## 理解度の確認

答えの根拠になるファイルを添えています。答えは折りたたんであります。

1. 実装直後の `test_gate` が 2 回続けて落ちたとき、`fix` は何回走り、ワークフローはどう終わりますか。`max_test_rounds` は既定の 2 とします。

<details><summary>答え</summary>

`fix` は 1 回だけ走ります。1 回目の失敗で `test_rounds = 1`（上限未満）なので `fix` へ、2 回目の失敗で `test_rounds = 2`（上限に到達）なので `give_up` へ進み、「テストが2回連続で失敗: …」を `blocked` に入れて終わります。根拠は `gates.py:207-227`。

</details>

2. 網羅確認のコマンドが未登録のプロジェクトと、ミューテーションテストのコマンドが終了コード 2 を返したプロジェクトでは、それぞれ何が `skipped` に入り、ワークフローはどこへ進みますか。

<details><summary>答え</summary>

網羅確認は `coverage_status = "skipped"` で通過と同じ行き先へ進み、`skipped` に「網羅確認: coverage_commands に <tag> のコマンドが未登録」が入ります。ミューテーションテストは終了コード 2 を実行エラーとみなし、`mutation_status = "error"` で `mutation_snapshot` へ進み、`skipped` に「ミューテーションテスト: 確認できていない（…）」が入ります。どちらも `blocked` にはなりません。根拠は `coverage.py:49-56`、`mutation.py:83-93`、`skipped.py:43-57`。

</details>

3. `vuoi exec` を、ユーザーが `README.md` を未コミットで編集した状態で起動しました。ワークフローは `src/a.py` を新規作成し、`README.md` にも追記しました。実装のスナップショットには何が入りますか。また、終了後の `changed_files` には何が出ますか。

<details><summary>答え</summary>

スナップショットには `src/a.py` だけが入ります。`README.md` は `baseline_changes` に含まれるので、ワークフローが追記しても対象外になり、未コミットのまま残ります。`changed_files` は実行後の `git status --porcelain` なので、`README.md` は出ますが、コミット済みの `src/a.py` は（その後さらに変更されない限り）出ません。根拠は `git_ops.py:61-107`、`exec_usecase.py`。

</details>

4. 再現テストの証跡コミットが積まれないのは、どのような場合ですか。3 つ以上挙げてください。

<details><summary>答え</summary>

再現テストを 1 件も書かなかった（`red_gate` を通らない）、`repro_commands` が未登録（`skipped`）、確かめられた再現テストが 0 件、`mutation_check = false` でスナップショットを積まない、スナップショットのコミットに失敗した（pre-commit フックの失敗を含む）、開始時点の変更を記録できなかった（`baseline_changes = None`）、証跡のコミット自体に git が失敗した、のいずれかです。根拠は `repro.py:142-145`、`repro.py:224-238`、`git_ops.py:84-85`。

</details>

5. 差分ゲートが「差分なし」と判定した回は、どのノードを通って終わりますか。そのとき `test_gate` を周回しない理由は何ですか。

<details><summary>答え</summary>

`diff_gate` → `summarize` → 終了です。`_skip_review` が `stage = "reviewed"` を入れるので、仮に `test_gate` へ戻っても `after_test` は `reviewed` を返し、レビューへは戻りません。また `summarize` の `skipped` には「差分が無いため実施していない」の 1 行だけが入ります。根拠は `gates.py:155-163`、`workflow.py:204-213`、`skipped.py:33-35`。

</details>

6. 観点「境界値」の `write` が `applies: yes`、`executed: no` を出力しました。この観点のゲートとレビューは走りますか。`perspective_log` と `skipped` には何が残りますか。

<details><summary>答え</summary>

どちらも走りません。`perspective_applies` が偽になり、次の観点へ進みます。`perspective_log` には「境界値…: 未実施（テストを実行できなかった: 理由）」が残り、`skipped` には「観点別テスト（…: 未実施（…））」が入ります。根拠は `perspective.py:542-553`、`skipped.py:19`、`skipped.py:39-41`。

</details>

7. 「フロー制御に LLM を使わない」原則のもとで、LLM の判断が行き先を左右する分岐はどこですか。それぞれ、判断の誤りをどう抑えていますか。

<details><summary>答え</summary>

観点の `write` のあとの分岐（`applies` / `executed`）と、`review_repro` のあとの分岐（再現テスト ID の有無）です。前者はブロックが読めないときに「該当する」へ倒し、「該当しない」の妥当性をテストのセルフレビューで確かめさせます。後者は `red_gate` で再現テストが本当に修正前に落ちるかを終了コードで検算し、`repro_tamper_check` で修正中の改変を検出します。

</details>
