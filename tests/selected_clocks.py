# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Clocks that registers select while the design runs, as in a multiplexer without glitches.

Logic joins several clocks, and a register or a latch lets each of them through. The joined clock
has an edge if one source starts a pulse while all others are low. The reference model keeps the
level of each input and what each latch holds. If one source ends its pulse at the moment at which
another one starts its own, simulation can go either way, and the model follows both. With --sim
the simulator runs the same designs, and what it does has to be a path of the model.
"""
import argparse
import itertools
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from both_edges import doubled
from clock_periods import arguments, orders, pick
from random_diff import check
from register_clocks import text, value
from several_clocks import facts, recorded, replay, run

LIMITS = ("a process at a clock behind several registers reads a register that another one resets",
          "a reset makes an edge between two samples",
          "expected one process that assigns the clock",
          "the clock of a latch has several sources, one of them behind a register")


def names(e):
    return {e[1]} if e[0] == "v" else set().union(*map(names, e[1:]))


class Selected:
    """A random design with one clock "g" that comes from several sources."""

    def __init__(self, rng, small=False):
        self.rng, self.lines, self.cell = rng, [], False
        self.names = ["c0", "c1"] if rng.random() < .75 else ["c0"]
        self.has_reset = rng.random() < (.2 if small else .4)
        self.first, self.processes, self.goals = {}, [], {}
        self.atoms = [("v", "x")]
        # A clock is an input or a register with the level after its edge. "step" counts the
        # registers in front of it.
        self.clocks = {name: {"step": 0} for name in self.names}
        self.used = {name: set() for name in self.names}
        self.plan(small)
        self.source = self.write()
        # The edges that are still to come, over and over, if the clocks have periods.
        self.options, self.orders = [], (None,)
        if len(self.names) > 1 and rng.random() < .25:
            periods, phases = pick(rng, self.names, 3)
            self.options = arguments(periods, phases, rng)
            edges = tuple((f"{edge} {name}", edge) for name in self.names
                          for level, edge in ((True, "posedge"), (False, "negedge"))
                          if level in self.used[name])
            self.orders = tuple(orders(edges, tuple(periods.items()), tuple(phases.items())))

    def expression(self, depth=1):
        rng = self.rng
        if not depth or rng.random() < .4:
            one = rng.choice(self.atoms)
            return ("!", one) if rng.random() < .4 else one
        return rng.choice("&|^"), self.expression(depth - 1), self.expression(depth - 1)

    def register(self, name, first=...):
        self.first[name] = self.rng.choice([False, False, True, None]) if first is ... else first
        self.atoms.append(("v", name))

    def process(self, clock, level, body, reset=None):
        if clock in self.used:
            self.used[clock].add(level)
        # With a reset nothing tells which of the two signals is the clock if the process reads it.
        if clock == "half" and any("half" in names(e) for _, e in body):
            reset = None
        self.processes.append({"clock": clock, "level": level, "body": body, "reset": reset or {}})

    def maybe_reset(self, name, chance=.6):
        if not self.has_reset or self.rng.random() > chance:
            return {}
        if self.first[name] is None and self.rng.random() < .5:
            self.first[name] = False
        return {name: self.rng.random() < .25}

    def plan(self, small):
        rng = self.rng
        self.register("a")
        if len(self.names) == 1 or rng.random() < .35:
            source, level = rng.choice(self.names), rng.random() < .7
            # The register starts before the edge that lets it through.
            self.rises = rng.random() < .75
            self.register("half", not self.rises)
            self.clocks["half"] = {"step": 1}
            toggle = rng.choice([("!", ("v", "half"))] * 3 + [self.expression()])
            self.process(source, level, [("half", toggle)])
        count = 2 if small or rng.random() < .8 else 3
        sources = [*self.clocks][:count]
        sources += [rng.choice([*self.clocks]) for _ in range(count - len(sources))]
        rng.shuffle(sources)
        good, self.branches = rng.random() < .4, []
        enables = [f"e{i}" for i in range(count)]
        for i, source in enumerate(sources):
            level = self.rises if source == "half" else rng.random() < .8
            kind = rng.choice(["reg", "reg", "two", "any", "latch", "cell"] if source != "half" else
                              ["reg", "reg", "latch", "none"])
            self.branches.append({"source": source, "level": level, "kind": kind})
            if source in self.used:
                self.used[source] = {False, True}
            if kind in ("reg", "two", "any"):
                self.register(enables[i])
            if kind in ("two", "any"):
                self.register(f"f{i}")
        own = [name for name in enables if name in self.first]
        for i, branch in enumerate(self.branches):
            e, f, source, level = ("v", f"e{i}"), ("v", f"f{i}"), branch["source"], branch["level"]
            off = [("!", ("v", name)) for name in own if name != f"e{i}"]
            wish = self.expression()
            for other in off if good else rng.sample(off, rng.randint(0, len(off))):
                wish = "&", wish, other
            branch["enable"] = {"reg": e, "two": ("&", e, ("!", f)), "any": ("|", e, f),
                                "none": None}.get(branch["kind"], wish)
            if branch["kind"] in ("reg", "two", "any"):
                self.process(source, not level, [(e[1], wish)], self.maybe_reset(e[1]))
            if branch["kind"] in ("two", "any"):
                self.process(source, not level, [(f[1], self.expression())],
                             self.maybe_reset(f[1]))
        clock = rng.choice([*self.clocks])
        self.process(clock, rng.random() < .6, [("a", self.expression())], self.maybe_reset("a"))
        # What follows the joined clock.
        self.step = max(self.clocks[one["source"]]["step"] for one in self.branches)
        self.clocks["g"] = {"step": self.step}
        self.high = rng.random() < .7
        self.register("n")
        toggle = "!", ("v", "n")
        self.process("g", True, [("n", rng.choice([toggle, toggle, self.expression(2)]))],
                     self.maybe_reset("n", .8))
        self.gate = self.divided = None
        if not self.step and rng.random() < .3:
            self.gate = self.expression()
            self.clocks["h"] = {"step": 0}
        if not small and rng.random() < .3:
            self.register("t", False)
            self.clocks["t"] = {"step": self.step + 1}
            self.process("g", True, [("t", ("!", ("v", "t")))])
        if "t" in self.clocks or self.gate:
            self.register("k")
            self.process(rng.choice([name for name in ("h", "t") if name in self.clocks]), True,
                         [("k", rng.choice([("!", ("v", "k")), self.expression(2)]))])
        late = [name for name in ("g", "g", "h", "t") if name in self.clocks]
        for key in ("p", "q", "r"):
            kind = "assert" if key == "p" else "cover"
            clock, level = rng.choice([*late, "c0"]), True
            if clock == "c0":
                level = rng.choice([*self.used["c0"]])
            lhs = self.expression() if kind == "assert" or rng.random() < .5 else None
            offset = rng.randint(0, 1) if lhs else 0
            # The last test can also read a value from the start of the attempt.
            old = rng.choice([*self.first, "x"]) if offset and rng.random() < .4 else None
            self.goals[key] = (kind, clock, level, lhs, offset, self.expression(),
                               self.has_reset and rng.random() < .7, old)

    # The source.

    def event(self, clock, level):
        if clock in ("g", "h"):
            level = level == self.high
        return f"{'posedge' if level else 'negedge'} {clock}"

    def write(self):
        rng = self.rng
        ports = [*self.names, "x", *(["rst_n"] * self.has_reset)]
        lines = [f"module m(input logic {', '.join(ports)}, output logic g);"]
        lines += [f"  logic {name}{'' if first is None else f' = {int(first)}'};"
                  for name, first in self.first.items()]
        terms = []
        for i, one in enumerate(self.branches):
            source, level = one["source"], one["level"]
            ck, enable = source if level else f"~{source}", one["enable"] and text(one["enable"])
            if one["kind"] == "cell":
                self.cell = True
                lines.append(f"  wire g{i}; gate u{i}(.clk({ck}), .en({enable}), .o(g{i}));")
                terms.append((f"g{i}", f"~g{i}"))
                continue
            if one["kind"] == "latch":
                lines.append(f"  logic l{i}; always_latch if ({'!' if level else ''}{source}) "
                             f"l{i} = {enable};")
                enable = f"l{i}"
            if not enable:
                terms.append((ck, f"~{source}" if level else source))
                continue
            low = source if not level else f"!{source}"
            pair = f"({ck} & {enable})", f"({low} | !{enable})"
            if rng.random() < .3:
                lines.append(f"  wire g{i} = {pair[0]};")
                pair = f"g{i}", f"~g{i}"
            terms.append(pair)
        rng.shuffle(terms)
        joined = " | ".join(one for one, _ in terms), " & ".join(one for _, one in terms)
        bits = [f"{{{', '.join(some)}}}" for some in zip(*terms)]
        # Either form can be written as the opposite of the other one, or with one operator.
        plain = rng.random() < .7
        if rng.random() < .2:
            lines.append(f"  assign g = {'|&'[not self.high]}{bits[not self.high]};" if plain else
                         f"  assign g = ~{'|&'[self.high]}{bits[self.high]};")
        else:
            lines.append(f"  assign g = {joined[not self.high]};" if plain else
                         f"  assign g = ~({joined[self.high]});")
        if self.gate:
            lines.append(f"  logic lh; always_latch if ({'!' * self.high}g) lh = "
                         f"{text(self.gate)};")
            lines.append(f"  wire h = g {'& lh' if self.high else '| !lh'};")
        for one in self.processes:
            body = " ".join(f"{name} <= {text(e)};" for name, e in one["body"])
            event = self.event(one["clock"], one["level"])
            if one["reset"]:
                start = " ".join(f"{name} <= {int(v)};" for name, v in one["reset"].items())
                body = f"if (!rst_n) begin {start} end else begin {body} end"
                event += " or negedge rst_n"
            lines.append(f"  always_ff @({event}) {body}")
        for key, (kind, clock, level, lhs, offset, test, disabled, old) in self.goals.items():
            last = f"({text(test)} != $past({old}))" if old else text(test)
            if kind == "assert":
                body = f"{text(lhs)} {'|=>' if offset else '|->'} {last}"
            else:
                body = (f"{text(lhs)} ##{offset} " if lhs else "") + last
            event = f"@({self.event(clock, level)}){' disable iff (!rst_n)' * disabled}"
            lines.append(f"  {key}: {kind} property ({event} {body});")
        cell = ("module gate(input logic clk, en, output logic o); logic l;\n"
                "  always_latch if (!clk) l = en;\n  assign o = clk & l; endmodule\n")
        return cell * self.cell + "\n".join([*lines, "endmodule"]) + "\n"

    # The reference.

    def starts(self, balanced):
        free = [name for name, first in self.first.items() if first is None]
        level = [f"level {name}" for name in self.names if len(self.used[name]) > 1]
        held = [f"held {i}" for i, one in enumerate(self.branches) if self.latched(one)]
        for row in itertools.product((False, True), repeat=len(free + level + held)):
            yield {name: bool(first) for name, first in self.first.items()} | \
                dict(zip(free + level + held, row)) | {"balanced": balanced}

    @staticmethod
    def latched(branch):
        return branch["kind"] in ("latch", "cell")

    def reset(self, state):
        return state | {name: v for one in self.processes for name, v in one["reset"].items()}

    def results(self, state, inputs, ticks):
        """Each next state with the clocks that had an edge, for all choices."""
        key = tuple(state.items()), inputs["x"], ticks, inputs.get("rst_n")
        if key not in self.known:
            found, open_ = [], [()]
            while open_:
                picks, asked = open_.pop(), []

                def pick():
                    asked.append(picks[len(asked)] if len(asked) < len(picks) else False)
                    return asked[-1]
                after, edges = self.sample(state, inputs, ticks, pick)
                open_ += [(*asked[:i], True) for i in range(len(picks), len(asked))]
                if (after, edges) not in found:
                    found.append((after, edges))
            self.known[key] = found
        return self.known[key]

    def sample(self, state, inputs, ticks, pick):
        old = state | inputs
        now, edges, balanced = dict(state), set(), state["balanced"]
        for name in ticks:
            level = f"level {name}"
            to = not state[level] if level in state else next(iter(self.used[name]))
            edges.add((name, to))
            if level in state:
                now[level] = to
        # Whether each source passes on a pulse before the sample.
        before, begun = [], None
        for i, one in enumerate(self.branches):
            source = one["source"]
            level = state["half" if source == "half" else f"level {source}"] == one["level"]
            enable = state[f"held {i}"] if self.latched(one) else \
                one["enable"] is None or value(one["enable"], old.get)
            before.append(level and enable)
        for step in range(3):
            view = old if balanced else now | inputs
            if step and now["half" if "half" in now else "a"] != state.get("half") and \
                    "half" in now and step == 1:
                edges.add(("half", now["half"]))
            for i, one in enumerate(self.branches):
                if self.clocks[one["source"]]["step"] != step or \
                        (one["source"], one["level"]) not in edges:
                    continue
                enable = one["enable"] is None or value(one["enable"], old.get)
                if self.latched(one):
                    now[f"held {i}"] = enable
                if not enable or begun is not None:
                    continue
                begun = i
                free, glitch = True, False
                for j, other in enumerate(self.branches):
                    if j == i or not before[j]:
                        continue
                    at = self.clocks[other["source"]]["step"]
                    ends = at <= step and (other["source"], not other["level"]) in edges
                    if at == step or balanced:
                        glitch = glitch or ends or at > step
                        free = free and (ends or at > step)
                    else:
                        free = free and ends
                if free and glitch:
                    free = pick()
                if free:
                    edges.add(("g", True))
                    joined = step
                    if self.gate and (pick() if glitch else value(self.gate, old.get)):
                        edges.add(("h", True))
            if ("g", True) in edges and "t" in now and step == joined + 1 and \
                    now["t"] and not state["t"]:
                edges.add(("t", True))
            new = {}
            for one in self.processes:
                clock = one["clock"], one["level"]
                at = {"g": step if ("g", True) in edges and joined == step else -1,
                      "h": step if ("h", True) in edges and joined == step else -1,
                      "t": joined + 1 if ("t", True) in edges else -1
                      }.get(one["clock"], self.clocks[one["clock"]]["step"])
                if clock not in edges or at != step:
                    continue
                if one["reset"] and not inputs["rst_n"]:
                    new |= one["reset"]
                else:
                    new |= {name: value(e, view.get) for name, e in one["body"]}
            now |= new
        return now, frozenset(edges)

    def paths(self, balanced):
        """Each start. The next edge of a clock tells its level."""
        for state in self.starts(balanced):
            for order in self.orders:
                edges = [edge for some in order or () for edge in some]
                if order is None or all(
                        state.get(f"level {name}") in (None, next(
                            edge for edge in edges if edge.endswith(name)) == f"negedge {name}")
                        for name in self.names):
                    yield tuple(state.items()), frozenset(), order

    def follows(self, state, ticks, order):
        """Whether these inputs can have an edge now, and what comes later."""
        if order is None:
            return True, None
        now = {(not state[f"level {name}"] if f"level {name}" in state else
                next(iter(self.used[name])), name) for name in ticks}
        return ({f"{'posedge' if level else 'negedge'} {name}" for level, name in now} == order[0],
                order[1:] + order[:1])

    def observe(self, pending, frame, edges, pulse=False):
        found, rest = set(), set()
        for key, age, past in pending | {(key, 0, False) for key in self.goals}:
            kind, clock, level, lhs, offset, test, disabled, old = self.goals[key]
            if disabled and (not frame["rst_n"] or pulse and age):
                continue
            if (clock, level) not in edges:
                rest |= {(key, age, past)} if age else set()
            elif not age and lhs and not value(lhs, frame.get):
                continue
            elif age < offset:
                rest.add((key, age + 1, bool(old and frame[old])))
            elif (value(test, frame.get) != past) == (kind == "cover"):
                found.add(key)
        return found, frozenset(rest)

    def moves(self):
        ticks = [frozenset(some) for n in range(1, len(self.names) + 1)
                 for some in itertools.combinations(self.names, n)]
        resets = [(True, False), (True, True), (False, False)] if self.has_reset else [(1, 0)]
        return [({"x": x} | ({"rst_n": rst} if self.has_reset else {}), some, pulse)
                for x in (False, True) for rst, pulse in resets for some in ticks]

    def explore(self, balanced, depth=None):
        self.known, first, t = {}, {}, 0
        layer = {*self.paths(balanced)}
        seen, moves = set(layer), self.moves()
        while layer and t != depth:
            fresh = set()
            for state, pending, order in layer:
                for inputs, ticks, pulse in moves:
                    frame = dict(state)
                    fits, later = self.follows(frame, ticks, order)
                    if not fits:
                        continue
                    if pulse or not inputs.get("rst_n", True):
                        frame = self.reset(frame)
                    for after, edges in self.results(frame, inputs, ticks):
                        events, rest = self.observe(pending, frame | inputs, edges, pulse)
                        for key in events:
                            first.setdefault(key, t)
                        fresh.add((tuple(after.items()), rest, later))
            layer = fresh if depth else fresh - seen
            seen |= fresh
            t += 1
        return first

    def follow(self, key, trace, pulses, balanced, high):
        """The events at the end of a trace, and whether they are the same for every choice."""
        self.known, only = {}, True
        still = {name: name in high for name in self.names if len(self.used[name]) > 1 and
                 not any(row[f"posedge {name}"] or row[f"negedge {name}"] for row in trace)}
        paths = {path for path in self.paths(balanced)
                 if all((f"level {name}", level) in path[0] for name, level in still.items())}
        ends = set()
        for t, row in enumerate(trace):
            inputs = {"x": row["x"] == 1} | ({"rst_n": row["rst_n"] == 1} if self.has_reset else {})
            fresh = set()
            for state, pending, order in paths:
                frame, some = dict(state), set()
                for name in self.names:
                    if len(self.used[name]) < 2:
                        some |= {name} if row.get(name, 1) else set()
                        continue
                    up, down = row[f"posedge {name}"], row[f"negedge {name}"]
                    if up and frame[f"level {name}"] or down and not frame[f"level {name}"]:
                        break
                    some |= {name} if up or down else set()
                else:
                    if t in pulses or not inputs.get("rst_n", True):
                        frame = self.reset(frame)
                    fits, later = self.follows(dict(state), some, order)
                    if not fits or any(frame[name] != (row[name] == 1) for name in self.first):
                        continue
                    for after, edges in self.results(frame, inputs, frozenset(some)):
                        events, rest = self.observe(pending, frame | inputs, edges, t in pulses)
                        if t == len(trace) - 1:
                            ends.add(key in events)
                        fresh.add((tuple(after.items()), rest, later))
            paths = fresh
            if t == len(trace) - 1:
                only = ends == {True}
        return True in ends, only


def marks(entry):
    return {name for read in entry.get("unknown_reads", []) for name in read if name != "sample"}


def witness(design, p, key, trace, first):
    balanced = p.get("balanced_clocks", False)
    check(len(trace) - 1 == min(one.get(key, 99) for one in first), (design.source, key, first, p))
    check(balanced == (first[0].get(key) != len(trace) - 1), (design.source, key, first, p))
    pulses = {one["before_sample"] for one in p.get("reset_pulses", [])}
    found, only = design.follow(key, trace, pulses, balanced, p.get("high_clocks", []))
    check(found, (design.source, key, p))
    # Without a mark the witness holds in any order.
    check(only or marks(p), (design.source, key, p))
    return "balanced" if balanced else "marked" if marks(p) else "plain"


def explored(design, depth=None):
    first = [design.explore(False, depth)]
    late = any(clock["step"] for clock in design.clocks.values())
    return first + ([design.explore(True, depth)] if late else [])


def refused(line, design):
    check(any(limit in line for limit in LIMITS), (design.source, line))
    return Counter(rejected=1)


def bounded(exe, rng, sim):
    design, depth, counts = Selected(rng), rng.randint(4, 7), Counter(designs=1)
    counts["with periods"] += bool(design.options)
    line, report = run(exe, design.source, [*design.options, "m", str(depth)])
    if not report:
        return refused(line, design)
    first = explored(design, depth)
    for p in report["properties"]:
        key = p["id"]
        hit = p["status"] in ("FAILED", "COVERED")
        check(hit == any(key in one for one in first), (design.source, key, first, p))
        if not hit:
            counts["not reached"] += 1
            continue
        kind = witness(design, p, key, p["trace"], first)
        counts[kind] += 1
        clock, level = design.goals[key][1:3]
        if kind == "plain" and design.event(clock, level).startswith("posedge"):
            free = {name for name, start in design.first.items() if start is None}
            replay(sim, design.source, report, key, sorted(free))
            counts["replayed" if sim else "exported"] += 1
    return counts


def proved(exe, rng):
    design, counts = Selected(rng, True), Counter()
    line, report = run(exe, design.source, [*design.options, "m", "30"])
    if not report:
        return refused(line, design)
    first = explored(design)
    for p in report["properties"]:
        reached = [one[p["id"]] for one in first if p["id"] in one]
        check(p.get("sample") == min(reached, default=None), (design.source, first, p))
    line, report = run(exe, design.source, [*design.options, "--find-invariant", "p", "m"])
    reached = any("p" in one for one in first)
    check(line == ("FAILED" if reached else "INVARIANT_FOUND"), (design.source, first, line))
    counts[line] += 1
    line, report = run(exe, design.source,
                       [*design.options, "--k-induct", "p", "m", str(rng.randint(1, 3))])
    check(line != "ALL_UNSAT" or not reached, (design.source, line))
    counts[line] += 1
    return counts


def simulated(exe, rng, sim, samples=60):
    """The simulator chooses one order of its own. The reference must know it."""
    design = Selected(rng)
    line, report = run(exe, design.source, ["m", "2"])
    if not report:
        return refused(line, design)
    # Nothing gives a latch or a register a value before the first sample.
    design.first = {name: bool(first) for name, first in design.first.items()}
    design.goals, design.known = {}, {}
    source, regs = design.write(), [*design.first]
    # At the start all sources are low, so that no clock has an edge at time 0.
    levels = {name: False for name in design.names}
    for one in design.branches:
        if one["source"] in levels:
            levels[one["source"]] = not one["level"]
    if any(levels[one["source"]] == one["level"] for one in design.branches
           if one["source"] in levels):
        return Counter(skipped=1)
    inputs = ["x", *(["rst_n"] * design.has_reset)]
    single = {name: next(iter(design.used[name])) for name in design.names
              if len(design.used[name]) < 2}
    levels |= {name: not level for name, level in single.items()}
    states = {tuple(s.items()) for s in design.starts(False)
              if all(s.get(f"level {name}", levels[name]) == levels[name] for name in levels)}
    lines = ["module tb;", *(f"  logic {name} = {int(v)};" for name, v in levels.items()),
             *(f"  logic {name} = 1;" for name in inputs),
             "  m dut(.*, .g());", "  initial begin"]
    # At time 0 the clocks go from X to their level. Take back what this does.
    lines += ["    #5; " + " ".join(f"force {{dut.{n}}} = {int(v)};"
                                    for n, v in design.first.items()),
              "    #5; " + " ".join(f"release {{dut.{n}}};" for n in regs)]
    steps = []
    for _ in range(samples):
        row = {name: rng.random() < (.5 if name == "x" else .9) for name in inputs}
        some = rng.sample(design.names, rng.randint(1, len(design.names)))
        steps.append((row, some))
        lines += ["    " + " ".join(f"{n} = {int(v)};" for n, v in row.items()) + " #5;",
                  '    $display("at %b", {' + ", ".join(f"dut.{n}" for n in regs) + "});"]
        for name in some:
            levels[name] = not levels[name]
        # All at once or one after the other, at the same time.
        if rng.random() < .5:
            lines.append(f"    {{{', '.join(some)}}} = {len(some)}'b" +
                         "".join(str(int(levels[name])) for name in some) + "; #5;")
        else:
            lines.append("    " + " ".join(f"{n} = {int(levels[n])};" for n in some) + " #5;")
        for name in {*some} & {*single}:
            levels[name] = not levels[name]
            lines.append(f"    {name} = {int(levels[name])};")
    lines += ["    $finish;", "  end", "endmodule"]
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "t.sv").write_text(source + "\n".join(lines) + "\n")
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--top=tb", "t.sv"], cwd=tmp, text=True,
                           capture_output=True, timeout=60)
    found = re.findall(r"^at ([01x]+)$", r.stdout, re.M)
    check(len(found) == samples and "x" not in "".join(found), (source, r))
    choices = 0
    for (row, some), digits in zip(steps, found):
        fresh, many = set(), False
        for state in states:
            frame = dict(state)
            if not row.get("rst_n", True):
                frame = design.reset(frame)
            if any(frame[name] != (digit == "1") for name, digit in zip(regs, digits)):
                continue
            after = {tuple(one.items()) for one, _ in design.results(frame, row, frozenset(some))}
            many = many or len(after) > 1
            fresh |= after
        check(fresh, (source, row, some, digits, states))
        choices += many
        states = fresh
    return Counter({"simulated samples": samples, "with a choice": choices})


GATES = """logic kf_on = 1, kf_off = 0;
  always_ff @(negedge kf_a) kf_on <= 1;
  always_ff @(negedge kf_b) kf_off <= 0;
  wire clk = (kf_a & kf_on) | (kf_b & kf_off);"""
CELLS = """wire [1:0] kf_g; logic [1:0] kf_l;
  always_latch if (!kf_a) kf_l[0] = 1;
  always_latch if (!kf_b) kf_l[1] = 0;
  assign kf_g = {kf_b, kf_a} & kf_l;
  wire clk = |kf_g;"""


def compared(args, rng):
    """Designs of other tests behind a multiplexer that never switches."""
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        # After an assumption has ended all paths of one clock, the other one can still go on.
        if {"--k-induct", "--induct"} & {*options} or "module m(" not in source or \
                "negedge clk" in source or (wanted and wanted[0] == "INCONSISTENT"):
            continue
        options = [option for option in options if option != "--antecedents"]
        if "--find-invariant" not in options:
            if int(options[-1]) > 32:
                continue
            options[-1] = str(2 * int(options[-1]))
        start = source.index("module m(")
        end = source.index(");", start)
        head, count = re.subn(r"input logic clk\b", "input logic kf_a, kf_b", source[start:end])
        if count != 1:
            continue
        for logic in (GATES, CELLS):
            design = source[:start] + head + ");\n  " + logic + source[end + 2:]
            line, report = run(args.native, design, options)
            found = facts(report) if report else None
            if found:
                found = *found[:2], [(*goal[:3], goal[3] and goal[2] == 0) for goal in found[2]]
            check(found == (wanted and doubled(wanted)), (design, options, wanted, found, line))
            counts["rejected" if code == 2 and not wanted else "same"] += 1
    return counts


CELL = """module gate(input logic clk, en, output logic o); logic l;
  always_latch if (!clk) l = en;
  assign o = clk & l; endmodule
