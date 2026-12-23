# Supported syntax

[日本語](supported-syntax.ja.md) · [README](../README.md) · [Reference](reference.md) · [FAQ](faq.md)

[Modules and types](#modules-and-types) · [Expressions](#expressions) · [Combinational logic](#combinational-logic) · [Clocked logic](#clocked-logic) · [Asynchronous reset](#asynchronous-reset) · [Memories](#memories) · [Hierarchy](#hierarchy) · [Assertions](#assertions) · [Limits of each check](#limits-of-each-check) · [Rewriting what is rejected](#rewriting-what-is-rejected)

When the checker finds something that it does not support, it stops with exit code 2 before solving and creates no output directory. It never ignores such a construct and goes on.

Each "yes" and "no" below was confirmed with a small design on 2026-12-23. If you are in a hurry, look for your message in the [table of rewrites](#rewriting-what-is-rejected).

## Modules and types

| Construct | Accepted | Conditions and notes |
|---|---|---|
| Top module | Yes | Exactly one, with ANSI ports and a one-bit input `clk` |
| Several files | Yes | The checker takes one file. Combine others with `` `include `` ([Q32](faq.md#q32-how-do-i-check-a-design-that-is-split-over-several-files)) |
| `logic`, `bit`, `int` and other integral types | Yes | 1 to 4096 bits, all two-valued |
| `logic [7:0] q`, `logic [0:7] q`, `logic [9:2] q` | Yes | Ascending or descending. The lower bound need not be 0 |
| `logic [1:0][3:0] q`, `struct`, `union`, `real` | No | Split it into one-dimensional vectors |
| Declaration initializer `logic q = 0;` | Yes | A constant expression. Without one, the register starts with any value |
| `initial` | No | Use a declaration initializer |
| `enum` | Yes | Declared inside the module. `trace` holds the bits of the base type |
| `typedef` of anything else | Depends | Yes outside a module, no inside |
| `parameter`, `localparam` | Yes | Integral. Children can be overridden. No type parameters |
| Types of a package or `$unit`, and constants used in a range | Yes | `p::word_t`, `logic [p::N-1:0]` |
| Constants and enum values of a package or `$unit` in an expression | No | Copy them to a `localparam` in the module |
| `import p::*;` | Depends | Yes outside a module, no inside it or in its header |
| Signals of a package or `$unit` | No | |
| `inout`, array ports, interfaces | No | |

## Expressions

Widths and signs follow the types and conversions that slang determines.

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `+`, `-`, `==`, `!=`, `<`, `<=`, `>`, `>=` | Yes | Signed and unsigned comparisons |
| `!`, `&&`, `\|\|`, `~`, `&`, `\|`, `^`, reductions | Yes | |
| `{a, b}`, `{4{a}}`, `c ? a : b` | Yes | |
| `4'(a)`, `int'(a)`, `$signed`, `$unsigned` | Yes | |
| `*`, `/`, `%`, `**`, `<<`, `>>` | Depends | Only between constants |
| `$clog2` | Depends | Only with a constant argument |
| `q[3]`, `q[6:4]`, `q[2 +: 4]`, `q[5 -: 4]` | Yes | The base of a range must be constant |
| `q[i]` | Depends | Yes if every value of the type of `i` lies in the declared range |
| `===`, `==?`, `inside`, `->`, `{<<{a}}` | No | |
| X and Z, as in `1'bx` or `'z` | No | Except in a right operand of `&&` or `\|\|` that a constant left operand makes irrelevant |
| `function`, `task`, `$countones`, `$onehot` | No | |
| Reading `clk` as a value | No | |

## Combinational logic

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `assign y = …;`, `wire y = …;` | Yes | No delay or strength |
| `always_comb`, `always @*` | Yes | Blocking assignments. Every path must give each bit a value |
| `if`, `case`, `for` | Yes | A `case` takes the first matching item |
| `y[0] = a;`, `y[3:1] = b;`, `assign y[0] = a;` | Yes | Each bit has one driver. Different processes may drive different bits, but not clocked and combinational logic in one vector |
| `y[i] = a;` with a variable `i` | Yes | In `always_comb` only. Every value of `i` must be an index of `y`. No other process may drive `y`, also if `i` is a loop variable |
| `{c, s} = …;` as a target | No | Assign each signal on its own |
| A path that leaves a value open (a latch), `always_latch` | No | Assign a default first |
| Reading an output of a block before assigning it there | No | |
| Combinational loops | No | `y[1]` may depend on `y[0]` if separate `assign` statements drive them, or within one block. A path that leaves a block and returns to another bit of the same vector counts as a loop |
| Variables declared in a block, `y += a;` | No | |

The checker uses the values after all signals have settled. A simulator can fail to settle where two blocks read each other's outputs and first assign a default. Each run then wakes the other block, although the values stay the same in the end.

## Clocked logic

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `always_ff @(posedge clk)`, `always @(posedge clk)` | Yes | One clock, named `clk` |
| `negedge clk`, several clocks, clock gating | No | |
| `q <= d;`, `q[3:1] <= …;`, `q[i] <= …;` | Yes | Nonblocking only. The right-hand side reads the old values and the last enabled assignment wins |
| A driver for every bit | Required | One bit without a driver is rejected. Separate processes must drive different bits |
| `if`, `case`, `begin … end` | Yes | |
| `unique if`, `priority if` | Yes | Treated as a plain `if`. Violations of the qualifier are not checked |
| `casez`, `casex`, `unique case`, `priority case` | No | |
| `for` | Yes | Unrolled if the start, condition and step are constant, up to 65,536 iterations in total |
| Loop variables | Yes | Declared in the loop or in the module. They cannot be read outside and are not in `trace` |
| `while`, variables declared in a block, `#1`, `$display` | No | |

## Asynchronous reset

Each process can have one, in the form `always_ff @(posedge clk or negedge rst_n)`.

| Item | Condition |
|---|---|
| Body | A single `if` whose first branch tests the active level |
| Reset values | Constants only. No assertion inside this branch |
| Sources | One-bit inputs and register bits, possibly through ports and continuous assignments, but not through `always_comb` |
| Combination | Any one source makes it active. `rst_n && !clear` is fine for an active-low reset, `a && b` is not for an active-high one |
| Reset from a register | That register may have a reset too, but not one that depends on itself |
| One bit of an input vector, both set and reset | Not supported |

The search includes pulses between clock edges. [Q28](faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset) has a waveform.

## Memories

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `logic [7:0] mem [0:3];`, `mem [4]` | Yes | Inside a module, one dimension, up to 256 words |
| `mem[a] <= d;`, reading `mem[a]` | Yes | Addresses of any width. Reads see the old contents |
| An address outside the range | Yes | A write does nothing and a read gives an unknown value ([Q24](faq.md#q24-what-does-an-address-outside-a-memory-read)) |
| A constant index outside the range | No | |
| An initial value for a memory | No | Each word starts with any value |
| `mem <= '{default: 0};` | No | Assign word by word in a `for` loop |
| Memories with two or more dimensions | No | |

Each word appears in `trace` under a name such as `mem[0]`.

## Hierarchy

| Construct | Accepted | Conditions and notes |
|---|---|---|
| Child instances, `.clk`, `.*` | Yes | Connect the `clk` of a child directly to the `clk` of the top |
| An expression at an input, `.d({a, b})` | Yes | |
| Output ports | Depends | Connect a whole signal of the same width, sign and range. It is recorded once, under the name in the parent |
| `.q(bus[1:0])`, `.q({h, l})`, `.q()`, omitted | No | |
| `for` and `if` in `generate` | Yes | |
| Instance arrays `u[1:0]`, `bind` | No | |
| Hierarchical references in expressions, `u.q` | No | Put the assertion inside the child module |

Property names are relative to the top, such as `left.ap_sample` or `lane[1].unit.u.copy`.

## Assertions

| Construct | Accepted | Conditions and notes |
|---|---|---|
| Labelled `assert`, `assume` and `cover property` | Yes | At module level, with an explicit `@(posedge clk)` |
| `a \|-> b`, `a \|=> b` | Yes | In `assert` and `assume` only |
| `##2`, `a[*3]` | Yes | Fixed counts. Up to 256 conditions on each side and 256 samples in total |
| `##[1:3]`, `[*1:3]`, `[->1]`, `throughout`, `until`, `s_eventually`, `not` | No | |
| `$past(q)`, `$rose`, `$fell`, `$stable`, `$changed` | Depends | One argument, not nested, where a previous sample always exists |
| `disable iff`, `default disable iff` | Yes | The condition can read inputs and registers. See [Q27](faq.md#q27-when-does-disable-iff-cancel-a-check) for the rules |
| `else $error("…");` | Yes | One string only. It is not executed |
| Immediate `assert`, `assume`, `cover` | Yes | Only at `@(posedge clk)`. Checks the old values on the branch taken. The label includes the names of enclosing blocks |
| Immediate assertions in `always_comb`, `assert #0`, `assert final` | No | |
| Assertions without a label, `property` and `sequence` declarations, `default clocking` | No | |
| `restrict`, pass actions | No | |

`$rose` and `$fell` compare the least significant bit, `$stable` and `$changed` the whole value. An immediate check with `$past` must be inside a condition such as `if (past_valid)` that the initial values make false at sample 0.

`assert` and `assume` check each condition at the sample where it is due. A `cover` is hit at the sample where the whole sequence has matched.

These rules apply to the condition of a `disable iff`.

| Where | Rule |
|---|---|
| Properties that end at the same sample | Any expression that reads inputs and registers |
| `assert` and `cover` over several samples | An OR of terms that each read one input or one register. No `always_comb` signals. The register must take its next value in a single assignment |
| `assume` | Only if it ends within one sample |
| `default disable iff` | Applies to concurrent properties without their own condition, not to immediate assertions |
| `--antecedents` | Counts only antecedents whose check is not canceled |

## Limits of each check

`--k-induct` and `--find-invariant` accept the same assertions.

| | Bounded check | `--k-induct`, `--find-invariant` | `--induct` |
|---|---|---|---|
| Targets | Every `assert` and `cover` | The `assert`s you name | One `assert` or `cover` you name |
| Vectors and memories | Yes | Yes | No, only one-bit signals and words |
| `disable iff`, asynchronous reset | Yes | Yes | No |
| Assumptions that reach a later sample | Yes | No | No |
| Length from the start of the antecedent to the consequent | Up to 256 samples | The consequent is due entirely at the same sample or entirely at the next one | The same sample or the next one |

## Rewriting what is rejected

The message ends with the place in the source as file, line and column.

```text
invalid or unsupported: unsupported binary operation (fifo.sv:24:17)
```

- A problem with a whole signal, such as a missing driver or a combinational cycle, names its declaration. With two drivers it names the second one.
- Text from a macro counts as the place that uses the macro. In a module with several instances the place is in the module and does not say which instance is meant.
- `no assertions or cover goals` names the module. A wrong label, depth or `--invariant` has no place in the source.
- For `slang rejected source`, read the diagnostics from slang printed just before it.

The checker accepts every form in the right column.

| Rejected | Message | Write instead |
|---|---|---|
| `assign y[0] = a;` and `y[1] <= b;` | `combinational logic must drive every bit or none of y` | `r <= b;` and `assign y = {r, a};` |
| `assign {c, s} = 5'(a) + 5'(b);` | `expected a signal` | `assign t = 5'(a) + 5'(b);`, `assign c = t[4];`, `assign s = t[3:0];` |
| `.q({h, l})`, `.q(bus[1:0])` | `child output requires a matching whole signal` | Connect a signal of the same width and split it with `assign` |
| `.full()` | `unconnected port: full` | Declare `logic unused;` and connect it |
| `import p::*;` inside a module | `unsupported module member` | Move it before the module |
| `p::RUN` in an expression | `expected an enum in the top module` | `localparam logic [1:0] RUN = p::RUN;` |
| `p::N` in an expression | `expected a signal in the top module …` | `localparam int N = p::N;` |
| `typedef logic [3:0] w_t;` inside a module | `only enum type declarations` | Move it before the module |
| `initial q = 0;` | `clocked RTL or labelled SVA required` | `logic q = 0;` |
| `a << 1` | `unsupported binary operand widths` | `{a[2:0], 1'b0}` |
| `a << b` | `unsupported binary operation` | Select a concatenation for each value with `case (b)` |
| `a inside {1, 2}` | `unsupported RTL expression` | `a == 1 \|\| a == 2` |
| `en -> ok` | `unsupported binary operation` | `!en \|\| ok` |
| `casez (a) 4'b1???: …` | `expected a plain case statement` | `if (a[3]) …` |
| `$countones(q)` | `sampled functions require a previous sample` | `3'(q[0]) + 3'(q[1]) + …` |
| `$onehot(q)` | `sampled functions require a previous sample` | `q != 0 && (q & (q - 4'd1)) == 0` |
| `mem <= '{default: 0};` | `expected a scalar or one packed dimension` | `for (int i = 0; i < 4; i++) mem[i] <= 0;` |
| `logic [3:0] t;` inside a block | `unsupported sequential statement` | `wire [3:0] t = …;` outside the block |
| `q++;`, `q += 1;` in `always_ff` | `expected nonblocking assignment without delay` | `q <= q + 1;` |
| `$past(q, 2)` | `unsupported call` | Add `q_d <= q;` and use `$past(q_d)` |
| `q == $past(q)` | `sampled functions require a previous sample` | `1'b1 \|=> q == $past(q)` |
| `req \|-> ##[1:3] ack` | `expected a fixed delay …` | Add a register that counts the wait and check its limit |
| `property p; … endproperty` | `unsupported module member: p` | Write the expression directly in `assert property (…)` |
| `assert property (…);` | `clocked RTL or labelled SVA required` | `ap_name: assert property (…);` |
| `disable iff (rst && en)` | `disable iff across samples requires …` | Use `rst` alone or an OR such as `rst \|\| flush` |

If the place alone does not explain the message, remove assertions and instances step by step until the smallest design still gives it.
