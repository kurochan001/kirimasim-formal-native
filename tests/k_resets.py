# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check k-induction with disable iff and asynchronous reset.

The reference runs reset edges, samples and checks one at a time, as in
async_reset.py, and enumerates the base, each step and every reachable state.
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

from async_reset import ATOMS, CANCEL, INPUTS, LEGAL, NEXT, Block, enter, observe
from k_together import end_of, expected, run
from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
# Assumptions about registers. Some of them end every path.
LIMITS = {"!q || x": lambda f: not f["q"] or f["x"], "!u || s": lambda f: not f["u"] or f["s"],
          "q != u || x": lambda f: f["q"] != f["u"] or f["x"],
          "!(q && u)": lambda f: not (f["q"] and f["u"]), "u == x": lambda f: f["u"] == f["x"],
          "!q || !r": lambda f: not f["q"] or not f["r"], "!q": lambda f: not f["q"],
          "u": lambda f: f["u"], "q == u && !x": lambda f: f["q"] == f["u"] and not f["x"]}
ENV, LEGAL = LEGAL, {**LEGAL, **LIMITS}
STATES = ("q", "u", "m")
SOURCES = {name: NEXT[name] for name in ("x", "!q", "q ^ x", "u", "q && !x", "r", "1'b1")}
CHECKED = ("q", "!q", "u", "x", "r", "!s", "q == u")
READ = "mem[x]"
RENAMED = {"mem[0]": "m"}


def names_in(*texts):
    """The signals that some expressions read. m is the word of the memory."""
    found = re.findall(r"\b(?:mem|[qursx])\b", " ".join(texts))
    return {"m" if name == "mem" else name for name in found}


# A checked term is an OR of one or two names.
TERMS = {names: lambda f, names=names: any(n == "1'b1" or ATOMS[n](f) for n in names)
         for n in (1, 2) for names in itertools.product((*CHECKED, "1'b1"), repeat=n)}


class Design:
    """Registers q and u with optional resets, and a word m that only x == 0 selects."""

    def __init__(self, rng):
        together = rng.random() < 0.4
        self.blocks = ([Block(rng, ["q", "u"], True)] if together else
                       [Block(rng, ["q"], True), Block(rng, ["u"])])
        for block in self.blocks:
            block.next = {name: rng.choice([*SOURCES, READ]) for name in block.next}
        self.initial = {name: rng.choice([None, 0, 1]) for name in ("q", "u")}
        self.enable, self.data = (rng.choice(list(SOURCES)) for _ in range(2))
        self.env = rng.choice(["1'b1", *(LIMITS if rng.random() < 0.5 else ENV)])
        self.pulsing = sorted({b.input for b in self.blocks if b.input})
        self.goals = {}
        self.lines = []
        for i in range(3):
            a, b, c = (rng.choice(CHECKED) for _ in range(3))
            if rng.random() < 0.3:
                a = "1'b1"
            text, lhs, rhs = rng.choice([
                (f"{b} || {c}", [], [(0, (b, c))]),
                (f"{a} |-> {b} || {c}", [(0, (a,))], [(0, (b, c))]),
                (f"{a} |=> {b} || {c}", [(0, (a,))], [(1, (b, c))]),
                (f"{a} |=> {b} || {c}", [(0, (a,))], [(1, (b, c))]),
                (f"{a} ##1 {c} |-> {b}", [(0, (a,)), (1, (c,))], [(0, (b,))])])
            clause = rng.choice([None, *CANCEL])
            disable = f"disable iff ({clause}) " if clause else ""
            self.lines.append(f"  p{i}: assert property (@(posedge clk) {disable}{text});")
            self.goals[f"p{i}"] = "assert", clause, lhs, rhs

    def source(self, rng):
        lines = [f"  logic {n}{'' if v is None else f' = {v}'};" for n, v in self.initial.items()]
        lines += ["  logic mem [0:0];", "  wire nr = !r;", "  wire ns = ~s;"]
        lines += ["  " + block.text(rng) for block in self.blocks]
        lines += [f"  always @(posedge clk) if ({self.enable}) mem[x] <= {self.data};",
                  f"  env: assume property (@(posedge clk) {self.env});", *self.lines]
        return "\n".join(["module m(input logic clk, r, s, x);", *lines, "endmodule", ""])

    def cone(self, goal):
        """What a goal depends on, with the assumption if it shares a signal."""
        reads = {"m": names_in(self.enable, self.data, "x")}
        for block in self.blocks:
            for name, expr in block.next.items():
                reads[name] = names_in(expr, block.input or "")

        def support(names):
            names = set(names)
            while more := set().union(*(reads.get(name, ()) for name in names)) - names:
                names |= more
            return names

        _, clause, lhs, rhs = goal
        result = support(names_in(clause or "", *(n for _, atom in lhs + rhs for n in atom)))
        limit = support(names_in(self.env))
        return result | limit if result & limit else result

    def after(self, frame):
        """Every state after the edge, before the inputs change."""
        options = []
        for block in self.blocks:
            for name, expr in block.next.items():
                if block.active(frame):
                    values = {block.values.get(name, frame[name])}
                elif expr == READ:
                    values = {False, True} if frame["x"] else {frame["m"]}
                else:
                    values = {bool(SOURCES[expr](frame))}
                options.append([(name, value) for value in values])
        word = bool(SOURCES[self.data](frame)) if SOURCES[self.enable](frame) and not frame["x"] \
            else frame["m"]
        return [{**dict(row), "m": word} for row in itertools.product(*options)]


