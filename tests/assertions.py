# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Forms of assertions that larger designs use.

Random properties with $rose, $fell, $stable, $changed and $past from the first sample on are
compared with a reference for all input histories. Before the first edge the reference takes
the value from the declaration, which is X without one. Random designs with "===" are compared
with the same designs with "==" where nothing can be X and must be rejected everywhere else.
With --sim kirimasim replays the witnesses and looks for X in the accepted designs.
Then the actions of assertions, checks in initial blocks and tables of constants.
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

from combinational import test
from random_diff import check

REJECTED = 2
DEPTH = 3
REPLAY = Path(__file__).resolve().parents[1] / "tools" / "replay.py"
FUNCTIONS = ("$rose", "$fell", "$stable", "$changed", "$past", "$past")


class Signal:
    """A signal of the generated design. The first value is an X if it is None."""
    def __init__(self, name, width, kind, first, declared):
        self.name, self.width, self.kind = name, width, kind
        # What the declaration gives, and what the register has at sample 0.
        self.declared, self.first = declared, first


class Sampled:
    """A random design with sampled functions that can look before the first edge."""
    def __init__(self, rng):
        self.rng = rng
        self.inputs = [Signal("a", 1, "logic", None, None),
                       Signal("b", 1, "bit", None, 0),
                       Signal("d", 1 if rng.random() < 0.5 else 2, "logic", None, None)]
        self.registers = []
        for name in "qr":
            width, kind = rng.randint(1, 2), rng.choice(["logic", "bit"])
            first = rng.randrange(1 << width) if rng.random() < 0.6 else None
            self.registers.append(Signal(name, width, kind, first,
                                         0 if first is None and kind == "bit" else first))
        # An output port gets its first value in the header.
        self.outputs = [r for r in self.registers if rng.random() < 0.4]
        # An always_comb variable or a net. Neither has a value before the first edge.
        kind = rng.choice(["logic", "bit"])
        self.wire = Signal("w", 1, kind, None, 0 if kind == "bit" else None)
        self.wire_from = rng.sample(["a", "b", "q[0]" if self.registers[0].width > 1 else "q"], 2)
        self.wire_op = rng.choice("&|^")
        self.next = {r.name: rng.choice(["d", "a", "b", "q", "r", "w"]) for r in self.registers}
        self.signals = {s.name: s for s in [*self.inputs, *self.registers, self.wire]}
        self.goals = [self.goal(i) for i in range(4)]
        # The condition only cancels attempts. The function still counts all edges.
        self.off = rng.choice(["a", "b"]) if rng.random() < 0.3 else None
        self.assumed = ("rule", "assume", *self.goal(0)[2:]) if (
            not self.off and rng.random() < 0.3) else None

    def argument(self):
        rng = self.rng
        signal = rng.choice(list(self.signals.values()))
        form = rng.randrange(6)
        if form == 0:
            return "!", signal
        if form == 1:
            return "~", signal
        if form == 2 and signal.width == 2:
            return "[1]", signal
        if form == 3:
            return "^", signal, rng.choice([s for s in self.signals.values()
                                            if s.width == signal.width])
        if form == 4:
            return "&", signal, rng.choice([s for s in self.signals.values()
                                            if s.width == signal.width])
        return "", signal

    @staticmethod
    def text(argument):
        form, signal = argument[:2]
        if form == "[1]":
            return signal.name + form
        if form in ("!", "~", ""):
            return form + signal.name
        return f"{signal.name} {form} {argument[2].name}"

    @staticmethod
    def width(argument):
        return 1 if argument[0] in ("!", "[1]") else argument[1].width

    def call(self):
        function, argument = self.rng.choice(FUNCTIONS), self.argument()
        depth = self.rng.randint(1, 2) if function == "$past" else 1
        value = self.rng.randrange(1 << self.width(argument)) if function == "$past" else None
        return function, argument, depth, value

    @classmethod
    def shown(cls, call):
        function, argument, depth, value = call
        text = f"{function}({cls.text(argument)}{f', {depth}' if depth > 1 else ''})"
        return text if value is None else f"{text} == {value}"

    def goal(self, number):
        kind = self.rng.choice(["assert", "cover"])
        before = self.call() if self.rng.random() < 0.6 else None
        # None stands for any number of samples.
        return f"g{number}", kind, before, self.rng.choice([0, 0, 1, 1, None]), self.call()

    def source(self):
        def declared(s):
            return f"{s.kind} {f'[{s.width - 1}:0] ' if s.width > 1 else ''}{s.name}"
        first = {r: declared(r) + ("" if r.first is None else f" = {r.first}")
                 for r in self.registers}
        ports = ", ".join(["input " + declared(s) for s in self.inputs] +
                          ["output " + first[r] for r in self.outputs])
        lines = [f"module m(input logic clk, {ports});"]
        lines += [f"  {first[r]};" for r in self.registers if r not in self.outputs]
        body = f" {self.wire_op} ".join(self.wire_from)
        lines.append(f"  {declared(self.wire)};")
        lines.append(f"  always_comb w = {body};")
        lines += [f"  always_ff @(posedge clk) {n} <= {v};" for n, v in self.next.items()]
        if self.off:
            lines.append(f"  default disable iff ({self.off});")
        for label, kind, before, delay, call in filter(None, [self.assumed, *self.goals]):
            first = self.shown(before) if before else "1"
            if delay is None:
                link = "##[1:$] b " + ("##0" if kind == "cover" else "|->")
            else:
                link = f"##{delay}" if kind == "cover" else ["|->", "|=>"][delay]
            lines.append(f"  {label}: {kind} property (@(posedge clk) {first} {link} "
                         f"{self.shown(call)});")
        return "\n".join(lines + ["endmodule"]) + "\n"

    def histories(self):
        """All values of the signals at each sample."""
        starts = [range(1 << r.width) if r.first is None else [r.first] for r in self.registers]
        each = list(itertools.product(*(range(1 << s.width) for s in self.inputs)))
        for start in itertools.product(*starts):
            for inputs in itertools.product(each, repeat=DEPTH):
                state, rows = dict(zip("qr", start)), []
                for given in inputs:
                    row = state | dict(zip("abd", given))
                    self.settle(row)
                    rows.append(row)
                    state = {r.name: row[self.next[r.name]] % (1 << r.width)
                             for r in self.registers}
                yield rows

    def settle(self, row):
        x, y = (row[name[0]] & 1 for name in self.wire_from)
        row["w"] = {"&": x & y, "|": x | y, "^": x ^ y}[self.wire_op]

    @staticmethod
    def value(argument, row):
        """The value of an argument, or None if any bit is X. row has None for an X."""
        form, signal = argument[:2]
        x = row[signal.name]
        if form in "^&" and form:
            y = row[argument[2].name]
            if form == "&" and 0 in (x, y):
                return 0
            return None if None in (x, y) else x ^ y if form == "^" else x & y
        if x is None:
            return None
        return {"": x, "!": int(x == 0), "~": ~x & ((1 << signal.width) - 1),
                "[1]": x >> 1}[form]

    def results(self, call, rows, t, exact):
        """The possible values of a condition. Without exact a value that depends on an X is open."""
        function, argument, depth, wanted = call
        now = self.value(argument, rows[t])
        if t >= depth:
            before = [self.value(argument, rows[t - depth])]
        else:
            start = {s.name: s.declared for s in self.signals.values()}
            before = [self.value(argument, start)]
            # The checker does not follow single bits, as in "0 & X".
            if not exact and any(s.declared is None for s in argument[1:]):
                before = range(1 << self.width(argument))
        found = set()
        for old in before:
            if function == "$past":
                # A comparison with X is no hit and no success.
                found.add(old == wanted)
            elif function == "$rose":
                found.add(now & 1 == 1 and (old is None or old & 1 == 0))
            elif function == "$fell":
                found.add(now & 1 == 0 and (old is None or old & 1 == 1))
            else:
                found.add((old == now) == (function == "$stable"))
        return found

    def happens(self, goal, rows, end, exact):
        """Whether the cover is hit or the assertion fails at this sample."""
        _, kind, before, delay, call = goal
        if delay is None:
            begins = range(end) if rows[end]["b"] else ()
        else:
            begins = [end - delay] if end >= delay else ()
        if self.off:
            begins = [t for t in begins if not any(row[self.off] for row in rows[t:end + 1])]
        starts = any(not before or True in self.results(before, rows, t, exact) for t in begins)
        return starts and (kind == "cover") in self.results(call, rows, end, exact)

    def legal(self, rows, end, exact):
        """Whether the assumption can hold at this sample."""
        if not self.assumed:
            return True
        _, _, before, delay, call = self.assumed
        if delay is None:
            begins = range(end) if rows[end]["b"] else ()
        else:
            begins = [end - delay] if end >= delay else ()
        starts = all(before and False in self.results(before, rows, t, exact) for t in begins)
        return starts or True in self.results(call, rows, end, exact)

    def expected(self):
        first = {}
        for rows in self.histories():
            ends = [next((t for t in range(DEPTH) if not self.legal(rows, t, exact)), DEPTH)
                    for exact in (False, True)]
            for goal in self.goals:
                for exact in (False, True):
                    for t in range(min(ends[exact], first.get((goal[0], exact), DEPTH))):
                        if self.happens(goal, rows, t, exact):
                            first[goal[0], exact] = t
                            break
        return first


