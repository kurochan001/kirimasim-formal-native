# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Signals of which only some bits have a driver.

Random types nest structures, unions and arrays, and random parts of a signal get a driver. The
test finds the bits that are left, and the names that the source has for them, from the
declarations alone. The checker must accept a design in which only wires read these bits. As soon
as a property depends on them it must name them, each name as often as there are such groups of
bits. With --free for each name, the signal must take exactly the values that the drivers and any
values of the other bits give. With --sim the simulator replays the witnesses, for which the
testbench drives the bits that the design leaves open. If the declaration has a first value, the
other bits keep it, so nothing is open.
"""
import argparse
import random
import re
from collections import Counter
from pathlib import Path

from disable import rejected, replay
from packed import Array, Names, Record, Scalar, bounds, kind
from random_diff import check
from several_clocks import run

UNDRIVEN = re.compile(r"invalid or unsupported: undriven signal: (\S+?)(?:, needed by property "
                      r"\S+)? \(\S+:\d+:\d+\)")
ONLY = "--free expects a signal without a driver, not w[0] ("


class Unpacked:
    """An array with an unpacked dimension."""

    def __init__(self, rng, element):
        self.count, self.element = rng.randint(1, 3), element
        self.range, self.size = bounds(rng, self.count), self.count * element.size


def elements(node):
    """The index and the lowest bit of each element, from the right one to the left one."""
    left, right = node.range or (0, 0)
    size, step = node.size // node.count, 1 if left >= right else -1
    return [(right + step * i, i * size) for i in range(node.count)]


def slices(name, places, size, base):
    """Names for elements side by side, given as pairs of an index and the lowest bit."""
    (low, first), high = places[0], places[-1][0]
    return [(f"{name}[{low}]" if len(places) == 1 else f"{name}[{high}:{low}]", base + first,
             len(places) * size)]


def groups(node, name, base, bits):
    """The largest parts with a name that have only some given bits, as name, place and size."""
    own = set(range(base, base + node.size))
    if not own & bits:
        return []
    if own <= bits and not isinstance(node, Unpacked):
        return [(name, base, node.size)]
    if isinstance(node, Record) and not node.union:
        return [one for i, member in enumerate(node.members)
                for one in groups(member, f"{name}.m{i}", base + node.offset(i), bits)]
    if isinstance(node, Record):
        size, inner, places = 1, None, [(i, i) for i in range(node.size)]
    else:
        size, inner, places = node.size // node.count, node.element, elements(node)
    found, side = [], []
    for index, place in [*places, (None, None)]:
        full = index is not None and set(range(base + place, base + place + size)) <= bits
        if side and (not full or isinstance(node, Unpacked)):
            found += slices(name, side, size, base)
            side = []
        if index is None:
            break
        if full and not isinstance(inner, Unpacked):
            side.append((index, place))
        elif inner:
            found += groups(inner, f"{name}[{index}]", base + place, bits)
    return found


def shape_of(node, name, found):
    """The type of the part with a name as the report shows it: width, sign, left and right.

    The sign of several dimensions side by side belongs to all of them together. What an index
    selects there has no sign, but an element with a type of its own has the sign of that type."""
    own = True
    text = found[len(name):]
    while text:
        part = re.match(r"\.m(\d+)|\[(-?\d+)(?::(-?\d+))?\]", text)
        text = text[part.end():]
        if part[1]:
            node, own = node.members[int(part[1])], True
        elif part[3] or isinstance(node, Record) or node.element is None:
            left, right = int(part[2]), int(part[3] or part[2])
            width = abs(left - right) + 1
            if not isinstance(node, Record) and node.size > node.count:
                width *= node.size // node.count
                left, right = width - 1, 0
            return (width, False, left, right) if width > 1 else (1, False, 0, 0)
        else:
            own = isinstance(node, Unpacked) or not node.beside
            node = node.element
    inner = node
    while isinstance(inner, Array):
        inner, own = inner.element, own and inner.beside
    signed = own and isinstance(inner, Scalar) and inner.signed
    if isinstance(node, Record) or node.size > node.count:
        return node.size, signed, node.size - 1, 0
    return node.size, signed, *(node.range or (0, 0))


def descend(rng, node, name, base):
    """Any part of a signal: its name, its lowest bit, its size and whether it is unpacked."""
    while rng.random() < 0.75:
        if isinstance(node, Record):
            if node.union and rng.random() < 0.5:
                bit = rng.randrange(node.size)
                return f"{name}[{bit}]", base + bit, 1, False
            i = rng.randrange(len(node.members))
            node, name, base = node.members[i], f"{name}.m{i}", base + node.offset(i)
            continue
        if node.range is None:
            break
        places, size = elements(node), node.size // node.count
        first = rng.randrange(len(places))
        last = rng.randint(first, len(places) - 1)
        if last > first and not isinstance(node, Unpacked):
            (text, place, width), = slices(name, places[first:last + 1], size, base)
            return text, place, width, False
        index, place = places[first]
        name, base = f"{name}[{index}]", base + place
        if node.element is None:
            return name, base, 1, False
        node = node.element
    return name, base, node.size, isinstance(node, Unpacked)


class Partly:
    """A signal in the top, in a block or in an instance, with drivers for some of its bits."""

    def __init__(self, rng):
        while True:
            node = kind(rng, 14, 3)
            types = []
            text = node.declare(Names(rng, "w"), types)
            for _ in range(rng.choice([0, 0, 1, 2])):
                node = Unpacked(rng, node)
            self.driven = {}
            drivers = self.drivers(rng, node)
            self.open = set(range(node.size)) - self.driven.keys()
            if self.open and self.driven and node.size <= 40:
                break
        self.node = node
        dimensions, inner = "", node
        while isinstance(inner, Unpacked):
            dimensions += f" [{inner.range[0]}:{inner.range[1]}]"
            inner = inner.element
        # Only always_comb can assign a variable with a first value.
        self.start = None
        if not dimensions and not any("assign" in one for one in drivers) and rng.random() < 0.6:
            self.start = rng.getrandbits(node.size)
        first = f" = {node.size}'d{self.start}" * (self.start is not None)
        self.types, declare = " ".join(types), f"{text} w{dimensions}{first};"
        form = rng.choice(["top", "block", "instance", "output"][:3 if first else 4])
        module, inside = "", f"  {declare}\n" + "".join(f"  {one}\n" for one in drivers)
        self.name, self.path = "w", "w"
        if form == "block":
            inside, self.name = f"  if (1) begin : g\n{inside}  end\n", "g.w"
        elif form == "instance":
            module = f"module part(input logic [5:0] x);\n{inside}endmodule\n"
            inside, self.name = "  part u [1:0] (.x);\n", "u[1].w"
        elif form == "output":
            # The signal has a driver in the child, so it is known under its name in the top.
            module = (f"module part(input logic [5:0] x, output {declare[:-1]});\n" +
                      "".join(f"  {one}\n" for one in drivers) + "endmodule\n")
            inside, self.path = f"  {declare}\n  part u(.x, .w);\n", "u.w"
        if form != "output":
            self.path = self.name
        self.inside, self.module = inside, module
        self.groups = [] if first else groups(node, self.name, 0, self.open)

    def drivers(self, rng, node):
        """Statements for random parts. Remember which bit of x each bit takes and inverts."""
        lines, block = [], []
        for _ in range(rng.randint(1, 5)):
            name, base, size, whole = descend(rng, node, "w", 0)
            if whole or size > 12 or self.driven.keys() & range(base, base + size):
                continue
            chosen = [(rng.randrange(6), rng.randrange(2)) for _ in range(size)]
            self.driven |= {base + i: one for i, one in enumerate(chosen)}
            bits = ", ".join("!" * flip + f"x[{bit}]" for bit, flip in reversed(chosen))
            form = rng.random()
            if form < 0.4:
                lines.append(f"assign {name} = {{{bits}}};")
            elif form < 0.7:
                lines.append(f"always_comb {name} = {{{bits}}};")
            else:
                block.append(f"{name} = {{{bits}}};")
        if block:
            # Several parts in one block, with values that a later statement replaces.
            twice = [one.partition(" = ")[0] + " = '0;" for one in block if rng.random() < 0.3]
            lines.append("always_comb begin " + " ".join(twice + block) + " end")
        return lines

    def value(self, x, others):
        """All bits for an input and a number with the bits that nothing drives."""
        others = others if self.start is None else self.start
        return sum((x >> self.driven[i][0] & 1 ^ self.driven[i][1] if i in self.driven
                    else others >> i & 1) << i for i in range(self.node.size))

    def equals(self, value, bits=None):
        """A condition that the signal has some value, or that these bits of it have it."""
        bits = set(range(self.node.size)) if bits is None else bits
        return " && ".join(f"{name} == {size}'d{value >> place & (1 << size) - 1}"
                           for name, place, size in groups(self.node, self.name, 0, bits)) or "1'b1"

    def source(self, *lines):
        return (f"package pk; {self.types} endpackage\nimport pk::*;\n{self.module}"
                f"module m(input logic clk, input logic [5:0] x);\n{self.inside}" +
                "".join(f"  {line}\n" for line in lines) + "endmodule\n")


def freed(exe, text, options, code=None):
    """Name each group of bits as the messages ask for it."""
    given = []
    while True:
        line, report = run(exe, text, [*options, *(f"--free={name}" for name in given)])
        found = UNDRIVEN.fullmatch(line)
        if not found:
            check(report and code in (None, line), (text, options, given, line))
            return given, report
        check(found[1] not in given, (text, given, line))
        given.append(found[1])


def number(value):
    return int(str(value), 2)


def generated(exe, rng, sim, counts):
    one = Partly(rng)
    wanted, size = {name for name, _, _ in one.groups}, one.node.size
    x, others = rng.getrandbits(6), [rng.getrandbits(size) for _ in range(2)]
    known = "known: assert property (@(posedge clk) k0);", \
        f"wire k0 = x != {x} || {one.equals(one.value(x, 0), one.driven.keys())};"
    # Wires may read everything as long as nothing depends on them.
    read, base, width, whole = descend(rng, one.node, one.name, 0)
    unread = [] if whole else [f"wire r = ^{read};"]
    text = one.source(*reversed(known), *unread, f"wire all_ = {one.equals(others[0])};")
    line, report = run(exe, text, ["m", "2"], 0)
    check("free" not in report and report["signals"].keys() == {"x"}
          if "signals" in report else "free" not in report, (text, line, report))
    # A property that reads some of the bits needs only their names.
    if unread:
        bits = set(range(base, base + width))
        given, _ = freed(exe, one.source(*unread, "c: cover property (@(posedge clk) r || !r);"),
                         ["m", "2"])
        check(set(given) == {name for name, place, count in one.groups
                             if bits & set(range(place, place + count))}, (text, read, given, wanted))
    # The other bits can have any value, and another one at the next sample.
    values = [one.value(x, other) for other in others]
    wrong = values[0] ^ 1 << rng.choice(sorted(one.driven))
    possible = any(one.value(y, others[0]) == wrong for y in range(64))
    text = one.source(f"wire h0 = {one.equals(values[0])}, h1 = {one.equals(values[1])};",
                      f"wire bad = {one.equals(wrong)};",
                      "c: cover property (@(posedge clk) h0 ##1 h1);",
                      "n: cover property (@(posedge clk) bad);", *reversed(known))
    given, report = freed(exe, text, ["--details", "m", "3"])
    status = {p["id"]: p["status"] for p in report["properties"]}
    check(set(given) == wanted and report.get("free", []) == sorted(wanted) and status ==
          {"c": "COVERED", "n": "COVERED" if possible else "NOT_REACHED", "known": "BOUNDED_SAFE"},
          (text, given, wanted, status))
    trace = next(p for p in report["properties"] if p["id"] == "c")["trace"]
    check(len(trace) == 2, (text, trace))
    for row, value in zip(trace, values):
        check(one.value(number(row["x"]), value) == value and all(
            number(row[name]) == value >> place & (1 << count) - 1
            for name, place, count in one.groups), (text, row, value))
    for name in wanted:
        shown = report["signals"][name]
        path = one.path + name[len(one.name):]
        size, signed, left, right = shape_of(one.node, one.name, name)
        check((shown["kind"], shown["width"], shown["left"], shown["right"]) ==
              ("free", size, left, right) and shown["signed"] == signed and
              shown.get("storage", name) == path, (text, name, shown, signed))
    counts["groups"] += len(wanted)
    counts["first values"] += one.start is not None
    if sim and "union" not in text:
        replay(sim, text, report, "c")
        counts["replayed"] += 1


def directed(exe, sim):
    head = "module m(input logic clk, a, input logic [1:0] x); "

    def replayed(text, options, goals):
        _, report = run(exe, text, ["--details", *options], 0)
        states = [name for name, one in report["signals"].items() if one["kind"] == "state"]
        for goal in goals if sim else ():
            replay(sim, text, report, goal, states)
        return report

    # A register keeps such bits, so the design needs them, even if no property reads them there.
    fifo = """module entry(input logic clk, en, input logic [7:0] d, output logic [7:0] q);
      always_ff @(posedge clk) if (en) q <= d; endmodule
    module m(input logic clk, en, input logic [4:0] x, output logic [4:0] y);
      wire [7:0] w, q; assign w[4:0] = x; entry u(.clk, .en, .d(w), .q); assign y = q[4:0];
      p: assert property (@(posedge clk) en |=> y == $past(x));
      c: cover property (@(posedge clk) en ##1 y == 9); endmodule"""
    rejected(exe, ["m", "4"], fifo, "undriven signal: w[7:5] (")
    replayed(fifo, ["m", "4", "--free", "w[7:5]"], ["c"])
    line, report = run(exe, fifo, ["--k-induct", "p", "m", "1", "--free", "w[7:5]"], 0)
    check(line == "ALL_UNSAT" and report["free"] == ["w[7:5]"], report)

    # Resets from such bits can pulse between two samples. The report names the bit in the group.
    text = """module part(output logic [3:0] y); assign y[1:0] = 1; endmodule
    module m(input logic clk); wire [3:0] w; logic [5:2] v; logic q = 0, r = 0; part u(.y(w));
      always_comb v[2] = 1;
      always_ff @(posedge clk or posedge w[3]) if (w[3]) q <= 0; else q <= 1;
      always_ff @(posedge clk or negedge v[4]) if (!v[4]) r <= 0; else r <= 1;
      wire off = w[3], on = v[4];
      one: cover property (@(posedge clk) !off ##1 !off && !q);
      two: cover property (@(posedge clk) on ##1 on && !r); endmodule"""
    report = replayed(text, ["m", "4", "--free=w[3:2]", "--free=v[5:3]"], ["one", "two"])
    check({p["id"]: p["reset_pulses"] for p in report["properties"]} ==
          {"one": [{"input": "w[3:2]", "bit": 1, "before_sample": 1}],
           "two": [{"input": "v[5:3]", "bit": 1, "before_sample": 1}]}, report)

    # The same with an output of a child that nothing drives at all.
    text = """module part(output logic [3:0] y); endmodule
    module m(input logic clk); wire [3:0] w; logic q = 0; part u(.y(w)); wire off = w[3];
      always_ff @(posedge clk or posedge w[3]) if (w[3]) q <= 0; else q <= 1;
      one: cover property (@(posedge clk) !off ##1 !off && !q); endmodule"""
    report = replayed(text, ["m", "4", "--free", "w"], ["one"])
    check(report["signals"]["w"].get("storage") == "u.y", report)

    # The user can also name bits that nothing reads.
    text = head + "logic [3:0] w; assign w[1:0] = x; c: cover property (@(posedge clk) w[0]); " \
                  "endmodule"
    _, report = run(exe, text, ["m", "2", "--free", "w[3:2]"], 0)
    check(report["free"] == ["w[3:2]"], report)

    # A block reads bits that it does not assign itself. Those of another driver could start it
    # again, but nothing changes the ones without a driver.
    text = head + "logic [3:0] w; logic s; {} always_comb begin w[1:0] = x; s = ^w; end " \
                  "c: cover property (@(posedge clk) x == 1 && !s); endmodule"
    rejected(exe, ["m", "2"], text.replace("{}", ""), "undriven signal: w[3:2], needed by property c")
    run(exe, text.replace("{}", "").replace("&& !s", ""), ["m", "2"], 0)
    run(exe, text.replace("{}", ""), ["m", "2", "--free", "w[3:2]"], 0)
    rejected(exe, ["m", "2"], text.replace("{}", "assign w[3] = a;"),
             "read of bits inside and outside this block: w")

    text = head + "logic [3:0] w; logic [1:0] s; always_comb begin w[1:0] = x; s = w[2:1]; end " \
                  "p: assert property (@(posedge clk) s == {w[2], x[1]}); " \
                  "c: cover property (@(posedge clk) s == 1 && x == 2); endmodule"
    run(exe, text, ["m", "2", "--free", "w[3:2]"], 0)

    # Words of a memory. The search may not follow the writes of such a memory.
    text = head + "logic [1:0] t [3]; always_ff @(posedge clk) begin t[0] <= x; t[2] <= !x; end " \
                  "wire [1:0] y = t[a]; same: cover property (@(posedge clk) a && y == 1 ##1 a && " \
                  "y == 2 ##1 a && y == 3); endmodule"
    rejected(exe, ["m", "4"], text, "undriven signal: t[1], needed by property same")
    report = replayed(text, ["m", "4", "--free", "t[1]"], [])
    check(report["signals"]["t[1]"]["kind"] == "free" and
          [row["t[1]"] for row in report["properties"][0]["trace"]] == ["01", "10", "11"], report)
    if sim:
        # The testbench gives the other words their first values.
        plain = text.replace("always_ff", "always")
        _, report = run(exe, plain, ["--details", "m", "4", "--free", "t[1]"], 0)
        replay(sim, plain, report, "same", ["t"])

    # Reports name the bits as the source does, whatever the range of the vector is.
    for declare, first, second in (
            ("logic [5:2] w;", "w[3:2]", "w[5:4]"), ("logic [0:3] w;", "w[2:3]", "w[0:1]"),
            ("logic [1:0][1:0] w;", "w[0]", "w[1]"), ("logic [1:0] w [3:4];", "w[4]", "w[3]"),
            ("struct packed { logic signed [1:0] h, l; } w;", "w.l", "w.h")):
        text = head + f"{declare} assign {first} = x, {second} = {{a, x[0]}}; logic q = 0; " \
            "always_ff @(posedge clk) q <= a; " \
            f"r: assume property (@(posedge clk) {second} == 2 |-> ##2 a); " \
            "p: assert property (@(posedge clk) a |=> q); endmodule"
        line, report = run(exe, text, ["--k-induct", "p", "m", "2"], 0)
        next_, = [one["next"] for one in report["helpers"] if one["name"] == "r_past1"]
        check(line == "ALL_UNSAT" and second in next_ and first not in next_, (text, next_))
        # The same text in an assertion has the value that the register takes.
        again = text.replace("endmodule", f"logic n = 0; always_ff @(posedge clk) n <= {next_}; "
                             f"s: assert property (@(posedge clk) {second} == 2 |=> n); "
                             f"t: assert property (@(posedge clk) {second} != 2 |=> !n); endmodule")
        run(exe, again, ["m", "4"], 0)

    # The same for single bits of what is free, and for members with a sign.
    for declare, drive, name, condition, wanted in (
            ("logic [5:2] w;", "w[3:2]", "w[5:4]", "w[5]", "w[5]"),
            ("logic [0:5] w;", "w[4:5]", "w[0:3]", "w[1]", "w[1]"),
            ("logic [3:0][1:0] w;", "w[0]", "w[3:1]", "w[3][0]", "w[3][0]"),
            ("logic [1:0][1:0] w;", "w[0]", "w[1]", "w[1][0]", "w[1][0]"),
            ("struct packed { logic signed [1:0] h, l; } w; assign w.h = {a, x[0]};", "w.l", "",
             "w[3:2] > w[1:0]", "w.h"),
            ("struct packed { logic signed [1:0] h, m, l; } w;", "w.l", "w.h w.m",
             "w[5:4] > w[3:2]", "w.h")):
        text = head + f"{declare} assign {drive} = x; logic q = 0; always_ff @(posedge clk) q <= a; " \
            f"r: assume property (@(posedge clk) {condition} |-> ##2 a); " \
            "p: assert property (@(posedge clk) a |=> q); endmodule"
        options = [f"--free={one}" for one in name.split()]
        line, report = run(exe, text, ["--k-induct", "p", "m", "2", *options], 0)
        next_, = [one["next"] for one in report["helpers"] if one["name"] == "r_past1"]
        check(line == "ALL_UNSAT" and wanted in next_, (text, next_))
        again = text.replace("endmodule", f"logic n = 0; always_ff @(posedge clk) n <= {next_}; "
                             f"s: assert property (@(posedge clk) ({condition}) |=> n); "
                             f"t: assert property (@(posedge clk) !({condition}) |=> !n); endmodule")
        run(exe, again, ["m", "4", *options], 0)

    # Proofs, an X that is no value of a free signal, and an invariant over a freed bit.
    text = head + "logic [3:0] w; assign w[1:0] = x; logic q = 0; " \
        "always_ff @(posedge clk) q <= q && w[3]; " \
        "p: assert property (@(posedge clk) !q && w !== 4'bx); endmodule"
    for options in (["--find-invariant", "p", "m"], ["--k-induct", "p", "m", "1"]):
        _, report = run(exe, text, [*options, "--free", "w[3:2]"], 0)
        check(report["free"] == ["w[3:2]"], report)


def rejections(exe):
    """What drives the other bits decides whether the rest may stay open."""
    head = "module m(input logic clk, a, input logic [1:0] x); "
    tail = " p: assert property (@(posedge clk) a |-> a); endmodule"
    for body, message in (
            # A bit from a clock has a driver, although the model does not have it.
            ("logic [1:0] w; assign w[0] = clk; assign w[1] = a;", ONLY),
            ("logic [1:0] w; assign w[1:0] = {a, clk};", ONLY),
            ("logic [2:0] w; assign w[2:1] = {a, clk};", ONLY),
            ("logic [1:0] w; assign w[1] = a; always_ff @(posedge clk) w[0] <= a;",
             "combinational logic must drive every bit or none of w"),
            ("logic [1:0] w; assign w[1] = a; initial w[0] = 0;", "an initial block"),
            ("logic [1:0] w; always_comb begin w[1] = a; w[x[0]] = a; end", "")):
        for options in ([], ["--free", "w[0]"]):
            line, report = run(exe, head + body + tail, ["m", "3", *options])
            if options or message.startswith(("comb", "an init")):
                check(not report and message in line, (body, options, line))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay the witnesses")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe, rng = args.native.resolve(), random.Random(args.seed)
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe, sim)
    rejections(exe)
    counts = Counter()
    for _ in range(args.count):
        generated(exe, rng, sim, counts)
    print(f"{args.count} signals with {counts['groups']} groups of bits without a driver, "
          f"{counts['first values']} with a first value" +
          f", {counts['replayed']} witnesses replayed" * bool(sim))


if __name__ == "__main__":
    main()
