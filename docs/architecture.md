# Architecture

[日本語](architecture.ja.md) · [README](../README.md) · [Handoff](../HANDOFF.md) · [Development plan](development-plan.md)

[Overview](#overview) · [What happens in one check](#what-happens-in-one-check) · [Groups of goals](#groups-of-goals) · [Source files](#source-files) · [How the verdicts are checked](#how-the-verdicts-are-checked) · [Adding a construct](#adding-a-construct)

This page is a map for readers who are new to the source. The [reading order in the handoff](../HANDOFF.md#reading-order-of-the-implementation) lists what must hold in each file.

## Overview

![Structure of the implementation. frontend.cpp reads SystemVerilog with slang and builds the Model. encoding.cpp turns it into Z3 formulas for the four checks search, induction, k_induction and invariant. paths, witness and unknown support the results and report.cpp writes JSON. Limits and signals apply to all of them.](diagrams/architecture.svg)

The `Model` is at the center. It contains neither slang trees nor Z3 formulas, so each side can change without the other.

| Boundary | What passes | What must hold |
|---|---|---|
| slang → `Model` | Typed expressions, initial values, updates, resets, properties | Reject here what the model cannot express. Never leave an ignored construct for later stages |
| `Model` → Z3 | Signals per sample and formulas for the transition, assumptions and goals | Right-hand sides read the old values. The last enabled assignment wins |
| Check → report | Evidence per goal, samples checked, the reason for a stop | Never write an undecided goal as safe |

## What happens in one check

| Order | Function | What it does | If it stops here |
|---:|---|---|---|
| 1 | `main` | Reads the arguments | Exit code 2 |
| 2 | `readDesign` | Reads the file with slang and prints its diagnostics on errors | Exit code 2 |
| 3 | `Reader::read` | Checks the accepted subset and builds the `Model` | Exit code 2 |
| 4 | `createOutput` | Creates the output directory and starts handling signals | Exit code 2 if it exists |
| 5 | `search` and others | Adds one sample at a time and asks Z3 about the assumptions, then the goals | Reports the results so far |
| 6 | `report` and others | Decides the verdict and writes JSON | – |

A stop before step 4 leaves no output directory. A stop during step 5 keeps the results so far. The [figure in the README](../README.md#how-it-works) shows the work for each sample.

## Groups of goals

Most goals read only a part of the design. The bounded search therefore finds out what each goal depends on and gives goals with common logic a solver of their own.

![Four goals of an example. count0 and young0 read signals of queue 0 and take along the assumption env, which reads n0. count1 reads queue 1, and one reads the arbiter. The first two share logic and get solver 1. The others get solvers 2 and 3. A separate solver with all assumptions decides whether a legal path exists. If a solver finds a hit, its path is fixed and the whole design adds the values of all other signals.](diagrams/goal-groups.svg)

To add the other values, the checker takes the part that limits only other signals from the solver with all assumptions and sets all remaining inputs and first values to zero. The rest follows by computation, so a memory of thousands of words costs little if the goal does not read it. The assumptions and the goal are checked once more on the complete path.

A search in a part of the design is exact because the part has every assumption that shares a signal with it. The other assumptions only limit signals outside. The [performance record](notes/performance-2026-12-24.md) lists the rules and what they save.

The proofs ask questions of their own. Most of them need only a part of the design as well.

| Question | What it contains |
|---|---|
| Base of `--k-induct` and the short search before `--find-invariant` | The groups above |
| Step of `--k-induct` | What the assertion depends on. The other assertions come in only if a path to a failure is left without them |
| Search for an invariant | One search for each group of assertions. It starts with the registers that the failure reads and brings in others when a path needs them |
| `initiation`, `closure` and `exclusion` | The whole design, so that an error in the choice of a part cannot confirm itself. In `--find-invariant` the next values of registers that nothing in the formula reads are left out. An error there could only make a check fail |
| Paths without an end | What the assumptions depend on, and the parts of the invariant that share a signal with it |

## Two solvers of Z3

Z3 has two solvers for the same kind of formula, and no rule tells which of them is faster for a question. Most questions in the bounded search are easier for the general solver. For a large table, such as a `case` with hundreds of items, it needs much longer than the SAT solver.

A question therefore first goes to the solver that answered the last one. If it is not done after a certain amount of work, the other one gets the same amount, and then both get four times as much, until one answers or the time for the query is over. The amount counts steps of Z3 instead of time, so the load of the machine does not decide which solver answers.

An interrupted solver is never asked again, because it can have lost how the variables that it removed follow from the others. The checker keeps all formulas as they were added and gives them to a new solver. The searches for invariants and relations always use the SAT solver.

## Memories

The `Model` has a register for each word of a memory. The bounded search does not use them if it can follow the accesses instead. It compares the address of a read with those of all earlier writes and takes the data of the last one that matches. If there is none, the word still has its first value, which is a function of the address. The number of words then hardly matters.

| | A register for each word | Following the accesses |
|---|---|---|
| Used by | Proofs, the check of a complete witness, memories that are copied as a whole, reset by a loop, or read by a `disable iff` | All other memories in the bounded search, and always above 16,384 words |
| Grows with | Number of words × depth | Reads × writes × depth² |

A hit found in this way is checked with the registers, like every other. A [test](../tests/accesses.py) compares both ways on random designs.

A memory with more than 16,384 words has no registers in the `Model` at all, only its accesses. The witness is then checked by following the accesses for the whole design, and `trace` has the words that this path uses. [Another test](../tests/large_memories.py) spreads the words of a small memory over a large one and compares the results.

## Source files

| File | Role |
|---|---|
| [main.cpp](../src/main.cpp) | Arguments, order of the work, exit code |
| [frontend.cpp](../src/frontend.cpp) | Builds the `Model` from the slang tree. Most rejections are decided here |
| [hierarchy.cpp](../src/hierarchy.cpp) | Instances and arrays of them, `bind`, port connections, `generate`, names relative to the top. Follows each clock back to an input, once for each value of the inputs that select clocks and for each source of a circuit that switches between clocks |
| [sequence.cpp](../src/sequence.cpp) | Expands sequences into all their ways to match, each a list of conditions with sample numbers |
| [automaton.cpp](../src/automaton.cpp) | Turns sequences without an upper bound into automata with one state per sample, combines them, and finds the sample at which one can no longer match |
| [property.cpp](../src/property.cpp) | Turns properties into clauses, each with a condition and the ways to satisfy it |
| [memory.cpp](../src/memory.cpp) | Turns memory accesses into a selection and an update of each word |
| [range.cpp](../src/range.cpp) | Works out which values an index can take and which bits a selection can touch |
| [nets.cpp](../src/nets.cpp) | Collects the drivers of every signal and finds the `inout` ports that the design drives, the nets that can be Z and those that several drivers share |
| [bits.cpp](../src/bits.cpp) | Keeps the value of each bit of a combinational signal while its assignments are read |
| [place.cpp](../src/place.cpp) | Remembers the place in the source that is being read, for the message of a rejection |
| [dependencies.cpp](../src/dependencies.cpp), [xvalues.cpp](../src/xvalues.cpp) | Finds constants and the signals behind a reset, and follows which registers can still be X |
| [cycles.cpp](../src/cycles.cpp) | Finds combinational loops. Where signals depend on each other only through different bits, it gives each group of bits a definition of its own. Also finds out whether a bit without a driver can matter |
| [reset.cpp](../src/reset.cpp) | Checks a reset that needs several signals at once and turns it into products of levels |
| [late.cpp](../src/late.cpp) | Works out what a process at a clock from a register reads, in simulation and with a balanced clock tree |
| [model.hpp](../src/model.hpp) | Types of the `Model`: expressions, updates, resets, properties, results |
| [encoding.cpp](../src/encoding.cpp), [moment.cpp](../src/moment.cpp) | Turn the `Model` into Z3 formulas for each sample, and for the moments in which signals change |
| [cone.cpp](../src/cone.cpp) | Finds what each goal depends on and divides the goals into groups |
| [search.cpp](../src/search.cpp) | The bounded check with a solver for each group, and its shortcut for depths of 32 or more |
| [induction.cpp](../src/induction.cpp) | The three checks of an invariant, and the parser for `--invariant` |
| [k_induction.cpp](../src/k_induction.cpp) | The step of k-induction. The base uses `search` |
| [helper.cpp](../src/helper.cpp), [text.cpp](../src/text.cpp) | Add registers for what an attempt has to remember in a proof, and write their next values as SystemVerilog. With several clocks, both edges of one or properties at gated clocks or at clocks from registers, turn the design into one in which every register and property follows the samples. Add the time to the next edge for clocks with a period |
| [invariant.cpp](../src/invariant.cpp) | The overall flow of the search for an invariant |
| [relations.cpp](../src/relations.cpp) | Guesses relations between registers from random paths |
| [pdr.cpp](../src/pdr.cpp) | Searches for clauses over single bits (PDR) |
| [paths.cpp](../src/paths.cpp) | Looks for a path that satisfies the assumptions forever |
| [witness.cpp](../src/witness.cpp), [unknown.cpp](../src/unknown.cpp) | Remove needless reset pulses from the evidence, tell where a `$finish` ends its simulation and check whether unknown values affect it |
| [budget.cpp](../src/budget.cpp), [queries.hpp](../src/queries.hpp), [solver.hpp](../src/solver.hpp), [watchdog.hpp](../src/watchdog.hpp), [signals.cpp](../src/signals.cpp) | Time, memory and signals |
| [report.cpp](../src/report.cpp) | Decides the verdict and writes JSON and `.smt2` files |
| [tools/replay.py](../tools/replay.py) | Turns a counterexample into waveforms and replays it in kirimasim |
| [tools/native_calls.py](../tools/native_calls.py) | Writes and compiles C functions that return the values of the evidence, for the replay |

## How the verdicts are checked

An error in the checker hides errors in the design. Expected results never come from the implementation but from another method.

| Method | Compared with | Reading SV | Formulas | Solver | Main tests |
|---|---|---|---|---|---|
| Random differential tests | An enumeration written in Python from the specification | Yes | Yes | Yes | `native-random-diff`, `native-vector-diff`, `native-cones`, `native-random-induction` |
| Shared tests | An independent reference model | Yes | Yes | Yes | `native-shared`, `native-machines` |
| The 38 handbook exercises | The handbook's expectations and the fork (svlang and CaDiCaL) | Yes | Yes | Yes | `tests/handbook.py` |
| Replay of counterexamples | Four-state simulation in kirimasim | Partly | Yes | Yes | `native-replay`, `--sim` |
| Repeating the queries | Another SMT solver | – | – | Yes | `--smt yices-smt2` |
| Rejection tests | A list of unsupported constructs | Yes | – | – | `native-smoke` and others |

Replay covers the reading only "partly" because kirimasim uses the same slang. It cannot reveal an error in slang itself. Only counterexamples and hits can be replayed, so `BOUNDED_SAFE` relies on the first three rows.

The tests themselves are tried with deliberate errors in the checker. If one goes unnoticed, the test is what needs fixing. The numbers are in the [validation record](notes/validation-2026-12-17.md) and the [development plan](development-plan.md).

`--find-invariant` does not trust its own search either.

| Stage | If it is wrong |
|---|---|
| Guessing relations, searching with PDR | A wrong candidate fails the next stage |
| Three checks in a new solver | Only what passes here is reported |
| A path to a failure | Reported as `FAILED` only if the bounded search finds it too |
| Looking for a path without an end | A proof that is empty because the assumptions contradict each other becomes `INCONSISTENT` |

## Adding a construct

| Order | What to do | Why |
|---:|---|---|
| 1 | Read the standard and decide which neighboring constructs stay rejected | A wrong verdict for accepted input is the worst kind of bug |
| 2 | Add the construct to the generator and the enumeration of the random tests | Extend the means of checking before the accepted subset |
| 3 | Accept it in `frontend.cpp`, and extend the `Model` and `encoding.cpp` if needed | |
| 4 | Add accepted examples, rejected examples and the replay of a counterexample to the tests | |
| 5 | Insert deliberate errors and confirm that the tests find them | Reveals tests that check nothing |
| 6 | Update the [list of supported syntax](supported-syntax.md) in both languages | |

The [handoff](../HANDOFF.md#what-to-reproduce-before-a-change) has the steps for a local check and the [development plan](development-plan.md#1-role-and-principles) the policy.
