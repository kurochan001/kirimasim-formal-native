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

## Assumptions and assertions that need a memory

A proof looks at single steps. An assumption such as "a request stays until it is acknowledged" speaks about two samples, and `until` about any number of them. The checker therefore adds a register for each thing that an attempt has to remember, and the proof treats it like a register of the design.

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

The result is `INVARIANT_FOUND`. `helpers` in the report lists the added registers. `stay_past1` holds the value of `data` from the sample before, and `stay_past2` tells that a request was waiting there. The invariant connects them with the registers of the design, for example by `!stay_past2 || first == stay_past1`. The exact clauses can change between versions.

- Each register starts at 0 and takes the value of `next` at every clock edge, or at those of `clock` if the design has several clocks, a gated one, one from a register or [both edges](faq.md#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock) of one. With `reset`, that condition also clears it at once, like an asynchronous reset. So you can copy the registers into the design and check the invariant there.
- An assertion with an upper bound needs no added registers. The proof looks at all of its samples together. With several clocks, both edges of one, a gated clock, one from a register or one that something selects it needs them, because other samples can lie between two edges of the property.
- With [`--period`](faq.md#q44-how-do-i-give-the-checker-the-periods-of-the-clocks) the proof also adds a register for each clock with the time to its next edge. The report lists these in `waits`. Large periods need more bits and can take longer.
- A register for each sample is a cost. `##[1:200]` in an assumption adds 200 of them, `##[1:$]` or `until` only a few.
- The first bounded search and every reported failure use the design without the added registers, except with several clocks, both edges of one or a gated one. There [replaying](../README.md#view-and-replay-a-witness) a failure in the simulator confirms it independently.

## Comparisons with X

`===`, `!==` and `$isunknown` can tell an X from 0 and 1. For a register without a first value the checker therefore follows [whether it can still be X](faq.md#q35-what-does-the-checker-do-with-1bx). As long as it can, a comparison with it can have either result.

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

The first command gives `STEP_SAT`, although `first` makes the run start with a reset. The step can start in a state in which `n` can still be X, and `frames` shows this as `"$isunknown(n)": 1`. The design never reaches such a state. The assertion `known` says so, and with it K = 1 gives `ALL_UNSAT`.

`--find-invariant` finds such facts on its own. Here it reports `!$isunknown(n) || !started`. You can read this clause as an assertion, just like the others.

- The usual supporting assertion is `!$isunknown(q)`, after the reset at the start. In many designs it holds only from the second sample on, so put a register such as `started` in front.
- Without a reset or an assignment of a known value a register can stay X. Then `known` fails already in the bounded check of the base.
- `--induct` does not know which registers can be X and still rejects these comparisons.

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

### Recheck the original design

The [recheck tool](../tools/recheck_invariant.py) takes trusted local sources and a native `invariant.json`. Give it the `informal` executable of kirimasim-formal as `--prover`. The original results stay untouched.

```bash
build/kirimasim-formal-native --find-invariant ap_flip toggle examples/toggle.sv out-toggle
python3 -B tools/recheck_invariant.py out-toggle/invariant.json examples/toggle.sv \
  --smt yices-smt2 --prover ../kirimasim-formal/target/release/informal
```

The script derives the required queries from the report. It requires Yices to answer `unsat` for initiation, closure, every exclusion and continuation. IC3 then proves each named assertion on a copy of the source. When the invariant has clauses, it must also prove their conjunction as an extra assertion. A missing file, mismatched name, undecided answer or timeout fails the check.

This subset requires a single module using `@(posedge clk)`, simple labels, no assumptions or helper registers, and a continuation query. It excludes macros, strings and escaped identifiers. Each tool checks the supplied inputs. This comparison cannot establish the provenance of the saved formulas or certify every translation rule. It leaves the shared verdict unchanged.

## When it does not work

| Result | Common cause | What to try |
|---|---|---|
| `--find-invariant` gives `INCONCLUSIVE` with `total_timeout` | Wide registers or large memories need another fact | Reduce widths and depths with parameters. Assert simpler facts and repeat the option to check them together |
| `INCONCLUSIVE` with `bound_exhausted` in `legal_paths` | It is undecided whether the assumptions allow a path without an end | [Q30](faq.md#q30-why-is-the-result-inconclusive-although-an-invariant-is-listed) |
| `STEP_SAT` again and again | The step starts in unreachable states | Add an assertion that excludes the first state of the `frames` |
| `STEP_SAT` with `"$isunknown(q)": 1` in the first state of the `frames` | The step starts where `q` can still be X | Add `!$isunknown(q)` as an [assertion](#comparisons-with-x), or give `q` a first value |
| `INCONSISTENT` | The assumptions contradict the design at some sample | Find the assumption that breaks at sample `first_illegal` |
| `invalid or unsupported: induction requires same-cycle assumptions` | `--induct` with an assumption that uses `\|=>` or `##N` | Use `--find-invariant` or `--k-induct`, or keep earlier values in a register of your own |
| `invalid or unsupported: a proof cannot follow the inputs of this disable iff between samples` | An assumption over several samples or an assertion without an upper bound has an unusual `disable iff` | Compare each input with a constant, such as `rst` or `!ready` |

[Q26](faq.md#q26-why-can-a-step_sat-path-fail-to-reproduce-after-reset) and [Q29](faq.md#q29-how-do-i-read-the-invariant-that---find-invariant-reports) have detailed examples. The [reference](reference.md) lists the meaning of every entry.
