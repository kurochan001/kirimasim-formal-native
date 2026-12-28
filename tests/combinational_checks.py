# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Immediate assertions, assumptions and covers in combinational blocks, also without any clock.

The checker looks at them at every sample, once all signals have their values. Random blocks have
such checks between their assignments, in branches, loops and child modules. The designs have no
clock, one or two of them. The test runs the blocks on its own for all inputs, follows all states
and knows for each check the first sample at which it can fail or hit. All modes must agree. A
failure can end the simulation, also right after an edge, before the inputs change. For each
witness the test knows as well whether some path does without that, and "simulation_ends" must be
there exactly if none does. With --sim the simulator replays the failures.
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

from random_diff import check
from skip import run

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
INPUTS = {"a": 2, "b": 1, "c": 1}


def evaluate(e, env):
    """All values have two bits, conditions are 0 or 1."""
    op, *args = e
    if op == "name":
        return env[args[0]]
    if op == "const":
        return args[0]
    if op == "!":
        return not evaluate(args[0], env)
    left, right = (evaluate(arg, env) for arg in args)
    return {"+": left + right & 3, "-": left - right & 3, "&": left & right, "|": left | right,
            "^": left ^ right, "==": left == right, "!=": left != right, "<": left < right,
            "&&": left and right, "||": left or right}[op]


def text(e):
    op, *args = e
    if op == "name":
        return "2'(i)" if args[0] == "i" else args[0]
    if op == "const":
        return f"2'd{args[0]}"
    if op == "!":
        return f"!({text(args[0])})"
    inner = f"{text(args[0])} {op} {text(args[1])}"
    return f"2'({inner})" if op in "+-&|^" else f"({inner})"


class Check:
    def __init__(self, label, kind, own, ends, order):
        self.label, self.kind = label, kind
        # The block that has it, and its place there.
        self.own, self.ends, self.order = own, ends, order


