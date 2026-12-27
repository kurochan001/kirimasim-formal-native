# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Designs with several clocks that have no relation to each other.

The reference is the event simulator of register_resets.py. At each sample any set of clocks
has an edge, except for the empty one. Registers change and checks count samples only at the
edges of their own clock, but a reset or a disable condition acts at any time. The search
visits all inputs, pulses and sets of clocks, for a few samples or until no new state appears.

Designs of other tests also run with a second clock that nothing they check depends on. Their
results must stay the same.
"""
import argparse
import itertools
import json
import random
import re
import subprocess
import sys
import tempfile
import traceback
from collections import Counter
from pathlib import Path

from random_diff import check
from register_resets import ATOMS, INPUTS, LEGAL, STATES, VALUE, Design, Machine

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from native_wave import Clock, check_wave  # noqa: E402

# Names without any order. In the vector the clocks can be any bits.
NAMES = ("wclk", "ck_b", "a0")
VECTOR = "cks"
RANGES = ((2, 0), (0, 2), (5, 3), (1, 4))


def wire(clock):
    """The signal of a clock. If both edges are in use, each has a name such as "posedge clk"."""
    return clock.split()[-1]


def runs(clock, ticks):
    """Whether a process or a check at this clock starts. "edge clk" stands for both edges."""
    return clock in ticks or (clock.startswith("edge ") and
                              any(wire(tick) == wire(clock) for tick in ticks))


def in_turn(move):
    """Whether each clock with both edges was at the level before its edge."""
    return all(move[0][wire(tick)] == tick.startswith("negedge ")
               for tick in move[4] if tick.startswith(("posedge ", "negedge ")))


def ticks_of(report):
    """The names of the clocks in a trace."""
    names = [one["name"] for one in report.get("clocks", [])]
    return [f"{one['edge']} {one['name']}" if names.count(one["name"]) > 1 else one["name"]
            for one in report.get("clocks", [])]


class Clocks(Machine):
    """The processes start at the edges of their own clock."""

    def levels(self):
        """The clocks with both edges after the present ones."""
        return {wire(tick): tick.startswith("posedge ") for tick in self.ticks if " " in tick}

    def edge(self, frame):
        now, seen = dict(frame) | self.levels(), []
        ready = [block for block in self.blocks if runs(block.clock, self.ticks)]
        for block in ready:
            block.level = now[wire(block.clock)] if block.levels else None
        order = self.rng.sample(ready, len(ready))
        self.settle(now, [change for block in order for change in block.run(frame)], seen)
        return now, seen

    def move(self, before, inputs, pulses):
        """The first of the pulses is the set of clocks with an edge."""
        self.ticks, *pulses = pulses
        key = tuple(before.items()), tuple(inputs.values()), tuple(pulses), self.ticks
        if key not in self.moves:
            frame, way = self.gap(before, inputs, pulses)
            # The level of a clock with both edges.
            frame |= {name: before[name] for name in before if name not in frame}
            after, during = self.edge(frame)
            self.moves[key] = frame, way, during, after, self.ticks
        return self.moves[key]


def observe(goals, clocks, pending, move):
    """Like the function of register_resets.py, but the age of a check counts its own edges."""
    frame, way, during, after, ticks = move
    events, rest = set(), set()
    begun = {(key, 0, False) for key in goals if runs(clocks[key], ticks)}
    for key, age, broken in pending | begun:
        kind, cancel, lhs, rhs = goals[key]
        if any(map(cancel, [*way, *during, after] if age else [after])):
            continue
        if not runs(clocks[key], ticks):
            rest.add((key, age, broken))
            continue
        trigger = lhs[-1][0] if lhs else 0
        if not all(ATOMS[atom](frame) for offset, atom in lhs if offset == age):
            continue
        if not broken and not all(ATOMS[a](frame) for offset, a in rhs if trigger + offset == age):
            broken = True
            if kind == "assert":
                events.add(key)
        if age < trigger + rhs[-1][0]:
            rest.add((key, age + 1, broken))
        elif kind == "cover" and not broken:
            events.add(key)
    return events, frozenset(rest)


class Several(Design):
    """A design of register_resets.py whose processes and checks have clocks of their own."""
    needs_values = True
    # How often a clock has both edges, and how often processes and checks then can use both.
    both = either = 0
    # Where the clocks can be in their order at the start. Any order is possible here.
    # clock_periods.py replaces this and has options for it.
    plans, options = (0,), ()
    # Whether something at the start is unknown and not in a trace. The checker prefers a
    # witness that does not depend on it, even if that one needs a pulse.
    hidden = False

    def passes(self, plan, ticks):
        """Where they are after a sample with these edges, or None if it cannot come next."""
        return plan

    def gated(self):
        """gated_clocks.py makes more clocks. Return the names of those behind each input."""
        return {name: [name] for name in self.names}

    def shown(self, name):
        """The name of a clock in a report."""
        return name.removeprefix("edge ")

    def entry(self, name):
        """How a report describes a clock."""
        vector, bracket, index = wire(name).rstrip("]").partition("[")
        left, right = self.range
        return {"name": wire(name), "edge": self.edges[name]} | ({"vector": {
            "name": vector, "width": abs(left - right) + 1, "bit": abs(int(index) - right)}}
            if bracket else {})

    def __init__(self, rng, simple, count):
        self.names = rng.sample(NAMES, count)
        # Some of the clocks can be bits of a vector.
        self.range = left, right = rng.choice(RANGES)
        some = rng.sample(range(min(left, right), max(left, right) + 1), count)
        for i in range(rng.choice([count, count, 0, rng.randrange(count)]), count):
            self.names[i] = f"{VECTOR}[{some[i]}]"
        scalars = [name for name in self.names if "[" not in name]
        self.edges = {}
        for name in self.names[:]:
            # There are three checks, and each edge needs one.
            if len(self.names) < 3 and self.both and rng.random() < self.both:
                at = self.names.index(name)
                self.names[at:at + 1] = pair = [f"posedge {name}", f"negedge {name}"]
                self.edges |= {tick: tick.split()[0] for tick in pair}
            else:
                self.edges[name] = rng.choice(["posedge", "posedge", "negedge"])
        self.levels = [wire(name) for name in self.names if name.startswith("posedge ")]
        # Each clock has at least one check, so that all of them are clocks of the design.
        behind = self.gated()
        for name in self.names:
            if name.startswith("posedge ") and rng.random() < self.either:
                behind[name] = [*behind[name], *[f"edge {wire(name)}"] * 3]
                self.edges[behind[name][-1]] = "edge"
        self.every = [name for names in behind.values() for name in names]
        keys = rng.sample(["p", "w", "k"], 3)
        # The simulator can replay only properties at a rising edge.
        rising = rng.random() < 0.5

        def pick(names):
            return rng.choice([name for name in names if self.edges[name] == "posedge"]
                              if rising and any(self.edges[name] == "posedge" for name in names)
                              else names)
        self.clocks = dict(zip(keys, [*map(pick, behind.values()),
                                      *(pick(self.every) for _ in range(3 - len(behind)))]))
        self.clocks["env"] = pick(self.every)
        super().__init__(rng, simple)
        lines = self.source.split("\n")
        for i, line in enumerate(lines):
            label = line.strip().partition(":")[0]
            if label in self.clocks:
                lines[i] = line.replace("posedge clk", self.event(self.clocks[label]))
        ports = [f"logic [{left}:{right}] {VECTOR}"] * (len(scalars) < count)
        ports += [f"logic {', '.join(scalars)}"] if scalars else []
        # The next names in the list of ports must not get the type of a vector.
        ports += ["logic kf_unused"] if not scalars else []
        self.source = "\n".join(lines).replace("logic clk,", ", input ".join(ports) + ",")
        check("clk," not in self.source.replace("wclk,", ""), self.source)
        self.machine = Clocks(self.machine.rng, self.blocks, self.initial)
        legal = self.legal
        self.legal = lambda move: in_turn(move) and (
            not runs(self.clocks["env"], move[4]) or legal(move))

    def starts(self):
        for state in super().starts():
            for row in itertools.product((False, True), repeat=len(self.levels)):
                yield state | dict(zip(self.levels, row))

    def choose_clocks(self):
        for block in self.blocks:
            block.clock = self.rng.choice(self.every)
            block.event = self.event(block.clock)
            if self.edges[block.clock] == "edge" and self.rng.random() < 0.6:
                block.signal = wire(block.clock)
                level = self.rng.random() < 0.5
                block.levels = {name: level if block.packed else self.rng.random() < 0.5
                                for name in block.names if block.packed or self.rng.random() < 0.8}

    def event(self, name):
        edge, signal = self.edges[name], wire(name)
        if edge != "edge" or self.rng.random() < 0.4:
            return f"{edge} {signal}"
        return " or ".join(f"{one} {signal}" for one in self.rng.sample(["posedge", "negedge"], 2))

    def choices(self, pulsing):
        ticks = [frozenset(some) for n in range(1, len(self.names) + 1)
                 for some in itertools.combinations(self.names, n)
                 if len({*map(wire, some)}) == n]
        return [(dict(zip(INPUTS, row)), (some, *pulses))
                for row in itertools.product((False, True), repeat=len(INPUTS))
                for n in range(len(pulsing) + 1)
                for pulses in itertools.combinations(pulsing, n) for some in ticks]

    def explore(self, depth=None, pulsing=None):
        """Return the first sample of each event, and whether some path never ends."""
        choices = self.choices(self.pulsing if pulsing is None else pulsing)
        starts = {(tuple(s.items()), frozenset(), plan)
                  for s in self.starts() for plan in self.plans}
        first, layer = {}, starts
        seen, following, t = set(layer), {}, 0
        while layer and t != depth:
            fresh = set()
            for node in layer:
                for inputs, some in choices:
                    plan = self.passes(node[2], some[0])
                    if plan is None:
                        continue
                    move = self.machine.move(dict(node[0]), inputs, some)
                    if not self.legal(move):
                        continue
                    events, rest = observe(self.goals, self.clocks, node[1], move)
                    for key in events:
                        first.setdefault(key, t)
                    after = tuple(sorted(move[3].items())), rest, plan
                    fresh.add(after)
                    following.setdefault(node, set()).add(after)
            layer = fresh if depth else fresh - seen
            seen |= fresh
            t += 1
        if depth:
            return first, bool(layer)
        alive = set(following)
        while dead := {n for n in alive if not following[n] & alive}:
            alive -= dead
        return first, bool(starts & alive)

    def follow(self, trace, pulses):
        """Return the events at the end of a trace, or None if it is not a legal run."""
        for state in self.starts():
            pending, events, now, plans = frozenset(), None, state, set(self.plans)
            for t, frame in enumerate(trace):
                row = self.row(frame)
                some = frozenset(name for name in self.names if frame.get(name, 1))
                at = tuple(sorted(name for name, sample in pulses if sample == t))
                move = self.machine.move(now, {n: row[n] for n in INPUTS}, (some, *at))
                plans = {self.passes(plan, some) for plan in plans} - {None}
                if not some or not plans or not self.legal(move) or \
                        any(move[0][name] != row[name] for name in STATES):
                    break
                events, pending = observe(self.goals, self.clocks, pending, move)
                now = move[3]
            else:
                return events
        return None


def run(exe, source, args, code=None):
    """Return the last line of the output and the report."""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(source)
        r = subprocess.run([exe, *args, sv, out, "--total-timeout-s", "40"], capture_output=True,
                           text=True, timeout=60)
        check(code is None or r.returncode == code, (source, args, code, r))
        reports = [json.loads(path.read_text()) for path in out.glob("*.json")]
        line = (r.stdout + r.stderr).strip().splitlines()[-1].replace(str(sv), "design.sv")
        report = reports[0] if reports else {}
        clocks = ticks_of(report)
        for goal in report.get("properties", []) if clocks else []:
            check(all(any(row[name] for name in clocks) for row in goal.get("trace", [])),
                  (source, goal))
        return line, report


def for_simulator(source):
    """kirimasim 0.7.1 has no property at one bit of a vector, only at a wire with its value.

    It has none at a falling edge or at both edges either, so leave out the lines of these."""
    source = re.sub(r"\n *\w+: \w+ property \(@\((?:negedge |edge |posedge [^ )]+ or ).*;(?=\n)",
                    "", source)
    at = re.compile(r"(?<=property \(@\(posedge )\w+(?:\[-?\d+\])+")
    bits = list(dict.fromkeys(at.findall(source)))
    if not bits:
        return source
    start = source.rindex("\n", 0, at.search(source).start())
    return (source[:start] + "".join(f"\n  wire kf_bit{i} = {bit};" for i, bit in enumerate(bits))
            + at.sub(lambda bit: f"kf_bit{bits.index(bit[0])}", source[start:]))


def replay(sim, source, report, key, registers=()):
    """Run a witness in the simulator, or only export it, and check the wave of the export."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "design.sv").write_text(for_simulator(source) if sim else source)
        (root / "report.json").write_text(json.dumps(report))
        command = [sys.executable, "-B", ROOT / "tools/replay.py", root / "report.json", key,
                   root / "out", *(f"--deposit={name}" for name in registers)]
        if sim:
            command += ["--sim", sim, "--source", root / "design.sv"]
        r = subprocess.run(command, capture_output=True, text=True, timeout=60)
        check(r.returncode == 0, (source, key, r))
        goal, = [p for p in report["properties"] if p["id"] == key]
        wave = (root / "out/witness.vcd").read_text()
        used = report.get("clocks") or [report.get("clock") or {"name": "clk", "edge": "posedge"}]
        names = ticks_of(report) or [used[0]["name"]]
        clocks = [Clock(name, one["edge"] == "posedge",
                        *map(one.get("vector", {"name": one["name"], "width": 1, "bit": 0}).get,
                             ("name", "width", "bit"))) for name, one in zip(names, used)]
        signals = {n: s for n, s in report["signals"].items()
                   if s["kind"] != "clock" and n in goal["trace"][0]}
        check_wave(wave, signals, goal["trace"], [report["top"]], clocks)


