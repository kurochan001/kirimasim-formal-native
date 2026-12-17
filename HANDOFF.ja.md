# kirimasim-formal-native 開発引き継ぎ

[English](HANDOFF.md) · [README](README.ja.md) · [開発計画](docs/development-plan.ja.md)

2026年12月17日。共通仕様は [0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md) です。

**現在地**　P1.2 のビルド検査と CLI、P2 M0 の実装分割を手元で検証しました。単一クロックの多ビット BMC に加えて1ビットの帰納的検査をオプションで試せます。分割前の `ccab7a2` と共通テスト `43058a8` の有界検査317件を比較し、全件で `report.json` がバイト単位で一致しました。

**次の作業**　[CI](.github/workflows/native.yml) の Linux 2 構成を PR と main で確かめ、キャッシュの有無と所要時間を記録します。[開発計画](docs/development-plan.ja.md) の P1.3 はオプションで実装しました。[共通仕様 0.3 案](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec-0.3.ja.md) は時間予算 0 を終了値 2 で拒否します。この案に合わせて0を拒否し、実際に時間切れになる検査で未決着を試験します。多ビットの値の表現は D4 と一致します。

**2026年12月14日のハンドオフ**　シリーズ全体の調査からこのリポジトリに残った作業を、[2026年12月14日のノート](docs/notes/claude-code-handoff-2026-12-14.ja.md)にまとめました。多ビット対応の準備の間も計画の順序を保つことと、共通仕様 0.3 の提案を読むことです。コミットの trailer は `Assisted-by: <ツール>:<モデル>` で、`Co-Authored-By` は付けません。同じ日に保守者が、シリーズのすべてのリポジトリでそろえると決めました。

## 変更前に再現すること

[README](README.ja.md) の既存ビルド利用手順を確認します。Linux での確認構成は C++23、GCC 14.2、CMake 3.31、Ninja、Python 3.12、slang `1340a98f`、Z3 5.3.3 です。`KBUILD` に kirimasim のビルドディレクトリ、`Z3_ROOT` に C++ ヘッダーとライブラリのあるディレクトリを設定し、ここから実行します。

```bash
set -eu
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DKIRIMASIM_BUILD="$KBUILD" -DZ3_ROOT="$Z3_ROOT"
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
tmp=$(mktemp -d build/handoff.XXXXXX)
build/kirimasim-formal-native toggle 5 examples/toggle.sv "$tmp/run"
cat "$tmp/run/report.json"
```

通常の CTest は24本です。`native-k-induction` は基底と帰納段階を全列挙と照合します。`native-indexing` は可変ビット選択と同一時点の書き込み順序を確認します。`native-sequences` は固定遅延と連続反復を全列挙と照合します。`native-memories` は同時読み書きとアドレスの範囲を検査します。`native-temporal`、`native-random-temporal`、`native-sampled` は次周期の仮定とサンプル比較を確認します。`native-antecedents` は含意の前件と即時検査の実行条件を確認します。`native-immediate` は即時検査と分岐の有効条件を全列挙と照合します。`native-replay` は波形の出力、時点の照合、不正な証拠の拒否を確認します。`native-instances` は生成した階層ごとのラベルとデータを調べます。`native-long-bound` と `native-long-random` は深さ32以上の探索を検査します。`native-structure` は定数や `case` の優先順位を検査します。`native-combinational` は記述順を変えた回路を比較します。`native-vectors` と `native-vector-diff` で多ビットの個別例と小さい幅の全入力対を調べます。`native-induction` と `native-random-induction` は帰納的検査を個別例と全列挙で検算します。`native-smoke` は59項目、`native-random-diff` は300設計と全列挙の比較、`native-cli` はヘルプと版の表示、`native-budget` は詳細出力、引数の拒否、検査別と全体の時間切れ、`native-build-config` は外部ビルドの設定エラーを確認します。例題は `BOUNDED_SAFE`、`cp_high` は時点0で到達します。依存や ABI を変えるときはビルド先を分けます。Ubuntu 24.04 ARM64 で slang と Z3 を両方ソースから作る構成も確認しました。`c4e086c` で設定とビルドに2並列で40分17秒、当時の14試験に52秒かかりました。

## 共通テストの使い方