class Design:
    def __init__(self, rng):
        self.rng = rng
        self.clocks = rng.choice([[], [], ["clk"], ["clk"], ["clk"], ["c1", "c2"]])
        self.registers = {f"q{i}": rng.randrange(4) for i in range(rng.randint(1, 2))
                          } if self.clocks else {}
        self.owner = {name: rng.choice(self.clocks) for name in self.registers}
        self.blocks, self.checks, self.wires = [], {}, []
        self.numbers, self.labels = Counter(), itertools.count()
        self.can_end = rng.random() < 0.4
        for i in range(rng.randint(1, 3)):
            self.block(i)
        self.next = {name: self.number(tuple(INPUTS) + tuple(self.registers) + tuple(self.wires))
                     for name in self.registers}
        # Concurrent goals, which are looked at after the edge.
        self.concurrent = {f"e{i}": self.test(tuple(INPUTS) + tuple(self.registers))
                           for i in range(rng.randint(0, 2))} if self.clocks else {}

    def number(self, names, depth=2):
        rng = self.rng
        if not depth or rng.random() < 0.4:
            return ("name", rng.choice(names)) if rng.random() < 0.8 else \
                ("const", rng.randrange(4))
        return (rng.choice("+-&|^"), self.number(names, depth - 1), self.number(names, depth - 1))

    def test(self, names, depth=2):
        rng = self.rng
        if depth and rng.random() < 0.4:
            if rng.random() < 0.2:
                return ("!", self.test(names, depth - 1))
            return (rng.choice(["&&", "||"]), self.test(names, depth - 1),
                    self.test(names, depth - 1))
        return (rng.choice(["==", "!=", "<"]), self.number(names, 1), self.number(names, 1))

    def block(self, i):
        rng = self.rng
        head = rng.choice(["always_comb", "always_comb", "always @*", "always @(*)", "list"])
        self.current, self.place = i, itertools.count()
        # The first block with an action that ends the simulation reads no wire: in the others an
        # assertion that is not deferred can also fail for a moment.
        self.reads = tuple(INPUTS) + tuple(self.registers) + tuple(self.wires)
        self.own = [f"w{i}", f"v{i}"]
        self.child = rng.random() < 0.25
        # A block with events needs something that changes at time 0.
        first = ("+", ("name", "a"), self.number(self.reads, 1))
        body = [["set", self.own[0], first],
                ["set", self.own[1], self.number(self.reads + tuple(self.own[:1]))]]
        body += self.statements(self.reads + tuple(self.own), 3)
        self.blocks.append((head, body, self.child, list(self.reads)))
        self.wires += self.own

    def statements(self, names, depth, loop=False):
        rng, result = self.rng, []
        # If the variable of a loop decides alone, the report leaves out what no pass reaches.
        known = tuple(name for name in names if name != "i")
        for _ in range(rng.randint(1, 3)):
            kind = rng.choice(["set", "check", "check", "check", "if", "case", "for", "block"])
            if not depth or kind in ("set", "check"):
                if kind == "set":
                    result.append(["set", rng.choice(self.own), self.number(names)])
                else:
                    result.append(self.check(names))
            elif kind == "if":
                result.append(["if", self.test(known), self.statements(names, depth - 1, loop),
                               self.statements(names, depth - 1, loop) if rng.random() < .5
                               else []])
            elif kind == "case":
                values = rng.sample(range(4), rng.randint(1, 3))
                result.append(["case", self.number(known, 1),
                               [(value, self.statements(names, depth - 2 if depth > 1 else 0,
                                                        loop)) for value in values],
                               self.statements(names, 0, loop)])
            elif kind == "for" and not loop:
                result.append(["for", rng.randint(1, 3),
                               self.statements(names + ("i",), depth - 1, True)])
            else:
                name = f"n{next(self.labels)}" if rng.random() < 0.5 else ""
                result.append(["block", name, self.statements(names, depth - 1, loop)])
        return result

    def check(self, names):
        rng = self.rng
        kind = rng.choice(["assert", "assert", "assert", "cover", "assume"])
        test = self.test(names)
        if kind == "assume":
            # Some input must always be left.
            test = ("||", test, ("==", ("name", "c"), ("const", 1)))
        elif kind == "assert" and rng.random() < 0.6:
            test = ("||", test, self.test(names))
        elif kind == "cover" and rng.random() < 0.6:
            test = ("&&", test, self.test(names))
        timing = rng.choice(["", "", "#0 ", "final "])
        steady = timing or not any(name in self.reads for name in self.wires)
        action, ends = ";", False
        if kind == "assert":
            choices = [";", ";", ' else $error("no");']
            if self.can_end and steady:
                choices += [" else $fatal;", " else $finish;", ' else $fatal(1, "end");'] * 2
            action = rng.choice(choices)
            ends = "$f" in action
        one = Check(None, kind, self.current, ends, next(self.place))
        label = f"p{next(self.labels)}" if rng.random() < 0.75 else ""
        return ["check", one, label, timing, test, action]

    def write(self):
        ports = [*(f"input logic {clock}" for clock in self.clocks),
                 *(f"input logic {f'[{width - 1}:0] ' if width > 1 else ''}{name}"
                   for name, width in INPUTS.items())]
        top, children = [f"module m({', '.join(ports)});"], []
        for name, start in self.registers.items():
            top.append(f"  logic [1:0] {name} = {start};")
        if self.wires:
            top.append(f"  logic [1:0] {', '.join(self.wires)};")
        for i, (head, body, child, reads) in enumerate(self.blocks):
            path = f"u{i}." if child else ""
            lines, used = [], set()
            self.print(body, "    ", path, "", lines, used)
            if head == "list":
                head = f"always @({', '.join(name for name in reads if name in used)})"
            lines = [f"  {head} begin", *lines, "  end"]
            if not child:
                top += lines
                continue
            nets = [*(f"input logic {'[1:0] ' if INPUTS.get(name, 2) > 1 else ''}{name}"
                      for name in reads), f"output logic [1:0] w{i}, v{i}"]
            children += [f"module k{i}({', '.join(nets)});", *lines, "endmodule"]
            top.append(f"  k{i} u{i}(.*);")
        for name, value in self.next.items():
            top.append(f"  always_ff @(posedge {self.owner[name]}) {name} <= {text(value)};")
        for label, test in self.concurrent.items():
            top.append(f"  {label}: cover property (@(posedge {self.clocks[0]}) {text(test)});")
        return "\n".join([*children, *top, "endmodule", ""])

    def print(self, body, indent, path, inner, lines, used):
        """The names of blocks belong to a label. Checks without one get a number."""
        def names(e):
            if e[0] == "name":
                used.add(e[1])
            for arg in e[1:]:
                if isinstance(arg, tuple):
                    names(arg)

        for s in body:
            kind = s[0]
            if kind == "set":
                names(s[2])
                lines.append(f"{indent}{s[1]} = {text(s[2])};")
            elif kind == "check":
                _, one, label, timing, test, action = s
                names(test)
                if label:
                    one.label = path + inner + label
                else:
                    self.numbers[path, one.kind] += 1
                    one.label = f"{path}_{one.kind}_{self.numbers[path, one.kind]}"
                self.checks[one.label] = one
                lines.append(f"{indent}{label + ': ' if label else ''}{one.kind} {timing}"
                             f"({text(test)}){action}")
            elif kind == "if":
                names(s[1])
                lines.append(f"{indent}if ({text(s[1])}) begin")
                self.print(s[2], indent + "  ", path, inner, lines, used)
                if s[3]:
                    lines.append(f"{indent}end else begin")
                    self.print(s[3], indent + "  ", path, inner, lines, used)
                lines.append(f"{indent}end")
            elif kind == "case":
                names(s[1])
                lines.append(f"{indent}case ({text(s[1])})")
                for value, part in [*s[2], (None, s[3])]:
                    lines.append(f"{indent}  {'default' if value is None else value}: begin")
                    self.print(part, indent + "    ", path, inner, lines, used)
                    lines.append(f"{indent}  end")
                lines.append(f"{indent}endcase")
            elif kind == "for":
                lines.append(f"{indent}for (int i = 0; i < {s[1]}; i++) begin")
                self.print(s[2], indent + "  ", path, inner, lines, used)
                lines.append(f"{indent}end")
            else:
                name = s[1]
                lines.append(f"{indent}begin{' : ' + name if name else ''}")
                self.print(s[2], indent + "  ", path, inner + (name + "." if name else ""), lines,
                           used)
                lines.append(f"{indent}end")

    def execute(self, body, env, events):
        for s in body:
            if s[0] == "set":
                env[s[1]] = evaluate(s[2], env)
            elif s[0] == "check":
                one = s[1]
                if bool(evaluate(s[4], env)) == (one.kind == "cover"):
                    events.add(one.label)
            elif s[0] == "if":
                self.execute(s[2] if evaluate(s[1], env) else s[3], env, events)
            elif s[0] == "case":
                value = evaluate(s[1], env)
                self.execute(dict(s[2]).get(value, s[3]), env, events)
            elif s[0] == "for":
                for i in range(s[1]):
                    env["i"] = i
                    self.execute(s[2], env, events)
            else:
                self.execute(s[2], env, events)

    def settle(self, state, inputs):
        """The values of all signals and the checks that fail or hit."""
        env = {**dict(zip(self.registers, state)), **dict(zip(INPUTS, inputs))}
        events = set()
        for _, body, _, _ in self.blocks:
            self.execute(body, env, events)
        return env, events

    def table(self):
        """For each state and all legal inputs: what happens there, the next states."""
        self.assumed = {label for label, one in self.checks.items() if one.kind == "assume"}
        self.known = {}
        choices = [edges for n in range(1, len(self.clocks) + 1)
                   for edges in itertools.combinations(self.clocks, n)]
        for state in itertools.product(range(4), repeat=len(self.registers)):
            for inputs in itertools.product(*(range(1 << width) for width in INPUTS.values())):
                env, events = self.settle(state, inputs)
                if events & self.assumed:
                    continue
                for edges in choices or [()]:
                    after = tuple(evaluate(self.next[name], env) if self.owner[name] in edges
                                  else env[name] for name in self.registers)
                    happened = set(events)
                    if self.clocks and self.clocks[0] in edges:
                        happened |= {label for label, test in self.concurrent.items()
                                     if evaluate(test, env)}
                    # Right after the edge the inputs have not changed yet.
                    late = self.settle(after, inputs)[1] if self.clocks else set()
                    self.known.setdefault(state, []).append((happened, late, after))

    def ending(self, label, happened, late, left):
        """Whether the simulation ends before it shows the goal, which is "left" samples later."""
        goal = self.checks.get(label)
        for name, one in self.checks.items():
            if not one.ends:
                continue
            if name in happened and (left or name != label):
                return True
            # What shows right after an edge belongs to the next sample.
            wait = 2 if name == label else 1 if goal else 0
            if name in late and left >= wait:
                return True
        return False

    def first(self, label, clean=False, last=None):
        """The first sample at which the goal happens, or whether a path to "last" is clean."""
        states, seen = {tuple(self.registers.values())}, set()
        for t in itertools.count():
            if last is None and states <= seen:
                return None
            seen |= states
            after = set()
            for state in states:
                for happened, late, following in self.known[state]:
                    if clean and self.ending(label, happened, late, last - t):
                        continue
                    if label in happened and (last is None or t == last):
                        return t
                    after.add(following)
            if t == last:
                return None
            states = after


