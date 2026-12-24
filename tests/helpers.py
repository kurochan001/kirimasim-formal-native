# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Proofs with assumptions over several samples and with assertions without an upper bound.

The checker adds registers that remember what an attempt has seen. The test knows nothing about
them. It turns each property into what is still required of the samples to come, follows every
legal path of a small random machine until nothing new appears, and compares the verdicts. Then
it runs the reported registers beside the machine and evaluates the invariant on every path.
"""
import argparse
import copy
import itertools
import random
import re
import subprocess
import tempfile
from collections import Counter, namedtuple
from pathlib import Path

import invariants
import k_together
from antecedents import run_case
from operators import Expressions, value
from random_diff import check

ATOMS = {"x": lambda v: v["x"], "!x": lambda v: not v["x"], "y": lambda v: v["y"],
         "!y": lambda v: not v["y"], "d": lambda v: v["d"], "!d": lambda v: not v["d"],
         "(x || y)": lambda v: v["x"] or v["y"], "(x != d)": lambda v: v["x"] != v["d"],
         "1'b1": lambda v: True,
         **{f"(q == 2'd{n})": lambda v, n=n: v["q"] == n for n in range(4)},
         **{f"(q != 2'd{n})": lambda v, n=n: v["q"] != n for n in range(4)}}
CANCEL = {"": lambda v: False, "d": lambda v: v["d"], "!d": lambda v: not v["d"],
          "r": lambda v: v["r"], "r || d": lambda v: v["r"] or v["d"],
          "q == 2'd1": lambda v: v["q"] == 1}
# "s" holds q and, above it, n. The inputs that had a pulse since the sample before are in
# "pulses".
Row = namedtuple("Row", "s d r pulses")


# What is required from one sample on. True and False are requirements as well.
def every(parts):
    parts = frozenset(p for p in parts if p is not True)
    return False if False in parts else True if not parts else \
        next(iter(parts)) if len(parts) == 1 else ("every", parts)


def some(parts):
    parts = frozenset(p for p in parts if p is not False)
    return True if True in parts else False if not parts else \
        next(iter(parts)) if len(parts) == 1 else ("some", parts)


def later(f, n=1):
    for _ in range(n):
        f = ("later", f)
    return f


def rest(f, v):
    """What is required from the next sample on, after a sample with the values v."""
    if isinstance(f, bool):
        return f
    kind, *args = f
    if kind == "now":
        return bool(ATOMS[args[0]](v))
    if kind == "never":
        return not ATOMS[args[0]](v)
    if kind == "if":
        return rest(args[1], v) if ATOMS[args[0]](v) else True
    if kind == "later":
        return args[0]
    if kind == "every":
        return every(rest(p, v) for p in args[0])
    if kind == "some":
        return some(rest(p, v) for p in args[0])
    if kind == "until":
        return some([rest(args[1], v), every([rest(args[0], v), f])])
    if kind == "always":
        return every([rest(args[0], v), f])
    if kind == "while":
        # One more repetition of the condition, and what follows it.
        return every([args[1], f]) if ATOMS[args[0]](v) else True
    raise ValueError(f)


def consequent(rng, unbounded):
    a, b, c = (rng.choice(list(ATOMS)) for _ in range(3))
    now, then = ("now", a), ("now", b)
    if unbounded:
        return rng.choice([
            (f"{a} until {b}", ("until", now, then)),
            (f"{a} until_with {b}", ("until", now, every([now, then]))),
            (f"always {a}", ("always", now)),
            (f"({a} until {b}) or {c}", some([("until", now, then), ("now", c)])),
            (f"({a} until {b}) and nexttime {c}", every([("until", now, then), later(("now", c))])),
            (f"not ({a} ##[1:$] {b})", ("if", a, later(("always", ("never", b)))))])
    return rng.choice([
        (a, now), (a, now), (f"##1 {a}", later(now)), (f"##2 {a}", later(now, 2)),
        (f"{a} ##1 {b}", every([now, later(then)])),
        (f"##[0:1] {a}", some([now, later(now)])),
        (f"##[1:2] {a}", some([later(now), later(now, 2)])),
        (f"{a} or nexttime {b}", some([now, later(then)])),
        (f"not ({a} ##1 {b})", ("if", a, later(("never", b))))])


class Prop:
    def __init__(self, rng, unbounded, cancels):
        a, b, c = (rng.choice(list(ATOMS)) for _ in range(3))
        place = rng.randrange(2) if unbounded else 0
        head, wrap = rng.choice([
            [(a, lambda f: ("if", a, f)), (a, lambda f: ("if", a, f)),
             (f"{a} ##1 {b}", lambda f: ("if", a, later(("if", b, f)))),
             (f"{a} ##[1:2] {b}", lambda f: ("if", a, later(every([("if", b, f),
                                                                  later(("if", b, f))]))))],
            [(f"{a} ##[1:$] {b}", lambda f: ("if", a, later(("always", ("if", b, f))))),
             (f"{a} ##1 {b}[*1:$] ##1 {c}",
              lambda f: ("if", a, later(("while", b, ("if", c, f)))))]][place])
        body, self.start = consequent(rng, unbounded and not place)
        arrow = rng.choice(["|->", "|=>"])
        if rng.random() < 0.15:
            # The value of a register from the sample before.
            arrow, body = "|=>", rng.choice(["$stable(q)", "q == $past(q)"])
            self.start = wrap(every(("if", f"(q == 2'd{n})", later(("now", f"(q == 2'd{n})")))
                                    for n in range(4)))
        else:
            self.start = wrap(later(self.start) if arrow == "|=>" else self.start)
        self.body = f"{head} {arrow} {body}"
        self.cancel = rng.choice(cancels)

    @property
    def text(self):
        condition = f"disable iff ({self.cancel}) " if self.cancel else ""
        return f"@(posedge clk) {condition}{self.body}"

    @property
    def reads(self):
        return {name for name in "dr" if name in re.findall(r"\w+", self.cancel)}

    def canceled(self, cancel):
        """The same property with another condition."""
        other = copy.copy(self)
        other.cancel = cancel
        return other


class Machine:
    def __init__(self, rng):
        self.first = rng.randrange(4)
        # The reset r acts on the register, or only on the properties.
        self.asynchronous = rng.random() < 0.3
        inside = sorted({self.first} | set(rng.sample(range(4), rng.randrange(4))))
        self.next = {(q, d): rng.choice(inside) if rng.random() < 0.8 else rng.randrange(4)
                     for q in range(4) for d in range(2)}
        moore = rng.random() < 0.6
        self.out = {}
        for q in range(4):
            values = [rng.randrange(4), rng.randrange(4)]
            for d in range(2):
                self.out[q, d] = values[0 if moore else d]
        self.blocked = rng.randrange(4)
        # In a late machine q waits until n is 9. The first bounded search sees nothing of that.
        self.last = 9 if rng.random() < 0.3 else 0
        cancels = ["", "", "", "d", "!d", "r", "r", "r || d"]
        cancels += [] if self.asynchronous else ["q == 2'd1"]
        kind = rng.choice(["assume", "assume", "assert", "both"])
        self.assumed = [Prop(rng, rng.random() < 0.4, cancels)
                        for _ in range(rng.choice([1, 1, 2]) if kind != "assert" else 0)]
        self.goals = [Prop(rng, kind != "assume" and (i == 0 or rng.random() < 0.5), cancels)
                      for i in range(rng.choice([1, 1, 2]))]
        if self.assumed and rng.random() < 0.6:
            # What is assumed also holds, unless something cancels only the assumption.
            p = rng.choice(self.assumed)
            self.goals[0] = p.canceled(rng.choice([p.cancel, *cancels]))
        self.pulsing = {"r"} if self.asynchronous else set()
        # A pulse can release the environment from an assumption that lasts.
        for p in self.assumed:
            self.pulsing |= p.reads if self.lasts(p) else set()
        self.known = {}

    @staticmethod
    def lasts(p):
        """Whether the checks of the property depend on more than one sample."""
        return re.search(r"##[1-9\[]|\|=>|until|always|nexttime", p.text) is not None

    def values(self, row, flip=None):
        q = row.s % 4
        out = self.out[q, row.d]
        v = {"q": q, "x": out >> 1, "y": out & 1, "d": row.d, "r": row.r, "n": row.s // 4}
        return v | {flip: 1 - v[flip]} if flip else v

    def rows(self, s, pulses=frozenset()):
        for d, r in itertools.product((0, 1), (0, 1)):
            if d or s % 4 != self.blocked:
                yield Row(s, d, r, pulses)

    def edge(self, row):
        """What the clock edge alone assigns."""
        q, n = row.s % 4, row.s // 4
        return (self.next[q, row.d], n) if n == self.last else (q, (n + 1) % 16)

    def follow(self, row):
        """Every sample that can come next, whatever the assumptions over several samples say."""
        after, n = self.edge(row)
        for size in range(len(self.pulsing) + 1):
            for pulses in map(frozenset, itertools.combinations(sorted(self.pulsing), size)):
                for r in (0, 1):
                    q = self.first if self.asynchronous and (r or "r" in pulses or row.r) else after
                    yield from (one for one in self.rows(q + 4 * n, pulses) if one.r == r)

    def advance(self, p, open_, row):
        """The attempts that are still open after this sample, and whether one has failed."""
        condition = CANCEL[p.cancel]
        if "q" in p.cancel:
            # An attempt starts and ends after the edge, when the register has its next value.
            if condition({"q": self.edge(row)[0]}):
                return frozenset(), False
            open_ = frozenset() if condition(self.values(row)) else open_
        elif condition(self.values(row)):
            return frozenset(), False
        if any(condition(self.values(row, name)) for name in row.pulses):
            open_ = frozenset()
        after = {rest(f, self.values(row)) for f in open_ | {p.start}}
        return frozenset(after - {True, False}), False in after

    def step(self, row, node=None):
        """The next node of the search, if the sample is legal. A node has the sample and the
        open attempts of each property. The labels of failing assertions come with it."""
        props = [*self.assumed, *self.goals]
        before = node[1] if node else (frozenset(),) * len(props)
        steps = [self.advance(p, attempts, row) for p, attempts in zip(props, before)]
        if any(failed for _, failed in steps[:len(self.assumed)]):
            return None
        return ((row, tuple(attempts for attempts, _ in steps)),
                {f"p{i}" for i, (_, failed) in enumerate(steps[len(self.assumed):]) if failed})

    def successors(self, node):
        """The legal samples after a node, or those at the start."""
        if node not in self.known:
            rows = self.follow(node[0]) if node else self.rows(self.first)
            steps = [self.step(row, node) for row in rows]
            self.known[node] = [step for step in steps if step]
        return self.known[node]

    def explore(self):
        """The first failure of each assertion, and the first sample that no legal path has."""
        found, seen, t, layer = {}, set(), 0, {None}
        while layer:
            steps = [step for node in layer for step in self.successors(node)]
            for label in set().union(*(labels for _, labels in steps)):
                found.setdefault(label, t)
            seen |= layer
            layer = {node for node, _ in steps} - seen
            t += 1
            if len(seen) > 9000:
                return None
        # Remove nodes without a successor until only those on endless paths are left.
        alive = set(seen)
        while dead := {n for n in alive if not any(m in alive for m, _ in self.successors(n))}:
            alive -= dead
        end = None
        if None not in alive:
            layer, end = {None}, 0
            while layer := {node for one in layer for node, _ in self.successors(one)}:
                end += 1
        return found, end

    def changed(self, **parts):
        """What the search finds if something about the machine is different."""
        other = copy.copy(self)
        other.__dict__ |= parts | {"known": {}}
        return other.explore()

    def matters(self):
        """Whether the proof needs the assumptions, or else some attempt that lasts."""
        if self.assumed:
            answer = self.changed(assumed=[])
            return bool(answer and answer[0])
        return any(attempts for node in self.known if node for attempts in node[1])

    def source(self):
        steps = " ".join(f"3'd{2 * q + d}: q <= 2'd{after};" for (q, d), after in self.next.items())
        outs = " ".join(f"3'd{2 * q + d}: {{x, y}} = 2'd{out};" for (q, d), out in self.out.items())
        event = "posedge clk or posedge r" if self.asynchronous else "posedge clk"
        start = f"if (r) q <= 2'd{self.first}; else " if self.asynchronous else ""
        start += f"if (n == {self.last}) " if self.last else ""
        return "\n".join([
            "module m(input logic clk, d, r);", f"  logic [1:0] q = 2'd{self.first}; logic x, y;",
            *([f"  logic [3:0] n = 0; always_ff @(posedge clk) if (n != {self.last}) n <= n + 1;"]
              if self.last else []),
            f"  always_ff @({event}) {start}case ({{q, d}}) {steps} endcase",
            f"  always_comb case ({{q, d}}) {outs} endcase",
            f"  a: assume property (@(posedge clk) d || q != 2'd{self.blocked});",
            *(f"  e{i}: assume property ({p.text});" for i, p in enumerate(self.assumed)),
            *(f"  p{i}: assert property ({p.text});" for i, p in enumerate(self.goals)),
            "endmodule"])


class Negation:
    """The operator ! for a text that Python evaluates."""
    def __matmul__(self, other):
        return int(not other) if not isinstance(other, Negation) else Twice()


class Twice(Negation):
    def __matmul__(self, other):
        return int(bool(other)) if not isinstance(other, Negation) else Negation()


def evaluate(text, values):
    for old, new in ((r"\d+'[db](\d+)", r"\1"), (r"(\d+)'\(", r"cut(\1, "), (r"&&", " and "),
                     (r"\|\|", " or "), (r"!(?!=)", " NOT @ "),
                     (r"\b([A-Za-z]\w*)\[(\d+)\]", r"(\1 >> \2 & 1)")):
        text = re.sub(old, new, text)
    names = {"cut": lambda width, value: value % 2 ** width, "NOT": Negation()}
    return int(eval(text, {"__builtins__": {}}, names | values))


class Helpers:
    """The reported registers beside the machine."""
    def __init__(self, machine, report):
        self.machine, self.all = machine, report.get("helpers", [])
        self.complete = all("next" in h for h in self.all)
        check(self.complete or any("q ==" in p.cancel for p in machine.assumed + machine.goals),
              report)
        self.memo = {}

    def after(self, state, row, following):
        """The values at a sample from those at the one before."""
        key = (state, row, following)
        if key not in self.memo:
            values = self.machine.values(row) | dict(zip((h["name"] for h in self.all), state))
            new = []
            for h in self.all:
                reset = "reset" in h and any(
                    evaluate(h["reset"], self.machine.values(following, flip))
                    for flip in (None, *following.pulses))
                new.append(0 if reset else evaluate(h["next"], values))
                check(new[-1] < 2 ** h["width"], (h, new))
            self.memo[key] = tuple(new)
        return self.memo[key]

    def holds(self, clauses, state, row):
        values = invariants.register("q", row.s % 4, 2) | invariants.register("n", row.s // 4, 4)
        for h, value in zip(self.all, state):
            values |= invariants.register(h["name"], value, h["width"])
            if h["width"] == 1:
                values[h["name"]] = value
        return invariants.holds(clauses, values)


def rows_of(result):
    pulses = {}
    for p in result.get("reset_pulses", []):
        pulses.setdefault(p["before_sample"], set()).add(p["input"])
    return [Row(int(f.get("n", "0") + f["q"], 2), f["d"], f["r"], frozenset(pulses.get(t, ())))
            for t, f in enumerate(result["frames"])]


def shown(machine, result, label):
    """Follow a reported failure from the start. It shows only signals of the design."""
    names = {"d", "r", "q"} | ({"n"} if machine.last else set())
    check(all(frame.keys() == names for frame in result["frames"]), result)
    node, labels = None, set()
    for row in rows_of(result):
        steps = {step[0]: step[1] for step in machine.successors(node) if step[0][0] == row}
        check(len(steps) == 1, (machine.source(), result, row))
        (node, labels), = steps.items()
    check(label in labels, (machine.source(), result, label))


def step_path(machine, r, result):
    """A path of a step starts anywhere, but each attempt in it must respect the assumptions."""
    rows, helpers = rows_of(result), Helpers(machine, r)
    for a, b in zip(rows, rows[1:]):
        check(b in set(machine.follow(a)), (machine.source(), result))
    for p in machine.assumed:
        open_ = frozenset()
        for row in rows:
            open_, failed = machine.advance(p, open_, row)
            check(not failed, (machine.source(), result, p.text))
    if helpers.complete:
        states = [tuple(int(str(f[h["name"]]), 2) for h in helpers.all) for f in result["frames"]]
        for t in range(1, len(rows)):
            check(states[t] == helpers.after(states[t - 1], rows[t - 1], rows[t]),
                  (machine.source(), result, states, t))


def with_steps(args, rng, machine, found, end, counts):
    text, k = machine.source(), rng.randint(1, 4)
    labels = [f"p{i}" for i in range(len(machine.goals))]
    r, checks = k_together.run(args.native, text, k, labels, smt=args.smt)
    check(r, checks)
    depth, status = r["first_sample"] + k, r["status"]
    base = {label: at for label, at in found.items() if at < depth}
    if end is not None and end < depth:
        check(status == "INCONSISTENT" and r["first_illegal"] == end, (text, end, r))
    else:
        check({label: got["base"]["sample"] for label, got in checks.items()
               if got["base"]["status"] == "SAT"} == base, (text, base, r))
        check((status == "BASE_FAILED") == bool(base) and (status != "ALL_UNSAT" or not found),
              (text, found, r))
        check(status != "INCONSISTENT" if end is None else status != "ALL_UNSAT", (text, end, r))
    counts["K " + status] += 1
    for label, got in checks.items():
        if got["base"]["status"] == "SAT":
            shown(machine, got["base"], label)
        if got.get("step", {}).get("status") == "SAT":
            step_path(machine, r, got["step"])
            counts["steps with a path"] += 1


def with_invariant(args, machine, found, end, counts):
    text = machine.source()
    r = invariants.run(args, text, [f"p{i}" for i in range(len(machine.goals))])
    check(isinstance(r, dict), (text, r))
    status = r["status"]
    counts[status] += 1
    if end is not None:
        check(status in ("INCONSISTENT", "FAILED") and (status == "INCONSISTENT" or found),
              (text, end, found, r))
        return
    check(status == ("FAILED" if found else "INVARIANT_FOUND"), (text, found, r))
    if found:
        seen = invariants.failures(r)
        counts["failures after sample 8"] += min(found.values()) > 8
        check(min(found.values()) in seen.values() and
              all(found[label] == at for label, at in seen.items()), (text, r, found))
        for target in r["targets"]:
            if (base := target["checks"]["base"])["status"] == "SAT":
                shown(machine, base, target["id"])
                counts["witnesses with a pulse"] += bool(base.get("reset_pulses"))
        return
    counts["late machines with a proof"] += bool(machine.last)
    counts["with helpers"] += bool(r.get("helpers"))
    helpers = Helpers(machine, r)
    if not helpers.complete:
        counts["with a helper without a text"] += 1
        return
    names = {h["name"] for h in helpers.all}
    counts["invariants that read a helper"] += bool(names & set(
        re.findall(r"\w+", " ".join(r["invariant"]))))
    layer = {(node, (0,) * len(names)) for node, _ in machine.successors(None)}
    seen = set()
    while layer:
        for node, state in layer:
            check(helpers.holds(r["invariant"], state, node[0]), (text, r, node, state))
        seen |= layer
        layer = {(after, helpers.after(state, node[0], after[0]))
                 for node, state in layer for after, _ in machine.successors(node)} - seen


def generated(args, rng, counts):
    # Most random properties fail soon. Draw again to see more of those that hold, that fail
    # late, or that only a pulse can break.
    wanted = rng.choice(["any", "proof", "proof", "proof", "pulse", "late"])
    for _ in range(1 if wanted == "any" else 40):
        machine = Machine(rng)
        if not any(map(machine.lasts, machine.assumed + machine.goals)):
            continue
        answer = machine.explore()
        if not answer or answer[1] is not None:
            continue
        if wanted == "proof" and not answer[0] and machine.matters():
            counts["proofs that need an assumption"] += bool(machine.assumed)
            break
        if wanted == "late" and min(answer[0].values(), default=0) > 8:
            break
        if wanted == "pulse" and answer[0] and machine.pulsing:
            calm = machine.changed(pulsing=set())
            if calm and calm[1] is None and calm[0] != answer[0]:
                break
    if not any(map(machine.lasts, machine.assumed + machine.goals)) or not answer:
        counts["skipped"] += 1
        return
    with_steps(args, rng, machine, *answer, counts)
    with_invariant(args, machine, *answer, counts)


HANDSHAKE = """module m(input logic clk, rst, req, input logic [3:0] data);
  logic [1:0] n = 0; logic [3:0] held = 0; logic busy = 0;
  wire ack = req && n == 3;
  always_ff @(posedge clk or posedge rst)
    if (rst) begin n <= 0; busy <= 0; held <= 0; end
    else begin n <= req && !ack ? n + 1 : 0; busy <= req && !ack; held <= data; end
  default clocking @(posedge clk); endclocking
  default disable iff (rst);
  RULE
  p: assert property (n != 0 |-> req);
  s: assert property (busy |-> held == data);
  u: assert property (req && !ack |-> req until_with ack);
  w: assert property (!req ##1 req |-> ##[1:3] ack);
endmodule"""


def directed(args):
    # A request stays until its answer. The rule can be written with and without an upper bound.
    def status(text, labels, k=None):
        if k:
            return k_together.run(args.native, text, k, labels, smt=args.smt)[0]["status"]
        return invariants.run(args, text, labels)["status"]

    for rule, needed in (("req && !ack |=> req && $stable(data)", "psuw"),
                         ("req |-> (!ack |=> $stable(data)) and (req until_with ack)", "psuw"),
                         ("req |-> req until_with ack", "puw"), ("1'b1", "")):
        text = HANDSHAKE.replace("RULE", f"hold: assume property ({rule});")
        for label in "psuw":
            check(status(text, [label]) == ("INVARIANT_FOUND" if label in needed else "FAILED"),
                  (text, label))
            check((status(text, [label], 1) == "ALL_UNSAT") == (label in needed), (text, label))
        if needed:
            check(status(text, list(needed)) == "INVARIANT_FOUND", text)
    # Without the reset the rule lasts longer, and the reset of the design breaks it.
    text = HANDSHAKE.replace("RULE", "hold: assume property (disable iff (1'b0) req |=> req);")
    check(status(text, ["p"]) == "INVARIANT_FOUND" and status(text, ["s"]) == "FAILED", text)

    # The assumptions contradict each other at sample 20, unless a pulse of off comes first.
    late = """module m(input logic clk, off, x);
      logic [1:0] q = 0; always_ff @(posedge clk) q <= q == 2 ? 0 : q + 1;
      a: assume property (@(posedge clk) x);
      b: assume property (@(posedge clk) DISABLE x |-> ##20 !x);
      p: assert property (@(posedge clk) q != 3);
    endmodule"""
    for cancel, found in (("", "INCONSISTENT"), ("disable iff (off)", "INVARIANT_FOUND"),
                          ("disable iff (q == 3)", "INCONSISTENT"),
                          ("disable iff (q == 2)", "INVARIANT_FOUND")):
        text = late.replace("DISABLE", cancel)
        r = invariants.run(args, text, ["p"])
        check(r["status"] == found and r.get("first_illegal", 20) == 20, (text, r))
        check(status(text, ["p"], 1) == found.replace("INVARIANT_FOUND", "ALL_UNSAT"), text)

    # Only a pulse of an input in the condition releases these requests, and only after the
    # first bounded search. Without it the proof would succeed.
    release = """module m(input logic clk, r, d, x);
      logic [3:0] n = 0; always_ff @(posedge clk) if (n != 12) n <= n + 1;
      wire off = r || !d;
      e: assume property (@(posedge clk) disable iff (COND) RULE);
      p: assert property (@(posedge clk) x && !(COND) ##1 !x && !(COND) |-> n != 12);
    endmodule"""
    for rule in ("x |=> x", "x |-> always x", "x |=> $stable(x)"):
        for cancel, reset in (("r", "r"), ("!d", "!d"), ("r || d", "r || d"),
                              ("r | ~d", "r || !d"), ("!(!r && d)", "r || !d"),
                              ("off", "r || !d"), ("d == 0 || r == 1", "!d || r")):
            names = [level.strip("!") for level in reset.split(" || ")]
            text = release.replace("COND", cancel).replace("RULE", rule)
            r, _ = k_together.run(args.native, text, 2, ["p"])
            check(r["status"] == "STEP_SAT" and
                  {h.get("reset") for h in r["helpers"]} - {None} == {reset}, (text, r))
            r = invariants.run(args, text, ["p"])
            pulses = r["targets"][0]["checks"]["base"].get("reset_pulses", [])
            check(invariants.failures(r) == {"p": 12} and len(pulses) == 1 and
                  pulses[0]["input"] in names, (text, r))
            # Leave out one of the inputs. The pulse of the other one is still possible.
            for name in names if len(names) == 2 else []:
                quiet = text.replace("endmodule", f"f{name}: assume property (@(posedge clk) "
                                     f"disable iff (1'b0) {name} == {name}); endmodule")
                check(invariants.failures(invariants.run(args, quiet, ["p"])) == {"p": 12}, quiet)
            both = text.replace("p: assert property (@(posedge clk) x",
                                f"p: assert property (@(posedge clk) disable iff ({cancel}) x")
            check(status(both, ["p"]) == "INVARIANT_FOUND" and
                  status(both, ["p"], 1) == "ALL_UNSAT", both)

    # A register with a reset can release an assumption between two samples and be 0 after the
    # next edge.
    text = """module m(input logic clk, rst, x);
      logic [3:0] n = 0; logic e = 0;
      always_ff @(posedge clk) if (n != 12) n <= n + 1;
      always_ff @(posedge clk or posedge rst) if (rst) e <= 1; else e <= 0;
      e1: assume property (@(posedge clk) disable iff (e) x |=> x);
      p: assert property (@(posedge clk) x ##1 !x |-> n != 12 || e);
      q: assert property (@(posedge clk) disable iff (e) x |-> always x);
    endmodule"""
    check(status(text, ["p"]) == status(text, ["q"]) == "INVARIANT_FOUND", text)
    text = text.replace(" || e)", ")")
    check(invariants.failures(invariants.run(args, text, ["p"])) == {"p": 12}, text)

    # At a clock edge a register can take a value that another reset takes back at once. That
    # also releases the assumption.
    text = """module m(input logic clk, up, x);
      logic [3:0] n = 0; logic e = 0, f = 0;
      always_ff @(posedge clk) begin f <= up; if (n != 12) n <= n + 1; end
      always_ff @(posedge clk or posedge f) if (f) e <= 0; else e <= up;
      a: assume property (@(posedge clk) disable iff (e) x |=> x);
      p: assert property (@(posedge clk) x ##1 !x |-> n != 12);
      q: assert property (@(posedge clk) x ##1 !x |-> up && !f);
      r: assert property (@(posedge clk) !e);
    endmodule"""
    check(invariants.failures(invariants.run(args, text, ["p"])) == {"p": 12}, text)
    check(status(text, ["q"]) == status(text, ["r"]) == "INVARIANT_FOUND", text)

    # An input that has no pulses cancels an attempt at one sample in between.
    text = """module m(input logic clk, d, x);
      logic [1:0] n = 0; always_ff @(posedge clk) n <= n + 1;
      a: assume property (@(posedge clk) n == 1 |-> d);
      p: assert property (@(posedge clk) disable iff (d) n == 0 |-> always n != 2);
      q: assert property (@(posedge clk) disable iff (d) n == 1 |-> always n != 1);
      r: assert property (@(posedge clk) disable iff (d) n == 2 |-> always n != 0);
    endmodule"""
    check([status(text, [label]) for label in "pqr"] ==
          ["INVARIANT_FOUND", "INVARIANT_FOUND", "FAILED"], text)

    # Two properties read the same earlier value, but only one of them has a condition. A
    # constant antecedent can also be false.
    text = """module m(input logic clk, rst, input logic [3:0] v);
      logic [3:0] n = 0, w = 1; always_ff @(posedge clk) begin w <= v; if (n != 12) n <= n + 1; end
      a: assume property (@(posedge clk) disable iff (rst) 1 |=> $stable(v));
      b: assume property (@(posedge clk) 1 |=> v == $past(v) || v == 0);
      c: assume property (@(posedge clk) 0 |=> v == 3);
      d: assume property (@(posedge clk) 1 ##3 1 |-> v == $past(v, 3) || v == 0 && n < 10);
      p: assert property (@(posedge clk) n > 3 |-> v == w || v == 0);
      q: assert property (@(posedge clk) n == 12 |-> v == w);
      r: assert property (@(posedge clk) n < 12 || v != 3);
    endmodule"""
    check([status(text, [label]) for label in "pqr"] ==
          ["INVARIANT_FOUND", "INVARIANT_FOUND", "FAILED"], text)

    # The operands of && can be wider than one bit, also if the other one is constant. The
    # text of a value that grows with each step would be too long.
    text = """module m(input logic clk, input logic [7:0] v, input logic x);
      logic q = 0, s = 0;
      function logic [7:0] mix(logic [7:0] v);
        for (int i = 0; i < 9; ++i) v = v ^ (v << 1);
        return v;
      endfunction
      always_ff @(posedge clk) begin q <= v != 0; s <= 1; end
      a: assume property (@(posedge clk) 1 |=> x == $past(v && 1'b1) && x == $past(1'b1 && v));
      b: assume property (@(posedge clk) 1 |=> x || $past(mix(v)) != 8'd77);
      p: assert property (@(posedge clk) s |-> x == q);
    endmodule"""
    r = invariants.run(args, text, ["p"])
    known = {h["name"]: (h["width"], h.get("next")) for h in r["helpers"]}
    check(r["status"] == "INVARIANT_FOUND" and [name for name, (_, next) in known.items()
          if next is None] == ["b_past1"] and known["b_past1"][0] == 8 and
          all(width == 1 for name, (width, _) in known.items() if name != "b_past1"), r)

    # The proof looks at the last sample of an antecedent without an upper bound, not at those
    # before it.
    text = """module m(input logic clk, x); logic q = 0; always_ff @(posedge clk) q <= q;
      p: assert property (@(posedge clk) x ##2 x ##[1:$] x |-> !q); endmodule"""
    r, _ = k_together.run(args.native, text, 1, ["p"])
    check(len(r["helpers"]) == 4 and "step_history_samples" not in r, r)

    # The names of the registers are new and valid.
    names = """module m(input logic clk, x); logic p_past1 = 0, q = 0;
      always_ff @(posedge clk) begin p_past1 <= x; q <= q; end
      if (1) begin : g for (genvar i = 0; i < 2; ++i) begin : h
        p: assert property (@(posedge clk) x ##[1:$] x |-> !q); end end
      p: assert property (@(posedge clk) x |-> !q until !x);
    endmodule"""
    r, _ = k_together.run(args.native, names, 1, ["p", "g.h[0].p"])
    found = [h["name"] for h in r["helpers"]]
    check(len(set(found)) == len(found) and "p_past1" not in found and
          all(re.fullmatch(r"[A-Za-z]\w*", name) for name in found), r)
    check({h["label"] for h in r["helpers"]} == {"p", "g.h[0].p"}, r)

    # Ways that start alike share their registers.
    shared = """module m(input logic clk, x, y); logic q = 0; always_ff @(posedge clk) q <= q;
      a: assume property (@(posedge clk) x ##[1:3] y |-> ##1 !x);
      p: assert property (@(posedge clk) !q);
    endmodule"""
    r, _ = k_together.run(args.native, shared, 1, ["p"])
    check(len(r["helpers"]) == 6, r)
    # Six more samples pass before the first check.
    count = shared.replace("x ##[1:3] y |-> ##1 !x", "8'd4 |-> ##6 !x || x")
    r, _ = k_together.run(args.native, count, 1, ["p"])
    check([(h["width"], h["next"]) for h in r["helpers"]] ==
          [(1, "1'b1"), *((1, f"a_past{i}") for i in range(1, 6))], r)


    # Indices that a register keeps, also into a range that counts up. One that can select
    # nothing has no text.
    ports = "input logic [1:0] y, input logic [3:0] v, input logic [0:3] a, input logic [2:0] z"
    reads = ["v[y]", "a[y]", "v[2'(y >> 1) +: 2]", "a[y[0] +: 2]", "a[1:2]", "v[~y]", "{3{y}}",
             "v[z]"]
    source = [f"module m(input logic clk, {ports}); p: assert property (@(posedge clk) y == y);",
              *(f"e{i}: assume property (@(posedge clk) y == y |=> $past({read}) == 0 || y == y);"
                for i, read in enumerate(reads)), "endmodule"]
    r, _ = k_together.run(args.native, "\n".join(source), 1, ["p"])
    found = {h["name"]: h.get("next") for h in r["helpers"]}
    check(found.pop("e7_past1") is None, r)
    same = " && ".join(f"{found[f'e{i}_past1']} == {read}" for i, read in enumerate(reads[:-1]))
    run_case(args.native, f"module m(input logic clk, {ports});\n"
             f"p: assert property (@(posedge clk) {same}); endmodule", 2, 0, ())


def texts(args, rng):
    """The text of a register for $past has the width, sign and value of the expression."""
    signals = [("x", 3, rng.random() < 0.5), ("y", 2, rng.random() < 0.5)]
    make, nodes = Expressions(rng, signals), []
    while len(nodes) < 10:
        node = make.expr()
        if len(node.text) <= 200:
            nodes.append(node)
    ports = ", ".join(f"input logic {'signed ' if s else ''}[{w - 1}:0] {n}" for n, w, s in signals)
    lines = [f"module m(input logic clk, {ports}); p: assert property (@(posedge clk) x == x);",
             *(f"e{i}: assume property (@(posedge clk) 1 |=> $past({node.text}) == 0 || x == x);"
               for i, node in enumerate(nodes)), "endmodule"]
    r, _ = k_together.run(args.native, "\n".join(lines), 1, ["p"])
    found = {h["name"]: h for h in r["helpers"]}
    for i, node in enumerate(nodes):
        h = found[f"e{i}_past1"]
        # A condition without its constant terms can be a single signed bit. Only its value counts.
        same_type = (h["width"], h["signed"]) == (node.width, node.signed)
        check(same_type or h["width"] == node.width == 1, (node.text, h))
        if "next" not in h:  # Each $countones adds 32 numbers, all with the text of the inner one.
            check(node.text.count("$countones") > 1, node.text)
            continue
        # The wider target shows the sign.
        width = node.width + (3 if same_type else 0)
        same = " && ".join(
            f"(x != 3'd{x} || y != 2'd{y} || t == {width}'d"
            f"{value(node.alone({'x': x, 'y': y}), width, False)})"
            for x, y in itertools.product(range(8), range(4)))
        run_case(args.native, f"module m(input logic clk, {ports});\n"
                 f"// {node.text}\nwire [{width - 1}:0] t = {h['next']};\n"
                 f"p: assert property (@(posedge clk) {same}); endmodule", 2, 0, ())
    return len(nodes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=80)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="replay each failure with kirimasim")
    parser.add_argument("--smt", type=Path, help="another solver to repeat each query")
    args = parser.parse_args()
    args.native = args.native.resolve()
    rng, counts = random.Random(args.seed), Counter()
    directed(args)
    written = sum(texts(args, rng) for _ in range(args.count // 4))
    for _ in range(args.count):
        generated(args, rng, counts)
    print(f"{args.count} machines and {written} texts checked: "
          + ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
