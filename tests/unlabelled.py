# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check assertions, assumptions and covers without a label.

Random designs have checks as properties and in clocked processes, also in generate blocks, loops
and blocks with a name. Some lose their labels. The test predicts the names that they get, one
count for each kind in the order of the source for each instance and each generate block. With these
names the report must be the same as with the labels, in all modes and with --skip.
With --sim the replay has to find the same checks by their place in the source.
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

from moments import Design
from random_diff import check
from skip import brief, run

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
PREFIX = {"assert": "_assert_", "assume": "_assume_", "cover": "_cover_"}


class Checks:
    """The text of a design, line by line, with the full label of each check."""

    def __init__(self, rng, signals):
        self.rng, self.signals, self.lines, self.labels = rng, signals, [], []

    def test(self, depth=2):
        rng = self.rng
        if not depth or rng.random() < 0.3:
            return rng.choice(["", "", "!"]) + rng.choice(self.signals)
        return f"({self.test(depth - 1)} {rng.choice(['&&', '||', '^', '|', '=='])} " \
               f"{self.test(depth - 1)})"

    def add(self, scope, block, kind, text, indent):
        label = f"n{len(self.labels)}"
        # The label of a check in a process also has the named blocks around it.
        self.labels.append((len(self.lines), f"{scope}{block}{label}", scope, kind, label))
        self.lines.append(f"{indent}{label}: {text}")

    def action(self, kind):
        return ";" if kind != "assert" or self.rng.random() < 0.6 else \
            self.rng.choice([" else $error(\"bad\");", "\n      else $error(\"worse\");"])

    def concurrent(self, scope, indent):
        rng = self.rng
        kind = rng.choice(["assert", "assert", "cover", "cover", "assume"])
        first, then = self.test(), self.test()
        shape = f"{first} || {then} || !rst" if kind == "assume" else rng.choice(
            [f"{first} |-> {then}", f"{first} |=> {then}", then, f"{then} ##1 {first}"])
        if kind == "cover":
            shape = shape.replace("|->", "##0").replace("|=>", "##1")
        self.add(scope, "", kind, f"{kind} property (@(posedge clk) {shape}){self.action(kind)}",
                 indent)

    def process(self, scope, indent, block="", depth=3):
        """Statements of a clocked process with checks among them."""
        rng = self.rng
        for _ in range(rng.randint(1, 3)):
            r = rng.random()
            if not depth or r < 0.45:
                kind = rng.choice(["assert", "assert", "cover", "assume"])
                text = self.test() if kind != "assume" else f"({self.test()}) || !rst"
                when = rng.choice(["", "", "", "#0 ", "final "])
                self.add(scope, block, kind, f"{kind} {when}({text}){self.action(kind)}", indent)
            elif r < 0.65:
                self.lines.append(f"{indent}if ({self.test()}) begin")
                self.process(scope, indent + "  ", block, depth - 1)
                self.lines.append(f"{indent}end else begin")
                self.process(scope, indent + "  ", block, depth - 1)
                self.lines.append(f"{indent}end")
            elif r < 0.7:
                # All passes of a loop share the name of a check.
                self.lines.append(f"{indent}for (int i = 0; i < 2; i++) begin")
                self.signals.append("(i == 1)")
                self.process(scope, indent + "  ", block, 0)
                self.signals.pop()
                self.lines.append(f"{indent}end")
            elif r < 0.8:
                name = f"b{len(self.lines)}"
                self.lines.append(f"{indent}begin : {name}")
                self.process(scope, indent + "  ", f"{block}{name}.", depth - 1)
                self.lines.append(f"{indent}end")
            else:
                self.lines.append(f"{indent}case ({{{self.test()}, {self.test()}}})")
                for item in ("2'd0", "2'd2", "default"):
                    self.lines.append(f"{indent}  {item}: begin")
                    self.process(scope, indent + "    ", block, 0)
                    self.lines.append(f"{indent}  end")
                self.lines.append(f"{indent}endcase")

    def scope(self, name, indent, depth=2):
        rng = self.rng
        for _ in range(rng.randint(2, 4)):
            r = rng.random()
            if r < 0.4 or not depth and r < 0.6:
                self.concurrent(name, indent)
            elif r < 0.75:
                self.lines.append(f"{indent}always_ff @(posedge clk) begin")
                self.process(name, indent + "  ")
                self.lines.append(f"{indent}end")
            else:
                inner = f"g{len(self.lines)}"
                self.lines.append(f"{indent}if (1) begin : {inner}")
                self.scope(f"{name}{inner}.", indent + "  ", depth - 1 if depth else 0)
                self.lines.append(f"{indent}end")

    def without(self, some):
        """The text without these labels, and the new names with their places."""
        lines, counts, names, places = list(self.lines), Counter(), {}, {}
        for at, full, scope, kind, label in self.labels:
            if at not in some:
                continue
            counts[scope, kind] += 1
            name = f"{scope}{PREFIX[kind]}{counts[scope, kind]}"
            lines[at] = lines[at].replace(f"{label}: ", "", 1)
            names[full], places[name] = name, (at, len(lines[at]) - len(lines[at].lstrip()) + 1)
        return lines, names, places


