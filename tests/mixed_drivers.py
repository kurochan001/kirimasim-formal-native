# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check signals of which some bits are registers and others combinational.

Random designs have several fields, each a register or combinational. One version declares a signal
for each field. In the other one all fields are parts of one vector, structure or array, which
clocked and combinational logic write in different ways, also with loops, with an index from an
input and through concatenations. All modes must give the same verdicts and samples for both.
Every bit of a register must be in the report under a name that selects it in the source.
A register in a child can have the name of a signal of the parent. Then its place in the child must
be in the report as well.
With --sim the witnesses are replayed.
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
from skip import run

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
SHAPES = ("vector", "ascending", "struct", "packed", "array", "ascending array")


class Field:
    def __init__(self, number, width, register):
        self.name, self.width, self.register = f"f{number}", width, register
        # The place of the lowest bit in the common signal and the name of the part there.
        self.low, self.text, self.start, self.reset = 0, "", None, None


class Design:
    def __init__(self, rng, plain):
        self.rng, self.shape = rng, rng.choice(SHAPES)
        # kirimasim 0.7.1 runs no variable that always_ff and another process assign. It rejects
        # a first value or a write with a variable index beside a continuous assignment, and
        # properties with words of an array.
        self.plain = plain
        count = rng.randint(2, 5)
        same = rng.randint(1, 3) if self.shape in SHAPES[3:] else None
        kinds = [True, False, *(rng.random() < 0.6 for _ in range(count - 2))]
        rng.shuffle(kinds)
        self.fields = [Field(i, same or rng.randint(1, 3), kind) for i, kind in enumerate(kinds)]
        self.first, self.width = rng.choice([0, 0, 1, 3]), sum(f.width for f in self.fields)
        self.place()
        self.registers = [f for f in self.fields if f.register]
        self.wires = [f for f in self.fields if not f.register]
        self.clocked, self.start = rng.choice(["posedge clk", "posedge clk or posedge rst"]), False
        # What each version writes, in the same order.
        self.apart, self.joint = [], []
        self.write_wires()
        self.write_registers()
        self.goals = [self.goal(i) for i in range(4)]

    def place(self):
        """Give each field its bits. Field 0 is on the right."""
        low, first, last = 0, self.first, self.first + self.width - 1
        for i, f in enumerate(self.fields):
            f.low = low
            high = low + f.width - 1
            if self.shape == "struct":
                f.text = "v." + f.name
            elif self.shape in ("vector", "ascending"):
                ends = (first + high, first + low) if self.shape == "vector" else \
                    (last - high, last - low)
                f.text = f"v[{ends[0]}]" if f.width == 1 else f"v[{ends[0]}:{ends[1]}]"
            else:
                f.text = f"v[{self.index(i)}]"
            low += f.width

    def index(self, number):
        count = len(self.fields)
        return self.first + (count - 1 - number if "ascending" in self.shape else number)

    def declaration(self):
        first, count, width = self.first, len(self.fields), self.fields[0].width
        start = f" = {self.width}'d{self.start}" if self.start is not False else ""
        if self.shape == "vector":
            return f"logic [{first + self.width - 1}:{first}] v{start};"
        if self.shape == "ascending":
            return f"logic [{first}:{first + self.width - 1}] v{start};"
        if self.shape == "struct":
            parts = " ".join(f"logic [{f.width - 1}:0] {f.name};" for f in reversed(self.fields))
            return f"struct packed {{{parts}}} v{start};"
        if self.shape == "packed":
            return f"logic [{first + count - 1}:{first}][{width - 1}:0] v{start};"
        ends = [first, first + count - 1]
        left, right = ends if "ascending" in self.shape else ends[::-1]
        return f"logic [{width - 1}:0] v [{left}:{right}];"

    def value(self, names, depth=2):
        """An expression over inputs and fields, as a text with marks for the fields."""
        rng = self.rng
        if not depth or rng.random() < 0.25:
            return rng.choice(["a", "b", "d", "d[1]", *(f"<{f.name}>" for f in names)] +
                              [f"<{f.name}>" for f in names])
        if rng.random() < 0.2:
            return f"(a ? {self.value(names, depth - 1)} : {self.value(names, depth - 1)})"
        left, right = self.value(names, depth - 1), self.value(names, depth - 1)
        return f"({left} {rng.choice('+-^&|')} {right})"

    def add(self, text, joint=None):
        self.apart.append(text)
        self.joint.append(joint or text)

    def write_wires(self):
        rng, known = self.rng, list(self.registers)
        blocks = rng.random() < 0.5 and not self.plain
        if self.registers and blocks and self.shape not in SHAPES[4:] and rng.random() < 0.6:
            self.start = rng.getrandbits(self.width)
            for f in self.registers:
                f.start = self.start >> f.low & (1 << f.width) - 1
        for f in self.wires:
            value = self.value(known)
            known.append(f)
            size = f.width
            if blocks and rng.random() < 0.3:
                body = f"if (b) <{f.name}> = {size}'({value}); else <{f.name}> = {size}'d1;"
                self.add(f"always_comb begin {body} end")
            elif rng.random() < 0.3 and size > 1:
                # Each bit on its own.
                for i in range(size):
                    text = f"1'({size}'({value}) >> {i})"
                    self.add(f"assign {f.name}[{i}] = {text};" if not blocks else
                             f"always_comb {f.name}[{i}] = {text};",
                             f"{'always_comb' if blocks else 'assign'} "
                             f"{self.bit(f, i)} = {text};")
            else:
                self.add(f"{'always_comb' if blocks else 'assign'} <{f.name}> = {size}'({value});")

    def bit(self, f, i):
        """One bit of a field in the common signal."""
        if self.shape in ("vector", "ascending"):
            at = f.low + i if self.shape == "vector" else self.width - 1 - f.low - i
            return f"v[{self.first + at}]"
        return f"{f.text}[{i}]"

    def write_registers(self):
        rng, left = self.rng, list(self.registers)
        for f in left:
            if "rst" in self.clocked:
                f.reset = rng.getrandbits(f.width)
                if f.start is not None:
                    f.reset = f.start
            elif f.start is None and self.shape in SHAPES[4:] and rng.random() < 0.6:
                f.start = rng.getrandbits(f.width)
                self.add(f"initial <{f.name}> = {f.width}'d{f.start};")
        while left:
            f = left.pop(rng.randrange(len(left)))
            group = [f]
            if left and rng.random() < 0.5:
                group.append(left.pop(rng.randrange(len(left))))
            values = [self.value(self.fields) for _ in group]
            plain = [f"<{g.name}> <= {g.width}'({v});" for g, v in zip(group, values)]
            apart, joint, r = " ".join(plain), None, rng.random()
            if len(group) == 2 and self.shape in SHAPES[3:] and r < 0.6 and not self.plain:
                # An index from an input selects one of the two.
                f, g = sorted(group, key=lambda one: self.index(self.fields.index(one)))
                low, high = (self.index(self.fields.index(one)) for one in (f, g))
                value = f"{f.width}'({values[0]})"
                apart = f"if (a) <{g.name}> <= {value}; else <{f.name}> <= {value};"
                joint = f"v[a ? {high} : {low}] <= {value};"
                if high == low + 1 and low % 2 == 0:
                    joint = f"v[{{2'd{low // 2}, a}}] <= {value};"
            elif len(group) == 2 and r < 0.8:
                f, g = group
                apart = (f"{{<{f.name}>, <{g.name}>}} <= "
                         f"{{{f.width}'({values[0]}), {g.width}'({values[1]})}};")
            elif len(group) == 1 and f.width > 1 and r < 0.4:
                text = f"1'({f.width}'({values[0]}) >> i)"
                apart = f"for (int i = 0; i < {f.width}; i++) {f.name}[i] <= {text};"
                one = {"vector": f"v[{self.first + f.low} + i]",
                       "ascending": f"v[{self.first + self.width - 1 - f.low} - i]"}
                joint = apart.replace(f"{f.name}[i]", one.get(self.shape, f"{f.text}[i]"))
            elif rng.random() < 0.3:
                apart = f"if (b) begin {apart} end"
            if "rst" in self.clocked:
                clear = " ".join(f"<{g.name}> <= {g.width}'d{g.reset};" for g in group)
                apart = f"if (rst) begin {clear} end else begin {apart} end"
                joint = joint and f"if (rst) begin {clear} end else begin {joint} end"
            # Beside always_ff there can be no initial block.
            block = "always" if self.start is False or self.plain else \
                rng.choice(["always", "always_ff"])
            self.add(*(text and f"{block} @({self.clocked}) begin {text} end"
                       for text in (apart, joint)))

    def goal(self, number):
        rng = self.rng
        f, value = rng.choice(self.fields), self.value(self.fields)
        size, some = f"{f.width}'", f"{f.width}'d{rng.getrandbits(f.width)}"
        form = rng.choice([
            f"assert property (@(posedge clk) a |-> <{f.name}> != {some});",
            f"assert property (@(posedge clk) b |=> $past(<{f.name}>) == {size}({value}));",
            f"assert property (@(posedge clk) 1 |=> $past(<{f.name}>) == $past({size}({value})) || "
            f"$stable(<{f.name}>));",
            f"cover property (@(posedge clk) <{f.name}> == {size}({value}) ##1 "
            f"$changed(<{f.name}>));",
            f"cover property (@(posedge clk) <{f.name}> == {some} && b);"])
        return f"p{number}: {form}"

    def source(self, joint):
        texts = {f.name: f.text if joint else f.name for f in self.fields}
        lines = ["module m(input logic clk, rst, a, b, input logic [2:0] d);"]
        if joint:
            lines.append("  " + self.declaration())
        else:
            for f in self.fields:
                start = f" = {f.width}'d{f.start}" if self.start is not False and f.register else ""
                lines.append(f"  logic [{f.width - 1}:0] {f.name}{start};")
        body = [*(self.joint if joint else self.apart), *self.goals]
        if self.plain:
            body = [f"wire [{f.width - 1}:0] copy_{f.name} = <{f.name}>;" for f in self.fields]
            body += self.joint if joint else self.apart
            body += [re.sub(r"<(\w+)>", r"copy_\1", goal) for goal in self.goals]
        lines += ["  " + re.sub(r"<(\w+)>", lambda m: texts[m[1]], one) for one in body]
        return "\n".join([*lines, "endmodule", ""])

    def bits(self, name):
        """The bits of the common signal that a name selects."""
        match = re.fullmatch(r"v((?:\.\w+)?)((?:\[-?\d+(?::-?\d+)?\])*)", name)
        check(match, name)
        ranges = [[int(n) for n in one.split(":")] for one in re.findall(r"\[([^]]+)\]", match[2])]
        last = self.first + self.width - 1
        if self.shape in ("vector", "ascending"):
            places = range(self.width)
            if ranges:
                low, high = sorted((ranges[0][0], ranges[0][-1]))
                places = [n - self.first if self.shape == "vector" else last - n
                          for n in range(low, high + 1)]
            return set(places)
        if self.shape == "struct":
            f = next(f for f in self.fields if "." + f.name == match[1])
            parts = [f]
        else:
            low, high = sorted((ranges[0][0], ranges[0][-1]))
            parts = [f for i, f in enumerate(self.fields) if low <= self.index(i) <= high]
            ranges = ranges[1:]
        places = [f.low + i for f in parts for i in range(f.width)]
        if ranges:
            low, high = sorted((ranges[0][0], ranges[0][-1]))
            places = [parts[0].low + i for i in range(low, high + 1)]
        return set(places)