"""
HEAD = "module m(input logic c0, c1, x, sel, rst_n, output logic g);\n"
# Either clock can only start once the other one is off. With both clocks at one moment "sel" is
# the same for both registers.
SWITCH = """  logic e0 = 1, e1 = 0;
  always_ff @(negedge c0 or negedge rst_n) if (!rst_n) e0 <= 1; else e0 <= !sel & !e1;
  always_ff @(negedge c1 or negedge rst_n) if (!rst_n) e1 <= 0; else e1 <= sel & !e0;
"""
# A register more for each side, so that "sel" can change in between.
LATER = """  logic a0 = 1, a1 = 0, e0 = 1, e1 = 0;
  always_ff @(posedge c0 or negedge rst_n) if (!rst_n) a0 <= 1; else a0 <= !sel & !e1;
  always_ff @(negedge c0 or negedge rst_n) if (!rst_n) e0 <= 1; else e0 <= a0;
  always_ff @(posedge c1 or negedge rst_n) if (!rst_n) a1 <= 0; else a1 <= sel & !e0;
  always_ff @(negedge c1 or negedge rst_n) if (!rst_n) e1 <= 0; else e1 <= a1;
"""
USE = """
  logic [2:0] n = 0;
  always_ff @(posedge g or negedge rst_n) if (!rst_n) n <= 0; else n <= n + 1;
  default disable iff (!rst_n);
  p: assert property (@(negedge c0) !(e0 & e1));
  q: assert property (@(negedge c1) !(e0 & e1));
  r: assert property (@(posedge g) !(e0 & e1));
  s: assert property (@(posedge g) n < 6 |=> n != 0);
  c: cover property (@(posedge g) n == 2 && e1);