def witness(design, entry, name, trace, first, quiet):
    pulses = {(i["input"], i["before_sample"]) for i in entry.get("reset_pulses", [])}
    check(len(trace) - 1 == first[name], (design.source, name, first, entry))
    check(quiet is None or bool(pulses) == (quiet.get(name) != first[name]) or
          (pulses and design.hidden), (design.source, name, quiet, entry))
    found = design.follow(trace, pulses)
    check(found is not None and name in found, (design.source, name, found, entry))
    for pulse in pulses:
        fewer = design.follow(trace, pulses - {pulse})
        check(fewer is None or name not in fewer, (design.source, name, pulse, entry))
    return bool(pulses)


def bounded(exe, rng, sim, make=Several, count=None):
    count = count or rng.choice([2, 2, 3])
    design, depth = make(rng, False, count), rng.randint(2, 5 - (count == 3))
    first, going = design.explore(depth)
    quiet = design.explore(depth, [])[0] if design.pulsing else first
    failed = any(kind == "assert" and key in first for key, (kind, *_) in design.goals.items())
    code = 2 if not going else 1 if failed else 0 if "k" in first else 4
    _, report = run(exe, design.source, [*design.options, "--details", "m", str(depth)], code)
    several = len(design.names) > 1
    used = [design.entry(name) for name in sorted(design.names, key=lambda name: (
        wire(name), design.edges[name] == "negedge"))]
    kinds = {n: signal["kind"] for n, signal in report.get("signals", {}).items()}
    # A single clock is no signal. The report has its name if it is an unusual one.
    check((report.get("clocks"), report.get("clock")) ==
          ((used, None) if several else
           (None, None if used == [{"name": "clk", "edge": "posedge"}] else used[0]))
          and all(kinds.get(n) == ("clock" if several else None) for n in design.names)
          and not any("_past" in n for n in kinds), (design.source, report))
    counts = Counter()
    for p in report["properties"]:
        key, hit = p["id"], "FAILED" if p["kind"] == "assert" else "COVERED"
        check((p["status"] == hit) == (key in first), (design.source, key, first, p))
        if key not in first:
            continue
        counts["witnesses"] += 1
        counts["pulses"] += witness(design, p, key, p["trace"], first, quiet)
        counts["at one clock"] += several and any(sum(row[n] for n in design.names) == 1
                                                    for row in p["trace"])
        rising = design.edges[design.clocks[key]] == "posedge"
        if any("held" in read for read in p.get("unknown_reads", [])):
            # The replay tool cannot give a latch the value that it holds from before the start.
            counts["with an open latch"] += 1
        elif design.unreplayable(p) or not rising:
            replay(None, design.source, report, key, design.free)
            counts["exported"] += 1
        else:
            replay(sim, design.source, report, key, design.free)
            counts["replayed" if sim else "exported"] += 1
    return counts


