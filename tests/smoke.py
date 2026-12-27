# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Exercise the actual AST -> Z3 executable, including unsupported inputs."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

exe = Path(sys.argv[1]).resolve()
block = """logic q;
  always_ff @(posedge clk) begin
    q <= 1'b0;
    if (x) q <= 1'b1;
  end
"""
prop = "p: assert property (@(posedge clk) x |=> q);"
bad = "p: assert property (@(posedge clk) x |=> !q);"
stop = """logic first = 1'b1;
  always_ff @(posedge clk) first <= 1'b0;
  a: assume property (@(posedge clk) first);
  p: assert property (@(posedge clk) !first);"""
cases = [
    (block + "p: assert property (@(posedge clk) x ##1 q);", 1, "FAILED"),
    (block + "a: assume property (@(posedge clk) x |=> x);" + prop, 0, "BOUNDED_SAFE"),
    ("logic q; always_ff @(posedge clk) begin q <= x; a1: assert (q || !q); end " + prop, 0, "BOUNDED_SAFE"),
    (block + prop, 0, "BOUNDED_SAFE"),
    (block + bad, 1, "FAILED"),
    (block + prop + " c: cover property (@(posedge clk) x);", 0, "BOUNDED_SAFE"),
    ("c: cover property (@(posedge clk) x);", 0, "COVERED"),
    ("c: cover property (@(posedge clk) x && !x);", 4, "INCONCLUSIVE"),
    (stop, 2, "INCONSISTENT"),
    (block, 2, None),
    (block.replace("1'b0", "1'bx") + prop, 0, "BOUNDED_SAFE"),
    (block.replace("1'b0", "1'bz") + prop, 2, None),
    (block.replace("posedge clk", "negedge clk") + prop, 1, "FAILED"),
    (block.replace("posedge clk", "posedge y") + prop, 1, "FAILED"),
    (block.replace("q <=", "q =") + prop, 2, None),
    (block + prop[3:], 0, "BOUNDED_SAFE"),
    ("logic [1:0] wide; p: assert property (@(posedge clk) wide == 2'd0);", 2, None),
    ("logic q; always_latch if (x) q <= y;" + prop, 1, "FAILED"),
    ("p: assert property (@(posedge clk) $past(x));", 1, "FAILED"),
    ("logic q; always_ff @(posedge clk) q <= y; always_ff @(posedge clk) q <= x;" + prop, 2, None),
    # Either process can run last.
    ("logic q; always @(posedge clk) q <= y; always @(posedge clk) q <= x;" + prop, 1, "FAILED"),
    ("p: assert property (@(posedge clk) !x |-> x);", 1, "FAILED"),
    ("p: assert property (@(posedge clk) x == x) $display(\"action\");", 0, "BOUNDED_SAFE"),
    ("a: assume property (@(posedge clk) x);", 2, None),
    ("logic q = 1; always_ff @(posedge clk) q <= x;" + prop, 0, "BOUNDED_SAFE"),
    ("localparam logic P = 1'b1; logic q; always_ff @(posedge clk) q <= P;" + prop, 0, "BOUNDED_SAFE"),
    ("logic q; always_ff @(posedge clk) q <= x ? 1'b1 : 1'b0;" + prop, 0, "BOUNDED_SAFE"),
    ("logic q; always_ff @(posedge clk) q <= x ~^ y;" + prop, 1, "FAILED"),
    ("logic q; always_ff @(posedge clk) q <= 1;" + prop, 0, "BOUNDED_SAFE"),
    ("logic q = '1; always_ff @(posedge clk) q <= x;" + prop, 0, "BOUNDED_SAFE"),
    ("logic q; wire w; assign w = x; always_ff @(posedge clk) q <= w;" + prop, 0, "BOUNDED_SAFE"),
    (block + "p: assert property (@(posedge clk) x |=> q) else $error(\"bad\");", 0, "BOUNDED_SAFE"),
    ("logic q; always_ff @(posedge clk) case (x) 1'b1: q <= 1'b1; default: q <= 1'b0; endcase " + prop,
     0, "BOUNDED_SAFE"),
]
# Constant-false expressions are ordinary inputs: slang only marks them.
constant = [
    ("p: assert property (@(posedge clk) 1'b0);", 1, "FAILED"),
    ("c: cover property (@(posedge clk) 1'b0 && x);", 4, "INCONCLUSIVE"),
    ("a: assume property (@(posedge clk) 1'b0); c: cover property (@(posedge clk) x);", 2, "INCONSISTENT"),
    ("p: assert property (@(posedge clk) 1'b0 |-> x);", 0, "BOUNDED_SAFE"),
]
# Inputs that must stop before the output directory is created, with the expected reason.
strict = [
    # Keep the malformed inputs separate from the legal statements above.
    ("logic q; always_ff @(posedge clk) begin q <= x; a1: assert (q || !q); end" + prop, "endp"),
    ("logic q; always_ff @(posedge clk) case (x) 1'b1: q <= 1'b1; default: q <= 1'b0; endcase" + prop,
     "endcasep"),
    ("logic q; always_ff @(posedge clk) q <= x\n" + prop, "expected ';'"),
    ('`include "missing.svh"\n' + block + prop, "missing.svh"),
    ("logic q = 0; always_ff @(posedge clk) q <= x; default disable iff (q && y);\n"
     "c: assume property (@(posedge clk) x ##1 x);" + prop, "disable iff across samples requires"),
    ("logic q = 1'bz; always_ff @(posedge clk) q <= x;" + prop, "X/Z bits in a constant"),
    # A third item precedes the module. The outer g is 0 and the local g becomes 1.
    ("logic g; always_ff @(posedge clk) g <= 1'b1;\n"
     "p: assert property (@(posedge clk) pk::g == g);", "top module",
     "package pk; logic g = 1'b0; endpackage\n"),
    ("logic g; always_ff @(posedge clk) g <= 1'b1;\n"
     "p: assert property (@(posedge clk) $unit::g == g);", "top module",
     "logic g = 1'b0;\n"),
]
# Unsupported inputs. Each one stays here until a later phase accepts it on purpose.
unsupported = [
    block + "a: assume property (@(posedge clk) disable iff (x && y) x |=> q);" + prop,
    block + "property pp; @(posedge clk iff y) x |=> q; endproperty p: assert property (pp);",
    block + "c: cover property (@(posedge clk) x |-> q);",
    block + "default clocking cb @(posedge clk iff y); endclocking p: assert property (x |=> q);",
    block + "initial q = 1'b0;" + prop,
    block + "final $display(q);" + prop,
    "logic q, r; always_ff @(posedge clk) begin q <= (r !== y); r <= x; end" + prop,
    "logic q, r; always_ff @(posedge clk) begin q <= (x === r); r <= x; end" + prop,
    "logic q; always_ff @(posedge clk) begin logic q; q <= x; end " + prop,
    "logic q; always_ff @(posedge clk) q <= zz;" + prop,
]
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    source = base / "input.sv"
    for i, (body, wanted, status) in enumerate(cases + constant):
        source.write_text("module m(input logic clk,x,y);\n"+body+"\nendmodule\n")
        target = base / str(i)
        p = subprocess.run([exe, "m", "4", source, target], capture_output=True, text=True, timeout=10)
        if p.returncode != wanted:
            raise RuntimeError((i, body, p.returncode, p.stderr))
        if status is None:
            reason = p.stderr.strip().splitlines()
            if target.exists() or not reason or not reason[-1].startswith("invalid or unsupported: "):
                raise RuntimeError(("bad rejection", i, body, p.stderr))
            continue
        r = json.loads((target/"report.json").read_text())
        if r["status"] != status:
            raise RuntimeError((i, r))
        if body == stop and (r["first_illegal"] != 1 or r["properties"][0]["sample"] != 0):
            raise RuntimeError("lost early counterexample")
        if body == block + bad and r["properties"][0]["sample"] != 1:
            raise RuntimeError("wrong next-cycle sample")
    for depth, dest in [("1", base/"new"), ("-1", base/"new"), ("257", base/"new"), ("4", base/"0")]:
        if subprocess.run([exe, "m", depth, source, dest], capture_output=True, timeout=5).returncode != 2:
            raise RuntimeError((depth, dest))
    for i, (body, reason, *pre) in enumerate(strict + [(body, "") for body in unsupported]):
        source.write_text("".join(pre)+"module m(input logic clk,x,y);\n"+body+"\nendmodule\n")
        target = base / ("strict" + str(i))
        p = subprocess.run([exe, "m", "4", source, target], capture_output=True, text=True, timeout=10)
        if p.returncode != 2 or target.exists() or reason not in p.stderr:
            raise RuntimeError((i, body, p.returncode, p.stderr))
        if not p.stderr.strip().splitlines()[-1].startswith("invalid or unsupported: "):
            raise RuntimeError("missing final reason line: " + p.stderr)
print(len(cases)+4, "native checks passed")
print(len(strict), "fail-closed checks passed")
print(len(constant), "constant-false checks passed")
print(len(unsupported), "unsupported-input checks passed")
