# Performance record, 2026-12-23

[日本語](performance-2026-12-23.ja.md) · [Handoff](../../HANDOFF.md) · [Development plan](../development-plan.md)

This is the reference for later work on speed. [tests/bench.py](../../tests/bench.py) runs 31 cases on seven circuits of several sizes and depths. Every run also compares the verdict and the sample of each goal with the expected ones.

## How to measure

```bash
python3 -B tests/bench.py build/kirimasim-formal-native
python3 -B tests/bench.py build/kirimasim-formal-native --against OLD_EXECUTABLE --only 'fifo|lanes'
```

One pass over all cases takes about 37 s of CPU time, and the default is three. With `--against` the two executables take turns, and `ratio` is the cost of the first divided by that of the second. `--out FILE` writes the values as JSON. `--quick` runs nine small cases once, two of them proofs. `native-bench` does this in CTest.

**Compare instructions, not seconds.** On a busy machine the same executable took up to 1.43 times as much CPU time as itself. The number of instructions differed by 1.1 % at most, except in cases below 0.3 × 10⁹. The script reads it on macOS with Python 3.13 or later. Elsewhere it uses the CPU time, so measure on an idle machine there.

| Check of the script | Result |
|---|---|
| The same executable twice | Mean ratio 0.994. Cases below 0.3 × 10⁹ instructions differ by up to 7 % |
| Without the shortcut for long bounds | `toggle @256` rises to 5.2 times |
| The first hit of a cover reported one sample late | Rejected in the first case |

## Circuits

| Name | Size | What it is for |
|---|---|---|
| `toggle` | – | The [example](../../examples/toggle.sv) at the largest depth, mostly start-up |
| `fifo WxB` | Words and bits | A circular buffer in a memory against a shift register |
| `arbiter N` | Requesters | Wide control logic, and a cover that needs eight grants |
| `lanes N` | Counters | Many goals that need only one counter each |
| `deep NxB` | Steps and bits | A failure that needs N steps |
| `pipeline SxB` | Stages and bits | Sums that are checked after a fixed delay |
| `timers NxB` | Counters and bits | Asynchronous reset and `disable iff` |

`@D` is a bounded check with D samples, and `k=K` a `--k-induct` run over three assertions. A label at the end stands for `--find-invariant` on that assertion.

## Results

Release build on macOS arm64 with 18 cores, slang `1340a98f` and Z3 5.3.3. Other programs were running. Each value is the smallest of three runs.

| Case | CPU s | 10⁹ instructions | Peak MiB |
|---|---:|---:|---:|
| `toggle @256` | 0.02 | 0.09 | 54 |
| `fifo 4x8 @8` | 0.27 | 1.96 | 39 |
| `fifo 4x8 @10` | 1.14 | 8.67 | 40 |
| `fifo 4x8 @12` | 4.25 | 30.08 | 42 |
| `fifo 4x32 @10` | 1.31 | 10.51 | 43 |
| `fifo 8x8 @10` | 2.58 | 17.47 | 43 |
| `fifo 4x8 count` | 0.32 | 3.89 | 41 |
| `fifo 16x8 count` | 1.08 | 11.57 | 46 |
| `arbiter 8 @12` | 0.81 | 6.38 | 40 |
| `arbiter 16 @12` | 0.87 | 7.96 | 41 |
| `arbiter 32 @12` | 1.70 | 16.16 | 44 |
| `arbiter 8 k=2` | 0.03 | 0.21 | 47 |
| `arbiter 32 k=2` | 0.05 | 0.39 | 48 |
| `arbiter 32 k=8` | 0.22 | 1.96 | 57 |
| `arbiter 16 one` | 0.29 | 3.72 | 42 |
| `lanes 8 @12` | 0.74 | 5.01 | 41 |
| `lanes 32 @8` | 1.78 | 11.25 | 47 |
| `lanes 64 @8` | 6.16 | 34.42 | 57 |
| `lanes 32 low3` | 0.55 | 6.75 | 47 |
| `lanes 16 @64` | 0.58 | 3.91 | 60 |
| `deep 20x8 @24` | 0.14 | 1.30 | 39 |
| `deep 40x8 @44` | 1.07 | 10.14 | 58 |
| `deep 40x32 @44` | 1.45 | 13.28 | 65 |
| `deep 60x8 @64` | 2.95 | 25.60 | 61 |
| `pipeline 4x8 @12` | 0.23 | 1.91 | 40 |
| `pipeline 8x8 @12` | 0.65 | 5.86 | 43 |
| `pipeline 8x8 @16` | 1.25 | 10.92 | 45 |
| `pipeline 8x16 @12` | 2.52 | 21.32 | 49 |
| `timers 2x8 @12` | 0.03 | 0.14 | 38 |
| `timers 32x8 @12` | 0.43 | 2.86 | 50 |
| `timers 32x8 @24` | 1.58 | 10.04 | 64 |

