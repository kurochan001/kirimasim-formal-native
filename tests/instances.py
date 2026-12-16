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
        design += f"if (i == {i}) begin : selected\n"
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


def main():
    exe = Path(sys.argv[1]).resolve()
    rng = random.Random(int(sys.argv[3]) if len(sys.argv) > 3 else 1)
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 30
    for _ in range(count):
        generated(exe, rng)
    for snippet in [
        "wire [1:0] z; leaf u(x[0], x, z);",
        "wire [1:0] z; leaf u(clk, x, z); leaf v(clk, x, z);",
        "wire [1:0] z; leaf u(clk, x, z); assign z = x;",
        "logic [1:0] z; leaf u(clk, x, z); always_ff @(posedge clk) z <= x;",
        "wire [2:0] z; leaf u(clk, x, z);",
        "wire [3:0] z; leaf u(clk, x, z[1:0]);",
        "wire [1:0] z; leaf u(clk, , z);",
        "wire [1:0] z; leaf u(clk, x, );",
        "wire [1:0] z; leaf u(clk, x, z); a: cover property (@(posedge clk) u.q != 0);",
    ]:
        test(exe, LEAF + "module m(input logic clk, input logic [1:0] x); " + snippet +
             " p: cover property (@(posedge clk) x != 0); endmodule", 2)
    test(exe, """module pass(input logic d, output wire q); assign q = d; endmodule
      module m(input logic clk);
        wire a, b; pass one(a,b); pass two(b,a);
        p: cover property (@(posedge clk) a);
      endmodule""", 2)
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
