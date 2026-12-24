# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check cross-sample assumptions, trace prefixes and a late contradiction."""
import subprocess
import sys
import tempfile
from pathlib import Path

from antecedents import run_case
from random_diff import check

exe = Path(sys.argv[1]).resolve()
source = """module m(input logic clk, x);
  logic q = 0;
  always_ff @(posedge clk) q <= x;
  toggle: assume property (@(posedge clk) 1'b1 |=> x != $past(x));
  expected: assert property (@(posedge clk) 1'b1 |=> q != x);
  now: cover property (@(posedge clk) x);
  late: cover property (@(posedge clk) q && x);
  check_gate: assert property (@(posedge clk) x |=> !x);
endmodule"""
for depth in (2, 5, 40):
    r = run_case(exe, source, depth, 4)
    by_id = {p["id"]: p for p in r["properties"]}
    check(r["assumptions"] == ["toggle"] and by_id["expected"]["status"] == "BOUNDED_SAFE", r)
    check(by_id["now"]["sample"] == 0 and by_id["late"]["status"] == "NOT_REACHED", r)
    a = by_id["check_gate"]["antecedent"]
    check(a["sample"] == 0 and [row["x"] for row in a["trace"]] == [1, 0], a)

# At t=0 we can still observe x=1, even though no legal successor exists.
# At t=1 only paths on which x was zero survive.
prefix = """module m(input logic clk, x);
  abandon: assume property (@(posedge clk) x |=> 1'b0);
  early: assert property (@(posedge clk) !x);
  delayed_check: assert property (@(posedge clk) x |=> 1'b0);
endmodule"""
r = run_case(exe, prefix, 40, 1)
early, delayed = r["properties"]
check(early["sample"] == 0 and early["trace"] == [{"x": 1}], early)
check(delayed["status"] == "BOUNDED_SAFE" and
      delayed["antecedent"]["status"] == "NOT_REACHED", delayed)

late = """module m(input logic clk);
  logic [4:0] count = '0;
  always_ff @(posedge clk) count <= count + 5'd1;
  stop: assume property (@(posedge clk) count == 17 |=> 1'b0);
  hit: cover property (@(posedge clk) count == 17);
  fail: assert property (@(posedge clk) count != 16);
  never_hit: cover property (@(posedge clk) count == 18);
endmodule"""
r = run_case(exe, late, 18, 1)
check("first_illegal" not in r and r["properties"][0]["sample"] == 17, r)
r = run_case(exe, late, 40, 2)
check(r["first_illegal"] == 18 and r["status"] == "INCONSISTENT", r)
hit, fail, miss = r["properties"]
check(hit["sample"] == 17 and fail["sample"] == 16, r)
check(miss["reason"] == "inconsistent" and miss["checked_samples"] == 18, r)

with tempfile.TemporaryDirectory() as tmp:
    sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
    sv.write_text(source)
    p = subprocess.run([exe, "--induct", "expected", "--invariant", "1'b1", "m", sv, out],
                       text=True, capture_output=True, timeout=15)
    check(p.returncode == 2 and not out.exists() and
          "invalid or unsupported: induction requires same-cycle assumptions" in p.stderr, p)

for unsupported in ("$past(x) |=> x", "x |=> $past($past(x))", "x |=> $past(x,2)",
                    "x |-> $past(x)", "x |=> ##[1:$] x"):
    run_case(exe, source.replace("1'b1 |=> x != $past(x)", unsupported), 5, 2, reject=True)
print("checked cross-sample assumptions, a non-extendible prefix and a late contradiction")
