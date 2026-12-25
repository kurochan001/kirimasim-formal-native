# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check disable iff with conditions that read several signals.

A reference steps all attempts through all input histories. An attempt is canceled if its
condition is true once all signals have settled: after an edge, after the inputs have changed and
while an input has a pulse. In between, the signals change one after another. If the report does
not say "may_be_canceled", no order of these changes may ever make the condition true. A second
reference tries all orders, with a delay in each gate and with all values that a block assigns.
"""
import argparse
import itertools
import json
import random
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from combinational import test
from random_diff import check

DEPTH = 5
REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
INPUTS = ("rst", "a", "b")
OPERATORS = {"&": lambda x, y: x & y, "|": lambda x, y: x | y, "^": lambda x, y: x ^ y,
             "==": lambda x, y: x == y}


class Expr:
    """A random expression of single bits."""
    def __init__(self, rng, names, depth):
        self.parts, self.kind = (), None
        if depth == 0 or rng.random() < 0.2:
            self.name = rng.choice(names)
            self.text = self.name
            return
        self.name, self.kind = None, rng.choice(["!", "?", *OPERATORS, *OPERATORS])
        self.parts = [Expr(rng, names, depth - 1) for _ in range({"!": 1, "?": 3}.get(self.kind, 2))]
        texts = [p.text for p in self.parts]
        self.text = (f"(!{texts[0]})" if self.kind == "!" else f"({texts[0]} ? {texts[1]} : {texts[2]})"
                     if self.kind == "?" else f"({texts[0]} {self.kind} {texts[1]})")

    @staticmethod
    def parse(text):
        """A signal, its negation, such as "(!rst)", or the constant 1'b1."""
        result = Expr(random.Random(0), [text.strip("(!)")], 0)
        if text.startswith("(!"):
            inner, result = result, Expr(random.Random(0), [""], 0)
            result.name, result.kind, result.parts, result.text = None, "!", (inner,), text
        return result

    def __call__(self, values):
        if self.name:
            return self.name == "1'b1" or values[self.name]
        if self.kind == "!":
            return not self.parts[0](values)
        if self.kind == "?":
            return self.parts[1 if self.parts[0](values) else 2](values)
        return bool(OPERATORS[self.kind](*(p(values) for p in self.parts)))

    def reads(self):
        if self.name:
            return {self.name} - {"1'b1"}
        return set().union(*(p.reads() for p in self.parts))