def report_of(exe, source, folder, name, *options, depth=DEPTH):
    """The verdict and, for a bounded check, the report."""
    path = folder / f"{name}.sv"
    path.write_text(source)
    command = [exe, *options, path] if options else [exe, "--details", "m", str(depth), path]
    run = subprocess.run([*command, folder / name], text=True, capture_output=True, timeout=120)
    check(run.returncode in (0, 1, 4) or run.stdout == "INCONSISTENT\n",
          (source, options, run.stderr))
    where = folder / name / "report.json"
    return run.stdout.strip(), json.loads(where.read_text()) if where.exists() else None


def number(value):
    return value if isinstance(value, int) else int(value, 2)


def sampled(exe, rng, sim, counts):
    # Most random assertions fail. Draw again to see more of those that hold.
    for _ in range(rng.choice([1, 6])):
        design = Sampled(rng)
        expected = design.expected()
        if any(g[1] == "assert" and (g[0], False) not in expected for g in design.goals):
            break
    source = design.source()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        verdict, data = report_of(exe, source, tmp, "m")
        if verdict == "INCONSISTENT":
            # Then no history satisfies the assumption at every sample.
            check(not any(all(design.legal(rows, t, True) for t in range(DEPTH))
                          for rows in design.histories()), source)
            counts["contradictions"] += 1
            return
        if rng.randrange(3) == 0:
            second_clock(exe, design, source, tmp, data, counts)
        for goal, got in zip(design.goals, data["properties"]):
            label, kind = goal[:2]
            check(got["id"] == label, source)
            any_x, exact = (expected.get((label, e)) for e in (False, True))
            at = got.get("sample")
            note = f"{source}{label}: {got} {any_x} {exact}"
            # Every real hit counts, and nothing that no value of an X could cause.
            check(at is not None or exact is None, note)
            if at is None:
                counts["goals that never happen"] += 1
                bounded(exe, design, goal, source, tmp, None, counts)
                continue
            check(any_x is not None and any_x <= at and (exact is None or at <= exact), note)
            rows = [{n: number(v) for n, v in row.items()} for row in got["trace"]]
            for row in rows:
                design.settle(row)
            unknown = got.get("unknown_reads", [])
            check(all(set(read) == {"before_start", "sample"} for read in unknown), note)
            check(design.happens(goal, rows, at, not unknown), note)
            check(all(design.legal(rows, t, not unknown) for t in range(at + 1)), note)
            # Without an X in any argument there is no doubt.
            calls = [c for c in (goal[2], goal[4], *(design.assumed or ())[2::2]) if c]
            plain = all(s.declared is not None for c in calls for s in c[1][1:])
            check(not plain or not unknown and at == exact, note)
            counts["hits with an X" if unknown else "hits"] += 1
            if at == 0 and not unknown:
                counts["at the first sample"] += 1
            bounded(exe, design, goal, source, tmp, at, counts)
            # In simulation a two-state register without a first value starts with 0.
            if any(r.first is None and r.kind == "bit" and rows[0][r.name]
                   for r in design.registers):
                counts["not reachable in simulation"] += 1
            elif sim and not unknown:
                replay(sim, design, label, tmp, counts)


