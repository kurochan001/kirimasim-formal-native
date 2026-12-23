# Introduction to formal verification: reading a one-bit counterexample

[日本語](getting-started.ja.md) · [README](../README.md) · [Guide to proofs](unbounded-proofs.md) · [Glossary](glossary.md) · [FAQ](faq.md)

**If `en` is 1, has `q` always flipped when you look at it on the next clock?**

This guide answers that question with [examples/toggle.sv](../examples/toggle.sv). First you follow its behavior on paper, then you let the checker search for a counterexample. Finally you see how adding a single assumption hides a bug.

## 1. Follow the circuit by hand

`q` is a one-bit register. On a rising edge it flips its value if `en` is 1, and keeps it if it is 0.

~~~systemverilog
always_ff @(posedge clk) begin
  if (en) q <= !q;
end
~~~

The values observed at each rising clock edge are called a **sample**, and samples are numbered from 0. The right-hand side of `<=` uses the value before the update. The result of that update appears in the next row of the table.

| Sample | Observed `en` | Observed `q` | Next `q` expected from this row |
|---:|---:|---:|---|
| 0 | 1 | 0 | Flips to 1 |
| 1 | 0 | 1 | Holds at 1 |
| 2 | 1 | 1 | Flips to 0 |
| 3 | 0 | 0 | Holds at 0 |
| 4 | 1 | 0 | Should flip to 1. Checking it needs sample 5 |

In simulation you choose the initial value and the input sequence, as in the table, and check the waveform. What if the initial value were 1 instead? What if `en` were 1 twice in a row?

In formal verification you write the rules that the circuit must follow as **properties**. This checker looks for even one initial value and input sequence, within the given range, that breaks a rule. A concrete example it finds is a **counterexample**.

In this circuit the initial `q` can be either 0 or 1. With 5 samples there are 64 cases: 2 initial values times 32 sequences of `en`. The checker turns the behavior of the circuit into logical formulas and asks **Z3**, software that searches for values that satisfy given conditions. You do not need to write 64 tests.

## 2. Turn the specification into checks

The example ends with two `assert`s and one `cover`. The label at the start of each line is what you look for in the results.

~~~systemverilog
ap_flip: assert property (@(posedge clk) en |=> q != $past(q));
ap_pause: assert property (@(posedge clk) !en |=> q == $past(q));
cp_high: cover property (@(posedge clk) q && en);
~~~

| Label | What the checker looks for | Where to look in the table |
|---|---|---|
| `ap_flip` | A counterexample in which `en` is 1 but the next `q` does not change | Whether `q` changed in each of the pairs 0 → 1 and 2 → 3 |
| `ap_pause` | A counterexample in which `en` is 0 but the next `q` changes | Whether `q` stayed the same in each of the pairs 1 → 2 and 3 → 4 |
| `cp_high` | A witness in which `q` and `en` are 1 at the same time | Both are 1 at sample 2 |

`|=>` means: if the condition on the left holds, check the right side at the **next sample**. If `en` is 1 at sample 0, `q` and `$past(q)` are compared at sample 1. Here `$past(q)` is the `q` of sample 0.

Drawn as a waveform, the table of section 1 looks like this. It also shows how `|->` differs, and where the depth ends.

![A waveform of depth 5. Samples 0 to 4 are rising edges of clk; en is 1, 0, 1, 0, 1 and q is 0, 1, 1, 0, 0. An update of q is observed at the next sample. For an antecedent at sample 0, |=> checks the consequent at sample 1, and $past(q) refers to q at sample 0. |-> checks within the same sample. A |=> that starts at sample 4 is out of range and is not checked.](diagrams/samples-and-time.svg)

`assert` looks for violations, and `cover` looks for an example in which the condition comes true. The third kind, `assume`, narrows the behavior included in the search. You add one later.

For the first flip, for example, the question for Z3 is: "Is there a combination of values that follows the update rule of the circuit, has `en=1` at sample 0, and yet has the same `q` at samples 0 and 1?" If Z3 finds one, those values are the counterexample as they stand.

## 3. Check the original circuit

