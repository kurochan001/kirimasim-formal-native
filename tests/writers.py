# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check two processes that assign the same bits of a register or a memory.

Simulation runs the processes of one edge in any order. In the reference one process holds the
statements of all of them, and an input of its own tells which part comes last. With two clocks
it has one clock instead and an input for each edge. All results must be the same.
"""
import argparse
import json
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from disable import rejected
from random_diff import check

HEAD = ("input logic {clocks}, input logic s, t, input logic [1:0] i, j, input logic [2:0] d, e"
        "{orders}")
REGISTERS = {"q": 3, "r": 3, "u": 2, "w": 2}


class Design:
    def __init__(self, rng):
        self.rng = rng
        # The registers that each process assigns. A and B share some, and maybe B and C as well.
        self.chain = rng.random() < 0.3
        self.targets = [["q", "mem"], ["q", "mem"] + ["r"] * self.chain]
        if rng.random() < 0.3:
            self.targets[0].remove("mem")
        self.targets[0].append("u")
        self.targets[1].append("w")
        self.targets.append(["r"])
        self.several = rng.random() < 0.4
        self.edges = [rng.randrange(2) if self.several else 0 for _ in range(3)]
        self.first = {name: rng.choice(["", f" = {rng.randrange(1 << width)}"])
                      for name, width in REGISTERS.items()}
        self.fill = rng.choice(["", f" = '{{default: {rng.randrange(8)}}}"])
        self.bodies = [self.block(targets, 2) for targets in self.targets]
        self.goals = [self.goal(number) for number in range(5)]
        self.assumption = self.condition() if rng.random() < 0.3 else None

    def value(self, width):
        rng = self.rng
        some = [name for name, size in (*REGISTERS.items(), ("d", 3), ("e", 3), ("i", 2)) if
                size >= width]
        name = rng.choice(some)
        kind = rng.randrange(4)
        if kind == 0:
            return f"{width}'d{rng.randrange(1 << width)}"
        if kind == 1:
            return f"{width}'(mem[{rng.choice('ij')}] ^ {name})"
        return f"{width}'({name} + {rng.randrange(3)})" if kind == 2 else f"{width}'({name})"

    def condition(self):
        rng = self.rng
        return rng.choice(["s", "t", "!s", "i == j", "s || t", "d[0]", "q[1]", "e != d", "i < 2",
                           f"q == {rng.randrange(8)}", f"mem[i] != {rng.randrange(8)}"])

    def assignment(self, name):
        rng = self.rng
        if name == "mem":
            return rng.choice([f"mem[{rng.choice(['i', 'j', '1', 'i + 1'])}] <= {self.value(3)};",
                               f"mem[{rng.choice('ij')}][{rng.choice(['0', '2:1'])}] <= '1;",
                               "for (int n = 0; n < 4; n++) if (n != i) "
                               f"mem[n] <= {self.value(3)};"])
        width = REGISTERS[name]
        return rng.choice([f"{name} <= {self.value(width)};", f"{name} <= {self.value(width)};",
                           f"{name}[0] <= {self.value(1)};", f"{name}[{width - 1}:1] <= '0;",
                           f"{name}[i[0]] <= {self.value(1)};",
                           f"{{{name}[0], {name}[1]}} <= {self.value(2)};"])

    def block(self, names, depth):
        rng, lines = self.rng, []
        for _ in range(rng.randint(1, 3)):
            text = self.assignment(rng.choice(names))
            if depth and rng.random() < 0.7:
                text = f"if ({self.condition()}) begin {text} end"
                if rng.random() < 0.4:
                    text += f" else begin {self.block(names, 0)} end"
            lines.append(text)
        return " ".join(lines)

    def goal(self, number):
        """The clock, the kind, and the terms of a goal. With two clocks it has one sample."""
        rng = self.rng
        clock = rng.randrange(2) if self.several else 0
        state = rng.choice([*(f"{name} == {rng.randrange(1 << width)}"
                              for name, width in REGISTERS.items()),
                            *[f"mem[{rng.randrange(4)}] == {rng.randrange(8)}"] * 3,
                            *["mem[i] == d", "q == mem[j]", "q != r"] * 2])
        if self.several or rng.random() < 0.3:
            return clock, rng.choice([("cover", None, f"{state} && {self.condition()}"),
                                      ("assert", self.condition(), f"!({state})")])
        after = rng.choice([state, "q == $past(d)", "mem[$past(i)] == $past(e)", "$stable(q)"])
        return clock, rng.choice([("cover", None, f"{self.condition()} ##1 {after}"),
                                  ("assert", self.condition() + " |=>", f"!({after})")])

    def text(self, merged):
        """The design itself, or the reference."""
        names = "ab" if self.several else "a"
        clock = "clk" if merged else "a"
        clocks = f"clk, {', '.join('e' + name for name in names)}" if merged and self.several else \
            clock if not self.several else "a, b"
        orders = ", input logic o0, o1" if merged else ""
        lines = [f"module m({HEAD.format(clocks=clocks, orders=orders)});",
                 f"  logic [2:0] mem [0:3]{self.fill};",
                 *(f"  logic [{width - 1}:0] {name}{self.first[name]};"
                   for name, width in REGISTERS.items())]
        if merged:
            parts = [f"if (e{'ab'[edge]}) begin {body} end" if self.several else body
                     for edge, body in zip(self.edges, self.bodies)]
            orders = ((2, 1, 0), (1, 2, 0) if self.chain else (2, 1, 0), (0, 2, 1), (0, 1, 2))
            # With o0 the process B comes after A, and with o1 C comes after B.
            lines.append("  always_ff @(posedge clk) case ({o0, o1})")
            for choice, order in zip(("2'b00", "2'b01", "2'b10", "2'b11"), orders):
                lines.append(f"    {choice}: begin {' '.join(parts[at] for at in order)} end")
            lines.append("  endcase")
            if self.several:
                lines.append("  some: assume property (@(posedge clk) ea || eb);")
        else:
            lines += [f"  always @(posedge {'ab'[edge]}) begin {body} end"
                      for edge, body in zip(self.edges, self.bodies)]
        for number, (edge, (kind, before, after)) in enumerate(self.goals):
            event = "clk" if merged else "ab"[edge]
            if self.several:
                test = f"e{'ab'[edge]} && " if merged else ""
                text = f"{test}{after}" if kind == "cover" else f"{test}{before} |-> {after}"
            else:
                text = f"{before or ''} {after}" if kind == "cover" or "=>" in before else \
                    f"{before} |-> {after}"
            lines.append(f"  g{number}: {kind} property (@(posedge {event}) {text.strip()});")
        if self.assumption and not self.several:
            lines.append(f"  legal: assume property (@(posedge {clock}) {self.assumption});")
        return "\n".join([*lines, "endmodule", ""])


def run(exe, source, options):
    with tempfile.TemporaryDirectory() as work:
        sv, out = Path(work) / "design.sv", Path(work) / "out"
        sv.write_text(source)
        r = subprocess.run([exe, "--total-timeout-s", "30", *options, sv, out], text=True,
                           capture_output=True, timeout=60)
        reports = [json.loads(path.read_text()) for path in out.glob("*.json")]
        return r, reports[0] if reports else None


def results(report):
    return report["status"], report.get("first_illegal"), \
        {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}


def generated(exe, rng, sim):
    while True:
        design = Design(rng)
        source, reference = design.text(False), design.text(True)
        options = ["--details", "m", str(rng.randint(3, 5))]
        wanted, model = run(exe, reference, options)
        if model:
            break
        # Some registers have no driver.
        check(wanted.returncode == 2 and "undriven" in wanted.stderr, (reference, wanted))
    r, report = run(exe, source, options)
    check(report and results(report) == results(model) and r.returncode == wanted.returncode,
          (source, reference, r, report and results(report), results(model)))
    counts = Counter({"designs": 1, "with two clocks": design.several, "with three": design.chain})
    places = [f"design.sv:{number}:3" for number, line in enumerate(source.splitlines(), 1)
              if "always @" in line]
    for p in report["properties"]:
        counts["hits"] += "trace" in p
        for read in p.get("unknown_reads", []):
            check(read["last_writer"].rsplit("/")[-1] in places, (source, p))
        counts["hits that need an order"] += "unknown_reads" in p
        if sim and "trace" in p:
            counts["replayed"] += simulated(sim, design, p, places)
    if not design.several:
        for goal, (_, (kind, *_)) in enumerate(design.goals):
            if kind == "assert":
                name = rng.choice(["--k-induct", "--find-invariant"])
                options = [name, f"g{goal}", "m", *(["2"] if name == "--k-induct" else [])]
                one, two = (run(exe, text, options)[0].stdout.strip()
                            for text in (source, reference))
                check(one == two or "INCONCLUSIVE" in (one, two), (source, options, one, two))
                counts[one] += 1
    return counts


def simulated(sim, design, goal, places):
    """Run the reference with the inputs of a witness and the orders that it names. Any other
    order must lead to the same values."""
    rng, rows = design.rng, goal["trace"]
    names = [name for name in rows[0] if name in ("s", "t", "i", "j", "d", "e")]
    states = [name for name in rows[0] if name in REGISTERS or name.startswith("mem[")]
    last = {read["sample"]: set() for read in goal.get("unknown_reads", [])}
    for read in goal.get("unknown_reads", []):
        last[read["sample"]].add(places.index(read["last_writer"].rsplit("/")[-1]))
    text = design.text(True)
    lines = ["module t;", "  logic clk = 0, s, t, o0, o1, ea, eb; logic [1:0] i, j; "
             "logic [2:0] d, e;", f"  m dut(.clk, .s, .t, .i, .j, .d, .e, .o0, .o1"
             f"{', .ea, .eb' if design.several else ''});", "  initial begin"]
    for sample, row in enumerate(rows):
        writers = last.get(sample, set())
        # With three processes "1" can be the last one of either pair.
        first = 0 if 0 in writers else 1 if writers & {1} else rng.randrange(2)
        second = 1 if 2 in writers else 0 if 1 in writers and 0 in writers else rng.randrange(2)
        if len(writers) == 1 and 1 in writers and design.chain:
            return False
        lines += [f"    {name} = 'b{row[name]};" for name in names]
        lines.append(f"    o0 = {first}; o1 = {second};")
        if design.several:
            # A clock that is alone has an edge at every sample and is not in the trace.
            lines.append(f"    ea = {row.get('a', 1)}; eb = {row.get('b', 1)};")
        if sample == 0:
            lines += [f"    dut.{name} = 'b{row[name]};" for name in states]
        lines += ["    #1;", *(f"    if (dut.{name} !== {len(row[name])}'b{row[name]}) "
                               f"$display(\"WRONG {sample} {name} %b\", dut.{name});"
                               for name in states), "    clk = 1; #1 clk = 0;"]
    lines += ["    $display(\"DONE\"); $finish;", "  end", "endmodule", ""]
    text = "\n".join(line for line in text.replace("always_ff", "always").splitlines()
                     if " property " not in line)
    with tempfile.TemporaryDirectory() as work:
        sv = Path(work) / "t.sv"
        sv.write_text(text + "\n" + "\n".join(lines))
        r = subprocess.run([sim, "--state=4", "--top=t", sv], text=True, capture_output=True,
                           timeout=60)
    check([line for line in r.stdout.splitlines() if re.match("WRONG|DONE", line)] == ["DONE"],
          (design.text(False), goal, sv.name, text, "\n".join(lines), r))
    return True


def directed(exe):
    # A memory with two ports. The order counts only if both write to one address.
    source = """module m(input logic a, b, input logic [1:0] we, input logic [3:0] i, j,
                    input logic [7:0] d, e);
      logic [7:0] mem [16], q;
      always @(posedge a) if (we[0]) mem[i] <= d;
      always @(posedge b) begin if (we[1]) mem[j] <= e; q <= mem[j]; end
      %s
    endmodule"""
    goals = """
      one: cover property (@(posedge a) we == 3 && i == j && d != e ##1 mem[$past(i)] == $past(d));
      two: cover property (@(posedge b) we == 3 && i == j && d != e ##1 mem[$past(j)] == $past(e));
      p: assert property (@(posedge a) we == 1 && i == j |=> mem[$past(i)] == $past(d));"""
    r, report = run(exe, source % goals, ["--details", "m", "5"])
    found = {p["id"]: p for p in report["properties"]}
    check([found[key]["status"] for key in ("one", "two", "p")] == ["COVERED", "COVERED", "FAILED"],
          report)
    lines = {key: {read["last_writer"].split(":")[-2] for read in found[key]["unknown_reads"]}
             for key in ("one", "two") if "unknown_reads" in found[key]}
    check(lines.get("two", {"5"}) == {"5"} and lines.get("one", {"4"}) == {"4"}, found)
    # A large memory with one clock, so that both orders are necessary. Its words would take
    # too long, which shows that the search follows the accesses here as well.
    r, report = run(exe, """module port(input logic clk, input logic [1:0] we,
                    input logic [9:0] i, j, input logic [31:0] d, e, output logic [31:0] q);
      logic [31:0] mem [1024];
      always @(posedge clk) if (we[0]) mem[i] <= d;
      always @(posedge clk) begin if (we[1]) mem[j] <= e; q <= mem[j]; end
    endmodule
    module m(input logic clk, input logic [1:0] we, input logic [9:0] i, j,
             input logic [31:0] d, e, output logic [31:0] q);
      port p(.*);
      logic [9:0] at; logic [31:0] one, two; logic both = 0;
      always_ff @(posedge clk) begin at <= i; one <= d; two <= e; both <= &we && i == j; end
      first: cover property (@(posedge clk) both && j == at && one != two ##1 q == $past(one));
      second: cover property (@(posedge clk) both && j == at && one != two ##1 q == $past(two));
      other: cover property (@(posedge clk) both && j == at ##1 q != $past(one) && q != $past(two));
    endmodule""", ["--details", "--query-timeout-ms", "20000", "m", "4"])
    found = {p["id"]: p for p in report["properties"]}
    check([found[key]["status"] for key in ("first", "second", "other")] ==
          ["COVERED", "COVERED", "NOT_REACHED"], report)
    # The place is unique, so it needs no name of the instance.
    check([found[key]["unknown_reads"][0]["last_writer"][-14:] for key in ("first", "second")] ==
          ["/design.sv:4:7", "/design.sv:5:7"], report)
    # Without a collision no order can matter.
    apart = """apart: assume property (@(posedge a) i != j);
      apart_: assume property (@(posedge b) i != j);
      same: assert property (@(posedge a) 1 |-> 1);
      c: cover property (@(posedge a) mem[3] == 5 && mem[4] == 6 && q == 5);"""
    r, report = run(exe, source % apart, ["--details", "m", "6"])
    check(r.returncode == 0 and "unknown_reads" not in report["properties"][-1], (r, report))

    # Processes of a loop have the same place, so the report adds the name of their block.
    r, report = run(exe, """module m(input clk, input [1:0] we, input logic [2:0] d [2]);
      logic [2:0] q = 0;
      for (genvar p = 0; p < 2; p++) begin : port
        always @(posedge clk) if (we[p]) q <= d[p];
      end
      first: cover property (@(posedge clk) we == 3 && d[0] == 5 && d[1] == 2 ##1 q == 5);
      both: assert property (@(posedge clk) we == 3 && d[0] == d[1] |=> q == $past(d[0]));
      safe: assert property (@(posedge clk) we == 3 |=> q == $past(d[0]) || q == $past(d[1]));
    endmodule""", ["--details", "m", "4"])
    found = {p["id"]: p for p in report["properties"]}
    check(found["first"]["unknown_reads"][0]["last_writer"].endswith("design.sv:4:9 in port[0]") and
          found["both"]["status"] == found["safe"]["status"] == "BOUNDED_SAFE", report)


    # Proofs hold for every order, and a step also looks at both.
    source = """module m(input logic clk, input logic [1:0] put, take);
      logic [2:0] owner = 0;
      always @(posedge clk) if (put[0] && (owner == 0 || owner == 4)) owner <= 1;
        else if (take[0] && owner == 1) owner <= 0;
      always @(posedge clk) if (put[1] && (owner == 0 || owner == 4)) owner <= 2;
        else if (take[1] && owner == 2) owner <= 4;
      few: assert property (@(posedge clk) owner inside {0, 1, 2, 4});
      one: assert property (@(posedge clk) owner == 0 && &put |=> owner == 1 || owner == 2);
      wrong: assert property (@(posedge clk) owner == 0 && &put |=> owner == 2);
      low: assert property (@(posedge clk) owner != 1);
    endmodule"""
    for options, status in ((["--k-induct", "few", "--k-induct", "one", "m", "2"], "ALL_UNSAT"),
                            (["--k-induct", "wrong", "m", "2"], "BASE_FAILED"),
                            (["--find-invariant", "few", "m"], "INVARIANT_FOUND"),
                            (["--find-invariant", "one", "m"], "INVARIANT_FOUND"),
                            (["--find-invariant", "wrong", "m"], "FAILED"),
                            (["--find-invariant", "low", "m"], "FAILED")):
        r, _ = run(exe, source, options)
        check(r.stdout.strip() == status, (options, r))


def rejections(exe):
    two = ("always @(posedge clk) if (x) q <= 1;\n  always @(posedge clk) if (y) q <= 0;\n")
    for body, reason in (
            (two.replace("always @", "always_ff @"), "multiple drivers for q"),
            (two.replace("always @", "always_ff @", 1), "multiple drivers for q"),
            (two[:9] + two[9:].replace("always @", "always_ff @"), "multiple drivers for q"),
            (two + "  always @(posedge clk) if (s) q <= 0;", "more than two processes assign q"),
            # Another bit of the same register would need a common order as well.
            ("always @(posedge clk) v[0] <= x; always @(posedge clk) v <= {y, s}; "
             "always @(posedge clk) v[1] <= s;", "more than two processes assign v"),
            ("always @(posedge clk) begin q <= x; r <= y; end always @(posedge clk) begin r <= x; "
             "v <= 0; end always @(posedge clk) begin v <= 1; q <= 0; end",
             "more than two processes assign v and other registers in a circle"),
            (two.replace("q <= 1", "q <= #1 1"), "two processes with delays assign q"),
            ("always @(posedge clk or posedge s) if (s) q <= 0; else q <= x;\n"
             "always @(posedge clk) if (y) q <= 1;",
             "two processes with an asynchronous reset assign q"),
            (two + "always @(posedge clk or posedge q) if (q) r <= 0; else r <= x;",
             "two assignments at one edge could pulse the asynchronous reset from q"),
            (two + "k: assume property (@(posedge clk) disable iff (q) x ##1 y);",
             "disable iff across samples requires"),
            ("always @(posedge clk) q <= x; always @* q = y;", "assignment to non-state signal"),
            ("always @(posedge clk) q <= x; assign q = y;", "assignment to non-state signal")):
        source = (f"module m(input logic clk, x, y, s);\n  logic q, r; logic [1:0] v;\n  {body}\n"
                  "  c: cover property (@(posedge clk) x);\nendmodule\n")
        rejected(exe, ["m", "3"], source, reason)
    # Induction with a candidate has no place for an open value.
    rejected(exe, ["--induct", "c", "--invariant", "q || !q", "m"],
             "module m(input logic clk, x, y); logic q = 0;\n  " + two +
             "  c: assert property (@(posedge clk) q || !q);\nendmodule\n",
             "a single process for each bit")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="run each witness in kirimasim")
    parser.add_argument("--count", type=int, default=50)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    rejections(exe)
    rng = random.Random(args.seed)
    counts = sum((generated(exe, rng, sim) for _ in range(args.count)), Counter())
    print("Two processes for one register:", ", ".join(f"{n} {name}" for name, n in counts.items()
                                                       if n))
    check(args.count < 50 or counts["hits that need an order"], counts)


if __name__ == "__main__":
    main()
