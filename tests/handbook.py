# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Run the 38 formal exercises of the verification handbook.

Every exercise runs as a bounded check. The eight that ask for a proof also run
as k-induction over all of their assertions at the depth of the plan. Then each
of these assertions gets an invariant of its own.

Give the path of a trusted handbook checkout. Its plans supply the tasks and the
expected results. Only parameter defaults of a temporary copy are changed.
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import replay  # noqa: E402
from native_wave import check_wave  # noqa: E402
from random_diff import check  # noqa: E402


def load(path):
    spec = importlib.util.spec_from_file_location("handbook_" + path.parent.name.replace("-", "_"),
                                                  path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def configure(source, parameters):
    for name, value in parameters.items():
        source, count = re.subn(rf"(parameter (?:integer )?{name}\s*=\s*)\d+", rf"\g<1>{value}",
                                source, count=1)
        check(count == 1, f"missing parameter {name}")
    # The replay tool expects each checked label at the start of a line.
    return re.sub(r"^(\s*)if (\([^\n]*\)) (\w+: assert)", r"\1if \2\n\1  \3", source, flags=re.M)


def tasks(handbook):
    examples = handbook / "examples"
    fifo = examples / "local-fifo-formal"
    rtl = (examples / "local-fifo/rtl/sync_fifo.sv").read_text()
    harness = (fifo / "fifo_formal.sv").read_text()
    for depth in (1, 3):
        for case in load(fifo / "run.py").plan(0):
            parameters = dict(DEPTH=depth, WIDTH=8, MUTATION=case["mutation"],
                              CHECK_DATA=case["data"], LOCK_RESET=case["lock"])
            yield (f"fifo{depth}-{case['id']}", "fifo_formal", 10, case,
                   rtl + configure(harness, parameters))
    reset = examples / "local-reset-x-formal"
    plan = load(reset / "formal.py")
    rtl, harness = (path.read_text() for path in plan.SOURCES)
    for name, parameters in plan.CONFIGS.items():
        for case in plan.plan(plan.BOUND, 0):
            yield (f"{name}-{case['id']}", plan.TOP, plan.BOUND, case,
                   rtl + configure(harness, parameters | case["parameters"]))


def judge(case, code, report):
    """Compare with the handbook's expectation inside the bound."""
    goals = {p["id"].rpartition(".")[2]: p for p in report["properties"]}
    failed = {name for name, p in goals.items() if p["status"] == "FAILED"}
    covers = {p["status"] for p in goals.values() if p["kind"] == "cover"}
    if case["expect"] == "PASS":
        check(not failed and code in (0, 4), (case, failed))
        check(case["mode"] != "cover" or covers == {"COVERED"}, (case, covers))
    elif case.get("failure"):
        check(code == 1 and case["failure"] in failed, (case, failed))
    else:
        check(not failed and covers == {"NOT_REACHED"}, (case, covers))


def prove(native, top, k, case, report, folder):
    """Check all assertions together. A mutant must fail from its initial state."""
    asserts = {p["id"]: p for p in report["properties"] if p["kind"] == "assert"}
    result = subprocess.run([native, *(part for name in asserts for part in ("--k-induct", name)),
                             top, str(k), folder / "design.sv", folder / "proof"],
                            capture_output=True, text=True, timeout=300)
    proof = json.loads((folder / "proof/k-induction.json").read_text())
    checks = {t["id"]: t["checks"] for t in proof["targets"]}
    check(checks.keys() == asserts.keys(), proof)
    if case["mode"] == "prove":
        check(result.returncode == 0 and proof["status"] == "ALL_UNSAT" and
              all(c[part]["status"] == "UNSAT" for c in checks.values() for part in c),
              (case, k, proof["status"]))
        return proof
    check(result.returncode == 1 and proof["status"] == "BASE_FAILED", (case, k, proof["status"]))
    for name, goal in asserts.items():
        # With history the base checks one sample more than the bounded run.
        sample = checks[name]["base"].get("sample", report["depth"])
        check(min(sample, report["depth"]) == goal.get("sample", report["depth"]), (case, name))
    return proof


def find(native, top, case, report, folder, smt):
    """Find an invariant for each assertion alone. A mutant fails as in the bounded run."""
    names = [p["id"] for p in report["properties"] if p["kind"] == "assert"]
    invariants = []
    for i, labels in enumerate([[n] for n in names] if case["mode"] == "prove" else [names]):
        out = folder / f"invariant{i}"
        result = subprocess.run(
            [native, *(part for name in labels for part in ("--find-invariant", name)), top,
             folder / "design.sv", out], capture_output=True, text=True, timeout=300)
        found = json.loads((out / "invariant.json").read_text())
        if case["mode"] != "prove":
            check(result.returncode == 1 and found["status"] == "FAILED", (case, found["status"]))
            for target in found["targets"]:
                goal = next(p for p in report["properties"] if p["id"] == target["id"])
                shared = min(found["depth"], report["depth"])
                check(min(target["checks"]["base"].get("sample", shared), shared) ==
                      min(goal.get("sample", shared), shared), (case, target["id"]))
            return []
        check(result.returncode == 0 and found["status"] == "INVARIANT_FOUND", (case, labels))
        if smt:
            for path in sorted(out.glob("*.smt2")):
                answer = subprocess.run([smt, path], capture_output=True, text=True, timeout=60)
                check(answer.stdout.strip() == "unsat", (case, labels, path.name, answer))
        invariants.append(found["invariant"])
    return invariants


def simulate(sim, source, report, goal, folder):
    """Compare every sample. Print each immediate cover, which kirimasim does not count."""
    states = [name for name, meta in report["signals"].items() if meta["kind"] == "state"]
    path = folder.parent / "report.json"
    top, signals, target = replay.read_witness(path, goal["id"], states)
    folder.mkdir()
    label = goal["id"].rpartition(".")[2]
    if goal["kind"] == "cover":
        source, count = re.subn(rf"(\b{label}\s*:\s*cover\s*\([^\n]*\));",
                                r'\1 $display("reached %0d", $time);', source)
        check(count == 1, goal["id"])
    (folder / "design.sv").write_text(source)
    (folder / "stimulus.sv").write_text(
        replay.bench(top, signals, target["trace"], states, target["reset_pulses"]))
    if goal["kind"] == "assert":
        replay.simulate(sim, folder, target)
    else:
        run = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=kf_tb",
                              "--wave=replay.vcd", "design.sv", "stimulus.sv"], cwd=folder,
                             capture_output=True, text=True, timeout=60)
        times = re.findall(r"^reached (\d+)$", run.stdout, flags=re.M)
        check(times == [str(10 * goal["sample"] + 5)], (goal["id"], times, run.stderr))
    check_wave((folder / "replay.vcd").read_text(), signals, target["trace"], ["kf_tb", "dut"])


