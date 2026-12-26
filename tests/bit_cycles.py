# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Combinational signals that depend on each other through different bits only.

Random vectors, structures and arrays get their values from assignments, blocks and instances that
read each other's results, often also their own, and a memory whose address can depend on what it
gives. The test writes down for each bit what it needs.
The checker must accept a design exactly if no bit needs itself, and otherwise name a bit that
does. The reference starts with X everywhere and evaluates with four values until nothing changes,
as simulation does. In an accepted design this must give every bit a value, and the checker must
have the same ones for all inputs. A register behind the same logic gives the distance of each
state for bounded checks and proofs. In designs of other tests the inputs pass through a vector
that depends on itself, which may not change any result. Blocks that start each other decide
whether a disable condition can be true for a moment. The same signals with a block for each of
them, which reads every input that can start it, must give the same report. With --sim the
simulator runs the random designs as well.
"""
import argparse
import json
import random
import re
from pathlib import Path

from combinational import test
from disable import replay
from partial import simulate
from random_diff import check
from several_clocks import facts, recorded, run
from top_interfaces import HEAD as MODULE, ports_of

THROUGH = re.compile(r"invalid or unsupported: combinational cycle through (\S+) \(\S+:\d+:\d+\)")
ANY = float("inf")
RELAY = """module relay #(parameter int W = 1) (input logic [W-1:0] d, output logic [W-1:0] q);
  assign q = d;
