# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check designs that end the simulation with $finish or $fatal.

The checker goes on after such a call, as hardware does. So the calls may not change a verdict or a
sample. A witness on which the simulation ends too early has the mark "simulation_ends", and it may
have it only if no other path to the same sample can do without. Random designs have calls in
processes, tasks, loops and in the actions of assertions and covers. An interpreter follows all of
their paths and tells what each mark has to be, also in proofs. Designs of other tests get a
process with a call. For each goal the mark must be there exactly if an assumption against this
call makes the goal later or impossible. With --sim each witness without the mark is replayed, and
each one with it has to end the simulator at the sample and the line that the report names.
"""
import argparse
import importlib.util
import itertools
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import both_edges
import clock_muxes
import gated_clocks
import register_clocks
import selected_clocks
import several_clocks
from disable import rejected as rejects
from random_diff import check
from skip import run as run_design
from top_interfaces import HEAD, ports_of

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
INPUTS = ("a", "b", "c")


def evaluate(e, env):
    op, *args = e
    if op == "name":
        return env[args[0]]
    if op == "!":
        return not evaluate(args[0], env)
    left, right = (evaluate(arg, env) for arg in args)
    return {"&&": left and right, "||": left or right, "^": left != right}[op]


def text(e):
    op, *args = e
    if op == "name":
        return "(i == 1)" if args[0] == "i" else args[0]
    return f"!{text(args[0])}" if op == "!" else f"({text(args[0])} {op} {text(args[1])})"


class Action:
    """What follows an assertion or a cover. "call" is its call that ends the simulation."""

    def __init__(self, rng, often, cover, deferred=False):
        calls = ["$finish;", "$finish(2);"] + ["$fatal(1, \"x\");", "$fatal;"] * (not cover)
        if not deferred:
            # The action of a deferred check is a single call.
            calls += ['begin $display("x"); $finish; end', "begin $finish; $finish(2); end"]
            calls += ['begin $error("x"); $fatal(0); end'] * (not cover)
        others = ["", "", "$stop;"] + ['$error("x");'] * (not cover)
        self.text = rng.choice(calls if rng.random() < often else others)
        found = re.search(r"\$(finish|fatal)", self.text)
        self.call = found and found[0]
        # The simulator reports no failure if the action does not.
        self.silent = not cover and self.text == "$stop;"

    def line(self, cover):
        return ";" if not self.text else " " + self.text if cover else " else " + self.text


class Design:
    def __init__(self, rng):
        self.rng, self.often = rng, rng.choice([0.05, 0.15, 0.4])
        # The last input can be an X instead, which has any value and is in no trace.
        self.open = rng.random() < 0.3
        self.registers = {f"q{i}": rng.choice([0, 0, 1, None]) for i in range(rng.randint(1, 3))}
        self.lines, self.sites, self.goals, self.tasks = [], {}, {}, []
        # Numbers for the statements of a process in the order in which it runs them.
        self.order, self.labels = {}, itertools.count()
        self.assumed = [self.expr(1, INPUTS[:3 - self.open]) for _ in range(rng.choice([0, 0, 1]))]
        # An assumption must leave some input.
        self.assumed = [("||", e, ("!", ("name", "a"))) for e in self.assumed]
        owners = list(self.registers)
        rng.shuffle(owners)
        self.processes = []
        for _ in range(rng.randint(1, 3)):
            own = [owners.pop() for _ in range(rng.randint(0, len(owners)))]
            self.processes.append(self.body(own, 3))
        self.processes[-1] += [self.assign(name) for name in owners]
        self.concurrent = [self.property() for _ in range(rng.randint(1, 4))]
        self.write()
        for process in self.processes:
            self.number(process, itertools.count(), ())

    def expr(self, depth=2, names=None):
        rng = self.rng
        names = names or (*INPUTS, *self.registers)
        if not depth or rng.random() < 0.3:
            leaf = ("name", rng.choice(names))
            return leaf if rng.random() < 0.7 else ("!", leaf)
        return (rng.choice(["&&", "||", "^"]), self.expr(depth - 1, names),
                self.expr(depth - 1, names))

    def assign(self, name):
        return ["assign", name, self.expr()]

    def body(self, own, depth, inside=(), task=False):
        """The statements of a process. In a loop an expression can read its variable."""
        rng, result = self.rng, [self.assign(name) for name in own]
        names = (*INPUTS, *self.registers, *inside)
        for _ in range(rng.randint(1, 3)):
            r = rng.random()
            if rng.random() < self.often:
                result.append(["finish", rng.choice(["$finish;", "$finish();", "$finish(0);"])])
            elif r < 0.1:
                result.append(["print", rng.choice(["$stop;", '$display("%b", a);'])])
            elif r < 0.5 and not task:
                cover = rng.random() < 0.3
                label = f"n{next(self.labels)}"
                when = rng.choice(["", "", "", "#0 ", "final "])
                goal = {"kind": "cover" if cover else "assert", "process": True,
                        "deferred": bool(when), "test": self.expr(2, names),
                        "action": Action(rng, self.often, cover, bool(when))}
                self.goals[label] = goal
                result.append(["check", label, when, goal])
            elif r < 0.55 and depth and not task:
                name = f"t{len(self.tasks)}"
                self.tasks.append((name, self.body([], 1, task=True)))
                result.append(["call", name])
            elif r < 0.65 and depth and not inside:
                result.append(["loop", self.body([], 0, ("i",), task)])
            elif r < 0.75 and depth:
                result.append(["case", self.expr(1, names), self.expr(1, names),
                               [self.body([], depth - 1, inside, task) for _ in range(3)]])
            elif depth:
                other = self.body([], depth - 1, inside, task) if rng.random() < 0.5 else []
                result.append(["if", self.expr(2, names),
                               self.body([], depth - 1, inside, task), other])
        rng.shuffle(result)
        return result

    def property(self):
        rng = self.rng
        cover = rng.random() < 0.4
        self.goals[f"n{next(self.labels)}"] = goal = {
            "kind": "cover" if cover else "assert", "process": False, "deferred": False,
            "first": self.expr() if rng.random() < 0.8 else None, "gap": rng.randint(0, 1),
            "then": self.expr(), "action": Action(rng, self.often, cover)}
        return goal

    def site(self, key, line, column, call):
        """Several passes of a loop and several calls of a task share a place."""
        self.sites[key] = (line, column, call)

    def add(self, line):
        self.lines.append(line)

    def statements(self, body, indent):
        for s in body:
            kind = s[0]
            if kind == "assign":
                self.add(f"{indent}{s[1]} <= {text(s[2])};")
            elif kind == "finish":
                self.site(id(s), len(self.lines) + 1, len(indent) + 1, "$finish")
                self.add(indent + s[1])
            elif kind == "print":
                self.add(indent + s[1])
            elif kind == "check":
                _, label, when, goal = s
                self.check_line(f"{indent}{label}: {goal['kind']} {when}({text(goal['test'])})",
                                goal, label)
            elif kind == "call":
                self.add(f"{indent}{s[1]}();")
            elif kind == "loop":
                self.add(f"{indent}for (int i = 0; i < 2; i++) begin")
                self.statements(s[1], indent + "  ")
                self.add(f"{indent}end")
            elif kind == "case":
                self.add(f"{indent}case ({{{text(s[1])}, {text(s[2])}}})")
                for item, part in zip(("2'd1", "2'd2", "default"), s[3]):
                    self.add(f"{indent}  {item}: begin")
                    self.statements(part, indent + "    ")
                    self.add(f"{indent}  end")
                self.add(f"{indent}endcase")
            else:
                self.add(f"{indent}if ({text(s[1])}) begin")
                self.statements(s[2], indent + "  ")
                self.add(f"{indent}end else begin")
                self.statements(s[3], indent + "  ")
                self.add(f"{indent}end")

    def check_line(self, start, goal, label):
        line = start + goal["action"].line(goal["kind"] == "cover")
        if goal["action"].call:
            self.site(label, len(self.lines) + 1, line.index("$f", len(start)) + 1,
                      goal["action"].call)
        self.add(line)

    def write(self):
        self.add(f"module m(input logic clk, a, b{'' if self.open else ', c'});")
        if self.open:
            self.add("  wire c = 1'bx;")
        for name, start in self.registers.items():
            self.add(f"  logic {name}{'' if start is None else f' = {start}'};")
        for i, e in enumerate(self.assumed):
            self.add(f"  e{i}: assume property (@(posedge clk) {text(e)});")
        for name, body in self.tasks:
            self.add(f"  task {name}();")
            self.statements(body, "    ")
            self.add("  endtask")
        for body in self.processes:
            # The simulator rejects always_ff for a register with a value in its declaration.
            self.add("  always @(posedge clk) begin")
            self.statements(body, "    ")
            self.add("  end")
        for label, goal in self.goals.items():
            if goal["process"]:
                continue
            first, then = goal["first"], text(goal["then"])
            shape = then if first is None else f"{text(first)} " + (
                f"##{goal['gap']} {then}" if goal["kind"] == "cover" else
                f"|{'=' if goal['gap'] else '-'}> {then}")
            self.check_line(f"  {label}: {goal['kind']} property (@(posedge clk) {shape})", goal,
                            label)
        self.add("endmodule")
        self.source = "\n".join(self.lines) + "\n"

    def passes(self, s, path):
        """The bodies of a statement that is no branch, with the path to each of them."""
        if s[0] == "call":
            return [(dict(self.tasks)[s[1]], (*path, id(s)))]
        return [(s[1], (*path, i)) for i in range(2)]

    def number(self, body, count, path):
        for s in body:
            if s[0] in ("finish", "check"):
                self.order[id(s), path] = next(count)
            elif s[0] in ("loop", "call"):
                for part, inner in self.passes(s, path):
                    self.number(part, count, inner)
            elif s[0] in ("if", "case"):
                for part in s[2:] if s[0] == "if" else s[3]:
                    self.number(part, count, path)

    def execute(self, body, env, path, events, after):
        for s in body:
            kind = s[0]
            if kind == "assign":
                after[s[1]] = int(evaluate(s[2], env))
            elif kind == "finish":
                events.append(("end", id(s), self.order[id(s), path]))
            elif kind == "check":
                _, label, _, goal = s
                if evaluate(goal["test"], env) == (goal["kind"] == "cover"):
                    events.append(("hit", label, self.order[id(s), path]))
            elif kind in ("loop", "call"):
                for i, (part, inner) in enumerate(self.passes(s, path)):
                    self.execute(part, {**env, "i": i} if kind == "loop" else env, inner, events,
                                 after)
            elif kind == "case":
                value = 2 * evaluate(s[1], env) + evaluate(s[2], env)
                self.execute(s[3][{1: 0, 2: 1}.get(value, 2)], env, path, events, after)
            elif kind == "if":
                self.execute(s[2] if evaluate(s[1], env) else s[3], env, path, events, after)

    def sample(self, before, env):
        """The goals that this sample decides, what ends the simulation, and the next state.

        An end has its site, its label if it has one, its process and its number there."""
        after, hits, ends = {name: env[name] for name in self.registers}, set(), []
        for number, body in enumerate(self.processes):
            events = []
            self.execute(body, env, (), events, after)
            for kind, one, order in events:
                if kind == "hit":
                    hits.add(one)
                    if self.goals[one]["action"].call:
                        ends.append((one, one, None if self.goals[one]["deferred"] else number,
                                     order))
                else:
                    ends.append((one, None, number, order))
        for label, goal in self.goals.items():
            if goal["process"]:
                continue
            first = goal["first"]
            if first is not None and goal["gap"]:
                if before is None or not before[label]:
                    continue
            elif first is not None and not evaluate(first, env):
                continue
            if evaluate(goal["then"], env) == (goal["kind"] == "cover"):
                hits.add(label)
                if goal["action"].call:
                    ends.append((label, label, None, None))
        return hits, ends, after

    def started(self, env):
        """Which properties have an attempt that waits for the next sample."""
        return {label: evaluate(goal["first"], env) for label, goal in self.goals.items()
                if not goal["process"] and goal["first"] is not None and goal["gap"]}

    def is_later(self, end, label):
        """Whether simulation sees a goal before something else ends it at the same sample."""
        _, own, process, order = end
        goal = self.goals[label]
        if own == label:
            return True
        if not goal["process"] or goal["deferred"]:
            return False
        if process is None:
            return True
        found = [(number, self.order[key]) for number, body in enumerate(self.processes)
                 for key in self.keys(body, label, ())]
        return all(number == process and place < order for number, place in found)

    def keys(self, body, label, path):
        for s in body:
            if s[0] == "check" and s[1] == label:
                yield id(s), path
            elif s[0] in ("loop", "call"):
                for part, inner in self.passes(s, path):
                    yield from self.keys(part, label, inner)
            elif s[0] in ("if", "case"):
                for part in s[2:] if s[0] == "if" else s[3]:
                    yield from self.keys(part, label, path)

    def counts(self, end, label, alone):
        """A proof of one assertion leaves out the others and their actions."""
        return not alone or end[1] in (None, label)

    def explore(self, depth, label, alone=False):
        """The first sample of a goal, and whether the simulation can still run there."""
        start = [dict(zip(self.registers, row)) for row in itertools.product(
            *([0, 1] if value is None else [value] for value in self.registers.values()))]
        states = {(tuple(row.values()), None, False) for row in start}
        known = {}
        for t in range(depth):
            found, following = [], set()
            for values, waiting, ended in states:
                for row in itertools.product((0, 1), repeat=len(INPUTS)):
                    env = {**dict(zip(INPUTS, row)), **dict(zip(self.registers, values))}
                    if not all(evaluate(e, env) for e in self.assumed):
                        continue
                    key = values, waiting, row
                    if key not in known:
                        before = None if waiting is None else dict(waiting)
                        hits, ends, after = self.sample(before, env)
                        ends = [end for end in ends if self.counts(end, label, alone)]
                        known[key] = (label in hits, bool(ends), any(
                            not self.is_later(end, label) for end in ends),
                            tuple(after.values()), tuple(self.started(env).items()))
                    hit, ends, sooner, after, begun = known[key]
                    if hit:
                        found.append(not ended and not sooner)
                    following.add((after, begun, ended or ends))
            if found:
                return t, any(found)
            states = following
        return None, None

    def completed(self, entry, trace):
        """The path with each value of the unknown reads that the report has. For each of these
        there is a list with all values of the other ones."""
        reads = entry.get("unknown_reads", [])
        check((self.open or not reads) and
              all(read["literal"].endswith(".sv:2:12") for read in reads), (self.source, entry))
        if not self.open:
            return [[trace]]
        needed = sorted(read["sample"] for read in reads)
        others = [t for t in range(len(trace)) if t not in needed]
        return [[[{**row, "c": {**dict(zip(needed, some)), **dict(zip(others, rest))}[t]}
                  for t, row in enumerate(trace)]
                 for rest in itertools.product((0, 1), repeat=len(others))]
                for some in itertools.product((0, 1), repeat=len(needed))]

    def follow(self, trace, label, alone=False, antecedent=False, every=False):
        """The first sample at which the simulation of a path ends, and the places there. False
        if nothing ends it, and None if this is no path to the goal."""
        before, found = None, False
        for t, row in enumerate(trace):
            env = {name: row[name] for name in (*INPUTS, *self.registers)}
            hits, ends, after = self.sample(before, env)
            last = t == len(trace) - 1
            if not all(evaluate(e, env) for e in self.assumed) or \
                    last and not antecedent and label not in hits or \
                    not last and any(trace[t + 1][name] != value for name, value in after.items()):
                return None
            ends = [end for end in ends if self.counts(end, label, alone)
                    and (every or not last or not self.is_later(end, label))]
            if ends and not found:
                found = t, {self.sites[end[0]] for end in ends}
            before = self.started(env)
        return found


def marked(design, entry, trace, path, label, **options):
    """Compare the mark of a witness with what the interpreter finds on its path."""
    mark = entry.get("simulation_ends")
    found = [[design.follow(one, label, **options) for one in some]
             for some in design.completed(entry, trace)]
    if not mark:
        # With the right values of the reads in the report no other value matters.
        check(any(all(one is False for one in some) for some in found), (design.source, entry))
        return None
    file, line, column = mark["place"].rsplit(":", 2)
    check(file == str(path) and mark.keys() == {"call", "place", "sample"}, (design.source, mark))
    place = int(line), int(column), mark["call"]
    check(any(all(some) and any(one[0] == mark["sample"] and place in one[1] for one in some)
              for some in found), (design.source, label, entry, found))
    return mark


def without_calls(source):
    """The same design with messages in place of the calls."""
    source = re.sub(r"\$fatal\(\d(?:, )?", "$error(", source)
    return re.sub(r"\$finish(\(\d?\))?", '$display("end")', source).replace("$fatal", "$error")


def verdicts(report):
    goals = [(p["id"], p["status"], p.get("sample"), p.get("antecedent"))
             for p in report.get("properties", [])]
    checks = [target["checks"]["base"].get("sample") for target in report.get("targets", [report])
              if "checks" in target and "base" in target["checks"]]
    return report["status"], report.get("first_illegal"), json.loads(re.sub(
        r'"(trace|unknown_reads|simulation_ends)": (\[.*?\]|\{.*?\})(, )?', "",
        json.dumps([[*goal[:3], bool(goal[3])] for goal in goals]))), checks


def export(folder, report, label, *options):
    out = folder / f"{label}-{len(list(folder.iterdir()))}"
    return out, subprocess.run([sys.executable, "-B", REPLAY, report, label, out, *options],
                               capture_output=True, text=True, timeout=90)


def simulated(sim, design, folder, report, entry, counts):
    """Replay a witness, or look where the simulation of the exported one ends."""
    label, goal = entry["id"], design.goals[entry["id"]]
    deposits = [f"--deposit={name}" for name, start in design.registers.items() if start is None]
    path = folder / "new.sv"
    mark = entry.get("simulation_ends")
    out, p = export(folder, report, label, "--source", path, "--sim", sim, *deposits)
    if not mark:
        # The simulator counts no covers in processes.
        if goal["action"].silent or goal["process"] and goal["kind"] == "cover":
            return
        check(p.returncode == 0, (design.source, label, p, entry))
        counts["replayed"] += 1
        return
    check(p.returncode == 2 and "simulation_ends" in p.stderr and mark["place"] in p.stderr
          and not out.exists(), (design.source, p))
    out, p = export(folder, report, label, *deposits)
    check(p.returncode == 0, (design.source, p))
    p = subprocess.run([sim, "--stop=ignore", "--timescale=1ns/1ps", "--top=kf_tb",
                        "--result=result.json", path, "stimulus.sv"], cwd=out,
                       capture_output=True, text=True, timeout=60)
    end = json.loads((out / "result.json").read_text())["end"]
    lines = [int(line) for line in re.findall(
        r"new\.sv:(\d+): (?:\$finish at|fatal: )", p.stdout + p.stderr)]
    # The process with the goal can run first, and then what stands behind the goal counts.
    places = {line for line, *_ in design.follow(entry["trace"], label, every=True)[1]}
    # Only $finish(0) says nothing.
    check(end["time"]["steps"] == str(mark["sample"] * 10000 + 5000) and
          (lines[-1] in places if lines else any("$finish(0);" in design.lines[line - 1]
                                                 for line in places)),
          (design.source, label, mark, end, lines, places, p))
    counts["ended in the simulator"] += 1


def generated(exe, rng, sim, counts):
    design, depth = Design(rng), rng.randint(2, 5)
    if not design.goals:
        return
    old, new = without_calls(design.source), design.source
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        details = ["--details"] + ["--antecedents"] * (rng.random() < 0.3)
        q, before = run_design(exe, tmp, "old", old, *details, "m", str(depth))
        p, report = run_design(exe, tmp, "new", new, *details, "m", str(depth))
        check(report and before, (new, p, q))
        check("simulation_ends" not in json.dumps(before) and p.returncode == q.returncode
              and verdicts(before) == verdicts(report), (new, before, report))
        for entry in report["properties"]:
            label = entry["id"]
            first, can_run = design.explore(depth, label)
            check(entry.get("sample") == first, (new, label, first, entry))
            trigger = entry.get("antecedent", {})
            if "trace" in trigger:
                marked(design, trigger, trigger["trace"], tmp / "new.sv", label, antecedent=True)
                counts["triggers"] += 1
            if first is None:
                counts["not reached"] += 1
                continue
            mark = marked(design, entry, entry["trace"], tmp / "new.sv", label)
            check((mark is None) == can_run, (new, label, mark, can_run))
            counts["ended" if mark else "seen"] += 1
            if sim and not design.open and rng.random() < 0.3:
                simulated(sim, design, tmp, tmp / "new/report.json", entry, counts)
        some = [label for label, goal in design.goals.items() if goal["kind"] == "assert"]
        if not some:
            return
        label = rng.choice(some)
        for name, mode in (("k", ["--k-induct", label, "m", str(rng.randint(1, 3))]),
                           ("i", ["--find-invariant", label, "m"])):
            q, before = run_design(exe, tmp, f"old_{name}", old, *mode)
            p, report = run_design(exe, tmp, f"new_{name}", new, *mode)
            check(p.stdout and (p.returncode, p.stdout, verdicts(report)) ==
                  (q.returncode, q.stdout, verdicts(before)), (new, mode, p, q))
            counts[p.stdout.strip()] += 1
            base = report.get("targets", [report])[0]["checks"]["base"]
            if "frames" in base:
                mark = marked(design, base, base["frames"], tmp / f"new_{name}.sv", label,
                              alone=True)
                can_run = design.explore(base["sample"] + 1, label, True)
                check(can_run == (base["sample"], mark is None), (new, label, mark, can_run))
                counts["ended in proofs"] += mark is not None


def with_call(rng, source):
    """The design with a process that ends the simulation, and with an assumption in its place."""
    head = HEAD.search(source)
    ports = head and ports_of(head[1])
    if not ports or "kf_" in source or "interface" in source:
        return None
    end = source.index("endmodule", head.start())
    body = source[head.end():end]
    events = re.findall(r"always(?:_ff)? *@ *\( *((?:pos|neg)edge \w+) *\)", body)
    signals = [name for direction, kind, name, array in ports
               if direction == "input" and not array and "[" not in kind
               and not re.search(rf"edge {name}\b", source)]
    signals += [name for name in re.findall(r"^ *logic (\w+)(?: = 1'b[01]| = [01])?;", body, re.M)
                if re.search(rf"\b{name} <= ", body)]
    if not events or not signals:
        return None
    some = [rng.choice(["", "!"]) + rng.choice(signals) for _ in range(2)]
    test = rng.choice([some[0], " && ".join(some), " || ".join(some)])
    before = f"  logic kf_end = 0; always @({rng.choice(events)}) if ({test}) begin kf_end <= 1; "
    return [source[:end] + before + call + " end\n" + source[end:]
            for call in ("$finish;", "kf_no: assume (1'b0);")]


def compared(exe, rng, count):
    """Designs of other tests, also with several clocks, gates, dividers and multiplexers."""
    counts = Counter()
    makers = [lambda exe: several_clocks.bounded(exe, rng, None),
              lambda exe: gated_clocks.bounded(exe, rng, None, gated_clocks.Gated),
              lambda exe: both_edges.bounded(exe, rng, None, both_edges.Both),
              lambda exe: both_edges.bounded(exe, rng, None, both_edges.BothGated),
              lambda exe: register_clocks.bounded(exe, rng, None),
              lambda exe: clock_muxes.bounded(exe, rng, None),
              lambda exe: selected_clocks.bounded(exe, rng, None)]
    space = argparse.Namespace(native=exe, count=count)
    recorded = several_clocks.recorded(space, rng) + several_clocks.recorded(space, rng, makers)
    for source, options, _, wanted in recorded:
        if any(option in options for option in ("--k-induct", "--find-invariant", "--induct")):
            continue
        designs = with_call(rng, source)
        if not designs or not wanted:
            continue
        if "--total-timeout-s" in options:
            at = options.index("--total-timeout-s")
            options = options[:at] + options[at + 2:]
        (line, report), (other, limited) = (
            several_clocks.run(exe, design, options) for design in designs)
        if not report:
            # The input can be a clock behind a wire, or be open only at another edge.
            check(line == other, (designs[0], options, line, other))
            counts["rejected"] += 1
            continue
        check(json.loads(json.dumps(several_clocks.facts(report)))[:3] == wanted[:3]
              or [goal[:3] for goal in wanted[2]] == [list(goal[:3]) for goal in
                                                      several_clocks.facts(report)[2]],
              (designs[0], options, wanted, report))
        without = {p["id"]: p for p in limited["properties"]}
        for p in report["properties"]:
            if "sample" not in p:
                continue
            mark, other = p.get("simulation_ends"), without[p["id"]]
            # Whether another path that a simulation can follow comes to the goal.
            can_run = other.get("sample") == p["sample"] and "balanced_clocks" not in other
            balanced = "balanced_clocks" in p
            check(not (mark or can_run) if balanced else (mark is None) == can_run,
                  (*designs, options, p, other))
            if "trace" in p and not balanced:
                # The register shows that the process got there one sample before.
                after = [t for t, row in enumerate(p["trace"]) if row["kf_end"]]
                check(mark["sample"] == (after[0] - 1 if after else p["sample"]) if mark
                      else not after, (designs[0], options, p))
            counts["balanced" if balanced else "ended" if mark else "seen"] += 1
        counts["designs"] += 1
    return counts


HEADER = "module m(input logic clk, rst, x, y, input logic [1:0] s);\n  logic q = 0;\n"
GOAL = "  g: assert property (@(posedge clk) !(x && y));\n"


def whole(exe, body, *options, before=""):
    with tempfile.TemporaryDirectory() as tmp:
        p, report = run_design(exe, Path(tmp), "m", f"{before}{HEADER}  {body}\nendmodule\n",
                               *options, "m", "6")
        check(report, (body, p))
        return {one["id"]: one for one in report["properties"]}


def goals(exe, body, *options, before=""):
    return {name: (one["status"], one.get("sample"), one.get("simulation_ends"))
            for name, one in whole(exe, body, *options, before=before).items()}


def directed(exe):
    def mark(body, label="g", before="", options=()):
        status, sample, found = goals(exe, body + "\n" + GOAL, *options, before=before)[label]
        check(status in ("FAILED", "COVERED"), body)
        return sample, found and (found["call"], found["sample"])
    always = "always_ff @(posedge clk) "
    cases = {
        always + "if (x) $finish;": (0, ("$finish", 0)),
        always + "if (q) $finish; " + always + "q <= x;": (0, None),
        always + "if (x && !y) $finish;": (0, None),
        always + "if (x) $stop;": (0, None),
        always + "if (x) $finish(s);": (0, ("$finish", 0)),
        # Both edges of the clock end the simulation.
        "always @(posedge clk or negedge clk) if (x) $finish;": (0, ("$finish", 0)),
        # A task and a function without a value.
        "task t; $finish; endtask " + always + "if (x) t;": (0, ("$finish", 0)),
        "function void f(logic a); if (a) $finish; endfunction " + always + "f(y);":
            (0, ("$finish", 0)),
        # Nothing gets there.
        always + "if (0) $finish;": (0, None), always + "if (0) $fatal;": (0, None),
        "logic r; always_comb begin r = x; if (0) $finish; end": (0, None),
        "logic r; always_comb case (s) 0, 1, 2, 3: r = x; default: $finish; endcase": (0, None),
        always + "case (s) 0, 1, 2, 3: q <= x; default: $finish; endcase": (0, None),
        always + "begin automatic int k = 0; if (k == 1) $fatal; q <= x; end": (0, None),
        "initial if (0) $finish;": (0, None),
        # Only an X gets to this message.
        "always_comb case (s) 0: q = x; 1: q = y; 2, 3: q = 0; default: $fatal(1); endcase":
            None,
        # What runs after the end of the simulation.
        'final $display("%b", q);': (0, None), "final begin $info; $finish; end": (0, None),
        # The reset keeps the process away from the call.
        "always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else if (x) $finish;":
            (0, None),
    }
    for body, wanted in cases.items():
        if wanted is None:
            check(goals(exe, "logic r; " + body.replace("q =", "r =") + "\n" + GOAL)["g"] ==
                  ("FAILED", 0, None), body)
            continue
        check(mark(body) == wanted, (body, mark(body), wanted))
    # The last sample decides the order. A check in a process comes before any property, and before
    # what stands behind it in the same process.
    for body, wanted in (
            ("a: assert (!x); $finish;", None), ("$finish; a: assert (!x);", ("$finish", 0)),
            ("a: assert #0 (!x); $finish;", ("$finish", 0)),
            ("for (int i = 0; i < 2; i++) begin a: assert (!x); $finish; end", ("$finish", 0)),
            ("a: assert (!x) else $finish;", None),
            ("b: assert (!x) else $fatal; a: assert (!x);", ("$fatal", 0)),
            ("a: assert (!x); b: assert (!x) else $fatal;", None)):
        check(mark(f"{always} begin {body} end", "a")[1] == wanted, body)
    # Other processes run in any order, and an action of a property runs last.
    check(mark(always + "a: assert (!x); " + always + "$finish;", "a")[1] == ("$finish", 0), "")
    check(mark(always + "a: assert (!x); b: assert property (@(posedge clk) !x) else $fatal;",
               "a")[1] is None, "")
    check(mark("a: assert property (@(posedge clk) !x); "
               "b: assert property (@(posedge clk) !x) else $fatal;", "a")[1] == ("$fatal", 0), "")
    # Only what has to end the simulation does so, and at the sample at which it has to.
    body = ("logic [2:0] n = 0; always_ff @(posedge clk) begin n <= n + 1; if (x) $finish; "
            "if (n == 3) $finish; end c: cover property (@(posedge clk) n == 4);")
    check(mark(body, "c") == (4, ("$finish", 3)), mark(body, "c"))
    # With a sampled function the call has no sample before the first one that it reads.
    for test, wanted in (("$past(y)", None), ("!$past(y)", None), ("1", ("$finish", 1)),
                         ("$past(y) || !$past(y)", ("$finish", 1))):
        body = (f"logic v = 0; always @(posedge clk) begin v <= 1; if (v) if ({test}) $finish; end "
                "d: assert property (@(posedge clk) !v || !x || !y);")
        check(mark(body, "d") == (1, wanted), (test, mark(body, "d")))
        for mode in (["--k-induct", "d", "m", "2"], ["--find-invariant", "d", "m"]):
            with tempfile.TemporaryDirectory() as tmp:
                p, report = run_design(exe, Path(tmp), "m", f"{HEADER}  {body}\nendmodule\n", *mode)
                base = report.get("targets", [report])[0]["checks"]["base"]
                found = base.get("simulation_ends")
                check(p.returncode == 1 and base["sample"] == 1 and
                      (found and (found["call"], found["sample"])) == wanted, (test, p, report))
    check(mark("e: cover sequence (@(posedge clk) x) $finish; c: cover property (@(posedge clk) x "
               "##1 y);", "c") == (1, ("$finish", 0)), "")
    # A process at a clock from a register runs later, and only at its own edge.
    late = ("logic h = {}, p = 0; always @(posedge clk) begin h <= !h; p <= x; end "
            "always @(posedge h) ")
    for start, call, wanted in ((0, "if (p) $finish;", ("$finish", 0)),
                                (0, "if (!p) $finish;", None), (1, "$finish;", None),
                                (0, "$finish;", ("$finish", 0))):
        check(mark(late.format(start) + call) == (0, wanted), (start, call))
    # The latch of a gate has its value only at the edges of its own clock.
    latch = "logic l; always_latch if (!clk) l = x; "
    check(mark(latch + always + "if (l) $finish;") == (0, ("$finish", 0)), "")
    # Which path the solver takes first is open, so each of these is there with all signs.
    signs = [(a, b) for a in ("", "!") for b in ("", "!")]
    count = "logic [1:0] n = 0; " + always + "n <= n + 1; "
    for a, b in signs:
        # The first call can stay out, the second one cannot.
        body = (f"{count}{always}begin if ({a}x) $finish; a: assert (n != 1 || {b}y) else $fatal; "
                "if (n == 1) $finish; end c: cover property (@(posedge clk) n == 3);")
        check(mark(body, "c") == (3, ("$finish", 1)), (body, mark(body, "c")))
        # Only a pulse of the reset keeps the simulation going.
        body = (f"{count}logic e = 0; always_ff @(posedge clk or posedge rst) if (rst) e <= 0; "
                f"else e <= 1; {always}if (e) $finish; o: assume property (@(posedge clk) !rst); "
                f"c: cover property (@(posedge clk) n == 3 && ({a}x || {b}y));")
        check(mark(body, "c") == (3, None), body)
        # Neither a pulse nor the end of the simulation is necessary here.
        for c in ("", "!"):
            body = (f"{count}logic e = 0, r = 0; always_ff @(posedge clk or posedge rst) if (rst) "
                    f"e <= 0; else e <= {a}x; always_ff @(posedge clk or posedge rst) if (rst) "
                    f"r <= 0; else r <= {b}y; {always}if ({c}x) $finish; o: assume property "
                    "(@(posedge clk) !rst); c: cover property (@(posedge clk) n == 2 && e != r);")
            entry = whole(exe, body)["c"]
            check(not entry.keys() & {"simulation_ends", "reset_pulses"}, (body, entry))
        # No simulator takes the path with a balanced clock tree, so nothing ends it. A value that
        # the path does not need must still not be in the report.
        body = ("logic h = 0, p = 0, r = 0, z; always @(posedge clk) begin h <= !h; p <= x; "
                "$finish; end always @(posedge h) r <= p; assign z = 1'bx; "
                f"c: cover property (@(posedge clk) r != p && ({a}z || {b}y));")
        entry = whole(exe, body)["c"]
        check(entry["sample"] == 1 and entry["balanced_clocks"] and
              not entry.keys() & {"simulation_ends", "unknown_reads"}, (body, entry))
        # The goal ends the simulation itself, or a cover does that some path cancels.
        for body in (f"c: cover property (@(posedge clk) x && ({a}z || {b}y)) $finish;",
                     "d: cover property (@(posedge clk) disable iff (rst) x) $finish; c: cover "
                     f"property (@(posedge clk) x ##1 rst && ({a}z || {b}y));"):
            entry = whole(exe, "wire z = 1'bx; " + body)["c"]
            check(not entry.keys() & {"simulation_ends", "unknown_reads"}, (body, entry))
    # An assumption never fails, and nothing sees an assertion that was left out.
    check(mark("e: assume property (@(posedge clk) y) else $fatal;")[1] is None, "")
    left = "a: assert property (@(posedge clk) !x) else $finish;"
    check(mark(left)[1] == ("$finish", 0) and mark(left, options=["--skip=a"])[1] is None, "")
    # Each instance has its own process.
    sub = ("module sub(input logic clk, x); always @(posedge clk) if (x) $finish; endmodule\n")
    check(mark("sub u [1:0] (.clk, .x(s));", before=sub)[1] is None, "")
    check(mark("sub u [1:0] (.clk, .x({x, y}));", before=sub)[1] == ("$finish", 0), "")
    # The witness needs each open value that could lead to the call.
    for test, reads in (("1'bx && s[0]", 1), ("r === 1'bx", 1), ("1'bx && r && x", 0)):
        body = f"logic r; always_ff @(posedge clk) begin r <= x; if ({test}) $finish; end"
        with tempfile.TemporaryDirectory() as tmp:
            _, report = run_design(exe, Path(tmp), "m", f"{HEADER}  {body}\n  c: cover property "
                                   "(@(posedge clk) s[0]);\nendmodule\n", "--details", "m", "4")
        goal, = report["properties"]
        check(goal["sample"] == 0 and "simulation_ends" not in goal
              and len(goal.get("unknown_reads", [])) == reads, (body, goal))


def refused(exe):
    call = "unsupported call of $finish "
    for body, reason in {
            "always_comb if (x) $finish;": call + "outside a clocked process",
            "always @* if (x) $finish;": call + "outside a clocked process",
            "always_latch if (x) $finish;": "$finish",
            "initial $finish;": call + "outside a clocked process",
            "initial #10 $finish;": "unsupported statement in an initial block",
            "function f(logic a); if (a) $finish; return a; endfunction "
            "always_ff @(posedge clk) q <= f(x);": call + "in a function",
            "always_ff @(posedge clk or posedge rst) if (rst) begin q <= 0; $finish; end "
            "else q <= x;": call + "in an asynchronous reset branch",
            "always_ff @(posedge clk) if (x) $fatal;": "unsupported call of $fatal",
            "always_ff @(posedge clk) if (x) $error;": "unsupported call of $error",
            "always_ff @(posedge clk) if (x) $exit;": "unsupported call of $exit",
            "always_ff @(posedge clk) if ($rose(x)) $finish;":
                "sampled functions require a guard that is false at sample 0",
            "always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else if (q && $past(x)) "
            "$finish;": "sampled functions in a block with an asynchronous reset",
            "logic r = 0; always_ff @(posedge s[0]) r <= x; always_ff @(posedge clk) "
            "if (q && $past(x)) $finish;":
                "with several clocks only a concurrent property can use sampled functions",
            "logic u; always_ff @(posedge clk) if (u) $finish;": "undriven signal: u",
            "logic l; always_latch if (!clk) l = x; always_ff @(posedge s[0]) if (l) $finish;":
                "expected reads of a latch only at the edges of its clock: l",
            "initial a: assert (1) $finish;": "the action of a property can only",
            "wire w = 1; initial begin #1ps; a: assert (w) $finish; end":
                "the action of a property can only",
            "always_ff @(posedge clk) a: assert (x) $finish;": "the action of a property can only",
            "always_ff @(posedge clk) a: assert (x) $fatal;": "the action of a property can only",
            "a: assert property (@(posedge clk) x) $finish;": "the action of a property can only",
            "final a: assert (q == 0);": "unsupported check in a final block",
            'final if (q) $error("q");': "unsupported check in a final block",
            "function void f(); a: assert (q); endfunction final f();":
                "unsupported check in a final block"}.items():
        rejects(exe, ["m", "4"], f"{HEADER}  {body}\n{GOAL}endmodule\n", reason)


def replays(exe, sim):
    """What the replay tool says about calls in all places, and reports that are not valid."""
    source = HEADER + """  always @(posedge clk) begin
    q <= x;
    if (x) $stop;
    a: assert (!x || !y) else begin $display("a"); $finish; end
    if (q) begin $finish; end
    assert (s != 1)
      else $finish;
  end
  b: assert property (@(posedge clk) s != 2) else $finish(0);
  c: assert property (@(posedge clk) !q);
  d: cover property (@(posedge clk) s == 3) $finish;
  if (1) begin : k
    e: assert property (@(posedge clk) s != 2) else $finish;
  end