def renamed(value, names):
    if isinstance(value, dict):
        return {names.get(k, k): renamed(v, names) for k, v in value.items()}
    if isinstance(value, list):
        return [renamed(v, names) for v in value]
    return names.get(value, value) if isinstance(value, str) else value


def ordered(report):
    """The reports list the goals by name in some places."""
    report = dict(report)
    for key in ("properties", "targets"):
        if key in report:
            report[key] = sorted(report[key], key=lambda one: one["id"])
    if "assumptions" in report:
        report["assumptions"] = sorted(report["assumptions"])
    return report


def replay(sim, folder, report, path, label):
    out = folder / f"replay{len(list(folder.iterdir()))}"
    p = subprocess.run([sys.executable, "-B", REPLAY, report, label, out, "--source", path,
                        "--sim", sim], capture_output=True, text=True, timeout=120)
    check(p.returncode == 0, (path.read_text(), label, p))


def generated(exe, rng, sim, counts):
    design = Design(rng)
    design.assumed, design.goals = None, []
    text = Checks(rng, ["a", "b", "rst", *design.registers])
    text.scope("", "  ")
    goals = [full for _, full, _, kind, _ in text.labels if kind != "assume"]
    if not goals or len(goals) > 40:
        return
    share = rng.choice([0.4, 1])
    lines, names, places = text.without({at for at, *_ in text.labels if rng.random() < share})
    if not names:
        return
    first = design.source().splitlines().index("") if "" in design.source().splitlines() else None
    check(first is not None, design.source())
    head = "\n".join(design.source().splitlines()[:first]) + "\n"
    old, new = (head + "\n".join(part) + "\nendmodule\n" for part in (text.lines, lines))
    # A check can have two lines.
    starts = [head.count("\n") + 1 + sum(1 + line.count("\n") for line in lines[:at])
              for at in range(len(lines))]
    assertions = [full for _, full, _, kind, _ in text.labels if kind == "assert"]
    left = rng.sample(goals, rng.randint(0, min(2, len(goals) - 1)))
    modes = [("bounded", ["m", "4"], []), ("bounded", ["m", "4"], left)]
    if assertions:
        one = rng.choice(assertions)
        modes += [("k-induction", ["--k-induct", one, "m", "2"], []),
                  ("invariant", ["--find-invariant", one, "m"], [])]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for number, (mode, options, skip) in enumerate(modes):
            p, before = run(exe, tmp, f"old{number}", old, "--details",
                            *(f"--skip={full}" for full in skip), *options)
            q, after = run(exe, tmp, f"new{number}", new, "--details",
                           *(f"--skip={names.get(full, full)}" for full in skip),
                           *(names.get(one, one) for one in options))
            check((p.returncode, p.stdout) == (q.returncode, q.stdout), (old, new, p, q))
            check(before is not None, (old, p))
            # What the option leaves out counts as well for the other names.
            gone = {names[full] for full in skip if full in names}
            check(after.pop("unlabelled", {}) == {
                name: f"{tmp}/new{number}.sv:{starts[at]}:{column}"
                for name, (at, column) in places.items() if name not in gone}, (new, after))
            check("unlabelled" not in before, before)
            # Some entries have a place in the source, which moves without the label.
            one, other = (ordered(json.loads(re.sub(r"(old|new)\d+\.sv:\d+:\d+", "PLACE",
                                                    json.dumps(report))))
                          for report in (renamed(brief(before), names), brief(after)))
            check(one == other, (old, new, mode))
            counts[mode] += 1
            if mode != "bounded" or not sim or skip:
                continue
            found = [one["id"] for one in after["properties"]
                     if one["status"] in ("FAILED", "COVERED") and one["id"] in places
                     # The coverage of the simulator has only properties, and it can count more
                     # hits of a cover than the checker needs.
                     and (one["kind"] == "assert" or " property " in lines[places[one["id"]][0]])]
            for name in rng.sample(found, min(2, len(found))):
                replay(sim, tmp, tmp / f"new{number}/report.json", tmp / f"new{number}.sv", name)
                counts["replays"] += 1