def second_clock(exe, design, source, tmp, wanted, counts):
    """A clock without an edge must not change anything, although the samples are its as well."""
    source = source.replace("input logic clk,", "input logic clk, other,").replace(
        "endmodule", "  still: assume property (@(posedge other) 0);\nendmodule")
    verdict, data = report_of(exe, source, tmp, "two")
    found = [(p["id"], p["status"], p.get("sample")) for p in data["properties"]]
    check(found == [(p["id"], p["status"], p.get("sample")) for p in wanted["properties"]],
          f"{source}{found}")
    for label, kind, *_ in design.goals:
        if kind == "assert":
            for name, options in (("k", ("--k-induct", label, "m", "3")),
                                  ("i", ("--find-invariant", label, "m"))):
                one, _ = report_of(exe, design.source(), tmp, f"{name}1_{label}", *options)
                two, _ = report_of(exe, source, tmp, f"{name}2_{label}", *options)
                # The base of k-induction ends at another sample, so only one of them may reach the
                # end of all paths after a failure. The step sees other states.
                check(one == two or name == "k" and (
                    "STEP_SAT" in (one, two) or {one, two} == {"INCONSISTENT", "BASE_FAILED"}),
                      f"{source}{label} {options} {one} {two}")
    counts["with a second clock"] += 1


