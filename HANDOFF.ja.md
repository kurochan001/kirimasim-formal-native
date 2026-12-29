# kirimasim-formal-native 開発引き継ぎ

[English](HANDOFF.md) · [README](README.ja.md) · [開発計画](docs/development-plan.ja.md)

## ここから再開する（2026年12月30日）

**最新の `main` から始めます。** [12月28日の引き継ぎ](docs/notes/codex-handoff-2026-12-28.ja.md)で未確認だった #88 と #89 は、[その後の CI](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/52286382354) で両構成とも94件すべてに合格しました。構文や出力を変えるときは、文書を日英ともに直します。[検証記録](docs/notes/validation-2026-12-17.ja.md)は、次の表の PR より前の版について、結果と再現手順をまとめています。その時点で、検査器の最終変更は `28f3524`、再生ツールと試験の最終変更は `83e1af6` です。

| PR | 追加と変更 |
|---|---|
| [#2](https://github.com/kurochan001/kirimasim-formal-native/pull/2) | `disable iff` |
| [#3](https://github.com/kurochan001/kirimasim-formal-native/pull/3) | 非同期リセット |
| [#4](https://github.com/kurochan001/kirimasim-formal-native/pull/4) | ループ、メモリーの範囲外のアドレス、教材の比較 |
| [#5](https://github.com/kurochan001/kirimasim-formal-native/pull/5) | 複数アサーションの k 帰納法 |
| [#6](https://github.com/kurochan001/kirimasim-formal-native/pull/6) | k 帰納法での `disable iff` と非同期リセット |
| [#7](https://github.com/kurochan001/kirimasim-formal-native/pull/7) | P5 の方式の比較。検査器の変更はなし |
| [#8](https://github.com/kurochan001/kirimasim-formal-native/pull/8) | `--find-invariant` |
| [#9](https://github.com/kurochan001/kirimasim-formal-native/pull/9) | 後で矛盾する仮定を `--find-invariant` が報告 |
| [#10](https://github.com/kurochan001/kirimasim-formal-native/pull/10) | `--k-induct` での同じ検査 |
| [#11](https://github.com/kurochan001/kirimasim-formal-native/pull/11) | `--induct` での同じ検査 |
| [#12](https://github.com/kurochan001/kirimasim-formal-native/pull/12) | 不変条件の探索でのレジスタ間の関係 |
| [#13](https://github.com/kurochan001/kirimasim-formal-native/pull/13) | レジスタを使うリセットと `disable iff`。#3 以降のすべての版にある[リセット値の誤り](docs/development-plan.ja.md#p3配列リセットsva反例の再生)も修正 |
| [#15](https://github.com/kurochan001/kirimasim-formal-native/pull/15) | メモリーの上限と、シグナルを受けたときのレポート |
| [#20](https://github.com/kurochan001/kirimasim-formal-native/pull/20) | 性能の基準、[対応構文の一覧](docs/supported-syntax.ja.md)、[リファレンス](docs/reference.ja.md)、[証明の手引き](docs/unbounded-proofs.ja.md)、[実装の構成](docs/architecture.ja.md) |
| [#21](https://github.com/kurochan001/kirimasim-formal-native/pull/21) | 再生ツールの `--deposit` で列挙型のレジスタを設定（[issue #19](https://github.com/kurochan001/kirimasim-formal-native/issues/19)）。深い検査の補助検査の上限を時間から計算量に変更 |
| [#22](https://github.com/kurochan001/kirimasim-formal-native/pull/22) | 組合せ論理でのベクトルの一部への代入（[issue #14](https://github.com/kurochan001/kirimasim-formal-native/issues/14)） |
| [#23](https://github.com/kurochan001/kirimasim-formal-native/pull/23) | 拒否のメッセージの末尾にソースの位置 |
| [#24](https://github.com/kurochan001/kirimasim-formal-native/pull/24) | 有界検査で[関連する目標の組](docs/architecture.ja.md#目標の組分け)ごとのソルバー |
| [#25](https://github.com/kurochan001/kirimasim-formal-native/pull/25) | 設計の一部だけを使う証明 |
| [#26](https://github.com/kurochan001/kirimasim-formal-native/pull/26) | 子の出力の任意の接続と未接続、連接への代入、どこでも使える package |
| [#28](https://github.com/kurochan001/kirimasim-formal-native/pull/28) | シフト、積、定数での割り算、`inside`、ワイルドカード、`$countones`、`casez`、`y += a` |
| [#29](https://github.com/kurochan001/kirimasim-formal-native/pull/29) | ブロックの変数、関数、`break`、`continue`、`return`、すべての値を挙げた `default` のない `case` |
| [#30](https://github.com/kurochan001/kirimasim-formal-native/pull/30) | 名前付きのシーケンスとプロパティ、既定のクロック、`$past(x, n)`、`initial` での初期値 |
| [#31](https://github.com/kurochan001/kirimasim-formal-native/pull/31) | `##[1:3]`、`[*1:3]`、`or`、`throughout` のように、何通りかの仕方で一致するシーケンス |
| [#32](https://github.com/kurochan001/kirimasim-formal-native/pull/32) | 宣言範囲の外になりうるものも含む、任意の添字でのビット選択と部分選択 |
| [#33](https://github.com/kurochan001/kirimasim-formal-native/pull/33) | パックドの構造体、共用体、多次元の配列 |
| [#34](https://github.com/kurochan001/kirimasim-formal-native/pull/34) | アンパックド配列の全体での代入、組合せ論理、ポート、関数、`foreach`、`repeat` |
| [#35](https://github.com/kurochan001/kirimasim-formal-native/pull/35) | #30 以降の誤りの修正。`y == $past(w, 3)` のような条件を、[違うサンプル](docs/development-plan.ja.md#p3配列リセットsva反例の再生)で検査することがあった |
| [#36](https://github.com/kurochan001/kirimasim-formal-native/pull/36) | `bind`、インスタンス配列、`u.q` のようなほかのモジュールの信号の読出し |
| [#37](https://github.com/kurochan001/kirimasim-formal-native/pull/37) | `not`、`if`、`implies`、`nexttime` のようなプロパティの演算子、`first_match`、`[*0:3]` |
| [#38](https://github.com/kurochan001/kirimasim-formal-native/pull/38) | `##[1:$]`、`[*0:$]`、`[->2]` のような上限のないシーケンスと `until`（有界検査だけ）。複数の試行が同時に到達する `cover` の再生を訂正 |
| [#39](https://github.com/kurochan001/kirimasim-formal-native/pull/39) | interface（modport と配列を含む）、子のクロックのポートの任意の名前 |
| [#40](https://github.com/kurochan001/kirimasim-formal-native/pull/40) | タスクと `void` の関数、シミュレーションが計算し直す場所で信号を読む関数 |
| [#41](https://github.com/kurochan001/kirimasim-formal-native/pull/41) | `--k-induct` と `--find-invariant` で、数サンプルに及ぶアサーション |
| [#42](https://github.com/kurochan001/kirimasim-formal-native/pull/42) | その両方で、数サンプルに及ぶ仮定と、上限のないアサーション。数サンプルに及ぶ仮定の `disable iff`（すべての検査方法） |
| [#43](https://github.com/kurochan001/kirimasim-formal-native/pull/43) | 2次元以上のメモリー |
| [#44](https://github.com/kurochan001/kirimasim-formal-native/pull/44) | トップのクロックの名前を自由にし、立ち下がりエッジの設計にも対応 |
| [#45](https://github.com/kurochan001/kirimasim-formal-native/pull/45) | 感度リスト、トップの入力になる配列、複数のモジュールを含むファイルなど、古い設計や大きな設計の書き方。[時刻0に実行されない `always @*` のブロック](docs/development-plan.ja.md#p3配列リセットsva反例の再生)を `always_comb` と同じように読んでいた、これまでのすべての版の誤りも修正 |
| [#46](https://github.com/kurochan001/kirimasim-formal-native/pull/46) | 16384ワードまでのメモリー。証拠を仕上げるときに設計全体を探索しないようにし、到達が `INCONCLUSIVE` になることがある問題を解消 |
| [#47](https://github.com/kurochan001/kirimasim-formal-native/pull/47) | 有界検査で、メモリーのワードではなく書き込みと読み出しを追い、大きなメモリーを読む目標も判定 |
| [#48](https://github.com/kurochan001/kirimasim-formal-native/pull/48) | 設計の中の X リテラルを、任意の値として扱う |
| [#49](https://github.com/kurochan001/kirimasim-formal-native/pull/49) | [複数のクロック](docs/faq.ja.md#q36-複数のクロックはどう扱われますか)。クロックの間には何の関係も仮定しない |
| [#50](https://github.com/kurochan001/kirimasim-formal-native/pull/50) | [ゲートされたクロック](docs/faq.ja.md#q37-ゲートされたクロックはどう扱われますか)。ゲーティングセルと、そのためのラッチにも対応 |
| [#51](https://github.com/kurochan001/kirimasim-formal-native/pull/51) | ベクトル、構造体、配列の1ビットをクロックに使う設計。#49 以降の全版にあった誤りも修正。[駆動元が2つある](docs/development-plan.ja.md#p3配列リセットsva反例の再生)クロックを、1つしかないものとして読んでいた |
| [#52](https://github.com/kurochan001/kirimasim-formal-native/pull/52) | 1つのクロックの[両方のエッジ](docs/faq.ja.md#q38-1-つのクロックの両方のエッジを使う設計はどう扱われますか)を使う設計 |
| [#53](https://github.com/kurochan001/kirimasim-formal-native/pull/53) | [X や Z を含む](docs/faq.ja.md#q35-1bx-はどう扱われますか)パラメーターと列挙型の値。名前を付けた `casez` のパターンにも対応 |
| [#54](https://github.com/kurochan001/kirimasim-formal-native/pull/54) | スキャンモードのマルチプレクサーなど、複数の信号がそろって有効になる[非同期リセット](docs/faq.ja.md#q28-非同期リセットはどう扱われますか) |
| [#55](https://github.com/kurochan001/kirimasim-formal-native/pull/55) | `q <= #1 d` のような、代入とネットの[遅延](docs/faq.ja.md#q39-q--1-d-のような遅延はどう扱われますか) |
| [#56](https://github.com/kurochan001/kirimasim-formal-native/pull/56) | デュアルポート RAM の2つのポートのように、同じレジスタかメモリーに代入する[2つのプロセス](docs/faq.ja.md#q40-2-つのプロセスが同じレジスタやメモリーに代入するとどう扱われますか) |
| [#57](https://github.com/kurochan001/kirimasim-formal-native/pull/57) | #3 以降のすべての版にあった誤りを修正。[イベントの信号から作ったワイヤー](docs/development-plan.ja.md#p3配列リセットsva反例の再生)を `if` で読むリセットは、シミュレーションではかからないことがあるのに、必ずかかるとみなしていた |
| [#58](https://github.com/kurochan001/kirimasim-formal-native/pull/58) | modport の付いた [interface](docs/supported-syntax.ja.md#階層)をトップのポートに使う設計 |
| [#59](https://github.com/kurochan001/kirimasim-formal-native/pull/59) | 出力ポートの初期値、宣言のないワイヤー、0回の繰り返し、代入先の連接の中の添字、65,536ビットまでのベクトル |
| [#60](https://github.com/kurochan001/kirimasim-formal-native/pull/60) | `rst_n[2]` や `\|rst` のように、ベクトルのビットを使う[リセット](docs/faq.ja.md#q28-非同期リセットはどう扱われますか) |
| [#61](https://github.com/kurochan001/kirimasim-formal-native/pull/61) | 有界検査での[任意の大きさのメモリー](docs/supported-syntax.ja.md#メモリー)。16384ワードを超えると、レポートには証拠が使うワードだけが出る |
| [#62](https://github.com/kurochan001/kirimasim-formal-native/pull/62) | 実際の設計にある[アサーション](docs/supported-syntax.ja.md#アサーション)の書き方。最初のサンプルでの `$past` や `$rose`、X が届かない場所の `===`、表示するアクション、`initial` ブロックの検査、定数の表 |
| [#63](https://github.com/kurochan001/kirimasim-formal-native/pull/63) | 複数サンプルにわたるアサーションとカバーでの、`rst && en` のように複数の信号で決まる [`disable iff`](docs/faq.ja.md#q27-disable-iff-はいつ検査を取り消しますか) |
| [#64](https://github.com/kurochan001/kirimasim-formal-native/pull/64) | どのレジスタ、クロック、プロパティも左右しない論理での、[`===` による比較](docs/faq.ja.md#q35-1bx-はどう扱われますか)と、駆動元のない信号 |
| [#65](https://github.com/kurochan001/kirimasim-formal-native/pull/65) | アサーションや `cover` を1つずつ外す [`--skip`](docs/reference.ja.md#オプション)。断るときは、原因のプロパティの名前も示す |
| [#66](https://github.com/kurochan001/kirimasim-formal-native/pull/66) | 有界検査での [X との比較](docs/faq.ja.md#q35-1bx-はどう扱われますか)。初期値のないレジスタがあっても `!==` を使える |
| [#67](https://github.com/kurochan001/kirimasim-formal-native/pull/67) | 駆動元のない信号を、サンプルごとに任意の値を取るものとして読む [`--free`](docs/faq.ja.md#q41-どの項目でもどの値でも成り立つことはどう検査しますか) |
| [#68](https://github.com/kurochan001/kirimasim-formal-native/pull/68) | 分周したクロックなど、[レジスタが作るクロック](docs/faq.ja.md#q42-レジスタが作るクロックはどう扱われますか) |
| [#69](https://github.com/kurochan001/kirimasim-formal-native/pull/69) | [入力が選ぶクロック](docs/faq.ja.md#q43-マルチプレクサーが選ぶクロックはどう扱われますか)。値が途中で変わらない入力を指定する、新しいオプション `--stable` も追加。#62 以降のすべての版にあった誤りも修正。最初のサンプルの `$changed(q)` が、[出力ポートで付けた初期値](docs/development-plan.ja.md#p3配列リセットsva反例の再生)を無視していた |
| [#70](https://github.com/kurochan001/kirimasim-formal-native/pull/70) | [X との比較](docs/unbounded-proofs.ja.md#x-との比較)を、`--k-induct` と `--find-invariant` でも受け付ける。#66 以降のすべての版にあった誤りを修正。[このような比較](docs/development-plan.ja.md#p3配列リセットsva反例の再生)を読む非同期リセットや `disable iff` が、失敗を隠すことがあった |
| [#71](https://github.com/kurochan001/kirimasim-formal-native/pull/71) | `@(posedge clk or negedge clk)` や `@(edge clk)` のように、1つのイベントでクロックの[両方のエッジ](docs/faq.ja.md#q38-1-つのクロックの両方のエッジを使う設計はどう扱われますか)を使うプロセスとプロパティ |
| [#72](https://github.com/kurochan001/kirimasim-formal-native/pull/72) | クロックの周期と、決まっていれば位相も指定する [`--period`](docs/faq.ja.md#q44-クロックの周期はどう指定しますか)。#28 以降の全版にあった[式のファイル](docs/development-plan.ja.md#p3配列リセットsva反例の再生)の不具合も修正（定数による除算を含む証明の式を、ほかのソルバーが読めなかった） |
| [#73](https://github.com/kurochan001/kirimasim-formal-native/pull/73) | [データで開閉するラッチ](docs/faq.ja.md#q45-値が代入されない経路のある信号はどう扱われますか)など、信号に代入しない経路のあるブロック。保っている値は任意とみなす |
| [#74](https://github.com/kurochan001/kirimasim-formal-native/pull/74) | `(c0 & e0) \| (c1 & e1)` のような、[動作中にクロックを切り替える回路](docs/faq.ja.md#q46-動作中にクロックを切り替える回路はどう扱われますか)。クロックの反対のエッジで動くレジスタをイネーブルにしたゲートも対象 |
| [#75](https://github.com/kurochan001/kirimasim-formal-native/pull/75) | 一部のビットにだけ駆動元がある信号の、[駆動元のないビット](docs/faq.ja.md#q41-どの項目でもどの値でも成り立つことはどう検査しますか)の読み出し。`--free 'w[7:5]'` でも指定できる。証明のレポートに出る[ベクトルの一部の名前](docs/development-plan.ja.md#p3配列リセットsva反例の再生)の誤りと、再生の誤り2つも修正 |
| #75の後、PRなし | [設計に含まれないモジュール](docs/development-plan.ja.md#p3配列リセットsva反例の再生)もあるファイル。そこに `1'bz` があっても、設計を拒否しない。公開モジュール2,493個の調査で、次に取り組むことを整理 |
| [#76](https://github.com/kurochan001/kirimasim-formal-native/pull/76) | `assign y = {y[2:0] & b, a};` のように、[別々のビット](docs/faq.ja.md#q47-組合せループがあると言われるのはどんなときですか)だけを通して自分自身に依存する信号。[誤り3つ](docs/development-plan.ja.md#p3配列リセットsva反例の再生)も修正。#63 以降、`disable iff` の条件をブロックで計算すると、結果を出さずに止まることがあった（2つ）。#55 以降、ネットの1ビットだけに付いた遅延を見落としていた |
| [#77](https://github.com/kurochan001/kirimasim-formal-native/pull/77) | [ゲートされたクロック](docs/faq.ja.md#q37-ゲートされたクロックはどう扱われますか)のほかの書き方。`@(negedge g)` のようなパルスの終わりのエッジ、`clk == 1'b0` を使うラッチ、組合せ論理のブロックでの `<=`。全部の値を挙げた `case` には、代入のない `default` があってもよい。プロセスが数千個ある設計の読み込みも高速化。[誤り3つ](docs/development-plan.ja.md#p3配列リセットsva反例の再生)も修正。#62 以降、このような `case` を選択するレジスタが X のとき、`===` がそれを見落とすことがあった。#74 以降、レポートの「ラッチが保つ値」の一覧に、余計なものが入ることがあった。証拠に不要なリセットのパルスが残ることもあった |
| [#78](https://github.com/kurochan001/kirimasim-formal-native/pull/78) | 公開設計でよく使われる小さな書き方。[ラベルのないアサーション](docs/supported-syntax.ja.md#アサーション)（レポートでは `_assert_1` のような名前になる）、ループの中の検査、[1つの信号に混ざったレジスタと組合せ論理](docs/supported-syntax.ja.md#組合せ論理)、条件がデータに依存するループ、パラメーターで選ばれない分岐、`2 ** n`、定数の配線から取るリセット値、同じ定数の繰り返しの代入。#62 以降の[誤り](docs/development-plan.ja.md#p3配列リセットsva反例の再生)も修正。2値の型の信号で、組合せ論理が一部のビットだけを駆動するとき、最初のサンプルの `$past(v)` が宣言の初期値を無視していた |
| [#79](https://github.com/kurochan001/kirimasim-formal-native/pull/79) | 設計が `import "DPI-C"` で呼び出す [C の関数](docs/faq.ja.md#q48-c-の関数を呼ぶ設計はどう扱われますか)。呼び出すたびにどんな値でも返せるとみなし、再生ツールは証拠の値をシミュレーターに渡す。[誤り2つ](docs/development-plan.ja.md#p3配列リセットsva反例の再生)も修正。ポートと同じ名前の変数のように、同じ名前を2回宣言した設計を受け付け、2つを混同していた（全版）。宣言に初期値のあるレジスタに `initial` ブロックが一部の経路でだけ代入するとき、その代入を無視していた（#30 以降） |
| [#80](https://github.com/kurochan001/kirimasim-formal-native/pull/80) | [`inout` ポートと `1'bz`](docs/faq.ja.md#q49-inout-ポートと-1bz-はどう扱われますか)、複数の駆動元が共有するネット。設計が駆動していないポートのビットは、外部が駆動する。駆動元の値が食い違うネットと、どの駆動元も有効でないネットは、任意の値とみなしてレポートに示す |
| [#81](https://github.com/kurochan001/kirimasim-formal-native/pull/81) | クロック付きのプロセスの [`$finish`](docs/faq.ja.md#q50-設計の中の-finish-はどう扱われますか)、`$stop`、`final` ブロック。`$finish` の先も検査を続ける。証拠を示す前にシミュレーションが終わるときは、レポートに示す。`else $fatal` のようなアクションで終わる場合も含む |
| [#82](https://github.com/kurochan001/kirimasim-formal-native/pull/82) | [代入しない経路のある `always_comb`](docs/faq.ja.md#q45-値が代入されない経路のある信号はどう扱われますか)。信号は前の値を保つものとし、レポートの `incomplete` に示す。駆動元のないビットを、ほかのビットだけを使う場所へベクトルごと渡す設計にも対応。結果を出さずに終わる[誤り2つ](docs/development-plan.ja.md#p3配列リセットsva反例の再生)も修正。#80以降は、`inout` ポートを駆動する条件に X との比較がある場合。#64以降は、どの結果にも関係しない値があり、それが任意になるかどうかを駆動元のない信号が決める場合 |
| [#83](https://github.com/kurochan001/kirimasim-formal-native/pull/83) | [設計の内側の信号](docs/faq.ja.md#設計の内側の信号を固定する)も `--stable` で固定できる。クロックを選ぶ設定用レジスタなどに使う。このようなクロックを断るときは、固定すべき信号をメッセージに示す |
| [#84](https://github.com/kurochan001/kirimasim-formal-native/pull/84) | [信号の一部](docs/supported-syntax.ja.md#組合せ論理)に代入するループ。あるブロックが `r[i].x` に、別のブロックが `r[i].y` に代入するような設計 |
| [#85](https://github.com/kurochan001/kirimasim-formal-native/pull/85) | `always_comb` などの[組合せ論理のブロックにある即時アサーション](docs/faq.ja.md#q51-always_comb-の中のアサーションとクロックのない設計はどう扱われますか)と、クロックのない設計 |
| [#86](https://github.com/kurochan001/kirimasim-formal-native/pull/86) | 大きなメモリーなどを持つ[大規模な設計の証明](docs/development-plan.ja.md#p5ic3pdr-と非有界判定)。`--find-invariant` は、証明に必要と分かったレジスタだけを調べる |
| [#87](https://github.com/kurochan001/kirimasim-formal-native/pull/87) | 異常終了していた[数千個の代入を通る経路](docs/development-plan.ja.md#p6性能移植性資源制限配布監査)と、20,000段までの入れ子 |
| [#88](https://github.com/kurochan001/kirimasim-formal-native/pull/88) | 項目が数千個ある `case` のような大きな表。難しい問いでは [Z3 の2種類のソルバー](docs/architecture.ja.md#z3-の-2-種類のソルバー)を交互に使う |
| [#89](https://github.com/kurochan001/kirimasim-formal-native/pull/89) | `--stable` の信号の値によって[止まるクロック](docs/faq.ja.md#q43-マルチプレクサーが選ぶクロックはどう扱われますか)の後ろに、何段も続くゲート |

**教材38課題をすべて有界検査でき、結果はフォークと一致しました。**証明を求める8課題は、全アサーションをまとめた `--k-induct` で成立しました。`--find-invariant` は、その62アサーションをそれぞれ単独で証明します。レジスタ間の関係を推測してから、D9 で決めた自前の PDR で探し、[別の検査に通った結果](docs/development-plan.ja.md#p5ic3pdr-と非有界判定)だけを報告します。[次の作業](#次の作業)に手順と判断の材料を示します。

| 項目 | 実装・検証済み | 残っていること |
|---|---|---|
| P1.2・P1.3 | Linux CI、時間予算、`--details`、前件の到達性 | 共通仕様 0.3 の合意 |
| P2 | M0〜M7 の例題。1ビット317件、多ビット100件、階層12件、演算子126件、プロパティ196件で判定と証拠を照合。拒否22件も確認 | 構文を広げる際も従来の1ビット出力を維持し、追加事例を分けて集計 |
| P3 | パックドの構造体・共用体・配列、小規模メモリー、組合せ論理とポートのアンパックド配列、即時検査（ループの中も含む）、ラベルのないアサーション、上限のあるシーケンスとないシーケンス、名前付きのシーケンスとプロパティ、プロパティの演算子、`until`、サンプル比較、`disable iff` と非同期リセット（どちらもレジスタに対応）、`for` ループ、組合せ論理でのベクトルの一部への代入、1つの信号に混ざったレジスタと組合せ論理、`inout` ポートと複数の駆動元が共有するネット、`$finish`、駆動元のないビット、インスタンス配列、interface、`bind`、`u.q` の読出し、関数とタスク（C の関数も含む）、X リテラル、複数のクロック、クロックの両エッジ（1つのイベントに書く形も含む）、ゲートされたクロック、レジスタが作るクロック、入力が選ぶクロック、動作中にクロックを切り替える回路、クロックの周期の指定、ラッチ、X との比較、波形再生、教材38課題 | 2つのレジスタがそろって有効になるリセット、セットとリセットの両方を持つプロセス |
| P4a・P4・P5 | 候補検査 `--induct`、複数のアサーションを扱う `--k-induct`、不変条件を探す `--find-invariant` は試験機能。後の2つは上限のあるアサーションとないアサーション、数サンプルに及ぶ仮定、`disable iff`、非同期リセットを扱い、どちらでも教材の証明8課題が成立 | 大きい設計での探索、証明書検査 |
| P6・P7 | 深い有界検査の探索短縮、[目標の組ごとのソルバー](docs/notes/performance-2026-12-24.ja.md)、メモリーの上限、シグナルを受けたときのレポート、[性能の基準](docs/notes/performance-2026-12-23.ja.md)、共通の参照モデルとフォークとの比較 | 単独で重い目標の高速化、配布時のライセンス確認、同じ仮定と観測点での外部ツール比較 |

### 短時間で動作を確認する

設定済みのビルドがあれば、ルートから以下を実行します。Linux では `b=build` などに読み替えます。新しい環境では[下のビルド手順](#変更前に再現すること)または [README の macOS 手順](README.ja.md#macos)から始めます。

```bash
b=build-macos
cmake --build "$b" --target kirimasim-formal-native -j2
"$b/kirimasim-formal-native" --version
ctest --test-dir "$b" -R '^native-(smoke|temporal|sequences|assertions|disable|moments|async-reset|register-resets|reset-functions|reset-vectors|delays|writers|top-interfaces|loops|memories|accesses|large-memories|cones|antecedents|k-induction|k-together|k-resets|invariants|relations|long-proofs|helpers|limits|replay|profile|proof-recheck)$' --output-on-failure
```

上記は30試験です。全件は `ctest --test-dir "$b" --output-on-failure` で、単独なら89本、[共通テスト](#共通テストの使い方)を設定すれば97本です。#6 以降の PR は、どれもマージの前に、その版の全試験が macOS arm64 の通常版と ASan/UBSan 版で通りました。それより前の版は、手元の macOS と Ubuntu（ともに arm64）は通常版・ASan/UBSan 版で各32本が通りました。2026年12月22日には macOS の `1cecfc1` でも各32本が通り、[kirimasim 0.7.1 での再生試験](docs/notes/validation-2026-12-17.ja.md#kirimasim-071-での再生2026年12月22日)もすべて通りました。`build-validation-20261217/` は Git 管理外です。この作業環境では `python3 -B build-validation-20261217/audit.py --final --all` で保存済みの集計を検算できます。

### main の CI

[GitHub Actions 初回実行](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/50042159891)は Ubuntu 24.04、GCC 14.2 で両ジョブとも成功しました。両方ともキャッシュのヒットは0/149件で、終了時に保存されました。PR #2 では、[キャッシュなしの実行](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51085685970)と[キャッシュを復元した実行](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51089785484)がどちらも成功しました。復元した実行では149件すべてがヒットし、コンパイルは発生していません。`ccache --show-stats` の表示が149/298なのは、前の実行の件数を含むためです。マージ後の [main の実行](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51099614497)は初回のキャッシュを復元し、149件中10件だけをコンパイルして、約22秒と約38秒で終わりました。設定・ビルド時間はジョブログの時刻からの概算です。

| ジョブ | 設定・ビルド | CTest |
|---|---:|---:|
| [Release](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/50042159891/job/154266846636) | 約451秒 | 32/32、84.87秒 |
| [ASan + UBSan](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/50042159891/job/154266847177) | 約376秒 | 32/32、148.21秒 |
| [Release（PR、キャッシュなし）](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51085685970/job/157742157741) | 約316秒 | 33/33、67.00秒 |
| [ASan + UBSan（PR、キャッシュなし）](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51085685970/job/157742158452) | 約517秒 | 33/33、208.34秒 |
| [Release（PR、キャッシュあり）](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51089785484/job/157756455745) | 約16秒 | 33/33、103.34秒 |
| [ASan + UBSan（PR、キャッシュあり）](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51089785484/job/157756456532) | 約17秒 | 33/33、164.08秒 |

## 変更前に再現すること

[README](README.ja.md) の既存ビルド利用手順を確認します。Ubuntu arm64 で確認した構成は C++23、GCC 14.2、CMake 3.28.3、Ninja、Python 3.12、slang `1340a98f`、Z3 5.3.3 です。`KBUILD` に kirimasim のビルドディレクトリ、`Z3_ROOT` に C++ ヘッダーとライブラリのあるディレクトリを設定し、ここから実行します。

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

トグルの例では `BOUNDED_SAFE` になり、`cp_high` は時点0で成立します。`-R` で絞るときは表の名前に `native-` を付けます。

| 試験名（`native-` を省略） | 確認内容 |
| --- | --- |
| `smoke`、`random-diff` | 60項目と乱択300回路の全列挙 |
| `cli`、`budget`、`build-config` | 版、終了値、検査ごとと全体の時間切れ、依存先の設定エラー |
| `profile` | [目標別の仕事量](docs/reference.ja.md#目標別の計測)、未実行の目標、前件との分離、判定と証拠の一致、ベンチマークの JSON |
| `proof-recheck` | 証明の欠落と破損の検出。実際のソルバーでも試すには `tests/proof_recheck.py` に検査器と [2 つの実行ファイル](docs/unbounded-proofs.ja.md#元の設計でも検査する)を指定 |
| `bench` | 小さい回路での判定。[性能を測る](docs/notes/performance-2026-12-23.ja.md#測り方)ときは `tests/bench.py` を `--quick` なしで実行 |
| `limits` | すべてのモードでのメモリーの上限と各シグナル、無作為な時点でのシグナル、途中までのレポートが残らないこと |
| `vectors`、`vector-diff`、`indexing`、`memories` | 算術、符号、添字範囲、部分書き込みと読み出しの衝突、どのワードも選ばないアドレス |
| `accesses` | 3次元までのランダムなメモリーで、複数の書き込み、ワード間のコピー、部分書き込みを確認。ワードごとにレジスタを使う同じ設計と、判定とサンプルが一致すること。1024ワードのデータについての目標 |
| `large-memories` | `accesses` の無作為なメモリーのワードを、16384ワードを超えるメモリーの離れた場所に移し、小さなメモリーと比べる。証拠が使うワードを小さな設計に与え、同じ目標に到達することも確認。複数の次元、構造体、2つの書き手、クロック、インスタンスの配列、初期値、`trace` と `signals` に出るワード、再生、拒否する書き方 |
| `x-literals` | 代入、条件、`case`、関数、ループ、ポート、初期値、定数に X を含む無作為な設計を、X ごとに自由な入力を持つ同じ設計と比べる。判定とサンプルが一致すること。検査器は、X の値によらない証拠があればそれを選ぶ。その証拠を、すべての X をほかの値に変えて確かめる。設計のまわりには、インスタンスのないモジュールと generate の分岐を置く。その中の Z と X でレポートが変わらないこと。証明、レポートに出る位置、拒否する書き方 |
| `assertions` | アサーション、仮定、`cover` の中の、任意の深さの無作為なサンプル関数。宣言にある値から始まるモデルと、すべての入力の履歴で比べる。証明と、2つ目のクロックがある場合も確認。`===` と `$isunknown` を含む無作為な設計では、検査器が受け付けたものについて、シミュレーターで X を探し、`==` で書いた同じ設計とも比べる。アクション、`initial` ブロックの検査、定数の表、再生、拒否する書き方 |
| `undriven-bits` | 一部だけに駆動元がある、無作為な構造体と配列。残りのビットとその名前を、試験が宣言から求める。配線が読むだけなら受け付け、プロパティが左右されるなら、メッセージがちょうどその名前を挙げること。`--free` を付けた信号の値が、駆動元の値と、残りのビットの任意の値を合わせたものになること（トレースも照合）。初期値、メモリーのワード、リセット、一部のビットの名前が説明に出る補助レジスタ、実は駆動元がある書き方の拒否。`--sim` を付けると証拠を再生する |
| `unread` | `===` と、駆動元のない信号やビットを、無作為な場所に置いた設計。試験は信号の依存関係を自分でたどる。レジスタかプロパティがどれかに左右されるときだけ拒否し、それ以外では、読まれない論理を除いた設計と同じ結果になること。リセット、ゲート、添字、条件で使う設計も1つずつ確かめる。一部のビットに駆動元のない無作為なベクトルでは、各ビットが何を必要とするかを試験が持つ。そのビットが影響し得るときだけ拒否し、メッセージが正しいプロパティを挙げること。そのビットの値を変えてもレポートが同じであること。`--sim` で証拠を再生。どの結果にも関係しない任意の値を、すべてのモードで確認 |
| `comparisons` | `===`、`!==`、`$isunknown` を任意の場所に置いた無作為な小さい設計の全状態を、2つの参照モデルで調べる。1つは X を使うシミュレーション、もう1つは X になり得る値に印を付けるモデル。検査器のサンプルは、2つ目と同じで、1つ目より遅くないこと。レポートに出る名前、メモリー、`$past`、2つのクロック、無作為な `disable iff` も確認。結果が決まらない比較の場所は、別の結果なら経路か検査対象が変わるときに限って出ること。`--sim` で、比較の結果に頼らない証拠を再生。証明では、2つ目のモデルが到達できる状態をすべて調べ、ずっと成り立つ検査対象、失敗するサンプル、帰納段階の結果を比べる。不変条件の節は、アサーションとして読み直す |
| `skip` | 無作為な設計から目標のいくつかを、`--skip` で外した場合と、その行を消した場合の比較。どの検査でも同じレポートになること。対応していない目標、インスタンスや generate の中のラベル、外せないラベルも確かめる。断るときのメッセージが挙げるプロパティを順に外し、対応している目標だけが残ることも確かめる。設計を変え得るために外せない書き方も多数試す |
| `free` | ほかの試験の設計から入力ポートを取り除き、駆動元のない信号に置き換える。変数、ネット、配列、子の出力、ほかのビットに駆動元がある信号の一部の形で、トップとインスタンスの中に置く。メッセージが挙げた名前を `--free` に渡し、結果が変わらないこと。駆動元のあるものは、すべて断ること。表の任意の項目を追うチェッカーをすべての検査で確かめ、リセットと構造体も試す。`--sim` を付けると、設計の中の信号を駆動して再生する |
| `fixed` | 駆動元のある信号を `--stable` で固定した乱択設計。参照では、同じ場所で別の信号に書き込み、入力を読む。すべての検査で結果が一致すること。ほかの試験の設計の入力も、このような信号に置き換える。クロックを選ぶ入力も含み、これはメッセージが示した名前だけを使っても調べる。クロックの選び方ごとにメッセージが示す名前、初期値、リセット、断る書き方。`--sim` を付けると `force` で再生する |
| `selections` | 無作為な式で選ぶビットと範囲。宣言範囲の外も含めて、すべての入力で評価器と比べる。既知のビットと不明なビット、一部だけに及ぶ書き込み、代入先の連接に添字がある代入と1つずつの代入との比較、証明、拒否する書き方 |
| `packed` | 入れ子の構造体、共用体、配列をたどる無作為な読み書きを、すべての入力で比べる。1ビットの名前、代入パターン、大きな配列とメモリーの比較、ポート、拒否する書き方 |
| `arrays` | 範囲の異なるアンパックド配列を、全体、一部の範囲、`foreach`、インスタンス、関数で写す無作為な設計を、すべての入力で要素のリストと比べる。3次元までのメモリーへの行や要素の代入と、クロックエッジの後のワードも比べる。リセット、定数、証明、拒否する書き方 |
| `loops` | ループの展開、`+:` と `-:`、定数の演算、即時の検査の `$past` |
| `clocks` | ほかの8つの試験の無作為な設計で、クロックを別の名前や立ち下がりエッジに変えても結果が同じになること。クロックの見つけ方、再生、拒否する書き方 |
| `several-clocks` | 2〜3個のクロックを使う無作為なプロセス、リセット、検査を、エッジのすべての順序について `register-resets` のイベントシミュレーターと比較。証明も確認。ほかの12の試験の設計に2つ目のクロックを加え、それが自由でも、エッジがなくても、結果が変わらないこと。入力が1つのベクトルのビットである場合と、その範囲の向き。2つのクロックの間の FIFO、再生、拒否する書き方 |
| `gated-clocks` | `several-clocks` の設計で、入力とプロセスの間に無作為なゲート、セル、インバーターを置いたもの。入力が1つの場合も含む。比較の基準では、直前のラッチの入力が真のときだけエッジがある。ほかの12の試験の設計を、開いたままのゲート、自由なゲート、2段のインバーターの後ろに置き、結果が変わらないこと。つながったセル、どこからも読まないラッチ。ベクトル、構造体、配列に入れたゲートされたクロックを、ポート、連接、インスタンス配列に通すこと。再生、拒否する書き方 |
| `gate-styles` | `gated-clocks` と `both-edges` の設計で、プロセスとプロパティがパルスの終わりのエッジも使う。比較の基準では、ゲートされたクロックごとにレベルを持たせ、元のクロックだけがそれを変える。クロックを定数と比べるラッチ、`<=` のブロックを通るイネーブル。`<=` のブロックを、同じ内容の `=` のブロックとシミュレーターでも比べる。全部の値と `default` を持つ `case` を表と比べ、選択する信号に X がある場合はシミュレーターとも比べる。証拠に必要なラッチの値、拒否する書き方 |
| `register-clocks` | 1段か2段のレジスタが作るクロックと、その後ろのゲートとラッチ、レジスタの間の配線、ブロック、ポートを持つ無作為な設計。シミュレーションで起こり得るすべての順序と、クロックの遅延をそろえた回路を調べるモデルと比べる。有界検査、証明、証拠が示す順序。`--sim` を付けると、シミュレーターでも同じ設計を動かし、その順序がモデルのどれかに当たることを確認。同じ設計の一部のブロックを `<=` にした場合は、それを理由に拒否してもよいが、受け付けたら結果が一致すること。ほかの試験の設計を分周器の後ろに置き、1サンプルが2サンプルになるだけで結果が同じこと。レジスタの一部への代入のすべての形、ラッチ、メモリー、拒否する書き方 |
| `clock-muxes` | 1つ以上の入力がクロックを選ぶ無作為な設計。分周器、ゲート、インバーター、別のマルチプレクサーを挟む場合と、値によってクロックが止まる場合を含む。止まるクロックの後ろには、ゲートを何段も続けることが多い。比較の基準は、値ごとにクロックを固定した別々の設計で、証拠はどれも、その値の設計にもあること。入力が選ぶリセット、有界検査、証明、不変条件。ほかの試験の設計を選ばれたクロックの後ろに置き、結果が変わらないこと。テストモード、セル、定数、再生、拒否する書き方 |
| `selected-clocks` | 2つか3つのクロックを動作中に切り替える無作為な回路。イネーブルはレジスタ、ラッチ、セルのどれかで、分周器、リセット、周期の指定、後ろのゲートも組み合わせる。比較の基準は、入力のレベルとラッチが保つ値を持ち、2つのパルスの境目では両方の場合をたどる。有界検査、証明。印のない証拠は、どちらの場合でも成り立つこと。`--sim` を付けると、シミュレーターの無作為な実行が、すべて基準の経路に含まれること。ほかの試験の設計をこの回路の後ろに置き、1サンプルを2サンプルと数えれば結果が変わらないこと。いろいろな書き方、クロックの数、再生、拒否する書き方 |
| `both-edges` | `several-clocks` と `gated-clocks` の設計で、クロックの両方のエッジを使う。両方のエッジで動くプロセスとプロパティも含む。基準のシミュレーターでは、このクロックにレベルを持たせ、プロセスはそれを調べられる。ほかの12個の試験の設計に、もう片方のエッジで動くプロセスを加え、1サンプルが2サンプルになるだけで結果が同じことを確認。すべてのイベントを両方のエッジにした設計では、結果が何も変わらないことを確認。小さな JTAG ポート、DDR のレジスタ、インバーター、エッジごとのラッチとゲート、再生、拒否する書き方 |
| `clock-periods` | 2つか3つのクロックのエッジの短い並びすべてに `cover` を1つずつ置く。検査器が到達するものは、時間軸の上で位相を細かく変えて求めた並びと一致し、どれも最初のサンプルで到達すること。両方のエッジ、位相の指定、周期のないクロックも含む。`several-clocks`、`gated-clocks`、`both-edges` の無作為な設計に周期を付け、すべての検査で調べる。ほかの試験の設計に、周期と位相が同じ2つ目のクロックを加えても、結果が何も変わらないことを確認。証明の帰納段階で加えたレジスタの値、読む側が十分に速い必要があるストリーム、論理を通ったクロック、再生、拒否するオプション |
| `held-values` | 代入しない経路のある無作為なブロックを、自由な入力を最初に代入する同じブロックと比べ、ラッチのモデルとも比べる。モデルでは、サンプルの間に入力が1つずつ変わる。ラッチに起こり得ることを検査器が見落とさないことと、`held` のない証拠がラッチの値によらないことを確認。証明でも比べる。`--sim` を付けると、シミュレーターがモデルと同じ値になることと、レジスタが作るクロックのある設計でシミュレーターがたどった経路を検査器も見つけることを確かめる。ラッチのいろいろな書き方、一部のビット、再生、拒否する形。`always_comb` では、レポートの一覧も確かめる。値が決まらない入力のある信号がすべて載り、どの経路でも代入している信号は載らないこと |
| `styles` | 感度リストを持つ無作為なブロックを `always_comb` と比較（シミュレータでも比較）。リストから1ビットを除いた場合の拒否。ストリーム連接を1ビットずつの連接と、トップの入力の配列を1本のベクトルと比較し、再生も確認。信号のすべての組について、ブロックが時刻0に実行されるかをシミュレータと比較。駆動元のないビット、複数のモジュールを含むファイル、古い書き方のポート、値の付いたポートとトップに置いたレジスタとの比較、宣言のないワイヤー、パラメーターの検査、別々のプロセスが駆動するメンバー、20,000個の信号を通る経路、数千段の入れ子、900行の無作為な表、拒否する書き方 |
| `interfaces` | interface の信号、レジスタ、メモリーを無作為に作り、1つだけ、または配列で置く。modport を通したモジュール、interface 自身、トップのそれぞれが駆動し、interface を使わない同じ論理と比べる。リセット付きの小さなバスを全モードで検査、拒否する書き方 |
| `top-interfaces` | ほかの試験の設計で、クロックを含むポートを、1つか配列の interface を通すように書き換える。結果が変わらないこと。`--sim` を付けると、テストベンチが interface を駆動して再生する。その interface の中の論理とレジスタ、証明、拒否する書き方 |
| `scopes` | 1つずつ、配列、生成ブロックに置いた無作為なモジュールに、それぞれ `bind` で別のモジュールを付け、モジュールをまたいで信号を読む。全インスタンスの計算と比べる。FIFO に付けたプロパティを全モードで検査、拒否する書き方 |
| `combinational`、`structure`、`instances` | 依存関係、定数、package、分岐の優先順位、階層ラベル、つながない出力と分けてつなぐ出力。拒否は理由まで確かめる |
| `partial` | ベクトルの一部と連接への代入、子の出力からの接続を、別に書いた計算と全入力で比較。値のないビットとループの拒否。二重の駆動も、同じ定数でなければ拒否 |
| `bit-cycles` | 代入、ブロック、関数、インスタンスを通って自分自身に依存する、無作為なベクトル、構造体、配列、メモリーのアドレス。各ビットが必要とするビットを試験が記録する。自分自身を必要とするビットがあるときだけ拒否し、そのビットの名前を示すこと。すべてを X から始める4値の参照モデルと、全入力で値が一致すること。同じ論理の後ろにレジスタを置いた有界検査と証明、ラッチ、ゲート、リセット、`disable iff`、レジスタが作るクロック、1ビットだけの遅延、長い経路も確かめる。`--sim` では同じ設計をシミュレーターで動かす。ほかの試験の設計で、入力がこのようなベクトルを通るように書き換えても、結果が変わらないこと。互いを起動し合う無作為なブロックを `disable iff` の条件に使い、信号ごとに1つのブロックで全起動元を直接読む設計と照合する |
| `unlabelled` | プロパティとプロセスの中の検査を持つ無作為な設計。generate、ループ、分岐、名前付きブロックの中にも検査を置き、一部からラベルを外す。新しい名前とソースの位置を試験が予測する。どの検査でも、`--skip` を付けても、ラベルがあるときと同じレポートになること。`--sim` を付けると、位置を手掛かりに再生する |
| `mixed-drivers` | 無作為なレジスタと組合せ論理の値を、1つのベクトル、構造体、配列の部分として書いた設計。範囲の向きは自由で、全体、一部、ループ、連接、入力による添字で書き込む。信号を1つずつ分けた設計と、どの検査でも同じ結果になること。レポートの名前が、ちょうどレジスタのビットを選ぶこと。初期値、リセットも確かめる。`--sim` を付けると、部分ごとに `--deposit` を使って再生する |
| `combinational-checks` | アサーション、仮定、カバーを代入の間に置いた乱択ブロック。子モジュールの中のものも含む。クロックは、なし、1つ、2つの場合がある。試験は、ブロックを独立に実行してすべての状態をたどり、失敗と到達が最初に起きるサンプルを求める。すべてのモードの結果がこれと一致すること。`$fatal` で途中で終わる経路も、エッジの直後に終わるものを含めて求める。`simulation_ends` は、ほかに経路がないときにだけ付くこと。`--sim` を付けると、クロックのない設計も含めて証拠を再生する |
| `loop-parts` | ベクトル、構造体、配列の一部にループで書き込む、乱択ブロック。定数で決まる条件や、途中で終わるループも含む。試験は、同じ文を独立に実行する。2つのブロックが同じビットに代入する設計だけを拒否し、それ以外では、すべての入力で各ビットが期待どおりの値になること。証明でも確かめる。値のない経路があるビットは任意の値を取り、その信号がレポートの一覧に載ること。`--sim` を付けると証拠を再生する |
| `imported` | いろいろな場所で C の関数を呼ぶ無作為な設計を、結果を自由な入力に置き換えた設計と比較。どの検査でも判定とサンプルが一致し、レポートに必要な値が出ること。別の評価器が、関数の返した値から全信号の値を求める。`--sim` を付けると、C のライブラリーを使う無作為なシミュレーションとこの評価器を比べ、証拠も再生する。シミュレーターが関数を呼ばない場合は、再生ツールがその呼び出しを示すこと。初期値のすべての書き方、いろいろな型の結果、X、ラッチ、自分の引数に戻る呼び出し、レジスタが作るクロック、2回宣言した名前、拒否する書き方 |
| `tristates` | 子、インスタンスの配列、ループ、連接、Z を含む定数が駆動するパッドとバスのある無作為な設計を、決まらない値を自由な入力に置き換えた設計と比較。どの検査でも結果が同じになること。0、1、Z を扱う評価器が証拠をたどり、レポートに出るはずのネットを求める。`--sim` を付けると、全ネットの Z、X、値をシミュレーターと比べ、証拠も再生する。ほかの試験の設計の入力を `inout` ポート、子、共有するネットに通しても、結果は変わらないこと。構造体、interface、メモリー、オープンドレインの線、不正なレポート、拒否する書き方 |
| `endings` | `$finish` と `$fatal` がプロセス、タスク、ループ、アクションにあり、X にも左右される無作為な設計を、呼び出しを表示に置き換えた設計と比較。どの検査でも判定とサンプルが同じになること。解釈器がすべての経路をたどり、`simulation_ends` が付くのは、同じサンプルに着く経路がどれも途中で終わるときだけであることと、呼び出しとサンプルが正しいことを確かめる。`--sim` を付けると、シミュレーターがちょうどそこで終わることを確かめ、ほかの証拠は再生する。複数のクロック、ゲート、分周、マルチプレクサーを含むほかの試験の設計に、シミュレーションを終えるプロセスを加え、それが起こらないという仮定と比べる。1つのサンプルの中での順序、`final` ブロック、不正なレポート、拒否する書き方 |
| `rtl-forms` | `moments` の設計に、定数の配線から取るリセット値、パラメーターで選ばれず検査器が読めない分岐、繰り返し代入する定数、どこからも読まない初期値を加える。レポートが変わらないこと。最初のサンプルの値、選ばれない分岐の中の検査、拒否する形、再生も確かめる |
| `operators` | すべての演算子を組み合わせた無作為な式を、幅と符号の規則を独自に持つ計算と全入力で比較。`casez`、`casex`、`inside`、複合代入、証明の中の演算子、拒否する形 |
| `procedural` | 変数、ループ、`break`、`continue`、`return` を含む無作為なブロック、関数、タスクを、別に書いたインタープリターと比較。タスクは文の一部を置き換えたもので、結果を変えてはならない。関数の呼び出しは slang の定数評価とも比較。拒否する形と理由 |
| `declarations` | 互いに使い合う引数付きのシーケンスを無作為に作り、すべての入力履歴と比較。数サンプル前の `$past`、既定のクロックと条件、`initial` と宣言の初期値、拒否する形 |
| `positions` | 拒否が示すファイル名、行、列。式、文、宣言、プロパティ、インスタンス、`include`、マクロのそれぞれで、常に1行であること |
| `writers` | 2つのプロセスが同じレジスタやメモリーの語に代入する無作為な設計。3つのプロセスが組になって連なる形と、2つのクロックも含む。参照モデルは、順序を入力で選ぶ1つのプロセス。有界検査、証明、レポートに出る後のプロセス。`--sim` を付けると、レポートの順序どおりに参照モデルをシミュレーターで動かす。1,024語のデュアルポート RAM、拒否する形 |
| `long-bound`、`long-random` | 深さ32以上での経路延長と遅い違反、補助検査の上限に達した場合の判定、短縮が働くこと |
| `cones` | 入力、リセット、条件、仮定でつながることのある複数の部分を持つ設計を、設計全体の探索と照合。証拠は設計全体でたどる。依存の種類ごとの例、ソルバーの数より多い部分、部分ごとに終わり方の違う深い検査。同じ種類の設計での証明と、関係のないカウンターや、まとめたときだけ意味を持つアサーションの例 |
| `temporal`、`random-temporal`、`sampled`、`sequences` | 次周期の仮定、サンプル比較、固定遅延、連続反復 |
| `properties` | `not`、`and`、`or`、`implies`、`iff`、`if`、`case`、含意、`nexttime`、範囲付きの `always` と `eventually` を無作為に入れ子にしたプロパティを、すべての入力履歴で規格どおりの計算と比べる。証明、名前付きプロパティ、上限、拒否する書き方 |
| `unbounded` | `$`、`[->2]`、`[=2]` を含むシーケンスと、`until`、`always` を含むプロパティを無作為に作り、すべての入力履歴で一致の終わりを計算して比べる。`$` を大きな上限に替えたものとも、リセット、レジスタ、不定のビットを含めて比べる。何によっても失敗しないもの、深い検査、拒否する書き方 |
| `ranges` | 範囲、`[*0:2]`、`or`、`and`、`intersect`、`throughout`、`within`、`first_match`、`not` を無作為に入れ子にしたシーケンスと、すべての入力履歴との比較。`disable iff`、仮定、前件の到達も含む。違うサンプルを読まない限り一致しない、何サンプルも前の条件。上限と、拒否する書き方 |
| `disable` | 検査の各サンプルでの取り消し、数サンプルに及ぶ仮定を解除するパルス、既定の条件の範囲、対象外の条件 |
| `moments` | 入力、レジスタ、配線（ブロックが代入するものも含む）のいくつかで決まる無作為な条件を、すべての入力の履歴で参照モデルと比べる。リセット、証明、2つ目のクロックがある場合も確かめる。証拠ごとに、別の参照モデルが、信号の変化とその後のゲートの順序をすべて試す。`may_be_canceled` がなければ、どの順序でも条件が真にならないこと。`--sim` を付けると、その証拠をシミュレーターでも確認する |
| `async-reset` | サンプル時点とその間のリセット、`reset_pulses`、`disable iff` との組合せ、対象外の書き方 |
| `register-resets` | すべてのモードでのレジスタを使うリセットと `disable iff`、連鎖、一瞬だけの値、開始時、定数の分岐、拒否する形 |
| `reset-functions` | 入力とレジスタの無作為な関数を、いろいろなゲートで書いてリセットにした設計。ゲートごとに遅れが違うモデルと比べて、受け付けるかどうかを確認。同じ設計をすべてのモードでも確認。2つのサンプルの間に入力が無作為に変わったとき、どの状態に到達できるか。決まった順の何回もの変化、再生、拒否する形 |
| `reset-vectors` | ほかの試験の設計で、入力のいくつかを任意の範囲のベクトルに移す。結果が変わらないことと、レポートがベクトルと各パルスのビットを示すこと。`\|rst` や `v == 5` のような条件と、1ビットずつの入力で書いた同じ条件との比較。サンプルの間の変化の後に2つのレジスタが取れるすべての値。構造体、配列、interface、証明、再生、拒否する形 |
| `delays` | ほかの試験の設計に無作為な遅延を加えたもの。結果が変わらないか、決まった理由で拒否されることを確認。`--sim` を付けると、遅延のある設計とない設計をシミュレーターで並べて動かす。再生、拒否する形 |
| `immediate` | 即時検査の分岐条件を、全入力の列挙と比較。`break` と `continue` を含む無作為なループも調べる。ループでは、すべての回が1つの名前を共有する |
| `antecedents`、`replay` | 前件の到達性、波形と不正な証拠 |
| `induction`、`random-induction`、`k-induction` | 候補の3条件と k 帰納法の基底・帰納段階 |
| `k-together` | まとめて仮定するアサーション、個々の帰納段階、範囲外の読み出しの値、すべての経路を終わらせる仮定 |
| `k-resets` | 基底と個々の帰納段階での `disable iff` と非同期リセット、必要なパルス、`ALL_UNSAT` での到達可能な全状態 |
| `invariants` | 報告された節と全列挙の照合、失敗、時間の制限、式のファイルとその演算子、ビットの添字、拒否する形。2^20ビットのメモリーを持つ設計で、それを必要としない2つのアサーション |
| `long-proofs` | 無作為な状態機械と、数サンプルに及ぶプロパティを `--k-induct` と `--find-invariant` で調べ、すべての経路と比べる。リセットの有無も含む。シフトレジスタ、期限のある応答、遅い失敗、複数のサンプルで判定する検査 |
| `helpers` | 無作為な状態機械と、数サンプルに及ぶ仮定、上限のないアサーションを `--k-induct` と `--find-invariant` で調べる。各サンプルの後に残る要求を求めて、パルスも含めたすべての経路をたどる。報告されたレジスタを機械と並べて動かし、その式の文字列は式の評価器と比べる |
| `relations` | 関係の各形と全列挙の照合、アサーションとしての読み直し、符号付きの添字と短いメモリー、難しい問い合わせで短くなる有界検査 |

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

省略時は11試験群を一時ディレクトリで実行します。末尾の `--suite operators` と `--suite properties` には、共通試験 `94406ee` で更新した native の期待値が必要です。古い版では既定で従来の9試験群を実行します。`--depths 2..256` で全深さを選べます。`--sim` に kirimasim の実行ファイルを指定すると正常版と不具合版で反例を再生します。`--suite vectors` は多ビット7設計の有界判定と証拠を検算します。両方式を検査する場合は共通テストの `run.py --vectors-both` を使います。共通テスト側の `--vectors` は旧版の拒否を期待します。

`--sim "$KIRIMASIM" --verify-waves` で、通常の再生に加えて全証拠を [再生ツール](tools/replay.py) で検算します。`--details` の結果も共通試験の期待値と照合し、各状態に `--deposit` を指定します。少数の例は `python3 -B tests/replay.py build/kirimasim-formal-native --sim "$KIRIMASIM"` で確認できます。

`python3 -B tests/sampled.py build/kirimasim-formal-native --sim "$KIRIMASIM"` で、2ビットの16通りの遷移を照合します。kirimasim 0.6.2（`00e538d1f030`）と公開版の 0.7.1（`e7a1e0c8ec14`）は `!$rose(x)` などを後件に置くと拒否するため、再生用には各関数を直接後件に置きました。

`python3 -B tests/disable.py build/kirimasim-formal-native --sim "$KIRIMASIM"` は、乱択した設計の証拠を再生します。立ち上がりの間だけのリセットをシミュレーターがどう扱うかも確認します。`tests/async_reset.py`、`tests/register_resets.py`、`tests/several_clocks.py`、`tests/gated_clocks.py`、`tests/cones.py`、`tests/loops.py`、`tests/k_resets.py`、`tests/invariants.py` でも同じオプションを使えます。別の設計を調べるには `--count` と `--seed` を使います。`tests/invariants.py`、`tests/relations.py`、`tests/register_resets.py`、`tests/handbook.py` に `--smt yices-smt2` を付けると、不変条件のすべての問い合わせを別のソルバーでも確かめます。

`native-shared-antecedents` は [前件の検査](tests/antecedents.py) から共通側の `vacuity.py` を読みます。10構成で深さ12までの前件96件（到達52件、未達44件）と到達例の遷移を照合します。

`--suite hierarchy` は共通テストの `branches` の4構成で深さ2、3、5を比較します。従来の CLI の拒否を確認する共通側の `hierarchy.py` から回路と構成だけを読み、判定と証拠は受理する検査用の期待値で検算します。

2026年12月30日に macOS arm64 で共通試験 `94406ee` の追加分を kirimasim 0.7.5 で再生しました。演算子とプロパティを合わせて証拠1,648件、5,948サンプル、正常版と不具合版161組が一致しました。従来の429件のレポートも計測機能の追加前後でバイト単位で一致しました。再現には同じ版の共通試験で `--suite operators --suite properties --sim "$KIRIMASIM" --verify-waves` を使います。

**固定版の注意点**　CI は共通試験 `94406ee` の参照モデルと、このリポジトリでビルドした検査器を組み合わせます。共通側の `versions.json` は native `ea9a90e` を指定しています。従来の429件だけを比較する場合は共通試験 `43058a8` を使います。比較する両方の実行で共通試験の版を揃えます。

`native-machines` の既定は8表です。全65,536表では正常版と各表の1ビット故障を検査します。`--start N` で途中から再開し、`--all-flips` で各表の16通りを全て検査できます。グラフの最短路と時刻展開した全列挙を照合し、到達集合を帰納的検査の候補に使います。

```bash
python3 -B tests/sweep_native.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536
```

L1 の4構成を確認するには、信頼する kirimasim-unr のチェックアウトを指定します。`--sim` は native の各到達例を直前と到達時点までの2回再生します。`--informal` はフォークの最初の到達時点を照合します。どちらも省略できます。[この試験](tests/l1.py)では UNR のテストベンチ生成処理に直接入力列を渡します。UNR `3603bbb` では多ビットの結果を読み込む `analyze` も検証しました。同じ版の `tests/README.md` の手順に従って各機能を有効にします。

```bash
python3 -B tests/l1.py build/kirimasim-formal-native ../kirimasim-unr --sim "$KIRIMASIM" --informal "$INFORMAL"
```

## 実装の読み順

全体の図、ファイルの分担、試験の方法は[実装の構成](docs/architecture.ja.md)にあります。次の表は、変更するときに守るべき性質です。

| 入口 | 守るべき性質 |
|---|---|
| [main](src/main.cpp) → [readDesign、Reader](src/frontend.cpp) | slang の診断、単一トップ、信号の所属、型、クロック、駆動元、プロパティを出力作成前に確認します。式を再帰でたどる関数が多いため、`main` はすべてを1 GiB のスタックを持つスレッドで動かします。 |
| [Hierarchy](src/hierarchy.cpp) | `findClock` は、エッジを使うすべてのイベントに現れる、ただ1つのトップの入力をクロックとします。それがなければ、プロセスとプロパティごとにクロックを決めます。イベントが2つあるプロセスは、リセットの値を読みますが、クロックの値は読みません。ただし、イベントに両方のエッジがある信号は、プロセスが値を読んでいてもクロックです。クロックは信号の1ビットで、`Bit` で表します。位置は右から数え、アンパックド配列では左端の要素から数えます。イベントがほかの配線なら、`split` がその1ビットの論理をたどり、1つの入力とゲートのイネーブルに分けます。クロックのビットの駆動元は、ちょうど1つでなければなりません。トップの入力では、外からの駆動を1つと数えます。トップのポートの interface は、slang がトップの横に置きます。そのため別に調べ、名前はポートから取ります。どこかのビットがクロックである信号は、モデルの中に値を持ちません。そのため、残りのビットも読めません。`gates` には、エッジに必要な条件を持たせます。ゲートされたクロックは、一覧で元のクロックより後に並べます。両方のエッジを使うクロックは、一覧に2つの項目を持ち、`other` で互いを指します。ゲートとラッチでは、`edgeOf` で正しいエッジの項目を選びます。クロックは値として読めないので、選び間違えても、必ず拒否で終わります。レジスタが作るクロックも `gates` に入り、`state` がそのレジスタのビットを指します。このクロックはほかのレジスタと同じく値を持ち、`isClock` は偽です。`stepsOf` は、入力までの間にあるレジスタの数を返します。`selects` には、`--stable` の信号のうち、クロックが読むビットを入れます。設計の内側の信号を固定したときは、`fixed` にも入ります。読む側は `readAs` が返すパスを使い、駆動する側は `name` が返す `!driver` 付きの名前を使います。駆動する側は最後に `dropDrivers` で取り除くので、信号の名前を持つ表をモデルに加えたら、ここにも加えます。`Events::fix` は、クロックをたどり始める前に駆動元を切り離します。`hintFor` は、メッセージの末尾を作るだけです。クロックの手前にある信号をいくつか選んで値を試し、元のクロックが1つに決まる最小の組を示します。`ClockTree` は、その値ごとにクロックをたどり、同じ項目は共有します。1つのクロックが複数の項目を持つことがあり、そのプロセスは項目ごとに1回ずつ読みます。写しの条件は、`isSelected` で互いに重ならないようにします。両方のエッジで動くプロセスは、エッジごとにも写しを持ちます。どの写しでも、クロックの値は `Frame::level` です。これを読めるのは、ちょうどそのビットを選ぶ式だけです。ある値で止まるクロックにも、項目（`Gate::never`）が必要です。ないと、その値での初期値、リセット、ラッチを誰も確かめません。レベルが分かるものは `held` が見つけます。ゲートの後ろのレベルはラッチが保持する値で決まるので、`isStopped` が見つけます。論理が複数のクロックを1つにまとめたクロック（`Gate::joins`）は、同じ値の中に、元のクロックごとの項目を持ちます。`inMode` と `variantsOf` はそのすべてを、`gatesOf` は1つの項目が通るゲートを返します。元のクロックは `sidesOf` で見つけます。ゲートのパルスが終わるエッジは、`Gate::pulse` を持つ項目です。元になるのはゲートの元のクロックの反対のエッジで、イネーブルは空です。その時点ではラッチがもう開いているかもしれないためです。ゲートがパルスを通したかどうかは、`pulse` の項目に対する `isActive` で調べます。元のクロックになる入力には、両方のエッジが必要です（`needsLevel`）。ほかのクロックのエッジが通るかどうかが、そのレベルで決まるためです。slang のシンボルごとに接続先とスコープを解決します。同じ名前の別インスタンスを混同しません。インスタンス配列の要素は、slang が並べるとおり、範囲の小さい添字から数えます。ほかのモジュールの信号は読めますが、代入できるのは interface の信号だけです。modport の項目は interface の信号を指すので、シンボルを比べる前に `signal` で元の信号に直します。出力は、幅、符号、範囲がすべて同じときだけ親の信号と1つにまとめます。それ以外の接続は `assign` として扱います。 |
| [Words](src/memory.cpp) | 次元ごとに、添字のビット列の順にワードを並べ、読み出しは選択回路、書き込みはワードごとの条件付き代入に展開します。何も選ばない添字があり得る次元では、添字の値を1つずつ比べ、読み出しの最後を不明な値にします。不明な値は全次元で共通です。ワードを持つのは、クロック付きの論理が駆動する配列だけです。それ以外の配列は、最初の式を読む前に `becomeWire` が1本のベクターに変えます。型ではなく `isMemory` で判別してください。`follow` は、読み書きを添字のまま別に記録します。それ以外の方法でワードに触れるメモリーは `keepAccesses` が外し、探索はワードを使います。16384ワードを超えるメモリーには、ワードがありません。`Model::large` に入り、読み出しは `Access`、書き込み先は `Update::word` で表します。全ワードが必要になる書き方は拒否し、名前を引く前に `largeWord` で確かめてください。 |
| [Ranges](src/range.cpp) | 添字の上下限と刻みは、桁あふれで折り返す場合も含めて、式がとりうるすべての値で正しくなければなりません。読み出しが不明になりうるかをこれで決めるので、誤ると動作を見落とします。拒否は添字の型だけで判断します。必ず範囲外になる添字を計算する設計もあるからです。 |
| [frontend](src/frontend.cpp) の `step`、`selection`、`destination` | 添字とメンバーは、その手前の値の中での位置を選びます。範囲を外れた添字が、読み書きのどちらでも、隣の要素に及んではいけません。1ビットの名前は、モデルの `bitName` だけで作ります。報告する不変条件は、そのままアサーションとして使えなければならないからです。 |
| [frontend](src/frontend.cpp) の `checkLiterals`、`literal`、`dependsOnX`、`erasesX` | X リテラルを任意の値として扱うのは、設計が動作中に評価する場所だけ。`checkLiterals` が構文からその場所を見分け、ほかはすべて拒否する。ほかの場所では slang 自身が値を計算し、X を 0 に変えたり、分岐の一方だけを選んだりするため。設計にインスタンスのない部分は調べない（`withoutInstance`）。同じ理由で、X に依存する式では、関数を通す場合も含めて `constant` は値を返さない。定数の値は、`passesBits` に挙げた、ビットをそのまま渡す書き方に限る。定数を読む場所は、どれもリテラルと同じように確かめる。`erasesX` は、2値の型のために slang がすでに 0 に変えた X を見つける。不明な値は評価のたびに別のものにする。関数の呼び出し、ループの各回、`{4{1'bx}}` の各コピーがそれぞれ別になる |
| [Nets](src/nets.cpp) と、[frontend](src/frontend.cpp) の `shareNets`、`driverValue`、`onOf` | `Nets` は、ポートをつなぐ前に、設計が駆動する `inout` ポート、Z になりうるネット、共有するネットを、構文だけから決めます。Z になりうるネットを見落とすと、駆動をやめた駆動元が0として数えられます。`passesZ` は、Z をそのまま渡す式の一覧です。`canBeOff`、`onOf`、`expression` は、同じ式をたどる必要があります。ほかの式が読むのは任意の値です。駆動元は、値と、ビットのまとまりごとの有効になる条件を持ちます。すべてを読み終えてから `shareNets` がまとめるので、ネットの定義は1つになり、子の出力を通る場合も含めて、どこから読んでも同じ値です。ほかの駆動元があるネットにつないだ `output` は、シミュレーションと同じく `inout` ポートとして扱います。ポートの向きではなく、`isInout` で判定してください。`contested` は、駆動元が複数あるビットを示します。駆動元が1つのビットは、Z の間もその駆動元の値のままです。`openValue` を使うのは、ほかのビットだけです。外部がトップのポートに与える値は、`pad!outside` という入力です。レポートでは `pad` になり、`Model::Inout::driven` が真のビットは `z` です。サンプルの間では駆動元がどの順にも切り替わるので、リセット、`disable iff`、レジスタが作るクロックのプロセスは、`sharedNets` のネットを読めません。 |
| [frontend](src/frontend.cpp) の `sampled`、`declaredValue`、`startsAsX` と [Model](src/model.hpp) の `Early` | 最初のエッジより前では、サンプル関数は宣言にある値を読みます。`initial` ブロックの値ではありません。宣言で決まらなければ任意の値とし、レポートに場所を出します。出力ポートのレジスタは、値をポートに持つので、`firstValueOf` で調べます。「どの値とも違う X」とみなせるのは、引数の全ビットがそこで X のときだけです。`Early` はサンプルを数えます。クロックが複数のときと証明のステップでは、`addHelpers` がエッジを数えるレジスタに置き換えます。このレジスタはパルスで消してはいけません。 |
| [followX](src/xvalues.cpp) | X が届く比較を、比べる値に印がある間はどちらにもなる値に置き換えます。印は長く残ってもかまいませんが、シミュレーションで X か、モデルと違う値になり得る間に消えてはいけません。式や代入の種類を増やしたら、ここでも扱うか、`Unsupported` を投げてください。読み取りの最後に、`separateClocks` より前に実行します。新しい代入にも、`separateClocks` がクロックの条件を加えるためです。印のレジスタは、帰納段階の `frames` を除いて、レポートに出ません。証明では、印もほかのレジスタと同じ状態なので、帰納段階は印がどの値でも始まります。印が付いている間は、起こり得る動作が増えるだけで、減ることはありません。探索はこの性質に頼っています。`--induct` では印について何も書けないので、このような設計を拒否します。`asyncReset` はリセットの信号をレベルに分解します。結果が決まらない比較ではこれが誤りになるので、そのようなリセットは、どの検査でも拒否します。`disable iff` は、エッジの後とパルスの間にも評価されます。そこでは、比較の結果をサンプルとは別の値にします。[Encoder](src/encoding.cpp) の `otherMoments` を見てください。 |
| [Model](src/dependencies.cpp) の `Uncertain` と [frontend](src/frontend.cpp) の `comparisons` | `===` を `==` と読めるのは、入力に値がある限り、どちらの側も X にならないときだけです。X の元になるものはすべて `Uncertain` に入れ、条件、添字、リセット、ワイヤーを通る経路をすべてたどります。この確認は、設計全体を読み終えてから行います。 |
| [frontend](src/frontend.cpp) の `split`、`addRegisters`、`write` | クロックで動く論理が代入する信号の一部を、組合せ論理が駆動するとき、信号の全体は定義になります。残りのビットは、まとまりごとに `registerParts` のレジスタになり、ソースでの書き方と同じ名前が付きます。この信号への書込みは、すべて `write` を通す必要があります。`write` が部分を探し、組合せ論理が駆動するビットへの代入を拒否するためです。変数の添字のときは、位置を1つずつ書きます。宣言の初期値は、最初のサンプルでサンプル関数が読むので、`replaced` に移します。 |
| [frontend](src/frontend.cpp) の `outputs`、`claimPart`、`eachPass`、`giveRest` | どのブロックがどのビットを駆動するかを、ブロックを読む前に調べます。ループと定数で決まる分岐は、後で `execute` がたどるのとまったく同じ順にたどります。文の種類や、読み飛ばす規則を増やすときは、両方に加えてください。自分のものと数えていないビットにブロックが代入すると、`unexpected assignment to` のエラーで終わります。そうしないと、ビットが駆動元を失っても気づけないためです。データで決まる添字は、選びうる位置をすべて数えます。ブロックに名前が出ていても、どの周でも代入されないビットは、最初に名前が出たブロックのものとし、任意の値を取ります。 |
| [frontend](src/frontend.cpp) の `numberChecks`、`labelOf`、`sameCheck` | `_assert_2` のような名前を、利用者が `--skip` や `--k-induct` に渡します。そのため、ほかの検査を外しても番号は変えません。番号は、インスタンスと生成ブロックごとに数えます。`initial` ブロックの検査は、レポートに出ないので数えません。ループでは、すべての回を1つのプロパティにまとめます。`assert` は毎回、`cover` はどれか1回で成り立つ必要があります。まとめてよいのは、同じ文から来た検査だけです。名前のないブロックの中では、別々のアサーションが同じラベルを持てるためです。 |
| [frontend](src/frontend.cpp) の `immediate`、`blockClock`、[Model](src/model.hpp) の `Model::settled` | 組合せ論理のブロックにある検査は、入力のクロックをすべて合わせた、毎サンプルのプロパティになります。ラベルは `settled` に入ります。1つ前のサンプルがどれか決まらないので、サンプル関数は使えません。`Hierarchy::findClock` は、イベントのない設計を受け付け、名前が空のクロックを1つ作ります。`Model::hasClock` で見分けます。シミュレーションは、エッジの直後にもこのブロックを動かします。これが影響するのは、シミュレーションを終える呼び出し（`Ending::afterEdge`）だけで、`Encoder::afterEdge` がその時点の値を計算します。 |
| [frontend](src/frontend.cpp) の `knownValue`、`skips`、`leaveUnless` | 定数によって選ばれない分岐は読まないので、その中の何が原因でも設計を拒否しません。ただし、失ってはいけないものが2つあります。中の検査は、ループ変数で決まる場合を除いて、レポートに残します。その分岐だけが代入する信号は、レジスタのままにします（`neverAssigned`）。条件がデータに依存するループは、条件が成り立たないと `Ranges` が示したところで終わります。`Ranges` が見落とせば、設計を拒否します。`Ranges` が誤ると、ループの回数が足りなくなります。 |
| [frontend](src/frontend.cpp) の `startCheck`、`lateChecks`、`forgetOptions` | `initial` ブロックの検査を無視できるのは、成り立つと分かるときだけです。ブロックが後で変える信号や、`$value$plusargs` で変わり得る信号の値は、分からないものとします。信号を定数の表にするのは、宣言か `initial` ブロックのほかに代入がないときだけです。 |
| [Bits](src/bits.cpp) | 組合せ論理の信号の値を、1ビットずつ「どの式の何ビット目か」で持ちます。値のないビットに仮の値を入れてはいけません。駆動元のないビットが読まれたら、`openBits` が、それを表す信号をモデルに加えます。この信号と、信号の各部分には、ソースでの書き方と同じ名前を付けます。レポートと証明に、その名前が出るためです。駆動元が複数ある信号は、部分ごとに別の定義にします。`y[1]` が `y[0]` に依存しても、ループとはみなしません。値を保てるブロックでは、代入する経路の条件をビットごとに持ち、残りの場合を `gaps` が返します。 |
| [Cycles](src/cycles.cpp)、[frontend](src/frontend.cpp) の `splitCycles` | 配線をすべて読んだ後、ラッチ、リセット、プロセスを調べる前に1回だけ動かします。それまでは定義が自分自身に依存することがあるので、印を付けずにたどってはいけません。結果のビットが一部のビットだけに依存すると言えるのは、X があっても同じことが成り立つ場合だけです。それ以外は、全オペランドの全ビットに依存します。新しい種類の式も、`eachNeed` と `slice` の両方に書かない限り、この扱いです。`slice` は新しい式を作りますが、全ビットを必要とする式は元の場所に残します。モデルのほかの表が参照しているためです。`Model::reads` の添字のように、木とは別に使われる式は `eachPart` に加えます。忘れると、探索がループを際限なくたどります。 |
| [Model](src/dependencies.cpp) の `needed` | レジスタ、クロック、プロパティのどれかを左右する式を求める。読み取りの最後にある2つの処理（X が届く `===` と、駆動元のない信号）は、それ以外の式を飛ばす。駆動元のない信号は、さらに `neededBits` が、`Cycles` の規則で1ビットずつ調べる。どのビットも影響しなければ、信号を0に置き換える。規則に漏れがあれば、結果を誤る。そのため、サンプルの間の変化を見るもの（リセットや `disable iff`）では、今も全ビットを数える。X が比較に届く設計でも同じ。`followX` の印がベクトル全体に付くためである。`inout` ポートが読まれるときは、どちらが駆動するかを決める式も `roots` に入る。レポートがそれを示すためである。`Model` に式を指す項目を増やしたら、ここにも加える。忘れると、拒否すべき設計を受け付けてしまう |
| [frontend](src/frontend.cpp) の `coversReads`、`starts`、`idle`、`ignoreClock` | どれも結果に影響しないものを受け付ける処理なので、影響しないことを確かめてから通す。感度リストには、ブロックが読むビットがすべて必要。添字に使う信号と、変数の添字が選び得る要素も含む。例外は、そのブロック自身が代入するビットだけ。また、`@` の付いたブロックは、時刻0に変化する信号を読むか、初期値のないレジスタだけを読む必要がある。`initial` ブロックを飛ばすのは、中の検査がすべて成り立ち、ほかに何もないときだけ。クロックから代入した信号のように値を持たない信号は、モデルに登録しない。読むとエラーになる状態を保つ |
| [frontend](src/frontend.cpp) の `keep`、`ignoreClock` | ビットに代入しない場合の値として、`keep` がサンプルごとに任意の値を入れる。サンプルの間に入った値も含めて、ラッチが保ち得る値をすべて含む。そのため、サンプルの間の変化を見るもの（リセット、`disable iff`、ゲートのイネーブル）から読んではいけない。`always_comb` も同じように読む。その信号は、`breaksPromise` が `Model::incomplete` に入れ、レポートに載せる。クロックから来るものを少しでも読むラッチは、代わりに値のない信号になる。それを見つけるのが `ignoreClock`。`<=` を使うラッチは、ほかの論理より1段遅れて変わり、`LateReads` はそれを知らない。そこで、レジスタが作るクロックがあれば、これも値のない信号にする |
| [frontend](src/frontend.cpp) の `lowerLatch`、`enableGates`、`checkLatches` | クロックで開閉するラッチは組合せ論理として扱う。ラッチを読むものは、すべてラッチが閉じる直前の値を使うため。これが正しいのは、ラッチのクロックと、同じ入力から作ったゲートされたクロックのエッジだけなので、`checkLatches` が最後にすべての読出しを調べる。イネーブルが依存してよいのは、ゲートの元のクロックが有効な間ずっと閉じているラッチだけ。そうでないと、サンプルの間にエッジができる。イネーブルは、更新の条件には入れるが、非同期リセットには入れない。元のクロックの反対のエッジだけで変わるレジスタも、イネーブルにできる。`checkEnables` は、すべてのプロセスを読んだ後で、そのレジスタをビットごとに調べる。まとめたクロックのエッジには `alone` が必要で、ほかの元のクロックがパルスの途中であってはならない。ラッチがパルスを通したかどうかは `Model::openGates` のレジスタが持ち、その初期値は任意。2つのパルスの境目では、`glitch` がエッジの有無を任意にする。このとき、後ろのラッチは、前の値を保つことも新しい値を取ることもある。リセットでイネーブルが1になると、サンプルにないエッジができる。これを `cleared` に記録し、`isHarmless` は、そのエッジの影響を受けないプロパティだけを受け付ける。ラッチを通さないレジスタがイネーブルなら、そのリセットはパルスを終わらせることもある。`checkEnables` は、このエッジも同じように扱う |
| 文を読む `execute`、`either`、`join`（[frontend](src/frontend.cpp)） | `always_comb`、クロック付きのプロセス、関数、タスクを、同じコードで読みます。経路の条件は、`break`、`continue`、`return` の後でも、そこに着く条件と正確に一致させます。レジスタへの代入と、その後の脱出が、この条件に依存するためです。定数の項目がすべての値を挙げた `case` では、`default` の経路が `idle` になります。そこで決まらない値は、ほかの経路の値で補います。X はどの項目にも一致しないので、条件は式に残します。ループや関数を抜けた経路は `exits` で待たせ、その条件は互いに重なりません。変数は、ブロックに入るたびに値のない状態から始めます。タスクの本体は呼び出し元と同じフレームで、関数の本体は新しいフレームで読みます。本体が信号を読んでよいかどうかは `follows` で決まります。信号が変わったときに、シミュレーションがブロックを動かし直すかどうかを表します。`always_comb` から呼ぶタスクは、動かし直しません。 |
| [frontend](src/frontend.cpp) の `Changes` と `leavesOut` | `--skip` は、アサーション全体をモデルから外します。そのため、アサーションが変え得るものをすべて見つける必要があります。アクション、条件、呼び出す関数の中の代入と、`break` などの分岐と、遅延です。新しい種類の文は、一覧に加えるまで「変え得るもの」として扱います。 |
| [frontend](src/frontend.cpp) の `wanted`、`withoutDriver`、`openBits` | `--free` は、信号をモデルの入力に変えます。ほかに駆動元があると、設計の一部が知らないうちに消えてしまいます。そのため `nameOf` は、この信号への代入をすべて断ります。信号に代入する経路を増やしたら、必ずここを通してください。ビット単位では、どの駆動元も受け持たないビットが `floating` に入ります。そのため、最初の式を読む前に、すべてのプロセスと代入を `split` に渡さなければなりません。宣言に初期値があるビットは定数であり、任意の値にはしません。最後に、挙げられた名前がすべて `Model::free` にあることを確かめます。子の出力は子の側のシンボルで扱いますが、名前は親の信号のものになります。 |
| [Place](src/place.hpp) | 式、文、宣言を読み始める所で位置を宣言します。例外が起きたときの最も内側の位置を使うので、読み取りの途中で拒否を捕まえてはいけません。読み終えた後に見つかる問題では、信号の宣言を示します。ほかのツールが確かめるので、理由は決まった書き出しで1行に収めます。`Reader::current` は、読んでいるプロパティのラベルです。メッセージを見た利用者がそのプロパティを外すので、それ以外のときは空でなければなりません。 |
| [Model](src/model.hpp) | 幅と符号を持つ式、初期値、順序付きの条件付き代入、仮定と目標を保持します。slang と Z3 への参照を持ちません。 |
| [シーケンス](src/sequence.cpp)、[プロパティ](src/property.cpp)、`property`（[frontend](src/frontend.cpp)） | 名前付きのシーケンスとプロパティでは、slang が引数を本体に当てはめています。別の宣言の中で使われるものも含めて、クロックをすべて確かめます。`$past` が戻れるのは、どの試行でも必ず過ぎているサンプルまでです。このため、各項に確実なサンプル数を渡します。前件と `cover` は、一致の仕方ごとに1つの試行を持ちます。プロパティは節に分けます。節は、条件と、それが成り立ったときに満たすべき一致の仕方からなり、演算子は節から節を作ります。節は1つの検査の列にまとめます。節が失敗するのは、条件が成り立っていて、どの仕方でも一致できなくなった最初のサンプルです。演算子は、失敗を後のサンプルにずらしてはいけません。空の一致は、始まりの1つ前のサンプルで終わるとみなします。 |
| [オートマトン](src/automaton.cpp)と `matchesNow`（[frontend](src/frontend.cpp)） | 状態は、その条件が成り立ち、直前のサンプルから試行が来ていれば、そのサンプルで成り立ちます。状態はすべての試行で共有します。決して一致してはならない列ならこれで正しく、一致しなければならない列では誤りです。後件には、1つの試行が同時に取りうる状態をまとめて追う `failing` を使います。`disable iff` の条件は1サンプル進むごとに調べます。何サンプルあっても失敗しえないプロパティは、必ず合格してしまうので拒否します。 |
| `initialize`（[frontend](src/frontend.cpp)） | `initial` で与えられるのは定数か C の関数の結果だけで、レジスタのすべてのビットに値が要ります。一部の経路でだけ代入されるレジスタは `uncertainStarts` に入り、宣言で別の初期値を与えることはできません。時刻0の順序に結果が左右されるので、別の `initial` や `always_ff` が代入するレジスタは拒否します。 |
| [frontend](src/frontend.cpp) の `resultOf`、`noteStarts`、`checkCalls`、`defineOnce` | C の関数は、呼び出しごとに、どのサンプルでも任意の値を返すとみなします。右辺に信号のない代入は1回しか実行されないので、その結果はレジスタの初期値になります（`Model::started`）。この値は全ビットが任意で、同じビットを2か所で使っていてはいけません（`isAny`）。`starts` には、変わると関数が呼び直される信号が入ります。その中にクロックがあると、同じエッジの2つのプロセスが違う結果を読むことがあるので拒否します。[LateReads](src/late.cpp) も `starts` を使います。式の中にレジスタがなくても、レジスタの変化の後に結果が変わるためです。`context` の付いた関数は信号を変えられるので、`isImported` が拒否します。 |
| `delay`、`checkDelays`（[frontend](src/frontend.cpp)） | 遅延は無視します。そのため、変化の順序が結果に影響しない場合だけ受け付けます。どの遅延も、入力やクロックが次に変わる前に終わると仮定します。`Path::delays` には、その経路でこれまでに見た最長の遅延を入れます。後からもっと短い遅延の代入があると、順序が逆になるからです。`delayed` は、遅れて変わるすべての信号です。`disable iff` はエッジの直後に評価されるので、これらの信号を読めません。 |
| [Encoder](src/encoding.cpp) | 計算した項は、前のサンプルの計算が途中に挟まっても、1つのサンプルだけのものとして扱います。代入の右辺は更新前の値を読み、最後の有効な代入が優先されます。[シーケンスの読み取り](src/sequence.cpp)で各条件の位置を決め、直前の時点が必ずある場合に `$past` を許します。`disable iff` の条件は検査の両端を含めて調べます。非同期リセットは有効になったサンプルの状態に反映し、立ち上がりの間ごとに、リセット入力と、数サンプルに及ぶ仮定を解除できる入力のパルスを表す自由な1ビットを持ちます。立ち上がりごとに、レジスタは代入された値と落ち着いた後の値を持ちます。`--stable` の入力は、モデルではレジスタです。ただし、リセットはこれを、パルスのない入力として読みます。`stateOf` と `pulsing` で確かめます。リセットは依存する順に反映します。すぐに戻される一瞬の値も、リセットと `disable iff` の両方で数えます。複数の信号がそろって有効になるリセットがあると、入力はサンプルの間ごとに `pulseMoments` 回だけ値の組を変えます。`settleInSteps` は、その1回ごとに、変化の前と後ですべてのリセットを反映します。回数は、結果に影響しうるどの変化の順序にも足りる必要があります。パルスの影響を新しく増やしたら、ここにも加えます。`follow` を指定すると、メモリーのワードは変数になりません。読み出しの値は、同じアドレスへの直前の書き込みか、なければアドレスの関数で表します。サンプル0が初期状態のときだけ正しいので、証明と深い検査の短縮では使いません。大きなメモリーは、`complete` が設計全体を確かめるときも、読み書きを追います。`needed` に入らない式は計算してはいけません。駆動元のない信号には、そこで値がないためです。 |
| [途中の値](src/moment.cpp) | 複数の信号で決まる `disable iff` は、エッジの後、入力が変わった後、パルスの間の、落ち着いた値で数えます。使えるのはアサーションとカバーだけです。一瞬の値は、これらの取り消しを増やすだけだからです。`steady` は、どの順序で変わっても条件が真にならないときだけ真になります。見落としてもレポートに印が付くだけですが、誤って真になってはいけません。`Model::blocks` には、ブロックが代入するすべての配線と、そのブロックをもう一度動かす信号が入ります。ブロックは互いを起動し合うことがあります。その場合 `keepsBlock` は、どれも動かないと仮定して始め、組の全ブロックを繰り返し計算します。途中の値を `kept` に残してはいけません。ほかのプロパティもこの値を使うためです。 |
| `interleave`（[frontend](src/frontend.cpp)） | 同じエッジで動く2つのプロセスは、どちらの順序でも動けます。先のプロセスの代入を2回並べ、2回目には、サンプルごとに自由な値を条件に付けます。これで2つの順序はすべて調べられますが、3つのプロセスでは抜けが出るので拒否します。組が輪になる場合も、順序が互いに独立でなくなるので拒否します。すべてのプロセスを読んだ後、ほかの処理がガードを見る前に実行します。アクセスを追うメモリーの書込みにも、同じ複製が必要です。 |
| [frontend](src/frontend.cpp) の `finish`、`addEnding`、`propertyInfo` と、[witness.cpp](src/witness.cpp) の `Endings` | シミュレーションを終える呼び出しの先も、モデルは動き続けます。そのため、呼び出しが判定やサンプルを変えてはなりません。すべての呼び出しが `Model::endings` に入ります。プロセスの中の呼び出しは、専用の `cover` である `reached` を持ちます。プロセスの中の検査と同じ処理が要るので、`readLate`、`separateClocks`、`checkLatches`、`needed` のどれもがこれを扱う必要があります。アクションの中の呼び出しは、ラベルで示すプロパティに属します。シミュレーターはサンプルの途中で止まるので、最後のサンプルでの呼び出しも数えます。例外は目標が `after` にある場合、つまり、同じプロセスが必ず先に実行する即時の検査である場合だけです。`improve` は、まず、終わらない経路を探します。これは不明な値を避けることより優先します。見つかった経路では、不明な値がどうであっても終わらないことを `Known` で確かめます。見つからなければ、unsat core から、避けられない呼び出しを求めます。`Model::balanced` の経路は、シミュレーションでは起こらないので、印を付けません。 |
| [LateReads](src/late.cpp)、[frontend](src/frontend.cpp) の `checkStates` | `read` は、プロセスを段の順に処理します。後の段は、前の段の代入がすべてそろってから読むためです。レジスタが作るクロックのプロセスは、エッジの前の値とシミュレーションでの値の2つを読みます。どちらを使うかは、`Model::balanced` が実行全体で1つに決めます。シミュレーションで必ず新しい値になるのは、レジスタを直接読むときだけです。配線、ブロック、ポートを通したものは、古い値も新しい値もあり得ます。1つのブロックの出力は、すべて同時に変わります。2段以上前に変わったものは、必ず新しい値です。プロセスの中で式を参照する部分を増やしたら、必ず `LateReads::value` を通します。通さないと、古い値しか読みません。クロックのエッジは、どの順序でもはっきり決まる必要があります。代入するプロセスは1つ、分岐ごとの代入は1回だけで、初期値やリセットがエッジを作らず、遅延の値もそろっていることを確かめます。`recomputed` の信号は、自分自身の別のビットを通る経路の上にあり、そのブロックが何度も動くことがあります。新旧2つの値では足りないので、この読出しは拒否します。組合せ論理のブロックが `<=` で代入する信号（`later`）も、前の段で変わるレジスタに依存するなら同じです。このようなブロックが2つ続くと、次のクロックに間に合いません。 |
| [ResetFunction](src/reset.cpp) | ゲートの遅れは分かりません。それが結果に影響しない関数だけを受け付けます。入力が変わらない間は、レジスタの値1つだけで有効になる必要があります。変化中の入力の両方の値がそろって起こすことは、入力が変わらなくても、ある入力の値で起こせる必要があります。 |
| [frontend](src/frontend.cpp) の `splitInputs` と `splitReleases`、[Model](src/dependencies.cpp) の `source` | パルスのある入力は、モデルでは1ビットです。そのようなビットを持つベクトルは、ビットごとの入力から作る定義になります。プロセスのリセットを読む前に `splitInputs` を呼んでください。その後の処理は、ベクトルが `Model::inputs` にあると考えてはいけません。レポート、不変条件の式、`reset_pulses` では、元のベクトルの名前を使います。 |
| [依存する部分と組分け](src/cone.cpp) | 信号に影響するもの（条件、右辺、添字、リセットの元、`disable iff`）をすべて含めます。信号を共有する仮定も、増えなくなるまで加えます。`Model` に新しい種類の依存を増やしたら、ここにも加えます。組の分け方で変わるのは速さだけです。どこかのレジスタを初期化する入力は、どの範囲でもパルスを持ちます。帰納段階で仮定するアサーションも取り消すからです。数サンプルに及ぶ検査の `disable iff` では、条件を計算するブロックを起動する信号（`startsOf`）も必要です。条件の値がその信号に左右されなくても同じです。 |
| [search](src/search.cpp) | 各時点で、すべての仮定を持つソルバーで仮定を先に調べます。目標は組のソルバーで探します。証拠は `complete` が設計全体に広げます。組の部分を固定し、ほかの仮定の信号は `legality` から取り、残りはすべて0にして、全仮定と目標を含む設計全体を計算します。合わなければエラーで止めます。ここで値を未定のまま残さないこと。メモリーの全ワードを探すことになり、到達を見つけるより時間がかかるためです。大きなメモリーでは、経路が読み書きするワードだけを取ります。目標ごとに最初の証拠を保存します。後で経路が消えても保存済みの証拠は有効です。証拠に不要な[リセットパルス](src/witness.cpp)は取り除きます。[不明な値](src/unknown.cpp)に左右されない経路を優先します。 |
| [induct](src/induction.cpp) | 候補は状態だけを参照します。それぞれの式を新しいコンテキストで解き、初期値は包含の検査だけに課します。ほかの検査は、見えているリセットと矛盾しない状態から始めます。 |
| [kInduct](src/k_induction.cpp) | 基底は初期状態から調べます。最も長いアサーションが D+1 サンプルに及ぶなら、帰納段階は履歴の D 時点から始めます。帰納段階では、選んだアサーションをすべて仮定し、失敗する検査より前の状態の重複を禁じます。初期値は課しませんが、先頭の時点で見えているリセットは状態に反映します。状態として数えるのは、失敗を探すアサーションが依存するレジスタだけです。最初は、その範囲に収まるアサーションだけを仮定します。それで見つかった経路は、残りのアサーションもすべて成り立つと確かめるまで、何も示しません。仮定したものは個数ではなく中身で比べます。信号を読まないアサーションは、どの範囲にも入らないからです。帰納段階だけの反例は終了値4です。すべての合法な経路で成り立つアサーションは、X との比較の結果がどちらでも成り立ちます。そこで `holdsForAll` は、すべての結果について成り立つと仮定します。これが正しいのは、アサーションが見る状態をその結果が変えず、もう一方の結果でも経路が合法な場合だけです。 |
| [addHelpers](src/helper.cpp)、[textOf](src/text.cpp) | 加えたレジスタを持つのは、`KPlan::proof` にある写しだけです。有界検査は元の設計を使うので、失敗を独立に確かめられます。クロックが複数のときや、ゲートされたクロックのプロパティがあるときは、`separateClocks` が探索の前に設計を書き換えるので、独立な確認はシミュレーターでの再生だけです。両方のエッジを使うクロックには、サンプルの直前のレベルを持つレジスタを加え、エッジが交互に来ると仮定します。最初のレベルは決めません。このレジスタは報告に出しませんが、不変条件には出ることがあります。`--period` を付けると、代わりに `addWaits` が、クロックごとに次のエッジまでの時間を持つレジスタを加え、クロックがそれに従うと仮定します。最初の値は決めません。仮定が許すのは、実際の動作で起こり得る値だけです。そうしないと、証明の帰納段階が、起こり得ない順序から始まってしまいます。単位は、クロックどうしのずれが整数にならない場合も表せる細かさにします。書き換えると、どの条件にもエッジが必要になります。そのため、条件や初期値を調べる処理は、すべてその前に済ませます。リセットにはこの条件を付けず、`disable iff` はどのサンプルでも試行を取り消します。書き換えた後の仮定は、どれも1サンプルの1つの条件です。試行を表すレジスタは、非同期リセットを持つ必要があります。帰納段階はパルスのない状態から始まり、同じ状態なら続いている試行も同じでなければならないからです。リセットと `disable iff` が、加えたレジスタを読んではいけません。文字列は、どの文脈でも式と同じ幅、符号、値を持つ必要があります。 |
| [findInvariant](src/invariant.cpp) → [reach](src/pdr.cpp) | 探索の結果は候補として扱います。失敗は `search` が見つけたものだけを、不変条件は `induct` に通ったものだけを報告します。`induct` は常に設計全体を使います。状態はレジスタとメモリーの値だけなので、複数のサンプルに及ぶアサーションは、1つの状態についての問いになります。そこから始まる試行が、失敗する検査まで合法な経路のどれかで失敗するか、という問いです。2回目以降の遷移はこの問いだけに属し、遷移そのものの式には入れません。`followX` の印が付いていることを条件にする節は作れません。アサーションでは表せないからです。探索が知っているのは、どれかの式が読んだレジスタだけです。次の値が多くのレジスタに依存するものは、その値を自由にしておきます。そのため、失敗への経路を認めるのは、`refine` で自由な値が残っていないと分かったときだけです。問い合わせで新しい項を読む前には、必ず `read` を通します。通さないと、`predecessor` がその項を状態から決まる値と取り違えます。ソルバーに渡す式は、必ず `lower` にも通します。`lower` は、レジスタと入力を1ビットごとの真偽値に置き換えます。通さないと、同じ値に関係のない2つの名前が付きます。2種類の時間の制限は1つの[監視スレッド](src/watchdog.hpp)で守ります。 |
| [findRelations](src/relations.cpp) | 探索と同じく、結果は候補として扱います。探索は各遷移の最初のサンプルで関係を仮定するので、関係はまとめて、初期状態で成り立ち、どの合法な遷移でも保たれる必要があります。関係の文字列は、SystemVerilog として読んでも式と同じ意味でなければなりません。作業量は状態のビット数に応じて減らし、時間は残りの4分の1までに抑えます。状態が50,000ビットを超える設計では、関係を探しません。 |
| [legalPaths](src/paths.cpp) | 終わりのない合法な経路があるときだけ、不変条件と `ALL_UNSAT` を採用します。渡す事実は、サンプル1以降のどの合法なサンプルでも成り立つ必要があります。サンプル1までの合法な経路がなければ、最初の問い合わせからは何も分かりません。どのサンプルからも次へ進める入力があることを示すか、同じサンプルに戻る経路を見つけます。次に進めないサンプルは到達できない場合もあるので、それだけでは何も決まりません。どちらも、仮定が依存する範囲だけで調べます。 |
| [Budget](src/budget.cpp)、[Queries](src/queries.hpp)、[Watchdog](src/watchdog.hpp) | 実行全体を終えるかどうかは、`stopped` だけで判定します。シグナル、メモリーの上限、全体の時間が対象です。一度止まると、後の段階は始めません。Z3 への割り込みは問い合わせの間だけ送り、遅れて届いたものは消します。ファイルに書く式は `Queries::text` からだけ取ります。Z3 は、一部の演算子を独自の名前で書くからです。`check` は2つのソルバーのどちらかに問い合わせるので、経路は `Queries::model`、コアは `Queries::core` からだけ取ります。式を Z3 から読み戻したり、打ち切ったソルバーにもう一度問い合わせたりしてはいけません。変数が消去されていることがあるからです。そのための式の控えは [Solver](src/solver.hpp) が持ちます。 |
| [signals](src/signals.cpp) | 出力先ができてからシグナルを受け取ります。レポートを書いた後、同じシグナルで終了します。 |
| [report](src/report.cpp) | 個別判定と全体判定を集計し、JSON と終了値を返します。ファイルは、書き終えてから本来の名前になります。 |

検査の深さは2〜256サンプルです。`report.json` の `schema` は `kirimasim-formal/1`、`backend` は `native` です。`sample` は0始まり、`trace` はその時点までの入力と状態を含みます。指定深さまで探索しても未達の cover は `NOT_REACHED`、途中で打ち切ったものは `INCONCLUSIVE` です。全体判定では `INCONSISTENT` と `FAILED` が未決着より優先されます。終了値の対応表は README にあります。

## 次の作業

### 1. 教材の課題を完了する

共通テストが参照する版の[教材](https://github.com/kurochan001/lsi-verification-handbook/tree/7293e382044ef74973b57f02519b1575e7a05e9e)を、このリポジトリの外に取得し、38課題を実行します。試験は課題と期待結果を教材から読み込み、すべての証拠を再生し、目標ごとの結果をフォークと比べ、証明も実行します。`--prover` には、フォークの同じビルドにある `informal` を指定します。教材のソースはこのリポジトリに取り込みません。

```bash
python3 -B tests/handbook.py build/kirimasim-formal-native ../lsi-verification-handbook \
  --sim "$KIRIMASIM" --fork "$INFORMAL" --prover "$(dirname "$INFORMAL")/informal"
```

1. [P5](docs/development-plan.ja.md#p5ic3pdr-と非有界判定) の一覧に沿って不変条件の探索を広げます。`total == odd + even` には加算の結合則が必要で、16ビットでは約5秒かかり、32ビットでは終わりませんでした。サンプル100での失敗は、見つかっても10秒以内に確認できないことがあります。SystemVerilog からの変換を確かめるには、検査器とコードを共有しないプログラムが必要です。教材の試験ではフォークを使っています。
2. 2つのレジスタがそろって有効になるリセットと、セットとリセットの両方を持つプロセスは、まだ拒否します。判定は [frontend](src/frontend.cpp) の `asyncReset` と `registerResets`、[reset.cpp](src/reset.cpp) にあります。どちらも、この38課題では使われていません。
3. 入力が `bit` や列挙型のアンパックド配列である設計は、検査はできますが再生できません。[再生ツール](tools/replay.py)のテストベンチは、ほかの入力をすべてストリーム連接 `.a({>>{drive}})` で渡すので、型を問いません。しかし kirimasim 0.7.1 は、アンパックド配列へのストリーム連接を受け付けません。また、`@(posedge ck[1])` のように、ベクトルの1ビットで動く並行プロパティも拒否します。プロセスなら動きます。試験では、再生のときだけ、このイベントを1本の配線に置き換えています。また、2つの `always_comb` が互いの出力を読み、どちらも先に既定値を代入すると、互いを起動し続けることがあります。このとき再生は `time did not advance` で止まります。レジスタと同じ信号に組合せ論理のビットがある設計は、`always_ff` を `always` に変えないと、シミュレーターで動きません。`assign` で駆動するビットがあるときは、初期値と、変数の添字による書込みも使えません。2つの `always_comb` が、1つの変数の一部にそれぞれループで代入する設計では、kirimasim 0.7.1 と 0.7.4 が `internal error: SIR verifier` で止まります。`always @*` に変えれば動きます。
4. 動作中にクロックを切り替える回路で使えるエッジは、パルスが始まるほうだけです。クロックをまとめる2つの場所の間にゲートがある形は拒否します。切り替えるクロックの中にレジスタが作るものがあると、後ろのゲートも拒否します。
5. [公開設計の調査](docs/development-plan.ja.md#p3配列リセットsva反例の再生)に、モジュールを拒否する理由をまとめました。拒否するのは2,493個のうち54個です。最も多いのは、クロックの作り方が `ClockTree` のたどれる形でないもの（18個）です。このうち3個は、`--stable` を使えば検査できます。残りの多くは、使っても次の理由で止まります。ほかに、駆動元のない信号があるものが11個（`--free` で検査できる場合があります）、イベントリストに信号が足りないものが4個あります。14個は調査側の問題で、ファイルが足りないか、クロックの選び方が違います。1個には、配列のワードにループで代入する `always_latch` への対応が必要です。

### 2. 互換性と連携を確認する

- [共通仕様 0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec.ja.md) の従来の4引数を維持します。[0.3 案](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec-0.3.ja.md) の詳細欄はオプションで、時間予算0は終了値2です。固定版の結果があれば [`--scalar --baseline`](README.ja.md#共通テストを-native-版だけで実行する) で入力と出力317件をバイト単位で照合します。
- [k 帰納法の試験](tests/k_induction.py)では `guard.sv` の正常版が K=1 で `STEP_SAT`、K=2 で `ALL_UNSAT`、`ESCAPE` 版が K=3 で時点3の `BASE_FAILED` になります。初期状態から再生するのは `BASE_FAILED` だけです。フォークの証明書検査と native の問い合わせ結果を区別し、共通の `PROVEN` は未導入で、`--find-invariant` も使いません。
- kirimasim-unr は `induction.json` を読み、`checks`、`status`、終了値を厳しく照合します。`--induct` の `INCONSISTENT` と、`legal_paths` が決まらない `INCONCLUSIVE` は、ツールの異常として扱います。連携形式を確定する前に、この2つの扱いを kirimasim-unr とすり合わせてください。`clock`、`clocks`、`arrays`、`interfaces`、`large_memories` も新しい項目です。`reset_pulses` の `moment` も同じで、複数の信号がそろって有効になるリセットがあるときだけ出ます。`bit` は、入力がベクトルのときだけ出ます。ゲートされたクロックは、どれにも入りません。`clock` は、クロックの名前が `clk` 以外のときと、立ち下がりエッジのときだけ出ます。`arrays` は、トップの入力にアンパックド配列があるときだけ出ます。クロックが入力の1ビットなら、`clock` や `clocks` の要素に `vector` が付きます。`unknown_reads` の要素には、`memory` の代わりに `literal`、`last_writer`、`before_start`、`comparison`、`held`、`glitch`、`no_glitch`、`read_before_change`、`read_after_change` のどれかを持つものが加わりました。最後の2つと、`trace` に並ぶ `balanced_clocks` は、レジスタが作るクロックのある設計だけで出ます。このクロックも、クロックの項目には入りません。`glitch`、`no_glitch` と、`trace` に並ぶ `high_clocks` は、動作中にクロックを切り替える回路のある設計だけで出ます。クロックが複数のときと、1つのクロックの両方のエッジを使うときは、`clock` の代わりに `clocks` が出ます。両方のエッジなら、同じ `name` の項目が2つあり、`trace` のキーは `posedge clk` と `negedge clk` です。`clocks` があれば、`signals` と `trace` にもクロックが入ります。種類は `clock` です。`trace` に並ぶ `may_be_canceled` は、複数の信号で決まる `disable iff` のときだけ出ます。kirimasim-unr は、まだどれも使いません。
- `unlabelled` は、ラベルのないアサーションがあるときだけレポートに出ます。`signals` の `part_of` は、同じ信号に組合せ論理のビットもあるレジスタだけに付きます。どちらも新しい項目です。
- `imported` は、設計から C の関数を呼べるときだけレポートに出ます。`signals` の `started_by` は、C の関数の結果から始まるレジスタだけに付きます。`unknown_reads` の要素には、`call` を持つものが加わりました。検査器は C のコードを読まないので、ツールは `imported` の一覧を利用者に見せてください。3つとも新しい項目です。
- `signals` の種類に `inout` が加わりました。このとき `trace` の値には、設計が駆動するビットを示す `z` が入ります。`"zz01"` や `"z"` のような形です。これまでは0と1だけでした。`unknown_reads` の要素には、`floating` か `conflict` を持つものが加わりました。どれも新しい項目で、`inout` ポートか Z のある設計だけで出ます。
- `incomplete` は、`always_comb` に代入しない経路があるときだけ出ます。新しい項目です。以前は、このような設計を拒否していました。間違ってラッチになっている信号かもしれないので、ツールはこの一覧を表示する必要があります。
- `trace` と並ぶ `simulation_ends` は、この経路のシミュレーションが `$finish` か `$fatal` で早く終わるときだけ出ます。新しい項目です。以前から受け付けている `else $fatal` の付いたアサーションでも出ます。判定は、この項目がないときと同じ意味です。証拠を再生するツールは、先にこれを確かめる必要があります。
- `combinational` は、組合せ論理のブロックに即時の検査があるときだけレポートに出ます。クロックのない設計では、`clocks` が空のリストになります。このような設計はこれまで拒否していたので、`clocks` を読むツールは、空の場合も扱えるようにしてください。どちらも新しい項目です。
- `checked_assumptions` は、`--check-assumption` または `--check-assumptions-below-top` で目標にした仮定の一覧です。[例題](examples/contracts.sv)と[試験](tests/assumptions.py)を参照してください。再生ツールはこの一覧で元のソースの `assume` を識別します。
- `skipped` は、`--skip` または `--goals` で目標を外したときだけレポートに出ます。外した目標は判定に含まれないので、判定を読むツールは `skipped` も示す必要があります。`free` は、`--free` を付けたときだけ出ます。このとき `signals` の種類に `free` が加わります。つなぎ忘れの信号が混ざっていると、判定は実際の設計に当てはまりません。そのため、`free` も示すようにしてください。`stable` は、`--stable` を付けたときだけ出ます。判定は、これらの信号が途中で変わる場合を含まないので、これも示すようにしてください。入力なら、`signals` での種類は `input` のままです。設計の内側の信号には、新しい種類 `fixed` が付きます。この場合の判定は、設計が実際には与えない値も対象にします。`periods` は、`--period` を付けたときだけ出ます。判定に含まれるのは、クロックの比がこのとおりの動作だけなので、これも示すようにしてください。証明のファイルの `waits` と `open_gates` も新しい項目です。
- 共通仕様 0.3 案には、理由の `memory_limit` と `interrupted`、項目の `memory_limit_mb` がまだありません。新しいオプションを使ったときか、シグナルを受けたときだけ現れます。
- `CMakeLists.txt` を変えると [CI](.github/workflows/native.yml) のキャッシュキーが変わります。その場合は `restore-keys` により、同じサニタイザー設定の以前のキャッシュを復元します。変更後はログの `Cache restored from key` とヒット件数を確認します。PR の実行で保存したキャッシュは `main` では使えません。

[2026年12月14日の方針](docs/notes/claude-code-handoff-2026-12-14.ja.md)に従い、コミット末尾は `Assisted-by: <ツール>:<モデル>` とし、`Co-Authored-By` は付けません。上流や別リポジトリのソース、非公開の回帰データをこの実装に取り込みません。
