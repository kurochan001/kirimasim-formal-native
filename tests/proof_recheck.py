# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check an exported proof, then damage each source of evidence in turn."""
import argparse
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import recheck_invariant as audit  # noqa: E402

DESIGN = """module guard(input logic clk, move);
  logic [1:0] pos = 0;
  always_ff @(posedge clk) if (move) pos <= pos == 2 ? 0 : pos + 1;
  range_ok: assert property (@(posedge clk) pos != 3);
  step_ok: assert property (@(posedge clk) move |-> pos != 3);
endmodule
"""


def refuse(function, *args):
    try:
        function(*args)
    except (ValueError, OSError):
        return
    raise RuntimeError(f"{function.__name__} accepted damaged evidence")


def negative_checks(proof, data):
    for keys, value in [
        (("status",), "INCONCLUSIVE"), (("search", "status"), "PATH"),
        (("assumptions",), ["env"]), (("helpers",), ["extra"]),
        (("top",), "guard; exit"), (("targets", 0, "checks", "base", "checked_samples"), 0),
        (("targets", 1, "id"), "range_ok"), (("legal_paths", "status"), "INCONCLUSIVE"),
        (("targets", 1, "checks", "exclusion", "formula"), "exclusion-0.smt2"),
        (("checks", "closure", "formula"), "../closure.smt2"),
    ]:
        damaged = copy.deepcopy(proof)
        place = damaged
        for key in keys[:-1]:
            place = place[key]
        place[keys[-1]] = value
        refuse(audit.obligations, damaged)
    for text in ("a); endmodule", "a //", "a |=> b", "a))((b", "`macro", ""):
        refuse(audit.design, DESIGN, dict(proof, invariant=[text]))
    for source in (DESIGN + DESIGN, DESIGN.replace("posedge", "negedge"),
                   DESIGN.replace("guard", "other"), DESIGN.replace("assert", "assume")):
        refuse(audit.design, source, proof)
    labels = ["range_ok", "step_ok", audit.ADDED]
    audit.check_ic3(data, "guard", labels)
    for key, value in (("status", "bounded_proven"), ("name", "other.range_ok"),
                       ("kind", "cover"), ("engine", "other"), ("vacuity", "vacuous")):
        damaged = copy.deepcopy(data)
        damaged["properties"][0][key] = value
        refuse(audit.check_ic3, damaged, "guard", labels)
    for props in (data["properties"][:-1], data["properties"] * 2):
        refuse(audit.check_ic3, dict(data, properties=props), "guard", labels)


def exercise(native, root, smt, prover):
    source = root / "guard.sv"
    source.write_text(DESIGN)
    out = root / "out"
    subprocess.run([native, "--find-invariant", "range_ok", "--find-invariant", "step_ok",
                    "guard", source, out], timeout=30, check=True)
    report = out / "invariant.json"
    proof = audit.read(report)
    check(proof["invariant"], proof)
    names, files = audit.obligations(proof)
    check(names == ["range_ok", "step_ok"] and len(files) == 5, proof)
    props = [dict(engine="informal-ic3", kind="assert", status="proven", name="guard." + name)
             for name in [*names, audit.ADDED]]
    data = dict(schema="informal.shell/1", top="guard", properties=props)
    negative_checks(proof, data)
    arguments = (report, source, smt, prover)
    if smt and prover:
        print(audit.recheck(*arguments))
        source.write_text(DESIGN.replace("pos == 2", "pos == 3"))
        refuse(audit.recheck, *arguments)
        source.write_text(DESIGN)
        report.write_text(json.dumps(dict(proof, invariant=["pos == 0"])))
        refuse(audit.recheck, *arguments)
        report.write_text(json.dumps(proof))
        (out / "closure.smt2").write_text("(set-logic QF_BV)\n(assert true)\n(check-sat)\n")
        refuse(audit.recheck, *arguments)
    else:
        def answer(cmd, cwd, **kwargs):
            if cmd[0] == "ic3":
                check(audit.ADDED in (cwd / "design.sv").read_text(), cmd)
                (cwd / "raw.json").write_text(json.dumps(data))
            return subprocess.CompletedProcess(cmd, 0, "unsat\n", "")

        arguments = (report, source, "smt", "ic3")
        with mock.patch.object(subprocess, "run", side_effect=answer) as runs:
            audit.recheck(*arguments)
            check(runs.call_count == 6, runs.call_args_list)
        for result in ("unknown", "sat", "unsat\nsat", ""):
            with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, result, "")):
                refuse(audit.recheck, *arguments)
    (out / "initiation.smt2").unlink()
    refuse(audit.recheck, *arguments)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--smt")
    parser.add_argument("--prover")
    args = parser.parse_args()
    if bool(args.smt) != bool(args.prover):
        parser.error("give both --smt and --prover to enable real solver runs")
    def executable(tool):
        if not tool:
            return None
        path = shutil.which(tool)
        if not path:
            parser.error(f"executable not found: {tool}")
        return Path(path).resolve()

    with tempfile.TemporaryDirectory() as tmp:
        exercise(args.native, Path(tmp), executable(args.smt), executable(args.prover))
    print("checked proof structure, source restrictions, target coverage and negative controls")