def flatten(source):
    """The fork needs labels outside generate blocks, so inline the selected branch."""
    start = source.find("    generate\n        if (VALUES == 0) begin : g_known\n")
    if start < 0:
        return source
    marker = "    endgenerate\n"
    end = source.index(marker, start)
    known, values = source[start:end].split("        end else begin : g_values\n")
    if re.search(r"parameter VALUES = 0\b", source):
        body = known.split("begin : g_known\n")[1]
    else:
        body = values.rpartition("        end\n")[0]
    return source[:start] + body + source[end + len(marker):]


def compare(fork, top, depth, source, report, folder):
    folder.mkdir()
    (folder / "design.sv").write_text(flatten(source))
    subprocess.run([fork, top, str(depth), folder / "design.sv", folder / "out"],
                   capture_output=True, timeout=120)
    other = json.loads((folder / "out/report.json").read_text())

    def goals(data):
        # The fork calls an unreached cover inconclusive.
        return {p["id"].rpartition(".")[2]: (p["status"].replace("NOT_REACHED", "INCONCLUSIVE"),
                                             p.get("sample")) for p in data["properties"]}
    mine, theirs = goals(report), goals(other)
    # The fork omits a check whose guard is constantly false.
    check(all(mine[name][0] == "BOUNDED_SAFE" for name in mine.keys() - theirs.keys()),
          (mine, theirs))
    check(all(mine[name] == result for name, result in theirs.items()), (mine, theirs))
    return len(theirs)


