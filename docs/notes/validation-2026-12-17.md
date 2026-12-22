# Native validation, 2026-12-17

[日本語](validation-2026-12-17.ja.md) · [Handoff](../../HANDOFF.md) · [Development plan](../development-plan.md)

## What passed

The checker at `28f3524` and the runner at `83e1af6` passed **32 CTest entries** in both Release and ASan/UBSan builds on macOS 27.2.1 and Ubuntu 24.04, both arm64. This includes 24 local entries and eight using [shared tests `43058a8`](https://github.com/kurochan001/kirimasim-formal-tests/tree/43058a893e97ad23bddac986e47a3037a64a9bc1). Warnings in the checker were errors. The tests below overlap and some were run on earlier commits. Their counts should be read separately.

| Comparison | Result |
|---|---|
| [Original pins](https://github.com/kurochan001/kirimasim-formal-tests/blob/43058a893e97ad23bddac986e47a3037a64a9bc1/versions.json) with native `f65afec` | 112 Python tests and ten standard suites passed. This baseline expects native vector rejections. |
| Seven scalar suites | All 317 inputs and native JSON reports matched the pinned baseline byte for byte. The reports also matched the pre-split version `ccab7a2`. |
| Native BMC and waveform replay | 317 scalar, 100 vector and 12 hierarchical runs. Checked all 1,764 witnesses over 7,230 samples and 179 mutant/control pairs with kirimasim `2772e55f`. |
| Native `ac34740` and fork `97fcdeb`, including `--vectors-both` | Both engines met all 834 expectations across eight suites, with 3,464 witnesses and 342 replay pairs. |
| Every supported depth, native `ac34740` | 84 configurations × 255 depths (2–256) gave 21,420 bounded checks and 104,938 witnesses against the shared models. |
| `guard.sv` | The control gave `STEP_SAT` at K=1 and `ALL_UNSAT` at K=2. With `ESCAPE` the base failed at sample 3. External tools validated the fork's K=2 and IC3 certificates and two traces per engine. |

The native experiments report the outcomes of solver queries. Only an initialized base failure is replayed as a k-induction counterexample. The shared `PROVEN` verdict, general SVA and the full 38 handbook exercises remain outside this result.

## Four-state machines

Each of the 65,536 transition tables describes a machine with four states and one binary input. The tests compare separate high and low registers with a single two-bit register. The shared generator also supplies a graph model to check the first hit independently.

- **Every single-bit fault.** With the control plus all 16 flips, each representation gave 1,114,112 bounded checks and 4,424,448 witnesses. Counts matched at all 256 checkpoints. Per representation there were 842,752 expected `FAILED` results, 31,488 `BOUNDED_SAFE` and 239,872 `INCONCLUSIVE`. The packed run used `05e6506`. The split run used `26ebd1e` and also checked 1,114,112 induction candidates.
- **Compatibility.** Rechecking a control and one fault per table at `ac34740` gave 131,072 bounded checks and 473,782 witnesses per representation. Both matched the scalar baseline `98e8d11` at every checkpoint.
- **k-induction.** At `ac34740` the two representations and K=1–4 gave 524,288 comparisons with the explicit graph. There were 123,232 `ALL_UNSAT`, 156,896 `STEP_SAT` and 244,160 `BASE_FAILED`.
- **One sample of history.** With the original `ap_next` from the shared generator, `28f3524` checked a control and one fault for each table in both representations. At K=3 all 262,144 comparisons matched the graph, with 153,614 `ALL_UNSAT`, 32,754 `STEP_SAT` and 75,776 `BASE_FAILED`. At K=4 we checked the first 32,768 indices and replayed all 50,096 initialized failures with kirimasim.

## Other independent checks

[Random k-induction tests](../../tests/k_induction.py) at `28f3524` checked 5,000 designs per group (seed 302). The group using history gave 1,624 base failures, 403 step-only witnesses and 2,973 cases with both checks UNSAT. For the latter the test also traversed every reachable transition. Mutations omitting previous inputs or previous register contents were detected.

At `5aeac35`, ten generators each ran 1,500 designs for each seed from 121800 through 121809 (150,000 total). They cover variable bit indices, memories, sequences, sampled values, immediate checks, triggers, instances, branching, combinational logic and temporal assumptions. Across development snapshots, 56 batches with seeds 121700–121755 checked another 168,000 scalar designs, 54,000 induction cases and 53,000 vector designs. The latter two started at seeds 121702 and 121703.

With native `ac34740`, kirimasim-unr `3603bbb` passed 488 tests with optional integrations enabled. For 4,096 sampled tables (seed 20261217), both representations agreed with a separate breadth-first search on 12,288 goals. There were 9,064 hits and 3,224 misses. The L1 comparison covered 30 goals across four plans, with 22 hits and 44 simulated prefixes.

## Replay with kirimasim 0.7.1, 2026-12-22

The published macOS build of [kirimasim 0.7.1](https://github.com/kurochan001/kirimasim/releases/tag/v0.7.1) (`e7a1e0c8ec14`) replayed the results of the checker at `1cecfc1` without a mismatch. The checker sources are unchanged since `28f3524`, and the tests and replay tool since `83e1af6`. The runs used a Release build on macOS 27.3, arm64, with shared tests `43058a8`. All 32 CTest entries also passed at `1cecfc1` in the Release and ASan/UBSan builds on the same machine.

| Test with `--sim` | Result |
|---|---|
| `tests/shared.py --verify-waves` | 317 scalar, 100 vector and 12 hierarchical runs. Checked all 1,764 witnesses over 7,230 samples and 179 mutant/control pairs. These counts equal those with `2772e55f` above. |
| `tests/replay.py` | Five BMC exports, two base failures, 40 generated waves and invalid evidence |
| `tests/sampled.py` | 40 failure traces across all 16 transitions of a two-bit signal |
| `tests/k_induction.py --shared` | The base failure of `guard.sv` with `ESCAPE` at K=3 |
| `tests/k_sweep.py`, default eight tables | All 12 base failures at K=1–4, and all 10 with `--history 3` |
| `tests/l1.py` with kirimasim-unr `c29566a` | 30 goals, 22 hits and 44 simulated prefixes |

kirimasim 0.7.1 still rejects a negated sampled value function in a consequent. In a separate probe, `!$rose(x)`, `!$fell(x)`, `!$stable(x)` and `!$changed(x)` each gave `unsupported: effectful sampled operand`. The full set of 65,536 tables, the other depths and the comparison with the fork were not repeated.

## Build measurements

The local arm64 Ubuntu builds used the [CI checker settings](../../.github/workflows/native.yml), GCC 14.2, CMake 3.28.3, Ninja, ccache 4.9.1 and Z3 5.3.3.0 from the wheel. Each configuration had its own empty cache. The repeat used `ninja -t clean` and retained the source and dependencies. Each row is one measurement under concurrent load with a 1.55 CPU quota and two build jobs. See the handoff for the subsequent [GitHub Actions timings on main](../../HANDOFF.md#ci-on-main).

| Build | Compilation and linking, empty / warm cache | CTest, empty / warm |
|---|---|---|
| Release | 450 s / 2 s | 53.90 s / 45.12 s |
| ASan + UBSan | 383 s / 1 s | 143.29 s / 151.12 s |

Both repeat builds hit 149 of 149 cacheable compilations. Separately, all 32 tests passed at `0e96540` with Z3 built from source and with slang reused from kirimasim `2772e55f`.

## Reproduction

Use a [build with shared tests enabled](../../README.md#run-the-shared-tests-with-the-native-checker-alone). Set `KIRIMASIM` to the simulator and `SAVED_RESULTS` to the output of the shared `./check.sh --all` with the original pins. The baseline and simulator are only needed by the lines using them.

```bash
native=build/kirimasim-formal-native
shared=../kirimasim-formal-tests
ctest --test-dir build --output-on-failure
python3 -B tests/shared.py "$native" "$shared" --scalar --baseline "$SAVED_RESULTS"
python3 -B tests/shared.py "$native" "$shared" --sim "$KIRIMASIM" --verify-waves
python3 -B tests/k_induction.py "$native" --count 5000 --seed 302
```

The following runs can take hours. For shorter checks, use `--depths 2..6` and reduce `--stop` to 8. The sweep scripts accept `--start` and an exclusive `--stop`.

```bash
python3 -B tests/shared.py "$native" "$shared" --depths 2..256
python3 -B tests/sweep_native.py "$native" "$shared" --stop 65536 --all-flips
python3 -B tests/sweep_native.py "$native" "$shared" --stop 65536 --all-flips --packed
python3 -B tests/k_sweep.py "$native" "$shared" --stop 65536
python3 -B tests/k_sweep.py "$native" "$shared" --history 3 --stop 65536
python3 -B tests/k_sweep.py "$native" "$shared" --history 4 --stop 32768 --sim "$KIRIMASIM"
```