endmodule
"""
JOIN = "  assign g = (c0 & e0) | (c1 & e1);"


def facts_of(exe, source, depth, *options):
    line, report = run(exe, source, [*options, "m", str(depth)])
    check(report, (source, line))
    return report, {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}


def directed(exe, sim):
    # Every way to write the same clock.
    safe = {name: ("BOUNDED_SAFE", None) for name in "pqrs"} | {"c": ("COVERED", 5)}
    pair = "  wire [1:0] ck = {c1, c0}, en = {e1, e0};"
    for text in (JOIN, "  assign g = ~(~(c0 & e0) & ~(c1 & e1));",
                 "  assign g = !((!c0 || !e0) && (!c1 || !e1));",
                 "  wire g0 = c0 & e0, g1 = c1 & e1; assign g = g0 | g1;",
                 "  wire h; assign g = ~h; assign h = ~((c0 & e0) | (c1 & e1) | 1'b0);",
                 "  assign g = |({c1, c0} & {e1, e0});", "  assign g = ~&{~(c0 & e0), !(c1 & e1)};",
                 pair + " assign g = |(ck & en);", pair + " assign g = ~&(~ck | ~en);",
                 pair + " wire [1:0] o; for (genvar i = 0; i < 2; i++) assign o[i] = ck[i] & en[i];"
                 "assign g = |o;",
                 " wire [1:0] o; gate u[1:0](.clk({c1, c0}), .en({e1, e0}), .o(o)); assign g = |o;",
                 "  wire a, b; gate u(c0, e0, a); assign b = c1 & e1; assign g = a | b;"):
        source = CELL + HEAD + SWITCH + text + USE
        report, found = facts_of(exe, source, 12)
        check(found == safe, (source, found))
        check("clock" not in report and [*map(tuple, map(dict.values, report["clocks"]))] == [
            (name, edge) for name in ("c0", "c1") for edge in ("posedge", "negedge")], report)
    source = HEAD + SWITCH + JOIN + USE
    replay(sim, source, facts_of(exe, source, 12)[0], "c")
    for key in "pqr":
        line, report = run(exe, source, ["--find-invariant", key, "m"])
        check(line == "INVARIANT_FOUND", (key, line, report))
    line, report = run(exe, source, [arg for key in "pqr" for arg in ("--k-induct", key)] +
                       ["m", "2"])
    check(line == "ALL_UNSAT", (line, report))
    source = HEAD + LATER + JOIN + USE
    report, found = facts_of(exe, source, 12)
    check(found == safe | {name: ("FAILED", 5) for name in "pqr"}, (source, found))
    # The simulator has no properties at a falling edge.
    for key in "pqr":
        replay(sim if key == "r" else None, source, report, key)

    # One source starts a pulse while the other one ends its own. Either order is possible.
    source = """module m(input logic c0, c1, output logic g);
  logic e0 = 1, e1 = 1, y = 0, z = 0, w = 0; logic [1:0] n = 0;
  always_ff @(negedge c0) e0 <= 1;
  always_ff @(negedge c1) e1 <= 1;
  assign g = (c0 & e0) | (c1 & e1);
  always_ff @(posedge g) n <= n + 1;
  always_ff @(posedge c1) if (!w) w <= !z;
  always_ff @(negedge c0) if (!z) begin z <= 1; y <= w; end
  a: cover property (@(negedge c1) w && z && !y && n == 0);
  b: cover property (@(negedge c1) w && z && !y && n == 1);
  c: cover property (@(negedge c1) w && z && !y && n == 2);
