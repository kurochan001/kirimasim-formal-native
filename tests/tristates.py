# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Inout ports and nets with several drivers, which can be Z.

Random designs have pads and buses that modules at any depth drive and read. The test keeps the
drivers of each single bit. From these it writes a second version without any Z, in which a free
input gives the value of each bit that nothing drives or that two drivers fight over. Both must
give the same results in all modes. An evaluator that shares no code with the checker follows each
witness. With --sim it also predicts every net of the simulator, which knows X and Z, and the
replay tool confirms the witnesses. Inputs of the designs of other tests become inout ports or
pass through a bus, which may not change any result."""
import argparse
import itertools
import json
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from combinational import test
from disable import rejected as rejects, replay
from random_diff import check
from several_clocks import facts, recorded, run as run_design
from top_interfaces import HEAD as MODULE, ports_of

DEPTH = 4
INPUTS = dict(e=4, d=4)
STATES = dict(q=3, s=2)


class Node:
    """An expression in its module, the same one in the version without Z, its value and the
    last net bit that it depends on."""

    def __init__(self, width, text, twin, value, needs=-1, passes=False):
        self.width, self.text, self.twin, self.needs = width, text, twin, needs
        # Whether bits of a net are bits of this value, also if they are Z.
        self.passes = passes
        self.value = lambda env: value(env) & ((1 << width) - 1)

    def driven(self):
        """The text of a driver that is never Z."""
        return f"({self.text} | {self.width}'d0)" if self.passes else self.text


class Driver:
    """The bits that a driver gives to a net, each with its condition and value. A Z has none."""

    def __init__(self, text, bits, needs):
        self.text, self.bits, self.needs = text, bits, needs


class Net:
    """A net or a port with the bits of the design that it stands for, from the right."""

    def __init__(self, rng, name, bits):
        self.name, self.bits = name, bits
        low = rng.choice([0, 0, 0, 2])
        self.left, self.right = low + len(bits) - 1, low
        if rng.randrange(3) == 0:
            self.left, self.right = self.right, self.left
        self.scalar = len(bits) == 1 and rng.randrange(2) == 0

    def range(self):
        return "" if self.scalar else f"[{self.left}:{self.right}] "

    def index(self, at):
        return self.right + at if self.left >= self.right else self.right - at

    def part(self, rng, low, width):
        if width == len(self.bits) and (self.scalar or rng.randrange(3)):
            return self.name
        if width == 1:
            return f"{self.name}[{self.index(low)}]"
        first, last = self.index(low + width - 1), self.index(low)
        if rng.randrange(3) == 0:
            return f"{self.name}[{min(first, last)} +: {width}]"
        return f"{self.name}[{first}:{last}]"


class Scope:
    def __init__(self, path):
        self.path, self.nets, self.values, self.lines = path, [], [], []


class Env:
    """The values of all signals at one sample. Nets are computed when something reads them."""

    def __init__(self, design, row, outside, free):
        self.design, self.row, self.outside, self.free = design, row, outside, free
        self.found = {}

    def state(self, bit):
        """Whether a driver is on, whether two disagree, and the value."""
        if bit not in self.found:
            drivers = self.design.drivers[bit]
            values = {int(value(self)) for on, value, *_ in drivers if on(self)}
            # A bit has one open value for the case that two drivers disagree and one for the
            # case that none is on.
            value = self.free[bit + len(values) // 2 * len(self.design.drivers)] \
                if values or bit not in self.outside else self.outside[bit]
            if len(drivers) == 1 and not values and bit not in self.outside:
                # The bit of another net has a value of its own.
                source = drivers[0][1](self)
                value = value if source is None else source
            self.found[bit] = (bool(values), len(values) > 1,
                               *(values if len(values) == 1 else [value]))
        return self.found[bit]

    def floats(self, bit):
        return not self.state(bit)[0] and bit not in self.outside


class Design:
    def __init__(self, rng):
        self.rng, self.drivers, self.modules, self.twin = rng, [], [], []
        self.pads, self.names, self.count = [], {}, Counter()
        top = self.top = Scope("")
        for name, width in {**INPUTS, **STATES}.items():
            top.values.append(Node(width, name, name, lambda env, n=name: env.row[n]))
        for name in ("p", "io")[:rng.randint(1, 2)]:
            net = Net(rng, name, self.fresh(rng.randint(1, 4)))
            self.pads.append(net)
            top.nets.append(net)
            self.names[name] = net
        self.body(top, 2)
        self.next = {name: self.expr(top, width) for name, width in STATES.items()}
        self.goals = [self.goal() for _ in range(6)]

    def fresh(self, width):
        first = len(self.drivers)
        self.drivers += [[] for _ in range(width)]
        return list(range(first, first + width))

    # Values. A net can be read by the drivers of later ones only, so that there are no cycles.
    def leaf(self, scope, width, before):
        rng = self.rng
        found = [node for node in scope.values if node.needs < before and node.width >= width]
        nets = [net for net in scope.nets if len(net.bits) >= width]
        for _ in range(3):
            if nets and rng.randrange(5) < 3:
                net = rng.choice(nets)
                low = rng.randint(0, len(net.bits) - width)
                bits = net.bits[low:low + width]
                if max(bits) < before:
                    return self.read(net.part(rng, low, width), bits)
        if found and rng.randrange(6):
            node = rng.choice(found)
            low = rng.randint(0, node.width - width)
            if node.width == 1:
                return node
            select = f"[{low + width - 1}:{low}]"
            return Node(width, node.text + select, node.twin + select,
                        lambda env: node.value(env) >> low, node.needs, node.passes)
        value = rng.randrange(1 << width)
        return Node(width, f"{width}'d{value}", f"{width}'d{value}", lambda env: value)

    @staticmethod
    def read(text, bits):
        return Node(len(bits), text, "{" + ", ".join(f"r{b}" for b in reversed(bits)) + "}",
                    lambda env: sum(env.state(b)[2] << i for i, b in enumerate(bits)), max(bits),
                    True)

    def expr(self, scope, width, depth=2, before=1 << 30):
        rng = self.rng
        if depth == 0 or rng.randrange(4) == 0:
            return self.leaf(scope, width, before)

        def some(size=width):
            return self.expr(scope, size, depth - 1, before)
        form = rng.randrange(5)
        if form == 0:
            c, a, b = some(1), some(), some()
            return Node(width, f"({c.text} ? {a.text} : {b.text})",
                        f"({c.twin} ? {a.twin} : {b.twin})",
                        lambda env: a.value(env) if c.value(env) else b.value(env),
                        max(c.needs, a.needs, b.needs), a.passes or b.passes)
        if form == 1:
            a = some()
            return Node(width, f"(~{a.text})", f"(~{a.twin})", lambda env: ~a.value(env), a.needs)
        if form == 2 and width == 1:
            size = rng.randint(1, 3)
            a, b = some(size), some(size)
            return Node(1, f"({a.text} == {b.text})", f"({a.twin} == {b.twin})",
                        lambda env: a.value(env) == b.value(env), max(a.needs, b.needs))
        a, b = some(), some()
        sign, apply = rng.choice([("&", int.__and__), ("|", int.__or__), ("^", int.__xor__)])
        return Node(width, f"({a.text} {sign} {b.text})", f"({a.twin} {sign} {b.twin})",
                    lambda env: apply(a.value(env), b.value(env)), max(a.needs, b.needs))

    # Drivers.
    def wire(self, node):
        """The name of a wire with this value in the version without Z."""
        name = f"t{len(self.twin)}"
        self.twin.append(f"  wire [{node.width - 1}:0] {name} = {node.twin};")
        return name

    def driver(self, scope, width, before, depth=3, whole=True):
        """An expression whose bits can be Z. Only the whole one can have an unsized literal."""
        rng = self.rng
        form = rng.randrange(9) if depth else rng.choice([0, 1])
        if form == 0:
            node = self.expr(scope, width, 1, before)
            name = self.wire(node)
            return Driver(node.driven(), [
                (lambda env: True, lambda env, i=i: node.value(env) >> i & 1, "1'b1",
                 f"{name}[{i}]") for i in range(width)], node.needs)
        if form == 1:
            digits = "".join(rng.choice("01zz") for _ in range(width))
            text = f"{width}'b{digits}"
            if rng.randrange(2):
                digits = "z" * width
                text = rng.choice([f"{width}'bz", f"{{{width}{{1'bz}}}}", f"{width}'hz"] +
                                  ["'z"] * whole)
            if rng.randrange(4) == 0:
                self.count["constant"] += 1
                name = f"OFF{self.count['constant']}"
                scope.lines.append(f"  localparam logic [{width - 1}:0] {name} = {text};")
                text = name
            value = {"0": 0, "1": 1, "z": None}
            return Driver(text, [(lambda env, z=z: z != "z", lambda env, z=z: value[z],
                                  f"1'b{int(z != 'z')}", "Z" if z == "z" else f"1'b{z}")
                                 for z in reversed(digits)], -1)
        if form == 2:
            return self.copy(scope, width, before)
        if form == 3 and width > 1:
            cut = rng.randint(1, width - 1)
            high = self.driver(scope, width - cut, before, depth - 1, False)
            low = self.driver(scope, cut, before, depth - 1, False)
            return Driver(f"{{{high.text}, {low.text}}}", low.bits + high.bits,
                          max(high.needs, low.needs))
        if form == 4 and width > 1:
            size = rng.choice([n for n in range(1, width) if width % n == 0])
            one = self.driver(scope, size, before, depth - 1, False)
            return Driver(f"{{{width // size}{{{one.text}}}}}", one.bits * (width // size),
                          one.needs)
        c = self.expr(scope, rng.choice([1, 1, 1, 2]), 1, before)
        name = self.wire(c)
        yes = self.driver(scope, width, before, depth - 1, whole)
        no = self.driver(scope, width, before, depth - 1, whole)

        def merge(a, b):
            return (lambda env: (a if c.value(env) else b)[0](env),
                    lambda env: (a if c.value(env) else b)[1](env),
                    f"(|{name} ? {a[2]} : {b[2]})", f"(|{name} ? {a[3]} : {b[3]})")
        text = f"{c.text} ? {yes.text} : {no.text}"
        # A condition inside another one needs no parentheses on the right.
        return Driver(f"({text})", [merge(a, b) for a, b in zip(yes.bits, no.bits)],
                      max(c.needs, yes.needs, no.needs))

    def copy(self, scope, width, before):
        """Another net drives nothing where nothing drives it."""
        rng = self.rng
        nets = [net for net in scope.nets if len(net.bits) >= width]
        for _ in range(4 if nets else 0):
            net = rng.choice(nets)
            low = rng.randint(0, len(net.bits) - width)
            bits = net.bits[low:low + width]
            if max(bits) < before:
                self.count["copies"] += 1
                return Driver(net.part(rng, low, width), [
                    (lambda env, b=b: not env.floats(b), lambda env, b=b: env.state(b)[2],
                     f"o{b}", f"r{b}") for b in bits], max(bits))
        return self.driver(scope, width, before, 0, False)

    def target(self, scope, width=None):
        """Some bits of the nets of a module, no bit twice."""
        rng = self.rng
        pieces, bits = [], []
        for _ in range(rng.choice([1, 1, 1, 2, 3])):
            net = rng.choice(scope.nets)
            size = len(net.bits) if rng.randrange(2) else rng.randint(1, len(net.bits))
            low = rng.randint(0, len(net.bits) - size)
            if not set(net.bits[low:low + size]) & set(bits):
                pieces.insert(0, net.part(rng, low, size))
                bits += net.bits[low:low + size]
        return pieces[0] if len(pieces) == 1 else "{" + ", ".join(pieces) + "}", bits

    def drive(self, bits, driver):
        for bit, one in zip(bits, driver.bits, strict=True):
            self.drivers[bit].append(one)

    def assign(self, scope):
        text, bits = self.target(scope)
        driver = self.driver(scope, len(bits), min(bits))
        self.drive(bits, driver)
        scope.lines.append(f"  assign {text} = {driver.text};")

    def body(self, scope, depth):
        rng = self.rng
        for i in range(rng.randint(0 if scope.nets else 1, 2)):
            net = Net(rng, f"w{i}", self.fresh(rng.randint(1, 4)))
            scope.nets.append(net)
            self.names[scope.path + net.name] = net
            # Each bit needs a driver, and the first one can be in the declaration.
            driver = self.driver(scope, len(net.bits), min(net.bits))
            self.drive(net.bits, driver)
            kind = rng.choice(["wire", "tri", "wire logic"])
            scope.lines += [f"  {kind} {net.range()}{net.name} = {driver.text};"] \
                if rng.randrange(2) else [f"  {kind} {net.range()}{net.name};",
                                          f"  assign {net.name} = {driver.text};"]
        forms = [self.assign] * 4 + [self.loop, self.array] + [self.child] * 3 * (depth > 0)
        for form in rng.choices(forms, k=rng.randint(1, 3)):
            form(scope) if form != self.child else self.child(scope, depth - 1)

    def ports(self, scope, bits):
        """An enable and a value for each bit, as wires of the module."""
        self.count["loop"] += 1
        names = []
        for name in "cv":
            node = self.expr(scope, len(bits), 1, min(bits))
            name = f"{name}{self.count['loop']}"
            scope.lines.append(f"  wire [{len(bits) - 1}:0] {name} = {node.driven()};")
            names.append((name, node, self.wire(node)))
        (_, on, on_twin), (_, value, twin) = names
        self.drive(bits, Driver("", [
            (lambda env, i=i: on.value(env) >> i & 1,
             lambda env, i=i: value.value(env) >> i & 1 if on.value(env) >> i & 1 else None,
             f"{on_twin}[{i}]", f"({on_twin}[{i}] ? {twin}[{i}] : Z)") for i in range(len(bits))],
            0))
        return names[0][0], names[1][0]

    def loop(self, scope):
        """One assignment for each bit."""
        net = self.rng.choice(scope.nets)
        if net.scalar:
            return
        c, v = self.ports(scope, net.bits)
        at = f"i + {net.right}" if net.left >= net.right else f"{net.right} - i"
        scope.lines.append(f"  for (genvar i = 0; i < {len(net.bits)}; i++)\n"
                           f"    assign {net.name}[{at}] = {c}[i] ? {v}[i] : 1'bz;")

    def array(self, scope):
        """An array of instances, one for each bit."""
        text, bits = self.target(scope)
        c, v = self.ports(scope, bits)
        name, width = f"y{self.count['loop']}", len(bits)
        sizes = self.rng.choice([f"[{width - 1}:0]", f"[0:{width - 1}]", f"[{width}]"])
        scope.lines += [f"  wire [{width - 1}:0] {name};",
                        f"  pad_cell u{name} {sizes} (.pad({text}), .oe({c}), .o({v}), "
                        f".i({name}));"]
        scope.values.append(self.read(name, bits))
        self.count["array"] = 1

    def child(self, scope, depth):
        rng = self.rng
        self.count["child"] += 1
        kind = f"part{self.count['child']}"
        inside = Scope(f"{scope.path}u{kind}.")
        ports, links = [], []
        for name in ("a", "b")[:rng.randint(1, 2)]:
            text, bits = self.target(scope)
            net = Net(rng, name, bits)
            inside.nets.append(net)
            self.names[inside.path + name] = net
            # Each net has a driver elsewhere, whose value also passes into an output then.
            ports.append(rng.choice(["inout ", "inout wire ", "inout tri ", "inout logic ",
                                     "output ", "output wire ", "output tri "]) +
                         f"{net.range()}{name}")
            links.append(f".{name}({text})")
        first = min(bit for net in inside.nets for bit in net.bits)
        for name in ("x", "z")[:rng.randint(1, 2)]:
            node = self.expr(scope, rng.randint(1, 3), 1, first)
            ports.append(f"input [{node.width - 1}:0] {name}")
            links.append(f".{name}({node.text})")
            twin = self.wire(node)
            inside.values.append(Node(node.width, name, twin, node.value, node.needs, node.passes))
        self.body(inside, depth)
        for name in ("y", "yy")[:rng.randint(0, 2)]:
            node = self.expr(inside, rng.randint(2, 3))
            ports.append(f"output [{node.width - 1}:0] {name}")
            inside.lines.append(f"  assign {name} = {node.text};")
            outer = f"{name}{self.count['child']}_{kind}"
            links.append(f".{name}({outer})")
            scope.lines.insert(0, f"  wire [{node.width - 1}:0] {outer};")
            scope.values.append(Node(node.width, outer, self.wire(node), node.value, node.needs,
                                     node.passes))
        order = list(range(len(ports)))
        rng.shuffle(order)
        self.modules.append("\n".join([f"module {kind}({', '.join(ports[i] for i in order)});",
                                       *inside.lines, "endmodule"]))
        scope.lines.append(f"  {kind} u{kind}({', '.join(links)});")

    def goal(self):
        rng = self.rng
        a, b = (self.expr(self.top, 1) for _ in range(2))
        then, bad = rng.choice(["##1", "&&"]), rng.randrange(2)

        # What has to hold at the last samples of a witness.
        ends = [a.value, lambda env: bool(b.value(env)) != bad]
        if then == "&&":
            ends = [lambda env, ends=ends: all(one(env) for one in ends)]
        arrow = "|->" if then == "&&" else "|=>"
        return [f"assert property (@(posedge clk) {t(a)} {arrow} {t(b)})" if bad else
                f"cover property (@(posedge clk) {t(a)} {then} {t(b)})" for t in TEXTS], ends

    def source(self):
        ports = [f"input [{w - 1}:0] {n}" for n, w in INPUTS.items()]
        ports += [f"inout {net.range()}{net.name}" for net in self.pads]
        cell = ["module pad_cell(inout pad, input oe, o, output i);",
                "  assign pad = oe ? o : 1'bz, i = pad;", "endmodule"] * self.count["array"]
        return "\n".join([
            *cell, *self.modules, f"module m(input clk, {', '.join(ports)});",
            *(f"  logic [{w - 1}:0] {n};" for n, w in STATES.items()), *self.top.lines,
            *(f"  always_ff @(posedge clk) {n} <= {e.text};" for n, e in self.next.items()),
            *(f"  g{i}: {text};" for i, ((text, _), _) in enumerate(self.goals)), "endmodule\n"])

    def without_z(self):
        last = len(self.drivers) - 1
        pads = {bit for net in self.pads for bit in net.bits}
        rows = []
        for bit, all_ in enumerate(self.drivers):
            on = " | ".join(["1'b0", *(one[2] for one in all_)])
            value = " | ".join(["1'b0", *(f"({one[2]} & {one[3]})" for one in all_)])
            clash = " | ".join(["1'b0", *(f"({a[2]} & {b[2]} & ({a[3]} ^ {b[3]}))"
                                          for a, b in itertools.combinations(all_, 2))])
            other = f"outside[{bit}]" if bit in pads else all_[0][3] if len(all_) == 1 else "Z"
            text = re.sub(r"\bZ\b", f"free[{bit}]", f"n{bit} ? ({value}) : {other}")
            rows += [f"  wire n{bit} = {on};",
                     f"  wire o{bit} = {'1' if bit in pads else f'n{bit}'};",
                     re.sub(r"\bZ\b", "1'b0", f"  wire r{bit} = ({clash}) ? free[{bit}] : ") +
                     f"{text};"]
        ports = [f"input [{w - 1}:0] {n}" for n, w in INPUTS.items()]
        # The wires stand in any order, so declare them first.
        names = [re.match(r"  wire (\[\S+\] )?(\w+) = (.*);", row, re.S)
                 for row in (*rows, *self.twin)]
        return "\n".join([
            f"module m(input clk, {', '.join(ports)}, input [{last}:0] free, outside);",
            *(f"  logic [{w - 1}:0] {n};" for n, w in STATES.items()),
            *(f"  wire {one[1] or ''}{one[2]};" for one in names),
            *(f"  assign {one[2]} = {one[3]};" for one in names),
            *(f"  always_ff @(posedge clk) {n} <= {e.twin};" for n, e in self.next.items()),
            *(f"  g{i}: {text};" for i, ((_, text), _) in enumerate(self.goals)), "endmodule\n"])

    # Witnesses.
    def env(self, row, rng, binary=True):
        """The values at a sample of a trace, with random ones for everything that is open."""
        number = {name: int(str(row[name]), 2) if binary else row[name]
                  for name in (*INPUTS, *STATES)}
        outside = {bit: rng.randrange(2) if digit == "z" else int(digit) for net in self.pads
                   for bit, digit in zip(net.bits, reversed(str(row[net.name])), strict=True)}
        return Env(self, number, outside, self.choice(rng))

    def choice(self, rng):
        return [rng.randrange(2) for _ in range(2 * len(self.drivers))]

    def follow(self, goal, ends, rng):
        """Each sample must lead to the next one, with some values for the nets that the report
        names and with any for the others."""
        trace = goal["trace"]
        check(len(trace) >= len(ends), goal)
        for t, row in enumerate(trace):
            ways = set()
            for read in goal.get("unknown_reads", []):
                if read["sample"] == t:
                    way, = set(read) - {"sample"}
                    # An assignment to several nets has one literal for all of them.
                    names = read[way].split(", ")
                    check(set(names) <= self.names.keys(), (self.source(), goal))
                    ways.add((way, tuple(bit for name in names for bit in self.names[name].bits)))
            end = ends[t - len(trace)] if t >= len(trace) - len(ends) else lambda env: True

            def fits(env):
                return (t + 1 == len(trace) or all(e.value(env) == int(str(trace[t + 1][n]), 2)
                                                   for n, e in self.next.items())) and end(env)
            fixed = {bit + (way == "conflict") * len(self.drivers)
                     for way, bits in ways for bit in bits}

            def isReported(env):
                shown = {net.name: "".join("z" if env.state(bit)[0] else str(env.outside[bit])
                                           for bit in reversed(net.bits)) for net in self.pads}
                if not fits(env) or any(shown[net.name] != str(row[net.name])
                                        for net in self.pads):
                    return False
                others = [self.env(row, rng) for _ in range(8)]
                for other in others:
                    other.free = [env.free[bit] if bit in fixed else value
                                  for bit, value in enumerate(other.free)]
                # The other open values can decide which of the reported ones counts.
                return all(fits(other) for other in others) and all(
                    any(one.state(bit)[1] if way == "conflict" else one.floats(bit)
                        for one in (env, *others) for bit in bits) for way, bits in ways)
            check(any(isReported(self.env(row, rng)) for _ in range(5000)),
                  (self.source(), goal, t))


TEXTS = (lambda node: node.text, lambda node: node.twin)


def run(exe, source, tmp, name):
    sv, out = Path(tmp) / f"{name}.sv", Path(tmp) / name
    sv.write_text(source)
    r = subprocess.run([exe, "--details", "m", str(DEPTH), sv, out], capture_output=True,
                       text=True, timeout=60)
    if r.returncode == 2 and "multiple combinational drivers for " in r.stderr:
        return re.search(r"drivers for (\S+) \(", r.stderr)[1]
    # The same at an output of a child, without the name.
    if r.returncode == 2 and re.search("assignment to a connected port|invalid child output "
                                       "destination|conflicting child output drivers", r.stderr):
        return ""
    check(r.returncode in (0, 1, 4), (source, r))
    return json.loads((out / "report.json").read_text())


def generated(exe, rng, sim, count, prove):
    design = Design(rng)
    source, twin = design.source(), design.without_z()
    with tempfile.TemporaryDirectory() as tmp:
        report = run(exe, source, tmp, "z")
        if isinstance(report, str):
            # Several drivers are a mistake if none of them is ever off.
            for _ in range(200):
                row = {name: rng.randrange(1 << w) for name, w in {**INPUTS, **STATES}.items()}
                env = design.env({**row, **{net.name: "z" * len(net.bits) for net in design.pads}},
                                 rng, binary=False)
                nets = [design.names[report].bits] if report else \
                    [[bit] for bit, drivers in enumerate(design.drivers) if len(drivers) > 1]
                check(any(all(on(env) for bit in net for on, *_ in design.drivers[bit])
                          for net in nets), (source, report))
            count["never off"] += 1
            return
        other = run(exe, twin, tmp, "twin")
        found = [[(p["id"], p["status"], p.get("sample")) for p in r["properties"]]
                 for r in (report, other)]
        check(found[0] == found[1], (source, twin, found))
        for net in design.pads:
            check(report["signals"][net.name]["kind"] == "inout" and
                  report["signals"][net.name]["width"] == len(net.bits), (source, report))
        ends = {f"g{i}": end for i, (_, end) in enumerate(design.goals)}
        for p in report["properties"]:
            count[p["status"]] += 1
            if "trace" not in p:
                continue
            reads = p.get("unknown_reads", [])
            check(all(len(read) == 2 and set(read) & {"floating", "conflict"} and
                      0 <= read["sample"] <= p["sample"] for read in reads), (source, p))
            design.follow(p, ends[p["id"]], rng)
            count.update(next(iter(set(read) - {"sample"})) for read in reads)
            count["needs an open value" if reads else "needs none"] += 1
            if sim and not reads:
                try:
                    replay(sim, source, report, p["id"],
                           [name for name in STATES if name in report["signals"]])
                    count["replayed"] += 1
                except RuntimeError:
                    # The value of an open bit does not matter, but the simulator computes with an
                    # X or Z, as in "w == w".
                    check(any(env.state(bit)[1] or env.floats(bit) for row in p["trace"]
                              for env in [design.env(row, rng)]
                              for bit in range(len(design.drivers))), (source, p))
                    count["X in the simulator"] += 1
        if prove:
            goal = next((f"g{i}" for i, ((text, _), _) in enumerate(design.goals)
                         if text.startswith("assert")), None)
            for mode in (["--k-induct", goal, "m", "2"], ["--find-invariant", goal, "m"]):
                if not goal:
                    break
                results = []
                for name in ("z", "twin"):
                    out = Path(tmp) / f"{name}{len(mode)}"
                    r = subprocess.run([exe, *mode, Path(tmp) / f"{name}.sv", out],
                                       capture_output=True, text=True, timeout=60)
                    check(r.returncode in (0, 1, 4), (source, r))
                    results.append((r.returncode, r.stdout))
                check(results[0] == results[1], (source, mode, results))
                count[f"{mode[0]} {results[0][1].split()[0]}"] += 1
    if sim:
        count["values in the simulator"] += simulated(sim, design, source, rng)


def simulated(sim, design, source, rng, samples=30):
    """The simulator must agree about each bit that is 0, 1 or Z there, and about each bit whose
    drivers read no X or Z."""
    names = sorted(design.names)
    width = sum(len(design.names[name].bits) for name in names)
    lines, envs = [], []
    for _ in range(samples):
        row = {name: rng.randrange(1 << w) for name, w in {**INPUTS, **STATES}.items()}
        outside = {bit: rng.randrange(2) for net in design.pads for bit in net.bits}
        # Several choices for the bits that are open.
        some = [Env(design, row, outside, design.choice(rng)) for _ in range(4)]
        envs.append(some)
        lines += [f"    {'dut.' * (n in STATES)}{n} = {v};" for n, v in row.items()]
        for net in design.pads:
            # Z where some choice has a driver. Then the simulator can have an X there.
            digits = "".join("z" if any(env.state(b)[0] for env in some) else str(outside[b])
                             for b in reversed(net.bits))
            lines.append(f"    k_{net.name} = {len(net.bits)}'b{digits};")
        lines.append(f'    #1 $display("row %b", {{{", ".join("dut." + n for n in names)}}});')
    ports = [f"  logic [{w - 1}:0] {n};" for n, w in INPUTS.items()]
    for net in design.pads:
        ports += [f"  logic [{len(net.bits) - 1}:0] k_{net.name};",
                  f"  wire [{len(net.bits) - 1}:0] n_{net.name} = k_{net.name};"]
    links = [f".{n}({n})" for n in INPUTS] + [f".{net.name}(n_{net.name})" for net in design.pads]
    bench = "\n".join(["module tb;", *ports, f"  m dut(.clk(1'b0), {', '.join(links)});",
                       "  initial begin", *lines, "    $finish;", "  end", "endmodule\n"])
    # Only the logic counts here. The testbench sets the registers.
    text = "\n".join(line for line in source.splitlines()
                     if not re.match(r"  (g\d+:|always_ff)", line))
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "design.sv").write_text(text)
        (Path(tmp) / "tb.sv").write_text(bench)
        r = subprocess.run([sim, "--state=4", "--top=tb", "design.sv", "tb.sv"], cwd=tmp,
                           capture_output=True, text=True, timeout=60)
    rows = re.findall(r"^row ([01xz]+)$", r.stdout, re.M)
    check(r.returncode == 0 and len(rows) == samples, (bench, source, r.stderr))
    known = 0
    for digits, some in zip(rows, envs):
        check(len(digits) == width, (source, digits))
        digits = iter(digits)
        for name in names:
            for bit in reversed(design.names[name].bits):
                digit = next(digits)
                driven = {env.state(bit)[0] for env in some}
                values = {env.state(bit)[2] for env in some}
                clear = all(env.state(b)[0] or b in env.outside for env in some
                            for b in range(bit)) and not any(
                                env.state(b)[1] for env in some for b in range(bit))
                if digit == "z":
                    check(driven == {False} and bit not in some[0].outside, (source, name, digits))
                elif digit != "x":
                    check(values == {int(digit)}, (source, some[0].row, name, bit, digit, values))
                if clear:
                    env = some[0]
                    wanted = "x" if env.state(bit)[1] else "z" if env.floats(bit) else \
                        str(env.state(bit)[2])
                    check(digit == wanted, (source, some[0].row, name, bit, digit, wanted))
                    known += 1
    return known


def through_nets(rng, source):
    """The design with inputs that come through inout ports and shared nets, and whether some of
    them can be open or on for a moment."""
    head = MODULE.search(source)
    ports = head and ports_of(head[1])
    clocks = set(re.findall(r"edge\s+(\w+)", source))
    if not ports or "kf_" in source or re.search(r"\binterface\b|\bbind\b", source):
        return None, None
    header, lines, shared = [], [], False
    for direction, kind, name, array in ports:
        way = rng.randrange(6)
        # A net has four states and is no clock.
        if direction != "input" or array or re.search(r"\bbit\b", kind) or name == "clk" or \
                (name in clocks and not re.search(rf"\bif\s*\(!?{name}\)", source)) or way == 0:
            header.append(f"{direction} {kind} {name} {array}")
            continue
        kind = re.sub(r"\b(logic|wire|reg)\b", "", kind).strip()
        size = f"$bits(kf_{name})"
        if way == 1:
            header.append(f"inout {kind} {name}")
        elif way == 2:
            header.append(f"inout {kind} kf_{name}")
            lines.append(f"  wire {kind} {name}; kf_link #({size}) kf_u{name}(kf_{name}, {name});")
        else:
            # The input has its value, whatever these enables do.
            shared = True
            lines.append(f"  wire {kind} {name}; wire {kind} kf_{name};" if way == 3 else
                         f"  wire {kind} {name};")
            header.append({3: f"inout {kind} kf_x{name}", 4: f"inout {kind} kf_{name}",
                           5: f"input {kind} kf_{name}"}[way])
            lines.append({
                3: f"  kf_pad #({size}) kf_u{name}(kf_x{name}, kf_on[0], kf_on[1], kf_{name});\n"
                   f"  assign {name} = kf_{name};",
                4: f"  assign {name} = kf_{name};\n"
                   f"  assign kf_{name} = kf_on[1] ? {{{size}{{kf_on[2]}}}} : 'z;",
                5: f"  assign {name} = kf_on[0] ? kf_{name} : 'z;\n"
                   f"  assign {name} = kf_on[0] ? 'z : kf_{name};"}[way])
    if not lines and not any(port.startswith("inout") for port in header):
        return None, None
    return ("module kf_link #(parameter W = 1)(inout [W-1:0] a, output [W-1:0] y);\n"
            "  assign y = a;\nendmodule\n"
            "module kf_pad #(parameter W = 1)(inout [W-1:0] a, input e, v, output [W-1:0] y);\n"
            "  for (genvar i = 0; i < W; i++) assign a[i] = e ? v : 1'bz;\n  assign y = a;\n"
            "endmodule\n" + source[:head.start()] +
            f"module m({', '.join(header)}, input [2:0] kf_on);\n" + "\n".join(lines) +
            source[head.end():]), shared


def compared(exe, rng, count):
    """No result of another test may change."""
    counts = Counter()
    for source, options, _, wanted in recorded(argparse.Namespace(native=exe, count=count), rng):
        design, shared = through_nets(rng, source)
        if not design:
            continue
        line, report = run_design(exe, design, options)
        if shared and re.search(r"(asynchronous reset|disable iff) cannot|a net that can be Z|"
                                r"reads a net that several", line):
            counts["a place that needs a value"] += 1
            continue
        found = json.loads(json.dumps(facts(report))) if report else None
        check(found == wanted, (design, options, wanted, found, line))
        counts["same"] += 1
    return counts


HEADER = "module m(input clk, e, f, input [3:0] d, g, inout [3:0] io, inout p);\n"
PAD = """module pad(inout io, input oe, o, output i);
  assign io = oe ? o : 1'bz; assign i = io;
