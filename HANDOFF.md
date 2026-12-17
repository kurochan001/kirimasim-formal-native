# kirimasim-formal-native development handoff

[日本語](HANDOFF.ja.md) · [README](README.md) · [Development plan](docs/development-plan.md)

2026-12-17. The shared specification is [0.2 (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md).

**Current state.** At `83e1af6` all 32 tests passed in both Release and sanitizer builds on macOS and Ubuntu. See the [validation record](docs/notes/validation-2026-12-17.md) for the shared results and reproduction steps. The checker handles the P2 M0–M7 examples plus small memories, immediate checks, fixed sequences, assertion triggers and waveform comparison. The 317 one-bit reports from shared tests `43058a8` were byte-identical to `ccab7a2` before the split. Candidate checking (`--induct`) and k-induction (`--k-induct`) are separate experiments.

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

The example returns `BOUNDED_SAFE` with `cp_high` reached at sample 0. There are 24 local CTest entries. Include the `native-` prefix when selecting a test with `-R`. Enabling the shared tests adds eight entries.

| Test names without `native-` | What to check |
| --- | --- |
| `smoke`, `random-diff` | 59 directed checks and enumeration for 300 generated circuits |
| `cli`, `budget`, `build-config` | Versions, exit codes, query and total timeouts, invalid dependencies |
| `vectors`, `vector-diff`, `indexing`, `memories` | Arithmetic, signs, index ranges, overlapping writes and reads |
| `combinational`, `structure`, `instances` | Dependencies, constants, branch priority and hierarchical names |
| `long-bound`, `long-random` | Path extension and late failures at depths of 32 or more |
| `temporal`, `random-temporal`, `sampled`, `sequences` | Next-cycle assumptions, sample comparisons, fixed delays and consecutive repetition |
| `immediate`, `antecedents`, `replay` | Execution guards, triggers, waveform sampling and invalid evidence |
| `induction`, `random-induction`, `k-induction` | Three candidate obligations, the initialized base and the induction step |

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

`python3 -B tests/sampled.py build/kirimasim-formal-native --sim "$KIRIMASIM"` checks all 16 transitions of a two-bit signal. The local kirimasim 0.6.2 build (`00e538d1f030`) rejected negated calls such as `!$rose(x)` in consequents. The replay fixture uses each function directly as the consequent.

`native-shared-antecedents` uses the shared `vacuity.py` in the [antecedent tests](tests/antecedents.py). Across ten configurations at depth 12 it checks 96 antecedents (52 hits, 44 misses within the bound) and the transitions in the witnesses.

`--suite hierarchy` checks four configurations of `branches` at depths 2, 3 and 5. It uses the cases from the shared `hierarchy.py` legacy rejection probe and verifies bounded results and witnesses against the reference model.

**Updating pins.** The shared `versions.json` records the initial validation. When updating it, set `kirimasim-formal-native` to the full merged commit SHA and check slang and Z3 against `--version`. Run `./check.sh --all` in the shared repository with the pinned executables and a fresh output directory. Record the comparison while preserving the baseline. To update the reference models used here, test the new checkout locally and then update the workflow `ref` and the README link.

`native-machines` defaults to eight tables. To check all 65,536 tables and one single-bit fault per table, run the following command. Resume with `--start N` or exercise every fault with `--all-flips`. The test compares graph shortest paths with time-expanded enumeration and uses the reachable set as the induction candidate.

```bash
python3 -B tests/sweep_native.py build/kirimasim-formal-native ../kirimasim-formal-tests --stop 65536
```

For the four L1 configurations, provide a trusted kirimasim-unr checkout. Optional `--sim` replays the prefix before each native hit and then the prefix including it. Optional `--informal` checks earliest hits on the fork. [This test](tests/l1.py) passes inputs directly to the testbench generator. The UNR `analyze` reader at `3603bbb` also passed the multi-bit tests. See `tests/README.md` at that UNR revision to enable each feature.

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
| [kInduct](src/k_induction.cpp) | Initialize only the base. Require distinct states in the step. A step-only witness gives exit code 4. |
| [report](src/report.cpp) | Compute individual and overall verdicts, write JSON and return the exit code. |

The check depth is 2 to 256 samples. In `report.json`, `schema` is `kirimasim-formal/1` and `backend` is `native`. `sample` counts from 0, and `trace` holds the inputs and states up to that sample. Each cover that is not reached is marked `NOT_REACHED`, and the overall result is undecided. The table of exit codes is in the README.

## What to check next

1. Record results and cold and warm build times for the Release and ASan/UBSan jobs on GitHub Actions.
2. Reset behavior and `disable iff` remain open in P3. Define the behavior between samples and the order of observation before writing the RTL and an independent reference. Continue rejecting cases that require four-state behavior.
3. The k-induction step can now include one frame of history in state identity. Longer sequences and delayed assumptions remain open. Unbounded verdicts and certificate handling still need agreement in the shared specification.
4. For each newly accepted construct, record positive cases, nearby rejections, random differential results and a detected checker mutation. Keep new cases separate from the 317 one-bit, 100 multi-bit and 12 hierarchical runs.

So that this implementation does not inherit errors from its port source or from the translation, do not set expectations from another checker's verdicts alone; check them against the specification, an independent enumeration and replay in kirimasim. Do not bring upstream or other repositories' sources, or private regression data, into this implementation.
