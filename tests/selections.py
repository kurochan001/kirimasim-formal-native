# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Bit and part selects with any index, as in q[x + 1] and q[y * 4 +: 4].

Each design reads and writes such selections and is checked for every input. The evaluator of
operators.py gives the value of the index, and this test finds the selected bits from the
declared indices, one by one. A bit outside the declared range must be able to take both
values, and the report must name the signal. A write there must change nothing.
With --sim the same designs also run in kirimasim, which shows X for such bits.
"""
import argparse
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from operators import MATH, Expressions, Node
from partial import simulate
from random_diff import check

REJECTED = 2
SIGNALS = [("x", 3, False), ("y", 2, False)]
ENVIRONMENTS = [{"x": x, "y": y} for x in range(8) for y in range(4)]


class Vector:
    def __init__(self, rng, name, near=0):
        size, end = rng.randint(1, 12), near + rng.randint(-3, 3)
        self.name, self.size = name, size
        self.left, self.right = (end + size - 1, end) if rng.random() < 0.6 else (end - size + 1,
                                                                                end)
        self.start = rng.getrandbits(size)
        self.type, self.typedefs = f"logic [{self.left}:{self.right}]", ""

    def fill(self, rng, ex):
        """A value for all bits, as text and as a function of the inputs."""
        return f"{self.size}'d{self.start}", lambda env: self.start

    def bit(self, index):
        """The place of a declared index, counted from the right, or None."""
        inside = min(self.left, self.right) <= index <= max(self.left, self.right)
        return abs(index - self.right) if inside else None


class Selection:
    """Mostly one that selects something for some input."""

    def __init__(self, rng, ex, vector, where=None):
        self.vector = vector
        self.choose(rng, ex)
        if where:
            self.index = where
            self.show()
            return
        while self.misses() and rng.random() < 0.9:
            self.choose(rng, ex)

    def misses(self):
        return all(p is None for env in ENVIRONMENTS for p in self.places(env))

    def choose(self, rng, ex):
        vector = self.vector
        self.index = index(rng, ex)
        self.width = 1 if rng.random() < 0.3 else rng.randint(1, vector.size)
        self.form = rng.choice(["+:", "-:"])
        if self.width == 1 and rng.random() < 0.8:
            self.form = ""
        self.show()

    def show(self):
        where = f"{self.index.text} {self.form} {self.width}" if self.form else self.index.text
        self.text = f"[{where}]"

    def places(self, env):
        """The place in the vector of each selected bit, from the lowest one on."""
        first = self.index.alone(env)
        chosen = [first + i if self.form != "-:" else first - i for i in range(self.width)]
        # The bit that is declared further right is the lower one.
        chosen.sort(reverse=self.vector.left < self.vector.right)
        return [self.vector.bit(i) for i in chosen]


def index(rng, ex):
    """Mostly the forms that designs use, sometimes any expression."""
    def number(n):
        return Node(str(n), 32, True, lambda env: n)

    def join(op, a, b):
        return Node(f"({a.text} {op} {b.text})", *ex.common(a, b), lambda env, w, s:
                    MATH[op](a.within(env, w, s), b.within(env, w, s)), True)

    while True:
        a = ex.leaf()
        kind = rng.randrange(7)
        if kind == 1:
            a = join("*", a, number(rng.randint(2, 4)))
        elif kind == 2:
            a = join(rng.choice("+-"), a, number(rng.randint(1, 3)))
        elif kind == 3:
            a = join("+", join("*", a, number(rng.randint(1, 3))), ex.leaf())
        elif kind == 4:
            low = rng.randint(1, 2)
            b = a
            a = Node(f"{{{b.text}, {low}'d0}}", b.width + low, False,
                     lambda env, b=b, low=low: (b.alone(env) % (1 << b.width)) << low)
        elif kind == 5:
            b = a
            a = Node(f"$signed({b.text})", b.width, True, lambda env, b=b: b.alone(env))
        elif kind == 6:
            a = ex.expr(2)
        if len({a.alone(env) for env in ENVIRONMENTS}) > 1:
            return a


def plain(rng, ex, name):
    vector = Vector(rng, name)
    return vector, Selection(rng, ex, vector)


def generated(exe, rng, sim, make=plain):
    ex = Expressions(rng, SIGNALS)
    source, table, parts, clocked = [], {i: [] for i in range(len(ENVIRONMENTS))}, [], []
    selections = []
    for number in range(rng.randint(1, 3)):
        v, sel = make(rng, ex, f"q{number}")
        selections.append(sel)
        read = f"r{number}"
        source += [v.typedefs, f"{v.type} {v.name}; logic [{sel.width - 1}:0] {read};"]
        kind = rng.choice(["register", "wire", "word"])
        base = v.name
        if kind == "register":
            source[-1] = source[-1].replace(";", f" = {v.size}'d{v.start};", 1)
            source.append(f"always_ff @(posedge clk) {v.name} <= {v.name};")
        elif kind == "wire":
            source.append(f"assign {v.name} = {v.size}'d{v.start};")
        else:
            source[-1] = source[-1].replace(";", f" [2] = '{{2{{{v.size}'d{v.start}}}}};", 1)
            source.append(f"always_ff @(posedge clk) {v.name}[y[1]] <= {v.size}'d{v.start};")
            base += "[y[0]]"
        source.append(rng.choice([f"assign {read} = {base}{sel.text};",
                                  f"always_comb {read} = {base}{sel.text};"]))
        parts.append(read)
        for i, env in enumerate(ENVIRONMENTS):
            bits = ["x" if p is None else str(v.start >> p & 1) for p in sel.places(env)]
            table[i].append(("".join(reversed(bits)), v.name))
    for number in range(rng.randint(1, 3)):
        v, sel = make(rng, ex, f"w{number}")
        selections.append(sel)
        source.append(v.typedefs)
        fill, before = v.fill(rng, ex)
        data = ex.expr(1)
        kind = rng.choice(["always_comb", "always_ff", "word"])
        value = f"{sel.width}'({data.text})"
        if kind == "always_comb":
            source.append(f"{v.type} {v.name}; always_comb begin {v.name} = {fill}; "
                          f"{v.name}{sel.text} = {value}; end")
            parts.append(v.name)
        else:
            memory = kind == "word"
            other = f"{v.name}[!y[0]] <= 0; " if memory else ""
            word = "[y[0]]" if memory else ""
            source.append(f"{v.type} {v.name}{' [2]' * memory}; always_ff @(posedge clk) begin "
                          f"{other}{v.name}{word} <= {fill}; "
                          f"{v.name}{word}{sel.text} <= {value}; end")
        for i, env in enumerate(ENVIRONMENTS):
            result = before(env)
            written = Expressions.resize(data, env, sel.width)
            for n, place in enumerate(sel.places(env)):
                if place is not None:
                    result = result & ~(1 << place) | (written >> n & 1) << place
            if kind == "always_comb":
                table[i].append((f"{result:0{v.size}b}", ""))
            else:
                word = "[$past(y[0])]" if kind == "word" else ""
                clocked.append((env, f"{v.name}{word} == {v.size}'d{result}"))
    width = sum(len(bits) for bits, _ in table[0])
    head = ("module m(input logic clk, input logic [2:0] x, input logic [1:0] y, "
            f"output logic [{width - 1}:0] all);\n")
    body = head + "\n".join(source) + f"\nassign all = {{{', '.join(parts)}}};\n"
    goals, expected = [], {}

    def at(env):
        return f"x == 3'd{env['x']} && y == 2'd{env['y']}"

    for i, env in enumerate(ENVIRONMENTS):
        word = "".join(bits for bits, _ in table[i])
        mask = word.replace("0", "1").replace("x", "0")
        goals.append(f"r{i}_: assert property (@(posedge clk) {at(env)} |-> "
                     f"(all & {width}'b{mask}) == {width}'b{word.replace('x', '0')});")
        owners = [name for bits, name in table[i] for _ in bits]
        free = [n for n, bit in enumerate(word) if bit == "x"]
        for n in rng.sample(free, min(len(free), 1)):
            for value in range(2):
                name = f"u{i}_{n}_{value}"
                goals.append(f"{name}: cover property (@(posedge clk) {at(env)} && "
                             f"all[{width - 1 - n}] == {value});")
                expected[name] = owners[n]
    for n, (env, condition) in enumerate(clocked):
        goals.append(f"s{n}_: assert property (@(posedge clk) {at(env)} |=> {condition});")
    env, word = ENVIRONMENTS[-1], "".join(bits for bits, _ in table[len(ENVIRONMENTS) - 1])
    known = [n for n, bit in enumerate(word) if bit != "x"]
    if known:
        n = rng.choice(known)
        goals.append(f"bad: assert property (@(posedge clk) {at(env)} |-> "
                     f"all[{width - 1 - n}] != {word[n]});")
    design = body + "\n".join(goals) + "\nendmodule"
    missing = [sel.text for sel in selections if sel.misses()]
    if missing:
        # Rejected if the form of the index already shows it. Otherwise all reads are unknown.
        with tempfile.TemporaryDirectory() as tmp:
            sv = Path(tmp) / "design.sv"
            sv.write_text(design)
            r = subprocess.run([exe, "m", "2", sv, Path(tmp) / "out"], capture_output=True,
                               text=True, timeout=60)
        if r.returncode == 2:
            check("selection outside declared range" in r.stderr, (design, missing, r))
            return 0, 1
    data = test(exe, design, 1 if known else 0, depth=2)
    for goal in data["properties"]:
        name = goal["id"]
        wanted = "FAILED" if name == "bad" else "COVERED" if name in expected else "BOUNDED_SAFE"
        check(goal["status"] == wanted, (design, goal))
        reads = {read["memory"] for read in goal.get("unknown_reads", [])}
        check(reads == ({expected[name]} if name in expected else set()), (design, goal))
    if sim and not missing:
        rows = {(env["x"], env["y"]): "".join(bits for bits, _ in table[i])
                for i, env in enumerate(ENVIRONMENTS)}
        simulate(sim, rng, body, width, rows)
    return len(expected), 0


def bounds(exe, rng):
    """Many indices in one design, on vectors whose ranges end near values of the index.

    The checker reads a vector without unknown values if the form of the index shows that it
    fits. A wrong bound or step would select other bits or miss an unknown one."""
    ex, source, goals, expected = Expressions(rng, SIGNALS), [], [], {}
    for number in range(8):
        while True:
            where = ex.expr(rng.randint(1, 3)) if rng.random() < 0.7 else index(rng, ex)
            values = sorted({where.alone(env) for env in ENVIRONMENTS})
            if len(values) > 1 and abs(rng.choice(values)) < 1000:
                break
        near = rng.choice([v for v in values if abs(v) < 1000] or [0])
        v = Vector(rng, f"q{number}", near)
        sel = Selection(rng, ex, v, where)
        while sel.misses():
            v = Vector(rng, f"q{number}", near)
            sel = Selection(rng, ex, v, where)
        size = sel.width
        rows = []
        for env in ENVIRONMENTS:
            word = "".join("x" if p is None else str(v.start >> p & 1)
                           for p in reversed(sel.places(env)))
            mask = word.replace("0", "1").replace("x", "0")
            rows.append(f"{env['x'] * 4 + env['y']}: {{m{number}, e{number}}} = "
                        f"{2 * size}'b{mask}{word.replace('x', '0')};")
            if "x" in word and f"u{number}_0" not in expected:
                for value in range(2):
                    goals.append(f"u{number}_{value}: cover property (@(posedge clk) x == "
                                 f"{env['x']} && y == {env['y']} && "
                                 f"r{number}[{size - 1 - word.index('x')}] == {value});")
                    expected[f"u{number}_{value}"] = v.name
        source.append(f"{v.type} {v.name} = {v.size}'d{v.start}; always_ff @(posedge clk) "
                      f"{v.name} <= {v.name}; wire [{size - 1}:0] r{number} = {v.name}{sel.text}; "
                      f"logic [{size - 1}:0] m{number}, e{number}; always_comb case ({{x, y}}) "
                      + " ".join(rows) + " endcase")
        goals.append(f"r{number}_: assert property (@(posedge clk) "
                     f"(r{number} & m{number}) == e{number});")
    design = "\n".join(["module m(input logic clk, input logic [2:0] x, input logic [1:0] y);",
                        *source, *goals, "endmodule"])
    for goal in test(exe, design, 0, depth=2)["properties"]:
        name = goal["id"]
        reads = {read["memory"] for read in goal.get("unknown_reads", [])}
        check(goal["status"] == ("COVERED" if name in expected else "BOUNDED_SAFE")
              and reads == ({expected[name]} if name in expected else set()), (design, goal))


# Declared ranges, an index and its value for x and y. Each row needs one rule of the analysis
# of index values: a wrong bound or step would miss a bit or take an unknown one for known.
INDICES = [
    ((5, 0), "(y[0] ? 2 : 5)", lambda x, y: 2 if y & 1 else 5),
    ((9, 0), "(y[0] ? 4'(x) : 4'd12)", lambda x, y: x if y & 1 else 12),
    ((9, 0), "(y[0] ? 4'd12 : 4'(x))", lambda x, y: 12 if y & 1 else x),
    ((9, 0), "(y[0] ? {y, 2'b0} : 4'd9)", lambda x, y: y * 4 if y & 1 else 9),
    ((8, 0), "{y[0], 3'b0} | x", lambda x, y: (y & 1) * 8 | x),
    ((8, 0), "{y[0], 3'b0} ^ {1'b0, x}", lambda x, y: (y & 1) * 8 ^ x),
    ((3, 0), "$signed(x) & 3'sb110", lambda x, y: (x - 8 if x > 3 else x) & -2),
    ((3, -4), "$signed(x) & 3'sb110", lambda x, y: (x - 8 if x > 3 else x) & -2),
    ((11, 4), "{1'b1, $signed(x)}", lambda x, y: 8 + x),
    ((7, 0), "$signed({1'b0, x}) / DIV", lambda x, y: -(x // 2)),
    ((0, -3), "$signed({1'b0, x}) / DIV", lambda x, y: -(x // 2)),
    ((7, 0), "$signed(x) + 4'd0", lambda x, y: x),
    ((4, 9), "x + y", lambda x, y: (x + y) % 8),
    ((1, 6), "3 * y", lambda x, y: 3 * y),
]


def fixed(exe):
    """Selected indices, for reads and both kinds of writes, for every input."""
    source, goals, expected = [], [], {}
    for n, ((left, right), text, value) in enumerate(INDICES):
        size, table, outside = abs(left - right) + 1, [], False
        for env in ENVIRONMENTS:
            chosen = value(env["x"], env["y"])
            place = abs(chosen - right)
            if not min(left, right) <= chosen <= max(left, right):
                outside, place = True, size
            bits = 1 << place & (1 << size) - 1
            table.append(f"{env['x'] * 4 + env['y']}: w{n} = {size}'d{bits};")
        source.append(
            f"logic [{size - 1}:0] w{n}; always_comb case ({{x, y}}) {' '.join(table)} endcase "
            f"logic [{left}:{right}] q{n} = 0, k{n} = '1, c{n}; "
            f"always_ff @(posedge clk) begin k{n} <= k{n}; q{n} <= 0; q{n}[{text}] <= 1; end "
            f"always_comb begin c{n} = 0; c{n}[{text}] = 1; end")
        goals.append(f"q{n}_: assert property (@(posedge clk) 1 |=> q{n} == $past(w{n})); "
                     f"c{n}_: assert property (@(posedge clk) c{n} == w{n}); "
                     f"i{n}_: assert property (@(posedge clk) w{n} == 0 || k{n}[{text}]); "
                     f"k{n}_: assert property (@(posedge clk) k{n}[{text}]);")
        expected[f"k{n}_"] = outside
    design = "\n".join(["module m(input logic clk, input logic [2:0] x, input logic [1:0] y);",
                        "localparam logic signed [3:0] DIV = -2;", *source, *goals, "endmodule"])
    for goal in test(exe, design, 1, depth=3)["properties"]:
        failed = expected.get(goal["id"], False)
        check(goal["status"] == ("FAILED" if failed else "BOUNDED_SAFE")
              and ("unknown_reads" in goal) == failed, (goal["id"], goal["status"], goal))


def directed(exe):
    head = ("module m(input logic clk, a, input logic [2:0] i, input logic [7:0] d); "
            "logic [7:0] q = 0; ")

    def goals(body, code=0, depth=3, options=()):
        data = test(exe, head + body + " endmodule", code, options, depth=depth)
        return {p["id"]: p for p in data["properties"]}

    # No value is unknown where the form of the index shows that it fits.
    fits = ["i", "i[1:0] * 2", "{i[1:0], 1'b1}", "i / 2 + 4", "i % 4", "7 - i", "(a ? 3 : i[1:0])",
            "i ^ 3'd5", "$past(i)", "(i & 6) + a", "32'(i)", "64'(i)", "i[2:1] << 1", "i >> 1"]
    body = "always_ff @(posedge clk) q <= d; " + " ".join(
        f"c{n}: cover property (@(posedge clk) 1 ##1 q[{text}]);" for n, text in enumerate(fits))
    check(not any("unknown_reads" in p for p in goals(body).values()), "indices that fit")
    beyond = ["i + 1", "i - 1", "i * 2", "8 - i", "$signed(i)", "{i, a}", "(a ? 8 : i)",
              "64'(i) + 1", "i ^ 9"]
    body = "always_ff @(posedge clk) q <= d; " + " ".join(
        f"c{n}: cover property (@(posedge clk) 1 ##1 (q == 0 && q[{text}]));"
        for n, text in enumerate(beyond))
    for goal in goals(body).values():
        check(goal["status"] == "COVERED"
              and goal["unknown_reads"] == [{"memory": "q", "sample": 1}], goal)
    # An index that is always too high reads unknown values and writes nothing.
    data = goals("logic [7:0] mem [2] = '{default: 0}; wire [7:0] mem_0 = mem[0], mem_1 = mem[1]; "
                 "always_ff @(posedge clk) begin q[i + 8] <= 1; "
                 "q[i + 8 +: 2] <= 3; mem[i + 2] <= 1; mem[0] <= mem[1]; mem[1] <= mem[0]; end "
                 "always_ff @(posedge clk) if (0) q <= d; keep: assert property (@(posedge clk) "
                 "q == 0 && mem_0 == 0 && mem_1 == 0); "
                 "r: cover property (@(posedge clk) q[i + 8]); "
                 "m: cover property (@(posedge clk) mem[i + 2] == 5);")
    check(data["keep"]["status"] == "BOUNDED_SAFE" and [data[n].get("unknown_reads") for n in "rm"]
          == [[{"memory": n, "sample": 0}] for n in ("q", "mem")], data)
    # The same analysis holds for memories, whose words were compared one by one before.
    body = ("logic [7:0] mem [6]; always_ff @(posedge clk) begin mem[i % 6] <= d; q <= mem[i[1:0] "
            "+ 2]; end c: cover property (@(posedge clk) 1 ##1 q == 7);")
    check("unknown_reads" not in goals(body)["c"], "memory")
    # Proofs with a byte that moves, and with a write that can miss.
    rows = [("always_ff @(posedge clk) begin q <= 0; q[i[0] * 4 +: 4] <= d[3:0]; end",
             "q[3:0] == 0 || q[7:4] == 0", True),
            ("always_ff @(posedge clk) begin q <= 0; q[i + 6 +: 4] <= 4'hf; end",
             "q[5:0] == 0", True),
            ("always_ff @(posedge clk) begin q <= 0; q[i + 6 +: 4] <= 4'hf; end",
             "q[6] <= q[7]", True),
            ("always_ff @(posedge clk) begin q <= 0; q[i + 6 -: 4] <= 4'hf; end",
             "q[7] || !q[6]", False)]
    for logic, claim, holds in rows:
        # A step from any state shows the failure but does not confirm it.
        for options, missed in ((["--k-induct", "p", "m", "1"], 4),
                                (["--find-invariant", "p", "m"], 1)):
            with tempfile.TemporaryDirectory() as tmp:
                sv = Path(tmp) / "design.sv"
                sv.write_text(f"{head}{logic} p: assert property (@(posedge clk) {claim}); "
                              "endmodule")
                r = subprocess.run([exe, *options, sv, Path(tmp) / "out"], capture_output=True,
                                   text=True, timeout=60)
                check(r.returncode == (0 if holds else missed), (logic, claim, options, r))
    # A reset from a register that only one selected bit can set. The other bits have the
    # other value, so the pulse of the reset is not certain.
    test(exe, """module m(input logic clk, d, input logic [1:0] i);
      logic [3:0] r = 4'b1111; logic q = 0;
      always_ff @(posedge clk) begin r[i +: 2] <= 2'b01; r[0] <= 1; end
      always_ff @(posedge clk or negedge r[0]) if (!r[0]) q <= 0; else q <= d;
      p: assert property (@(posedge clk) d |=> q);
    endmodule""", REJECTED, message="two assignments at one edge could pulse the asynchronous "
                                    "reset from r")


def rejected(exe):
    def fails(body, message):
        test(exe, "module m(input logic clk, a, input logic [2:0] i, input logic [3:0] d); "
                  f"logic [3:0] q = 0; {body} p: assert property (@(posedge clk) a); endmodule",
             REJECTED, message=message)
    # Only the type of the index decides.
    outside = "selection outside declared range"
    fails("logic [11:8] r = 0; always_ff @(posedge clk) begin q <= {4{r[i]}}; r <= d; end",
          outside)
    fails("logic [11:8] r = 0; always_ff @(posedge clk) begin q <= d; r[i] <= a; end", outside)
    fails("logic [11:8] r = 0; always_ff @(posedge clk) begin q <= d; r[i -: 2] <= 0; end",
          outside)
    fails("always_ff @(posedge clk) {q[i], q[0]} <= d[1:0]; always_ff @(posedge clk) "
          "q[1] <= a;", "a concatenation may assign one bit twice: q")
    fails("always_ff @(posedge clk) q[i[0]] <= a; always_ff @(posedge clk) q[3:1] <= d;",
          "multiple drivers for q")
    fails("always_ff @(posedge clk) q[i[0] +: 2] <= d[1:0]; always_ff @(posedge clk) "
          "q[3:2] <= d;", "multiple drivers for q")
    fails("logic [3:0] w; always_comb w[i] = a; always_ff @(posedge clk) q <= w;",
          "incomplete combinational assignment to w")
    fails("logic [3:0] w; always_comb begin w = 0; {w[i], w[0]} = d[1:0]; end "
          "always_ff @(posedge clk) q <= w;", "a concatenation may assign one bit twice: w")
    # The port of a child and the signal of its parent are one signal.
    test(exe, """module sub(input logic [2:0] d, output logic [1:0] n, output logic [3:0] w);
      always_comb begin w = 0; n = 0; {n, w[m.k]} = d; end
    endmodule
    module m(input logic clk, input logic [2:0] d); logic [1:0] k; logic [3:0] w;
      sub u(d, k, w); p: assert property (@(posedge clk) w == w); endmodule""", REJECTED,
         message="a concatenation cannot assign what an index in it reads")
    # Nothing says whether an index is read before or after the other parts change.
    reads = "a concatenation cannot assign what an index in it reads"
    head = "logic [3:0] w; logic [1:0] n; "
    tail = " always_ff @(posedge clk) q <= w;"
    fails(head + "always_comb begin w = 0; n = 0; {n, w[n]} = d[2:0]; end" + tail, reads)
    fails(head + "always_comb begin w = 0; n = 0; {n[1], w[n[0] +: 2], n[0]} = d; end" + tail, reads)
    fails(head + "always_comb begin logic [1:0] k; w = 0; k = 0; {k, w[k]} = d[2:0]; n = k; end"
          + tail, reads)
    fails(head + "function int f(input logic v); return v; endfunction "
          "always_comb begin w = 0; n = 0; {n, w[f(a)]} = d[2:0]; end" + tail, reads)
    fails("always_ff @(posedge clk) if (q[i]) q <= d; r: assert property (@(posedge clk) "
          "disable iff (q[i]) a);", "disable iff cannot read with an index that may lie outside")


def joined(exe, rng):
    """An index in a concatenation on the left gives the same as single assignments, whose order
    must not matter because no index reads what one of them assigns."""
    names = rng.sample(["a", "b", "c", "s"], rng.randint(2, 4))
    parts, offset = [], 0
    for name in names:
        kind = rng.choice(["whole", "bit", "bit", "part", "up", "down"])
        index = rng.choice(["x", "y", "x - 1", "y * 2", "x ^ y", "k", "4'(x) + {y, 1'b0}"])
        width = {"whole": 8, "bit": 1, "part": 3}.get(kind) or rng.randint(1, 4)
        parts.append((name, {"whole": "", "bit": f"[{index}]", "part": "[6:4]",
                             "up": f"[{index} +: {width}]", "down": f"[{index} -: {width}]"}[kind],
                      width))
    total = sum(width for _, _, width in parts)
    first = [f"{name}# = 8'd{rng.randrange(256)};" for name in names]
    value = f"{total}'({{4{{x, y, x ^ 3'd{rng.randrange(8)}, y}}}} >> {rng.randrange(8)})"
    whole = f"{{{', '.join(f'{name}{place}' for name, place, _ in parts)}}} = {value};"
    single = []
    for name, place, width in reversed(parts):
        single.append(f"{name}_{place} = t[{offset} +: {width}];")
        offset += width
    rng.shuffle(single)
    condition = rng.choice(["", "if (y[0]) "])
    # The other signals can take part in an index.
    other = rng.choice(["x", "{x[0], y}"])
    test(exe, f"""module m(input logic clk, input logic [2:0] x, input logic [1:0] y);
  wire [2:0] k = {other};
  logic [7:0] {', '.join(names + [name + '_' for name in names])}; logic [{total - 1}:0] t;
  always_comb begin {' '.join(first).replace('#', '')} {condition}{whole} end
  always_comb begin t = {value}; {' '.join(first).replace('#', '_')}
    {condition}begin {' '.join(single)} end end
  p: assert property (@(posedge clk) {' && '.join(f'{n} == {n}_' for n in names)});
endmodule""", depth=2)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to run the designs")
    args = parser.parse_args()
    exe, rng = args.exe.resolve(), random.Random(args.seed)
    fixed(exe)
    directed(exe)
    rejected(exe)
    unknown = refused = 0
    for _ in range(args.count):
        bounds(exe, rng)
        joined(exe, rng)
        some, none = generated(exe, rng, args.sim)
        unknown, refused = unknown + some, refused + none
    print(f"{args.count} designs with selections, as many with concatenations and "
          f"{8 * args.count} indices checked for every input, {unknown} covers of unknown bits, {refused} designs rejected")


if __name__ == "__main__":
    main()