endmodule
"""


class Signal:
    """Bits with names, in groups such as the members of a structure, from the right."""

    def __init__(self, rng, name, width, kind="vector"):
        self.name, self.width, self.kind, self.groups = name, width, kind, []
        if kind == "vector":
            right, step = rng.randint(-2, 2), rng.choice([-1, 1])
            self.declaration = f"[{right + step * (width - 1)}:{right}] {name}"
            self.groups = [(name, [right + step * i for i in range(width)])]
            if width == 1:
                self.declaration, self.groups = name, [(name, None)]
            return
        # A structure has members of any size, an array has equal elements.
        sizes = [1] * rng.randint(1, 3)
        if kind == "array":
            size = rng.randint(1, max(1, width // 2))
            sizes = [size] * max(1, width // size)
        else:
            for _ in range(width - len(sizes)):
                sizes[rng.randrange(len(sizes))] += 1
        self.width = sum(sizes)
        members = []
        for i, size in enumerate(sizes):
            member = f"{name}.m{i}" if kind == "struct" else f"{name}[{i}]"
            self.groups.append((member, list(range(size)) if size > 1 else None))
            members.insert(0, f"logic {f'[{size - 1}:0] ' if size > 1 else ''}m{i};")
        if kind == "struct":
            self.declaration = f"struct packed {{ {' '.join(members)} }} {name}"
        else:
            bits = f"[{sizes[0] - 1}:0] " if sizes[0] > 1 else ""
            self.declaration = f"{bits}{name} [{len(sizes) - 1}:0]"

    def declare(self, wire):
        if self.kind == "struct":
            return self.declaration + ";"
        return f"{'wire' if wire else 'logic'} {self.declaration};"

    def names(self):
        """The name of each bit."""
        return [f"{name}[{i}]" if indices else name for name, indices in self.groups
                for i in indices or [0]]

    def part(self, low, high):
        """An expression for some bits, or a target for an assignment."""
        if (low, high) == (0, self.width) and self.kind != "array":
            return self.name
        pieces, base = [], 0
        for name, indices in self.groups:
            size = len(indices or [0])
            first, last = max(low - base, 0), min(high - base, size)
            base += size
            if first >= last:
                continue
            if last - first == size:
                pieces.insert(0, name)
            elif last - first == 1:
                pieces.insert(0, f"{name}[{indices[first]}]")
            else:
                pieces.insert(0, f"{name}[{indices[last - 1]}:{indices[first]}]")
        return pieces[0] if len(pieces) == 1 else f"{{{', '.join(pieces)}}}"


# The operators with four values. An X is None.
def invert(a):
    return None if a is None else 1 - a


def conjunction(a, b):
    return 0 if 0 in (a, b) else None if None in (a, b) else 1


def disjunction(a, b):
    return 1 if 1 in (a, b) else None if None in (a, b) else 0


def difference(a, b):
    return None if None in (a, b) else a ^ b


BITWISE = {"&": conjunction, "|": disjunction, "^": difference}
WHOLE = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b}


def number(word):
    return None if None in word else sum(bit << i for i, bit in enumerate(word))


def digits(value, width):
    return [None if value is None else value >> i & 1 for i in range(width)]


class Expr:
    """The text, the value for the signals in "env" and what each bit needs."""

    def __init__(self, text, value, needs):
        self.text, self.value, self.needs, self.width = text, value, needs, len(needs)


def choose(condition, yes, no, merge):
    """With an unknown condition ?: keeps the bits that are equal, and an if takes the else."""
    test = set().union(*condition.needs)

    def value(env):
        known = number(condition.value(env))
        if known is not None:
            return (yes if known else no).value(env)
        other = no.value(env)
        return [a if a == b else None for a, b in zip(yes.value(env), other)] if merge else other
    return Expr(f"({condition.text} ? {yes.text} : {no.text})", value,
                [test | a | b for a, b in zip(yes.needs, no.needs)])


class Design:
    def __init__(self, rng, calm=False, wild=0.03, memory=False):
        self.rng, self.calm, self.wild = rng, calm, wild
        # The words of a memory, whose address can be on an apparent cycle as well.
        self.words = [rng.randrange(16) for _ in range(4)] if memory else None
        self.signals = {"x": Signal(rng, "x", 3), "y": Signal(rng, "y", 2)}
        self.targets = [f"t{i}" for i in range(rng.randint(2, 4))]
        for name in self.targets:
            self.signals[name] = Signal(rng, name, rng.randint(2, 8),
                                        rng.choice(["vector", "vector", "struct", "array"]))
        # A bit may read those with a lower rank, which often grows from bit to bit.
        self.ranks = {name: [-ANY] * s.width for name, s in self.signals.items() if name in "xy"}
        for name in self.targets:
            ranks, at = [], rng.randrange(20)
            slope = rng.choice([-1, 0, 1, 1])
            for _ in range(self.signals[name].width):
                if rng.random() < 0.2:
                    at, slope = rng.randrange(20), rng.choice([-1, 0, 1])
                ranks.append(at)
                at += slope
            self.ranks[name] = ranks
        self.hidden, self.needs, self.parts, self.wires = set(), {}, [], set()
        # The signals that are the output of a child.
        self.connected = set()
        self.drive()

    def leaf(self, limits):
        rng, width = self.rng, len(limits)
        wild = rng.random() < self.wild
        found = [(name, low) for name, s in self.signals.items() if name not in self.hidden
                 for low in range(s.width - width + 1)
                 if wild or all(self.ranks[name][low + i] < limit
                                for i, limit in enumerate(limits))]
        if own := [one for one in found if one[0] not in "xy"]:
            found = own if rng.random() < 0.8 else found
        if not found and width > 1:
            cut = rng.randint(1, width - 1)
            return self.join([self.leaf(limits[cut:]), self.leaf(limits[:cut])])
        if not found or rng.random() < 0.05:
            value = rng.getrandbits(width)
            return Expr(f"{width}'d{value}", lambda env: digits(value, width),
                        [set()] * width)
        name, low = rng.choice(found)
        return Expr(self.signals[name].part(low, low + width),
                    lambda env: env[name][low:low + width],
                    [{(name, low + i)} for i in range(width)])

    @staticmethod
    def join(parts):
        def value(env):
            return [bit for part in reversed(parts) for bit in part.value(env)]
        return Expr(f"{{{', '.join(part.text for part in parts)}}}", value,
                    [need for part in reversed(parts) for need in part.needs])

    def expr(self, limits, depth=2):
        """An expression of which each bit may read what has a rank below its limit."""
        rng, r, width = self.rng, self.rng.random(), len(limits)
        low = [min(limits)]
        if depth == 0 or r < 0.2:
            return self.leaf(limits)
        if width > 1 and r < 0.35:
            cut = rng.randint(1, width - 1)
            return self.join([self.expr(limits[cut:], depth - 1),
                              self.expr(limits[:cut], depth - 1)])
        if r < 0.42:
            # Only the lower bits count, and the others may read anything.
            wide = self.expr(limits + [ANY] * rng.randint(1, 3), depth - 1)
            return Expr(f"{width}'({wide.text})", lambda env: wide.value(env)[:width],
                        wide.needs[:width])
        if width > 1 and r < 0.49:
            size = rng.randint(1, width - 1)
            sign = rng.random() < 0.5
            narrow = self.expr(limits[:size - 1] + [min(limits[size - 1:])], depth - 1)
            # Without the braces a sum inside would already have the width of the cast.
            text = f"$signed({narrow.text})" if sign else f"{{{narrow.text}}}"

            def extend(env):
                word = narrow.value(env)
                return word + [word[-1] if sign else 0] * (width - size)
            return Expr(f"{{{width}'({text})}}", extend,
                        narrow.needs + [narrow.needs[-1] if sign else set()] * (width - size))
        if r < 0.56:
            # A constant that only the wires of the design know chooses one branch.
            first = rng.random() < 0.5
            other, one = self.expr([ANY] * width, depth - 1), self.expr(limits, depth - 1)
            yes, no = (one, other) if first else (other, one)
            return Expr(f"({'one' if first else '!one'} ? {yes.text} : {no.text})"
                        if rng.random() < 0.5 else
                        f"({'!zero' if first else 'zero'} ? {yes.text} : {no.text})",
                        one.value, one.needs)
        if r < 0.63:
            a = self.expr(limits, depth - 1)
            return Expr(f"(~{a.text})", lambda env: [invert(bit) for bit in a.value(env)], a.needs)
        if r < 0.72:
            return choose(self.condition(low * rng.choice([1, 1, 2]), depth - 1),
                          self.expr(limits, depth - 1), self.expr(limits, depth - 1), True)
        if width == 4 and r < 0.80:
            a = self.expr(limits[::-1], depth - 1)
            return Expr(f"reverse({a.text})", lambda env: a.value(env)[::-1], a.needs[::-1])
        if width == 1 and r < 0.86:
            a, b = self.expr(low * 2, depth - 1), self.expr(low * 2, depth - 1)
            both = [set().union(*a.needs, *b.needs)]
            if rng.random() < 0.5:
                def equal(env):
                    word, other = a.value(env), b.value(env)
                    if any(None not in pair and pair[0] != pair[1] for pair in zip(word, other)):
                        return [0]
                    return [None if None in word + other else 1]
                return Expr(f"({a.text} == {b.text})", equal, both)

            def parity(env):
                value = number(a.value(env))
                return [None if value is None else value.bit_count() & 1]
            return Expr(f"(^{a.text})", parity, [set().union(*a.needs)])
        if self.words and width <= 4 and r < 0.80:
            index, words = self.expr(low * 2, depth - 1), self.words

            def read(env):
                word = number(index.value(env))
                return digits(None if word is None else words[word], width)
            part = f"[{width - 1}:0]" if width < 4 else ""
            return Expr(f"mem[{index.text}]{part}", read, [set().union(*index.needs)] * width)
        if r < 0.9:
            op = rng.choice(list(BITWISE))
            a, b = self.expr(limits, depth - 1), self.expr(limits, depth - 1)
            return Expr(f"({a.text} {op} {b.text})",
                        lambda env: [BITWISE[op](*pair) for pair in zip(a.value(env),
                                                                       b.value(env))],
                        [m | n for m, n in zip(a.needs, b.needs)])
        op = rng.choice(list(WHOLE))
        a, b = self.expr(low * width, depth - 1), self.expr(low * width, depth - 1)

        def whole(env):
            values = number(a.value(env)), number(b.value(env))
            return digits(None if None in values else WHOLE[op](*values), width)
        return Expr(f"({a.text} {op} {b.text})", whole,
                    [set().union(*a.needs, *b.needs)] * width)

    def condition(self, limits, depth):
        """The checker would read only one branch behind a constant."""
        while True:
            result = self.expr(limits, depth)
            if any(result.needs):
                return result

    def define(self, name, low, value):
        for i, need in enumerate(value.needs):
            self.needs[name, low + i] = need

    def drive(self):
        rng = self.rng
        left = rng.sample(self.targets, len(self.targets))
        while left:
            name = left.pop()
            signal, r = self.signals[name], rng.random()
            limits = self.ranks[name]
            if r < 0.4:
                # One or several assignments, each for some bits.
                self.wires.add(name)
                cuts = sorted(rng.sample(range(1, signal.width),
                                         rng.choice([0, 0, 1]) if signal.width > 1 else 0))
                for low, high in zip([0, *cuts], [*cuts, signal.width]):
                    value = self.expr(limits[low:high])
                    self.define(name, low, value)
                    self.parts.append((f"assign {signal.part(low, high)} = {value.text};",
                                       [(name, low, value)]))
            elif r < 0.55:
                value, child = self.expr(limits), f"u{len(self.parts)}"
                port = Signal(rng, f"{child}.d", signal.width)
                port.groups = [(port.name, list(range(signal.width)) if signal.width > 1 else None)]
                self.signals[port.name] = port
                self.hidden.add(port.name)
                self.connected.add(name)
                self.define(port.name, 0, value)
                for i in range(signal.width):
                    self.needs[name, i] = {(port.name, i)}
                self.parts.append((f"relay #({signal.width}) {child}(.d({value.text}), "
                                   f".q({signal.part(0, signal.width)}));", [(name, 0, value)]))
            else:
                names = [name] + ([left.pop()] if left and rng.random() < 0.6 else [])
                self.block(names)

    def block(self, names):
        rng, lines, results = self.rng, [], []
        self.hidden.update(names)
        for name in names:
            signal, r = self.signals[name], rng.random()
            limits, whole = self.ranks[name], signal.part(0, signal.width)
            low = min(limits)
            if r < 0.4 and not self.calm:
                # A default, and another value for some bits under a condition.
                first = rng.randrange(signal.width)
                last = rng.randint(first + 1, signal.width)
                start, other = self.expr(limits), self.expr(limits[first:last])
                test = self.condition([min(limits[first:last])], 1)
                after = Expr("", lambda env, a=start, f=first, n=last: a.value(env)[f:n],
                             start.needs[first:last])
                part = choose(test, other, after, False)

                def value(env, a=start, b=part, f=first, n=last):
                    word = a.value(env)
                    return word[:f] + b.value(env) + word[n:]
                result = Expr("", value,
                              start.needs[:first] + part.needs + start.needs[last:])
                lines.append(f"{whole} = {start.text}; if ({test.text}) "
                             f"{signal.part(first, last)} = {other.text};")
            elif r < 0.7:
                test = self.condition([low], 1)
                yes, no = self.expr(limits), self.expr(limits)
                result = choose(test, yes, no, False)
                lines.append(f"if ({test.text}) {whole} = {yes.text}; "
                             f"else {whole} = {no.text};")
            else:
                test = self.condition([low] * 2, 1)
                arms = [self.expr(limits) for _ in range(3)]

                def value(env, s=test, a=arms):
                    chosen = number(s.value(env))
                    return a[chosen if chosen in (0, 1) else 2].value(env)
                every = set().union(*test.needs)
                result = Expr("", value, [every.union(*need) for need in
                                          zip(*(arm.needs for arm in arms))])
                lines.append(f"case ({test.text}) 2'd0: {whole} = {arms[0].text}; "
                             f"2'd1: {whole} = {arms[1].text}; "
                             f"default: {whole} = {arms[2].text}; endcase")
            self.define(name, 0, result)
            results.append((name, 0, result))
        self.hidden.difference_update(names)
        self.parts.append(("always_comb begin " + " ".join(lines) + " end", results))

    def cyclic(self):
        """The bits that need themselves."""
        reach = {}
        for start in self.needs:
            seen, open_ = set(), [start]
            while open_:
                for need in self.needs.get(open_.pop(), ()):
                    if need not in seen:
                        seen.add(need)
                        open_.append(need)
            reach[start] = seen
        return {bit for bit, seen in reach.items() if bit in seen}

    def settle(self, x, y):
        """Run the parts in any order until nothing changes."""
        env = {name: [None] * self.signals[name].width for name in self.targets}
        env |= {"x": digits(x, 3), "y": digits(y, 2)}
        for _ in range(400):
            before = {name: list(word) for name, word in env.items()}
            for _, results in self.rng.sample(self.parts, len(self.parts)):
                # A block writes all of its results before another one runs.
                for name, low, value in [(n, low, e.value(env)) for n, low, e in results]:
                    env[name][low:low + len(value)] = value
            if env == before:
                return env
        raise RuntimeError(("the reference does not settle", self.source()))

    def source(self, ports=True):
        rng = self.rng
        width = sum(self.signals[name].width for name in self.targets)
        x, y = (self.signals[name].declaration for name in "xy")
        head = f"input logic {x}, input logic {y}" if ports else f"input logic {y}"
        lines = [RELAY + f"module m(input logic clk, {head}, output logic [{width - 1}:0] all);",
                 "  function automatic logic [3:0] reverse(input logic [3:0] v);",
                 "    for (int i = 0; i < 4; i++) reverse[i] = v[3 - i];", "  endfunction",
                 "  wire zero, one; assign zero = 1'b0; assign one = !zero;"]
        if self.words:
            y = self.signals["y"].name
            words = ", ".join(f"4'd{word}" for word in self.words)
            lines += [f"  logic [3:0] mem [0:3] = '{{{words}}};",
                      f"  always_ff @(posedge clk) mem[{y}] <= mem[{y}];"]
        lines += ["  " + self.signals[name].declare(name in self.wires and rng.random() < 0.5)
                  for name in self.targets]
        texts = [text for text, _ in self.parts]
        rng.shuffle(texts)
        names = ", ".join(self.signals[name].part(0, self.signals[name].width)
                          for name in reversed(self.targets))
        return "\n".join(lines + ["  " + text for text in texts] +
                         [f"  assign all = {{{names}}};"]), width

    def everything(self, x, y):
        env = self.settle(x, y)
        return [bit for name in self.targets for bit in env[name]]


def generated(exe, rng, sim):
    """Return whether the design was accepted."""
    design = Design(rng, calm=bool(sim), memory=rng.random() < 0.4)
    source, width = design.source()
    cyclic = design.cyclic()
    if cyclic:
        line, _ = run(exe, source + "\n  p: assert property (@(posedge clk) all == all);\n"
                                    "endmodule\n", ("m", "2"), 2)
        found = THROUGH.fullmatch(line)
        names = {design.signals[name].names()[bit] for name, bit in cyclic}
        # The port of the child has no members.
        names |= {f"{name}[{bit}]" for name, bit in cyclic if name in design.connected}
        check(found and found[1] in names, (source, line, names))
        return False
    table = {(x, y): design.everything(x, y) for x in range(8) for y in range(4)}
    check(all(None not in row for row in table.values()), (source, table))
    table = {key: number(row) for key, row in table.items()}
    checks = [f"  p{x}_{y}: assert property (@(posedge clk) x == 3'd{x} && y == 2'd{y} "
              f"|-> all == {width}'d{value});" for (x, y), value in table.items()]
    (x, y), value = rng.choice(list(table.items()))
    checks.append(f"  bad: assert property (@(posedge clk) x == 3'd{x} && y == 2'd{y} "
                  f"|-> all == {width}'d{value ^ 1 << rng.randrange(width)});")
    report = test(exe, "\n".join([source, *checks, "endmodule"]), 1, depth=2)
    status = {p["id"]: p["status"] for p in report["properties"]}
    check(status.pop("bad") == "FAILED" and set(status.values()) == {"BOUNDED_SAFE"},
          (source, status, table))
    words = {f"mem[{i}]" for i in range(4)} if design.words else set()
    check(set(report["signals"]) == {"x", "y"} | words, report["signals"])
    if sim:
        simulate(sim, rng, source, width, table)
    return True


def machine(exe, rng):
    """A register that takes some of the bits, against all of its paths."""
    while True:
        design = Design(rng, wild=0)
        if not design.cyclic():
            break
    source, width = design.source(ports=False)
    taken = [rng.randrange(width) for _ in range(3)]
    following = {x: {sum(row[bit] << i for i, bit in enumerate(taken))
                     for row in (design.everything(x, y) for y in range(4))} for x in range(8)}
    distance, ring = {0: 0}, [0]
    while ring:
        ring = [n for n in dict.fromkeys(n for x in ring for n in following[x])
                if n not in distance]
        distance |= {n: 1 + min(distance[x] for x in distance if n in following[x]) for n in ring}
    x = design.signals["x"].declaration
    source += (f"\n  logic {x} = 3'd0;\n  always_ff @(posedge clk) x <= "
               f"{{{', '.join(f'all[{bit}]' for bit in reversed(taken))}}};\n")
    source = source.replace("\n  wire zero", f"\n  logic {x} = 3'd0;\n  wire zero", 1).replace(
        f"\n  logic {x} = 3'd0;\n  always_ff", "\n  always_ff")
    source += "".join(f"  s{n}: assert property (@(posedge clk) x != 3'd{n});\n"
                      for n in range(8)) + "endmodule\n"
    _, report = run(exe, source, ("m", "9"), 1)
    found = {p["id"]: p.get("sample") for p in report["properties"]}
    check(found == {f"s{n}": distance.get(n) for n in range(8)}, (source, found, distance))
    never = [n for n in range(8) if n not in distance]
    goal = f"s{rng.choice(never or list(distance))}"
    line, _ = run(exe, source, ("--find-invariant", goal, "m"), 0 if never else 1)
    check(line == ("INVARIANT_FOUND" if never else "FAILED"), (source, goal, line))
    line, _ = run(exe, source, ("--k-induct", goal, "m", "8"), 0 if never else 1)
    check(line == ("ALL_UNSAT" if never else "BASE_FAILED"), (source, goal, line))


HEAD = ("module m(input logic clk, a, b, c, input logic [3:0] d, input logic [1:0] i);\n"
        "wire [3:0] y; ")
CHAIN = "assign y = {y[2:0] & {3{b}}, a}; "
SUB = "\nmodule sub(input logic [1:0] p, output logic [1:0] q); assign q = p; endmodule\n"


def verdicts(exe, body, claims, code=0, args=("m", "4")):
    lines = "".join(f"  p{n}: assert property (@(posedge clk) {claim});\n"
                    for n, claim in enumerate(claims))
    return run(exe, f"{HEAD}{body}\n{lines}endmodule{SUB}", args, code)


def accepted(exe):
    for body, *claims in (
            (CHAIN, "y == {{3{a & b}}, a}"),
            # Fixed shifts, conversions, comparisons and copies.
            ("assign y = (y << 1) | a;", "y == {4{a}}"),
            ("assign y = {1'b1, y[3:1]} & ~d;", "y[0] == !d", "y[3] == !d[3]"),
            ("assign y = 4'(signed'({y[0], a}));", "y == {4{a}}"),
            ("assign y = {3'd0, y[3:1] == 3'd0};", "y == 4'd1"),
            ("assign y = {2{y[2], a}};", "y == {4{a}}"),
            # A block and a wire, blocks for different members, ports and arrays.
            ("logic [1:0] q; wire w = q[0]; always_comb begin q[0] = a; q[1] = w; end "
             "assign y = q;", "y == {2{a}}"),
            ("struct packed { logic v; logic [2:0] n; } s, t; "
             "always_comb begin s = '0; s.v = t.n == 3'd5; s.n = d[2:0]; end "
             "always_comb begin t = '0; t.v = s.v; t.n = s.n ^ 3'd1; end assign y = t;",
             "y == {d[2:0] == 3'd4, d[2:0] ^ 3'd1}"),
            ("sub u(.p({y[0], a}), .q(y[1:0])); assign y[3:2] = y[1:0];", "y == {4{a}}"),
            ("logic [3:0] s [0:2]; assign s = '{d, s[0], s[1]}; assign y = s[2];", "y == d"),
            # Only one branch counts behind a constant.
            ("localparam S = 0; assign y[0] = S ? y[1] : a; assign y[1] = S ? b : y[0]; "
             "assign y[3:2] = 0;", "y == {2{a}}"),
            ("wire s = 1'b0; wire v, w; assign v = s ? w : a; assign w = s ? b : v; assign y = w;",
             "y == a"),
            # Memories, with addresses that select no word as well.
            ("logic [1:0] mem [0:3]; assign y = {mem[y[1:0]], d[1:0]}; "
             "always_ff @(posedge clk) mem[i] <= d[1:0];", "y == {mem[d[1:0]], d[1:0]}",
             "##1 $past(i) == d[1:0] |-> y[3:2] == $past(d[1:0])"),
            ("logic [1:0] mem [0:2]; assign y = {mem[y[1:0]], d[1:0]}; "
             "always_ff @(posedge clk) if (i < 3) mem[i] <= d[1:0];",
             "d[1:0] < 3 |-> y == {mem[d[1:0]], d[1:0]}"),
            (CHAIN + "logic [3:0] mem [0:3]; always_ff @(posedge clk) mem[y[1:0]] <= y;",
             "a && b |=> mem[3] == 4'hf"),
            # Resets, gates and conditions of attempts.
            (CHAIN + "logic q; always_ff @(posedge clk or posedge y[1]) if (y[1]) q <= 0; "
             "else q <= 1;", "a && b |-> !q", "!(a && b) ##1 !(a && b) |-> 1'b1"),
            (CHAIN + "logic l, q = 0; always_latch if (!clk) l = y[3]; wire g = clk & l; "
             "always_ff @(posedge g) q <= !q;", "a && b |=> q != $past(q)",
             "!(a && b) |=> q == $past(q)"),
            (CHAIN, "disable iff (y[3]) c |-> !(a && b)"),
            # X bits.
            ("assign y = {y[2:0], a ? 1'bx : b};", "!a |-> y == {4{b}}", "y == {4{y[0]}}"),
            ("assign y = {y[2:0], a}; logic q; always_ff @(posedge clk) q <= y[3] === 1'bx;",
             "##1 !q"),
            # A block that does not assign its bits on every path.
            ("logic [1:0] q; wire w = q[0]; always_latch if (c) begin q[0] = a; q[1] = w; end "
             "assign y = q;", "c |-> y == {2{a}}")):
        verdicts(exe, body, claims)
    # The values of X and of a latch are open, and an assertion can fail.
    verdicts(exe, "assign y = {y[2:0], a ? 1'bx : b};", ["!y[3]"], 1)
    verdicts(exe, CHAIN, ["y != 4'hf"], 1)
    # Many signals in a row.
    for width, code in ((2048, 0), (3000, 2)):
        line, _ = verdicts(exe, f"wire [{width - 1}:0] w; assign w = {{w[{width - 2}:0], a}}; "
                                "assign y = w >> 2000;", [f"w == {{{width}{{a}}}}"], code)
        check(line == "BOUNDED_SAFE" if code == 0 else line.startswith(
            "invalid or unsupported: more than 2048 signals in a row on a path through w["), line)


def rejected(exe):
    def fails(body, message, claim="1'b1"):
        line, _ = verdicts(exe, body, [claim], 2)
        check(line.startswith(f"invalid or unsupported: {message}"), (body, message, line))

    cycle = "combinational cycle through "
    # Every bit of a sum, a comparison or a variable selection needs all bits.
    fails("assign y = {y[2:0], a} + 4'd1;", cycle + "y[")
    fails("assign y = {y[2:0] + 3'd1, a};", cycle + "y[")
    fails("assign y = {3'd0, y[2:0] == 3'd0};", cycle + "y[0] (")
    fails("assign y = {y[i], d[2:0]};", cycle + "y[3] (")
    fails("assign y = (y << i) | a;", cycle + "y[")
    fails("assign y = {2'd0, |y[2:1], a};", cycle + "y[1] (")
    fails("logic [1:0] mem [0:3]; assign y[3:2] = mem[y[3:2]]; assign y[1:0] = 0; "
          "always_ff @(posedge clk) mem[i] <= d[1:0];", cycle + "y[3] (")
    fails("wire [1:0] r; assign r = {r[0], y[3]}; logic [1:0] mem [0:3]; "
          "assign y[3:2] = mem[y[3:2]]; assign y[1:0] = 0; "
          "always_ff @(posedge clk) mem[i] <= d[1:0];", cycle + "y[3] (")
    # The simulator can stay at X although the value cannot matter.
    fails("wire v, w; assign v = c ? w : a; assign w = c ? b : v; assign y = w;", cycle)
    fails("wire w; assign y = (w & 1'b0) | a; assign w = y[0];", cycle)
    fails("wire w; assign w = !w; assign y = d;", cycle + "w (")
    fails("logic [3:0] s [0:2]; assign s = '{s[2], s[0], s[1]}; assign y = d;", cycle + "s[")
    fails("struct packed { logic v; logic [1:0] n; } s; assign s = {s.n[1], s.v, d[1]}; "
          "assign y = s;", cycle + "s.")
    # What reads a latch has to know its name.
    fails("logic [1:0] q; wire w = q[0]; always_latch if (!clk) begin q[0] = a; q[1] = w; end "
          "logic r; always_ff @(posedge clk) r <= q[1]; assign y = d;", cycle + "q (")
    # The outputs of a block can change several times, also on such a path.
    fails("logic [1:0] q; wire w = q[0]; always_comb begin q[0] = a; q[1] = w; end assign y = d; "
          "logic r; always_ff @(posedge clk or posedge q[1]) if (q[1]) r <= 0; else r <= c;",
          "asynchronous reset cannot come from always_comb logic")
    # Simulation can run a block twice while a register changes.
    divided = ("logic ck = 0, q = 0, r = 0; always_ff @(posedge clk) begin ck <= !ck; q <= a; end "
               "always_ff @(posedge ck) r <= y[3]; ")
    fails(divided + "assign y = {y[2:0], q};", "a process at a clock from a register reads a "
                                               "signal on a combinational cycle: y[3] (")
    verdicts(exe, divided + "assign y = {y[2:0], a};", ["1'b1"])
    # A delay of a single bit counts like that of the whole signal.
    for w in ("assign #1 w = {b, a};", "assign #1 w[0] = a; assign #1 w[1] = b;",
              "assign #1 w = {w[0], a};"):
        fails(f"wire [1:0] w; {w} assign y = d;", "disable iff cannot read a signal with a delay: ",
              "disable iff (w[0]) c |=> !c")
        fails(f"wire [1:0] w; {w} assign y = d; logic q; always_ff @(posedge clk or posedge w[0]) "
              "if (w[0]) q <= 0; else q <= c;",
              "asynchronous reset cannot come through a net with a delay: ")


# Two blocks that start each other.
MUTUAL = """module m(input logic clk, a, b, d);
  logic x, y, z;
  always_comb begin x = a & b; z = y; end
  always_comb y = x;
  p: assert property (@(posedge clk) disable iff (z) d |=> !d);
  n: assert property (@(posedge clk) z == (a & b));