def confirm(prover, top, source, proof, invariants, folder):
    """Compare with the proof shell of the fork, which searches invariants with IC3.

    It also proves each invariant found here, added as another assertion.
    """
    folder.mkdir()
    added = {f"found_{i}": " && ".join(f"({clause})" for clause in clauses)
             for i, clauses in enumerate(invariants) if clauses}
    end = source.index("endmodule", re.search(rf"module\s+{top}\b", source).start())
    source = source[:end] + "".join(f"  {name}: assert property (@(posedge clk) {text});\n"
                                    for name, text in added.items()) + source[end:]
    (folder / "design.sv").write_text(flatten(source))
    (folder / "run.tcl").write_text(f"""analyze -sv12 design.sv
elaborate -top {top} -disable_auto_bbox
clock clk
reset -none
set_engines informal-ic3
set_prove_cache off
prove -all -time_limit 20s -total_time_limit 45s
""")
    subprocess.run([prover, "shell", "run.tcl", "--report-json", "raw.json", "--workdir", "work"],
                   cwd=folder, capture_output=True, timeout=60, check=True)
    theirs = {p["name"].rpartition(".")[2]: p["status"]
              for p in json.loads((folder / "raw.json").read_text())["properties"]
              if p["kind"] == "assert"}
    for name in added:
        check(theirs.pop(name, None) == "proven", (folder.parent.name, name, added[name]))
    for target in proof["targets"]:
        name = target["id"].rpartition(".")[2]
        expected = "cex" if target["checks"]["base"]["status"] == "SAT" else "proven"
        # The fork omits a check whose guard is constantly false.
        check(theirs.pop(name, "proven") == expected, (folder.parent.name, name, expected))
    check(not theirs, (folder.parent.name, theirs))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("handbook", type=Path)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay every witness")
    parser.add_argument("--fork", type=Path, help="kirimasim-formal executable to compare with")
    parser.add_argument("--prover", type=Path, help="informal executable of the fork's proof shell")
    parser.add_argument("--smt", help="SMT-LIB 2 solver that repeats the checks of each invariant")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    native, sim, fork, prover = (path and path.resolve() for path in
                                 (args.native, args.sim, args.fork, args.prover))

    def run(task):
        name, top, depth, case, source = task
        folder = work / name
        folder.mkdir()
        (folder / "design.sv").write_text(source)
        result = subprocess.run([native, "--details", top, str(depth), folder / "design.sv",
                                 folder / "out"], capture_output=True, text=True, timeout=300)
        if result.returncode == 2:
            # A mutant whose reset condition depends on X (decision D6 of the plan).
            check("detect-mutation3" in name and name.startswith("fifo") and
                  "=== 1'bx" in source, (name, result.stderr))
            return Counter(rejected=1)
        report = json.loads((folder / "out/report.json").read_text())
        judge(case, result.returncode, report)
        witnesses = [p for p in report["properties"] if "trace" in p]
        check(not any("unknown_reads" in p for p in witnesses), name)
        counts = Counter(accepted=1, witnesses=len(witnesses),
                         samples=sum(len(p["trace"]) for p in witnesses))
        if case["mode"] == "prove" or case.get("failure"):
            proof = prove(native, top, case.get("depth", depth), case, report, folder)
            invariants = find(native, top, case, report, folder, args.smt)
            if prover:
                confirm(prover, top, source, proof, invariants, folder / "prover")
            counts["invariants"] += len(invariants)
            counts["invariants with clauses"] += sum(map(bool, invariants))
            counts["proofs" if case["mode"] == "prove" else "mutants not proved"] += 1
        if sim:
            for i, goal in enumerate(witnesses):
                simulate(sim, source, report, goal, folder / f"out/{i}")
            counts["replayed"] += len(witnesses)
        if fork:
            counts["goals equal in the fork"] += compare(fork, top, depth, source, report,
                                                        folder / "fork")
        return counts

    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(args.jobs) as pool:
        work = Path(tmp)
        total = sum(pool.map(run, tasks(args.handbook.resolve())), Counter())
    check(total["accepted"] + total["rejected"] == 38 and total["rejected"] == 2, total)
    print(json.dumps(total))


if __name__ == "__main__":
    main()
