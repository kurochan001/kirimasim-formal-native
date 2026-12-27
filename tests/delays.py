# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check assignments with delays, which only move a change.

The checker leaves the delays out, on the condition that nothing else happens until a delay is
over. Designs of other tests must therefore keep their results with delays, or be rejected where
the order of two changes would matter. With --sim the simulator runs random designs with and
without their delays side by side. The inputs change at random times between two edges.
"""
import argparse
import json
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from disable import rejected, replay
from random_diff import check
from register_resets import Design
from several_clocks import facts, recorded, run

LIMITS = ("an earlier assignment with a longer delay would win",
          "a reset from a register needs a delay as long as that of other assignments",
          "a register with a delay cannot pass on a reset from a register",
          "asynchronous reset cannot come through a net with a delay",
          "disable iff cannot read a signal with a delay",
          "expected an input of the top module as a clock")
TARGET = r"(\{[^{}]*\}|[A-Za-z_][\w.]*(?:\[[^\]]*\])*)"
NONBLOCKING = re.compile(rf"((?:^|\)|\bbegin\b|\belse\b)\s*){TARGET}(\s*<=\s*)(?=\S)")
NET = re.compile(r"\b(wire(?: *\[[^\]]*\])*|assign)( +[^=;\[]+=)")


CONSTANT = re.compile(r"\bif \((?:\d+'d\d+|[-() +&|^~!])+\) ")


def with_delays(rng, source, mixed):
    """Give some processes and nets delays, the same ones in a process unless they are mixed."""
    choices = ["", "#1 ", "#(2) ", "#0.5 ", "#3ns "]
    pieces, delay = [], ""
    for piece in re.split(r"(;)", source):
        if re.search(r"\balways", piece):
            delay = rng.choice(choices)
        if not re.search(r"\b(property|sequence|assert|assume|cover)\b", piece):
            piece = NONBLOCKING.sub(lambda m: m[1] + m[2] + m[3] + (
                rng.choice(choices) if mixed and rng.random() < 0.5 else delay), piece)
            if rng.random() < 0.2:
                # Only a net can have one delay for each direction.
                piece = NET.sub(lambda m: m[1] + rng.choice(
                    [" #1", " #(2)" if m[1] == "assign" else " #(1, 2)"]) + m[2], piece)
        pieces.append(piece)
    return "".join(pieces)


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        for mixed in False, True:
            design = with_delays(rng, source, mixed)
            if design == source:
                continue
            line, report = run(args.native, design, options)
            if limit := next((limit for limit in LIMITS if limit in line), None):
                counts[f"rejected: {limit}"] += 1
                continue
            found = json.loads(json.dumps(facts(report))) if report else None
            # The checker does not read a branch that a constant excludes, nor the delays in it.
            check(found == wanted and (not report or report.get("delays") == "ignored" or
                                       "delays" not in report and CONSTANT.search(design)),
                  (design, options, wanted, found, line))
            counts["rejected as before" if code == 2 and not wanted else "same"] += 1
    return counts


def side_by_side(rng, source, design):
    """A testbench for both versions. The inputs wait until all delays are over."""
    names = "abcd"
    lines = ["`timescale 1ns/1ps",
             source.replace("module m(", "module plain("),
             design.replace("module m(", "module slow("),
             "module t;", "  logic clk = 0, r, s, x;", "  plain u(.*); slow v(.*);",
             "  task same(input int number);",
             *(f"    if (u.{name} !== v.{name}) begin $display(\"DIFFERENT {name} %0d %b %b\", "
               f"number, u.{name}, v.{name}); $finish; end" for name in names),
             "  endtask", f"  initial begin {{r, s, x}} = {rng.randrange(8)}; #40;"]
    # What a reset does at time 0 depends on the simulator, so give both the same values.
    for name in re.findall(r"^  logic (?:\[1:0\] )?(\w+)", source, re.M):
        lines.append(f"    u.{name} = {(value := rng.randrange(4))}; v.{name} = {value};")
    lines.append("    #40;")
    for number in range(60):
        for _ in range(rng.choice([0, 1, 1, 2, 3])):
            lines.append("    " + " ".join(f"{name} = {rng.randrange(2)};"
                                           for name in "rsx" if rng.random() < 0.6) + " #40;")
        lines.append(f"    same({number}); clk = 1; #40; clk = 0;")
    return "\n".join([*lines, "    $display(\"SAME\"); $finish; end", "endmodule", ""])


def simulated(exe, sim, rng):
    """Return whether the checker accepts a design and whether its delays change anything."""
    base = "\n".join(text for text in Design(rng, False).source.splitlines()
                     if "property" not in text)
    design = with_delays(rng, base, rng.random() < 0.7)
    line, _ = run(exe, design.replace("endmodule", " k: cover property (@(posedge clk) a);\n"
                                      "endmodule"), ["m", "2"])
    accepted = not any(limit in line for limit in LIMITS)
    # The simulator does not take delays in always_ff.
    plain, slow = (source.replace("always_ff", "always") for source in (base, design))
    with tempfile.TemporaryDirectory() as work:
        sv = Path(work) / "t.sv"
        sv.write_text(side_by_side(rng, plain, slow))
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=t", sv], text=True,
                           capture_output=True, timeout=60)
    end = [text for text in r.stdout.splitlines() if re.match("DIFFERENT|SAME", text)]
    check(len(end) == 1, (plain, slow, r))
    same = end[0] == "SAME"
    check(same or not accepted, (design, line, end))
    return ("accepted" if accepted else "rejected") + (", same" if same else ", different")


def directed(exe, sim):
    # Assignments, nets and a memory, each with another way to write a delay.
    source = """module m(input logic clk, rst, d, input logic [1:0] n);
      parameter D = 1;
      logic q, p; logic [1:0] c; logic [3:0] mem [0:3];
      wire #(1:2:3) y = q; wire #2 z; assign #(1, 2) z = y & d;
      always @(posedge clk or posedge rst) if (rst) q <= 0; else q <= #D d;
      always @(posedge clk) begin c <= #0.5 0; if (d) c <= #1ns n; mem[n] <= #1 {2{n}}; p <= z; end
      a: assert property (@(posedge clk) !rst && d ##1 !rst |-> y || !q);
      b: assert property (@(posedge clk) d |=> c == $past(n));
      e: cover property (@(posedge clk) disable iff (rst) !p ##1 p);
      f: assert property (@(posedge clk) 1 |=> mem[$past(n)] == {2{$past(n)}});
      g: assert property (@(posedge clk) !rst && d |=> q);
    endmodule"""
    line, report = run(exe, source, ["--details", "m", "5"])
    found = {key: (status, at) for key, status, at, _ in facts(report)[2]}
    check(line == "FAILED" and report["delays"] == "ignored" and
          found == {"a": ("BOUNDED_SAFE", None), "b": ("BOUNDED_SAFE", None), "e": ("COVERED", 1),
                    "f": ("BOUNDED_SAFE", None), "g": ("FAILED", 1)}, (line, found))
    if sim:
        for key in "eg":
            # The simulator has no variable index in a property.
            replay(sim, re.sub(r"f: .*", "", source), report, key,
                   ["q", "p", "c", "mem"])
    # The report always has the assumption about delays, but only if there are any.
    small = ("module m(input logic clk, d); logic q = 0; always_ff @(posedge clk) q <= #1 d;\n"
             "  a: assert property (@(posedge clk) d |=> q); endmodule\n")
    for options in ["m", "2"], ["--k-induct", "a", "m", "1"], ["--find-invariant", "a", "m"]:
        check(run(exe, small, options, 0)[1]["delays"] == "ignored", options)
    check("delays" not in run(exe, re.sub(r"#(\([^)]*\)|\w+(\.\d)?)", "", source), ["m", "2"])[1],
          source)


def rejections(exe):
    for body, reason in (
            ("always_ff @(posedge clk) begin q <= #2 d; if (s) q <= #1 0; end", LIMITS[0] + ": q"),
            ("always_ff @(posedge clk) begin q <= #2 d; if (s) q <= 0; end", LIMITS[0]),
            ("always_ff @(posedge clk) begin if (s) q <= #2 d; else q <= 0; q[0] <= #1 1; end",
             LIMITS[0]),
            ("always_ff @(posedge clk) begin if (s) q <= #2 d; else q <= 0; q[0] <= #2 1; end",
             None),
            ("always_ff @(posedge clk) if (s) q <= #2 d; else q <= 0;", None),
            # Tasks and loops belong to the path of the process.
            ("task t(input v); q <= #2 v; endtask always_ff @(posedge clk) begin t(d); q <= #1 s; "
             "end", LIMITS[0] + ": q"),
            ("task t(input v); q <= #2 v; endtask always_ff @(posedge clk) begin q <= #1 s; t(d); "
             "end", None),
            ("always_ff @(posedge clk) for (int i = 2; i > 0; i--) q <= #1 d;", None),
            ("always_ff @(posedge clk) begin case ({r, s}) 0: q <= #3 d; 1: q <= #1 s; default: ; "
             "endcase if (d) q <= #2 0; end", LIMITS[0] + ": q"),
            ("always_ff @(posedge clk) p <= d; always_ff @(posedge clk or posedge p) "
             "if (p) q <= 0; else q <= #1 d;", LIMITS[1] + ": q"),
            ("always_ff @(posedge clk) p <= d; always_ff @(posedge clk or posedge p) "
             "if (p) q <= #1 0; else q <= #1 d;", None),
            ("always_ff @(posedge clk) p <= d; always_ff @(posedge clk or posedge p) "
             "if (p) q <= #1 0; else if (s) q <= #2 d; else q <= #1 d;", LIMITS[1] + ": q"),
            ("always_ff @(posedge clk or posedge r) if (r) q <= 0; else q <= #1 d;", None),
            ("logic c; always_ff @(posedge clk) p <= d; always_ff @(posedge clk or posedge p) "
             "if (p) c <= #1 0; else c <= #1 d; always_ff @(posedge clk or posedge c) "
             "if (c) q <= 0; else q <= d;", LIMITS[2] + ": c"),
            ("wire #1 w = r; always_ff @(posedge clk or posedge w) if (w) q <= 0; else q <= d;",
             LIMITS[3] + ": w"),
            ("always_ff @(posedge clk) q <= #1 d; x: assert property (@(posedge clk) "
             "disable iff (q) d);", LIMITS[4] + ": q"),
            ("wire #1 w = r; always_ff @(posedge clk) q <= d; x: assert property (@(posedge clk) "
             "disable iff (w) d);", LIMITS[4] + ": w"),
            ("wire w; assign #1 w = r; wire v = !w; always_ff @(posedge clk) q <= d; "
             "x: assert property (@(posedge clk) disable iff (v) d);", LIMITS[4] + ": w"),
            ("wire #1 w; copy u(.i(r), .o(w)); always_ff @(posedge clk) q <= d; "
             "x: assert property (@(posedge clk) disable iff (w) d);", LIMITS[4] + ": w"),
            ("wire #1 g = clk; always_ff @(posedge g) q <= d;", LIMITS[5]),
            ("int n; always_ff @(posedge clk) begin n <= 1; q <= #n d; end",
             "expected a constant delay"),
            ("always_ff @(posedge clk) q <= #(-1) d;", "expected a constant delay"),
            ("always_ff @(posedge clk) q <= #(1'bx) d;", "expected a constant delay"),
            ("always_ff @(posedge clk) q <= #(4'b1x) d;", "expected a constant delay"),
            ("always_ff @(posedge clk) q <= @(posedge s) d;", "expected nonblocking assignment"),
            ("always @(posedge clk) #1 q <= d;", "unsupported sequential statement"),
            ("assign (strong0, weak1) q = d;", "expected a continuous assignment without strength"),
            ("initial q <= #1 0; always @(posedge clk) q <= d;",
             "expected a blocking assignment without delay")):
        source = (f"module m(input logic clk, r, s, d, output logic q, p);\n {body}\n"
                  " k: cover property (@(posedge clk) q); endmodule\n"
                  "module copy(input logic i, output logic o); assign o = i; endmodule\n")
        if reason:
            rejected(exe, ["m", "3"], source, reason)
        else:
            check(run(exe, source, ["m", "3"], 0)[1]["delays"] == "ignored", source)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="run designs with and without delays in kirimasim")
    parser.add_argument("--count", type=int, default=6)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(args.native, sim)
    rejections(args.native)
    rng = random.Random(args.seed)
    if sim:
        counts = Counter(simulated(args.native, sim, rng) for _ in range(20 * args.count))
        print("In the simulator:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
        check(args.count < 6 or counts["rejected, different"], counts)
    counts = compared(args, rng)
    print("With delays:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    check(args.count < 6 or 2 * counts["same"] > counts.total(), counts)


if __name__ == "__main__":
    main()
