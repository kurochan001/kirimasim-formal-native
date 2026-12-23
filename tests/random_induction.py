# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check all three induction formulas and the reachable fixed point by enumeration."""
import functools
import itertools
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from k_together import end_of, legal_paths
from random_diff import INPUTS, check, ev, gen_expr, holds, make_case, rng, source, step, text


CODES = {"ALL_UNSAT": 0, "CANDIDATE_REJECTED": 1, "INCONSISTENT": 2}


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
    def shows(frames):
        """Do these frames form a legal path from an initial state?"""
        return key(frames[0]) in initial and all(map(legal, frames)) and all(
            step(states, blocks, a).items() <= b.items() for a, b in zip(frames, frames[1:]))

    return violations, bool(goals_from & reachable), end_of(frozenset(initial), edges.get), shows


def make_walk():
    """Visit up to 12 of 16 states. An assumption may stop the walk, often at its last state."""
    states = [f"r{i}" for i in range(4)]

    def any_of(numbers):
        terms = [functools.reduce(lambda a, b: ("&&", a, b), [
            ("sig", s) if q >> i & 1 else ("!", ("sig", s)) for i, s in enumerate(states)])
                 for q in numbers]
        return functools.reduce(lambda a, b: ("||", a, b), terms) if terms else ("lit", 0)

    walk = rng.sample(range(16), rng.randrange(3, 13))
    after = {q: q for q in range(16)} | dict(zip(walk, [*walk[1:], rng.choice(walk)]))
    blocks = [("seq", [("nba", s, any_of([q for q in after if after[q] >> i & 1]))])
              for i, s in enumerate(states)]
    barred = ("!", any_of([rng.choice([walk[-1], walk[-1], rng.choice(walk)])]))
    limit = rng.choice([barred, barred, ("||", barred, ("sig", "x")), ("lit", 1)])
    kind = rng.choice(["assert", "cover"])
    away = any_of([rng.choice([q for q in range(16) if q not in walk])])
    goals = [("a", "assume", None, limit, False),
             ("walk", kind, None, away if kind == "cover" else ("!", away), False)]
    init = {s: walk[0] >> i & 1 for i, s in enumerate(states)}
    return states, init, blocks, goals, any_of(walk)


def choose_target(states, goals):
    if rng.randrange(3):
        target = rng.choice([g for g in goals if g[1] != "assume"])
        predicate = gen_expr(states, 3)
        return target, ["--invariant", text(predicate)], predicate
    kind = rng.choice(["assert", "cover"])
    rhs = gen_expr(states, 2)
    lhs = gen_expr(states, 1) if kind == "assert" and rng.randrange(2) else None
    target = ("special", kind, lhs, rhs, False)
    goals.append(target)
    predicate = ("!", rhs) if kind == "cover" else rhs
    if lhs:
        predicate = ("||", ("!", lhs), rhs)
    return target, [], predicate


def run(exe, base, n):
    if rng.random() < 0.3:
        states, init, blocks, goals, predicate = make_walk()
        target, options = goals[-1], ["--invariant", text(predicate)]
    else:
        states, init, blocks, goals = make_case()
        target, options, predicate = choose_target(states, goals)
    sv = source(states, init, blocks, goals)
    design, out = base / "case.sv", base / str(n)
    design.write_text(sv)
    p = subprocess.run([exe, "--induct", target[0], *options, "m", design, out],
                       capture_output=True, text=True, timeout=30)
    try:
        violations, reachable, end, shows = reference(states, init, blocks, goals, target,
                                                      predicate)
        rejected = any(violations.values())
        status = ("CANDIDATE_REJECTED" if rejected else "ALL_UNSAT" if end is None else
                  "INCONSISTENT")
        check(p.returncode == CODES[status], (end, p))
        report = json.loads((out / "induction.json").read_text())
        check(report["status"] == status and
              report.get("first_illegal") == (end if status == "INCONSISTENT" else None), report)
        paths = legal_paths(report)
        check(bool(paths) == (status == "ALL_UNSAT") and
              paths.get("status", "ENDLESS") == "ENDLESS" and
              ("frames" not in paths or shows(paths["frames"])), (end, report))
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
        return witnesses, status, "frames" in paths, status == "INCONSISTENT" and end > 2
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
    witnesses, statuses, loops, late = zip(*results)
    print(f"{count} induction cases, {sum(witnesses)} SAT checks replayed, "
          f"{statuses.count('ALL_UNSAT')} all UNSAT, {sum(loops)} of them with a repeated sample, "
          f"{statuses.count('INCONSISTENT')} contradictions, {sum(late)} after sample 2 "
          f"(seed {seed})")
