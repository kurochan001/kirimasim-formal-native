# Performance record, 2026-12-24

[日本語](performance-2026-12-24.ja.md) · [Record of 2026-12-23](performance-2026-12-23.md) · [Handoff](../../HANDOFF.md) · [Development plan](../development-plan.md)

The bounded search no longer puts all goals into one solver. It also asks its questions in another way. This record compares `877edc7` with the version after the change. The [record of 2026-12-23](performance-2026-12-23.md) explains how to measure and what the circuits are for.

**27 bounded checks took 8 s of CPU time instead of 44 s.** Most of them need 3 to 24 times fewer instructions. `pipeline` and the smallest cases stay about the same. Five of the seven proofs need 3 to 21 % fewer. The two shortest, below 0.5 × 10⁹, need 1 and 5 % more.

## What changed

![Four goals of an example. count0 and young0 read signals of queue 0 and take along the assumption env, which reads n0. count1 reads queue 1, and one reads the arbiter. The first two share logic and get solver 1. The others get solvers 2 and 3. A separate solver with all assumptions decides whether a legal path exists. If a solver finds a hit, its path is fixed and the whole design adds the values of all other signals.](../diagrams/goal-groups.svg)

| Part | How it works | Why the verdict stays exact |
|---|---|---|
| Dependencies | From each goal the checker follows updates, resets and conditions to all signals that can influence it. An assumption that shares a signal comes along with everything it reads | The remaining assumptions only limit other signals. A legal path inside and a legal path outside always fit together |
| Groups | Goals that share at least an eighth of their logic use one solver. There are at most 32 such solvers | Each solver has the dependencies of all its goals |
| Questions | A goal is assumed for one query. If it cannot occur, this stays in the solver as a fact | The fact follows from the path so far |
| Legal paths | A solver of its own has all assumptions and what they read | A sample counts only if it has a legal path in the whole design |
| Witnesses | The path of the group is fixed, and the whole design adds the other values | If the two did not fit, the checker would stop with an error |
| [Shortcut for long bounds](../../README.md#limits-and-detailed-results) | Tried for each group. One goal that needs the ordinary search no longer holds up the others | That every path goes on is shown once for all |

[cone.cpp](../../src/cone.cpp) finds the groups and [search.cpp](../../src/search.cpp) uses them.

## Results

![Instructions for eight bounded checks before and after the change, in units of 10 to the 9: fifo 4x8 @12 30.1 to 2.8, arbiter 16 @12 8.0 to 0.9, lanes 64 @8 34.1 to 4.4, deep 40x8 @44 10.1 to 1.3, timers 32x8 @24 9.9 to 1.8, pipeline 8x8 @12 5.8 to 5.3, queues 4 @10 39.0 to 1.6, queues 16 @8 87.5 to 6.0.](../diagrams/performance-groups.svg)

Release build on macOS arm64 with 18 cores, slang `1340a98f` and Z3 5.3.3. Each value is the smallest of three runs, with three measurements at once. [tests/bench.py](../../tests/bench.py) now has 34 cases. `queues N` is new: N queues with five goals each and an arbiter, connected by a reset, a stall input and the data. `lanes 128` is new as well.

| Case | Before, 10⁹ instr. | After | Factor | CPU s | Before, MiB | After |
|---|---:|---:|---:|---:|---:|---:|
| `toggle @256` | 0.09 | 0.11 | 0.8 | 0.01 | 54 | 56 |
| `fifo 4x8 @8` | 1.96 | 0.46 | 4.3 | 0.05 | 39 | 41 |
| `fifo 4x8 @10` | 8.66 | 1.16 | 7.5 | 0.13 | 40 | 42 |
| `fifo 4x8 @12` | 30.07 | 2.78 | 10.8 | 0.32 | 42 | 42 |
| `fifo 4x32 @10` | 10.50 | 1.91 | 5.5 | 0.18 | 43 | 45 |
| `fifo 8x8 @10` | 17.44 | 2.08 | 8.4 | 0.22 | 44 | 45 |
| `fifo 4x8 count` | 3.88 | 3.07 | 1.3 | 0.19 | 41 | 40 |
| `fifo 16x8 count` | 11.55 | 9.38 | 1.2 | 0.56 | 44 | 43 |
| `arbiter 8 @12` | 6.37 | 0.56 | 11.4 | 0.06 | 41 | 41 |
| `arbiter 16 @12` | 7.95 | 0.88 | 9.0 | 0.08 | 41 | 43 |
| `arbiter 32 @12` | 16.13 | 2.05 | 7.9 | 0.17 | 43 | 47 |
| `arbiter 8 k=2` | 0.21 | 0.21 | 1.0 | 0.02 | 47 | 47 |
| `arbiter 32 k=2` | 0.38 | 0.40 | 1.0 | 0.03 | 48 | 48 |
| `arbiter 32 k=8` | 1.95 | 1.54 | 1.3 | 0.13 | 55 | 56 |
| `arbiter 16 one` | 3.72 | 3.63 | 1.0 | 0.21 | 42 | 42 |
| `lanes 8 @12` | 4.99 | 0.60 | 8.3 | 0.07 | 41 | 50 |
| `lanes 32 @8` | 11.17 | 1.93 | 5.8 | 0.22 | 46 | 98 |
| `lanes 64 @8` | 34.14 | 4.42 | 7.7 | 0.50 | 56 | 129 |
| `lanes 128 @6` | 51.76 | 11.84 | 4.4 | 1.03 | 67 | 161 |
| `lanes 16 @64` | 3.88 | 1.03 | 3.8 | 0.10 | 60 | 82 |
| `lanes 32 low3` | 6.75 | 6.02 | 1.1 | 0.29 | 46 | 42 |
| `deep 20x8 @24` | 1.30 | 0.36 | 3.6 | 0.03 | 39 | 41 |
| `deep 40x8 @44` | 10.12 | 1.34 | 7.6 | 0.12 | 58 | 62 |
| `deep 40x32 @44` | 13.23 | 2.53 | 5.2 | 0.22 | 65 | 70 |
| `deep 60x8 @64` | 25.58 | 3.52 | 7.3 | 0.31 | 60 | 64 |
| `pipeline 4x8 @12` | 1.91 | 2.02 | 0.9 | 0.20 | 40 | 42 |
| `pipeline 8x8 @12` | 5.85 | 5.26 | 1.1 | 0.43 | 43 | 44 |
| `pipeline 8x8 @16` | 10.91 | 10.52 | 1.0 | 0.95 | 45 | 47 |
| `pipeline 8x16 @12` | 21.30 | 20.71 | 1.0 | 1.87 | 48 | 55 |
| `timers 2x8 @12` | 0.14 | 0.11 | 1.2 | 0.01 | 38 | 39 |
| `timers 32x8 @12` | 2.71 | 0.94 | 2.9 | 0.09 | 49 | 99 |
| `timers 32x8 @24` | 9.95 | 1.77 | 5.6 | 0.18 | 63 | 138 |
| `queues 4 @10` | 39.00 | 1.60 | 24.4 | 0.15 | 47 | 54 |
| `queues 16 @8` | 87.49 | 6.01 | 14.5 | 0.53 | 59 | 99 |

## What each part contributes

Sums over twelve cases, in 10⁹ instructions:

| Version | Sum | `lanes 64 @8` | `queues 16 @8` | `fifo 4x8 @12` |
|---|---:|---:|---:|---:|
| Before | 262 | 34.1 | 87.7 | 30.1 |
| New questions, one solver for all goals | 64 | 21.3 | 16.1 | 2.8 |
| New questions, one solver for each goal | 52 | 5.3 | 10.5 | 8.2 |
| New questions and groups | 30 | 4.5 | 6.1 | 2.8 |

Before, each question was added to the solver and removed again, and the solver lost what it had learned from it. Goals about the same logic help each other, so a solver for each goal is worse than groups.

| Choice | Measured alternatives |
|---|---|
| Share of an eighth | On 16 cases: 79 with a quarter, 56 with a fifth or a sixth, 49 with an eighth, 50 with a tenth, 51 with a fifteenth |
| A solver of its own for legal paths | A failure at sample 100 (`deep`, 16 bits) took 21 instead of 14 when a solver with goals also had to answer this |
| Z3's default solver | A solver based on SAT gave about the same sum. It was 2 to 3 times faster on some circuits and 2 to 3 times slower on others |

## Memory

More solvers need more memory. `lanes 128` went from 67 to 161 MiB. With 256 independent counters at depth 6 it is 294 instead of 107 MiB, with 7 instead of 41 s of CPU time. Without the limit of 32 solvers a prototype used 1,250 MiB there. A solver is released as soon as all its goals are decided.

## What limits the speed now

- **Depth.** `fifo 4x8` takes about 2.5 times as much for two more samples. Before it was 3.5 to 4.4 times.
- **Arithmetic on data.** In `pipeline` one sum over the data takes nearly all of the time. Neither groups nor questions change that.
- **More than 32 independent groups.** Further ones share the solvers. 256 counters took 49 × 10⁹ instructions together, but eight runs with 32 of them only 13.
