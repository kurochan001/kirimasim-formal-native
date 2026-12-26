# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Packed structures, unions and arrays with several dimensions.

Random types nest structures, unions and arrays. The generator of selections.py reads and
writes random paths such as q.a[x][1:0] and compares them for every input. This test finds
the bits of a path from the declarations alone. It also checks the names of single bits in
invariants, assignment patterns, ports and the rejected forms.
"""
import argparse
import json
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from operators import Expressions
from random_diff import check
from selections import ENVIRONMENTS, generated, index

REJECTED = 2


def bounds(rng, size):
    end = rng.choice([0, 0, 1, rng.randint(-2, 3)])
    return (end + size - 1, end) if rng.random() < 0.6 else (end, end + size - 1)


def assigned(node, size):
    return node.text, lambda env: Expressions.resize(node, env, size) % (1 << size)


class Scalar:
    """One bit or a vector, which selections treat as an array of bits."""

    def __init__(self, rng, limit):
        self.size = rng.randint(1, min(limit, 5))
        self.range = None if self.size == 1 and rng.random() < 0.8 else bounds(rng, self.size)
        self.signed = rng.random() < 0.2
        self.element, self.count = None, self.size

    def declare(self, names, lines):
        sign = " signed" if self.signed else ""
        return f"logic{sign}" + (f" [{self.range[0]}:{self.range[1]}]" if self.range else "")

    def pattern(self, rng, ex):
        return assigned(ex.expr(1), self.size)


class Array:
    def __init__(self, rng, limit, depth):
        self.count = rng.randint(1, min(4, limit))
        self.element = kind(rng, limit // self.count, depth - 1)
        self.size = self.count * self.element.size
        self.range = bounds(rng, self.count)

    def declare(self, names, lines):
        element, self.beside = self.element.declare(names, lines), False
        own = f"[{self.range[0]}:{self.range[1]}]"
        # Write dimensions side by side or name the type of the element.
        if isinstance(self.element, Array) or isinstance(self.element, Scalar):
            if self.element.range and names.rng.random() < 0.6 and "[" in element:
                at, self.beside = element.index("["), True
                return f"{element[:at]}{own}{element[at:]}"
        return f"{names.add(element, lines)} {own}"

    def pattern(self, rng, ex):
        if rng.random() < 0.3:
            text, value = self.element.pattern(rng, ex)
            shown = rng.choice([f"'{{{self.count}{{{text}}}}}", f"'{{default: {text}}}"])
            if "default" in shown and not isinstance(self.element, Scalar):
                shown = f"'{{{self.count}{{{text}}}}}"
            return shown, lambda env: join([value(env)] * self.count, self.element.size)
        items = [self.element.pattern(rng, ex) for _ in range(self.count)]
        return ("'{" + ", ".join(text for text, _ in items) + "}",
                lambda env: join([value(env) for _, value in items], self.element.size))


class Record:
    """A structure, or a union if all members have the same size."""

    def __init__(self, rng, limit, depth):
        self.union, self.range, self.element = rng.random() < 0.25, None, None
        if self.union:
            first = kind(rng, limit, depth - 1)
            other = Scalar(rng, 1)
            other.size = other.count = first.size
            other.range = bounds(rng, first.size)
            self.members = [first, other]
            self.size = first.size
        else:
            self.members, rest = [], limit
            for _ in range(rng.randint(1, 3)):
                if rest:
                    self.members.append(kind(rng, max(1, rest // 2), depth - 1))
                    rest -= self.members[-1].size
            self.size = sum(m.size for m in self.members)

    def declare(self, names, lines):
        members = " ".join(f"{m.declare(names, lines)} m{i};" for i, m in enumerate(self.members))
        return names.add(f"{'union' if self.union else 'struct'} packed {{ {members} }}", lines)

    def offset(self, number):
        return 0 if self.union else sum(m.size for m in self.members[number + 1:])

    def pattern(self, rng, ex):
        if self.union:
            text, value = assigned(ex.expr(1), self.size)
            return f"{self.size}'({text})", value
        items = [m.pattern(rng, ex) for m in self.members]
        named = rng.random() < 0.5
        texts = [f"m{i}: {text}" if named else text for i, (text, _) in enumerate(items)]

        def value(env):
            word = 0
            for member, (_, item) in zip(self.members, items):
                word = word << member.size | item(env)
            return word
        return "'{" + ", ".join(rng.sample(texts, len(texts)) if named else texts) + "}", value


def join(values, size):
    word = 0
    for v in values:
        word = word << size | v
    return word


def kind(rng, limit, depth):
    choice = rng.random()
    if depth == 0 or limit < 2 or choice < 0.2:
        return Scalar(rng, limit)
    return Array(rng, limit, depth) if choice < 0.65 else Record(rng, limit, depth)


class Names:
    def __init__(self, rng, prefix):
        self.rng, self.prefix, self.count = rng, prefix, 0

    def add(self, text, lines):
        self.count += 1
        name = f"{self.prefix}_t{self.count}"
        lines.append(f"typedef {text} {name};")
        return name


class Structured:
    def __init__(self, rng, name):
        while True:
            self.kind = kind(rng, 20, 3)
            if not isinstance(self.kind, Scalar):
                break
        lines, self.name, self.size = [], name, self.kind.size
        self.type = self.kind.declare(Names(rng, name), lines)
        self.typedefs = " ".join(lines)
        self.start = rng.getrandbits(self.size)

    def fill(self, rng, ex):
        if rng.random() < 0.4:
            return f"{self.size}'d{self.start}", lambda env: self.start
        return self.kind.pattern(rng, ex)


class Path_:
    """A chain of members and indices. Each step maps places in the value before it."""

    def __init__(self, rng, ex, root):
        self.steps, self.text, self.width = [], "", root.size
        self.dynamic = []
        at = root
        while at and (not self.steps or rng.random() < 0.8):
            at = self.member(rng, at) if isinstance(at, Record) else self.select(rng, ex, at)

    def member(self, rng, at):
        if rng.random() < 0.1:
            # Any packed value can be read as a vector with the range [size - 1:0].
            place = rng.randrange(at.size)
            self.text += f"[{place}]"
            self.width = 1
            self.steps.append(lambda env: [place])
            return None
        number = rng.randrange(len(at.members))
        member, offset = at.members[number], at.offset(number)
        self.text += f".m{number}"
        self.width = member.size
        self.steps.append(lambda env: [offset + i for i in range(member.size)])
        return member

    def select(self, rng, ex, at):
        if at.range is None:
            return None
        left, right = at.range
        low, high = min(left, right), max(left, right)
        size = at.size // at.count
        count = 1 if rng.random() < 0.7 else rng.randint(1, at.count)
        fixed = rng.random() < 0.4
        if fixed:
            first = rng.randint(low, high - count + 1)
            chosen = [first + i for i in range(count)]
            if count == 1 and rng.random() < 0.8:
                text, single = str(first), True
            else:
                a, b = (chosen[-1], first) if left >= right else (first, chosen[-1])
                text, single = f"{a}:{b}", False

            def indices(env):
                return chosen
        else:
            node = index(rng, ex)
            form = rng.choice(["+:", "-:"])
            single = count == 1 and rng.random() < 0.8
            text = node.text if single else f"{node.text} {form} {count}"

            def indices(env):
                first = node.alone(env)
                return [first + i if single or form == "+:" else first - i for i in range(count)]
            self.dynamic.append(lambda: all(not low <= i <= high for env in ENVIRONMENTS
                                            for i in indices(env)))

        def step(env):
            places = []
            for i in sorted(indices(env), reverse=left < right):
                base = abs(i - right) * size if low <= i <= high else None
                places += [None if base is None else base + n for n in range(size)]
            return places
        self.text += f"[{text}]"
        self.width = count * size
        self.steps.append(step)
        # A part select ends the path.
        return at.element if single and at.element else None

    def places(self, env):
        places = self.steps[0](env)
        for step in self.steps[1:]:
            places = [None if p is None else places[p] for p in step(env)]
        return places

    def misses(self):
        return any(missed() for missed in self.dynamic)


def structured(rng, ex, name):
    value = Structured(rng, name)
    return value, Path_(rng, ex, value.kind)


def names(exe, rng):
    """An invariant names each bit of a register that never changes.

    The other bits change with "go", so no relation about the whole register can replace the
    names. "off" stays 0 only because of all bits that are kept."""
    v = Structured(rng, "q")
    kept = rng.getrandbits(v.size)
    if v.size == 1 or not 0 < kept < (1 << v.size) - 1:
        return 0
    head = "module m(input logic clk, input logic go);\n" + v.typedefs + "\n"
    goal = f"(q & {v.size}'d{kept}) == {v.size}'d{v.start & kept}"
    step = (f"logic off = 0; always_ff @(posedge clk) begin off <= off || !({goal}); "
            f"if (go) q <= q ^ {v.size}'d{(1 << v.size) - 1 & ~kept}; end\n")
    found = clauses(exe, f"{head}{v.type} q = {v.size}'d{v.start};\n{step}"
                         "goal: assert property (@(posedge clk) !off);\nendmodule\n")
    both = " && ".join(f"({c})" for c in found)
    start = f"(q & {v.size}'d{~kept & (1 << v.size) - 1})"
    test(exe, f"{head}{v.type} q;\n{step}same: assert property (@(posedge clk) !off && ({start} "
              f"== {v.size}'d{v.start & ~kept} || {start} == {v.size}'d"
              f"{~v.start & ~kept & (1 << v.size) - 1}) |-> ({both}) == ({goal}));\nendmodule\n",
         0, depth=2)
    return sum(c.count("[") for c in found)


def clauses(exe, design):
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(design)
        r = subprocess.run([exe, "--find-invariant", "goal", "m", sv, out], capture_output=True,
                           text=True, timeout=60)
        check(r.returncode == 0, (design, r))
        return json.loads((out / "invariant.json").read_text())["invariant"]


def twins(exe, rng):
    """A packed array and a memory with the same writes have the same words.

    With this many elements the encoder computes the array in pieces."""
    count, width = rng.randint(17, 24), rng.randint(2, 3)
    writes = []
    for _ in range(rng.randint(2, 4)):
        kind, value = rng.randrange(5), rng.choice(["d", "~d", "q[x]", "q[0] + d"])
        guard = rng.choice(["", "if (y[0]) ", "if (d[0]) ", "if (q[1] == 0) "])
        where = rng.choice(["x", "x + 1", "{x, y[0]}", "20 - x", str(rng.randrange(count))])
        value = f"{width}'({value})"
        if kind == 0:
            writes.append(f"{guard}begin Q <= '0; end")
        elif kind == 1:
            bit = rng.randrange(width)
            writes.append(f"{guard}Q[{where}][{bit}] <= {value} >> {bit};")
        else:
            writes.append(f"{guard}Q[{where}] <= {value};")
    clear = f"for (int i = 0; i < {count}; i++) m[i] <= 0;"
    keep = f"for (int i = 0; i < {count}; i++) m[i] <= m[i]; "
    packed = "q <= q; " + " ".join(w.replace("Q", "q") for w in writes)
    words = keep + " ".join(w.replace("Q <= '0;", clear).replace("Q", "m").replace("q", "m")
                            for w in writes)
    event, reset = "posedge clk", ("", "")
    if rng.random() < 0.4:
        event += " or posedge rst"
        reset = ("if (rst) q <= '1; else ", f"if (rst) {clear.replace('<= 0', "<= '1")} else ")
    same = " && ".join(f"q[{i}] == w{i}" for i in range(count))
    show = " ".join(f"wire [{width - 1}:0] w{i} = m[{i}];" for i in range(count))
    slow = ("--query-timeout-ms", "60000")
    test(exe, f"""module m(input logic clk, rst, input logic [3:0] x, input logic [1:0] y,
                           input logic [2:0] d);
  logic [{count - 1}:0][{width - 1}:0] q = '0;
  logic [{width - 1}:0] m [{count}] = '{{default: 0}};
  {show}
  always_ff @({event}) {reset[0]}begin {packed} end
  always_ff @({event}) {reset[1]}begin {words} end
  same: assert property (@(posedge clk) {same});
  read: assert property (@(posedge clk) q[x] == m[x]);
