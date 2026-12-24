# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Proofs of assertions that span several samples, with --k-induct and --find-invariant.

Small random machines produce the signals that random properties read. The test follows every
path of a machine, together with as many earlier samples as an attempt can last, until nothing
new appears. So it knows the first failure of each assertion or that there is none. The
properties and their rules come from properties.py.
"""
import argparse
import itertools
import random
import subprocess
import tempfile
from collections import Counter, namedtuple
from pathlib import Path

import invariants
import k_together
from properties import prop
from random_diff import check

# "s" holds q and, above it, n. "pulse" says that the reset was active for a moment since the
# sample before.
Row = namedtuple("Row", "s d r pulse")


class Machine:
    def __init__(self, rng, reset, late=False):
        self.reset, self.late = reset, late
        # A late machine first counts n up to 15. The short search does not see its failures.
        self.first, self.states = rng.randrange(4), 64 if late else 4
        # Steps often stay inside a set, so that some states are never reached.
        inside = sorted({self.first} | set(rng.sample(range(4), rng.randrange(3))))
        closed = rng.random() < 0.8
        self.next = {(q, d): rng.choice(inside) if closed and q in inside else rng.randrange(4)
                     for q in range(4) for d in range(2)}
        # x and y follow q alone in some machines. Then more properties hold.
        moore = rng.random() < 0.6
        self.out = {}
        for q in range(4):
            values = [rng.randrange(4), rng.randrange(4)]
            for d in range(2):
                self.out[q, d] = values[0 if moore else d]
        self.blocked = rng.randrange(4)
        self.values = {}

    def value(self, row):
        """What the properties read at one sample."""
        if row not in self.values:
            out = self.out[row.s % 4, row.d]
            self.values[row] = {"x": out >> 1, "y": out & 1, "row": row}
        return self.values[row]

    def rows(self, s, pulse=0):
        for d in range(2):
            for r in range(1 + self.reset):
                if (d or s % 4 != self.blocked) and (not r or s == self.first):
                    yield Row(s, d, r, pulse)

    def follow(self, row):
        """Every sample that can come next."""
        if self.late and row.s < 60:
            after = row.s + 4
        else:
            after = self.first if row.r else row.s // 4 * 4 + self.next[row.s % 4, row.d]
        yield from self.rows(after)
        if not self.reset:
            return
        if after != self.first:
            yield from (one for one in self.rows(self.first) if one.r)
        yield from (one for one in self.rows(self.first, 1) if not one.r)

    def source(self, assertions):
        steps = " ".join(f"3'd{2 * q + d}: q <= 2'd{after};" for (q, d), after in self.next.items())
        outs = " ".join(f"3'd{2 * q + d}: {{x, y}} = 2'd{out};" for (q, d), out in self.out.items())
        event, start = "posedge clk", ""
        if self.reset:
            event, start = "posedge clk or posedge r", f"if (r) q <= 2'd{self.first}; else "
        if self.late:
            start = "if (n != 15) n <= n + 1; else "
        lines = [f"module m(input logic clk, d{', r' if self.reset else ''});",
                 f"  logic [1:0] q = 2'd{self.first}; logic x, y; wire w = x;",
                 *(["  logic [3:0] n = 0;"] if self.late else []),
                 f"  always @({event}) {start}case ({{q, d}}) {steps} endcase",
                 f"  always_comb case ({{q, d}}) {outs} endcase",
                 f"  a: assume property (@(posedge clk) d || q != 2'd{self.blocked});",
                 *(f"  {label}: assert property (@(posedge clk) {goal.head}{goal.body.text});"
                   for label, goal in assertions.items()), "endmodule"]
        return "\n".join(lines)


class Goal:
    def __init__(self, rng, machine):
        self.body = prop(rng, 0, rng.choice([1, 1, 2]))
        self.cancel = rng.choice(["", "", "d"] + ["r", "r || d"] * machine.reset)
        self.head = f"disable iff ({self.cancel}) " if self.cancel else ""
        self.machine = machine
        self.alone = None if self.cancel else self.last_sample()

    def last_sample(self):
        """The values of x and y at which each attempt fails, if no earlier sample matters."""
        length = self.body.longest + 1
        ends = {}
        for h in itertools.product([{"x": x, "y": y} for x in (0, 1) for y in (0, 1)],
                                   repeat=length):
            failed = [self.body.result(h, 0, now) is False for now in range(length)]
            for now, row in enumerate(h):
                ends.setdefault((now, row["x"], row["y"]), set()).add(failed[now])
        due = {now for (now, _, _), seen in ends.items() if True in seen}
        if len(due) != 1 or any(len(ends[now, x, y]) > 1 for now, x, y in ends if now in due):
            return None
        return {(x, y) for (now, x, y), seen in ends.items() if True in seen}

    def canceled(self, rows):
        return "d" in self.cancel and any(row.d for row in rows) or "r" in self.cancel and (
            any(row.r for row in rows) or any(row.pulse for row in rows[1:]))

    def broken(self, rows, new=True, whole=True):
        """Whether an attempt has failed at the last sample, or failed there first. If the rows
        are not a whole path, an attempt can have started before them. This matters only if it
        depends on nothing before the last sample."""
        if not whole and self.alone is not None:
            last = self.machine.value(rows[-1])
            return (last["x"], last["y"]) in self.alone
        h, now = [self.machine.value(row) for row in rows], len(rows) - 1
        return any(self.body.result(h, s, now) is False and not self.canceled(rows[s:]) and not (
                   new and s < now and self.body.result(h, s, now - 1) is False)
                   for s in range(max(0, now - self.body.longest), now + 1))


def first_failures(machine, goals):
    """The first failure of each assertion, by a search of all paths without a limit."""
    length = max(goal.body.longest for goal in goals.values()) + 1
    found, seen, t = {}, set(), 0
    layer = {(row,) for row in machine.rows(machine.first)}
    while layer:
        for label in goals.keys() - found.keys():
            if any(goals[label].broken(rows) for rows in layer):
                found[label] = t
        seen |= layer
        layer = {(rows + (row,))[-length:] for rows in layer for row in machine.follow(rows[-1])}
        layer -= seen
        t += 1
    return found


def step_failures(machine, goals, history, k):
    """The assertions that can fail after K samples at which no attempt has failed.

    Each sample of these paths has a state of its own up to the first one that the failing
    attempt can read."""
    found = set()

    def extend(rows, states):
        now = len(rows) - 1
        broken = {label for label, goal in goals.items() if goal.broken(rows, whole=False)}
        if now == history + k:
            found.update(broken)
        if broken or now == history + k or len(found) == len(goals):
            return
        for row in machine.follow(rows[-1]):
            if now + 1 > k:
                extend(rows + (row,), states)
            elif row.s not in states:
                extend(rows + (row,), states | {row.s})
    for s in range(machine.states):
        for row in machine.rows(s):
            extend((row,), {s})
    return found


def path_of(machine, result):
    """The reported path, if the machine can take it."""
    pulses = {p["before_sample"] for p in result.get("reset_pulses", [])}
    rows = tuple(Row(int(f.get("n", "0") + f["q"], 2), f["d"], f.get("r", 0), int(t in pulses))
                 for t, f in enumerate(result["frames"]))
    check(rows[0] in set(machine.rows(rows[0].s)) and
          all(b in set(machine.follow(a)) for a, b in zip(rows, rows[1:])), (rows, result))
    return rows


def with_steps(args, text, machine, goals, earliest, counts, rng):
    k = rng.randint(1, 2 if machine.reset else 3)
    r, checks = k_together.run(args.native, text, k, list(goals), smt=args.smt)
    if r is None:
        check("more than 256" in checks, checks)
        return False
    due, history = r["first_sample"], r.get("step_history_samples", 0)
    longest = max(goal.body.longest for goal in goals.values())
    check(history <= due <= longest, (text, r))
    base = {label: at for label, at in earliest.items() if at < due + k}
    possible = step_failures(machine, goals, history, k)
    for label, goal in goals.items():
        got = checks[label]
        check(got["base"].get("sample") == base.get(label), (text, k, label, base, got))
        if label in base:
            rows = path_of(machine, got["base"])
            check(rows[0].s == machine.first and goal.broken(rows), (text, k, label, got))
        if got["step"]["status"] == "UNSAT":
            check(label not in possible, (text, k, label, got))
            continue
        counts["steps with a path"] += 1
        # One attempt can break several conditions of the same assertion, one after the other.
        # The checker follows each of them alone, so the attempt may have failed earlier.
        rows = path_of(machine, got["step"])
        counts["of them with an earlier failure"] += label not in possible
        check(len(rows) == history + k + 1 and len({row.s for row in rows[:k + 1]}) == k + 1 and
              goal.broken(rows, new=False, whole=False) and
              not any(one.broken(rows[:t + 1], whole=False) for one in goals.values()
                      for t in range(history, history + k)), (text, k, label, got))
    stuck = any(got["step"]["status"] == "SAT" for got in checks.values())
    status = "BASE_FAILED" if base else "STEP_SAT" if stuck else "ALL_UNSAT"
    check(r["status"] == status and (status != "ALL_UNSAT" or not earliest), (text, k, r, earliest))
    counts[status] += 1
    counts[f"ALL_UNSAT with {history} samples of history"] += status == "ALL_UNSAT"
    return True


def with_invariant(args, text, machine, goals, earliest, counts):
    r = invariants.run(args, text, list(goals))
    if isinstance(r, str):
        check("more than 256" in r, r)
        return
    counts[r["status"]] += 1
    if earliest:
        counts["of them after sample 8"] += min(earliest.values()) > 8
        found = invariants.failures(r)
        check(r["status"] == "FAILED" and min(earliest.values()) in found.values() and
              all(earliest[label] == at for label, at in found.items()), (text, r, earliest))
        for target in r["targets"]:
            if target["checks"]["base"]["status"] == "SAT":
                rows = path_of(machine, target["checks"]["base"])
                check(rows[0].s == machine.first and goals[target["id"]].broken(rows), (text, r))
        return
    check(r["status"] == "INVARIANT_FOUND", (text, r))
    clauses = r["invariant"]
    counts["invariants with clauses"] += bool(clauses)
    inside = {s for s in range(machine.states) if invariants.holds(
        clauses, invariants.register("q", s % 4, 2) | invariants.register("n", s // 4, 4))}
    check(machine.first in inside, (text, clauses))
    longest = max(goal.body.longest for goal in goals.values())

    def extend(rows):
        for goal in goals.values():
            now = len(rows) - 1
            h = [machine.value(row) for row in rows]
            check(goal.body.result(h, 0, now) is not False or goal.canceled(rows),
                  (text, clauses, rows))
        for row in machine.follow(rows[-1]):
            check(len(rows) > 1 or row.s in inside, (text, clauses, rows, row))
            if len(rows) <= longest:
                extend(rows + (row,))
    for s in inside:
        for row in machine.rows(s):
            extend((row,))


def generated(args, rng, counts):
    reset = rng.random() < 0.3
    limit = 2 if reset else 3
    late = not reset and rng.random() < 0.4
    # Most random properties fail soon. Draw again to see more of those that hold, or that
    # fail late.
    for _ in range(rng.choice([1, 12, 12])):
        machine = Machine(rng, reset, late)
        goals = {}
        for i in range(rng.choice([1, 1, 2])):
            goal = Goal(rng, machine)
            while not 1 <= goal.body.longest <= limit:
                goal = Goal(rng, machine)
            goals[f"p{i}"] = goal
        earliest = first_failures(machine, goals)
        if min(earliest.values(), default=99) > (8 if late else 98):
            break
    text = machine.source(goals)
    if with_steps(args, text, machine, goals, earliest, counts, rng):
        with_invariant(args, text, machine, goals, earliest, counts)


def proofs(args, text, labels, k=None):
    """The report of one proof."""
    if k:
        r, rest = k_together.run(args.native, text, k, labels, smt=args.smt)
        return rest if r is None else r
    return invariants.run(args, text, labels)


def directed(args):
    # A shift register shows its input three samples later. No other fact is necessary.
    delay = """module m(input logic clk, input logic [7:0] d);
      logic [7:0] a, b, c;
      always_ff @(posedge clk) begin a <= d; b <= a; c <= b; end
      p: assert property (@(posedge clk) 1 |-> ##3 c == $past(d, 3));
      s: assert property (@(posedge clk) d == 8'd7 |-> ##3 c == 8'd7);
      t: assert property (@(posedge clk) (d == 8'd7)[*3] ##1 1 |-> a == c && b == 8'd7);
      f: assert property (@(posedge clk) d == 8'd7 |-> ##2 c == 8'd7);
    endmodule"""
    for labels in (["p"], ["s"], ["t"], ["p", "s", "t"]):
        r = proofs(args, delay, labels, 1)
        check((r["status"], r["first_sample"], r["step_history_samples"]) == ("ALL_UNSAT", 3, 3), r)
        check(proofs(args, delay, labels)["status"] == "INVARIANT_FOUND", labels)
    check(proofs(args, delay, ["f"], 1)["status"] == "BASE_FAILED", "f")
    check(proofs(args, delay, ["p", "f"])["status"] == "FAILED", "f")

    # The answer comes after one to three samples. The proof needs the range of the counter.
    server = """module m(input logic clk, rst, req);
      logic busy; logic [2:0] n;
      wire ack = busy && n == 0;
      always_ff @(posedge clk or posedge rst)
        if (rst) begin busy <= 0; n <= 0; end
        else if (!busy) begin busy <= req; n <= 3'(req ? LAST : 0); end
        else if (n == 0) busy <= 0;
        else n <= n - 1;
      p: assert property (@(posedge clk) disable iff (rst) req && !busy |-> ##[1:3] ack);
      u: assert property (@(posedge clk) disable iff (rst) busy |-> busy until_with ack);
      h: assert property (@(posedge clk) disable iff (rst) busy && !ack |=> busy);
    endmodule"""
    good, bad = server.replace("LAST", "2"), server.replace("LAST", "3")
    check(proofs(args, good, ["p"])["status"] == "INVARIANT_FOUND", good)
    check(proofs(args, good, ["p"], 1)["status"] == "ALL_UNSAT", good)
    check(proofs(args, good, ["p", "h"], 2)["status"] == "ALL_UNSAT", good)
    check(proofs(args, bad, ["p"], 1)["status"] == "BASE_FAILED", bad)
    check(proofs(args, bad, ["p"])["status"] == "FAILED", bad)
    check("upper bound" in proofs(args, good, ["u"]), good)

    # The failure needs a state that the machine reaches late, and an attempt longer than the
    # first bounded search.
    late = """module m(input logic clk, x);
      logic [4:0] n = 0;
      always_ff @(posedge clk) if (n != 5'd20) n <= n + 1;
      p: assert property (@(posedge clk) x |-> ##[1:10] n != 5'dLIMIT || x);
      q: assert property (@(posedge clk) n == 5'd3 |-> ##10 n == 5'd13);
    endmodule"""
    r = proofs(args, late.replace("LIMIT", "21"), ["p", "q"])
    check(r["status"] == "INVARIANT_FOUND" and r["depth"] == 11, r)
    r = proofs(args, late.replace("##[1:10] n != 5'dLIMIT || x", "##10 n != 5'd17"), ["p", "q"])
    check(r["status"] == "FAILED" and invariants.failures(r) == {"p": 17}, r)

    # Checks at several samples, of which the first can fail before the last is due.
    several = """module m(input logic clk, x);
      logic [2:0] n = 0;
      always_ff @(posedge clk) n <= n == 5 ? 0 : n + 1;
      p: assert property (@(posedge clk) n == 2 |=> n == 3 ##1 n == 4 ##1 n == 5 ##1 n == 0);
      q: assert property (@(posedge clk) n == 2 |=> n == 3 ##1 n == 5 ##1 n == 5);
      s: assert property (@(posedge clk) n == 6 |-> n == 6 ##1 n == 7 ##1 n == 0 ##1 n == 1);
      t: assert property (@(posedge clk) n == 6 |-> n == 6 ##1 n == 7 ##1 n == 1);
    endmodule"""
    r = proofs(args, several, ["p", "s"], 1)
    check(r["status"] == "ALL_UNSAT" and r["first_sample"] == 4, r)
    # K = 1 looks at samples 0 to 3.
    check(proofs(args, several, ["q"], 1)["status"] == "STEP_SAT", several)
    r = proofs(args, several, ["q"], 2)
    check(r["status"] == "BASE_FAILED" and r["checks"]["base"]["sample"] == 4, r)
    # Nothing leads to 6. The step sees that, because it looks one sample further back than the
    # failing attempt.
    check(proofs(args, several, ["t"], 1)["status"] == "ALL_UNSAT", several)
    r = proofs(args, several, ["t"])
    check(r["status"] == "INVARIANT_FOUND" and r["invariant"], r)

    # Each assertion fails at sample 12 in a way of its own: in the second of two checks at one
    # sample, after a longer antecedent, on a path that the assumption ends one sample later,
    # and only for the longer of two antecedents.
    ways = """module m(input logic clk, x, y);
      logic [3:0] n = 0; logic dead = 0;
      wire end_ = n == 12;
      always_ff @(posedge clk) begin
        if (!end_) n <= n + 1; else dead <= dead || y;
      end
      a: assume property (@(posedge clk) !dead);
      p: assert property (@(posedge clk) (x |=> n != 0) and (y |=> !end_ || x));
      q: assert property (@(posedge clk) x |-> ##1 1 ##0 (n != 0 ##1 1) ##0 !(end_ && y));
      r: assert property (@(posedge clk) x ##1 y |-> ##1 !end_ || x);
      s: assert property (@(posedge clk) x |-> n < 13 ##1 (!end_ || !y) ##1 1 ##1 n != 15);
      t: assert property (@(posedge clk) (1 |-> n != 13) and (x ##2 1 |-> !end_ || y));
      u: assert property (@(posedge clk) (n == 13) or (x ##2 y) |-> !end_ || x);
    endmodule"""
    for label in "pqrstu":
        r = proofs(args, ways, [label])
        found = invariants.failures(r)
        check(r["status"] == "FAILED" and found == {label: 12}, (label, r))

    # Only an assertion with one check that is always due can forget the samples before it.
    shapes = """module m(input logic clk, x);
      logic q = 0, r = 0, start = 1;
      always_ff @(posedge clk) begin q <= q || r; r <= q; start <= 0; end
      p: assert property (@(posedge clk) 1 ##1 x |-> !q);
      q1: assert property (@(posedge clk) 1 |=> !q ##1 !r);
      q2: assert property (@(posedge clk) (1 |=> !q) and (x |=> !r));
      q3: assert property (@(posedge clk) 1 ##2 1 |-> !q);
      q4: assert property (@(posedge clk) 1 ##1 0 |-> q);
      q5: assert property (@(posedge clk) start |=> !start);
      q6: assert property (@(posedge clk) (0 or (x ##2 1)) |-> !q);
    endmodule"""
    for label, history, status in (("p", 1, "STEP_SAT"), ("q1", 2, "ALL_UNSAT"),
                                   ("q2", 1, "ALL_UNSAT"), ("q3", 0, "STEP_SAT"),
                                   ("q4", 1, "ALL_UNSAT"), ("q5", 1, "ALL_UNSAT"),
                                   ("q6", 2, "STEP_SAT")):
        r = proofs(args, shapes, [label], 1)
        check((r["status"], r.get("step_history_samples", 0)) == (status, history), (label, r))
        check(proofs(args, shapes, [label])["status"] == "INVARIANT_FOUND", label)


def rejected(args):
    text = """module m(input logic clk, a, b);
      logic q = 0; always_ff @(posedge clk) q <= a;
      u: assert property (@(posedge clk) a |-> b until q);
      p: assert property (@(posedge clk) a |-> ##2 $past(q));
    endmodule"""
    for options in (["--k-induct", "u", "m", "1"], ["--find-invariant", "u", "m"]):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "design.sv"
            source.write_text(text)
            r = subprocess.run([args.native, *options, source, Path(tmp) / "out"],
                               capture_output=True, text=True, timeout=60)
            check(r.returncode == 2 and "a proof requires assertions with an upper bound" in
                  r.stderr, r)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=80)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--smt", type=Path, help="another solver to repeat each query")
    args = parser.parse_args()
    args.native, args.sim = args.native.resolve(), None
    rng, counts = random.Random(args.seed), Counter()
    directed(args)
    rejected(args)
    for _ in range(args.count):
        generated(args, rng, counts)
    print(f"{args.count} machines with longer assertions checked: "
          + ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