Complete the [build steps](../README.md#building), then run the commands below in order, in one Bash session at the root of the repository. For the standalone build, change `build` in the first line to `build-standalone`. You create only the parent working directory; the checker creates each output directory.

~~~bash
exe=build/kirimasim-formal-native
work=$(mktemp -d)
"$exe" toggle 5 examples/toggle.sv "$work/good"
python3 -m json.tool "$work/good/report.json"
~~~

The arguments are, in order, the top name, the number of samples, the input file and a new output directory. In `report.json`, read the overall `status` separately from the individual `status` of each entry in `properties`.

| Where to look | Expected result | What it means |
|---|---|---|
| Overall | `BOUNDED_SAFE` (exit code 0) | No violation within the given range, and every cover was reached |
| `ap_flip`, `ap_pause` | Both `BOUNDED_SAFE` | No counterexample for either flipping or holding |
| `cp_high` | `COVERED`, `sample` is 0 | There is an example in which the initial `q` and the first `en` are both 1 |

In the table you followed by hand, `cp_high` held at sample 2. The checker also tries an initial `q` of 1, so it can reach the cover already at sample 0. **This result alone does not confirm a flip from 0 to 1.**

With 5 samples, the next cycle can be checked for 4 pairs, from 0 → 1 to 3 → 4. A method that puts an upper limit on the length it examines in this way is called **bounded model checking** (BMC). `BOUNDED_SAFE` covers neither the result of a flip that starts at sample 4 nor any behavior after it.

## 4. Break one line and read the counterexample

Make a copy in which the flip is changed to `q <= 1'b1;`. If the initial value is 0, the first flip still looks correct. Which values would expose the mistake?

~~~bash
sed "s/if (en) q <= .*;/if (en) q <= 1'b1;/" examples/toggle.sv > "$work/bad.sv"
rc=0
"$exe" toggle 5 "$work/bad.sv" "$work/bad" || rc=$?
printf 'exit=%s\n' "$rc"
python3 -m json.tool "$work/bad/report.json"
~~~

This time the overall result is `FAILED` (exit code 1). In `properties`, find the entry whose `id` is `ap_flip`. Below is that entry, taken from the output of a run.

~~~json
{
  "id": "ap_flip",
  "kind": "assert",
  "status": "FAILED",
  "sample": 1,
  "trace": [
    {"en": 1, "q": 1},
    {"en": 0, "q": 1}
  ]
}
~~~

`sample` is the sample at which the violation was observed. The first element of `trace` is sample 0.

| Sample | `en` | `q` | Reading the counterexample |
|---:|---:|---:|---|
| 0 | 1 | 1 | The condition for a flip holds. The next value should be 0 |
| 1 | 0 | 1 | It is still 1, so `q != $past(q)` is false |

![The waveform of the counterexample for the broken toggle. At sample 0 en and q are 1, so q should be 0 next, but at sample 1 q is still 1. The violation of ap_flip is reported here. The cause is the update at the rising edge of sample 0.](diagrams/counterexample.svg)

**The violation is reported at sample 1; the search for its cause starts at sample 0.** In this example `en` is 0 at sample 1, but the violation would be the same if it were 1. The value that decided this flip is the `en` one sample earlier.

`ap_pause` checks only the rule for holding, so this change does not violate it. Seeing which property failed narrows down the branch you need to examine.

## 5. Adding an assumption makes the bug seem to disappear

Next, add the assumption "`en` is always 0" to the broken circuit. It is there only to show one way a check can go wrong.

~~~bash
sed '/^endmodule/i\
  a_off: assume property (@(posedge clk) !en);' \
  "$work/bad.sv" > "$work/off.sv"
rc=0
"$exe" toggle 5 "$work/off.sv" "$work/off" || rc=$?
printf 'exit=%s\n' "$rc"
python3 -m json.tool "$work/off/report.json"
~~~

| Individual and overall results | Original circuit | Broken circuit | Broken circuit with `a_off` added |
|---|---|---|---|
| `ap_flip` | `BOUNDED_SAFE` | `FAILED` | `BOUNDED_SAFE` |
| `ap_pause` | `BOUNDED_SAFE` | `BOUNDED_SAFE` | `BOUNDED_SAFE` |
| `cp_high` | `COVERED` | `COVERED` | `NOT_REACHED` |
| Overall | `BOUNDED_SAFE` (0) | `FAILED` (1) | `INCONCLUSIVE` (4) |

![The broken toggle from the introduction without and with the assumption a_off. On the left there is no assumption. Every sequence of inputs and initial values is searched, so both the failure of ap_flip and a hit of cp_high are found and the overall verdict is FAILED. On the right a_off requires en to be 0 at all times. The searched region shrinks and both the failure and the hit are outside. ap_flip is BOUNDED_SAFE, cp_high is NOT_REACHED and the overall verdict is INCONCLUSIVE. The bug is still in the design.](diagrams/assume-assert-cover.svg)

With `a_off`, `en=1`, the precondition of `ap_flip`, never holds. A rule that holds without ever getting a chance to apply is called a **vacuous success**. Here the fact that `cp_high` was not reached is the clue that the flip was never exercised. An input sequence in which `en` stays 0 exists, so the assumption can be satisfied.

In real verification, check the external specification that justifies each assumption. To check the trigger of the flip itself, you can put a cover like the one below in the module, in addition to `cp_high`, which also requires a value of `q`.

~~~systemverilog
cp_enable: cover property (@(posedge clk) en);
~~~

## What to try first on your own circuit

1. Write in one sentence when which signal does what. For example: "If write enable is 0, the flag has the same value at the next sample."
2. Turn that rule into an `assert`, and its trigger, "write enable is 0", into a `cover`. If the trigger can only happen at the last sample, increase the depth.
3. When a counterexample appears, check in order whether the specification allows its initial state and input sequence, whether the observation timing is right, and whether the update expressions in the RTL are correct.

## What to read next

| Question | Document |
|---|---|
| An example where one more sample changes the result | [The depth experiment in the FAQ](faq.md#choosing-the-depth) |
| How to show that a rule holds without a depth limit | [Choosing a check, and proofs without a depth limit](unbounded-proofs.md) |
| What you can write in your own design, and how to fix what is rejected | [Supported syntax](supported-syntax.md) |
| Checking a design that is split over several files | [Q32 in the FAQ](faq.md#q32-how-do-i-check-a-design-that-is-split-over-several-files) |
| The entries of `report.json`, and use in CI | [Reference](reference.md) |
| How to read the symbols | [Glossary](glossary.md#properties-and-time) |