def replay(sim, design, label, tmp, counts):
    states = [part for r in design.registers if r.first is None and r.kind == "logic"
              for part in ("--deposit", r.name)]
    run = subprocess.run([sys.executable, "-B", REPLAY, tmp / "m/report.json", label,
                          tmp / f"replay_{label}", "--sim", sim, "--source", tmp / "m.sv", *states],
                         text=True, capture_output=True, timeout=60)
    log = tmp / f"replay_{label}" / "sim.log"
    if run.returncode and log.exists() and "not implemented yet" in log.read_text():
        counts["not supported by the simulator"] += 1
        return
    check(run.returncode == 0, (tmp / "m.sv").read_text() + label + run.stderr)
    counts["replayed"] += 1


def bounded(exe, design, goal, source, tmp, at, counts):
    """The proofs must agree with the bounded search, which the reference has checked."""
    label, kind = goal[:2]
    if kind == "cover":
        return
    # Everything that matters happens within a few samples of the first one.
    verdict, data = report_of(exe, source, tmp, f"long_{label}", depth=8)
    at = next(p.get("sample") for p in data["properties"] if p["id"] == label)
    # The proofs also look for assumptions that contradict each other after the failure.
    ended = {"INCONSISTENT"} & {verdict}
    proof, _ = report_of(exe, source, tmp, f"k_{label}", "--k-induct", label, "m", "3")
    if at is None or at < 3:
        wanted = {"ALL_UNSAT", "STEP_SAT"} if at is None else {"BASE_FAILED"}
        check(proof in wanted | ended, f"{source}{label} {at} {proof}")
    counts["k-induction " + proof] += 1
    found, _ = report_of(exe, source, tmp, f"i_{label}", "--find-invariant", label, "m")
    check(found in {"INVARIANT_FOUND" if at is None else "FAILED"} | ended,
          f"{source}{label} {at} {found}")
    counts["searches"] += 1


class Origins:
    """A random design and which of its signals can be X although every input has a value."""
    def __init__(self, rng):
        self.rng = rng
        self.lines, self.unsure, self.names = [], set(), ["a", "b", "x", "y"]
        registers = [f"q{i}" for i in range(4)]
        first = {n: rng.random() < 0.9 for n in registers}
        for n in registers:
            self.lines.append(f"  logic [1:0] {n}{f' = {rng.randrange(4)}' if first[n] else ''};")
        self.unsure |= {n for n in registers if not first[n]}
        # What can carry an X from one signal to another.
        self.reads = {}
        names = [*self.names, *registers]
        for i in range(5):
            name = f"w{i}"
            value, used = self.expression(names)
            form = rng.randrange(16)
            if form == 0:
                self.unsure.add(name)
                value = f"b[0] ? 2'b1x : {value}"
            elif form == 1:
                # Some values of the index select nothing.
                self.lines.append(f"  logic [2:0] v{i}; assign v{i} = {{b[0], {used[0]}}};")
                self.unsure.add(name)
                value = f"{{1'b0, v{i}[a]}}"
            if rng.random() < 0.5:
                self.lines.append(f"  wire [1:0] {name} = {value};")
            else:
                other, more = self.expression(names)
                condition, third = self.expression(names)
                self.lines.append(f"  logic [1:0] {name}; always_comb begin {name} = {value}; "
                                  f"if ({condition} == 1) {name} = {other}; end")
                used += more + third
            self.reads[name] = used
            names.append(name)
        for n in registers:
            value, used = self.expression(names)
            form = rng.randrange(3)
            if form == 0:
                self.lines.append(f"  always_ff @(posedge clk) {n} <= {value};")
            elif form == 1:
                guard, more = self.expression(names)
                used += more
                self.lines.append(f"  always_ff @(posedge clk) if ({guard} != 0) {n} <= {value};")
            else:
                self.lines.append(f"  always_ff @(posedge clk or posedge rst) if (rst) {n} <= 2; "
                                  f"else {n} <= {value};")
            self.reads[n] = used
        changed = True
        while changed:
            more = {n for n, used in self.reads.items() if self.unsure & set(used)}
            changed = not more <= self.unsure
            self.unsure |= more
        self.names = names

    def expression(self, names):
        x, y = self.rng.choice(names), self.rng.choice(names)
        form = self.rng.randrange(5)
        return (f"({x} {'+^&|-'[form]} {y})", [x, y]) if form else (x, [x])

    def source(self, goals):
        return "\n".join(["module m(input logic clk, rst, input logic [1:0] a, b, x, y);",
                          *self.lines, *goals, "endmodule"]) + "\n"