[README の手順](README.ja.md#共通テストを-native-版だけで実行する)で `KF_SHARED_TESTS` を設定すると、`native-shared`、`native-shared-antecedents`、`native-shared-k-induction`、`native-k-machines`、`native-machines`、`native-packed-machines` が有効になります。個別実行には [tests/shared.py](tests/shared.py) を使います。下の例では新規のディレクトリに結果を残します。

`native-shared-k-induction` は `guard.sv` の正常版と不具合版を1〜3段で検査します。`native-k-machines` は4状態の遷移表8個を2表現、1〜4段で検査します。全表は `python3 -B tests/k_sweep.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536` で実行できます。

```bash
tmp=$(mktemp -d build/shared.XXXXXX)
python3 -B tests/shared.py build/kirimasim-formal-native ../kirimasim-formal-tests \
  --suite extended --suite prefix --out "$tmp/results"
```

省略時は9試験群を一時ディレクトリで実行します。`--depths 2..256` で全深さを選べます。`--sim` に kirimasim の実行ファイルを指定すると正常版と不具合版で反例を再生します。`--suite vectors` は多ビット7設計の有界判定と証拠を検算します。両方式を検査する場合は共通テストの `run.py --vectors-both` を使います。共通テスト側の `--vectors` は旧版の拒否を期待します。

`--sim "$KIRIMASIM" --verify-waves` で、通常の再生に加えて全証拠を [再生ツール](tools/replay.py) で検算します。`--details` の結果も共通試験の期待値と照合し、各状態に `--deposit` を指定します。少数の例は `python3 -B tests/replay.py build/kirimasim-formal-native --sim "$KIRIMASIM"` で確認できます。

`python3 -B tests/sampled.py build/kirimasim-formal-native --sim "$KIRIMASIM"` で、2ビットの16通りの遷移を照合します。kirimasim 0.6.2（`00e538d1f030`）は `!$rose(x)` などを後件に置くと拒否したため、再生用には各関数を直接後件に置きました。

`native-shared-antecedents` は [前件の検査](tests/antecedents.py) から共通側の `vacuity.py` を読みます。10構成で深さ12までの前件96件（到達52件、未達44件）と到達例の遷移を照合します。

`--suite hierarchy` は共通テストの `branches` の4構成で深さ2、3、5を比較します。従来の CLI の拒否を確認する共通側の `hierarchy.py` から回路と構成だけを読み、判定と証拠は受理する検査用の期待値で検算します。

**版の更新**　共通テスト側の `versions.json` は初期検証の記録です。更新する場合はこの検査器のマージ後の完全な SHA を `kirimasim-formal-native` に設定し、slang と Z3 の版を `--version` と照合します。固定した実行ファイルで共通テストの `./check.sh --all` を新しい出力先に実行し、初期結果を残したまま比較結果を記録します。逆にこのリポジトリが使う共通テストの版は、手元で検証してからワークフローの `ref` と README のリンクを更新します。

`native-machines` の既定は8表です。全65,536表では正常版と各表の1ビット故障を検査します。`--start N` で途中から再開し、`--all-flips` で各表の16通りを全て検査できます。グラフの最短路と時刻展開した全列挙を照合し、到達集合を帰納的検査の候補に使います。

```bash
python3 -B tests/sweep_native.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536
```

L1 の4構成を確認するには、信頼する kirimasim-unr のチェックアウトを指定します。`--sim` は native の各到達例を直前と到達時点までの2回再生します。`--informal` はフォークの最初の到達時点を照合します。どちらも省略できます。UNR 本体の native 向け読み取り処理は1ビット用なので、[この試験](tests/l1.py)から UNR のテストベンチ生成処理に直接入力列を渡します。

```bash
python3 -B tests/l1.py build/kirimasim-formal-native ../kirimasim-unr --sim "$KIRIMASIM" --informal "$INFORMAL"
```

## 実装の読み順

| 入口 | 守るべき性質 |
|---|---|
| [main](src/main.cpp) → [readDesign、Reader](src/frontend.cpp) | slang の診断、単一トップ、信号の所属、型、クロック、駆動元、プロパティを出力作成前に確認します。 |
| [Hierarchy](src/hierarchy.cpp) | slang のシンボルごとに接続先とスコープを解決します。同じ名前の別インスタンスを混同しません。 |
| [Words](src/memory.cpp) | アドレスのビット列ごとにワードを並べ、読み出しは選択回路、書き込みはワードごとの条件付き代入に展開します。 |
| [Model](src/model.hpp) | 幅と符号を持つ式、初期値、順序付きの条件付き代入、仮定と目標を保持します。slang と Z3 への参照を持ちません。 |
| [Encoder](src/encoding.cpp) | 代入の右辺は更新前の値を読み、最後の有効な代入が優先されます。[シーケンスの読み取り](src/sequence.cpp)で各条件の位置を決め、直前の時点が必ずある場合に `$past` を許します。 |
| [search](src/search.cpp) | 各時点で仮定を先に調べ、目標ごとに最初の証拠を保存します。後で経路が消えても保存済みの証拠は有効です。 |
| [induct](src/induction.cpp) | 候補は状態だけを参照します。3つの式を別々に解き、初期値は包含の検査だけに課します。 |
| [report](src/report.cpp) | 個別判定と全体判定を集計し、JSON と終了値を返します。 |

検査の深さは2〜256サンプルです。`report.json` の `schema` は `kirimasim-formal/1`、`backend` は `native` です。`sample` は0始まり、`trace` はその時点までの入力と状態を含みます。未達の cover は個別に `NOT_REACHED` とし、全体は未決着にします。終了値の対応表は README にあります。

## P2 の推奨順序と合格条件

1. **型と出力形式を先に決める。** 幅、符号、宣言の左右の添字を持ち、slang の暗黙変換を保持します。Bool と幅1の BitVec の境界を明示します。多ビットの JSON 表現は共通テスト担当と決め、既存スカラーの0と1を引き続き読めることを確認します。
2. **最小の算術試験を通す。** 幅2の加算器で全16入力対と桁あふれを検査します。同期カウンターではリセット、保持、3から0への折返し、誤実装での最初の違反位置を独立の期待値と照合します。比較、符号拡張、固定部分選択を順に追加します。
3. **FIFO 制御に広げる。** 段数1と3で占有数、空・満杯、同時要求、再リセットを検査します。非ゼロ下限と昇順の選択、部分書込みの優先順位は個別に試験します。データ配列と非有界証明は後続です。
4. **回帰を確認する。** 既存23項目を保持し、[共通テスト](https://github.com/kurochan001/kirimasim-formal-tests) で既存42実行の判断が変わらないことを確認します。試験を追加したときは既存分と追加分を分けて報告します。

移植元と変換の誤りを共有しないよう、他方式の判定結果だけで期待値を決めず、仕様、独立列挙、kirimasim の再生で照合します。上流や他リポジトリのソース、非公開の回帰データはこの実装に取り込みません。