endmodule
"""


def goals(exe, body, code=0, before="", options=()):
    report = test(exe, f"{before}{HEADER}{body}\nendmodule\n", code, ("--details", *options))
    return report, {p["id"]: p for p in report["properties"]}


# Every bit can have its own condition. The one in the port has more bits than each target.
SOURCES = ("module bits(output [3:0] y, input [3:0] on, v);\n"
           "for (genvar i = 0; i < 4; i++) assign y[i] = on[i] ? v[i] : 1'bz;\nendmodule\n"
           "module both(inout [3:0] y, input [3:0] on, v);\n"
           "wire [3:0] w; bits b(w, on, v); assign y = w;\nendmodule\n"
           "module through(inout x, output y); assign y = x; endmodule\n"
           "module drive(inout x, input v); assign x = v; endmodule\n"
           "module same(input x, output y); assign y = x; endmodule\n"
           "module copy(output y, input e, v, output r); assign y = e ? v : 1'bz, r = y; "
           "endmodule\n"
           "module nest(output tri y, input e, v, output r); copy u(y, e, v, r); endmodule\n"
           "module own(output logic y, input e, v, output r); assign y = e ? v : 1'bz, r = y; "
           "endmodule\n"
           "module none(output wire y, r); assign r = y; endmodule\n"
           "module hold(inout x, output r); none u(x, r); endmodule\n"
           "module pair(output wire y [2], input e, v, output r); assign y[0] = e ? v : 1'bz, "
           "y[1] = 1'b0, r = y[0]; endmodule\n"
           "module flop(inout c, input d, output logic q); always_ff @(posedge c) q <= d; "
           "endmodule\n")
EACH = ("a: assert property (@(posedge clk) {io[2:0], p} == ({io[2:0], p} & ~g | d & g));\n"
        "c: cover property (@(posedge clk) g == 5 && d == 4 && {io, p} == 5'b11110);")
FORMS = (
    "bits b({io[2:0], p}, g, d);\n" + EACH, "both b({io[2:0], p}, g, d);\n" + EACH,
    "wire [3:0] w; bits b(w, g, d); assign {io[2:0], p} = w;\n" + EACH,
    "wire [3:0] w; bits b(w, g, d); assign io[2:0] = w[3:1], p = w[0];\n" + EACH,
    # A shorter value is extended with zeros, which are never off, or with its sign.
    "assign io = e ? f : 1'bz;\na: assert property (@(posedge clk) io[3:1] == 0 && "
    "(!e || io[0] == f));\nc: cover property (@(posedge clk) !e && !f && io[0]);",
    "assign io = e ? 4'sd3 : 1'sbz;\na: assert property (@(posedge clk) e |-> io == 3);\n"
    "c: cover property (@(posedge clk) !e && io == 5);",
    "wire signed [1:0] s = {e ? f : 1'bz, 1'b1}; assign io = s;\n"
    "a: assert property (@(posedge clk) io[0] && (!e || io[3:1] == {3{f}}));\n"
    "c: cover property (@(posedge clk) !e && io == 5);",
    "assign p = e ? d : 4'bz;\na: assert property (@(posedge clk) e |-> p == d[0]);\n"
    "c: cover property (@(posedge clk) !e && p != d[0]);",
    # A net passes on whether it is Z, for each bit and with all of its drivers.
    "wire w; assign w = e ? f : 1'bz, w = g[0] ? d[0] : 1'bz; assign p = w;\n"
    "a: assert property (@(posedge clk) (!e || g[0] || p == f) && (e || !g[0] || p == d[0]));\n"
    "c: cover property (@(posedge clk) !e && !g[0] && p && !f ##1 e && !g[0] && p);",
    "wire [1:0] w; assign w = e ? d[1:0] : 2'bzz, w[0] = f ? 1'b1 : 1'bz; assign io[1:0] = w;\n"
    "a: assert property (@(posedge clk) (!e || io[1] == d[1]) && (e || !f || io[0]));\n"
    "c: cover property (@(posedge clk) !e && f && io[1:0] == 3 ##1 !e && !f && io[1:0] == 2);",
    # Two nets that are never on together, read in all ways that pass on a Z.
    *(f"{kind} v = e ? d : 4'bz; {kind} w = e ? 4'bz : g;\ntri [1:0] y; assign y = {one}, "
      f"y = {two};\na: assert property (@(posedge clk) y == (e ? d{bits} : g{bits}));\n"
      f"c: cover property (@(posedge clk) e && y == 1 ##1 !e && y == 2);"
      for kind, one, two, bits in (
          ("wire [3:0]", "v", "w", "[1:0]"), ("wire [3:0]", "v[2:1]", "w[2:1]", "[2:1]"),
          ("wire [3:0]", "{v[3], v[2]}", "{w[3], w[2]}", "[3:2]"),
          ("wire struct packed {logic [1:0] a, b;}", "v.a", "w.a", "[3:2]"))),
    "tri [1:0] y; assign y = {2{e ? f : 1'bz}}, y = {2{e ? 1'bz : g[0]}};\n"
    "a: assert property (@(posedge clk) y == {2{e ? f : g[0]}});\n"
    "c: cover property (@(posedge clk) e && y == 3 ##1 !e && y == 3);",
    "wire [3:0] w; bits b(w, g & {4{e}}, d); assign w = e ? 4'bz : 4'd9; assign io = w;\n"
    "a: assert property (@(posedge clk) e ? (io & g) == (d & g) : io == 9);\n"
    "c: cover property (@(posedge clk) e && !g && io == 6);",
    # A port of the top always has a value, one of a child has what is outside the child.
    "wire w; assign w = p, p = e ? f : 1'bz, io[0] = w;\n"
    "a: assert property (@(posedge clk) io[0] == p);\n"
    "c: cover property (@(posedge clk) !e && !f && p);",
    "wire w = e ? f : 1'bz; through t(w, p);\na: assert property (@(posedge clk) !e || p == f);\n"
    "c: cover property (@(posedge clk) !e && !f && p);",
    "wire w = e ? f : 1'bz; tri y; through t(w, y); assign y = e ? 1'bz : g[0];\n"
    "a: assert property (@(posedge clk) y == (e ? f : g[0]));\n"
    "c: cover property (@(posedge clk) e && y ##1 !e && y);",
    "wire [1:0] w; assign w[1] = e ? f : 1'bz, w[0] = 1'b0, io[1:0] = w;\n"
    "a: assert property (@(posedge clk) !io[0] && (!e || io[1] == f));\n"
    "c: cover property (@(posedge clk) !e && !f && io[1]);",
    "wire [1:0] w; assign w[1] = e ? f : 1'bz; assign p = w[1], p = e ? 1'bz : d[0];\n"
    "a: assert property (@(posedge clk) p == (e ? f : d[0]));\n"
    "c: cover property (@(posedge clk) e && p ##1 !e && p);",
    # An output that is a net also passes in what the other drivers give. A variable does not.
    *(f"wire w, r; {kind} u(w, e, f, r); assign w = g[0] ? d[0] : 1'bz;\n"
      "a: assert property (@(posedge clk) r == w && (!e || g[0] || r == f) && "
      "(e || !g[0] || r == d[0]));\n"
      "c: cover property (@(posedge clk) !e && g[0] && r ##1 e && !g[0] && r);"
      for kind in ("copy", "nest")),
    "wire w, r; own u(w, e, f, r); assign w = g[0] ? d[0] : 1'bz;\n"
    "a: assert property (@(posedge clk) (!e || r == f) && (e || !g[0] || w == d[0]));\n"
    "c: cover property (@(posedge clk) !e && g[0] && w ##1 e && !g[0] && r && w);",
    "wire r; copy u(p, e, f, r);\na: assert property (@(posedge clk) r == p && (!e || r == f));\n"
    "c: cover property (@(posedge clk) !e && !f && r);",
    "wire w, r; none u(w, r); assign w = e ? f : 1'bz;\n"
    "a: assert property (@(posedge clk) !e || r == f);\nc: cover property (@(posedge clk) e && r);",
    "wire w = f, r; none u(w, r);\na: assert property (@(posedge clk) r == f);\n"
    "c: cover property (@(posedge clk) r);",
    "wire r; none u(p, r);\na: assert property (@(posedge clk) r == p);\n"
    "c: cover property (@(posedge clk) r ##1 !r);",
    "logic q; wire r; none u(p, r);\n"
    "always_ff @(posedge clk or posedge p) if (p) q <= 0; else q <= 1;\n"
    "a: assert property (@(posedge clk) p |-> r && !q);\n"
    "c: cover property (@(posedge clk) q ##1 p);",
    "wire w = e ? f : 1'bz; tri y; none u(w, y); assign y = e ? 1'bz : g[0];\n"
    "a: assert property (@(posedge clk) y == (e ? f : g[0]));\n"
    "c: cover property (@(posedge clk) e && y ##1 !e && y);",
    "wire w = f, r; hold u(w, r);\na: assert property (@(posedge clk) disable iff (w) 1 |=> !r);\n"
    "c: cover property (@(posedge clk) r ##1 !r);",
    "wire w [2]; wire r, z; pair u(w, e, f, r); assign w[0] = e ? 1'bz : d[0], z = w[1];\n"
    "a: assert property (@(posedge clk) r == (e ? f : d[0]) && !z);\n"
    "c: cover property (@(posedge clk) e && r ##1 !e && r);",
    "wire w; drive x(w, e); same y(f, w);\na: assert property (@(posedge clk) e == f |-> w == f);\n"
    "c: cover property (@(posedge clk) e && f && w);",
    # What nothing drives inside passes on a clock or a reset. A branch that is left out does not
    # count.
    "logic q; flop r(clk, f, q);\na: assert property (@(posedge clk) f |=> q);\n"
    "c: cover property (@(posedge clk) !q ##1 q);",
    "if (0) begin : gone assign p = e ? f : 1'bz; end\nlogic q;\n"
    "always_ff @(posedge clk or posedge p) if (p) q <= 0; else q <= 1;\n"
    "a: assert property (@(posedge clk) p |-> !q);\nc: cover property (@(posedge clk) q ##1 p);",
    # X and Z beside each other. An X is on and has any value, a Z is off.
    *(f"assign io = e ? 4'bzx0z : 4'bx1zx;\na: assert property (@(posedge clk) e ? !io[1] : "
      f"io[2]);\nc: cover property (@(posedge clk) {'!' * (v < 16)}e && io == {v % 16});"
      for v in (4, 5, 7, 14, 15, 16, 21, 25, 28, 29)))


def directed(exe):
    def holds(body, before="", options=(), reads=False):
        _, found = goals(exe, body, 0, before, options)
        check(all(p["status"] in ("BOUNDED_SAFE", "COVERED") and
                  (reads or "unknown_reads" not in p) for p in found.values()), (body, found))

    def fails(body, reads, before="", trace=None):
        _, found = goals(exe, body, 1, before)
        goal = found["a"]
        check(goal["status"] == "FAILED" and goal.get("unknown_reads", []) == reads and
              (trace is None or trace.items() <= goal["trace"][-1].items()), (body, goal))
    a, c = "a: assert property (@(posedge clk) ", "c: cover property (@(posedge clk) "
    # The design drives a port only for some values of a signal that starts as X. The report
    # shows who drives it if anything reads the port.
    late = "logic s; always_ff @(posedge clk) s <= e;\nassign p = (s === 1'b1) ? f : 1'bz;\n"
    report, found = goals(exe, f"{late}c: cover property (@(posedge clk) 1 ##1 !p && !f);")
    check(found["c"]["status"] == "COVERED" and "unknown_reads" not in found["c"] and
          found["c"]["trace"][1]["p"] == ("z" if found["c"]["trace"][1]["s"] else 0), found)
    report, _ = goals(exe, f"{late}{c}e);")
    check("p" not in report["signals"], report["signals"])
    # The check of a candidate cannot follow an X, but here nothing depends on one.
    run_design(exe, f"module m(input clk, e, f, inout p);\n{late}logic q = 0; "
               f"always_ff @(posedge clk) q <= 0;\n{a}!q);\nendmodule\n", ["--induct", "a", "m"], 0)
    # The same for bits without a driver. Here only one of them decides.
    gap = "wire [1:0] w, v = {w[1], w[0]}; assign w[0] = e;\n"
    holds(f"{gap}assign p = v[0] ? f : 1'bz;\n{a}e |-> p == f); {c}!e && p);")
    report, _ = goals(exe, f"{gap}assign p = v[1] ? f : 1'bz;\n{c}e);")
    check("p" not in report["signals"], report["signals"])
    # Something outside drives a bit exactly while the design does not.
    fails("assign io = e ? d : 'z; assign p = f ? 1'b1 : 1'bz;\n" + a +
          "!(e && !f && d == 5 && p));", [], trace={"io": "zzzz", "p": 1, "d": "0101"})
    fails("assign io[2:1] = 2'd1; assign p = 1'b0;\n" + a + "io != 4'b1010 && !p);", [],
          trace={"io": "1zz0", "p": "z"})
    holds(f"assign io = e ? d : 'z;\n{a}e |-> io == d);\n{c}!e && io == 9 ##1 e && io == 6);")
    # A port that nothing in the design drives is like an input, also in a reset or a condition.
    holds("logic q; always_ff @(posedge clk or posedge p) if (p) q <= 0; else q <= 1;\n"
          f"{a}disable iff (p) 1 |=> q); {c}q ##1 p);")
    report, _ = goals(exe, f"{c}io[2] ##1 !io[2]);")
    kinds = {name: meta["kind"] for name, meta in report["signals"].items()}
    check(kinds == {**dict.fromkeys("defg", "input"), "io": "inout", "p": "inout"}, kinds)
    # The report has a port once, also if the design drives it.
    report, _ = goals(exe, f"assign p = e ? f : 1'bz;\n{a}!e || p == f);", 0)
    check([*report["signals"]] == ["d", "e", "f", "g", "io", "p"], report["signals"])
    # Without a value for the enable nothing tells who drives the port, so the report lacks it.
    report, _ = goals(exe, f"wire u; assign p = u ? e : 1'bz;\n{a}io == io);", 0)
    check([*report["signals"]] == ["d", "e", "f", "g", "io"], report["signals"])
    # Without a driver the value is open, and so it is with two different ones. Both name the net.
    fails(f"wire w; pad u(.io(w), .oe(e), .o(f), .i());\n{a}!e |-> !w);",
          [{"floating": "w", "sample": 0}], PAD)
    fails(f"wire w; pad u(.io(), .oe(e), .o(f), .i(w));\n{a}!e |-> !w);",
          [{"floating": "u.io", "sample": 0}], PAD)
    fails(f"wire w; assign w = e ? f : 1'bz, w = f ? 1'b0 : 1'bz;\n{a}e && f |-> w);",
          [{"conflict": "w", "sample": 0}])
    fails(f"assign p = e ? f : 1'bz, p = f ? 1'b0 : 1'bz;\n{a}e && f |-> p);",
          [{"conflict": "p", "sample": 0}], trace={"p": "z"})
    fails("wire [1:0] w; assign w = e ? d[1:0] : 2'bzz, w[0] = f ? 1'b1 : 1'bz;\n"
          f"{a}!e |-> !w[1]);", [{"floating": "w", "sample": 0}])
    fails(f"wire w; drive x(w, e), y(w, f);\n{a}w == e);\n"
          f"{a.replace('a:', 'b:')}e == f |-> w == f);", [{"conflict": "w", "sample": 0}], SOURCES)
    # Every reader finds the same value then, also behind a wire and in another module.
    holds("wire [1:0] w, y, v; pad u[1:0](.io(w), .oe(1'b0), .o(1'b0), .i(y));\n"
          f"assign v = w;\n{a}w == y && v == w && io == io);\n{c}w == 2);", PAD, reads=True)
    # Z passes through wires and ports, but not through logic.
    holds("wire v = e ? f : 1'bz, w = v, x = v | 1'b0; tri y, z; assign y = w, z = x;\n"
          "assign y = e ? 1'bz : g[0], z = e ? 1'bz : g[0];\n"
          f"{a}y == (e ? f : g[0]) && (!e || z == f)); {c}!e && z != g[0]);", reads=True)
    # Drivers on both sides of a port and at any depth, of single bits and in concatenations.
    two = ("module two(inout [1:0] x, input s, input [1:0] v);\n"
           "pad a(.io(x[0]), .oe(s), .o(v[0]), .i()), b(.io(x[1]), .oe(!s), .o(v[1]), .i());\n"
           "endmodule\n")
    holds("two t({p, io[3]}, e, d[1:0]);\n"
          "assign p = e ? f : 1'bz; assign io[3] = e ? 1'bz : g[3];\n"
          f"{a}p == (e ? f : d[1]) && io[3] == (e ? d[0] : g[3]));", PAD + two)
    # An output that nothing drives may have another width as long as nothing reads it.
    holds(f"wire w; child u(w);\n{a}!e || e);\n{c}e);",
          "module child(output wire [1:0] x); endmodule\n")
    for i, body in enumerate(FORMS):
        holds(body, SOURCES, reads=i >= len(FORMS) - 10)
    report, found = goals(exe, "wire [3:0] w = e ? 4'bzx0z : 4'bx1zx;\n"
                          f"{a}e || w != 7);\n{a.replace('a:', 'b:')}!e || w != 5);", 1)
    for goal in "ab":
        check([min(read) for read in found[goal]["unknown_reads"]] == ["floating", "literal"],
              (goal, found))
    # Interfaces, also with a modport.
    ends = ("interface ends; wire d; logic oe, v; assign d = oe ? v : 1'bz, d = oe ? 1'bz : 1'b1; "
            "modport dut(input d, oe, v); endinterface\n")
    test(exe, f"{ends}module m(input clk, ends.dut b);\n{a}b.d == (b.oe ? b.v : 1'b1));\n"
         "endmodule\n", 0)
    bus = ("interface bus; wire [3:0] data; logic oe; modport dev(inout data, input oe); "
           "endinterface\nmodule dev(bus.dev b, input [3:0] v, output [3:0] y);\n"
           "assign b.data = b.oe ? v : 'z, y = b.data; endmodule\n")
    holds("bus b(); wire [3:0] y; dev u(b, d, y); assign b.oe = e, b.data = e ? 'z : g;\n"
          f"{a}y == (e ? d : g));", bus)
    # A comparison with Z has an open result, because the net can also have a value there. A
    # port of the top always has one.
    report, found = goals(exe, f"wire w = e ? f : 1'bz;\n{a}!e |-> w === 1'bz);\n"
                          "b: assert property (@(posedge clk) p !== 1'bz && (!e || w === f));", 1)
    check(found["a"]["status"] == "FAILED" and "comparison" in found["a"]["unknown_reads"][0] and
          found["b"]["status"] == "BOUNDED_SAFE", found)
    # A memory with one port for both directions, in all modes.
    memory = ("logic [3:0] ram [4]; assign io = e ? 'z : ram[d[1:0]];\n"
              "always_ff @(posedge clk) if (e) ram[d[1:0]] <= io;\n"
              f"{a}e && io == 5 && d == 2 ##1 !e && d == 2 |-> io == 5);")
    holds(memory)
    source = f"{HEADER}{memory}\nendmodule\n"
    run_design(exe, source, ["--k-induct", "a", "m", "2"], 0)
    run_design(exe, source, ["--find-invariant", "a", "m"], 0)


def rejected(exe):
    """Each design has a property that reads both ports."""
    def fails(body, reason, options=(), before=""):
        rejects(exe, ["m", "3", *options], f"{before}{HEADER}{body}\n"
                "a: assert property (@(posedge clk) io != 3 || p);\nendmodule\n", reason)
    # Z is a value only where a driver is off.
    for value in ("(e ? f : 1'bz) & g[0]", "!(1'bz)", "e == 1'bz", "f + 1'bz", "id(1'bz)",
                  "(e ? f : 1'bz) ? g[0] : 1'bz"):
        fails("function logic id(logic v); return v; endfunction\n"
              f"wire w = {value};", "X/Z bits in a constant")
    fails("logic q; always_ff @(posedge clk) q <= e ? f : 1'bz;", "X/Z bits in a constant")
    fails("logic q; always_comb q = e ? f : 1'bz; assign p = q;", "X/Z bits in a constant")
    # Two drivers that are never off are most likely a mistake.
    fails("wire w; assign w = e; assign w = f;", "multiple combinational drivers for w")
    fails("wire w; logic v; always_comb v = e; assign w = v; assign w = !v;",
          "multiple combinational drivers for w")
    fails("wire w; child u(w, e); assign w = f;", "assignment to a connected port", (),
          "module child(output x, input v); assign x = v; endmodule\n")
    # What looks at the design between two samples.
    drive = "assign p = e ? f : 1'bz; logic q;\n"
    fails(drive + "always_ff @(posedge clk or posedge p) if (p) q <= 0; else q <= 1;",
          "asynchronous reset cannot come from a net that several drivers share: p")
    fails(drive + "b: assert property (@(posedge clk) disable iff (p) e |=> f);",
          "disable iff cannot read a net that several drivers share: p, in property b")
    fails("wire w = e ? f : 1'bz;\nb: assert property (@(posedge clk) disable iff (w) e |=> f);",
          "or a net that can be Z")
    fails("logic q, s = 0; always_ff @(posedge clk) s <= !s;\n"
          "assign p = e ? s : 1'bz; always_ff @(posedge s) q <= p;",
          "a process at a clock from a register reads a net that several drivers share: p")
    # Clocks.
    fails("logic q; always_ff @(posedge p) q <= e;",
          "an inout port of the top cannot be a clock: p")
    fails("wire k = e ? clk : 1'bz; logic q; always_ff @(posedge k) q <= e;",
          "expected one driver of the clock k")
    fails("wire k; assign k = clk; assign k = e ? 1'b0 : 1'bz; logic q;\n"
          "always_ff @(posedge k) q <= e;", "expected one driver of the clock k")
    # Options for inputs and for signals without a driver.
    fails(drive, "--stable cannot hold a net that can be Z or has "
          "several drivers: p", ["--stable", "p"])
    fails("", "--free expects a signal without a driver, not p", ["--free", "p"])
    fails("wire w = e ? f : 1'bz; assign w = f ? e : 1'bz;",
          "--free expects a signal without a driver, not w", ["--free", "w"])
    fails("wire w; pad u(.io(w), .oe(e), .o(f), .i()); assign p = w;",
          "--free expects a signal without a driver, not w", ["--free", "w"], PAD)
    fails("wire u; assign p = u ? e : 1'bz;", "undriven signal: u")
    fails("wire [1:0] w; assign w[0] = e, io[1] = w[1] ? f : 1'bz;",
          "undriven signal: w[1], needed by property a")
    fails("wire [1:0] w; assign w[0] = e ? f : 1'bz, w[0] = p; assign io[0] = w[1];",
          "undriven signal: w[1], needed by property a")
    # Other nets and ports.
    for net in ("wand w", "wor w", "tri1 w", "supply0 w", "trireg w"):
        fails(net + "; assign w = e ? f : 1'bz; assign p = w;", "expected a simple wire")
    fails("pullup u(p);", "unsupported module member")
    # Simulation drives an input as well, if something inside does.
    for inside in ("assign x = e ? 1'b0 : 1'bz;", "pad u(.io(x), .oe(e), .o(1'b0), .i());"):
        fails("wire w; child u(w, e); assign w = f ? e : 1'bz;", "assignment to a connected port",
              (), f"{PAD}module child(input wire x, input e); {inside} endmodule\n")
    fails("pad u(.io(f), .oe(e), .o(g[0]), .i());", "invalid combinational assignment target", (),
          PAD)
    fails("wire w; child u(w, e); assign w = f ? e : 1'bz;",
          "expected a net with the same width at the output that shares it: x", (),
          "module child(output wire [1:0] x, input e); assign x = e ? 2'd1 : 2'bz; endmodule\n")
    fails("assign (weak0, weak1) p = e;", "expected a continuous assignment without strength")
    fails("child u(io);", "expected a signal with the same width at the inout port x", (),
          "module child(inout [1:0] x); endmodule\n")
    fails("wire w [2]; child u(w);", "expected a simple wire without unpacked dimensions as an "
          "inout port", (), "module child(inout x [2]); endmodule\n")
    fails("wire (strong0, weak1) w = e;", "expected a simple wire")
    # A comparison with X in this mode.
    for body, why in (("wire w = e ? f : 1'bz;", "nothing may drive the net w"),
                      ("wire w; assign w = e ? f : 1'bz, w = 1'b0;",
                       "two drivers can have different values on the net w")):
        rejects(exe, ["--induct", "a", "m"], f"{HEADER}{body}\nlogic q = 0;\n"
                "always_ff @(posedge clk) q <= w === 1'b1;\n"
                "a: assert property (@(posedge clk) q || !q);\nendmodule\n", why)
    rejects(exe, ["--induct", "a", "m"], f"{HEADER}wire w = e ? f : 1'bz;\nlogic q = 0;\n"
            "always_ff @(posedge clk) q <= w;\na: assert property (@(posedge clk) q || !q);\n"
            "endmodule\n", "no net that can be Z")
    # Two ports that drive each other depend on themselves for this checker.
    fails("assign p = e ? io[0] : 1'bz; assign io[0] = e ? 1'bz : p;", "combinational cycle")
    fails('assign p = get(); import "DPI-C" function logic get();',
          "a C function without a signal among its arguments cannot drive a net with several")


def replays(exe, sim):
    """Directed replays, and what the tool says if one is not possible."""
    def play(body, goal="c", message="", options=(), before="", header=HEADER, wrong=None):
        source = f"{before}{header}{body}\nendmodule\n"
        _, report = run_design(exe, source, ["--details", "m", "5", *options])
        check("properties" in report, (source, report))
        if wrong:
            wrong(report, next(p for p in report["properties"] if p["id"] == goal))
        deposits = [n for n, meta in report["signals"].items() if meta["kind"] == "state"]
        try:
            replay(sim, source, report, goal, deposits)
        except RuntimeError as error:
            check(message and message in str(error), (source, report, message, error))
        else:
            check(not message, (source, message))
    c = "c: cover property (@(posedge clk) "
    # Bits that the design drives and others at one port, of any range, also without a driver.
    play("logic [3:0] q; assign io[2:1] = e ? d[1:0] : 'z, p = f ? 1'b1 : 1'bz;\n"
         f"always_ff @(posedge clk) q <= io;\n{c}e && io == 13 ##1 !e && !p && q == 13 && io == 6 "
         "##1 q == 6 && f && p && e && io == 1);")
    play(f"{c}io == -3 && x[0] ##1 io == 2 && !x[0] && x[1:3] == 5);",
         header="module m(input clk, inout wire signed [5:2] io, inout [0:3] x);\n")
    # A bus with two wires that are never driven high, as for I2C.
    play("logic [2:0] n = 0; logic low = 0;\n"
         "assign p = low ? 1'b0 : 1'bz;\n"
         "always_ff @(posedge clk) begin n <= p ? n + 1 : 0; low <= n == 2; end\n"
         f"{c}!low && p ##1 !low && p ##1 !low && p ##1 low && !p);", options=("--stable", "f"))
    # Pulses of a reset and an input that keeps its value.
    play("logic [2:0] q = 0; always_ff @(posedge clk or posedge p) if (p) q <= 0; "
         f"else q <= q + 1;\n{c}q == 2 && !p ##1 q == 0 && !p);")
    play(f"{c}io == 5 ##1 io == 5 && e);", options=("--stable", "io"))
    # The testbench cannot choose the value of a net without a driver.
    play(f"wire w = e ? f : 1'bz;\n{c}!e && w);", message="a value of a net that nothing drives: "
         "w at sample 0")
    play(f"assign p = e ? f : 1'bz, p = f ? 1'b0 : 1'bz;\n{c}e && f && p);",
         message="a value of a net with two different drivers: p at sample 0")
    for body in FORMS[:-10]:
        play(body, before=SOURCES)
    # Invalid reports.
    one = f"assign p = e ? f : 1'bz;\n{c}e && f && io == 4);"

    def change(name, value):
        return lambda report, goal: goal["trace"][-1].update({name: value})
    play(one)
    play(one, message="invalid e at sample 0", wrong=change("e", "z"))
    play(one, message="invalid d at sample 0", wrong=change("d", "zz00"))
    play(one, message="invalid io at sample 0", wrong=change("io", "0x00"))
    play(one, message="invalid io at sample 0", wrong=change("io", "z"))
    play(one, message="sample 0 p expected 0, got x", wrong=change("p", 0))
    play(one, message="invalid signal", wrong=lambda report, goal: report["signals"]["p"].update(
        kind="output"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to run the same designs")
    args = parser.parse_args()
    exe, rng, count = args.exe.resolve(), random.Random(args.seed), Counter()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    rejected(exe)
    if sim:
        replays(exe, sim)
    for i in range(args.count):
        generated(exe, rng, sim, count, prove=i % 4 == 0)
    print(f"{args.count} designs with inout ports and shared nets compared with free inputs: "
          f"{json.dumps(dict(sorted(count.items())))}")
    print(f"designs of other tests: {json.dumps(compared(exe, rng, max(1, args.count // 50)))}")


if __name__ == "__main__":
    main()