def origins(exe, rng, sim, counts):
    """Read "===" and $isunknown as "==" and 0 only where no X can reach them."""
    design = Origins(rng)
    for _ in range(4):
        (left, used), (right, more) = (design.expression(design.names) for _ in range(2))
        operator = rng.choice(["===", "!=="])
        forms = [f"  g: assert property (@(posedge clk) {left} OP {right});",
                 f"  wire same = {left} OP {right}; g: cover property (@(posedge clk) same);",
                 f"  g: assert property (@(posedge clk) disable iff ((rst) !== '0) {left} OP {right});"]
        text = rng.choice(forms)
        test_it = rng.random() < 0.3
        if test_it:
            text, more = f"  g: assert property (@(posedge clk) !$isunknown({left}));", []
        given = design.source([text.replace("OP", operator)])
        if design.unsure & set(used + more):
            # The check of a candidate does not follow the X.
            test(exe, given.replace("cover property", "assert property"), REJECTED, candidate="g",
                 message=f"the result of {'$isunknown' if test_it else operator} depends on an X: ")
            counts["with an X"] += 1
            continue
        plain = "1" if test_it else None
        other = design.source([text.replace("OP", operator[:2]).replace("!==", "!=")
                               if plain is None else
                               "  g: assert property (@(posedge clk) 1);"])
        got, wanted = (test(exe, s, None, depth=4) for s in (given, other))
        check([(p["status"], p.get("sample")) for p in got["properties"]]
              == [(p["status"], p.get("sample")) for p in wanted["properties"]], given)
        counts["without an X"] += 1
        if sim:
            never_unknown(sim, design, sorted(set(used + more)), rng, counts)


def never_unknown(sim, design, names, rng, counts):
    """Look for an X in a simulation with random inputs."""
    checks = "\n".join(f"  always @(posedge clk) if ($isunknown(dut.{n})) $display(\"X {n}\");"
                       for n in names if n not in "abxy")
    bench = f"""module tb;
  logic clk = 0, rst = 0; logic [1:0] a = 0, b = 0, x = 0, y = 0;
  m dut(.*);
{checks}
  initial begin
    repeat (200) begin
      {{a, b, x, y}} = 8'($urandom); rst = $urandom % 8 == 0;
      #5 clk = 1; #5 clk = 0;
    end
    $display("done"); $finish;
  end
endmodule
"""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "x.sv"
        path.write_text(design.source([]) + bench)
        run = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb",
                              f"--seed={rng.randrange(1000)}", path], cwd=tmp, text=True,
                             capture_output=True, timeout=60)
        lines = run.stdout.split("\n")
        check("done" in lines and not any(line.startswith("X ") for line in lines),
              path.read_text() + run.stdout[:300] + run.stderr[:300])
        counts["simulated"] += 1


def body(text, before=""):
    return (f"{before}module m(input logic clk, rst, a, b, input logic [1:0] d);\n"
            f"  logic q = 0; always_ff @(posedge clk) q <= a;\n  {text}\nendmodule")


GOAL = " p: assert property (@(posedge clk) q == q);"


def statuses(exe, text, code=0, depth=3, before=""):
    data = test(exe, body(text, before), code, depth=depth)
    return [(p["status"], p.get("sample")) for p in data["properties"]]


