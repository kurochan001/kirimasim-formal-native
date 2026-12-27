# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Literals and constants with X bits, which have any value at each sample.

A second version of each random design has a free input for every X bit, so both must give the
same verdicts and samples. Witnesses that name no literal must not depend on any of these
values. An evaluator that shares no code with the checker shows that."""
import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from combinational import test
from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
DEPTH = 5
# The inputs of the design and the wires in the order in which they are computed.
INPUTS = dict(a=1, s=2, d=3)
STATES = dict(q=3, r=2)


class Node:
    """An expression, its twin with inputs instead of X bits, and its value."""

    def __init__(self, width, text, twin, value):
        self.width, self.text, self.twin = width, text, twin
        self.value = lambda env: value(env) & ((1 << width) - 1)


class Design:
    def __init__(self, rng):
        self.rng, self.free = rng, 0
        self.package, self.constants = [], []
        self.widths = {**INPUTS, **STATES}
        self.steps, self.declared, self.lines = [], [], []
        body = [self.block, self.wire, self.function, self.loop]
        for form in rng.sample(body, rng.randint(2, 4)):
            form()
        self.clocked()
        self.goals = [self.goal(i) for i in range(6)]

    # Expressions. Both operands have the width of the result, so that no context extends one.
    def literal(self, width, place="{u}"):
        """Some X bits. Each of them has its own input in the twin."""
        rng = self.rng
        digits = "".join(rng.choice("xx01") for _ in range(width))
        if rng.randrange(3) == 0 or "x" not in digits:
            digits = "x" * width
        first = self.free
        parts, places = [], []
        for i, digit in enumerate(digits):
            if digit == "x":
                bit = self.free
                self.free += 1
                parts.append(place.format(u=f"u[{bit}]"))
                places.append((width - 1 - i, bit))
            else:
                parts.append(f"1'b{digit}")
        known = int(digits.replace("x", "0"), 2)
        text = f"{width}'b{digits}"
        if digits == "x" * width and rng.randrange(2):
            text = f"{{{width}{{1'bx}}}}"
        check(self.free > first, digits)
        if rng.randrange(2):
            text = self.constant(width, text)
        return Node(width, text, "{" + ", ".join(parts) + "}", lambda env: known | sum(
            (env["u"] >> bit & 1) << at for at, bit in places))

    def constant(self, width, value):
        """Give the value a name. Each place that reads it still has X bits of its own."""
        i, kind = len(self.package) + len(self.constants), f"logic [{width - 1}:0]"
        form = self.rng.randrange(5)
        if form == 0:
            self.constants.append(f"  localparam {kind} K{i} = {value};")
            return f"K{i}"
        name, extra = f"pk::P{i}", self.rng.randrange(2)
        self.package.append([
            f"  parameter {kind} P{i} = {value};",
            f"  typedef enum {kind} {{P{i} = {value}}} e{i};",
            f"  typedef struct packed {{logic k; {kind} v;}} s{i};\n"
            f"  localparam s{i} P{i} = '{{v: {value}, default: 1'b{extra}}};",
            f"  localparam {kind} P{i}_{extra} = {value};\n"
            f"  localparam {kind} P{i} = {{P{i}_{extra}}};"][form - 1])
        return name + ".v" if form == 3 else name

    def expr(self, width, depth=2, x=True):
        rng = self.rng
        if depth == 0 or rng.randrange(5) == 0:
            if x and rng.randrange(3) == 0:
                return self.literal(width)
            names = [n for n, w in self.widths.items() if w >= width]
            if rng.randrange(5) and names:
                name = rng.choice(names)
                if self.widths[name] == 1:
                    return Node(1, name, name, lambda env: env[name])
                low = rng.randint(0, self.widths[name] - width)
                text = f"{name}[{low + width - 1}:{low}]"
                return Node(width, text, text, lambda env: env[name] >> low)
            value = rng.randrange(1 << width)
            text = f"{width}'d{value}"
            return Node(width, text, text, lambda env: value)
        form = rng.randrange(7)
        if form == 0:
            c = self.expr(1, depth - 1, x)
            left, right = self.expr(width, depth - 1, x), self.expr(width, depth - 1, x)
            return Node(width, f"({c.text} ? {left.text} : {right.text})",
                        f"({c.twin} ? {left.twin} : {right.twin})",
                        lambda env: left.value(env) if c.value(env) else right.value(env))
        if form == 1:
            one = self.expr(width, depth - 1, x)
            return Node(width, f"(~{one.text})", f"(~{one.twin})", lambda env: ~one.value(env))
        if form == 2 and width > 1:
            cut = rng.randint(1, width - 1)
            high, low = self.expr(width - cut, depth - 1, x), self.expr(cut, depth - 1, x)
            return Node(width, f"{{{high.text}, {low.text}}}", f"{{{high.twin}, {low.twin}}}",
                        lambda env: high.value(env) << cut | low.value(env))
        if form == 3 and width == 1:
            wide = rng.randint(1, 3)
            left, right = self.expr(wide, depth - 1, x), self.expr(wide, depth - 1, x)
            op, compute = rng.choice([("==", lambda p, q: p == q), ("!=", lambda p, q: p != q),
                                      ("<", lambda p, q: p < q), ("||", lambda p, q: p or q),
                                      ("&&", lambda p, q: p and q)])
            return Node(1, f"({left.text} {op} {right.text})", f"({left.twin} {op} {right.twin})",
                        lambda env: bool(compute(left.value(env), right.value(env))))
        left, right = self.expr(width, depth - 1, x), self.expr(width, depth - 1, x)
        op, compute = rng.choice([("&", lambda p, q: p & q), ("|", lambda p, q: p | q),
                                  ("^", lambda p, q: p ^ q), ("+", lambda p, q: p + q)])
        return Node(width, f"({left.text} {op} {right.text})", f"({left.twin} {op} {right.twin})",
                    lambda env: compute(left.value(env), right.value(env)))

    # Parts of the design. Each adds a wire and a step that computes it.
    def add(self, name, width, text, twin, step):
        kind = "logic" + (f" [{width - 1}:0]" if width > 1 else "")
        self.declared.append((f"  {kind} {name};",) * 2)
        self.lines.append((text, twin))
        self.steps.append(step)
        self.widths[name] = width

    def wire(self):
        node = self.expr(2)
        self.add("w", 2, f"  assign w = {node.text};", f"  assign w = {node.twin};",
                 lambda env: env.update(w=node.value(env)))

    def block(self):
        """An X as the default of a case, the most common form."""
        rng = self.rng
        items = {i: self.expr(3, 1) for i in rng.sample(range(4), rng.randint(1, 3))}
        other = self.literal(3)
        early = rng.randrange(2)

        def lines(key):
            rows = "".join(f"      2'd{i}: y = {getattr(e, key)};\n" for i, e in items.items())
            first = f"    y = {getattr(other, key)};\n" if early else ""
            last = "      default: ;\n" if early else f"      default: y = {getattr(other, key)};\n"
            return f"  always_comb begin\n{first}    case (s)\n{rows}{last}    endcase\n  end"

        self.add("y", 3, lines("text"), lines("twin"), lambda env: env.update(
            y=items.get(env["s"], other).value(env)))

    def function(self):
        """Each call has X bits of its own."""
        rng = self.rng
        known, start = rng.randrange(8), self.free
        self.free += 8
        head = "  function automatic logic [2:0] f(logic [1:0] v{});\n"
        body = "    if (v == 2'd{}) return 3'd{};\n    if (v[1]) return {};\n    return {};\n"
        when = rng.randrange(4)
        text = (head.format("") + body.format(when, known, "3'b1xx", "{3{1'bx}}") +
                "  endfunction\n  assign f1 = {f(s), f({d[0], a})};")
        twin = (head.format(", logic [4:0] k") +
                body.format(when, known, "{1'b1, k[1:0]}", "k[2:0]") + "  endfunction\n"
                f"  assign f1 = {{f(s, u[{start} +: 5]), f({{d[0], a}}, u[{start + 3} +: 5])}};")

        def call(v, k):
            return known if v == when else 4 | k & 3 if v & 2 else k & 7

        self.add("f1", 6, text, twin, lambda env: env.update(
            f1=call(env["s"], env["u"] >> start) << 3 |
            call((env["d"] & 1) << 1 | env["a"], env["u"] >> start + 3)))

    def loop(self):
        """Each iteration has X bits of its own."""
        start = self.free
        self.free += 3
        text = "  always_comb for (int i = 0; i < 3; i++) l[i] = d[i] ? {} : (a ^ (i == 1));"
        self.add("l", 3, text.format("1'bx"), text.format(f"u[{start} + i]"),
                 lambda env: env.update(l=sum(
                     (env["u"] >> start + i & 1 if env["d"] >> i & 1 else env["a"] ^ (i == 1)) << i
                     for i in range(3))))

    def clocked(self):
        rng = self.rng
        guard, one, two = self.expr(1, 1), self.expr(3), self.expr(2)
        # A first value of X is like none.
        self.first = rng.choice([None, "x", rng.randrange(8)])
        first = {None: "", "x": " = 'x"}.get(self.first, f" = 3'd{self.first}")
        self.clears = rng.randrange(2)

        def lines(key):
            clear = "if (rst) r <= 2'd2; else " if self.clears else ""
            return ("  always_ff @(posedge clk) begin\n"
                    f"    if ({getattr(guard, key)}) q <= {getattr(one, key)};\n"
                    f"    {clear}r <= {getattr(two, key)};\n  end")

        self.declared.append(tuple(f"  logic [2:0] q{start}; logic [1:0] r;"
                                   for start in (first, first.replace(" = 'x", ""))))
        self.lines.append((lines("text"), lines("twin")))

        def step(env):
            q = one.value(env) if guard.value(env) else env["q"]
            return dict(q=q, r=2 if self.clears and env["rst"] else two.value(env))

        self.next = step

    def goal(self, i):
        """Properties have no X themselves."""
        rng = self.rng
        name = rng.choice([n for n in self.widths if n not in INPUTS])
        width = self.widths[name]
        value, then = rng.randrange(1 << width), self.expr(1, 1, x=False)
        when = self.expr(1, 1, x=False)
        kind = rng.randrange(4)

        def now(env):
            return env[name] == value

        if kind == 0:
            text = f"cover property (@(posedge clk) {name} == {width}'d{value} && {when.text})"
            return text, lambda run: now(run[-1]) and when.value(run[-1])
        if kind == 1:
            text = f"cover property (@(posedge clk) {name} == {width}'d{value} ##1 {then.text})"
            return text, lambda run: len(run) > 1 and now(run[-2]) and then.value(run[-1])
        if kind == 2:
            text = f"assert property (@(posedge clk) {when.text} |-> {name} != {width}'d{value})"
            return text, lambda run: when.value(run[-1]) and now(run[-1])
        text = f"assert property (@(posedge clk) {when.text} |=> {name} != {width}'d{value})"
        return text, lambda run: len(run) > 1 and when.value(run[-2]) and now(run[-1])

    def source(self, twin):
        ports = [f"input logic [{w - 1}:0] {n}" for n, w in INPUTS.items() if w > 1]
        ports += ["input logic a", "input logic rst"]
        ports += [f"input logic [{self.free - 1}:0] u"] if twin else []
        rows = [line[twin] for line in self.declared + self.lines]
        rows += [f"  g{i}: {text};" for i, (text, _) in enumerate(self.goals)]
        head = [] if twin else ["package pk;", *self.package, "endpackage"]
        rows = rows if twin else self.constants + rows
        return "\n".join([*head, f"module m(input logic clk, {', '.join(ports)});", *rows,
                          "endmodule\n"])

    def follows(self, trace, hit, rng):
        """Whether the trace and its end are the same for other values of the X bits."""
        run = []
        for t, row in enumerate(trace):
            env = {name: int(row[name], 2) if isinstance(row[name], str) else row[name]
                   for name in (*INPUTS, *STATES, "rst")}
            if t and self.next(run[-1]) != {n: env[n] for n in STATES}:
                return False
            env["u"] = rng.getrandbits(max(self.free, 1))
            for step in self.steps:
                step(env)
            run.append(env)
        return bool(hit(run))


def run(exe, source, tmp, name):
    sv, out = Path(tmp) / f"{name}.sv", Path(tmp) / name
    sv.write_text(source)
    r = subprocess.run([exe, "--details", "m", str(DEPTH), sv, out], capture_output=True,
                       text=True, timeout=60)
    check(r.returncode in (0, 1, 4), (source, r))
    return json.loads((out / "report.json").read_text())


# Parts of a source of which the design has no instance. What they declare has the names of the
# constants and functions in the random designs.
ABSENT = ("  wire z = a & 1'bz;", "  wire [1:0] z = a + 2'bz1;",
          "  logic z; always_comb z = a ? 1'bz : 1'b0;",
          "  localparam bit B = 1'bx === 1'bz;",
          "  localparam logic [1:0] K0 = 2'bz1, K1 = 2'd3 + 2'bx0;", "  if (1'bx) wire z = a;",
          "  function automatic logic f(logic v); return v ? 1'bz : 1'bx; endfunction\n"
          "  localparam logic L = f(1'b0);",
          "  assert property (@(posedge clk) a != 1'bx);", "  wire [bit'(1'bx):0] z = a;",
          "  logic z; always_comb case (a) 1'bz: z = 1; default: z = 0; endcase")


def surrounded(rng, source):
    """The same design with modules, interfaces and generate blocks that it does not use. All
    lines keep their numbers."""
    def some():
        # Each part has a scope of its own.
        return " ".join(f"if (1) begin {part.strip()} end".replace("\n", " ")
                        for part in rng.sample(ABSENT, rng.randint(1, 4)))

    package, start, rest = source.partition("module m(")
    header, line, rest = rest.partition("\n")
    rest = rest.removesuffix("endmodule\n")
    dead = rng.choice(["if (0) begin {} end", "if (1) begin end else begin {} end",
                       "for (genvar i = 0; i < 0; i++) begin {} end",
                       "case (2) 1: begin {} end default: ; endcase",
                       "if (0) begin foreign u(clk, a); end else if (0) begin {} end"])
    kind = rng.choice(["module", "interface"])
    return (f"{package}{start}{header}{line}{rest}  {dead.format(some())}\nendmodule\n"
            f"module foreign(input logic clk, a); {some()} endmodule\n"
            f"{kind} other(input logic clk, a); {some()} end{kind}\n")


def generated(exe, rng, sim, count, around=False):
    design = Design(rng)
    source = design.source(False)
    with tempfile.TemporaryDirectory() as tmp:
        report = run(exe, source, tmp, "x")
        # Not for the tests that borrow these designs, because they would also change the parts
        # around them.
        if around:
            # The file has the same name, because the report names it.
            (Path(tmp) / "more").mkdir()
            more = surrounded(rng, source)
            text = json.dumps(run(exe, more, Path(tmp) / "more", "x"))
            text = text.replace(str(Path(tmp) / "more/x.sv"), str(Path(tmp) / "x.sv"))
            check(json.loads(text) == report, more)
        twin = run(exe, design.source(True), tmp, "twin")
        found = [[(p["id"], p["status"], p.get("sample")) for p in r["properties"]]
                 for r in (report, twin)]
        check(found[0] == found[1], (source, design.source(True), found))
        goals = {f"g{i}": hit for i, (_, hit) in enumerate(design.goals)}
        for p in report["properties"]:
            count[p["status"]] += 1
            if "trace" not in p:
                continue
            reads = p.get("unknown_reads", [])
            for read in reads:
                # The place is where a literal with X bits or the name of a constant starts.
                path, line, column = read["literal"].rsplit(":", 2)
                text = source.splitlines()[int(line) - 1][int(column) - 1:]
                check(read.keys() == {"literal", "sample"} and path == str(Path(tmp) / "x.sv")
                      and re.match(r"\d'b[01x]*x|K\d|pk::P\d", text)
                      and 0 <= read["sample"] <= p["sample"], (source, read))
            if reads:
                count["needs an X"] += 1
                continue
            check(all(design.follows(p["trace"], goals[p["id"]], rng) for _ in range(12)),
                  (source, p))
            count["any X"] += 1
            if sim:
                states = [arg for name in STATES for arg in ("--deposit", name)]
                r = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                                    Path(tmp) / "x/report.json", p["id"], Path(tmp) / p["id"],
                                    "--sim", sim, "--source", Path(tmp) / "x.sv", *states],
                                   capture_output=True, text=True, timeout=60)
                # Simulation gives X for w ^ w, although no value changes the result.
                count["replayed" if r.returncode == 0 else "X in simulation"] += 1


HEAD = "module m(input logic clk, input logic a, input logic [1:0] s, input logic [3:0] d);\n"


def goals(exe, body, code=0, options=()):
    report = test(exe, HEAD + body + "\nendmodule\n", code, options)
    return {p["id"]: p for p in report["properties"]}


def absent(exe):
    """Only what the design has an instance of counts, for each part on its own."""
    def fine(source):
        report = test(exe, source)
        check([p["status"] for p in report["properties"]] == ["COVERED"], source)

    goal = "c: cover property (@(posedge clk) y);"
    for part in ABSENT:
        module = f"module foreign(input logic clk, a);\n{part}\nendmodule\n"
        plain = f"{HEAD}wire y = a; {goal}\n"
        fine(f"{module}{plain}endmodule\n")
        fine(f"{plain}endmodule\n{module}")
        # A name that is there only in a branch that nobody takes, or only with another parameter.
        fine(f"{module}{plain}if (0) foreign u(.*);\nendmodule\n")
        child = ("module child #(parameter K = 0)(input logic clk, a, output logic y);\n"
                 f"if (K == 0) assign y = a; else begin\n{part}\nassign y = 0; end\nendmodule\n")
        fine(f"{child}{HEAD}wire y; child u(.*); {goal}\nendmodule\n")
        # One instance among several is enough.
        for source in (f"{module}{plain}foreign u(.*);\nendmodule\n",
                       f"{module}{plain}if (1) begin foreign u(.*); end\nendmodule\n",
                       f"{plain}for (genvar i = 0; i < 3; i++) if (i == 1) begin\n{part}\nend\n"
                       "endmodule\n",
                       f"{child}{HEAD}wire y, v; child u(.*); child #(1) w(.y(v), .*); {goal}\n"
                       "endmodule\n",
                       f"module more(input logic clk, a);\n{part}\nendmodule\n"
                       f"{plain}endmodule\nbind m more u(.*);\n"):
            test(exe, source, 2)
    # A name without an X in the design can have one elsewhere.
    plain = (f"{HEAD}localparam int N = 2; wire [N:0] v = {{N + 1{{a}}}}; wire [g(1):0] w = v;\n"
             "function automatic int g(int i); return i + 1; endfunction\n"
             f"wire y = v[N] && w[g(1)]; {goal}\n")
    fine(f"{plain}endmodule\n")
    for part in ("localparam logic [1:0] N = 2'b1x; wire [1:0] z = N;",
                 "function automatic logic g(logic i); return i ? 1'bx : 1'b0; endfunction",
                 "localparam logic M = 1'bx, N = M; function automatic logic h(); return N; "
                 "endfunction\nfunction automatic logic g(logic i); return h(); endfunction"):
        for kind in ("module", "interface"):
            fine(f"{kind} foreign(input logic clk, a);\n{part}\nend{kind}\n{plain}endmodule\n")
        fine(f"{plain}if (0) begin\n{part}\nend\nendmodule\n")
    # The interface at a port of the top is not below the top.
    bus = "interface bus; logic x; wire v = x & 1'bz; modport p(input x); endinterface\n"
    test(exe, bus + "module m(input logic clk, bus.p b); c: cover property (@(posedge clk) b.x); "
         "endmodule\n", 2, message="X/Z bits in a constant")
    test(exe, bus.replace("wire v = x & 1'bz", "localparam bit K = 1'bx === 1'bz") +
         "module m(input logic clk, bus.p b); c: cover property (@(posedge clk) b.x); endmodule\n",
         2, message="explicit X/Z literal")


def directed(exe):
    # Every bit of a copied X is an X of its own, also in an assignment pattern.
    for value in ("{4{1'bx}}", "'x", "4'bx", "4'hx", "{2{2'bxx}}", "'{4{1'bx}}",
                  "'{default: 1'bx}"):
        found = goals(exe, f"logic [3:0] y; assign y = {value};\n" + "".join(
            f"c{i}: cover property (@(posedge clk) y == 4'd{i});\n" for i in range(16)))
        check(all(p["status"] == "COVERED" and p["sample"] == 0 and len(p["unknown_reads"]) == 1
                  for p in found.values()), (value, found))
    # One value of a signal is the same wherever it is read, and new at each sample.
    found = goals(exe, """logic y, z; assign y = 1'bx; assign z = y;
      same: assert property (@(posedge clk) y == z);
      moves: cover property (@(posedge clk) y ##1 !y ##1 y);
      apart: cover property (@(posedge clk) f(a) != f(a));
      function automatic logic f(logic v); return v ? 1'bx : 1'b0; endfunction""")
    check([found[n]["status"] for n in ("same", "moves", "apart")] ==
          ["BOUNDED_SAFE", "COVERED", "COVERED"] and
          [r["sample"] for r in found["moves"]["unknown_reads"]] == [0, 1, 2] and
          found["apart"]["unknown_reads"] == [{**found["apart"]["unknown_reads"][0], "sample": 0}],
          found)
    # A cast to a two-state type keeps every value. slang alone would compute 0 for all.
    for value in ("bit'(1'bx)", "$countones(2'bx1) == 2", "f(1'bx)", "4'(2'bxx) > 4'd2",
                  "a ? 1'bx : 1'bx", "(4'd1 << 2'b1x) == 4'd8", "d[2'b1x]", "a == 1'bx",
                  "bit'(g(1'b1))", "(2'd1 << bit'(g(1'b1))) == 2'd2"):
        found = goals(exe, f"""logic y; always_comb y = {value};
          function automatic logic f(bit v); if (v) return 1'b1; else return 1'b0; endfunction
          function automatic logic g(logic v); return v ? 1'bx : 1'b0; endfunction
          one: cover property (@(posedge clk) y); zero: cover property (@(posedge clk) !y);""")
        check({p["status"] for p in found.values()} == {"COVERED"}, (value, found))
    # Values that no X changes, and patterns, which are no X at all.
    for value in ("1'bx || 1'b1", "1'b1 || 1'bx", "!(1'bx & 1'b0)", "s inside {2'b0x, 2'b1x}",
                  "4'b1x00 ==? 4'b1x0x || 1'b1", "4'd12 ==? (4'b1x00 | 4'b0100)"):
        found = goals(exe, f"wire y = {value}; p: assert property (@(posedge clk) y);")
        check(found["p"]["status"] == "BOUNDED_SAFE", (value, found))
    found = goals(exe, """logic y; always_comb casex (d) 4'b1x00: y = 1; default: y = 0; endcase
      p: assert property (@(posedge clk) y == (d[3] && d[1:0] == 0));""")
    check(found["p"]["status"] == "BOUNDED_SAFE", found)
    # These patterns cover every value, and one in a loop protects d[i - 1]. The X in z shows
    # that they are no X even if the source has one.
    found = goals(exe, """wire z = 1'bx;
      logic y; always_comb casex (s) 2'b0x: y = 0; 2'b1x: y = 1; endcase
      logic [3:0] l; always_comb for (int i = 0; i < 4; i++)
        if (i ==? 32'b1x || i ==? 1) l[i] = d[i - 1]; else l[i] = 0;
      logic [3:0] c; always_comb for (int i = 0; i < 4; i++)
        case (i) inside 32'b1x, 1: c[i] = d[i - 1]; default: c[i] = 0; endcase
      p: assert property (@(posedge clk) y == s[1] && l == d << 1 && c == l);""")
    check(found["p"]["status"] == "BOUNDED_SAFE", found)
    # In a loop an X decides nothing, so both branches remain.
    found = goals(exe, """logic [2:0] y; always_comb for (int i = 0; i < 3; i++)
        if (i == 1 || bit'(1'bx)) y[i] = 1; else y[i] = 0;
      p: assert property (@(posedge clk) y[1]);
      c: cover property (@(posedge clk) y[0] && !y[2]);""")
    check([p["status"] for p in found.values()] == ["BOUNDED_SAFE", "COVERED"], found)
    # A register that starts with X has no first value. The path that avoids X comes first.
    for first in ("logic [1:0] q = 'x;", "logic [1:0] q; initial q = 2'bxx;",
                  "logic [1:0] q = 2'd1; initial q = {2{1'bx}};"):
        found = goals(exe, first + """ always @(posedge clk) q <= a ? s : 'x;
          c: cover property (@(posedge clk) q == 2 ##1 q == 3);
          p: assert property (@(posedge clk) q != 3);""", 1)
        check([(p["status"], p["sample"], "unknown_reads" in p) for p in found.values()] ==
              [("COVERED", 1, False), ("FAILED", 0, False)] and found["c"]["trace"][0]["a"] == 1,
              found)
    # Reset values, memories and the proofs.
    body = """logic [1:0] mem [0:3]; logic [1:0] q; logic ok = 1;
      always_ff @(posedge clk) begin mem[s] <= a ? d[1:0] : 'x; q <= mem[d[1:0]]; ok <= 1; end
      logic v; assign v = ok || 1'bx;
      p: assert property (@(posedge clk) v);"""
    source = HEAD + body + "\nc: cover property (@(posedge clk) q == 2 ##1 q == 1);\nendmodule\n"
    with tempfile.TemporaryDirectory() as tmp:
        sv = Path(tmp) / "design.sv"
        sv.write_text(source)
        for name, args in (("bounded", ["m", "4"]), ("k", ["--k-induct", "p", "m", "1"]),
                           ("find", ["--find-invariant", "p", "m"])):
            r = subprocess.run([exe, *args, sv, Path(tmp) / name], capture_output=True, text=True,
                               timeout=60)
            check(r.returncode == 0, (name, r))
        sv.write_text(HEAD + "logic q = 0, r; always_ff @(posedge clk) begin q <= 0; r <= 'x; end\n"
                      "p: assert property (@(posedge clk) !q);\nendmodule\n")
        r = subprocess.run([exe, "--induct", "p", "m", sv, Path(tmp) / "one"],
                           capture_output=True, text=True, timeout=60)
        check(r.returncode == 2 and "no X literal" in r.stderr, r)
    # A step can need the value of an X, and the base as well.
    with tempfile.TemporaryDirectory() as tmp:
        # The name of a file can contain any character.
        sv = Path(tmp) / 'a "b" \\c.sv'
        sv.write_text("module m(input logic clk, input logic a);\n  logic q = 0;\n"
                      "  always_ff @(posedge clk) q <= a ? 1'bx : 1'b0;\n"
                      "  p: assert property (@(posedge clk) !q);\nendmodule\n")
        r = subprocess.run([exe, "--k-induct", "p", "m", "2", sv, Path(tmp) / "out"],
                           capture_output=True, text=True, timeout=60)
        data = json.loads((Path(tmp) / "out/k-induction.json").read_text())
        base = data["checks"]["base"] if "base" in data["checks"] else data["checks"]["p"]["base"]
        check(r.returncode == 1 and base["unknown_reads"] == [
            {"literal": f"{sv}:3:37", "sample": 0}], (r, data))
        r = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                            Path(tmp) / "out/k-induction.json", "p", Path(tmp) / "wave"],
                           capture_output=True, text=True, timeout=60)
        check(r.returncode and "the witness needs a value for an X literal: " in r.stderr, r)


# Constants with a use for each kind of bits. Nothing reads some of them.
CONSTANTS = """package pk;
  typedef enum logic [1:0] {IDLE = 0, BUSY = 1, NONE = 'x, OPEN = 'z} state_t;
  typedef struct packed {bit known; logic [1:0] v; state_t s;} pair_t;
  localparam pair_t PAIR = '{known: 1, v: 2'bx1, s: IDLE};
  localparam pair_t FLAT = {1'b1, PAIR.v, NONE};
  localparam pair_t LOST = '{known: 1'bx, v: 0, s: BUSY};
  localparam logic [4:0] TYPED = pair_t'{1'bx, 2'b0, IDLE};
  localparam logic FROM = LOST.known, LOW = PAIR.v[0];
  localparam pair_t WHOLE = 5'b1xx01, HOLE = 5'bx0001;
  typedef pair_t [1:0] row_t;
  localparam pair_t FEW [2] = '{5'b1xx01, 5'bx0000};
  localparam bit [1:0] FILL = 'x, EACH = '{default: 'x}, ONE = '{1: 1'b1, default: 1'bx};
  localparam pair_t REST = '{v: 1, s: IDLE, default: 'x};
  localparam row_t ROW = 10'b0xx01_1x100, GAP = 10'bx0000_00000;
  localparam bit TWO = 1'bx;
  localparam logic [1:0] LIST [2] = '{2'bx0, {NONE}}, SAME [2] = '{2{(2'b1x)}};
  localparam logic [3:0] LOAD = 4'b1??0, STORE = 4'b1xx1;
  localparam logic [1:0] ODD = 2'd1 / 2'd0;
