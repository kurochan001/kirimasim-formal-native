# kirimasim-formal-native

[日本語](README.ja.md)

[Development status](#development-status) · [How it works](#how-it-works) · [Building](#building) · [Running](#running) · [Scope](#scope) · [Documents](#documents) · [The kirimasim series](#the-kirimasim-series) · [Introduction to formal verification](docs/getting-started.md) · [Glossary](docs/glossary.md) · [FAQ](docs/faq.md) · [Development plan](docs/development-plan.md) · [Shared specification (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

[![Shared specification: 0.2](https://img.shields.io/badge/spec-0.2-875400)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)
[![P1.1: done](https://img.shields.io/badge/P1.1-done-40556B)](#development-status)
[![C++23](https://img.shields.io/badge/C%2B%2B-23-00599C?logo=cplusplus&logoColor=white)](#building)
[![Linux](https://img.shields.io/badge/OS-Linux-FCC624?logo=linux&logoColor=black)](#building)
[![macOS](https://img.shields.io/badge/OS-macOS-000000?logo=apple&logoColor=white)](#macos)
[![License: Apache-2.0 WITH LLVM-exception](https://img.shields.io/badge/license-Apache--2.0%20WITH%20LLVM--exception-blue)](LICENSE)

kirimasim-formal-native is an independently implemented checker that examines synchronous SystemVerilog circuits by bounded model checking (BMC). It elaborates the design with the same pinned slang as kirimasim, builds the transition and the checked conditions of each sample from the fully typed AST, and decides them in order with Z3. When an assert can be violated or a cover reached within the given depth, it writes the sequence of input and register values as a counterexample.

It shares neither its SV translation nor its solver with [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal), the fork of InFormal. [kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) checks the results of both checkers with the same inputs and independent expectations. [kirimasim simulator](https://github.com/kurochan001/kirimasim) · [Shared specification (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md)

If formal verification is new to you, start with the [introduction to formal verification](docs/getting-started.md). It uses a one-bit circuit to read a counterexample in which an output that should toggle stays the same, and its tables can be followed before anything is built. The [glossary](docs/glossary.md) explains SVA symbols, BMC, Z3's answers and the fields of `report.json`. The [FAQ](docs/faq.md) covers choosing a depth, narrowing down a cover that was not reached, and handling exit codes and errors.

## Development status

Bounded checking supports single-clock circuits with scalar and one-dimensional packed signals. On 2026-12-17, the original 317 shared reports matched the pre-split output byte for byte. The 100 shared vector cases also matched their reference verdicts and witness checks.

| Stage | Scope | Status |
| --- | --- | --- |
| P1 | One-bit BMC, two designs, integration with the shared regression runner | Done. The 42 runs, 26 witnesses and 6 replay pairs of the shared tests match the expectations |
| P1.1 | Closing gaps in input checking, random differential testing | Done ([PR #1](https://github.com/kurochan001/kirimasim-formal-native/pull/1)) |
| P1.2 | CI, build checks, version output, registration in the series | Both [CI jobs](HANDOFF.md#ci-on-main) passed on main and on a PR. Series registration remains open |
| P1.3 | Time budgets, reasons and signal types (kirimasim-unr N1) | Opt-in implementation of the shared 0.3 proposal. Existing calls retain 0.2 output |
| P4a | Inductive checks within the one-bit scope (kirimasim-unr request N2) | `--induct` writes the candidate and three results to `induction.json`. Experimental interface |
| P2 | Multi-bit values, combinational logic, constants, partial updates, hierarchical labels | M0–M7 examples tested. See scope for port and expression restrictions |
| P3 | Arrays, reset, SVA and witness replay | Small memories, waveform export, replay checks, immediate assertions, fixed delays, consecutive repetition, sampled values, `disable iff`, asynchronous reset and `for` loops implemented. 36 of the 38 handbook exercises run as bounded checks. More language support planned |
| P4–P7 | k-induction, IC3/PDR, performance and distribution, comparison with external tools | Experimental k-induction over several assertions and automatic search for invariants, both also with `disable iff` and asynchronous reset, and the P6 search optimization, memory limit and reports after a signal implemented. The eight proof exercises of the handbook pass. Other work planned |

The work and completion criteria of each stage are in the [development plan](docs/development-plan.md), and the reasons behind them in the [review record of 2026-12-13](docs/notes/review-2026-12-13.md). The steps for the next work are in the [development handoff](HANDOFF.md).

## How it works

The checker reads the SV file with slang, checks the supported scope, and then asks Z3 sample by sample. Input outside the scope stops with exit code 2 before the output directory is created. Within the scope, it first checks that a path satisfying the assumptions remains, then searches each goal for a violation or a hit.

![The six steps of a check. A stop while checking the arguments, reading with slang or checking the supported scope gives exit code 2 with neither a report nor an output directory. After the output directory is created, samples 0 to DEPTH − 1 are checked in turn: add the transition and the assumptions, ask Z3 whether a legal path remains (if not, INCONSISTENT), then ask each goal for an assert violation or a cover hit. Finally report.json is written and the exit code is 0, 1 or 4.](docs/diagrams/how-it-works.svg)

## Building

You need Linux or macOS, CMake 3.28 or later, a C++23 compiler, Ninja, Python 3.10 or later and Git. Tested with GCC 14.2, CMake 3.31.10 and Python 3.12 on Linux, and with Apple clang 21, CMake 4.4.4 and Python 3.14 on macOS (arm64). The Linux build with slang from source and Z3 from a wheel also passed with GCC 13.3 and CMake 3.28.3. Choose one of the routes below.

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

[CI](.github/workflows/native.yml) tests the newly built executable against the [pinned shared reference models](https://github.com/kurochan001/kirimasim-formal-tests/tree/43058a893e97ad23bddac986e47a3037a64a9bc1). With a trusted checkout next to this repository, run the following in an existing build. Substitute `build-macos` for `build` on macOS.

```bash
cmake -S . -B build -DKF_SHARED_TESTS="$PWD/../kirimasim-formal-tests" -DKF_WARNINGS_AS_ERRORS=ON
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
```

`native-shared` checks 317 one-bit bounded runs, 100 multi-bit runs and 12 hierarchical runs. A fresh build without `KF_SHARED_TESTS` runs 34 local tests covering smoke cases, differential testing, CLI behavior, budgets, the memory limit and signals, induction, k-induction with one or several assertions and with resets, the search for invariants and for relations between registers, vectors, variable bit indices, combinational logic, constants, branching, hierarchy, long bounds, memories, loops, immediate assertions, temporal assumptions, fixed sequences, `disable iff`, asynchronous reset, both of them on registers, sampled values, antecedents, witness export, small benchmark circuits and build configuration. Use `-DKF_SANITIZERS=ON` in a separate build to instrument the checker with ASan and UBSan. See the [handoff](HANDOFF.md#using-the-shared-tests) for individual suites.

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
- `budget` gives effective limits (`null` for unlimited, `memory_limit_mb` only if set), `versions` gives the checker and dependency versions, and `signals` lists the kind, width, signedness and indices of each input and state except the clock.
- `properties[].checked_samples` counts the completed prefix. Sample zero counts for next-cycle implications even though no obligation can end there. A witness gives `sample + 1`.
- `reason` is `witness`, `bound_exhausted`, `query_timeout`, `total_timeout`, `memory_limit`, `interrupted` (by a signal), `unknown` or `inconsistent`. A goal query that times out leaves other goals eligible for checking. If a path query is undecided, or if the total time, the memory limit or a signal ends the run, `stop_reason` records why the search stopped. After a signal it is also in the short report without `--details`. Earlier witnesses remain valid. A witness that was still being simplified can list a reset pulse or an unknown read that it does not need.

At depths of 32 or more, after eight samples the checker tries to discharge the remaining bound at once. It checks that every legal frame can be extended by repeating its inputs and that no outstanding goal can first occur later. If either check is inconclusive or fails, ordinary search continues. `checked_samples` includes samples discharged together. All verdicts remain bounded by the requested depth.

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

In `k-induction.json`, `checks.base` checks K observations from the initialized design starting at `first_sample` (0 or 1). The independent `checks.step` starts in an arbitrary state and looks for K successful observations followed by a failure. No state may repeat on this path up to the first frame that the failing check reads.

An assertion is often true but not inductive by itself. Add the assertions that support it, as for the handbook's FIFO here. The base then checks all of them. The step assumes all of them at the K successful observations and looks for a failure of each one in turn.

```bash
build/kirimasim-formal-native --k-induct ap_flags --k-induct ap_count fifo_formal 2 fifo.sv out-k
```

With several labels, `targets` holds the `id` and `checks` of each assertion in place of `target` and `checks`. An `UNSAT` step relies on the other assertions, so only `ALL_UNSAT` for the whole report counts. The assertion with a `SAT` step is the one to strengthen or support.

Registers and memory words define a state. Inputs, reset pulses and values read outside a memory do not. For a check that uses history, `step_history_samples` is 1. The step trace then has K+2 frames, starting with one frame of history, and only its last frame may repeat a state. For `1'b1 |=> P` with a current-frame P, the step needs no history unless the assertion has a `disable iff` condition. `reset_pulses` and `unknown_reads` list the pulses and the reads outside a memory that a path needs.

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

`--find-invariant LABEL TOP SOURCE.sv NEW_DIR` looks for a reason why an assertion holds at every sample. It needs neither K nor supporting assertions and accepts the same assertions as `--k-induct`. For the FIFO above, `ap_flags` alone has a `SAT` step for every K up to 8. The search proves it, because `count == reference_count` holds in every state after the reset.

```bash
build/kirimasim-formal-native --find-invariant ap_flags fifo_formal fifo.sv out-inv
cat out-inv/invariant.json
```

`invariant.json` (`kirimasim-formal/invariant/1`) lists the clauses in `invariant`. Each is an OR of register bits, such as `!s[0] || !s[1]`, and may end in a relation between whole registers, as in `!past_valid || count == reference_count`. All clauses together hold in every state that the design can reach under the assumptions, and no such state lets the assertion fail. An empty list means that the assertion holds from any state. Repeat the option to find one invariant for several assertions.

The checker does not trust its own search. It reports an invariant only after the three checks of `--induct` return `UNSAT` in a new solver, with one `exclusion` for each assertion. It also writes each query to an SMT-LIB 2 file named in `formula`, so that another solver can repeat it. The answer should be `unsat`.

```bash
for query in out-inv/*.smt2; do yices-smt2 "$query"; done
```

| Result | Exit code | Meaning |
| --- | --- | --- |
| `INVARIANT_FOUND` | 0 | The invariant passed all checks, and some path satisfies the assumptions forever |
| `FAILED` | 1 | `checks.base.frames` of a target contains a failure from an initial state, found by the bounded search |
| `INCONSISTENT` | 2 | The assumptions contradict each other. No legal path reaches sample `first_illegal` |
| `INCONCLUSIVE` | 4 | A time limit stopped the search or a check, or `legal_paths` is undecided. `reason` gives the cause |

- The search has no depth limit, so set `--total-timeout-s` for larger designs. It first guesses equalities, constant sums and differences, upper bounds and the contents of FIFOs from random legal paths. Designs that need other facts about wide registers or large memories can take very long.
- `depth` is the number of samples that the bounded search covered. It covers eight samples first. If a query there runs out of time, the samples before it count and the search goes on. A longer path to a failure is searched again up to that failure, so another assertion that fails later can still show `UNSAT`.
- If the assumptions contradict each other at some sample, no path goes on and a proof says nothing about later samples. The checker therefore looks for paths without an end and records the evidence in `legal_paths`. With `formula`, every legal sample in the invariant has a legal successor. With `frames`, the last sample of a legal path repeats sample `loop_start`. If neither works within 256 samples, the result is `INCONCLUSIVE` even though the invariant passed. [Q30](docs/faq.md#q30-why-is-the-result-inconclusive-although-an-invariant-is-listed) gives examples.
- This mode does not write `report.json` or issue the shared verdict `PROVEN`.

### View and replay a witness

Use `--details` to include the signal table. Give the [replay tool](tools/replay.py) the report, property label and a new directory. Set `KIRIMASIM` to the path of a trusted kirimasim executable. Omit both `--source` and `--sim` to export only the testbench `stimulus.sv` and the two-state witness `witness.vcd`.

```bash
tmp=$(mktemp -d build/replay.XXXXXX)
build/kirimasim-formal-native --details shift 6 examples/shift.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_pattern "$tmp/waves" \
  --source examples/shift.sv --sim "$KIRIMASIM"
```

The tool also accepts `k-induction.json` or `invariant.json` with the assertion label. It replays only `checks.base.frames`, with any `reset_pulses`, from a `BASE_FAILED` or `FAILED` report. A `STEP_SAT` trace can start in an unreachable state, so the tool exits with code 2 before creating the output directory.

With both options the tool simulates the original self-contained design in four-state mode and compares every input and state in `replay.vcd` just before each rising edge. A concurrent cover must hit on the final sample and have no hits on the shorter prefix. For an assertion, place the label and `assert property` or `assert (...)` together on their own line. Replay checks the source line, instance and time in the default failure diagnostic. An unverified replay, including an unsupported custom diagnostic or missing immediate cover counts, exits with 1 and retains the logs. Successful export or verification exits with 0. Argument and witness format errors exit with 2.

For a register with arbitrary initial state use `--deposit q`, once per desired state. The bench sets an all-X register to the witness value before the first edge, then immediately releases it. When a parent signal represents a child register, its `signals` entry in the detailed report gives the register path in `storage`.

The [memory example](examples/ram.sv) supplies an initial value for each of four words. The testbench exposes each word on a probe wire. An unpacked word cannot be forced individually. Instead the bench makes a single procedural assignment to each requested all-X word. This requires a design that permits a second procedural writer and excludes arrays assigned by `always_ff`.

```bash
tmp=$(mktemp -d build/ram.XXXXXX)
build/kirimasim-formal-native --details ram 5 examples/ram.sv "$tmp/run"
python3 -B tools/replay.py "$tmp/run/report.json" cp_read "$tmp/waves" \
  --source examples/ram.sv --sim "$KIRIMASIM" \
  --deposit 'mem[0]' --deposit 'mem[1]' --deposit 'mem[2]' --deposit 'mem[3]'
```

## Scope

- One top, ANSI ports and `@(posedge clk)`. Inputs and registers are integral scalars or one-dimensional packed vectors of 1–4096 bits. Values are two-valued, including `logic`. Uninitialized state is free. Declaration initializers must be constant expressions.
- Addition, subtraction, signed and unsigned comparisons, logical, bitwise and reduction operations, concatenation, replication, the conditional operator, integral casts, `$signed`, `$unsigned` and integral `localparam` constants. Any operator, such as multiplication or a shift, may appear between constants. Widths and signs follow the types and conversions from slang.
- Reads and writes of bits and fixed ranges, including `+:` and `-:` with a constant base, support ascending, descending and nonzero bounds. A variable bit index must fit the declared range for every value of its type. Every bit needs a driver. Separate processes must drive disjoint bits.
- Combinational logic supports `assign`, initialized `wire` declarations, `always_comb` and `always @*`. Assign whole signals and use blocking assignments in procedural logic. Cycles and incomplete assignments are rejected.
- `for` loops in clocked and combinational processes are unrolled if the start, condition and step are constant. The variable may be declared in the loop or in the module. It cannot be read outside its loops and does not appear in `trace`.
- Integral parameters support defaults and child instance overrides. `$clog2` requires a constant argument. Enumerations and ordinary `case` statements are supported. The first matching item wins. An assertion may have `else $error("message");` with one string literal. This action is never executed.
- always_ff and always, if/else, sequential blocks and nonblocking assignments. Within one process the last enabled assignment wins, and right-hand sides read the state before the update. Multiple drivers are rejected. The checker treats `unique if` and `priority if` as ordinary `if` statements and does not check violations of those qualifiers.
- One asynchronous reset per clocked process, as in `always_ff @(posedge clk or negedge rst_n)`. The body must be a single `if` whose first branch tests the active level and assigns constants. The reset may come from scalar inputs and register bits, possibly through ports and continuous assignments. Any one of them must be enough to make it active, as in `rst_n && !clear` for an active-low reset. A register that drives a reset may have a reset of its own, but not one that depends on itself. The search includes reset pulses between clock edges. A witness that needs one lists it in `reset_pulses` next to `trace`. `--k-induct` and `--find-invariant` accept such models and `--induct` rejects them. [Q28](docs/faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset) gives the timing.
- Named concurrent assert, assume and cover. Both `assert` and `assume` support same-cycle and next-cycle implications. Covers use sequences without implications.
- Fixed delays `##N` (N ≥ 0) and consecutive repetition `[*M]` of a single expression (M ≥ 1). Each side may contain up to 256 terms after expansion. The entire property spans at most 256 samples. Each condition in an `assert` or `assume` is checked as it comes due. A `cover` requires a complete match. Variable lengths are unsupported.
- Positions with a guaranteed previous sample accept one-argument `$past`, `$rose`, `$fell`, `$stable` and `$changed` without nesting. An immediate check may use them under a guard such as `if (past_valid)` if initial values make the guard false at sample 0. Rising and falling edges refer to the least significant bit. Stability and change compare the full expression. Search proceeds sample by sample for multi-sample assumptions or goals spanning three or more samples. `--induct` requires same-sample assumptions and simple targets.
- `disable iff` and `default disable iff` in named concurrent properties. The condition may read inputs and registers. If it is true at any point from just after the edge at the first sample of an attempt through just after the edge at its last, that attempt neither fails nor covers. An explicit condition replaces the default, and immediate assertions ignore it. An `assume` must fit in one sample. For properties spanning several samples, the condition must be an OR of terms that each read one input or one register, without `always_comb` logic, and the register must take its new value in one assignment. `--antecedents` counts only triggers whose attempt is not canceled. `--k-induct` and `--find-invariant` accept models that use it and `--induct` rejects them. [Q27](docs/faq.md#q27-when-does-disable-iff-cancel-a-check) explains the timing.
- Named immediate `assert`, `assume` and `cover` in `always` and `always_ff` at `@(posedge clk)`. Only statements selected by `if` and `case` are evaluated, using values before nonblocking updates. IDs include enclosing named blocks. Deferred checks and pass actions are rejected.
- Assumptions are checked first at each sample. If the legal paths end partway, first_illegal and any counterexample found before it are kept. A next-cycle implication that only starts at the last sample is unfinished; check it with a greater depth.
- Instance and generate scopes give properties paths relative to the top, such as `left.ap_sample` or `lane[1].unit.u.copy`. Connect child `clk` ports directly to the top clock. Connect each output to a whole signal matching width, sign and range. Register outputs appear once under their parent names. Open ports, `inout`, instance arrays and hierarchical references in expressions are unsupported.
- Internal, one-dimensional, fixed-size unpacked memories of at most 256 words. Each word starts with an independent arbitrary value. Reads and clocked writes accept constant indices and address expressions of any width. An address outside the range writes nothing and reads an unknown value. A witness that needs such a value lists it in `unknown_reads`. [Q24](docs/faq.md#q24-what-does-an-address-outside-a-memory-read) gives details. Right-hand sides see the old contents. Each word appears in `trace` under a name such as `mem[0]`.
- References to package or $unit signals, array ports, whole-array assignments, multiplication and division of signals, part-selects with a variable base, explicit X/Z except in an operand of `&&` or `||` that a constant left operand makes irrelevant, asynchronous resets that need several signals at once, multiple clocks and general SVA are outside the initial version. Only the experimental induction and invariant modes give results without a bound. Check important input combinations with explicit covers. General automatic vacuity checks are not implemented.
- The default Z3 time limit is 3 seconds per query. Inputs must be trusted local files.

## Documents

Every document of this repository is in English and Japanese. The shared specification is in Japanese.

| Document | Contents |
| --- | --- |
| [Introduction to formal verification](docs/getting-started.md) | Reading a counterexample on a one-bit circuit whose output should toggle but does not. The tables can be followed before building |
| [Glossary](docs/glossary.md) | SVA symbols, BMC, Z3's answers, the fields of `report.json` |
| [FAQ](docs/faq.md) | Choosing the depth, narrowing down a cover that was not reached, exit codes and errors |
| [Development plan](docs/development-plan.md) | The coming stages, their completion criteria, decisions to make first |
| [Performance record, 2026-12-23](docs/notes/performance-2026-12-23.md) | Benchmark circuits, time and memory, what limits the speed |
| [Validation, 2026-12-17](docs/notes/validation-2026-12-17.md) | Shared pins, witness replay, exhaustive transition tables, build timings and reproduction |
| [Review record, 2026-12-13](docs/notes/review-2026-12-13.md) | The environments checked, the problems found, what is not confirmed yet |
| [Development handoff](HANDOFF.md) | Starting point for Claude Code, the next work, what to reproduce before a change, the reading order of the implementation |
| [Shared specification 0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md) | The input and result contract common to both checkers, exit codes, the development order by stage |
| [CLI](src/main.cpp), [frontend](src/frontend.cpp), [model](src/model.hpp), [Z3 encoding](src/encoding.cpp), [search](src/search.cpp), [report](src/report.cpp) | Implementation from parsing the input to writing `report.json` |
| [Smoke test](tests/smoke.py) | Examples of verdicts, counterexample samples, inputs that must stop and unsupported inputs |
| [Random differential test](tests/random_diff.py) | Compares the verdicts and counterexamples of random designs with an exhaustive enumeration written from the specification |
| [Example](examples/toggle.sv) | The toggle circuit used in [Running](#running), with two asserts and one cover |

## The kirimasim series

This repository is developed as part of the kirimasim series. The checkers are not managed by kirima-meta.

![kirimasim-formal-tests runs both checkers on the same design and depth, compares the results with independent expectations, and on request replays counterexamples in kirimasim. kirimasim-unr plans to ask both checkers for witnesses in U1. kirimasim-formal uses svlang and CaDiCaL; this repository uses slang and Z3. slang is the kurochan001 fork pinned at 1340a98f, the same version kirimasim uses.](docs/diagrams/related-repositories.svg)

| Repository | Relation to this checker |
| --- | --- |
| [kirimasim](https://github.com/kurochan001/kirimasim) | The SystemVerilog simulator. It uses the same pinned slang, and an existing kirimasim build can supply slang. Counterexamples can be replayed in kirimasim's four-state simulation |
| [kirimasim-formal](https://github.com/kurochan001/kirimasim-formal) | A fork of InFormal. Its added CLI runs bounded checks with the same arguments and result format, and writes counterexamples as VCD |
| [kirimasim-formal-tests](https://github.com/kurochan001/kirimasim-formal-tests) | The shared specification and tests for the two checkers. It gives both checkers the same inputs and compares the results with independent expectations |
| [kirimasim-unr](https://github.com/kurochan001/kirimasim-unr) | A tool that sorts the coverage points a simulation missed. It uses this checker to search for witnesses in U1, and compares it with kirimasim-formal in U1b. P1.3 and P4a answer its requests N1 and N2 |
| [slang](https://github.com/kurochan001/slang) | The kurochan001 fork of slang. Designs are parsed at the pinned commit `1340a98f` |

## License

New code is licensed under the Apache License 2.0 with LLVM Exceptions (`Apache-2.0 WITH LLVM-exception`), the same license as kirimasim. See the [full license text](LICENSE).

The dependencies are referenced at slang [1340a98f, MIT](https://github.com/kurochan001/slang/blob/1340a98f4ff8bf99fbde96724772d7c2caace103/LICENSE) and Z3 [430d19e6, MIT](https://github.com/Z3Prover/z3/blob/430d19e697e2ec9bad79ff210d41b4a7a5fcfa3e/LICENSE.txt). No third-party binaries are included. Before redistributing, check the transitive dependencies included in the build and their notice requirements.
