# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check assertions that --k-induct assumes together, including reads outside a memory.

The reference enumerates every path of small random machines, with every value
that an address outside the memory can return.
"""
import argparse
import itertools
import json
import random
import subprocess
import sys
import tempfile
from collections import Counter, namedtuple
from pathlib import Path

from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
CODES = {"ALL_UNSAT": 0, "BASE_FAILED": 1, "INCONSISTENT": 2, "STEP_SAT": 4}

# u holds the value of each memory read: first the one in the register update,
# then one for each assertion. Only x == 0 selects the single word m.
Frame = namedtuple("Frame", "q m x d u")
# due: first sample of the check. history: the step needs the preceding frame.
# earlier: the check uses the memory value that was read one sample earlier.
Goal = namedtuple("Goal", "text due history reads earlier holds")


def run(exe, text, k, labels, *extra, top="m"):
    """Return the status and, for each label, its checks."""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "dut.sv", Path(tmp) / "proof"
        sv.write_text(text)
        options = [part for label in labels for part in ("--k-induct", label)]
        proc = subprocess.run([exe, *options, top, str(k), sv, out, *extra],
                              capture_output=True, text=True, timeout=60)
        if proc.returncode == 2 and not proc.stdout:
            check(not out.exists(), proc)
            return None, proc.stderr.rstrip().splitlines()[-1]
        r = json.loads((out / "k-induction.json").read_text())
    status = r["status"]
    check(proc.stdout.strip() == status and proc.returncode == CODES[status] and r["k"] == k,
          (proc, text))
    if len(labels) == 1:
        check(r["target"] == labels[0] and "targets" not in r, r)
        return r, {labels[0]: r["checks"]}
    check("target" not in r and "checks" not in r and len(r["targets"]) == len(labels), r)
    checks = {t["id"]: t["checks"] for t in r["targets"]}
    check(checks.keys() == set(labels), r)
    return r, checks


def goals(rng, bad):
    """Forms of a check that q avoids a bad value. i is the read of the assertion."""
    b, a = rng.choice(bad), rng.randrange(4)
    ok = f"q != 2'd{b}"
    now = "@(posedge clk) "
    return [
        Goal(now + ok, 0, 0, 0, 0, lambda p, f, i: f.q != b),
        Goal(now + ok + " || d", 0, 0, 0, 0, lambda p, f, i: f.q != b or f.d),
        Goal(now + "1'b1 |=> " + ok, 1, 0, 0, 0, lambda p, f, i: f.q != b),
        Goal(now + "d |=> " + ok, 1, 1, 0, 0, lambda p, f, i: not p.d or f.q != b),
        Goal(now + f"q == 2'd{a} |=> {ok} || x", 1, 1, 0, 0,
             lambda p, f, i: p.q != a or f.q != b or f.x),
        Goal(now + f"1'b1 |=> !$changed(q) || {ok}", 1, 1, 0, 0,
             lambda p, f, i: p.q == f.q or f.q != b),
        Goal(now + f"x ##1 !x |-> {ok}", 1, 1, 0, 0,
             lambda p, f, i: not p.x or f.x or f.q != b),
        Goal(now + f"mem[x] || {ok}", 0, 0, 1, 0, lambda p, f, i: f.u[i] or f.q != b),
        Goal(now + f"1'b1 |=> mem[x] || {ok}", 1, 0, 1, 0, lambda p, f, i: f.u[i] or f.q != b),
        Goal(now + f"1'b1 |=> $past(mem[x]) || {ok}", 1, 1, 1, 1,
             lambda p, f, i: p.u[i] or f.q != b),
        Goal(now + f"mem[x] |=> {ok}", 1, 1, 1, 1, lambda p, f, i: not p.u[i] or f.q != b),
        Goal(now + f"mem[x] ##1 d |-> {ok}", 1, 1, 1, 1,
             lambda p, f, i: not p.u[i] or not f.d or f.q != b),
    ]


class Machine:
    def __init__(self, rng):
        self.init, self.blocked = rng.randrange(4), rng.randrange(4)
        # Transitions often stay inside a set that avoids the bad values.
        inside = {self.init} | set(rng.sample(range(4), rng.randrange(3)))
        closed = rng.random() < 0.7
        self.table = {(q, d, r): rng.choice(sorted(inside)) if closed and q in inside
                      else rng.randrange(4)
                      for q in range(4) for d in range(2) for r in range(2)}
        self.enable = rng.randrange(4)
        # Without a choice of the address, states repeat after few samples.
        self.outside = rng.random() < 0.3
        bad = [q for q in range(4) if q not in inside] or [rng.randrange(4)]
        self.goals = [rng.choice(goals(rng, bad)) for _ in range(3)]

    def source(self):
        arms = "\n".join(f"          4'b{q:02b}{d}{r}: q <= 2'd{n};"
                         for (q, d, r), n in self.table.items())
        text = "\n".join(f"      p{i}: assert property ({goal.text});"
                         for i, goal in enumerate(self.goals))
        return f"""module m(input logic clk, x, d);
      logic [1:0] q = 2'd{self.init};
      logic mem [0:0];
      always_ff @(posedge clk) begin
        case ({{q, d, mem[x]}})
{arms}
        endcase
        if (q == 2'd{self.enable}) mem[x] <= d;
      end
      a: assume property (@(posedge clk) !d || q != 2'd{self.blocked});
{"      b: assume property (@(posedge clk) x);" if self.outside else ""}
{text}
    endmodule"""

    def frames(self, state, row=None):
        """Every legal frame in a state, or those that show the given signals."""
        q, m = state
        for x, d in itertools.product(range(2), repeat=2):
            if d and q == self.blocked or self.outside and not x or row and (x, d) != row[2:]:
                continue
            free = [range(2) if x and (i == 0 or self.goals[i-1].reads) else (0 if x else m,)
                    for i in range(4)]
            for u in itertools.product(*free):
                yield Frame(q, m, x, d, u)

    def follow(self, f):
        m = f.d if f.q == self.enable and not f.x else f.m
        return self.table[f.q, f.d, f.u[0]], m

    def holds(self, i, previous, f):
        goal = self.goals[i]
        return previous is None and goal.due or goal.holds(previous, f, i + 1)

    def first_failures(self, chosen, depth):
        """Breadth-first search from the initial states. None means no limit."""
        found = {}
        layer = {(None, f) for m in range(2) for f in self.frames((self.init, m))}
        seen = set()
        for t in itertools.count():
            if not layer or depth is not None and t == depth:
                return found
            for i in chosen:
                if any(not self.holds(i, p, f) for p, f in layer):
                    found.setdefault(i, t)
            seen |= layer
            layer = {(f, g) for _, f in layer for g in self.frames(self.follow(f))}
            if depth is None:
                layer -= seen

    def steps(self, chosen, k, rows=None):
        """Yield (failing assertion, path) for each path of the induction step."""
        history = max(self.goals[i].history for i in chosen)
        end = history + k
        earlier = [i + 1 for i in chosen if self.goals[i].earlier]

        def extend(path, visited):
            t = len(path)
            states = ([self.follow(path[-1])] if path else
                      itertools.product(range(4), range(2)))
            for state in states:
                if rows and state != rows[t][:2]:
                    continue
                for f in self.frames(state, rows and rows[t]):
                    previous = path[-1] if path else None
                    if t < history:
                        yield from extend((f,), visited)
                        continue
                    here = state
                    if history:
                        here += previous[:4] + tuple(previous.u[i] for i in earlier)
                    if here in visited:
                        continue
                    broken = [i for i in chosen if not self.goals[i].holds(previous, f, i + 1)]
                    if t == end:
                        for i in broken:
                            yield i, path + (f,)
                    elif not broken:
                        yield from extend(path + (f,), visited | {here})
        return extend((), frozenset())

    def step_failures(self, chosen, k):
        found = set()
        for i, _ in self.steps(chosen, k):
            found.add(i)
            if len(found) == len(chosen):
                break
        return found


def rows_of(frames):
    return [(int(f["q"], 2), f["mem[0]"], f["x"], f["d"]) for f in frames]


def base_shows(machine, i, rows):
    """Does some value of the outside reads give this path from the initial state?"""
    if rows[0][0] != machine.init:
        return False
    layer = {(None, f) for f in machine.frames(rows[0][:2], rows[0])}
    for row in rows[1:]:
        layer = {(f, g) for _, f in layer if machine.follow(f) == row[:2]
                 for g in machine.frames(row[:2], row)}
    return any(not machine.holds(i, p, f) for p, f in layer)


def needs_unknown(machine, chosen, i, rows, history):
    """Does another value of an outside read change the states or the checks?"""
    for path in itertools.product(*(list(machine.frames(row[:2], row)) for row in rows)):
        for t, f in enumerate(path):
            if t + 1 < len(path) and machine.follow(f) != rows[t+1][:2]:
                return True
            if t < history:
                continue
            previous = path[t-1] if t else None
            if t + 1 < len(path):
                if not all(machine.goals[j].holds(previous, f, j + 1) for j in chosen):
                    return True
            elif machine.goals[i].holds(previous, f, i + 1):
                return True
    return False


def generated(exe, rng, counts):
    machine = Machine(rng)
    chosen = sorted(rng.sample(range(3), rng.choice((1, 2, 2, 3))))
    due = max(machine.goals[i].due for i in chosen)
    history = max(machine.goals[i].history for i in chosen)
    k = rng.randint(1, 2 if history else 3)
    text = machine.source()
    labels = [f"p{i}" for i in chosen]
    r, checks = run(exe, text, k, rng.sample(labels, len(labels)), "--query-timeout-ms", "20000")
    base = machine.first_failures(chosen, due + k)
    step = machine.step_failures(chosen, k)
    status = "BASE_FAILED" if base else "STEP_SAT" if step else "ALL_UNSAT"
    check(r and r["status"] == status, (text, k, labels, status, r, checks))
    check(r["first_sample"] == due and r.get("step_history_samples", 0) == history
          and r["assumptions"] == ["a", "b"][:1 + machine.outside], (text, r))
    for i in chosen:
        got = checks[f"p{i}"]
        check(got["base"]["status"] == ("SAT" if i in base else "UNSAT") and
              got["step"]["status"] == ("SAT" if i in step else "UNSAT"),
              (text, k, labels, i, base, step, got))
        if i in base:
            rows = rows_of(got["base"]["frames"])
            check(got["base"]["sample"] == base[i] == len(rows) - 1 and
                  base_shows(machine, i, rows), (text, i, got))
        else:
            check(got["base"]["checked_samples"] == due + k, (text, got))
        if i in step:
            rows = rows_of(got["step"]["frames"])
            check(len(rows) == history + k + 1 and
                  any(j == i for j, _ in machine.steps(chosen, k, rows)), (text, k, labels, i, got))
            unknown = got["step"].get("unknown_reads", [])
            check(bool(unknown) == needs_unknown(machine, chosen, i, rows, history) and
                  all(read["memory"] == "mem" and rows[read["sample"]][2] for read in unknown),
                  (text, k, labels, i, got))
            counts["steps that need an unknown value"] += bool(unknown)
    if status == "ALL_UNSAT":
        # Search every reachable pair of frames without a bound or a step rule.
        check(not machine.first_failures(chosen, None), (text, k, labels))
        if len(chosen) > 1 and any(machine.step_failures([i], k) for i in chosen):
            counts["proved only together"] += 1
    counts[status] += 1
    counts["labels"] += len(chosen)


def directed(exe):
    # Neither register is inductive alone at K=1. Together they are.
    ring = """module m(input logic clk);
      logic a = 0, b = 0, c = 0;
      always_ff @(posedge clk) begin a <= b; b <= a; c <= 1'b1; end
      pa: assert property (@(posedge clk) !a);
      pb: assert property (@(posedge clk) !b);
      pc: assert property (@(posedge clk) !c);
      hit: cover property (@(posedge clk) a);
    endmodule"""
    for label in ("pa", "pb"):
        r, _ = run(exe, ring, 1, [label])
        check(r["status"] == "STEP_SAT", r)
    r, _ = run(exe, ring, 1, ["pb", "pa"])
    check(r["status"] == "ALL_UNSAT" and [t["id"] for t in r["targets"]] == ["pa", "pb"], r)
    # A false companion makes the other steps pass but never the whole result.
    r, checks = run(exe, ring, 1, ["pa", "pb", "pc"])
    check(r["status"] == "STEP_SAT" and checks["pa"]["step"]["status"] == "UNSAT" and
          checks["pc"]["step"]["status"] == "SAT", r)
    r, checks = run(exe, ring, 2, ["pa", "pb", "pc"])
    check(r["status"] == "BASE_FAILED" and checks["pc"]["base"]["sample"] == 1 and
          checks["pa"]["base"]["status"] == "UNSAT", r)
    for labels in (["pa", "pa"], ["pa", "none"], ["pa", "hit"], ["pa", ""]):
        r, error = run(exe, ring, 1, labels)
        check(r is None and error.startswith("invalid or unsupported: "), (labels, r, error))
    ended = ring.replace("pc:", "a1: assume property (@(posedge clk) !c);\n      pc:")
    r, checks = run(exe, ended, 2, ["pa", "pc"])
    check(r["status"] == "INCONSISTENT" and r["first_illegal"] == 1 and
          all(c["base"]["status"] == "INCONCLUSIVE" for c in checks.values()), r)
    # From q == 1, two observations before a failure would repeat the preceding x.
    # The value that only an unselected check reads must not make them distinct.
    unrelated = """module m(input logic clk, x);
      logic mem [0:0]; logic q = 0;
      always_ff @(posedge clk) begin q <= q; mem[x] <= mem[x]; end
      p: assert property (@(posedge clk) 1'b1 |=> !q || !x || !$past(x));
      other: assert property (@(posedge clk) 1'b1 |=> !q || q == $past(q || mem[x]));
    endmodule"""
    check(run(exe, unrelated, 2, ["p"])[0]["status"] == "ALL_UNSAT", unrelated)
    check(run(exe, unrelated, 2, ["p", "other"])[0]["status"] == "STEP_SAT", unrelated)
    # An antecedent uses the value that was read one sample earlier. Only that
    # value separates the observations here, and it has two values.
    earlier = unrelated.replace("1'b1 |=> !q || !x || !$past(x)", "mem[x] |=> !q").replace(
        "other: assert property (@(posedge clk) 1'b1 |=> !q || q == $past(q || mem[x]))",
        "a: assume property (@(posedge clk) x)")
    for k, status in ((1, "STEP_SAT"), (2, "ALL_UNSAT")):
        r, checks = run(exe, earlier, k, ["p"])
        check(r["status"] == status, (earlier, k, r))
        check(k == 2 or checks["p"]["step"]["unknown_reads"], r)
    # A read inside the memory has no value of its own. With x low before the
    # first and the last observation, those two would be the same.
    inside = unrelated.replace("!q || !x || !$past(x)", "!q || x || $past(x || mem[x])")
    for k, status in ((2, "STEP_SAT"), (3, "ALL_UNSAT")):
        check(run(exe, inside, k, ["p"])[0]["status"] == status, (inside, k))


def replayed(exe, sim):
    """Replay the base failure of each label. Refuse one that needs an unknown value."""
    text = """module m(input logic clk, input logic [1:0] x);
      logic [3:0] n = 0; logic [3:0] mem [0:2]; logic [3:0] r = 0;
      always @(posedge clk) begin n <= n + 4'd1; mem[x] <= n; r <= mem[x]; end
      pn: assert property (@(posedge clk) n < 4'd3);
      ps: assert property (@(posedge clk) 1'b1 |=> n != 4'd2);
      px: assert property (@(posedge clk) x == 2'd3 |=> r == 4'd0);
      pt: assert property (@(posedge clk) n < 4'd9);
    endmodule"""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "dut.sv", Path(tmp) / "proof"
        sv.write_text(text)
        labels = ("pn", "ps", "px", "pt")
        proc = subprocess.run([exe, *(p for name in labels for p in ("--k-induct", name)), "m", "4",
                               sv, out], capture_output=True, text=True, timeout=60)
        r = json.loads((out / "k-induction.json").read_text())
        check(proc.returncode == 1 and [t["id"] for t in r["targets"]] == list(labels), r)
        base = {t["id"]: t["checks"]["base"] for t in r["targets"]}
        check([base[name].get("sample") for name in labels] == [3, 2, 1, None] and
              base["px"]["unknown_reads"] == [{"memory": "mem", "sample": 0}], base)
        for name in labels:
            command = [sys.executable, "-B", ROOT / "tools/replay.py", out / "k-induction.json",
                       name, Path(tmp) / name]
            if sim:
                command += ["--sim", sim, "--source", sv]
                command += [part for word in range(3) for part in ("--deposit", f"mem[{word}]")]
            proc = subprocess.run(command, capture_output=True, text=True, timeout=75)
            check(proc.returncode == (0 if name in ("pn", "ps") else 2), (name, proc))
            if name == "px":
                check("needs a value from outside a memory: mem at sample 0" in proc.stderr, proc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=80)
    parser.add_argument("--seed", type=int, default=1223)
    parser.add_argument("--sim", type=Path, help="replay the directed base failures with kirimasim")
    args = parser.parse_args()
    directed(args.native)
    replayed(args.native, args.sim and args.sim.resolve())
    rng, counts = random.Random(args.seed), Counter()
    for _ in range(args.count):
        generated(args.native, rng, counts)
    print(args.count, "joint k-induction designs checked", json.dumps(counts))


if __name__ == "__main__":
    main()
