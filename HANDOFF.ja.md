# kirimasim-formal-native 開発引き継ぎ

[English](HANDOFF.md) · [README](README.ja.md) · [開発計画](docs/development-plan.ja.md)

2026年12月17日。共通仕様は [0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md) です。

**現在地**　`83e1af6` で macOS と Ubuntu の通常版・サニタイザー版の各32試験が通りました。[検証記録](docs/notes/validation-2026-12-17.ja.md)に共通試験との照合結果と再現方法をまとめました。P2 の M0〜M7 に加えて、小規模メモリー、即時検査、固定長シーケンス、前件の到達性、波形の照合を扱えます。共通試験 `43058a8` の1ビット317件は分割前の `ccab7a2` と `report.json` がバイト単位で一致しました。候補の検査 `--induct` と k 帰納法 `--k-induct` は別々の試験機能です。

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

トグルの例では `BOUNDED_SAFE` になり、`cp_high` は時点0で成立します。通常の CTest は24本です。`-R` で絞るときは表の名前に `native-` を付けます。共通試験を設定すると8本増えます。

| 試験名（`native-` を省略） | 確認内容 |
| --- | --- |
| `smoke`、`random-diff` | 59項目と乱択300回路の全列挙 |
| `cli`、`budget`、`build-config` | 版、終了値、検査ごとと全体の時間切れ、依存先の設定エラー |
| `vectors`、`vector-diff`、`indexing`、`memories` | 算術、符号、添字範囲、部分書き込みと読み出しの衝突 |
| `combinational`、`structure`、`instances` | 依存関係、定数、分岐の優先順位、階層ラベル |
| `long-bound`、`long-random` | 深さ32以上での経路延長と遅い違反 |
| `temporal`、`random-temporal`、`sampled`、`sequences` | 次周期の仮定、サンプル比較、固定遅延、連続反復 |
| `immediate`、`antecedents`、`replay` | 即時検査の分岐条件、前件の到達性、波形と不正な証拠 |
| `induction`、`random-induction`、`k-induction` | 候補の3条件と k 帰納法の基底・帰納段階 |

依存や ABI を変えるときはビルド先を分けます。Ubuntu 24.04 ARM64 で `c4e086c` の slang と Z3 をソースから作る構成は設定とビルドに2並列で40分17秒、当時の14試験に52秒かかりました。

## 共通テストの使い方

[README の手順](README.ja.md#共通テストを-native-版だけで実行する)で `KF_SHARED_TESTS` を設定すると、`native-shared`、`native-shared-baseline`、`native-shared-antecedents`、`native-shared-k-induction`、`native-k-machines`、`native-k-history`、`native-machines`、`native-packed-machines` が有効になります。個別実行には [tests/shared.py](tests/shared.py) を使います。下の例では新規のディレクトリに結果を残します。

`native-shared-k-induction` は `guard.sv` の正常版と不具合版を1〜3段で検査します。`native-k-machines` は4状態の遷移表8個を2表現、1〜4段で検査します。全表は `python3 -B tests/k_sweep.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536` で実行できます。

`native-k-history` は同じスクリプトで `--history 3` を指定します。共通側の `sweep.designs` が返す正常版と1ビット故障版の `ap_next` をそのまま検査します。基底の最初の失敗を共通の幅優先探索と照合し、帰納段階は故障行から正常な辺を遡って検算します。

`tests/k_induction.py --shared` と `tests/k_sweep.py` に `--sim "$KIRIMASIM"` を指定すると、`BASE_FAILED` の各反例を kirimasim で再生し、入力と状態、違反したラベルと時点を照合します。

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

L1 の4構成を確認するには、信頼する kirimasim-unr のチェックアウトを指定します。`--sim` は native の各到達例を直前と到達時点までの2回再生します。`--informal` はフォークの最初の到達時点を照合します。どちらも省略できます。[この試験](tests/l1.py)では UNR のテストベンチ生成処理に直接入力列を渡します。UNR `3603bbb` では多ビットの結果を読み込む `analyze` も検証しました。同じ版の `tests/README.md` の手順に従って各機能を有効にします。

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
| [kInduct](src/k_induction.cpp) | 基底は初期状態から調べます。帰納段階では状態の重複を禁じ、初期値を課しません。帰納段階だけの反例に終了値1を返しません。 |
| [report](src/report.cpp) | 個別判定と全体判定を集計し、JSON と終了値を返します。 |

検査の深さは2〜256サンプルです。`report.json` の `schema` は `kirimasim-formal/1`、`backend` は `native` です。`sample` は0始まり、`trace` はその時点までの入力と状態を含みます。未達の cover は個別に `NOT_REACHED` とし、全体は未決着にします。終了値の対応表は README にあります。

## 次に確認すること

1. GitHub Actions の Release と ASan・UBSan で、キャッシュの有無による所要時間と終了値を記録します。
2. P3 ではリセットと `disable iff` が保留です。時点間の動作と観測の順序を決めてから、同じ条件を RTL と独立の期待値に書きます。4値が必要な入力は引き続き拒否します。
3. k 帰納法では1周期分の履歴を状態の重複判定に含めます。複数周期にまたがる条件と遅延を含む仮定への拡張が残っています。共通仕様の非有界判定と証明書の扱いは別途合意が必要です。
4. 構文を追加するときは、受理例、隣接する拒否例、乱択差分、検査器に意図的な誤りを入れた結果を残します。既存の1ビット317件、多ビット100件、階層12件と追加分を区別します。

移植元と変換の誤りを共有しないよう、他方式の判定結果だけで期待値を決めず、仕様、独立列挙、kirimasim の再生で照合します。上流や他リポジトリのソース、非公開の回帰データはこの実装に取り込みません。