def results(report):
    if "properties" in report:
        return {one["id"]: (one["status"], one.get("sample")) for one in report["properties"]}
    # A single assertion. Its proof can need more steps or fail to come in another version.
    bases = [one["checks"]["base"] for one in report.get("targets", [report])]
    return report["status"], [(base["status"], base.get("sample")) for base in bases]


def generated(exe, rng, sim, counts):
    design = Design(rng, sim is not None)
    apart, joint = design.source(False), design.source(True)
    asserted = [one.partition(":")[0] for one in design.goals if "assert" in one]
    modes = [("bounded checks", ["m", "4"])]
    if asserted:
        one = rng.choice(asserted)
        modes += [("k-induction", ["--k-induct", one, "m", "2"]),
                  ("searches", ["--find-invariant", one, "m"])]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for number, (mode, options) in enumerate(modes):
            p, first = run(exe, tmp, f"apart{number}", apart, "--details", *options)
            q, second = run(exe, tmp, f"joint{number}", joint, "--details", *options)
            check(first and second and p.stdout == q.stdout, (apart, joint, options, p, q))
            check(results(first) == results(second), (apart, joint, options, first, second))
            counts[mode] += 1
            if number:
                continue
            names = [name for name, one in second["signals"].items() if one["kind"] == "state"]
            places = [design.bits(name) for name in names]
            wanted = {f.low + i for f in design.registers for i in range(f.width)}
            check(sum(map(len, places)) == len(wanted) and set().union(*places) == wanted,
                  (joint, names))
            check(all(len(one) == second["signals"][name]["width"]
                      for one, name in zip(places, names)), (joint, second["signals"]))
            if not sim:
                continue
            for goal in second["properties"]:
                if goal["status"] not in ("FAILED", "COVERED"):
                    continue
                out = tmp / f"replay_{goal['id']}"
                deposits = [word for name in names for word in ("--deposit", name)]
                name = tmp / f"joint{number}"
                r = subprocess.run([sys.executable, "-B", REPLAY, name / "report.json", goal["id"],
                                    out, "--source", f"{name}.sv", "--sim", sim, *deposits],
                                   capture_output=True, text=True, timeout=120)
                check(r.returncode == 0, (joint, goal, r, (out / "sim.log").read_text()
                                          if (out / "sim.log").exists() else ""))
                counts["replays"] += 1


