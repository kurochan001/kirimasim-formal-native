# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check elaborated instance paths, per-instance parameters, state and connections."""
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from combinational import test
from random_diff import check

LEAF = """module leaf #(parameter logic [1:0] MASK=0)
  (input logic clk, input logic [1:0] d, output logic [1:0] q);
  always_ff @(posedge clk) q <= d ^ MASK;
  copy: assert property (@(posedge clk) 1'b1 |=> q == $past(d));
  high: cover property (@(posedge clk) q == 3);
endmodule
module wrap #(parameter int KEY=0)
  (input logic clk, input logic [1:0] d, output wire [1:0] q);
  leaf #(.MASK(2'(KEY))) u(.clk(clk), .d(d), .q(q));
endmodule
"""


def generated(exe, rng):
    lanes = rng.randint(2, 6)
    key = rng.randrange(4)
    add = rng.randrange(4)
    direction = rng.choice([-1, 1])
    lo, hi = (0, lanes - 1) if direction == 1 else (lanes - 1, 0)
    loop = "i++" if direction == 1 else "i--"
    design = LEAF + f"""module m(input logic clk, input logic [1:0] x);
      for (genvar i = {lo}; i {'<=' if direction == 1 else '>='} {hi}; {loop}) begin : lane
        wire [1:0] q;
        wrap #(.KEY(i + {key})) unit(clk, x + 2'd{add}, q);
    """
    # Generate the reference table in Python. Each literal assertion checks one
    # input for every lane, independent of the DUT's parameterized expression.
    expected = set()
    for i in range(lanes):
        prefix = f"lane[{i}]."
        expected.update({prefix + "unit.u.copy", prefix + "unit.u.high"})
        design += f"{'else ' * (i > 0)}if (i == {i}) begin : selected\n"
        for value in range(4):
            result = ((value + add) % 4) ^ ((i + key) % 4)
            design += (f"p{value}: assert property (@(posedge clk) x == 2'd{value} "
                       f"|=> q == 2'd{result});\n")
            expected.add(prefix + f"selected.p{value}")
        design += "end\n"
    design += "end\nendmodule\n"
    report = test(exe, design, 1)
    props = {p["id"]: p for p in report["properties"]}
    check(set(props) == expected and len(props) == len(report["properties"]), report)
    states = {f"lane[{i}].q" for i in range(lanes)}
    check(report["signals"].keys() == states | {"x"}, report["signals"])
    for i in range(lanes):
        prefix = f"lane[{i}]."
        fault = (i + key) % 4
        p = props[prefix + "unit.u.copy"]
        check(p["status"] == ("FAILED" if fault else "BOUNDED_SAFE"), p)
        if fault:
            check(p["sample"] == 1, p)
            initial, after = p["trace"]
            operand = (int(initial["x"], 2) + add) % 4
            for j in range(lanes):
                check(int(after[f"lane[{j}].q"], 2) == operand ^ ((j + key) % 4), p)
        high = props[prefix + "unit.u.high"]
        check(high["sample"] == 0 and high["trace"][0][prefix + "q"] == "11", high)
        for v in range(4):
            check(props[prefix + f"selected.p{v}"]["status"] == "BOUNDED_SAFE", props)


def connections(exe):
    """Outputs that stay open, are split or change their width and sign."""
    child = """module child(input logic clk, input logic [1:0] a, output logic [1:0] q,
                 output logic signed [2:0] s, output logic none);
      always_ff @(posedge clk) begin {q, none} <= {a, a == 0}; s <= a[0] ? -3'sd2 : 3'sd1; end
      zero: assert property (@(posedge clk) 1'b1 |=> none == (q == 0));
    endmodule
    """
    report = test(exe, child + """module m(input logic clk, input logic [1:0] a);
      wire high, low;
      wire [5:0] bus;
      wire [3:0] wide;
      logic [1:0] narrow;
      wire signed [1:0] flip;
      logic [0:1] back;
      child split(.clk, .a, .q({high, low}), .s(bus[4:2]), .none());
      child parts(.clk, .a(~a), .q(bus[1:0]), .s(wide), .none(bus[5]));
      child open(.clk, .a, .q(), .s(narrow));
      child sign(.clk, .a, .q(flip));
      child order(.clk, .a, .q(back));
      p: assert property (@(posedge clk) 1'b1 |=> {high, low} == $past(a) && back == $past(a) &&
        bus == {&$past(a), ($past(a[0]) ? 3'd6 : 3'd1), ~$past(a)});
      q: assert property (@(posedge clk) 1'b1 |=>
        wide == ($past(a[0]) ? 4'd1 : 4'd14) && narrow == ($past(a[0]) ? 2'd2 : 2'd1));
      r: assert property (@(posedge clk) 1'b1 |=> (flip < 0) == $past(a[1]));
      msb: assert property (@(posedge clk) 1'b1 |=> back[0] == $past(a[1]));
      wrong: assert property (@(posedge clk) 1'b1 |=> wide != 4'd14);
    endmodule""", 1, ("--details",))
    status = {p["id"]: p["status"] for p in report["properties"]}
    check(status.pop("wrong") == "FAILED" and set(status.values()) == {"BOUNDED_SAFE"} and
          len(status) == 9, report)
    # A split output keeps the name of the port. A whole signal uses the name in the parent.
    instances = ("split", "parts", "open", "sign", "order")
    check(set(report["signals"]) == {"a"} | {f"{i}.{o}" for i in instances
                                             for o in ("q", "s", "none")}, report["signals"])
    # An open output of a child in a child, and a split one that another child drives.
    test(exe, child + """module mid(input logic clk, input logic [1:0] a, output logic [1:0] y,
                                    output logic unused);
        child deep(.clk, .a, .q(y), .none(unused));
      endmodule
      module m(input logic clk, input logic [1:0] a);
        logic high, low;
        mid one(.clk, .a, .y({high, low}));
        p: assert property (@(posedge clk) 1'b1 |=> {high, low} == $past(a));
      endmodule""")
    test(exe, """module two(input logic a, b, output logic [2:0] q);
        assign q[0] = a;
        assign q[2:1] = {2{!b}};
      endmodule
      module m(input logic clk, x);
        wire y; wire [1:0] z;
        two u(.a(x), .b(y), .q({z, y}));
        p: assert property (@(posedge clk) y == x && z == {2{!x}});
      endmodule""")
    # Each part has its own dependencies, so a value may pass through a child twice.
    test(exe, """module twice(input logic [1:0] d, output logic [1:0] q); assign q = ~d; endmodule
      module m(input logic clk, x);
        wire [2:0] w;
        assign w[0] = x;
        twice one(.d({2{w[0]}}), .q({w[2], w[1]}));
        wire z, n;
        twice two(.d(w[2:1]), .q({z, n}));
        p: assert property (@(posedge clk) w == {~x, ~x, x} && z == x && n == x);
      endmodule""")