def proved(exe, rng, make=Several, count=2):
    """Compare both unbounded modes with a search of all states."""
    design = make(rng, True, count)
    first, endless = design.explore()
    early_end = not endless and not design.explore(8)[1]
    counts = Counter()
    for key in design.goals:
        line, report = run(exe, design.source, [*design.options, "--find-invariant", key, "m"])
        wanted = ("INCONSISTENT" if early_end else "FAILED" if key in first else
                  "INVARIANT_FOUND" if endless else "INCONSISTENT")
        check(line == wanted, (design.source, key, first, endless, line, report))
        check(all(h["clock"] == design.shown(design.clocks[key if h["label"] == key else "env"])
                  for h in report.get("helpers", [])), (design.source, report))
        counts[wanted] += 1
        if wanted == "FAILED":
            base = report["targets"][0]["checks"]["base"]
            witness(design, base, key, base["frames"], first, None)
        k = rng.randint(1, 3)
        line, report = run(exe, design.source, [*design.options, "--k-induct", key, "m", str(k)])
        check(line != "ALL_UNSAT" or (key not in first and endless), (design.source, key, line))
        # If the property has an edge at every sample, k counts the attempts. Else it counts
        # samples.
        _, _, lhs, rhs = design.goals[key]
        length = (lhs[-1][0] if lhs else 0) + rhs[-1][0]
        always = len(design.names) == 1 and design.shown(design.clocks[key]) in design.names
        last = k + length * always
        check((line == "BASE_FAILED") == (first.get(key, last) < last) or line == "INCONSISTENT",
              (design.source, key, k, first, line))
        check(line != "INCONSISTENT" or not endless, (design.source, key, line))
        counts[line] += 1
    return counts


