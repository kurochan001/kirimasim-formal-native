# Glossary of formal verification

[日本語](glossary.ja.md) · [README](../README.md) · [Introduction to formal verification](getting-started.md) · [Reference](reference.md) · [FAQ](faq.md)

[Circuits and the search space](#circuits-and-the-search-space) · [Properties and time](#properties-and-time) · [Checker and solver](#checker-and-solver) · [Report fields](#report-fields) · [Verdict names](#verdict-names)

The explanations follow the [toggle example](../examples/toggle.sv), with `en` as an input and `q` as a register. The example uses a single clock and one-bit signals.

## Circuits and the search space

| Term | Meaning and example |
|---|---|
| Formal verification | A method that represents the circuit and its specification mathematically and checks whether the specification holds. Which initial values and inputs are allowed also affects the result. |
| DUT (Design Under Test) | The circuit being verified. In the example it is the `toggle` module. |
| Bit-select | `q[i]` selects a single bit of a packed vector. With `logic [0:3] q` the least significant bit is `q[3]`. |
| Packed type | A type whose bits lie side by side and can be read as one number. Examples are `logic [3:0][7:0]`, which has four elements of eight bits, and `struct packed`, whose first member holds the highest bits. |
| Unpacked array | An array with dimensions after the variable name. For example, `logic [7:0] mem [0:3]` contains four independent eight-bit words. |
| RTL (Register Transfer Level) | A description of how registers update with the clock, and of the logic that determines their values. |
| Combinational logic | Logic determined entirely by current inputs and state. Its derived signals are omitted from the state trace. |
| Enumeration (`enum`) | A type that names values such as control states. The trace uses the underlying bits. |
| Hierarchical label | A property label prefixed by the names of its enclosing instances and generate blocks, relative to the top. |
| State and initial state | A state is the set of values the circuit holds. The state at the first observation point is called the initial state. The example has two initial states, `q=0` and `q=1`. |
| Transition | The relation by which the current state and the inputs determine the next state. With `en=1`, `q=0` moves to `q=1`, and `q=1` moves to `q=0`. |
| Two-valued model | Each signal is treated as 0 or 1. An uninitialized `q` may start as either. After that its values follow the transition. |
| Legal path | A sequence of inputs and states that satisfies the initial conditions, the transition and every assumption up to that sample. Paths that violate an `assert` are also searched. |
| Reachability | The question of whether a state that satisfies some condition can be reached from an initial state. Claiming that it is unreachable needs evidence that it cannot be reached, including beyond the length examined. |
| BMC (Bounded Model Checking) | A method that unrolls the circuit in time up to a given length and searches for counterexamples and witnesses. The native checker uses it. |
| Inductive invariant | A state predicate that includes all initial states and is preserved by every transition under the assumptions. `--induct` also checks for overlap with the goal. `--find-invariant` looks for one automatically. |
| Unbounded proof | Shows that a property holds with no upper limit on time. Only the experimental `--k-induct` and `--find-invariant` modes give such results, without the shared verdict `PROVEN`. |
| Safety and liveness | "A forbidden state never occurs" is an example of safety; "every request is eventually answered" is an example of liveness. An unbounded "eventually" cannot be confirmed by observing a finite length alone. |

## Properties and time

| Term or symbol | How to read and use it |
|---|---|
| SVA (SystemVerilog Assertions) | The SystemVerilog mechanism for describing properties of a circuit and conditions to check. The checker accepts named module-level concurrent properties and immediate checks in clocked processes and combinational blocks. |
| Immediate assertion | Tests values when execution reaches the statement. A skipped branch cannot cause a violation or a cover hit. |
| Property and label | A rule or condition you want to check, and the name that identifies it. In the example, `ap_flip` is the label of the rule for flipping. |
| `assert property` (assertion) | A rule that must hold. The checker searches the legal paths for an example that breaks it. |
| `assume property` (assumption) | A restriction on the paths searched. For example, assuming `!en` allows only `en=0` at every sample. |
| `cover property` (cover) | A goal that asks whether something can happen. For `q && en`, the checker looks for one sample in which both are 1. |
| Sample and depth | A sample is an observation point at `@(posedge clk)`. The depth is the number of samples: at depth 5 they are numbered 0 to 4, and there are 4 pairs of adjacent observation points. |
| NBA (Nonblocking Assignment) | An assignment such as `q <= !q;`. The right-hand side reads the value before the update, and the result can be observed at the next sample. |
| Implication | A rule of the form "if A holds, require B". A is the antecedent and B the consequent. |
| `A \|-> B` (same-cycle implication) | If A is true, checks B at the same sample. Can be used in `assert` and `assume`. |
| `A \|=> B` (next-cycle implication) | If A is true, checks B at the next sample. Available in `assert` and `assume`. |
| `A ##N B`, `A[*M]` | B starts N samples after the end of A. Repetition requires expression A at M successive samples. A range such as `##[1:3]` or `[*1:3]` allows every count in it, and `$` as its end any larger one. |
| `A[->N]`, `A[=N]` | Go on until A has held N times, not necessarily at successive samples. `A[->N]` ends at the last of them, `A[=N]` at any sample before the next one. |
| `nexttime P`, `P until A`, `P implies Q` | P holds one sample later. P holds at every sample before the first A. Q holds whenever P does. Operators such as these combine whole properties, while `##N` and `[*M]` combine sequences. |
| `$past(q)` | The `q` of the previous sample. At sample 0 it is [the value from the declaration](supported-syntax.md#assertions), or any value without one. |
| `$rose`, `$fell`, `$stable`, `$changed` | Compare with the preceding sample. The first two detect a 0 to 1 or 1 to 0 transition of the least significant bit. The last two test equality or inequality of the whole value. |
| `disable iff (rst)` | Cancels a check while `rst` is true. A canceled check is neither a violation nor a hit. `default disable iff` applies to every concurrent property in its scope that has no condition of its own. |
| Asynchronous reset | A reset that acts when its signal changes, without waiting for the clock, as in `always_ff @(posedge clk or posedge rst)`. |
| Clock domain crossing (CDC) | A signal that registers of one clock drive and registers of another clock read. The checker tries [every order of the edges](faq.md#q36-how-does-the-checker-treat-several-clocks), but does not model metastability. |
| Clock gating | Stopping the clock of some registers while an enable is 0, to save power. A gating cell holds the enable in a latch, so that [the gated clock](faq.md#q37-how-does-the-checker-treat-a-gated-clock) gets no additional edges. |
| Balanced clock tree | The buffers that carry a clock through a chip, tuned so that its edge reaches all registers at almost the same time. If they also balance [a clock that a register makes](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes), its edge comes together with that of the source. |
| Clock multiplexer | Logic that passes on one of several clocks, for example the pin in place of a divided clock in a test mode. The checker accepts one if [the input that selects never changes](faq.md#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects), or if it [switches without short pulses](faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs). |
| Vacuous success | The rule is satisfied without the consequent ever being checked, because the antecedent never holds. Check for it by writing a `cover` of the antecedent. |
| Overconstraint | Excluding, through assumptions, behavior that should be allowed. It can happen even when legal paths remain. |

The waveform below shows how samples, `|->`, `|=>` and `$past` relate. The values are the same as in the table of section 1 of the [introduction to formal verification](getting-started.md).

![A waveform of depth 5. Samples 0 to 4 are rising edges of clk; en is 1, 0, 1, 0, 1 and q is 0, 1, 1, 0, 0. An update of q is observed at the next sample. For an antecedent at sample 0, |=> checks the consequent at sample 1, and $past(q) refers to q at sample 0. |-> checks within the same sample. A |=> that starts at sample 4 is out of range and is not checked.](diagrams/samples-and-time.svg)

## Checker and solver

**Whether `sat` is good news depends on what was asked.**

| What the checker asks Z3 | `sat` (some example satisfies the conditions) | `unsat` (no example satisfies the conditions) |
|---|---|---|
| Can the assumptions be kept up to this sample? | The check can continue | The legal paths run out at this sample |
| Can this `assert` be broken? | There is a counterexample | No violation of this rule at this sample |
| Can this `cover` be satisfied? | There is a witness | It cannot be reached at this sample |

`unknown` means that Z3 could not reach a conclusion for that query. It cannot be treated as `unsat`.

| Term | Role in this tool |
|---|---|
| slang and AST (Abstract Syntax Tree) | slang reads SystemVerilog and resolves the types of signals and what names refer to. The checker builds the state transitions and the checked conditions from this tree. |
| SAT (Boolean Satisfiability) | The problem of whether some assignment of values makes a logical formula true. For example, no input makes `en && !en` true. |
| SMT (Satisfiability Modulo Theories) | A framework that can also build the rules of integers, bit vectors and the like into logical formulas. |
| k-induction | The base checks the first k observations from initial states. The step checks whether k successes from an arbitrary state imply one more success. Several assertions can support each other in one check. |
| PDR (Property Directed Reachability) or IC3 | Looks for an inductive invariant without unrolling the circuit. It asks which states lead to a failure in one step, shows that they cannot be reached within a growing number of steps, and keeps the reasons as clauses. `--find-invariant` uses it. |
| Base and step | The two checks of k-induction. A counterexample in the base starts in an initial state and is real. One in the step can start in a state that the design never reaches. |
| Clause | Conditions joined by "or", such as `!s[0] \|\| !s[1]`. The invariant from `--find-invariant` is all of its clauses joined by "and". |
| SMT-LIB 2 | The common input format of SMT solvers. Give the `.smt2` files to another solver to confirm the answers of Z3. |
| Z3 | An SMT solver. The native checker creates a variable for each signal at each sample, a Boolean for one bit and a bit vector for more. It asks whether the conditions placed on them can all hold at once. |
| Model | In the context of solvers, a concrete assignment of values that satisfies the given conditions. When there are several, the output is one of them. |

For more detail, see [Basic Commands in the Z3 Guide](https://microsoft.github.io/z3guide/docs/logic/basiccommands/) and [section 5.4 of Programming Z3](https://theory.stanford.edu/~nikolaj/programmingz3.html).

## Report fields

This table explains the most common entries. The [reference](reference.md#reportjson) has all of them, including the JSON files of the other checks.

| Entry | Meaning |
|---|---|
| `schema`, `backend` | The result format and the checking engine. Here they are `kirimasim-formal/1` and `native`. |
| `top`, `depth` | The top module name and the given number of samples. `depth` is the given value even when the check stops partway. |
| `assumptions` | The labels of the `assume`s that were applied. |
| `properties` | The individual results of the `assert`s and `cover`s. `id` is the label, `kind` the kind, and `status` the verdict of that entry. |
| `signals` | Role, width, signedness and declared bounds for each input and state. Multi-bit values are binary strings with the most significant bit on the left. `"10"` represents −2 when signed and 2 when unsigned. |
| `sample`, `trace` | The sample at which a counterexample (CEX) or a witness was found, and the sequence of inputs and states up to it. `trace[0]` is the first observation point. A single clock is not included. With several clocks, or [both edges](faq.md#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock) of one, each is 1 at the samples at which it has an edge. |
| VCD (Value Change Dump) | A format for recording signal changes over time. `witness.vcd` shows the checker's sampled inputs and states. `replay.vcd` records the values observed during simulation. |
| Replay | Driving the original design with the inputs of the evidence and confirming that kirimasim shows the same values. The [replay tool](../tools/replay.py) does this. |
| `antecedent` | The bounded trigger check requested by `--antecedents`. A witness includes the end of the antecedent at `sample` and the last observation of the consequent at `completion_sample`. |
| `reset_pulses` | Asynchronous resets that were active only between two samples, which `trace` and `frames` cannot show. `before_sample` gives the sample that follows, and `moment` the order if a reset needs several signals at once. |
| `unknown_reads` | Reads outside the declared range of a memory or a vector, and literals or constants with X, whose value the witness needs. Simulation shows X there. An entry can also name the process that has to run last if two assign the same bits, or a function such as `$past` that reads a value from before the first sample, or a comparison with `===` whose operand can still be X, or a signal whose value [a latch holds](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path), or a clock that may have an edge [between the pulses of two others](faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs), or a net [whose drivers disagree or are all Z](faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz). `sample` gives the sample of the read. |
| `simulation_ends` | The [`$finish` or `$fatal`](faq.md#q50-how-does-the-checker-treat-finish-in-a-design) that ends a simulation of the witness before it shows the target. The checker goes on after it, as hardware does. |
| `first_illegal` | The number of the first sample at which no legal path remains. It appears when the overall result is `INCONSISTENT`. |
| `checked_samples` | The number of samples checked from the start. The results for this range stay valid even if the search stops early. |
| `reason`, `stop_reason` | Why each goal has its result, and why the whole search stopped early. Values include `witness`, `bound_exhausted` and `query_timeout`. |
| `budget`, `versions` | The limits for time and memory in use, and the versions of the checker, slang and Z3. |
| `checks` | The parts of a proof. `UNSAT` means that there is no counterexample, `SAT` that there is one. |
| `legal_paths` | Whether some path satisfies the assumptions forever. With `ENDLESS` the proof is not empty. |
| Top-level `status` | The verdict of the whole check. It can differ from the individual `status` values. |

## Verdict names

These are the verdicts of a bounded check.

| Verdict | Where it appears | Meaning |
|---|---|---|
| `BOUNDED_SAFE` | Individual `assert`, overall | No counterexample within the given range. As the overall verdict, it also means that there are `assert`s and every cover was reached. |
| `COVERED` | Individual `cover`, overall | A witness was found. As the overall verdict, it means the goals are covers only and every one was reached. |
| `FAILED` | Individual `assert`, overall | A counterexample was found. |
| `NOT_REACHED` | Individual `cover` | The whole given range was examined and no witness was found. |
| `INCONCLUSIVE` | Individual, overall | The verdict is undecided. For the overall verdict, a required cover that was not reached is also a reason. |
| `INCONSISTENT` | Overall | By some sample, the initial conditions, the transition and the assumptions could no longer be satisfied together. |

The experimental proofs also use the verdicts below. `INCONSISTENT` and `INCONCLUSIVE` mean the same as above.

| Verdict | Check | Meaning |
|---|---|---|
| `ALL_UNSAT` | `--k-induct`, `--induct` | No check has a counterexample, and some path satisfies the assumptions forever. |
| `BASE_FAILED` | `--k-induct` | A counterexample from an initial state was found. |
| `STEP_SAT` | `--k-induct` | Only the step has a counterexample. This need not be a failure of the design. |
| `CANDIDATE_REJECTED` | `--induct` | The candidate did not pass one of the three checks. |
| `INVARIANT_FOUND` | `--find-invariant` | An invariant was found and passed every check. |
| `FAILED` | `--find-invariant` | A counterexample from an initial state was found. |

For what to check next, see [Reading the verdicts in the FAQ](faq.md#reading-the-verdicts).