class Explorer:
    """Run the design with some of its goals and remember each step."""

    def __init__(self, design, goals):
        self.design, self.memo = design, {}
        self.cones = {key: design.cone(goal) for key, goal in goals.items()}
        self.goals = {key: (kind, CANCEL[clause or "1'b0"], lhs, rhs)
                      for key, (kind, clause, lhs, rhs) in goals.items()}
        self.inputs = [dict(zip(INPUTS, map(bool, row)))
                       for row in itertools.product((0, 1), repeat=len(INPUTS))]

    def gaps(self, pulses=True):
        names = self.design.pulsing if pulses else []
        return [(i, tuple(c)) for i in range(len(self.inputs))
                for n in range(len(names) + 1) for c in itertools.combinations(names, n)]

    def move(self, values, pending, gap):
        """Return the sampled state, failures, successors and pending checks, or None."""
        key = values, pending, gap
        if key not in self.memo:
            inputs, pulses = self.inputs[gap[0]], gap[1]
            frame = enter(self.design.blocks, dict(zip(STATES, values)), inputs, pulses)
            result = None
            if LEGAL[self.design.env](frame):
                events, rest = observe(self.goals, pending, frame, TERMS)
                result = (tuple(frame[n] for n in STATES),
                          frozenset(e for e in events if e in self.goals),
                          [tuple(s[n] for n in STATES) for s in self.design.after(frame)], rest)
            self.memo[key] = result
        return self.memo[key]

    def starts(self):
        return frozenset(row for row in itertools.product((False, True), repeat=3)
                         if all(self.design.initial.get(n) in (None, v)
                                for n, v in zip(STATES, row)))

    def follow(self, values):
        moves = [self.move(values, frozenset(), gap) for gap in self.gaps()]
        return {row for m in moves if m for row in m[2]}

    def end(self):
        """The first sample that no legal path reaches, or None."""
        return end_of(self.starts(), self.follow)

    def shows(self, result):
        """Does some path from an initial state have the signals and pulses of a report?"""
        layer = self.starts()
        pulses = [(p["before_sample"], p["input"]) for p in result.get("reset_pulses", [])]
        for t, frame in enumerate(result["frames"]):
            frame = {RENAMED.get(name, name): bool(value) for name, value in frame.items()}
            here = tuple(sorted(name for at, name in pulses if at == t))
            following = set()
            for values, (index, pulsed) in itertools.product(layer, self.gaps()):
                moved = pulsed == here and self.move(values, frozenset(), (index, pulsed))
                if moved:
                    full = {**dict(zip(STATES, moved[0])), **self.inputs[index]}
                    if frame.items() <= full.items():
                        following |= set(moved[2])
            layer = following
        return bool(layer)

    def base(self, depth):
        """First failure of each goal. None as depth searches every reachable state."""
        first, layer, seen = {}, {(row, frozenset()) for row in self.starts()}, set()
        for t in itertools.count():
            if not layer or t == depth:
                return first
            seen |= layer
            following = set()
            for values, pending in layer:
                for gap in self.gaps():
                    moved = self.move(values, pending, gap)
                    if moved is None:
                        continue
                    _, broken, after, rest = moved
                    for key in broken:
                        first.setdefault(key, t)
                    following |= {(row, rest) for row in after}
            # Without a depth, stop when no new state or pending check appears.
            layer = following - seen if depth is None else following

    def step(self, k, history, pulses=True, path=None):
        """Goals that can fail after k successes. path fixes states, inputs and pulses."""
        return {key for key in self.goals if self.can_fail(key, k, history, pulses, path)}

    def can_fail(self, key, k, history, pulses, path):
        end = history + k
        # Only registers that the goal depends on make a state distinct.
        counted = [i for i, name in enumerate(STATES) if name in self.cones[key]]
        layer = {(frozenset(), row, frozenset())
                 for row in itertools.product((False, True), repeat=3)}
        for t in range(end + 1):
            following = set()
            gaps = [path[t][1]] if path else self.gaps(pulses and t > 0)
            for visited, values, pending in layer:
                for gap in gaps:
                    moved = self.move(values, pending, gap)
                    if moved is None or path and moved[0] != path[t][0]:
                        continue
                    state, broken, after, rest = moved
                    seen = tuple(state[i] for i in counted)
                    if t <= k and seen in visited:
                        continue
                    if t == end:
                        if key in broken:
                            return True
                    elif t < history or not broken:
                        following |= {(visited | {seen}, row, rest) for row in after}
            layer = following
        return False