def replayed(sim, folder, source, goal, name="m0", options=()):
    out = folder / f"replay_{name}_{goal['id']}"
    r = subprocess.run([sys.executable, "-B", REPLAY, folder / name / "report.json", goal["id"],
                        out, "--source", folder / f"{name}.sv", "--sim", sim, *options],
                       capture_output=True, text=True, timeout=120)
    log = (out / "sim.log").read_text() if (out / "sim.log").exists() else ""
    if r.returncode and "not implemented yet" in log:
        return "left out by the simulator"
    check(r.returncode == 0, (source, goal, r, log))
    return "replays"


def generated(exe, rng, sim, counts):
    design = Design(rng)
    source = design.write()
    if not design.checks and not design.concurrent:
        return
    design.table()
    goals = {label: one.kind for label, one in design.checks.items() if one.kind != "assume"}
    goals.update({label: "cover" for label in design.concurrent})
    if not goals:
        return
    first = {label: design.first(label) for label in goals}
    depth = rng.randint(2, 6)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, tmp, "m0", source, "--details", "m", str(depth))
        check(report, (source, p.stderr.splitlines()[-1:]))
        counts["designs"] += 1
        counts["without a clock"] += not design.clocks
        listed = report.get("combinational")
        check(listed != [] and set(listed or []) == set(design.checks), (source, report))
        check(("clocks" in report and not report["clocks"]) == (not design.clocks),
              (source, report))
        found = {goal["id"]: goal for goal in report["properties"]}
        check(found.keys() == goals.keys(), (source, found.keys(), goals))
        for label, goal in found.items():
            sample, kind = first[label], goals[label]
            happens = sample is not None and sample < depth
            wanted = (("FAILED" if happens else "BOUNDED_SAFE") if kind == "assert" else
                      "COVERED" if happens else "NOT_REACHED")
            check(goal["status"] == wanted and goal.get("sample") == (sample if happens else None),
                  (source, goal, sample, depth))
            counts[wanted] += 1
            if not happens:
                continue
            ends = design.first(label, True, sample) is None
            check(("simulation_ends" in goal) == ends, (source, goal, ends))
            counts["simulation ends"] += ends
        shown = [goal for label, goal in found.items() if goal["status"] == "FAILED"
                 and "simulation_ends" not in goal and label in design.checks]
        for goal in rng.sample(shown, min(2, len(shown))) if sim else ():
            counts[replayed(sim, tmp, source, goal)] += 1

        asserts = [label for label, kind in goals.items() if kind == "assert"]
        if not asserts:
            return
        label = rng.choice(asserts)
        k = 1 if not design.clocks else rng.randint(1, 5)
        p, report = run(exe, tmp, "m1", source, "--k-induct", label, "m", str(k))
        status, sample = p.stdout.strip(), first[label]
        if sample is not None and sample < k:
            check(status == "BASE_FAILED" and report["checks"]["base"]["sample"] == sample,
                  (source, label, k, p, report))
        else:
            check(status == "STEP_SAT" and design.clocks or status == "ALL_UNSAT"
                  and sample is None, (source, label, k, p, report))
        counts[status] += 1
        if rng.random() < 0.5:
            p, report = run(exe, tmp, "m2", source, "--find-invariant", label, "m")
            check(p.stdout.strip() == ("FAILED" if sample is not None else "INVARIANT_FOUND"),
                  (source, label, p, report))
            counts[p.stdout.strip()] += 1


