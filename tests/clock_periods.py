# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Clocks with periods, which --period gives.

The reference places the edges on a time axis. It tries all phases in small steps and keeps every
order of the edges that it finds, from any edge on. A design in which registers note the order has
a cover for each sequence of edges, and exactly those of the reference may be reached, each at its
first sample. The random designs are those of several_clocks.py, in which each clock moves on
along one of the orders. Designs of other tests also run with a second clock of the same period
and phase, which may not change any result.
"""
import argparse
import functools
import itertools
import math
import random
import sys
from collections import Counter
from pathlib import Path

from both_edges import Both
from gated_clocks import Gated
from random_diff import check
from several_clocks import (FIFO, LIMITS, Several, bounded, facts, proved, recorded, replay,
                            results, run, ticks_of, wire, with_second_clock)

# Edges can come in any order between two whole units. These steps are small enough for three
# clocks without a phase, also where a falling edge is in the middle of a unit.
STEPS = 8


def times(edge, period, phase, end):
    """The times of the edges in steps. The falling edges are between the rising ones."""
    start = phase + (period * STEPS // 2 if edge == "negedge" else 0)
    return range(start % (period * STEPS), end, period * STEPS)


@functools.lru_cache(maxsize=None)
def orders(ticks, periods, phases):
    """All cyclic orders of the edges, each from every sample on.

    "ticks" has the names of the edges in use, with the edge that each one is, and the others a
    value for each clock. A phase is the time of a rising edge, or None."""
    periods, phases = dict(periods), dict(phases)
    free = [name for name in periods if phases[name] is None]
    # Only the distance between two clocks counts.
    fixed = [] if len(free) < len(periods) else [free.pop(0)]
    end = math.lcm(*periods.values()) * STEPS
    found = set()
    for shift in itertools.product(*(range(periods[name] * STEPS) for name in free)):
        at = {name: phase * STEPS for name, phase in phases.items() if phase is not None}
        at |= dict(zip(free, shift)) | {name: 0 for name in fixed}
        edges = {}
        for tick, edge in ticks:
            for time in times(edge, periods[wire(tick)], at[wire(tick)], end):
                edges.setdefault(time, set()).add(tick)
        order = tuple(frozenset(edges[time]) for time in sorted(edges))
        if order in found:
            continue
        found |= {order[i:] + order[:i] for i in range(len(order))}
    # An order that repeats is the same as its shortest part.
    short = set()
    for order in found:
        for size in range(1, len(order) + 1):
            if len(order) % size == 0 and order[:size] * (len(order) // size) == order:
                short.add(order[:size])
                break
    return frozenset(short)


def arguments(periods, phases, rng=None):
    texts = [f"{name}={period}" + ("" if phases[name] is None else f"@{phases[name]}")
             for name, period in periods.items()]
    if rng:
        rng.shuffle(texts)
    return [arg for text in texts for arg in (
        [f"--period={text}"] if rng and rng.random() < 0.5 else ["--period", text])]


def entries(periods, phases):
    return [{"clock": name, "period": periods[name]} |
            ({} if phases[name] is None else {"phase": phases[name]}) for name in sorted(periods)]


def pick(rng, names, most):
    """Random periods, and phases for some of the clocks."""
    periods = {name: rng.randint(1, most) for name in names}
    known = rng.choice([0, 0.5, 1])
    return periods, {name: rng.randrange(period) if rng.random() < known else None
                     for name, period in periods.items()}


def periodic(kind):
    class Periodic(kind):
        """At least two clocks have a period. Others can have edges at any time."""

        def __init__(self, rng, simple, count):
            super().__init__(rng, simple, count)
            names = sorted({*map(wire, self.names)})
            if len(names) > 2 and rng.random() < 0.3:
                names.remove(rng.choice(names))
            periods, phases = pick(rng, names, 3 if simple else 4)
            self.planned = frozenset(name for name in self.names if wire(name) in periods)
            self.plans = tuple(orders(tuple((name, self.edges[name])
                                            for name in sorted(self.planned)),
                                      tuple(periods.items()), tuple(phases.items())))
            self.options = arguments(periods, phases, rng)
            self.after = {}

        def passes(self, plan, ticks):
            now = ticks & self.planned
            if not now:
                return plan
            if now != plan[0]:
                return None
            # The same text for the same place keeps comparisons fast.
            return self.after.setdefault(plan, plan[1:] + plan[:1])
    return Periodic


def notes(ticks, samples):
    """Each edge counts, and it notes how often the others have had one. This tells the order."""
    width = samples.bit_length()
    lines = [f"  logic [{width - 1}:0] " + ", ".join(f"c{i} = 0" for i in range(len(ticks))) + ";"]
    for i, tick in enumerate(ticks):
        event = tick if " " in tick else f"posedge {tick}"
        others = ", ".join(f"c{j}" for j in range(len(ticks)) if j != i)
        lines.append(f"  logic [{samples - 1}:0][{width * (len(ticks) - 1) - 1}:0] h{i} = 0;\n"
                     f"  always_ff @({event}) begin c{i} <= c{i} + 1; "
                     f"if (c{i} < {samples}) h{i}[c{i}] <= {{{others}}}; end")
    return "\n".join(lines)


def noted(ticks, samples, order):
    """The registers after these samples as one value."""
    width, counts = samples.bit_length(), [0] * len(ticks)
    seen = [[0] * samples for _ in ticks]
    for now in order:
        before = counts[:]
        for i, tick in enumerate(ticks):
            if tick in now:
                others = 0
                for j, count in enumerate(before):
                    others = others if j == i else others << width | count
                seen[i][before[i]] = others
                counts[i] += 1
    value = 0
    for i in range(len(ticks)):
        value = value << width | counts[i]
        for row in reversed(seen[i]):
            value = value << width * (len(ticks) - 1) | row
    return value


def sequences(exe, ticks, periods, phases, samples, factor=1):
    """Compare what the checker can reach with the reference for each sequence of edges."""
    names = [*dict.fromkeys(map(wire, ticks))]
    sets = [frozenset(some) for n in range(1, len(ticks) + 1)
            for some in itertools.combinations(ticks, n) if len({*map(wire, some)}) == n]
    size = (samples.bit_length() * (1 + samples * (len(ticks) - 1))) * len(ticks)
    state = ", ".join(f"c{i}, h{i}" for i in range(len(ticks)))
    event = ticks[0] if " " in ticks[0] else f"posedge {ticks[0]}"
    planned = tuple(tick for tick in ticks if wire(tick) in periods)
    plans = orders(tuple((name, (["posedge"] + name.split())[-2]) for name in planned),
                   tuple(periods.items()), tuple(phases.items()))
    wanted, goals = {}, []
    for n in range(samples + 1):
        for order in itertools.product(sets, repeat=n):
            key = f"s{len(goals)}"
            goals.append(f"  {key}: cover property (@({event}) {{{state}}} == "
                         f"{size}'d{noted(ticks, samples, order)});")
            # The first of the edges comes after this sequence.
            moved = plans
            for now in order:
                now = now & {*planned}
                moved = {plan[1:] + plan[:1] if now else plan for plan in moved
                         if not now or plan[0] == now}
            if any(ticks[0] in plan[0] for plan in moved) or (moved and ticks[0] not in planned):
                wanted[key] = n
    source = (f"module m(input logic {', '.join(names)});\n{notes(ticks, samples)}\n"
              + "\n".join(goals) + "\nendmodule\n")
    larger = {name: period * factor for name, period in periods.items()}
    options = arguments(larger, {name: phase if phase is None else phase * factor
                                 for name, phase in phases.items()})
    line, report = run(exe, source, [*options, "--details", "m", str(samples + 1)])
    check(report, (source, options, line))
    found = {p["id"]: p["sample"] for p in report["properties"] if p["status"] == "COVERED"}
    check(found == wanted, (source, options, {*found.items()} ^ {*wanted.items()}))
    check(line == ("COVERED" if len(wanted) == len(goals) else "INCONCLUSIVE"), (options, line))
    return Counter({"sequences": len(goals), "possible sequences": len(wanted)})


def exhaustive(exe, rng, count):
    """All small periods of two clocks, and some of more edges."""
    counts, runs = Counter(), []
    for a, b in itertools.product(range(1, 5), repeat=2):
        runs.append((("a", "b"), {"a": a, "b": b}, {"a": None, "b": None}, 4))
        runs.append((("a", "b"), {"a": a, "b": b},
                     {"a": rng.randrange(a), "b": rng.randrange(b)}, 4))
    both = ("posedge a", "negedge a", "b")
    for ticks, samples in ((both, 3), (("a", "b", "c"), 2), (("a", "negedge b"), 4),
                           (("negedge a", "posedge a", "posedge b", "negedge b"), 2)):
        names = [*dict.fromkeys(map(wire, ticks))]
        for _ in range(4):
            runs.append((ticks, *pick(rng, names, 5), samples))
    # The third clock has no period and can have an edge at any time.
    runs.append((("a", "b", "c"), {"a": 2, "b": 3}, {"a": None, "b": None}, 2))
    runs.append((("c", "a", "b"), {"a": 2, "b": 3}, {"a": 1, "b": 0}, 2))
    for run_ in rng.sample(runs, min(count, len(runs))):
        # Only the ratio counts.
        counts += sequences(exe, *run_, factor=rng.choice([1, 1, 2, 7, 10_000]))
        counts["schedules"] += 1
    return counts


def compared(args, rng):
    """A second clock that always has its edge together with the first one changes nothing."""
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        # A step of k-induction has other registers with a second clock.
        if "--k-induct" in options or "--induct" in options or "module m(" not in source:
            continue
        options = [option for option in options if option != "--antecedents"]
        same = rng.choice(["7@3", "1@0", "1000@999"])
        line, report = run(args.native, with_second_clock(source, "free"),
                           ["--period", f"clk={same}", "--period", f"kf_ck={same}", *options])
        if any(limit in line for limit in LIMITS):
            counts["limits"] += 1
            continue
        if report and wanted:
            found, wanted = facts(report), (wanted[0], wanted[1], [*map(tuple, wanted[2])])
            check(found == wanted, (source, options, same, wanted, found, line))
            counts["together"] += 1
        else:
            check(code == 2 and not report and not wanted, (source, options, code, line))
            counts["rejected"] += 1
    return counts


# A pulse of one cycle of "fast" arrives if "slow" has an edge in each cycle.
PULSE = """module m(input logic fast, slow, go, output logic p = 0, got = 0);
  always_ff @(posedge fast) p <= go;
  always_ff @(posedge slow) if (p) got <= 1;
  arrives: assert property (@(posedge fast) p |=> got);
