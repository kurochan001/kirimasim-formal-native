# リファレンス

[English](reference.md) · [README](../README.ja.md) · [対応構文の一覧](supported-syntax.ja.md) · [用語集](glossary.ja.md) · [FAQ](faq.ja.md)

[呼び出し方](#呼び出し方) · [オプション](#オプション) · [終了値](#終了値) · [出力先のファイル](#出力先のファイル) · [report.json](#reportjson) · [induction.json](#inductionjson) · [k-induction.json](#k-inductionjson) · [invariant.json](#invariantjson) · [共通の項目](#共通の項目) · [スクリプトと CI で使う](#スクリプトと-ci-で使う)

コマンドの引数と、出力される JSON の項目をまとめます。使い方の説明は [README](../README.ja.md#実行方法)、どの検査を選ぶかは[証明の手引き](unbounded-proofs.ja.md)にあります。

## 呼び出し方

`kirimasim-formal-native` の後に、次の引数を続けます。

| 引数 | 検査 | 結果のファイル |
|---|---|---|
| `TOP DEPTH SOURCE.sv NEW_DIR` | 有界検査 | `report.json` |
| `--k-induct LABEL TOP K SOURCE.sv NEW_DIR` | k 帰納法 | `k-induction.json` |
| `--find-invariant LABEL TOP SOURCE.sv NEW_DIR` | 不変条件の探索 | `invariant.json` |
| `--induct LABEL TOP SOURCE.sv NEW_DIR` | 自分で書いた候補の検査 | `induction.json` |
| `--help`、`--version` | 使い方、版の表示 | なし |

| 引数の名前 | 値 |
|---|---|
| `TOP` | トップモジュールの名前 |
| `DEPTH` | サンプルの数。2〜256 |
| `K` | 続けて成り立つと仮定する観測の回数。1〜255 |
| `SOURCE.sv` | 検査するファイル。1 つだけ |
| `NEW_DIR` | 出力先。まだないディレクトリを指定する。親ディレクトリは先に作っておく |
| `LABEL` | プロパティの名前。子の中なら `u.ap_x` のように、トップからの相対名 |

## オプション

| オプション | 値 | 既定 | 使える検査 | 働き |
|---|---|---|---|---|
| `--profile` | なし | 付けない | 有界検査 | 目標ごとに探索時間とソルバーの仕事量を計測する。`--details` も有効になる |
| `--details` | なし | 付けない | 有界検査 | 理由、上限、信号表、版を `report.json` に加える |
| `--check-assumption` | ラベル | なし | すべて | 即時または並行の `assume` をアサーションとして検査する。同じサンプルのほかの目標も含めて、どの目標にもこの仮定は使わない。添字を含め、トップからの相対名で指定する |
| `--check-assumptions-below-top` | なし | 付けない | すべて | 子孫インスタンスの `assume` をすべて同様に検査する。トップ内の generate や名前付きブロックはトップに属する。`restrict` と `initial` ブロック内の検査は変えない |
| `--keep-assumption` | ラベル | なし | `--check-assumptions-below-top` と併用 | 指定した子孫の仮定を制約として残す。外部との約束や最初のサンプルの制約に使う。同じラベルの検査と維持は同時に指定できない |
| `--goals` | `cover` または `assert` | 両方 | 有界検査 | 種類で目標を選び、仮定を維持する。外す目標は `--skip` と同じ制限を受け、`skipped` に載る。`--skip` との併用も可。目標が残らない場合や、`cover` と `--antecedents` を併用した場合は入力エラー |
| `--skip` | ラベル | なし | すべて | このラベルの `assert` か `cover` を外す。検査器が対応していないアサーションなどに使う。複数あれば、その数だけ付ける。レポートの `skipped` に載り、判定には含まれない。仮定、`initial` ブロックの検査、`assert (a) else q <= 0;` のように設計を変え得るアサーションは外せない。ソースは変えないので、再生では外したものも動く |
| `--free` | 信号 | なし | すべて | この信号を、入力と同じように、サンプルごとに任意の値を取るものとして読む。わざと駆動元を付けていない信号に使う。付けなければ、そのような信号はエラーになる。名前は、メッセージ `undriven signal: u.pick` に出るとおりに書く。`w[7:5]` のようなビットや、配列の 1 要素のこともある。複数あれば、その数だけ付ける。レポートの `free` に載る。[FAQ の Q41](faq.ja.md#q41-どの項目でもどの値でも成り立つことはどう検査しますか) を参照 |
| `--stable` | 信号 | なし | すべて | トップの入力か[設計の内側の信号](faq.ja.md#設計の内側の信号を固定する)の値が、最初から最後まで変わらないものとして調べる。検査は、そのすべての値を対象にする。その信号を駆動している部分は、結果に影響しない。この信号でクロックを選べる。`u_cfg.mode` のようにパスで書く。interface のポートは `bus.sel` のように書く。アンパックド配列、クロック、駆動元が複数あるネットは指定できない。複数あれば、その数だけ付ける。レポートの `stable` に載る。[FAQ の Q43](faq.ja.md#q43-マルチプレクサーが選ぶクロックはどう扱われますか) を参照 |
| `--period` | `CLOCK=N` か `CLOCK=N@M` | なし | 候補の検査を除くすべて | クロックの周期 N を指定する。単位は何でもよく、範囲は 1〜1000000。M は立ち上がりエッジの時刻で、N より小さい値。2 つ以上のクロックに、1 つずつ付ける。M がなければ、クロックどうしのずれをすべて調べる。レポートの `periods` に載る。[FAQ の Q44](faq.ja.md#q44-クロックの周期はどう指定しますか) を参照 |
| `--antecedents` | なし | 付けない | 有界検査 | アサーションの前件が成り立つかも調べる。`--details` も有効になる。クロックが 1 つで、ゲートされたクロックのプロパティがない設計だけ |
| `--query-timeout-ms` | 1〜2147483647 | 3000 | すべて | ソルバーへの 1 問の上限（ミリ秒） |
| `--total-timeout-s` | 1〜2147483647 | なし | すべて | 起動からの上限（秒） |
| `--memory-limit-mb` | 1〜2147483647 | なし | すべて | Z3 が確保する量の上限（MiB） |
| `--k-induct` | ラベル | – | k 帰納法 | 繰り返すと、複数のアサーションをまとめて検査する |
| `--find-invariant` | ラベル | – | 不変条件の探索 | 繰り返すと、共通の不変条件を 1 つ探す |
| `--induct` | ラベル | – | 候補の検査 | `assert` か `cover` を 1 つ選ぶ |
| `--invariant` | 式 | 目標の否定 | 候補の検査 | レジスタだけを使う候補の式 |

- オプションはどの位置にも書けます。値は `--total-timeout-s 60` でも `--total-timeout-s=60` でも渡せます。
- `--` より後は、`-` で始まる語も位置の引数として読みます。
- 上限のオプションは、有界検査では `--details` も有効にします。ほかの検査の JSON には、いつも詳細が入ります。
- 同じオプションの繰り返しは、`--k-induct`、`--find-invariant`、`--check-assumption`、`--keep-assumption`、`--skip` に別のラベルを渡す場合、`--free` か `--stable` に別の信号を渡す場合、`--period` に別のクロックの周期を渡す場合だけ認めます。
- `--k-induct` と `--find-invariant` は、アサーションに変えた仮定をすべて証明の目標に加えます。同じラベルは1回だけ数えます。`--induct` は指定した1件だけを変えられます。仮定の検査と `--goals cover` の併用や、検査する仮定を `--skip` で外す指定は入力エラーです。

## 終了値

| 終了値 | 有界検査 | `--k-induct` | `--find-invariant` | `--induct` |
|---:|---|---|---|---|
| 0 | `BOUNDED_SAFE`、`COVERED` | `ALL_UNSAT` | `INVARIANT_FOUND` | `ALL_UNSAT` |
| 1 | `FAILED` | `BASE_FAILED` | `FAILED` | `CANDIDATE_REJECTED` |
| 2 | `INCONSISTENT` | `INCONSISTENT` | `INCONSISTENT` | `INCONSISTENT` |
| 4 | `INCONCLUSIVE` | `STEP_SAT`、`INCONCLUSIVE` | `INCONCLUSIVE` | `INCONCLUSIVE` |

どの検査でも、次の場合は判定がありません。

| 終わり方 | 意味 | 出力先 |
|---|---|---|
| 終了値 2 と `invalid or unsupported: …` | 引数、入力ファイル、構文の問題。ソースの問題なら、末尾に `(fifo.sv:24:17)` のような位置が付く | 作らない |
| 終了値 3 と `error: …` | 書き込みの失敗など、実行時の問題 | 残ることがある |
| シグナル | 外部から止められた。それまでの結果はレポートに残る（[Q31](faq.ja.md#q31-途中で止めたときやメモリーが足りないとき結果は残りますか)） | レポートがある |

判定は標準出力にも 1 行で表示します。

## 出力先のファイル

| ファイル | 作られる場合 | 内容 |
|---|---|---|
| `report.json`、`k-induction.json`、`invariant.json`、`induction.json` | 検査ごとに 1 つ | 判定と証拠。すべて書き終えてからこの名前になる |
| `initiation.smt2`、`closure.smt2`、`exclusion-0.smt2`、… | `--find-invariant` で不変条件を検査したとき | 3 つの検査の問い合わせ。`exclusion` はアサーションごとに 1 つ |
| `continuation.smt2` | 証明の検査で、どの状態からも合法に進めると示せたとき | 進めない状態を探す問い合わせ |
| `*.part` | 書いている途中で強制終了されたとき | 書きかけなので使わない |

`.smt2` はどれも、別のソルバーの答えが `unsat` なら一致です。

## report.json

`schema` は `kirimasim-formal/1` です。「詳細」と書いた項目は、`--details`、`--goals`、`--check-assumption` などのオプションを付けたときに出ます。

| 項目 | 出る場合 | 意味 |
|---|---|---|
| `schema`、`backend` | いつも | 形式の名前と `native` |
| `top`、`depth` | いつも | 引数の値 |
| `assumptions` | いつも | 使った `assume` の名前 |
| `checked_assumptions` | 仮定を目標に変えたとき | アサーションとして検査した `assume` のラベル。`properties` では `assert` に分類し、`assumptions` からは除く。証明のファイルにもこの一覧が載る |
| `unlabelled` | ラベルのないアサーションがあるとき | 付けた名前ごとの、ソースの位置。`"_assert_1": "fifo.sv:24:3"` のように書く。ほかの結果ファイルにも載る |
| `combinational` | 組合せ論理のブロックに即時の検査があるとき | こうした検査のラベル。仮定も含む。[すべてのサンプル](faq.ja.md#q51-always_comb-の中のアサーションとクロックのない設計はどう扱われますか)で調べる。ほかの結果ファイルにも載る |
| `imported` | 設計から [C の関数](faq.ja.md#q48-c-の関数を呼ぶ設計はどう扱われますか)を呼べるとき | C での名前ごとの、関数の宣言。`"ram": "int ram(input int i)"` のように書く。検査器は関数の中身を読んでいない。ほかの結果ファイルにも載る |
| `incomplete` | `always_comb` に、ある信号へ代入しない経路があるとき | その信号ごとの、ブロックの位置。`"rdata": "read_port.sv:3:3"` のように書く。代入しない経路では、信号は[前の値を保つ](faq.ja.md#q45-値が代入されない経路のある信号はどう扱われますか)。ほかの結果ファイルにも載る |
| `skipped` | `--skip` または `--goals` で目標を外したとき | 外したアサーションと `cover` のラベル。このファイルの判定には含まれない |
| `free` | `--free` を付けたとき | 任意の値を取るものとして読んだ、駆動元のない信号やビット。つなぎ忘れの信号を入れると、判定は別の設計についてのものになる |
| `stable` | `--stable` を付けたとき | 最初から最後まで値が変わらないとした信号。判定はどの値についても当てはまるが、途中で変わる場合には当てはまらない。設計の内側の信号では、設計が実際には与えない値も対象になる |
| `periods` | `--period` を付けたとき | `clock` と `period`、指定した場合は `phase` を持つオブジェクトの一覧。判定に含まれるのは、クロックの比がこのとおりに正確に保たれる動作だけ |
| `properties` | いつも | 目標ごとの結果。次の表を参照 |
| `status` | いつも | 全体の判定 |
| `first_illegal` | `INCONSISTENT` | 合法な経路がなくなった最初のサンプル |
| `signals`、`clock`、`clocks`、`arrays`、`interfaces`、`large_memories` | 2 ビット以上の信号があるとき、クロックが複数のとき、または詳細 | [信号表](#信号表上限版) |
| `delays` | 設計に遅延があるとき | `ignored`。[FAQ の Q39](faq.ja.md#q39-q--1-d-のような遅延はどう扱われますか) を参照 |
| `budget`、`versions` | 詳細 | [上限と版](#信号表上限版) |
| `profile` | `--profile` を指定したとき | 通常の探索と前件の探索を分けた計測値 |
| `stop_reason` | 探索が途中で止まったとき（詳細）、またはシグナルのとき | [理由](#理由) |

`properties` の要素：

| 項目 | 出る場合 | 意味 |
|---|---|---|
| `id`、`kind` | いつも | 名前と、`assert` か `cover` |
| `status` | いつも | `assert` は `BOUNDED_SAFE`、`FAILED`、`INCONCLUSIVE`。`cover` は `COVERED`、`NOT_REACHED`、`INCONCLUSIVE` |
| `sample` | 証拠があるとき | 違反または到達のサンプル |
| `trace` | 証拠があるとき | サンプル 0 から `sample` までの入力と状態。`reset_pulses`、`unknown_reads`、`may_be_canceled`、`simulation_ends` が並ぶことがある |
| `reason` | 詳細 | [理由](#理由) |
| `checked_samples` | 詳細 | 先頭から検査し終えたサンプルの数。証拠があれば `sample + 1` |
| `antecedent` | `--antecedents` で、含意か即時の `assert` のとき | 前件の結果。`status` は `REACHED`、`NOT_REACHED`、`INCONCLUSIVE`。`sample` は前件が成り立ったサンプル、`completion_sample` は後件の最後のサンプル |

全体の `status` は、上から順に最初に当てはまるものです。

| 順 | 条件 | `status` |
|---:|---|---|
| 1 | 仮定を満たす経路がなくなった | `INCONSISTENT` |
| 2 | 違反した `assert` がある | `FAILED` |
| 3 | 未決着の目標か、到達していない `cover` がある | `INCONCLUSIVE` |
| 4 | `assert` がある | `BOUNDED_SAFE` |
| 5 | `cover` だけで、すべて到達した | `COVERED` |

### 目標別の計測

`--profile` を指定すると、`profile.properties.goals` に各ラベルの計測値が入ります。`--antecedents` も指定した場合は `profile.antecedents.goals` に前件の計測値が入ります。各探索の `shared` には、経路の存在確認、グループ共通の遷移の追加、長い深さでの一括判定を計上します。

| 項目 | 意味 |
| --- | --- |
| `elapsed_us` | その目標の処理に使った実時間の合計。単位はマイクロ秒。証拠の作成も含む |
| `solver_us` | そのうちソルバーの準備と実行に使った時間。再試行も含む |
| `queries`, `attempts` | ソルバーに出した質問数と、再試行を含む実行回数 |
| `rlimit_count` | 各実行で増えた Z3 のリソースカウンターの合計。時間の単位ではない |
| `slowest_sample`, `longest_us` | その目標で最も時間を使ったサンプルの番号と所要時間。未実行の目標と `shared` では省略する |

到達時刻や判定には `properties` を使います。未実行の目標の計測値は 0 です。読み込みやグループ分けは計測値に含みません。同じグループでソルバーが学んだ情報は後続の目標にも効きます。計測にも時間がかかるため、上限ぎりぎりの検査では判定が変わることがあります。

[ベンチマーク](../tests/bench.py)にも `--profile` を指定できます。有界検査のケースだけを実行し、判定と最初の到達サンプルを照合してから、`rlimit_count` が最も大きい目標を表示します。`--out` には各実行ファイルの計測結果のうち、命令数（取得できない環境では CPU 時間）が最小だった 1 回の `profile` を保存します。

```bash
python3 -B tests/bench.py build/kirimasim-formal-native --quick --profile --out work.json
```

## induction.json

`schema` は `kirimasim-formal/induction/1` です。この節から後の 3 つの JSON にも、`backend`、`top`、`assumptions`、`checked_assumptions`、`imported`、`incomplete`、`skipped`、`free`、`stable`、`periods`、`status`、`first_illegal`、`signals`、`budget`、`versions` が `report.json` と同じ意味で入ります。表では省きます。

| 項目 | 意味 |
|---|---|
| `target` | 選んだ目標の `id` と `kind` |
| `invariant` | 調べた候補の式 |
| `checks.initiation` | 候補を満たさない初期状態を探した結果 |
| `checks.closure` | 候補を満たす状態から、満たさない状態への 1 遷移を探した結果 |
| `checks.exclusion` | 候補を満たす状態で、目標が成り立つ場合を探した結果 |
| `legal_paths` | 3 つとも `UNSAT` のときの、[終わりのない経路](#終わりのない経路)の根拠 |

各検査の `status` は `UNSAT`、`SAT`、`INCONCLUSIVE` です。`SAT` なら `frames` に状態の列が、`INCONCLUSIVE` なら `reason` が付きます。

## k-induction.json

`schema` は `kirimasim-formal/k-induction/1` です。

| 項目 | 意味 |
|---|---|
| `k` | 引数の K |
| `first_sample` | 最初に検査するサンプル。最も長いアサーションが D+1 サンプルに及ぶなら D |
| `simple_path` | いつも `true`。同じ状態を 2 回通る経路を除く |
| `step_history_samples` | 帰納段階が前のサンプルをいくつ使うか。どのアサーションも 1 つのサンプルだけを調べるなら 0 |
| `target`、`checks` | ラベルが 1 つのときの名前と結果 |
| `targets[].id`、`targets[].checks` | ラベルが複数のときの、アサーションごとの名前と結果 |
| `helpers` | [証明が加えるレジスタ](#証明が加えるレジスタ)がある場合の一覧。帰納段階の `frames` には、その値も入る |
| `checks.base` | 初期状態から始まる検査。`status` と `checked_samples`、`SAT` なら `sample` と `frames` |
| `checks.step` | 任意の状態から始まる検査。`SAT` なら `frames` |
| `legal_paths` | 基底と帰納段階がすべて `UNSAT` のときの、[終わりのない経路](#終わりのない経路)の根拠 |

## invariant.json

`schema` は `kirimasim-formal/invariant/1` です。

| 項目 | 意味 |
|---|---|
| `helpers` | [証明が加えるレジスタ](#証明が加えるレジスタ)がある場合の一覧。`invariant` はこれらを読むことがある |
| `depth` | 有界検査で調べたサンプルの数 |
| `targets[].id` | アサーションの名前 |
| `targets[].checks.base` | 有界検査の結果。`SAT` なら `sample` と `frames` が本物の反例 |
| `targets[].checks.exclusion` | 不変条件がこのアサーションの違反を除くか |
| `search.status` | `INVARIANT`（見つかった）、`PATH`（失敗への経路が見つかった）、`INCONCLUSIVE` |
| `search.frames`、`search.queries` | 探索した段の数と、問い合わせの数。性能の目安 |
| `invariant` | 不変条件の節の一覧。すべてを `&&` でつないだものが不変条件。空なら、どの状態でも成り立つ。ビットは `q[3]` や `q[1][3]` のように、宣言した添字で表す。構造体では右から数え、`s[0]` は最後のメンバーの最下位ビット |
| `checks.initiation`、`checks.closure` | 不変条件が初期状態で成り立ち、遷移で保たれるか |
| `legal_paths` | すべての検査に通ったときの、[終わりのない経路](#終わりのない経路)の根拠 |

`checks` の中の `formula` は、対応する `.smt2` ファイルの名前です。

## 証明が加えるレジスタ

上の 2 つのファイルの `helpers` には、[試行が見たことを覚えるレジスタ](unbounded-proofs.ja.md#覚えておくことが要る仮定とアサーション)が並びます。どれも 0 から始まります。

| 項目 | 意味 |
|---|---|
| `name`、`width`、`signed` | ラベルから作った、設計にない名前と、その型 |
| `label` | このレジスタを必要とする仮定かアサーション |
| `clock` | クロックが複数あるか、ゲートされているとき、このレジスタが使うクロック。`clk` の両方のエッジを使う設計では `posedge clk` か `negedge clk` で、両方のエッジで変わるレジスタでは `clk` |
| `next` | そのクロックのエッジごとの次の値を表す SystemVerilog の式。非常に長い式、X のリテラルか宣言範囲の外を読む式、2 つのプロセスの順序で変わる式、レジスタの更新後の値が必要な式では省く |
| `reset` | エッジの間でも、成り立つとすぐにレジスタを 0 に戻す条件 |

[動作中にクロックを切り替える回路](faq.ja.md#q46-動作中にクロックを切り替える回路はどう扱われますか)があると、同じファイルに `open_gates` が入ることがあります。ゲートのラッチが今のパルスを通したかどうかを持つレジスタの一覧で、`clock` はゲートされたクロックです。`invariant` と帰納段階の `frames` に出ることがあります。

`--period` を付けると、同じファイルに `waits` も入ります。クロックの次のエッジまでの時間を持つレジスタの一覧です。最初の値は、周期から見てあり得るもののどれかです。`invariant` と帰納段階の `frames` に出ることがあります。

| 項目 | 意味 |
|---|---|
| `name`、`width` | クロックの名前から作った、設計にない名前と、ビット数 |
| `clock` | クロックの名前。`trace` と同じ形で書く。`clk` の両方のエッジを使う設計では、エッジごとにレジスタがある |
| `period` | このレジスタの単位で表した、クロックの周期。指定した値の何倍か、何分の 1 かになることがある |

## 共通の項目

### 証拠

`trace` と `frames` は同じ形です。1 要素が 1 サンプルで、信号名から値を引けます。

| 項目 | 意味 |
|---|---|
| 1 ビットの値 | 数値の `0` か `1` |
| 2 ビット以上の値 | 幅ちょうどの 2 進の文字列。宣言の左端のビットが先頭 |
| `inout` ポートの値の `z` | このサンプルでは設計がこのビットを駆動し、[外部は駆動しない](faq.ja.md#q49-inout-ポートと-1bz-はどう扱われますか)。1 ビットのポートでは、数値でなく文字列の `"z"` になる |
| `$isunknown(q)` | 帰納段階の `frames` だけに出る。`1` なら、このサンプルでレジスタ `q` が[まだ X かもしれない](unbounded-proofs.ja.md#x-との比較)。そのときの `q` の値は、あり得る値の一例 |
| `reset_pulses[].input`、`.before_sample` | サンプルの間で一瞬だけ変わった入力と、その直後のサンプル。非同期リセットか、複数サンプルにわたる仮定の `disable iff` が読む入力 |
| `may_be_canceled` | `true` のときだけ。対象の `disable iff` が複数の信号で決まり、変わる順序によっては、この検査が一瞬の値で取り消されることがある。[Q27](faq.ja.md#q27-disable-iff-はいつ検査を取り消しますか) を参照 |
| `reset_pulses[].bit` | 入力がベクトルのときだけ。変わったビットの番号。宣言の範囲に関係なく、右端を 0 として数える。`--free` で挙げた `w[7:5]` のようなビットでは、その中の右端が 0 |
| `reset_pulses[].moment` | 複数の信号がそろって有効になるリセットが設計にあるときだけ。サンプルの間ごとに 0 から数えた瞬間の番号。瞬間は番号の順に起こる。どの瞬間でも、要素のない入力の値は直後のサンプルと同じ。要素が 1 つもない瞬間も同じ |
| `unknown_reads[].memory`、`.sample` | 証拠に必要な、メモリーかベクトルの範囲外の読み出し。`memory` にその名前が入る |
| `unknown_reads[].literal`、`.sample` | 証拠に値が必要な、X を含むリテラルか定数。`literal` には、設計がそれを読む場所のファイル、行、桁が `arbiter.sv:12:20` のように入る |
| `unknown_reads[].last_writer`、`.sample` | このサンプルの後で 2 つのプロセスが同じビットに代入し、証拠のためにはこのプロセスが後になる必要がある。プロセスのファイル、行、桁が入る。複数のインスタンスやループの各回が同じ場所になるときは、` in port[0]` のように続く。|
| `unknown_reads[].before_start`、`.sample` | `$past` などの関数が最初のサンプルより前の値を読み、[宣言からもその値が決まらない](supported-syntax.ja.md#アサーション)。その関数のファイル、行、桁が入る |
| `unknown_reads[].comparison`、`.sample` | `===`、`!==`、`$isunknown` が比べる値が、このサンプル（`disable iff` の中なら、その直前かエッジの直後も含む）でまだ X かもしれず、証拠が[どちらかの結果](faq.ja.md#q35-1bx-はどう扱われますか)を必要とする。その比較のファイル、行、桁が入る |
| `unknown_reads[].held`、`.sample` | この信号に[値が代入されない](faq.ja.md#q45-値が代入されない経路のある信号はどう扱われますか)サンプル（閉じているラッチなど）で、証拠に特定の値が必要 |
| `unknown_reads[].floating`、`.sample` | あるビットで、このネットの[駆動元がすべて Z](faq.ja.md#q49-inout-ポートと-1bz-はどう扱われますか)なのに、証拠に特定の値が必要。1 つの `assign` が複数のネットを駆動するときは、`a, b` のように名前が並ぶ |
| `unknown_reads[].conflict`、`.sample` | 同じく、値の違う駆動元が 2 つある |
| `unknown_reads[].read_before_change`、`.sample` | [レジスタが作るクロック](faq.ja.md#q42-レジスタが作るクロックはどう扱われますか)のプロセスが、このサンプルの後でこの配線かラッチを読み、証拠のためにはエッジの前の値が必要 |
| `unknown_reads[].read_after_change`、`.sample` | 同じく、エッジの後の値が必要。1 つの要素にあるのは、`sample` と、`memory` からこの行までの種類のうち 1 つだけ |
| `unknown_reads[].glitch`、`.no_glitch`、`.sample` | このサンプルで、切り替えるクロックの一方のパルスが終わるのと同時に、もう一方のパルスが始まる。証拠のためには、その間に[切り替え後のクロックのエッジ](faq.ja.md#q46-動作中にクロックを切り替える回路はどう扱われますか)が必要（`no_glitch` なら、ないことが必要） |
| `unknown_reads[].call`、`.sample`、`.function`、`.value` | 証拠のためには、[C の関数](faq.ja.md#q48-c-の関数を呼ぶ設計はどう扱われますか)が特定の値を返す必要がある。`call` は呼び出しのファイル、行、桁、`function` は C での名前、`value` は 2 進の値。クロック付きのプロセスの呼び出しはそのサンプルの後、ほかの場所の呼び出しは前に起こる |
| `unknown_reads[].argument`、`.combinational` | `call` のある要素だけ。戻り値でなく出力の引数の値なら、その引数の名前。クロック付きのプロセスの外での呼び出しなら `true` |
| `high_clocks` | ほかと切り替えるクロックのうち、`trace` の中でエッジがなく、ずっと 1 のものがあるときだけ出る。その入力の名前 |
| `balanced_clocks` | `true` のときだけ出る。レジスタが作るクロックがあり、証拠のためには、そのエッジが元のクロックのエッジとそろう回路が必要。シミュレーターでは、この経路は起こらない |
| `simulation_ends.call`、`.place`、`.sample` | この経路のシミュレーションが、対象を示す前に、[設計の中の呼び出しで終わる](faq.ja.md#q50-設計の中の-finish-はどう扱われますか)ときだけ出る。順に、`$finish` か `$fatal`、呼び出しのファイル、行、列、それを最初に実行するサンプル。`balanced_clocks` のある経路はシミュレーションでは起こらないので、この項目は付かない |

### 理由

| `reason` | 意味 | 次にすること |
|---|---|---|
| `witness` | 反例か到達例がある | `trace` を読む |
| `bound_exhausted` | 指定した深さまで調べ終えた | 足りなければ `DEPTH` を増やす |
| `query_timeout` | 1 問の上限に達した。ほかの目標は続けて調べる | `--query-timeout-ms` を延ばす |
| `total_timeout` | 全体の上限に達した | `--total-timeout-s` を延ばすか、目標を減らす |
| `memory_limit` | メモリーの上限に達した | 上限を上げるか、`DEPTH` やメモリーを小さくする |
| `interrupted` | シグナルで止められた | 止めた側を確かめる |
| `unknown` | ソルバーが別の理由で答えなかった | 回路を小さくして再現する |
| `inconsistent` | 合法な経路が途中でなくなった | `first_illegal` と仮定を見直す |

- `stop_reason` は、経路の検査が決まらなかったか、全体の時間、メモリーの上限、シグナルで探索が終わったときに出ます。シグナルの場合は、詳細のない短いレポートにも出ます。
- `checked_samples` は、観測し終えたサンプルを数えます。次のサンプルで判定する含意でも、サンプル 0 を観測すれば 1 になります。
- 証拠を簡単にしている途中で止まると、不要なリセットパルスや範囲外の読み出しが残ることがあります。証拠としては正しいままです。

### 終わりのない経路

証明は、合法な経路が届かないサンプルについて何も示しません。そこで検査器は、仮定をずっと満たし続ける経路があることも確かめます。

| `legal_paths` の項目 | 意味 |
|---|---|
| `status` | `ENDLESS`（ある）か `INCONCLUSIVE` |
| `formula` | どの合法なサンプルにも合法な次があることを示した問い合わせ（`continuation.smt2`） |
| `loop_start`、`sample`、`frames` | 最後のサンプルが `loop_start` と同じ値に戻る経路。仮定が依存する信号だけを含む |
| `reason`、`checked_samples` | 決まらなかった理由と、調べたサンプルの数 |

### 信号表、上限、版

| 項目 | 意味 |
|---|---|
| `clock.name`、`.edge` | トップのクロックのポート名と、`posedge` か `negedge`。`clk` の立ち上がりなら省く |
| `clocks[].name`、`.edge` | クロックが複数のとき、`clock` の代わりに、クロックごとに同じ内容を並べたもの。両方のエッジを使うクロックは 2 回出る。ゲートされたクロック、レジスタが作るクロック、マルチプレクサーが選んだクロックは入らない。クロックのない設計では空のリスト |
| `clock.vector`、`clocks[].vector` | `ck[1]` のように、クロックが入力の 1 ビットのときだけ出る。入力の `name` と `width`、右から数えた位置 `bit` |
| `arrays.<名前>` | 入力にあるアンパックド配列の、宣言した範囲。`a [3:0]` なら `[[3, 0]]` で、次元ごとに 1 組ある。各要素は `a[2]` のような名前の入力になる。配列の入力がなければ省く |
| `interfaces.<名前>.type`、`.modport`、`.ranges` | トップのポートにある interface の名前と modport。interface の配列なら、`arrays` と同じ形で宣言した範囲も入る。中の信号は `b.valid` や `b[2].valid` のような名前になる。このポートがなければ省く |
| `large_memories.<名前>` | 16384 ワードを超えるメモリーの、宣言した範囲。形は `arrays` と同じ。`signals` と `trace` には、証拠が使うワードだけが出る。このようなメモリーがなければ省く |
| `signals.<名前>.kind` | `input` か `state`。トップの [`inout` ポート](faq.ja.md#q49-inout-ポートと-1bz-はどう扱われますか)は `inout`、`--free` の信号は `free`、`--stable` で固定した内側の信号は `fixed`。`clocks` が出るときは `clock` もあり、`trace` では、エッジのあるサンプルで 1 になる。`clk` の両方のエッジを使う設計では、名前が `posedge clk` と `negedge clk` になる。`clock` に出るクロックと組合せ論理の信号は入らない |
| `signals.<名前>.width`、`.signed`、`.left`、`.right` | 幅、符号、宣言した範囲の左右の添字。構造体と多次元の配列では `[幅 - 1:0]` とする |
| `signals.<名前>.storage` | 子のレジスタや、駆動元のない信号やビットを、親の信号名で記録したときの、子の側の階層名（詳細） |
| `signals.<名前>.started_by` | このレジスタの初期値を決める C の関数の名前（詳細） |
| `signals.<名前>.part_of` | 信号のうち一部のビットだけがレジスタで、ほかを組合せ論理が駆動するときの、信号全体の名前（詳細） |
| `budget.query_timeout_ms`、`.total_timeout_s` | 使った上限。制限なしは `null` |
| `budget.memory_limit_mb` | メモリーの上限。指定したときだけ出る |
| `versions.native`、`.slang`、`.slang_revision`、`.z3` | 検査器と依存の版 |

## スクリプトと CI で使う

終了値だけで合否を決められます。**4 を合格に数えないでください。** 時間切れも、到達しなかった `cover` も 4 になります。

```bash
exe=build/kirimasim-formal-native
out=$(mktemp -d)
failed=0
while read -r top depth file; do
  rc=0
  "$exe" --total-timeout-s 60 "$top" "$depth" "$file" "$out/$top" || rc=$?
  if [ "$rc" -ne 0 ]; then echo "$top: exit $rc, see $out/$top"; failed=1; fi
done <<'LIST'
toggle 5 examples/toggle.sv
shift 6 examples/shift.sv
LIST
echo "failed=$failed"
```

目標ごとの結果は、Python の標準ライブラリーだけで一覧にできます。

```bash
python3 - "$out/shift/report.json" <<'PY'
import json, sys
report = json.load(open(sys.argv[1]))
print(report["status"])
for goal in report["properties"]:
    print(goal["id"], goal["status"], goal["reason"], goal["checked_samples"])
PY
```

```text
BOUNDED_SAFE
ap_shift BOUNDED_SAFE bound_exhausted 6
ap_hold BOUNDED_SAFE bound_exhausted 6
cp_pattern COVERED witness 5
```

- 失敗したときは、出力先のディレクトリをそのまま CI の成果物として残します。`trace` があれば、手元で[再生](../README.ja.md#反例と到達例を波形で確認する)できます。
- CI の制限時間より短い `--total-timeout-s` を指定します。先に検査器が止まれば、途中までの結果が残ります。
- 混んだ機械では、同じ検査でも時間切れになることがあります。時間の制限は、手元でかかった時間より十分に長くします。
- `trace` の値は、ソルバーが選んだ一例です。回帰試験では `trace` そのものを比べず、`status` と `sample` を比べます。