class Design:
    def __init__(self, rng):
        self.registers = ["q", "r", "s"][:rng.randint(1, 3)]
        self.first = {n: rng.random() < 0.5 for n in self.registers}
        leaves = [*INPUTS, *self.registers]
        # The value for each register, and maybe a second assignment under a condition.
        self.next = {n: (Expr(rng, leaves, 2), (Expr(rng, leaves, 1), Expr(rng, leaves, 1))
                         if rng.random() < 0.2 else None) for n in self.registers}
        self.reset = rng.choice([None, "rst", "rst", "rst | a", "rst & a"])
        self.resets = self.registers[:rng.randint(1, len(self.registers))] if self.reset else []
        # In some designs all conditions follow one signal, maybe along several paths.
        self.single = rng.random() < 0.25
        if self.single:
            leaves = [rng.choice(leaves)]
        # Continuous assignments and blocks, as lists of (signal, condition, value). A block
        # assigns each of its signals in any case, and maybe again later under a condition.
        self.logic, names, wires = [], list(leaves), ["w", "x", "y", "z"][:rng.randint(0, 4)]
        while wires:
            if rng.random() < 0.5:
                n = wires.pop()
                self.logic.append((False, [(n, None, Expr(rng, names, rng.randint(0, 2)))]))
                names.append(n)
                continue
            own, wires = wires[-rng.randint(1, 3):], wires[:-3]
            body = []
            for n in own:
                body.append((n, None, Expr.parse("1'b1") if rng.random() < 0.2 else
                             Expr(rng, names, rng.randint(0, 2))))
                names.append(n)
            for _ in range(rng.randint(0, 2)):
                body.append((rng.choice(own), Expr(rng, names, 1), Expr(rng, names, 1)))
            self.logic.append((True, body))
        self.names = names
        self.assumed = Expr(rng, INPUTS, 1) if rng.random() < 0.2 else None
        if self.reset and rng.random() < 0.5:
            # Only a pulse can reset then.
            self.assumed = Expr.parse(f"(!{rng.choice(['rst', 'a']) if '&' in self.reset else 'rst'})")
        self.goals = [self.goal(rng, names, f"g{i}") for i in range(4)]

    def goal(self, rng, names, label):
        off = Expr(rng, names, rng.randint(1, 3))
        kind = rng.choice(["assert", "assert", "cover", "open"])
        some = self.registers if rng.random() < 0.3 else [*INPUTS, *self.registers, *names]
        a, b, c = (Expr(rng, some, 1) for _ in range(3))
        gap = rng.randint(1, 2)
        text = {"assert": f"{a.text} ##{gap} {b.text} |-> {c.text}",
                "cover": f"{a.text} ##{gap} {b.text}", "open": f"{a.text} ##[1:$] {b.text} |-> {c.text}"}
        return dict(label=label, kind=kind, off=off, a=a, b=b, c=c, gap=gap,
                    text=f"{'cover' if kind == 'cover' else 'assert'} property (@(posedge clk) "
                         f"disable iff ({off.text}) {text[kind]});")

    def source(self, clocks="input logic clk", more=""):
        lines = [f"module m({clocks}, rst, a, b);"]
        lines += [f"  logic {n} = {int(self.first[n])};" for n in self.registers]
        if self.reset and self.reset != "rst":
            lines.append(f"  wire off = {self.reset};")
        for n in self.registers:
            value, second = self.next[n]
            body = f"{n} <= {value.text};" + (f" if ({second[0].text}) {n} <= {second[1].text};"
                                              if second else "")
            if n in self.resets:
                name = "rst" if self.reset == "rst" else "off"
                body = f"if ({name}) {n} <= {int(self.first[n])}; else begin {body} end"
                lines.append(f"  always_ff @(posedge clk or posedge {name}) {body}")
            else:
                lines.append(f"  always_ff @(posedge clk) begin {body} end")
        for block, body in self.logic:
            for n in dict.fromkeys(n for n, _, _ in body):
                lines.append(f"  {'logic' if block else 'wire'} {n};")
            text = " ".join((f"if ({when.text}) " if when else "") + f"{n} = {value.text};"
                            for n, when, value in body)
            lines.append(f"  always_comb begin {text} end" if block else f"  assign {text}")
        if self.assumed:
            lines.append(f"  env: assume property (@(posedge clk) {self.assumed.text});")
        lines += [f"  {g['label']}: {g['text']}" for g in self.goals]
        return "\n".join([*lines, more, "endmodule", ""])

    def settled(self, values):
        values = dict(values)
        for _, body in self.logic:
            for n, when, value in body:
                if not when or when(values):
                    values[n] = value(values)
        return values

    def active(self, inputs):
        return {None: False, "rst": inputs["rst"], "rst | a": inputs["rst"] or inputs["a"],
                "rst & a": inputs["rst"] and inputs["a"]}[self.reset]

    def after(self, registers, inputs):
        """The registers after an edge."""
        values = {**registers, **inputs}
        result = {}
        for n, (value, second) in self.next.items():
            result[n] = value(values)
            if second and second[0](values):
                result[n] = second[1](values)
            if n in self.resets and self.active(inputs):
                result[n] = self.first[n]
        return result

    def moments(self):
        """What can happen between two samples: sets of inputs that leave their value together."""
        if self.reset == "rst":
            return [(), (("rst",),)]
        if self.reset == "rst | a":
            return [(), (("rst",),), (("a",),), (("rst",), ("a",))]
        if self.reset:
            some = [("rst",), ("a",), ("rst", "a")]
            return [c for r in range(3) for c in itertools.combinations(some, r)]
        return [()]

    def arrive(self, registers, before, inputs, moments):
        """The registers at the next sample."""
        active = self.active(inputs) or any(self.active(flipped(inputs, m)) for m in moments)
        return {n: self.first[n] if active and n in self.resets else v for n, v in registers.items()}

    def canceled(self, off, registers, before, inputs, moments):
        """Whether the condition is true once everything has settled between two samples."""
        def true(some):
            return off(self.settled({**registers, **some}))
        if true(inputs):
            return True
        if self.reset == "rst & a":
            return any(true(flipped(inputs, m)) for m in moments)
        # Pulses of single inputs come before or after the others change.
        return any(true(flipped(inputs, m)) and true({**before, m[0]: not inputs[m[0]]})
                   for m in moments)

    def legal(self, inputs):
        return not self.assumed or self.assumed(inputs)


def flipped(inputs, names):
    return {n: v != (n in names) for n, v in inputs.items()}


def key(values):
    return tuple(sorted(values.items()))