The memory limit and the handling of signals did not slow the checker down. Compared with the version before, 26 cases differ by at most 0.4 %. The other five have fewer than 3 × 10⁹ instructions and took 1.6 to 4.8 % more.

## What limits the speed

![The left chart shows instructions for bounded checks of fifo 4x8: 1.96 at depth 8, 8.67 at depth 10 and 30.08 at depth 12, in units of 10 to the 9. The right chart compares lanes, which has N independent counters, checked together and checked one by one: 5.1 and 3.3 for 8 at depth 12, 14.1 and 6.4 for 16 at depth 12, 11.4 and 4.0 for 32 at depth 8, 34.7 and 8.6 for 64 at depth 8.](../diagrams/performance.svg)

- **Depth.** `fifo 4x8` needs about twice as many instructions for each further sample. Checking the stored data and `count` takes nearly all of it. `--find-invariant` settles `count` for every depth in 0.3 s.
- **Unrelated goals.** All goals share one solver. The table compares `lanes` with the sum of runs that contain only one counter each. For 16 and more lanes the sum is extrapolated from twelve. In `fifo`, `arbiter` and `pipeline` one or two goals dominate, so separate solvers would gain little there.

| 10⁹ instructions | Together | Each lane alone, sum | Factor |
|---|---:|---:|---:|
| `lanes 8 @12` | 5.1 | 3.3 | 1.5 |
| `lanes 16 @12` | 14.1 | 6.4 | 2.2 |
| `lanes 32 @8` | 11.4 | 4.0 | 2.8 |
| `lanes 64 @8` | 34.7 | 8.6 | 4.0 |

- **The shortcut for long bounds depended on the load of the machine.** Its optional queries stopped after 100 ms of elapsed time. If one did not finish, the ordinary search continued, which takes far longer. The verdicts stayed correct. After this record the limit was changed from time to work. The table counts the runs of `lanes N @64` that did not finish in time, out of 18 on a machine with 18 cores. The limit was 6 s, or 25 s for 48 and more lanes with 18 runs at once.

| Version and runs at once | `lanes 32` | `lanes 48` | `lanes 64` |
|---|---:|---:|---:|
| Before, 2 at once | 0 | 0 | 18 |
| Before, 18 at once | 0 | 18 | 18 |
| After, 2 at once | 0 | 0 | 0 |
| After, 18 at once | 0 | 0 | 0 |
| 10⁹ instructions if finished | 11.6 | 22.2 | 36.1 |

  All optional queries together may do as much work as the search did for the first eight samples, or about 0.1 s of work if that is more. For `lanes 48` they needed about a twentieth of the first eight samples. Where the shortcut does not succeed, the instructions rose by 0.4 % at most.

- **Memory** is not the limit at these sizes. No case used more than 65 MiB.

The next step for speed was one solver for each group of goals that share logic. The [record of 2026-12-24](performance-2026-12-24.md) shows its effect.
