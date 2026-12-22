# native 版の検証記録（2026年12月17日）

[English](validation-2026-12-17.md) · [引き継ぎ](../../HANDOFF.ja.md) · [開発計画](../development-plan.ja.md)

## 確認した範囲

検査器 `28f3524` と試験スクリプト `83e1af6` で、macOS 27.2.1 と Ubuntu 24.04（いずれも arm64）の通常版・ASan/UBSan 版でそれぞれ **CTest 32本**が通りました。内訳は単独で動く24本と、[共通試験 `43058a8`](https://github.com/kurochan001/kirimasim-formal-tests/tree/43058a893e97ad23bddac986e47a3037a64a9bc1) を使う8本です。検査器の警告はエラー扱いです。以下の試験は一部が重複し、実行した版も異なるため、件数は項目ごとに示します。

| 比較したもの | 結果 |
|---|---|
| native `f65afec` を含む[共通試験の固定版](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/versions.json) | Python 試験112本と標準10試験群が通りました。この固定版では、多ビット入力を native が拒否すれば合格です。 |
| 1ビットの7試験群 | 入力と native の JSON 出力が317件すべて固定版とバイト単位で一致しました。出力は分割前の `ccab7a2` とも一致しました。 |
| native の有界検査と波形再生 | 1ビット317件、多ビット100件、階層12件。kirimasim `2772e55f` で全1,764件の証拠の7,230サンプルと、不具合版・正常版179組を照合しました。 |
| native `ac34740` とフォーク `97fcdeb` | `--vectors-both` を含む8試験群で、両方式の計834件が期待値どおりでした。証拠3,464件を検算し、342組を再生しました。 |
| 全深さ、native `ac34740` | 84構成 × 255通り（深さ2〜256）の有界検査21,420件と証拠104,938件を共通の参照モデルと照合しました。 |
| `guard.sv` | 正常版は K=1 で `STEP_SAT`、K=2 で `ALL_UNSAT`。`ESCAPE` 版では時点3で基底が失敗しました。フォークの K=2 の証明書と IC3 の不変条件、各方式2本のトレースが外部検査を通りました。 |

native の帰納法はソルバーへの問い合わせ結果を報告する試験機能です。k 帰納法の反例として再生するのは、初期状態から始まる基底の違反だけです。共通の `PROVEN` 判定、一般の SVA、教材38課題全体は今回の対象外です。

## 4状態機械

4状態・1ビット入力の遷移表は65,536通りです。上位・下位を2個のレジスターに分ける表現と、幅2のレジスター1個で持つ表現を比較しました。最初の到達時点は、検査器とは別に共通試験の遷移グラフを幅優先で探索して求めました。

- **全1ビット故障**　各表の正常版と16か所の故障を検査し、表現ごとに有界検査1,114,112件、証拠4,424,448件になりました。途中で256回集計し、毎回両表現で件数が一致しました。各表現の内訳は想定どおりの `FAILED` が842,752件、`BOUNDED_SAFE` が31,488件、`INCONCLUSIVE` が239,872件です。幅2は `05e6506`、分割版は `26ebd1e` で、分割版では帰納的な候補1,114,112件も検査しました。
- **互換性**　`ac34740` で各表の正常版と故障1か所を再検査しました。両表現とも有界検査131,072件、証拠473,782件で、途中の集計も含めて `98e8d11` の分割版と一致しました。
- **k 帰納法**　`ac34740` で両表現を K=1〜4 で検査し、計524,288件をグラフと比較しました。`ALL_UNSAT` が123,232件、`STEP_SAT` が156,896件、`BASE_FAILED` が244,160件です。
- **1周期の履歴**　共通の生成器が出力する `ap_next` をそのまま使い、`28f3524` で各表の正常版と故障1か所を両表現で検査しました。K=3 の262,144件がグラフと一致し、`ALL_UNSAT` が153,614件、`STEP_SAT` が32,754件、`BASE_FAILED` が75,776件です。K=4 では先頭32,768表を検査し、基底で失敗した全50,096件を kirimasim で再生しました。

## その他の照合

検査器 `28f3524` の [k 帰納法の乱択試験](../../tests/k_induction.py)は履歴の有無で各5,000回路を検査しました（seed 302）。履歴を使う回路は基底の違反1,624件、帰納段階だけの反例403件、両方 UNSAT が2,973件です。両方 UNSAT の回路では到達可能な全遷移も検査しました。状態を区別する際に前周期の入力やレジスターを省く誤りを検出できました。

`5aeac35` では seed 121800〜121809 のそれぞれで10種の生成器を使い、各1,500回路、計150,000回路を検査しました。対象は可変ビット選択、メモリー、シーケンス、サンプル比較、即時検査、前件、階層、分岐、組合せ論理、時間をまたぐ仮定です。開発中の各版でも、seed 121700〜121755 の56回に分け、1ビット168,000件、帰納的な候補54,000件、多ビット53,000件を検査しました。後二つはそれぞれ seed 121702、121703 から始めました。

native `ac34740` と kirimasim-unr `3603bbb` の組み合わせで、連携機能を有効にした488試験が通りました。抽出した4,096表（seed 20261217）の12,288目標について、両表現の結果と独立に計算した幅優先探索の結果を照合しました。最初の到達時点と未達判定はすべて一致しました。到達9,064件、未達3,224件です。L1 は4構成30目標中22件が到達し、到達直前と到達時点まで計44回再生しました。

## kirimasim 0.7.1 での再生（2026年12月22日）

公開版の [kirimasim 0.7.1](https://github.com/kurochan001/kirimasim/releases/tag/v0.7.1)（`e7a1e0c8ec14`、macOS 版）で `1cecfc1` の検査器の結果を再生し、すべて一致しました。検査器のソースは `28f3524` から、試験と再生ツールは `83e1af6` から変わっていません。macOS 27.3（arm64）の通常版と共通試験 `43058a8` を使いました。同じ環境の `1cecfc1` では、通常版・ASan/UBSan 版とも CTest 32本が通りました。

| `--sim` を付けた試験 | 結果 |
|---|---|
| `tests/shared.py --verify-waves` | 1ビット317件、多ビット100件、階層12件。全1,764件の証拠の7,230サンプルと、不具合版・正常版179組を照合しました。件数は上記の `2772e55f` での結果と同じです。 |
| `tests/replay.py` | 有界検査の出力5件、基底の違反2件、生成波形40件と、不正な証拠 |
| `tests/sampled.py` | 2ビット信号の16通りの遷移で、違反のトレース40件 |
| `tests/k_induction.py --shared` | `ESCAPE` 版の `guard.sv` の K=3 での基底の違反 |
| `tests/k_sweep.py`、既定の8表 | K=1〜4 の基底の違反12件と、`--history 3` の10件のすべて |
| `tests/l1.py`、kirimasim-unr `c29566a` | 30目標、到達22件、再生44回 |

kirimasim 0.7.1 も、サンプル値の関数の否定を後件に置くと拒否します。別に試した `!$rose(x)`、`!$fell(x)`、`!$stable(x)`、`!$changed(x)` は、いずれも `unsupported: effectful sampled operand` になりました。全65,536表、ほかの深さ、フォークとの比較は再実行していません。

## ビルドの実測

[CI 設定](../../.github/workflows/native.yml)と同じ検査器の設定を使い、Ubuntu arm64、GCC 14.2、CMake 3.28.3、Ninja、ccache 4.9.1、wheel の Z3 5.3.3.0 で実測しました。構成ごとに空のキャッシュを用意しました。2回目は `ninja -t clean` で生成物を消し、取得したソースと依存関係を再利用しました。他の処理も動く環境で CPU 上限1.55コア、並列数2、各1回の計測です。その後に実行した [main の GitHub Actions](../../HANDOFF.ja.md#main-の-ci) の計測値は引き継ぎに記載しました。

| 構成 | コンパイルとリンク（初回 / 再ビルド） | CTest（初回 / 再ビルド） |
|---|---|---|
| 通常版 | 450秒 / 2秒 | 53.90秒 / 45.12秒 |
| ASan + UBSan | 383秒 / 1秒 | 143.29秒 / 151.12秒 |

再ビルドではどちらもキャッシュ可能な149件すべてがヒットしました。別に `0e96540` で Z3 をソースからビルドする構成と kirimasim `2772e55f` の slang を再利用する構成でも32試験が通りました。

## 再現方法

[共通試験を有効にしたビルド](../../README.ja.md#共通テストを-native-版だけで実行する)を使います。`KIRIMASIM` はシミュレーターのパス、`SAVED_RESULTS` は固定版で実行した共通の `./check.sh --all` の結果ディレクトリです。各環境変数はそれを使う行だけに必要です。

```bash
native=build/kirimasim-formal-native
shared=../kirimasim-formal-tests
ctest --test-dir build --output-on-failure
python3 -B tests/shared.py "$native" "$shared" --scalar --baseline "$SAVED_RESULTS"
python3 -B tests/shared.py "$native" "$shared" --sim "$KIRIMASIM" --verify-waves
python3 -B tests/k_induction.py "$native" --count 5000 --seed 302
```

以下は数時間かかる場合があります。短時間で確認する場合は `--depths 2..6` と `--stop 8` に変更します。遷移表の試験は `--start` 以上 `--stop` 未満の範囲を指定できます。

```bash
python3 -B tests/shared.py "$native" "$shared" --depths 2..256
python3 -B tests/sweep_native.py "$native" "$shared" --stop 65536 --all-flips
python3 -B tests/sweep_native.py "$native" "$shared" --stop 65536 --all-flips --packed
python3 -B tests/k_sweep.py "$native" "$shared" --stop 65536
python3 -B tests/k_sweep.py "$native" "$shared" --history 3 --stop 65536
python3 -B tests/k_sweep.py "$native" "$shared" --history 4 --stop 32768 --sim "$KIRIMASIM"
```