def progress(design, goal, stage, registers, inputs):
    """The next stage of an attempt at a sample, or "hit" or "over"."""
    values = design.settled({**registers, **inputs})
    if stage == 0:
        return 1 if goal["a"](values) else "over"
    if goal["kind"] == "open":
        return "hit" if goal["b"](values) and not goal["c"](values) else 1
    if stage < goal["gap"]:
        return stage + 1
    return "hit" if goal["b"](values) and (goal["kind"] == "cover" or not goal["c"](values)) else "over"


def reference(design):
    """The first sample at which each goal happens. An attempt is a stage beside the state."""
    every = [dict(zip(INPUTS, v)) for v in itertools.product((False, True), repeat=3)]
    every = [i for i in every if design.legal(i)]
    first = {}
    if not every:
        return None
    # The registers after the edge, the inputs there and an open attempt as (goal, stage).
    layer = {}
    for t in range(DEPTH):
        new = {}
        if t == 0:
            arrivals = []
            for inputs in every:
                arrivals.append((dict(design.first), None, inputs, (), None))
        else:
            arrivals = [(dict(r), dict(i), inputs, moments, attempt) for r, i, attempt in layer
                        for inputs in every for moments in design.moments()]
        for registers, before, inputs, moments, attempt in arrivals:
            if before is not None:
                registers = design.arrive(registers, before, inputs, moments)
            after = design.after(registers, inputs)
            stages = [(g, 0) for g in range(len(design.goals))] if attempt is None else [attempt]
            if attempt is None:
                new[key(after), key(inputs), None] = True
            for g, stage in stages:
                goal = design.goals[g]
                if goal["label"] in first:
                    continue
                if stage and design.canceled(goal["off"], registers, before, inputs, moments):
                    continue
                if goal["off"](design.settled({**after, **inputs})):
                    continue
                then = progress(design, goal, stage, registers, inputs)
                if then == "hit":
                    first[goal["label"]] = t
                elif then != "over":
                    new[key(after), key(inputs), (g, then)] = True
        layer = new
    return first


def flickers(design, off, start, end, passing):
    """Whether some order of changes makes the condition true for a moment.

    Signals change from one set of values to another. Each wire follows some time after its
    inputs, and a block shows each value that it assigns. "passing" has values in between."""
    changing = [n for n in start if passing.get(n) or start[n] != end[n]]
    routes = {n: [*passing.get(n, []), end[n]] for n in changing}
    first = design.settled(start)
    order = list(first)
    # A change of what a block reads starts it, but not of what it assigns itself.
    starts = [block and set().union(*(e.reads() for _, when, value in body for e in (when, value)
                                      if e)) - {n for n, _, _ in body}
              for block, body in design.logic]

    def woken(waiting, before, after):
        changed = {n for n in order if before[n] != after[n]}
        return tuple(sorted({*waiting, *(k for k, reads in enumerate(starts)
                                         if reads and reads & changed)}))
    todo = [(tuple(first[n] for n in order), (0,) * len(changing), ())]
    seen = set(todo)
    while todo:
        values, steps, waiting = todo.pop()
        now = dict(zip(order, values))
        if off(now):
            return True
        options = []
        for k, n in enumerate(changing):
            if steps[k] < len(routes[n]):
                changed = {**now, n: routes[n][steps[k]]}
                options.append((changed, steps[:k] + (steps[k] + 1,) + steps[k + 1:],
                                woken(waiting, now, changed)))
        for k, (block, body) in enumerate(design.logic):
            if block and k not in waiting:
                continue
            changed = dict(now)
            for n, when, value in body:
                if not when or when(changed):
                    changed[n] = value(changed)
                    if off(changed):
                        return True
            options.append((changed, steps, woken((w for w in waiting if w != k), now, changed)))
        for changed, further, rest in options:
            state = tuple(changed[n] for n in order), further, rest
            if state not in seen:
                seen.add(state)
                todo.append(state)
    return False


