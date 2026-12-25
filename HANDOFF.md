# kirimasim-formal-native development handoff

[日本語](HANDOFF.ja.md) · [README](README.md) · [Development plan](docs/development-plan.md)

## Resume here, 2026-12-23

**Start at the latest `main`.** Update the documents in both languages when the syntax or the output changes. The [validation record](docs/notes/validation-2026-12-17.md) lists results by revision and reproduction steps for the version before these pull requests. There the last checker change was `28f3524`, and the last replay and test changes were `83e1af6`.

| Pull request | What it added or changed |
|---|---|
| [#2](https://github.com/kurochan001/kirimasim-formal-native/pull/2) | `disable iff` |
| [#3](https://github.com/kurochan001/kirimasim-formal-native/pull/3) | Asynchronous reset |
| [#4](https://github.com/kurochan001/kirimasim-formal-native/pull/4) | Loops, addresses outside a memory, the handbook comparison |
| [#5](https://github.com/kurochan001/kirimasim-formal-native/pull/5) | Joint k-induction |
| [#6](https://github.com/kurochan001/kirimasim-formal-native/pull/6) | `disable iff` and asynchronous reset in k-induction |
| [#7](https://github.com/kurochan001/kirimasim-formal-native/pull/7) | Comparison of methods for P5, no change to the checker |
| [#8](https://github.com/kurochan001/kirimasim-formal-native/pull/8) | `--find-invariant` |
| [#9](https://github.com/kurochan001/kirimasim-formal-native/pull/9) | `--find-invariant` reports assumptions that contradict each other later |
| [#10](https://github.com/kurochan001/kirimasim-formal-native/pull/10) | The same check in `--k-induct` |
| [#11](https://github.com/kurochan001/kirimasim-formal-native/pull/11) | The same check in `--induct` |
| [#12](https://github.com/kurochan001/kirimasim-formal-native/pull/12) | Relations between whole registers in the search for invariants |
| [#13](https://github.com/kurochan001/kirimasim-formal-native/pull/13) | Resets and `disable iff` conditions on registers. Corrects [a wrong reset value](docs/development-plan.md#p3-arrays-reset-sva-counterexample-replay) in every version since #3 |
| [#15](https://github.com/kurochan001/kirimasim-formal-native/pull/15) | Memory limit and reports after a signal |
| [#20](https://github.com/kurochan001/kirimasim-formal-native/pull/20) | Benchmarks, the [list of supported syntax](docs/supported-syntax.md), the [reference](docs/reference.md), the [guide to proofs](docs/unbounded-proofs.md) and the [architecture page](docs/architecture.md) |
| [#21](https://github.com/kurochan001/kirimasim-formal-native/pull/21) | `--deposit` for registers with an enumeration type ([issue #19](https://github.com/kurochan001/kirimasim-formal-native/issues/19)), a limit on work instead of time for the optional checks |
| [#22](https://github.com/kurochan001/kirimasim-formal-native/pull/22) | Assignments to parts of a vector in combinational logic ([issue #14](https://github.com/kurochan001/kirimasim-formal-native/issues/14)) |
| [#23](https://github.com/kurochan001/kirimasim-formal-native/pull/23) | The place in the source at the end of a rejection |
| [#24](https://github.com/kurochan001/kirimasim-formal-native/pull/24) | A solver for each [group of related goals](docs/architecture.md#groups-of-goals) in the bounded search |
| [#25](https://github.com/kurochan001/kirimasim-formal-native/pull/25) | Proofs that use only a part of the design |
| [#26](https://github.com/kurochan001/kirimasim-formal-native/pull/26) | Outputs of children that connect to anything or stay open, assignments to concatenations, packages in every place |
| [#28](https://github.com/kurochan001/kirimasim-formal-native/pull/28) | Shifts, products, quotients by a constant, `inside`, wildcards, `$countones`, `casez`, `y += a` |
| [#29](https://github.com/kurochan001/kirimasim-formal-native/pull/29) | Variables of blocks, functions, `break`, `continue` and `return`, a `case` that covers every value without a `default` |
| [#30](https://github.com/kurochan001/kirimasim-formal-native/pull/30) | Named sequences and properties, default clocks, `$past(x, n)`, first values from `initial` |
| [#31](https://github.com/kurochan001/kirimasim-formal-native/pull/31) | Sequences that match in several ways, such as `##[1:3]`, `[*1:3]`, `or` and `throughout` |
| [#32](https://github.com/kurochan001/kirimasim-formal-native/pull/32) | Bit and part selects with any index, also outside the declared range |
| [#33](https://github.com/kurochan001/kirimasim-formal-native/pull/33) | Packed structures, unions and arrays with several dimensions |
| [#34](https://github.com/kurochan001/kirimasim-formal-native/pull/34) | Unpacked arrays as a whole, in combinational logic, at ports and in functions, `foreach`, `repeat` |
| [#35](https://github.com/kurochan001/kirimasim-formal-native/pull/35) | Corrects an error in every version since #30, which could check a condition such as `y == $past(w, 3)` at [the wrong sample](docs/development-plan.md#p3-arrays-reset-sva-counterexample-replay) |
| [#36](https://github.com/kurochan001/kirimasim-formal-native/pull/36) | `bind`, arrays of instances, reading signals of other modules, such as `u.q` |
| [#37](https://github.com/kurochan001/kirimasim-formal-native/pull/37) | Operators on properties, such as `not`, `if`, `implies` and `nexttime`, `first_match`, `[*0:3]` |
| [#38](https://github.com/kurochan001/kirimasim-formal-native/pull/38) | Sequences without an upper bound, such as `##[1:$]`, `[*0:$]` and `[->2]`, and `until`, in bounded checks. Corrects the replay of a cover that several attempts hit at once |
| [#39](https://github.com/kurochan001/kirimasim-formal-native/pull/39) | Interfaces, also with modports and in arrays, any name for the clock port of a child |
| [#40](https://github.com/kurochan001/kirimasim-formal-native/pull/40) | Tasks and `void` functions, functions that read signals where simulation evaluates them again |
| [#41](https://github.com/kurochan001/kirimasim-formal-native/pull/41) | Assertions over several samples in `--k-induct` and `--find-invariant` |
| [#42](https://github.com/kurochan001/kirimasim-formal-native/pull/42) | Assumptions over several samples and assertions without an upper bound in both of them. `disable iff` on assumptions over several samples in all modes |
| [#43](https://github.com/kurochan001/kirimasim-formal-native/pull/43) | Memories with several dimensions |
| [#44](https://github.com/kurochan001/kirimasim-formal-native/pull/44) | Any name for the clock of the top, designs on its falling edge |
| [#45](https://github.com/kurochan001/kirimasim-formal-native/pull/45) | Forms of older and of large designs, such as event lists, arrays as inputs of the top and files with several modules. Corrects an error in every version so far: an `always @*` block that [nothing starts at time 0](docs/development-plan.md#p3-arrays-reset-sva-counterexample-replay) was read like `always_comb` |
| [#46](https://github.com/kurochan001/kirimasim-formal-native/pull/46) | Memories with up to 16,384 words. Witnesses no longer need a search over the whole design, which could turn a hit into `INCONCLUSIVE` |
| [#47](https://github.com/kurochan001/kirimasim-formal-native/pull/47) | The bounded search follows the writes and reads of a memory instead of its words, so goals about large memories are decided |
| [#48](https://github.com/kurochan001/kirimasim-formal-native/pull/48) | X literals in the design, which can have any value |
| [#49](https://github.com/kurochan001/kirimasim-formal-native/pull/49) | [Several clocks](docs/faq.md#q36-how-does-the-checker-treat-several-clocks) without any relation between them |
| [#50](https://github.com/kurochan001/kirimasim-formal-native/pull/50) | [Gated clocks](docs/faq.md#q37-how-does-the-checker-treat-a-gated-clock), also from cells, and the latches that they need |
| [#51](https://github.com/kurochan001/kirimasim-formal-native/pull/51) | Clocks that are one bit of a vector, a structure or an array. Corrects an error in every version since #49: a clock with [two drivers](docs/development-plan.md#p3-arrays-reset-sva-counterexample-replay) was read as if it had only one |
| [#52](https://github.com/kurochan001/kirimasim-formal-native/pull/52) | [Both edges](docs/faq.md#q38-how-does-the-checker-treat-a-design-that-uses-both-edges-of-one-clock) of one clock |
| [#53](https://github.com/kurochan001/kirimasim-formal-native/pull/53) | Parameters and values of enumerations [with X or Z](docs/faq.md#q35-what-does-the-checker-do-with-1bx), also as named patterns for `casez` |
| [#54](https://github.com/kurochan001/kirimasim-formal-native/pull/54) | [Asynchronous resets](docs/faq.md#q28-how-does-the-checker-treat-an-asynchronous-reset) that need several signals at once, such as a multiplexer for a scan mode |
| [#55](https://github.com/kurochan001/kirimasim-formal-native/pull/55) | [Delays](docs/faq.md#q39-how-does-the-checker-treat-delays-such-as-q--1-d) in assignments and nets, such as `q <= #1 d` |
| [#56](https://github.com/kurochan001/kirimasim-formal-native/pull/56) | [Two processes](docs/faq.md#q40-how-does-the-checker-treat-two-processes-that-assign-the-same-register-or-memory) that assign the same register or memory, such as the ports of a dual-port RAM |
| [#57](https://github.com/kurochan001/kirimasim-formal-native/pull/57) | Corrects an error in every version since #3: a reset whose `if` reads a wire [behind the signal of the event](docs/development-plan.md#p3-arrays-reset-sva-counterexample-replay) counted as safe, although simulation can miss it |

**36 of the 38 handbook exercises now run as bounded checks and match the fork.** The other two compare with X and need [a decision](#1-finish-the-handbook-exercises). The eight exercises that ask for a proof pass with `--k-induct` over all of their assertions. `--find-invariant` proves each of their 62 assertions alone. It guesses relations between registers, searches with our own PDR, as decided in D9, and reports only [what passes separate checks](docs/development-plan.md#p5-ic3pdr-and-unbounded-verdicts). See [next steps](#next-steps).

| Stage | Implemented and checked | Still open |
|---|---|---|
| P1.2 and P1.3 | Linux CI, time budgets, `--details` and antecedent reachability | Agreement on shared specification 0.3 |
| P2 | M0–M7 examples. Verdicts and witnesses checked on 317 scalar, 100 vector and 12 hierarchical runs | Preserve scalar output as syntax support grows and count new cases separately |
| P3 | Packed structures, unions and arrays, small memories with any number of dimensions, unpacked arrays in combinational logic and at ports, immediate checks, sequences with and without an upper bound, named sequences and properties, operators on properties, `until`, sampled values, `disable iff`, asynchronous reset, both also on registers, `for` loops, assignments to parts of a vector in combinational logic and to concatenations, open and split outputs, packages, arrays of instances, interfaces, `bind`, reading `u.q`, functions and tasks, X literals, several clocks, both edges of a clock, gated clocks, waveform replay and 36 of the 38 handbook exercises | Resets from bits of a vector input, clocks made by a register or a multiplexer, and two exercises that compare with X (D6) |
| P4a, P4 and P5 | Experimental candidate checking with `--induct`, `--k-induct` over several assertions and the search for invariants with `--find-invariant`. The last two accept assertions with and without an upper bound, assumptions over several samples, `disable iff` and asynchronous reset, and each covers the eight proof exercises of the handbook | Larger designs in the search and certificate checking |
| P6 and P7 | Long-bound optimization, [solvers for groups of goals](docs/notes/performance-2026-12-24.md), a memory limit, reports after a signal, [benchmarks](docs/notes/performance-2026-12-23.md), comparisons with the shared models and the fork | Speed of hard single goals, distribution license review and external comparisons under matching assumptions and sampling |

### Quick check

From the repository root, use an existing build directory. Set `b=build` on Linux if appropriate. For a fresh checkout, start with the [build steps below](#what-to-reproduce-before-a-change) or the [macOS instructions](README.md#macos).

```bash
b=build-macos
cmake --build "$b" --target kirimasim-formal-native -j2
"$b/kirimasim-formal-native" --version
ctest --test-dir "$b" -R '^native-(smoke|temporal|sequences|disable|async-reset|register-resets|reset-functions|delays|writers|loops|memories|accesses|cones|antecedents|k-induction|k-together|k-resets|invariants|relations|long-proofs|helpers|limits|replay)$' --output-on-failure
```

This runs 23 tests. Run `ctest --test-dir "$b" --output-on-failure` for all 60 local tests or 68 with the [shared tests](#using-the-shared-tests) enabled. Every pull request since #6 passed all tests of its version in Release and ASan/UBSan builds on macOS arm64 before its merge. The 32 tests before them passed locally in Release and ASan/UBSan builds on macOS and Ubuntu, both arm64. On 2026-12-22 they passed again at `1cecfc1` on macOS, and [every replay test passed with kirimasim 0.7.1](docs/notes/validation-2026-12-17.md#replay-with-kirimasim-071-2026-12-22). The original workspace has an untracked `build-validation-20261217/` directory. There, `python3 -B build-validation-20261217/audit.py --final --all` checks the recorded counts.

### CI on main

Both jobs passed on Ubuntu 24.04 with GCC 14.2 in the [first GitHub Actions run](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/50042159891). Each had zero cache hits out of 149 compilations and saved its cache. On PR #2, a [run without a cache](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51085685970) and a [run with a restored cache](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51089785484) also passed. The restored run compiled nothing, with 149 hits out of 149. `ccache --show-stats` prints 149/298 there because its counts include the earlier run. After the merge, a [run on main](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51099614497) fell back to the first run's cache, compiled 10 of 149 files and built in ~22 s and ~38 s. Configure and build times are estimates from log timestamps.

| Job | Configure and build | CTest |
|---|---:|---:|
| [Release](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/50042159891/job/154266846636) | ~451 s | 32/32 in 84.87 s |
| [ASan + UBSan](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/50042159891/job/154266847177) | ~376 s | 32/32 in 148.21 s |
| [Release, PR without cache](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51085685970/job/157742157741) | ~316 s | 33/33 in 67.00 s |
| [ASan + UBSan, PR without cache](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51085685970/job/157742158452) | ~517 s | 33/33 in 208.34 s |
| [Release, PR with cache](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51089785484/job/157756455745) | ~16 s | 33/33 in 103.34 s |
| [ASan + UBSan, PR with cache](https://github.com/kurochan001/kirimasim-formal-native/actions/runs/51089785484/job/157756456532) | ~17 s | 33/33 in 164.08 s |

## What to reproduce before a change

Check the steps in the [README](README.md) for reusing an existing build. The configuration confirmed on Ubuntu arm64 is C++23, GCC 14.2, CMake 3.28.3, Ninja, Python 3.12, slang `1340a98f` and Z3 5.3.3. Set `KBUILD` to the kirimasim build directory and `Z3_ROOT` to the directory that holds the C++ headers and library, then run the following from the repository root.

```bash
set -eu
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DKIRIMASIM_BUILD="$KBUILD" -DZ3_ROOT="$Z3_ROOT"
cmake --build build --target kirimasim-formal-native -j2
ctest --test-dir build --output-on-failure
tmp=$(mktemp -d build/handoff.XXXXXX)
build/kirimasim-formal-native toggle 5 examples/toggle.sv "$tmp/run"
cat "$tmp/run/report.json"
```

The example returns `BOUNDED_SAFE` with `cp_high` reached at sample 0. Include the `native-` prefix when selecting a test with `-R`.

| Test names without `native-` | What to check |
| --- | --- |
| `smoke`, `random-diff` | 60 directed checks and enumeration for 300 generated circuits |
| `cli`, `budget`, `build-config` | Versions, exit codes, query and total timeouts, invalid dependencies |
| `bench` | Verdicts of the small benchmark circuits. Run `tests/bench.py` without `--quick` to [measure](docs/notes/performance-2026-12-23.md#how-to-measure) |
| `limits` | The memory limit and each signal in all modes, signals at random moments, no report that is cut short |
| `vectors`, `vector-diff`, `indexing`, `memories` | Arithmetic, signs, index ranges, overlapping writes and reads, addresses that select no word |
| `accesses` | Random memories with up to three dimensions, several writes, copies and parts of words. The same design with a register for each word must give the same verdicts and samples. Goals about data in 1,024 words |
| `x-literals` | Random designs with X in assignments, conditions, `case`, functions, loops, ports, first values and constants against the same design with a free input for each X. Verdicts and samples must be the same. The checker takes a witness that needs no X if there is one, and the test runs these again with other values for every X. Proofs, places in the report, rejected forms |
| `selections` | Bit and part selects by random expressions, also outside the declared range, against an evaluator for every input. Bits that are known or unknown, writes that touch only a part, proofs, rejected forms |
| `packed` | Reads and writes of random paths through nested structures, unions and arrays for every input, names of single bits, assignment patterns, large arrays against memories, ports, rejected forms |
| `arrays` | Random unpacked arrays with different ranges, copied as a whole, in slices, by `foreach`, through instances and functions, against lists of elements for every input. Memories with up to three dimensions, with rows, and their words after a clock edge. Resets, constants, proofs, rejected forms |
| `loops` | Unrolled loops, `+:` and `-:`, constant operands, `$past` in immediate checks |
| `clocks` | Random designs of eight other tests, whose results must stay the same with another name or the falling edge of the clock. How the checker finds the clock, replay, rejected forms |
| `several-clocks` | Random processes, resets and checks with two or three clocks against the event simulator of `register-resets`, for every order of the edges, also with proofs. Designs of eleven other tests with a second clock that is free or never has an edge, which may not change any result. Inputs that are bits of one vector with any range. A FIFO between two clocks, replay, rejected forms |
| `gated-clocks` | The designs of `several-clocks` with random gates, cells and inverters between the inputs and the processes, also with one input. In the reference a gated clock has an edge if the input of the latch is true just before. Designs of eleven other tests behind an open gate, a free gate and two inverters, which may not change any result. Cells in a chain, latches that nothing reads. Gated clocks in vectors, structures and arrays with any range, through ports, concatenations and arrays of instances. Replay, rejected forms |
| `both-edges` | The designs of `several-clocks` and `gated-clocks` with clocks of which both edges count. In the reference such a clock has a level. Designs of eleven other tests with a process at the other edge, which must give the same results with two samples in place of each. A small JTAG port, inverters, latches and gates for each edge, replay, rejected forms |
| `styles` | Random blocks with event lists against `always_comb`, also in the simulator, and the same lists without one bit. Streams against single bits, bits without a driver, arrays as inputs of the top against a vector, with replay. The start of blocks at time 0 for all pairs of signals, compared with the simulator. Files with several modules, older headers, checks of parameters, processes for different members, rejected forms |
| `interfaces` | Random signals, registers and memories of an interface, alone or in arrays, driven by modules through modports, by the interface and by the top, against copies of the same logic without an interface. A small bus with a reset in all modes, rejected forms |
| `scopes` | Random modules alone, in arrays and in generate blocks, with a bound module in each and assertions that read signals across modules, against a model of every instance. A FIFO with bound properties in all modes, rejected forms |
| `combinational`, `structure`, `instances` | Dependencies, constants, packages, branch priority, hierarchical names, open and split outputs. Each rejection is checked with its reason |
| `partial` | Assignments to parts of a vector and to concatenations, also from outputs of children, against an interpreter for every input, rejection of bits without a value, of two drivers and of loops |
| `operators` | Nested random expressions of all operators against an evaluator with its own rules for widths and signs, for every input. `casez`, `casex` and `inside`, compound assignments, operators in proofs, rejected forms |
| `procedural` | Random blocks, functions and tasks with variables, loops, `break`, `continue` and `return` against an interpreter, and calls against the constant evaluation of slang. A task stands for some of the statements and must not change what they do. Rejected forms with their reason |
| `declarations` | Random named sequences with arguments that use each other, against all input histories. `$past` over several samples, default clocks and conditions, first values from `initial` and from initializers, rejected forms |
| `positions` | File, line and column of rejections in expressions, statements, declarations, properties, instances, included files and macros, always on one line |
| `writers` | Random designs in which two processes assign the same registers and memory words, also in chains of three processes and with two clocks. The reference has one process with an input for each order. Bounded checks, proofs and the last writer in the report. With `--sim` the simulator runs the reference with the reported orders. A dual-port RAM with 1,024 words, rejected forms |
| `long-bound`, `long-random` | Path extension and late failures at depths of 32 or more, verdicts when the optional checks reach their limit, use of the shortcut |
| `cones` | Designs with several parts that inputs, resets, conditions and assumptions connect, against a search of the whole design. Each witness is followed through the whole design. Each kind of dependency, more parts than solvers, long bounds that end differently for each part. The proofs on the same kind of designs, with unrelated counters and assertions that matter only together |
| `temporal`, `random-temporal`, `sampled`, `sequences` | Next-cycle assumptions, sample comparisons, fixed delays and consecutive repetition |
| `properties` | Random nested properties with `not`, `and`, `or`, `implies`, `iff`, `if`, `case`, implications, `nexttime`, `always` and `eventually` with a range, against the rules of the standard for all input histories. Proofs, named properties, limits and rejected forms |
| `unbounded` | Random sequences with `$`, `[->2]` and `[=2]` and properties with `until` and `always` against the ends of all matches for all input histories. The same with a large bound instead of `$`, with resets, registers and unknown bits. What nothing can break, long bounds, rejected forms |
| `ranges` | Random nested sequences with ranges, `[*0:2]`, `or`, `and`, `intersect`, `throughout`, `within`, `first_match` and `not` against all input histories, also with `disable iff`, assumptions and antecedents. Conditions from several samples back that would need a wrong sample. Limits and rejected forms |
| `disable` | Cancellation at each sample of an attempt, pulses that release an assumption over several samples, scope of the default and unsupported conditions |
| `async-reset` | Resets at and between edges, `reset_pulses`, interaction with `disable iff` and unsupported forms |
| `register-resets` | Resets and `disable iff` on registers in all modes, chains, values that last for no time, the start, constant branches and rejected forms |
| `reset-functions` | Random functions of inputs and registers as resets, written with different gates, against a model in which every gate has its own delay. Which of them the checker accepts, the same designs in all modes, and which states random walks of the inputs between two samples can reach. Several changes in a fixed order, replay, rejected forms |
| `delays` | Designs of the other tests with random delays, which must keep their results or be rejected for a known reason. With `--sim` the simulator runs random designs with and without delays side by side. Replay, rejected forms |
| `immediate`, `antecedents`, `replay` | Execution guards, triggers, waveform sampling and invalid evidence |
| `induction`, `random-induction`, `k-induction` | Three candidate obligations, the initialized base and the induction step |
| `k-together` | Assertions assumed together, one step for each, values read outside a memory, assumptions that end every path |
| `k-resets` | `disable iff` and asynchronous reset in the base and in each step, necessary pulses, all reachable states for `ALL_UNSAT` |
| `invariants` | Reported clauses against enumeration, failures, time limits, formula files, bit indices and rejected forms |
| `long-proofs` | Random machines with properties over several samples in `--k-induct` and `--find-invariant` against all of their paths, with and without a reset. A shift register, a server with a deadline, late failures, checks that are due at several samples |
| `helpers` | Random machines with assumptions over several samples and assertions without an upper bound in `--k-induct` and `--find-invariant`. The test derives what is still required after each sample and follows all paths, also with pulses. The reported registers run beside the machine, and their texts are compared with the evaluator for expressions |
| `relations` | Each form of relation against enumeration and read back as an assertion, signed and short memory indices, a prefix that a hard query cuts short |

Use a separate build directory when changing dependencies or ABI. A clean Ubuntu 24.04 ARM64 build of `c4e086c` with slang and Z3 built from source took 40 min 17 s including configuration with two build jobs. All 14 tests at that revision passed in 52 s.

## Using the shared tests

Set `KF_SHARED_TESTS` as described in the [README](README.md#run-the-shared-tests-with-the-native-checker-alone) to enable `native-shared`, `native-shared-baseline`, `native-shared-antecedents`, `native-shared-k-induction`, `native-k-machines`, `native-k-history`, `native-machines` and `native-packed-machines`. Use [tests/shared.py](tests/shared.py) for individual suites. The example saves results in a new directory.

`native-shared-k-induction` checks both versions of `guard.sv` at K=1..3. `native-k-machines` checks eight four-state transition tables in both encodings at K=1..4. For all tables run `python3 -B tests/k_sweep.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536`.

`native-k-history` runs the same script with `--history 3`. It checks the original `ap_next` on the control and one single-bit fault from the shared `sweep.designs`. The test compares the first base failure with the shared breadth-first search and checks the step by following correct edges backwards from the faulty row.

Add `--sim "$KIRIMASIM"` to `tests/k_induction.py --shared` or `tests/k_sweep.py` to replay every `BASE_FAILED` trace. The tool checks inputs, states, the failing label and the sample in kirimasim.

```bash
tmp=$(mktemp -d build/shared.XXXXXX)
python3 -B tests/shared.py build/kirimasim-formal-native ../kirimasim-formal-tests \
  --suite extended --suite prefix --out "$tmp/results"
```

By default the script runs nine suites in a temporary directory. Use `--depths 2..256` for every supported depth. Pass the kirimasim executable with `--sim` for mutant and control replay. `--suite vectors` checks bounded results and witnesses on seven vector designs. Use the shared `run.py --vectors-both` to test both engines. The shared `--vectors` still expects rejections from an older native executable.

`--sim "$KIRIMASIM" --verify-waves` adds the [replay tool](tools/replay.py) for every witness. It also verifies the `--details` report against the shared reference and requests `--deposit` for each state. Try `python3 -B tests/replay.py build/kirimasim-formal-native --sim "$KIRIMASIM"` for a smaller set.

`python3 -B tests/sampled.py build/kirimasim-formal-native --sim "$KIRIMASIM"` checks all 16 transitions of a two-bit signal. The local kirimasim 0.6.2 build (`00e538d1f030`) and the published 0.7.1 (`e7a1e0c8ec14`) reject negated calls such as `!$rose(x)` in consequents. The replay fixture uses each function directly as the consequent.

`python3 -B tests/disable.py build/kirimasim-formal-native --sim "$KIRIMASIM"` replays the witnesses of its random designs. It also checks how the simulator treats a reset pulse between edges. `tests/async_reset.py`, `tests/register_resets.py`, `tests/several_clocks.py`, `tests/gated_clocks.py`, `tests/cones.py`, `tests/loops.py`, `tests/k_resets.py` and `tests/invariants.py` take the same options. Use `--count` and `--seed` for other designs. `tests/invariants.py`, `tests/relations.py`, `tests/register_resets.py` and `tests/handbook.py` also take `--smt yices-smt2` to repeat every query of an invariant with another solver.

`native-shared-antecedents` uses the shared `vacuity.py` in the [antecedent tests](tests/antecedents.py). Across ten configurations at depth 12 it checks 96 antecedents (52 hits, 44 misses within the bound) and the transitions in the witnesses.

`--suite hierarchy` checks four configurations of `branches` at depths 2, 3 and 5. It uses the cases from the shared `hierarchy.py` legacy rejection probe and verifies bounded results and witnesses against the reference model.

**Pins.** CI uses shared tests `43058a8`. That revision pins native `f65afec` in `versions.json`. Use `./check.sh --all` with the original pins to reproduce the baseline. Before updating the native pin, align vector and hierarchy expectations with the accepted subset. Record the full SHA, slang and Z3 versions and comparison results separately from the baseline. To update the reference models used here, test the new checkout locally and then update the workflow `ref` and the README link.

`native-machines` defaults to eight tables. To check all 65,536 tables and one single-bit fault per table, run the following command. Resume with `--start N` or exercise every fault with `--all-flips`. The test compares graph shortest paths with time-expanded enumeration and uses the reachable set as the induction candidate.

```bash
python3 -B tests/sweep_native.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536
```

For the four L1 configurations, provide a trusted kirimasim-unr checkout. Optional `--sim` replays the prefix before each native hit and then the prefix including it. Optional `--informal` checks earliest hits on the fork. [This test](tests/l1.py) passes inputs directly to the testbench generator. The UNR `analyze` reader at `3603bbb` also passed the multi-bit tests. See `tests/README.md` at that UNR revision to enable each feature.

```bash
python3 -B tests/l1.py build/kirimasim-formal-native ../kirimasim-unr --sim "$KIRIMASIM" --informal "$INFORMAL"
```

## Reading order of the implementation

The [architecture page](docs/architecture.md) has an overview figure, the role of each file and the test methods. This table lists what a change must preserve.

| Entry point | What must hold |
|---|---|
| [main](src/main.cpp) → [readDesign and Reader](src/frontend.cpp) | Check diagnostics, one top, signal scope, types, clocks, drivers and properties before creating the output directory. |
| [Hierarchy](src/hierarchy.cpp) | `findClock` takes the only input of the top that is in every event with an edge. Without one, each process and property names its own clock, and a process with two events reads its reset, but not its clock. A clock is one bit of a signal, a `Bit` with its place from the right, or from the leftmost element of an unpacked array. An event of any other wire leads through `split`, which follows one bit through an expression, to one input and the enables of a gate. Each clock bit needs exactly one driver, and what drives an input of the top from outside counts as one. A signal with a clock in any bit has no value in the model, so nothing can read its other bits either. `gates` holds what has to be true for an edge, and each gated clock follows its source in the list. A clock of which both edges are in use has two entries, linked by `other`. For a gate or a latch take the entry of the right edge with `edgeOf`. A wrong choice always ends in a rejection, because a clock cannot be read. Resolve scopes and port connections by elaborated symbol identity to distinguish repeated instances. A path counts the elements of an array of instances from the lowest index of the range, as slang lists them. A signal of another module can be read but never assigned, except in an interface. An entry of a modport stands for a signal of the interface, so ask `signal` for it before any comparison of symbols. An output shares its value with a signal of the parent only if width, sign and range agree. Otherwise the connection is a continuous assignment. |
| [Words](src/memory.cpp) | For each dimension, expand a read to a balanced mux and a write to a per-word update, in address bit-pattern order. If some index selects nothing, compare each value of it instead and end the read in an unknown value. All dimensions share that value. Only an array that clocked logic drives has words. `becomeWire` turns any other one into a single vector before the first expression is read, so ask `isMemory` and not the type. `follow` also records each access with its indices. `keepAccesses` drops a memory if anything else touches its words, and then the search uses the words. |
| [Ranges](src/range.cpp) | A bound or step of an index must hold for every value that the expression can have, also after it wraps around. It decides whether a read can be unknown, so a wrong one would hide behavior. Reject by the type of the index only, because a design may compute an index that never fits. |
| `step`, `selection` and `destination` in the [frontend](src/frontend.cpp) | Each index or member picks places in the value before it. An index outside its own dimension must never reach the next element, also in a write. Names of single bits come only from `bitName` of the model, because a reported invariant must work as an assertion. |
| `checkLiterals`, `literal`, `dependsOnX` and `erasesX` in the [frontend](src/frontend.cpp) | An X literal counts as any value only where the design evaluates it while it runs. `checkLiterals` finds these places in the syntax and rejects all others, because slang computes them itself and turns an X into 0 or takes one branch. For the same reason `constant` gives nothing for an expression that depends on X, also through a function. The value of a constant may only pass on bits, as `passesBits` lists, and each place that reads the constant is checked like a literal. `erasesX` finds an X that slang has already turned into 0 for a two-state type. Each evaluation needs its own unknown value: each call, each pass of a loop and each copy in `{4{1'bx}}`. |
| [Bits](src/bits.cpp) | Keep the value of a combinational signal for each bit as one bit of an expression. Never give a bit without a value a placeholder. Reject a read of it. Give each part of a signal with several drivers its own definition, so that `y[1]` can depend on `y[0]` without a loop. |
| `coversReads`, `starts`, `idle` and `ignoreClock` in the [frontend](src/frontend.cpp) | These accept what has no influence, so each of them needs proof of that. An event list must have every bit that its block reads, also as an index and with all elements that a variable index can select. Only bits that the block itself assigns are exempt. A block with events must also read something that changes at time 0, or only registers without a first value. An `initial` block is skipped only if its checks hold and nothing else is in it. A signal without a value, such as one assigned from the clock, must stay unknown to the model, so that reading it is an error. |
| `lowerLatch`, `enableGates` and `checkLatches` in the [frontend](src/frontend.cpp) | A latch counts as combinational logic, because everything that reads it runs just before it closes. This holds only at the edges of its clock and of clocks gated from the same input, so `checkLatches` looks at every read after everything else is known. An enable may depend on nothing but latches that are closed while the source of the gate is active. Without that, the gated clock would have edges between samples. The enable is part of the guard of each update, but not of an asynchronous reset. |
| Statements: `execute`, `either`, `join` in the [frontend](src/frontend.cpp) | One reader serves `always_comb`, clocked processes, functions and tasks. The guard of a path is the exact condition under which it gets there, also after `break`, `continue` and `return`, because registers and later exits depend on it. Paths that left a loop or a function wait in `exits`, and their conditions exclude each other. A variable starts each entry of its block without a value. The body of a task runs in the frame of its caller, that of a function in a new one. `follows` tells whether a body may read signals, that is whether simulation runs the block again when they change. A task never does that in `always_comb`. |
| [Place](src/place.hpp) | Declare a place where the reader enters an expression, a statement or a declaration. The innermost one at the exception counts, so no reader may catch a rejection. A problem found after reading uses the declaration of the signal. Keep the reason on one line with its fixed start, because other tools check it. |
| [Model](src/model.hpp) | Own expressions with width and signedness, initial values, ordered guarded assignments, assumptions and targets, independently of slang and Z3. |
| [Sequences](src/sequence.cpp), [properties](src/property.cpp) and `property` in the [frontend](src/frontend.cpp) | slang puts the arguments into the body of a named sequence or property. Check the clock of every named one, also inside another. `$past` may reach back only over samples that every attempt has behind it, so each term knows how many there are. A property holds one attempt for each way to match its antecedent, or for each way of a cover. A property becomes clauses. Each has a condition and the ways to satisfy it once the condition has matched, and each operator turns clauses into clauses. The clauses become one list of checks. A clause fails at the first sample at which its condition has matched and no way is left, so an operator must not move a failure to a later sample. An empty match ends one sample before it starts. |
| [Automata](src/automaton.cpp) and `matchesNow` in the [frontend](src/frontend.cpp) | A state holds at one sample if its terms do and an attempt came there from the sample before. All attempts share the states, which is right for a sequence that must never match and wrong for one that must. For a consequent use `failing`, which follows all states that one attempt can be in. The disable condition belongs to each step. A property that no number of samples can break must be rejected, because it would always pass. |
| `initialize` in the [frontend](src/frontend.cpp) | An `initial` block gives only constants, and all bits of a register or none. No other `initial` block and no `always_ff` may assign the register, because the order at time 0 would matter. |
| `delay` and `checkDelays` in the [frontend](src/frontend.cpp) | Delays are left out, so accept one only if the order of the changes cannot matter. All of them are over before an input or a clock changes. `Path::delays` keeps the longest delay of the assignments so far, because a shorter one afterwards would be overtaken. `delayed` has every signal that changes late. No `disable iff` may read such a signal, because it is evaluated just after the edge. |
| [Encoder](src/encoding.cpp) | Computed terms belong to one sample, also while a call for an earlier sample is running. Right-hand sides read the old frame. The last enabled assignment wins. The [sequence reader](src/sequence.cpp) supplies offsets. Require a previous sample for `$past`. A disable condition covers both ends of an attempt. An asynchronous reset acts on the frame in which it is seen, and each gap has a free pulse per reset input and per input that can release an assumption over several samples. Each edge gives a register an assigned and a settled value. Resets settle in the order in which they depend on each other, and a level that is taken back at once still counts, for resets and for `disable iff`. If a reset needs several levels at once, the inputs go through `pulseMoments` sets of values in each gap, and `settleInSteps` lets every reset act before and after each of them. The number must be enough for every order of the changes that can matter, so a new effect of a pulse belongs there. With `follow` a memory has no variables for its words. A read is the last write before it with the same address, or a function of the address. This is right only if sample 0 is the initial state, so the proofs and the shortcut for long bounds do not use it. |
| `interleave` in the [frontend](src/frontend.cpp) | Two processes at one edge can run in either order. The assignments of the first one are there twice, the second time under a value that is open at every sample. This covers both orders of a pair, but not all of three processes, so reject more. A circle of pairs is rejected as well, because its orders would depend on each other. It runs once all processes are read and before anything looks at the guards. The writes that a memory follows need the same copies. |
| [ResetFunction](src/reset.cpp) | Gates have delays that nobody knows. Accept a function only if these cannot matter: with fixed inputs one register level alone must be enough, and what both levels of a changing input could cause must also be possible with some fixed inputs. |
| [Cones and partition](src/cone.cpp) | A cone must have everything that can influence its signals: guards, right-hand sides, indices, reset sources and disable conditions. It must also have every assumption that shares a signal with it, until nothing new comes in. A new kind of dependency in the `Model` belongs here as well. How goals are grouped only changes the speed. An input that resets any register can pulse in every cone, because the pulse also cancels assertions that a step assumes. |
| [search](src/search.cpp) | Check assumptions first at each sample, in the solver that has all of them. A goal is searched in the solver of its group. `complete` fixes that part, takes the signals of the other assumptions from `legality`, sets everything else to zero and computes the rest for the whole design, with all assumptions and the goal. If this does not fit, stop with an error. Leave no value open there, because a search over all words of a memory can take longer than finding the hit. Retain the first witness for each goal even if paths end later. Drop [reset pulses](src/witness.cpp) the witness does not need. Prefer a path that [no unknown value](src/unknown.cpp) can change. |
| [induct](src/induction.cpp) | Candidates refer only to state. Check each formula in a new context and apply initial values only to initiation. Closure and exclusion start in a state that agrees with its visible resets. |
| [kInduct](src/k_induction.cpp) | Initialize only the base. If the longest assertion spans D+1 samples, a step starts with D frames of history. Each step assumes every selected assertion, starts in a state that agrees with its visible resets and allows no repeated state before the failing check. Only registers in the cone of the failing assertion count as state. First assume only assertions inside that cone. A path found that way shows nothing until all others hold on it too. Compare which assertions are assumed, not how many, because one that reads no signal is in no cone. A step-only witness gives exit code 4. |
| [addHelpers](src/helper.cpp) and [textOf](src/text.cpp) | Only the copy in `KPlan::proof` has the added registers. The bounded searches use the design itself, so they confirm failures independently. With several clocks, or with a property at a gated one, `separateClocks` changes the design before any search, so there only a replay in the simulator is independent. For both edges of a clock it adds a register with the level just before the sample and assumes that the edges take turns. The level at the start is open. The report hides this register, but an invariant can use it. It runs after everything that looks at guards or first values, because each guard then also needs an edge. A reset stays without that condition, and a disable condition cancels attempts at every sample. Afterwards every assumption is one condition on one sample. A register that stands for an attempt must be an asynchronous reset register, because a step starts without a pulse and a repeated state must mean the same open attempts. No reset and no `disable iff` may read an added register. The text must have the same width, sign and value in any context. |
| [findInvariant](src/invariant.cpp) → [reach](src/pdr.cpp) | The search only proposes. Report a failure only from `search` and an invariant only after `induct`, which always uses the whole design. A state holds registers and memory words, so an assertion over several samples is one question about a state: does an attempt that starts there fail on some path that is legal up to the failing check? The paths after the first step belong to that question and never to the step itself. One [watchdog](src/watchdog.hpp) enforces both time limits. |
| [findRelations](src/relations.cpp) | Like the search, it only proposes. All relations together must hold initially and after every legal step, because the search assumes them at the first sample of each step. The text of a relation must mean the same in SystemVerilog as its expression. The work is limited by the number of state bits and to a quarter of the remaining time. |
| [legalPaths](src/paths.cpp) | An invariant or `ALL_UNSAT` counts only if some legal path has no end. The facts passed in must hold at every legal sample from sample 1 on. Without a legal path to sample 1 the first query shows nothing. Show that inputs exist for every next sample, or find a path that repeats a sample. A sample without a successor may be unreachable, so it proves nothing by itself. All of this needs only what the assumptions depend on. |
| [Budget](src/budget.cpp), [Queries](src/queries.hpp) and [Watchdog](src/watchdog.hpp) | `stopped` is the only test for the end of a run: a signal, the memory limit or the total time. Once true it stays true, so later stages do not start. Interrupt Z3 only during a query, and clear an interrupt that comes late. |
| [signals](src/signals.cpp) | Catch signals only once the output directory exists. End by the same signal after the report. |
| [report](src/report.cpp) | Compute individual and overall verdicts, write JSON and return the exit code. A file gets its name only once it is complete. |

The check depth is 2 to 256 samples. In `report.json`, `schema` is `kirimasim-formal/1` and `backend` is `native`. `sample` counts from 0, and `trace` holds the inputs and states up to that sample. An unreached cover is `NOT_REACHED` after a complete search and `INCONCLUSIVE` if interrupted. Overall, `INCONSISTENT` and `FAILED` take precedence over an undecided result. The table of exit codes is in the README.

## Next steps

### 1. Finish the handbook exercises

Clone the [handbook](https://github.com/kurochan001/lsi-verification-handbook/tree/7293e382044ef74973b57f02519b1575e7a05e9e) at the revision used by the shared tests outside this repository, then run all 38 exercises. The test reads the tasks and expected results from the handbook, replays every witness, compares each goal with the fork and runs the proofs. `--prover` takes the `informal` executable from the same build of the fork. Keep the handbook's sources out of this repository.

```bash
python3 -B tests/handbook.py build/kirimasim-formal-native ../lsi-verification-handbook \
  --sim "$KIRIMASIM" --fork "$INFORMAL" --prover "$(dirname "$INFORMAL")/informal"
```

1. Decide the rest of D6, comparisons with X, for the two rejected exercises. `detect-mutation3` of the FIFO resets only if `count === 0 || (^count) === 1'bx`. With known values the second comparison is false, and both the handbook's flow and the fork treat it that way. Accepting it would drop a power-up behavior that simulation from X shows. The options are to keep rejecting, or to accept `===` as `==` and a comparison with X as false, with a note in the report.
2. Extend the search for invariants as listed under [P5](docs/development-plan.md#p5-ic3pdr-and-unbounded-verdicts). `total == odd + even` needs the associativity of addition. It took about 5 s with 16 bits and did not finish with 32. A failure at sample 100 is found but not always confirmed within 10 s. Checking the translation from SystemVerilog needs a program that shares no code with the checker. The handbook test uses the fork for this.
3. A reset from one bit of a vector input is still rejected, and so is one that needs two registers at once. The checks are in `asyncReset` and `registerResets` in the [frontend](src/frontend.cpp) and in [reset.cpp](src/reset.cpp). No handbook exercise in this set uses either.
4. A design whose input is an unpacked array of `bit` or of an enumeration can be checked but not replayed. The testbench from the [replay tool](tools/replay.py) passes every other input through a stream, `.a({>>{drive}})`, which fits any type. kirimasim 0.7.1 does not accept a stream for an unpacked array. It also rejects a concurrent property at one bit of a vector, such as `@(posedge ck[1])`. Processes there work. The tests replace such an event by a wire for the replay.

5. Clocks that a register or a multiplexer makes, processes with both edges of a clock in one event, and an option for the ratio of the clocks. All follow D10. Until then such a clock can be an input, and [an assumption](docs/faq.md#q36-how-does-the-checker-treat-several-clocks) can state the ratio.

### 2. Check compatibility and integration

- Preserve the four positional arguments of [shared specification 0.2](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec.md). The [0.3 draft](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec-0.3.md) detail fields are opt-in. A zero time budget gives exit code 2. With a saved baseline, use [`--scalar --baseline`](README.md#run-the-shared-tests-with-the-native-checker-alone) to compare all 317 inputs and reports byte for byte.
- In the [k-induction tests](tests/k_induction.py), the `guard.sv` control returns `STEP_SAT` at K=1 and `ALL_UNSAT` at K=2. With `ESCAPE`, K=3 returns `BASE_FAILED` at sample 3. Only `BASE_FAILED` is replayed from an initial state. The fork's external certificate checks are separate from native solver results. The native checker does not issue a shared `PROVEN` verdict, and neither does `--find-invariant`.
- kirimasim-unr reads `induction.json` and checks `checks`, `status` and the exit code strictly. It treats `INCONSISTENT` and an undecided `legal_paths` from `--induct` as an error of the tool. Agree on both with kirimasim-unr before the interface is final. The entries `clock`, `clocks` and `arrays` are new as well, and so is `moment` in `reset_pulses`, which appears only if a reset needs several signals at once. A gated clock is in none of them. `clock` is there only for another name than `clk` or the falling edge, and `arrays` only if an input of the top is an unpacked array. An entry of `clock` or `clocks` has `vector` if the clock is one bit of an input. `clocks` replaces `clock` if there are several or if both edges of one are in use. In the second case it has two entries with the same `name`, and the keys in `trace` are `posedge clk` and `negedge clk`. With `clocks` `signals` and `trace` also have the clocks, with the kind `clock`. An entry of `unknown_reads` can now have `literal` or `last_writer` instead of `memory`. kirimasim-unr does not use any of these yet.
- The shared 0.3 proposal does not have the reasons `memory_limit` and `interrupted` or the entry `memory_limit_mb` yet. They appear only with the new option or after a signal.
- Editing `CMakeLists.txt` changes the cache key in [CI](.github/workflows/native.yml). `restore-keys` then falls back to an earlier cache for the same sanitizer setting. After such a change, check `Cache restored from key` and the hit count in the log. A cache saved by a PR run is not available to `main`.

Follow the [2026-12-14 handoff](docs/notes/claude-code-handoff-2026-12-14.md) for commit trailers. Use `Assisted-by: <tool>:<model>` and omit `Co-Authored-By`. Keep upstream code, other repositories' sources and private regression data out of this implementation.
