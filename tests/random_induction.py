# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check all three induction formulas and the reachable fixed point by enumeration."""
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import INPUTS, check, ev, gen_expr, holds, make_case, rng, source, step, text


def valuations(signals):
    for values in itertools.product((0, 1), repeat=len(signals)):
        yield dict(zip(signals, values))


def reference(states, init, blocks, goals, target, predicate):
    assumptions = [g for g in goals if g[1] == "assume"]

    def legal(frame):
        return all(holds(g, frame, None) for g in assumptions)

    def hit(cur, prev=None):
        return holds(target, cur, prev) == (target[1] == "cover")

    def key(frame):
        return tuple(frame[name] for name in states)

    def encode(*frames):
        return tuple(tuple(sorted(f.items())) for f in frames)

    # Enumerate witnesses, including unused, unconstrained input bits in each frame.
    initial, edges, goals_from = set(), {}, set()
    violations = {k: set() for k in ("initiation", "closure", "exclusion")}
    for state in valuations(states):
        included = ev(predicate, state)
        if init.items() <= state.items():
            initial.add(key(state))
        edges[key(state)] = set()
        for inputs in valuations(INPUTS):
            cur = state | inputs
            if key(state) in initial and not included:
                violations["initiation"].add(encode(cur))
            if not legal(cur):
                continue
            after = step(states, blocks, cur)
            edges[key(state)].add(key(after))
            if not target[4] and hit(cur):
                goals_from.add(key(state))
                if included:
                    violations["exclusion"].add(encode(cur))
            for inputs2 in valuations(INPUTS):
                nxt = after | inputs2
                if included and not ev(predicate, after):
                    violations["closure"].add(encode(cur, nxt))
                if target[4] and legal(nxt) and hit(nxt, cur):
                    goals_from.add(key(state))
                    if included:
                        violations["exclusion"].add(encode(cur, nxt))

    reachable = initial.copy()
    todo = list(initial)
    while todo:
        for nxt in edges[todo.pop()] - reachable:
            reachable.add(nxt)
            todo.append(nxt)
    return violations, bool(goals_from & reachable)


def run(exe, base, n):
    states, init, blocks, goals = make_case()
    options = []
    if rng.randrange(3):
        target = rng.choice([g for g in goals if g[1] != "assume"])
        predicate = gen_expr(states, 3)
        options = ["--invariant", text(predicate)]
    else:
        kind = rng.choice(["assert", "cover"])
        rhs = gen_expr(states, 2)
        lhs = gen_expr(states, 1) if kind == "assert" and rng.randrange(2) else None
        target = ("special", kind, lhs, rhs, False)
        goals.append(target)
        predicate = ("!", rhs) if kind == "cover" else rhs
        if lhs:
            predicate = ("||", ("!", lhs), rhs)
    sv = source(states, init, blocks, goals)
    design, out = base / "case.sv", base / str(n)
    design.write_text(sv)
    p = subprocess.run([exe, "--induct", target[0], *options, "m", design, out],
                       capture_output=True, text=True, timeout=30)
    try:
        violations, reachable = reference(states, init, blocks, goals, target, predicate)
        rejected = any(violations.values())
        check(p.returncode == int(rejected), p)
        report = json.loads((out / "induction.json").read_text())
        check(report["status"] == ("CANDIDATE_REJECTED" if rejected else "ALL_UNSAT"), report)
        check(report["target"] == {"id": target[0], "kind": target[1]}, report)
        check(report["assumptions"] == [g[0] for g in goals if g[1] == "assume"], report)
        check(report["checks"].keys() == violations.keys(), report)
        witnesses = 0
        for name, cases in violations.items():
            result = report["checks"][name]
            if cases:
                check(result["status"] == "SAT", report)
                frames = tuple(tuple(sorted(f.items())) for f in result["frames"])
                check(frames in cases, (name, frames))
                witnesses += 1
            else:
                check(result == {"status": "UNSAT"}, report)
        check(rejected or not reachable, "reachable goal accepted")
        return witnesses, int(not rejected)
    except Exception:
        print(f"case {n}, target {target[0]}, P = {text(predicate)}\n{sv}\n{p}", file=sys.stderr)
        raise


if __name__ == "__main__":
    exe = Path(sys.argv[1]).resolve()
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 100
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    rng.seed(seed)
    with tempfile.TemporaryDirectory() as tmp:
        results = [run(exe, Path(tmp), n) for n in range(count)]
    print(f"{count} induction cases, {sum(r[0] for r in results)} SAT checks replayed, "
          f"{sum(r[1] for r in results)} all UNSAT (seed {seed})")