def confirm(design, goal, entry):
    """Follow a witness. Return whether some order of changes could cancel its attempts."""
    rows = [{n: bool(v) for n, v in row.items()} for row in entry["trace"]]
    pulses = {}
    for p in entry.get("reset_pulses", []):
        pulses.setdefault(p["before_sample"], {}).setdefault(p.get("moment", p["input"]), []).append(
            p["input"])
    frames, registers = [], dict(design.first)
    for t, row in enumerate(rows):
        inputs = {n: row[n] for n in INPUTS}
        moments = tuple(tuple(m) for m in pulses.get(t, {}).values())
        if t:
            registers = design.arrive(frames[-1][3], frames[-1][1], inputs, moments)
        check(all(registers[n] == row[n] for n in registers) and design.legal(inputs), entry)
        frames.append((registers, inputs, moments, design.after(registers, inputs)))
    end, results = len(rows) - 1, []
    for start in range(end):
        stage = 0
        for t in range(start, end + 1):
            registers, inputs, moments, after = frames[t]
            if t > start and design.canceled(goal["off"], registers, frames[t - 1][1], inputs, moments):
                break
            if goal["off"](design.settled({**after, **inputs})):
                break
            stage = progress(design, goal, stage, registers, inputs)
            if stage in ("hit", "over"):
                break
        if stage != "hit" or t != end:
            continue
        brief = False
        for t in range(start + 1, end + 1):
            registers, inputs, moments, after = frames[t]
            _, before, _, last = frames[t - 1]
            visits = {n: [not inputs[n]] for m in moments for n in m}
            brief = brief or flickers(design, goal["off"], {**last, **before},
                                      {**registers, **inputs}, visits)
            values = {**registers, **inputs}
            twice = {n: [value(values)] for n, (value, second) in design.next.items()
                     if second and second[0](values)
                     and not (n in design.resets and design.active(inputs))}
            brief = brief or flickers(design, goal["off"], values, {**after, **inputs}, twice)
        results.append(brief)
    check(results, (goal, entry))
    return all(results)


def verdicts(exe, source, folder, name, *options, depth=DEPTH):
    path = folder / f"{name}.sv"
    path.write_text(source)
    command = [exe, *options, path] if options else [exe, "--details", "m", str(depth), path]
    run = subprocess.run([*command, folder / name], text=True, capture_output=True, timeout=120)
    where = folder / name / "report.json"
    report = json.loads(where.read_text()) if where.exists() else None
    check(run.returncode in (0, 1, 4) or "a proof cannot follow" in run.stderr,
          (source, options, run.stdout, run.stderr))
    return run.stdout.strip(), report


def replay(sim, folder, label):
    run = subprocess.run([sys.executable, "-B", REPLAY, folder / "m/report.json", label,
                          folder / f"replay_{label}", "--sim", sim, "--source", folder / "m.sv"],
                         text=True, capture_output=True, timeout=90)
    return run


def generated(exe, rng, sim, counts):
    design = Design(rng)
    first = reference(design)
    if first is None:
        return
    source = design.source()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        _, report = verdicts(exe, source, tmp, "m")
        found = {p["id"]: p.get("sample") for p in report["properties"]}
        check(found == {g["label"]: first.get(g["label"]) for g in design.goals},
              f"{source}{first}\n{found}")
        for goal, entry in zip(design.goals, report["properties"]):
            label = goal["label"]
            if "trace" not in entry:
                counts["goals that never happen"] += 1
                continue
            brief, marked = confirm(design, goal, entry), "may_be_canceled" in entry
            check(marked or not brief, f"{source}{label} {entry}")
            counts["marked, with an order that cancels" if brief else
                   "marked, without such an order" if marked else "hits without a mark"] += 1
            if sim:
                run = replay(sim, tmp, label)
                check(marked or run.returncode == 0, f"{source}{label} {entry} {run.stderr}")
                counts["marked and not replayed" if run.returncode else "replayed"] += 1
        if rng.random() < 0.3:
            proofs(exe, design, source, tmp, first, counts)
        if rng.random() < 0.3:
            # Another clock without an edge changes nothing, but needs registers for the attempts.
            other = design.source("input logic clk, other",
                                  "  still: assume property (@(posedge other) 0);")
            _, second = verdicts(exe, other, tmp, "two")
            check({p["id"]: p.get("sample") for p in second["properties"]} == found, other)
            counts["with a second clock"] += 1


def proofs(exe, design, source, tmp, first, counts):
    for goal in design.goals:
        if goal["kind"] == "cover":
            continue
        label = goal["label"]
        # No state needs more than eight steps to be reached.
        _, report = verdicts(exe, source, tmp, f"long_{label}", depth=14)
        at = next(p.get("sample") for p in report["properties"] if p["id"] == label)
        step, _ = verdicts(exe, source, tmp, f"k_{label}", "--k-induct", label, "m", "2")
        check(step in ("", "STEP_SAT") or (step == "ALL_UNSAT") == (at is None),
              f"{source}{label} {at} {step}")
        counts[f"k-induction {step or 'rejected'}"] += 1
        verdict, _ = verdicts(exe, source, tmp, f"i_{label}", "--find-invariant", label, "m")
        check(verdict in ("", "INVARIANT_FOUND" if at is None else "FAILED"),
              f"{source}{label} {at} {verdict}")
        counts["searches" if verdict else "searches rejected"] += 1


