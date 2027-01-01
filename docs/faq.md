# FAQ on formal verification

[README](../README.md) · [Introduction to formal verification](getting-started.md) · [Glossary](glossary.md) · [Reference](reference.md) · [Supported syntax](supported-syntax.md) · [日本語](faq.ja.md)

Before using a result as evidence, check the conditions in [open-source tools and approved uses](OPEN_SOURCE_TOOLS.md).

[Your first check](#your-first-check) · [Choosing the depth](#choosing-the-depth) · [Reading the verdicts](#reading-the-verdicts) · [Assumptions and the initial state](#assumptions-and-the-initial-state) · [Problems when running](#problems-when-running) · [Using it on your own design](#using-it-on-your-own-design)

## Your first check

### Q1. I am used to simulation. Where should I start?

First draw a short waveform and pick one thing that would be a problem if it happened between two of its samples. For example, the register changes its value although the enable is 0. Forbid that behavior, and also look for an example in which the enable is 0.

~~~systemverilog
ap_hold: assert property (@(posedge clk) !en |=> q == $past(q));
cp_idle: cover property (@(posedge clk) !en);
~~~

Put these two lines in a module that has `clk`, `en` and `q`, like [toggle.sv](../examples/toggle.sv). You do not need a testbench to generate input sequences. When a counterexample is found, reproduce its inputs and initial state in simulation; then you can also compare it with your existing waveforms and expected values.

### Q2. If the check passes, can I skip simulation?

A success guarantees nothing about specifications you forgot to write as `assert`s, inputs excluded by assumptions, or behavior beyond the given depth. For example, if you only check holding, a faulty implementation that always holds its value also passes. Add a check for flipping too, and check long scenarios and four-valued behavior in simulation.

### Q3. When do I use `|->` and when `|=>`?

With a simple antecedent, use `|->` to compare at the same rising edge, and `|=>` to check the result of a register update at the next rising edge. `en |-> q` means "if `en` is 1 now, `q` is already 1 now". `en |=> q` means "if `en` is 1 now, the next `q` is 1". The flip check compares with the value before the update, so it is written `en |=> q != $past(q)`. The timing relations are shown in the [diagram in the glossary](glossary.md#properties-and-time).

## Choosing the depth

### Q4. What `DEPTH` should I start with?

Take the first sample at which the condition can hold, and add the delay until the result becomes visible. Samples are numbered from 0, so the minimum depth needed is that number plus 1. For example, if the first request is at sample 1 and the response at sample 2, you need a depth of at least 3. This is only the lower bound for seeing that behavior.

### Q5. Can a check fail just because it is one sample longer?

Yes. The example below assumes `en=0` only at the start. The circuit wrongly writes 1 where it should flip. After building, you can run it in Bash from the root of the repository. For the standalone build, change the start of `exe` to `build-standalone`.

~~~bash
exe=build/kirimasim-formal-native
work=$(mktemp -d)
cat > "$work/late.sv" <<'SV'
module late(input logic clk, en);
  logic first = 1'b1;
  logic q;
  always_ff @(posedge clk) begin
    first <= 1'b0;
    if (en) q <= 1'b1;
  end
  a_idle: assume property (@(posedge clk) first |-> !en);
  ap_flip: assert property (@(posedge clk) en |=> q != $past(q));
  cp_high: cover property (@(posedge clk) q && en);
endmodule
SV

for depth in 2 3; do
  rc=0
  "$exe" late "$depth" "$work/late.sv" "$work/d$depth" || rc=$?
  printf 'depth=%s exit=%s\n' "$depth" "$rc"
  python3 -m json.tool "$work/d$depth/report.json"
done
~~~

| Depth | Samples observed | `cp_high` | `ap_flip` | Overall |
|---:|---|---|---|---|
| 2 | 0, 1 | Reached at 1 | `BOUNDED_SAFE` | `BOUNDED_SAFE` (0) |
| 3 | 0, 1, 2 | Reached at 1 | `FAILED` at 2 | `FAILED` (1) |

At sample 0, `first=1`, so `en=0`. If the initial `q` is 1, it holds its value, and sample 1 can have `q=1` and `en=1`. The cover is reached there. That `q=1` remains instead of flipping only becomes clear at sample 2. **There is a gap between the sample at which the antecedent can be covered and the sample at which the check of the consequent can finish.**

## Reading the verdicts

### Q6. What should I check for each exit code?

| Exit code | Overall verdict or situation | What to check first |
|---:|---|---|
| 0 | `BOUNDED_SAFE` / `COVERED` | Check that `properties` contains every check you intended, and that the depth is enough. |
| 1 | `FAILED` | Read the `id`, `sample` and `trace` of the entry concerned. |
| 2 | `INCONSISTENT` | Check `first_illegal` and `assumptions`. |
| 2 | Invalid input, unsupported, no targets | Read the reason after `invalid or unsupported:` on standard error and the place in the source at its end. No report is written for this run. |
| 3 | Execution error | Read the reason after `error:` on standard error, and check the parent of the output directory and the write permissions. |
| 4 | `INCONCLUSIVE` | Look for individual `NOT_REACHED` and `INCONCLUSIVE` entries, and tell covers that were not reached apart from checks that were cut short. |
| Signal, 128 + its number in a shell | Stopped from outside | Read `stop_reason` and the results so far. See [Q31](#q31-what-is-left-if-i-stop-a-run-or-it-runs-out-of-memory). |

### Q7. If the result is `FAILED`, can I conclude that the RTL has a bug?

A counterexample is a concrete example that satisfies the assumptions in the model and breaks the rule you wrote. Checking the following in order helps isolate the cause.

1. Does the specification allow the initial state in `trace[0]`? Is the required reset actually applied?
2. Does the input sequence follow the contract of the external interface?
3. Check the consequent in the row of `sample` and, for a next-cycle implication, the antecedent in the row before it. Is the timing of the check right?
4. Work out the next value by hand from the specification. If it differs from the actual value, examine the conditional branches and the priority of the assignments in the RTL concerned.

Each `trace` is an example found separately for its own goal. Do not join the `trace`s of different goals into one continuous waveform.

### Q8. Why is the exit code 4 when every `assert` is `BOUNDED_SAFE`?

In this checker, every `cover` you write is required. For example, if you assume that `en` is always 0, the cover `q && en` cannot be reached. In the [experiment in the introduction](getting-started.md), the individual cover is `NOT_REACHED` and the overall result is `INCONCLUSIVE`.

### Q9. If the result is `NOT_REACHED`, can I exclude the point as unreachable (UNR)?

This result alone cannot decide a coverage exclusion. `NOT_REACHED` shows only that no witness was found within the given range and under the assumptions. First split the goal into partial conditions and cover each of them, then check that no assumption blocks the behavior and that you allowed enough samples. Claiming unreachability with no time limit needs separate evidence.

## Assumptions and the initial state

### Q10. Why is `q=1` from the start when I gave no initial value?

The current version treats `logic` as two-valued too, and allows both 0 and 1 for an uninitialized register. The `X` of four-valued simulation never appears in the output. An initial value of `'x` is the same as none, and [Q35](#q35-what-does-the-checker-do-with-1bx) describes an X anywhere else in the design. If you fix an initial value, check that the design guarantees that value.

### Q11. How do I require a synchronous reset only the first time?

`assume property (@(posedge clk) rst);` alone requires a reset at every sample. For an active-high synchronous reset, you can use a flag that marks the first sample, as in Q5.

~~~systemverilog
module reset_demo(input logic clk, rst);
  logic first = 1'b1;
  logic q;
  always_ff @(posedge clk) begin
    first <= 1'b0;
    if (rst) q <= 1'b0;
    else     q <= !q;
  end
  a_start: assume property (@(posedge clk) first |-> rst);
  ap_reset: assert property (@(posedge clk) rst |=> !q);
  cp_run: cover property (@(posedge clk) !rst);
endmodule
~~~

`a_start` requires `rst=1` at sample 0. The updated `q=0` is observed at sample 1. After that, both releasing the reset and resetting again are allowed. `cp_run` checks whether there is an example in which the reset is released. It does not guarantee that the reset is released on every path.

### Q12. Why is a `FAILED` result still there when the verdict is `INCONSISTENT`?

Assumptions are checked sample by sample. For example, if Q11 assumed that `first` itself is always true, the assumption could be satisfied at sample 0, but `first=0` at sample 1, and the legal paths run out. `first_illegal` is 1.

Even then, a counterexample found up to sample 0 stays in the individual results. For the overall verdict, `INCONSISTENT` takes precedence. A concrete example is `stop` in [tests/smoke.py](../tests/smoke.py). The order of the questions asked at each sample is shown in the [diagram in the README](../README.md#how-it-works).

### Q13. Where should I look when the assumptions are too strong?

Limit input constraints to those that the external specification can justify. In particular, check that you have not already fixed with `assume` an output value that you want to check. Next, put `cover`s on the antecedent of each `assert` and on important behavior such as reset release or back-to-back requests. If one is not reached, remove the assumptions one at a time to find which one blocks the behavior. The current version does not detect vacuous success exhaustively and automatically.

Add `--antecedents` to look for legal triggers of each implication. If an assertion is `BOUNDED_SAFE` but `antecedent.status` is `NOT_REACHED`, no legal path includes both a trigger and the full observation window within the bound. Check that reset can be released and the bound includes the final observation after the trigger.

## Problems when running

### Q14. No `report.json` is created. Where do I look?

First check the exit code and standard error. Common causes are the following.

| Example message | What to check |
|---|---|
| `output directory already exists` | Use a new output directory name for each run. An existing report is from a previous run. |
| `depth must be 2..256 samples` | The depth is an integer from 2 to 256. |
| `expected a module with the name …` | Check that the file has this module and that the argument matches its name. |
| `no assertions or cover goals` | `assume` alone gives nothing to check. Select at least one `assert` or `cover`, or check an assumption with `--check-assumption LABEL`. |
| `only @(posedge clk) is supported` | The event has `iff`, or it uses the edge at which the pulses of a [circuit that switches between clocks](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs) end. The message names the edges that work. |
| `expected one edge of a clock for the process that assigns the clock …` | The process makes a clock and has both edges of its own clock in its event. Write a process for each edge, or use an input as the clock. See [Q38](#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock). |
| `expected one clock for each process` | The event has edges of two different clocks. Both edges of one clock are possible, but not two clocks. |
| `expected one input as the clock of all processes and properties` | Two inputs are in every event, and nothing shows which one is the clock. A process reads the value of its reset, but not that of its clock. |
| `expected an input of the top module as a clock: …` | This clock comes from logic that is no gate, or from a register that is assigned with `=`. If the message ends with `--stable can hold what selects it: sel`, the option `--stable sel` lets `sel` keep one value. See [Q43](#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects). A circuit that switches while it runs needs an enable for each clock, see [Q46](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs). Otherwise use the clock itself and the condition as an enable for the check, or make this clock an input. See [Q36](#q36-how-does-the-checker-treat-several-clocks). |
| `two assignments at one edge could pulse the clock …`, `the first value could make an edge at the start: …`, `a reset makes an edge between two samples …` | A register is this clock, and it could have an edge that no edge of its own clock makes. Assign it once in each branch, start it with the level before the edge, or give the same reset to all processes at this edge and in the `disable iff` of all properties there. See [Q42](#q42-how-does-the-checker-treat-a-clock-that-a-register-makes). A reset can also open a gate in [a circuit that switches between clocks](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs). |
| `expected one driver of the clock …` | Two assignments or outputs drive the wire of this clock, or something drives an input of the top. With different values the clock would be unknown. |
| `expected a latch that holds the enable of the gated clock …` | The enable can change while the clock is 1, which makes an additional edge. Add a latch as in a clock-gating cell, take the enable from a register at the other edge of the clock, or use the clock itself and the condition as an enable. See [Q37](#q37-how-does-the-checker-treat-a-gated-clock). |
| `incomplete combinational assignment to …` | On some path the block gives this signal no value, and it also depends on a clock. In a latch that a clock opens, such as the one of a gate, assign the signal on every path while the latch is open. In other blocks do not read the clock. Blocks without a clock may leave out a signal, see [Q45](#q45-what-if-a-block-does-not-assign-a-signal-on-every-path). |
| `combinational cycle through …` | This bit depends on itself without a register in between. Look for a sum, a comparison or a variable index on the way, because these read whole vectors. See [Q47](#q47-when-does-the-checker-report-a-combinational-cycle). |
| `expected sources with one clock each for the clock …` | Logic joins this clock from several ones, and a gate stands between two places where clocks come together. Move the gate in front of the first place or behind the last one. See [Q46](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs). |
| `the clock of a latch has several sources, one of them behind a register: …` | This latch, for example in a gating cell, stands behind a circuit that switches between clocks, and one of these comes from a register. Gate each clock in front of the switch instead. See [Q46](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs). |
| `expected blocking assignments in a block that reads its own result: …` | A combinational block assigns this signal with `<=` and also reads it. It would first see the old value and then run again. Use `=` in this block. |
| `expected one kind of assignment to …` | A combinational block assigns this signal with both `=` and `<=`. Use one of them. |
| `a process at a clock from a register reads a signal that combinational logic assigns without blocking: …`, `behind a clock that logic joins from several ones, expected blocking assignments to …` | With `<=` in a combinational block the signal changes one step later than other logic. At such a clock this can be too late. Use `=` in this block. |
| `expected a latch that is open until the edge of a clock` | A clock opens this latch, but after the edge instead of before it, or other conditions play a part as well. For the rising edge write `if (!clk)`. |
| `expected reads of a latch only at the edges of its clock: …` | A process or property of another clock, or a `disable iff`, reads the latch while it can be closed. Read its input there, or copy the value into a register first. |
| `with several clocks an asynchronous reset that starts active …`, also `with both edges of a clock …` | Only a declaration makes the reset active, so nothing resets this register before the first edge of its own clock. Declare it with its reset value, or leave out the first value of the register that drives the reset. |
| `sampled functions are only supported in assertions` | The design itself uses `$past(q)` or `$rose(q)`. Use a register for the old value. |
| `the action of a property can only print messages` | What follows the condition or `else` assigns something or calls a task. The checker does not execute actions, so only messages such as `$error("…")` are allowed. |
| `the result of === depends on an X: q has no first value`, also `… there is an X at …` and `… an index can lie outside …` | The comparison asks whether a value is X, and here it could be. `--induct` cannot follow that, and no mode can in an asynchronous reset or through a memory with more than 16,384 words. The message names the first cause. See [Q35](#q35-what-does-the-checker-do-with-1bx). |
| `a check in an initial block fails` | The design checks its own parameters, and this check does not hold for the values in use. |
| `sampled functions require a guard that is false at sample 0` | An immediate check uses `$past` where sample 0 can reach it. Declare `logic past_valid = 0;`, set it to 1 in a clocked process and put the check under `if (past_valid)`. |
| `expected a constant loop ...` | The start and the step of a `for` loop may depend only on constants and enclosing loop variables. |
| `loops need more than 65536 iterations` | The checker unrolls loops and found no end here. If the condition depends on data, add a constant bound, as in `i < 8 && i < n`. |
| `asynchronous reset must combine bits of inputs and registers ...` | The reset needs arithmetic or a comparison of two signals, as in `count > 2`, `^mode` or `a == b`. Combine bits of inputs and registers with `and`, `or`, `not` and `?:`, or compare a vector with a constant. See [Q28](#q28-how-does-the-checker-treat-an-asynchronous-reset). |
| `the first branch can run before rst follows the asynchronous reset` | The event is on one signal, and the `if` reads a wire that follows it, as in `wire rst = !rst_n;` with `negedge rst_n` and `if (rst)`. Simulation may run the process first, which then sees the old value of `rst` and does not reset. Use the same signal in both places, here `posedge rst` or `if (!rst_n)`. |
| `an asynchronous reset cannot need two levels of registers at once: p, q` | Two registers that change at the same edge could activate the reset for a moment. Put the condition into one register and use that as the reset. |
| `an asynchronous reset could be active for a moment while an input changes: s` | With some values of the registers only a glitch of the gates can activate the reset, as in `(s \|\| q) && (!s \|\| q)` while `q` is 0. Simplify the expression, here to `q`. |
| `two assignments at one edge could pulse ...` | A register that drives a reset is set active and then inactive in one step, as in `clear <= 1; if (x) clear <= 0;`. The reset process would run twice after one edge. Use `if` and `else`, or assign the inactive value first. |
| `an asynchronous reset that starts active ...` | The register that drives the reset is active from its declaration on. Give the named register an initial value equal to its reset value, or none. |
| `asynchronous reset values must be constant` | The reset branch reads a signal that can change. Assign literals, parameters or a wire with a constant value there. |
| `disable iff cannot read a signal with a delay: q` | At an edge the condition still sees the old value of `q`, and a moment later the new one. Use a signal without a delay. The other messages about delays are explained in [Q39](#q39-how-does-the-checker-treat-delays-such-as-q--1-d). |
| `asynchronous reset cannot come from a net that several drivers share: …`, `disable iff cannot read a net that several drivers share: …` | The drivers of this net can turn on and off one after the other between two samples. Use the signal that turns them on, or a signal with one driver. See [Q49](#q49-how-does-the-checker-treat-inout-ports-and-1bz). |
| `slang rejected source` | Find the file name, line and column in the slang diagnostics printed just before it. Syntax errors, an `` `include `` that cannot be found and a name that is declared twice also stop here. |
| `an initial block must assign on every path or on none: q` | `q` has a first value, and an `initial` block gives it another one only under some condition, as in `initial if (f) q = 1;`. Leave out the value in the declaration. `q` then starts with any value, which covers both cases. |
| `disable iff across samples ...` | An assumption spanning several samples accepts `rst`, `!ready` or `rst \|\| flush`, but not `rst && en`, a signal from `always_comb` or a register with two assignments in one step. An `assert` or a `cover` accepts them all. See [Q27](#q27-when-does-disable-iff-cancel-a-check). |
| `Z3 5.3.3 required` | Check the version of Z3 used at run time. |

Look for any other `invalid or unsupported: …` in the [rewrites of the list of supported syntax](supported-syntax.md#rewriting-what-is-rejected).

### Q15. SystemVerilog that other tools accept is rejected. Why?

The checker accepts only constructs that it is known to translate correctly. If it skipped the rest silently, it would report behavior as safe that it never checked. The [list of supported syntax](supported-syntax.md) gives the conditions, with [rewrites](supported-syntax.md#rewriting-what-is-rejected) for common cases. For example, give each assertion a label and give each wait an upper bound. If you simplify the circuit or the constraints for the check, the results apply only to that model.

### Q16. If the result is `INCONCLUSIVE`, will a greater depth fix it?

It helps when there are not enough samples for the cover to come true. If an assumption forbids the behavior, a greater depth still cannot reach it. If the solver is undecided, make the circuit or the goal smaller to narrow down the conditions that reproduce it. The default Z3 limit is **3 seconds per query**. [Set a time budget](../README.md#limits-and-detailed-results) to change it. The process makes several queries, so the whole run can take longer than 3 seconds.

### Q17. Does `CANDIDATE_REJECTED` from `--induct` mean the design has a bug?

The candidate failed one of three checks. For example, the `frames` for `closure` may start in an unreachable state. Use bounded search to look for a counterexample from an initial state. `ALL_UNSAT` also means that some path satisfies the assumptions forever. The assumptions can still exclude the behavior you care about, so look for it with covers in a bounded check.

### Q18. How should I drive a combinational signal?

Use `assign` or a `wire` initializer for a single expression. In `always_comb` define each output on every path, with blocking assignments as usual. For example, `always_comb begin y = a; if (sel) y = b; end` defines `y` even when `sel` is zero. A read before the first assignment to a signal written by that same block is rejected.

Parts of a vector work too. A register block can start with `rdata = 32'h0;` and then assign `rdata[0] = enable;` under a condition. Every bit needs exactly one driver. A bit that some path does not assign [keeps its value](#q45-what-if-a-block-does-not-assign-a-signal-on-every-path). The [list of supported syntax](supported-syntax.md#combinational-logic) has the details.

### Q19. What if several `case` items match?

Ordinary `case` selects the first match and uses `default` only if none match. `casez`, `casex` and `case … inside` follow the same order. `unique` and `priority` change nothing, and the checker does not report their violations. To check that at most one item can match, write an assertion. In combinational blocks provide a default value with a preceding assignment or a `default` branch, unless constant items cover every value.

### Q20. How do I tell which instance of the same assertion failed?

Look at `properties[].id`. The checker treats `left.ap_sample` and `right.ap_sample` as distinct targets. Generated paths include indices such as `lane[0]`. Quote indexed labels when passing them to `--induct` to avoid shell expansion.

### Q21. Why does a hit at sample 0 replay as X?

The two-state checker can choose either initial bit for uninitialized `logic`. A four-state simulator starts it at X. For `cp_high` in `toggle`, generate the report with `--details` and give the [replay tool](../tools/replay.py) `--deposit q`. The bench sets the all-X register to the witness value and releases it before the first edge. Verify reset conditions separately to determine what is guaranteed on real hardware.

### Q22. What does `p: assert (q);` check immediately after `q <= d;`?

It checks the old value of `q` in that clocked process. With `logic past_valid = 0;` and `past_valid <= 1;`, the statement `if (past_valid) p: assert (q == $past(d));` compares it with the previous sample. To check that `q` takes the value of `d` at the following sample use `p: assert property (@(posedge clk) 1'b1 |=> q == $past(d));` at module level.

### Q23. Does `assume property (@(posedge clk) req |=> ack);` constrain `ack` at sample 0?

There is no preceding observation at sample 0. A true initial `req` constrains `ack` at sample 1. To observe an acknowledgement for the final request, increase the depth by one. Witnesses already found on a legal prefix survive even if it cannot be extended.

### Q24. What does an address outside a memory read?

An unsigned two-bit address can equal 3, outside `mem[0:2]`. A write there changes nothing, as in simulation. A read returns X in simulation. The two-state checker therefore allows any value, and `BOUNDED_SAFE` covers all of them.

The checker prefers a witness that is the same whatever these reads return. If none exists at that sample, the report lists the reads that the witness needs, for example `"unknown_reads":[{"memory":"mem","sample":3}]`. The [replay tool](../tools/replay.py) refuses such a witness because simulation would show X. Assert that the address is in range whenever it is used to find the cause.

`--k-induct` also allows any value for such a read. `--induct` accepts only addresses that always select a word. 
The same rules hold for the bits of a vector. With `logic [7:0] q` and a three-bit `i`, the index of `q[i + 1]` can be 8, and that read appears as `{"memory":"q","sample":3}`. In a selection such as `q[i + 1 +: 4]` only the bits outside the range are unknown, and a write to it changes only the bits inside. The checker works out the possible values of the index from its expression. `q[i[0] * 4 +: 4]`, `q[i % 8]` and `q[i]` always fit and need no such value.

### Q25. How much depth does `req |-> ##2 ack[*2]` need?

A request at sample 0 requires `ack` at samples 2 and 3. A low `ack` at sample 2 already fails at depth 3. Use depth 4 to observe both samples. The earliest hit of `cover property (@(posedge clk) req ##2 ack[*2]);` is at sample 3.

With a range, the check stays open until its last chance. `req |-> ##[1:3] ack` fails only after `ack` was low at samples 1, 2 and 3, so it needs depth 4 as well. At a smaller depth `BOUNDED_SAFE` says nothing about a late `ack`.

`req |-> ##[1:$] ack` allows any wait. However long `ack` stays low, it can still come later, so no counterexample has an end. A bounded check would always pass, and the checker rejects the assertion instead. Write the longest wait that the specification allows. Other questions about the time until `ack` do have such counterexamples:

| Assertion | It fails |
|---|---|
| `req \|=> busy until ack` | When `busy` falls before the first `ack` |
| `req ##1 (!ack)[*1:$] \|-> !req` | When a second request comes before `ack` |
| `not (req ##1 (!ack)[*0:$] ##1 cancel)` | When `cancel` comes before `ack` or with it |

A larger depth finds failures after a longer wait. The checker remembers what each attempt has seen so far, so such an assertion costs about the same at each sample.

### Q26. Why can a `STEP_SAT` path fail to reproduce after reset?

The step starts in an arbitrary state. Even the control in the shared `guard.sv` example admits `10 → 11` at K=1. No path can reach `10` after reset, and K=2 gives `ALL_UNSAT`. With `ESCAPE` defined, K=3 finds a base path through `00 → 01 → 11` and reports `BASE_FAILED` at sample 3.

If the first state of the path is unreachable, either increase K or state why it is unreachable. For the latter, write that fact as an assertion and check both together with a second `--k-induct`. In the FIFO of the handbook, the check of `full` and `empty` (`ap_flags`) gives `STEP_SAT` alone even at K=10. Together with `ap_count`, which ties `count` to the reference model, both pass. Do not use `assume` for it, because an assumption is never checked.

### Q27. When does `disable iff` cancel a check?

![A check of req |=> ack where req is 1 at sample 0 and ack is 0 at sample 1. Cancellation counts from just after the edge of sample 0 to just after the edge of sample 1. For an input rst: 1, always 0 gives FAILED. 2, 1 at sample 1 cancels. 3, 1 only from sample 2 gives FAILED. For a register r: 4, rising at the edge of sample 1 and seen as 1 at sample 2 cancels. 5, falling at the edge of sample 0 gives FAILED. Inputs change some time after an edge. Registers change right after it.](diagrams/disable-iff.svg)

Take `p: assert property (@(posedge clk) disable iff (rst) req |=> ack);` with a request at sample 0 and no `ack` at sample 1. The first and the last sample both count.

| `rst` | Verdict for this request |
|---|---|
| Low at samples 0 and 1 | `FAILED` at sample 1 |
| High at sample 0, 1 or both | Canceled |
| High only from sample 2 | `FAILED` at sample 1, because the check has already ended |

SystemVerilog watches the current value of `rst`, not only its value at the edges. A pulse between two edges also cancels the check in simulation. The checker adds such pulses only to asynchronous resets, as described in [Q28](#q28-how-does-the-checker-treat-an-asynchronous-reset), and cancels the check there too. Each other input keeps its sampled value until the circuit settles after the edge, then changes once before the next edge. For `assert` and `cover`, a pulse on such an input could only cancel more checks, so it cannot add a failure or a hit.

An assumption is different. Canceling it releases the inputs, so a pulse can allow a path that no other behavior shows. If an assumption spans several samples, each input in its `disable iff` can therefore have a pulse between two samples as well. With `assume property (@(posedge clk) disable iff (rst) req |=> req);` a request may go away after a pulse of `rst`, even if `rst` is 0 at every sample. The report then lists the pulse in `reset_pulses`. Write `disable iff (1'b0)` if the assumption should hold without exception.

A condition can need several signals, as in `rst && en`. If `rst` falls while `en` rises, the order of the two changes decides whether both are briefly high, and such a moment cancels a check as well. A condition such as `rst || flush` has no such dependence. For `assert` and `cover` over several samples, `rst && en` counts only once all signals have settled after a change. This gives the following results.

| Result | What it means for other orders of the changes |
|---|---|
| `BOUNDED_SAFE`, `NOT_REACHED` | The same in every order, because a short moment can only cancel more checks |
| `FAILED`, `COVERED` | The checker prefers a path on which no order can cancel the check |
| The same with `"may_be_canceled": true` | At this sample there is no such path. A simulator can cancel the check, and then a replay does not confirm it |

The same applies to a signal from `always_comb`, which can take other values while the block runs, and to a register that one edge assigns several times. An assumption over several samples cannot have such a condition, because a short moment could release the inputs.

The condition may also read registers. An attempt starts after the edge at its first sample, so a register counts there with its new value. From then on every value counts, up to the one after the edge at the last sample. With `disable iff (r)` and a register `r`, the request above gives:

| `r` in the trace | Verdict for this request |
|---|---|
| Low at sample 0, high at sample 1 | Canceled. The edge at sample 0 raises `r` |
| High at sample 0, low at samples 1 and 2 | `FAILED` at sample 1. The edge at sample 0 clears `r` before the attempt starts |
| Low at samples 0 and 1, high at sample 2 | Canceled. The edge at sample 1 raises `r` |

If the condition compares a register with `===` while an X [can still reach it](#q35-what-does-the-checker-do-with-1bx), each of these moments can give another result. The checker reports a failure if some choice of results does not cancel the attempt.

So `disable iff (!ready)` does not cancel an attempt at the edge that raises `ready`. A register `q` that `ready` holds in reset still has its reset value one sample later, and `disable iff (!ready) d |=> q` fails there. Write `disable iff (!ready) ready && d |=> q`. The standard uses current values in the condition, and kirimasim 0.7.1 agrees in every case above. Verilator 5.054 used the sampled value of `r` in our probes, so its verdicts can differ.

### Q28. How does the checker treat an asynchronous reset?

Take `always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else q <= d;`. The value of `q` at sample N depends on `rst` at two samples and between them.

| `rst` | `q` at sample N |
|---|---|
| High at sample N | 0, because the reset took effect before the edge |
| High at sample N−1, low at N | 0 |
| Low at both, with a pulse between the edges | 0 |
| Low at both, without a pulse | `d` at sample N−1 |

The first value of an input also counts as a change, so a reset that is high at sample 0 has already cleared `q`. The search covers the last two rows as alternatives. A pulse of zero width, where `rst` returns within the same time step, is not modeled.

![The waveform of always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else q <= d; with d always 1. A pulse of rst between samples 1 and 2 clears q at once. At sample 2 rst is 0 and q is 0. The pulse is not in the trace, so reset_pulses records it with before_sample 2. When rst rises before sample 3, q falls at once and is observed as 0 at samples 3 and 4. The observed values are 0, 0, 0, 1, 0 for rst and 1, 1, 0, 0, 0 for q.](diagrams/async-reset.svg)

`trace` holds only sampled values. If a goal cannot be reached this early without a pulse, the report lists the pulses separately, for example `"reset_pulses":[{"input":"rst","before_sample":1}]`. The [replay tool](../tools/replay.py) drives them.

The checker rejects a process with both asynchronous set and asynchronous reset. Suppose reset has priority. If set rises during reset and stays high, releasing reset leaves `q` at 0 because the release triggers no process. If set rises after the release, `q` becomes 1. Both histories have the same input levels just before the next clock. The [test](../tests/async_reset.py) runs both in kirimasim and also shows how the order of two register changes determines whether a reset pulses.

A register can drive the reset as well, as in this synchronizer.

```systemverilog
logic [1:0] sync;
always_ff @(posedge clk or negedge rst_n) if (!rst_n) sync <= 0; else sync <= {sync[0], 1'b1};
wire ready = sync[1];
always_ff @(posedge clk or negedge ready) if (!ready) q <= 0; else q <= d;
```

`q` is cleared in the same time step in which `ready` falls, whether after a clock edge or after `rst_n` falls between two edges. The edge that raises `ready` still clears `q`, because the process reads the old value. So `!ready |-> !q` holds at every sample. A register that is active only until another reset takes it back resets `q` too. A register cannot be part of a reset that changes it.

The reset may also combine several bits of inputs and registers, as in `wire clear_n = rst_n && !clear;` or in this multiplexer for a scan mode.

```systemverilog
wire core_rst_n = scan_mode ? scan_rst_n : rst_n;
always_ff @(posedge clk or negedge core_rst_n) if (!core_rst_n) q <= 0; else q <= d;
```

Here two signals together make the reset active, for example `scan_mode` at 1 and `scan_rst_n` at 0. The inputs can go through several combinations of values between two samples, so `q` can be cleared even if `core_rst_n` is 1 at every sample. The checker allows as many such moments as the resets of the design can tell apart. Each entry of `reset_pulses` then says in `moment` when the input changes, counted from 0 in each gap. Inputs without an entry have the same value as at the sample that follows, and entries with the same `moment` belong together. `[{"input":"a","before_sample":1,"moment":0},{"input":"b","before_sample":1,"moment":0}]` means that `a` and `b` both change for a moment before sample 1.

A reset can be one bit of a vector, as in `input logic [3:0] rst_n` with one bit for each block. The bits of an input then change independently of each other between two samples, and an entry of `reset_pulses` names one of them, counted from 0 at the right: `{"input":"rst_n","bit":2,"before_sample":1}`. `trace` still shows the vector as one signal.

The simulator does not always repeat such a result. If two inputs of the reset change together, it can see one of them first, and the reset is then active for a moment that the report does not have. It also starts the process if the reset turns from 0 to X, which can happen while the reset reads a register without a first value. The replay tool then says `replay not verified`.

A declaration such as `logic [1:0] sync = 0;` is not an edge. If only that makes the reset active, simulation leaves `q` at X until the first clock edge, or clears it if a wire lies between and the simulator evaluates it late enough. At sample 0 the checker then tries both values of `q`, and a failure that needs the other value may not replay. Give `q` its reset value as the initial value to rule this out.

As a result of the pulses, `assert property (@(posedge clk) n == 2 |=> n == 3);` fails for a counter `n` with this reset, even under `assume property (@(posedge clk) !rst);`. The assumption constrains only the samples. Write `disable iff (rst)` to cancel checks interrupted by a reset, including one seen only between edges.

`--k-induct` uses the same timing. With `n` starting at 0, the assertion with `disable iff (rst)` gives `ALL_UNSAT` at K=1. Without it, K=3 gives `BASE_FAILED` with a pulse before sample 3. The step may start in any state that agrees with the resets visible at its first frame. `reset_pulses` next to its `frames` counts `before_sample` from that frame.

### Q29. How do I read the invariant that `--find-invariant` reports?

Take two counters that always advance together, and an assertion about one bit of each.

```systemverilog
module twins(input logic clk, en);
  logic [1:0] a = 0, b = 0;
  always_ff @(posedge clk) if (en) begin
    a <= a + 1;
    b <= b + 1;
  end
  ap_same: assert property (@(posedge clk) a[1] == b[1]);
endmodule
```

The assertion does not imply itself one step later. From `a = 1` and `b = 0`, bit 1 is equal, but the next edge changes only `a[1]`. The design never reaches that state, and the invariant says why.

```bash
build/kirimasim-formal-native --find-invariant ap_same twins twins.sv out-twins
```

`invariant.json` lists `a == b`. The initial state satisfies this, every step keeps it, and it implies `ap_same`.

The checker guesses such relations from random legal paths and keeps those that hold initially and after every step. They have one of these forms, which `!v || ` or `v || ` can limit to one value of a one-bit register `v`.

| Form | Typical use |
| --- | --- |
| `a == b`, `a == b + 8'd1`, `a == 8'd5` | Copies, pipeline stages and registers that stay constant |
| `free + used == 6'd40` | Credits that move between two counters |
| `n <= 4'd8` | A counter that stops before its largest value |
| `n[2:0] == wp - rp` | The entry count of a FIFO |
| `3'(at - rp) < n`, `mem[at] == want` | An entry of a FIFO that the assertion follows, and its data |

If these are not enough, the search adds clauses over single bits, such as `!s[0] || !s[1]` for a one-hot register. Two clauses that mirror each other, such as `!a[1] || b[1]` and `a[1] || !b[1]`, mean that the bits are equal.

The names and bit indices are those of the source. You can therefore put each clause in parentheses, join them with `&&`, add the result as an assertion and check it like any other. In a hierarchical design the names contain instance paths such as `u.q[0]`, so put the assertion into the top module.

The order and choice of clauses can change with the design or the version of Z3. Another invariant can be just as valid, so do not compare them in a regression. Compare `status` instead.

A result of `INCONCLUSIVE` says nothing about the assertion. Allow more time, make counters and memories smaller with parameters, or name simpler facts as assertions and repeat the option for each of them.

### Q30. Why is the result `INCONCLUSIVE` although an invariant is listed?

Assumptions can contradict the design at a later sample. This counter runs freely, so no path continues after `n` reaches 11.

```systemverilog
module late(input logic clk);
  logic [3:0] n = 0;
  always_ff @(posedge clk) n <= n + 1;
  as_low: assume property (@(posedge clk) n != 12);
  ap_low: assert property (@(posedge clk) n < 12);
endmodule
```

`ap_low` holds in every legal state, but only because the assumption stops the design. `--find-invariant` follows the paths until they end and reports `INCONSISTENT` with `first_illegal` 12. `--k-induct` does the same once its base and all steps are `UNSAT`, and `--induct` once its three checks are.

With `if (en) n <= n + 1;` some paths end and others do not, because `en` can stay low. One endless path is enough for a proof that is not empty. `legal_paths` then shows two equal samples.

The checker follows paths for at most 256 samples. With `INCONCLUSIVE`, `bound_exhausted` in `legal_paths` means that by then the legal paths had neither all ended nor repeated a sample. Only signals that the assumptions depend on count, so a counter that no assumption reads does no harm. This happens with a wide free-running counter in an assumption, or with an assumption such as `data == n` that fixes a wide input. The invariant itself passed its checks. To settle the question, make the counter or the input narrower with a parameter, or prove the assumption as an assertion of the block that drives the input.

### Q31. What is left if I stop a run or it runs out of memory?

| How the run ends | Report | Exit status |
|---|---|---|
| `--total-timeout-s` or `--memory-limit-mb` is reached | Complete, with `total_timeout` or `memory_limit` | 4, or 1 if an assertion had already failed |
| Ctrl-C, `kill`, `timeout`, a closed terminal | Complete, with `interrupted` | The signal, as for any other program |
| `kill -9`, the out-of-memory killer, a crash | None | The signal |

Everything decided before the stop stays valid: a failure or a cover with its trace, and `checked_samples` for the rest. A check that was cut short is `INCONCLUSIVE`, never safe. If a failure had been found, `status` is `FAILED` even though `stop_reason` is `interrupted`.

Prefer the limits of the checker to those of the system. A run that the system kills leaves an output directory without `report.json`. To use both, let the checker stop first:

```bash
timeout 120 build/kirimasim-formal-native toggle 256 examples/toggle.sv out-limited \
  --total-timeout-s 100 --memory-limit-mb 2000
```

If a run reaches the memory limit, a smaller `DEPTH`, fewer goals in one run or a smaller memory in the design helps. After a stop the checker usually reacts within a few hundredths of a second. The slowest of 67 stops in the middle of heavy searches took 0.5 s.

## Using it on your own design

### Q32. How do I check a design that is split over several files?

The checker takes one file. Create a new file for the check and read the design into it with `` `include ``. The design files stay unchanged. The assertions can live in the module for the check, separate from the RTL.

```bash
exe=build/kirimasim-formal-native
work=$(mktemp -d)
mkdir "$work/rtl"
cat > "$work/rtl/counter.sv" <<'SV'
module counter #(parameter int W = 8) (
    input logic clk, rst, en, output logic [W-1:0] n);
  always_ff @(posedge clk) if (rst) n <= 0; else if (en) n <= n + 1;
endmodule
SV
cat > "$work/counter_formal.sv" <<'SV'
`include "rtl/counter.sv"
module counter_formal(input logic clk, rst, en);
  logic [3:0] n;
  counter #(.W(4)) u(.*);
  ap_hold: assert property (@(posedge clk) !rst && !en |=> $stable(n));
  cp_full: cover property (@(posedge clk) n == 4'd15);
endmodule
SV
"$exe" counter_formal 5 "$work/counter_formal.sv" "$work/out"
```

| Goal | How to write it |
|---|---|
| Add files | List more `` `include `` lines. Modules and packages can come in any order. Paths are relative to the file that contains the line. |
| Read all files of a project | List them all, with the test benches. Only what the module on the command line uses has to be [supported](supported-syntax.md), but every file has to be free of syntax errors. |
| Define a macro | There is no option like `-D`. Write `` `define FORMAL `` or similar before the `` `include ``. |
| Reduce widths and depths | Override parameters, as in `#(.W(4))`. The result then applies only to a design of that size. |
| Check an internal signal | Write its path in the assertion, such as `u.state`, or put the assertion into a module of its own and attach it with `bind`. |
| Use only some of the outputs | Connect every output to a signal of the same width. Declare a signal for unused outputs too. |

If slang reports `design element does not have a time scale defined but others in the design do`, write a `` `timescale 1ns/1ps `` before the first `` `include ``.

A file with only the top module stops with `slang rejected source`, because the child modules are missing.

### Q33. What can I change if a check is slow?

First use a report with `--details` to see which goals have a small `checked_samples`.

| Symptom | What to try |
|---|---|
| Much slower with each increase in depth | Use only the depth that you need. A FIFO in the benchmarks took about twice the work for each further sample. To cover every sample, [`--find-invariant`](unbounded-proofs.md) can be faster than a greater depth. |
| Many unrelated goals | Up to 32 unrelated groups need no change, since the checker [separates them itself](architecture.md#groups-of-goals). Split more of them over several runs. Eight runs took a quarter of the work for 256 independent counters. |
| Wide data or large memories | Check a version made smaller by parameters first. |
| `reason` is `query_timeout` | Raise `--query-timeout-ms`. The default is 3 s per query. |
| Slow from the ninth sample on at depths of 32 or more | Rewrite assumptions to one sample and goals to two samples at most. The shortcut that checks the rest at once needs this form for all assumptions and for the goals of the same group. Keep the state in between in a register. |

The [performance record](notes/performance-2026-12-24.md) has the measurements and their conditions.

### Q34. How do I use it in CI?

Accept only exit code 0 and set `--total-timeout-s`. Exit code 4 means undecided, so do not count it as a pass. The reference has a script and further advice under [use in scripts and CI](reference.md#use-in-scripts-and-ci).

### Q35. What does the checker do with `1'bx`?

In hardware an X is a don't-care. The circuit has some value there, and the source does not say which. The checker therefore lets every X bit have any value, and a new one at each sample.

```systemverilog
always_comb case (state)
  IDLE: grant = 2'b00;
  BUSY: grant = 2'b01;
  default: grant = 'x;
endcase

ap_onehot0: assert property (@(posedge clk) $onehot0(grant));
```

If `state` can never leave the two values, the X is never used and the assertion holds. If an error leads to `state == 2`, the assertion fails, because `grant` can then be `2'b11`:

```json
"unknown_reads":[{"literal":"arbiter.sv:12:20","sample":2}]
```

| Result | Meaning |
|---|---|
| `BOUNDED_SAFE` | Holds for all values of every X |
| A witness without `unknown_reads` | The path is the same whatever the X bits are. The checker looks for such a path first |
| A witness with `unknown_reads` | At this sample the goal, an assumption or a register in `trace` needs a certain value of the X at that line and column |

The [replay tool](../tools/replay.py) refuses a witness of the last kind, because simulation has an X there instead of the value. Look at how the design gets to that line.

- Simulation can hide such an error. With an X as its condition, `if` takes the `else` branch. The checker tries both.
- Simulation can also give X where the checker finds one result for all values, for example for `y < 6` with `3'b00x` in `y`. A cover at such a place has a witness without `unknown_reads`, but the simulator does not hit it.
- A parameter or a value of an enumeration can have X bits too, as in `localparam logic [1:0] NONE = 'x;`. Each place that reads it counts like a place with the literal, and `literal` in the report names that place. A constant such as `7'b1??0011` can also be an item of `casez`, where `?` matches either value.
- The value of `bit'(1'bx)` is 0 in simulation. For the checker it is any value as well, because the circuit has no X that it could turn into 0.
- `===` and `$isunknown` ask whether a value is X. The checker follows for each register whether simulation could still have an X there. A register without a first value starts that way, and a reset or an assignment of a known value ends it. As long as an operand can be X, the result of the comparison can be either value, and `comparison` in `unknown_reads` names the place if the evidence needs one of them. After that `===` is the same as `==`, and `$isunknown` is false. So `disable iff ((rst_n) !== 1'b1)` and `valid !== 1'bx` work without a first value for every register. The checker takes an X to spread at least as far as in simulation. It can therefore report a failure that simulation does not show, but it never leaves out a result that simulation can have. An item of `case` may have no X.
- An asynchronous reset may read such a comparison only if no X can reach it, as in `rst_n !== 1'b1` with an input. The checker finds the levels that make a reset active in advance, and for that it needs an exact result.
- In a proof with `--k-induct` a step can start where a register can still be X. The `frames` then have an entry such as `"$isunknown(q)": 1`. If the design never gets there, [assert `!$isunknown(q)` as well](unbounded-proofs.md#comparisons-with-x). `--find-invariant` finds such facts on its own, and `$isunknown(q)` can appear in the `invariant`. `--induct` accepts `===` and `$isunknown` only where no X can reach the operands while all inputs have values, or where no register, clock or property depends on the result.
- In a property an X is most likely a mistake, since `y != 1'bx` is never true in simulation. The checker rejects it there, except as an operand of `===` or `!==`.

### Q36. How does the checker treat several clocks?

It assumes nothing about them. Any clock can be faster, slower or late, can stop, and can have its edge at the same time as another one. A result therefore holds for every ratio and every phase.

![Waveforms of a design with the two clocks fast and slow, where always_ff @(posedge fast) p <= go; and always_ff @(posedge slow) got <= p;. Each time at which a clock rises is a sample. Only fast rises at samples 0, 2 and 4, both rise at sample 1 and only slow rises at sample 3. p changes only when fast rises and is 1 only at sample 1. got changes only when slow rises and is 1 at samples 2 and 3. The property @(posedge fast) p |=> got looks at sample 1 and at sample 2, where fast rises next. The values in the trace are 1, 1, 1, 0, 1 for fast and 0, 1, 0, 1, 0 for slow.](diagrams/several-clocks.svg)

| | One clock | Several clocks |
|---|---|---|
| Sample | An edge of the clock | A time at which at least one clock has an edge |
| Depth 20 | 20 edges | 20 such times, so a clock can have fewer edges |
| `\|=>`, `##1`, `$past` | The next or previous sample | The next or previous edge of the clock of the property |
| Clock in `trace` | Left out | 1 if the clock has an edge at the sample |

In the design of the figure a pulse of `p` can be lost, because `slow` may have no edge while `p` is 1.

```systemverilog
module pulse(input logic fast, slow, go);
  logic p = 0, got = 0;
  always_ff @(posedge fast) p <= go;
  always_ff @(posedge slow) got <= p;
  ap_got: assert property (@(posedge fast) p |=> got);
endmodule
```

The assertion fails at sample 2, and `slow` is 0 in the whole trace:

```json
"trace":[{"fast":1,"go":1,"slow":0,"got":0,"p":0},
         {"fast":1,"go":0,"slow":0,"got":0,"p":1},
         {"fast":1,"go":0,"slow":0,"got":0,"p":0}]
```

If the periods of the clocks are known, [give them with `--period`](#q44-how-do-i-give-the-checker-the-periods-of-the-clocks). Any other relation can be an assumption. A counter for each clock is enough. Here `slow` has an edge at least once in four edges of `fast`:

```systemverilog
logic [2:0] now = 0, last = 0;
always_ff @(posedge fast) now <= now + 1;
always_ff @(posedge slow) last <= now;
slow_enough: assume property (@(posedge fast) 3'(now - last) < 4);
```

- For a property about signals of both sides, take the clock at whose edges it should be checked. It reads the signals of the other side as they are at that time.
- To check that an asynchronous FIFO keeps the order of its data, let a free input choose one word and follow only that word. `--find-invariant` can prove such a property for every relation of the clocks.
- **The checker does not model metastability.** A register that samples a changing signal takes the old or the new value, but no other. The bits of a bus do not arrive at different times either. Check with a CDC tool that each crossing has a synchronizer.
- If the checker rejects the logic that makes a clock, make this clock an input of the top. The check then covers more behavior than the design has, so an assertion that holds is right for the real design too. [Gated clocks](#q37-how-does-the-checker-treat-a-gated-clock), [clocks from registers](#q42-how-does-the-checker-treat-a-clock-that-a-register-makes), [clocks that an input selects](#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects) and [circuits that switch between clocks](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs) work without that.

### Q37. How does the checker treat a gated clock?

It reads the usual gate with a latch as it is, also in a module of its own. The latch is open while the clock is 0, so its output cannot change while the clock is 1. The gated clock then has an edge exactly at those edges of the clock at which the enable is 1.

![Waveforms of four cycles of the clock clk. en rises in the middle of the high phase of the first cycle and falls in the middle of the high phase of the third one. clk & en has an additional rising edge in the middle of the first cycle, and its pulse in the third cycle ends early. The latch held passes en on only while clk is 0. So it becomes 1 when clk falls in the first cycle and stays 1 until clk falls in the third cycle. g = clk & held rises only with clk in the second and third cycle. q flips at each rising edge of g and is 1 at sample 2 and 0 at sample 3. The values at samples 0 to 3 are 0, 1, 1, 0 for en and 0, 0, 1, 0 for q.](diagrams/gated-clock.svg)

```systemverilog
module gate(input logic clk, en, output logic g);
  logic held;
  always_latch if (!clk) held = en;
  assign g = clk & held;
endmodule

module m(input logic clk, en);
  logic g, q = 0;
  gate u(.clk, .en, .g);
  always_ff @(posedge g) q <= !q;
  ap_hold: assert property (@(posedge clk) !en |=> $stable(q));
  ap_flip: assert property (@(posedge g) 1 |=> q != $past(q));
endmodule
```

Both assertions hold. `clk` is still the only clock of the design, so each sample is one of its edges, and the report looks as usual. `ap_hold` checks every sample. `ap_flip` counts only the edges of `g`, so any number of samples can lie between its two checks.

| Form | Accepted |
|---|---|
| `always_latch if (!clk) held = en;`, also with `always @*` or `always @(clk or en)`, with `clk == 1'b0` or with `<=` | Yes |
| `always @(held) on <= held;` between the latch and the gate | Yes |
| Several enables, a gate behind another one, an inverter | Yes |
| `assign g = clk \| held;` for the falling edge, with `if (clk)` in the latch | Yes |
| `assign g = clk & en;` with a register `en` that changes at `negedge clk` | Yes |
| `@(negedge g)` or `@(edge g)` for `assign g = clk & held;` | Yes, with both edges of `clk` |
| `assign g = clk & en;` with any other `en` and without a latch | No |
| `gate u(.clk, .en(en[i]), .g(bank[i]));` with `@(posedge bank[i])`, or `assign bank = {4{clk}} & held;` | Yes |
| A gate behind [a clock from a register](#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) | Yes |
| A gate in front of [a multiplexer](#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects) or behind it | Yes, with `--stable` for the signal that selects |

- **Why a gate without a latch is rejected.** If `en` changes while `clk` is 1, `g` has an edge in the middle of the cycle, as in the third row of the figure. Registers then change at a time that is no sample. If something outside the design prevents this, write `always_ff @(posedge clk) if (en)` for the check.
- **The end of a pulse.** `g` falls together with `clk`, but only if the gate has let this pulse through. If something in the design uses this edge, both edges of `clk` count and a cycle takes two samples, as in [Q38](#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock). `clk` can be 1 at the start, before the latch was ever open. A witness that needs a certain value of the latch then names it under `held` in `unknown_reads`.
- A reset of the register `en` can end a pulse between two samples. Processes at `negedge g` then need the same reset, and properties at this edge need it in their `disable iff`.
- At the edges of its clock, a latch has the value that its input had just before. Processes and properties of this clock and of clocks gated from it can read it. A `disable iff` or another clock would see it closed too, so there it is rejected.
- A vector can hold a gated clock for each part of a design. Each bit is then a clock of its own, but nothing can read the vector as data. Without `[i]`, an event on a vector is rejected.
- `--antecedents` and `--induct` do not work with a property at the edges of a gated clock. With `@(posedge clk)` they do.
- With `--k-induct`, `K` counts samples and not the edges of the gated clock.

### Q38. How does the checker treat a design that uses both edges of one clock?

Every edge is a sample, whether the clock rises or falls. The two kinds of edges take turns, and either one can come first. Nothing else is assumed, so an input can change between any two edges.

![Waveforms of a design with always_ff @(posedge clk) p <= d; and always_ff @(negedge clk) n <= p;. Every edge of clk is a sample. clk rises at samples 0, 2 and 4 and falls at samples 1 and 3. d is 1 at sample 0 and 0 afterwards. p changes only when clk rises and is 1 at samples 1 and 2. n changes only when clk falls and is 1 at samples 2 and 3. The property @(posedge clk) d |=> n looks at sample 0 and at sample 2, the next rising edge. The values in the trace are 1, 0, 1, 0, 1 for posedge clk and 0, 1, 0, 1, 0 for negedge clk.](diagrams/both-edges.svg)

```systemverilog
module half(input logic clk, d);
  logic p = 0, n = 0;
  always_ff @(posedge clk) p <= d;
  always_ff @(negedge clk) n <= p;
  ap_half: assert property (@(posedge clk) d |=> n);
endmodule
```

The assertion holds, because `n` takes the value of `p` half a cycle after `p` has taken that of `d`.

| | One edge | Both edges |
|---|---|---|
| Depth 20 | 20 cycles | 10 cycles |
| `K` with `--k-induct` | Cycles | Half cycles |
| `\|=>`, `##1`, `$past` | The next or previous sample | The next or previous edge of the same kind, two samples away. In a property at both edges, the next or previous sample |
| Clock in `trace` | Left out | `posedge clk` and `negedge clk`. Each is 1 at the samples with this edge |

- One process can also use both edges, with `@(posedge clk or negedge clk)` or `@(edge clk)`, and with an asynchronous reset as well. It runs at every sample. Only such a process can read its own clock, so `if (clk)` tells the edges apart.
- A property at both edges, such as `@(edge clk) 1 |=> q == $past(d)`, looks at every sample. A property that changes from one kind of event to another is rejected.
- A property reads the registers of the other edge as they are at its own edge. In the example, `@(posedge clk)` sees the `n` of half a cycle before.
- In an invariant of `--find-invariant`, `clk` is the level just before the sample. It is 0 at a rising edge and 1 at a falling one, like the sampled value of `clk` in SystemVerilog.
- The same limits apply as with [several clocks](#q36-how-does-the-checker-treat-several-clocks). For example, `--induct` and `--antecedents` do not work, and `$past` works only in concurrent properties.
- kirimasim 0.7.1 has no concurrent properties at a falling edge or at both edges. To replay a design with some, leave them out of a copy of the source. Those at the rising edge can be replayed, also if processes use both edges.

### Q39. How does the checker treat delays such as `q <= #1 d`?

It ignores how long they are. The assumption is that every delay is over before anything else happens, that is before an input changes or a clock has its next edge. A delay then moves a change but alters no value that a sample sees. This fits the usual `#1`, which only makes waveforms easier to read. A delay that is longer than the clock period would behave differently in simulation, and the checker does not notice that.

```systemverilog
module stage(input logic clk, rst_n, d, output logic q);
  wire #1 next = d;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) q <= #1 0;
    else        q <= #1 next;
  ap_next: assert property (@(posedge clk) disable iff (!rst_n) d |=> q);
endmodule
```

The verdicts are those of the same design without delays, and the report has the entry `"delays":"ignored"`. A few designs are rejected, because the order of two changes would matter there:

| Example | Message | What to do |
|---|---|---|
| `q <= #2 d; if (s) q <= #1 0;` | `an earlier assignment with a longer delay would win: q` | Use the same delay for both. In simulation the first assignment arrives last |
| `if (p) q <= 0; else q <= #1 d;` with a register `p` as the asynchronous reset | `a reset from a register needs a delay as long as that of other assignments: q` | `q <= #1 0;`. Otherwise `q` is reset first and takes the value `d` afterwards |
| The same with `q <= #1 0;`, if `q` is the reset of other registers | `a register with a delay cannot pass on a reset from a register: q` | Leave out the delays of `q` |
| `wire #1 r = !rst_n;` with `@(posedge r)` | `asynchronous reset cannot come through a net with a delay: r` | Leave out the delay of `r` |
| `disable iff (q)` with `q <= #1 d;` | `disable iff cannot read a signal with a delay: q` | Leave out the delay of `q`, or use another signal |
| `q <= #n d;` with a signal `n` | `expected a constant delay` | A number or a parameter |

- A delay with several values, such as `#(1, 2)` or `#(1:2:3)`, is ignored as well.
- Clocks cannot go through a net with a delay.
- The replay tool takes a clock period of 10,000 ns for such a design. kirimasim 0.7.1 does not run a delay inside `always_ff`. Write `always` in a copy of the source for the replay.

### Q40. How does the checker treat two processes that assign the same register or memory?

Both can run at the same edge, for example the two ports of a dual-port RAM. If they then assign the same bits, the order of the processes decides which value stays. The standard leaves this order open, and simulators choose different ones. The checker therefore tries both at every edge. A verdict such as `BOUNDED_SAFE` holds for either order.

```systemverilog
module dual(input logic clk, input logic [1:0] we, input logic [3:0] i, j,
            input logic [7:0] d, e, output logic [7:0] q);
  logic [7:0] mem [16];
  always @(posedge clk) if (we[0]) mem[i] <= d;
  always @(posedge clk) begin
    if (we[1]) mem[j] <= e;
    q <= mem[j];
  end
  ap_kept: assert property (@(posedge clk) we[0] |=> mem[$past(i)] == $past(d));
endmodule
```

`ap_kept` fails if both ports write to one address and the second process is the last one. The report then says which process has to be the last one, with its file, line and column:

```json
"unknown_reads":[{"last_writer":"dual.sv:5:3","sample":0}]
```

If the ports never write to one address in the real system, state that as an assumption, such as `assume property (@(posedge clk) !(&we && i == j));`. For processes with different clocks the order counts only where both clocks have an edge at the same time.

- Each process runs without interruption, as in every simulator that we know. If two processes assign both `q` and `r`, the values of both come from the same process.
- Both processes must use `always`. The standard forbids a second process for a register of `always_ff`, and the checker reports `multiple drivers for q`.
- At most two processes may assign one register or one memory. With three, some orders would be missing: `more than two processes assign q`.
- Such a register can have no asynchronous reset and no delay.
- The replay tool stops at evidence with `last_writer`, because the simulator chooses the order itself. `--induct` rejects these designs. `--k-induct` and `--find-invariant` accept them.

### Q41. How do I check something for any entry or any value?

Follow one entry and leave open which one. A common way to write this is a signal without a driver, together with an assumption that keeps its value. The assertion then has to hold for every choice.

```systemverilog
module store_checks(input logic clk, we, input logic [3:0] wa, ra,
                    input logic [7:0] d, q);
  logic [3:0] pick;
  logic [7:0] last = 0;
  same: assume property (@(posedge clk) ##1 $stable(pick));
  always_ff @(posedge clk) if (we && wa == pick) last <= d;
  read: assert property (@(posedge clk) ra == pick |-> q == last);
endmodule

module store(input logic clk, we, input logic [3:0] wa, ra,
             input logic [7:0] d, output logic [7:0] q);
  logic [7:0] mem [16] = '{default: 0};
  always_ff @(posedge clk) if (we) mem[wa] <= d;
  assign q = mem[ra];
  store_checks checks(.*);
endmodule
```

`last` remembers what the last write to the entry `pick` stored there, and `read` compares each read of this entry with it. This covers all 16 entries with one register of 8 bits.

In most designs a signal without a driver is a mistake, so the checker rejects `pick` at first:

```text
invalid or unsupported: undriven signal: checks.pick (store.sv:3:15)
```

If the driver is missing on purpose, give the name to `--free`:

```bash
build/kirimasim-formal-native --free checks.pick store 10 store.sv out
```

This prints `BOUNDED_SAFE`. The report has `"free":["checks.pick"]`, so a reader can see what was left open.

- Without `same` the signal can have another value at every sample, like an input. `read` then fails, because `last` would belong to another entry.
- Name each signal, exactly as the message does. An option for all of them at once would also hide the ones that you forgot to connect.
- If only some bits of a signal have no driver, the message names these, for example `w[7:5]`, the member `s.a` or the element `t[1]`. Give the same name to `--free`, in quotes because of the shell: `--free 'w[7:5]'`. The other bits keep their driver.
- The message appears only if a register, a clock or a property depends on these bits. A vector may carry them along. After `assign v = w;` the design can still use `v[4:0]`. A sum or a comparison of the whole vector needs all bits.
- A signal with a driver, an input or a register is rejected with `--free expects a signal without a driver, not q`. This includes a signal with an initial value, such as `logic f = 0;`. An array without any driver is named as a whole and can have up to 256 words. A clock has to be an input of the top.
- If the value never changes, as here, `--stable checks.pick` also works. It replaces `--free` and the assumption `same`. See [Q43](#hold-a-signal-inside-the-design).
- The option works in all checks. Here `--find-invariant checks.read` proves the assertion for any number of samples.
- The [replay tool](../tools/replay.py) drives these signals from the testbench. In a plain simulation they are X or Z.

### Q42. How does the checker treat a clock that a register makes?

It reads a clock such as `div` below as it is. Each sample is still an edge of `clk`, and `div` has an edge wherever the register changes to 1. One question remains. The edge of `clk` that makes `div` rise can change other registers too, and the process at `div` may read them before or after that.

![Waveforms of a design with always_ff @(posedge clk) begin div <= !div; n <= n + 1; end and always_ff @(posedge div) q <= n;. clk rises at samples 0 to 4. div rises just after samples 0, 2 and 4 and falls just after samples 1 and 3. The values of n at samples 0 to 4 are 0, 1, 2, 3 and 4. In simulation q takes the new value of n, so it is 0 at sample 0, 1 at samples 1 and 2 and 3 at samples 3 and 4. With a balanced clock tree q takes the old value, so it is 0 up to sample 2 and 2 at samples 3 and 4.](diagrams/divided-clock.svg)

```systemverilog
module half(input logic clk);
  logic div = 0;
  logic [3:0] n = 0, q = 0;
  always_ff @(posedge clk) begin
    div <= !div;
    n <= n + 1;
  end
  always_ff @(posedge div) q <= n;
  ap_new: assert property (@(posedge div) 1 |=> q == 4'($past(n) + 1));
  ap_old: assert property (@(posedge div) 1 |=> q == $past(n));
endmodule
```

Both answers occur in practice, so the checker tries both. An assertion that holds is right in either case. Here both assertions fail at sample 2.

| What the process at `div` reads | In simulation | Hardware with a balanced clock tree |
|---|---|---|
| A register of `clk`, such as `n` | The new value | The old value |
| The same register behind a wire, a block or a port | Either one, because simulators differ | The old value |
| An input | The value at the sample | The value at the sample |

The report says what the evidence depends on:

| Entry beside `trace` | Meaning |
|---|---|
| Nothing | A simulator can show this path. `ap_old` is such a case |
| `"balanced_clocks":true` | Only the hardware in the last column has this path, as for `ap_new` |
| `"unknown_reads":[{"read_before_change":"w","sample":0}]` | After this sample a process has to read the wire `w` before it changes. With `read_after_change` it has to be the other way around |

A design can avoid the question. If `n` only changes when `div` falls, every process at `div` finds the same value in both cases. With this change `q == $past(n)` holds, and `--find-invariant` proves it for any number of samples:

```systemverilog
always_ff @(posedge clk) begin
  div <= !div;
  if (div) n <= n + 1;
end
```

- One bit of a counter works too, and so do both edges, a gate behind the register and a register that is a clock of the next one. What several registers back has changed counts as new in simulation.
- Properties read the values from before the edge of `clk`, as everywhere in SystemVerilog.
- The clock needs one process that assigns it with `<=`. An assignment such as `d <= 0; if (x) d <= 1;` is rejected, because the clock could have a pulse there.
- An asynchronous reset may set the clock to the level after its edge only if every process at this edge has the same reset and every property there has it in its `disable iff`. Such a property cannot read a sample from before the start of an attempt. `$past(d)` in its first term does this, but `a |=> q == $past(d)` does not. A first value has to be the level before the edge, or the event has to name the register itself and not a wire behind it.
- Either no assignment to a register has a delay or all of them have the same one.
- The depth and `K` count the edges of `clk`. `--induct` and `--antecedents` work with properties at `clk`, but not at `div`.
- An invariant can contain `balanced_clocks`. It is 1 for the last column of the first table and 0 for simulation, and it never changes.
- The [replay tool](../tools/replay.py) replays paths without one of these entries. For the others it says why it cannot, because a simulator chooses the order itself.
- A clock behind a multiplexer works if [its select input keeps one value](#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects).

### Q43. How does the checker treat a clock that a multiplexer selects?

A multiplexer can make an edge of its own. If `test` changes in the design below while `clk` and `half` differ, `g` changes at that moment, which is no sample. The checker therefore needs to know that `test` never changes. The option `--stable` says so.

![Waveforms of a design with always_ff @(posedge clk) half <= !half; assign g = test ? clk : half; and always_ff @(posedge g) n <= n + 1;. clk rises at samples 0 to 4. half rises just after samples 0, 2 and 4 and falls just after samples 1 and 3. If test is 0 for the whole run, g is half, and the values of n at samples 0 to 4 are 0, 1, 1, 2 and 2. If test is 1 for the whole run, g is clk, and the values of n are 0, 1, 2, 3 and 4.](diagrams/selected-clock.svg)

```systemverilog
module top(input logic clk, test);
  logic half = 0, g;
  logic [2:0] n = 0;
  always_ff @(posedge clk) half <= !half;
  assign g = test ? clk : half;
  always_ff @(posedge g) n <= n + 1;
  ap_test: assert property (@(posedge clk) test |=> n == 3'($past(n) + 1));
  ap_half: assert property (@(posedge clk) !test ##2 1 |-> n == 3'($past(n, 2) + 1));
  ap_same: assert property (@(posedge clk) 1 |=> n != $past(n));
endmodule
```

```bash
build/kirimasim-formal-native --stable test top 10 top.sv out
```

The option does not choose the value. The checker follows both runs, so `ap_test` and `ap_half` are checked for the value that they are about, and both hold. `ap_same` fails at sample 2, and `test` is 0 in its `trace`. The report has `"stable":["test"]`, because the verdict does not cover a design in which `test` changes while it runs.

| Form | Accepted |
|---|---|
| `assign g = test ? clk : half;`, `(clk & test) \| (half & ~test)`, `ck[sel]`, also as a cell | Yes, with `--stable` for the signal that selects |
| `assign g = clk ^ invert;`, `clk & on`, `clk \| off` | Yes, with `--stable` for the other signal |
| A constant that selects, such as `.test(1'b0)` or a parameter | Yes, without the option |
| The same if a register or a wire inside the design selects | Yes, [with `--stable` for this signal](#hold-a-signal-inside-the-design) |
| A signal that selects and can change while the design runs | No, but a circuit that [switches without short pulses](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs) works |
| A multiplexer in `always_comb` or in a function | No |

- Gates and dividers work in front of the multiplexer and behind it. The latch of a gate has to follow the same clock as the gate for every value of the input.
- An assumption such as `$stable(test)` is not enough. It only speaks about the samples, and the input could still change and return between two of them.
- To look at one value only, add an assumption such as `assume property (@(posedge clk) !test)`.
- The option also helps without such a clock, for example for a configuration input. All checks can use it. The input then belongs to the state, so an invariant can read it, and a reset that never changes has no pulses.
- Up to 8 bits of these signals may select clocks, and they may lead to up to 16 different sets of clocks.
- [Q46](#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs) describes circuits that switch between clocks while they run.

#### Hold a signal inside the design

In larger designs a configuration register often selects the clock. In the design above, replace the input `test` by the register `fast`:

```systemverilog
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) fast <= 0; else if (we) fast <= d;
  assign g = fast ? clk : half;
```

The message then names what `--stable` can hold:

```text
invalid or unsupported: expected an input of the top module as a clock: g; --stable can hold what selects it: fast (top.sv:8:15)
```

With `--stable fast` the register keeps one value for the whole run, as with `force` in a testbench. The check covers both values. What assigns `fast` in the design no longer has any influence.

- The verdict is about each fixed setting. It says nothing about a change of the setting, and not whether the design ever reaches it. A trace can have a setting that your reset or your software excludes. An assumption can leave it out.
- The option takes a whole signal with its path, such as `u_cfg.mode`. It can be a register, a wire, a port of an instance or a signal without a driver. Clocks, memories and nets with several drivers cannot be held. What drives the signal still has to be in the supported syntax.
- If an input of the top alone decides the selection, the message names this input. Holding the input leaves the logic behind it as it is, so prefer it.
- A gate without a latch, such as `clk & en`, still gives `expected a latch that holds the enable of the gated clock`, because an `en` that changes at the wrong time makes a short pulse in the hardware too. If `en` never changes while the clock runs, `--stable en` accepts the gate.
- The [replay tool](../README.md#view-and-replay-a-witness) uses `force` for such a signal. kirimasim 0.7.1 cannot do this for a net at a port. Hold the variable behind it instead.

### Q44. How do I give the checker the periods of the clocks?

With the option `--period`. Without it [every order of the edges is possible](#q36-how-does-the-checker-treat-several-clocks), so a counterexample can have an order that never happens in the real design. With it the checker leaves out these orders.

![Waveforms on a time axis for --period fast=10 --period slow=7 with always_ff @(posedge fast) p <= go; and always_ff @(posedge slow) if (p) got <= 1;. fast rises at the times 0, 10, 20 and 30, and slow at 4, 11, 18, 25 and 32. These nine times are samples 0 to 8. p is 1 from just after 10 to just after 20. slow rises at 11 while p is 1, so got is 1 from then on. slow could also start at any other time, but it rises at least once in each cycle of fast.](diagrams/clock-periods.svg)

```systemverilog
module pulse(input logic fast, slow, go);
  logic p = 0, got = 0;
  always_ff @(posedge fast) p <= go;
  always_ff @(posedge slow) if (p) got <= 1;
  ap_got: assert property (@(posedge fast) p |=> got);
endmodule
```

```bash
build/kirimasim-formal-native --period fast=10 --period slow=7 pulse 20 pulse.sv out
```

Without the option `ap_got` fails at sample 2, because `slow` may have no edge at all. With these periods the result is `BOUNDED_SAFE`, and `--find-invariant ap_got` proves the assertion for runs of any length. With `slow=12` it fails at sample 3, where a pulse of `p` lies between two edges of `slow`.

| Option | Meaning |
|---|---|
| `--period fast=10 --period slow=7` | The rising edges of `fast` are 10 apart and those of `slow` 7. The distance between the two clocks is open |
| `--period fast=10@0 --period slow=5@2` | The distance is known as well. `fast` rises at the time 0 and `slow` at 2, so `slow` also rises at 7, 12 and so on |
| No period for a clock | It can have an edge at any time, as without the option |

- **The ratio is exact.** Clocks from one source have such a ratio. Two oscillators do not, even if both should have the same frequency. Leave out the period of such a clock, because the verdict says nothing about a design with another ratio. The report lists the periods in `periods`.
- Only the ratio counts, so take any unit in which all periods are whole numbers up to 1,000,000. For 6.4 ns and 8 ns write 64 and 80.
- Without a phase the checker tries every distance between two clocks, also edges at the same time and distances that are no whole numbers.
- The run can start at any place in the order of the edges. A phase only tells how the clocks lie to each other, not which edge comes first in the run.
- A phase is the time of a rising edge. A falling edge is in the middle between two rising ones. This matters only if the design uses falling edges.
- At least two clocks need a period, and they must be inputs of the top. Write their names as in `clocks` of the report, such as `ck[1]` or `bus.clk`. Gated clocks and clocks from registers follow from them.
- The depth still counts samples. With the periods 100 and 1, one cycle of the slow clock takes at least 100 of them.

### Q45. What if a block does not assign a signal on every path?

Such a signal keeps its value, so the block describes a latch. This is common in older read ports of a bus:

~~~systemverilog
module read_port(input logic clk, sel, write, addr, input logic [7:0] ctrl, count,
                 output logic [7:0] rdata);
  always @(sel or write or addr or ctrl or count)
    if (sel && !write)
      case (addr)
        1'b0: rdata = ctrl;
        1'b1: rdata = count;
      endcase
  ap_read: assert property (@(posedge clk) sel && !write && !addr |-> rdata == ctrl);
  ap_idle: assert property (@(posedge clk) !sel |-> rdata == 0);
endmodule
~~~

While `sel` is 0, `rdata` holds something from before. It can be the value of the last access, but also one that the inputs had for a moment between two edges of the clock. The checker therefore takes **any value** while the latch is closed. `ap_read` is `BOUNDED_SAFE`. `ap_idle` is `FAILED` at sample 0, and the report names the signal:

```json
"unknown_reads":[{"held":"rdata","sample":0}]
```

| Result | Meaning |
|---|---|
| `BOUNDED_SAFE`, `INVARIANT_FOUND` or `ALL_UNSAT` | The property does not depend on what the latch holds. The result is right for the real latch as well |
| A witness without `held` | The path is the same whatever the latch holds. The checker looks for such a path first |
| A witness with `held` | At this sample the path needs a certain value in the closed latch. The real latch may not be able to have it, so check that yourself. The replay tool refuses such a witness |

- This holds for `always @*`, an event list, `always_latch` and `always_comb`, and for each bit on its own. After `y[1:0] = d` on some path only these two bits can be held.
- If the property needs what the latch holds, use a register instead, or assign a default first, as in `rdata = 0;` at the beginning of the block.
- An asynchronous reset, a `disable iff` and the enable of a gated clock cannot read a held value, because they also react between two samples. If the design has a clock from a register, the latch needs `=` and not `<=`.
- A latch that a clock opens, as in a gating cell, is no open value. [Q37](#q37-how-does-the-checker-treat-a-gated-clock) describes it.

An `always_comb` promises a value on every path, so a missing one is often a mistake. The simulator makes a latch of it all the same, and so does the checker. In addition, the report lists the signal with the place of the block. With `always_comb` in the example above it has:

```json
"incomplete":{"rdata":"read_port.sv:3:3"}
```

The list does not change the verdict. It only looks at the text and not at whether the path can ever be taken. For example, a `case` without a `default` over an enumeration with three values in two bits is in the list, even if the fourth value never occurs. To get a signal off the list, assign a default at the beginning of the block.

### Q46. How does the checker treat a circuit that switches between clocks while it runs?

It reads the usual circuit as it is. A multiplexer alone can make a short pulse when `sel` changes. Such a circuit therefore has an enable for each clock, which changes only while this clock is low. Each clock waits until the other one is off.

![Waveforms of the two clocks c0 and c1, which are independent of each other, and of sel, which rises while c0 is low and c1 is high. sel ? c1 : c0 has an additional short pulse from there until c1 falls. The register e0 falls when c0 falls the next time. Only then e1 rises, at the next falling edge of c1. g = (c0 & e0) | (c1 & e1) has two whole pulses of c0, then stays low for a while and goes on with whole pulses of c1.](diagrams/switched-clock.svg)

```systemverilog
module top(input logic c0, c1, sel);
  logic e0 = 1, e1 = 0, g;
  logic [2:0] n = 0;
  always_ff @(negedge c0) e0 <= !sel && !e1;
  always_ff @(negedge c1) e1 <= sel && !e0;
  assign g = (c0 & e0) | (c1 & e1);
  always_ff @(posedge g) n <= n + 1;
  ap_one: assert property (@(posedge g) !(e0 && e1));
  ap_count: assert property (@(posedge g) 1 |=> n == 3'($past(n) + 1));
  cp_switch: cover property (@(posedge g) e0 ##[1:3] e1);
endmodule
```

Both assertions hold, and `--find-invariant` proves them for any number of samples. `cp_switch` is reached at sample 3. `sel` can change at any time, so it needs no `--stable`.

| Form | Accepted |
|---|---|
| `(c0 & e0) \| (c1 & e1)`, `~(~(c0 & e0) & ~(c1 & e1))`, `\|(ck & en)` for any number of clocks | Yes |
| An enable from registers at the other edge of its clock, as above, also as `c0 & e0` alone | Yes |
| An enable from a latch or a gating cell, as in [Q37](#q37-how-does-the-checker-treat-a-gated-clock) | Yes |
| Dividers and gates in front of the switch or behind it | Yes, but no gate between two places where clocks come together, and none behind the switch if one of its clocks comes from a register |
| An enable from registers at the same edge, `sel ? c1 : c0` with a register `sel` | No, because the clock really can have a short pulse |
| `@(negedge g)` in this example | No, only the edge at which a pulse begins |
| The same logic in `always_comb` or in a function | No |

**The checker also finds switches that do not work.** A common variant has one more register for each side:

```systemverilog
always_ff @(posedge c0) a0 <= !sel && !e1;
always_ff @(negedge c0) e0 <= a0;
always_ff @(posedge c1) a1 <= sel && !e0;
always_ff @(negedge c1) e1 <= a1;
```

Now `ap_one` fails at sample 5. `sel` changes back after `a0` has read it and before `a1` does, so both enables become 1. If the rest of the design keeps `sel` for long enough, say so with an assumption.

If one clock ends a pulse exactly when the other one begins its own, `g` may have an edge there or stay high. The checker follows both cases. It prefers evidence that does not depend on this, and otherwise the report shows it:

| Entry beside `trace` | Meaning |
|---|---|
| `"unknown_reads":[{"glitch":"g","sample":4}]` | At this sample the evidence needs an edge of `g` between the two pulses |
| `"unknown_reads":[{"no_glitch":"g","sample":4}]` | It needs `g` without an edge there |
| `"high_clocks":["c0"]` | `c0` has no edge in the whole trace and is high. This can keep `g` high |

- If one of the clocks comes from a register, evidence with `balanced_clocks` can assume that the pulse of this register ends at any edge of another source. This only matters if two enables are 1 at the same time.
- The checker needs both edges of these clocks, so each cycle takes two samples. Double the depth. [Q38](#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock) explains this.
- An asynchronous reset that turns an enable on makes an edge if its clock is high at this moment. Every process at `g` then needs the same reset, and every property at `g` needs it in its `disable iff`. Such a property cannot read a sample from before the start of an attempt. `$past(d)` or `$rose(d)` in its first term do this, but `a |=> q == $past(d)` does not.
- The [replay tool](../tools/replay.py) confirms evidence without `glitch` and `no_glitch`. The two entries depend on the order inside a simulator.
- [The checker does not model metastability](#q36-how-does-the-checker-treat-several-clocks). Registers that take `sel` and the other enable to a new clock need synchronizers in a real circuit.

### Q47. When does the checker report a combinational cycle?

When a bit depends on itself without a register in between. It is fine if a signal depends on itself only through different bits.

```systemverilog
module top(input logic clk, en, d);
  wire [3:0] y;
  assign y = {y[2:0] & {3{en}}, d};
  ap_chain: assert property (@(posedge clk) y == {{3{d && en}}, d});
endmodule
```

`y` reads itself here, but each bit needs only the bit to its right. The assertion holds. Real designs have such paths too, for example when two modules exchange a structure in each direction, and the `ready` of one depends on the `valid` of the other.

The operators decide which bits count.

| Expression | What each bit of the result depends on |
|---|---|
| `~a`, `a & b`, `a \| b`, `a ^ b` | The bits at the same place |
| `{a, b}`, `a[3:1]`, `a << 2`, a change of the width | The bit that comes to this place |
| `c ? a : b`, assignments under `if` and `case` | The bits at the same place and all bits of the condition. If the condition is constant, only the branch that it takes |
| `a + b`, `a == b`, `\|a`, `a[i]`, `a << i`, reading a memory | All bits of all operands |

- **Why a sum depends on all bits.** At the start of a simulation every signal is X, and one X in an operand makes the whole sum X. So `assign y = {y[2:0], a} + 4'd1;` stays X forever, although an adder of gates would settle. The checker reports `combinational cycle through y[2]`.
- **Paths that are never active together count too.** With `assign v = c ? w : a;` and `assign w = c ? b : v;` no value of `c` closes the loop. But as long as `c` is X, both signals stay X. Compute each result from `a` and `b` instead.
- **How to resolve a cycle.** The message names one bit on it. Follow what this bit reads. If a sum, a comparison or a variable index on the way reads a whole vector although only some of its bits matter, name just these bits there.
- A simulator can fail to settle although the checker accepts the design. That happens where [two blocks read each other's outputs](supported-syntax.md#combinational-logic) and first assign a default.
- A path of this kind may pass 2,048 signals in a row. Otherwise the message is `more than 2048 signals in a row on a path`.
- A latch that is open until the edge of a clock may not be on such a path, not even through different bits.
- Two blocks on such a path can run several times while a register changes. So a process at [a clock from a register](#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) cannot read a signal of the path that changes together with this clock. The message is `a process at a clock from a register reads a signal on a combinational cycle`.

### Q48. How does the checker treat C functions that a design calls?

With `import "DPI-C"` a design can call functions that are written in C. Models of memories often do this. The checker does not read the C code. It lets each call return any value.

```systemverilog
import "DPI-C" function int mem_read(input int addr);

module fetch(input logic clk, go, input logic [7:0] addr);
  logic valid = 0;
  logic [31:0] data = 0;
  always_ff @(posedge clk) begin
    valid <= go;
    if (go) data <= mem_read({24'd0, addr});
  end
  hold: assert property (@(posedge clk) valid && !go |=> $stable(data));
  same: assert property (@(posedge clk) go && addr == 4 ##1 go && addr == 4 |=> $stable(data));
endmodule
```

`hold` passes whatever the function does, because `data` changes only while `go` is 1. `same` fails. The checker does not know that the function reads a memory, so two reads of address 4 can give different values. The report has the declaration of each function, and with the evidence the values that it needs:

```json
"imported": {"mem_read": "int mem_read(input int addr)"}

"unknown_reads": [
  {"call": "fetch.sv:8:21", "sample": 0, "function": "mem_read",
   "value": "00000000000000000000000000000001"},
  {"call": "fetch.sv:8:21", "sample": 1, "function": "mem_read",
   "value": "00000000000000000000000000000000"}]
```

If an assertion depends on what the function returns, state that as an assumption about the signal that takes the result, for example `even: assume property (@(posedge clk) valid |-> !data[0]);`. Like every assumption it limits what the verdict covers.

| Where the design calls the function | What the checker does |
|---|---|
| In a clocked process | Each call can give a new value |
| In `assign`, `always_comb` or a latch | The result can be another one at each sample |
| `initial r = f();`, `logic v = f();`, `assign v = f();` | The function runs once. `r` or `v` is a register that starts with any value, and `signals` names the function in `started_by` |
| A function without a result, such as `log_event(a);` | It does nothing in the design, so the call is left out. This is also allowed in the action of an assertion |

- **Calls in combinational logic.** Simulation calls the function again only when a signal changes that the logic reads. The checker does not follow that. It misses nothing, but a counterexample can need a new result where the simulator makes no new call. The replay then says `the simulator did not call mem_read for sample 3`.
- **X.** Results of the types `int`, `bit` and similar never have an X. Results of the type `logic` can, so `===` can go either way for them.
- **Replay.** The [replay tool](../tools/replay.py) writes a small C file with the values from the report, compiles it with `cc` or the compiler in the variable `CC`, and gives it to the simulator. It cannot replay evidence in which two calls of one function need different results between the same two edges, and says so. If a property reads a signal whose declaration calls the function, as in `logic v = f();`, kirimasim 0.7.1 does not run the design. It does with `initial v = f();`.
- **Rejected.** Tasks, functions with `context`, which could change signals of the design, and functions with `pure`. So are calls in a concurrent property, in a `disable iff`, in an asynchronous reset or as its reset value. For a property, store the result in a signal first.
- **First values.** The results must give every bit of the register, and no bit of a result can stand in two places. The message is `a C function has to give the whole first value of r`.
- **Clocks from registers.** A process at [such a clock](#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) cannot read a result if the edge before could start the call again. The message is `a process at a clock from a register reads a result after another call of the C function`.

### Q49. How does the checker treat `inout` ports and `1'bz`?

Both the design and something outside can drive an `inout` port. The checker assumes that they never do so at the same time. Each bit that the design does not drive gets a 0 or a 1 from outside.

```systemverilog
module pad(input logic clk, oe, input logic [3:0] out, inout wire [3:0] io);
  logic [3:0] in = 0;
  assign io = oe ? out : 'z;
  always_ff @(posedge clk) in <= io;
  own:   assert property (@(posedge clk) oe |=> in == $past(out));
  quiet: assert property (@(posedge clk) !oe |=> in == 0);
  turn:  cover property (@(posedge clk) oe && io == 5 ##1 !oe && io == 3);
endmodule
```

`own` passes, because nothing else drives `io` while `oe` is 1. `quiet` fails, because the value then comes from outside. In `trace` a port has the value that comes from outside, and `z` for each bit that the design drives. For `turn` this gives:

```json
"trace": [{"io": "zzzz", "oe": 1, "out": "0101", "in": "0000"},
          {"io": "0011", "oe": 0, "out": "0000", "in": "0101"}]
```

Inside the design several drivers can share a net in the same way:

```systemverilog
module shared(input logic clk, sel_a, sel_b, input logic [3:0] a, b);
  wire [3:0] data;
  assign data = sel_a ? a : 'z;
  assign data = sel_b ? b : 'z;
  read: assert property (@(posedge clk) sel_a |-> data == a);
endmodule
```

`read` fails, because both drivers can be on. For each bit the drivers that are on decide:

| Drivers of the bit that are on | Its value | Entry in `unknown_reads` if the evidence needs a certain value |
|---|---|---|
| One, or several with the same value | The value that they drive | None |
| Two with different values | Any value. Simulation has an X | `{"conflict": "data", "sample": 0}` |
| None, at an `inout` port of the top | The value from outside | None, it is in `trace` |
| None, at any other net | Any value. Simulation has a Z | `{"floating": "data", "sample": 0}` |

A verdict without evidence therefore holds for every value that the circuit can see there. Evidence with one of these entries often shows a mistake in the enables. To look for it directly, write `one: assert property (@(posedge clk) $onehot({sel_a, sel_b}));`.

- **An `inout` port that the design never drives** is an input like any other. It can also be a reset or an input of `--stable`.
- **Ports of children.** If a net has several drivers and one of them is an `output` of a child, simulation joins the two nets. What the child reads from its own `output` can then come from another driver, as at an `inout` port. The checker does the same. An `output logic` is a variable, so it keeps its own value in the child. An `input` that something in the child drives is rejected.
- **Both sides at once.** The checker does not report that something outside could drive the port at the wrong time, because it assumes that this never happens. Check the enables with assertions, for example that `oe` stays 0 for one clock cycle after each transfer from outside.
- **Pull-ups.** A line such as `assign sda = low ? 1'b0 : 1'bz;` with a resistor and no other driver is high whenever the design lets go. State that as an assumption: `up: assume property (@(posedge clk) !low |-> sda);`.
- **Asking for a Z.** Ask for the enable instead, here `!oe`. `io === 4'bz` is always false at a port of the top, because something always drives it. At any other net it can go either way while no driver is on, [as with an X](#q35-what-does-the-checker-do-with-1bx). `io == 4'bz` is rejected.
- **Where a `1'bz` can stand.** Only where the value goes to a net as it is. The [list of supported syntax](supported-syntax.md#expressions) has the places. If a net that is Z goes through logic, as in `data & mask`, the logic sees any value.
- **Replay.** The [replay tool](../tools/replay.py) drives each port from the testbench and lets go of the bits with a `z`. It refuses evidence with `conflict` or `floating`, because a simulator has an X or a Z there. Even without them a replay can fail if an expression reads such a net although its value does not matter, as in `data == data`. The simulator then gets an X.
- **Rejected.** An asynchronous reset, a `disable iff` or a process at a [clock from a register](#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) cannot read a net that several drivers share, because the drivers can change one after the other between two samples. Such a net cannot carry a clock either.

### Q50. How does the checker treat `$finish` in a design?

Some designs end their own simulation, for example when a program is done or when something takes too long:

```systemverilog
module watchdog(input logic clk, req, ack);
  logic [2:0] waited = 0;
  always_ff @(posedge clk) begin
    waited <= req && !ack ? waited + 1 : 0;
    if (waited == 3) $finish;
  end
  soon:  assert property (@(posedge clk) waited < 2);
  later: assert property (@(posedge clk) waited < 5);
endmodule
```

Hardware has no `$finish`. So the checker goes on as if the call were not there, and it misses no failure behind it. Here both assertions fail, `soon` at sample 2 and `later` at sample 5. A simulation of the second path ends before it gets there. The report shows this beside `trace`:

```json
"simulation_ends": {"call": "$finish", "place": "watchdog.sv:5:22", "sample": 3}
```

`place` holds the file, line and column of the call, and `sample` the clock edge at which it runs. For each goal the checker first looks for a path to the same sample on which nothing ends the simulation. The entry is there only if it found none. At a later sample there can still be one.

If the circuit goes on at this point, such a failure is as real as any other. If nothing after it matters, say so with an assumption, here `running: assume property (@(posedge clk) waited != 3);`. `later` then holds.

| Where the call stands | What the checker does |
|---|---|
| A clocked process, also in a loop, a task or a `void` function | Goes on after it, as above |
| `else $finish;` or `else $fatal;` after an assertion, `cover property (…) $finish;` | The same. A failure of this assertion ends the simulation, so the evidence for another goal can have `simulation_ends` |
| `else $fatal;` after an assumption | Nothing, because an assumption never fails |
| A `final` block | Ignores the block if it has no checks |
| A branch that parameters exclude or that only an X can reach | Ignores it, also a `$fatal` or `$error` there |
| As a statement in `always_comb`, `initial`, a function with a result, the reset branch of an asynchronous reset, `$finish` for an assertion that passes | Rejects the design |

- **The same sample.** A simulator stops in the middle of the clock edge. Other processes may not run any more, and no concurrent assertion is evaluated. So a call at the last sample of `trace` counts as well. Only an immediate assertion that the same process checks before the call comes first, without `#0` or `final`. An assertion [in `always_comb`](#q51-how-does-the-checker-treat-assertions-in-always_comb-and-designs-without-a-clock) can end the simulation before the edge and right after it.
- **`$stop`** is ignored like `$display`, because a simulation can go on after it.
- **`$fatal` and `$error` as statements of the design**, as in `if (bad) $fatal;`, are rejected. Write `a: assert (!bad) else $fatal;` instead, so that the checker looks for this case.
- **Proofs** also cover everything after a `$finish`. If the check from the initial state fails, its evidence can have `simulation_ends` as well.
- **Replay.** With `--sim` the [replay tool](../tools/replay.py) refuses evidence with `simulation_ends`. Without `--sim` it still writes the waveform. To see the failure in simulation, check and replay a copy of the design without the call.

### Q51. How does the checker treat assertions in `always_comb` and designs without a clock?

Decoders, arbiters and many other modules have no clock. Put the checks into a combinational block:

```systemverilog
module arbiter(input logic [3:0] req, output logic [3:0] grant);
  always_comb begin
    grant = req & -req;
    one:   assert ($onehot0(grant));
    last:  assert (!req[3] || grant[3]);
    third: cover (grant[2]);
  end
endmodule
```

Here a sample is one value for all inputs. Nothing passes from one sample to the next, so sample 0 already shows everything. The run finds that `last` fails, for example for `req = 4'b1100`, and that `third` can be hit. `one` holds for all 16 values, at any depth. `--k-induct one arbiter 1 arbiter.sv out` says the same as `ALL_UNSAT`.

In a design with clocks these checks count at every sample, whichever clock has its edge there. The registers still have their old values, as for a concurrent assertion. Assumptions restrict every sample in the same way.

| Where the check stands | What the checker does |
|---|---|
| `always_comb`, `always @*`, `always @(a or b)`, a latch that data opens | Checks it at every sample, once all signals have their values. `#0` and `final` make no difference |
| A latch that a clock opens, a task, a function | Rejects the design |
| With `$past`, `$rose` and similar | Rejects the design, because nothing says which edge comes before. Write a concurrent assertion |

- **Between two samples** simulation runs the block as well: each time one of its signals changes, and right after an edge, when the registers have changed and the inputs have not. The checker does not look for failures that exist only there, because no register can take over such a value. In simulation, `assert final` ignores the values that signals pass through while they settle.
- **`else $fatal;`** can end a simulation right after an edge, before the next sample. The checker takes this into account for [`simulation_ends`](#q50-how-does-the-checker-treat-finish-in-a-design), but not values that last for no time or a reset pulse between two samples.
- **Event lists** must have every signal that the checks read. Arguments of messages do not count.
- **Report.** `combinational` lists the labels of these checks. Without any clock `clocks` is an empty list.
- **Replay.** The [replay tool](../tools/replay.py) expects the failure between the edge before the sample and the one at the sample. Without a clock its testbench has a variable `sample_now` that marks the samples. It cannot confirm a `cover` in a process, because kirimasim does not count these.
