# kirimasim-formal-native development handoff

[日本語](HANDOFF.ja.md) · [README](README.md) · [Development plan](docs/development-plan.md)

2026-12-17. The shared specification is [0.2 (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md).

**Current state.** The P1.2 build checks and CLI and the P2 M0 implementation split passed local tests. One-bit induction is available alongside single-clock BMC for scalars and packed vectors. All 317 bounded runs from shared tests `43058a8` produced byte-identical `report.json` files compared with the pre-split checker at `ccab7a2`.

**Next work.** Verify both Linux [CI jobs](.github/workflows/native.yml) on PRs and main. Record timings with and without the cache. P1.3 of the [plan](docs/development-plan.md) is opt-in. The [shared 0.3 proposal](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/docs/spec-0.3.md) rejects a zero budget with exit code 2. The CLI follows that proposal. The timeout tests use a real solver deadline. The multi-bit value format agrees with D4.

**Handoff of 2026-12-14.** A review of the whole series left work for this repository in the [note of 2026-12-14](docs/notes/claude-code-handoff-2026-12-14.md): keeping the order of the plan while multi-bit support is prepared, and reading the proposal of shared specification 0.3. Commits carry the trailer `Assisted-by: <tool>:<model>` and no `Co-Authored-By`; the maintainer decided this on the same day for every repository of the series.

## What to reproduce before a change

Check the steps in the [README](README.md) for reusing an existing build. The configuration confirmed on Linux is C++23, GCC 14.2, CMake 3.31, Ninja, Python 3.12, slang `1340a98f` and Z3 5.3.3. Set `KBUILD` to the kirimasim build directory and `Z3_ROOT` to the directory that holds the C++ headers and library, then run the following from the repository root.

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

CTest runs twenty-four local tests. `native-k-induction` checks the base and step against enumeration. `native-indexing` checks variable bit indices and write order. `native-sequences` compares fixed delays and consecutive repetitions with enumeration. `native-memories` checks read/write collisions and address ranges. `native-temporal`, `native-random-temporal` and `native-sampled` check next-cycle assumptions and sample comparisons. `native-antecedents` checks implication triggers and immediate execution guards. `native-immediate` enumerates the active branches of immediate checks. `native-replay` covers waveform export, sampling and rejection of invalid evidence. `native-instances` checks generated paths and data per instance. `native-long-bound` and `native-long-random` cover searches of at least 32 samples. `native-structure` checks constants and `case` priority. `native-combinational` checks permutations of combinational processes. `native-vectors` and `native-vector-diff` cover directed examples and all input pairs of small vector designs. `native-induction` and `native-random-induction` check directed cases and enumeration. `native-smoke` covers 59 cases, `native-random-diff` compares 300 designs with exhaustive enumeration, `native-cli` checks usage and version reporting, `native-budget` checks reporting and both time limits, and `native-build-config` checks invalid imported builds. The example returns `BOUNDED_SAFE` with `cp_high` reached at sample 0. Use a separate build directory when changing dependencies or ABI. A clean Ubuntu 24.04 ARM64 build of `c4e086c` compiled both slang and Z3 from source in 40 min 17 s including configuration with two build jobs. All 14 tests at that revision passed in 52 s.

## Using the shared tests

Set `KF_SHARED_TESTS` as described in the [README](README.md#run-the-shared-tests-with-the-native-checker-alone) to enable `native-shared`, `native-shared-antecedents`, `native-shared-k-induction`, `native-k-machines`, `native-machines` and `native-packed-machines`. Use [tests/shared.py](tests/shared.py) for individual suites. The example saves results in a new directory.

`native-shared-k-induction` checks both versions of `guard.sv` at K=1..3. `native-k-machines` checks eight four-state transition tables in both encodings at K=1..4. For all tables run `python3 -B tests/k_sweep.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536`.

```bash
tmp=$(mktemp -d build/shared.XXXXXX)
python3 -B tests/shared.py build/kirimasim-formal-native ../kirimasim-formal-tests \
  --suite extended --suite prefix --out "$tmp/results"
```

By default the script runs nine suites in a temporary directory. Use `--depths 2..256` for every supported depth. Pass the kirimasim executable with `--sim` for mutant and control replay. `--suite vectors` checks bounded results and witnesses on seven vector designs. Use the shared `run.py --vectors-both` to test both engines. The shared `--vectors` still expects rejections from an older native executable.

`--sim "$KIRIMASIM" --verify-waves` adds the [replay tool](tools/replay.py) for every witness. It also verifies the `--details` report against the shared reference and requests `--deposit` for each state. Try `python3 -B tests/replay.py build/kirimasim-formal-native --sim "$KIRIMASIM"` for a smaller set.

`python3 -B tests/sampled.py build/kirimasim-formal-native --sim "$KIRIMASIM"` checks all 16 transitions of a two-bit signal. The local kirimasim 0.6.2 build (`00e538d1f030`) rejected negated calls such as `!$rose(x)` in consequents. The replay fixture uses each function directly as the consequent.

`native-shared-antecedents` uses the shared `vacuity.py` in the [antecedent tests](tests/antecedents.py). Across ten configurations at depth 12 it checks 96 antecedents (52 hits, 44 misses within the bound) and the transitions in the witnesses.

`--suite hierarchy` checks four configurations of `branches` at depths 2, 3 and 5. It uses the cases from the shared `hierarchy.py` legacy rejection probe and verifies bounded results and witnesses against the reference model.

**Updating pins.** The shared `versions.json` records the initial validation. When updating it, set `kirimasim-formal-native` to the full merged commit SHA and check slang and Z3 against `--version`. Run `./check.sh --all` in the shared repository with the pinned executables and a fresh output directory. Record the comparison while preserving the baseline. To update the reference models used here, test the new checkout locally and then update the workflow `ref` and the README link.

`native-machines` defaults to eight tables. To check all 65,536 tables and one single-bit fault per table, run the following command. Resume with `--start N` or exercise every fault with `--all-flips`. The test compares graph shortest paths with time-expanded enumeration and uses the reachable set as the induction candidate.

```bash
python3 -B tests/sweep_native.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536
```

For the four L1 configurations, provide a trusted kirimasim-unr checkout. Optional `--sim` replays the prefix before each native hit and then the prefix including it. Optional `--informal` checks earliest hits on the fork. The UNR native reader expects one-bit values, so [this test](tests/l1.py) passes input sequences directly to its testbench generator.

```bash
python3 -B tests/l1.py build/kirimasim-formal-native ../kirimasim-unr --sim "$KIRIMASIM" --informal "$INFORMAL"
```

## Reading order of the implementation

| Entry point | What must hold |
|---|---|
| [main](src/main.cpp) → [readDesign and Reader](src/frontend.cpp) | Check diagnostics, one top, signal scope, types, clocks, drivers and properties before creating the output directory. |
| [Hierarchy](src/hierarchy.cpp) | Resolve scopes and port connections by elaborated symbol identity to distinguish repeated instances. |
| [Words](src/memory.cpp) | Expand each read to a balanced mux and each write to a per-word update, in address bit-pattern order. |
| [Model](src/model.hpp) | Own expressions with width and signedness, initial values, ordered guarded assignments, assumptions and targets, independently of slang and Z3. |
| [Encoder](src/encoding.cpp) | Right-hand sides read the old frame. The last enabled assignment wins. The [sequence reader](src/sequence.cpp) supplies offsets. Require a previous sample for `$past`. |
| [search](src/search.cpp) | Check assumptions first at each sample. Retain the first witness for each goal even if paths end later. |
| [induct](src/induction.cpp) | Candidates refer only to state. Check three formulas independently and apply initial values only to initiation. |
| [report](src/report.cpp) | Compute individual and overall verdicts, write JSON and return the exit code. |

The check depth is 2 to 256 samples. In `report.json`, `schema` is `kirimasim-formal/1` and `backend` is `native`. `sample` counts from 0, and `trace` holds the inputs and states up to that sample. Each cover that is not reached is marked `NOT_REACHED`, and the overall result is undecided. The table of exit codes is in the README.

## Recommended order and acceptance criteria for P2

1. **Settle the types and the output format first.** A type carries the width, the signedness and the left and right indices of its declaration, and slang's implicit conversions are kept. Make the boundary between Bool and a width-1 BitVec explicit. Agree on the JSON form of multi-bit values with the owners of the shared tests, and confirm that the existing scalar 0 and 1 can still be read.
2. **Pass the smallest arithmetic tests.** With a width-2 adder, check all 16 input pairs and the overflow. With a synchronous counter, compare reset, hold, the wrap from 3 to 0 and the first violation in a faulty implementation with independent expectations. Then add comparison, sign extension and fixed part-selects, in that order.
3. **Extend to FIFO control.** With FIFOs of 1 and 3 entries, check the occupancy count, empty and full, simultaneous requests and a second reset. Test selects with a nonzero lower bound or an ascending range, and the priority of partial writes, separately. Data arrays and unbounded proofs come later.
4. **Check for regressions.** Keep the existing 23 items, and confirm with the [shared tests](https://github.com/kurochan001/kirimasim-formal-tests) that the verdicts of the existing 42 runs do not change. When tests are added, report the existing ones and the added ones separately.

So that this implementation does not inherit errors from its port source or from the translation, do not set expectations from another checker's verdicts alone; check them against the specification, an independent enumeration and replay in kirimasim. Do not bring upstream or other repositories' sources, or private regression data, into this implementation.
