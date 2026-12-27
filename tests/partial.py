# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Assign parts of combinational vectors and compare every input with an interpreter.

Assignments also write to concatenations, and outputs of child instances connect to such
parts, possibly with another width or sign. The interpreter runs the statements on lists of
bits, where None is a bit without a value. It shares no code with the checker. With --sim
the same designs also run in kirimasim, with the inputs in random order.
"""
import argparse
import random
import re
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from random_diff import check
from vector_diff import Word

OPS = {"^": lambda a, b: a ^ b, "&": lambda a, b: a & b, "|": lambda a, b: a | b,
       "+": lambda a, b: a + b, "-": lambda a, b: a - b}


RELAY = """module relay #(parameter int W = 1)
  (input logic [W-1:0] d, output logic [W-1:0] q, output logic signed [W-1:0] s,
   output wire [W-1:0] n);
  assign {n, q} = {~d, d};
  always_comb s = d;
endmodule
"""


def bits(number, width):
    return [number >> i & 1 for i in range(width)]


def number(word):
    check(None not in word, "the interpreter read a bit without a value")
    return sum(bit << i for i, bit in enumerate(word))


class Design:
    def __init__(self, rng):
        self.rng = rng
        self.words = {name: Word(width, False, rng.randint(-2, 2), rng.choice([-1, 1]))
                      for name, width in [("x", 3), ("y", 2)]}
        self.words |= {f"t{n}": Word(rng.randint(2, 7), False, rng.choice([0, 0, -2, 1]),
                                     rng.choice([-1, 1])) for n in range(rng.randint(2, 4))}
        self.targets = [name for name in self.words if name[0] == "t"]
        # Bits that a process may read: those of the inputs and of all earlier processes.
        self.ready = {name: set(range(word.width)) if name in "xy" else set()
                      for name, word in self.words.items()}
        self.own = {}
        self.processes = []
        self.children = 0
        self.continuous = set(self.targets)
        self.drive()

    def drive(self):
        """Give each group of bits to one process, in a random order."""
        rng, jobs = self.rng, []
        blocks = [{} for _ in range(rng.randint(1, 2))]
        for name in self.targets:
            width = self.words[name].width
            cuts = sorted(rng.sample(range(1, width), rng.randint(0, min(3, width - 1))))
            groups = list(zip([0, *cuts], [*cuts, width]))
            in_block = rng.choice(blocks)
            whole = rng.random() < 0.4
            for low, high in groups:
                if whole or rng.random() < 0.4:
                    in_block.setdefault(name, set()).update(range(low, high))
                    self.continuous.discard(name)
                else:
                    jobs.append((name, low, high))
        blocks = [block for block in blocks if block]
        self.single = len(blocks) == 1
        jobs += blocks
        rng.shuffle(jobs)
        while jobs:
            job = jobs.pop()
            if isinstance(job, dict):
                self.block(job)
                for name, owned in job.items():
                    self.ready[name] |= owned
                continue
            pieces = [job]
            while jobs and isinstance(jobs[-1], tuple) and rng.random() < 0.4:
                pieces.append(jobs.pop())
            self.processes.append(self.child(pieces) if rng.random() < 0.4 else
                                  self.assign(pieces, "assign "))
            for name, low, high in pieces:
                self.ready[name] |= set(range(low, high))

    def part(self, name, low, high):
        word = self.words[name]
        if low == 0 and high == word.width:
            return name
        if high - low == 1:
            return f"{name}[{word.index(low)}]"
        if self.rng.random() < 0.3:
            # The base is the smallest index for +: and the largest for -:.
            ends = sorted((word.index(low), word.index(high - 1)))
            return self.rng.choice([f"{name}[{ends[0]} +: {high - low}]",
                                    f"{name}[{ends[1]} -: {high - low}]"])
        return f"{name}[{word.index(high - 1)}:{word.index(low)}]"

    def readable(self, name):
        """Groups that one expression may read: the bits of this block or the others."""
        own = self.own.get(name, set())
        return own & self.ready[name], self.ready[name] - own

    def leaf(self, width):
        rng = self.rng
        choices = [(name, low) for name, word in self.words.items() for group in self.readable(name)
                   for low in range(word.width - width + 1)
                   if set(range(low, low + width)) <= group]
        if not choices or rng.random() < 0.1:
            value = rng.getrandbits(width)
            return f"{width}'d{value}", lambda env: value
        name, low = rng.choice(choices)
        return self.part(name, low, low + width), lambda env: number(env[name][low:low + width])

    def index(self, name):
        """A selector for which every value is an index of the vector."""
        word = self.words[name]
        ends = sorted((word.index(0), word.index(word.width - 1)))
        widths = [w for w in (1, 2) if ends[0] <= 0 and ends[1] >= (1 << w) - 1]
        if not widths:
            return None
        text, fn = self.leaf(self.rng.choice(widths))
        return text, lambda env: (fn(env) - word.right) * word.direction

    def expr(self, width, depth=2):
        rng, r = self.rng, self.rng.random()
        if width == 1 and r < 0.25:
            full = [name for name, word in self.words.items()
                    if set(range(word.width)) in self.readable(name)]
            name = rng.choice(full)
            if selector := self.index(name):
                text, fn = selector
                return f"{name}[{text}]", lambda env: number([env[name][fn(env)]])
        if depth == 0 or r < 0.3:
            return self.leaf(width)
        if width > 1 and r < 0.45:
            low = rng.randint(1, width - 1)
            (a, f), (b, g) = self.expr(width - low, depth - 1), self.expr(low, depth - 1)
            return f"{{{a}, {b}}}", lambda env: f(env) << low | g(env)
        (a, f), (b, g) = self.expr(width, depth - 1), self.expr(width, depth - 1)
        if r < 0.55:
            c, h = self.expr(1, 0)
            return f"({c} ? {a} : {b})", lambda env: f(env) if h(env) else g(env)
        op = rng.choice(list(OPS))
        return f"({a} {op} {b})", lambda env: OPS[op](f(env), g(env)) % (1 << width)

    def target(self, pieces):
        """A signal, a part of it or a concatenation, which may contain another one."""
        parts = [self.part(*piece) for piece in pieces]
        if len(parts) > 2 and self.rng.random() < 0.5:
            parts[:2] = [f"{{{parts[0]}, {parts[1]}}}"]
        text = parts[0] if len(pieces) == 1 else f"{{{', '.join(parts)}}}"

        def write(env, value):
            for name, low, high in reversed(pieces):
                env[name][low:high] = bits(value, high - low)
                value >>= high - low
        return text, sum(high - low for _, low, high in pieces), write

    def assign(self, pieces, prefix=""):
        where, width, write = self.target(pieces)
        text, fn = self.expr(width)
        return f"{prefix}{where} = {text};", lambda env: write(env, fn(env))

    def child(self, pieces):
        """Connect one output of a child. The others stay open."""
        rng = self.rng
        where, width, write = self.target(pieces)
        inner = max(1, width + rng.choice([0, 0, 0, -1, 1, 2]))
        text, fn = self.expr(inner)
        port = rng.choice("qsn")
        others = [rng.choice(["", f", .{name}()"]) for name in "qsn" if name != port]
        self.children += 1

        def run(env):
            value = fn(env)
            if port == "n":
                value ^= (1 << inner) - 1
            if port == "s" and value >> (inner - 1):
                value -= 1 << inner
            write(env, value)
        return (f"relay #({inner}) u{self.children}(.d({text}), .{port}({where})"
                f"{''.join(others)});", run)

    def block(self, owned):
        rng = self.rng
        self.own = owned
        self.block_targets = [name for name, group in owned.items() for _ in group]
        first = self.fill()
        for name, group in owned.items():
            self.ready[name] |= group
        body = [first] + [self.statement(2) for _ in range(rng.randint(1, 4))]
        text = "\n    ".join(t for t, _ in body)
        # always @* runs only after a change, so it needs a signal that changes. A simulator
        # may also run it when another bit of a vector changes. Two such blocks can wake each
        # other forever with values that they assign and then replace.
        star = self.single and rng.random() < 0.5 and re.search(r"\b[xy]\b", text)
        kind = "always @*" if star else "always_comb"
        self.processes.append((f"{kind} begin\n    {text}\n  end", self.sequence(body)))
        for name, group in owned.items():
            self.ready[name] -= group
        self.own = {}

    @staticmethod
    def sequence(body):
        def run(env):
            for _, fn in body:
                fn(env)
        return run

    def join(self, body):
        return "begin " + " ".join(t for t, _ in body) + " end", self.sequence(body)

    def fill(self, branch=True):
        """Assign every bit of the block once, in random pieces or on both paths."""
        rng = self.rng
        if branch and rng.random() < 0.3:
            c, f = self.expr(1, 1)
            (a, yes), (b, no) = self.fill(False), self.fill(False)
            return f"if ({c}) {a} else {b}", lambda env: (yes if f(env) else no)(env)
        pieces = []
        for name, group in self.own.items():
            run = []
            for bit in sorted(group):
                if run and (bit != run[-1] + 1 or rng.random() < 0.3):
                    pieces.append((name, run[0], run[-1] + 1))
                    run = []
                run.append(bit)
            pieces.append((name, run[0], run[-1] + 1))
        rng.shuffle(pieces)
        before = {name: set(self.ready[name]) for name in self.own}
        body = []
        while pieces:
            group = [pieces.pop() for _ in range(rng.choice([1, 1, 2, 3])) if pieces]
            body.append(self.assign(group))
            # Later pieces may read the bits that already have a value.
            for name, low, high in group:
                self.ready[name] |= set(range(low, high))
        self.ready |= before
        return self.join(body)

    def statement(self, depth):
        rng, r = self.rng, self.rng.random()
        if depth and r < 0.3:
            c, f = self.expr(1, 1)
            yes = self.join([self.statement(depth - 1) for _ in range(rng.randint(1, 2))])
            if rng.random() < 0.5:
                return f"if ({c}) {yes[0]}", lambda env: yes[1](env) if f(env) else None
            no = self.statement(depth - 1)
            return f"if ({c}) {yes[0]} else {no[0]}", lambda env: (yes if f(env) else no)[1](env)
        if depth and r < 0.45:
            c, f = self.expr(2, 1)
            items = [(rng.sample(range(4), rng.randint(1, 2)), self.statement(depth - 1))
                     for _ in range(rng.randint(1, 3))]
            default = self.statement(depth - 1) if rng.random() < 0.5 else ("", lambda env: None)
            text = " ".join(f"{', '.join(f'''2'd{v}''' for v in values)}: {s}"
                            for values, (s, _) in items)
            if default[0]:
                text += f" default: {default[0]}"

            def run(env):
                value = f(env)
                next((fn for values, (_, fn) in items if value in values), default[1])(env)
            return f"case ({c}) {text} endcase", run
        name = rng.choice(self.block_targets)
        word = self.words[name]
        if len(self.own[name]) == word.width:
            if r < 0.65 and (selector := self.index(name)):
                (where, at), (text, fn) = selector, self.expr(1, 1)

                def write(env):
                    value, position = fn(env), at(env)
                    env[name][position] = value
                return f"{name}[{where}] = {text};", write
            if r < 0.8:
                return self.loop(name)
        low = rng.choice(sorted(self.own[name]))
        high = low + 1
        while high in self.own[name] and rng.random() < 0.5:
            high += 1
        pieces = [(name, low, high)]
        others = [other for other in self.own if other != name]
        if others and rng.random() < 0.3:
            other = rng.choice(others)
            bit = rng.choice(sorted(self.own[other]))
            pieces.insert(rng.randint(0, 1), (other, bit, bit + 1))
        return self.assign(pieces)

    def loop(self, name):
        """Pass a value from bit to bit, up or down."""
        rng, word = self.rng, self.words[name]
        ends = sorted((word.index(0), word.index(word.width - 1)))
        up = rng.random() < 0.5
        text, fn = self.expr(1, 1)
        op = rng.choice("^&|")
        indices = range(ends[0] + 1, ends[1] + 1) if up else range(ends[1] - 1, ends[0] - 1, -1)
        head = (f"for (int i = {indices[0]}; i <= {ends[1]}; i++)" if up else
                f"for (int i = {indices[0]}; i >= {ends[0]}; i--)")

        def run(env):
            for i in indices:
                near = i - 1 if up else i + 1
                before, at = ((j - word.right) * word.direction for j in (near, i))
                env[name][at] = OPS[op](env[name][before], fn(env))
        return f"{head} {name}[i] = {name}[i {'-' if up else '+'} 1] {op} {text};", run

    def evaluate(self, x, y):
        env = {name: [None] * word.width for name, word in self.words.items()}
        env["x"], env["y"] = bits(x, 3), bits(y, 2)
        for _, run in self.processes:
            run(env)
        return number([bit for name in reversed(self.targets) for bit in env[name]])

    def constant(self, name, bit):
        """The value of a bit that gets a constant, or "?" if a condition could choose one."""
        for text, run in self.processes:
            left, _, right = text.partition(" = ")
            if not re.fullmatch(rf"assign {name}(\[.*\])?", left):
                continue
            if re.search(r"\b[txy]", right):
                if "?" in right:
                    return "?"
                continue
            env = {name: [None] * self.words[name].width}
            run(env)
            if env[name][bit] is not None:
                return env[name][bit]
        return None

    def source(self, processes=None):
        width = sum(self.words[name].width for name in self.targets)
        x = self.words["x"].declaration()
        lines = [f"{RELAY if self.children else ''}module m(input logic clk, input {x} x,",
                 f"         input {self.words['y'].declaration()} y,",
                 f"         output logic [{width - 1}:0] all);"]
        for name in self.targets:
            kind = self.rng.choice(["logic", "wire"]) if name in self.continuous else "logic"
            lines.append(f"  {self.words[name].declaration().replace('logic', kind)} {name};")
        texts = [text for text, _ in self.processes] if processes is None else processes
        texts = texts + [f"assign all = {{{', '.join(self.targets)}}};"]
        self.rng.shuffle(texts)
        return "\n".join(lines + ["  " + text for text in texts]), width


def generated(exe, rng, sim):
    design = Design(rng)
    source, width = design.source()
    table = {(x, y): design.evaluate(x, y) for x in range(8) for y in range(4)}
    checks = [f"  p{x}_{y}: assert property (@(posedge clk) x == 3'd{x} && y == 2'd{y} "
              f"|-> all == {width}'d{value});" for (x, y), value in table.items()]
    (x, y), value = rng.choice(list(table.items()))
    wrong = value ^ 1 << rng.randrange(width)
    checks.append(f"  bad: assert property (@(posedge clk) x == 3'd{x} && y == 2'd{y} "
                  f"|-> all == {width}'d{wrong});")
    report = test(exe, "\n".join([source, *checks, "endmodule"]), 1)
    status = {p["id"]: p["status"] for p in report["properties"]}
    check(status.pop("bad") == "FAILED" and len(status) == 32 and
          set(status.values()) == {"BOUNDED_SAFE"}, (source, status, table))
    check(set(report["signals"]) == {"x", "y"}, report["signals"])
    # Leave a process out, or drive one bit twice.
    texts = [text for text, _ in design.processes]
    gone = rng.randrange(len(texts))
    name = rng.choice(design.targets)
    word = design.words[name]
    bit = rng.randrange(word.width)
    extra = f"assign {name}[{word.index(bit)}] = 1'b0;"
    goal = "  p: assert property (@(posedge clk) all == all);"
    test(exe, "\n".join([design.source(texts[:gone] + texts[gone + 1:])[0], goal, "endmodule"]), 2)
    twice, same = design.source(texts + [extra])[0], design.constant(name, bit)
    if same == 0:
        # The same constant again changes nothing.
        REPEATED.append(twice)
        report = test(exe, "\n".join([twice, *checks[:-1], "endmodule"]), 0)
        check(len(report["properties"]) == 32, (twice, report))
    elif same != "?":
        test(exe, "\n".join([twice, goal, "endmodule"]), 2)
    if sim:
        simulate(sim, rng, source, width, table)
    return len(design.processes)


# Designs in which an added driver repeats a constant.
REPEATED = []
# Designs with a form that the simulator does not have yet.
SKIPPED = []


def simulate(sim, rng, source, width, table, registers=None):
    """Compare the outputs, and perhaps also the registers after a clock edge."""
    rows = rng.sample(list(table), len(table))
    edge = ' clk = 1; #1 $display("REG %b", dut.all_q); clk = 0;' if registers else ""
    steps = "\n".join(f"    x = 3'd{x}; y = 2'd{y}; #1 $display(\"ROW %b\", all);{edge}"
                      for x, y in rows)
    bench = f"""
