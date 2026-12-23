# 対応構文の一覧

[English](supported-syntax.md) · [README](../README.ja.md) · [リファレンス](reference.ja.md) · [FAQ](faq.ja.md)

[モジュールと型](#モジュールと型) · [式](#式) · [組合せ論理](#組合せ論理) · [クロック付きの論理](#クロック付きの論理) · [非同期リセット](#非同期リセット) · [メモリー](#メモリー) · [階層](#階層) · [アサーション](#アサーション) · [検査ごとの制限](#検査ごとの制限) · [拒否されたときの書き換え方](#拒否されたときの書き換え方)

検査器は、対応していない書き方を見つけると、解く前に終了値 2 で止まります。出力先は作りません。対応していない構文を無視して検査を続けることはありません。

表の「可」と「不可」は、2026年12月23日に小さい回路で 1 つずつ確かめました。急いでいる場合は、[書き換え方の表](#拒否されたときの書き換え方)で表示されたメッセージを探してください。

## モジュールと型

| 書き方 | 扱い | 条件と補足 |
|---|---|---|
| トップモジュール | 可 | 1 個だけ。ANSI 形式のポートと、1 ビットの入力 `clk` が必要 |
| 複数のファイル | 可 | 渡せるのは 1 ファイル。`` `include `` でまとめる（[Q32](faq.ja.md#q32-複数のファイルに分かれた設計はどう検査しますか)） |
| `logic`、`bit`、`int` などの整数型 | 可 | 1〜4096 ビット。どれも 2 値で扱う |
| `logic [7:0] q`、`logic [0:7] q`、`logic [9:2] q` | 可 | 昇順でも降順でもよく、下限は 0 でなくてもよい |
| `logic [1:0][3:0] q`、`struct`、`union`、`real` | 不可 | 1 次元のベクターに分ける |
| 宣言の初期値 `logic q = 0;` | 可 | 定数式に限る。初期値がなければ、任意の値から始まる |
| `initial` | 不可 | 宣言の初期値を使う |
| `enum` | 可 | モジュールの中で宣言する。`trace` には基底型のビットが入る |
| `enum` 以外の `typedef` | 条件付き | モジュールの外なら可、中では不可 |
| `parameter`、`localparam` | 可 | 整数に限る。子では上書きできる。型のパラメーターは不可 |
| package や `$unit` の型と、範囲に使う定数 | 可 | `p::word_t`、`logic [p::N-1:0]` |
| package や `$unit` の定数と列挙値を式で使う | 不可 | モジュールの中の `localparam` で受ける |
| `import p::*;` | 条件付き | モジュールの外なら可、中と見出しでは不可 |
| package や `$unit` の信号 | 不可 | |
| `inout`、配列のポート、interface | 不可 | |

## 式

幅と符号は、slang が確定した型と変換に従います。

| 書き方 | 扱い | 条件と補足 |
|---|---|---|
| `+`、`-`、`==`、`!=`、`<`、`<=`、`>`、`>=` | 可 | 比較は符号付きと符号なしの両方 |
| `!`、`&&`、`\|\|`、`~`、`&`、`\|`、`^`、リダクション | 可 | |
| `{a, b}`、`{4{a}}`、`c ? a : b` | 可 | |
| `4'(a)`、`int'(a)`、`$signed`、`$unsigned` | 可 | |
| `*`、`/`、`%`、`**`、`<<`、`>>` | 条件付き | 定数どうしに限る |
| `$clog2` | 条件付き | 引数は定数に限る |
| `q[3]`、`q[6:4]`、`q[2 +: 4]`、`q[5 -: 4]` | 可 | 範囲の開始位置は定数に限る |
| `q[i]` | 条件付き | `i` の型のすべての値が、宣言した範囲に収まる場合に可 |
| `===`、`==?`、`inside`、`->`、`{<<{a}}` | 不可 | |
| `1'bx`、`'z` などの X と Z | 不可 | 例外は、定数の左辺で結果が決まる `&&` と `\|\|` の右辺 |
| `function`、`task`、`$countones`、`$onehot` | 不可 | |
| `clk` を値として読む | 不可 | |

## 組合せ論理

| 書き方 | 扱い | 条件と補足 |
|---|---|---|
| `assign y = …;`、`wire y = …;` | 可 | 遅延と強度は不可 |
| `always_comb`、`always @*` | 可 | ブロッキング代入を使う。どの経路でも、すべてのビットの値を決める |
| `if`、`case`、`for` | 可 | `case` は最初に一致した項目を選ぶ |
| `y[0] = a;`、`y[3:1] = b;`、`assign y[0] = a;` | 可 | 1 つのビットを駆動できるのは 1 か所だけ。別々のビットなら、別々の `assign` やブロックで駆動できる。1 つのベクトルに、レジスタのビットと組合せ論理のビットは混ぜられない |
| 変数 `i` を使う `y[i] = a;` | 可 | `always_comb` の中に限る。`i` のどの値も `y` の範囲に入ること。`i` がループ変数の場合も含めて、ほかの場所で `y` を駆動しないこと |
| 代入先の連接 `{c, s} = …;` | 不可 | 信号ごとに代入する |
| 値が決まらない経路（ラッチ）、`always_latch` | 不可 | 先に既定値を代入する |
| 代入より前に、同じブロックの出力を読む | 不可 | |
| 組合せループ | 不可 | `y[1]` が `y[0]` に依存する形は、別々の `assign` で駆動する場合と、1 つのブロックの中だけで完結する場合に使える。ブロックの外を通って同じベクトルの別のビットに戻る経路は、ループとみなす |
| ブロック内の変数宣言、`y += a;` | 不可 | |

検査器は、すべての信号が落ち着いた後の値を使います。2 つのブロックが互いの出力を読み、どちらも先に既定値を代入する回路では、シミュレーターの値が落ち着かないことがあります。最終的な値が同じでも、途中の変化が相手のブロックを起こし続けるためです。

## クロック付きの論理

| 書き方 | 扱い | 条件と補足 |
|---|---|---|
| `always_ff @(posedge clk)`、`always @(posedge clk)` | 可 | クロックは `clk` の 1 つだけ |
| `negedge clk`、複数のクロック、クロックゲート | 不可 | |
| `q <= d;`、`q[3:1] <= …;`、`q[i] <= …;` | 可 | ノンブロッキング代入だけ。右辺は更新前の値を読み、最後の有効な代入が優先される |
| すべてのビットに駆動元があること | 必須 | 1 ビットでも残ると拒否する。別々のプロセスで駆動するビットは重ねられない |
| `if`、`case`、`begin … end` | 可 | |
| `unique if`、`priority if` | 可 | 通常の `if` として扱う。修飾子の違反は検査しない |
| `casez`、`casex`、`unique case`、`priority case` | 不可 | |
| `for` | 可 | 開始値、条件、更新が定数で決まれば展開する。合計 65,536 回まで |
| ループ変数 | 可 | ループの中でもモジュールでも宣言できる。ループの外では読めず、`trace` にも出ない |
| `while`、ブロック内の変数宣言、`#1`、`$display` | 不可 | |

## 非同期リセット

`always_ff @(posedge clk or negedge rst_n)` の形で、プロセスごとに 1 つ使えます。

| 条件 | 内容 |
|---|---|
| 本体 | 1 つの `if`。最初の分岐で、有効な値を調べる |
| リセットの値 | 定数だけ。その分岐にアサーションは置けない |
| リセットの元 | 1 ビットの入力と、レジスタのビット。ポートと継続的代入は間に入れられる。`always_comb` の信号は不可 |
| 組合せ | どれか 1 つで有効になること。負論理なら `rst_n && !clear` は可、正論理の `a && b` は不可 |
| レジスタから作るリセット | そのレジスタにもリセットを付けられる。自分に依存するリセットは不可 |
| 入力ベクターの 1 ビット、セットとリセットの両方 | 不可 |

エッジの間だけのパルスも探索します。[Q28](faq.ja.md#q28-非同期リセットはどう扱われますか) に波形があります。

## メモリー

| 書き方 | 扱い | 条件と補足 |
|---|---|---|
| `logic [7:0] mem [0:3];`、`mem [4]` | 可 | モジュールの内部、1 次元、256 ワードまで |
| `mem[a] <= d;`、`mem[a]` の読み出し | 可 | アドレスの幅は自由。読み出しは更新前の値 |
| 範囲外のアドレス | 可 | 書き込みは無視し、読み出しは不明な値になる（[Q24](faq.ja.md#q24-メモリーの範囲外のアドレスはどう扱われますか)） |
| 定数の添字が範囲外 | 不可 | |
| メモリーの初期値 | 不可 | 各ワードは任意の値から始まる |
| `mem <= '{default: 0};` | 不可 | `for` で 1 ワードずつ代入する |
| 2 次元以上のメモリー | 不可 | |

各ワードは `mem[0]` のような名前で `trace` に現れます。

## 階層

| 書き方 | 扱い | 条件と補足 |
|---|---|---|
| 子のインスタンス、`.clk`、`.*` | 可 | 子の `clk` はトップの `clk` に直接つなぐ |
| 入力ポートへの式 `.d({a, b})` | 可 | |
| 出力ポート | 条件付き | 幅、符号、範囲が同じ信号全体につなぐ。親での名前で 1 回だけ記録する |
| `.q(bus[1:0])`、`.q({h, l})`、`.q()`、省略 | 不可 | |
| `generate` の `for` と `if` | 可 | |
| インスタンス配列 `u[1:0]`、`bind` | 不可 | |
| 式の中の階層参照 `u.q` | 不可 | アサーションを子モジュールの中に置く |

プロパティの名前は `left.ap_sample`、`lane[1].unit.u.copy` のように、トップからの相対名になります。

## アサーション

| 書き方 | 扱い | 条件と補足 |
|---|---|---|
| 名前付きの `assert`、`assume`、`cover property` | 可 | モジュール直下に置き、`@(posedge clk)` を明示する |
| `a \|-> b`、`a \|=> b` | 可 | `assert` と `assume` だけ |
| `##2`、`a[*3]` | 可 | 固定の回数だけ。前件と後件は各 256 条件まで、全体で 256 サンプルまで |
| `##[1:3]`、`[*1:3]`、`[->1]`、`throughout`、`until`、`s_eventually`、`not` | 不可 | |
| `$past(q)`、`$rose`、`$fell`、`$stable`、`$changed` | 条件付き | 引数は 1 つで、入れ子は不可。前のサンプルが必ずある位置で使う |
| `disable iff`、`default disable iff` | 可 | 条件は入力とレジスタを読める。細かい規則は [Q27](faq.ja.md#q27-disable-iff-はいつ検査を取り消しますか) |
| `else $error("…");` | 可 | 文字列 1 つだけ。実行はしない |
| 即時の `assert`、`assume`、`cover` | 可 | `@(posedge clk)` の中だけ。選ばれた分岐で、更新前の値を調べる。名前付きブロックの名前はラベルに含まれる |
| `always_comb` の即時アサーション、`assert #0`、`assert final` | 不可 | |
| 名前のないアサーション、`property`、`sequence` の宣言、`default clocking` | 不可 | |
| `restrict`、成功時の処理 | 不可 | |

`$rose` と `$fell` は最下位ビットを、`$stable` と `$changed` は値全体を比べます。即時の検査で `$past` を使うときは、`if (past_valid)` のように、初期値からサンプル 0 で偽と分かる条件の中に置きます。

`assert` と `assume` は、それぞれの条件を必要なサンプルで調べます。`cover` は、列全体が一致したサンプルで到達とします。

`disable iff` の条件には、次の規則があります。

| 対象 | 規則 |
|---|---|
| 同じサンプルで終わるプロパティ | 入力とレジスタを読む式なら自由に書ける |
| 複数サンプルにわたる `assert` と `cover` | 入力かレジスタを 1 つだけ読む項の論理和。`always_comb` の信号は不可。レジスタは 1 回の代入で次の値になること |
| `assume` | 1 サンプルで終わるものだけに付けられる |
| `default disable iff` | 条件を明示していない並行プロパティに適用する。即時アサーションには影響しない |
| `--antecedents` | 取り消されなかった検査の前件だけを数える |

## 検査ごとの制限

`--k-induct` と `--find-invariant` は同じアサーションを受け付けます。

| | 有界検査 | `--k-induct`、`--find-invariant` | `--induct` |
|---|---|---|---|
| 対象 | `assert` と `cover` のすべて | 指定した `assert` | 指定した `assert` か `cover` 1 つ |
| ベクターとメモリー | 可 | 可 | 不可（信号もワードも 1 ビットだけ） |
| `disable iff`、非同期リセット | 可 | 可 | 不可 |
| 後のサンプルに及ぶ仮定 | 可 | 不可 | 不可 |
| 前件の始まりから後件までの長さ | 256 サンプルまで | 後件の条件がすべて同じサンプルか、すべて次のサンプル | 同じサンプルか、次のサンプル |

## 拒否されたときの書き換え方

メッセージの末尾には、ソースの位置がファイル名、行、列の順に付きます。

```text
invalid or unsupported: unsupported binary operation (fifo.sv:24:17)
```

- 駆動元がない、組合せループがあるなど、信号全体の問題では、その信号の宣言を示します。二重の駆動では、2 つ目の駆動元を示します。
- マクロから来た部分は、マクロを使った位置で示します。複数のインスタンスがあるモジュールでは、モジュール内の位置を示します。どのインスタンスかは示しません。
- `no assertions or cover goals` では、モジュール名の位置を示します。ラベル、深さ、`--invariant` の誤りには、ソースの位置がありません。
- `slang rejected source` では、直前に表示される slang の診断を読みます。

右の列の書き方は、すべて検査器が受け付けることを確かめてあります。

| 拒否される書き方 | 表示 | 書き換え方 |
|---|---|---|
| `assign y[0] = a;` と `y[1] <= b;` | `combinational logic must drive every bit or none of y` | `r <= b;` と `assign y = {r, a};` |
| `assign {c, s} = 5'(a) + 5'(b);` | `expected a signal` | `assign t = 5'(a) + 5'(b);`、`assign c = t[4];`、`assign s = t[3:0];` |
| `.q({h, l})`、`.q(bus[1:0])` | `child output requires a matching whole signal` | 同じ幅の信号で受け、`assign` で分ける |
| `.full()` | `unconnected port: full` | `logic unused;` を宣言してつなぐ |
| `import p::*;`（モジュールの中） | `unsupported module member` | モジュールの前に移す |
| 式の中の `p::RUN` | `expected an enum in the top module` | `localparam logic [1:0] RUN = p::RUN;` |
| 式の中の `p::N` | `expected a signal in the top module …` | `localparam int N = p::N;` |
| `typedef logic [3:0] w_t;`（モジュールの中） | `only enum type declarations` | モジュールの前に移す |
| `initial q = 0;` | `clocked RTL or labelled SVA required` | `logic q = 0;` |
| `a << 1` | `unsupported binary operand widths` | `{a[2:0], 1'b0}` |
| `a << b` | `unsupported binary operation` | `case (b)` で値ごとに連接を選ぶ |
| `a inside {1, 2}` | `unsupported RTL expression` | `a == 1 \|\| a == 2` |
| `en -> ok` | `unsupported binary operation` | `!en \|\| ok` |
| `casez (a) 4'b1???: …` | `expected a plain case statement` | `if (a[3]) …` |
| `$countones(q)` | `sampled functions require a previous sample` | `3'(q[0]) + 3'(q[1]) + …` |
| `$onehot(q)` | `sampled functions require a previous sample` | `q != 0 && (q & (q - 4'd1)) == 0` |
| `mem <= '{default: 0};` | `expected a scalar or one packed dimension` | `for (int i = 0; i < 4; i++) mem[i] <= 0;` |
| ブロック内の `logic [3:0] t;` | `unsupported sequential statement` | ブロックの外で `wire [3:0] t = …;` |
| `q++;`、`q += 1;`（`always_ff`） | `expected nonblocking assignment without delay` | `q <= q + 1;` |
| `$past(q, 2)` | `unsupported call` | `q_d <= q;` を加え、`$past(q_d)` を使う |
| `q == $past(q)` | `sampled functions require a previous sample` | `1'b1 \|=> q == $past(q)` |
| `req \|-> ##[1:3] ack` | `expected a fixed delay …` | 待った時間を数えるレジスタを加え、上限を調べる |
| `property p; … endproperty` | `unsupported module member: p` | 式を `assert property (…)` に直接書く |
| `assert property (…);` | `clocked RTL or labelled SVA required` | `ap_name: assert property (…);` |
| `disable iff (rst && en)` | `disable iff across samples requires …` | `rst` だけにするか、`rst \|\| flush` のような論理和にする |

位置を見ても原因が分からないときは、アサーションやインスタンスを減らしながら、同じメッセージが出る最小の形を探します。