def children(exe, sim):
    source = """module sub(input logic clk, a, output logic [2:0] v, output struct packed {
    logic x; logic [1:0] y; } s);
  assign v[0] = a;
  always @(posedge clk) v[2:1] <= {v[1], a};
  always_comb s.x = v[2];
  always @(posedge clk) s.y <= {s.y[0], !a};
endmodule
module m(input logic clk, a);
  wire [2:0] w;
  wire [5:3] other;
  sub u (clk, a, w, );
  sub t (clk, a, other, );
  p: assert property (@(posedge clk) w != 3'b101 || other[3]);
  c: cover property (@(posedge clk) w == 3'b110 && other == 3'b010);
  d: cover property (@(posedge clk) u.s == 3'b010 ##1 u.s == 3'b101);
endmodule
"""
    names = {"w[2:1]": "u.v[2:1]", "t.v[2:1]": None, "u.s.y": None, "t.s.y": None}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, tmp, "m", source, "--details", "m", "4")
        check(report, p)
        states = {name: one.get("storage") for name, one in report["signals"].items()
                  if one["kind"] == "state"}
        check(states == names and results(report) == {
            "p": ("BOUNDED_SAFE", None), "c": ("COVERED", 0), "d": ("COVERED", 1)}, report)
        for goal in ("c", "d") if sim else ():
            deposits = [word for name in names for word in ("--deposit", name)]
            r = subprocess.run([sys.executable, "-B", REPLAY, tmp / "m/report.json", goal,
                                tmp / goal, "--source", tmp / "m.sv", "--sim", sim, *deposits],
                               capture_output=True, text=True, timeout=120)
            check(r.returncode == 0, (goal, r))


