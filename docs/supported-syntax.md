# Supported syntax

[日本語](supported-syntax.ja.md) · [README](../README.md) · [Reference](reference.md) · [FAQ](faq.md)

[Modules and types](#modules-and-types) · [Expressions](#expressions) · [Combinational logic](#combinational-logic) · [Clocked logic](#clocked-logic) · [Functions and tasks](#functions-and-tasks) · [Asynchronous reset](#asynchronous-reset) · [Memories](#memories) · [Hierarchy](#hierarchy) · [Assertions](#assertions) · [Limits of each check](#limits-of-each-check) · [Rewriting what is rejected](#rewriting-what-is-rejected)

When the checker finds something that it does not support, it stops with exit code 2 before solving and creates no output directory. It never ignores such a construct and goes on. If only one assertion or cover is in the way, you can leave it out yourself with [`--skip`](reference.md#options).

Each "yes" and "no" below was confirmed with a small design, most recently on 2026-12-24. If you are in a hurry, look for your message in the [table of rewrites](#rewriting-what-is-rejected).

## Modules and types

| Construct | Accepted | Conditions and notes |
|---|---|---|
| Top module | Yes | The module that you name on the command line, with a [clock](#clocked-logic) of one bit. The file may contain other modules. What the top does not use is ignored |
| `module m(clk, d, q); input clk; …` | Yes | The older style works as well. A port must have the name of its signal, so `.a(x)` and `{a, b}` in a header are rejected |
| Several files | Yes | The checker takes one file. Combine others with `` `include `` ([Q32](faq.md#q32-how-do-i-check-a-design-that-is-split-over-several-files)) |
| `logic`, `bit`, `int` and other integral types | Yes | 1 to 65,536 bits, all two-valued |
| `logic [7:0] q`, `logic [0:7] q`, `logic [9:2] q` | Yes | Ascending or descending. The lower bound need not be 0 |
| `logic [3:0][7:0] q` | Yes | Any number of packed dimensions, up to 65,536 bits in total |
| `struct packed`, `union packed` | Yes | Also nested, in arrays, as ports and as arguments. `trace` holds the bits of the whole value as one vector |
| `struct` and `union` without `packed`, `union tagged`, `real`, `string` | No | Add `packed` to a structure |
| Declaration initializer `logic q = 0;` | Yes | A constant expression, also at a port, such as `output logic q = 0`. Without one, the register starts with any value |
| `logic unused = a & b;` | Depends | A first value that is no constant. Only if nothing reads the signal |
| `input logic en = 1` | Yes | The value of a child's input that is not connected. As an input of the top it can have any value |
| `initial q = 0;`, `initial begin … end` | Yes | Constant values for registers of `always @(posedge clk)`. Every bit of a register must get a value, on every path of the block or on none. With `always_ff` the standard allows only a declaration initializer |
| `enum` | Yes | `trace` holds the bits of the base type |
| `typedef` | Yes | In a module, before it or in a package. The type itself must be one of this table |
| `parameter`, `localparam`, `parameter type T = …` | Yes | Children can be overridden. Expressions can use integral parameters only. Others, such as a `string`, may exist and be passed to a child |
| Types, constants and enum values of a package or `$unit` | Yes | `p::word_t`, `p::N`, `p::RUN` |
| `import p::*;`, `import p::RUN;` | Yes | Before a module, in its header or inside it |
| Signals of a package or `$unit` | No | |
| Two declarations of one name in the same scope | No | `slang rejected source`. Also a label with the name of a signal, and two modules with one name |
| `inout wire [7:0] io` | Yes | [Something outside](faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz) can drive the bits that the design does not drive. Also at children and in a `modport`. Not as an unpacked array, as a clock of the top or in an interface at a port of the top |
| `assign bus = en ? d : 'z;` | Yes | Several drivers can share a `wire` or `tri` if at most one of them can never be Z. If two have different values or all are Z, the net has any value |
| `tri0`, `tri1`, `triand`, `trior`, `trireg`, `wand`, `wor`, `supply0`, `supply1`, strengths, `pullup`, `bufif0`, `alias` | No | |
| Unpacked arrays as ports, `input logic [7:0] a [4]` | Yes | As an input of the top, up to 256 elements. Each one appears in `trace` under a name such as `a[2]` |

## Expressions

Widths and signs follow the types and conversions that slang determines.

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `+`, `-`, `==`, `!=`, `<`, `<=`, `>`, `>=` | Yes | Signed and unsigned comparisons |
| `!`, `&&`, `\|\|`, `~`, `&`, `\|`, `^`, reductions | Yes | |
| `{a, b}`, `{4{a}}`, `c ? a : b` | Yes | `{N{a}}` with `N = 0` has no bits. Only a concatenation with other bits, such as `{{N{a}}, b}`, may contain it |
| `4'(a)`, `int'(a)`, `$signed`, `$unsigned` | Yes | |
| `*` | Yes | Wide products can take the solver a long time |
| `/`, `%` | Depends | The divisor must be a constant other than 0 |
| `<<`, `>>`, `<<<`, `>>>` | Yes | By a constant or a signal. The amount is unsigned, and `>>>` copies the sign only of a signed value |
| `**` | Depends | Between constants, with a constant exponent from 0 to 64, or with a power of two as a constant base, such as `2 ** n` |
| `a -> b`, `a <-> b` | Yes | Implication and equivalence of two conditions within an expression |
| `a ==? 4'b1?0?`, `a !=? b` | Yes | `?`, Z and X in a constant on the right match either value |
| `a inside {1, [4:7], [12:$], 4'b1??0}` | Yes | Values, ranges and constants with `?`. No arrays in the set |
| `$countones`, `$onehot`, `$onehot0` | Yes | |
| `$bits`, `$size`, `$left`, `$right`, `$low`, `$high` | Yes | |
| `$clog2` | Depends | Only with a constant argument |
| `q[3]`, `q[6:4]`, `q[2 +: 4]`, `q[5 -: 4]` | Yes | A constant index must lie in the declared range |
| `q[i]`, `q[i * 4 +: 4]`, `mem[a][i -: 2]` | Yes | Any index and a constant width. A bit outside the declared range reads as an unknown value ([Q24](faq.md#q24-what-does-an-address-outside-a-memory-read)). Rejected if no value of the type of the index lies in the range |
| `s.valid`, `q[i].data[3:0]`, `q[i][j +: 2]` | Yes | Members and indices in any order. An index outside its own dimension reads an unknown value and never reaches the next element |
| `'{a, b}`, `'{valid: 1, data: a}`, `'{4{a}}`, `'{default: 0}` | Yes | For packed types and unpacked arrays. A `default` must fit the type of every member that it covers |
| `y = {<<{a}};`, `y = {<<8{a, b}};`, `y = {>>{a, b}};` | Yes | Only as a whole right-hand side. A wider `y` gets zeros on the right |
| `===`, `!==`, `$isunknown(a)` | Depends | Everywhere, also `a === 1'bx`. While a value can still be X, as in a register before its first assignment, the result can be either one. [Proofs](unbounded-proofs.md#comparisons-with-x) may need `!$isunknown(q)` as a supporting assertion. With `--induct` and in an asynchronous reset only where nothing in the values can be X while all inputs have values, or if no register, clock or property depends on the result. See [Q35](faq.md#q35-what-does-the-checker-do-with-1bx) |
| `$countbits` | No | |
| `1'bx`, `'x`, `4'b1xx0`, `{4{1'bx}}` | Depends | Each X bit has any value at each sample ([Q35](faq.md#q35-what-does-the-checker-do-with-1bx)). In everything that the design evaluates while it runs, such as assignments, conditions, port connections and function bodies. Not in properties, ranges, generate conditions, headers of loops and values of an asynchronous reset |
| `localparam logic [1:0] P = 'x;`, `enum logic [1:0] {A, NONE = 'x}`, `parameter OP = 7'b1??0011` | Depends | Such a constant can be read where a literal with X can stand, and used as a pattern, for example in an item of `casez`. X and Z have the same meaning there as in a literal. The value can consist of literals, other constants, concatenations and assignment patterns, but not of other operators. A two-state type such as `bit` cannot hold an X |
| `1'bz`, `'z` | Depends | In `assign`, in a declaration such as `wire w = en ? d : 'z;` and at a port, where the value goes to a net as it is. It can stand in an arm of `? :`, in a concatenation and in a constant without a selection, but not in a condition or an operand such as `~`. Not in `always` blocks and functions. Everywhere in patterns, as above, as an operand of `===` and `!==`, in modules and generate branches of which the design has no instance, and in a right operand of `&&` or `\|\|` that a constant left operand makes irrelevant |
| `f(a)` with a `function` | Yes | See [functions and tasks](#functions-and-tasks) |
| Reading the clock as a value | No | An assignment such as `assign unused = ^{clk, en};` is allowed if nothing reads `unused`, also as the only one in an `always_comb` block |

## Combinational logic

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `assign w = a;`, `.q(w)` without a declaration of `w` | Yes | `w` is a wire with one bit, as the standard says. After `` `default_nettype none `` slang rejects it |
| `assign y = …;`, `wire y = …;` | Yes | Also [with a delay](faq.md#q39-how-does-the-checker-treat-delays-such-as-q--1-d), such as `assign #1 y = a;`. No strength |
| `always_comb`, `always @*` | Yes | Blocking assignments, or `<=` if the block does not read the signal itself. Each signal needs one kind. With a [clock from a register](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) `<=` can be too late and is then rejected. A bit that some path does not assign [keeps its value](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path), and for an `always_comb` the report lists such signals. A block with `@` that reads only registers with a first value needs `always_comb`, because nothing starts it at time 0 |
| `always @(a or b[3:0])`, `always @(a, b)` | Yes | The list must have every bit that the block reads, also in indices. Otherwise simulation would keep an old value. Entries are signals or parts of them with constant indices. The block cannot read a memory |
| `if`, `case`, `for`, `foreach`, `repeat (4)` | Yes | A `case` takes the first matching item. [Loops](#clocked-logic) are unrolled |
| `casez`, `casex`, `case (a) inside` | Yes | `?` and Z in an item match either value. X does so only with `casex` and `inside`. Items of `case` and `casez` cannot have an X |
| `unique`, `unique0`, `priority` | Yes | Treated as if the word were absent. Violations are not checked, and a path without a value is still a latch |
| `y += a;`, `y <<= 1;`, `y++;` | Yes | As a statement of its own. `y` must have a value before it |
| `logic t;`, `automatic logic t = a;` in a block | Yes | Every path must assign `t` before it is read. `t` does not appear in `trace` |
| `y[0] = a;`, `y[3:1] = b;`, `assign y[0] = a;` | Yes | Each bit has one driver, but several assignments may give it the same constant. Different processes may drive different bits, also clocked and combinational logic in one vector, structure or array. The report then lists only the registers, such as `y[3:1]`. Bits may stay without a driver if no register, clock or property depends on them, also if a vector carries them along with others. Signals and bits without a driver can have [any value](faq.md#q41-how-do-i-check-something-for-any-entry-or-any-value) if you name them with `--free` |
| `y[i] = a;`, `y[i +: 4] = b;` with a variable `i` | Yes | In `always_comb` only. Bits outside the range are dropped. In a loop with constant bounds, each pass assigns only what it selects. So one block can assign `r[i].x` in a loop and another one `r[i].y`. With any other index the block drives all elements: `y[i]` counts as all of `y`, and `r[i].x` as the member `x` of every element |
| `logic [7:0] w [4];`, also `w [2][3]` | Yes | An array that only combinational logic drives. It may have several dimensions and is not in `trace`. Assign it as a whole, in slices or by element |
| `{c, s} = …;`, `assign {c, q[1:0]} = …;` | Yes | The right-hand side is read first. No bit may appear twice. In `always_comb` an index can also be a variable, as in `{c, q[i]}`, if no part of the concatenation changes `i` |
| A path of `always_comb` that does not assign `y` | Yes | `y` keeps its value there, and the report lists it under [`incomplete`](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path). Assign a default first if this is a mistake. A `case` needs no `default` if constant items cover every value of a selector of up to 10 bits, and a `default` there need not assign anything |
| `always_latch if (en) q = d;`, `always @* if (en) q = d;`, `always_comb if (en) q = d;` | Yes | A latch that data opens, also for single bits or after an event list. While it is closed it [can have any value](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path). Not in an asynchronous reset, a `disable iff` or the enable of a gated clock |
| `always_latch if (en) q <= d;` | Depends | The same, if no clock comes from a register |
| `always_latch if (!clk) q = d;` | Depends | A latch that is open until the edge of a clock, also as `always @*` or `always @(clk or d)`, with `clk == 1'b0` or with `<=`. Only [what runs at the edges of this clock](faq.md#q37-how-does-the-checker-treat-a-gated-clock) can read `q`. Any other latch that depends on a clock is ignored if nothing reads it, and otherwise rejected |
| Reading an output of a block before assigning it there | No | |
| `assign y = {y[2:0] & b, a};` | Yes | A signal can depend on itself through [different bits](faq.md#q47-when-does-the-checker-report-a-combinational-cycle), also through several blocks, instances and members of structures |
| Combinational loops | No | No bit may depend on itself. Each bit of a sum, a comparison or a selection with a variable index depends on all bits of the operands |
| Long paths and deep nesting | Yes | A path may go through tens of thousands of signals. `if`, `else if` and parentheses can have up to 20,000 levels |

The checker uses the values after all signals have settled. A simulator can fail to settle where two blocks read each other's outputs and first assign a default. Each run then wakes the other block, although the values stay the same in the end.

## Clocked logic

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `always_ff @(posedge clk)`, `always @(posedge clk)` | Yes | Each process has one clock |
| Two processes that assign the same register or memory | Yes | [In either order](faq.md#q40-how-does-the-checker-treat-two-processes-that-assign-the-same-register-or-memory). Both with `always`, without an asynchronous reset and without a delay. Not three |
| `@(negedge clk)`, a clock with another name, such as `clk_i` | Yes | A clock is an input of the top. The checker finds the clocks there, so no option is needed |
| `@(posedge clk)` and `@(negedge clk)` in one design | Yes | [Every edge is a sample](faq.md#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock), so a cycle has two |
| `@(posedge clk or negedge clk)`, `@(edge clk)`, in processes and properties | Yes | Also with an asynchronous reset. Such a process runs at every sample, and `if (clk)` tells it which edge it is. It cannot assign a clock. A [gated clock](faq.md#q37-how-does-the-checker-treat-a-gated-clock) has these edges only while its gate is open |
| `assign gclk = clk;`, a child that only passes the clock on | Yes | Such a wire is the same clock |
| Several clocks, such as `wclk` and `rclk` | Yes | The checker assumes [no relation between them](faq.md#q36-how-does-the-checker-treat-several-clocks), unless [`--period`](faq.md#q44-how-do-i-give-the-checker-the-periods-of-the-clocks) gives their periods |
| `always_latch if (!clk) held = en;` with `assign gclk = clk & held;` | Yes | A [gated clock](faq.md#q37-how-does-the-checker-treat-a-gated-clock), also as a cell in a module of its own, with several enables or behind another gate. `@(negedge gclk)` works too and is the end of a pulse. For gates that pass the falling edge on, `clk \| held` with a latch that is open while `clk` is 1 |
| `@(posedge ck[1])`, `.clk(bank_clk[i])` | Yes | A clock can be one bit of a vector, a structure or an array, also one that goes through ports as a whole. Each index must be constant. An input must be packed. Nothing can read the other bits of a signal with a clock |
| `wire n = ~clk;` with `@(posedge n)` | Yes | The same as `@(negedge clk)` |
| `always_ff @(posedge clk) half <= !half;` with `@(posedge half)` | Yes | A [clock from a register](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes), also one bit of a counter, behind a gate or as the clock of the next such register. Only one process may assign it, once in each branch. What changes together with this clock is read both as before and as after the edge |
| `assign g = test ? clk : half;` with `@(posedge g)` | With `--stable test` | [The signal that selects a clock](faq.md#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects), an input or one inside the design, must keep one value for the whole run. The check covers all of its values. A constant that selects needs no option. Also with `&` and `\|`, with an index or as a cell |
| `assign g = (c0 & e0) \| (c1 & e1);` with `@(posedge g)` | Yes | A circuit that [switches between clocks while it runs](faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs). Each enable comes from a latch, or from registers at the other edge of its clock. `clk & en` with such a register works too |
| `clk && en` where `en` can change while `clk` is 1, `sel ? c1 : c0` with a register `sel` | No | Such a clock can have short pulses |
| `q <= d;`, `q[3:1] <= …;`, `q[i +: 4] <= …;`, `{q, r} <= …;` | Yes | Nonblocking only. The right-hand side reads the old values and the last enabled assignment wins. A concatenation may not assign one bit twice, whatever its indices are |
| `q <= #1 d;`, `q <= #(DELAY) d;` | Yes | The delay must be constant and [only moves the change](faq.md#q39-how-does-the-checker-treat-delays-such-as-q--1-d). `#1 q <= d;`, which waits before the assignment, is rejected |
| A driver for every bit | Required | A register with a driver for some bits only is rejected. A register or a word of a memory without any driver is rejected if something reads it. Separate processes must drive different bits |
| Checks in `initial`, such as `initial assert (W > 1);` | Yes | Of constants and of variables that the block has assigned, also inside `if` or after a delay such as `#1ps`. They are ignored if they hold, and otherwise the design is rejected. After a delay they can read only constants |
| `logic [7:0] rom [256] = '{…};`, `initial for (…) rom[i] = f(i);` | Yes | If nothing else assigns it, the signal is a constant table of any size |
| `initial void'($value$plusargs("n=%0d", n));` | Yes | Ignored. `n` then has no value and may only be read by what only prints |
| `if`, `case`, `begin … end` | Yes | |
| `casez`, `casex`, `case (a) inside`, `unique`, `priority` | Yes | As in combinational logic |
| `for`, `break`, `continue` | Yes | Unrolled if the start and the step are constant, up to 65,536 iterations in total. The condition can also depend on data, such as `i < 8 && !found` or `i < n`, if the width of `n` or a constant part of the condition ends the loop |
| `foreach (q[i])`, `foreach (w[i, j])` | Yes | From the left bound of each dimension to the right one. A `break` ends all dimensions |
| `repeat (4)` | Yes | The number must be constant |
| `if (i == 0) … else q[i] <= q[i-1];` in a loop, `if (WIDTH > 8) …` | Yes | If loop variables, parameters and other constants alone decide an `if`, a `case` or a `? :`, only the chosen branch is read. A check in a branch that parameters exclude stays in the report and never runs |
| `logic t;` in a block, `t = …;` | Yes | As in combinational logic. Blocking assignments may write only such variables |
| Loop variables | Yes | Declared in the loop or in the module. They cannot be read outside and are not in `trace` |
| `$display`, `$write`, `$strobe`, `$monitor`, `$stop` | Yes | Ignored |
| `if (done) $finish;` | Yes | [The check goes on after it](faq.md#q50-how-does-the-checker-treat-finish-in-a-design), and the report tells if a simulation ends before it shows the evidence. Not in combinational logic, an `initial` block, a function with a result or the branch of an asynchronous reset |
| `if (bad) $fatal;`, `$error`, `$warning`, `$info` as a statement | No | Accepted in a branch that parameters exclude or that only an X can reach, such as the `default` of a `case` with items for every value |
| `final $display(…);` | Yes | Ignored. A `final` block with checks is rejected |
| `while`, `do`, `forever`, `#1` | No | |

## Functions and tasks

The checker reads the body of a function or a task anew for each call.

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `function logic [3:0] f(input logic [3:0] v);` | Yes | Every path must give a value. `input` arguments only |
| A function that reads signals of the module | Depends | Only when `always_comb` or a clocked process calls it. Elsewhere it may use only its arguments, its own variables and constants. In `assign` and `always @*`, a change of another signal would not evaluate it again, and in an assertion it would not read sampled values |
| `task t(input …, output …, inout …);`, `function void t(…);` | Yes | Called as a statement of `always_comb`, of a clocked process or of an `initial` block. The caller gets the outputs at the end, also after a `return` |
| Assignments to signals of the module in a task or a `void` function | Yes | `=` when combinational logic calls it, `<=` when a clocked process does. One process drives each bit, as everywhere |
| A task that reads signals of the module | Depends | In a clocked process, yes. In combinational logic only what the block itself has assigned before, because a task does not start `always_comb` again. A `void` function does |
| Outputs | Yes | Every path must give them a value. In a clocked process they go to variables of the block. An index at an output must be constant |
| `ones(a, 3)`, `set(i, a[i]);` in a loop | Yes | An argument with a known value can decide loops, branches and indices of the body, unless the body changes it |
| `void'(f(a));` | Yes | Does nothing |
| Functions and tasks of a package, a child or an interface | Yes | Also through `import` in a modport |
| `import "DPI-C" function int f(input int a);` | Yes | Each call [can return any value](faq.md#q48-how-does-the-checker-treat-c-functions-that-a-design-calls). Also with outputs, with another name in C and when a function or a task of the design calls it |
| `initial r = f();`, `logic v = f();`, `assign v = f();` with a C function | Yes | A register that starts with any value. The results must give all of its bits. If the call is in the declaration, `$past` and similar functions cannot read the signal at the first sample |
| A C function with `context` or `pure`, a C task, a C function in a concurrent property, a `disable iff` or an asynchronous reset | No | |
| `ref` arguments, recursion, delays and assertions in a body | No | |

## Asynchronous reset

Each process can have one, in the form `always_ff @(posedge clk or negedge rst_n)`.

| Item | Condition |
|---|---|
| Body | A single `if` whose first branch tests the active level |
| Reset values | Constants, also from a wire such as `wire [7:0] init = 8'h5a;`. No assertion inside this branch |
| Sources | Bits of inputs and registers, also of vectors, structures and arrays, possibly through ports and continuous assignments, but not through `always_comb`. At most 12 if it needs several of them at once |
| Combination | `and`, `or`, `not`, `?:`, `\|rst`, `&rst` and comparisons with a constant, such as `rst_n && !clear`, `scan_mode ? scan_rst_n : rst_n` or `mode == 2` |
| Several registers | While the inputs stay the same, one register alone must be enough. For an active-high reset `a && q` with an input `a` is fine, `p && q` with two registers is not |
| Reset from a register | That register may have a reset too, but not one that depends on itself |
| Both set and reset | Not supported |

The search includes pulses between clock edges. [Q28](faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset) has a waveform.

## Memories

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `logic [7:0] mem [0:3];`, `mem [4]`, `mem [2][1:4]` | Yes | Any number of dimensions and words. Proofs use a register for each word, accept at most 16,384 and often end as `INCONCLUSIVE` with more than about 100 |
| `mem[a] <= d;`, `mem[i][j] <= d;`, reading `mem[a]` | Yes | Addresses of any width. Reads see the old contents |
| An address outside the range | Yes | A write does nothing and a read gives an unknown value ([Q24](faq.md#q24-what-does-an-address-outside-a-memory-read)) |
| A constant index outside the range | No | |
| `mem[i] <= row;`, `row = mem[i];` | Yes | A row of a memory with several dimensions, also with a variable `i` |
| `logic [7:0] mem [4] = '{default: 0};`, `initial for (…) mem[i] = 0;` | Yes | Without an initial value a word starts with any value |
| `mem <= '{default: 0};`, `mem <= next;`, `mem[0:1] <= mem[2:3];` | Yes | The leftmost words correspond to each other, also if the declared ranges differ |
| `mem == other`, `en ? mem : other`, `$past(mem)`, `$stable(mem)` | Yes | Both sides need the same number of words of the same type |
| Memories with more than 16,384 words | Bounded checks | Only reads and writes of single words, see below |

Each word appears in `trace` under a name such as `mem[0]` or `mem[1][3]`.

A bounded check does not need a register for each word of a large memory, so its size hardly matters. These rules hold above 16,384 words:

- `trace` and `signals` have only the words that the evidence uses. `large_memories` in the [report](reference.md#signal-table-limits-and-versions) has the full range.
- All words need the same first value, or none. `'{default: 0}` works for any size. An `initial` block can assign up to 65,536 words.
- Copies of a row or of the whole memory, an asynchronous reset and a `disable iff` that reads the memory are rejected.

## Hierarchy

| Construct | Accepted | Conditions and notes |
|---|---|---|
| Child instances, `.clk`, `.*` | Yes | Connect the clock of a child directly to a clock. The port can have any name, as in `.aclk(clk)` |
| An expression at an input, `.d({a, b})` | Yes | |
| `.q(w)` at an output | Yes | If `w` has the same width, sign and range, both are one signal, recorded under the name in the parent. If `w` also [has other drivers](faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz), it needs the same width as the port |
| `.q(bus[1:0])`, `.q({h, l})`, `.q(w)` with another width or sign | Yes | Works like `assign` from the port. The port is recorded as `u.q` |
| `.q()` or no connection at an output | Yes | An input must be connected |
| `for` and `if` in `generate` | Yes | |
| Instance arrays, `leaf u[3:0](.a(bus), .q(w));` | Yes | Also with several dimensions. A connection of the same width goes to every element, and a wider one or an array is split from the left |
| `bind leaf watch w(.clk, .q);` | Yes | Also to single instances, as in `bind leaf : m.u …`. The path of an instance starts at the top, so [the replay tool](../README.md#view-and-replay-a-witness) cannot find it below its testbench |
| Reading a signal of another module, `u.q`, `u[2].mem[i]`, `m.a` | Yes | Also in assertions, from a child upward and for parameters |
| Assigning a signal of another module | No | Use a port or an interface |

An interface groups the signals between modules.

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `interface bus(input logic clk); … endinterface`, `bus b(.clk);` | Yes | With parameters, logic, functions, tasks and assertions inside. Also in arrays and in other interfaces. A register appears as `b.valid` |
| `bus.source b`, `bus b` or `interface b` as a port of a child | Yes | The module can read and assign `b.valid`. As everywhere, each bit has one driver |
| `b.valid` in the module that has the instance `b` | Yes | To read and to assign |
| `modport source(input ready, output valid);` | Yes | Only names of signals, functions and tasks, not `.low(data[1:0])` |
| `bus.sink b` or `bus.sink b [2]` as a port of the top module | Yes | With a modport. The inputs of the interface and of the modport can have any value at every sample, unless the interface drives them itself. They have names such as `b.valid`. Parameters keep their defaults |
| `bus b` or `interface b` as a port of the top module | No | Only a modport tells which signals come from outside |
| Virtual interfaces | No | |

Property names are relative to the top, such as `left.ap_sample` or `lane[1].unit.u.copy`.

## Assertions

| Construct | Accepted | Conditions and notes |
|---|---|---|
| `assert`, `assume` and `cover property`, `cover sequence`, `restrict property` | Yes | At module level, with `@(posedge clk)` or a default clock. Each property has one clock. `restrict` works like `assume` |
| `a \|-> b`, `a \|=> b` | Yes | In `assert` and `assume` only. `b` can be any property, also another implication |
| `##2`, `a[*3]`, `(a ##1 b)[*2]` | Yes | Up to 256 conditions on each side and 256 samples in total |
| `##[1:3]`, `a[*0:3]` | Yes | With an upper bound. Up to 256 ways to match on each side. A repetition of zero takes no sample and cannot stand alone before `\|=>` |
| `or`, `and`, `intersect`, `within`, `a throughout s`, `first_match(s)` with sequences | Yes | Counts toward the same limits |
| `not p`, `p and q`, `p or q`, `p implies q`, `p iff q` | Yes | In `assert` and `assume` only, with any properties inside. Up to 256 cases for the whole property |
| `if (a) p else q`, `case (d) 0: p; default: q; endcase` | Yes | The same. The condition is read at the start of the property |
| `nexttime p`, `nexttime[2] p`, `always [1:3] p`, `eventually [1:3] p`, also with `s_` | Yes | The same |
| `always p`, `always [2:$] p`, `p until a`, `p until_with a` | Yes | The same. `a` is a condition on one sample |
| `s #-# p`, `s #=# p` | Yes | In a `cover`, `p` must be a sequence |
| `strong(s)`, `weak(s)` | Yes | Both mean the same here, because the checker never reports that a clock has stopped. `strong` needs an upper bound, except after `not` |
| `##[1:$]`, `a[*0:$]`, `a[->2]`, `a[=2]`, also `##[+]`, `a[*]` and similar | Depends | In bounded checks. In a consequent only if something can break it, such as `a[*1:$] ##1 b`. Up to 256 states for each sequence. It needs one for each sample that it has to remember, and combinations such as `intersect` can need their product. In `a[->2]` and `a[=2]`, `a` cannot read with an index that may lie outside the declared range |
| `s_until`, `s_eventually p`, `strong(##[1:$] a)`, `not always p` | No | Only a path without an end can break them |
| `accept_on`, `reject_on` | No | |
| `$past(q)`, `$past(q, 3)`, `$rose`, `$fell`, `$stable`, `$changed` | Yes | Not nested. At the first samples of a run, see below. In a process only under a condition that is false at sample 0 |
| `sequence s(a); … endsequence`, `property p(a); … endproperty` | Yes | With arguments, a clock and `disable iff`. No variables, no recursion |
| `default clocking @(posedge clk); endclocking` | Yes | The signals of a clocking block, such as `cb.valid`, cannot be used |
| `disable iff`, `default disable iff` | Yes | The condition can read inputs and registers. See [Q27](faq.md#q27-when-does-disable-iff-cancel-a-check) for the rules |
| `else $error("…", a);`, `$info("…");` after the condition | Yes | For failing and passing. `$error`, `$warning`, `$info`, `$display`, `$write`, `$strobe`, `$monitor` and `$stop`, also several in `begin … end`. They are not executed |
| `else $fatal(1, "…");`, `else $finish;`, `cover property (…) $finish;` | Yes | They [end a simulation](faq.md#q50-how-does-the-checker-treat-finish-in-a-design) in which the assertion fails or the cover is hit. Not for an assertion that passes |
| An action that does anything else | No | |
| Immediate `assert`, `assume`, `cover` | Yes | In a process at the clock edge. Checks the old values on the branch taken. The label includes the names of enclosing blocks. In a loop every pass has the check, and all of them share one name |
| `assert #0 (a);`, `assert final (a);` | Yes | In a process at the clock edge, where they check the same values as without `#0` or `final` |
| The same in `always_comb`, `always @*`, `always @(a or b)` and a latch that data opens | Yes | Checked [at every sample](faq.md#q51-how-does-the-checker-treat-assertions-in-always_comb-and-designs-without-a-clock) with the values that all signals have in the end. Not with `$past` and similar |
| A design without any clock | Yes | With such checks. Each sample is one value for all inputs |
| Assertions without a label | Yes | The report calls them `_assert_1`, `_assume_1` and `_cover_1`, counted in the order of the source in each instance and generate block, and gives [their places](reference.md#reportjson) in `unlabelled`. The names work with all options, but a label is safer, because a new assertion before it changes the numbers |

`$rose` and `$fell` compare the least significant bit, `$stable` and `$changed` the whole value. An immediate check with `$past` must be inside a condition such as `if (past_valid)` that the initial values make false at sample 0.

At sample 0 there is no earlier sample. As in simulation, a concurrent assertion then reads the value from the declaration:

| Signal | Value before sample 0 |
|---|---|
| `logic q = 1;` | 1, also if an `initial` block assigns another one |
| `bit`, `int` and other two-state types without an initializer, also wires | 0 |
| All others, such as inputs and `logic q;` | X |

- A change from X to a value counts for `$rose`, `$fell` and `$changed`, but not for `$stable`. At sample 0 `$rose(a)` therefore is the same as `a`.
- Everywhere else the checker takes any value for the X, and `unknown_reads` names the place if the evidence needs a certain one. An assertion such as `q == $past(a)` can therefore fail at sample 0. To begin one sample later, write `1'b1 |=> q == $past(a)`.

`assert` and `assume` check each condition at the sample where it is due. A `cover` is hit at the sample where the whole sequence has matched.

These rules apply to sequences that can match in several ways and to properties.

| Where | Rule |
|---|---|
| Consequent | One way is enough. The check fails at the first sample at which no way is left, so `req \|-> ##[1:3] ack` fails three samples after `req` |
| Antecedent | Every way that matches asks for its own check of the consequent |
| `cover` | The first way to match is the hit |
| `not s` | The check fails at the first match of `s`, also if `s` has no upper bound |
| Other properties | The check fails at the first sample at which the property is certain to be false, whatever follows |
| `--antecedents` | Counts the antecedent of the outermost implication. It counts as reached once the last check of the consequent is within the bound |

These rules apply to the condition of a `disable iff`.

| Where | Rule |
|---|---|
| Properties that end at the same sample | Any expression that reads inputs and registers |
| `assert` and `cover` over several samples | Any expression as well. If it needs several signals at once, only their settled values count, and the evidence can have [`may_be_canceled`](faq.md#q27-when-does-disable-iff-cancel-a-check) |
| Without an upper bound | The same as over several samples |
| `assume` over several samples | An OR of terms that each read one input or one register. The input must have one bit. No `always_comb` signals. The register must take its next value in a single assignment. The search also tries [pulses of these inputs](faq.md#q27-when-does-disable-iff-cancel-a-check) between two samples |
| `default disable iff` | Applies to concurrent properties without their own condition, not to immediate assertions |
| `--antecedents` | Counts only antecedents whose check is not canceled |

## Limits of each check

`--k-induct` and `--find-invariant` accept the same assertions.

| | Bounded check | `--k-induct`, `--find-invariant` | `--induct` |
|---|---|---|---|
| Targets | Every `assert` and `cover` | The `assert`s you name | One `assert` or `cover` you name |
| Vectors and memories | Yes | Yes | No, only one-bit signals and words |
| Several clocks, both edges of one clock, or a property at the edges of a gated clock, of one from a register or of one that something selects | Yes, but not with `--antecedents` | Yes | No |
| `disable iff`, asynchronous reset | Yes | Yes | No |
| Assumptions that reach a later sample | Yes | Yes | No |
| Sequences without an upper bound, `until`, `always p` inside a property | Yes | Yes | No |
| Length from the start of the antecedent to the consequent | Up to 256 samples | Up to 256 samples | One length only, the same sample or the next one |

For the last three rows the proofs add [registers that remember what an attempt has seen](unbounded-proofs.md#assumptions-and-assertions-that-need-a-memory). If a `disable iff` belongs to such a property, a proof needs each term to compare its input with a constant, as in `rst`, `!ready` or `en == 0`. An expression such as `{rst, 1'b0} + 2'd1 == 3` is rejected with `a proof cannot follow the inputs of this disable iff between samples`.

With several clocks, or both edges of one, all checks over several samples get such registers, also in a bounded check, and this limit of `disable iff` does not apply. Sampled functions such as `$past` then work only in concurrent properties. The same holds for properties and processes at the edges of a gated clock, of one from a register or of one that something selects.

## Rewriting what is rejected

The message ends with the place in the source as file, line and column.

```text
invalid or unsupported: unsupported binary operation (fifo.sv:24:17)
```

- A problem with a whole signal, such as a missing driver or a combinational cycle, names its declaration. For a cycle it also names one of the bits. With two drivers it names the second one.
- Text from a macro counts as the place that uses the macro. In a module with several instances the place is in the module and does not say which instance is meant.
- If a property is the problem, its full label stands before the place, as in `…, in property u_fifo.p_live (fifo.sv:24:17)`. `needed by property` means that the problem is in a signal that only properties need. If the property is an assertion or a cover, [`--skip u_fifo.p_live`](reference.md#options) leaves it out. If the message names no property, the problem is usually outside the properties.
- `no assertions or cover goals` names the module. A wrong label, depth or `--invariant` has no place in the source.
- For `slang rejected source`, read the diagnostics from slang printed just before it.

The checker accepts every form in the right column.

| Rejected | Message | Write instead |
|---|---|---|
| `logic [7:0] q;` of which clocked logic assigns only `q[3:0]` | `undriven state bit: q` | A first value such as `logic [7:0] q = 0;`, which the other bits then keep, or a shorter vector |
| `assign y[1:0] = a;` and `y[i] <= b;` | `combinational and clocked logic assign the same bits of y` | Bits that do not overlap, or `r[i] <= b;` with a signal of its own |
| `always @(a) y = a & b;` | `the event list of the block lacks b` | `always @*` or `always_comb` |
| `logic q = 0;` and `always @* y = ~q;` | `expected always_comb for a block that nothing starts at time 0` | `always_comb y = ~q;` |
| `wire w;` without a driver, on which a register, a clock or a property depends | `undriven signal: w` | `assign w = …;`. If every value is possible, an input of the top or the option [`--free w`](reference.md#options) |
| The same for some bits, as in `wire [7:0] w; assign w[4:0] = a;` | `undriven signal: w[7:5]` | `assign w[7:5] = …;` or `--free 'w[7:5]'` |
| `{i, q[i]} = …;` | `a concatenation cannot assign what an index in it reads` | `t = …;`, `q[i] = t[0];`, `i = t[1];`, in the order that you mean |
| `.en()` at an input | `unconnected input: en` | `.en(1'b1)` |
| `module sink(bus b);` as the top | `expected a modport for the interface at the top: b` | `module sink(bus.sink b);`. Or `module top(input logic clk, valid);` with `bus b(.clk);`, `assign b.valid = valid;` and `sink s(b);` |
| `initial q = 0;` with `always_ff` | `an always_ff block must be the only one that assigns q; …` | `logic q = 0;` |
| `a / b` with a variable `b` | `expected a constant divisor other than 0` | `case (b) 1: y = a; 2: y = a / 2; …` |
| `casez (a) 4'b1x??: …` | `X bits in an item of casez` | `casez (a) 4'b1???: …` |
| `case (a) 2'b1x: …` | `X/Z bits in an item of case` | `casez (a) 2'b1?: …` if both values are meant |
| `localparam logic P = 1'bx;` and `if (P) …` around instances | `a constant with X/Z bits can only be a value or a pattern: P` | A constant without X |
| `localparam bit P = 1'bx;` and `assign y = P;` | `X/Z bits in a two-state constant: P` | `localparam logic P = 1'bx;` |
| `always_comb r = en ? d : 1'bz;` and `assign io = r;` | `X/Z bits in a constant` | `assign io = en ? d : 1'bz;` |
| `assign y = a == 1'bz;` | `X/Z bits in a constant` | `!en`, the condition that turns off the driver |
| `assign w = a; assign w = b;` | `multiple combinational drivers for w` | One driver, or `assign w = en ? a : 1'bz;` for at least one of the two |
| `pullup u(sda);` | `unsupported module member` | An assumption, such as `up: assume property (@(posedge clk) !low \|-> sda);` for an `inout` port `sda` of the top that only `assign sda = low ? 1'b0 : 1'bz;` drives |
| `assert property (@(posedge clk) y != 1'bx);` | `explicit X/Z literal` | An assertion about the condition that leads to the X |
| `logic [7:0] mem [65536];` in a proof | `at most 16384 memory words` | `parameter N = 65536` and `mem [N]`, with a smaller `N` for the proof |
| `logic [7:0] mem [65536];` with `mem <= '{default: 0};` | `expected accesses to single words of a memory with more than 16384 words: mem` | The same, with a smaller `N` for the check |
| A function in `assign` that reads a signal `b` | `a function may use only its arguments …: b` | Pass `b` as an argument, or call it from `always_comb` |
| A task in `always_comb` that reads a signal `b` | `a task in combinational logic may read only …: b` | `function void` instead of `task`, or pass `b` as an argument |
| `t(q);` in `always_ff` with an output `q` | `in a clocked process a task can only return variables …` | `q <= v;` in the task, or `logic v; t(v); q <= v;` |
| `while (…)` | `unsupported sequential statement` | `for` with constant bounds, and `break` |
| Two `always_ff` blocks that assign `mem` | `multiple drivers for mem[0]` | `always` for both, or one block |
| `q++;`, `q += 1;` in `always_ff` | `expected nonblocking assignment` | `q <= q + 1;` |
| `y <= $past(d);` in the design | `sampled functions are only supported in assertions` | A register for the old value |
| `state === 2'b01` with `logic [1:0] state;` and `--induct` | `the result of === depends on an X: state has no first value` | `--find-invariant` or `--k-induct`, or a first value such as `logic [1:0] state = 0;` |
| `assert property (…) else count = count + 1;` | `the action of a property can only print messages` | `else $error("…");` |
| `if (bad) $fatal;` in a clocked process | `unsupported call of $fatal` | `a: assert (!bad) else $fatal;` |
| `always_comb if (done) $finish;` | `unsupported call of $finish outside a clocked process` | `always_ff @(posedge clk) if (done) $finish;` |
| `req \|-> ##[1:$] ack` | `no number of samples can break this property …` | `req \|-> ##[1:16] ack` with the largest wait that is allowed |
| `req \|-> s_eventually ack`, `busy s_until ack` | `only a path without an end can break this property …` | The same, or `busy until ack` for the part that a bounded check can break |
| `a[*0:1] \|=> b` | `\|=> and #=# after a sequence with an empty match` | `b and (a \|=> b)` |
| `for (int i = 0; i != n; i++) …` | `loops need more than 65536 iterations` | `i < 8 && i < n` with a constant that ends the loop |
| `always_ff @(posedge gclk)` with `assign gclk = clk && en;` | `expected a latch that holds the enable of the gated clock gclk` | `always_latch if (!clk) held = en;` and `assign gclk = clk && held;`, or `always_ff @(posedge clk) if (en) …` |
| `always_ff @(posedge c)` with `assign c = sel ? a : b;` | `expected an input of the top module as a clock: c` | If `sel` never changes while the design runs, the option [`--stable sel`](reference.md#options). The message names the signals to hold if it can. Otherwise `c` as an input of the top |
| `always_ff @(posedge half)` with `half <= 0; if (en) half <= 1;` | `two assignments at one edge could pulse the clock half` | `if (en) half <= 1; else half <= 0;` |
| `disable iff (rst && en)` on an `assume` over several samples | `disable iff across samples requires …` | Use `rst` alone or an OR such as `rst \|\| flush` |

If the place alone does not explain the message, remove assertions and instances step by step until the smallest design still gives it.
