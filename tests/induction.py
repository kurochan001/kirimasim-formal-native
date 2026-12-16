# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Directed checks for the experimental single-bit induction interface."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check

exe = Path(sys.argv[1]).resolve()
fsm = """module m(input logic clk, advance);
  logic a = 1'b0, b = 1'b0;
  always_ff @(posedge clk) if (advance) begin
    a <= b && !a;
    b <= !(a || b);
  end
  legal: assume property (@(posedge clk) a |-> !advance);
  s10: cover property (@(posedge clk) a && !b);
  s11: cover property (@(posedge clk) a && b);
  mutex: assert property (@(posedge clk) b |-> !a);
  drive: cover property (@(posedge clk) a && advance);
  next_a: assert property (@(posedge clk) advance |=> a == $past(b));
  wrong: assert property (@(posedge clk) b && advance |=> !a);
endmodule
"""


def invoke(design, *args, code):
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(design)
        p = subprocess.run([exe, *args, "m", sv, out], text=True, capture_output=True, timeout=15)
        check(p.returncode == code, p)
        if code == 2:
            check(not out.exists() and "invalid or unsupported:" in p.stderr, p)
            return
        check(list(out.iterdir()) == [out / "induction.json"], p)
        r = json.loads((out / "induction.json").read_text())
        check(r["schema"] == "kirimasim-formal/induction/1" and r["top"] == "m", r)
        check(p.stdout.strip() == r["status"] == ("ALL_UNSAT" if not code else "CANDIDATE_REJECTED"), r)
        return r


def verify(label, expected=(), predicate=None, design=fsm):
    args = [] if predicate is None else ["--invariant", predicate]
    r = invoke(design, "--induct", label, *args, "--query-timeout-ms=750", code=int(bool(expected)))
    check(r["target"]["id"] == label and r["budget"]["query_timeout_ms"] == 750, r)
    check(r["assumptions"] == ["legal"], r)
    for key in ("initiation", "closure", "exclusion"):
        result = r["checks"][key]
        if key in expected:
            check(result["status"] == "SAT" and result["frames"], r)
        else:
            check(result == {"status": "UNSAT"}, r)
    return r


check(verify("s11")["invariant"] == "!(a && b)", "negated cover")
frames = verify("s10", ["closure"])["checks"]["closure"]["frames"]
check([(f["a"], f["b"]) for f in frames] == [(0, 1), (1, 0)], frames)
verify("mutex")
verify("drive", predicate="!a || !b")
verify("next_a", predicate="!(a & b)")
verify("s11", ["initiation"], "1'b0")
verify("s11", ["closure"], "!a")
verify("s11", ["exclusion"], "1'b1")
verify("s11", predicate="!a || !b && 1'b1")
verify("s11", predicate="a != b | !a & !b")
verify("s11", predicate="(a ^ b) || ~a && ~b")
frames = verify("wrong", ["exclusion"], "!(a && b)")["checks"]["exclusion"]["frames"]
check(len(frames) == 2 and frames[0]["b"] == frames[0]["advance"] == frames[1]["a"] == 1, frames)

# The initial state can violate P even if no input is legal. The closure successor
# needs no legal input, whereas a delayed exclusion must honor both samples.
dead = """module m(input logic clk);
  logic q = 1'b0;
  always_ff @(posedge clk) q <= !q;
  legal: assume property (@(posedge clk) !q);
  edge_goal: assert property (@(posedge clk) !q |=> !q);
endmodule
"""
verify("edge_goal", ["closure"], "!q", dead)
verify("edge_goal", (), "1'b1", dead)
verify("edge_goal", ["initiation"], "1'b0", dead.replace("!q);", "q);"))

for label in ["legal", "unknown", "drive", "next_a", ""]:
    invoke(fsm, "--induct", label, code=2)
for expr in ["", " ", "a && advance", "clk", "c", "$past(b)", "a |=> b", "(b", "a b",
             "b)", "a + b", "a ^~ b", "1'bx", "!", "!" * 300 + "b", 'b; "x"']:
    invoke(fsm, "--induct=s11", "--invariant", expr, code=2)
for args in [["--induct", "s10", "--induct", "s11"], ["--invariant", "a"],
             ["--induct=s11", "--invariant=a", "--invariant=b"]]:
    invoke(fsm, *args, code=2)
print("induction, delayed and constrained goals, rejected candidates and invalid input passed")