def first_hits(exe, goals):
    """Goals that happen at the first sample, and whether the report has to name an X."""
    lines = ["function logic [1:0] f(logic [1:0] x); return x + 1; endfunction "
             "logic s [3] = '{0, 1, 0}; logic r, t; initial t = 1; logic e = 1; initial e = 0; always @(posedge clk) begin "
             "r <= a; t <= a; e <= b; end"]
    lines += [f"g{i}: cover property (@(posedge clk) {text});" for i, text in enumerate(goals)]
    data = test(exe, body("\n  ".join(lines)), 0, ("--details",))
    for got, (text, open_value) in zip(data["properties"], goals.items()):
        check((got["sample"] == 0 and bool(got.get("unknown_reads")) == open_value)
              if open_value is not None else got["sample"] > 0, (text, got))


def proofs(exe, text, sample, more=""):
    """A failure that comes after the first samples, where the function has its usual value."""
    source = body(f"logic [5:0] n = 0; always_ff @(posedge clk) n <= n + 1; bit [1:0] w; "
                  f"always_comb w = d; {more} p: assert property (@(posedge clk) {text});")
    data = test(exe, source, 1, depth=64)
    check(data["properties"][0]["sample"] == sample, (text, data["properties"][0]))
    with tempfile.TemporaryDirectory() as tmp:
        step, _ = report_of(exe, source, Path(tmp), "k", "--k-induct", "p", "m", "1")
        # The base has only the first sample.
        check(step == "STEP_SAT", (text, step))
        found, _ = report_of(exe, source, Path(tmp), "i", "--find-invariant", "p", "m")
        check(found == "FAILED", (text, found))