# A clock that never has an edge, and one that is free. Neither may change a result.
SECOND = {
    "never": "logic kf_q = 0; always_ff @(posedge kf_ck) kf_q <= !kf_q; "
             "kf_no: assume property (@(posedge kf_ck) disable iff (1'b0) 1'b0);",
    "free": "logic kf_q = 0; always_ff @(posedge kf_ck) kf_q <= !kf_q;",
}
# What only a design with one clock can use.
LIMITS = ("with several clocks an index with $past must lie in the declared range",
          "with several clocks only a concurrent property can use sampled functions")


def with_second_clock(source, kind):
    """The new input comes first, so that the types of the others stay the same."""
    start = source.index("module m(")
    head, end = start + len("module m("), source.index("endmodule", start)
    return (source[:head] + "input logic kf_ck, " + source[head:end] + f" {SECOND[kind]}\n"
            + source[end:])


def facts(report):
    """What a second clock may not change. An invariant search reports only its verdict.

    Whether a witness needs an unknown value can depend on the path that was found first."""
    return report["status"], report.get("first_illegal"), [
        (p["id"], p["status"], p.get("sample"), "reset_pulses" in p)
        for p in report.get("properties", [])]


def recorded(args, rng):
    """Run designs of other tests, which compare them with their references. Keep each run."""
    import accesses
    import async_reset
    import declarations
    import disable
    import helpers
    import imported
    import long_proofs
    import properties
    import ranges
    import reset_functions
    import unbounded
    import x_literals
    space = argparse.Namespace
    # With several clocks a process has to read its reset, which tells it from the clock. If the
    # reset starts active, each register needs an initial value. A register without one that
    # drives a reset gets its value at sample 0, which can be an edge of the other clock.
    reset_functions.Function.in_other_words = False
    reset_functions.Functions.needs_values = reset_functions.Functions.known_sources = True
    # A clock from a register without a first value is an X, and so is all that it writes.
    imported.Calls.exact = False
    makers = [lambda exe: accesses.compare(exe, rng, 4, {}),
              lambda exe: async_reset.generated(exe, rng, None),
              lambda exe: declarations.generated(exe, rng),
              lambda exe: disable.generated(exe, rng, None, Counter()),
              lambda exe: helpers.generated(space(native=exe, sim=None, smt=None), rng, Counter()),
              lambda exe: imported.generated(exe, rng, None, Counter()),
              lambda exe: long_proofs.generated(space(native=exe, sim=None, smt=None), rng,
                                                Counter()),
              lambda exe: properties.generated(exe, rng, None, []),
              lambda exe: ranges.generated(exe, rng, None),
              lambda exe: reset_functions.gaps(exe, rng),
              lambda exe: reset_functions.bounded(exe, rng, None, reset_functions.Functions),
              lambda exe: unbounded.generated(exe, rng, None, []),
              lambda exe: unbounded.limited(rng, exe, None),
              lambda exe: x_literals.generated(exe, rng, None, Counter())]
    with tempfile.TemporaryDirectory() as tmp:
        exe, log = Path(tmp) / "checker", Path(tmp) / "runs"
        exe.write_text(f"#!/bin/sh\nexec '{sys.executable}' -B '{Path(__file__).resolve()}' "
                       f"--as '{args.native}' '{log}' \"$@\"\n")
        exe.chmod(0o755)
        for _ in range(args.count):
            for make in makers:
                make(exe)
        return [json.loads(line) for line in dict.fromkeys(log.read_text().splitlines())]