def path_of(result):
    """Convert reported frames and pulses to the states and gaps of an Explorer."""
    pulses = {(p["input"], p["before_sample"]) for p in result.get("reset_pulses", [])}
    rows = []
    for t, frame in enumerate(result["frames"]):
        index = sum(frame[name] << (len(INPUTS) - 1 - i) for i, name in enumerate(INPUTS))
        rows.append((tuple(bool(frame[n]) for n in ("q", "u", "mem[0]")),
                     (index, tuple(sorted(name for name, at in pulses if at == t)))))
    return rows, pulses


def without(rows, pulse):
    return [(state, (index, tuple(n for n in names if (n, t) != pulse)))
            for t, (state, (index, names)) in enumerate(rows)]


def hidden(design, frames, pulses, t):
    """The registers whose value from outside the memory shows in the next frame."""
    now, later = frames[t], frames[t+1]
    for block in design.blocks:
        for name, expr in block.next.items():
            if expr == READ and now["x"] and not block.active(now):
                acts = block.active(later) or (block.input, t + 1) in pulses
                if not acts or name not in block.values:
                    yield name


def reduced(goal):
    """1'b1 |=> P needs no history unless a disable condition looks back."""
    kind, clause, lhs, rhs = goal
    if clause in (None, "1'b0") and lhs == [(0, ("1'b1",))] and rhs[0][0] == 1:
        return kind, None, [], [(0, rhs[0][1])]
    return goal


def duration(goal):
    return (goal[2][-1][0] if goal[2] else 0) + goal[3][-1][0]


