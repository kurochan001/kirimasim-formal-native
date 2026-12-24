# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Designs that use both edges of a clock.

The random designs are those of several_clocks.py and gated_clocks.py, in which a clock can have
processes and checks at both edges. In the reference a clock has a level, so that its edges
follow each other in turn. Designs of other tests also get a process at the other edge of their
clock. They must have the same results, with two samples in place of each.
"""
import argparse
import random
from collections import Counter
from pathlib import Path

from gated_clocks import GATE, Gated
from random_diff import check
from several_clocks import (Several, bounded, facts, proved, recorded, replay, results, run,
                            ticks_of)


class Both(Several):
    both = 0.7


class BothGated(Gated):
    both = 0.7


# What a design with samples at both edges cannot use.
LIMITS = ("with both edges of a clock an index with $past must lie in the declared range",
          "with both edges of a clock only a concurrent property can use sampled functions",
          "with both edges of a clock an asynchronous reset that starts active requires")


def with_other_edge(source):
    start = source.index("module m(")
    end = source.index("endmodule", start)
    return (source[:end] + " logic kf_q = 0; always_ff @(negedge clk) kf_q <= !kf_q;\n"
            + source[end:])


def doubled(wanted):
    """The earliest hits start with the edge of the design, and then every other sample counts.

    A path that starts with the other edge ends one sample later. Between two edges of the
    design the reset can now have its level at a sample, which needs no pulse."""
    status, illegal, goals = wanted
    return (status, illegal if illegal is None else 2 * illegal + 1,
            [(name, result, at if at is None else 2 * at, pulse and at == 0)
             for name, result, at, pulse in goals])


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        if {"--k-induct", "--induct"} & {*options} or "module m(" not in source or \
                "negedge clk" in source:
            continue
        options = [option for option in options if option != "--antecedents"]
        if "--find-invariant" not in options:
            check(options[-1].isdigit(), options)
            if int(options[-1]) > 32:
                continue
            options[-1] = str(2 * int(options[-1]))
        design = with_other_edge(source)
        line, report = run(args.native, design, options)
        if any(limit in line for limit in LIMITS):
            counts["limits"] += 1
            continue
        found = facts(report) if report else None
        if found:
            found = *found[:2], [(*goal[:3], goal[3] and goal[2] == 0) for goal in found[2]]
        check(found == (wanted and doubled(wanted)), (design, options, wanted, found, line))
        counts["rejected" if code == 2 and not wanted else "same"] += 1
    return counts


# The usual port for tests: it takes data at the rising edge and changes its output at the
# falling one.
PORT = """module port(input logic tck, trst_n, tms, tdi);
  typedef enum logic [2:0] {IDLE, SELECT, CAPTURE, SHIFT, UPDATE} state_t;
  state_t state = IDLE; logic [2:0] data = 0; logic tdo = 0, seen = 0;
  always_ff @(posedge tck or negedge trst_n)
    if (!trst_n) state <= IDLE;
    else case (state)
      IDLE: if (tms) state <= SELECT;
      SELECT: state <= tms ? IDLE : CAPTURE;
      CAPTURE: state <= SHIFT;
      SHIFT: if (tms) state <= UPDATE;
      default: state <= IDLE;
    endcase
  always_ff @(posedge tck)
    if (state == CAPTURE) data <= 3'b101; else if (state == SHIFT) data <= {tdi, data[2:1]};
  always_ff @(negedge tck or negedge trst_n)
    if (!trst_n) begin tdo <= 0; seen <= 0; end
    else begin seen <= state == SHIFT; if (state == SHIFT) tdo <= data[0]; end
  same: assert property (@(posedge tck) disable iff (!trst_n) seen |-> tdo == data[0]);
  late: assert property (@(posedge tck) disable iff (!trst_n) state == SHIFT |-> seen);
  other: assert property (@(negedge tck) disable iff (!trst_n) state == SHIFT |-> seen);
  out: cover property (@(posedge tck) seen && tdo ##1 seen && !tdo ##1 seen && tdo);
endmodule
"""


def directed(exe, sim):
    # Half a cycle lies between the two registers.
    half = """module m(input logic clk, x); logic p, n;
  always_ff @(posedge clk) p <= x;
  always_ff @(negedge clk) n <= p;
  a: assert property (@(posedge clk) x |=> n);
  b: assert property (@(negedge clk) p |=> n);
  c: assert property (@(posedge clk) x |=> x);
  d: assert property (@(negedge clk) p == n);
  e: cover property (@(posedge clk) !n ##1 n);
endmodule
"""
    found, report = results(exe, half, 6, 1)
    check(found == {"a": ("BOUNDED_SAFE", None), "b": ("BOUNDED_SAFE", None), "c": ("FAILED", 2),
                    "d": ("FAILED", 0), "e": ("COVERED", 2)}, found)
    check(report["clocks"] == [{"name": "clk", "edge": "posedge"}, {"name": "clk", "edge":
                                                                    "negedge"}] and
          {n: s["kind"] for n, s in report["signals"].items()} == {
              "posedge clk": "clock", "negedge clk": "clock", "x": "input", "p": "state",
              "n": "state"}, report)
    for p in report["properties"]:
        rows = p.get("trace", [])
        first = p["id"] == "d"
        check([row["negedge clk"] for row in rows] == [(t + first) % 2 for t in range(len(rows))]
              and all(row["posedge clk"] != row["negedge clk"] for row in rows), p)
        if rows:
            replay(None if first else sim, half, report, p["id"], ["p", "n"])
    # A proof knows the level. An invariant uses the name of the clock for it.
    line, report = run(exe, half, ["--find-invariant", "a", "m"], 0)
    check(line == "INVARIANT_FOUND" and "clk" in " ".join(report["invariant"]), report)
    line, report = run(exe, half, ["--k-induct", "a", "m", "2"], 0)
    check(line == "ALL_UNSAT" and [h["clock"] for h in report["helpers"]] == ["posedge clk"],
          report)

    # The simulator writes p at time 0 already. Taking this back changes the reset, but may not
    # start the process of n.
    start = """module m(input logic clk, x); logic p; logic n = 0; wire rn = p;
  always_ff @(negedge clk) p <= 1;
  always_ff @(posedge clk or negedge rn) if (!rn) n <= 0; else n <= !n;
  c: cover property (@(posedge clk) p && !n ##1 n && x);
endmodule
"""
    found, report = results(exe, start, 4, 0)
    check(found == {"c": ("COVERED", 2)}, found)
    replay(sim, start, report, "c", ["p"])

    line, report = run(exe, PORT, ["--details", "port", "24"], 1)
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check({n: s for n, (s, _) in found.items()} == {
        "same": "BOUNDED_SAFE", "late": "BOUNDED_SAFE", "other": "FAILED", "out": "COVERED"},
          found)
    replay(sim, PORT, report, "out", ["state", "data", "tdo", "seen"])
    replay(None, PORT, report, "other", ["state", "data", "tdo", "seen"])
    for name in ("same", "late"):
        line, _ = run(exe, PORT, ["--find-invariant", name, "port"], 0)
        check(line == "INVARIANT_FOUND", (name, line))

    # Both edges of a clock behind an inverter, in a vector, and beside another clock.
    wires = """module m(input logic [2:0] ck, input logic x); logic p, q, r, s;
  wire n = ~ck[1];
  always_ff @(posedge n) p <= x;
  always_ff @(negedge n) q <= p;
  always_ff @(posedge ck[1]) r <= p;
  always_ff @(negedge ck[0]) s <= x;
  a: assert property (@(negedge ck[1]) 1 |=> q == r);
  b: assert property (@(posedge n) x |=> q);
  c: assert property (@(negedge ck[0]) x |=> q);
  d: cover property (@(posedge ck[1]) p ##1 !p && q);
endmodule
"""
    found, report = results(exe, wires, 6, 1)
    check(found == {"a": ("BOUNDED_SAFE", None), "b": ("BOUNDED_SAFE", None), "c": ("FAILED", 1),
                    "d": ("COVERED", 2)}, found)
    check(ticks_of(report) == ["ck[0]", "posedge ck[1]", "negedge ck[1]"] and
          [one["vector"]["bit"] for one in report["clocks"]] == [0, 1, 1], report["clocks"])
    replay(sim, wires, report, "d", ["p", "q", "r", "s"])
    replay(None, wires, report, "c", ["p", "q", "r", "s"])

    # A gate for each edge. Each latch closes at the edge that its gate passes on.
    gates = GATE + """module m(input logic clk, up, down, x); logic u, v, held, g, h;
  gate rise(.clk_i(clk), .en_i(up), .test_i(1'b0), .clk_o(g));
  always_latch if (clk) held = down;
  assign h = clk | ~held;
  always_ff @(posedge g) u <= x;
  always_ff @(negedge h) v <= u;
  a: assert property (@(posedge clk) up && x |=> u || up);
  b: assert property (@(posedge clk) !up |=> $stable(u));
  c: assert property (@(negedge clk) !down |=> $stable(v));
  d: assert property (@(negedge clk) down |=> v == $past(u));
  e: assert property (@(negedge h) 1 |=> v == $past(u));
  f: assert property (@(posedge clk) 1 |=> $stable(v));
endmodule
"""
    found, _ = results(exe, gates, 8, 1)
    check({n: s for n, (s, _) in found.items()} == dict.fromkeys("abcde", "BOUNDED_SAFE") |
          {"f": "FAILED"}, found)


def rejected(exe):
    head = "module m(input logic a, b, rst, x, output logic q, p);\n"
    both = "always_ff @(posedge a) q <= x; always_ff @(negedge a) p <= q; "
    goal = "k: cover property (@(posedge a) q); endmodule"

    def fails(body, message, *args):
        line, report = run(exe, head + body, args or ("m", "4"), 2)
        check(not report and message in line, (body, message, line))
    one = "expected one edge of a clock for each process (design.sv:2:"
    fails("always_ff @(posedge a or negedge a) q <= x; " + goal, one)
    fails(both + "logic r; always_ff @(negedge a or posedge a) r <= x; " + goal, one)
    fails(both + "logic r; always_ff @(negedge a or posedge a) if (!a) r <= x; " + goal,
          "expected a clock and one asynchronous reset")
    fails(both + "logic r; always_ff @(edge a) r <= x; " + goal,
          "expected posedge or negedge of a clock")
    fails(both + "logic r; always_ff @(negedge a iff x) r <= x; " + goal,
          "only @(posedge a) or @(negedge a) is supported")
    fails(both + "k: cover property (@(a) q); endmodule",
          "only @(posedge a) or @(negedge a) is supported")
    fails("wire n = ~a; " + both.replace("edge a", "edge n") + "logic r; "
          "always_ff @(negedge n iff x) r <= x; " + goal,
          "only @(posedge n) or @(negedge n) is supported")
    fails(both + "k: cover property (@(posedge a) q ##1 @(negedge a) p); endmodule",
          "expected one clock in a property")
    # A latch holds an earlier value at the edge that opens it.
    latch = "logic l; always_latch if (!a) l = x; always_ff @(posedge a) q <= l; "
    fails(latch + "always_ff @(negedge a) p <= l; " + goal,
          "expected reads of a latch only at the edges of its clock: l")
    fails(latch + "wire g = a & l; always_ff @(negedge g) p <= x; " + goal,
          "only @(posedge g) is supported")
    fails(both + "logic l; always_latch if (a) l = x; wire g = a & l; logic r; "
          "always_ff @(posedge g) r <= x; " + goal,
          "expected a latch that holds the enable of the gated clock g")
    # What needs an edge of the same kind at every sample.
    fails(both.replace("p <= q;", "begin p <= q; c: assert ($past(q)); end") + goal, LIMITS[1])
    fails(both + "logic r; always_ff @(posedge b) begin r <= x; c: assert ($past(x)); end " + goal,
          "with several clocks only a concurrent property can use sampled functions")
    fails(both + "logic mem [0:2]; always_ff @(posedge a) mem[0] <= x; k: assert property "
          "(@(posedge a) 1 |=> mem[$past({x, q})]); endmodule", LIMITS[0])
    fails("logic r = 1; always_ff @(posedge a) r <= 0; always_ff @(negedge a or posedge r) "
          "if (r) p <= 0; else p <= x; always_ff @(posedge a) q <= p; " + goal, LIMITS[2])
    fails(both + goal, "--antecedents requires a single clock with one edge and without a gate",
          "--antecedents", "m", "4")
    fails(both + "k: assert property (@(posedge a) !q || x || 1); endmodule",
          "induction requires a single clock with one edge and without a gate", "--induct", "k",
          "--invariant", "1'b1", "m")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(args.native, sim)
    rejected(args.native)
    rng, counts = random.Random(args.seed), Counter()
    for _ in range(args.count):
        for make in Both, BothGated:
            counts += bounded(args.native, rng, sim, make, rng.choice([1, 1, 2]))
            counts += proved(args.native, rng, make, 1)
    print("Both edges:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    args.count = max(args.count // 4, 1)
    counts = compared(args, rng)
    print("Same results with the other edge:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