CLOCKED = """module m(input logic clk, rst, input logic [3:0] a, b);
  logic [3:0] n; always_ff @(posedge clk or posedge rst) if (rst) n <= 0; else n <= n + a[0];
"""
PLAIN = "module m(input logic [3:0] a, b);\n"
FORMS = (
    # The module without its end, the options, the depth and the samples at which goals happen.
    (PLAIN + "always_comb p: assert (a + b == b + a);", [], 3, {"p": None}),
    # Each statement sees the values that the block has assigned before it.
    (PLAIN + "logic [3:0] y; always_comb begin y = a; p: assert (y == a); y = b;\n"
     "q: assert (y == b); r: assert (y == a); end", [], 3, {"p": None, "q": None, "r": 0}),
    (PLAIN + "function automatic logic [3:0] f(input logic [3:0] x); return x ^ b; endfunction\n"
     "always_comb begin p: assert (f(f(a)) == a); c: cover (f(a) == 9); end", [], 3,
     {"p": None, "c": 0}),
    (PLAIN + "always @(a or b) p: assert (a != b); always @(a) q: assert (a != 3) else "
     "$error(\"%d\", b);", [], 3, {"p": 0, "q": 0}),
    (PLAIN + "for (genvar i = 0; i < 2; i++) begin : g always_comb p: assert (a[i] >= i); end", [],
     3, {"g[0].p": None, "g[1].p": 0}),
    # Assumptions of one block count for all others.
    (PLAIN + "always_comb assume (a < b); always_comb begin p: assert (b != 0);\n"
     "q: assert (b > 1); end", [], 3, {"p": None, "q": 0}),
    (PLAIN + "always_comb begin p: assert (a != b); q: assert (a == a); end", ["--skip=p"], 3,
     {"q": None}),
    (PLAIN + "logic [3:0] w; always_comb p: assert (w == 3);", ["--free=w"], 3, {"p": 0}),
    (PLAIN + "always_comb if (a == 3) p: assert (a == b);", ["--antecedents"], 3, {"p": 0}),
    # Any order of the edges, both edges of one clock, a clock from a register and a gated one.
    ("module m(input logic c, k, a); logic q = 0, r = 0;\nalways_ff @(posedge c) q <= a;\n"
     "always_ff @(posedge k) r <= q; always_comb begin p: assert (!(q && r));\n"
     "e: cover (r && !q); end", [], 6, {"p": 2, "e": 2}),
    ("module m(input logic clk, a); logic q = 0, r = 0;\nalways_ff @(posedge clk) q <= a;\n"
     "always_ff @(negedge clk) r <= q; always_comb begin p: assert (!(q && r));\n"
     "e: cover (r && !q); end", [], 6, {"p": 2, "e": 3}),
    ("module m(input logic clk); logic h = 0, q = 0; always_ff @(posedge clk) h <= !h;\n"
     "always_ff @(posedge h) q <= !q; always_comb p: assert (!(q && !h));", [], 6, {"p": 2}),
    ("module m(input logic clk, e, d); logic l, q = 0; always_latch if (!clk) l = e;\n"
     "wire g = clk & l; always_ff @(posedge g) q <= d; always_comb p: assert (!q);", [], 6,
     {"p": 1}),
    # A reset acts before the sample.
    (CLOCKED + "always_comb begin p: assert (!rst || n == 0); q: assert (n != 9 || b != 0); end",
     [], 3, {"p": None, "q": 0}),
    # Open values: a latch, an X and a net without a driver.
    ("module m(input logic e, input logic [1:0] d); logic [1:0] q; always_latch if (e) q = d;\n"
     "always_comb begin p: assert (!e || q == d); r: assert (q == d); end", [], 3,
     {"p": None, "r": 0}),
    ("module m(input logic a, b); logic y; always_comb begin y = a ? b : 1'bx;\n"
     "p: assert (y === b); q: assert (!a || y === b); end", [], 3, {"p": 0, "q": None}),
    ("module m(input logic e, d, inout wire p); assign p = e ? d : 1'bz;\n"
     "always_comb begin c: assert (!e || p == d); x: assert (p == d); end", [], 3,
     {"c": None, "x": 0}),
    ("module m; logic [3:0] a = 3; always_comb p: assert (a == 3);", [], 3, {"p": None}),
)
REJECTED = (
    (PLAIN + "always @(a) p: assert (a != b);", "the event list of the block lacks b"),
    (PLAIN + "logic [3:0] y; always_comb begin p: assert (y == a); y = a; end",
     "read before blocking assignment: y"),
    ("module m(input logic e, d); logic q; always_latch begin if (e) q = d; p: assert (q); end",
     "read before blocking assignment: q"),
    (CLOCKED + "always_comb p: assert ($past(a) != 3);",
     "sampled functions such as $past need a clock, so use a concurrent assertion"),
    (CLOCKED + "always_comb p: assert (a != 3 || clk);",
     "unknown signal or clock used as data: clk"),
    (PLAIN + "task t; p: assert (a != 3); endtask always_comb t();",
     "unsupported statement in a task"),
    ("module m(input logic clk, e, d); logic q, r;\n"
     "always_latch if (!clk) begin q = e; p: assert (d); end always_ff @(posedge clk) r <= q;",
     "assertions in a latch that a clock opens are not supported"),
    ("module m(input logic clk, a); logic q = 0; always_ff @(posedge clk) q <= a;\n"
     "always @* p: assert (q == 0);",
     "expected always_comb for a block that nothing starts at time 0"),
    (PLAIN + "p: assert property (a != b);", "explicit property clock required"),
    (PLAIN + "always_comb assume (a != b);", "no assertions or cover goals"),
    (PLAIN + "wire y = ^a;", "no assertions or cover goals"),
)
# What ends the simulation, and at which sample the goal and the end are.
ENDINGS = (
    # Combinational logic runs right after the edge that makes n = 2, so none of these has been
    # looked at when the simulation ends. The value 1 comes one edge earlier.
    ("always_comb p: assert (n != 2) else $fatal;", {"p": (2, None), "d": (2, 1), "e": (1, 1)}),
    ("always_comb p: assert final (n != 2) else $fatal;",
     {"p": (2, None), "d": (2, 1), "e": (1, 1)}),
    # An immediate check of the process has run at that edge before.
    ("always_comb p: assert (n != 2) else $finish; always_ff @(posedge clk) i: cover (n == 1);",
     {"p": (2, None), "i": (1, None), "d": (2, 1)}),
    # The input can change in time, but then the failure comes before the edge.
    ("always_comb p: assert final (n != 2 || !x) else $fatal;\n"
     "always_ff @(posedge clk) i: cover (n == 2 && x);", {"p": (2, None), "i": (2, 2)}),
    # No sample has n = 1 with x, but there is such a moment right after the first edge.
    ("assume property (@(posedge clk) x == !n[0]);\n"
     "always_comb p: assert (!x || n == 0) else $fatal;", {"p": (2, 0), "d": (2, 0), "e": (1, 0)}),
    # The process looks at the cover first, but one sample too late.
    ("always_ff @(posedge clk) begin i: cover (n == 2); p: assert (n != 1) else $fatal; end",
     {"p": (1, None), "i": (2, 1), "d": (2, 1)}),
    # Whether the simulation ends after the first edge depends on an X, so the report has it.
    ("wire u = 1'bx; assume property (@(posedge clk) x == !n[0]);\n"
     "always_comb p: assert (!x || n != 1 || !u) else $fatal;", {"d": (2, None, "u")}),
    ("wire u = 1'bx; logic r = 0; always_ff @(posedge clk) r <= u;\n"
     "assume property (@(posedge clk) x == !n[0]);\n"
     "always_comb p: assert (!x || n != 1 || !r) else $fatal;", {"d": (2, None, "u")}),
    # With x at the last edge the X has no influence, so the report prefers this path.
    ("wire u = 1'bx; logic r = 0; always_ff @(posedge clk) r <= u & !x;\n"
     "always_comb p: assert (n != 3 || !r) else $fatal;", {"d": (2, None)}),
    ("wire u = 1'bx; logic r = 0; always_ff @(posedge clk) r <= u & x;\n"
     "always_comb p: assert (n != 3 || !r) else $fatal;", {"d": (2, None)}),
    # Here it does not, and what happens after the last edge does not matter for the process.
    ("wire u = 1'bx; always_comb p: assert (n != 3) else $fatal;\n"
     "always_ff @(posedge clk) i: cover (n == 2 && (x || !u));", {"p": (3, None), "i": (2, None)}),
)