def directed(exe):
    """Paths on which no order can cancel the check, and paths on which some order always can."""
    head = "module m(input logic clk, a, b); logic p = 0, q = 0; " \
           "always_ff @(posedge clk) begin p <= 1; q <= p; end "
    for body, sample, marked in (
            # The input falls first, and only then the register rises.
            ("disable iff (a && q) a ##1 !a", 1, False),
            ("disable iff (a && b) (a && !b) ##1 (!a && b)", 1, True),
            ("disable iff (a && b) a ##1 !a", 1, False),
            # Both registers change at one edge.
            ("disable iff (p && !q) (!p && a) ##2 a", None, None),
            ("disable iff (p ? q : a) (!p && a) ##1 b", None, None),
            ("disable iff (p ? a : b) (!p && !b) ##1 !b", 1, False),
            ("disable iff (p ? a : b) (!p && !b) ##1 b", 1, False),
            ("disable iff (p ? a ^ b : q) (a && b) ##1 !b", 1, True),
            ("disable iff (q ? a : a) !a ##2 !a", 2, False),
            # The selected value is the same at the end, but not on the way.
            ("disable iff ((a ^ b) ? p : !p) (!a && !b) ##1 (a && b)", 1, True),
            # Only the start of an attempt that goes on for long.
            ("disable iff (a && b) (!p && a && !b) ##1 (!a && b) ##[1:$] a", 2, True)):
        expect(exe, f"{head} g: cover property (@(posedge clk) {body}); endmodule\n", sample, marked)

    # A block can show a value of its own again when an unrelated signal starts it.
    block = "logic w, v; always_comb begin w = 1; if (a) w = 0; v = b; end "
    for body, sample, marked in (("(a && b) ##1 (a && !b)", 1, True), ("(a && b) ##1 a", 1, False),
                                 ("a ##1 !a", None, None)):
        expect(exe, f"{head} {block} g: cover property (@(posedge clk) disable iff (w) {body}); "
               "endmodule\n", sample, marked)

    # One signal along two paths of different length.
    for body, sample, marked in (("!a ##1 a", 1, True), ("a ##1 !a", 1, True), ("a ##1 a", 1, False)):
        expect(exe, f"{head} wire n = !a; g: cover property (@(posedge clk) disable iff (a && n) "
               f"{body}); endmodule\n", sample, marked)

    # Only a pulse can reset the register. The input a changes before or after it.
    for reset, off, body, sample, marked in (
            ("rst", "rst && a", "(r && !a) ##1 (!r && a)", 1, True),
            ("rst", "rst && a", "(r && a) ##1 (!r && !a)", 1, True),
            ("rst", "rst && a", "(r && a) ##1 (!r && a)", None, None),
            ("rst", "rst && a", "(r && !a) ##1 (!r && !a)", 1, False),
            ("rst", "rst && r", "r ##1 !r", 1, True),
            ("rst && a", "rst && a", "r ##1 !r", None, None),
            ("rst && a", "rst && !a", "(r && a) ##1 (!r && a)", 1, False)):
        source = ("module m(input logic clk, rst, a); logic r = 1; wire off; assign off = "
                  f"{reset}; always_ff @(posedge clk or posedge off) if (off) r <= 0; else r <= 1; "
                  "env: assume property (@(posedge clk) !rst); ")
        expect(exe, f"{source} g: cover property (@(posedge clk) disable iff ({off}) {body}); "
               "endmodule\n", sample, marked)
        first, last = body.split(" ##1 ")
        expect(exe, f"{source} g: assert property (@(posedge clk) disable iff ({off}) {first} |=> "
               f"!({last})); endmodule\n", sample, marked)

    test(exe, "module m(input logic clk, a, b); env: assume property (@(posedge clk) "
         "disable iff (a && b) a |=> b); g: cover property (@(posedge clk) a); endmodule\n",
         2, message="disable iff across samples requires an OR of terms")


def expect(exe, source, sample, marked):
    with tempfile.TemporaryDirectory() as tmp:
        _, report = verdicts(exe, source, Path(tmp), "m")
    entry = next(p for p in report["properties"] if p["id"] == "g")
    check((entry.get("sample"), entry.get("may_be_canceled", False)) == (sample, bool(marked)),
          (source, entry))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--sim", type=Path, help="replay the witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe, rng, counts = args.exe.resolve(), random.Random(args.seed), Counter()
    directed(exe)
    for _ in range(args.count):
        generated(exe, rng, args.sim, counts)
    print(", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