endmodule
"""
    report, found = facts_of(exe, source, 6)
    # At first "c0" can be high without an edge of its own.
    check(found == {"a": ("COVERED", 1), "b": ("COVERED", 1), "c": ("COVERED", 2)}, found)
    for p, name in zip(report["properties"], ("no_glitch", "glitch", "glitch"), strict=True):
        check(p["unknown_reads"] == [{name: "g", "sample": p["sample"] - 1}], p)

    # The same with two registers that change at one edge, and with one that rises just after the
    # input has fallen. Only in hardware with a balanced clock tree these two can meet.
    source = """module m(input logic c0, output logic g);
  logic h0 = 0, h1 = 0; logic [1:0] n = 0;
  always_ff @(posedge c0) begin h0 <= !h0; h1 <= h0; end
  assign g = h0 | h1;
  always_ff @(posedge g) n <= n + 1;
  a: cover property (@(posedge c0) h1 && n == 1);
  b: cover property (@(posedge c0) h1 && n == 2);
endmodule
"""
    later = """module m(input logic c0, c1, output logic g);
  logic slow = 0, e = 1, up = 0, late = 0, over = 0; logic [1:0] n = 0;
  always_ff @(posedge c0) slow <= up;
  always_ff @(negedge c1) begin e <= 1; if (!slow) late <= 1; else over <= 1; end
  assign g = slow | (c1 & e);
  always_ff @(posedge g) n <= n + 1;
  always_ff @(posedge c1) up <= 1;
  z: assume property (@(negedge c1) up);
  a: cover property (@(posedge c0) slow && late && !over && n == 1);
  b: cover property (@(posedge c0) slow && late && !over && n == 2);