def report_of(exe, tmp, name, body, options, depth):
    p, report = run(exe, tmp, name, body + "\nendmodule\n", *options, "--details", "m", str(depth))
    return p, report


def directed(exe, sim, counts):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for i, (body, options, depth, wanted) in enumerate(FORMS):
            # The replay tool needs a line for each assertion.
            body = re.sub(r" (\w+: assert)", r"\n\1", body)
            p, report = report_of(exe, tmp, f"f{i}", body, options, depth)
            check(report, (body, p.stderr.splitlines()[-1:]))
            goals = {goal["id"]: goal for goal in report["properties"]}
            check({name: goal.get("sample") for name, goal in goals.items()} == wanted,
                  (body, wanted, goals))
            for name, goal in goals.items():
                if goal["status"] == "FAILED" and sim and "unknown_reads" not in goal:
                    start = ["--deposit", "n"] if body.startswith(CLOCKED) else []
                    counts[replayed(sim, tmp, body, goal, f"f{i}", start)] += 1
                if goal["kind"] == "assert":
                    # Without a register one sample is all there is.
                    k = "1" if report.get("clocks") == [] else "9"
                    p, _ = report_of(exe, tmp, f"k{i}{name}", body, [
                        *(one for one in options if one != "--antecedents"), "--k-induct", name],
                                     k)
                    check(p.stdout.strip() == ("ALL_UNSAT" if wanted[name] is None else
                                               "BASE_FAILED"), (body, name, p))
        for i, (body, reason) in enumerate(REJECTED):
            p, _ = report_of(exe, tmp, f"r{i}", body, [], 3)
            line = p.stderr.splitlines()[-1]
            check(p.returncode == 2 and line.startswith(f"invalid or unsupported: {reason}"),
                  (body, p))
        for i, (body, wanted) in enumerate(ENDINGS):
            body = ("module m(input logic clk, x); logic [1:0] n = 0; always_ff @(posedge clk) "
                    f"n <= n + 1;\n{body}\nd: cover property (@(posedge clk) n == 2);\n"
                    "e: cover property (@(posedge clk) n == 1);")
            _, report = report_of(exe, tmp, f"e{i}", body, [], 5)
            goals = {goal["id"]: goal for goal in report["properties"]}
            for name, (sample, end, *unknown) in wanted.items():
                goal = goals[name]
                check(bool(unknown) == ("unknown_reads" in goal), (body, wanted, goal))
                check(goal["sample"] == sample and
                      goal.get("simulation_ends", {}).get("sample") == end, (body, wanted, goal))
        # Reports of other designs have nothing new.
        body = "module m(input logic clk, x); p: assert property (@(posedge clk) x || !x);"
        _, report = report_of(exe, tmp, "plain", body, [], 2)
        check(not {"combinational", "clocks"} & report.keys(), report)
    print(f"Checks in combinational blocks: {len(FORMS)} forms, {len(REJECTED)} rejections and "
          f"{len(ENDINGS)} ends as expected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=8501)
    parser.add_argument("--sim", type=Path, help="kirimasim executable for the replays")
    args = parser.parse_args()
    exe = args.native.resolve(strict=True)
    sim = args.sim and args.sim.resolve(strict=True)
    rng, counts = random.Random(args.seed), Counter()
    directed(exe, sim, counts)
    for _ in range(args.count):
        generated(exe, rng, sim, counts)
    print("Checks in combinational blocks: " +
          ", ".join(f"{value} {name}" for name, value in sorted(counts.items())))


if __name__ == "__main__":
    main()
