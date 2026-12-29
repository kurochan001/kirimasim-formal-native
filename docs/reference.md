# Reference

[日本語](reference.ja.md) · [README](../README.md) · [Supported syntax](supported-syntax.md) · [Glossary](glossary.md) · [FAQ](faq.md)

[Command forms](#command-forms) · [Options](#options) · [Exit codes](#exit-codes) · [Files in the output directory](#files-in-the-output-directory) · [report.json](#reportjson) · [induction.json](#inductionjson) · [k-induction.json](#k-inductionjson) · [invariant.json](#invariantjson) · [Shared entries](#shared-entries) · [Use in scripts and CI](#use-in-scripts-and-ci)

This page lists the arguments of the command and the entries of its JSON files. The [README](../README.md#running) explains how to use them and the [guide to proofs](unbounded-proofs.md) which check to choose.

## Command forms

Put these arguments after `kirimasim-formal-native`.

| Arguments | Check | Result file |
|---|---|---|
| `TOP DEPTH SOURCE.sv NEW_DIR` | Bounded check | `report.json` |
| `--k-induct LABEL TOP K SOURCE.sv NEW_DIR` | k-induction | `k-induction.json` |
| `--find-invariant LABEL TOP SOURCE.sv NEW_DIR` | Search for an invariant | `invariant.json` |
| `--induct LABEL TOP SOURCE.sv NEW_DIR` | Check of your own candidate | `induction.json` |
| `--help`, `--version` | Usage, versions | None |

| Argument | Value |
|---|---|
| `TOP` | The name of the top module |
| `DEPTH` | The number of samples, 2 to 256 |
| `K` | The number of successful observations in a row that the step assumes, 1 to 255 |
| `SOURCE.sv` | The file to check. Exactly one |
| `NEW_DIR` | The output directory. It must not exist yet, but its parent must |
| `LABEL` | The name of a property, relative to the top, such as `u.ap_x` inside a child |

## Options

| Option | Value | Default | Checks | Effect |
|---|---|---|---|---|
| `--profile` | None | Off | Bounded | Measures search time and solver work per goal. Enables `--details` |
| `--details` | None | Off | Bounded | Adds reasons, limits, the signal table and versions to `report.json` |
| `--check-assumption` | Label | None | All | Checks an immediate or concurrent `assume` as an assertion. Its condition no longer constrains any goal, even at the same sample. Use the full relative label, including any instance indices |
| `--check-assumptions-below-top` | None | Off | All | Applies the same change to every `assume` in descendant instances. Top-level generate scopes and named blocks belong to the top. `restrict` and checks in `initial` blocks are unchanged |
| `--keep-assumption` | Label | None | With `--check-assumptions-below-top` | Keeps the named descendant assumption as a constraint. Use this for an external interface contract or a first-sample constraint. A label cannot be both kept and checked |
| `--goals` | `cover` or `assert` | Both | Bounded | Selects goals by kind and keeps the assumptions. Omissions follow the same rules as `--skip` and appear in `skipped`. You can also use `--skip`. Leaving no goals or combining `cover` with `--antecedents` is an input error |
| `--skip` | Label | None | All | Leaves out the `assert` or `cover` with this label, for example one that the checker does not support. Repeat the option for several of them. The report lists them in `skipped`, and the verdict does not cover them. Assumptions, checks in `initial` blocks and assertions that can change the design, such as `assert (a) else q <= 0;`, cannot be left out. The source stays as it is, so a replay still runs them |
| `--free` | Signal | None | All | Gives this signal any value at every sample, like an input. For signals that have no driver on purpose. Without the option such a signal is an error. Give the name as the message `undriven signal: u.pick` does. It can also stand for single bits, such as `w[7:5]`, or for one element of an array. Repeat the option for several signals. The report lists them in `free`. See [FAQ Q41](faq.md#q41-how-do-i-check-something-for-any-entry-or-any-value) |
| `--stable` | Signal | None | All | Lets this input of the top, or this [signal inside the design](faq.md#hold-a-signal-inside-the-design), keep one value for the whole run. The check covers all of its values. What drives the signal has no influence. Such a signal can select a clock. Give the path, such as `u_cfg.mode`, or `bus.sel` for a port of an interface. An unpacked array, a clock or a net with several drivers cannot be named. Repeat the option for several signals. The report lists them in `stable`. See [FAQ Q43](faq.md#q43-how-does-the-checker-treat-a-clock-that-a-multiplexer-selects) |
| `--period` | `CLOCK=N` or `CLOCK=N@M` | None | All except Candidate | Gives the period N of a clock, from 1 to 1000000 in any unit, and with M the time of a rising edge, below N. Repeat the option for at least two clocks. Without M every distance between the clocks is checked. The report lists the periods in `periods`. See [FAQ Q44](faq.md#q44-how-do-i-give-the-checker-the-periods-of-the-clocks) |
| `--antecedents` | None | Off | Bounded | Also checks whether the antecedent of each assertion can hold. Turns on `--details`. One clock only, and no property at a gated one |
| `--query-timeout-ms` | 1 to 2147483647 | 3000 | All | Limit for one solver query in milliseconds |
| `--total-timeout-s` | 1 to 2147483647 | None | All | Limit from startup in seconds |
| `--memory-limit-mb` | 1 to 2147483647 | None | All | Limit for what Z3 allocates in MiB |
| `--k-induct` | Label | – | k-induction | Repeat it to check several assertions together |
| `--find-invariant` | Label | – | Search for an invariant | Repeat it to find one invariant for several assertions |
| `--induct` | Label | – | Candidate | Selects one `assert` or `cover` |
| `--invariant` | Expression | The negated goal | Candidate | A candidate that reads registers only |

- Options can stand anywhere. Both `--total-timeout-s 60` and `--total-timeout-s=60` work.
- After `--`, words that start with `-` are positional arguments too.
- In a bounded check each limit also turns on `--details`. The JSON files of the other checks always hold the details.
- An option can be repeated only to give another label to `--k-induct`, `--find-invariant`, `--check-assumption`, `--keep-assumption` or `--skip`, another signal to `--free` or `--stable`, or the period of another clock to `--period`.
- `--k-induct` and `--find-invariant` add every converted assumption to the proof targets, counting a label only once. For `--induct` the only assumption you can convert is its single target. Checking assumptions is incompatible with `--goals cover` and skipping a converted assumption is an input error.

## Exit codes

| Exit code | Bounded check | `--k-induct` | `--find-invariant` | `--induct` |
|---:|---|---|---|---|
| 0 | `BOUNDED_SAFE`, `COVERED` | `ALL_UNSAT` | `INVARIANT_FOUND` | `ALL_UNSAT` |
| 1 | `FAILED` | `BASE_FAILED` | `FAILED` | `CANDIDATE_REJECTED` |
| 2 | `INCONSISTENT` | `INCONSISTENT` | `INCONSISTENT` | `INCONSISTENT` |
| 4 | `INCONCLUSIVE` | `STEP_SAT`, `INCONCLUSIVE` | `INCONCLUSIVE` | `INCONCLUSIVE` |

Every check can also end without a verdict of its own.

| End | Meaning | Output directory |
|---|---|---|
| Exit code 2 with `invalid or unsupported: …` | A problem with the arguments, the input file or its syntax. A problem in the source ends with its place, such as `(fifo.sv:24:17)` | Not created |
| Exit code 3 with `error: …` | A problem at run time, such as a failed write | May remain |
| A signal | Stopped from outside. The report keeps the results so far ([Q31](faq.md#q31-what-is-left-if-i-stop-a-run-or-it-runs-out-of-memory)) | Holds a report |

The verdict also goes to standard output as one line.

## Files in the output directory

| File | Written | Contents |
|---|---|---|
| `report.json`, `k-induction.json`, `invariant.json`, `induction.json` | One per check | Verdict and evidence. It gets this name once it is complete |
| `initiation.smt2`, `closure.smt2`, `exclusion-0.smt2`, … | When `--find-invariant` has checked an invariant | The queries of the three checks, with one `exclusion` per assertion |
| `continuation.smt2` | When a proof showed that every legal state has a legal successor | The query that looks for a state without one |
| `*.part` | When the process was killed while writing | Incomplete. Do not use it |

Another solver agrees if it answers `unsat` to every `.smt2` file.

## report.json

The `schema` is `kirimasim-formal/1`. Entries marked "details" appear when you use an option such as `--details`, `--goals` or `--check-assumption`.

| Entry | Present | Meaning |
|---|---|---|
| `schema`, `backend` | Always | Name of the format and `native` |
| `top`, `depth` | Always | Values of the arguments |
| `assumptions` | Always | Names of the `assume`s in use |
| `checked_assumptions` | With converted assumptions | Labels of the original `assume` statements checked as assertions. They appear as `assert` in `properties` and are absent from `assumptions`. The proof files also list the converted labels |
| `unlabelled` | With assertions that have no label | Their place in the source for each name, such as `"_assert_1": "fifo.sv:24:3"`. The other result files have this entry too |
| `combinational` | With immediate checks in combinational blocks | Labels of these checks, assumptions included. They count [at every sample](faq.md#q51-how-does-the-checker-treat-assertions-in-always_comb-and-designs-without-a-clock). The other result files have this entry too |
| `imported` | If the design can call [C functions](faq.md#q48-how-does-the-checker-treat-c-functions-that-a-design-calls) | The declaration of each function under its name in C, such as `"ram": "int ram(input int i)"`. The checker did not read their code. The other result files have this entry too |
| `incomplete` | If an `always_comb` does not assign a signal on every path | The place of the block for each such signal, such as `"rdata": "read_port.sv:3:3"`. On the other paths the signal [keeps its value](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path). The other result files have this entry too |
| `skipped` | When `--skip` or `--goals` leaves out goals | Labels of the assertions and covers that were left out. No verdict in the file covers them |
| `free` | With `--free` | Signals or bits without a driver that can have any value. If one of them only lacks its driver by mistake, the verdict is about another design |
| `stable` | With `--stable` | Signals that keep one value for the whole run. The verdict covers each value, but no run in which one of them changes. For a signal inside the design it also covers values that the design never gives it |
| `periods` | With `--period` | Objects with `clock`, `period` and, if it was given, `phase`. The verdict covers only runs in which the clocks keep exactly this ratio |
| `properties` | Always | One result per goal, see the next table |
| `status` | Always | Overall verdict |
| `first_illegal` | With `INCONSISTENT` | First sample without a legal path |
| `signals`, `clock`, `clocks`, `arrays`, `interfaces`, `large_memories` | If a signal is wider than one bit, with several clocks, or details | [Signal table](#signal-table-limits-and-versions) |
| `delays` | If the design has delays | `ignored`. See [FAQ Q39](faq.md#q39-how-does-the-checker-treat-delays-such-as-q--1-d) |
| `budget`, `versions` | Details | [Limits and versions](#signal-table-limits-and-versions) |
| `profile` | With `--profile` | Measurements for the main search and the optional antecedent search, kept separate |
| `stop_reason` | If the search stopped early (details), or after a signal | [Reason](#reasons) |

Elements of `properties`:

| Entry | Present | Meaning |
|---|---|---|
| `id`, `kind` | Always | Name, and `assert` or `cover` |
| `status` | Always | `BOUNDED_SAFE`, `FAILED` or `INCONCLUSIVE` for an `assert`. `COVERED`, `NOT_REACHED` or `INCONCLUSIVE` for a `cover` |
| `sample` | With evidence | Sample of the failure or hit |
| `trace` | With evidence | Inputs and states from sample 0 to `sample`. `reset_pulses`, `unknown_reads`, `may_be_canceled` and `simulation_ends` can stand beside it |
| `reason` | Details | [Reason](#reasons) |
| `checked_samples` | Details | Number of samples checked from the start. With evidence it is `sample + 1` |
| `antecedent` | With `--antecedents`, for an implication or an immediate `assert` | Result for the antecedent. `status` is `REACHED`, `NOT_REACHED` or `INCONCLUSIVE`. `sample` is where the antecedent holds and `completion_sample` is the last sample of the consequent |

The overall `status` is the first row that applies.

| Order | Condition | `status` |
|---:|---|---|
| 1 | No path satisfies the assumptions any more | `INCONSISTENT` |
| 2 | An `assert` failed | `FAILED` |
| 3 | A goal is undecided or a `cover` was not reached | `INCONCLUSIVE` |
| 4 | There is an `assert` | `BOUNDED_SAFE` |
| 5 | Only `cover`s, all reached | `COVERED` |

### Measuring individual goals

With `--profile`, look up a label under `profile.properties.goals`. With `--antecedents`, see also `profile.antecedents.goals`. Each pass charges path feasibility, extending a group of goals by another sample and shortcuts for long bounds to `shared`.

| Entry | Meaning |
| --- | --- |
| `elapsed_us` | Wall time in microseconds spent on the goal, including witness construction |
| `solver_us` | Part of that time spent preparing and running solver attempts, including retries |
| `queries`, `attempts` | Logical solver questions and actual attempts, including retries |
| `rlimit_count` | Sum of increases in Z3's resource counter during the attempts. This measures work independently of the clock |
| `slowest_sample`, `longest_us` | Most expensive sample of this goal and its duration. Omitted for unvisited goals and `shared` |

Read verdicts and hit samples from `properties`. Unvisited goals have zero counters. Parsing and partitioning are outside these totals. Later goals can benefit from what a solver learned on earlier goals in the group. Measuring costs time and can change which queries finish near a deadline.

The [benchmark](../tests/bench.py) also accepts `--profile`. It runs just the bounded cases, checks verdicts and first hit samples, then prints the goal with the largest `rlimit_count`. For each executable, `--out` saves the complete `profile` of the run with the fewest instructions or, when unavailable, the least CPU time.

```bash
python3 -B tests/bench.py build/kirimasim-formal-native --quick --profile --out work.json
```

## induction.json

The `schema` is `kirimasim-formal/induction/1`. This file and the next two also hold `backend`, `top`, `assumptions`, `checked_assumptions`, `imported`, `incomplete`, `skipped`, `free`, `stable`, `periods`, `status`, `first_illegal`, `signals`, `budget` and `versions` with the same meaning as in `report.json`. The tables leave them out.

| Entry | Meaning |
|---|---|
| `target` | `id` and `kind` of the selected goal |
| `invariant` | The candidate that was checked |
| `checks.initiation` | Search for an initial state outside the candidate |
| `checks.closure` | Search for one step from a state inside the candidate to a state outside |
| `checks.exclusion` | Search for a state inside the candidate where the goal holds |
| `legal_paths` | Evidence for a [path without an end](#paths-without-an-end) once all three are `UNSAT` |

The `status` of each check is `UNSAT`, `SAT` or `INCONCLUSIVE`. `SAT` comes with a list of states in `frames` and `INCONCLUSIVE` with a `reason`.

## k-induction.json

The `schema` is `kirimasim-formal/k-induction/1`.

| Entry | Meaning |
|---|---|
| `k` | The argument K |
| `first_sample` | The first sample that is checked. It is D if the longest assertion spans D+1 samples |
| `simple_path` | Always `true`. Paths that visit a state twice are excluded |
| `step_history_samples` | How many earlier samples the step also reads, 0 if every assertion looks at one sample |
| `target`, `checks` | Name and results for a single label |
| `targets[].id`, `targets[].checks` | Name and results of each assertion for several labels |
| `helpers` | The [registers that the proof adds](#registers-that-a-proof-adds), if any. The `frames` of a step hold their values too |
| `checks.base` | The check from the initial states. `status` and `checked_samples`, with `sample` and `frames` for `SAT` |
| `checks.step` | The check from any state, with `frames` for `SAT` |
| `legal_paths` | Evidence for a [path without an end](#paths-without-an-end) once the base and all steps are `UNSAT` |

## invariant.json

The `schema` is `kirimasim-formal/invariant/1`.

| Entry | Meaning |
|---|---|
| `helpers` | The [registers that the proof adds](#registers-that-a-proof-adds), if any. `invariant` can read them |
| `depth` | Number of samples that the bounded search covered |
| `targets[].id` | Name of the assertion |
| `targets[].checks.base` | Result of the bounded search. With `SAT`, `sample` and `frames` are a real counterexample |
| `targets[].checks.exclusion` | Whether the invariant rules out a failure of this assertion |
| `search.status` | `INVARIANT` (found), `PATH` (a path to a failure was found) or `INCONCLUSIVE` |
| `search.frames`, `search.queries` | Number of levels searched and of queries, as a hint about cost |
| `invariant` | List of clauses. The invariant is all of them joined by `&&`. An empty list holds in every state. A bit is named by its declared indices, as in `q[3]` or `q[1][3]`. In a structure it counts from the right, so that `s[0]` is the last bit of the last member |
| `checks.initiation`, `checks.closure` | Whether the invariant holds initially and every step keeps it |
| `legal_paths` | Evidence for a [path without an end](#paths-without-an-end) once all checks pass |

A `formula` inside `checks` names the matching `.smt2` file.

## Registers that a proof adds

`helpers` in the last two files lists registers that [remember what an attempt has seen](unbounded-proofs.md#assumptions-and-assertions-that-need-a-memory). They all start at 0.

| Entry | Meaning |
|---|---|
| `name`, `width`, `signed` | A name that the design does not use, made from the label, and the type |
| `label` | The assumption or assertion that needs the register |
| `clock` | With several clocks or a gated one, the clock at whose edges the register changes. If both edges of `clk` are in use, it is `posedge clk` or `negedge clk`, and `clk` for a register that changes at both |
| `next` | The value after each edge of this clock as a SystemVerilog expression. It is missing if the expression would be very long, reads an X literal or outside a declared range, depends on the order of two processes, or needs the new value of a register |
| `reset` | A condition that clears the register at once, also between two edges |

If [a circuit switches between clocks](faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs), the same files can have `open_gates`. It lists registers that tell whether the latch of a gate has let the current pulse through, with the gated clock in `clock`. `invariant` and the `frames` of a step can contain them.

With `--period` the same files have `waits`. It lists registers with the time to the next edge of a clock. They start with any value that the periods allow. `invariant` and the `frames` of a step can contain them.

| Entry | Meaning |
|---|---|
| `name`, `width` | A name that the design does not use, made from the name of the clock, and the number of bits |
| `clock` | The clock, as in `trace`. If both edges of `clk` are in use, each of them has a register |
| `period` | The period of the clock in the unit of these registers. It can be a multiple or a fraction of the one that was given |

## Shared entries

### Evidence

`trace` and `frames` have the same form. Each element is one sample and maps signal names to values.

| Entry | Meaning |
|---|---|
| A one-bit value | The number `0` or `1` |
| A wider value | A binary string of exactly that width, starting with the leftmost declared bit |
| `z` in the value of an `inout` port | The design drives this bit at this sample, so [nothing outside does](faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz). A port with one bit then has the string `"z"` instead of a number |
| `$isunknown(q)` | Only in the `frames` of a step. With `1` the register `q` [can still be X](unbounded-proofs.md#comparisons-with-x) at this sample, and `q` itself then holds one possible value |
| `reset_pulses[].input`, `.before_sample` | An asynchronous reset, or an input of the `disable iff` of an assumption over several samples, that changed for a moment between samples, and the sample after it |
| `may_be_canceled` | Only if `true`. The `disable iff` of the target needs several signals at once, and some order of their changes could cancel this check for a moment. See [Q27](faq.md#q27-when-does-disable-iff-cancel-a-check) |
| `reset_pulses[].bit` | Only if the input is a vector. The bit that changed, counted from 0 at the right whatever the declared range is. For bits of `--free` such as `w[7:5]`, from the right one of these |
| `reset_pulses[].moment` | Only if a reset of the design needs several signals at once. The number of the moment, from 0 in each gap. The moments follow each other. In each of them the inputs without an entry have the values of the sample after it, also in a moment without any entry |
| `unknown_reads[].memory`, `.sample` | A read outside the declared range of a memory or a vector that the evidence needs. `memory` holds the name of either |
| `unknown_reads[].literal`, `.sample` | A literal or a constant with X bits whose value the evidence needs. `literal` holds the file, line and column at which the design reads it, as in `arbiter.sv:12:20` |
| `unknown_reads[].last_writer`, `.sample` | Two processes assign the same bits after this sample, and the evidence needs this one to run last. The file, line and column of the process, followed by ` in port[0]` if several instances or passes of a loop have the same place. |
| `unknown_reads[].before_start`, `.sample` | A function such as `$past` reads a value from before the first sample, and [no declaration gives it](supported-syntax.md#assertions). The file, line and column of the function |
| `unknown_reads[].comparison`, `.sample` | A value that `===`, `!==` or `$isunknown` compares can still be X at this sample, or for a `disable iff` right before it or after its edge, and the evidence needs [a certain result](faq.md#q35-what-does-the-checker-do-with-1bx). The file, line and column of the comparison |
| `unknown_reads[].held`, `.sample` | The evidence needs a certain value of this signal while [no path assigns it](faq.md#q45-what-if-a-block-does-not-assign-a-signal-on-every-path), as in a closed latch |
| `unknown_reads[].floating`, `.sample` | The evidence needs a certain value of this net, but [all of its drivers are Z](faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz) for some bit. If one `assign` drives several nets, their names follow each other as in `a, b` |
| `unknown_reads[].conflict`, `.sample` | The same, but two drivers have different values for some bit |
| `unknown_reads[].read_before_change`, `.sample` | A process at [a clock from a register](faq.md#q42-how-does-the-checker-treat-a-clock-that-a-register-makes) reads this wire or latch after the sample, and the evidence needs the value from before the edge |
| `unknown_reads[].read_after_change`, `.sample` | The same, but the evidence needs the value from after the edge. An entry has `sample` and only one of these kinds, from `memory` to this one |
| `unknown_reads[].glitch`, `.no_glitch`, `.sample` | At this sample one source of a clock ends its pulse while another one begins its own. The evidence needs [an edge of this clock](faq.md#q46-how-does-the-checker-treat-a-circuit-that-switches-between-clocks-while-it-runs) between them, or none |
| `unknown_reads[].call`, `.sample`, `.function`, `.value` | The evidence needs a certain result of [a C function](faq.md#q48-how-does-the-checker-treat-c-functions-that-a-design-calls). `call` holds the file, line and column of the call, `function` the name in C and `value` the result in binary. In a clocked process the call follows the sample, elsewhere it comes before it |
| `unknown_reads[].argument`, `.combinational` | Only beside `call`. The name of the output argument if the value is not the one that the function returns, and `true` if the call is outside a clocked process |
| `high_clocks` | Only if a clock that is switched to others has no edge in `trace` and is 1 all the time. The names of these inputs |
| `balanced_clocks` | Only if `true`. The design has a clock from a register, and the evidence needs hardware in which its edge comes together with that of the source. A simulator does not show such a path |
| `simulation_ends.call`, `.place`, `.sample` | Only if [something in the design ends a simulation](faq.md#q50-how-does-the-checker-treat-finish-in-a-design) of this path before it shows the target. `$finish` or `$fatal`, the file, line and column of the call, and the sample at which it runs first. Never beside `balanced_clocks`, because no simulation follows such a path |

### Reasons

| `reason` | Meaning | What to do |
|---|---|---|
| `witness` | There is a counterexample or a hit | Read `trace` |
| `bound_exhausted` | Checked to the requested depth | Increase `DEPTH` if that is not enough |
| `query_timeout` | One query reached its limit. Other goals go on | Raise `--query-timeout-ms` |
| `total_timeout` | The run reached its limit | Raise `--total-timeout-s` or check fewer goals |
| `memory_limit` | The memory limit was reached | Raise it, or reduce `DEPTH` or the memories |
| `interrupted` | A signal stopped the run | Find out what sent it |
| `unknown` | The solver gave no answer for another reason | Reproduce it with a smaller design |
| `inconsistent` | The legal paths ended early | Review `first_illegal` and the assumptions |

- `stop_reason` appears if the check for a legal path was undecided, or if the total time, the memory limit or a signal ended the search. After a signal it is also in the short report without details.
- `checked_samples` counts observed samples. Even for an implication that is due at the next sample, it is 1 once sample 0 has been observed.
- If the run stops while evidence is being simplified, a reset pulse or an unknown read that is not needed can remain. The evidence is still correct.

### Paths without an end

A proof says nothing about samples that no legal path reaches. The checker therefore also shows that some path satisfies the assumptions forever.

| Entry of `legal_paths` | Meaning |
|---|---|
| `status` | `ENDLESS` (there is one) or `INCONCLUSIVE` |
| `formula` | The query which showed that every legal sample has a legal successor (`continuation.smt2`) |
| `loop_start`, `sample`, `frames` | A path whose last sample has the same values as `loop_start`. It contains only the signals that the assumptions depend on |
| `reason`, `checked_samples` | Why it is undecided, and the number of samples examined |

### Signal table, limits and versions

| Entry | Meaning |
|---|---|
| `clock.name`, `.edge` | Clock port of the top and `posedge` or `negedge`. Missing for the rising edge of `clk` |
| `clocks[].name`, `.edge` | The same for each clock, in place of `clock`, if there are several. A clock has two entries if the design uses both of its edges. Gated clocks, clocks from registers and those behind a multiplexer are not listed. The list is empty for a design without any clock |
| `clock.vector`, `clocks[].vector` | Only if the clock is one bit of an input, such as `ck[1]`: `name` and `width` of the input, and the place of the `bit`, counted from the right |
| `arrays.<name>` | Declared bounds of an unpacked array among the inputs, such as `[[3, 0]]` for `a [3:0]`, one pair for each dimension. Its elements are inputs with names such as `a[2]`. Missing without such an input |
| `interfaces.<name>.type`, `.modport`, `.ranges` | An interface at a port of the top, its modport and, for an array of interfaces, the declared bounds as in `arrays`. Its signals have names such as `b.valid` or `b[2].valid`. Missing without such a port |
| `large_memories.<name>` | Declared bounds of a memory with more than 16,384 words, in the same form as in `arrays`. `signals` and `trace` have only those of its words that the evidence uses. Missing without such a memory |
| `signals.<name>.kind` | `input` or `state`, `inout` for an [`inout` port](faq.md#q49-how-does-the-checker-treat-inout-ports-and-1bz) of the top, `free` for a signal of `--free`, `fixed` for a signal inside the design that `--stable` holds, or `clock` if `clocks` is there. In `trace` such a clock is 1 at each sample at which it has an edge. If the design uses both edges of `clk`, the names are `posedge clk` and `negedge clk`. A clock in `clock` and combinational signals are left out |
| `signals.<name>.width`, `.signed`, `.left`, `.right` | Width, sign and the two bounds of the declared range. For structures and arrays with several dimensions the range is `[width - 1:0]` |
| `signals.<name>.storage` | Hierarchical name of a child's register, or of its signal or bits without a driver, that is recorded under the parent's signal (details) |
| `signals.<name>.started_by` | The C function that gives this register its first value (details) |
| `signals.<name>.part_of` | Name of the whole signal if only some of its bits are registers and combinational logic drives others (details) |
| `budget.query_timeout_ms`, `.total_timeout_s` | Limits in use, `null` for none |
| `budget.memory_limit_mb` | Memory limit, only if set |
| `versions.native`, `.slang`, `.slang_revision`, `.z3` | Versions of the checker and its dependencies |

## Use in scripts and CI

The exit code alone decides. **Do not count 4 as a pass.** Both a timeout and a `cover` that was not reached give 4.

```bash
exe=build/kirimasim-formal-native
out=$(mktemp -d)
failed=0
while read -r top depth file; do
  rc=0
  "$exe" --total-timeout-s 60 "$top" "$depth" "$file" "$out/$top" || rc=$?
  if [ "$rc" -ne 0 ]; then echo "$top: exit $rc, see $out/$top"; failed=1; fi
done <<'LIST'
toggle 5 examples/toggle.sv
shift 6 examples/shift.sv
LIST
echo "failed=$failed"
```

The Python standard library is enough to list the result of each goal.

```bash
python3 - "$out/shift/report.json" <<'PY'
import json, sys
report = json.load(open(sys.argv[1]))
print(report["status"])
for goal in report["properties"]:
    print(goal["id"], goal["status"], goal["reason"], goal["checked_samples"])
PY
```

```text
BOUNDED_SAFE
ap_shift BOUNDED_SAFE bound_exhausted 6
ap_hold BOUNDED_SAFE bound_exhausted 6
cp_pattern COVERED witness 5
```

- After a failure, keep the whole output directory as a CI artifact. With its `trace` you can [replay](../README.md#view-and-replay-a-witness) the failure on your machine.
- Set `--total-timeout-s` below the time limit of the CI job. If the checker stops first, its partial results remain.
- On a busy machine the same check can run out of time. Leave a wide margin above the time you measured.
- The values in `trace` are one example chosen by the solver. In regression tests compare `status` and `sample`, not the `trace` itself.
