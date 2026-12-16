# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Sweep a range of the shared four-state machines, checking native BMC and scalar induction."""
import argparse
import json
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path


def check_induction(exe, root, machine, reached):
    def term(q):
        return f"({'hi' if q & 2 else '!hi'} && {'lo' if q & 1 else '!lo'})"

    # Reset is mandatory at startup with unconstrained data. Thereafter the exact
    # reachable set is inductive even when a flipped transition changes the graph.
    invariant = "at_start || " + " || ".join(map(term, sorted(reached)))
    faulty = machine.flip is not None and machine.flip // 4 in reached
    dest = root / "induct"
    p = subprocess.run([exe, "--induct", "ap_next", "--invariant", invariant, "split_fsm",
                        root / "design.sv", dest], capture_output=True, text=True, timeout=45)
    if p.returncode != int(faulty):
        raise RuntimeError(p)
    report = json.loads((dest / "induction.json").read_text())
    checks = report["checks"]
    if any(checks[name] != {"status": "UNSAT"} for name in ("initiation", "closure")):
        raise RuntimeError(report)
    result = checks["exclusion"]
    if not faulty:
        if report["status"] != "ALL_UNSAT" or result != {"status": "UNSAT"}:
            raise RuntimeError(report)
        return
    if result["status"] != "SAT" or report["status"] != "CANDIDATE_REJECTED":
        raise RuntimeError(report)
    before, after = result["frames"]
    state = 2 * before["hi"] + before["lo"]
    successor = 2 * after["hi"] + after["lo"]
    if (before["at_start"] or after["at_start"] or not before["rst_n"] or state not in reached
            or successor != machine.next_state(state, before["sel"])
            or successor == machine.next_state(state, before["sel"], actual=False)):
        raise RuntimeError(report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("shared", type=Path, help="trusted kirimasim-formal-tests checkout")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--stop", type=int, default=8, help="exclusive end, at most 65536")
    parser.add_argument("--all-flips", action="store_true", help="try all 16 single-bit faults per table")
    parser.add_argument("--packed", action="store_true", help="check the packed two-bit BMC encoding only")
    parser.add_argument("--seconds", type=int, help="finish the current index at this time limit")
    options = parser.parse_args()
    options.sim = None
    sys.path.insert(0, str(options.shared.resolve()))
    import machines
    import run
    import sweep

    if not 0 <= options.start < options.stop <= sweep.COUNT:
        parser.error("require 0 <= start < stop <= 65536")
    if options.seconds is not None and options.seconds < 1:
        parser.error("--seconds must be positive")
    top = "packed_fsm" if options.packed else "split_fsm"
    started = time.monotonic()
    totals = Counter()
    for index in range(options.start, options.stop):
        for spec in sweep.designs(index, options.all_flips):
            status, hits = sweep.shortest_paths(spec)
            if run.reference(top, spec, sweep.DEPTH) != (status, hits):
                raise RuntimeError(f"reference mismatch at {index} for {spec}")
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "design.sv").write_text(run.source_for(top, spec))
                row = dict(backend="native", depth=sweep.DEPTH, expected=status, hits=hits, replay=0)
                try:
                    run.execute(options, root, top, spec, row)
                    if not options.packed:
                        reached = {q for q, name in enumerate(machines.GOALS) if name in hits}
                        check_induction(options.native, root, spec, reached)
                        totals["induction"] += 1
                except Exception as exc:
                    log = root / "native.log"
                    detail = log.read_text() if log.is_file() else ""
                    raise RuntimeError(f"{top} index {index} {spec}: {exc}\n{detail}") from exc
                totals[status] += 1
                totals["witnesses"] += row["witnesses"]
                totals["bounded"] += 1
        elapsed = time.monotonic() - started
        done = index + 1 == options.stop or (options.seconds is not None and elapsed >= options.seconds)
        if done or (index + 1) % 256 == 0:
            print(json.dumps(dict(top=top, start=options.start, next_index=index + 1,
                                  elapsed_s=round(elapsed, 2), counts=dict(totals))), flush=True)
        if done:
            break


if __name__ == "__main__":
    main()