endmodule
"""
    for design, wanted in ((source, [({"no_glitch"}, False), ({"glitch"}, False)]),
                           (later, [({"no_glitch"}, True), (set(), False)])):
        report, found = facts_of(exe, design, 6)
        goals = [p for p in report["properties"] if p["id"] != "z"]
        check(found == {"a": ("COVERED", 2), "b": ("COVERED", 2)} and
              [(marks(p), "balanced_clocks" in p) for p in goals] == wanted, report)

    # The pulse of a register counts as one that can end at any edge of another source.
    source = CELL + """module m(input logic c0, c1, x, y, output logic g);
  logic slow = 0, e = 1, was = 0, bad = 0, up = 0; logic [1:0] n = 0, w = 0; wire a;
  always_ff @(posedge c0) if (y) slow <= 1;
  gate u(slow, x, a);
  always_ff @(negedge c1) e <= 1;
  assign g = a | (c1 & e);
  always_ff @(posedge g) n <= n + 1;
  always_ff @(posedge c1) begin up <= 1; if (was) w <= w + 1; else bad <= 1; end
  always_ff @(negedge c0) was <= slow;
  z: assume property (@(negedge c1) up);
  p: assert property (@(posedge c0) w == 1 && !bad |-> n == 1);
  q: cover property (@(posedge c0) w == 1 && !bad);