module tb;
  logic clk = 0;
  logic [2:0] x;
  logic [1:0] y;
  logic [{width - 1}:0] all;
  m dut(.clk(clk), .x(x), .y(y), .all(all));
  initial begin
{steps}
    $finish;
  end
endmodule
"""
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "tb.sv").write_text(source + "\nendmodule\n" + bench)
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb", "tb.sv"],
                           cwd=tmp, capture_output=True, text=True, timeout=60)
        if r.returncode and "(not implemented yet)" in r.stdout + r.stderr:
            SKIPPED.append(source)
            check(len(SKIPPED) < 5, SKIPPED)
            return
        got = re.findall(r"ROW ([01xz]+)", r.stdout)
        # A value may be given as text if some of its bits are X.
        wanted = [v if isinstance(v, str) else f"{v:0{width}b}" for v in map(table.get, rows)]
        check(r.returncode == 0 and got == wanted, (source, r, got, wanted))
        if registers:
            got, wanted = re.findall(r"REG ([01xz]+)", r.stdout), [registers[row] for row in rows]
            check(got == wanted, (source, r, got, wanted))


ADDER = """module m(input logic clk, input logic [3:0] a, b, input logic ci);
  wire [4:0] c;
  logic [3:0] s;
  assign c[0] = ci;
  for (genvar i = 0; i < 4; i++) begin : g
    assign s[i] = a[i] ^ b[i] ^ c[i];
    assign c[i + 1] = a[i] & b[i] | c[i] & (a[i] | b[i]);
  end
  p: assert property (@(posedge clk) {c[4], s} == 5'(a) + 5'(b) + 5'(ci));
endmodule"""
CHILD = """module child(input logic [1:0] d, output logic [3:0] q);
  assign q[1:0] = d;
  always_comb begin q[3:2] = 2'b00; q[2] = d[0]; end
endmodule
module m(input logic clk, input logic [1:0] x);
  wire [3:0] w, v;
  wire [1:0] n;
  assign n[1] = w[0];
  assign n[0] = w[1];
  child one(.d(x), .q(w));
  child two(.d(n), .q(v));
  p: assert property (@(posedge clk) w == {1'b0, x[0], x} && v == {1'b0, x[1], x[0], x[1]});
endmodule"""


def accepted(exe):
    def safe(body, claim, ports="input logic a, b"):
        test(exe, f"module m(input logic clk, {ports}); {body} "
                  f"p: assert property (@(posedge clk) {claim}); endmodule")

    # The forms from issue 14.
    vector = "logic [7:0] q; "
    safe(vector + "always_comb begin q = 8'h00; q[0] = a; end", "q == {7'd0, a}")
    safe(vector + "always_comb begin q = 8'h00; q[3:0] = {4{a}}; end", "q == {4'd0, {4{a}}}")
    safe(vector + "always_comb begin q = 8'h00; if (a) q[0] = 1'b1; end", "q == {7'd0, a}")
    safe(vector + "assign q[7:1] = 7'h00; assign q[0] = a;", "q == {7'd0, a}")
    test(exe, ADDER)
    test(exe, CHILD)
    # No assignment to the whole vector is needed if every path assigns each bit.
    safe("logic [1:0] q; always_comb begin if (a) q[0] = b; else q[0] = 1'b1; q[1] = q[0]; end",
         "q == {2{b || !a}}")
    # One block reads a bit of the same vector that another process drives.
    safe("logic [1:0] q; assign q[0] = a; always_comb q[1] = q[0] ^ b;", "q == {a ^ b, a}")
    # One block does it even for its own results, through a wire.
    safe("logic [1:0] q; wire w = q[0]; always_comb begin q[0] = a; q[1] = w ^ b; end",
         "q == {a ^ b, a}")
    # The parts have no sign, the vector has one.
    safe("logic signed [2:0] q; logic signed [4:0] r; assign q[2] = a; assign q[1:0] = {b, b}; "
         "assign r = q;", "(q < 0) == a && r == {{3{a}}, b, b}")
    safe("logic signed [2:0] q; logic signed [4:0] r; "
         "always_comb begin q[2:0] = {a, b, b}; r = q; end", "(q < 0) == a && r == {{3{a}}, b, b}")
    safe("logic signed [2:0] q; logic n; always_comb begin q[2:0] = {a, b, b}; n = q < 3'sd0; end",
         "n == a")
    # A reset and a disable condition behind one bit of a vector with several drivers.
    register = ("wire [1:0] r; assign r[1] = b; assign r[0] = a; logic [1:0] n = 0; "
                "always_ff @(posedge clk or posedge {0}) if ({0}) n <= 0; else n <= n + 1; ")
    safe(register.format("r[0]"), "!a || n == 0")
    safe(register.format("r[0]") + "d: assert property (@(posedge clk) disable iff (r[0]) "
         "1'b1 |=> n == $past(n) + 2'd1);", "1'b1")
    # Many bits, each assigned in a loop after a default.
    safe("logic [1023:0] q; always_comb begin q = '0; for (int i = 1; i < 1024; i++) "
         "q[i] = q[i - 1] ^ a; end", "q[1] == a && !q[1022] && q[1023] == a")


def concatenations(exe):
    ports = "input logic clk, input logic [2:0] x, input logic [1:0] y"

    def safe(body, claim, code=0):
        test(exe, f"module m({ports}); {body} "
                  f"p: assert property (@(posedge clk) {claim}); endmodule", code)

    adder = "logic c; logic [2:0] s; {} {{c, s}} = x + 3'(y); "
    for kind in ("assign", "always_comb"):
        safe(adder.format(kind), "{1'b0, x} + 4'(y) == {c, s}")
        safe(adder.format(kind), "{1'b0, x} + 4'(y) == {1'b0, s}", 1)
    # The right-hand side is read before any part is written.
    safe("logic [1:0] a, b; always_comb begin a = x[1:0]; b = y; {a, b} = {b, a}; end",
         "a == y && b == x[1:0]")
    # Every part has its own operands, also across the borders of the right-hand side.
    safe("wire [1:0] a; wire b, c; assign {b, a, c} = {a[0], x[0], c, x[1]};",
         "a == {x[0], x[1]} && b == x[1] && c == x[1]")
    safe("logic [2:0] a; logic [1:0] b; always_comb begin {a, b} = {y, x}; {b, a} = {a, b}; end",
         "{b, a} == {y, x}")
    safe("logic [2:0] a; logic [1:0] b; logic c; assign {a, c, b} = {2{y, x[0]}};",
         "a == {y, x[0]} && c == y[1] && b == {y[0], x[0]}")
    # Signs count on the right only. A part has no sign.
    safe("logic signed [1:0] a; logic signed [2:0] b; logic signed [3:0] r; "
         "assign {a, b} = $signed(x); assign r = a;", "b == $signed(x) && r == {4{x[2]}}")
    registers = ("logic [1:0] a [0:1]; logic [3:0] n = 0; always_ff @(posedge clk) "
                 "begin {a[1], n[y], a[0]} <= {y, x}; if (x[2]) {n, a[x[0]]} <= 6'd9; end ")
    safe(registers + "q: assert property (@(posedge clk) !x[2] |=> "
         "{a[1], a[0]} == {$past(y), $past(x[1:0])} && n[$past(y)] == $past(x[2])); "
         "r: assert property (@(posedge clk) x[2] && !x[0] |=> "
         "{a[1], n, a[0]} == {$past(y), 4'd2, 2'd1});", "1'b1")
    safe(registers, "n != 4'd2", 1)
    # Reset values from a concatenation.
    test(exe, """module m(input logic clk, rst, d); logic c; logic [1:0] q;
      always_ff @(posedge clk or posedge rst) if (rst) {c, q} <= 3'b101; else {c, q} <= {q, d};
      p: assert property (@(posedge clk) rst |-> c && q == 2'd1);
      n: assert property (@(posedge clk) disable iff (rst) 1'b1 |=> {c, q} == $past({q, d}));
    endmodule""")
    for body in ("{a, a} <= x[1:0];", "{n[y], n[2]} <= x[1:0];", "{n[y], n[x[1:0]]} <= x[1:0];",
                 "{w[y[0]], w[1]} <= {x, 1'b0};", "{n, n[0]} <= {x, y};"):
        safe("logic a; logic [3:0] n; logic [1:0] w [0:1]; always_ff @(posedge clk) begin "
             "a <= 0; n <= 0; w[0] <= 0; w[1] <= 0; " + body + " end", "x == x", 2)


def rejected(exe):
    def fails(body, message, ports="input logic a, input logic [1:0] x"):
        source = (f"module m(input logic clk, {ports}); {body} "
                  "p: assert property (@(posedge clk) a == a); endmodule")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "m.sv").write_text(source)
            r = subprocess.run([exe, "m", "3", "m.sv", "out"], cwd=tmp, capture_output=True,
                               text=True, timeout=20)
            check(r.returncode == 2 and not (Path(tmp) / "out").exists() and message in r.stderr,
                  (source, message, r))

    vector = "logic [3:0] q; "
    both = "combinational and clocked logic assign the same bits of q"
    open = "undriven signal: q[3"
    seen = " seen: cover property (@(posedge clk) r);"
    several = "multiple combinational drivers for q"
    early = "read before blocking assignment: q"
    incomplete = "incomplete combinational assignment to q"
    fails(vector + "assign q[0] = a; wire r = q[1];" + seen, open + ":1], needed by property seen")
    fails("wire [3:0] q; assign q[3:1] = 3'd0; wire r = ^q;" + seen, "undriven signal: q[0]")
    fails(vector + "always_comb q[2:0] = 3'd0; wire r = q[x];" + seen, open + "]")
    fails(vector + "assign q[2:0] = 3'd0; assign q[3] = q[3];", "combinational cycle through q[3]")
    fails(vector + "assign q[1:0] = x; always_ff @(posedge clk) q[3:1] <= 3'd0;", both)
    fails(vector + "assign q[1:0] = x; always_ff @(posedge clk) q[x] <= a;", both)
    fails("logic [3:0] q = 4'd0; assign q[3:1] = 3'd0; assign q[0] = a;", "uninitialized")
    fails("wire [3:0] q = 4'd0; assign q[0] = a;", several)
    fails("wire [3:0] q; assign q[3:1] = 3'd0; assign q[1:0] = x;", several)
    # An index that is not constant can write every bit.
    fails(vector + "always_comb begin q[2:0] = 3'd0; q[x] = a; end", incomplete)
    fails(vector + "assign q[0] = a; always_comb begin q[3:1] = 3'd0; q[x] = a; end",
          "invalid or unsupported")
    fails(vector + "assign q[0] = a; always_comb for (int i = 1; i < 4; i++) q[i] = a;", several)
    fails(vector + "always_comb begin q[3:1] = 3'd0; if (a) q[0] = a; end", incomplete)
    fails(vector + "always_comb begin q[3:1] = 3'd0; if (x[0]) q[1] = a; else q[0] = a; end",
          incomplete)
    fails(vector + "always_comb begin q[3:1] = 3'd0; case (x) 2'd0: q[0] = a; 2'd1: q[0] = !a; "
          "endcase end", incomplete)
    fails(vector + "always_comb begin q[3:1] = {3{q[0]}}; q[0] = a; end", early)
    fails(vector + "always_comb begin q[2:0] = 3'd0; q[3] = ^q; end", early)
    fails(vector + "always_comb begin q[2:0] = 3'd0; q[3] = q[x]; end", early)
    fails(vector + "assign q[0] = a; always_comb begin q[2:1] = x; q[3] = ^q[2:0]; end",
          "read of bits inside and outside this block: q")
    # A variable index can select any bit.
    fails("wire [1:0] q; assign q[0] = q[1]; assign q[1] = q[0];", "combinational cycle through q[")
    fails("wire [1:0] q; assign q[0] = a; assign q[1] = q[a];", "combinational cycle through q[1]")
    # The parts of a concatenation have no order.
    twice = "a concatenation may assign one bit twice"
    fails(vector + "assign {q[1:0], q[2:0]} = 5'd0; assign q[3] = a;", twice)
    fails("logic [2:0] q; always_comb begin q = 3'd0; {q[1], q} = {a, 3'd0}; end", twice)
    fails(vector + "logic c; always_comb begin q = 4'd0; c = a; {c, q[c]} = {a, a}; end",
          "a concatenation cannot assign what an index in it reads")
    fails(vector + "logic c; assign {c, q[x]} = 2'd0;",
          "slang rejected source")
    fails(vector + "logic c; assign {c, q[2:0]} = 4'd0; wire r = q[3];" + seen, open + "]")
    fails(vector + "logic c; assign {c, q} = 5'd0; assign q[1] = a;", several)
    fails(vector + "logic c; always_comb {c, q[2:0]} = {q, a};", early)
    fails(vector + "logic c; assign q[3] = a; always_comb begin q[2:0] = x; c = ^q; end",
          "read of bits inside and outside this block: q")
    fails("logic q, c; always_comb {c, q} = {q, a};", early)
    fails("logic q; assign {a, q} = 2'd0;", "invalid combinational assignment target")
    fails("logic q; assign {clk, q} = 2'd0;", "expected one driver of the clock clk")
    fails("wire q, c; assign {c, q} = {q, c};", "combinational cycle")
    fails("logic [1:0] w [0:1]; always_comb w[0] = x; wire r = w[a][0];" + seen,
          "undriven signal: w[1], needed by property seen")
    fails("logic [6:4] q; always_comb begin q = 3'd0; q[x] = a; end",
          "selection outside declared range")
    # A block can give its bits values in between, so they must not cancel or reset anything.
    mixed = "logic [1:0] r; assign r[1] = 1'b0; always_comb r[0] = a; logic n = 0; "
    fails(mixed + "always_ff @(posedge clk) n <= !n; d: assume property (@(posedge clk) "
          "disable iff (r[0]) n |=> !n);", "disable iff across samples requires an OR of terms")
    fails(mixed + "always_ff @(posedge clk or posedge r[0]) if (r[0]) n <= 0; else n <= !n;",
          "cannot come from always_comb logic")
    fails(vector + "always_comb begin q[2:0] = 3'd0; q[3] ^= a; end", early)
    fails(vector + "always_comb begin q[2:0] = 3'd0; q++; end", early)
    fails("logic [2:0] q; always_comb begin q[1:0] = 2'd0; if (a) q[2:1]--; end", early)
    fails(vector + "integer i; always_comb begin q = 4'd0; for (i = 0; i < 2; i = i + 1) "
          "i[0] = 1'b1; end", "expected an uninitialized loop variable: i")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to run the same designs")
    args = parser.parse_args()
    exe, rng = args.native.resolve(), random.Random(args.seed)
    sim = args.sim.resolve(strict=True) if args.sim else None
    accepted(exe)
    concatenations(exe)
    rejected(exe)
    processes = sum(generated(exe, rng, sim) for _ in range(args.count))
    print(f"{args.count} designs with {processes} drivers of parts, all 32 inputs each, checked, "
          f"{len(REPEATED)} with a repeated constant"
          + (" and simulated" if sim else ""))


if __name__ == "__main__":
    main()
