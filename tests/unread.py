# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check designs with logic that no register, no output of a check and no clock depends on.

The model cannot say what an undriven signal or bit is, and "===" can tell an X from other values.
Both are fine in wires that nothing reads, since no result can show their values. Random designs have
such expressions at random places. The test follows the names itself. The checker must reject a
design exactly if one of them can matter, and otherwise give the same report as for the design
without the logic that nothing reads.

A vector can also carry a bit without a driver to a place that reads only the others. In random
vectors the test follows each bit by itself. An accepted design must keep its report if a free
input or an X gives the missing bits any value.
"""
import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from random_diff import check

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"


GAP, UNKNOWN = "undriven signal: gap", " has no first value"


class Item:
    """What gives a signal its value. "problems" has the start of each message for what the model
    cannot tell. Items with the same block share one always_comb."""
    def __init__(self, name, text, reads, problems=(), block=None):
        self.name, self.text, self.reads = name, text, set(reads)
        self.problems, self.block = problems, block


def term(rng, names):
    """An expression, what it reads, and why the checker would reject it."""
    some = [rng.choice(names) for _ in range(rng.randint(1, 3))]
    text = some[0]
    for n in some[1:]:
        text = f"({text} {rng.choice(['&', '|', '^'])} {n})"
    kind = rng.random()
    if kind < 0.07:
        # Only two of the bits of "gaps" have a driver. An index can select any bit.
        gap = rng.choice(["gap", "gaps[2]", "gaps[b]", "(^gaps[2:1])"])
        return f"({text} ^ {gap})", some, (GAP, UNKNOWN)
    if kind < 0.09:
        return f"({text} ^ {rng.choice(['gaps[1]', '(^gaps[1:0])'])})", some, ()
    if kind < 0.14:
        # The register s has no first value.
        return rng.choice(["(s === {})", "({} !== s)", "known(s, {})"]).format(some[0]), \
            [some[0], "s"], (UNKNOWN,)
    return text, some, ()


def generated(rng):
    names, items = ["a", "b", "q", "r", "s"], []
    wires = [f"w{i}" for i in range(rng.randint(4, 9))]
    while wires:
        kind, n = rng.random(), wires.pop(0)
        text, reads, problems = term(rng, names)
        if kind < 0.5:
            items.append(Item(n, f"assign {n} = {text};", reads, problems))
        elif kind < 0.7:
            items.append(Item(n, f"child u_{n} (.x({text}), .y({n}), .z());", reads, problems))
        else:
            # Each signal of a block depends only on what gives it a value.
            own = [n, *(wires.pop(0) for _ in range(rng.randint(0, min(2, len(wires)))))]
            for k, m in enumerate(own):
                if k:
                    text, reads, problems = term(rng, names)
                body = f"{m} = {text};"
                if rng.random() < 0.5:
                    when, more, second = term(rng, names)
                    body += f" if ({when}) {m} = !{m};"
                    reads, problems = [*reads, *more], problems + second
                items.append(Item(m, body, reads, problems, n))
            names += own[1:]
        names.append(n)
    for n in "qr":
        text, reads, problems = term(rng, names) if rng.random() < 0.3 else (None, None, ())
        if not text:
            text = rng.choice(names)
            reads = [text]
        items.append(Item(n, f"always_ff @(posedge clk) {n} <= {text};", reads, problems))
    items.append(Item("s", "always_ff @(posedge clk) s <= a;", ["a"]))
    goals = [(rng.choice(names), rng.choice(names)) for _ in range(2)]
    return items, goals, rng.choice(names)


def needed(items, goals):
    """The signals that a register or a goal depends on."""
    of = {item.name: item for item in items}
    todo, seen = [*"qrs", *(n for goal in goals for n in goal)], set()
    while todo:
        n = todo.pop()
        if n in of and n not in seen:
            seen.add(n)
            todo += of[n].reads
    return seen


HEAD = """module child(input logic x, output logic y, z);
  wire inner = x === 1'b1;
  assign y = !x, z = inner;
