# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Instance arrays, modules attached with bind and names of signals in other modules.

Random designs instantiate a module alone, in arrays with one or two dimensions and in
generate blocks. The test works out from the declarations which part of each connection an
element gets, and compares it with the signals inside the element through names such as
u[2].q. Another module attached with bind watches the same signals. The report must have
exactly the registers and labels of all elements.
"""
import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from combinational import test
from loops import run as run_replay
from random_diff import check

REJECTED = 2
REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
LEAF = """module leaf #(parameter int W = 2, parameter int ADD = 0)
  (input logic clk, input logic [W-1:0] a, input logic b, output logic [W-1:0] q, output wire c);
  logic [W-1:0] n [1:2] = '{default: 0};
  wire [W-1:0] sum = a + W'(ADD) + W'(b);
  wire [W-1:0] n1 = n[1], n2 = n[2];
  assign c = ^n[1] ^ b;
  assign q = n[2];
  always @(posedge clk) begin n[1] <= sum; n[2] <= n[1]; end
  own: assert property (@(posedge clk) 1 ##1 1 |=> q == $past(sum, 2));
endmodule
module watch #(parameter int W = 2) (input logic clk, input logic [W-1:0] seen, q, input logic b);
  logic [W-1:0] was; logic since = 0;
  always_ff @(posedge clk) begin was <= seen; since <= 1; end
  follows: assert property (@(posedge clk) since |-> leaf.n[1] == was);
  high: cover property (@(posedge clk) since && leaf.b == b);
endmodule
"""


def slices(text, width, count, place):
    """The bits of one element: the leftmost element has the highest ones."""
    low = (count - 1 - place) * width
    return f"{width}'(({text}) >> {low})" if low else f"{width}'({text})"


class Group:
    """One declaration of instances, with the connections of each element."""

    def __init__(self, rng, name, prefix, lines, checks, loop=None):
        width, add = rng.randint(1, 3), rng.randint(0, 3)
        dims = [] if rng.random() < 0.25 else [
            tuple(rng.sample([low, low + size - 1], 2)) if size > 1 else (low, low)
            for low, size in ((rng.randint(-2, 2), rng.randint(1, 3))
                              for _ in range(1 if rng.random() < 0.7 else 2))]
        elements = [((), 0)]
        count = 1
        for left, right in dims:
            step = 1 if left <= right else -1
            size = abs(left - right) + 1
            elements = [(index + (i,), place * size + n) for index, place in elements
                        for n, i in enumerate(range(left, right + step, step))]
            count *= size
        self.states, self.labels = [], []
        sums = ["x", "y", "x ^ y", "{x, y}", "{y, x[3:0]}", "{4{x[4:1]}} + y"]
        wide = f"{width * count}'({rng.choice(sums)}{f' + {loop}' if loop else ''})"
        shared = f"{width}'({rng.choice(sums)})"
        kind = rng.choice(["wide", "wide", "shared", "words"] if len(dims) == 1 else
                          ["wide", "wide", "shared"])
        bits = f"{count}'({rng.choice(sums)})" if rng.random() < 0.7 else "x[0]"
        lines.append(f"logic [{width * count - 1}:0] {name}_a, {name}_q; assign {name}_a = {wide};")
        a = f"{name}_a" if rng.random() < 0.5 else wide
        outs = f"{name}_q"
        if kind == "words":
            left, right = rng.choice([(0, count - 1), (count, 1), (-1, count - 2)])
            step = 1 if left <= right else -1
            numbers = list(range(left, right + step, step))
            lines.append(f"logic [{width - 1}:0] {name}_w [{left}:{right}], {name}_v "
                         f"[{left}:{right}];")
            for place, i in enumerate(numbers):
                lines.append(f"assign {name}_w[{i}] = "
                             f"{slices(f'{name}_a', width, count, place)};")
            lines.append(f"assign {name}_q = {{{', '.join(f'{name}_v[{i}]' for i in numbers)}}};")
            a, outs = f"{name}_w", f"{name}_v"
        elif kind == "shared":
            a = shared
        declared = "".join(f"[{left}:{right}]" for left, right in dims)
        lines.append(f"leaf #(.W({width}), .ADD({add})) {name}{declared}(.clk(clk), .a({a}), "
                     f".b({bits}), .q({outs}), .c());")
        for index, place in elements:
            inner = name + "".join(f"[{i}]" for i in index)
            path = prefix + inner
            value = shared if kind == "shared" else slices(f"{name}_a", width, count, place)
            bit = "x[0]" if bits == "x[0]" else slices(bits, 1, count, place)
            outer = f"{prefix.split('[')[0]}[{loop}].{inner}" if loop else path
            full = rng.choice([inner, outer, "m." + outer])
            checks.append((f"in_{len(checks)}", f"{full}.a == {value} && {inner}.b == {bit} && "
                           f"{inner}.sum == {width}'({value} + {add} + {bit})", f"{inner}.a[0]",
                           f"{value} >> 0", width))
            checks.append((f"out_{len(checks)}", f"{full}.q == {inner}.n[2] && {full}.W == {width}"
                           f" && {inner}.eye.seen == {inner}.sum && "
                           f"{slices(f'{name}_q', width, count, place)} == {full}.q", None, None,
                           width))
            self.states += [f"{path}.{s}" for s in ("n[1]", "n[2]", "eye.was", "eye.since")]
            self.labels += [f"{path}.{s}" for s in ("own", "eye.follows", "eye.high")]


def generated(exe, rng, sim):
    lines, checks, states, labels = [], [], [], []

    def add(prefix="", loop=None):
        inside, own = [], []
        group = Group(rng, f"u{len(lines)}", prefix, inside, own, loop)
        for name, goal, _, _, _ in own:
            name = f"{name}_{len(lines)}"
            inside.append(f"{name}: assert property (@(posedge clk) {goal});")
            labels.append(prefix + name)
        name, _, bit, value, _ = rng.choice([one for one in own if one[2]])
        name = f"bad_{name}_{len(lines)}"
        inside.append(f"{name}: assert property (@(posedge clk) {bit} != 1'({value}));")
        labels.append(prefix + name)
        states.extend(group.states)
        labels.extend(group.labels)
        return "\n  ".join(inside)
    for number in range(rng.randint(1, 3)):
        kind = rng.choice(["plain", "plain", "if", "for"])
        if kind == "plain":
            lines.append(add())
        elif kind == "if":
            lines.append(f"if (1) begin : g{number}\n  {add(f'g{number}.')}\n  end")
        else:
            state = rng.getstate()
            for i in range(2):
                # Both iterations have the same text.
                rng.setstate(state)
                text = add(f"g{number}[{i}].", "i")
            lines.append(f"for (genvar i = 0; i < 2; i++) begin : g{number}\n  {text}\n  end")
    attach = "bind leaf watch #(.W(W)) eye(.clk, .seen(sum), .q, .b);\n"
    design = LEAF + (attach if rng.random() < 0.5 else "") + (
        "module m(input logic clk, input logic [7:0] x, y);\n  " + "\n  ".join(lines)
        + "\nendmodule\n")
    if attach not in design:
        design += attach
    report = test(exe, design, 1, depth=4)
    trace = next(p["trace"] for p in report["properties"] if p.get("trace"))
    found = {name for name in trace[0] if name not in ("x", "y")}
    check(found == set(states), (design, found ^ set(states)))
    status = {p["id"]: p["status"] for p in report["properties"]}
    check(sorted(status) == sorted(labels), (design, set(status) ^ set(labels)))
    for name, got in status.items():
        last = name.split(".")[-1]
        wanted = "FAILED" if last.startswith("bad") else "COVERED" if last == "high" else \
            "BOUNDED_SAFE"
        check(got == wanted, (design, name, got))
    if sim:
        # The simulator must find each register under the same path. Below its testbench the
        # design is not the top any more. Assertions there cannot read words of an array.
        source = re.sub(r"\.n\[(\d)\]", r".n\1", re.sub(r"\bm\.", "", design))
        run_replay(exe, source, sim, next(n for n in labels if "bad" in n), 1, 4)
    return len(states) // 4


FIFO = """package types; typedef enum logic [1:0] {EMPTY, SOME, FULL} level_t; endpackage
module fifo import types::*; (input logic clk, rst_n, push, pop, input logic [2:0] d,
                              output logic [2:0] q, output level_t level);
  logic [2:0] mem [4]; logic [1:0] wr, rd; logic [2:0] count;
  wire doPush = push && count != 4, doPop = pop && count != 0;
  assign q = mem[rd]; assign level = count == 0 ? EMPTY : count == 4 ? FULL : SOME;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin wr <= 0; rd <= 0; count <= 0; end
    else begin
      if (doPush) begin mem[wr] <= d; wr <= wr + 1; end
      if (doPop) rd <= rd + 1;
      count <= count + doPush - doPop;
    end
endmodule
module fifo_props import types::*; (input logic clk, rst_n, input level_t level, input logic doPush,
                                    input logic [2:0] count);
  default clocking @(posedge clk); endclocking
  default disable iff (!rst_n);
  logic [2:0] pushed, first; logic waiting;
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) waiting <= 0;
    else if (doPush && !waiting && count == 0) begin waiting <= 1; first <= fifo.d; end
    else if (fifo.doPop) waiting <= 0;
  assign pushed = fifo.mem[fifo.rd];
  data: assert property (waiting && count == 1 && fifo.wr == fifo.rd + 2'd1 |-> pushed == first);
  size: assert property (count <= 4 && (level == FULL) == (count == 4));
  diff: assert property (2'(fifo.wr - fifo.rd) == count[1:0]);
  full: cover property (level == FULL ##1 $fell(fifo.push) && fifo.level == SOME);
endmodule
"""
USE = """module m(input logic clk, rst_n, push, pop, take, input logic [2:0] d);
  logic [2:0] q [2]; types::level_t level [2];
  fifo a(.clk, .rst_n, .push, .pop, .d, .q(q[0]), .level(level[0]));
  fifo b(.clk, .rst_n, .push(a.doPop), .pop(take), .d(a.q), .q(q[1]), .level(level[1]));
  logic run = 0; always_ff @(posedge clk) run <= 1;
  start: assume property (@(posedge clk) run || !rst_n);
endmodule
"""


def directed(exe, sim):
    checks = {"data", "size", "diff", "full"}
    # Only the last form also works in a testbench, where m is not the top any more.
    for target, bound in [("fifo : m.a", "a"), ("m.b", "b"), ("fifo: m.a, m.b", "ab"),
                          ("fifo", "ab")]:
        design = (FIFO + USE + f"bind {target} fifo_props props(.clk, .rst_n, .level, .doPush, "
                  ".count(count));\n")
        report = test(exe, design, 0, depth=9)
        status = {p["id"]: p["status"] for p in report["properties"]}
        check(status == {f"{i}.props.{name}": "COVERED" if name == "full" else "BOUNDED_SAFE"
                         for i in bound for name in checks}, (design, status))
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(design)
        # A proof and an invariant use the names of registers in all modules.
        r = subprocess.run([exe, "--k-induct", "b.props.size", "m", "2", sv, out],
                           capture_output=True, text=True, timeout=60)
        check(r.stdout == "ALL_UNSAT\n" and r.returncode == 0, r)
        r = subprocess.run([exe, "--find-invariant", "a.props.diff", "m", sv, Path(tmp) / "inv"],
                           capture_output=True, text=True, timeout=120)
        check(r.stdout == "INVARIANT_FOUND\n" and r.returncode == 0, r)
        # The names in an invariant work in an assertion of the top module.
        clauses = json.loads((Path(tmp) / "inv/invariant.json").read_text())["invariant"]
        check(any("a.count" in clause for clause in clauses), clauses)
        again = design.replace("  start: assume", "  all: assert property (@(posedge clk) "
                               + " && ".join(f"({c})" for c in clauses) + ");\n  start: assume")
        report = test(exe, again, 0, depth=9)
        check([p["status"] for p in report["properties"] if p["id"] == "all"] == ["BOUNDED_SAFE"],
              report)
        if sim:
            out = Path(tmp) / "bounded"
            r = subprocess.run([exe, "--details", "m", "9", sv, out], capture_output=True,
                               text=True, timeout=60)
            signals = json.loads((out / "report.json").read_text())["signals"]
            states = [name for name, meta in signals.items() if meta["kind"] == "state"]
            for label in ("a.props.full", "b.props.full"):
                r = subprocess.run([sys.executable, "-B", REPLAY, out / "report.json", label,
                                    Path(tmp) / label, "--source", sv, "--sim", sim,
                                    *(f"--deposit={name}" for name in states)],
                                   capture_output=True, text=True, timeout=60)
                check(r.returncode == 0, (design, r))


def rejected(exe):
    base = ("module leaf(input logic clk, a, output logic q); logic n; assign q = !n;\n"
            "  always_ff @(posedge clk) n <= a; endmodule\n")

    def fails(body, message, after=""):
        design = (f"{base}module m(input logic clk, x); logic y; leaf u(.clk, .a(x), .q(y));\n"
                  f"{body}\np: assert property (@(posedge clk) y == y);\nendmodule\n{after}")
        with tempfile.TemporaryDirectory() as tmp:
            sv = Path(tmp) / "design.sv"
            sv.write_text(design)
            r = subprocess.run([exe, "m", "3", sv, Path(tmp) / "out"], capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == REJECTED and message in r.stderr and
                  not (Path(tmp) / "out").exists(), (design, message, r))

    other = "assignment to a signal of another module"
    fails("always_ff @(posedge clk) u.n <= x;", other)
    fails("assign u.a = x;", other)
    fails("always_comb u.q = x;", other)
    fails("initial u.n = 0;", other)
    fails("leaf v(.clk, .a(x), .q(u.n));", other)
    fails("assign u.a = u.q;", other)
    fails("wire z = u.missing;", "slang rejected source")
    fails("wire z = w[2].q; leaf w[0:1](.clk, .a(x), .q());", "slang rejected source")
    fails("leaf w[0:1](.clk(x), .a(x), .q());", "child clock must be connected to clk")
    fails("wire z = u.clk; c: cover property (@(posedge clk) z);",
          "unknown signal or clock used as data: ")
    fails("function logic f(input logic i); return i ^ u.n; endfunction\nwire z = f(x);",
          "a function may use only its arguments and its own variables: n")
    fails("", "combinational cycle", "module loop(input logic clk, output logic o);\n"
          "assign o = m.v.o; endmodule\nbind m loop v(.clk, .o());")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay a witness")
    args = parser.parse_args()
    exe, rng = args.exe.resolve(), random.Random(args.seed)
    directed(exe, args.sim)
    rejected(exe)
    instances = sum(generated(exe, rng, args.sim) for _ in range(args.count))
    print(f"{args.count} designs with {instances} instances checked")


if __name__ == "__main__":
    main()