def slices(exe):
    """One assignment to several elements, which are registers of their own."""
    head = "module m(input logic clk, input logic [1:0] a, b); "
    for shape, some in (("[0:3]", "0:2"), ("[3:0]", "2:0")):
        for wrong in (0, 1):
            body = (f"logic [1:0] v {shape}; always_comb v[3] = a; "
                    f"always @(posedge clk) v[{some}] <= '{{a, b, a ^ b}}; "
                    "p: assert property (@(posedge clk) 1'b1 |=> "
                    f"v[{some[0]}] == $past(a) && v[1] == $past({'ab'[not wrong]}) && "
                    f"v[{some[-1]}] == $past(a ^ b));")
            with tempfile.TemporaryDirectory() as tmp:
                p, report = run(exe, Path(tmp), "m", f"{head}{body} endmodule", "m", "4")
                check(report and results(report)["p"] ==
                      (("FAILED", 1) if wrong else ("BOUNDED_SAFE", None)), (body, p))


def tasks(exe):
    """A task that clocked logic calls writes the registers."""
    for wrong in (0, 1):
        body = ("logic [2:0] v; task keep(input logic d); if (d) v[1] <= b; endtask "
                "task t(input logic d); v[2] <= d; keep(d); endtask "
                f"always_comb v[{wrong}] = a; always @(posedge clk) t(a);"
                "p: assert property (@(posedge clk) a |=> v[2] && v[1] == $past(b) && v[0] == a);")
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, Path(tmp), "m",
                            f"module m(input logic clk, a, b); {body} endmodule", "m", "4")
            check("the same bits of v" in p.stderr if wrong else
                  report and results(report)["p"] == ("BOUNDED_SAFE", None), (body, p))