endmodule
module m(input logic clk, a, b, output logic out);
  logic q = 0, r = 1, s, gap;
  logic [3:0] gaps; assign gaps[1:0] = {a, b};
  function automatic logic known(logic v, w); known = v === w; endfunction
"""


def source(items, goals, out):
    lines = [f"  logic {item.name};" for item in items if item.name.startswith("w")]
    blocks = {}
    for item in items:
        if item.block:
            blocks.setdefault(item.block, []).append(item.text)
        else:
            lines.append(f"  {item.text}")
    lines += [f"  always_comb begin {' '.join(body)} end" for body in blocks.values()]
    lines.append(f"  assign out = {out};")
    for i, (x, y) in enumerate(goals):
        lines += [f"  c{i}: cover property (@(posedge clk) {x} ##1 !{x} && {y});",
                  f"  p{i}: assert property (@(posedge clk) {x} |=> {y});"]
    return HEAD + "\n".join([*lines, "endmodule", ""])


def run(exe, text, folder, name, *proof):
    path = folder / f"{name}.sv"
    path.write_text(text)
    out = folder / name
    p = subprocess.run([exe, "--details", *(proof or ("m", "5")), path, out], capture_output=True,
                       text=True, timeout=60)
    return p, json.loads((out / "report.json").read_text()) if out.exists() and not proof else None


def compare(exe, rng, sim, counts):
    items, goals, out = generated(rng)
    alive = needed(items, goals)
    problems = {one for i in items if i.name in alive for one in i.problems}
    text = source(items, goals, out)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, text, tmp, "m")
        if problems == {UNKNOWN}:
            # The checker follows the X, but not when it checks a candidate.
            check(p.returncode in (0, 1, 4), (text, problems, p))
            p, _ = run(exe, text, tmp, "proof", "--k-induct", "p0", "m", "1")
            check(p.returncode in (0, 1, 4), (text, problems, p))
            p, _ = run(exe, text, tmp, "candidate", "--induct", "p0", "m")
        if problems:
            check(p.returncode == 2 and any(one in p.stderr for one in problems), (text, problems, p))
            counts["rejected"] += 1
            return
        check(p.returncode in (0, 1, 4), (text, p))
        counts["accepted, with a problem that nothing reads" if any(i.problems for i in items)
               else "accepted, without a problem"] += 1
        rest = [i if i.name in alive else Item(i.name, f"assign {i.name} = 0;", []) for i in items]
        _, small = run(exe, source(rest, goals, "0"), tmp, "small")
        brief = [(g["id"], g["status"], g.get("sample")) for g in report["properties"]]
        check(brief == [(g["id"], g["status"], g.get("sample")) for g in small["properties"]],
              (text, brief, small))
        for goal in report["properties"]:
            if sim and "trace" in goal:
                confirm(sim, tmp, "m", goal, text, counts, "--deposit", "s")


def confirm(sim, folder, name, goal, text, counts, *options):
    again = subprocess.run([sys.executable, "-B", REPLAY, folder / name / "report.json", goal["id"],
                            folder / goal["id"], "--sim", sim, "--source", folder / f"{name}.sv",
                            *options], text=True, capture_output=True, timeout=90)
    check(again.returncode == 0, (text, goal, again.stderr))
    counts["replayed"] += 1


class Vectors:
    """Random vectors of four bits, with what each bit reads. A bit of "u" has a driver if its
    place is in "driven"."""

    def __init__(self, rng):
        self.rng = rng
        self.driven = {bit for bit in range(4) if rng.random() < 0.75}
        self.names, self.lines = ["a", "b"], []
        self.reads = {(name, bit): set() for name in "ab" for bit in range(4)}
        self.reads |= {("u", bit): set() for bit in range(4)}
        # What decides which bits of the port the design drives.
        self.drives = set()
        count = rng.randint(3, 8)
        port = rng.randrange(2 * count)
        for i in range(count):
            self.add(f"v{i}")
            if i == port:
                self.share()
        self.goals = []
        for i in range(rng.randint(2, 4)):
            text, needs = self.bit()
            self.goals.append((f"g{i}", text, needs))
        text, self.register = self.bit()
        self.lines.append(f"always_ff @(posedge clk) q <= {text};")
        for i in range(rng.randrange(4)):
            self.lines.append(self.loose(i))

    def loose(self, i):
        """Logic that nothing reads, with a value that can be open for some values of a bit."""
        (x, _), (y, _), (z, _), (v, _) = (self.bit() for _ in range(4))
        return self.rng.choice([
            f"logic l{i}; always_comb if ({x}) l{i} = {y};",
            f"logic l{i}; always @* if ({x}) l{i} = {y};",
            f"wire l{i} = {x} ? 1'bx : {y};",
            f"wire l{i} = {x} === {y};",
            f"wire [2:0] t{i} = {{{v}, a[1:0]}}; wire l{i} = t{i}[{{{x}, {y}}}];",
            f"logic k{i} [3] = '{{0, 1, 0}}; always_ff @(posedge clk) k{i}[a[1:0]] <= b[0]; "
            f"wire l{i} = k{i}[{{{x}, {y}}}];",
            f"tri l{i}; assign l{i} = {x} ? {y} : 1'bz; assign l{i} = {z} ? {v} : 1'bz;"])

    def pick(self):
        return self.rng.choice([*self.names, "u", "u", self.names[-1]])

    def bit(self):
        """One bit that depends on one or more bits of a vector."""
        rng, name = self.rng, self.pick()
        kind = rng.randrange(6)
        if kind < 4:
            place = rng.randrange(4)
            return f"{name}[{place}]", {(name, place)}
        if kind == 4:
            low = rng.randrange(3)
            return f"(^{name}[{low + 1}:{low}])", {(name, low), (name, low + 1)}
        return f"({name} < 4'd{rng.randrange(1, 16)})", {(name, k) for k in range(4)}

    def value(self):
        """A value of four bits, and what each of them needs."""
        rng, name = self.rng, self.pick()
        same = [{(name, k)} for k in range(4)]
        every = set().union(*same)
        kind = rng.randrange(10)
        if kind < 2:
            return name, same
        if kind == 2:
            return f"~{name}", same
        if kind == 3:
            other = self.pick()
            return (f"({name} {rng.choice('&|^')} {other})",
                    [need | {(other, k)} for k, need in enumerate(same)])
        if kind == 4:
            low, width = rng.choice([(0, 3), (1, 3), (0, 2), (2, 2), (3, 1)])
            sign = rng.random() < 0.5
            text = f"{name}[{low + width - 1}:{low}]"
            return (f"4'($signed({text}))" if sign else f"4'({text})",
                    [{(name, low + min(k, width - 1))} if k < width or sign else set()
                     for k in range(4)])
        if kind == 5:
            other, cut = self.pick(), rng.randint(1, 3)
            return (f"{{{other}[{3 - cut}:0], {name}[{cut - 1}:0]}}",
                    [{(name, k)} if k < cut else {(other, k - cut)} for k in range(4)])
        if kind == 6:
            return f"{{2{{{name}[2:1]}}}}", [{(name, 1 + k % 2)} for k in range(4)]
        if kind == 7:
            text, when = self.bit()
            other = self.pick()
            return (f"({text} ? {name} : {other})",
                    [when | need | {(other, k)} for k, need in enumerate(same)])
        if kind == 8:
            return f"({name} {rng.choice('+-')} 4'd{rng.randrange(1, 4)})", [every] * 4
        return f"({name} << 1)", [set(), *same[:3]]

    def add(self, name):
        rng = self.rng
        (text, needs), kind = self.value(), rng.randrange(4)
        if kind == 0:
            when, more = self.bit()
            other, second = self.value()
            self.lines.append(f"always_comb begin {name} = {text}; "
                              f"if ({when}) {name} = {other}; end")
            needs = [a | b | more for a, b in zip(needs, second)]
        elif kind == 1:
            self.lines.append(f"pass u_{name} (.x({text}), .y({name}));")
        else:
            self.lines.append(f"assign {name} = {text};")
        self.reads |= {(name, k): need for k, need in enumerate(needs)}
        self.names.append(name)

    def share(self):
        """An inout port. Something outside drives each bit while the design does not."""
        rng = self.rng
        for part in ([range(4)], [range(2), range(2, 4)], [[k] for k in range(4)])[
                rng.randrange(3)]:
            (when, more), name = self.bit(), self.pick()
            place = f"[{part[-1]}:{part[0]}]"
            self.lines.append(f"assign p{place} = {when} ? {name}{place} : 'z;")
            self.reads |= {("p", k): more | {(name, k)} for k in part}
            self.drives |= more
        self.names.append("p")

    def gaps(self, needs):
        """The bits without a driver on which these depend."""
        # The report shows a port and who drives it if any part of these mentions it.
        names, todo = set(), {name for name, _ in needs}
        while todo:
            names |= todo
            todo = {name for (reader, _), read in self.reads.items() if reader in todo
                    for name, _ in read} - names
        todo, seen = [*needs, *(self.drives if "p" in names else ())], set()
        while todo:
            one = todo.pop()
            if one not in seen:
                seen.add(one)
                todo += self.reads[one]
        return {bit for name, bit in seen if name == "u"} - self.driven

    def source(self, rest="", ports=""):
        names = ", ".join(name for name in self.names if name not in "abp")
        if "p" in self.names:
            ports += ", inout wire [3:0] p"
        lines = [f"logic [3:0] {names}, u; logic q = 0;",
                 *(f"assign u[{bit}] = b[{3 - bit}];" for bit in sorted(self.driven)), rest,
                 *self.lines, *(f"{key}: cover property (@(posedge clk) {text} && a[{i}] != q);"
                                for i, (key, text, _) in enumerate(self.goals))]
        return ("module pass(input logic [3:0] x, output logic [3:0] y); assign y = x; endmodule\n"
                f"module m(input logic clk, input logic [3:0] a, b{ports});\n  " +
                "\n  ".join(filter(None, lines)) + "\nendmodule\n")


def vectors(exe, rng, sim, counts):
    design = Vectors(rng)
    open_ = [bit for bit in range(4) if bit not in design.driven]
    needs = {key: design.gaps(bits) for key, _, bits in design.goals}
    needs[""] = design.gaps(design.register)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, design.source(), tmp, "plain")
        if any(needs.values()):
            found = re.search(r"undriven signal: u(?:\[(\d)(?::(\d))?\])?"
                              r"(?:, needed by property (g\d))? \(", p.stderr)
            check(p.returncode == 2 and found, (design.source(), needs, p))
            high, low, key = found.groups()
            bits = set(range(int(low or high or 0), int(high or 3) + 1))
            # The property is there if leaving it out can help.
            check(bits & needs[key or ""] and not bits & design.driven and
                  bool(key) == (not bits & needs[""]), (design.source(), needs, p))
            counts["vectors rejected"] += 1
            return
        check(p.returncode in (0, 4), (design.source(), p))
        counts["vectors accepted" + ("" if open_ else " without a gap")] += 1
        counts["ports"] += bool(open_) and "p" in design.names
        brief = [(g["id"], g["status"], g.get("sample")) for g in report["properties"]]
        check(not any("unknown_reads" in g for g in report["properties"]), report)
        for value, ports in (("{4{free}}", ", input logic free"), ("4'd0", ""), ("4'd15", ""),
                             ("4'bx", "")):
            rest = f"wire [3:0] rest = {value}; " + " ".join(
                f"assign u[{bit}] = rest[{bit}];" for bit in open_)
            p, other = run(exe, design.source(rest, ports), tmp, f"v{counts['values of gaps']}")
            check(p.returncode in (0, 4) and brief == [
                (g["id"], g["status"], g.get("sample")) for g in other["properties"]],
                (design.source(), rest, brief, other or p))
            counts["values of gaps"] += 1
        # In the simulator the missing bits are X all the time.
        goal = next((g for g in report["properties"] if "trace" in g), None)
        if sim and goal:
            confirm(sim, tmp, "plain", goal, design.source(), counts)


def directed(exe):
    head = "module m(input logic clk, a, output logic o); logic q = 0, s, gap; " \
           "always_ff @(posedge clk) begin s <= a; end "
    for body, message in (
            ("always_ff @(posedge clk or posedge gap) if (gap) q <= 0; else q <= a;",
             "undriven signal: gap"),
            # Without the clocked part only the reset reads the signal.
            ("always_ff @(posedge clk or posedge gap) if (gap) q <= 0;", "undriven signal: gap"),
            ("always_ff @(posedge clk) if (gap) q <= a;", "undriven signal: gap"),
            ("logic [1:0] t; always_ff @(posedge clk) t[s === a] <= a;", "depends on an X"),
            ("logic [3:0] mem [4]; always_ff @(posedge clk) mem[{s === a, a}] <= 1;",
             "depends on an X"),
            ("logic [3:0] big [100000]; always_ff @(posedge clk) big[{s === a, a}] <= 1;", None),
            ("logic l; wire g = clk & l; always_latch if (!clk) l = gap; "
             "always_ff @(posedge g) q <= a;", "undriven signal: gap"),
            ("logic l; wire g = clk & l; always_latch if (!clk) l = gap; "
             "e: cover property (@(posedge g) a);", "undriven signal: gap"),
            ("e: assume property (@(posedge clk) gap);", "undriven signal: gap"),
            ("e: assert property (@(posedge clk) s === a |-> a);", "depends on an X"),
            ("e: assert property (@(posedge clk) a |=> s === a);", "depends on an X"),
            ("e: cover property (@(posedge clk) disable iff (gap) a ##1 a);", "undriven signal: gap"),
            ("e: cover property (@(posedge clk) a ##[1:$] (s === a));", "depends on an X"),
            ("always_ff @(posedge clk) e: assert (s === a);", "depends on an X"),
            ("assign o = $isunknown(s);", None),
            ("wire w = $isunknown(s); e: assert property (@(posedge clk) w);", "depends on an X"),
            ("assign o = gap; wire w = s === o;", None),
            ("logic l; wire g = clk & l; always_latch if (!clk) l = gap;", None),
            # The property gets no blame if the register needs the signal too.
            ("wire [1:0] w; wire v = w[0]; always_ff @(posedge clk) q <= w[1]; "
             "e: cover property (@(posedge clk) v);", "undriven signal: w ("),
            ("wire [1:0] w; wire v = w[0]; always_ff @(posedge clk) q <= a; "
             "e: cover property (@(posedge clk) v);", "undriven signal: w, needed by property e ("),
            # One value goes to places that need a bit of it and to others that need all.
            ("wire [1:0] w; assign w[0] = a; logic x, y; always_comb begin logic [1:0] t; t = w; "
             "x = t[0]; y = ^t; end always_ff @(posedge clk) q <= y; "
             "e: cover property (@(posedge clk) x);", "undriven signal: w[1] ("),
            ("wire [1:0] w; assign w[0] = a; logic x, y; always_comb begin logic [1:0] t; t = w; "
             "x = t[0]; y = ^t; end always_ff @(posedge clk) q <= x; "
             "e: cover property (@(posedge clk) y);",
             "undriven signal: w[1], needed by property e ("),
            # What also looks at moments between two samples needs all bits.
            ("wire [1:0] w, v; assign w[0] = a, v = w; always_ff @(posedge clk or posedge v[0]) "
             "if (v[0]) q <= 0; else q <= a;", "undriven signal: w[1] ("),
            ("wire [1:0] w, v; assign w[0] = s, v = w; always_ff @(posedge clk or posedge v[0]) "
             "if (v[0]) q <= 0; else q <= a;", "undriven signal: w[1] ("),
            ("wire [1:0] w, v; assign w[0] = a, v = w; logic l; wire g = clk & l; always_latch "
             "if (!clk) l = v[0]; always_ff @(posedge g) q <= a;", "undriven signal: w[1] ("),
            ("wire [1:0] w, v; assign w[0] = a, v = w; "
             "e: cover property (@(posedge clk) disable iff (v[0]) a ##1 a);",
             "undriven signal: w[1], needed by property e ("),
            # A word of a large memory counts as a whole, and so does every signal as soon as an
            # X gets to a comparison.
            ("logic [1:0] big [100000]; assign big[1][0] = a; always_ff @(posedge clk) "
             "q <= big[{s, a}][0];", "undriven signal: big"),
            ("logic [1:0] big [100000]; always_ff @(posedge clk) q <= big[{s, a}][0];",
             "undriven signal: big"),
            ("wire [1:0] w, v; assign w[0] = a, v = w; always_ff @(posedge clk) q <= v[0];", None),
            ("wire [1:0] w, v; assign w[0] = a, v = w; always_ff @(posedge clk) q <= v[0]; "
             "e: cover property (@(posedge clk) s === a);", "undriven signal: w[1]"),
            ("function automatic logic bad(logic v); logic known = 0; "
             "for (int i = 0; i < 2; i++) known |= v === i[0]; return !known; endfunction "
             "assign o = bad(s);", None)):
        # Only the check of a candidate rejects these.
        proof = ("--induct", "p", "m") if message and "X" in message else ()
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, f"{head} {body} c: cover property (@(posedge clk) a); "
                            "p: assert property (@(posedge clk) 1); endmodule\n", Path(tmp), "m", *proof)
        check(message in p.stderr and p.returncode == 2 if message else p.returncode == 0,
              (body, message, p))


def unread_choices(exe):
    """Nothing needs these values. Whether one of them is open depends on a missing driver."""
    head = "module m(input logic clk, a, b, input logic [1:0] n, output logic o); " \
           "logic q = 0, r = 0; always_ff @(posedge clk) begin q <= r; r <= 0; end "
    for gap, driver in (("gap", "logic gap;"), ("v[1]", "wire [1:0] w, v = w; assign w[0] = a;")):
        for body in (f"always_comb if ({gap}) o = a;", f"always @* if ({gap}) o = a;",
                     f"always_latch if ({gap}) o = a;", f"assign o = n[{{{gap}, b}}];",
                     f"assign o = {gap} ? 1'bx : a;", f"assign o = {gap} === 1'bx;",
                     "logic k [3]; always_ff @(posedge clk) k[n] <= a; "
                     f"assign o = k[{{{gap}, b}}];",
                     f"assign o = a ? {gap} : 1'bz; assign o = b ? 1'b0 : 1'bz;",
                     f"assign o = {gap} ? a : 1'bz; assign o = b ? 1'b0 : 1'bz;"):
            text = f"{head}{driver} {body} c: cover property (@(posedge clk) a); " \
                   "p: assert property (@(posedge clk) !q); endmodule\n"
            for mode, code in ((("m", "3"), 0), (("--k-induct", "p", "m", "1"), 4),
                               (("--find-invariant", "p", "m"), 0)):
                with tempfile.TemporaryDirectory() as tmp:
                    p, _ = run(exe, text, Path(tmp), "m", *mode)
                    reports = "".join(one.read_text() for one in Path(tmp).glob("m/*.json"))
                check(p.returncode == code and "unknown_reads" not in reports, (text, mode, p))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--sim", type=Path, help="replay the witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=150)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe, rng, counts = args.exe.resolve(), random.Random(args.seed), Counter()
    directed(exe)
    unread_choices(exe)
    for _ in range(args.count):
        compare(exe, rng, args.sim, counts)
        vectors(exe, rng, args.sim, counts)
    print(", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