def generated(exe, rng, counts, sim, smt):
    k = rng.randint(1, 3)
    # Most random designs fail in the base. Draw again to see more of the others.
    for _ in range(rng.choice((1, 6))):
        design = Design(rng)
        labels = sorted(rng.sample(sorted(design.goals), rng.choice((1, 2, 2, 3))))
        goals = {key: design.goals[key] for key in labels}
        first = max(map(duration, goals.values()))
        whole = Explorer(design, goals)
        base = whole.base(first + k)
        if not base:
            break
    text = design.source(rng)
    steps = {key: reduced(goal) for key, goal in goals.items()}
    history = max(map(duration, steps.values()))
    inductive = Explorer(design, steps)
    step = inductive.step(k, history)
    quiet = inductive.step(k, history, pulses=False)
    end = whole.end()
    status = expected(base, step, end, first + k)
    r, checks = run(exe, text, k, labels, "--query-timeout-ms", "20000", smt=smt)
    check(r and r["status"] == status and
          r.get("first_illegal") == (end if status == "INCONSISTENT" else None),
          (text, k, labels, status, end, base, step, r, checks))
    check(r["first_sample"] == first and r.get("step_history_samples", 0) == history, (text, r))
    for key in labels:
        got = checks[key]
        check(got["base"].get("sample") == base.get(key) and
              (got["step"]["status"] == "SAT") == (key in step), (text, k, labels, key, step, got))
        if key in step:
            result = got["step"]
            rows, pulses = path_of(result)
            check(len(rows) == history + k + 1 and
                  key in inductive.step(k, history, path=rows), (text, k, labels, key, got))
            # List pulses only if the step needs one, and then only necessary ones.
            check(bool(pulses) == (key not in quiet), (text, k, labels, key, got))
            for pulse in pulses:
                check(key not in inductive.step(k, history, path=without(rows, pulse)),
                      (text, k, labels, key, pulse, got))
            unknown = {read["sample"] for read in result.get("unknown_reads", [])}
            needed = {t for t in range(len(rows) - 1)
                      if list(hidden(design, result["frames"], pulses, t))}
            check(unknown == needed, (text, k, labels, key, needed, got))
            counts["steps with a pulse"] += bool(pulses)
            counts["steps with an unknown value"] += bool(unknown)
    if status == "ALL_UNSAT":
        check(not whole.base(None), (text, k, labels))
        counts["unsafe without disable iff"] += bool(Explorer(design, {
            key: (kind, None, lhs, rhs) for key, (kind, _, lhs, rhs) in goals.items()}).base(None))
        if "frames" in r["legal_paths"]:
            # The loop has only the signals that the assumption depends on.
            limit = design.cone(("assume", None, [], [(0, (design.env,))]))
            check(whole.shows(r["legal_paths"]) and all(
                {RENAMED.get(name, name) for name in frame} == limit
                for frame in r["legal_paths"]["frames"]), (text, k, labels, limit, r))
            counts["loops"] += 1
    counts[status] += 1
    counts["ends after the base"] += status == "INCONSISTENT" and end >= first + k
    if sim and status == "BASE_FAILED":
        counts["replayed"] += replay(exe, sim, text, k, labels, base, checks)


def replay(exe, sim, text, k, labels, base, checks):
    """Replay each base failure. Return how many need no value from outside the memory."""
    verified = 0
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "dut.sv", Path(tmp) / "proof"
        sv.write_text(text)
        subprocess.run([exe, *(part for name in labels for part in ("--k-induct", name)), "m",
                        str(k), sv, out], capture_output=True, timeout=60)
        for name in base:
            deposits = [part for state in ("q", "u", "mem[0]") for part in ("--deposit", state)]
            proc = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                                   out / "k-induction.json", name, Path(tmp) / name, "--sim", sim,
                                   "--source", sv, *deposits],
                                  capture_output=True, text=True, timeout=75)
            unknown = "unknown_reads" in checks[name]["base"]
            check(proc.returncode == (2 if unknown else 0), (text, k, name, proc))
            verified += not unknown
    return verified


