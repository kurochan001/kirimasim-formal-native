# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Unpacked arrays in combinational logic, ports and functions, and memories of any shape.

Random designs build arrays from patterns, copies, slices, loops, instances and functions.
The test keeps the bits of every element in a Python list, from the left element to the
right one, and compares all of them for every input. An element that an index misses is
unknown. Declared ranges differ between arrays, so a copy must pair elements by position.
A memory takes elements, rows, slices or everything from these arrays. Its words are
compared after the clock edge, also as read by indices of the next sample.
"""
import argparse
import itertools
import math
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from operators import Expressions
from packed import clauses
from partial import simulate
from random_diff import check
from selections import ENVIRONMENTS, SIGNALS, index

REJECTED = 2


class Array:
    """Elements are strings of the digits 0, 1 and x, in the order of the declaration."""

    def __init__(self, rng, name, shape, width, plain=False):
        self.name, self.width, self.ranges = name, width, []
        for count in shape:
            end = rng.choice([0, 0, 1, -2, rng.randint(-3, 3)])
            up = rng.random() < 0.6
            self.ranges.append((0, count - 1) if plain else
                               (end, end + count - 1) if up else (end + count - 1, end))
        self.shape = shape
        self.bounds = "".join(f" [{n}]" if r == (0, n - 1) and rng.random() < 0.5
                              else f" [{r[0]}:{r[1]}]" for r, n in zip(self.ranges, shape))
        self.type = f"logic [{width - 1}:0]"
        self.text = f"{self.type} {name}{self.bounds}"

    def positions(self):
        """Every element, as declared indices from left to right."""
        chosen = [()]
        for left, right in self.ranges:
            step = 1 if left <= right else -1
            chosen = [c + (i,) for c in chosen for i in range(left, right + step, step)]
        return chosen

    def place(self, indices):
        """The number of an element from the left, or None outside the declaration.

        With fewer indices than dimensions this is the number of a row."""
        number = 0
        for i, (left, right), count in zip(indices, self.ranges, self.shape):
            if not min(left, right) <= i <= max(left, right):
                return None
            number = number * count + abs(i - left)
        return number

    def size(self):
        return len(self.positions())


def nested(texts, shape):
    """An assignment pattern for all elements of an array."""
    for count in reversed(shape):
        texts = ["'{" + ", ".join(texts[i:i + count]) + "}" for i in range(0, len(texts), count)]
    return texts[0]


def binary(number, width):
    return f"{number % (1 << width):0{width}b}"


class Builder:
    """Statements for one array, each as text and as a function on the list of elements."""

    def __init__(self, rng, target, others, assign="="):
        self.rng, self.target, self.others, self.assign = rng, target, others, assign
        self.ex = Expressions(rng, SIGNALS)

    def element(self, ex):
        """A value for one element: an expression or an element of another array."""
        rng, width = self.rng, self.target.width
        if self.others and rng.random() < 0.4:
            other = rng.choice(self.others)
            text, find = self.indices(other)
            mask = ex.expr(1)

            def read(env):
                place = find(env)
                bits = "x" * other.width if place is None else env[other.name][place]
                bits = bits.rjust(width, "0")[-width:]
                flips = binary(ex.resize(mask, env, width), width)
                return "".join("x" if a == "x" else str(int(a != b)) for a, b in zip(bits, flips))
            return f"{width}'({other.name}{text}) ^ {width}'({mask.text})", read
        node = ex.expr(2)
        return f"{width}'({node.text})", lambda env: binary(ex.resize(node, env, width), width)

    def indices(self, array, depth=None):
        """An element or, with fewer indices, a row of an array that some input selects."""
        nodes = []
        for left, right in array.ranges[:depth]:
            if self.rng.random() < 0.4:
                number = self.rng.randint(min(left, right), max(left, right))
                nodes.append((str(number), lambda env, n=number: n))
            else:
                node = index(self.rng, self.ex)
                nodes.append((node.text, node.alone))

        def find(env):
            return array.place([fn(env) for _, fn in nodes])
        if all(find(env) is None for env in ENVIRONMENTS):
            return self.indices(array, depth)
        return "".join(f"[{text}]" for text, _ in nodes), find

    def whole(self):
        """A value for the whole array."""
        rng, target = self.rng, self.target
        same = [o for o in self.others if o.shape == target.shape and o.width == target.width]
        if same and rng.random() < 0.5:
            other = rng.choice(same)
            if rng.random() < 0.7:
                return other.name, lambda env: list(env[other.name])
            another, choice = rng.choice(same), self.ex.expr(1)
            return (f"{choice.text} ? {other.name} : {another.name}",
                    lambda env: list(env[(other if choice.alone(env) else another).name]))
        if rng.random() < 0.4:
            text, value = self.element(self.ex)
            shown = text
            for count in reversed(target.shape):
                shown = f"'{{{count}{{{shown}}}}}"
            if rng.random() < 0.6:
                shown = "'{default: " + text + "}"
            return shown, lambda env: [value(env)] * target.size()
        items = [self.element(self.ex) for _ in range(target.size())]
        return (nested([text for text, _ in items], target.shape),
                lambda env: [value(env) for _, value in items])

    def fill(self):
        text, value = self.whole()

        def run(env, elements):
            elements[:] = value(env)
        return f"{self.target.name} {self.assign} {text};", run

    def write(self):
        text, find = self.indices(self.target)
        value_text, value = self.element(self.ex)
        width = self.target.width
        bit = self.rng.randrange(width) if self.rng.random() < 0.3 else None
        where = "" if bit is None else f"[{bit}]"

        def run(env, elements):
            place, new = find(env), value(env)
            if place is None:
                return
            if bit is None:
                elements[place] = new
            else:
                old, at = elements[place], width - 1 - bit
                elements[place] = old[:at] + new[at] + old[at + 1:]
        shown = value_text if bit is None else f"1'(({value_text}) >> {bit})"
        return f"{self.target.name}{text}{where} {self.assign} {shown};", run

    def rows(self):
        """Assign a row, perhaps from a row or from the whole of another array."""
        rng, target = self.rng, self.target
        if len(target.shape) == 1:
            return self.write()
        depth = rng.randint(1, len(target.shape) - 1)
        rest = target.shape[depth:]
        size = target.size() // math.prod(target.shape[:depth])
        to, find = self.indices(target, depth)
        same = [o for o in self.others if o.width == target.width and
                len(o.shape) >= len(rest) and o.shape[len(o.shape) - len(rest):] == rest]
        if same and rng.random() < 0.8:
            other = rng.choice(same)
            text, get = self.indices(other, len(other.shape) - len(rest))
            text = other.name + text

            def value(env):
                row = get(env)
                return (["x" * target.width] * size if row is None else
                        env[other.name][row * size:(row + 1) * size])
        else:
            text, one = self.element(self.ex)
            text = "'{default: " + text + "}"

            def value(env):
                return [one(env)] * size

        def run(env, elements):
            row, new = find(env), value(env)
            if row is not None:
                elements[row * size:(row + 1) * size] = new
        return f"{target.name}{to} {self.assign} {text};", run

    def slice_of(self, array, count):
        """Neighbouring elements or rows of an array, from the left one on."""
        (left, right), rng = array.ranges[0], self.rng
        low, high = min(left, right), max(left, right)
        if rng.random() < 0.5:
            first = rng.randint(low, high - count + 1)
            a, b = (first, first + count - 1) if left <= right else (first + count - 1, first)
            text = f"[{a}:{b}]"

            def chosen(env):
                return range(first, first + count)
        else:
            node, form = index(rng, self.ex), rng.choice(["+:", "-:"])
            text = f"[{node.text} {form} {count}]"

            def chosen(env):
                start = node.alone(env)
                return range(start, start + count) if form == "+:" else range(start - count + 1,
                                                                              start + 1)

        def places(env):
            order = list(chosen(env))
            return [array.place((i,)) for i in (order if left <= right else reversed(order))]
        if all(p is None for env in ENVIRONMENTS for p in places(env)):
            return self.slice_of(array, count)
        return f"{array.name}{text}", places

    def move(self):
        """Copy several neighbouring elements or rows."""
        rng, target = self.rng, self.target
        same = [o for o in self.others
                if o.shape[1:] == target.shape[1:] and o.width == target.width]
        if not same:
            return self.write()
        other = rng.choice(same)
        count, size = rng.randint(1, min(target.shape[0], other.shape[0])), \
            math.prod(target.shape[1:])
        to, places = self.slice_of(target, count)
        source, reads = self.slice_of(other, count)

        def run(env, elements):
            values = [["x" * target.width] * size if p is None else
                      env[other.name][p * size:(p + 1) * size] for p in reads(env)]
            for place, value in zip(places(env), values):
                if place is not None:
                    elements[place * size:(place + 1) * size] = value
        return f"{to} {self.assign} {source};", run

    def loop(self):
        """A foreach loop, with an early end or with one element for each iteration."""
        rng, target, serial = self.rng, self.target, rng_name(self.rng)
        names = [f"{serial}{i}" for i in range(len(target.shape))]
        skipped = rng.randrange(len(names)) if len(names) > 1 and rng.random() < 0.3 else None
        shown = ["" if i == skipped else name for i, name in enumerate(names)]
        fixed = rng.randint(*sorted(target.ranges[skipped])) if skipped is not None else None
        ex = Expressions(rng, SIGNALS + [(n, 32, True) for n in shown if n])
        text, value = self.element(ex)
        leave = rng.choice(["", "", "break", "continue"])
        when = ex.expr(1)
        jump = f"if ({when.text}) {leave}; " if leave else ""
        order, seen = [], set()
        for p in target.positions():
            key = tuple(v for i, v in enumerate(p) if i != skipped)
            if key not in seen:
                seen.add(key)
                order.append(tuple(fixed if i == skipped else v for i, v in enumerate(p)))
        where = "".join(f"[{fixed}]" if i == skipped else f"[{n}]" for i, n in enumerate(names))

        def run(env, elements):
            for position in order:
                inner = env | {n: v for n, v in zip(names, position) if n in shown}
                if leave and when.alone(inner):
                    if leave == "break":
                        break
                    continue
                elements[target.place(position)] = value(inner)
        return (f"foreach ({target.name}[{', '.join(shown)}]) begin {jump}"
                f"{target.name}{where} {self.assign} {text}; end"), run

    def repeated(self):
        count = self.rng.randint(0, 3)
        text, run = self.write()

        def again(env, elements):
            for _ in range(count):
                run(env, elements)
        return f"repeat ({count}) {text}", again

    def statement(self):
        kinds = [self.write, self.write, self.loop, self.loop, self.move, self.move, self.fill,
                 self.repeated, self.rows, self.rows]
        text, run = self.rng.choice(kinds)()
        if self.rng.random() < 0.4:
            guard = self.ex.expr(1)
            return f"if ({guard.text}) begin {text} end", (
                lambda env, elements: run(env, elements) if guard.alone(env) else None)
        return text, run


def rng_name(rng):
    return rng.choice(["i", "j", "k"])


def combinational(rng, target, others, lines):
    """Add logic for an array. Return a function from the inputs to its elements."""
    build = Builder(rng, target, others)
    kind = rng.choice(["block", "block", "block", "assign", "generate", "child", "function"])
    same = [o for o in others if o.shape == target.shape and o.width == target.width]
    if kind == "assign":
        text, run = build.fill()
        lines.append(f"assign {text}")
        return evaluated(run)
    if kind == "generate":
        left, right = target.ranges[0]
        low, high = sorted((left, right))
        rest = "".join(f"[{i}]" for i in ()) if len(target.shape) == 1 else None
        if rest is None:
            kind = "block"
        else:
            ex = Expressions(rng, [("g", 32, True)] + SIGNALS)
            text, value = build.element(ex)
            lines.append(f"for (genvar g = {low}; g <= {high}; g++) assign {target.name}[g] = "
                         f"{text};")
            return lambda env: [value(env | {"g": p[0]}) for p in target.positions()]
    if kind in ("child", "function") and same:
        source = rng.choice(same)
        a = Array(rng, "a", target.shape, target.width)
        b = Array(rng, "b", target.shape, target.width)
        inner = Builder(rng, b, [a])
        steps = [inner.fill()] + [inner.statement() for _ in range(rng.randint(0, 2))]
        body = " ".join(text for text, _ in steps)

        def run(env):
            within, elements = env | {"a": env[source.name]}, []
            for _, step in steps:
                step(within, elements)
            return elements
        if kind == "child":
            name = f"child_{target.name}"
            lines.insert(0, f"module {name}(input logic [2:0] x, input logic [1:0] y, "
                            f"input {a.text}, output {b.text}); always_comb begin {body} end "
                            "endmodule")
            lines.append(f"{name} u_{target.name}(.x, .y, .a({source.name}), .b({target.name}));")
        else:
            name = f"f_{target.name}"
            lines.append(f"typedef {a.type} {name}_a{a.bounds}; "
                         f"typedef {b.type} {name}_b{b.bounds};")
            lines.append(f"function automatic {name}_b {name}({name}_a a, logic [2:0] x, "
                         f"logic [1:0] y); {name}_b b; {body} return b; endfunction")
            lines.append(f"assign {target.name} = {name}({source.name}, x, y);")
        return run
    steps = [build.fill()] + [build.statement() for _ in range(rng.randint(1, 3))]
    lines.append(f"always_comb begin {' '.join(text for text, _ in steps)} end")
    return evaluated(*[run for _, run in steps])


def evaluated(*steps):
    def run(env):
        elements = []
        for step in steps:
            step(env, elements)
        return elements
    return run


def some_shape(rng):
    return tuple(rng.randint(1, count) for count in rng.choice([(4,), (4,), (4, 4), (3, 2, 3)]))


def generated(exe, rng, sim):
    lines, arrays, values = [], [], {}
    for number in range(rng.randint(2, 4)):
        if arrays and rng.random() < 0.7:
            shape, width = rng.choice([(a.shape, a.width) for a in arrays])
        else:
            shape, width = some_shape(rng), rng.randint(1, 3)
        target = Array(rng, f"w{number}", shape, width)
        lines.append(f"{target.text};")
        values[target.name] = combinational(rng, target, arrays, lines)
        arrays.append(target)
    children = [line for line in lines if line.startswith("module ")]
    lines = [line for line in lines if not line.startswith("module ")]
    table = []
    for inputs in ENVIRONMENTS:
        env = dict(inputs)
        for array in arrays:
            env[array.name] = values[array.name](env)
        table.append(env)
    # A register takes over what the arrays hold. Its first value is checked at sample 0.
    clocked = []
    shape, width = some_shape(rng), rng.randint(1, 3)
    if rng.random() < 0.6:
        like = rng.choice(arrays)
        shape, width = like.shape if rng.random() < 0.5 else (2, *like.shape[-2:]), like.width
    memory = Array(rng, "q", shape, width)
    build = Builder(rng, memory, arrays, "<=")
    steps = [build.fill()] + [build.statement() for _ in range(rng.randint(0, 3))]
    first = [binary(rng.getrandbits(memory.width), memory.width) for _ in range(memory.size())]
    shown = [f"{memory.width}'b{bits}" for bits in first]
    by_block, shown = rng.random() < 0.4, nested(shown, memory.shape)
    lines.append(f"{memory.text}" + (";" if by_block else f" = {shown};"))
    if by_block:
        lines.append(f"initial {memory.name} = {shown};")
    kind = "always" if by_block else "always_ff"
    lines.append(f"{kind} @(posedge clk) begin {' '.join(text for text, _ in steps)} end")
    names = [f"{memory.name}{''.join(f'[{i}]' for i in p)}" for p in memory.positions()]
    lines.append(f"wire [{memory.size() * memory.width - 1}:0] all_q = {{{', '.join(names)}}}; "
                 "logic start = 1; always_ff @(posedge clk) start <= 0;")
    for env in table:
        elements = []
        for _, step in steps:
            step(env, elements)
        clocked.append("".join(elements))
    # Read one word and one row of the memory by indices.
    depth = rng.randint(1, len(memory.shape))
    (one, word_of), (part, row_of) = build.indices(memory), build.indices(memory, depth)
    row = memory.size() // math.prod(memory.shape[:depth])
    lines.append(f"wire [{memory.width - 1}:0] one_q = {memory.name}{one}; "
                 f"logic [{memory.width - 1}:0] row_q" + "".join(
                     f"[{n}]" for n in memory.shape[depth:]) + f"; assign row_q = "
                 f"{memory.name}{part};")
    outputs = [f"{a.name}{''.join(f'[{i}]' for i in p)}" for a in arrays for p in a.positions()]
    words = ["".join("".join(env[a.name]) for a in arrays) for env in table]
    size = len(words[0])
    source = ("\n".join(children) + "\nmodule m(input logic clk, input logic [2:0] x, "
              f"input logic [1:0] y, output logic [{size - 1}:0] all);\n" + "\n".join(lines)
              + f"\nassign all = {{{', '.join(outputs)}}};\n")
    goals, free = [], []

    def at(env):
        return f"x == 3'd{env['x']} && y == 2'd{env['y']}"

    def equal(signal, word):
        known = "".join("0" if bit == "x" else "1" for bit in word)
        return (f"({signal} & {len(word)}'b{known}) == {len(word)}'b{word.replace('x', '0')}")
    for i, (env, word, later) in enumerate(zip(table, words, clocked)):
        goals.append(f"c{i}_: assert property (@(posedge clk) {at(env)} |-> {equal('all', word)});")
        goals.append(f"q{i}_: assert property (@(posedge clk) {at(env)} |=> "
                     f"{equal('all_q', later)});")
        for signal, bits, then in (("all", word, "&&"), ("all_q", later, "##1")):
            missing = [n for n, bit in enumerate(bits) if bit == "x"]
            for n in rng.sample(missing, min(1, len(missing))):
                for value in range(2):
                    free.append(f"u{i}_{signal}_{value}")
                    goals.append(f"{free[-1]}: cover property (@(posedge clk) {at(env)} {then} "
                                 f"{signal}[{len(bits) - 1 - n}] == {value});")
    goals.append("first: assert property (@(posedge clk) start |-> "
                 f"{equal('all_q', ''.join(first))});")
    places = [f"row_q{''.join(f'[{i}]' for i in p)}" for p in itertools.product(
        *(range(n) for n in memory.shape[depth:]))]
    for i in range(12):
        env, after = rng.randrange(len(table)), rng.choice(table)
        held = [clocked[env][n:n + memory.width] for n in range(0, len(clocked[env]), memory.width)]
        word, group = word_of(after), row_of(after)
        both = [held[word] if word is not None else "x" * memory.width] + (
            held[group * row:(group + 1) * row] if group is not None else
            ["x" * memory.width] * row)
        signal, bits = f"{{one_q, {', '.join(places)}}}", "".join(both)
        goals.append(f"r{i}_: assert property (@(posedge clk) {at(table[env])} ##1 {at(after)} "
                     f"|-> {equal(signal, bits)});")
        for name, shown, offset in (("one_q", both[0], 0), (places[0], both[1], 1)):
            if shown[0] == "x":
                for value in range(2):
                    free.append(f"v{i}_{offset}_{value}")
                    goals.append(f"{free[-1]}: cover property (@(posedge clk) {at(table[env])} ##1 "
                                 f"{at(after)} && {name}[{memory.width - 1}] == {value});")
    word = words[-1]
    known = [n for n, bit in enumerate(word) if bit != "x"]
    if known:
        n = rng.choice(known)
        goals.append(f"bad: assert property (@(posedge clk) {at(table[-1])} |-> "
                     f"all[{size - 1 - n}] != {word[n]});")
    design = source + "\n".join(goals) + "\nendmodule"
    data = test(exe, design, 1 if known else 0, depth=2)
    for goal in data["properties"]:
        name = goal["id"]
        wanted = "FAILED" if name == "bad" else "COVERED" if name in free else "BOUNDED_SAFE"
        check(goal["status"] == wanted, (design, goal))
        check(bool(goal.get("unknown_reads")) <= (name in free), (design, goal))
    if sim:
        inputs = [(env["x"], env["y"]) for env in table]
        simulate(sim, rng, source, size, dict(zip(inputs, words)), dict(zip(inputs, clocked)))
    return len(free)


def directed(exe):
    head = "module m(input logic clk, rst_n, input logic [2:0] d, input logic [1:0] i);\n"

    def goals(body, code=0, depth=4, options=(), before=""):
        design = f"{before}{head}{body}\nendmodule"
        return {p["id"]: p for p in test(exe, design, code, options, depth=depth)["properties"]}

    # Whole memories in resets, a hold, a comparison and sampled values.
    goals("""logic [2:0] q [1:4], n [1:4]; logic same;
  always_comb begin n = q; n[i + 1] = d; same = n == q; end
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) q <= '{4{3'd2}}; else q <= n;
  a: assert property (@(posedge clk) !rst_n |-> q == n || q[i + 1] == 2);
  b: assert property (@(posedge clk) disable iff (!rst_n) 1 |=> q == $past(n));
  c: assert property (@(posedge clk) same == (d == q[i + 1]));
  d_: assert property (@(posedge clk) disable iff (!rst_n) same |=> $stable(q));
  e: cover property (@(posedge clk) disable iff (!rst_n) q[1] == 2 ##1 $changed(q) && q[4] == 5);
  f: assert property (@(posedge clk) !rst_n |-> q[1] == 2 && q[4] == 2);""")
    # Constants, also from a package and with several dimensions, and queries of a type.
    goals("""import p::*; localparam int N [3] = '{1, 5, 2};
  logic [2:0] y; assign y = T[i[0]][i[1]]; logic [2:0] w [$size(T)][$size(T, 2)]; assign w = T;
  a: assert property (@(posedge clk) y == (i == 0 ? 4 : i == 1 ? 7 : i == 2 ? 6 : 1));
  b: assert property (@(posedge clk) w[1][0] == 7 && w == T && $bits(w) == 12 && N[1] == 5);
  c: assert property (@(posedge clk) i < 3 |-> N[i] == (i == 0 ? 1 : i == 1 ? 5 : 2));
  d_: cover property (@(posedge clk) i == 3 && N[i] == 9);""",
          before="package p; localparam logic [2:0] T [2][2] = '{'{4, 6}, '{7, 1}}; endpackage\n")
    # Enumerations and structures as elements, also behind the ports of two instances.
    goals("""state_t s [2] = '{IDLE, RUN}; item_t t [2], u [1:0], v [2];
  always_ff @(posedge clk) begin s <= '{s[1], state_t'(i)}; t[i[0]].d <= d; t[i[0]].s <= s[0]; end
  turn one(.in(t), .out(u)); turn two(.in(u), .out(v));
  a: assert property (@(posedge clk) u[1] == t[0] && u[0].d == t[1].d && v == t);
  b: assert property (@(posedge clk) 1 |=> t[$past(i[0])].s == $past(s[0]) && s[0] == $past(s[1]));
  c: cover property (@(posedge clk) s[0] == IDLE && s[1] == RUN ##1 v[0].s == IDLE);""", before="""
typedef enum logic [1:0] {IDLE, RUN, WAIT} state_t;
typedef struct packed { state_t s; logic [2:0] d; } item_t;
module turn(input item_t in [0:1], output item_t out [2]);
  always_comb foreach (in[k]) out[1 - k] = in[1 - k];
endmodule
""")
    # Variables of a clocked block, nested loops over a part of the dimensions and queries.
    goals("""logic [2:0] q; logic [1:0] g [2][3]; logic [5:0] sum;
  always_ff @(posedge clk) begin
    automatic logic [2:0] t [2]; t = '{d, d + 3'd1}; t[i[0]] ^= 1; q <= t[0] + t[1]; end
  always_comb begin sum = 0;
    foreach (g[a]) foreach (g[ , b]) g[a][b] = 2'(a * 2 + b);
    foreach (g[a, b]) begin if (b == 2) continue; if (a == 1 && b == 1) break; sum += g[a][b]; end
    repeat (3) sum += 1; repeat (-2) sum = 0; end
  logic [3:0] n; always_comb begin n = 0; foreach (g[ , b]) n += 1; foreach (g[a, ]) n += 4; end
  c: assert property (@(posedge clk) n == 11);
  a: assert property (@(posedge clk) 1 |=> q == ($past(i[0]) ? $past(d) + 3'(($past(d) + 1) ^ 1)
                                                 : 3'(($past(d) ^ 1) + $past(d) + 1)));
  b: assert property (@(posedge clk) sum == 6);""")
    # An array of a block or of a function with the name of a memory, and single bits.
    goals("""logic t [4]; logic [2:0] y, z; logic [3:0] was;
  function automatic logic [2:0] f(logic [2:0] a); logic [2:0] t [4]; t = '{default: a};
    t[1] = 3; return t[a[1:0]]; endfunction
  always_comb begin logic [2:0] t [2]; t = '{d, 3'd5}; y = t[i[0]]; end
  assign z = f(d);
  always @(posedge clk) begin t <= t; if (d[0]) t[i +: 2] <= '{d[1], d[2]}; end
  initial begin t[2:3] = '{1, 0}; t[0:1] = '{0, 1}; end
  wire [3:0] now = {t[3], t[2], t[1], t[0]}; always_ff @(posedge clk) was <= now;
  wire [3:0] set = d[0] ? 4'({d[2], d[1]} << i) : 0, on = d[0] ? 4'(3 << i) : 0;
  a: assert property (@(posedge clk) y == (i[0] ? 5 : d) && z == (d[1:0] == 1 ? 3 : d));
  b: assert property (@(posedge clk) 1 |=> now == (was & ~$past(on) | $past(set)));
  logic first = 1; always_ff @(posedge clk) first <= 0;
  c: assert property (@(posedge clk) first |-> now == 6);""")
    # Memories with two and three dimensions that read themselves. The last write wins.
    goals("""logic [2:0] q [2][3:1] = '{'{1, 2, 3}, '{4, 5, 6}}, was [2][3:1]; logic on [2][2][2];
  wire a = i[0], b = i[1];
  always @(posedge clk) begin
    q[a][i] <= d; q[0][d] <= q[1][d]; if (d == 7) q[1] <= q[0];
    if (d == 6) q[1][3:2] <= '{0, 1}; was <= q;
  end
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin on <= '{default: 0}; on[1][0][1] <= 1; end
    else begin on[a][b] <= on[b][a];
      foreach (on[k, , n]) on[k][1][n] <= on[k][1][!n]; end
  wire [3:0] x = {on[1][0][1], on[1][0][0], on[0][0][1], on[0][0][0]};
  a1: assert property (@(posedge clk) 1 |=> was == $past(q) && $past(q[1][2]) == was[1][2]);
  a2: assert property (@(posedge clk) d == 7 && i != 2 |=> q[1] == was[0] && q[0] == was[0]);
  a3: assert property (@(posedge clk) d inside {[1:3]} |=> q[0][$past(d)] == was[1][$past(d)]);
  a4: assert property (@(posedge clk) d == 6 |=> q[1][3] == 0 && q[1][2] == 1);
  a5: assert property (@(posedge clk) i == 0 && (d == 0 || d > 3) |=> q[0] == was[0]);
  a6: assert property (@(posedge clk) i == 3 && d < 6 |=>
                       q[1][3] == $past(d) && q[1][1] == was[1][1]);
  b1: assert property (@(posedge clk) !rst_n |-> x == 8 && !on[1][1][1]);
  b2: assert property (@(posedge clk) disable iff (!rst_n) i == 0 |=> $stable(x));
  b3: assert property (@(posedge clk) disable iff (!rst_n) i == 1 |=>
                       $stable(x[1:0]) && x[3:2] == $past({on[0][1][1], on[0][1][0]}));
  b4: assert property (@(posedge clk) disable iff (!rst_n) 1 |=>
                       on[1][1][1] == $past(on[1][1][0]) && on[1][1][0] == $past(on[1][1][1]));
  c1: cover property (@(posedge clk) q[0][2] == 6 && q[1][2] == 6 && q[0][1] == 0);""", depth=6)
    # Any index can miss. The report names the memory once.
    design = f"""{head}logic [2:0] q [3][2:4] = '{{default: 5}}, r;
  always @(posedge clk) q[i][d] <= 5;
  assign r = q[i][d];
  a: assert property (@(posedge clk) i < 3 && d inside {{[2:4]}} |-> r == 5);
  b: assert property (@(posedge clk) i == 3 |=> $stable(q));
  c: cover property (@(posedge clk) i == 3 && d == 3 && r == 1);
  d_: cover property (@(posedge clk) i == 1 && d == 7 && r == 1);
  e: cover property (@(posedge clk) i == 1 && d == 2 && r == 1);
endmodule"""
    found = {p["id"]: p for p in test(exe, design, 4, depth=3)["properties"]}
    check([p["status"] for p in found.values()] ==
          ["BOUNDED_SAFE", "BOUNDED_SAFE", "COVERED", "COVERED", "NOT_REACHED"] and
          all(found[g]["unknown_reads"] == [{"memory": "q", "sample": 0}] for g in ("c", "d_")),
          found)
    # Logic without a register can use more elements than a memory may have words.
    goals("""logic w [16385]; assign w[16384] = d[0]; assign w[3] = d[1];
  wide: assert property (@(posedge clk) w[16384] == d[0] && w[3] == d[1]);""")
    # A register keeps what it read. Only a miss makes that unknown, also one of an index from
    # the sample before.
    found = goals("""logic [2:0] q [3][2:4], u [3], r; logic w [300];
  assign w = '{default: d[0]};
  always @(posedge clk) begin q[i][d] <= d; u[i] <= d; r <= q[i][d] ^ u[i]; end
  a1: cover property (@(posedge clk) i == 2 && d == 4 ##1 d == 1);
  a2: cover property (@(posedge clk) i == 0 && d == 2 ##1 d == 1);
  a3: cover property (@(posedge clk) i == 2 && d == 5 ##1 d == 1);
  a4: cover property (@(posedge clk) i == 3 && d == 4 ##1 d == 1);
  b1: assert property (@(posedge clk) 1 ##1 1 |-> q[$past(i)][d] == q[0][2] || $past(i) != 3);
  b2: assert property (@(posedge clk) 1 ##1 1 |-> q[$past(i)][3] == q[2][3] || $past(i) != 2);
  c1: assert property (@(posedge clk) w[299] == d[0] && w[0] == w[i]);""", code=1)
    check({name for name, p in found.items() if p.get("unknown_reads")} == {"a3", "a4", "b1"} and
          [{r["memory"] for r in found[name]["unknown_reads"] if r["sample"] == n}
           for name, n in (("a3", 0), ("a4", 0), ("b1", 1))] == [{"q"}, {"q", "u"}, {"q"}], found)
    # The proofs see the words of the memory, not the logic around it.
    design = f"""{head}logic [2:0] q [1:4] = '{{default: 0}}, n [1:4]; logic any;
  always_comb begin n = q; if (d < 5) n[i + 1] = d; any = 0; foreach (n[k]) any |= n[k] > 4; end
  always_ff @(posedge clk) q <= n;
  goal: assert property (@(posedge clk) !any);
endmodule"""
    found = clauses(exe, design)
    check(sorted(found) == [f"q[{i}] <= 3'd4" for i in range(1, 5)], found)
    design = f"""{head}logic [2:0] q [1:2][2], last [2];
  always @(posedge clk or negedge rst_n) if (!rst_n) q <= '{{default: 1}};
    else if (d < 5) q[i][d[0]] <= d;
  initial begin q = '{{default: 1}}; last[0] = 0; last[1] = 4; end
  always @(posedge clk) last <= q[2];
  goal: assert property (@(posedge clk) last[i[0]] < 5);
endmodule"""
    found = clauses(exe, design)
    # Only odd values can reach q[2][1].
    check(sorted(found) == ["last[0] <= 3'd4", "last[1] <= 3'd4", "q[2][0] <= 3'd4",
                            "q[2][1] <= 3'd3"], found)


def rejected(exe):
    def fails(body, message, ports=""):
        design = (f"module m(input logic clk, input logic [1:0] x, i{ports});\n{body}\n"
                  "p: assert property (@(posedge clk) x == x);\nendmodule")
        with tempfile.TemporaryDirectory() as tmp:
            sv = Path(tmp) / "design.sv"
            sv.write_text(design)
            r = subprocess.run([exe, "m", "3", sv, Path(tmp) / "out"], capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == REJECTED and message in r.stderr and
                  not (Path(tmp) / "out").exists(), (design, message, r))

    one = "logic [1:0] w [2]; "
    fails(one + "assign w[0] = x; wire r = ^w[i[0]];", "read of undriven bits of w")
    fails(one + "always_comb w[0] = x; always_ff @(posedge clk) w[1] <= x;",
          "combinational logic must drive every bit or none of w")
    fails(one + "assign w = '{x, x}; always_ff @(posedge clk) w[1] <= x;",
          "assignment to non-state signal")
    fails(one + "assign w = '{x, x}; assign w[1] = x;", "multiple combinational drivers for w")
    fails(one + "always_comb begin w[1] = w[0]; w[0] = x; end", "read before blocking assignment")
    fails(one + "always_comb w[i[0]] = x;", "incomplete combinational assignment to w")
    fails(one + "assign w[0] = w[1]; assign w[1] = w[0];", "combinational cycle")
    fails("logic [1:0] w [2] = '{0, 0}; assign w = '{x, x};", "array with an initial value")
    fails("logic q [2][2] = '{default: 0}; assign q = '{default: x[0]};",
          "array with an initial value")
    fails("logic q [2][2]; always_ff @(posedge clk) q[0] <= '{x[0], 1}; "
          "always @(posedge clk) q[i][1] <= 1;", "multiple drivers for q[0][1]")
    fails("logic q [2][2]; always_ff @(posedge clk) q[0] <= '{x[0], 1}; assign q[1] = '{0, 1};",
          "combinational logic must drive every bit or none of q")
    fails("logic q [128][129]; always_ff @(posedge clk) q <= '{default: x[0]};",
          "at most 16384 memory words")
    fails("logic q [128][129] = '{default: 1}; always_ff @(posedge clk) q[x][i] <= 1;",
          "at most 16384 memory words")
    fails("logic q [2][2]; always_ff @(posedge clk) q[x][2] <= 1;", "selection outside memory: q")
    fails("logic q [4:5][2]; always_ff @(posedge clk) q[x][i] <= 1;",
          "no address selects a word of memory: q")
    fails("logic q [2][2]; always_ff @(posedge clk) q[2] <= '{1, 1};",
          "selection outside declared range")
    fails("logic q [2]; always_ff @(posedge clk) q <= '{x[0], 1}; always @(posedge clk) q[0] <= 1;",
          "multiple drivers for q[0]")
    fails("", "at most 256 words in an input", ", input logic a [257]")
    fails("always_ff @(posedge clk) a[0] <= x[0];", "slang rejected source",
          ", input logic a [2]")
    fails("struct { logic a; } s [2]; assign s[0].a = x[0];", "expected a packed type")
    fails(one + "int n; always_comb begin w = '{x, x}; repeat (x) w[0] = 0; end",
          "expected a constant number of repetitions")
    fails("int q []; always_comb foreach (q[i]) q[i] = 0;", "expected a packed type")
    fails("logic w [16385]; always_ff @(posedge clk) w[x] <= 1;", "at most 16384 memory words")
    fails(one + "assign w = '{x, x}; logic y; assign y = x inside {w};",
          "expected no array in a set of values")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to run the designs")
    args = parser.parse_args()
    exe, rng = args.exe.resolve(), random.Random(args.seed)
    directed(exe)
    rejected(exe)
    unknown = sum(generated(exe, rng, args.sim) for _ in range(args.count))
    print(f"{args.count} designs with arrays checked for every input, {unknown} covers of "
          "unknown bits")


if __name__ == "__main__":
    main()
