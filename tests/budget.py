# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Exercise the opt-in report, actual solver deadlines and preservation of earlier witnesses."""
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

exe = Path(sys.argv[1]).resolve()


def check(ok, context):
    if not ok:
        raise RuntimeError(context)


def run(source, code, *options, depth=4):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        sv = root / "input.sv"
        sv.write_text(source)
        dest = root / "out"
        p = subprocess.run([exe, "m", str(depth), sv, dest, *options],
                           text=True, capture_output=True, timeout=15)
        check(p.returncode == code, p)
        if code == 2 and not dest.exists():
            check("invalid or unsupported:" in p.stderr, p)
            return None
        report = json.loads((dest / "report.json").read_text())
        check(p.stdout.strip() == report["status"], p)
        return report


def findings(report):
    return {p["id"]: (p["status"], p["reason"], p["checked_samples"])
            for p in report["properties"]}


circuit = """module m(input logic clk, input logic signed d);
  logic q = 1'b0;
  always_ff @(posedge clk) q <= d;
  ok: assert property (@(posedge clk) d |=> q);
  hit: cover property (@(posedge clk) q);
  miss: cover property (@(posedge clk) q && !q);
endmodule
"""
legacy = run(circuit, 4)
check(set(legacy) == {"schema", "backend", "top", "depth", "assumptions", "properties", "status"},
      legacy)
for p in legacy["properties"]:
    check("reason" not in p and "checked_samples" not in p, p)
report = run(circuit, 4, "--details")
check(report["budget"] == {"query_timeout_ms": 3000, "total_timeout_s": None}, report)
check(report["signals"] == {
    "d": {"kind": "input", "signed": True, "width": 1, "left": 0, "right": 0},
    "q": {"kind": "state", "signed": False, "width": 1, "left": 0, "right": 0},
}, report)
check(set(report["versions"]) == {"native", "slang", "slang_revision", "z3"}, report)
check(findings(report) == {
    "ok": ("BOUNDED_SAFE", "bound_exhausted", 4),
    "hit": ("COVERED", "witness", 2),
    "miss": ("NOT_REACHED", "bound_exhausted", 4),
}, report)
custom = run(circuit, 4, "--total-timeout-s=30", "--query-timeout-ms", "1000")
check(custom["budget"] == {"query_timeout_ms": 1000, "total_timeout_s": 30}, custom)
check(findings(custom) == findings(report), custom)
for opt in ("--query-timeout-ms", "--total-timeout-s"):
    for args in [(opt,), (opt, "2", opt + "=1"), (opt + "=",), (opt, "0"), (opt, "-1"),
                 (opt, "+2"), (opt, "2.0"), (opt, "2147483648"), (opt, "1ms")]:
        check(run(circuit, 2, *args) is None, args)
check(run(circuit, 2, "--details", "--details") is None, "duplicate details")

dead_end = """module m(input logic clk);
  logic q = 1'b0;
  always_ff @(posedge clk) q <= 1'b1;
  legal: assume property (@(posedge clk) !q);
  early: assert property (@(posedge clk) q);
  later: cover property (@(posedge clk) q);
endmodule
"""
r = run(dead_end, 2, "--details")
check(r["first_illegal"] == 1 and findings(r) == {
    "early": ("FAILED", "witness", 1),
    "later": ("INCONCLUSIVE", "inconsistent", 1),
}, r)


def pigeonhole(n, trigger=False):
    # An unsatisfiable cover between two trivial goals makes the two limits observable.
    bits = [[f"x{p}_{h}" for h in range(n - 1)] for p in range(n)]
    terms = ["(" + " || ".join(row) + ")" for row in bits]
    terms += [f"!({a} && {b})" for column in zip(*bits) for a, b in itertools.combinations(column, 2)]
    while len(terms) > 1:
        terms = ["(" + " && ".join(terms[i:i+2]) + ")" for i in range(0, len(terms), 2)]
    inputs = ",".join(itertools.chain.from_iterable(bits))
    statement = (f"assert property (@(posedge clk) {terms[0]} |-> 1'b1)" if trigger else
                 f"cover property (@(posedge clk) {terms[0]})")
    return f"""module m(input logic clk,{inputs});
      hit: cover property (@(posedge clk) 1'b1);
      hard: {statement};
      ok: assert property (@(posedge clk) 1'b1);
    endmodule
    """


# The implication is trivial. Its antecedent alone is difficult to resolve.
r = run(pigeonhole(12, trigger=True), 0, "--antecedents", "--query-timeout-ms", "100")
check(r["status"] == "BOUNDED_SAFE" and r["properties"][1]["antecedent"] == {
    "status": "INCONCLUSIVE", "reason": "query_timeout", "checked_samples": 0,
}, r)
hard = pigeonhole(12)
r = run(hard, 4, "--query-timeout-ms", "100")
check(findings(r) == {
    "hit": ("COVERED", "witness", 1),
    "hard": ("INCONCLUSIVE", "query_timeout", 0),
    "ok": ("BOUNDED_SAFE", "bound_exhausted", 4),
}, r)
r = run(hard, 4, "--total-timeout-s", "1", "--query-timeout-ms", "10000")
check(r["stop_reason"] == "total_timeout" and findings(r) == {
    "hit": ("COVERED", "witness", 1),
    "hard": ("INCONCLUSIVE", "total_timeout", 0),
    "ok": ("INCONCLUSIVE", "total_timeout", 0),
}, r)
with tempfile.TemporaryDirectory() as work:
    sv, out = Path(work) / "hard.sv", Path(work) / "out"
    sv.write_text(hard)
    p = subprocess.run([exe, "--induct", "hard", "--antecedents", "m", sv, out],
                       text=True, capture_output=True, timeout=15)
    check(p.returncode == 2 and not out.exists() and
          p.stderr.startswith("invalid or unsupported:"), p)
    p = subprocess.run([exe, "--induct", "hard", "--invariant", "1'b1", "m", sv, out,
                        "--query-timeout-ms=100"], text=True, capture_output=True, timeout=15)
    check(p.returncode == 4, p)
    r = json.loads((out / "induction.json").read_text())
    check(r["status"] == "INCONCLUSIVE" and r["checks"] == {
        "initiation": {"status": "UNSAT"},
        "closure": {"status": "UNSAT"},
        "exclusion": {"status": "INCONCLUSIVE", "reason": "query_timeout"},
    }, r)
print("budget validation, signal types, reasons, early witnesses and both deadlines passed")