endpackage
"""


def constants(exe):
    def found(body, code=0):
        report = test(exe, CONSTANTS + HEAD + body + "\nendmodule\n", code)
        return {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}

    def fails(body, message):
        test(exe, f"{CONSTANTS}{HEAD}{body}\np: assert property (@(posedge clk) a);\nendmodule\n",
             2, message=message)

    safe, hit = ("BOUNDED_SAFE", None), ("COVERED", 0)
    # A value with X bits can be any value there, but the other bits are known. Slang alone would
    # compute 0 or take one branch.
    for value, sure in (("pk::PAIR.v", "y[0]"), ("pk::PAIR", "y[4] && y[2] && y[1:0] == 0"),
                        ("pk::FLAT", "y[4] && y[2]"), ("pk::LIST[0]", "!y[0]"),
                        ("pk::LIST[a]", "a || !y[0]"), ("pk::PAIR.known", "y == 1"),
                        ("pk::SAME[a]", "y[1]"), ("pk::WHOLE", "y[4] && y[1:0] == 1"),
                        ("pk::ROW[a]", "a ? !y[4] && y[0] : y[4] && y[2]"),
                        ("{2{pk::PAIR.v}}", "y[2] && y[0]"), ("pk::PAIR.v[0]", "y == 1")):
        check(found(f"wire [4:0] y = {value}; p: assert property (@(posedge clk) {sure});") ==
              {"p": safe}, value)
    for value in ("pk::NONE == 1", "bit'(pk::NONE)", "d[pk::NONE]", "(4'd1 << pk::NONE) == 8",
                  "pk::LIST[1][0]", "K", "(2'd1 << bit'(K[1])) == 2'd2", "y",
                  "f(pk::PAIR.v[1])", "pk::NONE[1]", "pk::ROW[1][3]", "pk::NONE ? 1 : 0",
                  "^pk::FLAT", "pk::LIST[a] > 1"):
        check(found(f"""localparam logic [1:0] K = pk::NONE; logic x, y;
          always_comb if (bit'(K[1])) x = 1; else x = 0;
          always_comb y = {value.replace("y", "x")};
          function automatic logic f(logic v); return v; endfunction
          one: cover property (@(posedge clk) y); zero: cover property (@(posedge clk) !y);""") ==
              {"one": hit, "zero": hit}, value)
    # The usual state machine, whose next state is unknown where nothing assigns it.
    check(found("""pk::state_t q = pk::IDLE, next;
      always_comb begin
        next = pk::NONE;
        case (q) pk::IDLE: next = a ? pk::BUSY : pk::IDLE; pk::BUSY: next = pk::IDLE; endcase
      end
      always_ff @(posedge clk) q <= next;
      p: assert property (@(posedge clk) q == pk::IDLE || q == pk::BUSY);""") == {"p": safe}, "")
    # Patterns with a name, also as the default of a parameter.
    check(found("""logic y, z; always_comb casez (d) pk::LOAD: y = 1; default: y = 0; endcase
      always_comb casex (d) pk::STORE, pk::LOAD: z = 1; default: z = 0; endcase
      wire i = d inside {pk::LOAD, 4'd1}, w = d ==? pk::STORE, o; decode u(.d, .hit(o));
      p: assert property (@(posedge clk) y == (d ==? pk::LOAD) && z == d[3]);
      q: assert property (@(posedge clk) i == (y || d == 1) && w == (d[3] && d[0]) && o == !d[1]);
    endmodule
    module decode #(parameter logic [3:0] OP = 4'b??0?)(input logic [3:0] d, output logic hit);
      if (4'd13 ==? OP) assign hit = d ==? OP;""") == {"p": safe, "q": safe}, "")
    # The X bits of a pattern are not in the result, so such a constant can be used anywhere.
    check(found("""localparam bit A = 4'd9 ==? 4'b1??1, B = 4'd9 ==? pk::STORE, C = A && B;
      localparam logic [1:0] N = 2'd2 + (4'd9 inside {4'b0???, pk::LOAD});
      wire y;
      if (A && N == 2) assign y = a; else assign y = !a;
      p: assert property (@(posedge clk) C && y == a);""") ==
          {"p": safe}, "")
    # A constant without X that shares its name with one in a package.
    check(found("""localparam logic [1:0] OPEN = 3; localparam bit TWO = 1;
      wire [1:0] y = d[0] ? OPEN : a & TWO;
      p: assert property (@(posedge clk) y == (d[0] ? 3 : a));""") == {"p": safe}, "")

    once = "a constant with X/Z bits can only be a value or a pattern: "
    two = "X/Z bits in a two-state constant: "
    for name in ("TWO", "LOST", "LOST.s", "FROM", "TYPED", "HOLE", "GAP", "GAP[0]", "FEW[0]",
                 "FILL", "EACH", "ONE[1]", "REST.v"):
        fails(f"wire [4:0] y = pk::{name};", two + re.match(r"\w+", name)[0])
    for value in ("!pk::TWO", "d[pk::TWO]", "d[pk::TWO +: 2]", "d << pk::TWO", "pk::TWO && d[0]"):
        fails(f"wire [1:0] y = {value};", two + "TWO")
    fails("logic y; always_comb if (pk::TWO) y = 1; else y = 0;", two + "TWO")
    for value in ("~pk::OPEN", "a + pk::OPEN", "-pk::LOAD"):
        fails(f"wire [4:0] y = {value};", "X/Z bits in a constant")
    fails("localparam logic K = pk::TWO === 1'b0;", once + "TWO")
    fails("localparam logic K = 1'b0 === 1'bx;", "explicit X/Z literal")
    # X bits that no literal has.
    fails("localparam logic [1:0] K = 2'd1 / 2'd0;", "expected a known integral parameter")
    fails("wire [1:0] y = pk::ODD;", "X/Z bits in a constant")
    fails("function automatic bit f(); return pk::PAIR.v[1]; endfunction localparam bit K = f();",
          "a constant cannot call a function with an X/Z literal: f")
    fails("part #(pk::NONE) u(.*); endmodule "
          "module part #(parameter logic [1:0] P = 0)(input logic clk, a);",
          "expected a known integral parameter")
    for body in ("localparam logic K = pk::NONE === pk::NONE; wire y = K;",
                 "localparam logic [1:0] K = pk::NONE | 2'd3; wire [1:0] y = K;",
                 "if (pk::NONE == 0) wire y = a; else wire z = a;",
                 "if (pk::NONE[0]) wire y = a; else wire z = a;",
                 "localparam logic K = pk::NONE[1] & 1'b0;", "localparam logic K = f(pk::NONE); "
                 "function automatic logic f(logic v); return v; endfunction",
                 "wire [$bits(pk::NONE):0] y = d;",
                 "q: assert property (@(posedge clk) s != pk::NONE);"):
        fails(body, once + "NONE")
    fails("logic y; always_comb case (s) pk::NONE: y = 1; default: y = 0; endcase",
          "X/Z bits in an item of case")
    fails("logic y; always_comb casez (d) pk::STORE: y = 1; default: y = 0; endcase",
          "X bits in an item of casez")


def rejected(exe):
    def fails(body, message, goal="p: assert property (@(posedge clk) a);", candidate=None):
        test(exe, f"{HEAD}{body}\n{goal}\nendmodule\n", 2, message=message, candidate=candidate)

    # Comparisons in which an X matches only an X.
    for value in ("s === {1'bx, a}", "{a, 1'bx} !== s", "(a ? 1'bx : a) === a", "$isunknown({d, 1'bx})"):
        name = "$isunknown" if value[0] == "$" else "!==" if "!" in value else "==="
        fails(f"wire y = {value};", f"the result of {name} depends on an X: there is an X at ",
              "p: assert property (@(posedge clk) y);", "p")
    fails("logic y; always_comb case (s) 2'b1x: y = 1; default: y = 0; endcase",
          "X/Z bits in an item of case")
    fails("logic y; always_comb case (s) {a, 1'bx}: y = 1; default: y = 0; endcase",
          "X/Z bits in an item of case")
    fails("logic y; always_comb casez (s) 2'b1x: y = 1; default: y = 0; endcase",
          "X bits in an item of casez")
    fails("wire y = d ==? {a, 3'b1x0};", "X bits in a pattern that is not constant")
    # What slang computes while it builds the design.
    explicit = "explicit X/Z literal"
    fails("localparam bit K = 1'bx === 1'bx; wire y = K;", explicit)
    fails("if (1'bx) wire y = a; else wire z = a;", explicit)
    fails("localparam logic [1:0] K = 2'bx1 + 2'd1; wire [1:0] y = K;", explicit)
    fails("part #(1'bx) u(.*); endmodule module part #(parameter logic P = 0)(input logic clk, a);",
          "expected a known integral parameter")
    fails("wire [bit'(1'bx):0] y = a;", explicit)
    fails("function automatic logic f(logic v); return v ? 1'b1 : g(v); endfunction\n"
          "function automatic logic g(logic v); return v ? 1'b0 : 1'bx; endfunction\n"
          "localparam bit K = f(1'b0); wire y = K;",
          "a constant cannot call a function with an X/Z literal: f")
    fails("logic [3:0] y; always_comb begin y = 0; for (int i = 0; i < 3'b0x1; i++) y[i] = a; end",
          "expected a constant loop condition")
    fails("logic y; always_comb begin y = 0; repeat (2'b1x) y = a; end",
          "expected a constant number of repetitions")
    fails("wire [1:0] y = d[1'bx:0];", "slang rejected source")
    # Properties compare values, so an X in one is most likely a mistake.
    fails("logic q; always_ff @(posedge clk) q <= a;", explicit,
          "p: assert property (@(posedge clk) q != 1'bx);")
    fails("always_ff @(posedge clk) p: assert (a != 1'bx);", explicit, "")
    # Z is not supported.
    fails("wire y = !(a ? 1'b1 : 1'bz);", "X/Z bits in a constant")
    fails("logic y; always_comb y = a ? 1'b1 : 1'bz;", "X/Z bits in a constant")
    fails("wire [3:0] y = d + 4'bz;", "X/Z bits in a constant")
    fails("logic q; always_ff @(posedge clk or posedge a) if (a) q <= 1'bx; else q <= s[0];",
          "asynchronous reset values must be constant")
    fails("logic [1:0] q = 2'b1x; always_ff @(posedge clk) q <= s;",
          "constant initializer required")
    # A two-state register starts with 0 in simulation, so an X is most likely a mistake.
    fails("bit q = 1'bx; always_ff @(posedge clk) q <= a;", "constant initializer required")
    fails("bit q; initial q = 1'bx; always @(posedge clk) q <= a;",
          "an initial block can only assign constants")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, count = args.exe.resolve(), random.Random(args.seed), Counter()
    directed(exe)
    constants(exe)
    rejected(exe)
    absent(exe)
    for _ in range(args.count):
        generated(exe, rng, args.sim, count, around=True)
    check(args.count < 40 or min(count["needs an X"], count["any X"], count["BOUNDED_SAFE"]) > 5,
          count)
    print(f"{args.count} designs with X literals compared with free inputs: "
          f"{json.dumps(dict(sorted(count.items())))}")


if __name__ == "__main__":
    main()