def stand_in(exe, log, *args):
    """Run the checker for another test and note the design, the options and the result."""
    code = subprocess.run([exe, *args]).returncode
    at, = [i for i, arg in enumerate(args) if arg.endswith(".sv")]
    out = Path(args[at + 1])
    report, = [json.loads(path.read_text()) for path in out.glob("*.json")] or [None]
    entry = Path(args[at]).read_text(), [*args[:at], *args[at + 2:]], code, report and facts(report)
    with open(log, "a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\n")
    return code


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        # Each step of k-induction counts samples of both clocks.
        if "--k-induct" in options or "--induct" in options or "module m(" not in source:
            continue
        options = [option for option in options if option != "--antecedents"]
        for kind in SECOND:
            # The free clock can go on after the assumptions have ended all paths of the other.
            if kind == "free" and wanted and wanted[0] == "INCONSISTENT":
                continue
            line, report = run(args.native, with_second_clock(source, kind), options)
            if any(limit in line for limit in LIMITS):
                counts["limits"] += 1
            else:
                found = json.loads(json.dumps(facts(report))) if report else None
                check(found == wanted, (with_second_clock(source, kind), options, wanted, found,
                                        line))
                counts["rejected" if code == 2 and not wanted else kind] += 1
    return counts


FIFO = """module sync(input logic clk, rn, input logic [2:0] d, output logic [2:0] q);
  logic [2:0] s = 0, t = 0; assign q = t;
  always_ff @(posedge clk or negedge rn) if (!rn) {t, s} <= 0; else {t, s} <= {s, d};
endmodule
module m(input logic wclk, rclk, rn, push, pop, input logic [1:0] d);
  logic [1:0] mem [0:3] = '{default: 0};
  logic [2:0] wb = 0, wg = 0, rb = 0, rg = 0, wseen, rseen;
  sync to_w(.clk(wclk), .rn, .d(rg), .q(rseen)), to_r(.clk(rclk), .rn, .d(wg), .q(wseen));
  wire full = wg == {~rseen[2:1], rseen[0]}, empty = rg == wseen;
  wire put = push && !full, get = pop && !empty;
  wire [2:0] wn = wb + 3'(put), rnext = rb + 3'(get), used = wb - rb;
  always_ff @(posedge wclk or negedge rn)
    if (!rn) begin wb <= 0; wg <= 0; end else begin wb <= wn; wg <= wn ^ (wn >> 1); end
  always_ff @(posedge rclk or negedge rn)
    if (!rn) begin rb <= 0; rg <= 0; end
    else begin rb <= rnext; rg <= rnext ^ (rnext >> 1); end
  always_ff @(posedge wclk) if (put) mem[wb[1:0]] <= d;
  room: assert property (@(posedge wclk) used <= 4);
  have: assert property (@(posedge rclk) !empty |-> used != 0);
  gray: assert property (@(posedge wclk) disable iff (!rn) 1 |=> $onehot0(wg ^ $past(wg)));
  fills: cover property (@(posedge wclk) full && used == 4);
  stale: cover property (@(posedge wclk) full && used == 3);
  drain: cover property (@(posedge rclk) get ##1 get ##1 empty);
endmodule
"""


def results(exe, source, depth, code, options=()):
    _, report = run(exe, source, [*options, "--details", "m", str(depth)], code)
    return {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}, report


