# kirimasim-formal-native

We use AI to assist development. People decide specifications and acceptance. [AI policy](AI_POLICY.md)

[日本語](README.ja.md)

[Development status](#development-status) · [How it works](#how-it-works) · [Building](#building) · [Running](#running) · [Scope](#scope) · [Documents](#documents) · [The kirimasim series](#the-kirimasim-series) · [Introduction to formal verification](docs/getting-started.md) · [Guide to proofs](docs/unbounded-proofs.md) · [Reference](docs/reference.md) · [Supported syntax](docs/supported-syntax.md) · [Glossary](docs/glossary.md) · [FAQ](docs/faq.md) · [Development plan](docs/development-plan.md) · [Shared specification (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

[![Shared specification: 0.2](https://img.shields.io/badge/spec-0.2-875400)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)
[![P1.1: done](https://img.shields.io/badge/P1.1-done-40556B)](#development-status)
[![C++23](https://img.shields.io/badge/C%2B%2B-23-00599C?logo=cplusplus&logoColor=white)](#building)
[![Linux](https://img.shields.io/badge/OS-Linux-FCC624?logo=linux&logoColor=black)](#building)
[![macOS](https://img.shields.io/badge/OS-macOS-000000?logo=apple&logoColor=white)](#macos)
[![License: Apache-2.0 WITH LLVM-exception](https://img.shields.io/badge/license-Apache--2.0%20WITH%20LLVM--exception-blue)](LICENSE)

### Use of commercial simulators and other commercial EDA tools

Commercial software licenses may restrict reverse engineering, use of a product to develop competing products, and publication of comparisons and evaluation results.

To avoid license violations, keep development independent and make verification reproducible, this project prohibits the following activities regardless of the license terms of any individual product.

- Running commercial simulators or other commercial electronic design automation (EDA) tools for the purpose of development, investigation, comparison, or verification within this project
- Comparing behavior, performance or results with those of these products
- Reverse engineering these products or investigating how they work internally
- Asking a third party to perform any of the above activities
- Using or posting output or diagnostics from these products

This prohibition also covers third-party results, anonymized excerpts and summaries. Sharing this material through file attachments or external links is also prohibited.

Base implementation and verification on published standards and specifications, minimal examples you create to reproduce the behavior, analytical solutions, independent reference models and [open-source tools approved by the project](docs/OPEN_SOURCE_TOOLS.md).

## Project overview

kirimasim-formal-native is an independently implemented checker that examines synchronous SystemVerilog circuits by bounded model checking (BMC). It elaborates the design with a [pinned slang](https://github.com/kurochan001/slang/tree/kirimasim-8970e0b1-1), builds the transition and the checked conditions of each sample from the fully typed AST, and decides them in order with Z3. When an assert can be violated or a cover reached within the given depth, it writes the sequence of input and register values as a counterexample.

It shares neither its SV translation nor its solver with [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal), the fork of InFormal. [kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) checks the results of both checkers with the same inputs and independent expectations. [kirimasim simulator](https://github.com/kurochan001/kirimasim) · [Shared specification (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

If formal verification is new to you, start with the [introduction to formal verification](docs/getting-started.md). It uses a one-bit circuit to read a counterexample in which an output that should toggle stays the same, and its tables can be followed before anything is built. The [glossary](docs/glossary.md) explains SVA symbols, BMC, Z3's answers and the fields of `report.json`. The [FAQ](docs/faq.md) covers choosing a depth, narrowing down a cover that was not reached, and handling exit codes and errors.

## Development status

The checker runs bounded checks on synchronous circuits with one or several clocks, also at both edges. Experimental modes prove assertions without a depth limit. All 38 handbook exercises run as bounded checks and match the fork, and the eight that ask for a proof pass. The [validation record](docs/notes/validation-2026-12-17.md) has the counts of the shared tests and the steps to reproduce them.

| Stage | Scope | Status |
| --- | --- | --- |
| P1 | One-bit BMC, two designs, integration with the shared regression runner | Done. The 42 runs, 26 witnesses and 6 replay pairs of the shared tests match the expectations |
| P1.1 | Closing gaps in input checking, random differential testing | Done ([PR #1](https://github.com/kurochan001/kirimasim-formal-native/pull/1)) |
| P1.2 | CI, build checks, version output, registration in the series | Both [CI jobs](HANDOFF.md#ci-on-main) passed on main and on a PR. Registered with the series in [kirima-meta#9](https://github.com/kurochan001/kirima-meta/pull/9) |
| P1.3 | Time budgets, reasons and signal types (kirimasim-unr N1) | Opt-in implementation of the shared 0.3 proposal. Existing calls retain 0.2 output |
| P4a | Inductive checks within the one-bit scope (kirimasim-unr request N2) | `--induct` writes the candidate and three results to `induction.json`. Experimental interface |
| P2 | Multi-bit values, combinational logic, constants, partial updates, hierarchical labels | M0–M7 examples tested. See scope for port and expression restrictions |
| P3 | Arrays, reset, SVA and witness replay | Small memories, waveform export, replay checks, immediate assertions, sequences with an upper bound, sampled values, `disable iff`, asynchronous reset and `for` loops implemented. All 38 handbook exercises run as bounded checks. More language support planned |
| P4–P7 | k-induction, IC3/PDR, performance and distribution, comparison with external tools | Experimental k-induction over several assertions and automatic search for invariants, both also with `disable iff` and asynchronous reset, and the P6 search optimization, solvers for groups of related goals, memory limit and reports after a signal implemented. The eight proof exercises of the handbook pass. Other work planned |

The work and completion criteria of each stage are in the [development plan](docs/development-plan.md), and the reasons behind them in the [review record of 2026-12-13](docs/notes/review-2026-12-13.md). The steps for the next work are in the [development handoff](HANDOFF.md).

## How it works

The checker reads the SV file with slang, checks the supported scope, and then asks Z3 sample by sample. Input outside the scope stops with exit code 2 before the output directory is created. Within the scope, it first checks that a path satisfying the assumptions remains, then searches each goal for a violation or a hit.

![The six steps of a check. A stop while checking the arguments, reading with slang or checking the supported scope gives exit code 2 with neither a report nor an output directory. After the output directory is created, samples 0 to DEPTH − 1 are checked in turn: add the transition and the assumptions, ask Z3 whether a legal path remains (if not, INCONSISTENT), then ask each goal for an assert violation or a cover hit. Finally report.json is written and the exit code is 0, 1 or 4.](docs/diagrams/how-it-works.svg)

## Building

You need Linux or macOS, CMake 3.28 or later, a C++23 compiler, Ninja, Python 3.12 or later and Git. Tested with GCC 14.2, CMake 3.31.10 and Python 3.12 on Linux, and with Apple clang 21, CMake 4.4.4 and Python 3.14 on macOS (arm64). The Linux build with slang from source and Z3 from a wheel also passed with GCC 13.3 and CMake 3.28.3. The Linux CI builds and runs the regression suite with GCC 13 and 14. It also runs ASan and UBSan with GCC 14. Choose one of the routes below.

### Reusing an existing kirimasim build

This is the route that was checked locally. Replace KBUILD with a pinned kirimasim build directory generated with the configuration below. Here Z3 comes from the C++ headers and shared library in the wheel.

```bash
export KBUILD="$(cd ../kirimasim/build && pwd)"
python3 -m venv .venv
.venv/bin/python -m pip install z3-solver==5.3.3.0
export Z3_ROOT="$(.venv/bin/python -c 'import pathlib,z3; print(pathlib.Path(z3.__file__).parent)')"
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DKIRIMASIM_BUILD="$KBUILD" -DZ3_ROOT="$Z3_ROOT"
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
```

Set the same explicit `CMAKE_BUILD_TYPE` for both builds. Configuration checks `KIRIMASIM_BUILD/CMakeCache.txt` and stops for missing or mismatched types. It also rejects incompatible settings for static libraries, threading and mimalloc. On each configure CMake searches the requested `Z3_ROOT` for both the header and the library.

Use kirimasim [2772e55f](https://github.com/kurochan001/kirimasim/tree/2772e55f59805d366c3e7621301860683f3605ea). The route assumes a single-configuration Ninja build on Linux, static slang, threads enabled, SLANG_USE_MIMALLOC=OFF and the same C++ ABI. kirimasim may also be built with KIRIMASIM_WITH_Z3=OFF and KIRIMASIM_WITH_DPI=OFF.

### Standalone build

This configuration fetches the sources at pinned commits. The first run needs network access and a long build. Z3_USE_LIB_GMP=OFF is set. Keep its build directory separate from the one that reuses an existing build.

```bash
cmake -S . -B build-standalone -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build-standalone --target kirimasim-formal-native -j2
ctest --test-dir build-standalone --output-on-failure
```

### macOS

This route was checked on macOS 27.2 (arm64). As in the standalone build, slang is fetched at its pinned commit; Z3 comes from the C++ headers and shared library in the wheel. The executable finds libz3 in .venv through its rpath, so it no longer starts once .venv is moved or deleted.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install z3-solver==5.3.3.0
export Z3_ROOT="$(.venv/bin/python -c 'import pathlib,z3; print(pathlib.Path(z3.__file__).parent)')"
cmake -S . -B build-macos -G Ninja -DCMAKE_BUILD_TYPE=Release -DZ3_ROOT="$Z3_ROOT"
cmake --build build-macos --target kirimasim-formal-native -j"$(sysctl -n hw.ncpu)"
ctest --test-dir build-macos --output-on-failure
```

### Run the shared tests with the native checker alone

[CI](.github/workflows/native.yml) tests the newly built executable against the [pinned shared reference models](https://github.com/kurochan001/kirimasim-formal-tests/tree/94406eec6fb3a6a11aadfd1f19f5f0b330826bda). With a trusted checkout next to this repository, run the following in an existing build. Substitute `build-macos` for `build` on macOS.

```bash
cmake -S . -B build -DKF_SHARED_TESTS="$PWD/../kirimasim-formal-tests" -DKF_WARNINGS_AS_ERRORS=ON
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
```

`native-shared` checks 317 one-bit bounded runs, 100 multi-bit runs and 12 hierarchical runs. It also checks 148 operator cases and 196 property cases. Of these 773 cases, 22 require a rejection with the location of a variable divisor. The Linux GCC 14 release job also replays witnesses with kirimasim 0.7.5 after verifying the archive by SHA-256.

A fresh build without `KF_SHARED_TESTS` runs 89 local tests covering smoke cases, names and edges of the clock, several clocks, gated clocks, other forms of gates and the ends of their pulses, clocks from registers, clocks that inputs select, circuits that switch between clocks, both edges of a clock, clocks with periods, latches that data opens, forms of older and of large designs, small forms of public designs, assertions without a label, signals with registers and combinational bits, signals of which loops assign parts, checks in combinational blocks and designs without a clock, C functions, `inout` ports and nets with several drivers, designs that end the simulation, differential testing, CLI behavior, budgets, the memory limit and signals, induction, k-induction with one or several assertions and with resets, the search for invariants and for relations between registers, vectors, variable bit indices, selections outside the declared range, packed structures and arrays, unpacked arrays, combinational logic, operators in nested expressions, functions, tasks, loops and variables of blocks, assignments to parts of a vector, signals that depend on themselves through different bits, the place named by a rejection, designs with several independent parts, constants, branching, hierarchy, long bounds, memories, searches that follow the accesses to a memory, X literals, loops, immediate assertions, temporal assumptions, fixed sequences, sequences of several lengths, named sequences and properties, first values, `disable iff`, also with conditions that need several signals, asynchronous reset, both of them on registers, resets that need several signals at once, resets from bits of vectors, delays, two processes that assign the same register, sampled values, also before the first edge, comparisons with `===`, logic that nothing reads, comparisons with X, goal selection, checking assumptions, signals without a driver that can have any value, signals inside the design that keep one value, signals of which only some bits have a driver, actions of assertions, antecedents, witness export, small benchmark circuits and build configuration. Use `-DKF_SANITIZERS=ON` in a separate build to instrument the checker with ASan and UBSan. See the [handoff](HANDOFF.md#using-the-shared-tests) for individual suites.

`native-machines` checks eight shared four-state transition tables and a single-bit fault in each using BMC and induction. `native-packed-machines` checks the same tables using a two-bit register and BMC.

Use `--scalar` to select the seven one-bit suites. Point `--baseline` at results saved by the shared `./check.sh --all` or by `tests/shared.py --out`. This compares the bytes of `design.sv` and `native/report.json` for each selected case. Use the same revision of the shared tests to keep the inputs identical.

```bash
python3 -B tests/shared.py build/kirimasim-formal-native ../kirimasim-formal-tests \
  --scalar --baseline /path/to/saved-results
```

## Running

```bash
build/kirimasim-formal-native toggle 5 examples/toggle.sv out-toggle
cat out-toggle/report.json
```

Use `--help` for usage or `--version` for the checker, slang and Z3 versions. With no arguments the checker prints usage to standard error and exits with code 2.

The arguments are the top name, the number of samples (2–256), a self-contained SV file and a new output directory. If you built with the macOS route, read `build/` as `build-macos/`. An existing output directory is never overwritten. The result format is kirimasim-formal/1. In the example the initial values are free, and samples 0 to 4 are observed.

| Exit code | Meaning |
| --- | --- |
| 0 | Every target is BOUNDED_SAFE or COVERED. The verdict holds within the given depth |
| 1 | FAILED. The inputs and registers of the counterexample are saved in trace |
| 2 | INCONSISTENT, invalid input, outside the supported scope, or no targets. Input errors create neither a report nor the output directory |
| 3 | Execution error |
| 4 | INCONCLUSIVE, for example a cover not reached within the bound or an undecided solver result |
| Ended by a signal | [The run was stopped from outside](#limits-and-detailed-results). The report holds the results up to then |

### Kinds of checks

Look for counterexamples with a bounded check first. Once none is left, use a check that covers every sample.

![The samples that four checks cover. A bounded check covers samples 0 to DEPTH − 1. k-induction covers the first K observations with its base and the rest with its step. The search for an invariant and --induct cover every sample at once.](docs/diagrams/what-each-check-covers.svg)

| Check | Arguments | Range | Status |
| --- | --- | --- | --- |
| Bounded check | `TOP DEPTH SOURCE.sv NEW_DIR` | Up to the given depth | Shared specification 0.2 |
| [k-induction](#k-induction-experimental) | `--k-induct LABEL TOP K SOURCE.sv NEW_DIR` | Every sample | Experimental |
| [Search for an invariant](#search-for-an-invariant-experimental) | `--find-invariant LABEL TOP SOURCE.sv NEW_DIR` | Every sample | Experimental |
| [Check of a candidate](#one-bit-induction-experimental) | `--induct LABEL TOP SOURCE.sv NEW_DIR` | Every sample, one-bit signals only | Experimental |

The [guide to proofs](docs/unbounded-proofs.md) helps you choose and has examples to run. The [reference](docs/reference.md) lists all options, exit codes and JSON entries.

For a bounded reachability check, use `--goals cover`. The command below checks `cp_pattern` and lists `ap_shift` and `ap_hold` in `skipped`. Use `--goals assert` to check only assertions. Both keep the assumptions, and the verdict covers only the selected goals.

```bash
build/kirimasim-formal-native --goals cover shift 5 examples/shift.sv out-cover
```

Add `--profile` to compare the time, solver attempts and most expensive sample for each label in `profile.properties.goals` in `report.json`. See [measuring individual goals](docs/reference.md#measuring-individual-goals).

### Checking a child's assumptions

A block can assume that its caller reads only when data is available. To check the caller, turn that assumption into an assertion for the whole run. The [example](examples/contracts.sv) allows a read from an empty buffer. The first command finds a failure of `u.has_word` at sample 0. The second checks all assumptions below the top together with `u.empty_after_read`.

```bash
build/kirimasim-formal-native --check-assumption u.has_word contracts 5 examples/contracts.sv out-contract
build/kirimasim-formal-native --check-assumptions-below-top --k-induct u.empty_after_read contracts 2 examples/contracts.sv out-joint
```

Both commands are expected to exit with 1. Change `request` to `request && full` in the assignment to `take` and use new output directories to check the fix. To keep a child's reset or external input constraint, add `--keep-assumption LABEL` to the second form. The checker does not infer which assumptions constrain only the first sample. The report lists converted labels in `checked_assumptions` and the remaining constraints in `assumptions`. Replay uses the original source.

### Multi-bit output

Run `build/kirimasim-formal-native shift 5 examples/shift.sv out-shift` on the [shift register](examples/shift.sv). The `cp_pattern` cover hits at sample 4 with `history` taking the values `"0000" → "0001" → "0010" → "0101" → "1011"`.

When a signal is wider than one bit, `signals` lists the width, signedness, left and right bounds and role of every input and state. The `trace` uses numeric `0` or `1` for one bit. Wider values are exact-width binary strings in declaration order, starting at the left bound. Signed values keep the sign bit.

### Limits and detailed results

The four positional arguments preserve the original output. Use `--details` or any limit to add fields to `report.json` following the [shared 0.3 proposal](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec-0.3.md).

```bash
build/kirimasim-formal-native toggle 5 examples/toggle.sv out-limited \
  --query-timeout-ms 500 --total-timeout-s 10
```

- `--query-timeout-ms` limits one query (default 3000 milliseconds). `--total-timeout-s` limits elapsed time from startup (default unlimited). `--memory-limit-mb` ends the search once Z3 holds that many MiB (default unlimited). Supply each at most once as an integer from 1 to 2147483647. Invalid or repeated limits return 2 before creating output.
- Each query is capped by the remaining total time, including the time spent parsing. Parsing and output are not forcibly interrupted. Use an outer process timeout for a hard wall-clock limit.
- The memory limit counts what Z3 has allocated, not the whole process. In measurements on macOS arm64 the process used 1.2 to 1.7 times the limit at its peak, with the higher ratios for limits below 100. Leave room for this in a container. If the system kills the process first, no report is left.
- SIGINT (Ctrl-C), SIGTERM, SIGHUP and SIGXCPU end the search. The checker writes the report with the results so far and then ends by the same signal, so a caller sees the same status as without the report. A second signal of the same kind ends it at once. SIGKILL cannot be caught.
- A report gets its name only once it is complete. If the output directory has no `report.json`, the run did not get that far. The other JSON reports work the same way.
- If one query times out, the other goals are still checked. Witnesses found earlier remain, even if the search stops later.

This adds `budget`, `versions`, `signals`, `stop_reason` and, for each goal, `reason` and `checked_samples`. The [reference](docs/reference.md#reportjson) explains them.

At depths of 32 or more, after eight samples the checker tries to discharge the remaining bound at once. It checks that every legal frame can be extended by repeating its inputs. Then it checks for each [group of related goals](docs/architecture.md#groups-of-goals) that none of them can first occur later. A group goes on sample by sample if a check is inconclusive or fails, or if an assumption spans several samples or a goal of the group three or more. `checked_samples` includes samples discharged together. All verdicts remain bounded by the requested depth.

### Check whether an assertion can trigger

`build/kirimasim-formal-native --antecedents toggle 5 examples/toggle.sv out-trigger` first checks the original properties. It then uses the remaining budget to look for legal activation of each assertion's implication or immediate execution guard. This diagnostic enables `--details` and preserves the original verdict and exit code.

The `status` of `properties[].antecedent` can be `REACHED`, `NOT_REACHED` or `INCONCLUSIVE`. On a hit, `sample` is the triggering sample and `completion_sample` is the sample at which the last condition of the consequent is due. The path must stay legal through that sample and the `trace` includes it, regardless of whether the consequent holds. `checked_samples` counts completion samples. A miss applies only within the specified depth.

### One-bit induction (experimental)

Use `--induct LABEL TOP SOURCE.sv NEW_DIR` to target one assertion violation or cover hit. Omit the depth. This example checks `ap_flip` over a transition from an arbitrary state.

```bash
build/kirimasim-formal-native --induct ap_flip --invariant "1'b1" toggle examples/toggle.sv out-flip
cat out-flip/induction.json
```

For a same-sample property over state only, the default candidate `P` negates the goal. Supply `--invariant EXPR` for input-dependent properties or next-cycle implications. Use register names, `1'b0`, `1'b1`, parentheses and `! ~ == != & ^ | && ||` with SystemVerilog precedence. Inputs, clocks, history and unknown values are excluded.

`induction.json` (`kirimasim-formal/induction/1`) records the predicate, target, assumption labels, budgets, signals, versions and three independent results.

| Check | Condition for `SAT` |
| --- | --- |
| `initiation` | An initial state violates `P` before applying assumptions |
| `closure` | A transition from any state satisfying `P` under the current assumptions leads outside `P` |
| `exclusion` | A state satisfying `P` admits the goal under the assumptions. Next-cycle implications use one transition and assumptions at both samples |

Three `UNSAT` results give `ALL_UNSAT` (exit 0) if some path also satisfies the assumptions forever. Any `SAT` gives `CANDIDATE_REJECTED` (1). If all three are `UNSAT` but no legal path reaches sample `first_illegal`, the result is `INCONSISTENT` (2). Remaining cases give `INCONCLUSIVE` (4). An undecided check includes a reason. `legal_paths` holds the evidence for a path without an end in the same form as for [`--find-invariant`](#search-for-an-invariant-experimental). The `frames` of a `SAT` check can start in an unreachable state. This mode does not write `report.json`.

### k-induction (experimental)

`--k-induct LABEL TOP K SOURCE.sv NEW_DIR` checks an assertion for K from 1 to 255. Repeat the option to check several assertions together. It accepts scalars and vectors with same-sample assumptions. Use a same-sample assertion or one whose checks all fall one cycle later, such as `req |=> ack` or `1'b1 |=> $stable(q)`. Try the shared `guard.sv` example.

```bash
build/kirimasim-formal-native --k-induct ap_safe guard 2 ../kirimasim-formal-tests/rtl/guard.sv out-k
cat out-k/k-induction.json
```

In `k-induction.json`, `checks.base` checks K observations from the initialized design starting at `first_sample`, the first sample at which every assertion can have finished an attempt. The independent `checks.step` starts in an arbitrary state and looks for K successful observations followed by a failure. No state may repeat on this path up to the first frame that the failing check reads.

An assertion is often true but not inductive by itself. Add the assertions that support it, as for the handbook's FIFO here. The base then checks all of them. The step assumes all of them at the K successful observations and looks for a failure of each one in turn.

```bash
build/kirimasim-formal-native --k-induct ap_flags --k-induct ap_count fifo_formal 2 fifo.sv out-k
```

With several labels, `targets` holds the `id` and `checks` of each assertion in place of `target` and `checks`. An `UNSAT` step relies on the other assertions, so only `ALL_UNSAT` for the whole report counts. The assertion with a `SAT` step is the one to strengthen or support.

The registers and memory words that the failing assertion depends on define a state, together with those of every assumption that shares a signal with it. Inputs, reset pulses, values read outside a memory, the order of two processes and unrelated registers do not. If the longest assertion spans D+1 samples, `step_history_samples` is D. The step trace then has D+K+1 frames, starting with D frames of history, and no state may repeat in its first K+1. For `1'b1 ##N P` with a current-frame P, the step needs no history unless the assertion has a `disable iff` condition. `reset_pulses` and `unknown_reads` list the pulses, the reads outside a memory and the orders of two processes that a path needs.

| Result | Exit code | Meaning |
| --- | --- | --- |
| `BASE_FAILED` | 1 | `checks.base.frames` contains a failure from an initial state |
| `STEP_SAT` | 4 | Only the induction step found a failure. Its starting state may be unreachable |
| `ALL_UNSAT` | 0 | No query found a counterexample and all returned UNSAT. Some path satisfies the assumptions forever |
| `INCONSISTENT` | 2 | No legal path reaches sample `first_illegal`, in the base or after it. Any earlier failure is retained |
| `INCONCLUSIVE` | 4 | A query timed out or remained undecided, or `legal_paths` is undecided |

If the base and all steps are `UNSAT`, the checker looks for a path without an end, because a proof says nothing about samples that no legal path reaches. `legal_paths` holds the evidence in the same form as for [`--find-invariant`](#search-for-an-invariant-experimental). Its `formula` may rely on the assertions that read a single sample.

This experimental mode does not check certificates externally or issue the shared `report.json`.

### Search for an invariant (experimental)

`--find-invariant LABEL TOP SOURCE.sv NEW_DIR` looks for a reason why an assertion holds at every sample. It needs neither K nor supporting assertions and accepts the same assertions as `--k-induct`. Both add [registers](docs/unbounded-proofs.md#assumptions-and-assertions-that-need-a-memory) for assumptions over several samples and for assertions without an upper bound, and list them in `helpers`. For the FIFO above, `ap_flags` alone has a `SAT` step for every K up to 8. The search proves it, because `count == reference_count` holds in every state after the reset.

```bash
build/kirimasim-formal-native --find-invariant ap_flags fifo_formal fifo.sv out-inv
cat out-inv/invariant.json
```

`invariant.json` (`kirimasim-formal/invariant/1`) lists the clauses in `invariant`. Each is an OR of register bits, such as `!s[0] || !s[1]`, and may end in a relation between whole registers, as in `!past_valid || count == reference_count`. All clauses together hold in every state that the design can reach under the assumptions, and no such state lets the assertion fail. An empty list means that the assertion holds from any state. Repeat the option to find one invariant for several assertions.

The checker does not trust its own search. It reports an invariant only after the three checks of `--induct` return `UNSAT` in a new solver, with one `exclusion` for each assertion. It also writes each query to an SMT-LIB 2 file named in `formula`, so that another solver can repeat it. The answer should be `unsat`.

```bash
for query in out-inv/*.smt2; do yices-smt2 "$query"; done
```

For a single module without assumptions, [recheck the original design](docs/unbounded-proofs.md#recheck-the-original-design) to confirm both the SMT queries and the assertions and invariant with independent tools.

| Result | Exit code | Meaning |
| --- | --- | --- |
| `INVARIANT_FOUND` | 0 | The invariant passed all checks, and some path satisfies the assumptions forever |
| `FAILED` | 1 | `checks.base.frames` of a target contains a failure from an initial state, found by the bounded search |
| `INCONSISTENT` | 2 | The assumptions contradict each other. No legal path reaches sample `first_illegal` |
| `INCONCLUSIVE` | 4 | A time limit stopped the search or a check, or `legal_paths` is undecided. `reason` gives the cause |

- The search has no depth limit, so set `--total-timeout-s` for larger designs. It first guesses equalities, constant sums and differences, upper bounds and the contents of FIFOs from random legal paths. Designs that need other facts about wide registers or large memories can take very long.
- `depth` is the number of samples that the bounded search covered. It covers eight samples first. If a query there runs out of time, the samples before it count and the search goes on. A longer path to a failure is searched again up to that failure, so another assertion that fails later can still show `UNSAT`.
- If the assumptions contradict each other at some sample, no path goes on and a proof says nothing about later samples. The checker therefore looks for paths without an end and records the evidence in `legal_paths`. With `formula`, every legal sample in the invariant has a legal successor. With `frames`, the last sample of a legal path repeats sample `loop_start`. The frames contain only the signals that the assumptions depend on, because nothing else can end a path. If neither works within 256 samples, the result is `INCONCLUSIVE` even though the invariant passed. [Q30](docs/faq.md#q30-why-is-the-result-inconclusive-although-an-invariant-is-listed) gives examples.
- This mode does not write `report.json` or issue the shared verdict `PROVEN`.

### View and replay a witness

![The steps of a replay. tools/replay.py turns the evidence in report.json into a testbench and two-state waveforms and simulates the original design in kirimasim with four states. It compares the values just before each rising edge with the evidence. The exit code is 0 if they match and 1 if not.](docs/diagrams/replay.svg)

Use `--details` to include the signal table. Give the [replay tool](tools/replay.py) the report, property label and a new directory. Set `KIRIMASIM` to the path of a trusted kirimasim executable. Omit both `--source` and `--sim` to export only the testbench `stimulus.sv` and the two-state witness `witness.vcd`.

```bash
tmp=$(mktemp -d build/replay.XXXXXX)
build/kirimasim-formal-native --details shift 6 examples/shift.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_pattern "$tmp/waves" \
  --source examples/shift.sv --sim "$KIRIMASIM"
```

The tool also accepts `k-induction.json` or `invariant.json` with the assertion label. It replays only `checks.base.frames`, with any `reset_pulses`, from a `BASE_FAILED` or `FAILED` report. A `STEP_SAT` trace can start in an unreachable state, so the tool exits with code 2 before creating the output directory.

With both options the tool simulates the original self-contained design in four-state mode and compares every input and state in `replay.vcd` just before each rising edge. A concurrent cover must hit on the final sample and have no hits on the shorter prefix. For an assertion, place the label, if there is one, and `assert property` or `assert (...)` together on their own line. Replay checks the source line, instance and time in the default failure diagnostic. For a labeled concurrent assertion the tool reads the kirimasim version in `result.json`. Through 0.7.4 it expects the instance path. From 0.7.5 it expects the path followed by the label. Put any check in the action on a separate line so its failure can be distinguished. An unverified replay, including an unsupported custom diagnostic or missing immediate cover counts, exits with 1 and retains the logs. Successful export or verification exits with 0. Argument and witness format errors exit with 2.

For a register with arbitrary initial state use `--deposit q`, once per desired state. The bench sets an all-X register to the witness value before the first edge, then immediately releases it. When a parent signal represents a child register, its `signals` entry in the detailed report gives the register path in `storage`. Registers with an enumeration type work too. If a register is in a generate block without a name, such as `genblk1.q`, the tool runs the simulator with `--compat=all`, because it otherwise rejects this name.

The tool holds a [signal inside the design](docs/faq.md#hold-a-signal-inside-the-design) that `--stable` names with `force`. kirimasim 0.7.1 cannot do this for a net at a port, and the tool then says so.

If the design [calls C functions](docs/faq.md#q48-how-does-the-checker-treat-c-functions-that-a-design-calls), the tool also needs a C compiler, `cc` or the one in the variable `CC`. It compiles a file `imported.c` whose functions return the values of the witness.

An [`inout` port](docs/faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz) is driven by the testbench only while the design does not drive it. The tool refuses a witness that needs a certain value of a net on which two drivers disagree or none is on, because simulation has an X or a Z there.

If a [`$finish`](docs/faq.md#q50-how-does-the-checker-treat-finish-in-a-design) or a `$fatal` ends the simulation before it shows the witness, the report has `simulation_ends`. The tool then refuses `--sim`, but it still writes the waveform without it.

An **unpacked array as an input port** can be replayed if its elements are vectors or packed structures of `logic`. For elements of `bit` or of an enumeration type the simulator rejects the testbench, because their types differ.

The [memory example](examples/ram.sv) supplies an initial value for each of four words. The testbench exposes each word on a probe wire. An unpacked word cannot be forced individually. Instead the bench makes a single procedural assignment to each requested all-X word. This requires a design that permits a second procedural writer and excludes arrays assigned by `always_ff`.

```bash
tmp=$(mktemp -d build/ram.XXXXXX)
build/kirimasim-formal-native --details ram 5 examples/ram.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_read "$tmp/waves" \
  --source examples/ram.sv --sim "$KIRIMASIM" \
  --deposit mem
```

The name of a memory stands for all of its words. `--deposit 'mem[0]'` sets only one.

## Scope

Unsupported syntax is rejected with exit code 2 before solving. It is never ignored. The message ends with the file, line and column. This table is a summary. The [list of supported syntax](docs/supported-syntax.md) gives the conditions for each construct and shows how to rewrite what is rejected.

| Area | Accepted | Main limits |
| --- | --- | --- |
| [Types and ports](docs/supported-syntax.md#modules-and-types) | Integral types and packed arrays, structures and unions of 1–65,536 bits, `enum`, parameters, packages, [`inout` ports](docs/faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz) | One top. Clocks are inputs of it, with any name and either edge, [gated](docs/faq.md#q37-how-does-the-checker-treat-a-gated-clock) or [made by registers](docs/faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) from them, also [behind a multiplexer](docs/faq.md#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects) whose select input never changes or in a circuit that [switches without short pulses](docs/faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs), and [no relation between them is assumed](docs/faq.md#q36-how-does-the-checker-treat-several-clocks) unless [`--period`](docs/faq.md#q44-how-do-i-give-the-checker-the-periods-of-the-clocks) gives their periods. No unpacked structures |
| [Expressions](docs/supported-syntax.md#expressions) | Arithmetic, shifts, comparisons, `inside`, logical and bitwise operations, concatenation, bit and part selects with any index | Division only by constants. An X has any value. `===` with `--induct` only where no X can reach it. A `1'bz` only in [drivers of a net](docs/faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz) |
| [Combinational logic](docs/supported-syntax.md#combinational-logic) | `assign`, `always_comb`, `if`, `case`, `casez`, `for`, `foreach`, `break`, variables of a block, arrays, latches | One driver for each bit, or several on a net if all but one can be Z. No bit may depend on itself. A closed latch can have any value |
| [Clocked logic](docs/supported-syntax.md#clocked-logic) | Nonblocking assignments at `@(posedge clk)`, partial updates, [`$finish`](docs/faq.md#q50-how-does-the-checker-treat-finish-in-a-design) | Every bit needs a driver, or [`--free`](docs/reference.md#options) for the whole signal |
| [Functions and tasks](docs/supported-syntax.md#functions-and-tasks) | Outputs, assignments to signals, calls in `always_comb`, clocked processes and assertions | In `assign` and in assertions a function reads only its arguments. No recursion. A [C function](docs/faq.md#q48-how-does-the-checker-treat-c-functions-that-a-design-calls) can return any value at each call |
| [Asynchronous reset](docs/supported-syntax.md#asynchronous-reset) | One per process, from inputs and register bits, also with a multiplexer | None that needs two registers at once |
| [Memories](docs/supported-syntax.md#memories) | Any number of dimensions and words, initial values, assignments to rows and to the whole array | Above 16,384 words only reads and writes of single words, and no proofs |
| [Hierarchy](docs/supported-syntax.md#hierarchy) | Child instances and arrays of them with any connection, open outputs, `generate`, `bind`, reading `u.q`, interfaces with modports, also as ports of the top | No assignments to signals of another module, no interface without a modport as a port of the top |
| [Assertions](docs/supported-syntax.md#assertions) | `\|->`, `\|=>`, `##N`, `##[1:$]`, `[*M]`, `[->2]`, `throughout` and similar, `not`, `if`, `until` and similar, `$past` and similar, named sequences and properties, `disable iff`, actions that print, immediate assertions, also in `always_comb` and without any clock | No `s_eventually` and no consequent that can wait forever |

Keep these points in mind when you read a verdict.

- All values are two-valued, including `logic`. A register without an initial value starts with any value.
- Assumptions are checked first at each sample. If the legal paths end partway, `first_illegal` and any counterexample found before it are kept.
- A next-cycle implication that only starts at the last sample is unfinished. Check it with a greater depth.
- A bounded verdict holds only up to the given depth. Only the experimental induction and invariant modes give results without a bound.
- Check important input combinations with explicit `cover`s. `--antecedents` shows whether an antecedent can hold, but general automatic vacuity checks are not implemented.
- Inputs must be trusted local files.

## Documents

[Open-source tools and approved uses](docs/OPEN_SOURCE_TOOLS.md)

Every document of this repository is in English and Japanese. The shared specification is in Japanese.

| Purpose | Document | Contents |
| --- | --- | --- |
| Learn | [Introduction to formal verification](docs/getting-started.md) | Reading a counterexample on a one-bit circuit whose output should toggle but does not. The tables can be followed before building |
| Learn | [Choosing a check, and proofs without a depth limit](docs/unbounded-proofs.md) | When to use each of the four checks, with worked examples of invariants and k-induction |
| Look up | [Supported syntax](docs/supported-syntax.md) | Conditions for each construct, and how to rewrite what is rejected |
| Look up | [Reference](docs/reference.md) | Arguments, options, exit codes, every JSON entry, use in CI |
| Look up | [Glossary](docs/glossary.md) | SVA symbols, BMC, Z3's answers, the fields of the reports |
| Solve problems | [FAQ](docs/faq.md) | Choosing the depth, narrowing down a cover that was not reached, exit codes and errors |
| Develop | [Architecture](docs/architecture.md) | The role of each source file and how the verdicts are checked |
| Develop | [Development handoff](HANDOFF.md) | Starting point, the next work, what to reproduce before a change, the reading order of the implementation |
| Develop | [Development plan](docs/development-plan.md) | The coming stages, their completion criteria, decisions to make first |
| Records | [Performance record, 2026-12-24](docs/notes/performance-2026-12-24.md) | Solvers for groups of related goals and proofs over parts of the design, before and after |
| Records | [Performance record, 2026-12-23](docs/notes/performance-2026-12-23.md) | Benchmark circuits, time and memory, what limits the speed |
| Records | [Validation, 2026-12-17](docs/notes/validation-2026-12-17.md) | Shared pins, witness replay, exhaustive transition tables, build timings and reproduction |
| Records | [Review record, 2026-12-13](docs/notes/review-2026-12-13.md) | The environments checked, the problems found, what is not confirmed yet |
| Contract | [Shared specification 0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md) | The input and result contract common to both checkers, exit codes, the development order by stage |
| Examples | [Toggle](examples/toggle.sv), [shift register](examples/shift.sv), [memory](examples/ram.sv) | The designs used in [Running](#running) |
| Examples | [Smoke test](tests/smoke.py) | Verdicts, counterexample samples, inputs that must stop and unsupported inputs |
| Examples | [Random differential test](tests/random_diff.py) | Compares the verdicts and counterexamples of random designs with an exhaustive enumeration written from the specification |

## The kirimasim series

This repository is developed as part of the kirimasim series. [kirima-meta](https://github.com/kurochan001/kirima-meta) manages both checkers and the shared tests.

![kirimasim-formal-tests runs both checkers on the same design and depth, compares the results with independent expectations, and on request replays counterexamples in kirimasim. kirimasim-unr asks both checkers for witnesses. kirimasim-formal uses svlang and CaDiCaL; this repository uses slang and Z3. slang is the kurochan001 fork pinned at 1340a98f; kirimasim pins another version of the same fork.](docs/diagrams/related-repositories.svg)

| Repository | Relation to this checker |
| --- | --- |
| [kirimasim](https://github.com/kurochan001/kirimasim) | The SystemVerilog simulator. It uses the same slang fork. A build of [2772e55f](https://github.com/kurochan001/kirimasim/tree/2772e55f59805d366c3e7621301860683f3605ea) can supply slang. `main` on December 24, 2026 pins another version (`56f69139`), and configuration rejects such a build. Counterexamples can be replayed in kirimasim's four-state simulation |
| [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal) | A fork of InFormal. Its added CLI runs bounded checks with the same arguments and result format, and writes counterexamples as VCD |
| [kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) | The shared specification and tests for the two checkers. It gives both checkers the same inputs and compares the results with independent expectations |
| [kirimasim-unr](https://github.com/kurochan001/kirimasim-unr) | A tool that sorts the coverage points a simulation missed. It uses this checker to search for witnesses and compares it with kirimasim-formal. P1.3 and P4a answer its requests N1 and N2 |
| [slang](https://github.com/kurochan001/slang) | The kurochan001 fork of slang. Designs are parsed at the pinned commit `1340a98f` |

## License

New code is licensed under the Apache License 2.0 with LLVM Exceptions (`Apache-2.0 WITH LLVM-exception`), the same license as kirimasim. See the [full license text](LICENSE).

The dependencies are referenced at slang [1340a98f, MIT](https://github.com/kurochan001/slang/blob/1340a98f4ff8bf99fbde96724772d7c2caace103/LICENSE) and Z3 [430d19e6, MIT](https://github.com/Z3Prover/z3/blob/430d19e697e2ec9bad79ff210d41b4a7a5fcfa3e/LICENSE.txt). No third-party binaries are included. Before redistributing, check the transitive dependencies included in the build and their notice requirements.