def directed(exe):
    # A reset that is visible in the first frame has already cleared q. Without
    # this rule w could copy a value that no real path holds during a reset.
    start = """module m(input logic clk, rst, d);
      logic q, w, was;
      always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else q <= d;
      always_ff @(posedge clk) begin w <= q; was <= rst; end
      logic valid = 0;
      always_ff @(posedge clk) valid <= 1;
      p: assert property (@(posedge clk) !valid || !(was && w));
      up: assert property (@(posedge clk) 1'b1 |=> valid);
    endmodule"""
    for labels in (["p", "up"], ["p"]):
        r, _ = run(exe, start, 1, labels)
        check(r["status"] == "ALL_UNSAT", (labels, r))

    # The condition cancels the attempt that starts under reset, one sample before
    # q is checked. Checking q alone at one sample would miss that.
    delayed = """module m(input logic clk, rst);
      logic q = 0;
      always_ff @(posedge clk) q <= rst;
      p: assert property (@(posedge clk) disable iff (rst) 1'b1 |=> !q);
      bare: assert property (@(posedge clk) 1'b1 |=> !q);
    endmodule"""
    r, _ = run(exe, delayed, 1, ["p"])
    check(r["status"] == "ALL_UNSAT" and r["step_history_samples"] == 1, r)
    r, checks = run(exe, delayed, 1, ["p", "bare"])
    check(r["status"] == "BASE_FAILED" and checks["p"]["base"]["status"] == "UNSAT", r)

    # Only a pulse between the edges breaks the count, and disable iff covers it.
    counter = """module m(input logic clk, rst);
      logic [1:0] n = 2;
      always_ff @(posedge clk or negedge rst) if (!rst) n <= 0; else n <= n + 1;
      high: assume property (@(posedge clk) rst);
      up: assert property (@(posedge clk) n == 2 |=> n == 3);
      safe: assert property (@(posedge clk) disable iff (!rst) n == 2 |=> n == 3);
    endmodule"""
    r, checks = run(exe, counter, 1, ["up", "safe"])
    pulse = [{"input": "rst", "before_sample": 1}]
    check(r["status"] == "BASE_FAILED" and checks["up"]["base"]["reset_pulses"] == pulse and
          checks["safe"]["base"]["status"] == checks["safe"]["step"]["status"] == "UNSAT", r)
    check(run(exe, counter, 1, ["safe"])[0]["status"] == "ALL_UNSAT", counter)

    # The pulse that clears z also hides the value q took from outside the memory.
    hides = """module m(input logic clk, rst, x);
      logic mem [0:0]; logic q, z;
      always_ff @(posedge clk or posedge rst)
        if (rst) begin q <= 0; z <= 0; end else begin q <= mem[x]; z <= 1; end
      always_ff @(posedge clk) mem[0] <= q;
      low: assume property (@(posedge clk) !rst);
      p: assert property (@(posedge clk) x |=> z);
    endmodule"""
    r, checks = run(exe, hides, 1, ["p"])
    step = checks["p"]["step"]
    check(step["reset_pulses"] == [{"input": "rst", "before_sample": 2}] and step["frames"][1]["x"]
          and {"memory": "mem", "sample": 1} not in step.get("unknown_reads", []), r)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1224)
    parser.add_argument("--smt", help="SMT-LIB 2 solver that repeats each query, as yices-smt2")
    parser.add_argument("--sim", type=Path, help="replay each base failure with kirimasim")
    args = parser.parse_args()
    directed(args.native)
    rng, counts = random.Random(args.seed), Counter()
    for _ in range(args.count):
        generated(args.native, rng, counts, args.sim and args.sim.resolve(), args.smt)
    print(args.count, "k-induction designs with resets checked", json.dumps(counts))


if __name__ == "__main__":
    main()