def directed(exe, sim):
    # A FIFO between two clocks. A pointer takes two edges to reach the other side.
    found, report = results(exe, FIFO, 12, 0)
    check(found == {"room": ("BOUNDED_SAFE", None), "have": ("BOUNDED_SAFE", None),
                    "gray": ("BOUNDED_SAFE", None), "fills": ("COVERED", 4),
                    "stale": ("COVERED", 4), "drain": ("COVERED", 5)}, found)
    for key in ("fills", "stale", "drain"):
        replay(sim, FIFO, report, key)
    # Each bug of the usual kind shows, also in the search for invariants.
    for old, new, key in (("{~rseen[2:1], rseen[0]}", "{~rseen[2], rseen[1:0]}", "room"),
                          (".d(wg), .q(wseen)", ".d(wg ^ (wg >> 1)), .q(wseen)", "have"),
                          ("wn ^ (wn >> 1); end", "wn; end", "gray")):
        broken = FIFO.replace(old, new)
        check(broken != FIFO, old)
        found, report = results(exe, broken, 12, 1)
        check(found[key][0] == "FAILED", (old, found))
        replay(sim, broken, report, key)
        line, _ = run(exe, broken, ["--find-invariant", key, "m"])
        check(line == "FAILED", (old, line))
    for key in ("room", "gray"):
        line, report = run(exe, FIFO, ["--find-invariant", key, "m"], 0)
        check(line == "INVARIANT_FOUND" and report["clocks"] == [
            {"name": "rclk", "edge": "posedge"}, {"name": "wclk", "edge": "posedge"}], report)

    # A register that the checker adds can carry an unknown value that the goal does not need.
    source = """module m(input logic a, b, x, y); logic q = 0; always_ff @(posedge b) q <= y;
      wire v = y ? x : 1'bx;
      c: cover property (@(posedge a) !y ##1 v ##1 !y && q); endmodule"""
    found, report = results(exe, source, 4, 0)
    check(found == {"c": ("COVERED", 2)} and "unknown_reads" not in report["properties"][0], report)

    # Edges at the same time use the values before them. Each clock can also be alone.
    head = "module m(input logic a, b, rst, x, y, output logic q, p);\n"
    both = "always_ff @(posedge a) q <= x; always_ff @(posedge b) p <= q; "
    found, _ = results(exe, head + both + """
      own: assert property (@(posedge a) x |=> q);
      old: assert property (@(posedge b) q |=> p);
      far: assert property (@(posedge a) q |=> p);
      was: assert property (@(posedge b) 1 |=> p == $past(q));
      three: cover property (@(posedge a) !p ##1 !p ##1 !p && q);
      endmodule""", 5, 1)
    check(found == {"own": ("BOUNDED_SAFE", None), "old": ("BOUNDED_SAFE", None),
                    "far": ("FAILED", 1), "was": ("BOUNDED_SAFE", None),
                    "three": ("COVERED", 2)}, found)
    # A disable condition also counts at a sample with only the other clock. Without x as a
    # reset, only registers of the other clock can cancel the check between two edges.
    found, _ = results(exe, head + both + """
      logic n = 0; always_ff @(posedge b) n <= !n;
      e: assume property (@(posedge a) !n);
      low: assert property (@(posedge a) disable iff (n) 1 ##1 1 |-> !y);
      twice: cover property (@(posedge a) disable iff (n) 1 ##1 1);
      free: cover property (@(posedge a) disable iff (n) y ##1 1);
      never: cover property (@(posedge b) disable iff (!n) !n ##1 n);
      endmodule""", 4, 1)
    check(found == {"low": ("FAILED", 1), "twice": ("COVERED", 1), "free": ("COVERED", 1),
                    "never": ("NOT_REACHED", None)}, found)
    # Some failures need edges of only the other clock between two edges of the property. An
    # attempt has to live on there, and it can also be canceled there.
    gap = """module m(input logic a, b); logic [2:0] n = 0; always_ff @(posedge b) n <= n + 1;
      jump: assert property (@(posedge a) n == 0 |=> n != 2);
      quiet: assert property (@(posedge a) disable iff (n == 1) n == 0 |=> n != 2);
      later: assert property (@(posedge a) disable iff (n == 3) n == 0 |=> n != 2);
      past: assert property (@(posedge a) 1 |=> 3'(n - $past(n)) < 3);
      far: cover property (@(posedge a) n == 0 ##1 n == 3); endmodule"""
    found, report = results(exe, gap, 8, 1)
    check(found == {"jump": ("FAILED", 2), "quiet": ("BOUNDED_SAFE", None),
                    "later": ("FAILED", 2), "past": ("FAILED", 3), "far": ("COVERED", 3)}, found)
    check([row["a"] for row in report["properties"][0]["trace"]] == [1, 0, 1], report)
    for key in ("jump", "past"):
        replay(sim, gap, report, key)
    for key, wanted in (("jump", "BASE_FAILED"), ("quiet", "ALL_UNSAT")):
        line, _ = run(exe, gap, ["--k-induct", key, "m", "3"])
        check(line == wanted, (key, line))
    # The same for an assumption, which excludes n == 2 but not n == 1.
    found, report = results(exe, gap.replace("jump: assert", "jump: assume"), 8, 1)
    check(found["far"] == ("COVERED", 3) and found["past"] == ("FAILED", 3) and
          report["assumptions"] == ["jump"], report)
    found, _ = results(exe, gap.replace("jump: assert", "jump: assume").replace("!= 2", "< 2", 1),
                       8, 1)
    check(found["far"] == ("NOT_REACHED", None) and found["past"][0] == "FAILED", found)
    # An index with $past also goes back to the last edge of the property.
    found, _ = results(exe, """module m(input logic a, b); logic [2:0] n = 0, mem [0:7];
      always_ff @(posedge b) begin n <= n + 1; mem[n] <= n; end
      old: assert property (@(posedge a) n == 1 ##1 n == 3 |-> mem[$past(n)] == 1);
      new_: cover property (@(posedge a) n == 1 ##1 n == 3 && mem[$past(n)] == 2);
      hit: cover property (@(posedge a) n == 1 ##1 n == 3 && mem[$past(n)] == 1);
      endmodule""", 7, 4)
    check(found == {"old": ("BOUNDED_SAFE", None), "new_": ("NOT_REACHED", None),
                    "hit": ("COVERED", 3)}, found)
    # An unknown value stays unknown until the next edge of the property.
    found, report = results(exe, """module m(input logic a, b); logic [2:0] n = 0;
      always_ff @(posedge b) n <= n + 1; wire v = n == 0 ? 1'bx : 1'b0;
      c: cover property (@(posedge a) v ##1 n == 2); endmodule""", 6, 0)
    check(found == {"c": ("COVERED", 2)} and
          [read["sample"] for read in report["properties"][0]["unknown_reads"]] == [0], report)
    # Each sample has an edge, so assumptions that forbid the edges of all clocks end every path.
    found = [run(exe, head + both + f"""
      e: assume property (@(posedge a) 0); f: assume property (@(posedge b) {last});
      g: cover property (@(posedge b) 1); endmodule""", ["m", "4"])[0] for last in (0, 1)]
    check(found == ["INCONSISTENT", "COVERED"], found)
    # Children, interfaces, named properties and default clocks find the clock of their scope.
    text = """interface link(input logic ck); logic v; endinterface
module part(input logic clk, d, output logic q); always_ff @(posedge clk) q <= d;
  default clocking @(posedge clk); endclocking
  seen: cover property (q ##1 !q); now: cover (q); endmodule
module user(link bus, input logic en); logic s = 0;
  always_ff @(negedge bus.ck) s <= en; assign bus.v = s;
  property later; @(negedge bus.ck) en |=> s; endproperty
  p: assert property (later); endmodule
module m(input logic fast, slow, spi, d); logic u, w; wire tick = slow;
  part one(.clk(fast), .d, .q(u)), two(.clk(tick), .d(u), .q(w));
  link l(.ck(spi)); user three(.bus(l), .en(w)); endmodule"""
    found, report = results(exe, text.replace(" now: cover (q);", ""), 6, 0)
    check(set(found) == {"one.seen", "two.seen", "three.p"} and report["clocks"] == [
        {"name": "fast", "edge": "posedge"}, {"name": "slow", "edge": "posedge"},
        {"name": "spi", "edge": "negedge"}], report)
    found, _ = results(exe, """module part(input logic ck, output logic q);
      initial q = 0; always @(posedge ck) q <= 1; endmodule
module m(input logic a, b); logic u, w; part one(.ck(a), .q(u)), two(.ck(b), .q(w));
      same: assert property (@(posedge a) u == w);
      own: assert property (@(posedge a) 1 |=> u);
      other: assert property (@(posedge b) 1 |=> w); endmodule""", 5, 1)
    check(found == {"same": ("FAILED", 1), "own": ("BOUNDED_SAFE", None),
                    "other": ("BOUNDED_SAFE", None)}, found)
    # A reset can also start a process of each clock. It is no clock although it has edges.
    found, report = results(exe, head + """
      always_ff @(posedge a or posedge rst) if (rst) q <= 0; else q <= x;
      always_ff @(posedge b or posedge rst) if (rst) p <= 0; else p <= x;
      r: assert property (@(posedge b) rst |-> !q && !p);
      s: assert property (@(posedge a) q && !rst |=> 1);
      endmodule""", 4, 0)
    check([one["name"] for one in report["clocks"]] == ["a", "b"], report)
    # The process reads its reset, also under another name or as a bit of a register.
    for event, test in (("r", "r"), ("r", "rst"), ("two[1]", "two[1]")):
        found, report = results(exe, head + f"""
      wire r = rst; logic [1:0] two = 0; always_ff @(posedge a) two <= {{two[0], x}};
      always_ff @(posedge b or posedge {event}) if ({test}) p <= 0; else p <= x;
      r0: assert property (@(posedge a) {test} |-> !p);
      r1: assert property (@(posedge a) {test} |-> p); endmodule""", 4, 1)
        check(found == {"r0": ("BOUNDED_SAFE", None), "r1": ("FAILED", 2 if "[" in test else 0)}
              and [one["name"] for one in report["clocks"]] == ["a", "b"], (event, found, report))
    # Immediate checks run at the edges of their process.
    found, report = results(exe, head + """
      always_ff @(posedge a) begin q <= x; if (y) no: assert (!q || !x); end
      always_ff @(posedge b) begin p <= x; yes: cover (p && !q); end endmodule""", 4, 1)
    check(found == {"no": ("FAILED", 0), "yes": ("COVERED", 0)} and
          report["properties"][0]["trace"][0]["a"] == 1 and
          report["properties"][1]["trace"][0]["b"] == 1, found)
    # The registers that the checker adds appear only in proofs, with their clock.
    line, report = run(exe, head + """
      always_ff @(posedge a) q <= x; always_ff @(posedge b) p <= q;
      d: assert property (@(posedge a) disable iff (rst) x |=> q); endmodule""",
                       ["--k-induct", "d", "m", "2"], 0)
    helper, = report["helpers"]
    check(line == "ALL_UNSAT" and helper["clock"] == "a" and helper["next"] == "((!rst) && x)"
          and helper["reset"] == "rst", report)
    # The report leaves out a condition of an unusual form. A part of it would be wrong.
    line, report = run(exe, head + """
      always_ff @(posedge a) q <= x; always_ff @(posedge b) p <= q;
      e: assume property (@(posedge a) disable iff (rst || {y, 1'b0} + 2'd1 == 3) x |=> !p);
      d: assert property (@(posedge a) disable iff (rst || {y, 1'b0} + 2'd1 == 3) x |=> q); endmodule""",
                       ["--k-induct", "d", "m", "2"], 0)
    check(line == "ALL_UNSAT" and report["helpers"] and
          not any({"next", "reset"} & set(helper) for helper in report["helpers"]), report)


