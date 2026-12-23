# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Exercise first hits and dead ends beyond the prefix used for long-bound acceleration."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from bench import bounded, lanes, measure, target, verify
from random_diff import check

exe = Path(sys.argv[1]).resolve()


def run(body, code, depth=256):
    design = """module m(input logic clk, x);
      logic [7:0] n = 8'd0;
      always_ff @(posedge clk) n <= n + 8'd1;
    """ + body + "\nendmodule\n"
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "input.sv", Path(tmp) / "out"
        sv.write_text(design)
        p = subprocess.run([exe, "m", str(depth), sv, out, "--details"], text=True,
                           capture_output=True, timeout=30)
        check(p.returncode == code, p)
        report = json.loads((out / "report.json").read_text())
        check(p.stdout.strip() == report["status"], p)
        return report, {item["id"]: item for item in report["properties"]}


# Even though the only target is hit immediately, legality must be checked.
r, props = run("""start: cover property (@(posedge clk) n == 0);
    dead: assume property (@(posedge clk) n != 13);""", 2)
check(r["first_illegal"] == 13 and props["start"]["sample"] == 0, r)

r, props = run("""bad: assert property (@(posedge clk) n < 10);
    late: cover property (@(posedge clk) n == 17);
    dead: assume property (@(posedge clk) n != 15);""", 2)
check(r["first_illegal"] == 15 and props["bad"]["sample"] == 10, r)
check(props["late"]["checked_samples"] == 15 and props["late"]["reason"] == "inconsistent", r)

# The repeated inputs used to show extendibility must be free again when
# looking for a violation at a later edge.
r, props = run("""same: assert property (@(posedge clk) n == 8 && x |=> x);""", 1, 32)
check(props["same"]["sample"] == 9, r)
check([f["x"] for f in props["same"]["trace"][-2:]] == [1, 0], r)
r, props = run("""first_after_prefix: cover property (@(posedge clk) n == 8);
    finish: cover property (@(posedge clk) n == 255);""", 0)
check(props["first_after_prefix"]["sample"] == 8 and props["finish"]["sample"] == 255, r)

# An arbitrary starting state of the auxiliary check may trigger slow fallback.
# A late goal outside the requested bound must still be reported as bounded.
r, props = run("""too_late: cover property (@(posedge clk) n == 40);""", 4, 40)
check(props["too_late"]["status"] == "NOT_REACHED" and props["too_late"]["checked_samples"] == 40, r)
r, props = run("""low: cover property (@(posedge clk) n == 2);
    step: assert property (@(posedge clk) 1'b1 |=> n == $past(n + 8'd1));
    false_goal: cover property (@(posedge clk) n != n);""", 4)
check(props["low"]["sample"] == 2 and props["low"]["checked_samples"] == 3, r)
for name in ["step", "false_goal"]:
    check(props[name]["checked_samples"] == 256 and props[name]["reason"] == "bound_exhausted", r)

# The search itself is cheap here, since the design has no choice after reset. From an
# arbitrary state the sum is hard to check, so the optional checks reach their limit.
# Giving up must lead back to the ordinary search and not to a verdict.
for late, code in ((None, 0), (20, 1)):
    extra = f" + 96'(n == {late})" if late else ""
    r, props = run(f"""logic [95:0] odd = 0, even = 0, total = 0, d = 1;
    always_ff @(posedge clk) begin
      d <= {{d[94:0], d[95] ^ d[2]}};
      if (n[0]) odd <= odd + d; else even <= even + d;
      total <= total + d{extra};
    end
    sum: assert property (@(posedge clk) total == odd + even);""", code, 40)
    check(props["sum"].get("sample") == (late + 1 if late else None), r)
    check(props["sum"]["checked_samples"] == (late + 2 if late else 40), r)
# Without the optional checks this takes far more than a minute, with them well under a
# second. They must not depend on how busy the machine is.
case = bounded("lanes 12", lanes(12), "lanes", 64, {f"hit{i}": target(i) for i in range(12)})
verify(case, measure(exe, case, 60)[1])
print("long-bound witnesses, delayed violations, bounded misses, late inconsistencies "
      "and the limit of the optional checks passed")
