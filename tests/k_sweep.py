# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check k-induction against both shared FSM encodings and an explicit state graph."""
import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from k_induction import invoke
from random_diff import check


def expected(machine):
    # State includes the startup flag. On the first edge reset is mandatory
    # and takes every possible data state to 0. Later it is always optional.
    edges = {(0, q): {(0, 0), (0, machine.next_state(q, 0)), (0, machine.next_state(q, 1))}
             for q in range(4)}
    edges.update({(1, q): {(0, 0)} for q in range(4)})
    reached = {(0, 0)}
    paths = {(s,) for s in edges if s[1] != 3}
    first = None
    for k in range(1, 5):
        if (0, 3) in reached and first is None:
            first = k
        paths = {p + (s,) for p in paths if p[-1][1] != 3 for s in edges[p[-1]] if s not in p}
        step = {p for p in paths if p[-1][1] == 3}
        yield k, first, step
        reached = {s for old in reached for s in edges[old]}


def replay(machine, frames):
    def state(row):
        return row["at_start"], int(row["q"], 2) if "q" in row else 2*row["hi"] + row["lo"]

    states = tuple(map(state, frames))
    for i, row in enumerate(frames):
        start, q = states[i]
        check(not start or not row["rst_n"], frames)
        nxt = machine.next_state(q, row["sel"]) if row["rst_n"] else 0
        if i+1 < len(states):
            check(states[i+1] == (0, nxt), frames)
    return states


def verify(exe, machine, top, text, counts, sim):
    good = "q != 2'd3" if top == "packed_fsm" else "!hi || !lo"
    check(text.count("endmodule") == 1, text)
    source = text.replace("endmodule", "  p: assert property (@(posedge clk) 1'b1 |=> "
                          + good + ");\nendmodule")
    for k, first, step in expected(machine):
        status = "BASE_FAILED" if first else "STEP_SAT" if step else "ALL_UNSAT"
        data = invoke(exe, source, k, status, top=top, sim=sim)
        base, result = data["checks"]["base"], data["checks"]["step"]
        if first:
            check(base["status"] == "SAT" and base["sample"] == first, data)
            states = replay(machine, base["frames"])
            check(len(states) == first+1 and states[0][0] == 1 and states[-1] == (0, 3), data)
            counts["base_witnesses"] += 1
        else:
            check(base["status"] == "UNSAT" and "frames" not in base, data)
        if step:
            check(result["status"] == "SAT" and replay(machine, result["frames"]) in step, data)
            counts["step_witnesses"] += 1
        else:
            check(result["status"] == "UNSAT" and "frames" not in result, data)
        counts[status] += 1


def history_step(machine, k):
    """Can K correct edges lead to the flipped row from an arbitrary state?"""
    if machine.flip is None:
        return False
    # A history state consists of the preceding edge's source and inputs,
    # plus its destination. The source and inputs uniquely fix the destination.
    # The failing edge is distinct from every correct edge by construction.
    incoming = defaultdict(list)
    for q in range(4):
        for sel in (0, 1):
            for start in (0, 1):
                incoming[0, 0].append((start, q, 0, sel))
            nxt = machine.next_state(q, sel)
            if nxt == machine.next_state(q, sel, actual=False):
                incoming[0, nxt].append((0, q, 1, sel))

    def extend(state, path):
        return len(path) == k or any(extend(edge[:2], path + (edge,))
                                    for edge in incoming[state] if edge not in path)

    return extend((0, machine.flip // 4), ())


def verify_history(exe, machine, top, text, k, first, counts, sim):
    failed = first is not None and first <= k
    step = history_step(machine, k)
    status = "BASE_FAILED" if failed else "STEP_SAT" if step else "ALL_UNSAT"
    check(status != "ALL_UNSAT" or first is None, (machine, first, k))
    data = invoke(exe, text, k, status, top=top, label="ap_next", sim=sim)
    check(data["step_history_samples"] == data["first_sample"] == 1, data)
    for name, sat in (("base", failed), ("step", step)):
        result = data["checks"][name]
        if not sat:
            check(result["status"] == "UNSAT" and "frames" not in result, data)
            continue
        check(result["status"] == "SAT", data)
        frames = result["frames"]
        states = replay(machine, frames)
        edges = [(s, q, row["rst_n"], row["sel"]) for (s, q), row in zip(states, frames[:-1])]
        errors = [i for i, (_, q, rst, sel) in enumerate(edges, 1)
                  if rst and machine.next_state(q, sel, actual=False) != states[i][1]]
        check(errors == [len(edges)], data)
        if name == "base":
            check(states[0][0] and result["sample"] == len(edges) == first, data)
        else:
            check(len(set(edges)) == len(edges) == k + 1, data)
        counts[name + "_witnesses"] += 1
    counts[status] += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("shared", type=Path, help="trusted kirimasim-formal-tests checkout")
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--stop", type=int, default=8, help="exclusive end, at most 65536")
    parser.add_argument("--history", type=int, choices=range(1, 5), metavar="K",
                        help="check ap_next with one fault and a control at K=1..4")
    parser.add_argument("--sim", type=Path, help="also replay each initialized failure with kirimasim")
    parser.add_argument("--seconds", type=int, help="finish the current table at this time limit")
    args = parser.parse_args()
    if not 0 <= args.start < args.stop <= 65536 or (args.seconds is not None and args.seconds < 1):
        parser.error("require 0 <= start < stop <= 65536 and positive timeout")
    sys.path.insert(0, str(args.shared.resolve()))
    import machines
    import sweep
    totals = Counter()
    started = time.monotonic()
    for index in range(args.start, args.stop):
        cases = sweep.designs(index) if args.history else [machines.Machine(index)]
        for m in cases:
            if args.history:
                first = sweep.shortest_paths(m)[1].get("ap_next")
            for top in machines.TOPS:
                try:
                    text = machines.source(top, m)
                    if args.history:
                        verify_history(args.native, m, top, text, args.history, first, totals, args.sim)
                    else:
                        verify(args.native, m, top, text, totals, args.sim)
                except Exception as exc:
                    raise RuntimeError(f"index {index}, {m}, {top}") from exc
        elapsed = time.monotonic() - started
        done = index+1 == args.stop or (args.seconds and elapsed >= args.seconds)
        if done or (index+1) % 256 == 0:
            record = dict(start=args.start, next_index=index+1,
                          elapsed_s=round(elapsed, 2), counts=dict(totals))
            if args.history:
                record["history_k"] = args.history
            if args.sim:
                record["verified_waves"] = totals["base_witnesses"]
            print(json.dumps(record), flush=True)
        if done:
            break


if __name__ == "__main__":
    main()
