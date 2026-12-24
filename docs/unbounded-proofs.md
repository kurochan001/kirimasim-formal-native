# Choosing a check, and proofs without a depth limit

[日本語](unbounded-proofs.ja.md) · [README](../README.md) · [Introduction to formal verification](getting-started.md) · [Reference](reference.md) · [FAQ](faq.md)

[Which check to use](#which-check-to-use) · [1. What a bounded check cannot see](#1-what-a-bounded-check-cannot-see) · [2. Check every sample](#2-check-every-sample) · [3. Prove it by k-induction](#3-prove-it-by-k-induction) · [4. Add a supporting assertion](#4-add-a-supporting-assertion) · [5. Confirm the result with another solver](#5-confirm-the-result-with-another-solver) · [When it does not work](#when-it-does-not-work)

**If there is no failure at depth 16, is there none at depth 17 either?**

This guide answers the question with a small design and then shows that an assertion holds at every sample. It is meant for readers who have finished the [introduction to formal verification](getting-started.md).

## Which check to use

Start with a bounded check. It is fast and every counterexample that it finds is real. Once no failure is left, use one of the other checks to cover every sample.

![The samples that four checks cover. A bounded check covers samples 0 to DEPTH − 1. k-induction covers the first K observations with its base and the rest with its step. The search for an invariant and --induct cover every sample at once.](diagrams/what-each-check-covers.svg)

| Question | Check | What you provide | What a success means |
|---|---|---|---|
| Is there a counterexample? Can this happen? | Bounded check | A depth | No failure up to that depth, and every `cover` happens |
| Can the antecedent ever hold? | Bounded check with `--antecedents` | A depth | It holds somewhere within that depth |
| Does it hold forever? | `--find-invariant` | A time limit | It holds at every sample under the assumptions |
| The same, with a reason that you build yourself | `--k-induct` | K and supporting assertions | The same, for all assertions that you name |
| Is my own invariant right? | `--induct` | A candidate over one-bit signals | The candidate always holds and the goal never happens |

This figure shows what to do after each verdict.

![Four stages. Write asserts and covers and run a bounded check. After a success, check every sample with --find-invariant. If that is undecided, add supporting assertions and use --k-induct. After FAILED read the counterexample. After INCONCLUSIVE review the depth, the assumptions and the limits.](diagrams/workflow.svg)

`--k-induct`, `--find-invariant` and `--induct` are experimental. They do not issue the shared verdict `PROVEN`.

## 1. What a bounded check cannot see

Two 4-bit counters should always move together. This version has a deliberate bug: `b` stops at 9.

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

| Depth | Samples checked | Verdict |
|---:|---|---|
| 5 | 0 to 4 | `BOUNDED_SAFE` |
| 16 | 0 to 15 | `BOUNDED_SAFE` |
| 17 | 0 to 16 | `FAILED` at sample 16 |

`a` returns from 15 to 0 at sample 16 at the earliest. `b` is still 9, so only then do the top bits differ. `BOUNDED_SAFE` was correct, but it said nothing about later samples.

## 2. Check every sample

`--find-invariant` needs no depth. For the same file it finds the counterexample at sample 16.

```bash
rc=0
"$exe" --find-invariant ap_same --total-timeout-s 60 twins "$work/late.sv" "$work/late-inv" || rc=$?
echo "exit=$rc"
```

Now fix the bug and check again.

```bash
sed 's/b <= b == 9 ? b : b + 1;/b <= b + 1;/' "$work/late.sv" > "$work/twins.sv"
"$exe" --find-invariant ap_same --total-timeout-s 60 twins "$work/twins.sv" "$work/inv"
python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["invariant"])' "$work/inv/invariant.json"
```

```text
INVARIANT_FOUND
['a == b']
```

`a == b` is the **invariant**. `ap_same` looks only at the top bits, and the checker found the reason why they are always equal. An invariant is a reason only if it passes three checks.

![An invariant and its three checks. Every initial state satisfies the invariant, no single step leads out of it, and a failure happens only in states that do not satisfy it.](diagrams/invariant.svg)

| Check | Question | Here |
|---|---|---|
| `initiation` | Does it hold in the initial states? | `a` and `b` are both 0 |
| `closure` | Does it still hold after one step from a state where it holds? | Both count up, or neither changes |
| `exclusion` | Is a failure impossible where it holds? | If `a` and `b` are equal, so are their top bits |

Each check looks at one step at most, or at as many as the assertion spans. Still, no number of steps from an initial state can break the condition, so together they prove the assertion for every sample.

## 3. Prove it by k-induction

Instead of looking for an invariant, `--k-induct` asks whether K successes in a row imply the next one.

```bash
for k in 1 2 7 8; do
  rc=0
  "$exe" --k-induct ap_same twins "$k" "$work/twins.sv" "$work/k$k" || rc=$?
  echo "k=$k exit=$rc"
done
```

| K | Verdict | Exit code |
|---:|---|---:|
| 1, 2, 7 | `STEP_SAT` | 4 |
| 8 | `ALL_UNSAT` | 0 |

`STEP_SAT` is not a failure. The step can start in a state that the design never reaches. A larger K requires more successes in a row before the failure, until no such path is left. No state may repeat on that path. Only registers that the assertion depends on count here, so an unrelated counter does not get in the way of a proof. The figure shows the same design with 2-bit counters.

![The two checks of k-induction. The base covers K observations from the initial state. For K = 1 the step is SAT, because a = 01, b = 00 can lead to a failure. For K = 2 it is UNSAT, because the check already fails one state earlier.](diagrams/k-induction.svg)

The K that you need grows with the width of the counters: 2 for two bits, 8 for four. For wide designs the next method works better than a larger K.

## 4. Add a supporting assertion

The `frames` of a `STEP_SAT` result show where the step started.

```bash
python3 -c 'import json, sys
for frame in json.load(open(sys.argv[1]))["checks"]["step"]["frames"]: print(frame)' "$work/k1/k-induction.json"
```

In the first line `a` and `b` differ. The values are one example chosen by the solver and can change between versions. The design should never reach such a state, so write that down as an assertion.

```bash
sed 's/^  ap_same/  ap_equal: assert property (@(posedge clk) a == b);\
&/' "$work/twins.sv" > "$work/both.sv"
"$exe" --k-induct ap_same --k-induct ap_equal twins 1 "$work/both.sv" "$work/both"
```

Now K = 1 gives `ALL_UNSAT`. The two assertions support each other.

> **Do not write it as an `assume`.** An `assume` is believed without a check, so the proof would pass even if `a == b` were wrong. With `assert` the supporting fact is checked too.

## 5. Confirm the result with another solver

`--find-invariant` writes the queries of its three checks to SMT-LIB 2 files. If another solver such as [Yices](https://yices.csl.sri.com/) also answers `unsat`, the result is not an error of Z3.

```bash
for query in "$work"/inv/*.smt2; do echo "$(basename "$query") $(yices-smt2 "$query")"; done
```

```text
closure.smt2 unsat
continuation.smt2 unsat
exclusion-0.smt2 unsat
initiation.smt2 unsat
```

`continuation.smt2` shows that the proof is not empty. If the assumptions contradict each other, no legal path is left and any assertion "holds". The checker reports that case as `INCONSISTENT`.

This confirms the solver only. It does not check the translation from SystemVerilog to formulas. The [architecture page](architecture.md#how-the-verdicts-are-checked) describes how that translation is tested.

## When it does not work

| Result | Common cause | What to try |
|---|---|---|
| `--find-invariant` gives `INCONCLUSIVE` with `total_timeout` | Wide registers or large memories need another fact | Reduce widths and depths with parameters. Assert simpler facts and repeat the option to check them together |
| `INCONCLUSIVE` with `bound_exhausted` in `legal_paths` | It is undecided whether the assumptions allow a path without an end | [Q30](faq.md#q30-why-is-the-result-inconclusive-although-an-invariant-is-listed) |
| `STEP_SAT` again and again | The step starts in unreachable states | Add an assertion that excludes the first state of the `frames` |
| `INCONSISTENT` | The assumptions contradict the design at some sample | Find the assumption that breaks at sample `first_illegal` |
| `invalid or unsupported: induction requires same-cycle assumptions` | An assumption uses `\|=>` or `##N` | Restrict it to one sample and keep earlier values in a register |
| `invalid or unsupported: a proof requires assertions with an upper bound` | The assertion uses `##[1:$]`, `[->1]` or `until` | Give the delay an upper bound, such as `##[1:8]`, or add a register that remembers the state in between |

[Q26](faq.md#q26-why-can-a-step_sat-path-fail-to-reproduce-after-reset) and [Q29](faq.md#q29-how-do-i-read-the-invariant-that---find-invariant-reports) have detailed examples. The [reference](reference.md) lists the meaning of every entry.