endmodule
"""
    report, found = facts_of(exe, source, 6)
    p, = [p for p in report["properties"] if p["id"] == "p"]
    check(found == {"p": ("FAILED", 3), "q": ("COVERED", 3)} and marks(p) == {"glitch"} and
          p["balanced_clocks"], report)

    # A divider behind the switch has one edge for each of its own, whatever source made it.
    source = """module m(input logic c0, c1, x, y, output logic g);
  logic half = 0, e = 1, t = 0, a = 0, k = 0, j = 0; logic [1:0] n = 0;
  always_ff @(posedge c0) begin half <= !half; a <= x; end
  always_ff @(negedge c1) e <= y;
  assign g = half | (c1 & e);
  always_ff @(posedge g) begin t <= !t; n <= n + 1; end
  always_ff @(posedge t) begin k <= a; j <= !j; end
  p: assert property (@(posedge c0) t == n[0]);
  q: assert property (@(posedge c0) j == (n[1] ^ n[0]));
  r: cover property (@(posedge c0) k && n == 1 && !half);
endmodule
"""
    found = facts_of(exe, source, 8)[1]
    check(found == {"p": ("BOUNDED_SAFE", None), "q": ("BOUNDED_SAFE", None),
                    "r": ("COVERED", 2)}, found)

    # Which clock has an edge is open, but no X comes from there.
    source = """module m(input logic c0, c1, x, output logic g);
  logic l0, l1, u; logic [1:0] n = 0;
  always_latch if (!c0) l0 = x;
  always_latch if (!c1) l1 = !x;
  assign g = (c0 & l0) | (c1 & l1);
  always_ff @(posedge g) begin n <= n + 1; u <= x; end
  p: assert property (@(posedge g) (n === 1) == (n == 1));
  q: assert property (@(posedge g) n != 0 |-> (u === 1) == (u == 1));
  r: assert property (@(posedge g) (u === 1) == (u == 1));
