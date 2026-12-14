# kirimasim-formal-native development handoff

[日本語](HANDOFF.ja.md) · [README](README.md) · [Development plan](docs/development-plan.md)

2026-12-13. The implementation baseline is `f65afec`, and the shared specification is [0.2 (Japanese)](https://github.com/kurochan001/kirimasim-formal-tests/blob/main/docs/spec.ja.md).

**Current state.** Bounded model checking (BMC) of single-clock, one-bit control circuits works. The design is elaborated with the same C++ slang as kirimasim, and independently built check formulas are passed to Z3. For the next stage, P2, the proposal is to start with a width-2 counter and implement bit-vector arithmetic and reading counterexamples back.

**Next work.** Follow the order of the [development plan](docs/development-plan.md). P1.1 (closing gaps in input checking) was finished in [PR #1](https://github.com/kurochan001/kirimasim-formal-native/pull/1). Next come P1.2 (CI and build checks), P1.3 (reporting time budgets and why goals were not reached) and P4a (induction within the one-bit scope); the last two answer kirimasim-unr requests N1 and N2. The milestones and acceptance criteria for multi-bit support (P2) have been rewritten in section 4 of the plan. "Recommended order and acceptance criteria for P2" below is the draft they came from. The reasons are in the [review record of 2026-12-13](docs/notes/review-2026-12-13.md).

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

There are two CTest tests. `native-smoke` checks 57 items: the original 23, plus 7 inputs that must stop, 4 constantly false expressions and 23 unsupported inputs. `native-random-diff` compares the verdicts and counterexamples of 300 random designs with an exhaustive enumeration written from the specification. The example gives `BOUNDED_SAFE`, and `cp_high` can be reached at sample 0 because the initial state is free. Use a separate build directory when you change where the dependencies come from or the ABI. On macOS (arm64, Apple clang 21), the build, CTest and the 42 runs of the shared tests have also been confirmed with the `build-macos` configuration, which fetches slang at its pinned commit and takes Z3 from the wheel. The steps are in the README; for the shared tests, set `NATIVE` to this executable. The standalone configuration has been confirmed up to the CMake configure step; a rebuild of all dependencies, Z3 included, has not been confirmed.

## Reading order of the implementation

The [main implementation](src/main.cpp) can be followed in the order below. The dependencies and build conditions are in [CMakeLists.txt](CMakeLists.txt), and examples of counterexamples and rejection conditions are in [tests/smoke.py](tests/smoke.py). The [diagram in the README](README.md#how-it-works) shows the processing flow and the functions behind each step.

| Entry point | What must hold |
|---|---|
| `main` → `Model::read` | Settles a single top with slang and checks types, clocks, drivers and check targets. An unsupported assumption or property is never dropped silently. Signals are looked up by name only among the declarations in the top's own body. |
| `value`, `eval` | For now, creates a Z3 Bool for each signal name and sample. An uninitialized state is free. X/Z literals are rejected. |
| `lower`, `transition` | Every right-hand side reads the value before the update. Guarded assignments are combined in source order, and a state that is not assigned keeps its value. Drivers from more than one process are rejected. |
| `property`, `holds` | Same-cycle and next-cycle implication are kept apart. `$past(x)` is allowed only in the consequent of a next-cycle implication, and no past is created for sample 0. |
| `run`, `trace` | Checks at each sample that the assumptions can be satisfied, and queries each goal on its own. An early counterexample is kept even when the legal paths end later. |

The check depth is 2 to 256 samples. In `report.json`, `schema` is `kirimasim-formal/1` and `backend` is `native`. `sample` counts from 0, and `trace` holds the inputs and states up to that sample. Each cover that is not reached is marked `NOT_REACHED`, and the overall result is undecided. The table of exit codes is in the README.

## Recommended order and acceptance criteria for P2

1. **Settle the types and the output format first.** A type carries the width, the signedness and the left and right indices of its declaration, and slang's implicit conversions are kept. Make the boundary between Bool and a width-1 BitVec explicit. Agree on the JSON form of multi-bit values with the owners of the shared tests, and confirm that the existing scalar 0 and 1 can still be read.
2. **Pass the smallest arithmetic tests.** With a width-2 adder, check all 16 input pairs and the overflow. With a synchronous counter, compare reset, hold, the wrap from 3 to 0 and the first violation in a faulty implementation with independent expectations. Then add comparison, sign extension and fixed part-selects, in that order.
3. **Extend to FIFO control.** With FIFOs of 1 and 3 entries, check the occupancy count, empty and full, simultaneous requests and a second reset. Test selects with a nonzero lower bound or an ascending range, and the priority of partial writes, separately. Data arrays and unbounded proofs come later.
4. **Check for regressions.** Keep the existing 23 items, and confirm with the [shared tests](https://github.com/kurochan001/kirimasim-formal-tests) that the verdicts of the existing 42 runs do not change. When tests are added, report the existing ones and the added ones separately.

So that this implementation does not inherit errors from its port source or from the translation, do not set expectations from another checker's verdicts alone; check them against the specification, an independent enumeration and replay in kirimasim. Do not bring upstream or other repositories' sources, or private regression data, into this implementation.
