# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Directed checks for the experimental single-bit induction interface."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from k_together import legal_paths
from random_diff import check

exe = Path(sys.argv[1]).resolve()
CODES = {"ALL_UNSAT": 0, "CANDIDATE_REJECTED": 1, "INCONSISTENT": 2, "INCONCLUSIVE": 4}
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
        if code == 2 and not p.stdout:
            check(not out.exists() and "invalid or unsupported:" in p.stderr, p)
            return
        r = json.loads((out / "induction.json").read_text())
        paths = legal_paths(r)
        check({f.name for f in out.iterdir()} == {"induction.json"} |
              ({"continuation.smt2"} if "formula" in paths else set()), p)
        check(r["schema"] == "kirimasim-formal/induction/1" and r["top"] == "m", r)
        check(p.stdout.strip() == r["status"] and code == CODES[r["status"]], r)
        check(r["status"] != "ALL_UNSAT" or paths["status"] == "ENDLESS", r)
        check(("first_illegal" in r) == (r["status"] == "INCONSISTENT"), r)
        return r


def verify(label, expected=(), predicate=None, design=fsm, status=None):
    args = [] if predicate is None else ["--invariant", predicate]
    status = status or ("CANDIDATE_REJECTED" if expected else "ALL_UNSAT")
    r = invoke(design, "--induct", label, *args, "--query-timeout-ms=750", code=CODES[status])
    check(r and r["status"] == status, (status, r))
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
r = verify("edge_goal", (), "1'b1", dead, "INCONSISTENT")
check(r["first_illegal"] == 1 and "legal_paths" not in r, r)
verify("edge_goal", ["initiation"], "1'b0", dead.replace("!q);", "q);"))

# All paths end late or never. q is never set, but only the candidate says so.
counter = "module m(input logic clk, en);\n" + "".join(
    f"  logic n{i} = 0;\n  always_ff @(posedge clk) n{i} <= n{i} ^ (" +
    " && ".join(["STEP", *(f"n{j}" for j in range(i))]) + ");\n" for i in range(9)) + """
  logic q = 0, u = 0;
  always_ff @(posedge clk) begin q <= q && en; u <= q; end
  legal: assume property (@(posedge clk) LIMIT);
  p: assert property (@(posedge clk) !q);
  hit: cover property (@(posedge clk) q && en);
  other: assert property (@(posedge clk) !n0);
endmodule
"""
for enable, limit, status, expected in (
        ("1'b1", "!(n7 && n6 && n3)", "INCONSISTENT", 200),
        ("1'b1", "!(n8 && n5 && n3 && n2)", "INCONCLUSIVE", ("bound_exhausted", 256)),
        ("en", "!(n8 && n5 && n3 && n2)", "ALL_UNSAT", "frames"),
        ("1'b1", "!u", "ALL_UNSAT", "formula"), ("1'b1", "!q || en", "ALL_UNSAT", "formula")):
    for label in ("p", "hit"):
        r = verify(label, (), "!q", counter.replace("STEP", enable).replace("LIMIT", limit), status)
        paths = r.get("legal_paths", {})
        check(expected == (r["first_illegal"] if status == "INCONSISTENT" else
                           (paths["reason"], paths["checked_samples"]) if status == "INCONCLUSIVE"
                           else next(k for k in ("frames", "formula") if k in paths)), (limit, r))
# No path has a legal sample 0, or none goes on from there.
free = counter.replace("STEP", "1'b1")
for limit, end in (("en && !en", 0), ("u", 0), ("!n0", 1), ("!n0 || u", 1)):
    r = verify("p", (), "!q", free.replace("LIMIT", limit), "INCONSISTENT")
    check(r["first_illegal"] == end, (limit, r))
# A rejected candidate leaves the question open.
r = verify("p", ["closure", "exclusion"], "!u", free.replace("LIMIT", "!n0"))
check("legal_paths" not in r, r)

for label in ["legal", "unknown", "drive", "next_a", ""]:
    invoke(fsm, "--induct", label, code=2)
for expr in ["", " ", "a && advance", "clk", "c", "$past(b)", "a |=> b", "(b", "a b",
             "b)", "a + b", "a ^~ b", "1'bx", "!", "!" * 300 + "b", 'b; "x"']:
    invoke(fsm, "--induct=s11", "--invariant", expr, code=2)
for args in [["--induct", "s10", "--induct", "s11"], ["--invariant", "a"],
             ["--induct=s11", "--invariant=a", "--invariant=b"]]:
    invoke(fsm, *args, code=2)
print("induction, delayed and constrained goals, rejected candidates and invalid input passed")
