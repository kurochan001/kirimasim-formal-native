# kirimasim-formal-native

本プロジェクトの開発に AI を利用しています。人が仕様と変更の採否を判断します。[AI 開発方針](AI_POLICY.ja.md)

[English](README.md)

[開発の状況](#開発の状況) · [仕組み](#仕組み) · [ビルド](#ビルド) · [実行方法](#実行方法) · [対応範囲](#対応範囲) · [資料](#資料) · [kirimasim シリーズ](#kirimasim-シリーズ) · [フォーマル検証入門](docs/getting-started.ja.md) · [証明の手引き](docs/unbounded-proofs.ja.md) · [リファレンス](docs/reference.ja.md) · [対応構文](docs/supported-syntax.ja.md) · [用語集](docs/glossary.ja.md) · [FAQ](docs/faq.ja.md) · [開発計画](docs/development-plan.ja.md) · [共通仕様](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

[![共通仕様は 0.2](https://img.shields.io/badge/spec-0.2-875400)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)
[![P1.1 は完了](https://img.shields.io/badge/P1.1-done-40556B)](#開発の状況)
[![C++23](https://img.shields.io/badge/C%2B%2B-23-00599C?logo=cplusplus&logoColor=white)](#ビルド)
[![Linux](https://img.shields.io/badge/OS-Linux-FCC624?logo=linux&logoColor=black)](#ビルド)
[![macOS](https://img.shields.io/badge/OS-macOS-000000?logo=apple&logoColor=white)](#macos)
[![ライセンス：Apache-2.0 WITH LLVM-exception](https://img.shields.io/badge/license-Apache--2.0%20WITH%20LLVM--exception-blue)](LICENSE)

### 商用シミュレータおよびその他の商用EDAツールの取り扱い

商用製品のライセンス契約では、リバースエンジニアリング、競合製品の開発を目的とした利用、比較・評価結果の公開などが制限されている場合があります。

本プロジェクトでは、ライセンス契約への抵触を防ぎ、開発の独立性と検証の再現性を確保するため、個々の製品のライセンス条件にかかわらず、以下の行為を禁止します。

- 本プロジェクトの開発・調査・比較・検証を目的として、商用シミュレータやその他の商用EDAツールを実行すること
- これらの製品との動作・性能・実行結果の比較
- リバースエンジニアリングや内部動作の調査
- 上記の行為を第三者に依頼すること
- これらの製品の出力や診断情報を利用・投稿すること

第三者が取得した結果や、匿名化した抜粋・要約も禁止の対象です。ファイルの添付や外部リンクによる共有も禁止します。

実装や検証の根拠には、公開された規格・仕様、自作の最小再現例、解析解、独立した参照モデル、[プロジェクトが認めたオープンソースツール](docs/OPEN_SOURCE_TOOLS.ja.md)を使用してください。

## プロジェクトの概要

kirimasim-formal-native は、SystemVerilog の同期回路を有界モデル検査（BMC）で調べる、独自実装の検証器です。[固定版の slang](https://github.com/kurochan001/slang/tree/kirimasim-8970e0b1-1) で設計を展開し、型が確定した AST から各サンプルの遷移と検査条件を作って、Z3 で順に判定します。指定した深さまでに assert の違反や cover の到達があれば、入力とレジスタの値の列を反例として出力します。

InFormal のフォークである [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal) とは、SV の変換とソルバーを分けています。2つの検証器の結果は、[kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) が同じ入力と独立の期待値で検査します。[シミュレータ本体の kirimasim](https://github.com/kurochan001/kirimasim) · [共通仕様](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

フォーマル検証にまだ詳しくない人は、[フォーマル検証入門](docs/getting-started.ja.md)から読んでください。1ビットの回路を使って、反転するはずの出力が変わらない反例を読み解きます。ビルド前でも表を追って学べます。SVA の記号、BMC、Z3 の応答、`report.json` の項目は[用語集](docs/glossary.ja.md)で調べられます。検査の深さの決め方、カバーが未達のときの切り分け、終了値とエラーへの対処は[よくある質問（FAQ）](docs/faq.ja.md)にあります。

## 開発の状況

クロックが1つまたは複数の同期回路を有界検査できます。クロックの両方のエッジを使う回路にも対応しています。試験機能では、深さに限りのない証明もできます。教材の38課題は、すべて有界検査の結果がフォークと一致し、証明を求める8課題も成立しました。共通試験の件数と再現方法は[検証記録](docs/notes/validation-2026-12-17.ja.md)にあります。

| 段階 | 内容 | 状態 |
| --- | --- | --- |
| P1 | 1ビットの BMC、2つの設計、共通の回帰ランナーとの結合 | 完了。共通テストの42実行、26証拠、6組の再生が期待に一致 |
| P1.1 | 入力検査の穴ふさぎ、乱択差分試験 | 完了（[PR #1](https://github.com/kurochan001/kirimasim-formal-native/pull/1)） |
| P1.2 | CI、ビルドの検査、版の表示、シリーズへの登録 | [CI](HANDOFF.ja.md#main-の-ci) は main と PR の両構成で成功。[kirima-meta#9](https://github.com/kurochan001/kirima-meta/pull/9) でシリーズの管理対象に登録 |
| P1.3 | 時間予算、未達の理由、信号表（kirimasim-unr N1） | 共通仕様 0.3 案をオプションで試せます。従来の呼び出しは 0.2 の出力を維持 |
| P4a | 1ビット範囲の帰納的検査（kirimasim-unr の要求 N2） | `--induct` で候補と3項目の結果を `induction.json` に出力。連携形式は試験中 |
| P2 | 多ビット、組合せ論理、定数、部分更新、階層ラベル | M0〜M7 の例題を検証。ポートや式の制限は対応範囲を参照 |
| P3 | 配列、リセット、SVA、反例の再生 | 小規模メモリー、波形の出力・照合、即時アサーション、上限のあるシーケンス、サンプル比較、`disable iff`、非同期リセット、`for` ループを実装。教材38課題をすべて有界検査できる。対応範囲の拡張を継続 |
| P4〜P7 | k 帰納法、IC3/PDR、性能と配布、外部ツールとの比較 | 複数のアサーション、`disable iff`、非同期リセットを扱う k 帰納法と、不変条件の自動探索の試験機能、P6 の探索短縮、関連する目標の組ごとのソルバー、メモリーの上限、シグナルを受けたときのレポートを実装。教材の証明8課題が成立。残りは計画段階 |

段階ごとの作業と完了条件は[開発計画](docs/development-plan.ja.md)に、その根拠は[2026年12月13日のレビューの記録](docs/notes/review-2026-12-13.ja.md)にあります。次の作業の手順は[開発引き継ぎ](HANDOFF.ja.md)にあります。

## 仕組み

検査器は、SV ファイルを slang で読み、対応範囲を調べてから、時点ごとに Z3 へ問い合わせます。対応範囲の外の入力は、出力先を作る前に終了値 2 で止めます。対応範囲の中では、仮定を満たす経路が残るかを先に確かめ、続けて目標ごとに違反または到達を探します。

![検査の 6 つの手順。引数、slang による読み込み、対応範囲の検査のどこかで止まると終了値 2 で、レポートも出力先も作らない。出力先を作った後、時点 0 から DEPTH − 1 まで、遷移と仮定を加えて合法な経路が残るかを Z3 に問い、残らなければ INCONSISTENT。残れば目標ごとに assert の違反と cover の到達を問う。最後に report.json を書き、終了値は 0、1、4 のいずれか。](docs/diagrams/how-it-works.ja.svg)

## ビルド

Linux または macOS で、CMake 3.28 以上、C++23 対応コンパイラー、Ninja、Python 3.12 以上、Git を使います。検証した環境は Linux の GCC 14.2、CMake 3.31.10、Python 3.12 と、macOS（arm64）の Apple clang 21、CMake 4.4.4、Python 3.14 です。Linux の GCC 13.3 と CMake 3.28.3 でも slang をソースから、Z3 を wheel から使う構成を確認しています。Linux の CI は GCC 13 と 14 でビルドと回帰試験を行い、GCC 14 では ASan と UBSan も使います。下記の方法を一つ選んでください。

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

[CI](.github/workflows/native.yml) は [kirimasim-formal-tests の固定版](https://github.com/kurochan001/kirimasim-formal-tests/tree/94406eec6fb3a6a11aadfd1f19f5f0b330826bda) の参照モデルを使い、ビルドした検査器を直接試験します。信頼できるチェックアウトが隣にあれば、既存のビルドで次のように実行できます。macOS では `build` を `build-macos` に読み替えます。

```bash
cmake -S . -B build -DKF_SHARED_TESTS="$PWD/../kirimasim-formal-tests" -DKF_WARNINGS_AS_ERRORS=ON
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
```

`native-shared` は1ビットの有界検査317件と多ビットの有界検査100件、階層の12件に加え、演算子148件とプロパティ196件を確認します。計773件のうち22件は変数による除算の拒否と診断位置を確認します。Linux の GCC 14 リリースビルドでは、SHA-256 を照合した kirimasim 0.7.5 で反例も再生します。

`KF_SHARED_TESTS` を省略した新規ビルドでは、スモーク、クロックの名前とエッジ、複数のクロック、ゲートされたクロック、ゲートのほかの書き方とパルスの終わり、レジスタが作るクロック、入力が選ぶクロック、動作中にクロックを切り替える回路、クロックの両エッジ、周期を指定したクロック、データで開閉するラッチ、古い設計や大きな設計の書き方、公開設計が使う細かな書き方、ラベルのないアサーション、レジスタと組合せ論理が混ざった信号、ループで一部ずつ代入する信号、組合せ論理のブロックにある検査とクロックのない設計、C の関数、`inout` ポートと複数の駆動元が共有するネット、シミュレーションを終える設計、乱択差分、CLI、時間予算、メモリーの上限とシグナル、帰納的検査とその乱択差分、多ビットの個別例と乱択差分、組合せ論理、入れ子の式の演算子、関数とタスクとループとブロック内の変数、ベクトルの一部への代入、別々のビットを通して自分自身に依存する信号、拒否したときに示す位置、独立した部分を持つ設計、定数と分岐、階層、深い検査の個別例と乱択差分、メモリー、メモリーの読み書きを追う探索、X のリテラル、ループ、即時アサーション、固定遅延、連続反復、サンプル比較、最初のエッジより前の値、`===` による比較、どこからも読まれない論理、X との比較、目標の選択、仮定の検査、`--free` で任意の値にする信号、`--stable` で固定する内側の信号、一部のビットにだけ駆動元がある信号、アサーションのアクション、前件の到達性、反例の出力、固定長シーケンス、何通りかの長さを持つシーケンス、名前付きのシーケンスとプロパティ、初期値、`disable iff`、複数の信号で決まる `disable iff`、非同期リセット、レジスタを使うリセットと `disable iff`、複数の信号で決まるリセット、ベクトルのビットを使うリセット、遅延、同じレジスタに代入する2つのプロセス、可変ビット選択、宣言範囲の外に及ぶ選択、パックドの構造体と配列、アンパックド配列、k 帰納法、複数アサーションの k 帰納法、リセットを含む k 帰納法、不変条件の探索、レジスタ間の関係の探索、小さい回路の性能測定、ビルド設定の89試験が動きます。別のビルドに `-DKF_SANITIZERS=ON` を指定すると検査器に ASan と UBSan が付きます。[個別の実行方法](HANDOFF.ja.md#共通テストの使い方)も参照してください。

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

### 検査の種類

まず有界検査で反例を探し、なくなったら、すべてのサンプルを調べる検査に進みます。

![4 つの検査が確かめる範囲。有界検査はサンプル 0 から DEPTH − 1 まで。k 帰納法は、最初の K 回を基底で、残りを帰納段階で補う。不変条件の探索と --induct は、すべてのサンプルを一度に示す。](docs/diagrams/what-each-check-covers.ja.svg)

| 検査 | 呼び出し方 | 調べる範囲 | 状態 |
| --- | --- | --- | --- |
| 有界検査 | `TOP DEPTH SOURCE.sv NEW_DIR` | 指定した深さまで | 共通仕様 0.2 |
| [k 帰納法](#k-帰納法試験機能) | `--k-induct LABEL TOP K SOURCE.sv NEW_DIR` | すべてのサンプル | 試験機能 |
| [不変条件の探索](#不変条件の探索試験機能) | `--find-invariant LABEL TOP SOURCE.sv NEW_DIR` | すべてのサンプル | 試験機能 |
| [候補の検査](#1ビットの帰納的検査試験機能) | `--induct LABEL TOP SOURCE.sv NEW_DIR` | すべてのサンプル。1ビットの信号だけ | 試験機能 |

選び方と、続けて実行できる例は[証明の手引き](docs/unbounded-proofs.ja.md)にあります。全オプション、終了値、JSON の項目は[リファレンス](docs/reference.ja.md)にまとめました。

有界検査で到達だけを調べるには、`--goals cover` を付けます。たとえば次のコマンドは、`cp_pattern` の到達を調べ、`ap_shift` と `ap_hold` は `skipped` に載せます。アサーションだけなら `--goals assert` を使います。どちらも仮定はそのまま使い、判定は選んだ目標だけに適用されます。

```bash
build/kirimasim-formal-native --goals cover shift 5 examples/shift.sv out-cover
```

時間のかかる目標を調べるには `--profile` を追加します。`report.json` の `profile.properties.goals` で、ラベルごとの所要時間、ソルバーの実行回数、最も時間を使ったサンプルを比較できます。[計測値の読み方](docs/reference.ja.md#目標別の計測)も参照してください。

### 子の仮定を上位の設計が守るか確かめる

子の回路が「データがあるときだけ読み出す」と仮定している場合、その仮定を検査全体でアサーションとして扱うと、呼び出し側がこの条件を守るか確かめられます。[例題](examples/contracts.sv)では空のバッファーを読めてしまいます。最初のコマンドはサンプル0で `u.has_word` の違反を見つけます。次のコマンドはトップより下の仮定をすべて `u.empty_after_read` と一緒に検査します。

```bash
build/kirimasim-formal-native --check-assumption u.has_word contracts 5 examples/contracts.sv out-contract
build/kirimasim-formal-native --check-assumptions-below-top --k-induct u.empty_after_read contracts 2 examples/contracts.sv out-joint
```

どちらも終了値1が期待値です。`take` への代入を `request` から `request && full` に直し、別の出力先を指定すると修正を確かめられます。子のリセットや外部入力の条件を仮定に残すには、2つ目の形式に `--keep-assumption LABEL` を追加します。最初のサンプルだけを制約する仮定かどうかは自動判別しません。目標にしたラベルは `checked_assumptions`、仮定のままのラベルは `assumptions` に載ります。反例の再生には元のソースを使います。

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
- 1問が時間切れになっても、ほかの目標は調べます。取得済みの証拠は、その後に探索が止まっても残ります。

追加される項目は `budget`、`versions`、`signals`、`stop_reason` と、目標ごとの `reason`、`checked_samples` です。意味は[リファレンス](docs/reference.ja.md#reportjson)にあります。

深さ32以上では、8サンプルを調べた後、残りの範囲をまとめて検査できるか試します。まず、どの合法な状態でも現在の入力を繰り返せば経路を延長できることを確認します。次に、[関連する目標の組](docs/architecture.ja.md#目標の組分け)ごとに、未検出の目標が新たに成立しないことを確認します。確認できない組と、3時点以上にわたる目標がある組は、1時点ずつ探索します。複数時点の仮定がある場合は、すべての組を1時点ずつ探索します。`checked_samples` にはまとめて確認した範囲も含めます。判定は指定した深さに限ります。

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

`k-induction.json` の `checks.base` は初期状態から `first_sample`（どのアサーションも1回は最後まで調べられる最初のサンプル）以降の K 回の観測を調べます。`checks.step` は任意の状態から始め、連続して K 回成立した後に失敗する経路を探します。失敗する検査が最初に読む時点までに、同じ状態を2回通る経路は除外します。

アサーションは、正しくても単独では帰納的でないことがよくあります。その場合は、支えになるアサーションを加えます。下の例は教材の FIFO です。基底では全部を検査します。帰納段階では、成立する K 回の観測で全部を仮定し、最後に失敗する経路を1つずつ探します。

```bash
build/kirimasim-formal-native --k-induct ap_flags --k-induct ap_count fifo_formal 2 fifo.sv out-k
```

複数のラベルを指定すると、`target` と `checks` の代わりに、`targets` にアサーションごとの `id` と `checks` を記録します。帰納段階の `UNSAT` はほかのアサーションに依存するので、全体が `ALL_UNSAT` のときだけ成立と判断します。`SAT` のアサーションは、強めるか、支えを加える対象です。

状態は、失敗を探すアサーションが依存するレジスタとメモリーの値で区別します。それと信号を共有する仮定が依存するものも含めます。入力、リセットのパルス、メモリーの範囲外から読んだ値、2つのプロセスの順序、関係のないレジスタは含めません。最も長いアサーションが D+1 サンプルに及ぶ場合は、`step_history_samples` が D になります。帰納段階の `frames` は履歴用の先頭 D 時点を含む D+K+1 個で、先頭の K+1 個の状態はすべて異なります。`1'b1 ##N P` で P が現在の値だけを使う場合は、`disable iff` がなければ帰納段階の履歴を省きます。経路に必要なパルス、範囲外の読み出し、2つのプロセスの順序は、`reset_pulses` と `unknown_reads` に記録します。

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

`--find-invariant LABEL TOP SOURCE.sv NEW_DIR` は、アサーションがすべてのサンプルで成り立つ理由を探します。K も、支えになるアサーションも要りません。対象は `--k-induct` と同じです。どちらも、複数のサンプルに及ぶ仮定と上限のないアサーションのために[レジスタ](docs/unbounded-proofs.ja.md#覚えておくことが要る仮定とアサーション)を加え、`helpers` に示します。上の FIFO の `ap_flags` は、単独では K=8 まで帰納段階が `SAT` ですが、リセット後のどの状態でも `count == reference_count` が成り立つことから証明できます。

```bash
build/kirimasim-formal-native --find-invariant ap_flags fifo_formal fifo.sv out-inv
cat out-inv/invariant.json
```

`invariant.json`（`kirimasim-formal/invariant/1`）の `invariant` に節を並べます。節は `!s[0] || !s[1]` のような、レジスタのビットの論理和です。`!past_valid || count == reference_count` のように、レジスタ全体の関係で終わることもあります。すべての節は、仮定のもとで到達できるどの状態でも成り立ち、そこからアサーションが失敗することはありません。空のリストは、どの状態から始めても成り立つという意味です。オプションを繰り返すと、複数のアサーションに共通する1つの不変条件を探します。

探索の結果は、そのままでは信用しません。新しいソルバーで `--induct` の3つの検査がすべて `UNSAT` になった不変条件だけを報告します。`exclusion` はアサーションごとに調べます。それぞれの問い合わせは `formula` に示す SMT-LIB 2 のファイルにも書き出すので、別のソルバーで確かめられます。答えが `unsat` なら一致です。

```bash
for query in out-inv/*.smt2; do yices-smt2 "$query"; done
```

単一モジュールで仮定のない設計では、[不変条件の再検査](docs/unbounded-proofs.ja.md#元の設計でも検査する)で、数式に加えて元のアサーションと不変条件を別の検査器でも確かめられます。

| 結果 | 終了値 | 読み方 |
| --- | --- | --- |
| `INVARIANT_FOUND` | 0 | 不変条件がすべての検査に通り、仮定をずっと満たし続ける経路もある |
| `FAILED` | 1 | 有界検査で見つけた初期状態からの反例が、対象の `checks.base.frames` にある |
| `INCONSISTENT` | 2 | 仮定が矛盾する。サンプル `first_illegal` に到達する合法な経路がない |
| `INCONCLUSIVE` | 4 | 探索か検査が時間の制限で止まったか、`legal_paths` が決まらない。理由は `reason` に示す |

- 探索の深さには上限がないので、大きい設計では `--total-timeout-s` を指定してください。探索の前に、乱択した合法な経路から、等しい値、一定の和や差、上限、FIFO の内容を推測します。幅の広いレジスタや大きいメモリーについてほかの事実が必要な設計では、非常に長くかかることがあります。
- `depth` は有界検査で調べたサンプル数です。最初に8サンプルを調べます。途中の問い合わせが時間切れになれば、その手前までを調べた範囲として探索に進みます。それより長い失敗の経路が見つかると、その失敗まで調べ直します。そのため、さらに後で失敗する別のアサーションは `UNSAT` のままになることがあります。
- 仮定がどこかのサンプルで矛盾すると、そこで経路がなくなり、証明はその先について何も示しません。そこで、終わりのない経路があるかを調べ、根拠を `legal_paths` に記録します。`formula` があれば、不変条件を満たす合法なサンプルには、必ず合法な次のサンプルがあります。`frames` があれば、合法な経路の最後のサンプルが、サンプル `loop_start` と同じ値に戻ります。経路を終わらせうるのは仮定だけなので、`frames` には仮定が依存する信号だけを記録します。256サンプルまでにどちらも示せなければ、不変条件が検査に通っていても `INCONCLUSIVE` です。[Q30](docs/faq.ja.md#q30-不変条件があるのに-inconclusive-になるのはなぜですか) に例を示します。
- 通常の `report.json` は出力せず、共通の判定 `PROVEN` も使いません。

### 反例と到達例を波形で確認する

![再生の流れ。report.json の証拠から tools/replay.py がテストベンチと 2 値の波形を作り、元の設計を kirimasim で 4 値シミュレーションする。各立ち上がりの直前の値を証拠と照合し、一致すれば終了値 0、違えば 1。](docs/diagrams/replay.ja.svg)

`--details` で信号表を付け、[再生ツール](tools/replay.py) に `report.json`、ラベル、未作成のディレクトリを渡します。`KIRIMASIM` には信頼できる kirimasim 実行ファイルのパスを設定します。`--source` と `--sim` を両方省くと、試験用の `stimulus.sv` と、2値の証拠を表す `witness.vcd` だけを作成します。

```bash
tmp=$(mktemp -d build/replay.XXXXXX)
build/kirimasim-formal-native --details shift 6 examples/shift.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_pattern "$tmp/waves" \
  --source examples/shift.sv --sim "$KIRIMASIM"
```

`k-induction.json` か `invariant.json` と、検査対象のラベルも指定できます。`BASE_FAILED` か `FAILED` の `checks.base.frames` に限り、初期状態からの反例を `reset_pulses` も含めて再生します。`STEP_SAT` は到達できない状態から始まる可能性があるため、再生ツールは出力先を作らずに終了値2で拒否します。

実行時には元の単一ファイルの設計を4値でシミュレーションし、`replay.vcd` の各立ち上がり直前の入力と状態を照合します。並行 `cover` は最後のサンプルで到達し、それ以前には未達であることを確認します。`assert` は、ラベル（ある場合）と `assert property` または `assert (...)` が同じ行に単独である場合に、既定の違反診断の行、階層、時刻を確認します。ラベル付きの並行アサーションでは、`result.json` の kirimasim の版で階層名の形式を選びます。0.7.4 まではインスタンス名、0.7.5 以降はその末尾にラベルが付きます。アクション内の検査が失敗した場合と区別できるように、その検査は別の行に書いてください。即時 `cover` の到達記録がない場合や独自のエラーメッセージなどで照合できないときは終了値1で、ログは出力先に残ります。出力と照合の成功は0、引数や証拠の形式の誤りは2です。

初期値が任意のレジスターには `--deposit q` のように状態名を指定できます。全ビットが X の場合にだけ最初の立ち上がり前に反例の初期値を書き、直ちに解放します。複数の状態には繰り返し指定します。親の信号が子のレジスターを表す場合、詳細出力の `signals` の `storage` に格納先の階層名が入ります。列挙型のレジスターにも使えます。レジスターが `genblk1.q` のように名前のない generate ブロックの中にあるときは、`--compat=all` を付けてシミュレーターを動かします。付けないと、この名前がエラーになるためです。

`--stable` で指定した[設計の内側の信号](docs/faq.ja.md#設計の内側の信号を固定する)は、`force` で値を固定します。kirimasim 0.7.1 では、ポートにつながったネットに `force` を使えません。その場合は、ツールがそう知らせます。

設計が [C の関数を呼ぶ](docs/faq.ja.md#q48-c-の関数を呼ぶ設計はどう扱われますか)場合は、C コンパイラーも必要です。`cc` か、変数 `CC` で指定したものを使います。反例の値を返す関数を `imported.c` に書き出し、コンパイルしてシミュレーターに渡します。

[`inout` ポート](docs/faq.ja.md#q49-inout-ポートと-1bz-はどう扱われますか)は、設計が駆動していない間だけ、テストベンチから駆動します。駆動元の値が食い違うネットや、どの駆動元も有効でないネットは、シミュレーションでは X か Z になります。証拠がそこに特定の値を必要とするときは、再生できません。

[`$finish`](docs/faq.ja.md#q50-設計の中の-finish-はどう扱われますか) や `$fatal` で、証拠を示す前にシミュレーションが終わるときは、レポートに `simulation_ends` が付きます。この場合、ツールは `--sim` を断ります。`--sim` を付けなければ、波形を書き出します。

**入力ポートがアンパックド配列**のとき、再生できるのは、要素が `logic` のベクトルかパックド構造体の場合です。要素が `bit` や列挙型の場合は、テストベンチと型が違うため、シミュレーターがエラーにします。

[メモリーの例](examples/ram.sv)は4ワードの初期値を個別に指定します。各ワードはテストベンチ内の観測用信号に接続します。配列の一部には `force` を使えないため、指定された全ビット X のワードに初回だけ手続き代入します。この方法で再生するには、別の手続きからの書き込みを許す設計が必要です。`always_ff` による書き込みがある配列には使えません。

```bash
tmp=$(mktemp -d build/ram.XXXXXX)
build/kirimasim-formal-native --details ram 5 examples/ram.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_read "$tmp/waves" \
  --source examples/ram.sv --sim "$KIRIMASIM" \
  --deposit mem
```

メモリーの名前だけを書くと、全ワードが対象になります。`--deposit 'mem[0]'` のように、1ワードだけを指定することもできます。

## 対応範囲

対応していない構文は、解く前に終了値2で拒否します。無視して検査を続けることはありません。メッセージの末尾に、ファイル名、行、列を示します。次の表は要約です。構文ごとの可否、条件、拒否されたときの書き換え方は、[対応構文の一覧](docs/supported-syntax.ja.md)にあります。

| 領域 | 使えるもの | 主な制限 |
| --- | --- | --- |
| [型とポート](docs/supported-syntax.ja.md#モジュールと型) | 1〜65,536ビットの整数型と、パックドの配列、構造体、共用体、`enum`、パラメーター、package、[`inout` ポート](docs/faq.ja.md#q49-inout-ポートと-1bz-はどう扱われますか) | トップは1つ。クロックはその入力か、それを[ゲートしたもの](docs/faq.ja.md#q37-ゲートされたクロックはどう扱われますか)か、[レジスタが作るもの](docs/faq.ja.md#q42-レジスタが作るクロックはどう扱われますか)で、名前とエッジは自由。途中で変わらない入力なら、[マルチプレクサーで選ぶ](docs/faq.ja.md#q43-マルチプレクサーが選ぶクロックはどう扱われますか)こともできる。[動作中に切り替える回路](docs/faq.ja.md#q46-動作中にクロックを切り替える回路はどう扱われますか)でもよい。クロックの間には[何の関係も仮定しない](docs/faq.ja.md#q36-複数のクロックはどう扱われますか)が、[`--period`](docs/faq.ja.md#q44-クロックの周期はどう指定しますか) で周期を指定できる。アンパックドの構造体は不可 |
| [式](docs/supported-syntax.ja.md#式) | 四則演算、シフト、比較、`inside`、論理・ビット演算、連接、任意の添字によるビットと範囲の選択 | 割る数は定数だけ。X は任意の値になる。`===` は、`--induct` では X が届かない場所だけ。`1'bz` を書けるのは[ネットの駆動元](docs/faq.ja.md#q49-inout-ポートと-1bz-はどう扱われますか)だけ |
| [組合せ論理](docs/supported-syntax.ja.md#組合せ論理) | `assign`、`always_comb`、`if`、`case`、`casez`、`for`、`foreach`、`break`、ブロック内の変数、配列、ラッチ | 1つのビットを駆動するのは1か所だけ。ただし、1つを除いて Z になりうる駆動元なら、ネットを共有できる。自分自身に依存するビットは不可。閉じているラッチの値は任意とみなす |
| [クロック付きの論理](docs/supported-syntax.ja.md#クロック付きの論理) | `@(posedge clk)` のノンブロッキング代入、部分更新、[`$finish`](docs/faq.ja.md#q50-設計の中の-finish-はどう扱われますか) | すべてのビットに駆動元が必要。信号全体になければ、[`--free`](docs/reference.ja.md#オプション) を付ける |
| [関数とタスク](docs/supported-syntax.ja.md#関数とタスク) | 出力の引数、信号への代入。`always_comb`、クロック付きのプロセス、アサーションから呼べる | `assign` とアサーションで呼ぶ関数が読めるのは引数だけ。再帰は不可。[C の関数](docs/faq.ja.md#q48-c-の関数を呼ぶ設計はどう扱われますか)は、呼び出すたびにどんな値でも返せるとみなす |
| [非同期リセット](docs/supported-syntax.ja.md#非同期リセット) | プロセスごとに1つ。入力とレジスタのビットから作れる。マルチプレクサーも可 | 2つのレジスタがそろって有効になるものは不可 |
| [メモリー](docs/supported-syntax.ja.md#メモリー) | 次元もワード数も自由。初期値、行と配列全体への代入 | 16384ワードを超えると、1ワードずつの読み書きだけ。証明は不可 |
| [階層](docs/supported-syntax.ja.md#階層) | 子のインスタンスとその配列、任意の接続、つながない出力、`generate`、`bind`、`u.q` の読み出し、interface と modport（トップのポートにも使える） | ほかのモジュールの信号への代入と、トップのポートでの modport のない interface は不可 |
| [アサーション](docs/supported-syntax.ja.md#アサーション) | `\|->`、`\|=>`、`##N`、`##[1:$]`、`[*M]`、`[->2]`、`throughout` など、`not`、`if`、`until` など、`$past` など、名前付きのシーケンスとプロパティ、`disable iff`、表示するアクション、即時アサーション（`always_comb` の中、クロックのない設計でも可） | `s_eventually` と、いつまでも待てる後件は不可 |

判定を読むときは、次の点に注意してください。

- すべての値を2値で扱います。`logic` も同じです。初期値のないレジスタは、任意の値から始まります。
- 各時点で仮定を先に確認します。経路が途中で消失した場合は `first_illegal` と、それより前に見つかった反例を保持します。
- 最後の時点で始まった未完了の次周期含意は、次の深さで検査してください。
- 有界検査の判定は、指定した深さに限ります。深さの上限がない結果を出すのは、試験機能の帰納的検査と不変条件の探索だけです。
- 重要な入力の組合せは明示的な `cover` で検査します。前件の成立は `--antecedents` で調べられますが、空虚性全般の自動検査は未実装です。
- 入力は信頼できるローカルファイルに限ります。

## 資料

[オープンソースツールと認められた用途](docs/OPEN_SOURCE_TOOLS.ja.md)

このリポジトリの資料は、すべて英語版と日本語版があります。共通仕様は日本語だけです。

| 目的 | 資料 | 内容 |
| --- | --- | --- |
| 学ぶ | [フォーマル検証入門](docs/getting-started.ja.md) | 1ビットの回路で、反転するはずの出力が変わらない反例を読み解く。ビルド前でも表を追って学べる |
| 学ぶ | [検査の選び方と、深さに限りのない証明](docs/unbounded-proofs.ja.md) | 4つの検査の使い分け、不変条件と k 帰納法の実例 |
| 調べる | [対応構文の一覧](docs/supported-syntax.ja.md) | 構文ごとの可否と条件、拒否されたときの書き換え方 |
| 調べる | [リファレンス](docs/reference.ja.md) | 引数、オプション、終了値、JSON の全項目、CI での使い方 |
| 調べる | [用語集](docs/glossary.ja.md) | SVA の記号、BMC、Z3 の応答、レポートの項目 |
| 困ったとき | [よくある質問（FAQ）](docs/faq.ja.md) | 検査の深さの決め方、カバーが未達のときの切り分け、終了値とエラーへの対処 |
| 開発する | [実装の構成](docs/architecture.ja.md) | ソースの分担と、判定の正しさを確かめる方法 |
| 開発する | [開発引き継ぎ](HANDOFF.ja.md) | 開始点、次の作業、変更前に再現する手順、実装の読み順 |
| 開発する | [開発計画](docs/development-plan.ja.md) | 今後の段階、完了条件、先に決めること |
| 記録 | [性能の記録（2026年12月24日）](docs/notes/performance-2026-12-24.ja.md) | 関連する目標の組ごとにソルバーを分けた効果と、設計の一部だけを使う証明の効果 |
| 記録 | [性能の記録（2026年12月23日）](docs/notes/performance-2026-12-23.ja.md) | 基準の回路、時間とメモリー、速度を決めているもの |
| 記録 | [検証記録（2026年12月17日）](docs/notes/validation-2026-12-17.ja.md) | 共通試験の固定版、反例の波形、全遷移表の照合、ビルド時間と再現方法 |
| 記録 | [レビューの記録（2026年12月13日）](docs/notes/review-2026-12-13.ja.md) | 確認した環境、見つけた問題、まだ確認していないこと |
| 契約 | [共通仕様 0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md) | 2つの検証器に共通の入力と結果の契約、終了値、段階別の開発順序 |
| 実例 | [トグル回路](examples/toggle.sv)、[シフトレジスタ](examples/shift.sv)、[メモリー](examples/ram.sv) | [実行方法](#実行方法)で使う設計 |
| 実例 | [スモークテスト](tests/smoke.py) | 判定結果、反例の時点、止めるべき入力と未対応の入力 |
| 実例 | [乱択差分試験](tests/random_diff.py) | 乱数で作った設計の判定と反例を、仕様から書いた全列挙と比べる |

## kirimasim シリーズ

このリポジトリは kirimasim シリーズの一つとして開発しています。2 つの検証器と共通テストは [kirima-meta](https://github.com/kurochan001/kirima-meta) の管理対象です。

![kirimasim-formal-tests は 2 つの検証器を同じ設計と深さで実行して独立の期待値と照合し、指定すれば反例を kirimasim で再生する。kirimasim-unr は 2 つの検証器に到達例を探させる。kirimasim-formal は svlang と CaDiCaL、このリポジトリは slang と Z3 を使う。slang は kurochan001 のフォークの固定版 1340a98f で、kirimasim は同じフォークの別の版を固定している。](docs/diagrams/related-repositories.ja.svg)

| リポジトリ | この検証器との関係 |
| --- | --- |
| [kirimasim](https://github.com/kurochan001/kirimasim) | SystemVerilog シミュレータ本体です。同じ slang のフォークを使います。[2772e55f](https://github.com/kurochan001/kirimasim/tree/2772e55f59805d366c3e7621301860683f3605ea) のビルドからは slang を流用できます。2026年12月24日の `main` は別の版（`56f69139`）を固定しているので、設定時に拒否します。反例は kirimasim の 4 値のシミュレーションで再生できます |
| [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal) | InFormal のフォークです。追加の CLI が同じ引数と結果形式で有界検査を実行し、反例を VCD で出力します |
| [kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) | 2つの検証器に共通の仕様と試験です。同じ入力を両方に与え、独立の期待値と照合します |
| [kirimasim-unr](https://github.com/kurochan001/kirimasim-unr) | 未達のカバレッジ点を分類するツールです。到達例の探索に使い、kirimasim-formal と比較します。P1.3 と P4a はその要求 N1、N2 に応えます |
| [slang](https://github.com/kurochan001/slang) | kurochan001 の slang のフォークです。固定コミット `1340a98f` で設計を解析します |

## ライセンス

新規コードのライセンスは Apache License 2.0 with LLVM Exceptions（`Apache-2.0 WITH LLVM-exception`）です。kirimasim と同じライセンスです。[ライセンス全文](LICENSE)

依存は slang [1340a98f・MIT](https://github.com/kurochan001/slang/blob/1340a98f4ff8bf99fbde96724772d7c2caace103/LICENSE)、Z3 [430d19e6・MIT](https://github.com/Z3Prover/z3/blob/430d19e697e2ec9bad79ff210d41b4a7a5fcfa3e/LICENSE.txt) を基準にします。第三者の実行物は同梱していません。再配布前にビルドに含める推移的依存と表示条件を確認してください。