endmodule
"""
    unclear = "could not confirm the labeled assertion"
    wanted = {"a": "", "_assert_1": "", "b": "", "c": "(simulation_ends)", "d": "",
              "k.e": unclear}
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run_design(exe, tmp, "m", source, "--details", "m", "4")
        check({one["id"] for one in report["properties"]} == set(wanted), p)
        # Two assertions fail together here, but each can also fail first.
        for label, message in wanted.items():
            _, p = export(tmp, tmp / "m/report.json", label, "--source", tmp / "m.sv", "--sim", sim)
            if label in ("b", "k.e") and "(simulation_ends)" in p.stderr:
                continue
            check((p.returncode == 0) == (not message) and message in p.stderr, (label, p))
        goal, = [one for one in report["properties"] if one["id"] == "c"]
        for change in ({"sample": 9}, {"sample": -1}, {"call": "$stop"}, {"place": 3}, {"more": 1}):
            goal["simulation_ends"] = {"call": "$finish", "place": "m.sv:1:1", "sample": 1} | change
            (tmp / "wrong.json").write_text(json.dumps(report))
            _, p = export(tmp, tmp / "wrong.json", "c")
            check(p.returncode == 2 and "invalid end of the simulation" in p.stderr, (change, p))
        # Without the entry the end of the simulation must not count as the failure.
        del goal["simulation_ends"]
        (tmp / "wrong.json").write_text(json.dumps(report))
        _, p = export(tmp, tmp / "wrong.json", "c", "--source", tmp / "m.sv", "--sim", sim)
        check(p.returncode == 1 and unclear in p.stderr, p)
        fail, = [one for one in report["properties"] if one["id"] == "a"]
        (tmp / "wrong.json").write_text(json.dumps(
            report | {"properties": [fail | {"id": "c"}]}))
        _, p = export(tmp, tmp / "wrong.json", "c", "--source", tmp / "m.sv", "--sim", sim)
        check(p.returncode == 1 and unclear in p.stderr, p)
        # The base of a proof has the same entry.
        proof = tmp / "proof"
        proof.mkdir()
        p, report = run_design(exe, proof, "m", source, "--k-induct", "c", "m", "2")
        check(p.returncode == 1 and "simulation_ends" in report["checks"]["base"], p)
        _, p = export(tmp, proof / "m/k-induction.json", "c", "--source", tmp / "m.sv",
                      "--sim", sim)
        check("(simulation_ends)" in p.stderr, p)
    # The simulator names only the line of the call.
    spec = importlib.util.spec_from_file_location("tool", REPLAY)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    for design, line, found in (
            ("a: assert (x) else $finish;", 1, ["a"]), ("a: assert (x)\n  else $finish;", 2, ["a"]),
            ("assert (x) else $finish;", 1, []), ("\nassert (x) else $finish;", 2, [2]),
            ("a: assert (x) else begin : b\n $display(x); $finish(1); end", 2, ["a"]),
            ("a: assert (x); b: assert (y) else $finish;", 1, []),
            ("a: assert (x);\n if (y) $finish;", 2, []),
            ("a: assert (x) else $finish;\n if (y) $finish;", 2, []),
            ("a: assert (x) else $finish; if (y) $finish;", 1, []), ("if (y) $finish;", 1, []),
            ("a: assert (x) else $finish;", 3, [])):
        text = f"tmp/design.sv:{line}: $finish at 15ps\n"
        check(tool.finished_by(text, design, [2]) == found, (design, line))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, counts = args.native.resolve(), random.Random(args.seed), Counter()
    directed(exe)
    refused(exe)
    if args.sim:
        replays(exe, args.sim.resolve(strict=True))
    for _ in range(args.count):
        generated(exe, rng, args.sim and args.sim.resolve(), counts)
    print("random designs:", json.dumps(counts, sort_keys=True))
    print("designs of other tests:",
          json.dumps(compared(exe, rng, max(args.count // 30, 1)), sort_keys=True))


if __name__ == "__main__":
    main()
