# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Clocks that registers make, such as those of a divider.

A process at such a clock starts a little later than the edge that changes the register. The
reference model has the two cases that the checker must cover. In the first one, simulation, all
registers of the earlier clocks have changed by then, and each wire or block behind them has
either followed or not. In the second one, a balanced clock tree, every process reads the values
from before the edge. The model visits all inputs, pulses and orders.

Designs of other tests also run behind a divider. They must have the same results, with two
samples in place of each.
"""
import argparse
import itertools
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from both_edges import doubled
from random_diff import check
from several_clocks import ROOT, facts, recorded, replay, results, run


def text(e):
    op, *args = e
    if op == "v":
        return args[0]
    if op == "at":
        return f"{args[0]}[{text(args[1])}]"
    if op == "!":
        return f"!{text(args[0])}"
    return f"({text(args[0])} {op} {text(args[1])})"


def value(e, read):
    op, *args = e
    if op == "v":
        return read(args[0])
    if op == "at":
        return read(f"{args[0]}[{int(value(args[1], read))}]")
    if op == "!":
        return not value(args[0], read)
    a, b = (value(one, read) for one in args)
    return {"&": a and b, "|": a or b, "^": a != b, "===": a == b}[op]


class Run:
    """What happens at one sample. "picks" tells which logic is late, one for each question."""

    def __init__(self, design, state, inputs, ticks, picks):
        self.d, self.inputs, self.picks = design, inputs, picks
        self.asked, self.balanced = [], state["balanced"]
        # The registers before each step.
        self.registers, self.edges, self.events = [state], set(ticks), set()
        self.settledWires = {}
        for step in range(design.steps):
            for name, clock in design.clocks.items():
                if clock["step"] == step and self.has_edge(clock, step):
                    self.edges.add(name)
            now = dict(self.registers[-1])
            for i, process in enumerate(design.processes):
                if process["clock"] in self.edges and design.step(process["clock"]) == step:
                    self.start(process, i, step, now)
            self.registers.append(now)

    def pick(self, key):
        if key not in dict(self.asked):
            at = len(self.asked)
            self.asked.append((key, self.picks[at] if at < len(self.picks) else False))
        return dict(self.asked)[key]

    def has_edge(self, clock, step):
        if clock["source"] not in self.edges:
            return False
        if "gate" in clock:
            return self.view("gate", step, clock["gate"])
        before, after = self.registers[0][clock["bit"]], self.registers[step][clock["bit"]]
        if clock["edge"] == "edge":
            return before != after
        return (before, after) == ((False, True) if clock["edge"] == "posedge" else (True, False))

    def start(self, process, i, step, now):
        def read(name):
            return self.view(("process", i), step, name)
        if process["reset"] and not self.inputs["rst_n"]:
            now |= process["reset"]
            return
        for guard, target, rhs in process["body"]:
            if guard and not value(guard, read):
                continue
            new = value(rhs, read)
            if target[0] == "at":
                target = "v", f"{target[1]}[{int(value(target[2], read))}]"
            now[target[1]] = new
        for key, kind, test in process["checks"]:
            if value(test, read) == (kind == "cover"):
                self.events.add(key)

    def view(self, reader, step, name):
        """The value that a process or some logic finds at a step."""
        if self.balanced or not step:
            return self.settled(0, name)
        if name in self.inputs:
            return self.inputs[name]
        wire = self.d.wires.get(name)
        if not wire:
            return self.registers[step][name]
        if wire["kind"] == "latch":
            return self.closed(name)
        old = self.settled(step - 1, name)
        own = "logic", wire["block"], step
        new = value(wire["is"], lambda other: self.view(own, step, other))
        # The question only matters if some output of the block changes.
        if all(self.settled(step - 1, other) == value(one["is"], lambda n: self.view(own, step, n))
               for other, one in self.d.wires.items() if one.get("block") == wire["block"]):
            return new
        return old if self.pick((reader, wire["block"], step)) else new

    def closed(self, name):
        wire = self.d.wires[name]
        step = self.d.step(wire["closes"])
        old = value(wire["is"], lambda other: self.settled(max(step - 1, 0), other))
        # The registers change together, so a latch that reads the clock itself is closed then.
        if not step or not wire.get("wire"):
            return old
        new = value(wire["is"], lambda other: self.view(("logic", name, step), step, other))
        return old if old == new or self.pick(("latch", name)) else new

    def settled(self, step, name):
        if name in self.inputs:
            return self.inputs[name]
        wire = self.d.wires.get(name)
        if not wire:
            return self.registers[step][name]
        if wire["kind"] == "latch" and 0 < step >= self.d.step(wire["closes"]):
            return self.closed(name)
        if (step, name) not in self.settledWires:
            self.settledWires[step, name] = value(
                wire["is"], lambda other: self.settled(step, other))
        return self.settledWires[step, name]


class Divided:
    """A random design. A clock is an input, a bit of a register or a gate behind one."""
    # How often processes and checks can use both edges of the first divider.
    either = 0.4

    def step(self, clock):
        return self.clocks[clock]["step"] if clock in self.clocks else 0

    def comes_from(self, clock):
        found = [clock]
        while found[-1] in self.clocks:
            found.append(self.clocks[found[-1]]["source"])
        return found

    def __init__(self, rng, small=False):
        self.rng, self.lines, self.modules = rng, [], []
        self.names = ["clk"] if small or rng.random() < 0.7 else ["clk", "ck2"]
        self.edge = {name: rng.choice(["posedge", "posedge", "negedge"]) for name in self.names}
        self.has_reset = rng.random() < 0.4
        self.free = ["x"] if small else ["x", "y"]
        self.clocks, self.wires, self.first, self.events = {}, {}, {}, {}
        for name in self.names:
            self.events[name] = f"{self.edge[name]} {name}"
        self.processes, self.goals = [], {}
        self.vectors = {}
        # Without an X "===" is the same as "==".
        self.known_values = rng.random() < 0.3
        # What everything can read, as expressions.
        self.atoms = [("v", name) for name in self.free]
        self.plan(small)
        self.steps = max((c["step"] for c in self.clocks.values()), default=0) + 1
        self.source = self.write()

    def expression(self, depth=2, atoms=None):
        rng, atoms = self.rng, atoms or self.atoms
        if depth == 0 or rng.random() < 0.35:
            one = rng.choice(atoms)
            return ("!", one) if rng.random() < 0.3 else one
        return (rng.choice([*"&|^^", *(["==="] * self.known_values)]),
                self.expression(depth - 1, atoms), self.expression(depth - 1, atoms))

    def reads(self, assignment, clock):
        """Whether an assignment reads a clock. With a reset nothing would tell which is which."""
        bits = {one["bit"].partition("[")[0] for one in self.clocks.values() if "bit" in one}

        def names(e):
            if e is None or e[0] != "v":
                return [name for one in e[1:] if isinstance(one, tuple) for name in names(one)] \
                    if e else []
            wire = self.wires.get(e[1], {})
            return names(wire["is"]) if wire and wire["is"][0] == "v" else [e[1].partition("[")[0]]
        return clock in self.clocks and bits & {*names(assignment[0]), *names(assignment[2])}

    def register(self, name, first=...):
        first = self.rng.choice([False, False, True, None]) if first is ... else first
        self.first[name] = False if first is None and self.known_values else first
        self.atoms.append(("v", name))

    def divider(self, name, source, edge, kind):
        """A register that is a clock, and the process that changes it."""
        rng, level = self.rng, edge == "posedge"
        passed = rng.choice(["", "", "assign", "not", "child"])
        reset = self.has_reset and rng.random() < 0.7
        first = rng.choice([not level, not level, not level if self.known_values else None] +
                           [level] * (not passed))
        bits = [name]
        if kind == "counter":
            bits = [f"{name}[0]", f"{name}[1]"]
            body = [(None, ("v", bits[0]), ("!", ("v", bits[0]))),
                    (None, ("v", bits[1]), ("^", ("v", bits[1]), ("v", bits[0])))]
            self.vectors[name] = "counter"
        else:
            toggle = "!", ("v", name)
            body = [rng.choice([(None, ("v", name), toggle), (None, ("v", name), toggle),
                                (self.expression(1), ("v", name), toggle),
                                (None, ("v", name), self.expression(1))])]
        for bit in bits:
            self.register(bit, first)
        bit = rng.choice(bits)
        reset = reset and not any(self.reads(one, source) for one in body)
        self.processes.append({"clock": source, "body": body, "checks": [], "name": name,
                               "reset": {one: not level for one in bits} if reset else {}})
        self.clocks[name] = {"source": source, "edge": edge, "bit": bit,
                             "step": self.step(source) + 1}
        signal, event = bit, edge
        if passed:
            signal, plain = f"{name}_ck", passed != "not"
            if passed == "child":
                self.lines.append(f"wire {signal}; pass u_{signal}(.i({bit}), .o({signal}));")
            else:
                self.lines.append(f"wire {signal} = {'' if plain else '!'}{bit};")
            if not plain:
                event = "negedge" if level else "posedge"
        self.events[name] = f"{event} {signal}"

    def both(self, name, source):
        """Both edges of a register as one clock. Return whether the design can have it."""
        clock = self.clocks[source]
        if any(process["name"] == source and process["reset"] for process in self.processes):
            # A reset would make one of the edges.
            return False
        signal = self.events[source].split()[1]
        if signal != clock["bit"]:
            # The first value of a wire is always one of the two edges.
            if self.known_values:
                return False
            vector = clock["bit"].partition("[")[0]
            self.first |= {bit: None for bit in self.first if bit.partition("[")[0] == vector}
        self.clocks[name] = clock | {"edge": "edge"}
        self.events[name] = self.rng.choice([f"edge {signal}", f"posedge {signal} or "
                                             f"negedge {signal}"])
        return True

    def latch(self, name, source):
        """A latch that closes at the edges of a register."""
        test, high = self.clocks[source]["bit"], self.clocks[source]["edge"] == "posedge"
        self.wires[name] = {"kind": "latch", "is": self.expression(1), "closes": source,
                            "wire": self.rng.random() < 0.5}
        if self.wires[name]["wire"]:
            self.lines.append(f"wire {name}_ck = {test};")
            test = f"{name}_ck"
        self.lines.append(f"logic {name}; always_latch if ({'!' if high else ''}{test}) "
                          f"{name} = {text(self.wires[name]['is'])};")

    def gate(self, name, source):
        clock, latch = self.clocks[source], f"{name}_en"
        high = clock["edge"] == "posedge"
        signal = clock["bit"]
        self.latch(latch, source)
        self.lines.append(f"wire {name} = " + (f"{signal} & {latch};" if high else
                                               f"{signal} | !{latch};"))
        self.clocks[name] = {"source": source, "gate": latch, "step": clock["step"],
                             "edge": clock["edge"]}
        self.events[name] = f"{clock['edge']} {name}"
        # The wire gets its first value only after the start, which could be an edge.
        for bit in (name for name in self.first if name.partition("[")[0] == source):
            if self.first[bit] == high:
                self.first[bit] = not high

    def logic(self, name):
        rng, kind = self.rng, self.rng.choice(["assign", "assign", "copy", "comb", "comb"])
        if kind == "copy":
            source = rng.choice(self.atoms)
            if source[0] != "v":
                kind = "assign"
            else:
                self.wires[name] = {"kind": "assign", "is": source, "block": name}
                self.lines.append(rng.choice([
                    f"wire {name} = {text(source)};",
                    f"wire {name}; pass u_{name}(.i({text(source)}), .o({name}));"]))
        if kind == "assign":
            one = self.expression()
            self.wires[name] = {"kind": "assign", "is": one, "block": name}
            self.lines.append(f"wire {name} = {text(one)};")
        if kind == "comb":
            pair = [name, f"{name}b"][:rng.randint(1, 2)]
            atoms, body = self.atoms[:], []
            for one in pair:
                e = self.expression(2, atoms)
                self.wires[one] = {"kind": "comb", "is": e, "block": name}
                body.append(f"{one} = {text(e)};")
            self.lines.append(f"logic {', '.join(pair)}; always_comb begin {' '.join(body)} end")
            self.atoms += [("v", one) for one in pair[1:]]
        self.atoms.append(("v", name))

    def plan(self, small):
        rng = self.rng
        # Data registers of the input clocks, which later clocks can read.
        data = ["a"] if small else rng.sample(["a", "b"], rng.randint(1, 2))
        for name in data:
            self.register(name)
        pair = not small and rng.random() < 0.4
        if pair:
            self.vectors["v"] = rng.choice(["logic v [0:1]", "logic v [1:0]", "logic [1:0] v",
                                            "logic [0:1] v"])
            first = False if self.known_values else rng.choice([False, None])
            self.first |= {"v[0]": first, "v[1]": first}
        edge = rng.choice(["posedge", "posedge", "negedge"])
        self.divider("d", rng.choice(self.names), edge,
                     "single" if small else rng.choice(["single", "single", "counter"]))
        for i in range(rng.randint(1, 1 if small else 2)):
            self.logic(f"w{i}")
        late = ["d"]
        if rng.random() < 0.3:
            self.gate("g", "d")
            late.append("g")
        if not small and rng.random() < 0.4:
            self.divider("e", rng.choice(late), rng.choice(["posedge", "negedge"]), "single")
            late.append("e")
            if rng.random() < 0.5:
                self.logic("w2")
        if rng.random() < 0.3:
            self.latch("h", "d")
        if rng.random() < 0.3:
            # A latch before the edge of an input.
            root = self.comes_from("d")[-1]
            self.wires["l"] = {"kind": "latch", "is": self.expression(1), "closes": root}
            test = "!" if self.edge[root] == "posedge" else ""
            self.lines.append(f"logic l; always_latch if ({test}{root}) l = "
                              f"{text(self.wires['l']['is'])};")
        for name in data:
            self.processes.append({"clock": rng.choice(self.names), "reset": {}, "checks": [],
                                   "body": [(rng.choice([None, self.expression(1)]), ("v", name),
                                             self.expression(1))], "name": name})
        # A process that assigns a clock cannot use both edges. The latch h is open at one of them.
        if rng.random() < self.either and self.both("dd", "d"):
            late += ["dd"] * 2
        for name in ("q", "r")[:1 if small else rng.randint(1, 2)]:
            self.register(name)
            clock = rng.choice(late)
            atoms = self.atoms[:]
            for latch in "lh":
                if latch in self.wires and (latch, clock) != ("h", "dd"):
                    atoms += [("v", latch)] * 2
            if pair:
                atoms += [("at", "v", self.expression(0))] * 2
            process = {"clock": clock, "reset": {}, "checks": [], "name": name, "body": [
                (rng.choice([None, None, self.expression(1, atoms)]), ("v", name),
                 self.expression(2, atoms))]}
            if self.has_reset and rng.random() < 0.5 and not self.reads(process["body"][0], clock):
                process["reset"] = {name: rng.random() < 0.5}
                self.first[name] = bool(self.first[name])
            if not process["reset"] and rng.random() < 0.3:
                kind = rng.choice(["assert", "cover"])
                process["checks"].append((f"i{name}", kind, self.expression(1, atoms)))
                self.goals[f"i{name}"] = kind, None, (), ()
            self.processes.append(process)
        if pair and rng.random() < 0.5:
            # Each bit has its own process, so they can change at different steps.
            for bit in ("v[0]", "v[1]"):
                self.processes.append({"clock": rng.choice([*self.names, *late]), "reset": {},
                                       "checks": [], "name": "v", "body": [
                    (rng.choice([None, self.expression(1)]), ("v", bit), self.expression(1))]})
        elif pair:
            clock = rng.choice([*self.names, "d"])
            self.processes.append({"clock": clock, "reset": {}, "checks": [], "name": "v", "body": [
                (rng.choice([None, self.expression(1)]), ("at", "v", self.expression(0)),
                 self.expression(1))]})
        for key in ("p", "k"):
            kind = "assert" if key == "p" else "cover"
            clock = rng.choice([*self.names, "d", *late])
            lhs = ((0, self.expression(1)),) if kind == "assert" or rng.random() < 0.5 else ()
            rhs = ((rng.randint(0, 1) if lhs else 0, self.expression(1)),)
            self.goals[key] = kind, clock, lhs, rhs
        rng.shuffle(self.processes)

    def write(self):
        ports = [*self.names, *self.free, *(["rst_n"] if self.has_reset else [])]
        lines = [f"module m(input logic {', '.join(ports)});"]
        for name, kind in self.vectors.items():
            first = self.first[f"{name}[0]"]
            packed = kind == "counter" or kind.startswith("logic [")
            start = "" if first is None else " = '{default: 1'b%d}" % first if not packed else \
                " = 2'b11" if first else " = 0"
            lines.append(f"  {'logic [1:0] ' + name if kind == 'counter' else kind}{start};")
        for name, first in self.first.items():
            if "[" not in name:
                lines.append(f"  logic {name}{'' if first is None else f' = {int(first)}'};")
        lines += [f"  {line}" for line in self.lines]
        for process in self.processes:
            body = []
            for guard, target, rhs in process["body"]:
                line = f"{text(target)} <= {text(rhs)};"
                body.append(f"if ({text(guard)}) {line}" if guard else line)
            if self.vectors.get(process["name"]) == "counter":
                body = [f"{process['name']} <= {process['name']} + 1;"]
            for key, kind, test in process["checks"]:
                body.append(f"\n    {key}: {kind} ({text(test)});\n   ")
            body, event = " ".join(body), self.events[process["clock"]]
            # The testbench can only set the words of an array that a plain process assigns.
            unpacked = self.vectors.get(process["name"], "").endswith("]")
            always = "always" if unpacked else "always_ff"
            if process["reset"]:
                first = "".join(f"{n} <= {int(v)}; " for n, v in process["reset"].items())
                lines.append(f"  always_ff @({event} or negedge rst_n) if (!rst_n) "
                             f"begin {first}end else begin {body} end")
            else:
                lines.append(f"  {always} @({event}) begin {body} end")
        for key, (kind, clock, lhs, rhs) in self.goals.items():
            if not clock:
                continue
            (offset, test), = rhs
            if kind == "assert":
                body = f"{text(lhs[0][1])} {'|=>' if offset else '|->'} {text(test)}"
            else:
                body = (f"{text(lhs[0][1])} ##{offset} " if lhs else "") + text(test)
            lines.append(f"  {key}: {kind} property (@({self.events[clock]}) {body});")
        return "\n".join([*lines, "endmodule", "module pass(input logic i, output logic o); "
                          "assign o = i; endmodule"]) + "\n"

    # The states and moves of the reference.

    def starts(self, balanced):
        names = [name for name, first in self.first.items() if first is None]
        for row in itertools.product((False, True), repeat=len(names)):
            yield {name: bool(first) for name, first in self.first.items()} | \
                dict(zip(names, row)) | {"balanced": balanced}

    def reset(self, state):
        return state | {name: v for one in self.processes for name, v in one["reset"].items()}

    def moves(self, state, inputs, ticks, pulse):
        """Return the frame and each result: the next state, the events and the clocks."""
        key = tuple(state.items()), tuple(inputs.values()), ticks, pulse
        if key not in self.known:
            frame = self.reset(state) if pulse or not inputs.get("rst_n", True) else state
            found, open_ = [], [()]
            while open_:
                picks = open_.pop()
                one = Run(self, frame, inputs, ticks, picks)
                asked = [answer for _, answer in one.asked]
                open_ += [(*asked[:i], True) for i in range(len(picks), len(asked))]
                result = one.registers[-1], frozenset(one.events), frozenset(one.edges)
                if result not in found:
                    found.append(result)
            self.known[key] = {**frame, **inputs}, found
        return self.known[key]

    def observe(self, pending, frame, events, edges, inputs):
        read = self.reader(frame)
        found, rest = set(events), set()
        for key, age in pending | {(k, 0) for k, goal in self.goals.items() if goal[1]}:
            kind, clock, lhs, ((offset, test),) = self.goals[key]
            if clock not in edges:
                rest |= {(key, age)} if age else set()
                continue
            if not age and lhs and not value(lhs[0][1], read):
                continue
            if age < offset:
                rest.add((key, age + 1))
            elif value(test, read) == (kind == "cover"):
                found.add(key)
        return found, frozenset(rest)

    def reader(self, frame):
        def read(name):
            wire = self.wires.get(name)
            return value(wire["is"], read) if wire else frame[name]
        return read

    def choices(self):
        ticks = [frozenset(some) for n in range(1, len(self.names) + 1)
                 for some in itertools.combinations(self.names, n)]
        names = [*self.free, *(["rst_n"] if self.has_reset else [])]
        return [(dict(zip(names, row)), some, pulse)
                for row in itertools.product((False, True), repeat=len(names)) for some in ticks
                for pulse in ([False, True] if self.has_reset and row[-1] else [False])]

    def explore(self, balanced, depth=None):
        self.known = getattr(self, "known", {})
        first, layer, t = {}, {(tuple(s.items()), frozenset()) for s in self.starts(balanced)}, 0
        seen = set(layer)
        while layer and t != depth:
            fresh = set()
            for state, pending in layer:
                for inputs, ticks, pulse in self.choices():
                    frame, found = self.moves(dict(state), inputs, ticks, pulse)
                    for after, events, edges in found:
                        events, rest = self.observe(pending, frame, events, edges, inputs)
                        for key in events:
                            first.setdefault(key, t)
                        fresh.add((tuple(after.items()), rest))
            layer = fresh if depth else fresh - seen
            seen |= fresh
            t += 1
        return first

    def unreplayable(self, p, clock):
        """The simulator has no property at a falling edge, and no count for an immediate cover.

        The testbench cannot give a register its first value without an edge from X."""
        if p["kind"] == "cover" if not clock else not re.fullmatch(r"posedge \S+",
                                                                   self.events[clock]):
            return True
        row = self.row(p["trace"][0])
        # A property at a bit of a vector gets a wire for the replay, which starts at X as well.
        for name, one in self.clocks.items():
            first, level = self.first.get(one.get("bit")), one["edge"] == "posedge"
            if one["edge"] == "edge" and first is None:
                return True
            if "bit" in one and (row[one["bit"]] == level if first is None else
                                 "[" in one["bit"] and name == clock and first == level):
                return True
        return False

    def row(self, frame):
        """The bits of a frame in a report."""
        found = {}
        for name, digits in frame.items():
            if name in self.vectors and isinstance(digits, str):
                up = "[0:1]" in self.vectors[name]
                found |= {f"{name}[{i}]": digits[i if up else 1 - i] == "1" for i in range(2)}
            else:
                found[name] = digits == 1
        return found

    def follow(self, key, trace, pulses, balanced):
        """The events at the end of a trace, and whether it is the same in any order."""
        rows, only = [self.row(frame) for frame in trace], True
        paths = {(tuple(s.items()), frozenset()): set() for s in self.starts(balanced)}
        for t, row in enumerate(rows):
            inputs = {name: row[name] for name in [*self.free, *(["rst_n"] * self.has_reset)]}
            ticks = frozenset(name for name in self.names if row.get(name, True))
            fresh = {}
            for (state, pending), _ in paths.items():
                frame, found = self.moves(dict(state), inputs, ticks, t in pulses)
                if any(row[name] != frame[name] for name in self.first):
                    continue
                last = t == len(rows) - 1
                if not last:
                    # A reset can hide a difference.
                    clear = t + 1 in pulses or not rows[t + 1].get("rst_n", True)
                    seen = {tuple((self.reset(one[0]) if clear else one[0]).items())
                            for one in found}
                    only = only and len(seen) == 1
                for after, events, edges in found:
                    events, rest = self.observe(pending, frame, events, edges, inputs)
                    only = only and (not last or key in events)
                    fresh.setdefault((tuple(after.items()), rest), set()).update(events)
            paths = fresh
        return set().union(*paths.values()) if paths else None, only


def witness(design, p, key, trace, first):
    balanced = p.get("balanced_clocks", False)
    check(len(trace) - 1 == min(first[0].get(key, 99), first[1].get(key, 99)),
          (design.source, key, first, p))
    # A path that a simulator can show comes first.
    check(balanced == (first[0].get(key) != len(trace) - 1), (design.source, key, first, p))
    pulses = {one["before_sample"] for one in p.get("reset_pulses", [])}
    events, only = design.follow(key, trace, pulses, balanced)
    check(events is not None and key in events, (design.source, key, events, p))
    late = [one for one in p.get("unknown_reads", []) if any("read_" in name for name in one)]
    # Without such a read the witness holds in any order.
    check(bool(late) != only, (design.source, key, only, p))
    return bool(late), balanced


class Postponed(Divided):
    """Some of the blocks assign their signals without blocking."""
    # The checker rejects what such a signal could reach one step too late.
    late = ("invalid or unsupported: a process at a clock from a register reads a signal that "
            "combinational logic assigns without blocking: ")

    def logic(self, name):
        super().logic(name)
        own = [one for one, wire in self.wires.items() if wire.get("block") == name]
        line = self.lines[-1]
        if "always_comb" in line and not any(
                re.search(rf"\b{own[0]}\b", text(self.wires[one]["is"])) for one in own):
            for one in own:
                line = line.replace(f" {one} = ", f" {one} <= ")
            self.lines[-1] = line


def bounded(exe, rng, sim, make=Divided):
    design, depth = make(rng), rng.randint(2, 5)
    first = [design.explore(balanced, depth) for balanced in (False, True)]
    line, report = run(exe, design.source, ["m", str(depth)])
    if make is Postponed and line.startswith(Postponed.late):
        return Counter({"rejected": 1})
    check(report, (design.source, line))
    counts = Counter({"without blocking": "<= " in design.source.split("always_ff")[0]})
    for p in report["properties"]:
        key = p["id"]
        hit = p["status"] in ("FAILED", "COVERED")
        check(hit == any(key in one for one in first), (design.source, key, first, p))
        if not hit:
            counts["not reached"] += 1
            continue
        late, balanced = witness(design, p, key, p["trace"], first)
        counts["late" if late else "balanced" if balanced else "plain"] += 1
        clock = design.goals[key][1]
        if late or balanced or p.get("unknown_reads") or design.unreplayable(p, clock):
            continue
        free = {name.partition("[")[0] for name, start in design.first.items() if start is None}
        replay(sim, design.source, report, key, sorted(free))
        counts["replayed" if sim else "exported"] += 1
    return counts


def simulated(rng, sim, samples=60, exe=None):
    """The simulator chooses one order of its own. The reference must know it."""
    make = Postponed if exe else Divided
    design = make(rng)
    while "dd" in design.clocks and design.first[design.clocks["dd"]["bit"]] is None or \
            (exe and run(exe, design.source, ["m", "2"])[0].startswith(Postponed.late)):
        design = make(rng)
    design.known = {}
    for clock in design.clocks.values():
        # A first value may not start anything.
        if "bit" in clock and design.first[clock["bit"]] is None:
            vector = clock["bit"].partition("[")[0]
            design.first |= {name: clock["edge"] == "negedge" for name in design.first
                             if name.partition("[")[0] == vector}
    design.first = {name: bool(first) for name, first in design.first.items()}
    design.goals = {}
    for process in design.processes:
        process["checks"] = []
    source, names = design.write(), [*design.first]
    inputs = [*design.free, *(["rst_n"] if design.has_reset else [])]
    idle = {name: int(design.edge[name] == "negedge") for name in design.names}
    steps = []
    for _ in range(samples):
        row = {name: rng.randint(0, 1) if name != "rst_n" else int(rng.random() < 0.9)
               for name in inputs}
        some = rng.sample(design.names, rng.randint(1, len(design.names)))
        ticks = {name: int(name in some) for name in design.names}
        steps.append(row | ticks)
    lines = ["module tb;", *(f"  logic {n} = {v};" for n, v in idle.items()),
             *(f"  logic {n};" for n in inputs), "  m dut(.*);", "  initial begin"]
    for row in steps:
        lines += ["    " + " ".join(f"{n} = {row[n]};" for n in inputs) + " #5;",
                  '    $display("at %b", {' + ", ".join(f"dut.{n}" for n in names) + "});",
                  "    " + " ".join(f"{n} = {1 - idle[n]};" for n in idle if row[n]) + " #5;",
                  "    " + " ".join(f"{n} = {idle[n]};" for n in idle)]
    lines += ["    $finish;", "  end", "endmodule"]
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "t.sv").write_text(source + "\n".join(lines) + "\n")
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--top=tb", "t.sv"], cwd=tmp, text=True,
                           capture_output=True, timeout=60)
    found = re.findall(r"^at ([01]+)$", r.stdout, re.M)
    check(len(found) == samples, (source, r))
    states = {tuple((design.first | {"balanced": False}).items())}
    changed = 0
    for row, digits in zip(steps, found):
        shown = dict(zip(names, (digit == "1" for digit in digits)))
        some, fresh = frozenset(name for name in design.names if row[name]), set()
        for state in states:
            values = {n: bool(row[n]) for n in inputs}
            frame, results_ = design.moves(dict(state), values, some, False)
            if all(frame[name] == shown[name] for name in names):
                fresh |= {tuple(one[0].items()) for one in results_}
                changed += len({tuple(one[0].items()) for one in results_}) > 1
        check(fresh, (source, row, shown, states))
        states = fresh
    return Counter({"simulated samples": samples, "with a choice": changed})


def proved(exe, rng):
    design = Divided(rng, True)
    first = [design.explore(balanced) for balanced in (False, True)]
    counts = Counter()
    _, report = run(exe, design.source, ["m", "40"])
    for p in report["properties"]:
        reached = [one[p["id"]] for one in first if p["id"] in one]
        check(p.get("sample") == min(reached, default=None), (design.source, first, p))
    for key, (kind, *_) in design.goals.items():
        if kind == "cover":
            continue
        line, report = run(exe, design.source, ["--find-invariant", key, "m"])
        reached = any(key in one for one in first)
        check(line == ("FAILED" if reached else "INVARIANT_FOUND"),
              (design.source, key, first, line))
        if reached:
            base = report["targets"][0]["checks"]["base"]
            witness(design, base, key, base["frames"], first)
        counts[line] += 1
        line, report = run(exe, design.source, ["--k-induct", key, "m", str(rng.randint(1, 3))])
        check(line != "ALL_UNSAT" or not reached, (design.source, key, line))
        counts[line] += 1
    return counts


DIVIDER = "logic kf_d; always_ff @(posedge kf_ck) kf_d <= !kf_d; wire clk = kf_d;"
LIMITS = ("with a clock from a register an index with $past must lie in the declared range",
          "with a clock from a register only a concurrent property can use sampled functions",
          "with a clock from a register an asynchronous reset that starts active requires")


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        if {"--k-induct", "--induct"} & {*options} or "module m(" not in source or \
                "negedge clk" in source:
            continue
        options = [option for option in options if option != "--antecedents"]
        if "--find-invariant" not in options:
            if int(options[-1]) > 32:
                continue
            options[-1] = str(2 * int(options[-1]))
        start = source.index("module m(")
        end = source.index(");", start)
        head, count = re.subn(r"input logic clk\b", "input logic kf_ck", source[start:end])
        if count != 1:
            continue
        design = source[:start] + head + ");\n  " + DIVIDER + source[end + 2:]
        line, report = run(args.native, design, options)
        if any(limit in line for limit in LIMITS):
            counts["limits"] += 1
            continue
        found = facts(report) if report else None
        if found:
            found = *found[:2], [(*goal[:3], goal[3] and goal[2] == 0) for goal in found[2]]
        check(found == (wanted and doubled(wanted)), (design, options, wanted, found, line))
        counts["rejected" if code == 2 and not wanted else "same"] += 1
    return counts


def directed(exe, sim):
    # A counter and what a slow process reads. In simulation it finds the new value of the
    # register, in hardware with a balanced clock tree the old one, and a wire can give both.
    head = """module m(input logic clk, x); logic d = 0; logic [3:0] n = 0, q = 0, w = 0;
      always_ff @(posedge clk) begin d <= !d; n <= n + 1; end
      wire [3:0] same = n;
      always_ff @(posedge d) begin q <= n; w <= same; end
      """
    source = head + """new_q: assert property (@(posedge d) 1 |=> q == 4'($past(n) + 1));
      old_q: assert property (@(posedge d) 1 |=> q == $past(n));
      any_q: assert property (@(posedge d) 1 |=> q inside {$past(n), 4'($past(n) + 1)});
      any_w: assert property (@(posedge d) 1 |=> w inside {$past(n), 4'($past(n) + 1)});
      both: assert property (@(posedge d) q == w);
      hold: assert property (@(posedge clk) d |=> $stable(q));
      five: cover property (@(posedge clk) q == 5); endmodule"""
    found, report = results(exe, source, 8, 1)
    check(found == {"new_q": ("FAILED", 2), "old_q": ("FAILED", 2), "any_q": ("BOUNDED_SAFE", None),
                    "any_w": ("BOUNDED_SAFE", None), "both": ("FAILED", 2),
                    "hold": ("BOUNDED_SAFE", None), "five": ("COVERED", 5)}, found)
    notes = {p["id"]: (p.get("balanced_clocks"), p.get("unknown_reads"))
             for p in report["properties"]}
    check(notes["new_q"] == (True, None) and notes["old_q"][0] is None and
          notes["both"] == (None, [{"read_before_change": "same", "sample": 0}]) and
          "clock" not in report and "clocks" not in report, notes)
    # A simulator cannot be told which order to take, so the tool must not try.
    for key, need in (("new_q", "a balanced clock tree"), ("both", "a late change of a wire: ")):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "report.json").write_text(json.dumps(report))
            r = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                                Path(tmp) / "report.json", key, Path(tmp) / "out"],
                               capture_output=True, text=True, timeout=60)
        check(r.returncode and "the witness needs " + need in r.stderr, r)
    line, report = run(exe, source, ["--find-invariant", "any_w", "m"], 0)
    check(line == "INVARIANT_FOUND", line)
    for key, wanted in (("any_q", "ALL_UNSAT"), ("new_q", "BASE_FAILED")):
        line, report = run(exe, source, ["--k-induct", key, "m", "4"])
        check(line == wanted and ("balanced_clocks" in str(report["checks"]["base"])) ==
              (key == "new_q"), (key, line, report))
    # Without a wire a simulator can show the path.
    direct = head.replace("w <= same", "w <= n") + """
      old_q: assert property (@(posedge d) 1 |=> q == $past(n));
      both: assert property (@(posedge d) q == w);
      five: cover property (@(posedge clk) q == 5); endmodule"""
    found, report = results(exe, direct, 8, 1)
    check(found == {"old_q": ("FAILED", 2), "both": ("BOUNDED_SAFE", None),
                    "five": ("COVERED", 5)}, found)
    for key in ("old_q", "five"):
        replay(sim, direct, report, key)

    # A ripple counter. Each stage is a clock of the next one, and their edges come at one sample.
    found, report = results(exe, """module half(input logic c, output logic o);
      initial o = 0; always @(posedge c) o <= !o; endmodule
module m(input logic clk); logic a, b, c;
      half one(.c(clk), .o(a)), two(.c(a), .o(b)), three(.c(b), .o(c));
      down: assert property (@(posedge clk) ##1 {c, b, a} == 3'($past({c, b, a}) - 1));
      zero: cover property (@(posedge clk) {c, b, a} == 1 ##1 !c); endmodule""", 12, 0)
    check(found == {"down": ("BOUNDED_SAFE", None), "zero": ("COVERED", 8)}, found)

    # Data goes to the slow side and back, with a reset for both and a gate behind the divider.
    source = """module gate(input logic ck, en, output logic out); logic held;
      always_latch if (!ck) held = en; assign out = ck & held; endmodule
module m(input logic clk, rst_n, go, input logic [1:0] data);
      logic [1:0] n = 0, sent = 0, got = 0; logic full = 0; wire slow;
      wire ck = n[1];
      always_ff @(posedge clk or negedge rst_n) if (!rst_n) n <= 0; else n <= n + 1;
      gate u(.ck, .en(full), .out(slow));
      always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) begin sent <= 0; full <= 0; end
        else if (n == 3) begin full <= go; if (go) sent <= data; end
      always_ff @(posedge slow or negedge rst_n) if (!rst_n) got <= 0; else got <= sent;
      take: assert property (@(posedge clk) disable iff (!rst_n) full && n == 1 |=> got == sent);
      keep: assert property (@(posedge clk) disable iff (!rst_n) n != 1 |=> $stable(got));
      seen: cover property (@(posedge clk) disable iff (!rst_n) got == 2); endmodule"""
    found, report = results(exe, source, 10, 0)
    check(found == {"take": ("BOUNDED_SAFE", None), "keep": ("BOUNDED_SAFE", None),
                    "seen": ("COVERED", 6)}, found)
    for key in ("take", "keep"):
        run(exe, source, ["--k-induct", key, "m", "2"], 0)
        run(exe, source, ["--find-invariant", key, "m"], 0)

    # Checks at the input itself can use every mode.
    source = """module m(input logic clk, x); logic d = 0, a = 0, q = 0;
      always_ff @(posedge clk) begin d <= !d; a <= x && a; end
      always_ff @(posedge d) q <= a;
      none: assert property (@(posedge clk) x |-> !q); endmodule"""
    run(exe, source, ["--induct", "none", "--invariant", "!q && !a", "m"], 0)
    run(exe, source, ["--induct", "none", "--invariant", "!q", "m"], 1)
    line, report = run(exe, source, ["--antecedents", "m", "4"], 0)
    check(report["properties"][0]["antecedent"]["sample"] == 0, report)

    # All readers of a latch find the same value, also those behind one more register. An order
    # that changes nothing is not in the report.
    source = """module m(input logic clk, x); logic d = 0, e = 0, a = 1, l, h, p = 0, q = 0, r = 0;
      always_ff @(posedge clk) begin d <= !d; a <= x; end wire w = d, back = h, k = a;
      always_latch if (!w) l = a; always_latch if (!d) h = a;
      always_ff @(posedge d) begin e <= !e; p <= l; end always_ff @(posedge d) q <= l;
      always_ff @(posedge e) r <= back; logic s = 0; always_ff @(posedge d) s <= k;
      same: assert property (@(posedge clk) p == q);
      held: assert property (@(posedge clk) !d && !e |=> r == $past(a));
      any: cover property (@(posedge clk) s);
      new_: cover property (@(posedge clk) !a && !d ##1 s); endmodule"""
    found, report = results(exe, source, 6, 0)
    check(found == {"same": ("BOUNDED_SAFE", None), "held": ("BOUNDED_SAFE", None),
                    "any": ("COVERED", 1), "new_": ("COVERED", 3)}, found)
    # The trace shows p as well, which depends on the order at the latch.
    orders = [p.get("unknown_reads") for p in report["properties"][2:]]
    check(orders == [None, [{"read_after_change": "k", "sample": 2},
                            {"read_before_change": "l", "sample": 2}]], orders)

    # A path on which the order does not matter comes first, whatever the solver finds.
    for new in ("x", "!x", "x && y", "!x || y"):
        for goal in ("s", "s && !x", "s && x"):
            found, report = results(exe, f"""module m(input logic clk, x, y); logic d = 0, a = 1;
      logic s = 0; always_ff @(posedge clk) begin d <= !d; a <= {new}; end wire k = a;
      always_ff @(posedge d) s <= k; c: cover property (@(posedge clk) {goal}); endmodule""", 3, 0)
            check(found == {"c": ("COVERED", 1)} and "unknown_reads" not in
                  report["properties"][0], (new, goal, report["properties"]))

    # A memory that the fast side writes. Its words can change at the edge that reads them.
    source = """module m(input logic clk, input logic [2:0] a, b, input logic [1:0] x);
      logic d = 0; always_ff @(posedge clk) d <= !d;
      logic [1:0] mem [0:4]; logic [1:0] q; always @(posedge clk) mem[a] <= x;
      always_ff @(posedge d) q <= mem[b];
      late: assert property (@(posedge d) a == b && a < 5 |=> q == $past(x));
      other: assert property (@(posedge d) a != b && b < 5 |=> q == $past(mem[b])); endmodule"""
    found, report = results(exe, source, 5, 1)
    check(found == {"late": ("FAILED", 2), "other": ("BOUNDED_SAFE", None)} and
          report["properties"][0].get("balanced_clocks") is True, (found, report))

    # A latch that reads the divider itself keeps the enable from before the edge. Behind a wire
    # it can still take the next one.
    for test, wanted in (("d", ("BOUNDED_SAFE", None)), ("w", ("FAILED", 3))):
        found, _ = results(exe, f"""module m(input logic clk, x); logic d = 0, en = 0, l, q = 0;
      always_ff @(posedge clk) begin d <= !d; en <= x; end wire w = d;
      always_latch if (!{test}) l = en; wire g = d & l; always_ff @(posedge g) q <= !q;
      a: assert property (@(posedge clk) !d && !en && !x |=> $stable(q));
      b: assert property (@(posedge clk) !d && en && x |=> !$stable(q));
      c: assert property (@(posedge clk) !d && en |=> !$stable(q)); endmodule""", 5, None)
        check(found == {"a": ("BOUNDED_SAFE", None), "b": ("BOUNDED_SAFE", None), "c": wanted},
              found)

    # All ways to write a part of a register that the slow process reads at once. It finds the
    # value from before or after the edge, and either one is possible.
    parts = [("logic [6:2] v = 5", "v[5:3] <= {x, i}"), ("logic [0:4] v = 5", "v[1:3] <= {x, i}"),
             ("logic [6:2] v = 9", "v[i] <= x"), ("logic [1:5] v = 9", "v[i] <= x"),
             ("logic [2:-2] v = 9", "v[$signed(i)] <= x"),
             ("logic [5:0] v = 7", "v[i +: 2] <= {x, y}"),
             ("logic [0:5] v = 7", "v[i -: 2] <= {x, y}"),
             ("logic signed [4:0] v = -3", "v <= v >>> 1"),
             ("logic [3:0][1:0] v = 9", "v[i] <= {x, y}"),
             ("logic [4:0] v = 9", "{v[4], v[1:0]} <= {i, x}"),
             ("logic [5:0] v = 7", "begin v[2:0] <= {i, x}; if (y) v[i] <= !v[i]; end")]
    for declared, write in parts:
        source = f"""module m(input logic clk, x, y, input logic [1:0] i); logic d = 0;
      {declared}; logic [7:0] q = 0; always_ff @(posedge clk) begin d <= !d; {write}; end
      always_ff @(posedge d) q <= 8'(v);
      a: assert property (@(posedge clk) !d |=> q inside {{8'(v), 8'($past(v))}});
      b: cover property (@(posedge clk) !d ##1 q == 8'(v) && v != $past(v));
      c: cover property (@(posedge clk) !d ##1 q != 8'(v)); endmodule"""
        found, report = results(exe, source, 4, 0)
        check(found == {"a": ("BOUNDED_SAFE", None), "b": ("COVERED", 1), "c": ("COVERED", 1)}
              and [p.get("balanced_clocks") for p in report["properties"]] == [None, None, True],
              (source, found))
    # The index of a write at the later edge is read late as well.
    for declared in ("logic [3:0] v = 0", "logic v [0:3] = '{default: 0}",
                     "logic v [0:1][0:1] = '{default: 0}", "logic v [0:65535] = '{default: 0}"):
        at = "v[i[1]][i[0]]" if "][" in declared else "v[i]"
        before = "v[$past(i[1])][$past(i[0])]" if "][" in declared else "v[$past(i)]"
        found, report = results(exe, f"""module m(input logic clk); logic d = 0; {declared};
      logic [1:0] i = 1; always @(posedge clk) begin d <= !d; i <= i + 1; end
      always @(posedge d) {at} <= 1;
      new_: assert property (@(posedge clk) !d && i == 1 |=> !{before});
      old: assert property (@(posedge clk) !d && i == 1 |=> !{at}); endmodule""", 4, 1)
        check(found == {"new_": ("FAILED", 1), "old": ("FAILED", 1)} and
              [p.get("balanced_clocks") for p in report["properties"]] == [True, None],
              (declared, found))
    # The bits of a register can change at different steps.
    for new in ("!v[1]", "y"):
        found, _ = results(exe, f"""module m(input logic clk, x, y); logic d = 0;
      logic [2:0] v = 0, q = 0; always @(posedge clk) begin d <= !d; v[0] <= x; end
      always @(posedge d) v[1] <= {new}; always @(posedge d) q <= v;
      a: assert property (@(posedge clk) !d |=> q[1] == $past(v[1]));
      b: cover property (@(posedge clk) !d ##1 q[0] != $past(v[0])); endmodule""", 4, 0)
        check(found == {"a": ("BOUNDED_SAFE", None), "b": ("COVERED", 1)}, (new, found))
    # A block gives all of its outputs at once. Two wires can follow one after the other.
    for logic, wanted in (("logic a, b; always_comb begin a = n; b = !n; end", "BOUNDED_SAFE"),
                          ("wire a = n, b = !n;", "FAILED")):
        found, report = results(exe, f"""module m(input logic clk); logic d = 0, n = 0, q = 0;
      always_ff @(posedge clk) begin d <= !d; n <= !n; end {logic}
      always_ff @(posedge d) q <= a == b;
      never: assert property (@(posedge clk) !q); endmodule""", 4, None)
        p, = report["properties"]
        check(p["status"] == wanted and "balanced_clocks" not in p and
              len(p.get("unknown_reads", [])) == 2 * (wanted == "FAILED"), p)
    # The register of a child is behind a port, and a process can find the old value there.
    source = """module part(input logic c, output logic o); initial o = 0;
      always @(posedge c) o <= !o; endmodule
module m(input logic clk); logic d = 0, n; part u(.c(clk), .o(n)); logic q = 0, r = 0;
      always_ff @(posedge clk) d <= !d; always_ff @(posedge d) begin q <= n; r <= u.o; end
      same: assert property (@(posedge clk) q == r); endmodule"""
    found, report = results(exe, source, 4, 1)
    p, = report["properties"]
    check("balanced_clocks" not in p and
          p["unknown_reads"] == [{"read_before_change": "n", "sample": 0}], p)

    # Comparisons with X in what is read later.
    for read, late in (("a", False), ("w", True)):
        found, report = results(exe, f"""module m(input logic clk, x, y); logic d = 0, a, q = 0;
      logic s = 0; always_ff @(posedge clk) begin d <= !d; if (y) a <= x; s <= 1; end wire w = a;
      always_ff @(posedge d) q <= {read} === 1;
      n: assert property (@(posedge clk) !s && !y |=> !q);
      o: assert property (@(posedge clk) !s && y && !x |=> !q); endmodule""", 4, 1)
        n, o = report["properties"]
        check("balanced_clocks" not in n and "comparison" in n["unknown_reads"][0] and
              o["status"] == "FAILED" and o.get("balanced_clocks") == (None if late else True) and
              ({"read_before_change": "w", "sample": 0} in o["unknown_reads"]) == late, (n, o))

    # The reset makes an edge, but nothing starts there and nothing goes on after it.
    source = """module m(input logic clk, rst_n, x); logic d = 1; logic [1:0] n = 0;
      wire u = !d;
      always_ff @(posedge clk or negedge rst_n) if (!rst_n) d <= 0; else d <= !d;
      always_ff @(posedge u or negedge rst_n) if (!rst_n) n <= 0; else n <= n + 1;
      default disable iff (!rst_n);
      a: assert property (@(posedge u) n < 2 |=> n != 0);
      b: assert property (@(posedge u) n != 2);
      c: cover property (@(posedge u) n == 1 ##1 n == 2); endmodule"""
    found, report = results(exe, source, 9, 1)
    check([(p["status"], p.get("sample")) for p in report["properties"]] ==
          [("BOUNDED_SAFE", None), ("FAILED", 4), ("COVERED", 4)], report)
    replay(sim, source, report, "b")


def rejected(exe):
    head = "module m(input logic clk, rst_n, x, y, input logic [15:0] at);\n"
    divide = "logic d = 0; always_ff @(posedge clk) d <= !d; "
    slow = "logic q = 0; always_ff @(posedge d) q <= x; "
    cleared = ("logic d = 0; always_ff @(posedge clk or negedge rst_n) "
               "if (!rst_n) d <= 0; else d <= !d; ")
    goal = "k: cover property (@(posedge clk) q); endmodule"

    def fails(body, message, *args):
        line, report = run(exe, head + body, args or ("m", "4"), 2)
        check(not report and message in line, (body, message, line))
    top = "expected an input of the top module as a clock: "
    fails("logic d = 0; always @(posedge clk) d <= !d; always @(posedge clk) if (x) d <= 0; " + slow
          + goal, "expected one process that assigns the clock d (design.sv:2:")
    fails("logic d = 0; always_ff @(posedge d) d <= !d; " + slow + goal,
          "a clock cannot depend on itself: d")
    fails("logic d = 0, e = 0; always_ff @(posedge e) d <= !d; always_ff @(posedge d) e <= !e; "
          + slow + goal, "a clock cannot depend on itself: ")
    fails("logic d = 0; always_ff @(posedge clk) begin d <= 0; if (x) d <= 1; end " + slow + goal,
          "two assignments at one edge could pulse the clock d (design.sv:2:7)")
    fails("logic d = 0; always @(posedge clk) d = !d; " + slow + goal, top + "d")
    fails("logic d [0:1] = '{0, 0}; always_ff @(posedge clk) d[0] <= !d[0]; "
          "logic q = 0; always_ff @(posedge d[0]) q <= x; " + goal, top + "d[0]")
    fails(divide + "wire c = x ? d : clk; logic q = 0; always_ff @(posedge c) q <= x; " + goal,
          top + "c")
    fails(divide + "wire c = d ^ x; logic q = 0; always_ff @(posedge c) q <= x; " + goal, top + "c")
    # Edges that no edge of the source makes.
    fails(cleared + "logic q = 0; always_ff @(negedge d) q <= x; " + goal,
          "a reset makes an edge between two samples, and not all processes at @(negedge d) have "
          "the same reset (design.sv:2:7)")
    fails(cleared + "logic q = 0; always_ff @(posedge d) q <= x; "
          "j: cover property (@(negedge d) q); " + goal,
          "a reset makes an edge between two samples: negedge d, in property j (design.sv:2:")
    for edge in ("edge d", "posedge d or negedge d"):
        fails(cleared + "logic q = 0; always_ff @(posedge d) q <= x; "
              f"j: cover property (@({edge}) q); " + goal,
              "a reset makes an edge between two samples: negedge d, in property j")
    for test in ("disable iff (x) q", "disable iff (!rst_n) $past(q)",
                 "disable iff (!rst_n) $fell(x)"):
        fails(cleared + "logic q = 0; always_ff @(posedge d) q <= x; "
              f"j: cover property (@(negedge d) {test}); " + goal,
              "a reset makes an edge between two samples: negedge d, in property j")
    start = "the first value could make an edge at the start: "
    fails(divide.replace("d = 0", "d = 1") + "wire w = d; logic q = 0; always_ff @(posedge w) "
          "q <= x; " + goal, start + "posedge d (design.sv:2:7)")
    fails(divide.replace("d = 0", "d = 1") + "logic l; always_latch if (!d) l = x; wire g = d & l; "
          "logic q = 0; always_ff @(posedge g) q <= x; " + goal, start + "posedge d")
    fails("bit d; always_ff @(posedge clk) d <= !d; wire w = d; logic q = 0; "
          "always_ff @(negedge w) q <= x; " + goal, start + "negedge d (design.sv:2:5)")
    fails("logic d; initial d = 1; always @(posedge clk) d <= !d; " + slow + goal,
          start + "posedge d")
    # Delays that would change the order.
    delay = "with a clock from a register all assignments to registers need the same delay, and " \
            "wires none"
    fails("logic d = 0; always_ff @(posedge clk) d <= #1 !d; " + slow + goal, delay)
    fails(divide + "wire #1 w = x; logic q = 0; always_ff @(posedge d) q <= w; " + goal, delay)
    fails(divide + "logic mem [0:65535]; always_ff @(posedge clk) mem[at] <= x; "
          "logic q = 0; always_ff @(posedge d) q <= mem[at]; " + goal, "a process at a clock from "
          "a register reads a memory with more than 16384 words: mem")
    several = "a process at a clock behind several registers reads a register that another one " \
              "resets: p"
    two = ", one of them at a clock from a register"
    for clock in ("clk", "d"):
        fails(divide + f"logic q = 0; always @(posedge d) q <= x; always @(posedge {clock}) "
              "if (y) q <= 0; " + goal, "two processes assign q" + two)
    for body in ("c: assert ($past(x));", "if ($past(y)) c: assert (x);"):
        fails(divide + f"logic q = 0; always_ff @(posedge d) begin q <= x; {body} end " + goal,
              LIMITS[1])
    source = "always_ff @(posedge clk) r <= x; "
    target = "always_ff @(posedge clk or posedge r) if (r) p <= 0; else p <= y; "
    # The order of the processes in the source does not matter.
    for processes in (source + target, target + source):
        fails(divide + "logic r = 0, p = 0, e = 0; " + processes +
              "always_ff @(posedge d) e <= !e; logic q = 0; always_ff @(posedge e) q <= p; " +
              goal, several)
    fails(divide + "logic r = 0, p = 0, e = 0; always_ff @(posedge clk) r <= x; "
          "always_ff @(posedge d) e <= !e; logic q = 0; always_ff @(posedge e or posedge r) "
          "if (r) p <= 0; else p <= y; always_ff @(posedge e) q <= p; " + goal,
          several)
    fails(divide + "logic l; always_latch if (!d) l = x; wire g = d & l; logic p = 0, q = 0; "
          "always_ff @(posedge g) p <= x; always_ff @(posedge clk) q <= l; " + goal,
          "expected reads of a latch only at the edges of its clock: l")
    # The latch is open at one of the edges.
    fails(divide + "logic l; always_latch if (!d) l = x; logic q = 0; always_ff @(edge d) "
          "q <= l; " + goal, "expected reads of a latch only at the edges of its clock: l")
    for latch in ("logic l; always_latch if (!clk) l = x;", "wire l = x;"):
        fails(divide + latch + " wire g = d & l; logic q = 0; always_ff @(posedge g) q <= x; "
              + goal, "expected a latch that holds the enable of the gated clock g")
    single = " requires a single clock with one edge and without a gate"
    fails(divide + slow + goal.replace("clk", "d"), "--antecedents" + single, "--antecedents", "m",
          "4")
    fails(divide + slow + "k: assert property (@(posedge d) !q || x || 1); endmodule",
          "induction" + single, "--induct", "k", "--invariant", "1'b1", "m")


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
        counts += sum((simulated(rng, sim) for _ in range(args.count)), Counter())
    print("Clocks from registers:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    counts = sum((bounded(args.native, rng, sim, Postponed) for _ in range(args.count)), Counter())
    if sim:
        counts += sum((simulated(rng, sim, exe=args.native) for _ in range(args.count)), Counter())
    print("Blocks without blocking:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    args.count = max(args.count // 8, 1)
    counts = compared(args, rng)
    print("Same results behind a divider:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
