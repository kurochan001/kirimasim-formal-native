# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check invariants that relate whole registers, such as free + used == 6'd40.

Random designs have a few registers of two bits, a flag and a small memory. The
reference evaluates the reported text in Python and repeats the three checks
over every state and input. Each reported text also goes back into the design as
an assertion, which has to be inductive by itself.
"""
import argparse
import itertools
import json
import random
from collections import Counter
from pathlib import Path

import k_together
from invariants import holds, register, run
from random_diff import check

NAMES = ("a", "b", "c")


class Design:
    """Python functions and the same updates in SystemVerilog.

    A state is (a, b, c, i, v, words). i has one bit and addresses the memory of two
    words, or two bits and a memory of three words. Inputs are x, y and d.
    """

    def __init__(self, rng):
        self.words = rng.choice((0, 0, 2, 3))
        self.index = 1 if self.words == 2 else 2
        self.signed = {n: rng.random() < 0.25 for n in NAMES}
        self.ascending = {n: rng.random() < 0.25 for n in NAMES}
        # Without an initial value a register starts anywhere. The flag then tells the
        # first sample apart, because the first edge loads every such register.
        self.reset = rng.random() < 0.4
        self.start = {n: rng.randrange(4) for n in NAMES}
        self.updates = {n: self.update(rng, n) for n in NAMES}
        self.flag = ("1'b1", lambda s, f: 1) if self.reset else rng.choice((
            ("x", lambda s, f: f[0]), ("!v", lambda s, f: 1 - s[4]),
            ("v || y", lambda s, f: s[4] | f[1]), ("a == 2'd1", lambda s, f: int(s[0] == 1))))
        self.store = rng.choice((("d", lambda s, f: f[2]), ("c", lambda s, f: s[2])))
        self.guard = self.condition(rng)
        self.move = "if (y) i <= i + 1'b1;", lambda s, f: s[3] + f[1]
        self.goal, self.hints = None, []
        kind = rng.choice((None, None, self.queue, self.watch))
        if kind:
            kind(rng)
            if rng.random() < 0.3:
                name = rng.choice(NAMES)
                self.updates[name] = self.update(rng, name)

    def queue(self, rng):
        """a writes, b reads and c counts. i follows one entry while v is set."""
        self.words, self.index, self.reset = 0, 2, False
        self.start = dict.fromkeys(NAMES, rng.randrange(4)) | {"c": 0}
        put, get = "x && c != 2'd3", "y && c != 2'd0"

        def on(s, f):
            return int(f[0] and s[2] != 3), int(f[1] and s[2] != 0)

        self.updates = {
            "a": ((put, lambda s, f: on(s, f)[0]), ("a + 2'd1", lambda s, f: s[0] + 1)),
            "b": ((get, lambda s, f: on(s, f)[1]), ("b + 2'd1", lambda s, f: s[1] + 1)),
            "c": (("1'b1", lambda s, f: 1), (f"c + {{1'b0, {put}}} - {{1'b0, {get}}}",
                                             lambda s, f: s[2] + on(s, f)[0] - on(s, f)[1]))}
        self.move = (f"if (!v && {put}) i <= a;",
                     lambda s, f: s[0] if not s[4] and on(s, f)[0] else s[3])
        self.flag = (f"v ? !({get} && b == i) : {put} && d != 2'd0",
                     lambda s, f: int(not (on(s, f)[1] and s[1] == s[3])) if s[4] else
                     int(on(s, f)[0] and f[2] != 0))
        self.hints = [("!v || c != 2'd0", lambda s: not s[4] or s[2] != 0),
                      ("!v || c != 2'd1 || i == b",
                       lambda s: not s[4] or s[2] != 1 or s[3] == s[1])]

    def watch(self, rng):
        """The first write goes to word i, a and c. Then c only reads the word again."""
        self.words = rng.choice((2, 2, 3))
        self.index, self.reset = (1 if self.words == 2 else 2), False
        self.store, self.guard = ("d", lambda s, f: f[2]), ("!v && x",
                                                            lambda s, f: not s[4] and f[0])
        self.updates["a"] = ("!v && x", lambda s, f: not s[4] and f[0]), ("d", lambda s, f: f[2])
        self.updates["c"] = (("v || x", lambda s, f: s[4] or f[0]),
                             ("v ? mem[i] : d", lambda s, f: s[5][s[3]] if s[4] else f[2]))
        self.flag = "v || x", lambda s, f: s[4] | f[0]
        self.move = ("if (!v && !x && y) i <= i + 1'b1;",
                     lambda s, f: s[3] + (not s[4] and not f[0] and f[1]))
        self.hints = [("!v || c == a", lambda s: not s[4] or s[2] == s[0]),
                      ("!v || c != 2'd0 || a != 2'd1",
                       lambda s: not s[4] or s[2] != 0 or s[0] != 1)]

    @staticmethod
    def condition(rng):
        k = rng.randrange(4)
        return rng.choice((
            ("1'b1", lambda s, f: 1), ("x", lambda s, f: f[0]), ("y", lambda s, f: f[1]),
            ("v", lambda s, f: s[4]), ("x && !y", lambda s, f: f[0] & ~f[1]),
            (f"a != 2'd{k}", lambda s, f: s[0] != k), (f"x && b != 2'd{k}",
                                                      lambda s, f: f[0] and s[1] != k)))

    def update(self, rng, name):
        """A guarded assignment. Equal guards keep a relation between two registers."""
        at, other = NAMES.index(name), rng.randrange(3)
        k = rng.randrange(4)
        shared = getattr(self, "shared", None) or self.condition(rng)
        self.shared = shared
        guard = shared if rng.random() < 0.8 else self.condition(rng)
        value = rng.choice((
            (f"{name} + 2'd1", lambda s, f: s[at] + 1), (f"{name} + 2'd1", lambda s, f: s[at] + 1),
            (f"{name} - 2'd1", lambda s, f: s[at] - 1), (f"{name} + d", lambda s, f: s[at] + f[2]),
            (f"{name} - d", lambda s, f: s[at] - f[2]), ("d", lambda s, f: f[2]),
            (f"d + 2'd{k}", lambda s, f: f[2] + k),
            (f"{NAMES[other]} + 2'd{k}", lambda s, f: s[other] + k),
            (f"{name} == 2'd2 ? 2'd0 : {name} + 2'd1", lambda s, f: 0 if s[at] == 2 else s[at] + 1),
        ))
        return guard, value

    def source(self, extra=""):
        def declare(name):
            bounds = "[0:1]" if self.ascending[name] else "[1:0]"
            initial = "" if self.reset else f" = 2'd{self.start[name]}"
            return f"logic {'signed ' if self.signed[name] else ''}{bounds} {name}{initial};"

        lines = [f"if ({guard[0]}) {name} <= {value[0]};"
                 for name, (guard, value) in self.updates.items()]
        if self.reset:
            values = " ".join(f"{n} <= 2'd{self.start[n]};" for n in NAMES)
            lines = [f"if (!v) begin {values} end else begin {' '.join(lines)} end"]
        memory = f"logic [1:0] mem [0:{self.words - 1}];" if self.words else ""
        write = f"if ({self.guard[0]}) mem[i] <= {self.store[0]};" if self.words else ""
        body = "\n        ".join((*lines, f"v <= {self.flag[0]};", self.move[0], write))
        limit = "e: assume property (@(posedge clk) i != 2'd3);" if self.words == 3 else ""
        return f"""module m(input logic clk, x, y, input logic [1:0] d);
      {' '.join(map(declare, NAMES))}
      logic [{self.index - 1}:0] i = 0; logic v = 0; {memory}
      always_ff @(posedge clk) begin
        {body}
      end
      {limit}
      p: assert property (@(posedge clk) {self.goal[0] if self.goal else "1'b1"});
      {extra}
    endmodule