def main():
    exe = Path(sys.argv[1]).resolve()
    rng = random.Random(int(sys.argv[3]) if len(sys.argv) > 3 else 1)
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    for _ in range(count):
        generated(exe, rng)
    connections(exe)
    for snippet, message in [
        ("wire [1:0] z; leaf u(x[0], x, z);", "unknown signal or clock used as data: u.d"),
        ("wire [1:0] z; leaf u(^x, x, z);",
         "expected an input of the top module as a clock: u.clk"),
        ("wire [1:0] z; leaf u(clk, x, z); leaf v(clk, x, z);",
         "conflicting child output drivers"),
        ("wire [1:0] z; leaf u(clk, x, z); leaf v(clk, x, {z[0], z[1]});",
         "assignment to a connected port"),
        ("wire [1:0] z; leaf u(clk, x, {z[0], z[1]}); leaf v(clk, x, z[1:0]);",
         "multiple combinational drivers for z"),
        ("wire [1:0] z; leaf u(clk, x, z); assign z = x;", "assignment to a connected port"),
        ("wire [1:0] z; leaf u(clk, x, z[1:0]); assign z = x;",
         "multiple combinational drivers for z"),
        ("logic [1:0] z; leaf u(clk, x, z); always_ff @(posedge clk) z <= x;",
         "assignment to a connected port"),
        ("logic [1:0] z; leaf u(clk, x, z[1:0]); always_ff @(posedge clk) z <= x;",
         "assignment to non-state signal"),
        ("wire [2:0] z; leaf u(clk, x, z[1:0]); c: cover property (@(posedge clk) ^z);",
         "undriven signal: z[2], needed by property c"),
        ("wire [1:0] z; leaf u(clk, x, {z, z[0]});",
         "a concatenation may assign one bit twice: z"),
        ("leaf u(clk, x, x);", "conflicting child output drivers"),
        ("leaf u(clk, x, {x[0], x[1]});", "invalid combinational assignment target"),
        ("logic [1:0] z [0:1]; leaf u(clk, x, z[0]); wire w = z[x[0]][0]; "
         "c: cover property (@(posedge clk) w);", "undriven signal: z[1], needed by property c"),
        ("logic [1:0] z = 0; leaf u(clk, x, z[1:0]);", "expected an uninitialized"),
        ("wire [1:0] z; leaf u(clk, , z);", "unconnected input: d"),
        ("wire [1:0] z; leaf u(.clk(clk), .q(z));", "unconnected input: d"),
        ("wire [1:0] z; leaf u(clk, x, z); assign u.q[0] = x[0];",
         "assignment to a signal of another module"),
    ]:
        # Every module is used. A second top would be rejected for another reason.
        test(exe, LEAF[:LEAF.index("module wrap")] +
             "module m(input logic clk, input logic [1:0] x); " + snippet +
             " p: cover property (@(posedge clk) x != 0); endmodule", 2, message=message)
    test(exe, """module pass(input logic d, output wire q); assign q = d; endmodule
      module m(input logic clk);
        wire a, b; pass one(a,b); pass two(b,a);
        p: cover property (@(posedge clk) a);
      endmodule""", 2, message="combinational cycle")
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "input.sv", Path(tmp) / "out"
        sv.write_text("""module m(input logic clk);
          for (genvar i=0; i<2; i++) begin : part
            logic q = 1'b0;
            always_ff @(posedge clk) q <= i[0];
            hit: cover property (@(posedge clk) q);
          end
        endmodule""")
        p = subprocess.run([exe, "--induct", "part[0].hit", "--invariant", "!part[0].q",
                            "m", sv, out], text=True, capture_output=True, timeout=10)
        check(p.returncode == 0, p)
        r = json.loads((out / "induction.json").read_text())
        check(r["status"] == "ALL_UNSAT" and r["invariant"] == "!part[0].q", r)
    print(f"{count} generated hierarchies, connections, labels and induction checks passed")


if __name__ == "__main__":
    main()
