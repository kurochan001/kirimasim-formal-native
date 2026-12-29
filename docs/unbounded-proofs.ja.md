# 検査の選び方と、深さに限りのない証明

[English](unbounded-proofs.md) · [README](../README.ja.md) · [フォーマル検証入門](getting-started.ja.md) · [リファレンス](reference.ja.md) · [FAQ](faq.ja.md)

[どの検査を使うか](#どの検査を使うか) · [1. 有界検査で見えないもの](#1-有界検査で見えないもの) · [2. すべてのサンプルについて調べる](#2-すべてのサンプルについて調べる) · [3. k 帰納法で示す](#3-k-帰納法で示す) · [4. 支えになるアサーションを加える](#4-支えになるアサーションを加える) · [5. 結果を別のソルバーで確かめる](#5-結果を別のソルバーで確かめる) · [うまくいかないとき](#うまくいかないとき)

**深さ 16 で違反がなければ、深さ 17 でも違反はないでしょうか。**

この手引きでは、この問いを小さい回路で確かめ、続けて「どのサンプルでも成り立つ」ことを示します。[フォーマル検証入門](getting-started.ja.md)を読み終えた人に向けた内容です。

## どの検査を使うか

まず有界検査を使います。速く、見つかった反例はいつも本物だからです。違反がなくなってから、残りの検査ですべてのサンプルを調べます。

![4 つの検査が確かめる範囲。有界検査はサンプル 0 から DEPTH − 1 まで。k 帰納法は、最初の K 回を基底で、残りを帰納段階で補う。不変条件の探索と --induct は、すべてのサンプルを一度に示す。](diagrams/what-each-check-covers.ja.svg)

| 知りたいこと | 使う検査 | 用意するもの | 成功したときに言えること |
|---|---|---|---|
| 反例はあるか、この動作は起こるか | 有界検査 | 深さ | 指定した深さまで違反がなく、`cover` はすべて起こる |
| 前件は成り立つことがあるか | 有界検査に `--antecedents` | 深さ | 指定した深さまでに前件が成り立つ |
| いつまでも成り立つか | `--find-invariant` | 時間の上限 | 仮定のもとで、どのサンプルでも成り立つ |
| 同上。理由を自分で組み立てたい | `--k-induct` | K と、支えになるアサーション | 同上。ラベルを付けたアサーションがすべて成り立つ |
| 手元の不変条件は正しいか | `--induct` | 候補の式（1 ビットの信号だけ） | 候補がいつも成り立ち、目標は起こらない |

判定ごとに次にすることを、図にまとめました。

![4 段階の進め方。assert と cover を書き、有界検査を実行する。成功したら --find-invariant ですべてのサンプルを調べ、決着しなければ支えになるアサーションを加えて --k-induct を使う。FAILED なら反例を読み、INCONCLUSIVE なら深さ、仮定、上限を見直す。](diagrams/workflow.ja.svg)

`--k-induct`、`--find-invariant`、`--induct` は試験機能です。共通仕様の判定 `PROVEN` は使いません。

## 1. 有界検査で見えないもの

いつも一緒に進むはずの、4 ビットのカウンターが 2 つあります。わざと誤りを入れ、`b` を 9 で止めました。

```bash
exe=build/kirimasim-formal-native
work=$(mktemp -d)
cat > "$work/late.sv" <<'SV'
module twins(input logic clk, en);
  logic [3:0] a = 0, b = 0;
  always_ff @(posedge clk) if (en) begin
    a <= a + 1;
    b <= b == 9 ? b : b + 1;
  end
  ap_same: assert property (@(posedge clk) a[3] == b[3]);
endmodule
SV
for depth in 5 16 17; do
  rc=0
  "$exe" twins "$depth" "$work/late.sv" "$work/d$depth" || rc=$?
  echo "depth=$depth exit=$rc"
done
```

| 深さ | 調べたサンプル | 判定 |
|---:|---|---|
| 5 | 0〜4 | `BOUNDED_SAFE` |
| 16 | 0〜15 | `BOUNDED_SAFE` |
| 17 | 0〜16 | `FAILED`（サンプル 16） |

`a` が 15 から 0 に戻るのは、早くてもサンプル 16 です。`b` は 9 のままなので、そこで初めて最上位ビットが食い違います。`BOUNDED_SAFE` は正しい答えでしたが、その先については何も言っていませんでした。

## 2. すべてのサンプルについて調べる

`--find-invariant` に深さは要りません。同じファイルを調べると、サンプル 16 の反例が見つかります。

```bash
rc=0
"$exe" --find-invariant ap_same --total-timeout-s 60 twins "$work/late.sv" "$work/late-inv" || rc=$?
echo "exit=$rc"
```

次に、誤りを直した回路を調べます。

```bash
sed 's/b <= b == 9 ? b : b + 1;/b <= b + 1;/' "$work/late.sv" > "$work/twins.sv"
"$exe" --find-invariant ap_same --total-timeout-s 60 twins "$work/twins.sv" "$work/inv"
python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["invariant"])' "$work/inv/invariant.json"
```

```text
INVARIANT_FOUND
['a == b']
```

`a == b` が**不変条件**です。`ap_same` が調べるのは最上位ビットだけですが、検査器は、それがいつも等しい理由を見つけました。不変条件は、次の 3 つの検査に通って初めて理由になります。

![不変条件と 3 つの検査。初期状態はすべて不変条件を満たし、1 遷移で外に出ることはなく、違反は不変条件を満たさない状態でしか起こらない。](diagrams/invariant.ja.svg)

| 検査 | 問い | この例 |
|---|---|---|
| `initiation` | 初期状態で成り立つか | `a` も `b` も 0 |
| `closure` | 成り立つ状態から 1 回進んでも成り立つか | 2 つとも 1 増えるか、2 つとも変わらない |
| `exclusion` | 成り立つ状態で、違反は起こらないか | `a` と `b` が同じなら、最上位ビットも同じ |

3 つとも、調べるのは 1 遷移か、アサーションが及ぶサンプルの分だけです。それでも、初期状態から何回進んでも条件は崩れないので、すべてのサンプルについての証明になります。

## 3. k 帰納法で示す

`--k-induct` は、不変条件を探す代わりに「K 回続けて成り立てば、次も成り立つ」ことを調べます。

```bash
for k in 1 2 7 8; do
  rc=0
  "$exe" --k-induct ap_same twins "$k" "$work/twins.sv" "$work/k$k" || rc=$?
  echo "k=$k exit=$rc"
done
```

| K | 判定 | 終了値 |
|---:|---|---:|
| 1、2、7 | `STEP_SAT` | 4 |
| 8 | `ALL_UNSAT` | 0 |

`STEP_SAT` は違反ではありません。帰納段階は、実際には到達しない状態からも始まるからです。K を増やすと、失敗の前に続けて成り立たなければならない回数が増え、そのような経路がなくなります。この経路で同じ状態を 2 回通ることはありません。状態として数えるのは、アサーションが依存するレジスタだけです。関係のないカウンターがあっても、証明の妨げにはなりません。図は、同じ回路を 2 ビットにした場合です。

![k 帰納法の 2 つの検査。基底は初期状態からの K 回を調べる。帰納段階は、K = 1 なら a = 01、b = 00 から失敗に進めるので SAT。K = 2 なら、その 1 つ前の状態ですでに失敗しているので UNSAT。](diagrams/k-induction.ja.svg)

必要な K は、カウンターの幅とともに大きくなります。2 ビットなら 2、4 ビットなら 8 です。幅が広い設計では、K を増やすより、次の方法が有効です。

## 4. 支えになるアサーションを加える

`STEP_SAT` の `frames` を見ると、帰納段階がどこから始まったかが分かります。

```bash
python3 -c 'import json, sys
for frame in json.load(open(sys.argv[1]))["checks"]["step"]["frames"]: print(frame)' "$work/k1/k-induction.json"
```

出力の最初の行では、`a` と `b` の値が違います。値はソルバーが選んだ一例なので、版によって変わることがあります。設計はこの状態に到達しないはずです。その事実を、アサーションとして書き足します。

```bash
sed 's/^  ap_same/  ap_equal: assert property (@(posedge clk) a == b);\
&/' "$work/twins.sv" > "$work/both.sv"
"$exe" --k-induct ap_same --k-induct ap_equal twins 1 "$work/both.sv" "$work/both"
```

今度は K = 1 で `ALL_UNSAT` です。2 つのアサーションは互いに支え合います。

> **`assume` で書いてはいけません。** `assume` は確かめずに信じるという指示です。`a == b` が誤っていても、証明は通ってしまいます。`assert` なら、支えの側も検査されます。

## 覚えておくことが要る仮定とアサーション

証明は 1 遷移ずつ調べます。一方、「要求は応答があるまで下げない」という仮定は 2 つのサンプルにまたがり、`until` はいくつものサンプルにまたがります。そこで検査器は、試行が覚えておくべきことごとにレジスタを加え、証明では設計のレジスタと同じように扱います。

```bash
cat > "$work/hold.sv" <<'SV'
module hold(input logic clk, rst, req, input logic [7:0] data);
  logic [1:0] n = 0;
  logic [7:0] first = 0;
  wire ack = req && n == 3;
  always_ff @(posedge clk or posedge rst)
    if (rst) begin n <= 0; first <= 0; end
    else if (req && !ack) begin n <= n + 1; if (n == 0) first <= data; end
    else n <= 0;
  default clocking @(posedge clk); endclocking
  default disable iff (rst);
  stay: assume property (req && !ack |=> req && $stable(data));
  kept: assert property (ack |-> data == first);
  waits: assert property (req && !ack |-> req until_with ack);
endmodule
SV
"$exe" --find-invariant kept --find-invariant waits hold "$work/hold.sv" "$work/hold"
python3 -c 'import json, sys
report = json.load(open(sys.argv[1]))
for h in report["helpers"]: print(h["name"], h["width"], "<=", h["next"], "| reset", h.get("reset"))
print(*report["invariant"], sep="\n")' "$work/hold/invariant.json"
```

結果は `INVARIANT_FOUND` です。加えたレジスタは、レポートの `helpers` に並びます。`stay_past1` は 1 つ前のサンプルの `data` の値、`stay_past2` はそこで要求が待っていたことを表します。不変条件は `!stay_past2 || first == stay_past1` のように、これらを設計のレジスタと結び付けます。節の細かい形は、版によって変わることがあります。

- どのレジスタも 0 から始まり、クロックのエッジごとに `next` の値になります。クロックが複数あるか、ゲートされているか、レジスタが作るものか、[両方のエッジ](faq.ja.md#q38-1-つのクロックの両方のエッジを使う設計はどう扱われますか)を使うなら、`clock` のエッジごとです。`reset` があれば、非同期リセットと同じように、その条件ですぐに 0 に戻ります。設計に書き写せば、不変条件をそのまま検査できます。
- 上限のあるアサーションには、レジスタを加えません。証明では、そのすべてのサンプルをまとめて調べます。クロックが複数のとき、1 つのクロックの両方のエッジを使うとき、ゲートされたクロック、レジスタが作るクロック、選んで切り替えるクロックのエッジで調べるときは加えます。プロパティのエッジとエッジの間に、ほかのサンプルが入ることがあるためです。
- [`--period`](faq.ja.md#q44-クロックの周期はどう指定しますか) を付けると、次のエッジまでの時間を持つレジスタも、クロックごとに加えます。レポートの `waits` に並びます。周期が大きいほどビット数が増え、時間がかかることがあります。
- サンプルごとのレジスタには費用がかかります。仮定の `##[1:200]` は 200 個を加えますが、`##[1:$]` や `until` なら数個です。
- 最初の有界検査と、報告する違反は、レジスタを加えない設計で調べます。クロックが複数のとき、1 つのクロックの両方のエッジを使うとき、クロックがゲートされているときは、レジスタを加えた設計を使います。その場合は、シミュレーターでの[再生](../README.ja.md#反例と到達例を波形で確認する)で違反を独立に確かめられます。

## X との比較

`===`、`!==`、`$isunknown` は、X を 0 や 1 と区別します。そこで検査器は、初期値のないレジスタについて、[まだ X かもしれないかどうか](faq.ja.md#q35-1bx-はどう扱われますか)を追います。その可能性がある間は、比較の結果をどちらの値とも考えます。

```bash
cat > "$work/full.sv" <<'SV'
module full(input logic clk, rst);
  logic [2:0] n;
  always_ff @(posedge clk or posedge rst)
    if (rst) n <= 0;
    else if (n !== 7) n <= n + 1;
  logic started = 0;
  always_ff @(posedge clk) started <= 1;
  first: assume property (@(posedge clk) started || rst);
  stays: assert property (@(posedge clk) disable iff (rst) started && n == 7 |=> n == 7);
  known: assert property (@(posedge clk) started |-> !$isunknown(n));
endmodule
SV
"$exe" --k-induct stays full 1 "$work/full.sv" "$work/alone" || true
"$exe" --k-induct stays --k-induct known full 1 "$work/full.sv" "$work/pair"
"$exe" --find-invariant stays full "$work/full.sv" "$work/full"
```

最初のコマンドは `STEP_SAT` になります。`first` によって最初にリセットがかかるのに、帰納段階は、`n` がまだ X かもしれない状態からも始まるからです。`frames` では `"$isunknown(n)": 1` と出ます。設計はこの状態に到達しません。それを書いたのがアサーション `known` で、一緒に調べると K = 1 で `ALL_UNSAT` になります。

`--find-invariant` は、このような事実を自分で見つけます。この例では `!$isunknown(n) || !started` を報告します。ほかの節と同じく、そのままアサーションとして読めます。

- 支えのアサーションは、たいてい `!$isunknown(q)` です。最初のリセットの後から成り立つ設計が多いので、`started` のようなレジスタを条件に付けてください。
- リセットも、決まった値の代入もないレジスタは、X のまま残ることがあります。その場合、`known` は基底の有界検査で失敗します。
- `--induct` は、どのレジスタが X になり得るかを追わないので、このような比較を今も拒否します。

## 5. 結果を別のソルバーで確かめる

`--find-invariant` は、3 つの検査の問い合わせを SMT-LIB 2 のファイルに書き出します。[Yices](https://yices.csl.sri.com/) などの別のソルバーで `unsat` になれば、Z3 の誤りではないと確かめられます。

```bash
for query in "$work"/inv/*.smt2; do echo "$(basename "$query") $(yices-smt2 "$query")"; done
```

```text
closure.smt2 unsat
continuation.smt2 unsat
exclusion-0.smt2 unsat
initiation.smt2 unsat
```

`continuation.smt2` は、証明が空でないことの根拠です。仮定が矛盾していると合法な経路がなくなり、どんなアサーションも「成り立つ」ことになります。検査器はこの場合を `INCONSISTENT` と報告します。

この確認で分かるのはソルバーの正しさまでです。SystemVerilog から式への変換は確かめられません。[実装の構成](architecture.ja.md#判定が正しいことをどう確かめているか)に、変換をどう試験しているかをまとめました。

### 元の設計でも検査する

[再検査ツール](../tools/recheck_invariant.py) は、信頼できるローカルの設計と `invariant.json` を使います。`--prover` には kirimasim-formal の `informal` 実行ファイルを指定します。元の結果は書き換えません。

```bash
build/kirimasim-formal-native --find-invariant ap_flip toggle examples/toggle.sv out-toggle
python3 -B tools/recheck_invariant.py out-toggle/invariant.json examples/toggle.sv \
  --smt yices-smt2 --prover ../kirimasim-formal/target/release/informal
```

初期条件、保存、各目標の違反の除外、経路の継続の問い合わせを報告から列挙し、全部が Yices で `unsat` になることを確認します。次に、元の設計の写しで IC3 が各目標を証明することを確認します。不変条件が空でなければ、写しにアサーションとして追加し、それも証明させます。欠落、名前の不一致、未決着、時間切れは成功になりません。

対象は `@(posedge clk)` を使う単一モジュールで、単純なラベル、仮定なし、補助レジスタなし、継続の問い合わせありの場合です。マクロ、文字列、エスケープした識別子などは扱いません。各ツールは渡された入力を検査します。保存した数式がこのソースから生成されたことの保証や、すべての変換規則の検証は範囲外です。共通仕様の判定は変更しません。

## うまくいかないとき

| 結果 | よくある原因 | 試すこと |
|---|---|---|
| `--find-invariant` が `INCONCLUSIVE`、理由が `total_timeout` | 広いレジスタや大きいメモリーに、別の事実が必要 | パラメーターで幅と深さを小さくする。単純な事実をアサーションにし、オプションを繰り返して一緒に調べる |
| `INCONCLUSIVE`、`legal_paths` の理由が `bound_exhausted` | 仮定が、終わりのない経路を許すか決まらない | [Q30](faq.ja.md#q30-不変条件があるのに-inconclusive-になるのはなぜですか) |
| `STEP_SAT` が続く | 到達しない状態から始まっている | `frames` の最初の状態を除くアサーションを加える |
| `STEP_SAT`、`frames` の最初の状態に `"$isunknown(q)": 1` がある | `q` がまだ X かもしれない状態から始まっている | `!$isunknown(q)` を[アサーションとして加える](#x-との比較)。または `q` に初期値を付ける |
| `INCONSISTENT` | 仮定が、どこかのサンプルで設計と矛盾する | `first_illegal` のサンプルで、どの仮定が破れるかを調べる |
| `invalid or unsupported: induction requires same-cycle assumptions` | `--induct` で、仮定に `\|=>` や `##N` がある | `--find-invariant` か `--k-induct` を使う。または、前のサンプルの値を自分でレジスタに保存する |
| `invalid or unsupported: a proof cannot follow the inputs of this disable iff between samples` | 複数サンプルにわたる仮定か、上限のないアサーションに、特殊な `disable iff` がある | `rst` や `!ready` のように、入力を定数と比べる形にする |

読み方の詳しい例は、[Q26](faq.ja.md#q26-step_sat-の経路を再生しても失敗しないのはなぜですか)、[Q29](faq.ja.md#q29---find-invariant-が報告する不変条件はどう読みますか) にあります。すべての項目の意味は[リファレンス](reference.ja.md)を参照してください。
