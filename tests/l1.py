# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check L1 with the local tools. The supplied UNR checkout must be trusted."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check

# Keep the design sources and simulation fixtures in their own checkout. Values
# here are zero-based earliest samples. None only means missed at the plan depth.
GUARDED = {"gu_deny": 2, "gu_test": 1, "gu_guard": None, "gu_stall": 13}
CASES = {
    "guarded-unit": (24, GUARDED),
    "guarded-unit-functional": (24, dict(GUARDED, gu_stall=14, gu_test=None,
                                         g_add=2, g_deny=2, g_wait=3, g_stall=15)),
    "guarded-unit-overconstrained": (24, dict(GUARDED, gu_deny=None, g_add=2, g_deny=None,
                                              g_wait=2, g_stall=14)),
    "command-unit": (10, {"cu_branch_l20_else": 1, "cu_branch_l25_else": 3,
                          "cu_branch_l38_if": 2, "cu_branch_l43_if": 2, "cu_line_l24": 2,
                          "cu_line_l26_default": None, "cu_fsm_state_deny": 2,
                          "cu_fsm_arc_deny_resp": 2, "cu_fsm_arc_resp_resp": 3,
                          "cu_fsm_arc_default_idle": None}),
}


def replay_hit(sim, plan, source, prop, signals):
    # This check isolates the first hit with two simulation lengths. The
    # consumer's analyze tests also check signal metadata and the full trace.
    from kirimasim_unr import replay
    from kirimasim_unr.plan import FormalInput

    top, label, sample = plan["top"], prop["id"], prop["sample"]
    tb = replay.testbench_name(top)
    inputs = [FormalInput(**field) for field in plan["inputs"]]
    rows = [{k: str(v) for k, v in row.items()} for row in prop["trace"]]
    check(len(rows) == sample + 1, prop)
    for row in rows:
        check(row.keys() == signals.keys(), row)
        check(all(len(bits) == signals[name]["width"] and set(bits) <= {"0", "1"}
                  for name, bits in row.items()), row)
    witness = replay.Witness(sample, [(k, v["width"]) for k, v in signals.items()], rows, inputs)
    for edges in (sample, sample + 1):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "design.sv").write_bytes(source.read_bytes())
            bench = replay.testbench(tb, top, plan["clock"], witness, edges, "L1-check")
            (root / "stimulus.sv").write_text(bench)
            p = subprocess.run([sim, f"--top={tb}", "--state=4", "--fail-on-error",
                                f"-Wno-{replay.UNCONNECTED_OUTPUT}", "--coverage=coverage.json",
                                "design.sv", "stimulus.sv"], cwd=root, capture_output=True,
                               text=True, timeout=30)
            check(p.returncode == 0, p)
            coverage = json.loads((root / "coverage.json").read_text())
            matches = [item for item in coverage["directives"] if item["kind"] == "cover-property"
                       and item["name"] == f"{tb}.{replay.INSTANCE}.{label}"]
            check(len(matches) == 1 and matches[0]["attempts"] == edges and
                  matches[0]["successes"] == int(edges > sample), (label, edges, matches))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("unr", type=Path)
    parser.add_argument("--sim", type=Path, help="verify cover counts before and at each hit")
    parser.add_argument("--informal", type=Path, help="compare the same inputs on the fork")
    options = parser.parse_args()
    src = options.unr / "docs" / "example-l1"
    sys.path.insert(0, str(options.unr.resolve()))
    targets = reached = replays = 0
    for name, (depth, hits) in CASES.items():
        plan = json.loads((src / f"plan-{name}.json").read_text())["formal"]
        check(plan["depth"] == depth, plan)
        source = src / plan["source"]
        for exe, backend in ((options.native, "native"), (options.informal, "informal")):
            if not exe:
                continue
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "out"
                p = subprocess.run([exe, plan["top"], str(depth), source, dest],
                                   text=True, capture_output=True, timeout=120)
                check(p.returncode == 4, p)
                report = json.loads((dest / "report.json").read_text())
                check(report["status"] == "INCONCLUSIVE" and "first_illegal" not in report, report)
                check(sorted(report["assumptions"]) == sorted(plan["assumptions"]), report)
                props = report["properties"]
                check(len(props) == len(hits) and
                      {prop["id"]: prop.get("sample") for prop in props} == hits, props)
                for prop in props:
                    if prop["id"] in hits and hits[prop["id"]] is not None:
                        check(prop["status"] == "COVERED", prop)
                        if options.sim and backend == "native":
                            replay_hit(options.sim.resolve(), plan, source, prop, report["signals"])
                            replays += 2
                    else:
                        expected = "NOT_REACHED" if backend == "native" else "INCONCLUSIVE"
                        check(prop["status"] == expected, prop)
                count = sum(prop["status"] == "COVERED" for prop in props)
                if backend == "native":
                    targets += len(props)
                    reached += count
                print(name, backend, len(props), "goals matched,", count, "hits", flush=True)
    print(f"native total: {targets} goals, {reached} hits, {replays} simulated prefixes")


if __name__ == "__main__":
    main()