endmodule
"""
    found = facts_of(exe, source, 6)[1]
    check(found == {"p": ("BOUNDED_SAFE", None), "q": ("BOUNDED_SAFE", None),
                    "r": ("FAILED", 0)}, found)

    # Without an edge in the trace the report tells that a source is high all the time.
    source = """module m(input logic c0, c1, output logic g);
  logic e0 = 1, e1 = 1; logic n = 0;
  always_ff @(negedge c0) e0 <= 1;
  always_ff @(negedge c1) e1 <= 1;
  assign g = (c0 & e0) | (c1 & e1);
  always_ff @(posedge g) n <= 1;
  z: assume property (@(posedge c0 or negedge c0) 0);
  p: assert property (@(posedge c1) 1 |=> n);
  q: cover property (@(posedge c1) n);
endmodule
"""
    report, found = facts_of(exe, source, 6)
    check(found == {"p": ("FAILED", 2), "q": ("COVERED", 2)}, found)
    p, q = report["properties"]
    check(p["high_clocks"] == ["c0"] and "unknown_reads" not in p and "high_clocks" not in q,
          report)
    replay(sim, source, report, "p")
    replay(sim, source, report, "q")

    # Any number of sources, each bit of a register at its own clock.
    for n, first in ((2, 5), (3, 4), (5, 4)):
        source = f"""module m(input logic [{n - 1}:0] ck, sel, input logic rst_n, output logic g);
  logic [{n - 1}:0] e = 1; wire [{n - 1}:0] o;
  for (genvar i = 0; i < {n}; i++) begin
    always_ff @(negedge ck[i] or negedge rst_n) if (!rst_n) e[i] <= i == 0;
      else e[i] <= sel[i] & ~|(e & ~({n}'d1 << i));
    assign o[i] = ck[i] & e[i];
  end
  assign g = |o;
  logic [1:0] k = 0;
  always_ff @(posedge g or negedge rst_n) if (!rst_n) k <= 0; else k <= k + 1;
  c: cover property (@(posedge g) disable iff (!rst_n) k == 2 && !e[0]);
endmodule
"""
        found = facts_of(exe, source, 7)[1]
        check(found == {"c": ("COVERED", first)}, (n, found))

    # A joined clock can be a source itself, and nothing changes if it is written in one step.
    goals = []
    for text in ("wire h = (c0 & e[0]) | (c1 & e[1]); assign g = h | (c2 & e[2]);",
                 "wire h; assign g = (c0 & e[0]) | (c1 & e[1]) | (c2 & e[2]); "
                 "assign h = |({c1, c0} & e[1:0]);"):
        source = f"""module m(input logic c0, c1, c2, input logic [2:0] sel, output logic g);
  logic [2:0] e = 1; logic [1:0] n = 0, k = 0;
  {text}
  always_ff @(negedge c0) e[0] <= sel[0] & ~|e[2:1];
  always_ff @(negedge c1) e[1] <= sel[1] & ~e[2] & ~e[0];
  always_ff @(negedge c2) e[2] <= sel[2] & ~|e[1:0];
  always_ff @(posedge g) n <= n + 1;
  always_ff @(posedge h) k <= k + 1;
  a: assert property (@(posedge g) n == k);
  b: cover property (@(posedge h) n == 3 && k == 2);
  c: cover property (@(posedge g) n == 2 && k == 0);
endmodule
"""
        goals.append(facts_of(exe, source, 8)[1])
    check(goals[0] == goals[1] and goals[0]["a"][0] == "FAILED" and
          goals[0]["b"][0] == goals[0]["c"][0] == "COVERED", goals)

    # The files of a proof explain the registers for the gates.
    source = CELL + """module m(input logic c0, c1, sel, output logic g);
  logic e0 = 0, e1 = 0, n = 0; wire [1:0] w;
  always_ff @(posedge c0) e0 <= !sel & !e1;
  always_ff @(posedge c1) e1 <= sel & !e0;
  gate u0(c0, e0, w[0]); gate u1(c1, e1, w[1]);
  assign g = |w;
  always_ff @(posedge g) n <= !n;
  p: assert property (@(posedge g) n |=> !n);
  q: assert property (@(posedge g) !n);
endmodule
"""
    check(run(exe, source, ["--find-invariant", "p", "m"])[0] == "INVARIANT_FOUND", source)
    line, report = run(exe, source, ["--k-induct", "p", "m", "1"])
    frames = report["checks"]["step"]["frames"]
    check(line == "STEP_SAT" and [one["clock"] for one in report["open_gates"]] == ["w[0]", "w[1]"]
          and all(one["name"] in frame for one in report["open_gates"] for frame in frames), report)
    report = facts_of(exe, source, 6)[0]
    check("open_gates" not in report and not any(
        "open" in name for name in [*report["signals"], *report["properties"][1]["trace"][0]]),
          report)


def rejected(exe):
    def fails(body, message, use=" always_ff @(posedge g) q <= x; k: cover property "
                                 "(@(posedge g) q); endmodule", options=("m", "4")):
        head = CELL + "module m(input logic c0, c1, x, s, rst_n, output logic q); wire g;\n"
        line, report = run(exe, head + body + use, [*options], 2)
        check(not report and message in line, (body, message, line))
    clock = "expected an input of the top module as a clock: g"
    latch = "expected a latch that holds the enable of the gated clock g"
    regs = "logic e = 0, f = 0; always_ff @(negedge c0) e <= x; always_ff @(negedge c1) f <= x; "
    # These can change while the clock is high, which makes an edge of its own.
    fails("logic e = 0; always_ff @(posedge c0) e <= x; assign g = e ? c1 : c0;", clock)
    fails("logic e = 0, f = 0; always_ff @(posedge c0) e <= x; always_ff @(negedge c1) f <= x; "
          "assign g = (c0 & e) | (c1 & f);", latch)
    fails(regs + "assign g = (c0 & f) | (c1 & e);", latch)
    fails(regs + "assign g = (c0 & e & x) | (c1 & f);", clock)
    fails(regs + "assign g = (c0 & e) | (c1 & s);", clock + "; --stable can hold signals")
    fails("logic [1:0] e = 0; always_ff @(negedge c0) e <= {2{x}}; "
          "assign g = |({c1, c0} & e);", latch)
    # The enable is logic of registers, so only their processes tell.
    count = "logic [1:0] n = 0; always_ff @(%s) n <= n + 1; " + regs
    for test in ("n == 1", "n[0] ^ e", "!n"):
        for edge in ("posedge c0", "negedge c1", "posedge c1"):
            fails(count % edge + f"assign g = (c0 & ({test})) | (c1 & f);", latch)
        fails(count % "posedge c0" + f"assign g = c0 & ({test});", latch)
        run(exe, "module m(input logic c0, c1, x, output logic q); wire g; " +
            count % "negedge c0" + f"assign g = (c0 & ({test})) | (c1 & f); always_ff "
            "@(posedge g) q <= x; k: cover property (@(posedge g) x); endmodule", ["m", "4"], 0)
    # While one source is high, the latch is closed at the edges of the other one.
    late = "expected reads of a latch only at the edges of its clock: l"
    joined = "assign g = (c0 & e) | (c1 & f); logic l, r; "
    fails(regs + joined + "always_latch if (!g) l = x; always_ff @(posedge c0) r <= l;", late)
    fails(regs + joined + "always_latch if (!c0) l = x; always_ff @(posedge g) r <= l;", late)
    # Data on one side.
    fails(regs + "assign g = (c0 & e) | x;", "unknown signal or clock used as data: c0")
    # A gate for several clocks at once.
    fails(regs + "wire h = (c0 & e) | (c1 & f), o; gate u(h, x, o); assign g = o | (c1 & f);",
          "expected sources with one clock each for the clock g")
    # Nothing follows the other edge of a joined clock.
    fails(regs + "assign g = (c0 & e) | (c1 & f);", clock,
          use=" always_ff @(negedge g) q <= x; k: cover property (@(negedge g) q); endmodule")
    # A reset that lets a clock through while it is high.
    regs = """logic e = 1, f = 0; always_ff @(negedge c0 or negedge rst_n) if (!rst_n) e <= 1;
else e <= x; always_ff @(negedge c1 or negedge rst_n) if (!rst_n) f <= 0; else f <= x;
assign g = (c0 & e) | (c1 & f); """
    edge = "a reset makes an edge between two samples"
    fails(regs, edge + ", and not all processes at @(posedge g) have the same reset")
    process = " always_ff @(posedge g or negedge rst_n) if (!rst_n) q <= 0; else q <= x;"
    use = process + " k: cover property (@(posedge g) %s); endmodule"
    fails(regs, edge + ": posedge g, in property k", use % "q")
    fails(regs, edge + ": posedge g, in property k", use % "disable iff (s) q")
    fails(regs, edge + ": posedge g, in property k", use % "disable iff (!rst_n && s) q")
    # The sample before the attempt would be the one at this edge.
    for test in ("$past(x)", "$rose(x)", "$past(x, 2) ##1 q", "$stable(q)", "q ##1 $past(x, 2)"):
        fails(regs, edge + ": posedge g, in property k", use % f"disable iff (!rst_n) {test}")
    head = "module m(input logic c0, c1, x, s, rst_n, output logic q); wire g;\n"
    for test in ("disable iff (!rst_n) q ##1 x", "disable iff (s | !rst_n) q",
                 "disable iff (!rst_n) q ##1 $past(x)", "disable iff (!rst_n) x ##2 $past(q, 2)",
                 "disable iff (!rst_n) q ##1 $rose(x)", "disable iff (!rst_n) q ##[1:$] $rose(x)"):
        run(exe, head + regs + use % test, ["m", "4"], 0)
    # Whether a reset closes both gates, or can open one.
    ways = "logic [1:0] e; always_ff @(negedge c0 or negedge rst_n) if (!rst_n) e <= %d; " \
           "else e <= {2{x}}; logic f; always_ff @(negedge c1 or negedge rst_n) " \
           "if (!rst_n) f <= %d; else f <= x; "
    last = " always_ff @(posedge g) q <= x; k: cover property (@(posedge g) x); endmodule"
    for value, other, logic in (
            (2, 0, "assign g = (c0 & e[0]) | (c1 & f);"),
            (2, 1, "assign g = (c0 & e[0]) | (c1 & !f);"),
            (2, 1, "wire [1:0] ck = {c1, c0}, en = {!f, e[0]}; assign g = |(ck & en);"),
            (1, 0, "wire [1:0] n = ~e, en = {f, n[0]}; assign g = |({c1, c0} & en);"),
            (2, 1, "wire a = !(!e[0]), b = ~f; assign g = ~(~(c0 & a) & ~(c1 & b));")):
        run(exe, head + ways % (value, other) + logic + last, ["m", "4"], 0)
    closed = edge + ", and not all processes at @(posedge g) have the same reset"
    for value, other, logic in (
            (1, 0, "assign g = (c0 & e[0]) | (c1 & f);"),
            (2, 0, "wire [1:0] ck = {c1, c0}, en = {!f, e[0]}; assign g = |(ck & en);"),
            (2, 0, "assign g = (c0 & !(!e)) | (c1 & f);"),
            (2, 0, "wire a = !(!e); assign g = (c0 & a) | (c1 & f);"),
            (2, 0, "assign g = (c0 & (e != 0)) | (c1 & f);")):
        fails(ways % (value, other) + logic, closed, use=last)
    fails(regs, "induction requires a single clock with one edge and without a gate",
          use % "disable iff (!rst_n) q", ("--induct", "k", "m"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(args.native, sim)
    rejected(args.native)
    rng = random.Random(args.seed)
    counts = sum((bounded(args.native, rng, sim) for _ in range(args.count)), Counter())
    counts += sum((proved(args.native, rng) for _ in range(args.count)), Counter())
    if sim:
        counts += sum((simulated(args.native, rng, sim) for _ in range(args.count)), Counter())
    print("Clocks that registers select:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    args.count = max(args.count // 24, 1)
    counts = compared(args, rng)
    print("Same results behind a multiplexer:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
