# 実装の構成

[English](architecture.md) · [README](../README.ja.md) · [引き継ぎ](../HANDOFF.ja.md) · [開発計画](development-plan.ja.md)

[全体の構成](#全体の構成) · [1 回の検査で起こること](#1-回の検査で起こること) · [目標の組分け](#目標の組分け) · [ソースの分担](#ソースの分担) · [判定が正しいことをどう確かめているか](#判定が正しいことをどう確かめているか) · [構文を 1 つ増やすとき](#構文を-1-つ増やすとき)

ソースを初めて読む人のための地図です。各ファイルで守るべき条件は、[引き継ぎの「実装の読み順」](../HANDOFF.ja.md#実装の読み順)にあります。

## 全体の構成

![実装の構成。frontend.cpp が slang で SV を読み、Model を作る。encoding.cpp が Model を Z3 の式に変え、search、induction、k_induction、invariant の 4 つの検査が使う。結果は paths、witness、unknown が裏付け、report.cpp が JSON を書く。上限とシグナルは全体に共通。](diagrams/architecture.ja.svg)

中心にあるのは `Model` です。slang の構文木も Z3 の式も含まないので、上と下を別々に変えられます。

| 境界 | 渡すもの | 守ること |
|---|---|---|
| slang → `Model` | 型が確定した式、初期値、代入、リセット、プロパティ | 表せない構文は、ここで拒否する。後の段階に「無視した構文」を残さない |
| `Model` → Z3 | サンプルごとの信号と、遷移、仮定、目標の式 | 右辺は更新前の値を読む。最後の有効な代入が優先される |
| 検査 → 報告 | 目標ごとの証拠、検査済みのサンプル数、止まった理由 | 未決着を安全と書かない |

## 1 回の検査で起こること

| 順 | 関数 | すること | ここで止まると |
|---:|---|---|---|
| 1 | `main` | 引数を読む | 終了値 2 |
| 2 | `readDesign` | slang で読み、エラーがあれば診断を表示する | 終了値 2 |
| 3 | `Reader::read` | 対応範囲を調べ、`Model` を作る | 終了値 2 |
| 4 | `createOutput` | 出力先を作り、シグナルの処理を始める | 終了値 2。すでにある場合 |
| 5 | `search` など | サンプルを 1 つずつ増やし、仮定、目標の順に Z3 に尋ねる | それまでの結果を報告する |
| 6 | `report` など | 判定を決めて JSON を書く | – |

4 より前に止まれば、出力先はできません。5 の途中で止まっても、それまでの結果は残ります。サンプルごとの流れは [README の図](../README.ja.md#仕組み)にあります。

## 目標の組分け

多くの目標は、設計の一部しか読みません。そこで有界検査では、目標ごとに依存する部分を調べ、共通の論理を持つ目標の組に専用のソルバーを使います。

![例の4つの目標。count0 と young0 はキュー0の信号を読み、n0 を読む仮定 env も加わる。count1 はキュー1、one は調停回路を読む。最初の2つは論理を共有するのでソルバー1を使い、残りはソルバー2と3を使う。合法な経路があるかは、すべての仮定を持つ専用のソルバーが調べる。どれかで発生が見つかると、その経路を固定し、設計全体でほかの信号の値を決める。](diagrams/goal-groups.ja.svg)

一部だけを探索しても正確なのは、信号を共有する仮定がすべてその中に入るからです。残りの仮定が制限するのは、外側の信号だけです。規則の一覧と効果は[性能の記録](notes/performance-2026-12-24.ja.md)にあります。

証明のモードが自分で出す問いも、多くは設計の一部で足ります。

| 問い | 使う範囲 |
|---|---|
| `--k-induct` の基底と、`--find-invariant` の最初の短い探索 | 上の組 |
| `--k-induct` の帰納段階 | アサーションが依存するもの。ほかのアサーションは、それだけでは失敗の経路が残るときに加える |
| 不変条件の探索 | アサーションの組ごとに 1 回。その組が依存するレジスタだけを使う |
| `initiation`、`closure`、`exclusion` | 設計全体。範囲の選び方に誤りがあっても、自分で自分を裏付けないようにするため |
| 終わりのない経路 | 仮定が依存するものと、不変条件のうちそれと信号を共有する部分 |

## ソースの分担

| ファイル | 役割 |
|---|---|
| [main.cpp](../src/main.cpp) | 引数、処理の順序、終了値 |
| [frontend.cpp](../src/frontend.cpp) | slang の構文木から `Model` を作る。拒否のほとんどはここで決まる |
| [hierarchy.cpp](../src/hierarchy.cpp) | インスタンスとその配列、`bind`、ポートの接続、`generate`、トップからの相対名 |
| [sequence.cpp](../src/sequence.cpp) | シーケンスを一致の仕方ごとに分け、それぞれをサンプルの番号付きの条件に展開する |
| [automaton.cpp](../src/automaton.cpp) | 上限のないシーケンスを、1 サンプルごとの状態を持つオートマトンに変換して組み合わせる。もう一致できなくなるサンプルも求める |
| [property.cpp](../src/property.cpp) | プロパティを節に分ける。節は、条件と、それが成り立ったときに満たすべき一致の仕方からなる |
| [memory.cpp](../src/memory.cpp) | メモリーの読み書きを、ワードごとの選択と更新に変える |
| [range.cpp](../src/range.cpp) | 添字がとりうる値と、選択が触れうるビットを求める |
| [bits.cpp](../src/bits.cpp) | 組合せ論理の代入を読む間、信号の値を 1 ビットずつ保持する |
| [place.cpp](../src/place.cpp) | 読んでいるソースの位置を覚え、拒否のメッセージに付ける |
| [dependencies.cpp](../src/dependencies.cpp) | 組合せループ、定数、リセットの元になる信号を調べる |
| [model.hpp](../src/model.hpp) | `Model` の型。式、代入、リセット、プロパティ、結果 |
| [encoding.cpp](../src/encoding.cpp) | `Model` をサンプルごとの Z3 の式に変える |
| [cone.cpp](../src/cone.cpp) | 目標ごとに依存する部分を調べ、目標を組に分ける |
| [search.cpp](../src/search.cpp) | 有界検査。組ごとにソルバーを使う。深さ 32 以上の短縮も含む |
| [induction.cpp](../src/induction.cpp) | 不変条件の 3 つの検査と、`--invariant` の式の読み取り |
| [k_induction.cpp](../src/k_induction.cpp) | k 帰納法の帰納段階。基底は `search` を使う |
| [helper.cpp](../src/helper.cpp)、[text.cpp](../src/text.cpp) | 証明のために、試行が覚えておくことを持つレジスタを加え、その次の値を SystemVerilog の式で書く |
| [invariant.cpp](../src/invariant.cpp) | 不変条件の探索の全体の流れ |
| [relations.cpp](../src/relations.cpp) | 乱択した経路から、レジスタ間の関係を推測する |
| [pdr.cpp](../src/pdr.cpp) | 1 ビットごとの節を探す（PDR） |
| [paths.cpp](../src/paths.cpp) | 仮定をずっと満たす経路があるかを調べる |
| [witness.cpp](../src/witness.cpp)、[unknown.cpp](../src/unknown.cpp) | 証拠から不要なリセットパルスを除き、不明な値に左右されないかを調べる |
| [budget.cpp](../src/budget.cpp)、[queries.hpp](../src/queries.hpp)、[watchdog.hpp](../src/watchdog.hpp)、[signals.cpp](../src/signals.cpp) | 時間、メモリー、シグナル |
| [report.cpp](../src/report.cpp) | 判定を決め、JSON と `.smt2` を書く |
| [tools/replay.py](../tools/replay.py) | 反例を波形にし、kirimasim で再生する |

## 判定が正しいことをどう確かめているか

検査器自身の誤りは、設計の誤りを隠します。期待値は、実装から作らず、別の方法で求めます。

| 方法 | 比べる相手 | SV の読み取り | 式への変換 | ソルバー | 主な試験 |
|---|---|---|---|---|---|
| 乱択差分試験 | 仕様から Python で書いた全列挙 | ○ | ○ | ○ | `native-random-diff`、`native-vector-diff`、`native-cones`、`native-random-induction` |
| 共通試験 | 独立した参照モデル | ○ | ○ | ○ | `native-shared`、`native-machines` |
| 教材の 38 課題 | 教材の期待値と、フォーク（svlang と CaDiCaL） | ○ | ○ | ○ | `tests/handbook.py` |
| 反例の再生 | kirimasim の 4 値シミュレーション | △ | ○ | ○ | `native-replay`、`--sim` |
| 問い合わせの再実行 | 別の SMT ソルバー | – | – | ○ | `--smt yices-smt2` |
| 拒否の試験 | 対応していない構文の一覧 | ○ | – | – | `native-smoke` ほか |

再生の「△」は、kirimasim も同じ slang を使うためです。slang 自体の誤りは、この方法では見つかりません。再生できるのは反例と到達例だけなので、`BOUNDED_SAFE` は上の 3 つで確かめます。

試験そのものは、検査器にわざと誤りを入れて試します。誤りを見逃した場合は、検査器ではなく試験を直します。結果の数は[検証記録](notes/validation-2026-12-17.ja.md)と[開発計画](development-plan.ja.md)にあります。

`--find-invariant` は、さらに自分の探索も信用しません。

| 段階 | 誤りがあった場合 |
|---|---|
| 関係の推測、PDR の探索 | 候補が誤っていても、次の検査で落ちる |
| 新しいソルバーでの 3 つの検査 | ここを通ったものだけを報告する |
| 失敗の経路 | 有界検査でも見つかったものだけを `FAILED` にする |
| 終わりのない経路の確認 | 仮定の矛盾で空になった証明を、`INCONSISTENT` にする |

## 構文を 1 つ増やすとき

| 順 | すること | 理由 |
|---:|---|---|
| 1 | 規格を読み、隣り合う構文のうち拒否を続けるものを決める | 受理した入力への誤った判定が、最も重い不具合 |
| 2 | 乱択差分試験の生成器と全列挙に、その構文を加える | 検査の手段を、対応範囲より先に広げる |
| 3 | `frontend.cpp` で受理し、必要なら `Model` と `encoding.cpp` を広げる | |
| 4 | 受理する例、拒否する例、反例の再生を試験に加える | |
| 5 | わざと誤りを入れ、試験が見つけることを確かめる | 試験が何も調べていない場合に気付く |
| 6 | [対応構文の一覧](supported-syntax.ja.md)を、日英ともに直す | |

手元での確認の手順は[引き継ぎ](../HANDOFF.ja.md#変更前に再現すること)、方針は[開発計画](development-plan.ja.md#1-役割と方針)にあります。