def overlaps(exe):
    """An assignment must not reach a bit that combinational logic drives."""
    for body in ("v <= {a, b, a};", "v[1:0] <= {a, b};", "{v[2], v[0]} <= {a, b};", "v[i] <= a;",
                 "v[i +: 2] <= {a, b};", "for (int j = 0; j < 3; j++) v[j] <= a;"):
        with tempfile.TemporaryDirectory() as tmp:
            p, _ = run(exe, Path(tmp), "m", "module m(input logic clk, a, b, i); logic [2:0] v; "
                       f"always_comb v[0] = a; always @(posedge clk) begin {body} end "
                       "c: cover property (@(posedge clk) v == 7); endmodule", "m", "4")
            check(p.returncode == 2 and "combinational and clocked logic assign the same bits of v"
                  in p.stderr, (body, p))


def unknown(exe):
    """A register without a first value starts as X, also as a part of a signal."""
    for kind, first, wanted in (("logic", "", ("FAILED", 0)),
                                ("logic", " = 0", ("BOUNDED_SAFE", None))):
        body = (f"{kind} [2:0] v{first}; always_comb v[0] = a; always @(posedge clk) v[2:1] <= "
                "{!a, a}; p: assert property (@(posedge clk) v[2] === 1'b0 || v[2] === 1'b1);"
                "q: assert property (@(posedge clk) v[0] === a);"
                "r: assert property (@(posedge clk) 1'b1 |=> v[1] === $past(a));")
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, Path(tmp), "m", f"module m(input logic clk, a); {body} endmodule",
                            "m", "4")
            check(report and results(report) == {
                "p": wanted, "q": ("BOUNDED_SAFE", None), "r": ("BOUNDED_SAFE", None)},
                (body, p, report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, counts = args.native.resolve(), random.Random(args.seed), Counter()
    sim = args.sim.resolve(strict=True) if args.sim else None
    children(exe, sim)
    unknown(exe)
    slices(exe)
    overlaps(exe)
    tasks(exe)
    for _ in range(args.count):
        generated(exe, rng, sim, counts)
    print(", ".join(f"{count} {name}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
