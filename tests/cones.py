# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check designs with several parts, whose goals the checker searches separately.

Each part has its own registers and input. Expressions, resets, disable conditions
and assumptions can connect it to others. The reference knows nothing about parts.
It visits all states of the whole design and follows each witness through it. The
proofs search parts of a design as well, so they get the same kind of designs.
"""
import argparse
import itertools
import random
from collections import Counter
from pathlib import Path

import invariants
import k_together
from antecedents import run_case
from disable import replay
from random_diff import check

PARTS = (("x", ("a", "b")), ("y", ("c", "d")), ("z", ("v0", "v1")))
INPUTS, STATES = ("r", "x", "y", "z"), ("a", "b", "c", "d", "v0", "v1")
OPERATORS = {"&&": lambda p, q: p and q, "||": lambda p, q: p or q, "!=": lambda p, q: p != q}


def text_of(name):
    return f"v[{name[1]}]" if name[0] == "v" and len(name) == 2 else name


class Design:
    def __init__(self, rng, slow, proofs=False):
        self.proofs = proofs
        self.rng, self.link = rng, rng.choice([0, 0.1, 0.4])
        # A counter that stops at 15. Conditions can wait for one of its values.
        self.wait = rng.randint(8, 14) if slow else None
        self.wires, body = [], []
        self.initial = {name: rng.choice([False, False, True, None]) for name in STATES}
        if None in (self.initial["v0"], self.initial["v1"]):
            self.initial["v0"] = self.initial["v1"] = None
        self.next, self.guard, self.resets = {}, {}, {}
        for part, (_, names) in enumerate(PARTS[:2]):
            for name in names:
                text, self.next[name] = self.expression(part)
                guard, self.guard[name] = self.expression(part) if rng.random() < 0.4 else \
                    (None, lambda f: True)
                line = f"{f'if ({guard}) ' if guard else ''}{name} <= {text};"
                # Only b and d have a reset, from the input or a register without one.
                if name in "bd" and rng.random() < 0.6:
                    source = rng.choice(["r", "a" if (name == "b") != self.far() else "c"])
                    value = rng.random() < 0.5
                    self.resets[name] = source, value
                    if source != "r":
                        # A register that starts active would make no edge.
                        self.initial[source] = False
                    body.append(f"always_ff @(posedge clk or posedge {source}) "
                                f"if ({source}) {name} <= 1'b{value:d}; else begin {line} end")
                else:
                    body.append(f"always_ff @(posedge clk) begin {line} end")
        # One bit of v changes at a time.
        (guard, self.guard["v"]), (index, self.index), (text, self.next["v"]) = (
            self.expression(2) for _ in range(3))
        body.append(f"always_ff @(posedge clk) if ({guard}) v[{index}] <= {text};")
        self.pulsing = any(source == "r" for source, _ in self.resets.values())

        self.goals, lines = {}, []
        for i in range(rng.randint(3, 6)):
            kind = rng.choice(["assert", "assert", "cover"])
            lines.append(self.property(f"g{i}", kind, rng.randrange(3)))
        for i in range(rng.choice([0, 1, 1, 2, 3])):
            lines.append(self.property(f"e{i}", "assume", rng.randrange(3)))
        rng.shuffle(lines)
        rng.shuffle(body)
        start = {name: "" if value is None else f" = 1'b{value:d}"
                 for name, value in self.initial.items()}
        declared = [f"logic {name}{start[name]};" for name in "abcd"]
        both = "" if self.initial["v0"] is None else \
            f" = 2'b{self.initial['v1']:d}{self.initial['v0']:d}"
        self.source = "\n  ".join([
            "module m(input logic clk, r, x, y, z);", *declared, f"logic [1:0] v{both};",
            *([f"logic [3:0] n = 0; wire late = n == {self.wait};",
               "always_ff @(posedge clk) if (n != 15) n <= n + 1;"] if slow else []),
            *self.wires, *body, *lines]) + "\nendmodule\n"
        self.steps, self.nodes = {}, {}

    def far(self):
        return self.rng.random() < self.link

    def atom(self, part):
        source, names = PARTS[self.rng.randrange(3) if self.far() else part]
        name = self.rng.choice([source, *names, *(["late"] if self.wait else [])])
        level = name == "late" or self.rng.random() < 0.5
        return f"{'' if level else '!'}{text_of(name)}", lambda f: f[name] == level

    def expression(self, part):
        (left, p), (right, q) = self.atom(part), self.atom(part)
        if self.rng.random() < 0.4:
            return left, p
        name, operator = self.rng.choice(list(OPERATORS.items()))
        text = f"({left}) {name} ({right})"
        if self.rng.random() < 0.3:
            wire = f"w{len(self.wires)}"
            self.wires.append(f"wire {wire} = {text};")
            text = wire
        return text, lambda f: operator(p(f), q(f))

    def property(self, key, kind, part):
        rng = self.rng
        form = rng.choice(["", "##1"] if kind == "cover" else ["", "|->"] if
                          self.proofs and kind == "assume" else ["", "|->", "|=>"])
        left, p = self.expression(part)
        right, q = self.expression(part) if form else ("1'b0", None)
        clause, cancel = "", None
        if rng.random() < 0.3 and (kind != "assume" or form not in ("|=>", "##1")):
            # Registers with a reset could cancel a check between two samples.
            source, names = PARTS[rng.randrange(3) if self.far() else part]
            cancel = rng.choice([source, *(n for n in names if n not in self.resets)])
            clause = f"disable iff ({text_of(cancel)}) "
        self.goals[key] = kind, form, p, q, cancel
        return (f"{key}: {kind} property (@(posedge clk) {clause}"
                f"{f'({left}) {form} ({right})' if form else left});")

    def step(self, state, inputs, pulse):
        """Return the values at a sample and those right after its edge."""
        key = state, inputs, pulse
        if key not in self.steps:
            frame = dict(zip((*STATES, "n"), state)) | dict(zip(INPUTS, inputs))
            frame["late"] = frame["n"] == self.wait
            for name, (source, value) in self.resets.items():
                if source == "r" and (frame["r"] or pulse):
                    frame[name] = value
            after = frame | {"n": min(frame["n"] + bool(self.wait), 15)}
            for name in "acbd":
                if self.guard[name](frame):
                    after[name] = self.next[name](frame)
            for name, (source, value) in self.resets.items():
                if frame[source] or after[source]:
                    after[name] = value
            if self.guard["v"](frame):
                after[f"v{self.index(frame):d}"] = self.next["v"](frame)
            self.steps[key] = frame, after
        return self.steps[key]

    def follow(self, node, inputs, pulse):
        """Return the values of a sample, its events and the next node, or no node."""
        state, pending = node
        frame, after = self.step(state, inputs, pulse)
        events, rest, legal = set(), set(), True
        for key, (kind, form, p, q, cancel) in self.goals.items():
            cancelled = cancel and (frame if cancel in INPUTS else after)[cancel]
            if form in ("|=>", "##1"):
                started = key in pending
                if p(frame) and not cancelled:
                    rest.add(key)
            else:
                started = p(frame) if form else True
            if not started or cancelled:
                continue
            holds = q(frame) if form else p(frame)
            if kind == "assume":
                legal = legal and holds
                continue
            if form in ("|->", "|=>"):
                events.add(key + " trigger")
            if holds == (kind == "cover"):
                events.add(key)
        following = tuple(after[name] for name in (*STATES, "n")), frozenset(rest)
        return frame, events, following if legal else None

    def starts(self):
        rows = itertools.product((False, True), repeat=len(STATES))
        return {((*row, 0), frozenset()) for row in rows
                if all(self.initial[n] in (None, v) for n, v in zip(STATES, row))}

    def explore(self, depth=None):
        """Return the first sample of each event and the first sample without a legal path."""
        choices = [(row, pulse) for row in itertools.product((False, True), repeat=len(INPUTS))
                   for pulse in ((False, True) if self.pulsing and not row[0] else (False,))]
        first, layer, seen = {}, self.starts(), set()
        for t in itertools.count() if depth is None else range(depth):
            following = set()
            for node in layer:
                if node not in self.nodes:
                    moves = [self.follow(node, *choice)[1:] for choice in choices]
                    self.nodes[node] = (
                        set().union(*(events for events, after in moves if after)),
                        {after for _, after in moves if after})
                events, after = self.nodes[node]
                for key in events:
                    first.setdefault(key, t)
                following |= after
            if not following:
                return first, t
            if frozenset(following) in seen:
                break
            seen.add(frozenset(following))
            layer = following
        return first, None

    def values(self, row):
        values = {name: bool(int(row[name])) for name in (*"abcd", *INPUTS)}
        values |= {"v0": row["v"][1] == "1", "v1": row["v"][0] == "1",
                   "n": int(row.get("n", "0"), 2)}
        return values | {"late": values["n"] == self.wait}

    def replayed(self, item):
        """Follow a path from any state. Return the events at each sample."""
        pulses = {p["before_sample"] for p in item.get("reset_pulses", [])}
        rows = list(map(self.values, item["frames"]))
        # The first state shows every reset that is active there.
        check(all(rows[0][name] == value for name, (source, value) in self.resets.items()
                  if rows[0][source]) and 0 not in pulses, (self.source, item))
        node, found = (tuple(rows[0][name] for name in (*STATES, "n")), frozenset()), []
        for t, values in enumerate(rows):
            inputs = tuple(values[name] for name in INPUTS)
            frame, events, node = self.follow(node, inputs, t in pulses)
            check(frame == values and node, (self.source, t, frame, item))
            found.append(events)
        return found

    def witness(self, item, event, sample):
        """Follow a trace. It must be legal, and the event must be at its end."""
        pulses = {p["before_sample"] for p in item.get("reset_pulses", [])}
        check(len(item["trace"]) == sample + 1, item)
        node = None
        for t, row in enumerate(item["trace"]):
            values = self.values(row)
            inputs = tuple(values[name] for name in INPUTS)
            if node is None:
                # A reset can hide the initial value of a register from the first sample.
                options = [s for s in self.starts()
                           if self.follow(s, inputs, 0 in pulses)[0] == values]
                check(options, (self.source, item))
                node = options[0]
            frame, events, node = self.follow(node, inputs, t in pulses)
            check(frame == values and node, (self.source, event, t, frame, item))
        check(event in events, (self.source, event, item))


def generated(exe, rng, sim):
    slow = rng.random() < 0.2
    design = Design(rng, slow)
    depth = rng.randint(32, 40) if slow else rng.randint(2, 12)
    first, illegal = design.explore(depth)
    goals = {key: goal for key, goal in design.goals.items() if goal[0] != "assume"}
    code = 2 if illegal is not None else \
        1 if any(goals[key][0] == "assert" for key in first if key in goals) else \
        4 if any(kind[0] == "cover" and key not in first for key, kind in goals.items()) else 0
    report = run_case(exe, design.source, depth, code, ("--antecedents", "--details"))
    context = design.source, depth, first, illegal, report
    check(report.get("first_illegal") == illegal, context)
    counts = Counter({"early ends": illegal is not None})
    end = depth if illegal is None else illegal
    for p in report["properties"]:
        key, form = p["id"], goals[p["id"]][1]
        check(p.get("sample") == first.get(key), (key, *context))
        check(p["checked_samples"] == (first[key] + 1 if key in first else end), (key, *context))
        if key in first:
            design.witness(p, key, first[key])
            counts["hits"] += 1
            counts["late hits"] += first[key] >= 8
            if sim:
                replay(sim, design.source, report, key,
                       {text_of(n)[0] for n, v in design.initial.items() if v is None})
        else:
            counts["misses"] += 1
        if form in ("|->", "|=>"):
            a, end_of = p["antecedent"], first.get(key + " trigger")
            check(a.get("completion_sample") == end_of, (key, *context))
            if end_of is not None:
                check(a["sample"] == end_of - (form == "|=>"), (key, *context))
                design.witness(a, key + " trigger", end_of)
                counts["triggers"] += 1
    return counts


def reachable(design):
    """The values at every sample of a legal path."""
    choices = [(row, pulse) for row in itertools.product((False, True), repeat=len(INPUTS))
               for pulse in ((False, True) if design.pulsing and not row[0] else (False,))]
    todo, seen, frames = list(design.starts()), set(design.starts()), {}
    while todo:
        node = todo.pop()
        for choice in choices:
            frame, _, after = design.follow(node, *choice)
            if after:
                frames[tuple(frame.values())] = frame
                if after not in seen:
                    seen.add(after)
                    todo.append(after)
    return frames.values()


def proofs(args, rng):
    """Compare both proofs of one design with a search of all its states."""
    # Most random designs fail or end early. Draw again to see more of the others.
    for _ in range(rng.choice((1, 40, 40))):
        design = Design(rng, False, proofs=True)
        asserts = sorted(key for key, goal in design.goals.items() if goal[0] == "assert")
        first, end = design.explore()
        labels = rng.sample(asserts, min(len(asserts), rng.choice((1, 2, 3))))
        if labels and end is None and not any(key in first for key in labels):
            break
    if not labels:
        return Counter()
    first = {key: first[key] for key in labels if key in first}
    counts = Counter()

    r = invariants.run(args, design.source, labels, replay=False)
    context = design.source, labels, first, end, r
    check(r["status"] == invariants.expected(first, end), context)
    counts[r["status"]] += 1
    if r["status"] == "INVARIANT_FOUND":
        for frame in reachable(design):
            row = {name: frame[name] for name in "abcd"} | invariants.register(
                "v", 2 * frame["v1"] + frame["v0"], 2)
            check(invariants.holds(r["invariant"], row), (row, context))
    else:
        check(invariants.failures(r) == {key: t for key, t in first.items() if t < r["depth"]},
              context)

    k = rng.randint(1, 3)
    r, checks = k_together.run(args.native, design.source, k, labels, smt=args.smt)
    context = design.source, labels, k, first, end, r
    depth = r["first_sample"] + k
    failed = {key: t for key, t in first.items() if t < depth}
    counts[r["status"]] += 1
    check({key: c["base"]["sample"] for key, c in checks.items()
           if c["base"]["status"] == "SAT"} == failed, context)
    check((r["status"] == "BASE_FAILED") == bool(failed) or r["status"] == "INCONSISTENT",
          context)
    check(r["status"] != "ALL_UNSAT" or not first and end is None, context)
    for key, both in checks.items():
        if both["step"]["status"] == "SAT":
            events = design.replayed(both["step"])
            history = r.get("step_history_samples", 0)
            check(len(events) == history + k + 1 and key in events[-1] and
                  not any(events[t] & set(labels) for t in range(history, history + k)),
                  (key, context))
            counts["steps"] += 1
    return counts


def supported(args):
    """Proofs in which another part of the design matters or must not matter."""
    # The state of p repeats. Another counter must not hide that.
    text = """module m(input logic clk, x);
      logic [1:0] q = 0; logic [31:0] n = 0;
      always_ff @(posedge clk) begin
        n <= n + 1;
        case (q) 0: q <= x; 1: q <= 0; 2: q <= x ? 2 : 3; default: q <= 0; endcase
      end
      p: assert property (@(posedge clk) q != 3);
      s: assume property (@(posedge clk) q != 1 || !x);
    endmodule"""
    r, _ = k_together.run(args.native, text, 2, ["p"], smt=args.smt)
    check(r["status"] == "ALL_UNSAT", r)
    # Only b shows that a cannot come from 4. The proof of p has to look there.
    text = """module m(input logic clk, x);
      logic [2:0] a = 0, b = 0;
      always_ff @(posedge clk) begin
        case (a) 0: a <= 1; 1: a <= 0; 2: a <= x ? 3 : 4; default: a <= 2; endcase
        b <= b == 0;
      end
      p: assert property (@(posedge clk) a != 3);
      same: assert property (@(posedge clk) a == b);
    endmodule"""
    for labels, status in ((["p"], "STEP_SAT"), (["p", "same"], "ALL_UNSAT")):
        r, checks = k_together.run(args.native, text, 2, labels, smt=args.smt)
        check(r["status"] == status, (labels, r))
    # The path to q = 3 has to satisfy other as well, which reads a register that p does not
    # depend on. An assertion that reads nothing must not change that.
    text = """module m(input logic clk, input logic [7:0] x);
      logic [1:0] q = 0; logic k = 0;
      always_ff @(posedge clk) begin q <= {q[0], x[0]}; k <= 0; end
      zero: assert property (@(posedge clk) !k);
      p: assert property (@(posedge clk) q != 3);
      other: assert property (@(posedge clk) x[7:1] == 77 || k);
      none: assert property (@(posedge clk) 1'b1);
    endmodule"""
    assumed = text.replace("zero: assert", "zero: assume")
    for source, labels, first in ((text, ["p", "other"], 1), (text, ["p", "none", "other"], 1),
                                  # Something that only other depends on limits x as well.
                                  (text, ["zero", "p", "other"], 0), (assumed, ["p", "other"], 0)):
        _, checks = k_together.run(args.native, source, 2, labels, smt=args.smt)
        check(checks["p"]["step"]["status"] == "SAT" and
              all(f["x"][:7] == f"{77:07b}" for f in checks["p"]["step"]["frames"][first:2]),
              (labels, checks))
    # An assumption without signals can leave no path at all, although p depends on the rest.
    r, checks = k_together.run(args.native, """module m(input logic clk, x);
      logic [1:0] q = 0;
      always_ff @(posedge clk) q <= {q[0], x};
      never: assume property (@(posedge clk) 1'b0);
      p: assert property (@(posedge clk) q != 3);
    endmodule""", 2, ["p"])
    check(r["status"] == "INCONSISTENT" and checks["p"]["step"]["status"] == "UNSAT", r)
    # The step to a failure of p reads outside the memory. Only word needs that value.
    _, checks = k_together.run(args.native, """module m(input logic clk, x);
      logic q = 0; logic mem [0:0];
      always_ff @(posedge clk) begin q <= x; mem[0] <= 1; end
      p: assert property (@(posedge clk) !q);
      word: assert property (@(posedge clk) mem[x]);
    endmodule""", 1, ["p", "word"])
    check([read["sample"] for read in checks["p"]["step"].get("unknown_reads", [])] == [0], checks)
    # Only a pulse on s cancels the check of held before p fails. No register that p
    # depends on has this reset.
    text = """module m(input logic clk, s, x);
      logic q = 1, u = 0;
      always_ff @(posedge clk) q <= q ^ x;
      always_ff @(posedge clk or negedge s) if (!s) u <= 0; else u <= x;
      high: assume property (@(posedge clk) s);
      p: assert property (@(posedge clk) disable iff (x) 1'b1 |=> q);
      held: assert property (@(posedge clk) disable iff (!s) 1'b1 |=> q);
    endmodule"""
    _, checks = k_together.run(args.native, text, 1, ["p", "held"], smt=args.smt)
    check(checks["p"]["step"].get("reset_pulses") == [{"input": "s", "before_sample": 1}], checks)
    # From the unreachable s = 2 no path goes on, so the evidence is a path that repeats a
    # sample. The counter never does within the limit, but no assumption depends on it.
    text = """module m(input logic clk, x);
      logic [1:0] s = 0; logic [31:0] n = 0; logic q = 0;
      always_ff @(posedge clk) begin
        n <= n + 1; q <= x;
        case (s) 0: s <= 1; 1: s <= 0; default: s <= 3; endcase
      end
      e: assume property (@(posedge clk) s != 3);
      p: assert property (@(posedge clk) x |=> q);
    endmodule"""
    reports = [k_together.run(args.native, text, 1, ["p"], smt=args.smt)[0],
               invariants.run(args, text, ["p"], replay=False)]
    for r in reports:
        paths = r["legal_paths"]
        check(paths["status"] == "ENDLESS" and
              paths["frames"] == [{"s": s} for s in ("00", "01", "00")], r)


def links(exe):
    """Reach each goal only through s, which is first true at sample 5."""
    head = """module m(input logic clk, x, y);
      logic [2:0] n = 0; always_ff @(posedge clk) if (n != 7) n <= n + 1;
      logic s = 0; always_ff @(posedge clk) s <= n == 4;
    """
    first, second = "e1: assume property (@(posedge clk) y |-> s);", \
        "e2: assume property (@(posedge clk) x |-> y);"
    for lines, goal, sample in (
            ("", "s", 5), ("", "disable iff (!s) 1'b1", 4), ("", "1'b1 ##2 s", 5),
            ("wire w = !s;", "!w", 5),
            ("logic q = 0; always_ff @(posedge clk) q <= s;", "q", 6),
            ("logic q = 0; always_ff @(posedge clk) if (s) q <= 1;", "q", 6),
            ("logic [1:0] v = 0; always_ff @(posedge clk) v[s] <= 1;", "v[1]", 6),
            ("logic q = 0; always_ff @(posedge clk or posedge s) if (s) q <= 1; else q <= 0;",
             "q", 5),
            # An assumption can lead to the next one in either order.
            (first + second, "x", 5), (second + first, "x", 5),
            # The path to sample 3 ends, although nothing connects it to the goal.
            ("e: assume property (@(posedge clk) n != 3);", "x ##4 x", None)):
        report = run_case(exe, f"{head} {lines}\n g: cover property (@(posedge clk) {goal});\n"
                          "endmodule\n", 8, 2 if sample is None else 0, ())
        check(report["properties"][0].get("sample") == sample, (lines, goal, report))
        check(report.get("first_illegal") == (3 if sample is None else None), report)


def quiet(exe):
    """A witness leaves the parts at zero that do not matter, but keeps to all assumptions."""
    report = run_case(exe, """module m(input logic clk, rst, clear, a, b, input logic [3:0] x, d);
      logic [2:0] n = 0, k, free; logic [3:0] last, next;
      always_ff @(posedge clk) begin
        if (a) n <= n + 1;
        if (d[0]) free <= d[3:1];
        next <= d + 1;
      end
      always_ff @(posedge clk or posedge clear) if (clear) last <= 0; else last <= x;
      always_ff @(posedge clk or posedge rst) if (rst) k <= 1; else if (b) k <= k + 1;
      g: cover property (@(posedge clk) n == 3);
      h: cover property (@(posedge clk) !rst && k == 1 ##1 !rst && k == 2 ##1 !rst && k == 1);
      for (genvar i = 1; i < 6; i++) l: cover property (@(posedge clk) n == i);
      some: assume property (@(posedge clk) x > 4 && x[0]);
      more: assume property (@(posedge clk) 1 |=> x != last && last != 0);
    endmodule""", 6, 0, ())
    g, h = report["properties"][:2]
    late = report["properties"][2:7]
    check([p["sample"] for p in late] == [1, 2, 3, 4, 5] and
          not any("reset_pulses" in p for p in late), report)
    check((g["sample"], h["sample"]) == (3, 2) and "reset_pulses" not in g and
          {p["input"] for p in h["reset_pulses"]} == {"rst"}, report)
    for goal, others in ((g, ("b", "d", "rst", "free")), (h, ("a", "d", "n", "free"))):
        for row in goal["trace"]:
            check(not any(int(row[name]) for name in others), (goal["id"], row))
        values = [int(row["x"], 2) for row in goal["trace"]]
        check(all(x > 4 and x % 2 for x in values) and
              all(x != y for x, y in zip(values, values[1:])), (goal["id"], values))


def many(exe):
    """More independent parts than solvers, two of which an assumption connects."""
    count = 40
    lanes = [f"""logic [2:0] n{i} = 0; always_ff @(posedge clk) if (e{i}) n{i} <= n{i} + 1;
      c{i}: cover property (@(posedge clk) n{i} == {1 + i % 7});""" for i in range(count)]
    inputs = ", ".join(f"e{i}" for i in range(count))
    report = run_case(exe, f"""module m(input logic clk, {inputs});
      {' '.join(lanes)}
      both: cover property (@(posedge clk) n3 == 3 && n17 == 3);
      turns: assume property (@(posedge clk) !e3 || !e17);
    endmodule""", 8, 0, ())
    found = {p["id"]: p["sample"] for p in report["properties"]}
    check(found == {f"c{i}": 1 + i % 7 for i in range(count)} | {"both": 6}, found)
    for p in report["properties"]:
        value = dict.fromkeys(range(count), 0)
        for row in p["trace"]:
            check(all(int(row[f"n{i}"], 2) == n for i, n in value.items()), (p["id"], row))
            check(not (row["e3"] and row["e17"]), (p["id"], row))
            value = {i: (n + row[f"e{i}"]) % 8 for i, n in value.items()}


def long(exe):
    """Each part of a long bound can end in its own way."""
    source = """module m(input logic clk, x, y);
      logic p = 0, q = 0; always_ff @(posedge clk) begin p <= x; q <= x; end
      logic [5:0] n = 0, k = 0, s = 0;
      always_ff @(posedge clk) begin n <= n + 1; if (y) k <= k + 1; s <= s + 1; end
      same: assert property (@(posedge clk) p == q);
      late: assert property (@(posedge clk) n != 20);
      far: cover property (@(posedge clk) k == 50);
      reached: cover property (@(posedge clk) k == 30);
      EXTRA
    endmodule"""
    for end in (40, 25, 35):
        extra = f"stop: assume property (@(posedge clk) s != {end});" if end < 40 else ""
        report = run_case(exe, source.replace("EXTRA", extra), 40, 2 if extra else 1,
                          ("--details",))
        found = {p["id"]: (p.get("sample"), p["checked_samples"]) for p in report["properties"]}
        check(found == {"same": (None, end), "late": (20, 21), "far": (None, end),
                        "reached": (30, 31) if end > 30 else (None, end)}, report)
        check(report.get("first_illegal") == (end if extra else None), report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay each witness with kirimasim")
    parser.add_argument("--smt", help="SMT-LIB 2 solver that repeats each query of a proof")
    parser.add_argument("--count", type=int, default=120)
    parser.add_argument("--seed", type=int, default=1224)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    links(exe)
    quiet(exe)
    many(exe)
    long(exe)
    supported(args)
    rng = random.Random(args.seed)
    counts = sum((generated(exe, rng, sim) for _ in range(args.count)), Counter())
    check(args.count < 120 or all(counts[name] for name in (
        "hits", "late hits", "misses", "triggers", "early ends")), counts)
    print(f"{args.count} designs with several parts checked: " +
          ", ".join(f"{count} {name}" for name, count in sorted(counts.items())))
    counts = sum((proofs(args, rng) for _ in range(args.count)), Counter())
    check(args.count < 120 or all(counts[name] for name in (
        "INVARIANT_FOUND", "FAILED", "INCONSISTENT", "ALL_UNSAT", "STEP_SAT", "BASE_FAILED")),
        counts)
    print("proofs of as many designs: " +
          ", ".join(f"{count} {name}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