def directed(exe):
    source = """module sub(input logic clk, a);
  assert property (@(posedge clk) a);
endmodule
module m(input logic clk, a, b);
  logic q = 0;
  sub u (.*);
  sub v [2] (.*);
  cover property (@(posedge clk) q);
  always @(posedge clk) begin
    q <= a;
    for (int i = 0; i < 2; i++)
      if (i == 1) assert (b); else cover (a);
    assert (q);
  end
  for (genvar i = 0; i < 2; i++) assert property (@(posedge clk) a |-> b);
  for (genvar i = 0; i < 2; i++) begin : g
    named: assert property (@(posedge clk) b);
    restrict property (@(posedge clk) a || !a);
    cover sequence (@(posedge clk) a ##1 b);
  end
  assert property (@(posedge clk) a |-> q);
endmodule
"""
    names = {"u._assert_1": 2, "v[0]._assert_1": 2, "v[1]._assert_1": 2, "_cover_1": 8,
             "_cover_2": 12, "_assert_1": 12, "_assert_2": 13, "genblk1[0]._assert_1": 15,
             "genblk1[1]._assert_1": 15, "g[0]._assume_1": 18, "g[1]._assume_1": 18,
             "g[0]._cover_1": 19, "g[1]._cover_1": 19, "_assert_3": 21}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, tmp, "m", source, "m", "4")
        check(p.returncode == 1, p)
        check({name: int(place.split(":")[-2]) for name, place in report["unlabelled"].items()}
              == names, report)
        check({one["id"] for one in report["properties"]} ==
              {name for name in names if "_assume_" not in name} | {"g[0].named", "g[1].named"},
              report)
        check(report["assumptions"] == ["g[0]._assume_1", "g[1]._assume_1"], report)
        left = ["_assert_1", "v[1]._assert_1"]
        p, less = run(exe, tmp, "less", source, *(f"--skip={name}" for name in left), "m", "4")
        check(less["skipped"] == left and "_assert_2" in less["unlabelled"], less)
        for name, reason in (("_assert_4", "--skip expects the label of"),
                             ("g[0]._assume_1", "cannot leave out an assumption")):
            p, _ = run(exe, tmp, "no", source, f"--skip={name}", "m", "4")
            check(p.returncode == 2 and reason in p.stderr, p)
        p, one = run(exe, tmp, "k", source, "--k-induct", "genblk1[1]._assert_1", "m", "2")
        check(p.stdout == "BASE_FAILED\n" and one["target"] == "genblk1[1]._assert_1", (p, one))
        p, one = run(exe, tmp, "i", "module m(input logic clk, a); logic q = 0; always @(posedge "
                     "clk) q <= q & a; cover property (@(posedge clk) a); assert property "
                     "(@(posedge clk) !q); endmodule", "--induct", "_assert_1", "--invariant", "!q",
                     "m")
        check(p.returncode == 0 and one["target"] == {"id": "_assert_1", "kind": "assert"}
              and set(one["unlabelled"]) == {"_cover_1", "_assert_1"}, (p, one))
        for body, message in (
                ("_assert_1: assert property (@(posedge clk) a);", "reserved property label"),
                ("_cover_x: cover property (@(posedge clk) a);", "reserved property label"),
                ("task t; assert (a); endtask always @(posedge clk) t();",
                 "unsupported statement in a task"),
                ("assert property (@(posedge clk) a |-> s_eventually b);",
                 ", in property _assert_1 (")):
            p, _ = run(exe, tmp, "no", f"module m(input logic clk, a, b);\n  {body}\n"
                       "  c: cover property (@(posedge clk) a);\nendmodule\n", "m", "4")
            check(p.returncode == 2 and message in p.stderr, (body, p))


def replayed(exe, sim):
    """Checks from macros, several on one line and registers in blocks without a name."""
    source = """`define CHECK(c, m) assert (c) \\
  else $error(m)
`define BOTH(c, d) assert (c); assert (d)
module sub(input logic clk, a, b);
  always @(posedge clk) assert (a);
endmodule
module m(input logic clk, a, b);
  always @(posedge clk) begin
    if (a) assert (b); else assert (!b);
    `BOTH(a, b);
    `CHECK(b,
           "no b");
    if (!a) begin
      assert (b);
    end
    assert (a);
  end
  cover property (@(posedge clk) a); cover property (@(posedge clk) b);
  if (1) begin
    logic q;
    always @(posedge clk) q <= a;
    c: cover property (@(posedge clk) q && !a);
  end
  sub u (.*);
endmodule
"""
    # The simulator prints only the line, so two checks on it cannot be told apart.
    unclear = {f"_assert_{number}" for number in range(1, 5)}
    clear = {"_assert_5", "_assert_6", "_assert_7", "_cover_1", "_cover_2", "genblk1.c",
             "u._assert_1"}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, tmp, "m", source, "--details", "m", "4")
        check(p.returncode == 1 and {one["id"] for one in report["properties"] if "trace" in one}
              == unclear | clear, report)
        for name in sorted(unclear | clear):
            p = subprocess.run([sys.executable, "-B", REPLAY, tmp / "m/report.json", name,
                                tmp / f"r-{name}", "--source", tmp / "m.sv", "--sim", sim,
                                "--deposit", "genblk1.q"],
                               capture_output=True, text=True, timeout=120)
            check(p.returncode == int(name in unclear)
                  and ("several assertions on one line" in p.stderr) == (name in unclear),
                  (name, p))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, counts = args.native.resolve(), random.Random(args.seed), Counter()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    if sim:
        replayed(exe, sim)
    for _ in range(args.count):
        generated(exe, rng, sim, counts)
    print(", ".join(f"{count} {name}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
