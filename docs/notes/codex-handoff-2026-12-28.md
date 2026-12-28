# Handoff for Codex, 2026-12-28

[日本語](codex-handoff-2026-12-28.ja.md) · [README](../../README.md) · [Development plan](../development-plan.md) · [Handoff](../../HANDOFF.md)

Written on 2026-12-28 at the maintainer's request by a Claude Code session (Claude Opus 5.6) that worked on this repository up to pull request #89. It describes the state at `fc30c96`. The [handoff](../../HANDOFF.md) has the full list of changes, tests and rules for each source file. Read it first. This note adds what is open right now.

## State

- Pull requests #82 to #89 were merged on 2026-12-28. No pull request of this session is open, and no work is left uncommitted.
- **CI has not checked #88 and #89 yet.** The first of their runs had waited for 90 minutes without starting. The maintainer asked to bring the work to `main` for this handoff, so both were merged without a result. All earlier pull requests from #82 on passed both CI jobs before their merge.
- The sources of `fc30c96` are those of `ba30b6e`, which was checked on macOS arm64 as follows.

| Check | Result |
|---|---|
| CTest, Release | 94 of 94 passed at `3a3a183`. The changed test passed again at `ba30b6e` |
| CTest, ASan + UBSan | The same |
| `g++-16` with `-Werror`, once with `-O3` and once with the sanitizers | No warning in 33 files. CI uses GCC 14, which can still find more |
| 38 handbook exercises with replay, the fork and the proofs | All as expected, the same as before #88 |
| Longer random runs with seeds from 7100 | 194 of 324 jobs had finished without a failure when the session stopped them. The others have no result |

## First steps

1. Run `git fetch` and look at the newest run of "Native regression" on `main`. It is the first one with the code of #88 and #89.
2. If it fails to compile, the cause is probably a difference between GCC 14 and the compilers above. #88 changed `src/queries.hpp`, `src/solver.hpp` and their users, #89 only `src/hierarchy.cpp`.
3. If a test fails, look first whether a time limit was reached. On a busy machine a verdict can become `INCONCLUSIVE`. Run the test alone before you suspect the checker.
4. Take the next topic from the list below together with the maintainer.

## What changed last

| Pull request | Change | Where to look |
|---|---|---|
| [#86](https://github.com/kurochan001/kirimasim-formal-native/pull/86) | `--find-invariant` only looks at the registers that a proof needs | `src/pdr.cpp`, `Encoder::neededSteps` |
| [#87](https://github.com/kurochan001/kirimasim-formal-native/pull/87) | Paths through thousands of assignments, in a thread with a large stack | `src/main.cpp` |
| [#88](https://github.com/kurochan001/kirimasim-formal-native/pull/88) | [Two solvers of Z3](../architecture.md#two-solvers-of-z3) in turns for hard questions | `src/queries.hpp`, `src/solver.hpp` |
| [#89](https://github.com/kurochan001/kirimasim-formal-native/pull/89) | Any number of gates behind a clock that stops for some value of a `--stable` signal | `ClockTree::isStopped` in `src/hierarchy.cpp` |

Three facts about Z3 5.3.3 cost the most time in #88. Wrong witnesses came from the first two.

- After a check, `solver.assertions()` of the general solver returns formulas from which variables are gone. A path taken from them can lack values. So the checker keeps the formulas itself.
- A solver that was interrupted by a limit can answer the next question with a wrong path. So it is never asked again.
- An interrupted SAT solver can later throw `operator ... not supported`. The same rule covers this.

## Known limits of the last changes

- With a table of 3,000 rows whose result goes into a register that is also the next address, `--find-invariant` can stay `INCONCLUSIVE` after 40 s.
- A question that the general solver answered just before the time limit can now run out of time, because the other solver gets a share. A larger `--query-timeout-ms` solves it.
- If a machine is very slow, `native-invariants` can find other invariants than usual, because the time for relations between registers runs out. The test accepts both forms.

## Candidates for the next topic

No decision has been made about these. The survey of 2,493 public modules hardly helps with the choice any more, because only 54 are still rejected and most of them for reasons outside the checker.

| Topic | What is known |
|---|---|
| Processes with both set and reset | Still rejected. The levels alone do not decide the value: if a reset ends while the set is active, no event starts the process, so the register stays 0 in simulation until the next clock edge. The model needs the order of the changes between two samples. This is an analysis on paper and has not been tried |
| Resets that need two registers at once | Still rejected in `asyncReset`, `registerResets` and `src/reset.cpp` |
| Latches that store words, such as a register file made of latches | A latch that data opens can have any value while it is closed, so a check can report a failure that the design does not have. `if (!clk && we)` is rejected. An exact model needs a state for each latch. One of the public designs has such a file |
| Speed of proofs and of hard single goals | See the end of [P6](../development-plan.md#p6-performance-portability-resource-limits-distribution-audit) |
| Agreement on shared specification 0.3 and on the new report entries | Needs the maintainer and the other repositories. The [handoff](../../HANDOFF.md#2-check-compatibility-and-integration) lists the entries |
| Liveness, such as `s_eventually` | Section 9 of the plan leaves it out. Ask the maintainer before starting |

## How this session worked

- **Branches.** One branch and one pull request for each topic, merged after both CI jobs passed and then deleted. The maintainer approved each merge, or all of them for a period that ended on 2026-12-28. Ask again for new work.
- **Texts.** Commit messages in English with the trailer `Assisted-by: <tool>:<model>`, pull requests in Japanese, documents in both languages with the same structure. The maintainer reads Japanese and prefers short answers.
- **Other work here.** Other sessions push to this repository. Leave `fix/fail-closed-inputs` and `docs/kirima-meta-17-repositories` alone, and run `git fetch` before planning and before each commit.
- **Compiling with GCC.** Clang accepts more than the GCC 14 of CI. Before each push compile all files with a local GCC, `-Werror` and `-fno-range-for-ext-temps`, both with `-O3 -DNDEBUG` and with the flags of the sanitizer job. The library of GCC 14 lacks `append_range`, `insert_range`, `assign_range`, `from_range` and `flat_map`. It also warns about `vector = {x}` for plain structures and about a local `std::optional` made with `?:`.
- **Tests that prove something.** New tests ran with the version before as well, to see them fail there. Deliberate errors in the new code showed whether the test finds them, and a reference that shares no code with the checker gave the expected results.
- **Wrong verdicts.** Compare with four-state simulation. With two states a block with an event list may not run at time 0, which looks like an error of the checker.
- **Scripts.** The original workspace has an untracked `build-handoff-20261228/` directory with the scripts for these checks and a description of the local setup.
- **Public designs.** They serve for measurements only. Do not copy their sources or name them in this repository.
