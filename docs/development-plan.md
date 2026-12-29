# kirimasim-formal-native development plan

[日本語](development-plan.ja.md) · 2026-12-13 · Baseline `09844f7` · Based on [shared specification 0.2 (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/bd45d8b208ee0324d142b922406e3f6812475fd2/docs/spec.ja.md) · [Review record](notes/review-2026-12-13.md) · [Handoff](../HANDOFF.md)

**The plan in brief**

- The role of the native checker is to be an independent checker that shares neither SystemVerilog elaboration nor a solver with the fork (kirimasim-formal). It does not chase the fork in number of features.
- Four pieces of work come before multi-bit support (P2): closing gaps in input checking (P1.1), CI (P1.2), reporting time budgets and the reasons a goal is not reached (P1.3), and induction within the one-bit scope (P4a). The last two are features that kirimasim-unr needs in its stages U1c and U2b.
- When the supported scope widens, the means of checking widen first. The random differential test against an exhaustive enumeration written from the specification grows at the same pace as the supported scope.
- The order of constructs from P2 on is a current proposal. It will be reordered after looking at the unsupported cases that kirimasim-unr records with example L1.

Stage names follow P1–P7 of the shared specification. P1.1–P1.3 and P4a are small stages added by this plan.

## 1. Role and principles

The two checkers are built from separate parts, as follows.

| | Fork (kirimasim-formal) | Native checker (this repository) |
|---|---|---|
| Reading SV | svlang (Rust) | slang (C++, a pinned version of the same fork as kirimasim) |
| Solver | CaDiCaL | Z3 |
| Features | Inherits the features of upstream InFormal: induction, IC3, certificate output | Bounded model checking of one-bit synchronous circuits |
| Use in the series | Gives results first. Produces witnesses and candidate proofs | Confirms results with a separate elaboration and a separate solver. As it uses the same slang as kirimasim itself, it is also a candidate place to handle coverage points (N3) |

kirimasim-unr accepts a proof of unreachability only after it has passed "a check that shares no SV elaboration with the side that found the proof" (route B of [specification PR-01 (Japanese)](https://github.com/kurochan001/kirimasim-unr/blob/cbea0f2d25407cc8cf2fdb8106e1b9bda2075a3e/docs/spec.ja.md#6-到達不能の証明とレビュー)). The native checker is responsible for that check. The following principles come from this.

1. **Stop unsupported input before solving.** A wrong verdict on accepted input is the most serious defect this checker can have. A change that widens the supported scope comes with rejection tests for the adjacent unsupported constructs.
2. **Never derive expectations from the implementation.** Check against the specification, an independent exhaustive enumeration and replay in kirimasim. Expectations are not set to match the fork's results.
3. **Widen the means of checking before the scope.** A change that accepts a new construct goes in only after the generator and the exhaustive enumeration of the random differential test can handle the same construct.
4. **Answer requests from other repositories by ID.** kirimasim-unr's N1–N3 are assigned to stages, and their completion is reported in that repository's documents.
5. **Do not take in source from upstream or other repositories.** Dependencies are pinned, and changes of version are kept apart from changes of function.

## 2. Current state

**2026-12-17.** The [validation record](notes/validation-2026-12-17.md), [handoff](../HANDOFF.md) and section 4 cover work through `83e1af6`. Local tests cover P1.2, P1.3, the P2 examples, selected P3 features, P4a and experimental k-induction. Linux CI passed on `main` at `a9ef35d`. Adoption by the shared specification remains open.

### Original baseline

These are the results of building and checking `09844f7`. The detailed figures are in the [review record](notes/review-2026-12-13.md).

- Bounded model checking of single-clock, one-bit synchronous circuits works. The existing 23 items, the native checker's 21 runs in the shared tests and the examples in the documents all reproduced.
- On 9,821 random designs, the verdicts, the first violating samples, `first_illegal` and the counterexamples matched the exhaustive enumeration.
- Outside the supported scope there were two wrong acceptances: files with syntax errors or a missing `` `include `` were checked, and `default disable iff` was ignored. [PR #1](https://github.com/kurochan001/kirimasim-formal-native/pull/1) fixed both.
- This repository's tests alone missed 3 of the 4 faults injected into the checker. PR #1 added the random differential test, and all 4 are now detected.
- At this baseline there was no CI, version output, time budget option, multi-bit support, combinational logic, hierarchy or unbounded checking.

## 3. Overall order

| Order | Stage | Contents | Requests answered | Start condition |
|---:|---|---|---|---|
| 1 | P1.1 | Closing gaps in input checking, random differential test | Review R1–R6 | Done (PR #1) |
| 2 | P1.2 | CI, build checks, version output, registration in the series | Review R7, R8, R11–R13 | P1.1 |
| 3 | P1.3 | Reporting time budgets, reasons a goal is not reached, signal table | kirimasim-unr N1 | Agreement on shared specification 0.3 (D2) |
| 4 | P4a | Induction within the one-bit scope | kirimasim-unr N2 | P1.3, approval of inputs and outputs (D3) |
| 5 | P2 | Multi-bit values, combinational logic, constants, partial updates, hierarchical labels | Shared specification P2 | M0 complete. M1 onward after D4 |
| 6 | P3 | Arrays, reset, SVA, counterexample replay | Shared specification P3 | P2 |
| 7 | P4 | k-induction and auxiliary invariants | Shared specification P4 | P4a, P2 |
| 8 | P5 | IC3/PDR, introducing unbounded verdicts | Shared specification P5 | P4 |
| 9 | P6 | Performance, portability, resource limits, distribution audit | Shared specification P6 | Any time. Completed after P5 |
| 10 | P7 | Comparison with external tools | Shared specification P7 | P3 |
| Any time | N3 | Review goal generation and plan independent checks | kirimasim-unr N3 and F8 | D6 prototype and point mappings |

![Dependencies between the stages. P1.2 and P2 M0 follow P1.1. P1.3 follows P1.2 and P4a follows P1.3. P2 M1 to M7 follow P2 M0, then P3, then P7. P4 needs P4a and P2 and leads to P5. P6 proceeds at any time and ends after P5. kirimasim-unr uses P1.3 in U1c and P4a in U2b.](diagrams/roadmap.svg)

kirimasim-unr uses P1.3 in U1c and P4a in U2b.

P1.3 and P4a follow the progress of kirimasim-unr. The implementation split (P2 M0) was completed alongside P1.2.

## 4. Work and completion criteria by stage

### P1.1 Closing gaps in input checking

Finished on 2026-12-13 with PR #1.

- [x] Stop on parse and preprocessor errors, and print slang's diagnostics to standard error (R1, R5)
- [x] Reject `default disable iff` (R2)
- [x] Check declaration initializers while reading, and create no output directory on rejection (R3)
- [x] Accept property expressions that are constant false (R4)
- [x] Add the random differential test `native-random-diff` to CTest (R6)
- [x] Turn the 23 inputs confirmed to be rejected into tests

The completion criteria are that the existing 23 items and the added items pass, and that the `report.json` of the native checker's 21 runs in the shared tests is byte-for-byte the same as before the change. Both `-O0` and Release were checked.

After PR #1, a bug was found that read a package or `$unit` variable as the top signal of the same name. `pk::g == g` wrongly gave `BOUNDED_SAFE`. Signals are now accepted only from declarations in the body of the top module, and 2 rejection tests were added.

### P1.2 CI, build checks, version output

On 2026-12-17 both Release and Release with ASan and UBSan passed on macOS arm64. Both Linux jobs also passed 32 tests each in the [first GitHub Actions run](../HANDOFF.md#ci-on-main).

- [x] Configure PR and main builds on Linux with slang via FetchContent, Z3 from the wheel, ccache, cache status and build timing.
- [x] Enable `-Wall -Wextra` for the checker and treat warnings as errors in CI. Both initializer warnings are resolved.
- [x] Configure a second job with ASan and UBSan running the same CTest suite.
- [x] Reject missing and mismatched `CMAKE_BUILD_TYPE` values when configuring `KIRIMASIM_BUILD` (R11).
- [x] Reject shared libraries, disabled threads and enabled mimalloc when importing slang. [Configuration tests](../tests/build_config.py) reproduced a stale header and library search after changing `Z3_ROOT`. Both are now searched on each configure.
- [x] Add `--version`, `--help`, usage without arguments and CLI tests (R8).
- [x] Document the GCC 13.3 and CMake 3.28.3 build and the treatment of `unique if` and `priority if` (R13).
- [x] Document shared test pin updates in the [handoff](../HANDOFF.md#using-the-shared-tests).
- [x] Verify both jobs on main and record cold cache timings.
- [x] Verify both jobs on a PR and compare warm cache timings with the first run. Build time fell from several minutes to [under 20 seconds](../HANDOFF.md#ci-on-main).
- [x] Register with kirima-meta (R12). [kirima-meta#9](https://github.com/kurochan001/kirima-meta/pull/9) pins both checkers and the shared tests by commit in `manifest.toml`. The tests depend on both checkers and kirimasim.
- [ ] Decide whether to align the slang pin with kirimasim. This checker pins `1340a98f`, and kirimasim `main` on December 24, 2026 pins `56f69139`. kirima-meta records the difference in its [list of pinned versions](https://github.com/kurochan001/kirima-meta/blob/main/docs/repositories.en.md#versions-pinned-by-each-repository).

### P1.3 Time budgets, reasons a goal is not reached, signal table (N1)

On 2026-12-17 we implemented the [shared 0.3 proposal](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec-0.3.md) as an option. kirimasim-unr `56fec6f` rejects additional fields on individual properties. The original four arguments retain the existing output. Either a time limit or `--details` enables the new fields. The shared specification is still under discussion.

- [x] Accept positive integers for `--query-timeout-ms` and `--total-timeout-s`. Reject zero with exit code 2 as proposed. Never pass a zero timeout to Z3, where it means unlimited.
- [x] Report the checked prefix, witnesses, completion reasons, effective limits, signal metadata and tool versions.
- [x] Use an unsatisfiable pigeonhole formula in [budget tests](../tests/budget.py) to exercise per-query and total deadlines and preserve earlier witnesses.
- [x] Confirm identical output on 317 legacy runs. The kirimasim-unr L0 example replayed `state_10` and left `state_11` unreached at depth 3.
- [ ] Agree on the field names and activation with consumers and verify N1 integration.

### P4a Induction within the one-bit scope (N2)

**Experimental implementation, 2026-12-17.** See the [CLI](../README.md#one-bit-induction-experimental) and [implementation](../src/induction.cpp). L0 gives all UNSAT for `cp_11` and only closure SAT (01 → 10) for `cp_10`. [Random testing](../tests/random_induction.py) matched enumeration on 1,000 cases (seed 1), replayed 1,696 SAT results and caught a mutation replacing the successor with the current state in closure. Proposed shared fixtures include both L0 goals and a delayed implication whose successor violates an assumption. D3 awaits agreement with the consumer.

Let `s` be the state, `i` the inputs, `I` the initial condition, `A` the assumptions, `T` the transition, `G` the goal and `P` the candidate invariant. The checks are the same three as in kirimasim-unr's specification.

| Check | Formula searched for a counterexample | What it uses from the current implementation |
|---|---|---|
| Initial states included | `I(s) ∧ ¬P(s)` | The initial-value constraints of sample 0 |
| Closure under the transition | `P(s) ∧ A(s,i) ∧ T(s,i,s') ∧ ¬P(s')` | An unrolling of two samples without the initial-value constraints |
| Disjoint from the goal | `P(s) ∧ A(s,i) ∧ G(s,i)` | One sample without the initial-value constraints |

The current implementation builds the per-sample signals, the transition and the checked conditions in separate functions. Adding an unrolling without the initial-value constraints is enough to build the three formulas. For an `assert` with next-cycle implication, it is enough to check that a single transition from any state satisfying `P` does not violate it; no history state is needed.

- [x] The first version uses the negation of the goal as `P` directly. No additional input format is needed. For `cp_11` of example L0, the three checks pass with `P = !(hi && lo)`. `cp_10` stops at the closure check.
- [x] The second version takes auxiliary invariants that people write with RTL signal names, in a form that can be passed without editing the DUT's files. A `P` that refers to inputs is rejected.
- [x] A counterexample to the closure check may start from an unreachable state. Do not report it as a violation; output the pair of states as is.
- [x] Keep the results apart from the bounded check's `report.json`, and write the result of each of the three checks, the `P` and assumptions used, and any undecided solver results. The verdict name `PROVEN` is not used. Whether to accept a result is up to kirimasim-unr.
- [x] Extend the random differential test. Compute the reachable set by exhaustive enumeration until it is closed, and confirm that no goal for which the checker reports all three checks passing is in the reachable set, and that the truth values of the three formulas match the enumeration.

The completion criteria are that the two L0 points give the results above; that examples whose invariant does not contain the initial states, is not closed, or overlaps the goal each stop at the right check; and that the random differential test finds no disagreement.

### P2 Multi-bit values, combinational logic, constants, partial updates, hierarchical labels

**M7, 2026-12-17.** Checked 12 shared `branches` runs, verified 32 witnesses and replayed eight mutant/control pairs. [250 generated fixtures](../tests/instances.py) cover repeated labels, nested instances, both generate loop directions and parameter overrides. Repeated labels in generated scopes are a proposed shared fixture.

**M4, 2026-12-17.** Compared 30 targets across four [L1](../tests/l1.py) configurations. For all 22 hits kirimasim replayed prefixes before and including the hit. The `gu_stall` cover in `guarded_unit` first hits at sample 13, or 14 in functional mode. [Random tests](../tests/structure.py) checked 500 designs and detected the loss of first-match priority. Proposed shared cases combine overlapping `case` items and constant size casts.

**M3, 2026-12-17.** Checked [500 combinational designs](../tests/combinational.py) (seed 1) in two process orders for all 16 input pairs. The test detected swapped conditional branches. Proposed shared cases include repeated use of a derived signal and rejection of combinational cycles.

**Vector progress, 2026-12-17.** M1, M2, M5 and M6 checks cover all 100 vector cases from `43058a8`. With a local build of the fork, `--vectors-both` matched 200 runs, 538 witnesses and 68 replay pairs. Updating shared pins is separate. [Random testing](../tests/vector_diff.py) covered all 20,792 input pairs of 1,000 cases (seed 1). [Directed tests](../tests/vectors.py) detected a build with sign extension changed to zero extension. Proposed shared fixtures include overlapping partial updates, bits driven by separate processes and X/Z erased by two-state conversion.

**M0 complete (2026-12-17).** All 317 bounded reports from shared tests `43058a8`, including the original 21, were byte-identical to the pre-split results at `ccab7a2`. The runner checked 1,463 witnesses and replayed 137 counterexamples in mutant/control pairs with kirimasim 0.6.2. The 57 existing checks and 300 random designs passed, as did the new CLI, configuration and 100 multi-bit rejection checks. A separate build that read a next-cycle antecedent in the current sample failed `irq_ok` at depth 2.

The milestones follow the recommended order of the [handoff](../HANDOFF.md), with the constructs that the target circuits actually use (section 6) added. The order from M2 on is a current proposal.

| Milestone | Contents | Acceptance criteria |
|---|---|---|
| M0 | Split the implementation into reading, intermediate representation, translation to Z3, search and reporting. Behavior does not change | All existing tests and the random differential test pass, and the `report.json` of the native checker's 21 runs in the shared tests is unchanged |
| M1 | Types with width, signedness and declared range. The boundary between Bool and width 1. The representation of multi-bit values in `trace` | Existing `trace` values of 0 and 1 can still be read. Width-2 values round-trip. The format is settled with the shared tests side (D4) |
| M2 | Addition and subtraction, comparison, equality, bitwise operators, reduction, concatenation, replication, fixed selects, the ternary operator, unsized literals, casts | All 16 input pairs and the overflow of a width-2 adder. Reset, hold and wrap-around of a synchronous counter. Sign extension and implicit width conversion checked against exhaustive enumeration |
| M3 | Combinational logic: `assign`, `wire` with an initializer, `always_comb`, `always @*` | Combinational loops are rejected. Results do not depend on evaluation order. A circuit that processes register outputs with `assign` matches exhaustive enumeration |
| M4 | Constants and structure: `parameter`, `localparam`, `$clog2`, `enum`, `case`. `assert` with an action block such as `else $error(...)` | `guarded_unit` and `command_unit` of example L1 are accepted with their default parameters |
| M5 | Partial updates: assignment to bits and ranges, vectors whose bits are driven from different processes | Nonzero lower bounds and ascending ranges, priority of overlapping writes, rejection of multiple drivers of the same bit |
| M6 | FIFO control: occupancy, empty and full with 1 and 3 entries | Simultaneous requests and re-reset checked with both checkers (completion criterion of shared specification P2) |
| M7 | Hierarchical labels: elaboration of submodules, `generate`, parameter overrides | Two instances with the same label are not confused. Property IDs carry the hierarchical name |

In M0 the intermediate representation becomes a typed transition system (states, inputs, initial values, next states, assumptions, checked targets, reachability goals). Expressions carry width and signedness. In this form the contents can be written out as text and inspected, and mapping them to formats such as Btor2 in P5 and P7 needs no rebuild.

The proposed `trace` representation for M1 keeps width 1 as the numbers 0 and 1, as now, and writes width 2 and above as binary strings, most significant bit first. A JSON number wider than 53 bits may be read as a different value depending on the reader. A binary string shows the width and the bit order directly.

Combinational logic (M3) is in neither the handoff's P2 nor the shared specification's P2. It is added here because every target circuit not yet supported uses `assign`.

### P3 Arrays, reset, SVA, counterexample replay

**Variable bit-selects, 2026-12-17.** [Enumeration](../tests/indexing.py) checked 54,536 input combinations on 1,000 designs (seed 217), including signed indices, both range directions and colliding writes. It caught a mutation treating an ascending range as descending. A proposed shared case would write `q[i]` then `q[j]` for `logic [0:3] q`, giving priority to the second write when `i == j`.

**Fixed sequences, 2026-12-17.** [Enumeration](../tests/sequences.py) on 1,500 designs (seed 178) checked fixed delays, consecutive repetitions of an expression, triggers and early failures at the bound. Tests caught a mutation that ignored the span of a repetition. Proposed shared fixtures include a failure of `req |-> ##2 ack[*2]` at depth 3 and the first complete match of the corresponding `cover` at depth 4.

**Small memories, 2026-12-17.** [Enumeration on 1,000 designs](../tests/memories.py) (seed 146) checked dynamic addressing, read/write collisions, partial updates and signed addresses. It caught a swapped mux input. The [four-word example](../examples/ram.sv) replayed in kirimasim with each word and the hit sample checked. A proposed shared case would cover simultaneous reads and priority between partial writes.

**Next-cycle assumptions and sample comparisons, 2026-12-17.** [Enumeration](../tests/random_diff.py) matched 3,000 designs (seed 161) with 4,452 replayed traces. [Sample comparisons](../tests/sampled.py) matched 16,000 ordered pairs on 1,000 circuits (seed 151). Tests detected ignoring next-cycle assumptions and using the most significant bit for an edge. Proposed shared fixtures include a legal but non-extendible prefix and a change confined to the upper bit of an ascending vector.

**Antecedent reachability, 2026-12-17.** `--antecedents` checks triggers after the primary run using the remaining budget. The path must stay legal through the consequent sample. [Enumeration](../tests/antecedents.py) matched on 1,500 circuits (seed 771). At depth 12 the 96 checks against the shared `vacuity.py` detected reading an antecedent one sample late. A bounded miss leaves unbounded reachability open.

**Immediate assertions, 2026-12-17.** The [tests](../tests/immediate.py) compared branches, assumptions, earliest samples and witnesses over all inputs of 1,500 circuits (seed 491). They detected replacing the conjunction of a branch and a cover condition with a disjunction. A proposed shared test would check labels and samples for immediate and concurrent forms of the same FIFO checks.

**Witness replay, 2026-12-17.** The [replay tool](../tools/replay.py) exports a VCD and compares every input and state before each rising edge in the kirimasim waveform. The [tests](../tests/replay.py) exercised 1,000 generated waveforms and detected a fault omitting a child register path. The 429 shared runs at `43058a8` produced 1,764 witnesses with 7,230 verified samples and 179 mutant/control replay pairs using kirimasim 0.6.2 (`f49ffb9c1485`). A shared case could initialize a child register and check the first observation.

**`disable iff`, 2026-12-22.** Conditions on inputs cancel an attempt at any sample from its first through its last. [FAQ Q27](faq.md#q27-when-does-disable-iff-cancel-a-check) states the assumed input timing and the reasons for the unsupported cases. Probes with kirimasim 0.7.1 (`e7a1e0c8ec14`) set these limits:

- A pulse between edges cancels an attempt although every sample is unchanged. Multi-sample assumptions are therefore rejected.
- A register in the condition counts with its value after the edge. Such conditions were rejected at first. The entry on registers below adds them.
- With `n = !rst`, the condition `rst && n` cancels while `n` lags behind `rst`. An `always_comb` block that first writes 1 and then 0 does the same. Properties spanning several samples therefore accept only an OR of terms that each follow one input along one path.

[Enumeration](../tests/disable.py) matched on 1,000 designs (seeds 101 to 110, 100 each), including overlapping attempts, the default condition, same-cycle assumptions and antecedents. A frame-pair search matched on 1,000 counters at depths 32 to 48, with 420 designs hit at sample 8 or later. kirimasim reproduced every failure and cover hit of 200 designs (seeds 7 to 10 and 1222, 40 each). Verdicts and earliest samples matched a local build of the fork based on `2e6dd92` on 500 designs with one term on each side of the implication (seeds 41 to 45). For consequents with several terms the fork reports a failure at the end of the sequence even without `disable iff`, so those were left out.

Tests detected five deliberate errors: ignoring cancellation, omitting the first or the last sample, starting at the trigger instead of the attempt, and ignoring cancellation in `--antecedents`. All 317 scalar reports are byte-identical to those of `ed94c7e`. The 429 shared runs replayed with the same counts as above. Proposed shared cases use `req |=> ack` without a response and reset at the request, at the response and one sample later.

**Asynchronous reset, 2026-12-23.** A reset that is active at a sample has already set the state there, and each gap between edges may contain a pulse. [FAQ Q28](faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset) gives the timing and the `reset_pulses` field. Probes with kirimasim 0.7.1 (`e7a1e0c8ec14`) gave the same values for resets at the start, across an edge and between edges.

[Tests](../tests/async_reset.py) run reset edges, samples, clocked blocks and pending checks one event at a time. The checker matched on 600 designs (seeds 301 to 310, 60 each) with 1,473 witnesses, including two resets of either polarity, registers held during reset, initial values, assumptions, `disable iff` and antecedents. Of these witnesses 120 needed a pulse, and removing any listed pulse broke the witness. A counter search matched on 600 counters at depths 32 to 40, with 148 hit at sample 8 or later. kirimasim reproduced every failure and cover hit of 200 designs (seeds 2 to 5 and 1223, 40 each).

Tests detected six deliberate errors: ignoring pulses, delaying a visible reset by one sample, not resetting at sample 0, not canceling `disable iff` checks during a pulse, canceling a check for a pulse before it starts, and reporting unneeded pulses. All 317 scalar reports are byte-identical to those of `ed94c7e`, and the 429 shared runs replayed with the same counts as above.

The local fork build based on `2e6dd92` treats an asynchronous reset as a synchronous one and reports states at a visible reset that kirimasim does not produce. Verdicts and earliest samples were therefore compared only where those states cannot matter: 300 designs (seeds 51 to 53, 100 each) with one reset for all registers and `disable iff` on it in every property. All matched. A proposed shared case checks `rst |-> !q` and a cover of `!q` after a pulse for one register.

**Resets and `disable iff` on registers, 2026-12-23.** A register or one of its bits can now drive an asynchronous reset, alone or together with inputs, and a `disable iff` condition can read registers. [FAQ Q27](faq.md#q27-when-does-disable-iff-cancel-a-check) and [Q28](faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset) give the timing. Probes with kirimasim 0.7.1 and Icarus Verilog gave the same order of events, except for the last point:

- All registers take their new values at the edge. A register that thereby activates a reset then acts in the same time step, also through a chain of registers, and even if another reset takes it back at once. A register is therefore encoded with two values per edge, the assigned one and the settled one.
- `clear <= 1; if (x) clear <= 0;` runs the reset process twice, and the second run repeats its other branch. Such registers are rejected. The opposite order is harmless.
- A reset that a declaration makes active has no edge. If a wire lies between, kirimasim still clears the register at time zero and Icarus Verilog does not. The checker therefore requires equal initial and reset values, or leaves a register without an initial value arbitrary at sample 0.

`disable iff` counts the value after the edge at the first and at the last sample and every value in between, including one that lasts for no time. Verilator 5.054 used the sampled value instead. Conditions over several samples must stay an OR of terms on one signal each, because a term such as `a != b` could pulse while the registers change.

[The tests](../tests/register_resets.py) run edges, resets, pulses and pending checks one event at a time. The checker matched on 1,500 designs with 3,126 witnesses, 144 of which needed a pulse, and on 1,500 counters at depths 32 to 40, 328 of them with a hit at sample 8 or later (seeds 21 to 30, 150 of each kind). On 4,500 assertions of 1,500 more designs both unbounded modes agreed with a search of all states: 1,915 `INVARIANT_FOUND` and 2,513 `FAILED`, and 1,865 `ALL_UNSAT`, 2,307 `BASE_FAILED` and 259 `STEP_SAT`. The other results were `INCONSISTENT`. For `STEP_SAT` the test only checks that the base has no failure, not that a larger K is needed. Yices answered `unsat` to all 7,584 queries. kirimasim reproduced 1,918 failures and cover hits. Another 230 were not replayed because they may depend on the values at time zero, or because the tool cannot start a register of which a reset sets only some bits.

Tests detected 23 deliberate errors. Two of them, ignoring a value that lasts for no time and ignoring the settled value at the edge, were found only after a chain of three registers was added. All 429 shared reports and 300 random designs with resets or `disable iff` on inputs gave the same bytes as `ca0eeac`, and the handbook gave the same verdicts.

The work also found an error in the earlier support for asynchronous reset. In a reset branch such as `if (SET) q <= 1; else q <= 0;` with a parameter `SET` of 1, the assignment in the skipped branch won. The checker then used 0 as the reset value and could report a wrong failure or miss one. Every version since PR #3 is affected. Skipped branches are now left out, with a test for `if` and `case`.

A proposed shared case has a two-stage reset synchronizer and checks `!ready |-> !q`, together with `disable iff (!ready) d |=> q`, which fails after the edge that raises `ready`.

**Handbook exercises, 2026-12-23.** The 38 exercises are 16 for the FIFO and 22 for the reset at handbook `7293e38`. At first the checker rejected all of them. These additions were needed:

| Construct | Exercises |
|---|---:|
| `$past` in immediate checks under a guard, constant operands with X | 16 |
| Addresses that can select no word or are wider than 12 bits | 16 |
| `for` loops, arithmetic between constants | 38 |
| `+:` and `-:` with a constant base, replicated initial values | 22 |

[The comparison](../tests/handbook.py) now accepts 36 exercises, each at the depth its plan gives (10 or 12). Every one gives the result that the handbook expects within the bound. For the eight exercises that ask for a proof this covers only the bounded part. [P4](#p4-k-induction-and-auxiliary-invariants) covers the rest. All 211 witnesses replayed in kirimasim 0.7.1 (`e7a1e0c8ec14`) with every one of 845 samples equal. kirimasim does not count immediate covers, so the test prints them in the simulated copy. Verdicts and earliest samples matched the local fork build based on `2e6dd92` on 478 goals. The fork calls an unreached cover `INCONCLUSIVE` and omits a check whose guard is constantly false. It cannot read labels in generate blocks, so the test inlines the selected branch for it.

The two rejected exercises are `detect-mutation3` at both FIFO depths. Their reset depends on `(^count) === 1'bx`, which the checker rejected until [2026-12-25](#p3-arrays-reset-sva-counterexample-replay).

A read outside a memory returns any value in the two-state model and X in simulation. [FAQ Q24](faq.md#q24-what-does-an-address-outside-a-memory-read) explains `unknown_reads`. [Enumeration](../tests/memories.py) of every unknown value matched on 600 designs (seeds 401 to 410, 60 each). The report listed such reads for 137 witnesses, exactly where no path at that sample avoids them. [Loops](../tests/loops.py) equaled circuits expanded in Python on 360 designs, and guarded immediate checks equaled `|=>` properties on 360 more (seeds 401 to 406, 60 each). kirimasim reproduced the failures of both sets.

Tests detected eleven deliberate errors, among them running a loop step before the body, reading 0 outside a memory, dropping the check of the guard at sample 0, and accepting an X literal that one of two instances evaluates. All 317 scalar reports are byte-identical to those of `ed94c7e`, and the 429 shared runs replayed with the same counts as above.

**Assignments to parts of a vector, 2026-12-24.** Combinational logic can now use `q[0] = a;`, `q[3:0] = b;` and `assign q[0] = a;` ([issue #14](https://github.com/kurochan001/kirimasim-formal-native/issues/14)). The checker tracks the value of each bit. It can therefore reject a bit that has no value on some path, that has two drivers or that is read before its assignment. Parts driven by separate `assign` statements have separate definitions, so a chain from `c[i]` to `c[i + 1]` as in a carry is not a loop. The bits that one block drives count as one signal outside that block.

The [test](../tests/partial.py) compares random designs with an interpreter that shares no code with the checker, for all 32 inputs each. 2,000 designs (seeds 31 to 38, 250 each) also matched simulation with kirimasim 0.7.1 (`e7a1e0c8ec14`). It detected eleven deliberate errors, such as a reversed bit order, a missed bit that only one side of an `if` assigns, a lost sign and a missed second driver. The reports of the 429 shared cases are byte for byte the same as before. A [generated register block](https://github.com/kurochan001/kirimasim-uvm-template/blob/1c39c8a3f1a06a0536f8687148ea11093521e854/tests/reuse/generated/timer_regs.sv) is accepted too, and its verdicts and hit samples at depth 16 match the fork.

A vector that mixes bits of registers and of combinational logic is still rejected.

**Connections, concatenations and packages, 2026-12-24.** Three requests from kirimasim-uvm-template are done.

- **Open outputs** ([issue #16](https://github.com/kurochan001/kirimasim-formal-native/issues/16)). The port stays a signal of the child, such as `u.full`, and nothing reads it. An open input is still rejected, because its value would be unknown.
- **Outputs connected to anything** ([issue #17](https://github.com/kurochan001/kirimasim-formal-native/issues/17)). If width, sign and range agree, port and signal remain one value, so existing reports do not change. Every other connection is a continuous assignment from the port, with the conversion that slang determines.
- **Concatenations as targets**, in `assign`, `always_comb` and `always_ff`. All parts take their value from the right-hand side as it was before the assignment. A simulator may write the parts in any order, so no bit may appear twice, and in `always_comb` an index may not be a variable.
- **Packages** ([issue #18](https://github.com/kurochan001/kirimasim-formal-native/issues/18)). Imports may stand anywhere, and constants and enum values work in expressions. Signals of a package are still rejected.

The [random designs](../tests/partial.py) now assign to concatenations and connect outputs of children with other widths and signs. 1,600 of them (seeds 303 to 306, 400 each) matched the interpreter on all 32 inputs, and another 180 also matched simulation with kirimasim 0.7.1. Tests detected 21 deliberate errors. The [tests of instances](../tests/instances.py) had expected only that a design is rejected. A second top module was the actual reason in all nine cases, so they now name the reason that they expect.

**Operators, 2026-12-24.** Expressions may use most of the operators that the checker used to reject.

- **Shifts.** A constant amount only moves bits. For a variable amount the solver shifts, with both operands extended so that a large amount moves out every bit. The amount is unsigned, and `>>>` copies the sign only if the result is signed.
- **Products and quotients.** `*` takes any operands. `/` and `%` need a constant divisor other than 0, because a division by 0 gives X.
- **Patterns.** In `casez`, `casex`, `inside` and `==?` the digits `?`, Z and X can match either value. The place in the source decides this. Everywhere else they stay X or Z, also where constant folding would hide them.
- **`unique` and `priority`** change nothing. The checker does not report their violations, and it still rejects a path without a value.
- **`y += a` and `y++`** work in `always_comb`, also for parts of a vector and for concatenations.
- `===` and `$isunknown` are still rejected.

The [new test](../tests/operators.py) nests all operators at random and compares each design with an evaluator that applies the rules for widths and signs on its own. 9,600 expressions (seeds 402 and 502 to 504, 200 designs each) matched on all 32 inputs, and so did 800 random `case` statements. Another 1,440 expressions (seeds 405 and 406) also matched simulation with kirimasim 0.7.1. Tests detected 33 deliberate errors.

**Procedures, 2026-12-24.** One reader now serves `always_comb`, clocked processes and functions.

- **Variables of a block** have a value only from their assignment to the end of the block. A read on a path without an assignment is rejected. In clocked processes blocking assignments may write only such variables.
- **Functions** are read again for each call. They may use only their arguments, their own variables and constants. A simulator would not evaluate a call again when another signal changes, so a function that reads a signal is rejected.
- **`break`, `continue` and `return`** end a path. The checker keeps the exact condition of each path, because assignments to registers and later exits depend on it.
- **A `case` that covers every value** needs no `default`. The checker tries each value of a selector of up to 10 bits against the constant items. An enumeration with unused codes is not covered.
- **Branches that only loop variables decide** are chosen while the loop is unrolled, so `if (i == 0)` can protect `q[i - 1]`.

A [new test](../tests/procedural.py) writes random blocks and functions with variables, loops and early exits and compares them with an interpreter. All 800 programs (seeds 701 to 704, 200 each) agreed for every one of the 32 inputs. Another 120 (seeds 705 and 706) also agreed with kirimasim 0.7.1. slang evaluated some of the calls as constants with the same results. The test first showed a wrong value: the condition of two joined paths was too narrow if a third path had left the function earlier. This was corrected before the change was merged. The verdicts of the 429 shared reports did not change.

**Declarations and first values, 2026-12-24.** Assertions may use names, and registers may get their first values outside the declaration.

- **Named sequences and properties** may have arguments, a clock and `disable iff`, and they may use each other. slang puts the arguments into the body, and the checker reads that body. Variables and recursion are rejected.
- **`default clocking`** gives the clock of assertions without one. A clocking block with signals is rejected, because it would sample them at another time.
- **`$past(x, n)`** is accepted where every attempt has `n` samples behind it. Immediate checks have only one for certain.
- **`initial` blocks** give constants to registers of `always @(posedge clk)`, also in a loop over a memory. Every bit of a register must get a value. Two `initial` blocks for one register are rejected, because their order is open. The language forbids `initial` for a register of `always_ff`. Memories may also have an initializer.
- **`$display`, `$write`, `$strobe` and `$monitor`** are ignored.

A [new test](../tests/declarations.py) nests random named sequences with arguments and compares the results with all input histories up to six samples. All 450 designs agreed (seeds 801 to 803, 150 each), and so did 450 designs with random first values. For another 40 designs (seed 804) kirimasim 0.7.1 replayed the first values. The verdicts of the 429 shared reports did not change.

**Sequences of several lengths, 2026-12-24.** A sequence may match in several ways. `##[1:3]`, `[*1:3]`, `or`, `and`, `intersect`, `within` and `throughout` are accepted, and so is `not` of a sequence as a whole property.

The reader expands a sequence into all its ways to match, at most 256. Each is a list of conditions with sample numbers. For an antecedent and for a cover, each way is an attempt of its own. For a consequent, one way is enough, so a check fails at the first sample at which no way is left. The reader writes this as one condition for each sample, which refers to the earlier conditions with `$past`. Sequences without an upper bound stay rejected, because a bounded search cannot show that they never match. The proofs accept only properties of one length.

A [new test](../tests/ranges.py) nests random sequences and compares them with all input histories up to six samples. For each start it keeps the set of samples at which a match can still end, which is a different method from the checker's. All 1,200 designs agreed (seeds 901 to 904, 300 each). kirimasim 0.7.1 replayed the failures of another 180 designs (seeds 905 to 907). All 31 kinds of deliberate errors were detected. The first version of the test missed nine of them. For example, its `disable iff` read an input that no other condition used. The verdicts of the 429 shared reports did not change.

**Correction to terms from earlier samples, 2026-12-24.** The encoder keeps computed terms for the present and the preceding sample if a design has wires. A condition that looks back two samples or more, such as `y == $past(w, 3)`, took the place of one of them while terms for it were still being built. A term was then stored under the wrong sample. If a sequence such as `[*1:3]` read the same condition at several samples, one of them could be checked at the wrong sample. An unreachable `cover` could then be reported as `COVERED`, and a failure could be missed. This was possible from [PR #30](https://github.com/kurochan001/kirimasim-formal-native/pull/30), which added `$past(x, n)`, until this correction. A sample now keeps its terms as long as they are in use. The existing random tests had no wires in such designs. The [test of sequences](../tests/ranges.py) now uses wires everywhere and has designs in which each match would need a wrong sample. These found the error in 18 of 160 designs with the old version and in none with the new one.

**Selections with any index, 2026-12-24.** Bit and part selects accept any expression as an index, such as `q[i + 1]`, `q[i * 4 +: 4]` and `mem[a][i -: 2]`. Before, every value that the type of the index can have had to select bits of the vector. As in simulation, a read gives unknown values for bits outside the declared range, and a write does not change anything there. A selection that lies partly outside is exact for each bit. The report lists such reads under `unknown_reads`, as it does for memories.

To keep designs with a fitting index free of unknown values, the reader works out the lowest and the highest value and the step of each index from its expression. The result may be too wide but never too narrow, because a value left out would hide behavior. A selection is rejected only if no value of the type can reach the vector.

A [new test](../tests/selections.py) compares reads and writes with an evaluator for every input. It also checks that unknown bits can take both values and that known ones cannot. All 240 designs and 1,920 further indices agreed (seeds 1001 to 1004), and kirimasim 0.7.1 replayed the witnesses of another 30 designs (seed 1005). Of 41 kinds of deliberate errors, 38 were detected. The other three cannot change a verdict. The first version of the test missed 13 of them, most in the calculation of the lowest and highest values, so a part with chosen indices was added. The verdicts of the 429 shared reports did not change.

**Packed types, 2026-12-24.** Packed structures, unions and arrays with several dimensions are accepted as signals, ports, arguments of functions and words of a memory. Members and indices can follow each other in any order, as in `q[i].data[3:0]`, and assignment patterns such as `'{valid: 1, data: a}` can give the values.

Each value stays one vector in the model. The reader follows a path such as `q[i].data[3:0]` step by step and works out which bits of the vector each step can select. An index outside its own dimension selects nothing, even if the vector has bits at that place, because these bits belong to another element. A reported invariant names single bits as the source does, such as `q[1][3]`, so that it can be used as an assertion.

The first version was slow for large arrays, because each write to one element built the whole vector again. The encoder now computes such registers in pieces, and reads choose the element with a balanced tree. An array of this kind now takes about as long as the same memory.

A [new test](../tests/packed.py) nests random types and compares reads and writes of random paths with an evaluator for every input. It finds the bits of a path from the declarations alone. All 600 designs agreed (seeds 1101 to 1104), and kirimasim 0.7.1 replayed the witnesses of another 40 designs (seed 1105). Of 37 kinds of deliberate errors, 36 were detected. The other one cannot change a verdict. The verdicts of the 429 shared reports did not change.

**Unpacked arrays, 2026-12-24.** Until now an unpacked array worked only as a memory that a clocked process writes word by word. It can now also be copied, compared and initialized as a whole or in slices, be driven by combinational logic, connect to ports of children and be used in functions, blocks and parameters. `foreach` and `repeat` are accepted as well.

The model has two forms for them. A memory still consists of one register per word, so nothing changes for existing designs. An array driven by combinational logic becomes one long vector, in the same way as a packed array, and can have several dimensions. The choice depends on the driver and not on the declaration. It is therefore made before the first expression is read.

Arrays as inputs of the top module, arrays of which only a part is driven and memories with several dimensions [came later](#p3-arrays-reset-sva-counterexample-replay).

A [new test](../tests/arrays.py) compares random designs with lists of elements in Python for every input. It covers different ranges and directions, slices, instances and functions. All 800 designs agreed (seeds 1201 to 1204), and kirimasim 0.7.1 replayed the witnesses of another 40 designs (seed 1205). All 25 kinds of deliberate errors were detected. The first version of the test missed some of them, such as errors in slices with a variable start, so fixed cases for these were added. The verdicts of the 429 shared reports did not change.

**`bind`, arrays of instances and `u.q`, 2026-12-24.** Properties can now stay in a module of their own and be attached with `bind`, to every instance of a module or to chosen ones. Instances can form arrays with any number of dimensions, and expressions can read signals and parameters of other modules, such as `u[2].q` or `m.u.count`, downward and upward. Assignments to such signals are rejected.

slang resolves the names and the connection of each element, so the model did not change. The reader now walks through arrays of instances and accepts names of signals in other modules when it reads. Labels and registers in the report have the same names as in the source, such as `u[1][-1].props.full`. An invariant for a design with several modules can therefore be added to the top module as an assertion.

A [new test](../tests/scopes.py) puts random modules alone, in arrays and in generate blocks, binds a second module to each and compares all connections with the signals inside. All 600 designs with 3,281 instances agreed (seeds 1301 to 1304), and kirimasim 0.7.1 replayed a failure of another 40 designs (seed 1305). A FIFO with bound properties is checked in all modes. Of 7 kinds of deliberate errors, 6 were detected. The other one cannot change a verdict. The replay tool rejected names with two indices, such as `u[1][0].q`, and now accepts them. The verdicts of the 429 shared reports did not change.

**Operators on properties, 2026-12-24.** Assertions and assumptions can combine whole properties with `not`, `and`, `or`, `implies`, `iff`, `if` and `case`, put an implication inside another one, and shift a property with `nexttime`, `always [1:3]` and `eventually [1:3]`. Sequences can use `first_match` and repetitions of zero, such as `[*0:3]`. `s1 #-# s2`, `s1 #=# s2`, `cover sequence` and `restrict property` work as well.

A property becomes a list of [clauses](../src/property.cpp). Each has a condition and the ways to satisfy it once the condition has matched. Every operator turns clauses into clauses, so the search and the proofs did not change. A clause fails at the first sample at which its condition has matched and no way is left. The result does not depend on how a property is written, and the report gives the earliest failure.

A [new test](../tests/properties.py) builds random properties and works out for every input history whether each attempt holds, has failed or is still open, with the rules of the standard. All 800 designs with 4,800 assertions agreed (seeds 1401 to 1404), and kirimasim 0.7.1 replayed failures of another 60 designs (seed 1405). All 39 kinds of deliberate errors were detected. A property is limited to 256 cases, which `iff` and `or` between long properties can exceed.

**Sequences without an upper bound, 2026-12-24.** Sequences can use `##[1:$]`, `[*0:$]`, `[->2]` and `[=2]`, and properties `until`, `until_with` and `always` at any place. Bounded checks accept them in antecedents, consequents, covers and assumptions.

A sequence with an upper bound still becomes a list of all its matches. The others become [automata](../src/automaton.cpp) with states that each take one sample. A state holds if its conditions do and some attempt came there from the sample before, so all attempts share the states, and each sample adds terms of the same size. This answers whether *some* attempt matches, which is what an antecedent, a cover and `not` ask. In a consequent *every* attempt must match. There the reader builds a second automaton that follows all states one attempt can be in at once, and ends where none is left. The property then says that this automaton never matches. `p until q` becomes such an automaton as well.

Some properties have no counterexample with an end, such as `req |-> ##[1:$] ack`, `s_until` and `s_eventually`. A bounded check would always pass, so they are rejected. The proofs reject open sequences too, because a step would have to start with attempts from before its first sample. A repetition such as `b[->1]` asks for `b` and for its opposite. In simulation X is neither, so the checker rejects a `b` that can read outside a vector there.

A [new test](../tests/unbounded.py) works out for all input histories where each match can end. In 360 random designs, 2,562 goals agree, 2,095 of them with a failure or hit. It also compares each form with the same one with a large number instead of `$`, on 720 designs with resets, conditions on registers and unknown bits. This showed the difference for X above during development. The tests found all 52 deliberate errors in the new code.

**Interfaces, 2026-12-24.** Modules can share signals through an interface, with or without a modport. An interface can have parameters, logic and assertions of its own, stand in an array and contain other interfaces. slang resolves a name such as `bus.valid` to the signal in the connected instance, so the reader treats it like any other signal there. Two rules changed. A module may assign a signal of an interface, and an entry of a modport stands for the signal of the same name. Entries that rename a part of a signal are rejected, and so is an interface port of the top module, because its signals would have no values. The clock port of a child can now have any name, and clocking blocks with signals no longer stop the check if nothing uses them.

The [test](../tests/interfaces.py) builds random interfaces and repeats all of their logic in the top without an interface. Every signal must agree with its copy at every sample. All 800 random designs agree, with 504 covers reached, and 40 more agree in kirimasim as well. The tests found 12 of 14 deliberate errors. The other two change nothing. One removed a check that was not needed, which is now gone, and slang rejects every design that the other would have let through.

**Functions and tasks, 2026-12-24.** A block can call a task or a `void` function, with `output` and `inout` arguments. The body is read in place of the call, on the same paths as the statements around it, and the outputs are assigned at the end. So it can assign what the caller can, with nonblocking assignments in a clocked process. A function with a value can now also read signals, but only where simulation agrees. The standard lets `always_comb` run again when a signal changes that a function in it reads. It does not do so for a task, and `assign` and `always @*` follow only the arguments. In those places a body that reads another signal is rejected. An argument with a known value that the body does not change decides loops, branches and indices there, as a loop variable does.

The [test](../tests/procedural.py) for blocks and functions now moves random groups of statements to tasks and passes the variables that they use as arguments. All 800 random programs agree with the interpreter for every input, and 120 more agree in kirimasim as well. The tests found 30 of 34 deliberate errors. The other four change no result.

**Memories with several dimensions, 2026-12-24.** A register can now be an array such as `logic [7:0] mem [2][1:4]`, with any number of dimensions and up to 256 words in all. Each word stays a register of its own, with a name such as `mem[1][3]`. A row can be read, assigned and compared as a whole, also with a variable index. Each dimension is decoded separately, so a read is a tree of small choices instead of one comparison for each word. If an index can select nothing, the whole read is one unknown value and a write does nothing. The expressions for memories with one dimension did not change. An array driven by combinational logic can now have more than 256 words with one dimension as well.

The [test](../tests/arrays.py) for unpacked arrays now also draws memories with up to three dimensions. It assigns elements, rows, slices and everything, and compares the words after the clock edge for every input, as well as a word and a row that the inputs of the next sample select. All 800 random designs (seeds 2001 to 2004) agree with the reference, and 40 more agree in kirimasim as well, registers included. The tests found 28 of 30 deliberate errors. The other two only list unknown reads that a witness does not need, and those are removed anyway.

**Names and edges of the clock, 2026-12-24.** The clock of the top module can have any name, and a design can use its falling edge. No option is needed. The checker takes the one input that appears in every event of all processes and properties, also through the ports of children, interfaces and `bind`. An asynchronous reset can be in every event as well, but some process also reads its value, which a clock never allows. If no input or several inputs fit, the design is rejected. A wrong choice could not hide anything, because every event must still name exactly this clock and edge. The report names the clock only if it is not the rising edge of `clk`, so existing reports did not change, and the replay tool reads that entry.

The [new test](../tests/clocks.py) runs the random designs of seven other tests with a checker behind a small program that renames the clock, or uses the falling edge, before each run. All 868 designs kept their verdicts, traces and proofs. These designs were not replayed. Five witnesses of fixed designs with other names and edges were replayed in the simulator. All 15 kinds of deliberate errors in the search for the clock and in the reports were found. The shared tests and the handbook exercises gave the same verdicts as before.

**Forms of older and of large designs, 2026-12-24.** To see what real designs need, a trivial `cover` was attached to each of 525 modules of four public designs (OpenTitan, VeeR EH1, Vortex and XuanTie E902) and checked at depth 2. 171 of them could not be tried, because the script did not find a clock, all files or the right settings. Of the other 354, the version before this change accepted 104. The most frequent reasons were small things, and these forms are now accepted.

- **Files with several modules.** The top is the module named on the command line.
- **Headers of the older style**, `module m(clk, d, q); input clk; …`.
- **Event lists**, `always @(a or b[3:0])`. The list must have every bit that the block reads. If one is missing, simulation keeps an old value until something else changes, so the design is rejected.
- **Arrays as inputs of the top.** Each element is an input such as `a[2]`. The new entry `arrays` in the report gives the declared ranges, and the replay tool builds the array from it.
- **Wires that only pass the clock on**, also through a child.
- **Signals without a driver, and assignments from the clock such as `assign unused = ^{clk, en};`**, as long as nothing reads the result. Before, one unused bit was enough for a rejection.
- **Checks of parameters** in `initial` blocks. They are evaluated, and one that fails rejects the design.
- **Streams**, `{<<8{a}}`, type parameters, and processes that drive different members of one structure by a variable index.

The version with these forms accepts 200 of the 354 modules. The rest needs several clocks (62), values with X (41), memories with more than 256 words (27) or an interface as a port of the top (7), or has one of a few rarer reasons.

The [new test](../tests/styles.py) builds blocks with event lists and knows every bit that they read. A list with exactly these bits must agree with `always_comb`, and the same list without one of them must be rejected. Tests with 600 random designs of each of four kinds passed. In the simulator, all 40 random blocks agreed with `always_comb`, and 29 of them no longer did without one bit of the list. Of 56 kinds of deliberate errors the tests found 55, and the last one does not change anything.

Random covers and assertions were also attached to registers of the accepted real modules. All 4,051 witnesses were replayed in the simulator without a difference. On 172 modules the fork checked the same goals. 1,799 had the same verdict and the same sample in both, 1,345 of them reached. 56 more were reached only through a reset pulse between clock edges, which the fork does not consider, and one was undecided. For this comparison, `inside` in the conditions of generate blocks was rewritten with `==`, because the fork [drops every branch](https://github.com/kurochan001/kirimasim-formal/issues/10) of such a block without a warning.

**Correction to blocks that nothing starts, 2026-12-24.** Unlike `always_comb`, a block with `always @*` does not run by itself at time 0. It waits until a signal that it reads changes, and a register with a first value in its declaration does not change at the start. With `logic q = 0; always @* y = ~q;`, `y` is therefore unknown in simulation until `q` changes. Every version before this one took `y` as 1 and could report `BOUNDED_SAFE` for an assertion that fails at sample 0 in simulation. The checker now rejects such a block and names `always_comb` as the way out. The same holds for first values from `initial`, where the order of the blocks at time 0 would decide.

Blocks that also read an input, a wire or a combinational result run at time 0 and are still accepted. So are blocks that read only registers without a first value, because these are unknown in simulation as well. The [test](../tests/styles.py) goes through all pairs of nine kinds of signals and compares the start of each block with the simulator. No handbook exercise, no shared test and none of the accepted real modules has such a block.

**Memories with up to 16,384 words, 2026-12-24.** A memory could have 256 words, and even those could hide a result. The solver of a group found a hit, and then the whole design had to supply the values of all other signals. Z3 searched over every word of the unrelated memories, often until the time limit, and the hit was reported as `INCONCLUSIVE`. Next to a memory of 256 words with 32 bits, a cover that does not read it gave no result even with 20 s for a query instead of the default 3 s.

The checker now chooses these values itself. The part of the goal is fixed, the signals of the other assumptions come from the solver that has all of them, and every other input and first value is zero. The rest is computed, and the complete path is checked once more against all assumptions and the goal. The [architecture page](architecture.md#groups-of-goals) shows the steps. A hit counts as soon as this is done. If a signal or a limit stops the run while needless reset pulses are removed, the hit stays in the report.

| Memory beside the goal, 32 bits | Before | After |
|---|---|---|
| 256 words | `INCONCLUSIVE` | Hit in 0.02 s, 42 MiB |
| 4,096 words | Rejected | Hit in 0.4 s, 195 MiB |
| 16,384 words | Rejected | Hit in 2.1 s, 666 MiB |

Times are CPU times at depth 8. The new limit is where the report and the memory use are still reasonable. A similar check with 65,536 words took 7 s and 1.4 GB. The limit does not promise a verdict for goals that read such a memory. Reads and writes are still expanded for each word, and with 1,024 words of 32 bits a goal about written data needed 18 s at depth 6, far more than the default limit for one query.

In a survey of 2,218 modules of public designs, 64 had been rejected only because of the number of words. 28 of them are now accepted, and a cover on each was reached in 0.1 to 4.4 s. Five have even larger memories, and the others contain values with X or another unsupported form. Random goals were attached to registers and words of these 28 modules. All 464 witnesses were replayed in the simulator without a difference. The fork decided 142 of the same goals, all with the same verdict and sample.

The replay tool now takes the name of a memory, as in `--deposit mem`, instead of one option for each word.

**Following the accesses to a memory, 2026-12-24.** The bounded search no longer has a variable for each word of a memory. A read takes the data of the last earlier write with the same address. If there is none, it takes the first value of the word, which is a function of the address. The [architecture page](architecture.md#memories) compares both ways. This works because sample 0 is the initial state, so every write since then is known. A proof looks at a step from any state and still uses the words, and so does the check of each complete witness.

| Goals about written data, 32 bits | Depth | Words | Accesses |
|---|---:|---|---|
| 64 words | 6 | 1.0 s | 0.01 s |
| 64 words | 12 | One of two `INCONCLUSIVE` after 4.7 s | 0.03 s |
| 1,024 words | 12 | Both `INCONCLUSIVE` after 4.1 s, 260 MiB | 0.07 s, 48 MiB |
| 16,384 words | 12 | Both `INCONCLUSIVE` | 1.1 s, 391 MiB |

Times are CPU times with the default limits. One goal says that a read returns what was written last, the other covers a read of an older write. Of the [benchmarks](notes/performance-2026-12-24.md#following-the-accesses-to-a-memory), `pipeline` needs 15 to 67 times fewer instructions.

- The search uses the words if something else than a clocked assignment to an element touches them. This is so if the memory is copied as a whole, belongs to an asynchronous reset, is read by a `disable iff`, or has different first values. More than eight writes after unrolling the loops also lead there, because the work grows with their number.
- The [test](../tests/accesses.py) compares both ways on random designs. A second version of each design has an assertion that always holds and reads the memory in its `disable iff`, so the checker uses the words. Verdicts and samples must be the same. The test found two crashes in the first version of this change, a memory that no write can reach and a read that never selects a word. The [test of older forms](../tests/styles.py) found a third one, an array of which the design uses only one word.
- Of 26 kinds of deliberate errors the tests detected 24. One more changes only the time, and the last one leaves out a check that another one repeats.

**X literals, 2026-12-24.** Designs contain `default: y = 'x;` where any value will do. The checker used to reject every X, and now each X bit has any value at each sample. [FAQ Q35](faq.md#q35-what-does-the-checker-do-with-1bx) explains the results.

- The checker accepts an X where the design evaluates it while it runs, also in functions, in loops and as the first value of a register. Each evaluation has values of its own.
- slang evaluates some expressions itself while it builds the design, such as parameters and generate conditions. There an X could become 0 or select one branch, so it is still rejected. For the same reason the checker no longer lets slang fold an expression with an X.
- A witness that needs no X comes first. If there is none at that sample, `unknown_reads` names the place in the source, as in `"literal":"arbiter.sv:12:20"`.
- Comparisons with X, any use of Z except in patterns, and an X in a property are still rejected.

In the survey of public designs, 468 modules had stopped at an X. 454 of them are now accepted. The other 14 need a Z as the value of an enumeration (12) or have more than 16,384 memory words (2). Random goals were attached to registers of 448 modules. All 1,752 witnesses that need no X were replayed in the simulator without a difference. The other 34 need a certain value of an X.

The [new test](../tests/x_literals.py) gives a second version of each random design a free input for every X. On 1,400 designs (seeds 11 to 14, 350 each) all verdicts and samples were the same. It also runs each witness without `unknown_reads` again in an evaluator, with other values for all X, and the goal must still be hit. In the simulator 251 of 253 such witnesses gave the same values. The other two show an X although no value changes the result, as in `w ^ w`. Of 36 kinds of deliberate errors the tests detected 31. Two of the others change only the time, two leave out a check that another one repeats, and the last one can name more X in the report than necessary.

**Several clocks, 2026-12-25.** The checker used to need one clock for the whole design. Now each process and each property can use its own clock, as long as every clock is an input of the top. As decided in D10, nothing is assumed about the relation of the clocks. [FAQ Q36](faq.md#q36-how-does-the-checker-treat-several-clocks) explains how to read the results.

- A sample is a time at which at least one clock has an edge. Each clock becomes a free input that says whether it has one, and the registers of the other clocks keep their values. The encoder and the search needed no change for this.
- `|=>`, `##1` and `$past` follow the edges of the clock of the property. Any number of samples can lie between two of them, so added registers carry each attempt from one edge to the next, as in the proofs of assertions without an upper bound.
- `--k-induct` and `--find-invariant` work as before. `--induct` and `--antecedents` still need one clock.
- The report has the entry `clocks`, and each clock appears in `trace`. The [replay tool](../tools/replay.py) raises the clocks in the same order. Reports for one clock stay the same.
- Metastability is not modeled. A clock made by logic or by a register was still rejected.

The comparison with an event simulator found one behavior that the first version missed. If only the first value of a register makes an asynchronous reset active, there is no edge, and a register of another clock without a first value keeps any value until its own clock has an edge. The checker now rejects this form if there are several clocks.

In the survey of public designs, 133 modules had stopped at their clocks. 106 of them are now accepted. The others have a clock that is no input of the top (5), an unsupported form of reset (4) or one of several rarer reasons. Random goals were attached to registers of the accepted modules. 408 witnesses were replayed in the simulator without a difference.

The [new test](../tests/several_clocks.py) compares random designs with two or three clocks with the event simulator for every order of the edges. All verdicts and samples agreed on 240 designs in bounded checks and on 240 in proofs. It also gives the designs of ten other tests a second clock, which may not change any result. Of 43 kinds of deliberate errors the tests detected 40. The other three change no verdict: two repeat what another place already does, and one only makes the search slower.

**Gated clocks, 2026-12-25.** Large designs stop the clock of a block while it has nothing to do. The checker now accepts such a clock if logic or a cell makes it from an input with a latch that holds the enable. This is the second step of D10. [FAQ Q37](faq.md#q37-how-does-the-checker-treat-a-gated-clock) shows an example and lists the forms.

- A gated clock is not a new clock. It has an edge exactly when its source has one and the enable is true just before. A process on it becomes a process on the source with one more condition, so nothing has to be assumed about the order of the two.
- The latch is read as combinational logic. This is right only for reads at the edges of its own clock, so any other read of it is rejected. Without a latch, or with an enable that can change while the clock is active, the gated clock could have edges between two samples. These forms are rejected as well.
- An asynchronous reset works while the clock is stopped. Gates can follow each other, and inverters can lie between them.
- `--k-induct` and `--find-invariant` work as before. `--induct` and `--antecedents` need one clock without a gate. A gated clock does not appear in the report.
- A port of a child with the name `clk` had to be connected to a clock. This rule is gone, because the events already show which signals are clocks.

A gated clock that is one bit of a vector is still rejected, and so are clocks from a register or a multiplexer.

The survey of public designs turns gating off where it can. For this change, 108 modules of three public processor cores were read again with their real gating cells. The checker accepted 4 of them before and 66 now. Of the other 42, 21 use one bit of a vector as a clock. Random goals were attached to registers of the accepted modules. 321 witnesses from 54 modules were replayed in the simulator with the same cells and without a difference. In the survey itself, 948 of 1,054 modules are accepted instead of 946, and none is lost.

The [new test](../tests/gated_clocks.py) puts random gates, cells and inverters between the clocks and the processes, and compares the designs with the event simulator. All verdicts and samples agreed on 240 designs in bounded checks and on 240 in proofs. It also puts the designs of ten other tests behind a gate that is always open, behind a free gate and behind two inverters, which may not change any result. Of 51 kinds of deliberate errors the tests detected 49. The other two change no verdict, because another place already does the same.

**Clocks in vectors, 2026-12-25.** A design with many parts often keeps their clocks in one vector and connects `.clk(bank_clk[i])` to each part. The checker now accepts such a clock. It can be one bit of a vector, a structure or an array, as an input of the top or behind a gate.

- Each bit is a clock of its own and has its own driver. Ports, concatenations, `{4{clk}} & held` and arrays of instances can pass on the whole vector.
- The indices must be constant. Nothing can read a signal that has a clock in one of its bits, because its value between two edges is not part of the model.
- In the report, a clock that is one bit of an input also has the entry [`vector`](reference.md#signal-table-limits-and-versions). The replay tool uses it to drive the input as a whole.

**This change also corrects an error in every version since [#49](https://github.com/kurochan001/kirimasim-formal-native/pull/49).** With `assign g = clk_a; assign g = clk_b;` on a wire `g`, the checker followed only the first driver. Processes at `g` then ran at the edges of `clk_a` alone, and the verdict could be `BOUNDED_SAFE` for a clock that is unknown whenever the two inputs differ. Two outputs of children on one wire were read in the same way, and so was an input of the top that the design also drives, as with `input wire clk` and `assign clk = x;`. All of these are now rejected with `expected one driver of the clock g`.

Of the 108 modules of the three processor cores, 76 are accepted instead of 66, and none is lost. No module stops at one bit of a vector any more. The other 32 stop for other reasons, such as signals without a driver, source that slang rejects, or more than 4,096 bits. 360 witnesses from 63 modules were replayed in the simulator with the real gating cells and without a difference. In the survey of public designs, 949 of 1,054 modules are accepted instead of 948, and none is lost.

The tests of several and of gated clocks now also put their clocks into vectors, structures and arrays with any range. Of 44 kinds of deliberate errors they detected 41. The other three change no verdict, because another place checks the same.

**Both edges of one clock, 2026-12-25.** Some designs use both edges of a clock. A JTAG port, for example, takes data at the rising edge and changes its output at the falling one. The checker used to reject the second edge. Now each process and each property can use either of them. [FAQ Q38](faq.md#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock) shows an example.

- Every edge is a sample, so a depth of 20 covers ten cycles. The two kinds of edges take turns, and either one can come first. As with several clocks, nothing else is assumed.
- The clock has two entries in `clocks`, and `trace` tells the edges apart with `posedge clk` and `negedge clk`.
- `--k-induct` and `--find-invariant` know the level of the clock before each sample. An invariant can refer to it by the name of the clock.
- One process with both edges in its event was still rejected at first and is [accepted since 2026-12-26](faq.md#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock). A gated clock had only the edge that its gate passes on, until 2026-12-27. A latch can be read only at the edge that closes it.

A simulator already sees an edge at time 0, when the clock gets its first value. It belongs to no sample, but it can change registers that use this edge. The testbench of the [replay tool](../tools/replay.py) keeps the first values of the registers and restores them before sample 0.

In the survey of public designs, 963 of 1,054 modules are accepted instead of 949, and none is lost. Most of the 14 new ones belong to JTAG debug ports. Random goals were attached to registers of these 14 modules, and all 123 witnesses were replayed in the simulator without a difference.

The [new test](../tests/both_edges.py) runs the designs of the tests of several and of gated clocks with clocks of which both edges count, against the same event simulator. All verdicts and samples agreed on 144 designs in bounded checks and on 144 in proofs. The test also gives the designs of ten other tests a process at the other edge of their clock. Their results stay the same, with two samples in place of each. All 28 kinds of deliberate errors were detected.

**Constants with X and Z, 2026-12-25.** Packages often define a value such as `NONE = 'x` or `OPEN = 'z` in an enumeration, and decoders give names to patterns such as `7'b1??0011`. The checker used to reject the whole design at such a declaration, even if nothing read it. Now it looks at each place that reads the constant. [FAQ Q35](faq.md#q35-what-does-the-checker-do-with-1bx) explains the meaning of an X.

- Where the design reads the constant while it runs, each X bit has any value, as if the literal were there. In a pattern X and Z match either value.
- In a generate condition, a range or an operator of another constant, slang would compute a value itself. The checker rejects the constant there, and also a constant that a function with an X computes.
- A two-state type turns an X into 0 without a message. Reading such a constant is rejected, also if only one member of a structure is concerned. A Z as a value and an X from a division by zero stay rejected as well.

In the survey of public designs, 977 of 1,054 modules are accepted instead of 963, and none is lost. All 14 had stopped at an unused `'z` in the same package. Random goals were attached to registers of these modules. For 13 of them all 96 witnesses were replayed in the simulator without a difference. For the last one the simulator does not accept first values for a memory.

The [test of X literals](../tests/x_literals.py) now gives about half of the values with X a name, as a parameter, a value of an enumeration, a member of a structure or a part of another constant. On 600 designs (seeds 21 to 24, 150 each) all verdicts and samples agreed with those of the designs with a free input for each X. All 36 kinds of deliberate errors were detected.

**Resets that need several signals, 2026-12-25.** A reset often passes a multiplexer for a scan mode, such as `scan_mode ? scan_rst_n : rst_n`, or a gate that lets software hold it back. So far one signal alone had to be enough to make a reset active. Now a reset can be any function of one-bit inputs and register bits that no delay of a gate can falsify. [FAQ Q28](faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset) explains what this means for the results.

- Between two samples the inputs can go through several combinations of values. One of them can reset a register that takes part in the next reset, so the order counts. The checker allows as many changes as can matter: one for each function, and one for each other pulse that can influence a function or cancel an assumption that spans samples. Designs without such a reset keep their formulas and reports.
- While the inputs stay the same, one register alone must be enough to make the reset active. Two registers that change at the same edge could otherwise cause a glitch. A reset is also rejected if only the glitch of a changing input could make it active.
- `reset_pulses` numbers the changes in `moment`, and the replay tool repeats them in this order.

In the survey of public designs, 983 of 1,054 modules are accepted instead of 977, and none is lost. Of 108 modules of three public processor cores 79 are accepted instead of 76. Random goals on registers of these nine modules gave 273 witnesses in seven of them, and every replay agreed. For the other two the testbench cannot set the first values of some registers.

The [new test](../tests/reset_functions.py) writes random functions with random gates. A model in which each gate can see a change earlier or later than the others decides whether a function is safe. On 960 functions (seeds 21 to 24, 240 each) the checker accepted no unsafe one. It rejected 18 safe ones of the kind `a & b | a & !b`, in which `a` alone decides. An event simulator then checks designs with such resets, 480 in bounded checks and 240 in proofs. For 3,840 pairs of states it also follows every sequence of input changes between two samples until nothing new appears. All verdicts and samples agreed. A directed case needs five changes in a fixed order. The tests of several clocks, gated clocks and both edges use the new designs as well. Of 50 kinds of deliberate errors 48 were detected, and the other two change no result.

**Delays, 2026-12-25.** Many designs write `q <= #1 d` to make waveforms easier to read. The checker rejected every delay. Now it leaves delays in nonblocking assignments, continuous assignments and nets out, under the assumption that each of them is over before an input or a clock changes again. The report names this assumption, as [FAQ Q39](faq.md#q39-how-does-the-checker-treat-delays-such-as-q--1-d) explains.

- The assumption alone is not enough, because delays also change the order of what follows one edge. If the first of two assignments has the longer delay, it arrives last. A register that a reset from another register clears at the same edge can get its data after the reset. A `disable iff` that reads a delayed register sees its old value right after the edge. The checker rejects these designs.
- The replay tool gives such a design a period of 10,000 ns, so that all delays fit in.

The [new test](../tests/delays.py) adds random delays to designs of the other tests. Of 811 such designs (seeds 11 to 13) 545 kept all verdicts and samples, 247 were rejected for one of the known reasons, and 19 had been rejected without delays as well. In addition the simulator ran designs with and without delays side by side, while the inputs changed at random times. All 47 designs that the checker accepts behaved in the same way. Of the 153 that it rejects, 49 really differed. The tests detected all 24 kinds of deliberate errors.

In the survey of public designs 984 of 1,054 modules are accepted instead of 983, and none is lost.

**Two processes for one register, 2026-12-25.** The usual model of a dual-port RAM has one process for each port, and both assign the memory. The checker reported `multiple drivers`. Now two processes with `always` may assign the same bits, as [FAQ Q40](faq.md#q40-how-does-the-checker-treat-two-processes-that-assign-the-same-register-or-memory) explains.

- If both assign the same bit at one edge, the last one wins, and the standard leaves the order open. The model has the assignments of the first process twice, before and after those of the second one. The copies apply only if a value says so that is open at each sample. If the evidence needs a certain order, the report names the process that has to run last.
- This covers every order of two processes. Three processes for one register are rejected, and so are pairs that form a circle. An asynchronous reset or a delay of such a register is rejected as well.
- The search that follows the accesses of a memory works here too. For a dual-port RAM with 1,024 words of 32 bits it finds both orders and shows that no third value can appear.

In the reference of the [new test](../tests/writers.py) one process holds all assignments, and an input tells which part comes last. In 600 random designs (seeds 11 to 13) all verdicts and samples were the same, also with two clocks. The simulator confirmed 806 witnesses when it ran the reference with the reported orders. The tests detected all 21 kinds of deliberate errors.

In the survey of public designs 987 of 1,054 modules are accepted instead of 984, among them all three dual-port RAMs that were rejected before. None is lost.

**A race between a reset and its test, corrected 2026-12-25.** In every version since [#3](https://github.com/kurochan001/kirimasim-formal-native/pull/3) the checker accepted a reset such as this one.

```systemverilog
wire rst = !rst_n;
always_ff @(posedge clk or negedge rst_n) if (rst) q <= 0; else q <= d;
```

When `rst_n` falls, the standard lets the simulator run the process before or after it updates `rst`. If the process runs first, it still reads 0 and does not reset `q`. The checker knew only the other order, so `!rst_n |-> !q` was `BOUNDED_SAFE`. With two more wires between `rst_n` and `rst`, kirimasim 0.7.1 left `q` at 1 until the next clock edge. Such a design is now rejected, and the message names the wire that can be late. The `if` may read the signal of the event itself and everything that this signal is made from.

The error came to light when the simulator did not repeat a witness of a random design. In the survey of public designs none of the 987 accepted modules has such a reset. The [tests](../tests/async_reset.py) check both directions for wires, parts of a vector, `always_comb`, registers and ports.

**Interfaces as ports of the top, 2026-12-25.** A module such as `module sink(bus.sink b)` could be checked only below a small top with an instance of the interface. Now it can be the top itself. slang makes an interface for each such port, with the default parameters.

- The input ports of the interface and the inputs of the modport are inputs of the design with names such as `b.valid`. What the interface drives itself is not an input. Clocks and resets can come through an interface, and an array of interfaces works as well.
- Without a modport nothing tells which signals come from outside. The checker rejects such a port instead of guessing.
- The report has a new entry `interfaces`, and from it the replay tool builds a testbench with the same interfaces. kirimasim 0.7.1 cannot read a signal of an interface in a concurrent assertion, so for the replay a wire of the module has to stand in between.

The [new test](../tests/top_interfaces.py) takes designs of the other tests and moves some or all of their ports into interfaces. In 1,818 such runs (seeds 2 to 5) every verdict and every sample stayed the same, and the simulator confirmed 126 witnesses. The tests detected all 14 kinds of deliberate errors.

In the survey of public designs 994 of 1,054 modules are accepted instead of 987. The seven new ones have interfaces at their ports, and none is lost.

**Small forms in common use (2026-12-25).** The last survey named a few forms that need no new method, but kept whole modules out.

- An output can have a first value where it is declared, as in `output logic q = 0`. The default of an input counts only if a parent leaves that input open.
- A wire without a declaration, as in `assign w = a;` or `.q(w)`, has one bit.
- `{{N{1'b0}}, a}` works for `N = 0`.
- In `always_comb` an index in a concatenation on the left can be a variable, as in `{c, q[i]} = d;`. If another part changes `i`, nothing says which value counts, so the checker rejects it.
- Vectors can have 65,536 bits instead of 4,096. The standard requires at least that much from every tool.

The random tests for [older styles](../tests/styles.py) and for [selections](../tests/selections.py) now cover these forms. They compare a child that has such ports with the same registers in the top, and such a concatenation with single assignments in random order. All 15 deliberate errors were detected.

In the survey of public designs 1,007 of 1,054 modules are accepted instead of 994, and none is newly rejected.

**Resets from bits of vectors, 2026-12-25.** A block often gets its resets as one vector, such as `input logic [3:0] rst_n`. Until now every input of an asynchronous reset needed one bit of its own. Now any bit of an input can be part of a reset, also one in a structure, an array or an interface, and so can `|rst` and `mode == 2`.

- Each bit can change by itself between two samples. The model therefore has one input for each bit of such a vector, and the vector is only a name for all of them. The report joins them again, and `reset_pulses` names the bit.
- The function behind a reset is now followed bit by bit through ports, selects, concatenations and reductions. The rules for [functions of several signals](../src/reset.cpp) stay the same.
- The same holds for the `disable iff` of an assumption over several samples, which could read only one-bit inputs before.

The [new test](../tests/reset_vectors.py) takes designs of the other tests and moves their one-bit inputs into vectors with random ranges. In 1,208 such runs (seeds 11 to 13) every verdict and every sample stayed the same. Conditions such as `|rst` or `v == 5` are compared with the same condition on single inputs, also in proofs. The simulator confirmed 418 witnesses. The tests detected 22 of 23 deliberate errors. The other one only gives the search more inputs that can change, which has no influence on any result.

In the survey of public designs 1,008 of 1,054 modules are accepted instead of 1,007, and none is newly rejected.

**Memories with more than 16,384 words, 2026-12-25.** The survey still had 13 modules with a larger memory, such as the RAM models of processors with up to 524,288 words. Since [the bounded search follows the accesses](architecture.md#memories), only the rest of the checker needed a register for each word. The model of a large memory now has nothing but its accesses, its range and its first value.

- The check of a complete witness follows the accesses of the whole design as well. The trace then has the words that this path reads or writes, and `large_memories` in the report has the range.
- All words need the same first value, or none.
- What touches many words at once is rejected, such as a copy of the whole memory or an asynchronous reset. So are proofs, because their steps start in any state.

| Words, 32 bits | Before | After |
|---|---|---|
| 16,384 | 1.0 s, 390 MiB, report of 4.3 MB | The same |
| 65,536 | Rejected | 0.02 s, 42 MiB, report of 2 KB |
| 1,048,576 | Rejected | 0.03 s, 43 MiB, report of 2 KB |
| 268,435,456 | Rejected | 0.03 s, 43 MiB, report of 3 KB |

Times are CPU times at depth 12 for the two goals of the table about [following the accesses](#p3-arrays-reset-sva-counterexample-replay). Up to 16,384 words the report still lists every word, and this takes most of the time there.

The [new test](../tests/large_memories.py) spreads the words of a small memory over a large one. In 724 random designs (seeds 11 to 13) every verdict and every sample was the same in both, and a witness of each, given to the small design, reached its goal there. The tests detected 33 of 35 deliberate errors. One of the others only makes a report less precise, and the other costs time.

In the survey of public designs 1,021 of 1,054 modules are accepted instead of 1,008, and none is newly rejected. Random goals were attached to registers of the 13 new modules. The simulator confirmed all 329 witnesses.

**Assertions as real designs write them, 2026-12-25.** The surveys so far left out the assertions of the public designs. With their own assertions switched on, none of 252 modules was accepted. The same few forms were in the way of nearly all of them.

- `$past`, `$rose` and similar functions are allowed at the first samples as well. Before the first edge they read the value from the declaration, as the standard says and as the simulator does. If a declaration gives no value, the checker takes any value and names the place in the report. Until now it asked for a guaranteed previous sample.
- `===`, `!==` and `$isunknown` are accepted where nothing they read can be X while all inputs have values. The checker follows every possible X through the whole design to find out. This leaves the rest of D6 open, since a comparison that an X can reach is still rejected.
- An assertion can print messages when it fails or passes, such as `else $error("…", a)`. The replay tool then finds the failure by its message.
- Checks in `initial` blocks can use variables of the block and can come after a delay. What only a declaration or an `initial` block assigns is a constant table.

The [new test](../tests/assertions.py) compares random sampled functions with a model of the standard for all histories, also in assumptions, in proofs and with a second clock. In 440 designs with four goals each (seeds 11 to 14) every sample was the same. Of 1,760 random comparisons with `===` the checker accepted 936, exactly those that a second analysis allows, and the simulator found an X in none of them. It also confirmed 724 witnesses. The tests detected all 37 deliberate errors.

Now 104 of the 252 modules are accepted. Most of their failures come from missing assumptions about the inputs. The simulator confirmed all 73 of them that it can run. The most frequent reasons for a rejection are now a `disable iff` that needs several signals (29 modules) and comparisons that an X can reach (about 26 modules, 15 of them with a state register without a first value).

**`disable iff` with several signals, 2026-12-25.** Of the 252 public modules with their own assertions, 29 had a `disable iff` that needs several signals, mostly an error wire computed from registers. Assertions and covers over several samples now accept any condition. Only its settled values count, after an edge, after the inputs change and during a pulse of an asynchronous reset. A moment between two values can only cancel more attempts, so `BOUNDED_SAFE` holds for every order of the changes.

A failure needs more care, since a simulator may see such a moment. The search first asks for a path on which no order of the changes and no delay of a gate can make the condition true. Only if this sample has none does it take another one and mark it with `may_be_canceled`. Assumptions keep the old rule, because a moment could release the inputs.

The [new test](../tests/moments.py) compares random conditions with a reference for all input histories, and each witness with all orders of the changes. In 238 random designs with four goals each (seeds 11 to 14) every sample was the same. Of the 343 witnesses 273 have no mark, and no order cancels any of these. The simulator confirmed them all. It canceled 24 of the other 70. The tests detected all 31 deliberate errors.

None of the 29 modules is accepted yet. Behind the condition, 26 of them have a comparison that an X can reach, two a sequence with a variable, and one a property that only a path without an end can break. Comparisons with X now keep out 52 of the 148 rejected modules.

**Logic that nothing reads, 2026-12-25.** Some comparisons with X and some signals without a driver kept a design out although nothing depends on them. The most frequent one is a wire that public designs compute only for their tools. The checker now finds out what the registers, the clocks and the properties depend on. It accepts `===` and signals without a driver everywhere else, since no result can show their values. What `$isunknown` gives is a constant in the model, so there the old rule holds.

The [new test](../tests/unread.py) puts such expressions at random places and follows the names itself. Of 1,200 designs (seeds 11 to 14) the checker rejected exactly the 624 in which one of them matters. In 232 of the others it found at least one that nothing reads, and all results were the same as without that logic. In 300 more designs the simulator confirmed all 406 witnesses. The tests detected 13 of 15 deliberate errors. The other two change nothing, because everything about a reset also stands in the conditions of its registers.

In the survey with assertions 116 of the 252 modules are accepted instead of 104, and in the other one 1,024 of 1,054 instead of 1,022. Comparisons with X still keep out 38 modules of the first survey. In all of them a property reads such a comparison, so this needs [D6](#7-decisions-to-make-first).

**Leaving out single assertions, 2026-12-25.** One assertion that the checker does not support keeps the whole module out, also the other assertions in it. `--skip` now leaves out the assertion or cover with a given label, in every mode. The user has to name each one, and the report lists them in `skipped`. The [new test](../tests/skip.py) compares the option with removing the lines. In 238 random designs with some unsupported assertions (seeds 11 to 14) and 382 proofs, both gave the same report. An assertion that can change the design, for example by an assignment in its action or in a function that it calls, cannot be left out, because the change would then be missing. A rejection now names the property that causes it, with its full label. The test also leaves out what the messages name, one after the other, and gets to the goals that are supported. It detected all 26 deliberate errors.

In the survey with assertions 116 of the 252 modules are accepted as they are. With what the messages name left out, 157 are. In the 41 new ones 663 properties are left out and 400 are checked. Of these modules 29 have a failure. The simulator confirmed all 22 failures that were tried in 8 of them. It does not support a form in 20 others, and the last one needs a value that simulation reads as X. Among the modules that stay rejected, 10 have a signal without a driver that stands for any value in a formal check. The checker does not read it that way on its own, because in most designs such a signal is a mistake.

**Comparisons with X, 2026-12-25.** Bounded checks now accept `===`, `!==` and `$isunknown` also where an X can reach them. This settles the rest of [D6](#7-decisions-to-make-first). For each register that can start as X the checker adds one bit, which stays true as long as simulation could have an X there or another value because of one. A reset or an assignment of a known value clears it. While this holds for an operand, the result can be either value, and `unknown_reads` names the comparison if the evidence needs one of them. Afterwards the result is exact. A bit can stay true longer than an X does in simulation, but never the other way around, so no result of a comparison gets lost. The proof modes keep the old rule.

The [new test](../tests/comparisons.py) searches all states of random small designs with two references. One has the rules above, the other simulates with X as the standard says. On 1,200 designs with 6,000 goals (seeds 11 to 14) the checker gave exactly the samples of the first one, and no goal that compares with X fails earlier in the second one. In 120 more designs the simulator confirmed all 301 witnesses that need no open result. The test detected all 21 deliberate errors.

All 38 handbook exercises now run as bounded checks, and all 504 goals agree with the fork. In the survey with assertions 154 of the 252 modules are accepted as they are, instead of 116.

**Signals without a driver as any value, 2026-12-25.** Formal checks often follow [one entry of a memory or a queue](faq.md#q41-how-do-i-check-something-for-any-entry-or-any-value) and leave open which one, with a signal that nothing drives. Such a signal is still an error, but `--free` now gives one of them any value at every sample. The user names each one, as with `--skip`, and the report lists them in `free`. An assumption such as `$stable(pick)` keeps the value. The checker refuses the option for everything that has a driver or a first value, so it cannot replace a part of the design. The replay tool drives these signals inside the design.

The [new test](../tests/free.py) takes input ports away from designs of 13 other generators and leaves signals without a driver in their place, in the top and in children. It follows the messages and names what they name. In 456 designs with 812 such signals (seeds 7100 to 7104) and in their proofs every result was the same as with the ports. In 41 of them the simulator confirmed a witness. The test detected all 15 deliberate errors.

In the survey with assertions 13 modules still had a signal without a driver in the way. With what the messages name in `--free` and `--skip`, 11 of them are checked, with 476 goals. The other two have a memory without a driver that is larger than the 256 words that the option allows. In 7 of the 11 some assertion fails for some inputs. The simulator does not support a form in each of these seven, so the failures were not replayed.

**Clocks from registers, 2026-12-26.** A register can now be a clock, as in a clock divider or a ripple counter. [FAQ Q42](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) shows an example. This is one more step of D10.

- Such a clock is no new clock. It has an edge where the edge of its source changes the register, so the samples stay the edges of the input. This also holds for a register that is a clock of the next one, and for a gate behind one.
- The edge that changes the clock can change other registers as well. In simulation the process at the new clock runs afterwards and reads their new values. In hardware with a balanced clock tree both edges come at the same time, and it reads the old ones. The checker tries both, each for a whole run. `balanced_clocks` marks evidence that only the second case has.
- In simulation the new value is certain only for a register that is read directly. We tried three simulators with a wire, a block or a port in between. Two always gave the new value. kirimasim gave the old one in some orders. So both count as possible, and `unknown_reads` names the wire if the evidence needs one of them.
- The clock must not have an edge that the model cannot see. So the checker rejects two assignments in one branch, a first value or a reset that makes an edge of its own, and different delays.
- `--k-induct` and `--find-invariant` work as before. `--induct` and `--antecedents` work with properties at the input.

The [new test](../tests/register_clocks.py) has a model that runs the processes one after the other and tries every order. On 590 random designs in bounded checks and 590 in proofs (seeds 1 to 7 and 61 to 64) all verdicts, samples and named wires agreed. The simulator confirmed 275 witnesses. It also ran 350 designs for 60 samples each, and the model knew every order that it took. Designs of other tests behind a divider gave the same results in all 1,625 runs, with two samples in place of each. Of 51 kinds of deliberate errors the test detected 49. The other two only make the formulas larger.

In a survey of 3,080 modules of public designs this step alone adds none. 1,579 are accepted as before, and 17 stop at their clocks. 8 of these choose a clock with a multiplexer, for example for a scan mode behind a divider. Another 8 have a constant in place of an oscillator, and one gets its clock from a module without source. Clocks behind multiplexers are the next step.

**Clocks that an input selects, 2026-12-26.** Many designs choose a clock with a multiplexer, mostly for a test or scan mode. The checker now accepts this if the input that selects never changes. The new option `--stable` names such an input. [FAQ Q43](faq.md#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects) shows an example. This is one more step of D10.

- A change of the select input could make an edge of its own, which no sample shows. So the checker needs the promise, and an assumption about the samples is not enough. The report lists the inputs in `stable`.
- The check covers every value of these inputs. The checker follows the clocks once for each value and reads a process once for each clock that it can have. Only the copy for the value of the run is active.
- An input of `--stable` belongs to the state without ever changing. So the option works in all modes, also for inputs that select no clock. A reset that never changes has no pulses.
- A clock can stop for some values. First values, resets and latches behind it are still checked for these values. At first only one gate could follow such a clock. Since 2026-12-28 there can be any number.
- A select signal from a register is still rejected, because it changes while the design runs. The same holds for a multiplexer in `always_comb`.

The [new test](../tests/clock_muxes.py) writes a separate design with fixed clocks for each value of the inputs and compares the results. On 960 random designs in bounded checks and 813 in proofs (seeds 11 to 19 and 21 to 23) all results agreed, apart from a few steps of k-induction that only one of the two could prove. Each of the 6,204 witnesses was right for its own value. The simulator confirmed all 844 that it was given. Designs of other tests behind a selected clock gave the same results in all 3,555 runs, and 907 runs with an input held by the option never contradicted those with an assumption that says the same. Of 39 kinds of deliberate errors the tests detected 33. For the other six we found no design whose result they change.

In the survey of 3,080 modules of public designs an input selects the clock in five of those that were rejected. With the option two are accepted, both a multiplexer and nothing else. The other three get past their clocks and stop at another form behind them. Nothing else changed.

**This change also corrects an error in every version since [#62](https://github.com/kurochan001/kirimasim-formal-native/pull/62).** For a register that gets its first value at an output port, such as `output logic q = 0`, functions such as `$changed(q)` ignored this value at the first sample and compared with X. So `$changed(q)` was always true there. An assertion could fail or hold wrongly at this sample. Registers that are declared inside the module were right. The test of these functions now puts registers at ports as well. A reset that reads a variable which nothing assigns ended with an internal error. It is now a normal rejection.

**Comparisons with X in proofs, 2026-12-26.** `--k-induct` and `--find-invariant` now accept `===`, `!==` and `$isunknown` also where an X can reach them. The bits that tell whether a register can still be X are part of the state, so the same rules hold as in [bounded checks](#p3-arrays-reset-sva-counterexample-replay).

- A step of k-induction can start with any value of these bits. `frames` shows them as `$isunknown(q)`. The user excludes such a state with an assertion `!$isunknown(q)`, as with [any other state](unbounded-proofs.md#comparisons-with-x) that the design never reaches.
- An assertion that holds on every legal path holds for each result of an open comparison, as long as the path stays legal with it. A step uses this. Otherwise it could always pick the result that makes its assumptions true, and `!$isunknown(q)` would not support anything. If a condition compares more than three results with each other, the step does not try every combination. It can then fail to prove something, but it never proves too much.
- `--find-invariant` finds these facts on its own. A clause can say that a register is not X, but never that it is one, because only the first can be read as an assertion.
- `--induct` still rejects such a comparison.

The [test](../tests/comparisons.py) searches all states of random machines with assumptions, resets and assertions over one or two samples. It knows which goals hold forever, the sample of each failure and the result of each step without the rule about repeated states. For 300 machines (seeds 8501 to 8504) all 288 failures, 288 invariants and 653 steps agreed. The clauses of each invariant are read back as assertions, and one step proves them together with the goals. The tests detected 36 of 39 deliberate errors. The other three only make the clauses less general.

**This change also corrects three errors in every version since [#66](https://github.com/kurochan001/kirimasim-formal-native/pull/66).** All of them need a comparison that an X can reach.

- An asynchronous reset that reads such a comparison was taken apart as if its result were exact. While `q` is X, `rst && (q === 1'b0 || q === 1'b1)` never resets anything in simulation, but it did in the checker. So `BOUNDED_SAFE` could be wrong. These resets are now rejected.
- A `disable iff` looks again after the edge, and the checker used the result from the sample there as well. An assertion could therefore count as canceled although simulation finds a failure, and again `BOUNDED_SAFE` could be wrong. Now each of these moments has a result of its own.
- If the evidence needed a certain result in a `disable iff`, `unknown_reads` did not say so. On the other hand it named comparisons that change nothing but the added bits.

The test now also has random `disable iff` conditions, and for each witness it checks that `unknown_reads` is there exactly if another result would change the path or the goal.

In the same four runs, 1,200 designs had 2,096 random `disable iff` conditions. All 5,515 failures came at the sample of the reference, and the other 1,685 goals held in both. The simulator confirmed 309 witnesses in 100 more designs.

For a survey, public modules with their own assertions ran once more in both modes. Bounded checks accept 94 of them, before and after this change. Proofs rejected 37 of these because of an X and now accept all of them. In 81 modules that could run without an added property, all 977 goals kept their verdict and sample, and 18 failures now have `unknown_reads`. No module has a reset that is rejected now. `--find-invariant` proved all 10 assertions of the form `!$isunknown(x)` that were tried in five of the 37 modules.

**Both edges of a clock in one event, 2026-12-26.** A register at a DDR interface takes data at both edges of its clock, with `always_ff @(posedge clk or negedge clk)` or `@(edge clk)`. The checker used to reject such a process. Now processes and properties can have both edges in one event. [FAQ Q38](faq.md#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock) explains what this means for depths and for `|=>`.

- Every edge was already a sample, so such a process runs at every sample. The checker reads it once for each edge. In each of the two copies the level of the clock is known, and `if (clk)` can tell the edges apart.
- Only such a process can read its own clock. With one edge the value would be a constant in simulation and a race in hardware.
- It also works with an asynchronous reset, with clocks from registers and with clocks that an input selects.
- A process with both edges cannot assign a clock. A gated clock still had one edge at this point, and `@(clk)` without an edge is not a clock.

kirimasim 0.7.1 runs such processes, but it has no concurrent property at both edges. The witnesses of these properties cannot be replayed.

The [test](../tests/both_edges.py) uses the event simulator of several clocks, in which a process or a check can now start at both edges and read the level. About half of the random designs use this. All verdicts and samples agreed on 468 designs in bounded checks and on 468 in proofs (seeds 8700 to 8706 and 8801 to 8806). The designs of other tests also run with both edges in every event, which may not change anything, and 1,380 such runs gave the same results. The tests for [clocks from registers](../tests/register_clocks.py) and for [clocks that an input selects](../tests/clock_muxes.py) use both edges as well. 23 of 26 deliberate errors were detected. The other three change nothing, because another place already rejects the same designs or the condition never decides.

No module in the survey of public designs has both edges in one event, so none is gained. All 2,218 modules gave the same result as before, and 1,025 of them are accepted.

**Periods of clocks, 2026-12-26.** Without further information the checker tries every order of the edges of several clocks. If their frequencies are known, many counterexamples cannot happen in the real design. The new option `--period` gives the period of a clock and, if it is known, its phase. This is the option that D10 asks for. [FAQ Q44](faq.md#q44-how-do-i-give-the-checker-the-periods-of-the-clocks) shows an example.

- For each clock a register that the report hides has the time to its next edge. The clocks with the shortest time have the edge at a sample, and the others then wait for the rest of theirs. There is no table of the whole common cycle, so periods such as 1000 and 999 are no problem.
- Without a phase every distance between two clocks counts. Only the order of the edges matters, so it is enough to divide a unit into as many parts as there are clocks whose distance is open. Distances that are no whole numbers are then covered as well.
- The first values of these registers are open. All values that belong to some run are possible at the start, and no others are possible in a step of a proof. With phases these are the ones for which each pair of clocks has a common moment.
- A clock without a period can have its edges at any time between the others.
- At least two clocks need a period, because the period of a single one changes nothing.

The ratio is exact. Clocks with jitter or from different oscillators need another model, for example a least and a greatest distance between two edges. Until then such a clock stays without a period.

The [new test](../tests/clock_periods.py) follows two or three clocks along a time axis and tries every distance between them in small steps. It asks the checker for every short sequence of edges, one cover for each. For 244 combinations of periods and phases the checker reached exactly the 2,694 possible ones of 27,251 sequences, each at its first sample. The event simulator of several clocks then runs random designs with periods, also with gates and with both edges. All verdicts and samples agreed on 244 designs in bounded checks and on 244 in proofs (seeds 9100 to 9106 and 9123 to 9125), and the simulator confirmed all 52 witnesses that it was given. Designs of other tests got a second clock with the same period and phase, which may not change anything, and 1,353 such runs gave the same results. 21 of 23 deliberate errors were detected. The other two change no result, because the remaining assumptions are enough.

All 2,218 modules in the survey of public designs gave the same result as before, and 1,026 of them are accepted.

**This change also corrects the formula files of proofs in every version since [#28](https://github.com/kurochan001/kirimasim-formal-native/pull/28).** `--find-invariant` writes its queries as `.smt2` files, so that another solver can repeat them. If the design divides by a constant, Z3 wrote names of its own there, such as `bvudiv_i`, and other solvers stopped with an error. The files now have the names of the standard. The verdicts were right. The test of invariants now checks every operator in these files.

**Latches that data opens, 2026-12-26.** Older designs often assign a signal only on some paths of an `always @*` block or after an event list, for example in the read port of a bus. The signal then keeps its value like a latch. The checker rejected this as `incomplete combinational assignment` unless a clock opens the latch. It now takes any value for the bits that no path assigns. [FAQ Q45](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path) shows an example.

- A latch can also hold a value that its input had for a moment between two samples. The model does not have these moments, so a register that keeps the last sampled value would miss some behavior. An open value covers everything, as for an X literal ([D6](#7-decisions-to-make-first)).
- `BOUNDED_SAFE` and proofs are therefore right for the real latch as well. A failure can need a value that the latch cannot have. The checker prefers a witness that is the same for every held value, and otherwise names the signal under `held` in `unknown_reads`.
- `always_comb` still needs a value on every path, because the keyword promises that. A later record in this section replaces this rule.
- A reset, a `disable iff` and the enable of a gated clock also react between two samples, so they cannot read such a signal.
- A latch with `<=` changes one step later than other logic. With a clock from a register a process could then still read the old value where the checker expects the new one. The simulator showed this for a first version of this change, so such a latch is rejected in these designs.

The [new test](../tests/held_values.py) compares random blocks with the same blocks after an assignment of a free input. It also follows a model of the latch, in which the inputs change one at a time between two samples. On 1,140 designs (seeds 9200 to 9209) all verdicts and samples were the same as with the free input, and each bit had exactly the values that the model allows for each of the 32 inputs. The latch never reached a goal that the checker missed. Only 21 of 3,767 goals are reached later by the real latch, or not within the bound. Each of the 2,252 witnesses without `held` is the same for every held value. On 240 of the designs the simulator agreed with the model of the latch and confirmed all 219 witnesses that it was given. With clocks from registers added, all 206 paths of the simulator were also paths of the checker. 20 of 21 deliberate errors were detected. The other one changes nothing.

In the survey of public designs three of 2,218 modules were rejected for this reason. Two of them are now accepted, which makes 1,028. The third one lacks a signal in its event list, and the message now says so. All other modules gave the same result as before.

**Circuits that switch between clocks, 2026-12-26.** Some designs change from one clock to another while they run. A multiplexer alone could make a short pulse then, so such a circuit has an enable for each clock, as in `(c0 & e0) | (c1 & e1)`. The checker now accepts this for any number of clocks, also with dividers and gates around it. [FAQ Q46](faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs) shows an example. This is one more step of D10.

- The joined clock has an edge if one source begins a pulse while no other source is in one. The checker therefore needs the level of every source, and both edges of each input among them.
- An enable may change only while its clock is at the level before the edge. A latch guarantees this, and so does a register at the other edge. The checker looks at every process and every reset that writes such a register. A single gate such as `clk & e` works with a register as well now.
- One source can end its pulse at the moment at which another one begins. The joined clock then has an edge or none. The checker follows both cases, prefers evidence that is the same in both, and otherwise marks the sample with `glitch` or `no_glitch`.
- A latch in front of the first edge can hold any value, because its clock may be high from the start. The report marks this with `held`.
- A reset that turns an enable on makes an edge that no sample has. All processes at this clock then need the same reset. A property needs it in its `disable iff` and may not read a sample from before the start of an attempt. This rule now also applies to clocks from registers, where every property at such an edge was rejected before.
- Enables that change at the same edge are still rejected, because the clock really can have a short pulse. So are `@(negedge g)` for a joined clock whose pulses are high, a gate between two places where clocks come together, and the same logic in `always_comb`.

The [new test](../tests/selected_clocks.py) follows the level of each input and what each latch holds, and tries both cases where two pulses meet. On 1,231 random designs in bounded checks (seeds 31 to 36, 41 and 42) and 380 in proofs (seeds 51 and 52) all results agreed. Each of the 2,762 witnesses is a path of the model, and those without a mark hold in both cases. The simulator confirmed all 254 that it was given. It also ran 320 designs with random inputs for 60 samples each, and every step was one that the model allows. Designs of other tests behind such a circuit gave the same results in all 272 runs. Of 35 kinds of deliberate errors the test detected 32. The other three change no result.

In the survey of public designs all 2,218 modules gave the same result as before.

**Bits without a driver, 2026-12-26.** A signal can have a driver for some of its bits only, as in `wire [7:0] w; assign w[4:0] = a;`. The checker rejected every read of the other bits, even a read of the whole vector in logic that does not matter. They now follow the same rule as [whole signals without a driver](faq.md#q41-how-do-i-check-something-for-any-entry-or-any-value). If no register, clock or property depends on them, the design is accepted. Otherwise the message names them as the source does, for example `w[7:5]`, `s.a` or `t[1]`, and `--free` accepts exactly this name.

- The report shows the bits under this name, with the kind `free`. A witness has a value for them at each sample, and the replay tool drives them inside the design.
- A block may read bits without a driver in a signal that it partly assigns itself. Bits that another process drives are still rejected there, because they could start the block again.
- If the declaration has a first value, the other bits keep it. They are constants then and not open.
- Registers of which only some bits have a driver are still rejected, and so is a vector with both registers and combinational logic.

Three errors of earlier versions are corrected. In every version since #42 the reports of proofs described the [added registers](reference.md#registers-that-a-proof-adds) with wrong names if a vector has several drivers and its range does not end at 0. For `logic [5:2] w` the text had `w[3:2]` instead of `w[5:4]`. No verdict was wrong, only the text. In every version since #67 the report lacked the place of a whole vector for `--free` if it is an output of a child and one of its bits is an asynchronous reset. The replay of its witnesses then failed. Since #74 the replay tool could also refuse a right witness for a design that uses both edges of a clock. This happened if a register without a first value is a reset that is on from the start, because the tool then lost the effect of the reset.

The [new test](../tests/undriven_bits.py) builds random structures and arrays, gives drivers to some parts and finds the names of the others from the declarations alone. On 2,200 random signals (seeds 9800 to 9809) with 4,907 groups of open bits the messages asked for exactly these names, and with `--free` every signal had the values that the drivers and any values of the other bits give. The simulator confirmed all 314 witnesses that it was given. The [test of free signals](../tests/free.py) now also takes bits from signals whose other bits have a driver. In 439 designs with 805 such signals or bits (seeds 9800 to 9804) no result changed. Of 33 kinds of deliberate errors the tests detected 32. The other one changes no result.

In the survey of public designs three of 2,218 modules were rejected for such a read. Two of them are copies of one FIFO, whose register stores the open bits. With the name from the message in `--free` both are now checked. The third one gets past this place and is rejected for an incomplete assignment in another block. All other modules gave the same result as before.

**Files with modules outside the design, and a wider survey, 2026-12-26.** The checker takes one file, which often includes every file of a project. According to the [list of supported syntax](supported-syntax.md#modules-and-types) it ignores what the top does not use. This did not hold for literals. A `1'bz` in any module of the file rejected the design, even if the design had no instance of that module. The same happened with an X where slang would evaluate it, and with such literals in a branch of a generate statement that no instance takes. The checker now looks only at modules, interfaces and generate branches of which the design has an instance. With the whole list of files 549 modules of two public projects were rejected for this reason alone. All of them are now accepted.

The [test of X literals](../tests/x_literals.py) puts such parts around each random design. The report has to stay the same in every entry. Directed cases have constants and functions with the same names as in the design. The test detected all nine errors that were put into the change on purpose.

The survey of public designs now uses the lists of files and the macros of ten projects. Until now 414 of 2,218 modules stopped in slang because files or macros were missing. With the lists 2,493 modules have a clock, and only 31 of them still stop there. These need a module or a signal from outside the lists, or other parameters. The checker accepts 2,268 modules (91 %) and rejects 194. The reasons decide what comes next.

| Modules | Reason |
|---:|---|
| 46 | Clocks. In 20 modules the latch of a clock gate has another form, with `if (clk == 1'b0)` or with `<=` in a second block after it |
| 25 | C functions, `import "DPI-C"`, all in one project |
| 21 | Combinational cycles. A prototype that follows single bits finds none in 18 of them, among them two processor cores |
| 20 | `inout` ports |
| 18 | Checks in the RTL without a label or with `$error`, and `$finish` |
| 11 | Signals without a driver, such as a ROM that is loaded from a file |
| 10 | Several drivers of a signal, in most cases with the same constant |
| 43 | Others, each in at most six modules |

The survey also tests the model itself. In 363 accepted modules the checker reached random changes of the outputs, with 1,053 witnesses. The simulator confirmed 1,049 of them. The other four need a certain value of an X literal, and the replay tool does not take these. Nine witnesses needed a copy of the source with `always` instead of `always_ff` for a memory or with names for generate blocks, because the testbench cannot set a state there otherwise. In three others the simulator never got past one point in time. Two blocks of the design read each other's outputs and first give them a default, as in `go = 0; if (s) go = 1;`. The values are unique, but each short change starts the other block again. The language allows this. Icarus Verilog hangs on a small example too, while Verilator does not. In a copy without these short changes all three were confirmed.

**Combinational signals that depend on themselves through different bits, 2026-12-27.** Until now the checker followed combinational logic signal by signal. So it reported a cycle for `assign y = {y[2:0] & b, a};`, although `y[0]` depends only on `a`, `y[1]` only on `y[0]`, and so on. Such code is common for priority chains, carries, structures and buses whose fields go through different modules. The checker now follows [each bit](faq.md#q47-when-does-the-checker-report-a-combinational-cycle) and rejects a design only if a bit needs its own value. The message names this bit.

- One bit depends on single bits of an operand only if that also holds with X. This is so for concatenations, constant selections, `~`, `&`, `|`, `^`, extensions and the branches of `?:` and `if`. Everything else, such as `+`, `<`, a condition or an index that is not constant, needs all bits of its operands. If no bit needs itself in this sense, simulation always ends with the same values, in whatever order it runs the blocks.
- The checker splits only signals on such a path. Bits that depend on each other in the same way stay together. Names in reports and the results for all other designs stay the same.
- A path may go through at most 2,048 signals in a row. A latch on a cycle is still rejected. So is a process at a [clock from a register](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) that reads a signal on such a path, because its block can run several times at one point in time.
- One case remains in theory. At a clock from a register a process could read one signal after its block has run twice and another one that still comes from the first run. The checker does not cover this combination. In an example made for it, neither of two simulators showed it.
- Independent of this change, a chain of 20,000 generated assignments, such as `assign c[i+1] = c[i] ^ b`, ends in a crash because the expressions are too deep. With 10,000 it works in a Release build.

Three errors of earlier versions are corrected. Two of them ended a run without a result since #63. Both need a `disable iff` on a check over several samples whose condition comes from an `always_comb` block. If two such blocks read each other's outputs, the checker crashed. If the block also reads a signal that does not influence the condition, and an assumption restricts this signal, the run could end with `witness does not fit the design`. Such a signal still starts the block, so it decides whether the condition can be true for a moment. The third error is older. Since #55 the checker overlooked delays on single bits of a net, as in `assign #1 w[0] = a;`, where it should reject a `disable iff` or an asynchronous reset behind them. A design with such a delay could therefore pass although the order of the changes matters.

The [new test](../tests/bit_cycles.py) builds random vectors, structures, arrays and memory addresses that depend on each other, and keeps for each bit what it needs. In 5,600 random designs (seeds 9900 to 9911) the checker rejected a design exactly if a bit needs itself, and then named such a bit. It accepted 4,342 of them. A reference with four values, which starts with X everywhere, gave the same values for every input. In 4,846 designs of other tests the inputs were led through a vector that depends on itself, and no result changed. The simulator ran 595 of the random designs with the same results. Random blocks that start each other in 5,600 designs gave the same reports as designs with one block for each signal that reads every input that can start it. Of 38 kinds of deliberate errors the tests detected 37. The other one changes no result.

In the survey of 2,493 public modules 21 were rejected for a cycle. Of these 15 are now accepted, among them the instruction decoder of one processor and the instruction fetch of two others. Four get past this place and are rejected because a signal has no driver. In the other two a request depends on the kind of the response, which depends on the request again, so the rejection is right. No other module gave another result, and the time did not change. The simulator confirmed all 52 witnesses that it was given for seven of the 15 modules. For two of these the source was copied, once with names for generate blocks and once with `always` instead of `always_ff`, for the reasons given in the entry before.

**Other forms of gated clocks, 2026-12-27.** The survey still had about 46 modules that were rejected because of how they write or use a clock. Some of them have standard cells for gates, others use both edges of a gated clock. These forms now work:

| Form | Example |
|---|---|
| A comparison as the condition of a latch | `always_latch if (clk == 1'b0) l = en;` |
| Nonblocking assignments in combinational blocks | `always @(l) e <= l;` between the latch and the gate |
| The edge at which a pulse of a gated clock ends, or both edges | `@(negedge g)` for `assign g = clk & l;` |
| An empty `default` after items for every value | `case (s) 1'b0: y = a; 1'b1: y = b; default: ; endcase` |
| Blocks in a gate whose output nothing uses | `always_comb e = l;` |

- A pulse of `g` ends when `clk` goes back, if the gate has let this pulse through. So both edges of `clk` count and [each cycle takes two samples](faq.md#q37-how-does-the-checker-treat-a-gated-clock). At the start `clk` can already be 1. Then the level of `g` depends on a value that the latch holds from before, and the report names it if a witness needs it.
- With `<=` in a combinational block the settled values stay the same, but they come one step later. This matters in three places, and there the checker still asks for `=`: in a block that reads its own result, for a process at a [clock from a register](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes), and for the enable of a gate behind a clock that logic joins from several ones. The second rejection is needed. In a simulation of two such blocks in a row, the process at the second of two dividers got the old value.
- Each signal of a combinational block needs one kind of assignment, either `=` or `<=`.
- Not supported yet are a register that switches between a clock and the same clock divided, a clock from an `always` block, and the end of a pulse behind a circuit that [switches between clocks](faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs).

Three errors of earlier versions are corrected.

- **A wrong result with `===` since #62.** If all bits of a register that selects a `case` can be X, no item matches. A combinational signal then keeps its old value. The checker took this into account only if several items were left to choose from. With `always_comb case (s) 1'b0, 1'b1: y = 1; endcase` it therefore reported that `y === 1'b1` holds, although simulation shows X as long as `s` has no value. Designs without `===`, `!==` and `$isunknown` are not affected.
- **Too many values in a report since #74.** For a witness behind a gated clock with a latch, `unknown_reads` could list a value that the latch holds at every sample. Now it lists only those that the witness needs. No verdict was wrong.
- **Pulses that a witness does not need.** If a path without a reset pulse met an unknown value, the checker kept the pulse, even if another path needed neither of them. It now looks for such a path.

The [new test](../tests/gate_styles.py) runs random designs with these forms against the event simulator of the other clock tests, in which each gated clock now has a level. On 216 designs in bounded checks and 216 in proofs (seeds 81 to 98) all verdicts and samples agreed. The simulator confirmed all 113 witnesses that it could be given. It has no concurrent properties at a falling edge, which rules out many others. In 432 groups of random blocks `<=` and `=` gave the same values, also in the simulator. In 286 random `case` statements, 216 of them with X in the selector, the checker found every result that the simulator can show. The tests detected 25 of 26 kinds of deliberate errors. The other one left out a repeated search that is only a precaution.

In the survey of 2,493 public modules 152 are now rejected instead of 176, and none is newly rejected. The simulator confirmed all 16 witnesses that it was given for six of the 24 new modules. Five of the 24 are very large, and at first none of them finished within 90 s. Five steps of the reader went through all processes, resets or updates again for each process or reset. Now they go through them once, and a generated design with 6,000 gates takes 7 s of CPU time instead of 24 s. Two of the five modules are now decided in about 5 s. For the other three the design is read, but the search stops at its time limits with `INCONCLUSIVE`.

**Small forms of public designs, 2026-12-27.** The survey still rejected 152 of 2,493 modules. For many of them the reason was a small form in the RTL and not a missing concept, such as an assertion without a label. These forms now work:

| Form | Example |
|---|---|
| Assertions, assumptions and covers without a label | `assert property (@(posedge clk) a);` |
| Deferred immediate assertions | `assert #0 (a);`, `assert final (a);` |
| Checks inside loops | `for (int i = 0; i < 4; i++) p: assert (a[i]);` |
| Registers and combinational bits in one signal | `assign v[0] = a; always @(posedge clk) v[2:1] <= b;` |
| Loops whose condition also depends on data | `for (int i = 0; i < 8 && !found; i++)` |
| Branches that parameters exclude and that the checker could not read | `if (WIDTH > 8) q <= d[15:8];` |
| Powers of two and constant exponents | `2 ** n` |
| Reset values from wires with a constant value | `wire [7:0] init = 8'h5a;` |
| The same constant assigned several times, for example by a generate loop | `assign w[0] = 1'b0;` |
| A first value that is no constant, for a variable that nothing reads | `logic unused = a & b;` |

- A check without a label gets the name `_assert_1`, `_assume_1` or `_cover_1`. Each instance and each generate block counts on its own, in the order of the source. The new entry [`unlabelled`](reference.md#reportjson) in the report gives the place of each. All options accept these names.
- In a loop all passes share one check. An `assert` must hold in each pass, a `cover` in one.
- If combinational logic drives some bits of a signal, each remaining group of bits is a register with a name such as `v[2:1]`. The replay tool can set its first value with `--deposit 'v[2:1]'`.
- If only parameters and loop variables decide a branch, the checker reads the chosen one alone. A check in the other one stays in the report and never runs.
- A loop needs an end that the checker can see: a constant part of the condition or the width of a signal.
- Still rejected are immediate assertions in `always_comb`, `$fatal` and `$finish` as statements of the design, and indices that always lie outside the declared range.

**A correction for the first sample.** Before the first edge a sampled function reads the value from the declaration. Since #62 the checker ignored it for a two-state signal if combinational logic drives only some of its bits. With `bit [1:0] v = 2'b01; always_comb v[0] = a;` it took 0 for `$past(v)` at sample 0, although it is 1 in simulation. An assertion about the first sample could therefore pass or fail by mistake. The same signal with the type `logic` was rejected.

The replay tool finds checks without a label by their line. If several assertions stand on one line, or a macro makes them, it cannot tell them apart and says so. It can now also read registers in generate blocks without a name, for which it runs the simulator with `--compat=all`.

Three new tests cover these forms, and an existing one now also has loops:

| Test | What it compares | Runs with other seeds |
|---|---|---|
| [`unlabelled`](../tests/unlabelled.py) | Random designs with and without labels, in all modes | 174 designs in bounded checks, 166 in proofs (seeds 301 to 303) |
| [`mixed-drivers`](../tests/mixed_drivers.py) | One signal with registers and combinational bits against a signal for each | 120 designs in bounded checks, 232 in proofs (the same seeds) |
| [`rtl-forms`](../tests/rtl_forms.py) | Designs with and without constant reset wires, excluded branches, repeated constants and unread first values | 328 runs in all modes (the same seeds) |
| [`immediate`](../tests/immediate.py) | Checks in random loops with `break` and `continue` against an enumeration | |

All reports agreed. The simulator confirmed 815 witnesses. Only those that the report marks with `may_be_canceled` may fail there. Of 49 kinds of deliberate errors the tests detected 47. The other two change no result. At first the tests missed about ten more, for example a loop up to a signal, such as `i <= n`, that ends one pass too early. They now have cases for all of these.

In the survey 111 modules are now rejected instead of 152, and none is newly rejected. In 20 of the 41 new modules an assertion of the RTL fails, because the survey lets the inputs have any value. The simulator confirmed all 43 witnesses that it was given for 15 of the 41 modules, from copies with all files in one and with names for generate blocks. In two more modules the tool could not set the first values of registers that `always_ff` assigns. The largest groups that are left call C functions through DPI (25 modules) or have `inout` ports (20). In 17 a signal has no driver, and in 8 an `always_comb` block does not assign a signal on every path.

**C functions that a design calls, 2026-12-27.** In the survey 25 modules, all of one project, were rejected because they call functions written in C through `import "DPI-C"`. These functions model memories, read settings or record events. The checker cannot read their code, so it now [lets each call return any value](faq.md#q48-how-does-the-checker-treat-c-functions-that-a-design-calls).

- In a clocked process each call can give a new value. In combinational logic the result can be another one at every sample. Simulation calls the function again only when a signal changes that the block reads. The checker does not follow this difference. It therefore misses no failure, but a witness can need a result that the simulator does not ask for.
- An `initial` block, a declaration and an `assign` without a signal on the right call the function once. The signal is then a register that starts with any value.
- The report lists the C functions with their types, and each witness names the results that it needs. The replay tool writes a C file that returns these values, compiles it and gives it to the simulator.
- Still rejected are functions with `context` or `pure`, tasks, and calls in a concurrent property, a `disable iff` or an asynchronous reset. A process at a [clock from a register](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) cannot read a result if the edge before could start the call again, because two such processes could read results of different calls.

Two errors of earlier versions are corrected.

- **Names that are declared twice, in every version.** slang reports this only as a warning, for example for a variable `logic [7:0] a` in a module whose port is also called `a`. The checker went on, used one of the two in some places and the other one elsewhere, and could give a verdict about a mixture of both. It now rejects such a design with `slang rejected source`, as kirimasim does. This includes a label with the name of a signal and two modules with one name.
- **First values that only some paths assign, since #30.** With `logic r = 0; initial if (f) r = 1;` the checker ignored the assignment and always started with 0. It now rejects the design with `an initial block must assign on every path or on none: r`.

The [new test](../tests/imported.py) compares random designs that call C functions with the same designs in which each result is a free input. A second evaluator, which shares no code with the checker, computes every signal from the values that the functions return. In 1,800 random designs (seeds 9100–9109) all verdicts and samples agreed, also in proofs. The simulator also ran 549 of the designs with a C library that returns random values, for 60 samples each, and every signal had the value of this evaluator at every sample. The simulator confirmed 2,396 witnesses. For the others the replay tool named the reason: two calls of one function need different results between the same edges, or the simulator does not make the call. Of 59 kinds of deliberate errors in the checker the tests detected 57. The other two change no result. At first the tests missed 21, so they now have more cases. In the replay tool they detected 24 of 34. The others change nothing with this simulator, for example a C type of another size for a result.

In the survey 92 modules are now rejected instead of 111, and none is newly rejected. All 25 modules with C functions get past this place. Of these 19 are accepted, among them the instruction fetch, the caches and the load and store unit of a processor, and the other six call `$finish`. The simulator confirmed all 38 witnesses that it was given for 13 of the 19. For five of the others the search reached its time limit of 15 s, and one has no outputs to look at.

**`inout` ports and `1'bz`, 2026-12-27.** In the survey 20 modules were rejected because they have an `inout` port, more than for any other single reason. Such a port is a pad, the data of a memory or a bus with two wires. The checker now accepts [`inout` ports and nets that several drivers share](faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz).

- A driver with the value `1'bz` is off. For each bit the drivers that are on decide. If two of them differ, or none is on, the bit can have any value, and `unknown_reads` names the net. Simulation has an X or a Z there, so no failure is missed.
- At an `inout` port of the top something outside drives exactly the bits that the design does not drive. The checker assumes this. It cannot find a design that drives a port at the wrong time, so the enables need assertions of their own.
- If a net has several drivers, simulation joins it with the ports of the children that drive it, also with an `output`. A child then reads from its own output what another driver gives. The checker does the same.
- Two assignments of which neither can be Z are still rejected, because they are most likely a mistake.
- A `1'bz` can stand only where the value goes to a net as it is, such as in a branch of `?:` or in a concatenation. Everywhere else it is rejected as before.
- An asynchronous reset, a `disable iff` or a process at a [clock from a register](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) cannot read a shared net, because its drivers can change one after the other between two samples. Nets with a function of their own, such as `wand` and `tri1`, are rejected, and so are strengths and `pullup`.
- The replay tool drives the ports from the testbench and lets go of the bits that the design drives. It refuses a witness that needs a certain value of an open net.

The [new test](../tests/tristates.py) builds random designs in which modules at any depth, arrays of instances, loops and constants drive the same nets. It keeps the drivers of each bit and writes from them a second design without any Z, in which a free input gives each open value. Of 2,000 random designs (seeds 9500–9509) the checker rejected 75, each because of a net whose drivers are never off. For all others the verdicts and samples agreed, also in proofs. An evaluator that shares no code with the checker followed each witness and found the same open nets as the report. The simulator ran 800 more designs (seeds 9520–9527) with 30 random samples each. It showed the predicted 0, 1, X or Z for every bit whose drivers read no X and no Z, and it confirmed 2,000 witnesses. In 63 others it computes an X from an open net whose value does not matter, as in `w == w`. In 1,068 designs of other tests the inputs came through `inout` ports, children and shared nets, and no result changed. In 488 more a reset, a `disable iff` or a process at a clock from a register reads such a net, which the checker rejects. Of 105 kinds of deliberate errors in the checker the tests detected 101. The other four change no result. At first the tests missed 29. The work on these also led to the rule for outputs above. In the replay tool they detected 16 of 24. The others change nothing with this simulator, such as the range of the net that the testbench connects to a port.

In the survey 80 modules are now rejected instead of 92, and none is newly rejected. All 20 modules with an `inout` port get past this place, and 12 of them are accepted, among them the GPIO blocks of four processors and controllers for flash memory. The other eight are rejected for another reason: in five a clock does not come from an input of the top in a form that the checker can follow, in two an event list lacks a signal, and in one a signal has no driver. The simulator confirmed all 16 witnesses that it was given for six of the 12. In a seventh the witness needs a value from outside a declared range, which the replay tool refuses. In the other five no goal was reached within the bound and the time limit of 15 s.

**`$finish` in the design, 2026-12-27.** In the survey eight modules were rejected because they call `$finish`, and two because of a `$fatal` in a branch that only an X can reach. Most of them belong to one processor, whose cores end the simulation once the program is done. The checker now accepts [`$finish` in clocked processes](faq.md#q50-how-does-the-checker-treat-finish-in-a-design).

- The model goes on after the call, because hardware does. So no failure is overlooked, and a proof holds for every run. The other choice was to let no path go past the call. That is an assumption, which a user can write if it is meant.
- A simulation ends there. If this comes before the sample of the goal, the witness has `simulation_ends` with the call, its place and the sample. The search first looks for a path to the same sample on which nothing ends the simulation. If there is none, it names only a call that has to happen.
- kirimasim stops at once, in the middle of a time step. No other process runs and no property is evaluated any more. So a call at the last sample counts too, except behind an immediate check in the same process.
- Actions such as `else $fatal` end the simulation in the same way. The checker has always accepted them, but it did not say that the failure of one assertion hides a later one of another. The replay then failed without a reason. It now has the same entry.
- A `$stop` is ignored, because a simulation can go on after it, and so is a `final` block without checks. `$finish` is still rejected where no clock edge tells when it runs, as in `always_comb`, and `$fatal` as a statement of the design is rejected too. The latter should be an assertion.

The [new test](../tests/endings.py) builds random designs with these calls in processes, tasks, loops and actions. In all modes the verdicts and samples must be the same as for a copy with messages in place of the calls. For 400 designs (seeds 1, 11, 21, 31) they were. An interpreter follows all paths of each design. It agreed on 2,674 witnesses, 1,745 of them with `simulation_ends`: a path without it exists exactly if the report has no entry, and otherwise the call and the sample are right. In about 30% of the designs one signal is an X. A review had shown that the first version of the checker overlooked calls to which only such a value leads, so the test now covers them. The simulator ran witnesses of 250 more designs (seeds 1–10). It ended at the named sample in all 203 with the entry, and it confirmed all 74 others that it was given. To 258 designs of other tests, also with several clocks, gates, dividers and multiplexers, the test added a process that ends the simulation. The entry was there exactly if an assumption against this call delays the goal or makes it impossible. Of 76 kinds of deliberate errors in the checker the tests detected 72, and all 15 in the replay tool. Three of the other four change no result. The last one matters only after a query that takes too long.

In the survey 70 modules are now rejected instead of 80, and none is newly rejected. All ten modules above are accepted, among them the top of a whole processor. The largest one did not get a result within 30 s. Four other large modules also reached this limit now, but the version before does so as well when both run side by side.

**`always_comb` without a value on every path, 2026-12-27.** In the survey eight modules were rejected because an `always_comb` does not assign a signal on every path. In seven of them it is the same block of a divider, where each branch of a large `case` assigns only the operands that this step needs. In the last one the default parameters leave a loop without a single pass. The checker now reads such a block [like any other latch](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path).

- On the other paths the signal has any value at every sample, as in an `always @*`. So a verdict without `held` also covers a real latch. The other choice was to ask the user for a default. But the simulator does not reject the block either, and these designs come from others.
- A missing value is often a mistake, so the report lists the signal and the place of the block under `incomplete`. The list only follows the text. It also has a signal whose missing path never occurs, because finding this out would need a proof.
- A path that only an X can take does not count, such as the `default` of a `case` with an item for every value.

The seven modules then stopped at the next problem: one element of an array has no driver. Something reads it, but no result depends on it. The checker used to follow whole signals here. Now it follows [single bits](supported-syntax.md#combinational-logic), with the rules that also find the cycles. If no register, clock or property needs such a bit, it cannot change anything. Resets, enables of gates and `disable iff` still count with all of their bits, because they also look at moments between two samples.

The work also showed two errors. In both the checker ended with an internal error and exit code 3, but it gave no wrong result. Such designs are now checked.

- In every version since #80 this happened if something reads an `inout` port and a comparison with X decides who drives it.
- In every version since #64 it happened if a signal without a driver decides whether some value is open, such as that of an index outside its range, and nothing needs this value. The checker looked at all open values when it wrote a witness. Now it leaves out those that nothing needs. The report never listed them.

The [test for held values](../tests/held_values.py) now also builds random `always_comb` blocks. In 9,600 of them the report listed every signal that some input leaves without a value, and none that all paths through the text assign. A model of the latch agreed with the checker on 330 designs (seeds 51–54), and so did the simulator on the 30 that it ran. [Another test](../tests/unread.py) keeps for random vectors what each bit needs. Of 1,160 designs (seeds 51–56) 603 had to be rejected, and the message always named a bit that matters and the right property. In 175 others some bits have no driver, and the report was the same with any value in them. The simulator confirmed all 342 witnesses that it was given. Of 60 kinds of deliberate errors the tests detected 58. The other two change no result.

In the survey 55 modules are now rejected instead of 70, and none is newly rejected. Seven of the 15 are those above. The other eight are the tops of three processors and parts of them. There some members of structures get no value, and nothing that matters reads them. The eighth module with an incomplete `always_comb` is still rejected, because with its default parameters an output depends on a bit without a driver. The simulator confirmed all nine witnesses that it was given for four of the 15. For most of the others the checker found no witness about the outputs within 15 s.

**Signals inside the design that select a clock, 2026-12-28.** In the survey 13 modules stop at a clock that does not come from an input of the top in a form that the checker can follow. In several of them a multiplexer chooses between clocks, and a configuration register or logic behind it selects. Until now `--stable` could only name an input of the top. Now it also holds [signals inside the design](faq.md#hold-a-signal-inside-the-design), and the message names the ones to hold.

- Holding a signal means what `force` means in a testbench. It has one value from the start on, which can be any, and what drives it has no influence. So the verdict is about each fixed setting. It also covers settings that the design never reaches, and it says nothing about a change of the setting.
- The other choice was to accept such a clock without an option and to assume that the register does not change. But then a verdict would rest on a promise that nobody has given. The option makes it visible, and the report lists the signal in `stable`.
- The message looks for the smallest set of up to three signals in front of the clock with which one source is left for every value. If inputs of the top alone decide the selection, it names these, because then the logic behind them stays as it is. If several sets would do, as in `a ^ b`, it does not guess.
- A gate without a latch gets no hint. There a wrong time of the enable makes a short pulse in the hardware too, so the option would hide what the message is about.

The [new test](../tests/fixed.py) compares each design with a reference that reads an input in place of the held signal. In 240 random designs (seeds 61–66) all modes gave the same results. In 36 others such a signal selects a clock, and the test holds only what the messages name. For 20 of them this was enough. In 128 designs of other tests 232 inputs became signals inside the design, and no result changed. The simulator repeated all 96 witnesses that it was given with `force`. Of 72 kinds of deliberate errors the tests detected 51. The others change no result. They concern cleaning up, checks that another one repeats, or a hint in a message.

In the survey still 55 of 2,493 modules are rejected, because the user has to choose what to hold. With what the messages name three of the 13 modules that stop at their clocks are accepted.

**Parts of a signal in loops, 2026-12-28.** In the survey a module was rejected with `multiple combinational drivers`, although each bit of its signal has one driver. One block assigns `r[i].x` in a loop, and another assigns `r[i].y`. The checker used to give a block every bit that some value of the index could select. Now it goes through the [passes of a loop](supported-syntax.md#combinational-logic) before it decides which block drives which bit. It also leaves out branches that constants exclude.

- This follows the same rules as reading the block itself. If the two did not agree, a bit could lose its driver without notice. So the checker ends with an error if a block assigns a bit that it has not claimed.
- Some bits are named in a block, but no pass assigns them. Such a bit belongs to the first block that names it, and like any other value of a missing path it is open. The report lists the signal under `incomplete` if the block is an `always_comb`.
- An index in a variable of the block, such as `k` in `k = i + 2; r[k] = a;`, still counts as any value.

The [new test](../tests/loop_parts.py) builds random signals whose bits several blocks drive in loops. It keeps a list of who drives each bit, and an interpreter runs the blocks. The checker must reject a design exactly if two blocks drive one bit. It did so for 214 random designs (seeds 71–74), of which 13 have such a bit and 201 do not. For the 201 the report named all 228 bits that no pass assigns. The simulator confirmed all 84 witnesses that it was given. 66 more need a value that a block holds and were not replayed. The tests detect all 33 kinds of deliberate errors.

In the survey 54 of 2,493 modules are now rejected instead of 55, and none is newly rejected. Little is left that the checker could accept with more syntax:

| Modules | Reason | What helps |
|---:|---|---|
| 18 | A clock that `ClockTree` cannot follow, such as one from a multiplexer | `--stable` for what the message names, in 11 of them. This is enough for three. Most of the others stop at a further reason |
| 11 | A signal without a driver | `--free` |
| 9 | A module or a type that the survey does not find, or an associative array | Files for the survey |
| 5 | A clock used as data | The survey has chosen the wrong clock |
| 4 | An event list that lacks a signal | Nothing, simulation and hardware differ |
| 7 | Others, such as cycles, overlapping drivers and parameters that do not fit | One of them needs an `always_latch` that writes words of an array in a loop |

**Checks in combinational blocks, 2026-12-28.** Of the 3,080 public modules in the survey 587 have no clock. Until now the checker could do nothing with them, because it stopped with `missing input clk`. It also rejected every immediate assertion in an `always_comb`, although this is the natural place for a check in such a module. [Both now work](faq.md#q51-how-does-the-checker-treat-assertions-in-always_comb-and-designs-without-a-clock).

- The check counts at every sample, with the values that all signals have in the end. This is what a register could take over. The other choice was to look at every moment at which simulation runs the block. But then an assertion about a register and an input would fail right after nearly every edge, and nobody could use the result.
- Without a clock a sample is one value for all inputs. So the first sample shows everything, and a run with any depth is a complete check.
- A failure with `else $fatal` can end a simulation right after an edge. For [`simulation_ends`](faq.md#q50-how-does-the-checker-treat-finish-in-a-design) the checker therefore also evaluates the check with the new registers and the old inputs.
- A design without any goal is now rejected with `no assertions or cover goals`, also if it has no clock.

The [new test](../tests/combinational_checks.py) finds the first sample of each goal on its own, from all reachable states and all inputs. All modes agreed with it on 159 random designs (seeds 31–34), of which 58 have no clock. The simulator confirmed all 305 witnesses that it was given, and 172 others need the note that an action ends the simulation too early. The tests detect 29 of 33 kinds of deliberate errors. The other four change no result.

Of the 587 modules without a clock 567 are now accepted. Eight do not pass slang, because they need files or macros that the survey does not have. The other 12 are rejected, most of them testbenches.

- Arrays (memories): updates when the write address is a variable, out-of-range indices.
- Reset verification: asynchronous reset, circuits containing registers without an initial value, and the handling of four-state expressions such as `=== 1'bx` (D6).
- SVA: explicit `disable iff` and `default disable iff`, `##N`, bounded repetition, `$rose`, `$fell` and `$stable`, next-cycle implication in `assume`. Conditions that span several samples are expressed by adding monitor circuits with history to the state.
- Immediate `assert`, `assume` and `cover` inside clocked `always` blocks. All the check code for the FIFO and the reset in the teaching material takes this form (D5).
- Counterexample replay: build a kirimasim testbench and a VCD from `trace`. A VCD can be opened in Surfer and with kirimasim-regress's `view`.

The completion criteria are those of P3 in the shared specification: compare the bounded part of the 38 exercises of the teaching material with both checkers, and match waveforms in replays that include arbitrary initial values.

### P4 k-induction and auxiliary invariants

**Experimental implementation, 2026-12-17.** Checked the [base and step](../src/k_induction.cpp) separately for both shared `guard.sv` versions at K=1..3. [Enumeration](../tests/k_induction.py) on 5,000 designs (seed 302) gave 2,647 base failures, 592 step-only witnesses and 1,761 cases with both UNSAT. Tests caught allowing a repeated state and initializing the induction step. A proposed shared case changes only the input while holding state. External certificate checking remains outside this experiment.

**One sample of history, 2026-12-17.** A proposed shared case checks `q |=> !q` on `0 → 1 → 1`. The two observations have the same register contents and different predecessors. K=1 returns `STEP_SAT` and K=2 returns `BASE_FAILED` at sample 2. The [tests](../tests/k_induction.py) detected missing previous registers and missing previous inputs in state identity. They enumerate the base and step separately on generated designs and inspect every reachable transition for `ALL_UNSAT`.

**Several assertions, 2026-12-23.** Repeating `--k-induct` checks assertions together. The base checks all of them. Each step assumes all of them at K observations and looks for a failure of one, so the report shows which one lacks support. A read outside a memory is as free as an input. State identity then included its earlier value where a check used it, through `$past` or in the antecedent of `|=>`. The rule in the next record replaces this.

All eight proof exercises of the handbook give `ALL_UNSAT` at the depths of its plan (5 for the reset, 10 for the FIFO). K=1 is enough for seven of them and K=2 for `value-proof` with three stages. Alone, 13 of their 62 assertions give `STEP_SAT` at the same depths. In the 18 accepted exercises with a deliberate fault, the same assertions give `BASE_FAILED`. The proof shell of the local fork build based on `2e6dd92`, which searches invariants with IC3, agreed on every assertion of these 26 exercises. [The comparison](../tests/handbook.py) runs it with `--prover`.

[Enumeration](../tests/k_together.py) of the base, each step and every value read outside the memory matched on 900 designs (seeds 601 to 606, 150 each). For every `ALL_UNSAT` the test also visits all reachable states. In 33 designs the assertions passed only together. Eleven deliberate errors were detected, among them assuming the other assertions at the failing sample, omitting an earlier read from state identity and checking one sample too few in the base. Reports with one label are byte-identical to those of `b468c1e` in 315 runs. A proposed shared case has two registers that copy each other. Neither `!a` nor `!b` is inductive alone at K=1, and together they are.

**Resets in k-induction, 2026-12-23.** `--k-induct` accepts `disable iff` and asynchronous reset with the timing of [FAQ Q27](faq.md#q27-when-does-disable-iff-cancel-a-check) and [Q28](faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset). The step starts in any state that agrees with the resets visible at its first frame, and each later gap may contain a pulse. Both checks list only the pulses that a path needs.

A state now consists of registers and memory words alone, also for checks that use history. No state may repeat up to the first frame that the failing check reads. Suppose two such frames hold the same state on a shortest path to a failure. Remove the frames from the first of them up to the second. The failing check and everything it reads remain, so it fails earlier. If a reset had set the state at the cut, a pulse there sets it again. That pulse can only cancel checks that started before the cut. A check that changes at the cut can only fail earlier still. Assumptions span one sample and keep their inputs. This contradicts the shortest path.

The rule admits fewer paths than before. On 400 generated designs without history all reports equal those of `ff42473`. On 400 with history, 332 are equal, 51 steps changed from `SAT` to `UNSAT` and 17 show another path. The eight proof exercises need the same K, and 12 of their 62 assertions instead of 13 give `STEP_SAT` alone.

[Enumeration](../tests/k_resets.py) of reset edges, samples and checks in order matched on 1,200 designs (seeds 1 to 12, 100 each). They gave 640 `BASE_FAILED`, 57 `STEP_SAT` and 503 `ALL_UNSAT`. For each `ALL_UNSAT` the test visits all reachable states, and 209 of these designs fail without their `disable iff`. Removing any listed pulse removes the failure. kirimasim 0.7.1 (`e7a1e0c8ec14`) reproduced 313 base failures of 400 designs (seeds 1224 and 31 to 33). Twelve deliberate errors were detected, among them requiring distinct states up to the failure itself, starting the step in a state that a visible reset excludes and ignoring the condition at the first sample of an attempt.

The [replay tool](../tools/replay.py) had refused a base failure at sample 0 when another label in the same report needed a preceding sample. It now accepts it.

**Assertions over several samples, 2026-12-24.** `--k-induct` and `--find-invariant` now accept every assertion with an upper bound, also one with checks at several samples such as `req |-> ##[1:3] ack`. If the longest assertion spans D+1 samples, the step of k-induction starts with D frames of history, and its first K+1 states differ. The argument above still holds, because the failing check reads nothing before the last D+1 frames. In the search for invariants a state is bad if an attempt that starts there fails on some legal path. The inputs of the later samples are extra inputs of that question. No history registers are needed, and an invariant still speaks about one state.

[A search of every path](../tests/long_proofs.py) of random machines knows the first failure of each assertion or that there is none. All verdicts matched on 1,307 machines (seeds 1801 to 1805, 250 each, and 60 of seed 1806 with yices as a second solver). `--k-induct` gave 775 `ALL_UNSAT`, 247 `BASE_FAILED` and 285 `STEP_SAT`. `--find-invariant` proved 992 and found the failures of the other 315, of which 62 come after the first bounded search. The test also checks that the machine can take each of the 492 reported steps and that every invariant with clauses, 682 in all, closes under the transitions and excludes every failure. The checker declined 3 more machines because a property exceeds the limit of 256 cases or alternatives. Of 44 deliberate errors 37 were detected. The other 7 change no verdict. They only lose speed or repeat a condition that another check covers.

**Registers that remember an attempt, 2026-12-24.** `--k-induct` and `--find-invariant` now also accept assumptions over several samples and assertions without an upper bound. A step starts in an arbitrary state, so what an attempt has seen before must be part of the state. The checker adds [registers](../src/helper.cpp) to a copy of the design for this.

- An assumption becomes one condition on one sample: no attempt fails a check there. A chain of one-bit registers carries each attempt from sample to sample as long as its conditions hold. Ways to match that start alike share their registers.
- A sequence without an upper bound already is an automaton. Each of its states becomes a register, and the assertion becomes a check at the sample where the sequence matches.
- `$past` in these properties reads a register with the earlier value.
- An assertion with an upper bound stays as it is, because its history frames cost less than registers.

A `disable iff` also cancels an attempt if its condition holds only between two samples. For an assertion, such a pulse of an input that resets nothing can never add a failure. For an assumption over several samples it can, because it releases the environment. That is why these were rejected so far. The search now gives every input in such a condition a free pulse in each gap, and the registers of the attempts have the condition as an asynchronous reset. So two equal states have the same open attempts, and the argument about repeated states still holds.

The bounded searches use the design without the added registers. They confirm every failure, so an error in the registers cannot invent one. A report lists the registers in `helpers` with their next values as SystemVerilog, and the invariant can be checked in the design after copying them there.

A [new test](../tests/helpers.py) works out what each assumption and assertion still requires after every sample and follows all paths of random machines, with and without pulses. All verdicts matched on 1,057 machines (seeds 1901 to 1905 with `--count 200`, and seed 1906 with `--count 60`, yices and kirimasim 0.7.1). `--k-induct` gave 635 `ALL_UNSAT`, 86 `BASE_FAILED`, 320 `STEP_SAT` and 16 `INCONSISTENT`. `--find-invariant` proved 759, found the failures of 281, of which 185 come after the first bounded search, and reported 17 as `INCONSISTENT`. 208 of the proofs need an assumption over several samples. The test also runs the reported registers beside the machine and compares 2,650 texts with an evaluator for expressions. This found lost signs and operators that need parentheses while the text was being written. Of 49 kinds of deliberate errors, 44 were detected. The other five cannot change a result. The first version of the test missed several others, so machines that start to move only at sample 9 and fixed cases were added. The verdicts of the 429 shared reports and of the handbook exercises did not change.

Extend the one step of P4a to k steps, and report the base case and the inductive step separately. Add the constraint that all states on a path are distinct. A counterexample found only in the inductive step is not classified as a violation. The completion criteria are those of P4 in the shared specification.

### P5 IC3/PDR and unbounded verdicts

Find invariants automatically. The method is chosen at the start of P5 by evaluating the candidates on the cases gathered up to P4. There are three candidates.

| Candidate | Advantages | Needs checking |
|---|---|---|
| Implement our own PDR on top of Z3 | No new dependencies. Invariants found can be written with RTL signal names | The amount of implementation and testing |
| Pass the transition system to Z3's fixed-point engine (Spacer) | Small implementation | How far Z3 5.3.3 handles bit-vector transition systems has not been checked |
| Write the intermediate representation as Btor2 and pass it to an external engine | Results can be compared using the same external engine as the fork | The external engine's license and version. Using the same engine as the fork lowers independence |

Whatever the method, the invariants found go through the three checks of P4a. Introducing the verdict name `PROVEN` follows the conditions of the shared specification and is not decided by this repository alone.

**Comparison of the methods, 2026-12-23.** A prototype outside this repository took initial states, transitions and failure conditions from the checker's own encoder and gave them to all three methods. A check that spans two samples reads the inputs of the next sample as extra inputs, so no history registers are needed. The external route wrote Btor2 for the IC3 engine of the local fork build and AIGER for the ABC that comes with Yosys 0.70. The table counts correct answers within 10 s on macOS arm64. No method gave a wrong one.

| Cases | Own PDR | Spacer | ABC `pdr` | Fork IC3 |
|---|---:|---:|---:|---:|
| 266 handbook checks: each assertion of 32 exercises alone, and the eight proofs jointly | 266 | 266 | 266 | 266 |
| Reachability of 300 states in 100 transition tables | 300 | 300 | 300 | 300 |
| 240 random designs with resets, `disable iff` and history | 240 | 240 | 240 | 240 |
| 40 designs of growing size | 33 | 33 | 37 | 32 |

The answers come from enumeration for the tables and random designs, and from the construction of the 40 designs. For 153 handbook checks the bounded search only shows that no failure occurs in the first 10 samples, and all four methods proved them. Each assertion of the proof exercises was proved without support from the others. On 2,000 more random designs (seeds 9101 to 9105, 9111 to 9115, 9121 to 9125 and 9131 to 9135, 100 each) our PDR and Spacer again matched enumeration.

- **Our PDR** needs more time as designs grow. With 45 s it also proved FIFO data integrity for 8 entries of 4 and 8 bits, but not an 8-bit credit counter or a pipeline of 16 stages. Its invariants are clauses over single register bits, which translate directly to RTL names. Two equal 32-bit counters took 34 s and 1,121 clauses.
- **Spacer** proved the same counters in 0.04 s with two word-level equalities. It did not finish FIFO data integrity for 4 entries of 4 bits, even with 45 s. Seven of its 153 proofs for the 240 random designs used an invariant with quantifiers.
- **ABC** was the fastest on larger designs. Its `read_aiger` command takes registers without an initial value as 0 and then reported 237 reachable states as unreachable. Reading the same files with `&r` gave the correct answers. Invariants from this route would have to be mapped back from bits to RTL names.
- **Licenses** on 2026-12-23: ABC has its own permissive license, Pono and rIC3 use BSD-3-Clause and AVR uses GPL-3.0. Pono, rIC3 and AVR were not run.

Our PDR needs a similar number of queries to ABC, at 0.1 to 0.2 ms each instead of about 0.03 ms. Three changes brought the FIFO with 4 entries of 4 bits from more than 15 s down to 1.5 s: one timer for the whole run instead of a Z3 timeout for each query, reading a model only when it starts a new obligation, and rebuilding the solver every 300 queries.

**Checking an invariant independently.** Three checks of increasing distance from the search were tried on 307 of our PDR's proofs. Of these, 129 needed an invariant and the others hold in every state.

| Check | Shares with the search | Result |
|---|---|---|
| The three P4a checks in a new Z3 context | Encoder and solver | All accepted |
| The same formulas as SMT-LIB 2 files in Yices 2 | Encoder | The same answers as Z3. After removing a clause or flipping a literal, both rejected the same 236 variants |
| The invariant as an added assertion, proved by the fork | Nothing but the source text | All 54 invariants of the handbook proofs proved. After negating one clause, all 54 failed |

[D9](#7-decisions-to-make-first) chose our own PDR. The next steps are:

- [x] Compare the three methods and ways to check their results
- [x] Decide D9
- [x] Search for an invariant for the assertions that `--k-induct` accepts, and confirm each failure with the bounded search
- [x] Accept an invariant only after the three checks in a new context, and write the formulas as SMT-LIB 2 files
- [x] Test against enumeration, damaged invariants, the handbook assertions one by one and the fork
- [x] Report assumptions that contradict each other at any later sample
- [x] Do the same for `ALL_UNSAT` from `--k-induct` and `--induct`
- [x] Find relations between whole registers, for designs in which clauses over single bits are too many
- [ ] Let another program check the whole result, including the translation from SystemVerilog

**Independent checks on a subset, 2026-12-30.** The [recheck tool](unbounded-proofs.md#recheck-the-original-design) checks the saved formulas and the source assertions separately for a single module without assumptions or helpers. With Yices 2.7.0 and IC3 in kirimasim-formal `5cca453`, the [test](../tests/proof_recheck.py) confirmed two targets and their invariant. It detected changed RTL, a false invariant, a satisfiable replacement query and a missing file. Checking the correspondence of formulas and source across all supported constructs remains open.

**Search for invariants, 2026-12-23.** `--find-invariant` runs the bounded search over eight samples, then [our PDR](../src/pdr.cpp), and writes `invariant.json`. The search only proposes. A failing path counts once the bounded search finds it as well, and an invariant once it passes the [three checks](../src/induction.cpp) of P4a, now for several assertions and with resets. A proposal that fails its check ends the run with exit code 3. [README](../README.md#search-for-an-invariant-experimental) and [FAQ Q29](faq.md#q29-how-do-i-read-the-invariant-that---find-invariant-reports) describe the output.

[The tests](../tests/invariants.py) read the reported clauses and repeat the three checks in Python over every state, input and reset pulse. They matched on 3,000 random designs (seeds 1 to 10, 150 of each of two kinds). Of these, 926 failed and 2,074 had an invariant, which was not empty for 1,757. Yices 2.7.0 answered `unsat` to every query. In another 600 designs with resets (seeds 31 to 35 and 1226, 100 each), kirimasim 0.7.1 reproduced every failure that needs no value from outside a memory.

[The handbook comparison](../tests/handbook.py) now finds an invariant for each of the 62 assertions of the eight proof exercises alone. For 16 of them it is empty. Yices accepted all queries, and the fork proved the other 46 invariants as added assertions. The 18 exercises with a failing assertion gave the same first failures as the bounded search. Of the 40 designs of growing size, 32 finished within 10 s, with no wrong answer. Those left were the 6-, 8- and 12-bit credit counters, FIFO data integrity with 8 entries, one pair of 32-bit counters, the 16-stage pipeline and a failure at sample 100, which the search found but the bounded search did not confirm in time.

Tests detected 19 deliberate errors. Five lost or added a clause, with the checks intact or disabled. The others include ignoring resets or assumptions in the search or in a check, a bounded search that is one sample short, swapped bit indices and a failure missing from the status.

For a single query, the default solver of Z3 5.3.3 chooses a strategy of its own for bit vectors. On one design with three state bits it did not finish within the limit, while the basic solver and Yices answered at once. The three checks now use the basic solver, also for `--induct`.

**Assumptions that contradict each other later, 2026-12-23.** A proof is empty after the last sample that a legal path reaches. Before this change `--find-invariant` noticed that only within the first eight samples. It now looks for [paths without an end](../src/paths.cpp) in two steps, and reports `INVARIANT_FOUND` only if one of them succeeds.

1. Collect values of the next inputs until one of them continues every legal sample in the invariant. Resets, pulses and values from outside a memory belong to these choices. The final query has no quantifier, so another solver can repeat it.
2. Otherwise extend a path sample by sample until it repeats an earlier sample or no path is left, for at most 256 samples. The bounded search confirms a contradiction.

Step 1 settled all eight proof exercises of the handbook and the 17 designs of the shared tests that the mode accepts with all their assertions.

[The tests](../tests/invariants.py) now also draw assumptions about registers and walks through up to 16 states that an assumption can stop. All verdicts and first illegal samples of 4,500 designs (seeds 1 to 10, 150 of each of three kinds) matched enumeration: 2,510 with an invariant, 1,025 failures and 965 contradictions, of which 172 in the walks came after sample 8. A repeated sample was the evidence for 263 invariants. Yices again answered `unsat` to every query. kirimasim 0.7.1 reproduced the failures of 1,200 designs with resets or walks (seeds 31 to 35 and 1226) that need no value from outside a memory. Tests detected eleven more deliberate errors, among them a dead end taken as a continuation, choices that share one next state although a reset changes it, and a repetition that ignores the inputs.

**The same for k-induction, 2026-12-23.** `--k-induct` saw a contradiction only within its base, so it reported `ALL_UNSAT` at K=2 for a design whose paths all end before sample 12. It now looks for a path without an end once the base and all steps are `UNSAT`, and gives `INCONSISTENT` or `INCONCLUSIVE` otherwise. Step 1 may use the assertions, because they then hold at every legal sample. It takes only those that the step checks at a single sample. One such assertion can exclude an unreachable state from which no path goes on.

All eight proof exercises of the handbook and the control in the shared `guard.sv` still give `ALL_UNSAT`. Verdicts and first illegal samples of 2,400 designs matched enumeration in the tests for [several assertions](../tests/k_together.py) and for [resets](../tests/k_resets.py) (seeds 1 to 8, 150 each): 937 `ALL_UNSAT`, 365 `STEP_SAT`, 747 `BASE_FAILED` and 351 `INCONSISTENT`, 94 of them after the base. The walks in the invariant test (seeds 1 to 10, 150 each) added 305 contradictions after the base. Yices answered `unsat` to every query for step 1. The tests detected ten deliberate errors in this part, among them a use of assertions that span two samples and a reason taken from the shorter base. An eleventh changes no verdict: if a time limit stops a step, it still looks for a path without an end.

**The same for `--induct`, 2026-12-23.** `--induct` never looked at the assumptions together and left that to the user. It now looks for a path without an end once its three checks are `UNSAT`. Unlike the other two modes it has no search from the initial state. If no sample is legal at all, step 1 succeeds for no reason, and the first version reported `ALL_UNSAT` for such a design. The random test found this before the change was committed. Step 1 now first requires a legal path to sample 1. The other two modes were not affected, because their base already contains a legal sample.

[The random test](../tests/random_induction.py) now also walks through up to 12 of 16 states, with the visited states as the candidate and an assumption that may stop the walk. Results and first illegal samples of 4,000 cases (seeds 1 to 8, 500 each) matched enumeration: 809 `ALL_UNSAT` and 636 `INCONSISTENT`, 436 of them after sample 2. The tests detected nine of ten deliberate errors in this part. The tenth requires only sample 0 to be legal. That is enough for all current callers, so no verdict changes.

kirimasim-unr reads `induction.json`. Its entries in `checks` keep their form. A copy of revision `eed9ec6` accepted reports with an endless path as before. It treats `INCONSISTENT` and an undecided `legal_paths` as an error of the tool. That does not accept a point as unreachable, but kirimasim-unr needs a change to give the reason.

**Relations between whole registers, 2026-12-23.** Our PDR describes states by single bits. For two equal 32-bit counters, or credits that move between two counters, it needs hundreds of clauses or does not finish. `--find-invariant` now [guesses relations](../src/relations.cpp) before the search, in the forms listed in [FAQ Q29](faq.md#q29-how-do-i-read-the-invariant-that---find-invariant-reports).

1. Follow up to 24 random legal paths of 32 samples and collect the relations that hold in all of them. Inputs of one bit are often held for a while, and resets are rare, so that the paths get further.
2. Drop relations until the others hold initially and after every legal step. PDR then assumes the rest and adds clauses where they are not enough.
3. Keep only the relations and clauses that the assertion needs, directly or through others.

Guesses are proposals like those of PDR. The result still has to pass the three checks of P4a, which now include the relations. The guesses use at most a quarter of the remaining time, or 10 s. If a query of the first bounded search is too hard, the samples before it now count as the prefix. The proof does not depend on its length.

| Designs | Decided within 10 s before | Now |
|---|---:|---:|
| The 40 designs of growing size | 32 | 39 |
| 24 more designs in other styles, written afterwards as a check | 16 | 23 |

The new figures are CPU time on macOS arm64, because other work was running on the machine. The earlier ones are elapsed time. Credit counters of 12 bits, FIFO data integrity with 8 entries of 8 bits and the 16-stage pipeline now take less than 1 s. A failure at sample 100 takes 10 to 17 s, most of it for the confirmation by the bounded search. Two of the 24 designs, sums of two partial totals of 8 and 16 bits, needed two changes made after this check: the shorter prefix above, and guesses that leave out a first sample in which registers have no value yet. The 32-bit version still did not finish, because its step needs the associativity of addition. On the 16-bit version five strategies of Z3 all took 2 to 3 s for that query.

[The tests](../tests/relations.py) evaluate the reported text in Python, repeat the three checks over every state and input, and give each invariant back to the checker as an assertion. All 600 random designs (seeds 1 to 8, 75 each) matched: 83 failed and 517 had an invariant, 461 with a relation. After the change the [earlier test](../tests/invariants.py) again matched on 4,500 designs (seeds 1 to 10, 150 of each of three kinds). Yices answered `unsat` to every query. The handbook gives the same verdicts as before, and the fork proved the 46 invariants that are not empty. The tests detected all 20 deliberate errors in this part, among them a text that differs from the checked relation and relations that are not checked over a step. One of them, a memory index without a word, was found only after a design for it was added.

**Proofs about large designs, 2026-12-28.** Bounded checks have long left out what a goal does not need. The proofs did this only by following dependencies. A register that reads a memory depends on every word, although a proof may not need any of them. For an assertion about one flag beside a memory of one megabit `--find-invariant` ran for more than 20 s without a result.

1. The search starts with the registers that the failure reads. Others come in when a formula or a cube needs them.
2. If the value of a register after a step would bring in 2,000 or more bits, this value stays open at first. A proof without it is right. Only a path to a failure needs all such values, and then the search adds them one after another.
3. The search has a Boolean for each bit and no words. Z3 takes much longer to give out a model with words, in particular if they come in at different times.
4. In `--find-invariant` the three final checks leave out the next value of every register that nothing in the formula reads. Their conclusion is the same, because such an equation always has a solution. `--induct` still writes out all of them, because other tools read its files.
5. Above 50,000 state bits there is no search for relations between registers.
6. `--k-induct` compares whole states so that none repeats. It now joins the registers in pairs of equal size, because Z3 flattened one long concatenation again for each word of a memory.

The flag beside the memory now takes 0.3 s of CPU time. A design in which the proof needs every word is about as fast as before. We compared both versions on 277 public modules with the same generated assertions, at most four for each, in random order. The total time was limited to 10 s, while other work was running. `STEP_SAT` counts as decided.

| Mode | Assertions | Open before | Open now | Longer than 12 s before | Now |
|---|---:|---:|---:|---:|---:|
| `--k-induct` with K = 3 | 614 | 24 | 14 | 11 | 0 |
| `--find-invariant` | 614 | 38 | 23 | 4 | 0 |

One assertion in each mode was decided only before, both close to a time limit. All others that both versions decided have the same verdict.

Public modules also served for a check of the whole chain. For 228 of them the simulator ran up to 22 random stimuli each, 5,016 runs in total, with up to 300 samples. No assertion failed there at an earlier sample than the checker reports, and none that it had proved failed at all.

The tests of the proof modes run the same designs with a limit of 2 bits instead of 2,000, so that nearly every value is open at first. All results were the same.

### P6 Performance, portability, resource limits, distribution audit

**Search optimization, 2026-12-17.** The 45-second outer limit on `wide_truncate` at depth 150 prompted optional checks in [bounded search](../src/search.cpp). At depths of at least 32 after an exact eight-sample prefix, check that repeating inputs permits every legal frame to extend. Separately look for an outstanding goal after one to four consecutive hit-free samples. This second check leaves inputs free and includes a preceding frame for delayed implications. Only discharge the remaining bound when both counterexample queries are unsatisfiable. Optional checks are capped at 100 ms each within the configured budgets. Compared 1,000 random cases at depth 40 (seed 17) and [late events](../tests/long_bound.py). Tests detected a mutation bypassing the extension check.

**Memory limit and signals, 2026-12-23.** Total time, the memory limit and a signal now end a run in the same way in every mode, and the report keeps what was decided before. [FAQ Q31](faq.md#q31-what-is-left-if-i-stop-a-run-or-it-runs-out-of-memory) lists the cases. Before, SIGTERM left an empty output directory. Z3 took SIGINT for itself during a query, so Ctrl-C ended only that query with the reason `unknown` and the run went on.

- `--memory-limit-mb` counts Z3's own allocations. That works on every system and gives nearly the same result in a build with sanitizers. A thread looks every 10 ms and interrupts the query. Z3 has a hard limit of its own, but it throws in the middle of an update, and earlier results could be lost. With limits of 25 to 250 on three designs Z3 exceeded the limit by at most 15 MiB. The whole process used 1.2 to 1.7 times the limit.
- After a signal the checker writes the report and then ends by the same signal. The shared 0.3 proposal treats a run ended from outside as failed, and that does not change. A caller that ignores a signal, as `nohup` does, still has it ignored.
- Reports are written under another name and renamed at the end. A run that is killed or finds no space leaves no report that is cut short.
- An interrupt that reaches Z3 just after a query makes the next call on the solver fail. The thread therefore interrupts only during a query, and an empty query clears one that comes late.

[The tests](../tests/limits.py) stop heavy searches with each signal and by memory in all four modes. They also send SIGTERM at 1,000 random moments of short runs (seeds 41 to 44, 250 each). Each report was either absent, equal to that of the whole run or a correct part of it, as in 539 cases. Tests detected 16 deliberate errors. Two more, interrupts outside a query and a late one that is not cleared, need a coincidence of microseconds. With a delay added at the critical point, the report was lost with either error and kept without them. All 429 shared reports are byte-identical to those of `ca0eeac`, and the run time did not change.

`memory_limit` and `interrupted` are new values of `reason`, and `memory_limit_mb` is a new entry of `budget`. The shared 0.3 proposal needs them before it becomes final.

**Benchmarks, 2026-12-23.** The [performance record](notes/performance-2026-12-23.md) measures seven circuits in 31 cases with [tests/bench.py](../tests/bench.py), which also checks every verdict. It compares two versions by instructions, since CPU time varied by up to 43 % under load. The groups of goals below follow from it.

**Limit of the optional checks, 2026-12-23.** The optional checks for long bounds now stop after an amount of work in Z3 (`rlimit`) instead of 100 ms of elapsed time each. Together they may use as much as the search did for the first eight samples, or about 0.1 s of work if that is more. With 48 counters at depth 64 and 18 runs at once, all 18 runs used to fall back to the ordinary search. Now all of them use the shortcut. The [tests](../tests/long_bound.py) check that verdicts stay correct when the limit is reached and that the shortcut is really used. They detected two deliberate errors: taking the limit for the absence of a counterexample, and never using the shortcut. 1,000 random cases at depth 40 (seeds 17 to 20) match the enumeration, and the reports of the 429 shared cases are byte for byte the same as before.

**Groups of goals, 2026-12-24.** The bounded search now finds out [what each goal depends on](../src/cone.cpp) and uses a solver for each [group of related goals](architecture.md#groups-of-goals), at most 32. A goal is assumed for one query instead of being added and removed again, so the solver keeps what it learns. On the [benchmarks](notes/performance-2026-12-24.md) the bounded checks took 8 instead of 44 s. Runs with many independent goals need up to three times the memory.

- A part of the design is searched together with every assumption that shares a signal with it. A separate solver with all assumptions decides whether a path is legal. The whole design completes each witness, and a path that does not fit would end the run with an error.
- [The tests](../tests/cones.py) draw designs with three parts that expressions, resets, disable conditions and assumptions can connect. The reference searches the whole design and follows each witness through it. 3,200 designs (seeds 11 to 18, 400 each) with 8,697 hits and 4,339 triggers matched, 387 of the hits at sample 8 or later. 321 further witnesses were replayed in kirimasim 0.7.1.
- All 429 shared reports have the same verdicts, reasons and samples as those of `877edc7`, and 238 are byte-identical. The others contain a different witness. All 1,764 witnesses passed replay. The results on the handbook did not change.
- Tests detected 26 deliberate errors, among them a missing guard, index, disable condition or assumption, and a goal given up too early. Eight more variants change only the speed or the memory, or leave out something that another rule adds anyway.

**Parts of the design in proofs, 2026-12-24.** The [questions of the proofs](architecture.md#groups-of-goals) now leave out what does not matter. On 12 [benchmarks](notes/performance-2026-12-24.md#proofs-over-parts-of-the-design) the proofs took 2 instead of 29 s. The three checks of an invariant and those of `--induct` still use the whole design.

- **State.** In the step of `--k-induct` only registers that the failing assertion depends on make two states distinct, together with those of the assumptions connected to it. The [argument for the shortest path](#p4-k-induction-and-auxiliary-invariants) still holds: the frames between two such states can be removed from this part alone, and the rest of the design keeps the first frames of its own legal path. Another assertion may fail on the new path, but then a failure comes earlier still. A free-running counter that has nothing to do with the assertion no longer turns `ALL_UNSAT` into `STEP_SAT`.
- **Other assertions.** The step first assumes only the assertions inside that part. If this is `UNSAT`, more assumptions cannot change it. Otherwise it adds those that share a signal, and the whole design completes the path that is reported.
- **Paths without an end.** `legal_paths` follows only what the assumptions depend on, and `frames` lists only these signals. An unrelated counter no longer leads to `bound_exhausted`.
- **Relations.** If an assertion names only some words of a memory, the search relates each of them alone, as in `at != 2'd1 || mem[1] == want`.
- [The tests](../tests/cones.py) prove 1,040 random designs with several parts in both modes and compare verdicts, step paths and invariants with a search of the whole design. [The enumeration of steps](../tests/k_resets.py) computes the dependencies on its own and matched on 920 designs. Tests detected 33 deliberate errors. Two mistakes of the first version showed up on the way: it lost pulses that cancel an assumed assertion, and it compared the number of assumed assertions instead of the assertions.

**Long paths and deep nesting, 2026-12-28.** The checker, slang and Z3 follow expressions by recursion. A path through about 20,000 assignments, such as `assign c[i + 1] = c[i] & en[i];` in a generate loop, therefore ended in a crash. The checker now runs in a thread with a stack of 1 GiB. The system only takes the part of it that is in use. If it refuses such a thread, everything runs in the first one as before.

slang stops at 1,024 levels of nesting, for example in a chain of `else if`. The limit is now 20,000 levels. Beyond it the report was `expected a module with the name m`, because the parser drops the module. Such a syntax error now appears with its place. [The tests](../tests/styles.py) check paths through 20,000 signals, loops with as many passes and 5,000 levels of nesting.

**Large tables, 2026-12-28.** A `case` or a chain of `else if` with 800 items kept the bounded search busy for more than a minute, although the question is easy. The time went into the search of Z3's general solver. Its SAT solver needs 0.1 s, but is slower on most of the [benchmarks](../tests/bench.py), up to nine times. [Both now take turns](architecture.md#two-solvers-of-z3) on hard questions, in all modes. The amounts of work come from 16,000 questions about public modules, each given to both solvers.

- The first version copied the formulas from the general solver and went on with a solver after an interrupt. Both gave paths that do not exist, because Z3 removes variables during a query. The checks of complete paths found some of them, and the tests found the others. Now the checker keeps the formulas itself and starts a new solver after each interrupt.
- To test this, a build with 2,000 units instead of 3 million changes the solver all the time. In it, more than 200,000 answers with a path were compared with the original formulas, and none was wrong.

**Goal profiles, 2026-12-30.** [Bounded profiles](reference.md#measuring-individual-goals) showed that sample 6 of `u_dut.ap_sound` reached the 20 s query limit in a depth-7 run on the DDR `mc_sched_reset` target. Trials changing which solver or which goal went first still left widely different numbers of goals undecided under different loads. Keep the default order and compare both solver work and undecided goals on identical inputs.

The remaining work on speed:

- A single hard goal, such as a sum over data in `pipeline`, gains nothing from groups.
- Building and testing on macOS. The configuration on arm64 with slang from source and Z3 from the wheel was checked on 2026-12-13: build, CTest and the native checker's runs of the shared tests. The standalone build including Z3 from source passed on Ubuntu ARM64 on 2026-12-17. Continuous testing on macOS remains open.
- License notices for the dependencies included in distributions (slang, fmt, Boost.Regex, toml++, Z3).

### P7 Comparison with external tools

Compare under the same assumptions and observation points, reduce disagreements to minimal examples and add them to the shared tests. The completion criteria are those of P7 in the shared specification.

### N3 Where to turn coverage points into reachability goals

[D6 in kirimasim-unr](https://github.com/kurochan001/kirimasim-unr/blob/main/docs/development-priorities.ja.md) already has a prototype for lines and branches. Where to maintain it remains open. Keep the P3 reset and `disable iff` work in place and plan these comparisons for P7.

1. On the [U4 example](https://github.com/kurochan001/kirimasim-unr/blob/main/docs/example-u4/README.md), elaborate the RTL independently and express equivalent goals without using the fork's `check_cov` verdict as input. Match initial conditions, assumptions, sampling and depth. Distinguish skipped terms from false ones and state reachability from direct transitions.
2. Compare the first hit sample with exhaustive enumeration on small designs. Return replay inputs or the checked range and stopping reason to UNR. Two bounded misses cannot establish unreachability. Check candidate invariants separately with N2 where supported and reduce disagreements to minimal examples. UNR handles four-state replay and the final verdict.

## 5. Rules across stages

- **Changes that widen acceptance.** They come with acceptance tests, rejection tests for adjacent unsupported constructs, extensions of the generator and the exhaustive enumeration of the random differential test, and proposed additions to the shared tests.
- **Regression checks.** Report existing and added items separately. If the native checker's `report.json` in the shared tests changes, explain why from the specification.
- **Fault injection.** After adding a test, inject one fault into the checker and confirm that the test fails.
- **Form of a rejection.** A rejection keeps three rules: exit code 2, a reason on the last line of standard error that starts with `invalid or unsupported:`, and no output directory created. The reason stays on one line, because the shared tests require it. A problem in the source ends with its place as `(file:line:column)`, which [tests/positions.py](../tests/positions.py) checks.
- **Documents.** When the supported scope changes, fix the scope section of the README, the glossary and the relevant parts of the FAQ in the same change.

## 6. Constructs the target circuits use

Checked by reading the RTL of the shared tests, the kirimasim-unr examples and the teaching material. The teaching material is [lsi-verification-handbook](https://github.com/kurochan001/lsi-verification-handbook/tree/7293e382044ef74973b57f02519b1575e7a05e9e/examples) `7293e38`. ✓ marks a circuit that uses at least one construct of that row.

| Construct | irq, buffer1 (shared tests) | fsm (L0) | guarded_unit, command_unit (L1) | sync_fifo and its check code | reset_x_unit and its check code | Stage |
|---|:-:|:-:|:-:|:-:|:-:|---|
| One-bit synchronous circuits, concurrent properties | ✓ | ✓ | | | | Supported |
| Multi-bit signals, addition and subtraction, comparison | | | ✓ | ✓ | ✓ | P2 M1, M2 |
| Concatenation, replication, ternary operator, casts | | | ✓ | ✓ | ✓ | P2 M2 |
| `assign`, `wire` with an initializer | | | ✓ | ✓ | ✓ | P2 M3 |
| `always @*` with blocking assignments, `for` | | | | ✓ | ✓ | P2 M3, P3 |
| `parameter`, `localparam`, `$clog2` | | | ✓ | ✓ | ✓ | P2 M4 |
| `case`, `enum` | | | ✓ | ✓ | ✓ | P2 M4 |
| Assignments and initial values with unsized literals (`<= 0`, `= 0`) | | | ✓ | ✓ | | P2 M2 |
| Assignment to bits and ranges, driving different bits from different processes | | | | | ✓ | P2 M5 |
| Submodules, `generate` | | | | ✓ | ✓ | P2 M7 |
| Arrays (memories) | | | | ✓ | | P3 |
| Immediate `assert`, `assume` and `cover` inside `always` | | | | ✓ | ✓ | P3 (D5) |
| Four-state expressions such as `=== 1'bx` | | | | ✓ | | P3 (D6) |

Asynchronous reset and `disable iff` are not used by the circuits in the table. The two L1 circuits have no check code; kirimasim-unr plans to add named `cover property` statements.

## 7. Decisions to make first

| ID | Decision | Recommendation | When to decide |
|---|---|---|---|
| D1 | Whether to merge PR #1, and whether to include accepting constant-false expressions | Merge all of it. To hold back only the acceptance, reverting that commit is enough | Decided by the merge |
| D2 | Names of the budget arguments and the report fields | Use the same names as the fork's F1 and F2, and write them into shared specification 0.3 | Before P1.3 |
| D3 | Inputs and outputs of the induction check: the result file and status names, how auxiliary invariants are passed | Results in a file separate from the bounded check. The first version uses only the negation of the goal | Before P4a, together with kirimasim-unr's U2a |
| D4 | Representation of multi-bit values in `trace` | Width 1 as a number, width 2 and above as a binary string. The signal table declares the width | Before P2 M1, with the shared tests side |
| D5 | Whether the native checker reads the immediate-assertion style of the teaching material, or a version rewritten as concurrent properties goes into the shared tests | Put the rewritten version in the shared tests. The constructs the native checker reads are widened in P3 | Before P3 |
| D6 | Handling of `===` and X literals in the two-valued model | X literals: decided on 2026-12-24, any value for each X bit at each sample, and implemented. Comparisons with X, such as `=== 1'bx`: accepted in bounded checks since 2026-12-25. As long as an operand can be X the result is open, and the report names the place. `--k-induct` and `--find-invariant` follow since 2026-12-26, `--induct` accepts them only where no X can reach them | Before P3 |
| D7 | Whether hierarchy and `generate` go at the end of P2 or move to P3 | At the end of P2 (M7). P2 of the shared specification includes hierarchical labels | After P2 M6 |
| D8 | CI configuration | Start with one Linux configuration. macOS in P6 | P1.2 |
| D9 | How to find invariants, and what makes one acceptable | Our own PDR on Z3. Accept an invariant only after the three P4a checks in a new context, and write their formulas for a second solver. Results go to a separate file without the name `PROVEN`. Add Spacer later if equalities between wide registers matter in practice | Decided on 2026-12-23 as recommended |
| D10 | What to assume about several clocks | Nothing. Every order, ratio and phase is possible, and edges can coincide. Start with clocks that are inputs. Then add gated clocks and an option for the periods | Decided on 2026-12-24 as recommended. Clocks that are inputs, gated clocks, clocks from registers, clocks that an input selects and circuits that switch between clocks while they run are implemented, also as bits of a vector and with both edges, even in one event. So is the option for the periods, with exact ratios |

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Both checkers misread the specification in the same way | Derive expectations from exhaustive enumeration and replay. Do not take agreement between results as evidence of correctness |
| Some declarations do not appear as members in the slang AST (the cause of R2) | When the slang version changes, review the list of constructs that create no members, and add them to the rejection tests |
| Differences between the two-valued model and four-state simulation | Witnesses that depend on state without an initial value are handled as kirimasim-unr's specification says. Four-state expressions: D6 |
| Splitting the implementation (P2 M0) changes one-bit behavior | The random differential test, and comparison of the shared tests' `report.json` |
| Z3 is pinned at 5.3.3 | Keep the run-time check. Keep version upgrades apart from changes of function, and run all tests |
| Tests fall behind the pace at which supported constructs are added | Principle 3: widen the generator and the exhaustive enumeration first |

## 9. Outside this plan

The plan leaves out a desktop GUI, a Tcl shell, applications such as connectivity checking and equivalence checking, liveness checking, metastability at clock domain crossings and four-state X-propagation analysis. These are features the fork has that an independent checker does not need. A stage is added if one becomes necessary.

## 10. Updating the plan

When a stage ends, write the results against its completion criteria and the version into this file, and update the current state in the [handoff](../HANDOFF.md). When the order changes, record the reason and the date. When the shared specification or kirimasim-unr's requests change, start by updating the table in section 3.