endmodule""", 0, slow, depth=3)


def directed(exe):
    types = """typedef enum logic [1:0] {IDLE, RUN, DONE} state_t;
typedef struct packed { logic valid; state_t state; logic [3:0] data; } item_t;
typedef struct packed { item_t [1:0] item; logic [2:0] count; } queue_t;
typedef struct packed { logic [2:0] h; logic [3:0] l; } part_t;
typedef union packed { item_t item; logic [6:0] raw; part_t part; } view_t;
"""

    def goals(body, code=0, ports="input item_t in, input logic [1:0] i", depth=4, options=()):
        design = f"{types}module m(input logic clk, {ports});\n{body}\nendmodule"
        return {p["id"]: p for p in test(exe, design, code, options, depth=depth)["properties"]}

    # Members of ports and registers, enumerations, patterns, functions, casts and $past.
    goals("""queue_t q = '{item: '{2{'{valid: 0, state: IDLE, data: 4'd9}}}, count: 0};
  localparam item_t EMPTY = '{valid: 0, state: DONE, data: 4'd6};
  view_t v; assign v.raw = in;
  function automatic item_t next(item_t a); next = a; next.data = a.data + 1;
    if (a.state == IDLE) next.state = RUN; endfunction
  always_ff @(posedge clk) begin
    if (in.valid) begin q.item <= {q.item[0], next(in)}; q.count <= q.count + 1; end
    else q.item[1] <= EMPTY;
  end
  a: assert property (@(posedge clk) in.valid |=> q.item[0].data == $past(in.data) + 4'd1);
  b: assert property (@(posedge clk) in.valid && in.state == IDLE |=> q.item[0].state == RUN);
  c: assert property (@(posedge clk) !in.valid |=> q.item[1] == EMPTY && q.item[1].data == 6);
  d: assert property (@(posedge clk) v.item.data == in.data && v.part.l == in.data
                      && v.part.h == {in.valid, in.state} && v.part.h[2] == in.valid);
  e: assert property (@(posedge clk) 1 ##1 $rose(in.valid) |=> $changed(q.count));
  f: assert property (@(posedge clk) $bits(q) == 17 && 7'(in) == in && item_t'(in) == in);
  g: assert property (@(posedge clk) q.item == {q.item[1], q.item[0]} && q == {q.item, q.count});
  h: cover property (@(posedge clk) q.item[i[0]].data[i] && q.item[1].state == RUN);""")
    # Children with ports of such types, also connected to other types of the same width.
    child = """module child(input logic clk, input logic [1:0][3:0] a, output logic [1:0][0:3] b,
             output logic [1:0][3:0] c);
  always_ff @(posedge clk) begin b <= a; c <= a; end
endmodule
"""
    design = child + """module m(input logic clk, input logic [7:0] a);
  logic [1:0][3:0] b, c; logic [7:0] d; struct packed { logic [3:0] h, l; } e;
  child one(.clk, .a, .b(b), .c(c)); child two(.clk, .a(a), .b(d), .c(e));
  x: assert property (@(posedge clk) 1 |=> b == $past(a) && c == $past(a) && d == $past(a));
  y: assert property (@(posedge clk) 1 |=> e.h == $past(a[7:4]) && b[0][0] == $past(a[0]));
endmodule"""
    test(exe, design, 0, depth=3)
    # Every value of the index is at least -3, but only 0 selects an element.
    goals("""logic [-3:0][1:0] q = 8'b00_01_10_11; logic [1:0] r; assign r = q[i];
  always_ff @(posedge clk) q <= q;
  a: assert property (@(posedge clk) i == 0 |-> r == 3);
  b: cover property (@(posedge clk) i == 1 && r == 0);
  c: cover property (@(posedge clk) i == 1 && r == 1);
  d: cover property (@(posedge clk) i == 3 && r == 3);""")
    # Ascending dimensions, signed indices and bits without a value beside selected ones.
    goals("""logic [2:0][0:3] q = '0; logic [0:3][1:0] up = 8'b00_01_10_11, w;
  logic [1:-2][2:0] low = 12'o7654; logic [3:0] y;
  always_ff @(posedge clk) begin q <= '0; q[1][i] <= 1; up <= up; low <= low; end
  always_comb begin y[3:1] = in.data[3:1]; y[i[0] +: 2] = 2'b10; y[0] = 1; w = '0;
    w[2][i[0]] = 1; end
  a: assert property (@(posedge clk) 1 |=> q == 12'h080 >> $past(i));
  b: assert property (@(posedge clk) up[i] == i);
  c: assert property (@(posedge clk) low[$signed(i)] == 3'(6 + {i[1], i}));
  d: assert property (@(posedge clk) y == (i[0] ? {in.data[3], 3'b101} : {in.data[3:2], 2'b11}));
  e: assert property (@(posedge clk) w == (i[0] ? 8'b00001000 : 8'b00000100));""")
    # The bits of a child keep the names from its own declaration.
    names = clauses(exe, """module child(input logic clk, go, output logic [1:0][0:3] b);
  initial b = 8'b0001_0000;
  always @(posedge clk) begin b <= b; if (go) b[0] <= ~b[0]; b[1][0:2] <= {3{go}}; end
endmodule
module m(input logic clk, go); logic [1:0][3:0] b; child one(.clk, .go, .b);
  logic off = 0; always_ff @(posedge clk) off <= off || !b[1][0];
  goal: assert property (@(posedge clk) !off);
endmodule""")
    check({"b[1][0]", "one.b[1][3]"} & set(names) and "b[1][3]" not in names, names)
    # A relation about the low bits of an array uses a cast.
    source = """module m(input logic clk, push, pop);
  logic [1:0][1:0] count = '0; logic [2:0] wr = 0, rd = 0; logic off = 0;
  always_ff @(posedge clk) begin
    if (push && count != 8) wr <= wr + 1;
    if (pop && count != 0) rd <= rd + 1;
    count <= count + (push && count != 8) - (pop && count != 0);
    off <= off || count > 8 || {count[1][0], count[0]} != 3'(wr - rd);
  end
"""
    names = clauses(exe, source + "goal: assert property (@(posedge clk) !off); endmodule")
    check(any("3'(count)" in name for name in names), names)
    test(exe, source + "same: assert property (@(posedge clk) " +
         " && ".join(f"({name})" for name in names) + "); endmodule", 0)
    # A child names its bits in its own way.
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text("""module child(input logic clk, output logic [1:0][0:3] b);
  always_ff @(posedge clk) b <= {b[1], 4'b1000};
endmodule
module m(input logic clk); logic [1:0][3:0] b; child one(.clk, .b);
  initial b = 8'h08;
endmodule""")
        r = subprocess.run([exe, "m", "2", sv, out], capture_output=True, text=True, timeout=60)
        check(r.returncode == 2, r)
    # A value outside one dimension must not reach the next element.
    data = goals("""logic [2:0][3:0] q = 12'hf0f; logic [2:0][2:0] w = '0;
  always_ff @(posedge clk) begin q <= q; w <= '0; w[1][i] <= 1; end
  a: assert property (@(posedge clk) i == 3 |=> w == 0);
  b: cover property (@(posedge clk) i == 3 && q[i][0]);
  c: cover property (@(posedge clk) i == 3 && !q[i][0]);
  d: assert property (@(posedge clk) i == 1 |-> q[i] == 0);""")
    for name in "bc":
        check(data[name]["unknown_reads"] == [{"memory": "q", "sample": 0}], data[name])
    # Nested indices share terms. Without that, this would take exponential time.
    goals("""logic [7:0][2:0] q = 24'o76543210;
  always_ff @(posedge clk) q <= q;
  a: assert property (@(posedge clk) q[q[q[q[q[q[q[q[{1'b0, i}]]]]]]]] == i);""", depth=2)
    # Processes may drive different elements. Loops and generate blocks select them.
    goals("""logic [3:0][1:0] q = '0, r;
  for (genvar k = 0; k < 4; k++) begin : g
    always_ff @(posedge clk) if (i == k) q[k] <= in.state; else q[k][0] <= 0;
    assign r[k][1:0] = {q[k][0], q[k][1]};
  end
  a: assert property (@(posedge clk) r[2][1] == q[2][0] && r[3][0] == q[3][1]);
  b: assert property (@(posedge clk) 1 |=> q[$past(i)] == $past(in.state));""")
    check("undriven state bit: q" in rejected_with(exe, types + """module m(input logic clk);
  logic [1:0][1:0] q; always_ff @(posedge clk) begin q[0] <= 1; q[1][0] <= 0; end
  a: assert property (@(posedge clk) q[0] == 1); endmodule"""), "undriven bit")
    # Proofs use the members too.
    for options in (["--k-induct", "a", "m", "4"], ["--find-invariant", "a", "m"]):
        design = types + """module m(input logic clk, input item_t in);
  item_t [2:0] q = '0;
  always_ff @(posedge clk) begin q <= {q[1:0], in}; q[0].data[3] <= 0; end
  a: assert property (@(posedge clk) !q[2].data[3]);
endmodule"""
        with tempfile.TemporaryDirectory() as tmp:
            sv = Path(tmp) / "design.sv"
            sv.write_text(design)
            r = subprocess.run([exe, *options, sv, Path(tmp) / "out"], capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == 0, r)


def rejected_with(exe, design):
    with tempfile.TemporaryDirectory() as tmp:
        sv = Path(tmp) / "design.sv"
        sv.write_text(design)
        r = subprocess.run([exe, "m", "3", sv, Path(tmp) / "out"], capture_output=True, text=True,
                           timeout=60)
    check(r.returncode == REJECTED and "\n" not in r.stderr.strip(), (design, r))
    return r.stderr


def rejected(exe):
    def fails(body, reason, ports="input logic a, input logic [1:0] i"):
        message = rejected_with(exe, f"module m(input logic clk, {ports}); {body} "
                                     "p: assert property (@(posedge clk) 1); endmodule")
        check(reason in message, (body, message))

    fails("typedef struct { logic x; } s; s q; always_ff @(posedge clk) q.x <= a;",
          "expected a packed type")
    fails("typedef union tagged packed { logic x; logic y; } u; u q;", "expected a packed type")
    fails("real r;", "expected a packed type")
    fails("logic [3:0][1:0] q; always_ff @(posedge clk) q[1] <= i; always_ff @(posedge clk) "
          "q[i] <= i;", "multiple drivers for q")
    fails("struct packed { logic x, y; } q; always_comb q.x = a; always_ff @(posedge clk) "
          "q.x <= a;", "q")
    fails("struct packed { logic [1:0] x; logic y; } q; always_comb q.x[0] = a; "
          "logic r; always_ff @(posedge clk) r <= q.y;", "undriven signal: q.y (")
    fails("logic [8192:0][7:0] q; always_ff @(posedge clk) q <= '0;", "1..65536")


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
    unknown = refused = named = 0
    for _ in range(args.count):
        some, none = generated(exe, rng, args.sim, structured)
        unknown, refused = unknown + some, refused + none
        named += names(exe, rng)
        twins(exe, rng)
    print(f"{args.count} designs with packed types checked for every input, {unknown} covers of "
          f"unknown bits, {refused} designs rejected, {named} names of bits")


if __name__ == "__main__":
    main()