def rejected(exe):
    head = "module m(input logic a, b, c, rst, x, y, input logic [1:0] two, output logic q, p);\n"
    one, other = "always_ff @(posedge a) q <= x; ", "always_ff @(posedge b) p <= y; "
    goal = " k: cover property (@(posedge a) q); endmodule"

    def fails(body, message, *args):
        line, report = run(exe, head + body, args or ("m", "4"), 2)
        check(not report and message in line, (body, message, line))
    top = "expected an input of the top module as a clock: "
    fails(one + "wire g = b ^ x; always_ff @(posedge g) p <= y;" + goal,
          top + "g; --stable can hold inputs that select it (design.sv:2:60)")
    fails(one + "always_comb p = q; logic z; always_ff @(posedge p) z <= y;" + goal, top + "p (")
    fails(one + "always_ff @(posedge two[x]) p <= y;" + goal, "expected a signal (design.sv:2:52)")
    fails(one + "always_ff @(posedge two[x] or posedge rst) if (rst) p <= 0; else p <= y;" + goal,
          "expected a signal (design.sv:2:52)")
    fails(one + "always_ff @(posedge two) p <= y;" + goal, "expected a signal (design.sv:2:52)")
    fails(one + "always_ff @(posedge b iff x) p <= y;" + goal,
          "only @(posedge b) is supported (design.sv:2:44)")
    fails(one + "always_ff @(posedge b or posedge c) p <= y;" + goal,
          "expected a clock and one asynchronous reset")
    fails(one + "always_ff @(posedge b or posedge c) if (b) p <= 0; else if (c) p <= y;" + goal,
          "expected a clock and one asynchronous reset")
    fails(one + "logic r = 1; always_ff @(posedge a) r <= 0; always_ff @(posedge b or posedge r)"
          " if (r) p <= 0; else p <= y;" + goal, "with several clocks an asynchronous reset that "
          "starts active requires an initial value of p")
    fails(one + "always_ff @(posedge b) p <= a;" + goal, "unknown signal or clock used as data: a")
    fails(one + "always @(posedge b) q <= y;" + goal, "multiple drivers for q")
    fails(one + other + "k: assert property (@(posedge a) x |=> @(posedge b) y); endmodule",
          "expected one clock in a property, in property k (design.sv:")
    fails(one + other + "sequence s; @(posedge b) y; endsequence "
          "k: cover property (@(posedge a) s); endmodule", "expected one clock in a property")
    fails(one + "always_ff @(posedge b) begin p <= y; k: assert ($past(y)); end endmodule",
          LIMITS[1])
    fails(one + other + "logic mem [0:2]; always_ff @(posedge a) mem[0] <= x; "
          "k: assert property (@(posedge b) 1 |=> mem[$past(two)]); endmodule", LIMITS[0])
    fails(one + other + goal, "--antecedents requires a single clock", "--antecedents", "m", "4")
    fails(one + other + "k: assert property (@(posedge a) !q || x || 1); endmodule",
          "induction requires a single clock", "--induct", "k", "--invariant", "1'b1", "m")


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
    counts = sum((bounded(args.native, rng, sim) for _ in range(args.count)), Counter())
    counts += sum((proved(args.native, rng) for _ in range(args.count)), Counter())
    print("Several clocks:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    args.count = max(args.count // 4, 1)
    counts = compared(args, rng)
    print("Same results with a second clock:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--as"]:
        try:
            sys.exit(stand_in(*sys.argv[2:]))
        except Exception:  # The usual exit code 1 would mean a failed assertion.
            traceback.print_exc()
            sys.exit(99)
    main()
