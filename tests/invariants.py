# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check --find-invariant against enumeration of small designs.

The reference evaluates each reported clause in Python and repeats the three
checks over every state, input and reset pulse, without a solver. It also follows
all legal paths together until none is left or their states repeat.
"""
import argparse
import itertools
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import k_resets
import k_together
from async_reset import INPUTS, enter
from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
CODES = {"INVARIANT_FOUND": 0, "FAILED": 1, "INCONSISTENT": 2, "INCONCLUSIVE": 4}
# Assumptions about registers. Some of them end every path.
LIMITS = {"!q || x": lambda f: not f["q"] or f["x"], "!u || s": lambda f: not f["u"] or f["s"],
          "q != u || x": lambda f: f["q"] != f["u"] or f["x"],
          "!(q && u)": lambda f: not (f["q"] and f["u"]), "u == x": lambda f: f["u"] == f["x"],
          "!q || !r": lambda f: not f["q"] or not f["r"], "!q": lambda f: not f["q"],
          "u": lambda f: f["u"], "q == u && !x": lambda f: f["q"] == f["u"] and not f["x"]}
LITERAL = re.compile(r"(!?)([A-Za-z_][\w.]*(?:\[-?\d+\])*)")


def run(args, text, labels, *extra, replay=True):
    """Return the report. Repeat its queries and replay its failures if asked."""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "dut.sv", Path(tmp) / "proof"
        sv.write_text(text)
        options = [part for label in labels for part in ("--find-invariant", label)]
        proc = subprocess.run([args.native, *options, "m", sv, out, *extra],
                              capture_output=True, text=True, timeout=120)
        if not proc.stdout:
            check(proc.returncode == 2 and not out.exists(), (proc, text))
            return proc.stderr.rstrip().splitlines()[-1]
        r = json.loads((out / "invariant.json").read_text())
        status = r["status"]
        check(proc.stdout.strip() == status and proc.returncode == CODES[status], (proc, text))
        check([t["id"] for t in r["targets"]] == [n for n in ids(text) if n in labels], r)
        paths = r.get("legal_paths", {})
        if "frames" in paths:
            check(0 <= paths["loop_start"] < paths["sample"] == len(paths["frames"]) - 1 and
                  paths["frames"][paths["loop_start"]] == paths["frames"][-1], (text, r))
        checks = [*r.get("checks", {}).values(), *([paths] if "formula" in paths else []),
                  *(t["checks"]["exclusion"] for t in r["targets"] if "exclusion" in t["checks"])]
        files = {c["formula"] for c in checks}
        check(len(files) == len(checks) and
              {p.name for p in out.iterdir()} == files | {"invariant.json"}, (files, r))
        check(status != "INVARIANT_FOUND" or paths["status"] == "ENDLESS" and
              len(checks) == 2 + len(labels) + ("formula" in paths) and
              all(c["status"] == "UNSAT" for c in checks if c is not paths), r)
        for name in files if args.smt else ():
            answer = subprocess.run([args.smt, out / name], capture_output=True, text=True,
                                    timeout=60)
            check(answer.stdout.strip() == "unsat", (name, answer, text, r))
        for target in r["targets"] if args.sim and replay and status == "FAILED" else ():
            base = target["checks"]["base"]
            if base["status"] != "SAT":
                continue
            states = [name for name, meta in r["signals"].items() if meta["kind"] == "state"]
            proc = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                                   out / "invariant.json", target["id"], Path(tmp) / target["id"],
                                   "--sim", args.sim, "--source", sv,
                                   *(part for name in states for part in ("--deposit", name))],
                                  capture_output=True, text=True, timeout=75)
            # A witness that needs a value from outside a memory cannot be replayed.
            check(proc.returncode == (2 if "unknown_reads" in base else 0), (text, r, proc))
    return r


def ids(text):
    return re.findall(r"^\s*(\w+): assert ", text, re.M)


def holds(clauses, values):
    """Evaluate the clauses. values maps each name, with its bit index, to a bit."""
    return all(clause != "1'b0" and
               any(bool(values[name]) != bool(negated) for negated, name in LITERAL.findall(clause))
               for clause in clauses)


def failures(r):
    return {t["id"]: t["checks"]["base"].get("sample") for t in r["targets"]
            if t["checks"]["base"]["status"] == "SAT"}


def violations(design, goals, clauses):
    """Repeat the three checks over all states, inputs and pulses of a design with resets."""
    whole = k_resets.Explorer(design, goals)
    gaps = whole.gaps()

    def safe(state):
        return holds(clauses, dict(zip(("q", "u", "mem[0]"), state)))

    def settled(values):
        """The states that a sample can show after the values left by an edge."""
        return {tuple(enter(design.blocks, dict(zip(k_resets.STATES, values)), whole.inputs[i],
                            pulses)[n] for n in k_resets.STATES) for i, pulses in gaps}

    everything = list(itertools.product((False, True), repeat=3))
    for values in everything:
        if all(design.initial.get(n) in (None, v) for n, v in zip(k_resets.STATES, values)):
            if not all(map(safe, settled(values))):
                yield "initiation", values
    for state in filter(safe, everything):
        for gap in whole.gaps(pulses=False):
            moved = whole.move(state, frozenset(), gap)
            if moved is None or moved[0] != state:
                continue
            _, broken, after, rest = moved
            if broken:
                yield "exclusion", state
            for values in after:
                if not all(map(safe, settled(values))):
                    yield "closure", state, values
                for following in gaps:
                    later = whole.move(values, rest, following)
                    if later and later[1]:
                        yield "exclusion", state, values


def expected(first, end):
    """The verdict for the first failures and the first sample that no path reaches."""
    # The bounded search looks at eight samples before anything else.
    if end is not None and (end < 8 or not first):
        return "INCONSISTENT"
    return "FAILED" if first else "INVARIANT_FOUND"


def end_of(layer, follow):
    """The first sample that no legal path reaches, or None."""
    seen = set()
    for t in itertools.count():
        if layer in seen:
            return None
        seen.add(layer)
        layer = frozenset(after for state in layer for after in follow(state))
        if not layer:
            return t


def with_resets(args, rng, counts):
    """disable iff, asynchronous reset, history and reads outside a memory."""
    # Most random designs fail or are safe from any state. Draw again for the others.
    for _ in range(rng.choice((1, 60, 60))):
        design = k_resets.Design(rng)
        if rng.random() < 0.5:
            design.env = rng.choice(list(LIMITS))
        labels = sorted(rng.sample(sorted(design.goals), rng.choice((1, 1, 2, 3))))
        goals = {key: design.goals[key] for key in labels}
        whole = k_resets.Explorer(design, goals)
        first = whole.base(None)
        if not first and next(violations(design, goals, []), None):
            break
    text = design.source(rng)
    r = run(args, text, labels)
    starts = frozenset(
        row for row in itertools.product((False, True), repeat=3)
        if all(design.initial.get(n) in (None, v) for n, v in zip(k_resets.STATES, row)))

    def follow(values, gaps=whole.gaps(), state=None):
        moves = [whole.move(values, frozenset(), gap) for gap in gaps]
        return {row for m in moves if m and state in (None, m[0]) for row in m[2]}

    end = end_of(starts, follow)
    context = text, labels, first, end, r
    check(r["status"] == expected(first, end) and r.get("first_illegal") in (None, end), context)
    if r["status"] != "INVARIANT_FOUND":
        # A failure is confirmed over a bound that may end before another label fails.
        found = failures(r)
        check(found == {k: t for k, t in first.items() if t < r["depth"]} and
              (found or r["first_illegal"] == end), context)
    else:
        if "frames" in r["legal_paths"]:
            layer = starts
            for state, gap in k_resets.path_of(r["legal_paths"])[0]:
                layer = {row for values in layer for row in follow(values, [gap], state)}
            check(layer, context)
            counts["loops"] += 1
        wrong = next(violations(design, goals, r["invariant"]), None)
        check(not wrong, (wrong, context))
        counts["with clauses"] += bool(r["invariant"])
    counts[r["status"]] += 1


def with_chains(args, rng, counts):
    """A walk through up to 16 states that an assumption may stop late."""
    states = rng.sample(range(16), rng.randrange(6, 17))
    table = {(n, x): n for n in range(16) for x in range(2)}
    for n, following in zip(states, [*states[1:], rng.choice(states)]):
        table[n, 0] = following
        table[n, 1] = rng.choice(states) if rng.random() < 0.1 else following
    blocked = {key for key in table if rng.random() < 0.1}
    if rng.random() < 0.6:
        blocked |= {(rng.choice(states[1:]), x) for x in range(2)} if rng.random() < 0.3 else \
            {(states[-1], x) for x in range(2)}
    bad = rng.choice([n for n in range(16) if n not in states] or [states[-1]])
    if rng.random() < 0.2:
        bad = rng.choice(states)
    arms = "\n".join(f"          5'd{2*n+x}: n <= 4'd{to};" for (n, x), to in table.items())
    limit = " && ".join(f"{{n, x}} != 5'd{2*n+x}" for n, x in sorted(blocked)) or "1'b1"
    text = f"""module m(input logic clk, x);
      logic [3:0] n = 4'd{states[0]};
      always_ff @(posedge clk)
        case ({{n, x}})
{arms}
        endcase
      a: assume property (@(posedge clk) {limit});
      p: assert property (@(posedge clk) n != 4'd{bad});
    endmodule"""

    def follow(n):
        return {table[n, x] for x in range(2) if (n, x) not in blocked}

    end = end_of(frozenset(states[:1]), follow)
    first, layer, reached = {}, {states[0]}, set()
    for t in range(end or 100):
        legal = {n for n in layer if follow(n)}
        if bad in legal:
            first.setdefault("p", t)
        reached |= legal
        layer = {to for n in legal for to in follow(n)}
    r = run(args, text, ["p"])
    context = text, first, end, r
    check(r["status"] == expected(first, end) and r.get("first_illegal") in (None, end) and
          failures(r) == ({} if r["status"] == "INVARIANT_FOUND" else first), context)
    counts[r["status"]] += 1
    counts["ends after sample 8"] += r["status"] == "INCONSISTENT" and end > 8
    if r["status"] != "INVARIANT_FOUND":
        return
    check(all(holds(r["invariant"], {f"n[{i}]": n >> i & 1 for i in range(4)}) for n in reached),
          context)
    if "frames" in r["legal_paths"]:
        rows = [(int(f["n"], 2), f["x"]) for f in r["legal_paths"]["frames"]]
        check(rows[0][0] == states[0] and not blocked & set(rows) and
              all(table[row] == after[0] for row, after in zip(rows, rows[1:])), context)
        counts["loops"] += 1


def with_vectors(args, rng, counts):
    """A two-bit register, whose bits the clauses name, and several assertions."""
    machine = k_together.Machine(rng)
    chosen = sorted(rng.sample(range(3), rng.choice((1, 2, 3))))
    text = machine.source()
    first = machine.first_failures(chosen, None)
    # In simulation a case item with X matches nothing, even if each value has the
    # same effect. kirimasim also has no mem[x] in a sampled operand yet.
    r = run(args, text, [f"p{i}" for i in chosen], replay=False)
    context = text, chosen, first, r
    check(r["status"] == ("FAILED" if first else "INVARIANT_FOUND"), context)
    counts[r["status"]] += 1
    if first:
        found = failures(r)
        check(found == {f"p{i}": t for i, t in first.items() if t < r["depth"]} and found, context)
        return

    def safe(state):
        q, m = state
        return holds(r["invariant"], {"q[0]": q & 1, "q[1]": q >> 1, "mem[0]": m})

    check(safe((machine.init, 0)) and safe((machine.init, 1)), ("initiation", context))
    for state in filter(safe, itertools.product(range(4), range(2))):
        for frame in machine.frames(state):
            check(all(machine.holds(i, None, frame) for i in chosen), ("exclusion", context))
            after = machine.follow(frame)
            check(safe(after), ("closure", state, context))
            for later in machine.frames(after):
                check(all(machine.holds(i, frame, later) for i in chosen), ("exclusion", context))
    counts["with clauses"] += bool(r["invariant"])


def directed(args):
    # The bounds of a vector give the index of each bit, also when they ascend.
    for left, right in ((3, 0), (0, 3), (-2, 1), (5, 2)):
        text = f"""module m(input logic clk, en);
          logic [{left}:{right}] n = 4'd8;
          always_ff @(posedge clk) if (en) n <= n == 4'd9 ? 4'd8 : n + 1;
          p: assert property (@(posedge clk) n != 4'd2);
        endmodule"""
        r = run(args, text, ["p"])
        step = 1 if left >= right else -1
        value = {f"n[{right + step * i}]": i for i in range(4)}
        states = [{name: n >> i & 1 for name, i in value.items()} for n in range(16)]
        inside = {n for n in range(16) if holds(r["invariant"], states[n])}
        check(r["status"] == "INVARIANT_FOUND" and {8, 9} <= inside and 2 not in inside and
              all((8 if n == 9 else (n + 1) % 16) in inside for n in inside), (text, r))

    # Two registers support each other. Alone, k-induction fails at every K.
    pair = """module m(input logic clk, en);
      logic a = 0, b = 0;
      always_ff @(posedge clk) if (en) begin a <= b; b <= a; end
      p: assert property (@(posedge clk) !a);
      q: assert property (@(posedge clk) en |=> !b);
      open: assert property (@(posedge clk) !(a && !a));
    endmodule"""
    check(k_together.run(args.native, pair.replace("a <= b; b <= a;", "a <= b; b <= b && !a;"), 1,
                         ["p"])[0]["status"] == "STEP_SAT", pair)
    r = run(args, pair, ["p", "q"])
    check(r["status"] == "INVARIANT_FOUND" and sorted(r["invariant"]) == ["!a", "!b"], r)
    # An assertion that holds in every state needs no clause.
    r = run(args, pair, ["open"])
    check(r["status"] == "INVARIANT_FOUND" and r["invariant"] == [], r)

    # A sample that shows an active reset also shows its value. Without this rule
    # q could be set there, and then either assertion would fail.
    reset = """module m(input logic clk, r, x);
      logic q = 0, u = 0;
      always_ff @(posedge clk or posedge r) if (r) q <= 0; else q <= x;
      always_ff @(posedge clk) u <= r && q;
      same: assert property (@(posedge clk) r |-> !q);
      later: assert property (@(posedge clk) !u);
    endmodule"""
    for labels in (["same"], ["later"], ["same", "later"]):
        r = run(args, reset, labels)
        check(r["status"] == "INVARIANT_FOUND" and
              r["invariant"] == (["!u"] if "later" in labels else []), r)

    # Without registers the assertion depends only on the inputs.
    wires = """module m(input logic clk, x, y);
      wire z = x && y;
      implied: assert property (@(posedge clk) z |-> x);
      free: assert property (@(posedge clk) x |=> !z);
    endmodule"""
    r = run(args, wires, ["implied"])
    check(r["status"] == "INVARIANT_FOUND" and r["invariant"] == [], r)
    check(failures(run(args, wires, ["implied", "free"])) == {"free": 1}, wires)

    # A deep failure comes from the bounded search. An early one needs no other search.
    counter = """module m(input logic clk, en);
      logic [5:0] n = 0;
      always_ff @(posedge clk) if (en) n <= n + 1;
      deep: assert property (@(posedge clk) n != 6'd40);
      soon: assert property (@(posedge clk) n != 6'd3);
      late: assert property (@(posedge clk) n == 6'd20 |=> n != 6'd21);
    endmodule"""
    for labels, first in ((["deep"], {"deep": 40}), (["late"], {"late": 21}),
                          (["late", "deep"], {"late": 21}), (["deep", "soon"], {"soon": 3})):
        r = run(args, counter, labels)
        check(r["status"] == "FAILED" and {k: v for k, v in failures(r).items() if k in first} ==
              first and ("search" in r) == ("soon" not in labels) and "invariant" not in r, r)
        for t in r["targets"]:
            if t["checks"]["base"]["status"] == "SAT":
                frames = t["checks"]["base"]["frames"]
                values = [int(f["n"], 2) for f in frames]
                check(all(b == (a + f["en"]) % 64 for a, b, f in zip(values, values[1:], frames))
                      and values[0] == 0, r)

    # No path is longer than three samples, so a proof would say nothing.
    dead = """module m(input logic clk, x);
      logic [1:0] n = 0;
      always_ff @(posedge clk) n <= n + 1;
      e: assume property (@(posedge clk) n != 2'd3);
      p: assert property (@(posedge clk) n != 2'd3);
    endmodule"""
    r = run(args, dead, ["p"])
    check(r["status"] == "INCONSISTENT" and r["first_illegal"] == 3 and "search" not in r, r)

    # The same after the first eight samples. The invariant is then not reported.
    limited = """module m(input logic clk, en, x);
      logic [9:0] n = 0; logic q = 0, u = 0; logic mem [0:0];
      always_ff @(posedge clk) begin n <= n + 1; q <= q && n[0]; u <= q; mem[0] <= 0; end
      e: assume property (@(posedge clk) LIMIT);
      p: assert property (@(posedge clk) !q);
    endmodule"""
    for limit, changed, end, evidence in (
            ("n != 10'd200", None, 200, None), ("n != 10'd300", None, None, None),
            # Holding the counter avoids the limit. Only the invariant excludes q before u.
            ("n < 10'd300", "if (en) n <= n + 1;", None, "frames"), ("!u", None, None, "formula"),
            # Three choices of the next inputs, and a value from outside the memory.
            ("en == n[0] && x == n[1]", None, None, "formula"), ("mem[x]", None, None, "formula")):
        r = run(args, limited.replace("LIMIT", limit).replace(*(
            ("n <= n + 1;", changed) if changed else ("", ""))), ["p"])
        paths = r.get("legal_paths", {})
        check(r["status"] == ("INCONSISTENT" if end else "INVARIANT_FOUND" if evidence else
                              "INCONCLUSIVE") and r.get("first_illegal") == end and
              ("invariant" in r) == (not end) and (evidence is None or evidence in paths),
              (limit, r))
        check(end or evidence or (paths["reason"], paths["checked_samples"]) ==
              ("bound_exhausted", 256), (limit, r))

    # A pulse before each even sample clears q. The two choices give different states,
    # so together they must not hide the sample from which neither goes on.
    pulsed = """module m(input logic clk, r);
      logic [3:0] n = 0; logic q = 0;
      always_ff @(posedge clk or posedge r) if (r) q <= 0; else q <= 1;
      always_ff @(posedge clk) n <= n + 1;
      e: assume property (@(posedge clk) !r && q == n[0]);
      p: assert property (@(posedge clk) n[0] || !q);
    endmodule"""
    r = run(args, pulsed, ["p"])
    check(r["status"] == "INVARIANT_FOUND" and "formula" in r["legal_paths"], r)
    r = run(args, pulsed.replace("n[0]);\n      p", "n[0] && n != 4'd12);\n      p"), ["p"])
    check(r["status"] == "INCONSISTENT" and r["first_illegal"] == 12, r)

    # The search stops within its budget and gives no invariant.
    hard = """module m(input logic clk, take, give);
      logic [11:0] free = 1000, used = 0;
      wire t = take && free != 0, g = give && used != 0;
      always_ff @(posedge clk) if (t && !g) begin free <= free - 1; used <= used + 1; end
        else if (g && !t) begin free <= free + 1; used <= used - 1; end
      p: assert property (@(posedge clk) used <= 1000);
      sum: assert property (@(posedge clk) free + used == 12'd1000);
    endmodule"""
    r = run(args, hard, ["p"], "--total-timeout-s", "2", "--query-timeout-ms", "20000")
    check(r["status"] == "INCONCLUSIVE" and r["search"]["status"] == "INCONCLUSIVE" and
          r["search"]["reason"] == "total_timeout" and "invariant" not in r, r)

    # One query over its limit also stops the search. The registers load only after the prefix.
    slow = """module m(input logic clk, input logic [31:0] x, y);
      logic [3:0] n = 0;
      logic [31:0] a = 0, b = 0, c = 0, d = 0;
      wire [31:0] s = (a & b) + (a | b), t = (c ^ d) + ((c & d) + (c & d));
      always_ff @(posedge clk) begin
        if (n != 4'd12) n <= n + 1; else begin a <= x; b <= y; c <= x + y; d <= x - y; end
      end
      p: assert property (@(posedge clk) s + t + (a - c) == a + b + d + a);
    endmodule"""
    r = run(args, slow, ["p"], "--query-timeout-ms", "300")
    check(r["status"] == "INCONCLUSIVE" and r["search"]["status"] == "INCONCLUSIVE" and
          r["search"]["reason"] == "query_timeout" and "invariant" not in r, r)

    for text, labels, message in (
            (pair, ["none"], "expected an assert label"),
            (pair.replace("p: assert", "p: cover"), ["p"], "expected an assert label"),
            (dead.replace("n != 2'd3);\n      p", "x |=> !x);\n      p"), ["p"],
             "induction requires same-cycle assumptions"),
            (counter.replace("|=> n != 6'd21", "|-> ##2 n != 6'd21"), ["late"],
             "expected all assertion clauses due together at sample 0 or 1")):
        check(run(args, text, labels) == f"invalid or unsupported: {message}", (text, labels))


def arguments(exe):
    with tempfile.TemporaryDirectory() as tmp:
        sv = Path(tmp) / "dut.sv"
        sv.write_text("module m(input logic clk); endmodule\n")
        for args in (["--find-invariant", "p", "m", "2", sv, "out"],
                     ["--find-invariant", "p", "--find-invariant", "p", "m", sv, "out"],
                     ["--find-invariant", "p", "--k-induct", "p", "m", sv, "out"],
                     ["--find-invariant", "p", "--induct", "p", "m", sv, "out"],
                     ["--find-invariant", "p", "--antecedents", "m", sv, "out"],
                     ["--find-invariant", "p", "--invariant", "q", "m", sv, "out"],
                     ["--find-invariant=", "m", sv, "out"]):
            proc = subprocess.run([exe, *args], cwd=tmp, capture_output=True, text=True, timeout=10)
            check(proc.returncode == 2 and not proc.stdout and not (Path(tmp) / "out").exists(),
                  (args, proc))


k_resets.LEGAL.update(LIMITS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60, help="designs of each kind")
    parser.add_argument("--seed", type=int, default=1226)
    parser.add_argument("--smt", help="SMT-LIB 2 solver that repeats each query, as yices-smt2")
    parser.add_argument("--sim", type=Path, help="replay each failure with kirimasim")
    args = parser.parse_args()
    args.native, args.sim = args.native.resolve(), args.sim and args.sim.resolve()
    arguments(args.native)
    directed(args)
    for kind in (with_resets, with_vectors, with_chains):
        rng, counts = random.Random(args.seed), Counter()
        for _ in range(args.count):
            kind(args, rng, counts)
        print(args.count, kind.__name__.replace("_", " "), json.dumps(counts))


if __name__ == "__main__":
    main()