"""
# If a and b both change between two samples, x can be 1 for a moment. Here that happens before
# every sample, or only before sample 2.
ALWAYS = """  s: assume property (@(posedge clk) a != b);
  t: assume property (@(posedge clk) 1'b1 |=> a != $past(a));
"""
ONCE = """  logic [1:0] t = 0;
  always_ff @(posedge clk) if (t != 3) t <= t + 1;
  s: assume property (@(posedge clk) a == (t >= 2) && b == (t < 2));
"""


def attempts(exe, sim):
    longer = MUTUAL.replace("d |=> !d", "d |=> ##1 !d")
    for source, sample, is_open in ((MUTUAL, 1, False), (MUTUAL + ALWAYS, 1, True),
                                    (MUTUAL + ONCE, 1, False), (longer + ONCE, 2, True)):
        source += "endmodule\n"
        line, report = run(exe, source, ("m", "4"), 1)
        goals = {p["id"]: p for p in report["properties"]}
        check(line == "FAILED" and goals["p"]["sample"] == sample and
              goals["n"]["status"] == "BOUNDED_SAFE", report)
        check(all(not (int(row["a"]) and int(row["b"])) for row in goals["p"]["trace"]), report)
        check(("may_be_canceled" in goals["p"]) == is_open, (source, report))
        if sim and not is_open:
            replay(sim, source, report, "p")


def started(exe, rng):
    """Blocks that start each other again, against one block for each signal that reads the inputs
    which can start it. A property may also not depend on the others in the design."""
    names = "abcef"
    count, blocks = rng.randint(3, 8), rng.randint(1, 5)
    home = [rng.randrange(blocks) for _ in range(count)]
    bodies, direct, wires, values = [[] for _ in range(blocks)], {}, [], []
    for i in range(count):
        # Few inputs for each value, so that others only start its block.
        terms = rng.sample(names, rng.choice([1, 1, 1, 2]))
        text, value, reads = [], [], set()
        for k in rng.sample(range(i), min(i, rng.randint(0, 2))):
            if rng.random() < 0.5:
                # A wire starts the block even if the block itself drives it.
                wires.append(f"  wire w{i}_{k} = {rng.choice(['s{k}', '!s{k}'])};".format(k=k))
                text.append(f"w{i}_{k}")
                value.append(values[k] if "!" not in wires[-1] else f"!({values[k]})")
                reads.add(home[k])
            else:
                text.append(f"s{k}")
                value.append(values[k])
                reads |= {home[k]} - {home[i]}
        op = rng.choice("&|^")
        own = [name if rng.random() < 0.7 else f"i_{name}" for name in terms]
        bodies[home[i]].append(f"s{i} = {f' {op} '.join(own + text)};")
        values.append("(" + f" {op} ".join(terms + value) + ")")
        direct.setdefault(home[i], [set(), set()])
        direct[home[i]][0].update(terms)
        direct[home[i]][1].update(reads)
    # Every input that can start a block, also through others.
    reached = {block: set(inputs) for block, (inputs, _) in direct.items()}
    for _ in direct:
        for block, (_, others) in direct.items():
            for other in others:
                reached[block] |= reached[other]
    head = "module m(input logic clk, a, b, c, d, e, f);\n"
    signals = "\n".join([f"  logic {', '.join(f's{i}' for i in range(count))};", *wires,
                         *(f"  wire i_{name} = {name};" for name in names), ""])
    mutual = signals + "\n".join(
        f"  always_comb begin {' '.join(body)} end" for body in bodies if body)
    # The first assignment starts the block, the second one gives the value.
    alone = signals + "\n".join(
        f"  always_comb begin s{i} = {' ^ '.join(sorted(reached[home[i]]))}; s{i} = {value}; end"
        for i, value in enumerate(values))
    changing = [f"1 |=> {name} == !$past({name})" for name in names]
    rules = [f"  m{i}: assume property (@(posedge clk) {text});" for i, text in enumerate(
        rng.sample(changing + ["b == !a", "!(a && c)", "1 |=> b == $past(a)", "c", "e == !f"],
                   rng.randint(1, 4)))]
    read = [f"s{i}" for i in range(count)] + [wire.split()[1] for wire in wires]
    goals = [f"  p_{name}: assert property (@(posedge clk) disable iff ({name}) d |=> !d);"
             for name in rng.sample(read, len(read))]

    def look(body, chosen):
        line, report = run(exe, "\n".join([head + body, *rules, *chosen, "endmodule"]), ("m", "3"))
        check("properties" in report, (body, rules, chosen, line))
        return {p["id"]: (p["status"], p.get("sample"), p.get("may_be_canceled"))
                for p in report["properties"]}
    found, wanted = look(mutual, goals), look(alone, goals)
    check(found == wanted, (mutual, rules, goals, found, wanted))
    for one in rng.sample(goals, 3):
        name = one.split(":")[0].strip()
        check(look(mutual, [one])[name] == found[name], (mutual, rules, one, found))
    return sum(bool(mark) for _, _, mark in found.values())


def tangled(rng, source):
    """The design with its inputs behind a vector of which some bits copy others."""
    head = MODULE.search(source)
    ports = head and ports_of(head[1])
    clocks = set(re.findall(r"@\(posedge (\w+)", source))
    names = [name for direction, kind, name, array in ports or [] if direction == "input"
             and not array and kind in ("logic", "bit", "") and name not in clocks | {"clk"}]
    if not names or "kf_" in source:
        return None
    # Each bit has the value of an input or its inverse. The later ones read an earlier one.
    width = len(names) + rng.randint(2, 6)
    places, bits, held = rng.sample(range(width), width), {}, []
    for number, place in enumerate(places):
        if number < len(names):
            name, text, same = names[number], names[number], True
        else:
            other, name, same = rng.choice(held)
            text, turned = f"kf_all[{other}]", rng.random() < 0.4
            text, same = ("~" + text, not same) if turned else (text, same)
        held.append((place, name, same))
        bits[place] = text
    if rng.random() < 0.5:
        parts = ", ".join(bits[place] for place in reversed(range(width)))
        lines = [f"  wire [{width - 1}:0] kf_all = {{{parts}}};"]
    else:
        lines = [f"  wire [{width - 1}:0] kf_all;"]
        lines += [f"  assign kf_all[{place}] = {bits[place]};" for place in places]
    last = {name: f"kf_all[{place}]" for place, name, same in held if same}
    body = re.sub(r"(?<![.\w$'])(\w+)\b(?!\s*:\s*(?:assert|assume|cover))",
                  lambda m: last.get(m[1], m[1]), source[head.end():])
    return source[:head.end()] + "\n" + "\n".join(lines) + body


def compared(exe, rng, count):
    """No result of another test may change."""
    done = 0
    for source, options, _, wanted in recorded(argparse.Namespace(native=exe, count=count), rng):
        design = tangled(rng, source)
        if design:
            line, report = run(exe, design, options)
            found = json.loads(json.dumps(facts(report))) if report else None
            check(found == wanted, (design, options, wanted, found, line))
            done += 1
    return done


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to run the same designs")
    args = parser.parse_args()
    exe, rng = args.native.resolve(), random.Random(args.seed)
    sim = args.sim.resolve(strict=True) if args.sim else None
    accepted(exe)
    rejected(exe)
    attempts(exe, sim)
    passed = sum(generated(exe, rng, sim) for _ in range(args.count))
    for _ in range(args.count // 6):
        machine(exe, rng)
    marks = sum(started(exe, rng) for _ in range(args.count))
    check(args.count < 60 or marks, "no attempt that a short moment can cancel")
    same = compared(exe, rng, args.count // 30)
    print(f"PASS: {passed} of {args.count} designs accepted, {args.count // 6} machines, "
          f"{marks} attempts that a moment can cancel, {same} designs of other tests")


if __name__ == "__main__":
    main()