def directed(exe, sim):
    # A pulse can begin at the first sample.
    check(statuses(exe, "p: assert property (@(posedge clk) $rose(a) |=> !a);", 1)
          == [("FAILED", 1)], "pulse")
    # An initialized register has no edge there.
    check(statuses(exe, "c: cover property (@(posedge clk) $changed(q)); "
                        "n: assert property (@(posedge clk) !$rose(q) || $past(a));")
          == [("COVERED", 1), ("BOUNDED_SAFE", None)], "register")
    # What is X at the start does not count as a value, and nothing else counts as X.
    first_hits(exe, {
        # The register can still be X, and then it is stable.
        "$changed(r)": True, "$changed(a)": False, "$rose(a ^ r)": True, "$rose(a ^ b)": False,
        # Only the declaration counts, not the initial block.
        "$past(t) == 0": True, "$past(e) == 1": False,
        # Here the X does not reach every bit.
        "$fell(a & q)": True, "$fell(a & b)": False, "$fell(a == 2)": True, "$fell(a == b)": False,
        "$past(f(q)) == 1": False, "$past(f(q)) != 1": None, "$past(f(d)) == 3": True,
        "d == 3 && $changed(a ^ s[d])": True, "d != 3 && $changed(a ^ s[d])": True,
        "$changed(d[1])": False, "$past(d) == 2": True, "$past(1'(d[1] | 1)) == 0": True,
    })
    for text, sample in (("$past(w[1]) == 0", 1), ("$past(w) == 0", 1), ("$past(n) != 9", 10),
                         ("$past(n, 3) != 9", 12), ("n != 40 || $past(n, 2) == 1", 40)):
        proofs(exe, text, sample)
    # Each bit of a wire has its own driver.
    proofs(exe, "$past(v[1]) == 0", 1, "bit [1:0] v; assign v[0] = a; assign v[1] = b;")
    # A pulse cancels attempts, but it does not take the edges before it away. With a second
    # clock the search counts these edges.
    pulse = ("module m(input logic clk, other, rst, a); bit w; assign w = a && !rst; logic q = 1, z; "
             "always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else q <= 1; "
             "always_ff @(posedge other) z <= a; "
             "p: assert property (@(posedge clk) disable iff (rst) "
             "$past(w) |-> q); endmodule")
    check(test(exe, pulse, 1)["properties"][0]["sample"] == 1, "pulse")
    test(exe, body("logic [1:0] t [3] = '{default: 0}; always_ff @(posedge clk) if (d < 3) t[d] <= d; "
                   "p: assert property (@(posedge clk) t[d] === t[d]);"), REJECTED, candidate="p",
         message="the result of === depends on an X: an index can lie outside t")
    # Procedures and the design cannot use the value before the first edge.
    test(exe, body("always_ff @(posedge clk) p: assert ($rose(a) == a);"), REJECTED,
         message="sampled functions require a guard that is false at sample 0")
    test(exe, body("wire w = $rose(a);" + GOAL), REJECTED,
         message="sampled functions are only supported in assertions")
    # Actions that only print.
    for action in ('$info("ok"); else $error("%0t %m: %0d", $time, d);', 'else $fatal(1, "x");',
                   'begin $display("x"); $write("y"); end else begin $warning("z"); end',
                   "else;", 'else begin : named $error; end'):
        check(statuses(exe, f"p: assert property (@(posedge clk) q == $past(q) || 1) {action} "
                            f"m: assume property (@(posedge clk) 1) {action}")
              == [("BOUNDED_SAFE", None)], action)
    check(statuses(exe, "c: cover property (@(posedge clk) a) $display(\"hit\");")
          == [("COVERED", 0)], "cover")
    only = "the action of a property can only print messages"
    for action in ("else n = 1;", "n = 1;", "else begin $error; n++; end", "else $finish;",
                   'else $error("%0d", n++);', 'else if (a) $error("x");'):
        test(exe, body(f"int n; p: assert property (@(posedge clk) a) {action}"),
             REJECTED, message=only)
    # Checks in initial blocks, with what the block has assigned before.
    fine = ("initial begin logic [3:0] seen; seen = 0; for (int i = 0; i < 4; i++) "
            "seen[(i + 1) % 4] = 1; all: assert (&seen); some: assert (^seen == 0 && |seen); end")
    check(statuses(exe, fine + GOAL) == [("BOUNDED_SAFE", None)], fine)
    test(exe, body(fine.replace("% 4", "% 2") + GOAL), REJECTED,
         message="a check in an initial block fails")
    half = fine.replace("% 4", "% 2")
    test(exe, body(half.replace("&seen", "seen[0] && seen[2]") + GOAL), REJECTED,
         message="a check in an initial block fails")
    check(statuses(exe, half.replace("&seen", "seen[0] && seen[1]") + GOAL)
          == [("BOUNDED_SAFE", None)], half)
    late = "logic w; assign w = 1; initial begin #1ps; now: assert (w === 1'b1); end"
    check(statuses(exe, late + GOAL) == [("BOUNDED_SAFE", None)], late)
    test(exe, body(late.replace("w = 1;", "w = 0;") + GOAL), REJECTED,
         message="a check in an initial block fails")
    test(exe, body(late.replace("w = 1;", "w = a;") + GOAL), REJECTED,
         message="a check after a delay in an initial block can only read constants, not a")
    test(exe, body(late.replace("assign w = 1;", "") + GOAL), REJECTED,
         message="undriven signal: w")
    test(exe, body(late.replace("#1ps;", "#1ps; w2 = 1;").replace("logic w;", "logic w, w2;")
                   + GOAL), REJECTED, message="unsupported statement in an initial block")
    test(exe, body("initial begin always_true: assert (a); end" + GOAL), REJECTED,
         message="expected a check of constants in an initial block")
    skipped = "localparam N = 3; initial if (N == 4) c: assert (0); else d: assert (N > 2);"
    check(statuses(exe, skipped + GOAL) == [("BOUNDED_SAFE", None)], skipped)
    test(exe, body("initial begin int n; n = 1; c: assert (n == 1) else n = 2; end" + GOAL),
         REJECTED, message=only)
    # An option of the simulator that only a message uses.
    option = 'initial begin logic on; void\'($value$plusargs("on=%0b", on)); if (on) $display; end'
    check(statuses(exe, option + GOAL) == [("BOUNDED_SAFE", None)], option)
    test(exe, body("logic k; " + option.replace("$display;", "k = 1;")
                   + " always @(posedge clk) k <= a;" + GOAL), REJECTED,
         message="read before blocking assignment: on")
    test(exe, body("logic k; " + option.replace("$display;", "k = 1;").replace("void", "on = 0; void")
                   + " always @(posedge clk) k <= a;" + GOAL), REJECTED,
         message="read before blocking assignment: on")
    test(exe, body("logic on; initial void'($value$plusargs(\"on=%0b\", on)); "
                   "always @(posedge clk) on <= a;" + GOAL), REJECTED,
         message="unsupported call of $value$plusargs")
    test(exe, body('if (1) begin : g if (0) $error("x"); end '
                   'always_comb if (0) $error("never"); else if (1) $error("here");' + GOAL),
         REJECTED, message="unsupported call of $error")
    # The first value of a register rules nothing out.
    test(exe, body('always @(posedge clk) if (q) $error("x");' + GOAL), REJECTED,
         message="unsupported call of $error")
    # The value of $past can be an X itself.
    test(exe, body("p: assert property (@(posedge clk) $past(a) !== 1'b1);"), REJECTED, candidate="p",
         message="the result of !== depends on an X: there is an X at ")
    check(statuses(exe, "p: assert property (@(posedge clk) $past(q) === 1'b0 || q == q);")
          == [("BOUNDED_SAFE", None)], "past")
    # Tables: from an initial block, from a declaration and from a package.
    table = ("logic [2:0] t [4], one = 5; initial for (int i = 0; i < 4; i++) t[i] = i * 3; "
             "p: assert property (@(posedge clk) t[d] == 3'(d * 3) && one == 5);")
    check(statuses(exe, table) == [("BOUNDED_SAFE", None)], table)
    data = test(exe, body(table))
    check(set(data["signals"]) >= {"d"} and not any(n.startswith("t[") for n in data["signals"]),
          data["signals"])
    check(statuses(exe, "p: assert property (@(posedge clk) k::T[d] == d + 1);", 1,
                   before="package k; localparam logic [2:0] T [3] = '{1, 2, 3}; endpackage\n")
          == [("FAILED", 0)], "package")
    check(statuses(exe, "p: assert property (@(posedge clk) d < 3 |-> k::T[d] == d + 1);",
                   before="package k; localparam logic [2:0] T [3] = '{1, 2, 3}; endpackage\n")
          == [("BOUNDED_SAFE", None)], "package")
    # Bits that keep their first value.
    check(statuses(exe, "logic [2:0] t = 5; always_ff @(posedge clk) t[0] <= a; "
                        "p: assert property (@(posedge clk) t[2:1] == 2); "
                        "c: cover property (@(posedge clk) t == 4);")
          == [("BOUNDED_SAFE", None), ("COVERED", 1)], "bits")
    # Before the first edge $past gives what the declaration says, also for a constant.
    check(statuses(exe, "logic one = 1; logic [1:0] t [2] = '{1, 2}; p: assert property "
                        "(@(posedge clk) $past(one) && $stable(one)); "
                        "n: assert property (@(posedge clk) $past(t[1]) == 2);", 1)
          == [("BOUNDED_SAFE", None), ("FAILED", 0)], "constants")
    # A table with more words than the model has registers for.
    large = ("logic [7:0] t [20000]; initial for (int i = 0; i < 20000; i++) t[i] = 8'h5a; "
             "p: assert property (@(posedge clk) t[{d, 12'd9}] == 8'h5a);")
    check(statuses(exe, large) == [("BOUNDED_SAFE", None)], large)
    # Text as a number.
    check(statuses(exe, "localparam logic [15:0] T = \"ab\"; "
                        "p: assert property (@(posedge clk) T == 16'(\"ab\") && T[7:0] == \"b\");")
          == [("BOUNDED_SAFE", None)], "text")
    # A proof depends on the value of a table.
    with tempfile.TemporaryDirectory() as tmp:
        for name, options in (("k", ("--k-induct", "p", "m", "1")), ("i", ("--find-invariant", "p", "m"))):
            verdict, _ = report_of(exe, body(table), Path(tmp), name, *options)
            check(verdict == {"k": "ALL_UNSAT", "i": "INVARIANT_FOUND"}[name], verdict)
    if sim:
        actions(exe, sim)


def actions(exe, sim):
    """Failures that only the message of the action shows."""
    source = body("""p: assert property (@(posedge clk) d != 2 || !q) else begin
    $display("note"); $error("%0t [%m]\\n d=%0d", $time, $sampled(d)); end
  f: assert property (@(posedge clk) d != 3 || !q) else $fatal(1, "bad");
  s: assert property (@(posedge clk) d != 1 || !q) else $display("silent");
  o: assert property (@(posedge clk) d != 0 || !q);""")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        report_of(exe, source, tmp, "m")
        for label in "pfso":
            run = subprocess.run([sys.executable, "-B", REPLAY, tmp / "m/report.json", label,
                                  tmp / label, "--sim", sim, "--source", tmp / "m.sv"], text=True,
                                 capture_output=True, timeout=60)
            check(run.returncode == (label == "s"), (label, run.stderr))
            check(label != "s" or "could not confirm the labeled assertion" in run.stderr, run)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay the witnesses")
    args = parser.parse_args()
    exe, rng, counts = args.exe.resolve(), random.Random(args.seed), Counter()
    directed(exe, args.sim)
    for _ in range(args.count):
        sampled(exe, rng, args.sim, counts)
        origins(exe, rng, args.sim, counts)
    print(", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
