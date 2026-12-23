# kirimasim-formal-native

[English](README.md)

[開発の状況](#開発の状況) · [仕組み](#仕組み) · [ビルド](#ビルド) · [実行方法](#実行方法) · [対応範囲](#対応範囲) · [資料](#資料) · [kirimasim シリーズ](#kirimasim-シリーズ) · [フォーマル検証入門](docs/getting-started.ja.md) · [用語集](docs/glossary.ja.md) · [FAQ](docs/faq.ja.md) · [開発計画](docs/development-plan.ja.md) · [共通仕様](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

[![共通仕様は 0.2](https://img.shields.io/badge/spec-0.2-875400)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)
[![P1.1 は完了](https://img.shields.io/badge/P1.1-done-40556B)](#開発の状況)
[![C++23](https://img.shields.io/badge/C%2B%2B-23-00599C?logo=cplusplus&logoColor=white)](#ビルド)
[![Linux](https://img.shields.io/badge/OS-Linux-FCC624?logo=linux&logoColor=black)](#ビルド)
[![macOS](https://img.shields.io/badge/OS-macOS-000000?logo=apple&logoColor=white)](#macos)
[![ライセンス：Apache-2.0 WITH LLVM-exception](https://img.shields.io/badge/license-Apache--2.0%20WITH%20LLVM--exception-blue)](LICENSE)

kirimasim-formal-native は、SystemVerilog の同期回路を有界モデル検査（BMC）で調べる、独自実装の検証器です。kirimasim と同じ固定版の slang で設計を展開し、型が確定した AST から各サンプルの遷移と検査条件を作って、Z3 で順に判定します。指定した深さまでに assert の違反や cover の到達があれば、入力とレジスタの値の列を反例として出力します。

InFormal のフォークである [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal) とは、SV の変換とソルバーを分けています。2つの検証器の結果は、[kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) が同じ入力と独立の期待値で検査します。[シミュレータ本体の kirimasim](https://github.com/kurochan001/kirimasim) · [共通仕様](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

フォーマル検証にまだ詳しくない人は、[フォーマル検証入門](docs/getting-started.ja.md)から読んでください。1ビットの回路を使って、反転するはずの出力が変わらない反例を読み解きます。ビルド前でも表を追って学べます。SVA の記号、BMC、Z3 の応答、`report.json` の項目は[用語集](docs/glossary.ja.md)で調べられます。検査の深さの決め方、カバーが未達のときの切り分け、終了値とエラーへの対処は[よくある質問（FAQ）](docs/faq.ja.md)にあります。

## 開発の状況

単一クロックの1ビット回路と、1次元のパックドベクターを有界検査できます。2026年12月17日、従来の共通テスト317件の `report.json` が分割前とバイト単位で一致し、多ビット100件の判定と証拠も共通テストの期待値に一致しました。

| 段階 | 内容 | 状態 |
| --- | --- | --- |
| P1 | 1ビットの BMC、2つの設計、共通の回帰ランナーとの結合 | 完了。共通テストの42実行、26証拠、6組の再生が期待に一致 |
| P1.1 | 入力検査の穴ふさぎ、乱択差分試験 | 完了（[PR #1](https://github.com/kurochan001/kirimasim-formal-native/pull/1)） |
| P1.2 | CI、ビルドの検査、版の表示、シリーズへの登録 | [CI](HANDOFF.ja.md#main-の-ci) は main と PR の両構成で成功。シリーズへの登録が残る |
| P1.3 | 時間予算、未達の理由、信号表（kirimasim-unr N1） | 共通仕様 0.3 案をオプションで試せます。従来の呼び出しは 0.2 の出力を維持 |
| P4a | 1ビット範囲の帰納的検査（kirimasim-unr の要求 N2） | `--induct` で候補と3項目の結果を `induction.json` に出力。連携形式は試験中 |
| P2 | 多ビット、組合せ論理、定数、部分更新、階層ラベル | M0〜M7 の例題を検証。ポートや式の制限は対応範囲を参照 |
| P3 | 配列、リセット、SVA、反例の再生 | 小規模メモリー、波形の出力・照合、即時アサーション、固定遅延、連続反復、サンプル比較、`disable iff`、非同期リセット、`for` ループを実装。教材38課題のうち36課題を有界検査できる。対応範囲の拡張を継続 |
| P4〜P7 | k 帰納法、IC3/PDR、性能と配布、外部ツールとの比較 | 複数のアサーション、`disable iff`、非同期リセットを扱う k 帰納法と、不変条件の自動探索の試験機能、P6 の探索短縮、メモリーの上限、シグナルを受けたときのレポートを実装。教材の証明8課題が成立。残りは計画段階 |

段階ごとの作業と完了条件は[開発計画](docs/development-plan.ja.md)に、その根拠は[2026年12月13日のレビューの記録](docs/notes/review-2026-12-13.ja.md)にあります。次の作業の手順は[開発引き継ぎ](HANDOFF.ja.md)にあります。

## 仕組み

検査器は、SV ファイルを slang で読み、対応範囲を調べてから、時点ごとに Z3 へ問い合わせます。対応範囲の外の入力は、出力先を作る前に終了値 2 で止めます。対応範囲の中では、仮定を満たす経路が残るかを先に確かめ、続けて目標ごとに違反または到達を探します。

![検査の 6 つの手順。引数、slang による読み込み、対応範囲の検査のどこかで止まると終了値 2 で、レポートも出力先も作らない。出力先を作った後、時点 0 から DEPTH − 1 まで、遷移と仮定を加えて合法な経路が残るかを Z3 に問い、残らなければ INCONSISTENT。残れば目標ごとに assert の違反と cover の到達を問う。最後に report.json を書き、終了値は 0、1、4 のいずれか。](docs/diagrams/how-it-works.ja.svg)

## ビルド

Linux または macOS で、CMake 3.28 以上、C++23 対応コンパイラー、Ninja、Python 3.10 以上、Git を使います。検証した環境は Linux の GCC 14.2、CMake 3.31.10、Python 3.12 と、macOS（arm64）の Apple clang 21、CMake 4.4.4、Python 3.14 です。Linux の GCC 13.3 と CMake 3.28.3 でも slang をソースから、Z3 を wheel から使う構成を確認しています。下記の方法を一つ選んでください。

### 既存の kirimasim のビルドを使用

手元で検証した経路です。kirimasim の KBUILD は、下記の構成で生成した固定版のビルドディレクトリに置き換えてください。Z3 はここでは wheel の C++ ヘッダーと共有ライブラリを使用します。

```bash
export KBUILD="$(cd ../kirimasim/build && pwd)"
python3 -m venv .venv
.venv/bin/python -m pip install z3-solver==5.3.3.0
export Z3_ROOT="$(.venv/bin/python -c 'import pathlib,z3; print(pathlib.Path(z3.__file__).parent)')"
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DKIRIMASIM_BUILD="$KBUILD" -DZ3_ROOT="$Z3_ROOT"
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
```

両方のビルドで同じ `CMAKE_BUILD_TYPE` を明示してください。設定時に `KIRIMASIM_BUILD/CMakeCache.txt` を読み、不一致や未指定を拒否します。静的ライブラリ、スレッド、メモリー割り当ての設定が非対応の場合も設定時に拒否します。`Z3_ROOT` を変更したときは、指定先のヘッダーとライブラリを再検索します。

利用する kirimasim は [2772e55f](https://github.com/kurochan001/kirimasim/tree/2772e55f59805d366c3e7621301860683f3605ea) です。Linux の単一構成 Ninja、静的 slang、スレッド有効、SLANG_USE_MIMALLOC=OFF、同一の C++ ABI が前提です。kirimasim 側は KIRIMASIM_WITH_Z3=OFF、KIRIMASIM_WITH_DPI=OFF でも動作します。

### 独立ビルド

次の設定ではソースを固定コミットから取得します。初回はネットワークと長いビルド時間が必要です。Z3_USE_LIB_GMP=OFF を指定します。既存のビルドを流用する手順とディレクトリを分けます。

```bash
cmake -S . -B build-standalone -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build-standalone --target kirimasim-formal-native -j2
ctest --test-dir build-standalone --output-on-failure
```

### macOS

macOS 27.2（arm64）で確認した経路です。slang は独立ビルドと同じく固定コミットから取得し、Z3 は wheel の C++ ヘッダーと共有ライブラリを使います。実行ファイルは .venv 内の libz3 を rpath で参照するので、.venv を移動または削除すると起動できません。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install z3-solver==5.3.3.0
export Z3_ROOT="$(.venv/bin/python -c 'import pathlib,z3; print(pathlib.Path(z3.__file__).parent)')"
cmake -S . -B build-macos -G Ninja -DCMAKE_BUILD_TYPE=Release -DZ3_ROOT="$Z3_ROOT"
cmake --build build-macos --target kirimasim-formal-native -j"$(sysctl -n hw.ncpu)"
ctest --test-dir build-macos --output-on-failure
```

### 共通テストを native 版だけで実行する

[CI](.github/workflows/native.yml) は [kirimasim-formal-tests の固定版](https://github.com/kurochan001/kirimasim-formal-tests/tree/43058a893e97ad23bddac986e47a3037a64a9bc1) の参照モデルを使い、ビルドした検査器を直接試験します。信頼できるチェックアウトが隣にあれば、既存のビルドで次のように実行できます。macOS では `build` を `build-macos` に読み替えます。

```bash
cmake -S . -B build -DKF_SHARED_TESTS="$PWD/../kirimasim-formal-tests" -DKF_WARNINGS_AS_ERRORS=ON
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
```

`native-shared` は1ビットの有界検査317件と多ビットの有界検査100件、階層の12件を確認します。`KF_SHARED_TESTS` を省略した新規ビルドでは、スモーク、乱択差分、CLI、時間予算、メモリーの上限とシグナル、帰納的検査とその乱択差分、多ビットの個別例と乱択差分、組合せ論理、定数と分岐、階層、深い検査の個別例と乱択差分、メモリー、ループ、即時アサーション、固定遅延、連続反復、サンプル比較、前件の到達性、反例の出力、固定長シーケンス、`disable iff`、非同期リセット、レジスタを使うリセットと `disable iff`、可変ビット選択、k 帰納法、複数アサーションの k 帰納法、リセットを含む k 帰納法、不変条件の探索、レジスタ間の関係の探索、小さい回路の性能測定、ビルド設定の34試験が動きます。別のビルドに `-DKF_SANITIZERS=ON` を指定すると検査器に ASan と UBSan が付きます。[個別の実行方法](HANDOFF.ja.md#共通テストの使い方)も参照してください。

`native-machines` は共通の4状態機械8表と各表の1ビット故障を有界検査と帰納的検査で照合します。`native-packed-machines` は同じ遷移表を幅2のレジスタで有界検査します。

`--scalar` で1ビットの7試験群に絞れます。`--baseline` に共通テストの `./check.sh --all` または `tests/shared.py --out` で保存した結果を指定すると、各ケースの `design.sv` と `native/report.json` をバイト単位で照合します。入力の違いも検出するため、同じ版の共通テストを使います。

```bash
python3 -B tests/shared.py build/kirimasim-formal-native ../kirimasim-formal-tests \
  --scalar --baseline /path/to/saved-results
```

## 実行方法

```bash
build/kirimasim-formal-native toggle 5 examples/toggle.sv out-toggle
cat out-toggle/report.json
```

`--help` で使い方、`--version` で検査器、slang、Z3 の版を表示します。引数なしでは使い方を標準エラーに表示し、終了値2を返します。

引数は順にトップ名、サンプル数（2〜256）、自己完結した SV ファイル、新規出力先です。macOS の手順でビルドした場合は `build/` を `build-macos/` に読み替えます。出力先の上書きは拒否します。結果形式は kirimasim-formal/1 です。上の例では初期値は自由で、時点0から4まで観測します。

| 終了値 | 意味 |
| --- | --- |
| 0 | 全対象が BOUNDED_SAFE または COVERED。指定深さ内での判定です |
| 1 | FAILED。反例の入力とレジスタを trace に保存します |
| 2 | INCONSISTENT、入力不正、対応範囲外、対象0件。入力エラーではレポートも出力先も作成しません |
| 3 | 実行エラー |
| 4 | INCONCLUSIVE。範囲内の未到達、ソルバーの未決着など |
| シグナルで終了 | [外部から止められた](#実行の上限と検査の内訳)。レポートにはそれまでの結果が入ります |

### 多ビットの出力

[シフトレジスタ](examples/shift.sv) を `build/kirimasim-formal-native shift 5 examples/shift.sv out-shift` で検査します。`cp_pattern` が時点4で成立し、`history` は `"0000" → "0001" → "0010" → "0101" → "1011"` と変わります。

幅2以上の信号があれば `signals` に全入力と状態の幅、符号、左右の添字、種別を出します。`trace` の幅1は数値の `0` または `1`、幅2以上は宣言の左端から順に並べた幅ちょうどの2進文字列です。符号付きでも先頭のビットを残します。

### 実行の上限と検査の内訳

従来の4引数だけの呼び出しでは出力を維持します。`--details` か上限の指定があると、[共通仕様 0.3 案](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec-0.3.ja.md)に沿った詳細を同じ `report.json` に追加します。

```bash
build/kirimasim-formal-native toggle 5 examples/toggle.sv out-limited \
  --query-timeout-ms 500 --total-timeout-s 10
```

- `--query-timeout-ms` は1問の上限（既定3000ミリ秒）、`--total-timeout-s` は起動からの上限（既定なし）です。`--memory-limit-mb` は、Z3 の使用量が指定の MiB に達したら探索を終えます（既定なし）。いずれも 1〜2147483647 の整数を1回ずつ指定できます。0、負数、範囲外、重複は出力先を作らず終了値2で拒否します。
- 全体の残り時間が短ければ、各問に渡す時間を縮めます。入力解析の時間も含みます。解析自体や結果の書き出しを強制終了する仕組みはありません。プロセスの上限は呼び出し側で管理してください。
- メモリーの上限で数えるのは Z3 が確保した量で、プロセス全体ではありません。macOS arm64 での測定では、プロセスの最大使用量は上限の1.2〜1.7倍でした。100未満の小さい上限ほど比率が高くなります。コンテナで使う場合はその分の余裕を取ってください。OS が先にプロセスを強制終了すると、レポートは残りません。
- SIGINT（Ctrl-C）、SIGTERM、SIGHUP、SIGXCPU を受け取ると探索を終えます。それまでの結果をレポートに書いてから同じシグナルで終了するので、呼び出し側から見た終わり方は変わりません。同じシグナルをもう一度送ると、すぐに終了します。SIGKILL は受け取れません。
- レポートは、すべて書き終えてから本来の名前になります。出力先に `report.json` がなければ、そこまで進まなかったということです。ほかの JSON のレポートも同じです。
- `budget` に指定値または既定値（制限なしは `null`、`memory_limit_mb` は指定時だけ）、`versions` に検査器と依存の版、`signals` にクロック以外の各入力・状態の種別、幅、符号、添字を記録します。
- `properties[].checked_samples` は先頭から検査済みのサンプル数です。時点0で完了できない次周期含意も、時点0を観測した時点で1と数えます。証拠があれば `sample + 1` です。
- `reason` は `witness`（証拠あり）、`bound_exhausted`（指定深さを完了）、`query_timeout`（1問の上限）、`total_timeout`（全体の上限）、`memory_limit`（メモリーの上限）、`interrupted`（シグナル）、`unknown`（その他の未決着）、`inconsistent`（合法な経路が消失）のいずれかです。1問が未決着でも他の目標を調べます。経路の検査の未決着、全体の時間、メモリーの上限、シグナルのどれかで探索が止まると `stop_reason` も記録します。シグナルの場合は、`--details` のない短いレポートにも記録します。取得済みの証拠は保持します。簡単にしている途中で止まった証拠には、不要なリセットパルスや範囲外の読み出しが残ることがあります。

深さ32以上では、8サンプルを調べた後、残りの範囲をまとめて検査できるか試します。どの合法な状態でも現在の入力を繰り返せば経路を延長できることと、未検出の目標が新たに成立しないことの両方を確認します。確認できなければ通常の探索を続けます。`checked_samples` にはまとめて確認した範囲も含めます。判定は指定した深さに限ります。

### アサーションの前提条件を確認する

`build/kirimasim-formal-native --antecedents toggle 5 examples/toggle.sv out-trigger` は通常の検査に続けて、各 `assert` の含意の前件や即時検査を実行する条件が成立するかを調べます。仮定を満たす入力と状態を使い、残り時間を共有します。診断の結果は通常の判定と終了値に影響しません。`--details` も有効になります。

`properties[].antecedent` の `status` は `REACHED`、`NOT_REACHED`、`INCONCLUSIVE` のいずれかです。到達した場合、`sample` は前件が成立した時点、`completion_sample` は後件の最後の条件を観測する時点です。後件の成否にかかわらず、そこまで合法な経路が必要で、`trace` はそこまで含みます。`checked_samples` は後件の観測時点を基準に数えます。未達は指定した深さに限ります。

### 1ビットの帰納的検査（試験機能）

`--induct LABEL TOP SOURCE.sv NEW_DIR` で、一つの assert の違反または cover の到達を目標にします。深さの指定は不要です。次の例では、任意の状態から 1 回遷移したときの `ap_flip` を調べます。

```bash
build/kirimasim-formal-native --induct ap_flip --invariant "1'b1" toggle examples/toggle.sv out-flip
cat out-flip/induction.json
```

状態だけを使う同周期の性質では、既定の候補 `P` は目標の否定です。入力を参照する性質や次周期含意には `--invariant EXPR` で候補を指定します。式にはレジスタ名、`1'b0`、`1'b1`、括弧、`! ~ == != & ^ | && ||` が使えます。優先順位は SystemVerilog と同じです。入力、クロック、履歴、未知値は使えません。

`induction.json`（`kirimasim-formal/induction/1`）には候補、目標、仮定のラベル、時間予算、信号表、版、次の3項目の結果を記録します。

| 検査 | `SAT` になる条件 |
| --- | --- |
| `initiation` | 仮定を加える前の初期状態で `P` が偽になる |
| `closure` | `P` を満たす任意の状態から、現在の仮定に従う 1 遷移で `P` が偽になる |
| `exclusion` | `P` を満たす状態で仮定のもとで目標が成立する。次周期含意では両時点に仮定を課す |

3項目すべてが `UNSAT` で、仮定をずっと満たし続ける経路もあれば `ALL_UNSAT`（終了値0）です。一つでも `SAT` なら `CANDIDATE_REJECTED`（1）です。3項目が `UNSAT` でも、サンプル `first_illegal` に到達する合法な経路がなければ `INCONSISTENT`（2）です。残りは `INCONCLUSIVE`（4）です。未決着の項目には理由を付けます。終わりのない経路の根拠は、[`--find-invariant`](#不変条件の探索試験機能) と同じ形で `legal_paths` に記録します。`SAT` の `frames` は初期状態から到達できない場合もあります。通常の `report.json` は出力しません。

### k 帰納法（試験機能）

`--k-induct LABEL TOP K SOURCE.sv NEW_DIR` は指定した `assert` だけを検査します。K は1〜255です。オプションを繰り返すと、複数のアサーションをまとめて検査します。スカラーとベクターを扱い、仮定は同一時点のものに限ります。対象は同一時点の検査と、`req |=> ack` や `1'b1 |=> $stable(q)` のように全条件を1周期後に判定する検査です。共通試験の `guard.sv` で試せます。

```bash
build/kirimasim-formal-native --k-induct ap_safe guard 2 ../kirimasim-formal-tests/rtl/guard.sv out-k
cat out-k/k-induction.json
```

`k-induction.json` の `checks.base` は初期状態から `first_sample`（0または1）以降の K 回の観測を調べます。`checks.step` は任意の状態から始め、連続して K 回成立した後に失敗する経路を探します。失敗する検査が最初に読む時点までに、同じ状態を2回通る経路は除外します。

アサーションは、正しくても単独では帰納的でないことがよくあります。その場合は、支えになるアサーションを加えます。下の例は教材の FIFO です。基底では全部を検査します。帰納段階では、成立する K 回の観測で全部を仮定し、最後に失敗する経路を1つずつ探します。

```bash
build/kirimasim-formal-native --k-induct ap_flags --k-induct ap_count fifo_formal 2 fifo.sv out-k
```

複数のラベルを指定すると、`target` と `checks` の代わりに、`targets` にアサーションごとの `id` と `checks` を記録します。帰納段階の `UNSAT` はほかのアサーションに依存するので、全体が `ALL_UNSAT` のときだけ成立と判断します。`SAT` のアサーションは、強めるか、支えを加える対象です。

状態はレジスタとメモリーの値で区別します。入力、リセットのパルス、メモリーの範囲外から読んだ値は含めません。前周期の値を使う場合は `step_history_samples` が1になります。帰納段階の `frames` は履歴用の先頭1時点を含む K+2 個で、同じ状態に戻れるのは最後の時点だけです。`1'b1 |=> P` で P が現在の値だけを使う場合は、`disable iff` がなければ帰納段階の履歴を省きます。経路に必要なパルスと範囲外の読み出しは、`reset_pulses` と `unknown_reads` に記録します。

| 結果 | 終了値 | 読み方 |
| --- | --- | --- |
| `BASE_FAILED` | 1 | 初期状態からの実反例が `checks.base.frames` にある |
| `STEP_SAT` | 4 | 帰納段階にだけ反例がある。開始状態への到達は未確認 |
| `ALL_UNSAT` | 0 | どの問いにも反例がなく、仮定をずっと満たし続ける経路もある |
| `INCONSISTENT` | 2 | 基底かその後で合法経路が途切れ、サンプル `first_illegal` に到達しない。それより前の反例は保持する |
| `INCONCLUSIVE` | 4 | 時間切れなどで未決着か、`legal_paths` が決まらない |

合法な経路が到達しないサンプルについて、証明は何も示しません。そこで、基底と帰納段階がすべて `UNSAT` なら、終わりのない経路があるかも調べます。根拠は [`--find-invariant`](#不変条件の探索試験機能) と同じ形で `legal_paths` に記録します。`formula` では、1サンプルだけを読むアサーションが成り立つことを使う場合があります。

この出力は試験用です。証明書の外部検査は行わず、共通の `report.json` も出力しません。

### 不変条件の探索（試験機能）

`--find-invariant LABEL TOP SOURCE.sv NEW_DIR` は、アサーションがすべてのサンプルで成り立つ理由を探します。K も、支えになるアサーションも要りません。対象は `--k-induct` と同じです。上の FIFO の `ap_flags` は、単独では K=8 まで帰納段階が `SAT` ですが、リセット後のどの状態でも `count == reference_count` が成り立つことから証明できます。

```bash
build/kirimasim-formal-native --find-invariant ap_flags fifo_formal fifo.sv out-inv
cat out-inv/invariant.json
```

`invariant.json`（`kirimasim-formal/invariant/1`）の `invariant` に節を並べます。節は `!s[0] || !s[1]` のような、レジスタのビットの論理和です。`!past_valid || count == reference_count` のように、レジスタ全体の関係で終わることもあります。すべての節は、仮定のもとで到達できるどの状態でも成り立ち、そこからアサーションが失敗することはありません。空のリストは、どの状態から始めても成り立つという意味です。オプションを繰り返すと、複数のアサーションに共通する1つの不変条件を探します。

探索の結果は、そのままでは信用しません。新しいソルバーで `--induct` の3つの検査がすべて `UNSAT` になった不変条件だけを報告します。`exclusion` はアサーションごとに調べます。それぞれの問い合わせは `formula` に示す SMT-LIB 2 のファイルにも書き出すので、別のソルバーで確かめられます。答えが `unsat` なら一致です。

```bash
for query in out-inv/*.smt2; do yices-smt2 "$query"; done
```

| 結果 | 終了値 | 読み方 |
| --- | --- | --- |
| `INVARIANT_FOUND` | 0 | 不変条件がすべての検査に通り、仮定をずっと満たし続ける経路もある |
| `FAILED` | 1 | 有界検査で見つけた初期状態からの反例が、対象の `checks.base.frames` にある |
| `INCONSISTENT` | 2 | 仮定が矛盾する。サンプル `first_illegal` に到達する合法な経路がない |
| `INCONCLUSIVE` | 4 | 探索か検査が時間の制限で止まったか、`legal_paths` が決まらない。理由は `reason` に示す |

- 探索の深さには上限がないので、大きい設計では `--total-timeout-s` を指定してください。探索の前に、乱択した合法な経路から、等しい値、一定の和や差、上限、FIFO の内容を推測します。幅の広いレジスタや大きいメモリーについてほかの事実が必要な設計では、非常に長くかかることがあります。
- `depth` は有界検査で調べたサンプル数です。最初に8サンプルを調べます。途中の問い合わせが時間切れになれば、その手前までを調べた範囲として探索に進みます。それより長い失敗の経路が見つかると、その失敗まで調べ直します。そのため、さらに後で失敗する別のアサーションは `UNSAT` のままになることがあります。
- 仮定がどこかのサンプルで矛盾すると、そこで経路がなくなり、証明はその先について何も示しません。そこで、終わりのない経路があるかを調べ、根拠を `legal_paths` に記録します。`formula` があれば、不変条件を満たす合法なサンプルには、必ず合法な次のサンプルがあります。`frames` があれば、合法な経路の最後のサンプルが、サンプル `loop_start` と同じ状態と入力に戻ります。256サンプルまでにどちらも示せなければ、不変条件が検査に通っていても `INCONCLUSIVE` です。[Q30](docs/faq.ja.md#q30-不変条件があるのに-inconclusive-になるのはなぜですか) に例を示します。
- 通常の `report.json` は出力せず、共通の判定 `PROVEN` も使いません。

### 反例と到達例を波形で確認する

`--details` で信号表を付け、[再生ツール](tools/replay.py) に `report.json`、ラベル、未作成のディレクトリを渡します。`KIRIMASIM` には信頼できる kirimasim 実行ファイルのパスを設定します。`--source` と `--sim` を両方省くと、試験用の `stimulus.sv` と、2値の証拠を表す `witness.vcd` だけを作成します。

```bash
tmp=$(mktemp -d build/replay.XXXXXX)
build/kirimasim-formal-native --details shift 6 examples/shift.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_pattern "$tmp/waves" \
  --source examples/shift.sv --sim "$KIRIMASIM"
```

`k-induction.json` か `invariant.json` と、検査対象のラベルも指定できます。`BASE_FAILED` か `FAILED` の `checks.base.frames` に限り、初期状態からの反例を `reset_pulses` も含めて再生します。`STEP_SAT` は到達できない状態から始まる可能性があるため、再生ツールは出力先を作らずに終了値2で拒否します。

実行時には元の単一ファイルの設計を4値でシミュレーションし、`replay.vcd` の各立ち上がり直前の入力と状態を照合します。並行 `cover` は最後のサンプルで到達し、それ以前には未達であることを確認します。`assert` はラベルと `assert property` または `assert (...)` が同じ行に単独である場合に、既定の違反診断の行、階層、時刻を確認します。即時 `cover` の到達記録がない場合や独自のエラーメッセージなどで照合できないときは終了値1で、ログは出力先に残ります。出力と照合の成功は0、引数や証拠の形式の誤りは2です。

初期値が任意のレジスターには `--deposit q` のように状態名を指定できます。全ビットが X の場合にだけ最初の立ち上がり前に反例の初期値を書き、直ちに解放します。複数の状態には繰り返し指定します。親の信号が子のレジスターを表す場合、詳細出力の `signals` の `storage` に格納先の階層名が入ります。

[メモリーの例](examples/ram.sv)は4ワードの初期値を個別に指定します。各ワードはテストベンチ内の観測用信号に接続します。配列の一部には `force` を使えないため、指定された全ビット X のワードに初回だけ手続き代入します。この方法で再生するには、別の手続きからの書き込みを許す設計が必要です。`always_ff` による書き込みがある配列には使えません。

```bash
tmp=$(mktemp -d build/ram.XXXXXX)
build/kirimasim-formal-native --details ram 5 examples/ram.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_read "$tmp/waves" \
  --source examples/ram.sv --sim "$KIRIMASIM" \
  --deposit 'mem[0]' --deposit 'mem[1]' --deposit 'mem[2]' --deposit 'mem[3]'
```

## 対応範囲

- トップは1個、ANSI ポート、クロックは `@(posedge clk)` です。入力とレジスタは1〜4096ビットの整数型または1次元のパックドベクターです。`logic` も2値として扱い、未初期化の状態は任意の値から開始します。宣言の初期値には定数式を使えます。
- 加減算、符号付き・符号なし比較、論理・ビット・リダクション演算、連接、複製、三項演算子、整数のキャスト、`$signed`、`$unsigned`、整数の `localparam` を使えます。定数どうしなら、乗算やシフトなどほかの演算子も使えます。幅と符号は slang が確定した型と変換に従います。
- ビットと固定範囲の読み書きでは、昇順、降順、非ゼロの下限を扱います。開始位置が定数の `+:` と `-:` も使えます。ビットの添字は型の全ての値が宣言範囲に収まる場合に変数も使えます。プロセス間で駆動範囲が重なる場合や未駆動のビットが残る場合は拒否します。
- モジュール内部で、固定長のアンパックド配列を1次元、最大256ワードまで使えます。初期値はワードごとに任意です。定数の添字か、任意の幅のアドレス式で読み書きします。範囲外のアドレスでは、書き込みは無視され、読み出しは不明な値になります。その値が必要な証拠では、`unknown_reads` に記録します。詳しくは [Q24](docs/faq.ja.md#q24-メモリーの範囲外のアドレスはどう扱われますか) を参照してください。クロック付きの書き込みに対応し、右辺は更新前の値です。各ワードを `mem[0]` のような名前で `trace` に記録します。
- 組合せ論理では `assign`、初期化子付きの `wire`、`always_comb`、`always @*` を扱います。信号全体に代入し、手続き内ではブロッキング代入を使います。組合せループや値が決まらない経路は拒否します。
- クロック付きプロセスと組合せ論理の `for` は、開始値、条件、更新が定数なら展開します。変数はループの中でもモジュールでも宣言できます。ループの外では参照できず、`trace` にも現れません。
- 整数の `parameter` は既定値と子インスタンスでの上書きに対応します。`$clog2` は定数の引数のみです。`enum` と通常の `case` を扱い、最初に一致した項目を選びます。`assert` の `else $error("メッセージ");` は文字列リテラル1個に限り受理し、動作は実行しません。
- always_ff と always、if/else、順次ブロック、ノンブロッキング代入を扱います。同一プロセス内の競合は最後の有効な代入を優先し、右辺は更新前の状態を参照します。複数ドライバーは拒否します。`unique if` と `priority if` は通常の `if` と同じ遷移を作り、修飾子に由来する違反は検査しません。
- `always_ff @(posedge clk or negedge rst_n)` のように、クロック付きプロセスごとに非同期リセットを1つ使えます。本体は1つの `if` とし、最初の分岐で有効な値を調べて定数を代入します。リセットは1ビットの入力とレジスタのビットから作れます。ポートや継続的代入を通してもかまいません。負論理の `rst_n && !clear` のように、どれか1つで有効になる組合せに限ります。リセットを作るレジスタ自身にもリセットを付けられますが、自分に依存するリセットは使えません。立ち上がりの間だけのリセットパルスも探索します。パルスが必要な証拠では、`trace` と並ぶ `reset_pulses` に位置を記録します。`--k-induct` と `--find-invariant` でも使えますが、`--induct` は拒否します。時点の数え方は [Q28](docs/faq.ja.md#q28-非同期リセットはどう扱われますか) で説明します。
- 名前付きの並行 assert、assume、cover を扱います。同じ時点の含意と次周期含意を `assert` と `assume` に使えます。`cover` は含意を含まないシーケンスを使います。
- 固定遅延 `##N`（N ≧ 0）と単一の式の連続反復 `[*M]`（M ≧ 1）を使えます。展開後の条件は前件と後件が各256個以内、全体の長さは256時点以内です。`assert` と `assume` は各条件が必要な時点で検査し、`cover` は列全体が一致した時点で成立します。可変長のシーケンスは対象外です。
- 直前のサンプルが必ずある位置で、1引数の `$past`、`$rose`、`$fell`、`$stable`、`$changed` を使えます。入れ子にできません。即時の検査では、`if (past_valid)` のように、初期値からサンプル0で偽と分かる条件の中で使えます。立ち上がりと立ち下がりは最下位ビット、安定と変化は式全体で調べます。複数時点の仮定を含む場合や、検査項目が3時点以上にわたる場合は1時点ずつ探索します。`--induct` は同一時点の仮定と単純な検査項目に限ります。
- 名前付きの並行プロパティで `disable iff` と `default disable iff` を使えます。条件では入力とレジスタを参照できます。検査の最初のサンプルのエッジ直後から、最後のサンプルのエッジ直後までのどこかで条件が真なら、その検査は違反にも到達にもなりません。明示した条件は既定の条件に優先し、即時アサーションには影響しません。`assume` は1サンプルで終わるものに限ります。複数サンプルにわたるプロパティでは、入力かレジスタを1つだけ読む項の論理和を条件とし、`always_comb` の信号は使えません。レジスタは1回の代入で次の値になる必要があります。`--antecedents` は、取り消されなかった検査の前件だけを数えます。`--k-induct` と `--find-invariant` でも使えますが、`--induct` は拒否します。時点の数え方は [Q27](docs/faq.ja.md#q27-disable-iff-はいつ検査を取り消しますか) で説明します。
- `always` と `always_ff` の `@(posedge clk)` 内で、名前付きの即時 `assert`、`assume`、`cover` を使えます。`if` や `case` で選ばれた文だけをノンブロッキング代入の更新前の値で評価します。名前付きブロックはラベルの階層に含めます。遅延評価や成功時の処理は拒否します。
- 各時点で仮定を先に確認します。経路が途中で消失した場合は first_illegal と、それより前に見つかった反例を保持します。最後の時点で始まった未完了の次周期含意は次の深さで検査してください。
- 階層と `generate` を展開し、`left.ap_sample` や `lane[1].unit.u.copy` のようにトップからの相対名を付けます。子の `clk` はトップの `clk` に直結します。子の出力は幅、符号、範囲の合う信号全体に接続し、その状態を親での信号名で1回だけ記録します。未接続ポート、`inout`、インスタンス配列、式からの階層参照には対応しません。
- パッケージや $unit の信号の参照、配列ポート、配列全体の代入、信号の乗除算、開始位置が変数の部分選択、明示 X/Z（定数の左辺で結果が決まる `&&` と `||` の右辺を除く）、複数の信号がそろって有効になる非同期リセット、複数クロック、一般の SVA は初期版の対象外です。深さの上限がない結果を出すのは、試験機能の帰納的検査と不変条件の探索だけです。重要な入力の組合せは明示的な cover で検査します。空虚性全般の自動検査は未実装です。
- Z3 の1問あたりの既定の制限は3秒です。入力は信頼できるローカルファイルに限ります。

## 資料

このリポジトリの資料は、すべて英語版と日本語版があります。共通仕様は日本語だけです。

| 読む資料 | 内容 |
| --- | --- |
| [フォーマル検証入門](docs/getting-started.ja.md) | 1ビットの回路で、反転するはずの出力が変わらない反例を読み解く。ビルド前でも表を追って学べる |
| [用語集](docs/glossary.ja.md) | SVA の記号、BMC、Z3 の応答、`report.json` の項目 |
| [よくある質問（FAQ）](docs/faq.ja.md) | 検査の深さの決め方、カバーが未達のときの切り分け、終了値とエラーへの対処 |
| [開発計画](docs/development-plan.ja.md) | 今後の段階、完了条件、先に決めること |
| [性能の記録（2026年12月23日）](docs/notes/performance-2026-12-23.ja.md) | 基準の回路、時間とメモリー、速度を決めているもの |
| [検証記録（2026年12月17日）](docs/notes/validation-2026-12-17.ja.md) | 共通試験の固定版、反例の波形、全遷移表の照合、ビルド時間と再現方法 |
| [レビューの記録（2026年12月13日）](docs/notes/review-2026-12-13.ja.md) | 確認した環境、見つけた問題、まだ確認していないこと |
| [開発引き継ぎ](HANDOFF.ja.md) | Claude Code の開始点、次の作業、変更前に再現する手順、実装の読み順 |
| [共通仕様 0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md) | 2つの検証器に共通の入力と結果の契約、終了値、段階別の開発順序 |
| [CLI](src/main.cpp)・[入力検査](src/frontend.cpp)・[中間表現](src/model.hpp)・[Z3 変換](src/encoding.cpp)・[探索](src/search.cpp)・[報告](src/report.cpp) | 入力の読み取りから `report.json` までの実装 |
| [スモークテスト](tests/smoke.py) | 判定結果、反例の時点、止めるべき入力と未対応の入力の実例 |
| [乱択差分試験](tests/random_diff.py) | 乱数で作った設計の判定と反例を、仕様から書いた全列挙と比べる |
| [例題](examples/toggle.sv) | 実行方法で使うトグル回路と、assert 2件、cover 1件 |

## kirimasim シリーズ

このリポジトリは kirimasim シリーズの一つとして開発しています。検証器は kirima-meta の管理対象ではありません。

![kirimasim-formal-tests は 2 つの検証器を同じ設計と深さで実行して独立の期待値と照合し、指定すれば反例を kirimasim で再生する。kirimasim-unr は U1 で 2 つの検証器に到達例を探させる予定。kirimasim-formal は svlang と CaDiCaL、このリポジトリは slang と Z3 を使う。slang は kurochan001 のフォークの固定版 1340a98f で、kirimasim も同じ版を使う。](docs/diagrams/related-repositories.ja.svg)

| リポジトリ | この検証器との関係 |
| --- | --- |
| [kirimasim](https://github.com/kurochan001/kirimasim) | SystemVerilog シミュレータ本体です。同じ固定版の slang を使い、既存のビルドから slang を流用できます。反例は kirimasim の 4 値のシミュレーションで再生できます |
| [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal) | InFormal のフォークです。追加の CLI が同じ引数と結果形式で有界検査を実行し、反例を VCD で出力します |
| [kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) | 2つの検証器に共通の仕様と試験です。同じ入力を両方に与え、独立の期待値と照合します |
| [kirimasim-unr](https://github.com/kurochan001/kirimasim-unr) | 未達のカバレッジ点を分類するツールです。U1 で到達例の探索に使い、U1b で kirimasim-formal と比較します。P1.3 と P4a はその要求 N1、N2 に応えます |
| [slang](https://github.com/kurochan001/slang) | kurochan001 の slang のフォークです。固定コミット `1340a98f` で設計を解析します |

## ライセンス

新規コードのライセンスは Apache License 2.0 with LLVM Exceptions（`Apache-2.0 WITH LLVM-exception`）です。kirimasim と同じライセンスです。[ライセンス全文](LICENSE)

依存は slang [1340a98f・MIT](https://github.com/kurochan001/slang/blob/1340a98f4ff8bf99fbde96724772d7c2caace103/LICENSE)、Z3 [430d19e6・MIT](https://github.com/Z3Prover/z3/blob/430d19e697e2ec9bad79ff210d41b4a7a5fcfa3e/LICENSE.txt) を基準にします。第三者の実行物は同梱していません。再配布前にビルドに含める推移的依存と表示条件を確認してください。
