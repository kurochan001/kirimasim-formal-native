# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Compare the executable with an explicit-state enumeration of random scalar designs.

The enumeration is written from the shared specification, not from the C++ source:
two-valued signals, free uninitialised registers, right-hand sides read before the
edge, the last enabled assignment wins, assumptions are checked at every sample,
an early counterexample survives a later dead end, and a next-cycle implication is
checked from sample 1. Every reported trace is replayed against the same rules.

usage: random_diff.py EXECUTABLE [CASES] [SEED] [FIXED_DEPTH] [--temporal]
"""
import itertools
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

rng = random.Random()
INPUTS = ["x", "y"]


def gen_expr(sigs, depth, past=False):
    if depth <= 0 or rng.random() < 0.3:
        r = rng.random()
        if r < 0.12:
            return ("lit", rng.randint(0, 1))
        if past and r < 0.4:
            return ("past", gen_expr(sigs, depth - 1))
        return ("sig", rng.choice(sigs))
    op = rng.choice(["!", "~", "&&", "||", "&", "|", "^", "==", "!="])
    if op in "!~":
        return (op, gen_expr(sigs, depth - 1, past))
    return (op, gen_expr(sigs, depth - 1, past), gen_expr(sigs, depth - 1, past))


def text(e):
    if e[0] == "lit":
        return "1'b%d" % e[1]
    if e[0] == "sig":
        return e[1]
    if e[0] == "past":
        return "$past(%s)" % text(e[1])
    if e[0] in "!~":
        return "(%s%s)" % (e[0], text(e[1]))
    return "(%s %s %s)" % (text(e[1]), e[0], text(e[2]))


def ev(e, cur, prev=None):
    if e[0] == "lit":
        return e[1]
    if e[0] == "sig":
        return cur[e[1]]
    if e[0] == "past":
        return ev(e[1], prev)
    if e[0] in "!~":
        return 1 - ev(e[1], cur, prev)
    a, b = ev(e[1], cur, prev), ev(e[2], cur, prev)
    if e[0] in ("&&", "&"):
        return a & b
    if e[0] in ("||", "|"):
        return a | b
    return a ^ b if e[0] in ("^", "!=") else 1 - (a ^ b)


def gen_stmt(sigs, targets, depth):
    r = rng.random()
    if depth <= 0 or r < 0.4:
        return ("nba", rng.choice(targets), gen_expr(sigs, 2))
    if r < 0.75:
        other = gen_stmt(sigs, targets, depth - 1) if rng.random() < 0.6 else None
        return ("if", gen_expr(sigs, 2), gen_stmt(sigs, targets, depth - 1), other)
    return ("seq", [gen_stmt(sigs, targets, depth - 1) for _ in range(rng.randint(1, 3))])


def stmt_text(s, level):
    pad = "  " * level
    if s[0] == "nba":
        return "%s%s <= %s;\n" % (pad, s[1], text(s[2]))
    if s[0] == "seq":
        return "%sbegin\n%s%send\n" % (pad, "".join(stmt_text(c, level + 1) for c in s[1]), pad)
    out = "%sif (%s) begin\n%s%send\n" % (pad, text(s[1]), stmt_text(s[2], level + 1), pad)
    if s[3]:
        out += "%selse begin\n%s%send\n" % (pad, stmt_text(s[3], level + 1), pad)
    return out


def execute(s, cur, nxt):
    if s[0] == "nba":
        nxt[s[1]] = ev(s[2], cur)
    elif s[0] == "seq":
        for c in s[1]:
            execute(c, cur, nxt)
    elif ev(s[1], cur):
        execute(s[2], cur, nxt)
    elif s[3]:
        execute(s[3], cur, nxt)


def assigned(s):
    if s[0] == "nba":
        return {s[1]}
    parts = s[1] if s[0] == "seq" else [c for c in s[2:] if c]
    return set().union(*(assigned(c) for c in parts))


def make_case(temporal=False):
    states = ["r%d" % i for i in range(rng.randint(1, 3))]
    sigs = INPUTS + states
    init = {s: rng.randint(0, 1) for s in states if rng.random() < 0.4}
    order = states[:]
    rng.shuffle(order)
    cut = rng.randint(1, len(order))
    blocks = []
    for group in (order[:cut], order[cut:]):
        if not group:
            continue
        body = [gen_stmt(sigs, group, 3) for _ in range(rng.randint(1, 3))]
        for s in group:  # every register needs a driver
            if s not in assigned(("seq", body)):
                body.insert(rng.randint(0, len(body)), ("nba", s, gen_expr(sigs, 2)))
        blocks.append(("seq", body))
    goals = []  # (label, kind, antecedent, consequent, next-cycle)
    for i in range(rng.randint(1, 4)):
        kind = rng.choice(["assert", "assert", "cover", "assume"])
        if kind == "cover":
            goals.append(("c%d" % i, kind, None, gen_expr(sigs, 2), False))
        elif kind == "assume":
            lhs = gen_expr(sigs, 1) if rng.random() < 0.5 else None
            goals.append(("a%d" % i, kind, lhs, gen_expr(sigs, 2), False))
        else:
            form = rng.choice(["plain", "same", "next"])
            lhs = None if form == "plain" else gen_expr(sigs, 1)
            goals.append(("p%d" % i, kind, lhs, gen_expr(sigs, 2, form == "next"), form == "next"))
    if all(g[1] == "assume" for g in goals):
        goals.append(("cx", "cover", None, gen_expr(sigs, 2), False))
    if temporal:
        for i in range(rng.randint(1, 2)):
            goals.append(("at%d" % i, "assume", gen_expr(sigs, 2),
                          gen_expr(sigs, 2, past=True), True))
    return states, init, blocks, goals


def source(states, init, blocks, goals):
    out = "module m(input logic clk, x, y);\n"
    for s in states:
        out += "  logic %s%s;\n" % (s, " = 1'b%d" % init[s] if s in init else "")
    for b in blocks:
        out += "  always_ff @(posedge clk)\n" + stmt_text(b, 2)
    for label, kind, lhs, rhs, delayed in goals:
        body = text(rhs) if lhs is None else "%s %s %s" % (text(lhs), "|=>" if delayed else "|->", text(rhs))
        out += "  %s: %s property (@(posedge clk) %s);\n" % (label, kind, body)
    return out + "endmodule\n"


def holds(goal, cur, prev):
    lhs, rhs, delayed = goal[2:]
    if delayed and prev is None:
        return True
    if lhs is None:
        return ev(rhs, cur, prev)
    return (1 - ev(lhs, prev if delayed else cur)) | ev(rhs, cur, prev)


def step(states, blocks, cur):
    nxt = {s: cur[s] for s in states}
    for b in blocks:
        execute(b, cur, nxt)
    return nxt


def reference(states, init, blocks, goals, depth):
    sigs = INPUTS + states
    assumes = [g for g in goals if g[1] == "assume"]
    targets = [g for g in goals if g[1] != "assume"]
    free = [s for s in states if s not in init]
    hit, stop, pairs = {}, -1, set()
    for t in range(depth):
        cand = set()
        if t == 0:
            for bits in itertools.product((0, 1), repeat=len(INPUTS) + len(free)):
                frame = dict(init, **dict(zip(INPUTS + free, bits)))
                cand.add((None, tuple(frame[s] for s in sigs)))
        for _, cur in pairs:
            nxt = step(states, blocks, dict(zip(sigs, cur)))
            for bits in itertools.product((0, 1), repeat=len(INPUTS)):
                frame = dict(nxt, **dict(zip(INPUTS, bits)))
                cand.add((cur, tuple(frame[s] for s in sigs)))
        pairs = {(prev, cur) for prev, cur in cand
                 if all(holds(a, dict(zip(sigs, cur)), dict(zip(sigs, prev)) if prev else None)
                        for a in assumes)}
        if not pairs:
            stop = t
            break
        for g in targets:
            if g[0] in hit or (g[4] and t == 0):
                continue
            for prev, cur in pairs:
                value = holds(g, dict(zip(sigs, cur)), dict(zip(sigs, prev)) if prev else None)
                if value == (g[1] == "cover"):
                    hit[g[0]] = t
                    break
    props = {}
    for g in targets:
        if g[0] in hit:
            props[g[0]] = ("FAILED" if g[1] == "assert" else "COVERED", hit[g[0]])
        else:
            props[g[0]] = ("INCONCLUSIVE" if stop >= 0 else
                           "BOUNDED_SAFE" if g[1] == "assert" else "NOT_REACHED", None)
    fail = any(v[0] == "FAILED" for v in props.values())
    missed = any(g[1] == "cover" and g[0] not in hit for g in targets)
    status = ("INCONSISTENT" if stop >= 0 else "FAILED" if fail else "INCONCLUSIVE" if missed else
              "BOUNDED_SAFE" if any(g[1] == "assert" for g in targets) else "COVERED")
    return status, {"INCONSISTENT": 2, "FAILED": 1, "INCONCLUSIVE": 4}.get(status, 0), stop, props


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def replay(states, init, blocks, goals, label, sample, trace):
    goal = next(g for g in goals if g[0] == label)
    check(len(trace) == sample + 1, "trace length")
    for t, frame in enumerate(trace):
        check(sorted(frame) == sorted(INPUTS + states), "trace signals")
        check(all(v in (0, 1) for v in frame.values()), "non-Boolean value")
        check(all(holds(a, frame, trace[t - 1] if t else None)
                  for a in goals if a[1] == "assume"), "illegal inputs")
        if t:
            nxt = step(states, blocks, trace[t - 1])
            check(all(frame[s] == nxt[s] for s in states), "wrong transition")
    check(all(trace[0][s] == v for s, v in init.items()), "wrong initial value")
    value = holds(goal, trace[sample], trace[sample - 1] if sample else None)
    check(value == (goal[1] == "cover"), "trace does not show the goal")


if __name__ == "__main__":
    temporal = sys.argv[-1] == "--temporal"
    if temporal:
        sys.argv.pop()
    exe = Path(sys.argv[1]).resolve()
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    rng.seed(seed)
    compared = witnesses = 0
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        for n in range(count):
            states, init, blocks, goals = make_case(temporal)
            depth = int(sys.argv[4]) if len(sys.argv) > 4 else rng.randint(2, 6)
            sv = source(states, init, blocks, goals)
            (base / "case.sv").write_text(sv)
            target = base / str(n)
            p = subprocess.run([exe, "m", str(depth), base / "case.sv", target],
                               capture_output=True, text=True, timeout=30)
            try:
                check(p.returncode != 2 or target.exists(), "rejected: " + p.stderr)
                status, code, stop, props = reference(states, init, blocks, goals, depth)
                check(p.returncode == code, "exit %d, expected %d" % (p.returncode, code))
                r = json.loads((target / "report.json").read_text())
                check((r["status"], r.get("first_illegal", -1)) == (status, stop), "verdict or dead end")
                check(sorted(r["assumptions"]) == sorted(g[0] for g in goals if g[1] == "assume"),
                      "assumption inventory")
                got = {q["id"]: q for q in r["properties"]}
                check(sorted(got) == sorted(props), "property inventory")
                for label, (state, sample) in props.items():
                    check((got[label]["status"], got[label].get("sample")) == (state, sample),
                          "unexpected result for " + label)
                    if sample is not None:
                        replay(states, init, blocks, goals, label, sample, got[label]["trace"])
                        witnesses += 1
                compared += 1
            except RuntimeError as ex:
                print("case %d of seed %d at depth %d: %s\n%s" % (n, seed, depth, ex, sv), file=sys.stderr)
                raise
    print("%d random designs compared, %d traces replayed (seed %d)" % (compared, witnesses, seed))
