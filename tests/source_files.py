# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""IEEE 1800-2023 §§3.12.1 and 23. Preserve compilation units across a hierarchy."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

exe = Path(sys.argv[1]).resolve()
child = """module qualify(input logic a, b, output logic y);
  assign y = a && b;
endmodule
"""
top = """module log_req(input logic clk, req, data);
  wire allow;
  qualify gate(req, data, allow);
  first: cover property (@(posedge clk) allow);
endmodule
"""


def run(*options, ok=True, files=("gate.sv", "top.sv"), first=child, second=top):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "gate.sv").write_text(first)
        (root / "top.sv").write_text(second)
        (root / 'defs "a".sv').write_text("package defs; typedef logic flag_t; endpackage\n")
        args = [exe, "log_req", "2", files[0], "out", *options]
        for i, path in enumerate(files[1:]):
            args.extend(["--source", path] if i == 0 else ["--source=" + path])
        proc = subprocess.run(args, cwd=root, capture_output=True, text=True, timeout=30)
        report = root / "out/report.json"
        if proc.returncode != (0 if ok else 2) or report.exists() != ok:
            raise RuntimeError(proc)
        if ok:
            doc = json.loads(report.read_text())
            units = "single-unit" if "--single-unit" in options else "file-units"
            if (doc["sources"] != list(files) or doc["compilation"] != units
                    or doc["properties"][0]["status"] != "COVERED"
                    or doc["properties"][0]["sample"] != 0):
                raise RuntimeError(doc)
            return doc["properties"][0]


run()
run("--single-unit")
run("--details", files=("top.sv", "gate.sv"))
run("--single-unit", files=("top.sv", "gate.sv"))
run(ok=False, files=("gate.sv", "missing.sv"))
run(ok=False, files=("gate.sv", "top.sv", "gate.sv"))
run("--single-unit", ok=False, files=("top.sv",))
run("--k-induct", "first", ok=False)
run(ok=False, second=top + "module broken( ;")
for options in ([], ["--single-unit"]):
    goal = run(*options, files=("top.sv", "gate.sv"), first=child.replace("a && b", "1'bx"))
    if goal.get("unknown_reads") != [{"literal": "gate.sv:2:14", "sample": 0}]:
        raise RuntimeError(goal)

# A unit-scope declaration must not leak into a different compilation unit.
decl = "typedef logic flag_t;\n"
typed = top.replace("wire allow", "flag_t allow")
run(ok=False, first=decl + child, second=typed)
run("--single-unit", first=decl + child, second=typed)
run("--single-unit", ok=False, files=("top.sv", "gate.sv"), first=decl + child, second=typed)
run(files=('defs "a".sv', "gate.sv", "top.sv"), second=top.replace("wire allow", "defs::flag_t allow"))
