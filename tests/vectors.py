# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Directed tests for packed assignments, signal metadata, arithmetic and unsupported boundaries."""
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check
from vector_diff import Word, run

exe = Path(sys.argv[1]).resolve()


def invoke(source, reject=False, induction=False):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        sv = root / "design.sv"
        sv.write_text(source)
        out = root / "out"
        args = ["--induct", "p", "m"] if induction else ["m", "5"]
        p = subprocess.run([exe, *args, sv, out], text=True, capture_output=True, timeout=15)
        if reject:
            check(p.returncode == 2 and not out.exists(), (p, source))
            check(p.stderr.rstrip().splitlines()[-1].startswith("invalid or unsupported: "), p)
            return
        check(p.returncode == 0, (p, source))
        report = json.loads((out / "report.json").read_text())
        check(report["status"] in ("BOUNDED_SAFE", "COVERED"), report)
        return report


# Every input, both carry truncation and an extra carry bit, signed/mixed comparison.
with tempfile.TemporaryDirectory() as tmp:
    rng = random.Random(927)
    for i, (x, y, q, op) in enumerate([
        (Word(2, False), Word(2, False), Word(width, False), "+") for width in (2, 3)
    ] + [
        (Word(2, True), Word(3, signed), Word(1, False), "<") for signed in (False, True)
    ] + [
        (Word(1, True), Word(1, True), Word(4, False), "copy"),
        (Word(2, True), Word(1, False), Word(4, True), "copy"),
    ]):
        run(exe, Path(tmp), rng, i, x, y, q, op)


patch = """module m(input logic clk, input logic [0:1] d);
  logic [7:4] q = 4'b0011;
  always_ff @(posedge clk) begin
    q <= 4'd0;
    q[7:6] <= d;
    q[6:5] <= q[5:4];
    if (d[1]) q[4] <= q[7];
  end
  p: assert property (@(posedge clk) 1'b1 |=>
      q == $past({d[0], q[5:4], d[1] && q[7]}));
  c: cover property (@(posedge clk) q == 4'b1110 && d == 2'b01);
endmodule
"""
r = invoke(patch)
check(r["signals"]["q"] == dict(kind="state", width=4, signed=False, left=7, right=4), r)
check(r["signals"]["d"] == dict(kind="input", width=2, signed=False, left=0, right=1), r)
hit = r["properties"][1]
check(hit["sample"] == 1 and hit["trace"][0]["q"] == "0011"
      and hit["trace"][1] == {"q": "1110", "d": "01"}, hit)
invoke(patch, reject=True, induction=True)

split = """module m(input logic clk, x, y);
  logic [-3:0] q;
  always @(posedge clk) q[-3:-2] <= {x, y};
  always @(posedge clk) q[-1:0] <= {y, x};
  p: assert property (@(posedge clk) 1'b1 |=> q == $past({x, y, y, x}));
endmodule
"""
invoke(split)
invoke(split.replace("q[-1:0] <=", "q[-2:-1] <="), reject=True)

wide = """module m(input logic clk);
  logic signed [128:0] q = '1;
  always_ff @(posedge clk) q <= q + 1;
  signed_q: assert property (@(posedge clk) q[128] |-> q < 0);
  p: cover property (@(posedge clk) q == 129'd0);
  c: cover property (@(posedge clk) q == 129'h1ffffffffffffffffffffffffffffffff);
endmodule
"""
r = invoke(wide)
check(r["signals"]["q"]["signed"], r)
check(r["properties"][1]["trace"] == [{"q": "1" * 129}, {"q": "0" * 129}], r)
check(r["properties"][2]["sample"] == 0, r)

invoke("""module m(input logic clk, x);
  logic [1:0] q, r;
  always_ff @(posedge clk) begin q <= q[x]; r <= '0; r[x] <= x; end
  ok: assert property (@(posedge clk) 1'b1 |=> q == $past(q[x]) && r == {$past(x), 1'b0});
endmodule""")

for body in [
    "logic [1:0] q; always_ff @(posedge clk) q <= q[2];",
    "logic [1:0] q; always_ff @(posedge clk) q <= q[0:1];",
    "logic [1:0] q; always_ff @(posedge clk) q <= q[2:1];",
    "logic [1:0] q; always_ff @(posedge clk) q[0] <= x;",
    "logic [1:0] q; always_ff @(posedge clk) q <= {q[1], 1'bz};",
    "logic [1:0] q; always_ff @(posedge clk) q <= 'z;",
    "logic [1:0] q; always_ff @(posedge clk) q <= q[bit'(1'bz)];",
    "localparam bit [1:0] K = 2'bx0; logic [1:0] q; always_ff @(posedge clk) q <= K;",
    "logic [1:0] q; always_ff @(posedge clk) q <= q / x;",
    "logic [1:0] q; always_ff @(posedge clk) q <= x ** q;",
    "struct { logic [1:0] a; } q; always_ff @(posedge clk) q.a <= '0;",
    "logic [65536:0] q; always_ff @(posedge clk) q <= '0;",
    "logic [1:0] q [2]; always_ff @(posedge clk) q[0] <= 2'd0; wire r = q[x][0]; "
    "c: cover property (@(posedge clk) r);",
]:
    invoke("module m(input logic clk, x); " + body +
           " p: assert property (@(posedge clk) x); endmodule", reject=True)
invoke("module m(input logic [1:0] clk); p: assert property (@(posedge clk) 1'b1); endmodule",
       reject=True)
print("packed arithmetic, signedness, overlapping writes, ranges, 129-bit traces and rejections passed")