"""

    def legal(self, state):
        return self.words != 3 or state[3] != 3

    def step(self, state, frame):
        *_, i, v, words = state
        new = []
        for name, now in zip(NAMES, state):
            (_, guard), (_, value) = self.updates[name]
            new.append(self.start[name] if self.reset and not v else
                       value(state, frame) % 4 if guard(state, frame) else now)
        if self.words and self.guard[1](state, frame) and i < self.words:
            words = (*words[:i], self.store[1](state, frame) % 4, *words[i + 1:])
        return (*new, self.move[1](state, frame) % 2 ** self.index, self.flag[1](state, frame),
                words)

    def values(self, state):
        a, b, c, i, v, words = state
        result = {"v": v, **register("i", i, self.index)}
        if self.index == 1:
            result["i"] = i
        for name, value in zip(NAMES, (a, b, c)):
            result |= register(name, value, 2, *((1, -1) if self.ascending[name] else (0, 1)),
                               signed=self.signed[name])
        for at, word in enumerate(words):
            result |= register(f"mem[{at}]", word, 2)
        return result

    def initial(self):
        memories = itertools.product(range(4), repeat=self.words)
        starts = (itertools.product(range(4), repeat=3) if self.reset else
                  [tuple(self.start[n] for n in NAMES)])
        return {(*start, 0, 0, words) for start, words in itertools.product(starts, memories)}

    def everything(self):
        return itertools.product(range(4), range(4), range(4), range(2 ** self.index), range(2),
                                 itertools.product(range(4), repeat=self.words))


FRAMES = list(itertools.product(range(2), range(2), range(4)))


def layers(design):
    """Each state with its first sample."""
    first = dict.fromkeys(design.initial(), 0)
    layer, t = list(first), 0
    while layer:
        t += 1
        following = {design.step(state, frame) for state in layer if design.legal(state)
                     for frame in FRAMES}
        layer = [state for state in following if state not in first]
        first |= dict.fromkeys(layer, t)
    return {state: t for state, t in first.items() if design.legal(state)}


def goals(design):
    """Assertions over the registers. Many are true only because of a relation."""
    for k in range(4):
        for m, n in itertools.combinations(range(3), 2):
            a, b = NAMES[m], NAMES[n]
            for text, test in (
                    (f"{a} == {b} + 2'd{k}", lambda s, m=m, n=n, k=k: s[m] == (s[n] + k) % 4),
                    (f"{a} + {b} == 2'd{k}", lambda s, m=m, n=n, k=k: (s[m] + s[n]) % 4 == k),
                    (f"!({a} == 2'd{k} && {b} == 2'd{k})",
                     lambda s, m=m, n=n, k=k: not s[m] == s[n] == k)):
                yield text, test
                yield f"!v || {text}", lambda s, test=test: not s[4] or test(s)
                yield f"v || {text}", lambda s, test=test: s[4] or test(s)
        for m in range(3):
            yield f"{NAMES[m]} != 2'd{k}", lambda s, m=m, k=k: s[m] != k
    if design.words:
        for m in range(3):
            yield (f"!v || i != 1'b1 || mem[1] == {NAMES[m]}",
                   lambda s, m=m: not s[4] or s[3] != 1 or s[5][1] == s[m])
    # One counter is the distance of two others.
    yield "a == b - c", lambda s: s[0] == (s[1] - s[2]) % 4
    yield "!v || c == a - b", lambda s: not s[4] or s[2] == (s[0] - s[1]) % 4
    yield from design.hints


def random_design(args, rng, counts):
    for _ in range(200):
        design = Design(rng)
        reached = layers(design)
        if len(reached) > 20000:
            continue
        true = [goal for goal in goals(design) if all(goal[1](state) for state in reached)]
        # Leave out goals that hold in every state or stay true by themselves.
        useful = [(text, test) for text, test in true if any(
            not test(design.step(s, f)) for s in rng.sample(list(design.everything()), 64)
            if test(s) and design.legal(s) for f in FRAMES)]
        if useful:
            break
    texts = {text for text, _ in design.hints}
    hints = [goal for goal in useful if goal[0] in texts]
    design.goal = rng.choice(hints or useful or true or list(goals(design)))
    if rng.random() < 0.15:
        design.goal = rng.choice(list(goals(design)))
    text, test = design.source(), design.goal[1]
    first = min((t for state, t in reached.items() if not test(state)), default=None)
    # A state of i can end every path, but y = 0 always leaves another choice.
    r = run(args, text, ["p"], *(("--query-timeout-ms", "20000")), replay=False)
    context = text, first, r
    counts[r["status"]] += 1
    if first is not None:
        base = r["targets"][0]["checks"]["base"]
        check(r["status"] == "FAILED" and base["sample"] == first, context)
        return
    check(r["status"] == "INVARIANT_FOUND", context)
    clauses = r["invariant"]
    inside = {s for s in design.everything() if holds(clauses, design.values(s))}
    check(design.initial() <= inside, ("initiation", context))
    for state in inside:
        if design.legal(state):
            check(test(state), ("exclusion", state, context))
            for frame in FRAMES:
                check(design.step(state, frame) in inside, ("closure", state, frame, context))
    if not clauses:
        return
    # Read back by the frontend, the same text has to mean the same.
    whole = " && ".join(f"({clause})" for clause in clauses)
    r, _ = k_together.run(args.native, design.source(
        f"again: assert property (@(posedge clk) {whole});"), 1, ["again"])
    check(r["status"] == "ALL_UNSAT", (whole, context))
    counts["with clauses"] += 1
    counts["with relations"] += any(" == " in c or " < " in c or " <= " in c or " != " in c
                                    for c in clauses)
    for form, found in (("+", " + "), ("-", " - "), ("<=", " <= "), ("mem", "mem[i]"),
                        ("first sample", "v || "), ("cast", "'(")):
        counts[form] += any(found in c for c in clauses)


def designs():
    """Larger designs, each with the relations that its invariant needs."""
    live = """logic live = 0; always_ff @(posedge clk) live <= 1;
      e: assume property (@(posedge clk) live || rst);"""
    yield "credits", """module m(input logic clk, take, give);
      logic [7:0] free = 200, used = 0;
      wire t = take && free != 0, g = give && used != 0;
      always_ff @(posedge clk) if (t && !g) begin free <= free - 1; used <= used + 1; end
        else if (g && !t) begin free <= free + 1; used <= used - 1; end
      p: assert property (@(posedge clk) used <= 200);
    endmodule""", ["free + used == 8'd200"]
    # The declared indices ascend, and the entry count has one bit more than the pointers.
    yield "fifo", f"""module m(input logic clk, rst, push, pop, mark, input logic [7:0] din);
      logic [7:0] mem [0:7], want; logic [0:2] wp, rp, at; logic [1:4] n; logic seen;
      wire put = push && n != 8, get = pop && n != 0;
      always_ff @(posedge clk) if (rst) begin wp <= 0; rp <= 0; n <= 0; seen <= 0; end else begin
        if (put) wp <= wp + 1;
        if (get) rp <= rp + 1;
        if (put && !get) n <= n + 1; else if (get && !put) n <= n - 1;
        if (put && mark && !seen) begin seen <= 1; at <= wp; want <= din; end
        else if (seen && get && rp == at) seen <= 0;
      end
      always_ff @(posedge clk) if (put) mem[wp] <= din;
      {live}
      p: assert property (@(posedge clk) live && seen && get && rp == at |-> mem[rp] == want);
    endmodule""", ["!live || !seen || mem[at] == want", "!live || n[2:4] == wp - rp",
                   "!live || !seen || 3'(at - rp) < n"]
    yield "stages", f"""module m(input logic clk, rst, iv, input logic [7:0] x);
      logic v0, v1, v2; logic [7:0] a0, a1, a2, b0, b1, b2;
      always_ff @(posedge clk) if (rst) begin v0 <= 0; v1 <= 0; v2 <= 0; end else begin
        v0 <= iv; v1 <= v0; v2 <= v1; a0 <= x; b0 <= x; a1 <= a0 + 1; b1 <= b0;
        a2 <= a1 + 1; b2 <= b1;
      end
      {live}
      p: assert property (@(posedge clk) live && v2 |-> a2 == b2 + 8'd2);
    endmodule""", ["!live || !v2 || a2 == b2 + 8'd2", "!live || !v1 || a1 == b1 + 8'd1"]
    yield "pair", """module m(input logic clk, en, input logic [15:0] x);
      logic v = 0; logic signed [15:0] a = 0; logic [15:0] b = 0;
      always_ff @(posedge clk) if (en) begin v <= 1; a <= x; b <= x; end
      p: assert property (@(posedge clk) v |-> a == b);
    endmodule""", ["a == b"]
    # The index can also have a value that selects no word. If the assertion names some of
    # the words, the search leaves out the others.
    for name, test, relations in (
            ("short", "v && at == 2'd1 |-> mem[at] == want",
             ["!v || at > 2'd2 || mem[at] == want"]),
            ("words", "(at != 2'd1 || mem[1] == want) && (!v || at != 2'd2 || mem[2] == want)",
             ["at != 2'd1 || mem[1] == want", "at != 2'd2 || mem[2] == want"])):
        yield name, f"""module m(input logic clk, input logic [1:0] i, input logic [7:0] d);
          logic [7:0] mem [0:2], want = 0; logic [1:0] at = 0; logic v = 0;
          always_ff @(posedge clk) begin
            v <= 1; at <= i; want <= d; if (i != 2'd3) mem[i] <= d;
          end
          p: assert property (@(posedge clk) {test});
        endmodule""", relations


def directed(args):
    for name, text, expected in designs():
        r = run(args, text, ["p"], "--total-timeout-s", "30")
        check(r["status"] == "INVARIANT_FOUND" and set(expected) <= set(r["invariant"]) and
              len(r["invariant"]) <= 8, (name, r.get("invariant"), r["status"], r.get("search")))
        whole = " && ".join(f"({clause})" for clause in r["invariant"])
        again = text.replace("endmodule", f"again: assert property (@(posedge clk) {whole});\n"
                             "endmodule")
        back, _ = k_together.run(args.native, again, 1, ["again"])
        check(back["status"] == "ALL_UNSAT", (name, whole, back))

    # A negative index selects no word in the text, although the bits would select one.
    signed = """module m(input logic clk, input logic [1:0] i, input logic [3:0] d);
      logic [3:0] mem [0:3], want = 0; logic signed [1:0] at = 0; logic v = 0;
      always_ff @(posedge clk) begin v <= 1; at <= i; want <= d; mem[i] <= d; end
      p: assert property (@(posedge clk) v && at == -2'sd1 |-> mem[3] == want);
    endmodule"""
    r = run(args, signed, ["p"], replay=False)
    check(r["status"] == "INVARIANT_FOUND" and not any("mem[at]" in c for c in r["invariant"]), r)

    # A first query that is too hard does not prevent a proof by a relation.
    totals = """module m(input logic clk, rst, add, input logic [7:0] v);
      logic [7:0] all, odd, even; logic turn;
      always_ff @(posedge clk) if (rst) begin all <= 0; odd <= 0; even <= 0; turn <= 0; end
        else if (add) begin all <= all + v; turn <= !turn;
          if (turn) odd <= odd + v; else even <= even + v; end
      logic live = 0; always_ff @(posedge clk) live <= 1;
      e: assume property (@(posedge clk) live || rst);
      p: assert property (@(posedge clk) live |-> all == odd + even);
    endmodule"""
    r = run(args, totals, ["p"])
    check(r["status"] == "INVARIANT_FOUND" and 2 <= r["depth"] <= 8 and
          r["targets"][0]["checks"]["base"] == {"checked_samples": r["depth"], "status": "UNSAT"},
          r)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1227)
    parser.add_argument("--smt", help="SMT-LIB 2 solver that repeats each query, as yices-smt2")
    args = parser.parse_args()
    args.native, args.sim = args.native.resolve(), None
    directed(args)
    rng, counts = random.Random(args.seed), Counter()
    for _ in range(args.count):
        random_design(args, rng, counts)
    print(args.count, "random designs", json.dumps(counts))


if __name__ == "__main__":
    main()