endmodule
"""
# Nothing tells the writer to wait, so the reader has to be fast enough.
STREAM = """module m(input logic wclk, rclk, push);
  logic [2:0] w = 0, r = 0, w1 = 0, w2 = 0;
  wire [2:0] used = w - r;
  always_ff @(posedge wclk) if (push) w <= w + 1;
  always_ff @(posedge rclk) begin w1 <= w; w2 <= w1; if (w2 != r) r <= r + 1; end
  room: assert property (@(posedge wclk) used <= 3);
  most: cover property (@(posedge wclk) used == 3);
endmodule
"""


def followed(report, frames):
    """The added registers of a step have the time to the next edge of their clock."""
    periods = {one["clock"]: one["period"] for one in report["periods"]}
    phases = {one["clock"]: one.get("phase") for one in report["periods"]}
    waits, names = report["waits"], ticks_of(report)
    check({one["clock"] for one in waits} == {n for n in names if wire(n) in periods}, report)
    planned = {one["clock"] for one in waits}
    # All of them count in the same unit.
    unit, = {one["period"] / periods[wire(one["clock"])] for one in waits}
    check(unit > 0 and all(len(str(frame[one["name"]])) == one["width"]
                           for frame in frames for one in waits), report)
    if not frames:
        return
    edges = {name: one["edge"] for name, one in zip(names, report["clocks"])}
    plans = orders(tuple((name, edges[name]) for name in sorted(planned)),
                   tuple(periods.items()), tuple(phases.items()))
    for frame, after in itertools.zip_longest(frames, frames[1:]):
        now = {one["clock"]: int(str(frame[one["name"]]), 2) for one in waits}
        next_ = {n for n, wait in now.items() if not wait}
        check(next_ and all(now[one["clock"]] < one["period"] for one in waits), (frame, report))
        ran = {name for name in planned if frame[name]}
        check(ran in (next_, set()) and (ran or len(planned) < len(names)), (frame, report))
        if not ran:
            check(after is None or all(frame[one["name"]] == after[one["name"]] for one in waits),
                  report)
            continue
        plans = {plan[1:] + plan[:1] for plan in plans if plan[0] == ran}
        check(plans, (frames, report))
        now |= {one["clock"]: one["period"] for one in waits if one["clock"] in ran}
        passed = min(now.values())
        check(after is None or all(int(str(after[one["name"]]), 2) == now[one["clock"]] - passed
                                   for one in waits), report)


def directed(exe, sim):
    # Without periods and with a slower second clock a pulse can be lost.
    check(results(exe, PULSE, 6, 1)[0] == {"arrives": ("FAILED", 2)}, PULSE)
    for fast, slow, phases in ((3, 2, {}), (1, 1, {}), (1000, 999, {}), (999_999, 999_998, {}),
                               (7, 7, {"fast": 3, "slow": 1}), (6, 4, {"fast": 5})):
        periods = {"fast": fast, "slow": slow}
        phases = {name: phases.get(name) for name in periods}
        options = arguments(periods, phases)
        found, report = results(exe, PULSE, 20, 0, options)
        check(found == {"arrives": ("BOUNDED_SAFE", None)} and
              report["periods"] == entries(periods, phases) and "waits" not in report and
              set(report["signals"]) == {"fast", "slow", "go", "p", "got"}, report)
        report = run(exe, PULSE, [*options, "--find-invariant", "arrives", "m"], 0)[1]
        check(report["periods"] == entries(periods, phases), report)
        followed(report, [])
    for fast, slow, sample in ((2, 3, 3), (999, 1000, 3)):
        options = ["--period", f"slow={slow}", f"--period=fast={fast}"]
        found, report = results(exe, PULSE, 6, 1, options)
        check(found == {"arrives": ("FAILED", sample)}, found)
        replay(sim, PULSE, report, "arrives", ["p", "got"])
    # Edges at the same time read the old values, and a phase can exclude that.
    late = PULSE.replace("p |=> got", "p |-> got")
    for one, code in (("4@0", 1), ("4@1", 0), ("4@3", 0), ("4", 1), ("2@0", 0), ("2@1", 0)):
        run(exe, late, ["--period", "fast=4@0", "--period", f"slow={one}", "m", "9"], code)
    # Each step of a proof starts at a possible place of the clocks.
    counts = Counter()
    for text in ("fast=3 slow=2", "fast=3@1 slow=2@0", "fast=6@1 slow=4@0", "fast=5@4 slow=5",
                 "fast=9@2 slow=6@7", "fast=9@2 slow=6@4"):
        for k in range(1, 5):
            line, report = run(exe, PULSE.replace("if (p) got <= 1", "got <= p"), [
                *(arg for one in text.split() for arg in ("--period", one)),
                "--k-induct", "arrives", "m", str(k)])
            if line == "STEP_SAT":
                followed(report, report["checks"]["step"]["frames"])
            counts[line] += 1
    check(counts["STEP_SAT"] > 5, counts)
    source = """module m(input logic a, b, c, d, output logic q = 0, r = 0);
      always_ff @(posedge a or negedge a) q <= d; always_ff @(posedge b) r <= q;
      logic s = 0; always_ff @(negedge c) s <= r;
      k: assert property (@(posedge a) s |=> r); endmodule"""
    for text in ("a=3 b=2", "a=3@1 b=2@0", "a=4@1 b=6@0 c=5", "a=2 c=3@1", "a=3@2 b=3@0 c=3@1"):
        options = [arg for one in text.split() for arg in ("--period", one)]
        line, report = run(exe, source, [*options, "--k-induct", "k", "m", "3"], 4)
        followed(report, report["checks"]["step"]["frames"])
    # A stream needs a reader that is at least as fast as the writer.
    for wclk, rclk, code, full, most in ((3, 2, 4, None, None), (5, 5, 0, None, 3),
                                         (100, 99, 4, None, None), (2, 3, 1, 5, 4)):
        options = ["--period", f"wclk={wclk}", "--period", f"rclk={rclk}"]
        found, report = results(exe, STREAM, 30, code, options)
        check((found["room"][1], found["most"][1]) == (full, most), (wclk, rclk, found))
        if most:
            replay(sim, STREAM, report, "most", ["w", "r"])
        if not full:
            run(exe, STREAM, [*options, "--find-invariant", "room", "m"], 0)
    # The second falling edge is in the middle. The third clock has no period.
    source = """module m(input logic a, b, c, d); logic x = 0, y = 0, z = 0;
      always_ff @(posedge a) x <= d; always_ff @(negedge a) y <= x; always_ff @(posedge b) z <= y;
      logic [1:0] n = 0; always_ff @(posedge c) n <= n + 1;
      half: assert property (@(posedge a) x |-> y);
      seen: assert property (@(posedge a) x |-> z);
      many: cover property (@(posedge a) n == 3); endmodule"""
    for text, code, seen in (("a=8@0 b=8@5", 0, None), ("a=8@0 b=8@4", 1, 2), ("a=8@0 b=8@3", 1, 3),
                             ("a=8@6 b=8@3", 0, None), ("a=5@0 b=5@2", 1, 3),
                             ("a=5@0 b=5@3", 0, None), ("a=8 b=8", 1, 2), ("a=8 b=2", 0, None),
                             ("a=8 b=4", 1, 2)):
        options = [arg for one in text.split() for arg in ("--period", one)]
        found, report = results(exe, source, 7, code, options)
        check((found["half"][1], found["seen"][1], found["many"][1]) == (None, seen, 3),
              (text, found))
        if seen:
            replay(sim, source, report, "seen", ["x", "y", "z"])
        else:
            run(exe, source, [*options, "--find-invariant", "seen", "m"], 0)
    # The second clock of the pulse can come from inputs with a period, through logic.
    ports = "input logic fast, slow, go, "
    half = "logic half = 0; always_ff @(posedge slow) half <= !half; "
    held = "logic held; always_latch if (!slow) held <= on; wire g = slow & held; "
    for port, logic, clock, text, code in (
            ("other, s", "wire g = s ? slow : other; ", "g", "fast=4 slow=4 other=3", 0),
            ("other, s", "wire g = s ? slow : other; ", "g", "fast=4 slow=5 other=3", 1),
            ("other, s", "wire g = s ? slow : other; ", "g", "fast=4 slow=3 other=5", 1),
            ("s", half, "half", "fast=7 slow=3", 0), ("s", half, "half", "fast=5 slow=3", 1),
            ("on", held + "on_: assume property (@(posedge slow) on); ", "g", "fast=3 slow=2", 0),
            ("on", held, "g", "fast=3 slow=2", 1)):
        source = PULSE.replace(ports[:-2], f"{ports}{port}", 1).replace(
            "  always_ff @(posedge slow)", f"  {logic}always_ff @(posedge {clock})")
        options = [arg for one in text.split() for arg in ("--period", one)]
        options += ["--stable", "s"] if "s ?" in logic else []
        found, report = results(exe, source, 12, code, options)
        if code:
            replay(sim, source, report, "arrives", ["p", "got"])
        else:
            run(exe, source, [*options, "--find-invariant", "arrives", "m"], 0)
    # Bits of a vector and signals of an interface have their usual names.
    source = PULSE.replace("fast, slow, go", "[4:3] ck, input logic go").replace("fast", "ck[4]")
    for code, slow in enumerate(("ck[3]=2@1", "ck[3]=3")):
        found, report = results(exe, source.replace("slow", "ck[3]"), 9, code,
                                ["--period", slow, "--period", "ck[4]=2"])
        check([one["clock"] for one in report["periods"]] == ["ck[3]", "ck[4]"], report)
    source = "interface pair; logic slow, go; modport in(input slow, go); endinterface\n" + (
        PULSE.replace("fast, slow, go", "fast, pair.in i").replace("slow", "i.slow").replace(
            "<= go", "<= i.go").replace("input logic fast, pair.in i,", "pair.in i, input fast,"))
    for code, slow in enumerate(("i.slow=2", "i.slow=3")):
        run(exe, source, ["--period", slow, "--period", "fast=2", "m", "9"], code)
    # The clocks of the FIFO can have any periods.
    for text, code, *samples in (("wclk=5 rclk=3", 0, 9, 9, 7), ("wclk=1 rclk=4", 4, 4, 10, None),
                                 ("wclk=10@3 rclk=10@8", 0, 8, 8, 9)):
        options = [arg for one in text.split() for arg in ("--period", one)]
        found, report = results(exe, FIFO, 12, code, options)
        check([found[key][1] for key in ("fills", "stale", "drain")] == samples and
              all(found[key][0] == "BOUNDED_SAFE" for key in ("room", "have", "gray")), found)


PAIR = """module m(input logic a, b, d, input logic [1:0] v); logic x = 0, y = 0;
  always_ff @(posedge a) x <= d; always_ff @(posedge b) y <= x;
  k: assert property (@(posedge a) 1 |=> x == $past(d)); endmodule"""


def rejected(exe):
    form = "--period expects CLOCK=N or CLOCK=N@M with N from 1 to 1000000 and M below N, not "
    where = " (design.sv:1:8)"
    for options, reason in (
            (["a=3"], "--period needs the periods of at least two clocks" + where),
            (["a=3", "d=3"], "--period expects an input that is a clock of the design, not d"
             + where),
            (["a=3", "x=3"], "--period expects an input that is a clock of the design, not x"
             + where),
            (["a=3", "b=3", "v[0]=2"],
             "--period expects an input that is a clock of the design, not v[0]" + where),
            (["a=3", "a=4"], "invalid or repeated clock for --period"),
            (["=3", "a=4"], "invalid or repeated clock for --period"),
            *(([text], form + text) for text in
              ("a", "a=", "a=0", "a=-1", "a=1.5", "a=3@3", "a=3@", "a=3@-1", "a=1000001", "a=@1",
               "a=3@1@2", "a=3ns", "a= 3", "a=99999999999", ""))):
        for mode in (["m", "4"], ["--k-induct", "k", "m", "1"], ["--find-invariant", "k", "m"]):
            line, _ = run(exe, PAIR, [*(arg for text in options for arg in ("--period", text)),
                                      *mode], 2)
            check(line == f"invalid or unsupported: {reason}".strip(), (options, line))
    # A single clock, and what does not work with several clocks at all.
    line, _ = run(exe, "module m(input logic clk, output logic q = 0); always_ff @(posedge clk) "
                  "q <= !q; k: assert property (@(posedge clk) 1); endmodule",
                  ["--period", "clk=3", "m", "4"], 2)
    check(line.startswith("invalid or unsupported: --period needs the periods of at least two"),
          line)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(args.native, sim)
    rejected(args.native)
    rng = random.Random(args.seed)
    counts = exhaustive(args.native, rng, args.count)
    kinds = [periodic(kind) for kind in (Several, Gated, Both)]
    for i in range(args.count):
        counts += bounded(args.native, rng, sim, kinds[i % 3])
        counts += proved(args.native, rng, kinds[i % 3])
    print("Clocks with periods:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    args.count = max(args.count // 4, 1)
    counts = compared(args, rng)
    print("Same results with two clocks as one:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
