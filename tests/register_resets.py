# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check asynchronous resets and disable conditions that read registers.

The reference is a small event simulator. It applies assignments and input
changes one at a time, starts a process at each edge of its reset, and cancels a
check at the first value of its condition that is true. It then searches all
inputs and pulses, for a few samples or until no new state appears.
"""
import argparse
import itertools
import json
import random
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from antecedents import run_case
from disable import rejected, replay, sequence
from random_diff import check

INPUTS, STATES = ("r", "s", "x"), ("a", "b", "c", "d")
NEXT = {"x": lambda f: f["x"], "!a": lambda f: not f["a"], "a": lambda f: f["a"],
        "b ^ x": lambda f: f["b"] != f["x"], "a && !x": lambda f: f["a"] and not f["x"],
        "c || x": lambda f: f["c"] or f["x"], "!s": lambda f: not f["s"], "1'b1": lambda f: True,
        "1'b0": lambda f: False, "!c": lambda f: not f["c"]}
ATOMS = {"a": lambda f: f["a"], "!b": lambda f: not f["b"], "b": lambda f: f["b"],
         "c": lambda f: f["c"], "!c": lambda f: not f["c"], "d": lambda f: f["d"],
         "x": lambda f: f["x"], "!r": lambda f: not f["r"], "c == d": lambda f: f["c"] == f["d"]}
# Each condition with the levels of the registers whose presence makes it true.
ACROSS = {"a": ("a", 1), "!a": ("a", 0), "b": ("b", 1), "wb": ("b", 1), "!wb": ("b", 0),
          "c": ("c", 1), "c == 1'b0": ("c", 0), "d || r": ("d", 1), "!(d && s)": ("d", 0)}
WITHIN = ("a && !x", "a != c", "c && d", "{b, r} == 2'b10", "!(a || b)")
VALUE = {"a": lambda f: f["a"], "!a": lambda f: not f["a"], "b": lambda f: f["b"],
         "wb": lambda f: f["b"], "!wb": lambda f: not f["b"], "c": lambda f: f["c"],
         "c == 1'b0": lambda f: not f["c"], "d || r": lambda f: f["d"] or f["r"],
         "!(d && s)": lambda f: not f["d"] or not f["s"],
         "a && !x": lambda f: f["a"] and not f["x"], "a != c": lambda f: f["a"] != f["c"],
         "c && d": lambda f: f["c"] and f["d"], "{b, r} == 2'b10": lambda f: f["b"] and not f["r"],
         "!(a || b)": lambda f: not (f["a"] or f["b"]),
         "v == 2'd2": lambda f: f["b"] and not f["a"], "r": lambda f: f["r"],
         "1'b0": lambda f: False}
LEGAL = {"1'b1": lambda f: True, "!r": lambda f: not f["r"], "s": lambda f: f["s"],
         "!r && s": lambda f: not f["r"] and f["s"], "!a || x": lambda f: not f["a"] or f["x"],
         "!(c && r)": lambda f: not (f["c"] and f["r"]),
         "!(a && b)": lambda f: not (f["a"] and f["b"]),
         "!c || d": lambda f: not f["c"] or f["d"]}


class Block:
    """A clocked process whose reset is active if one of its sources is."""
    event = "posedge clk"

    def __init__(self, rng, names, sources):
        self.names, self.sources = names, sources
        self.next = {name: rng.choice(list(NEXT)) for name in names}
        # A register without a reset value holds while the reset is active.
        self.values = {name: rng.random() < 0.5 for name in names if rng.random() < 0.9}
        self.defaults = {}
        self.packed = False
        # A process at both edges of a clock can test the level for some of its registers.
        self.levels, self.level, self.signal = {}, None, None

    def active(self, now):
        return any(now[name] == level for name, level in self.sources)

    def begins(self, initial):
        """Whether the initial values of the registers alone make the reset active."""
        return any(initial.get(name) == level for name, level in self.sources)

    def run(self, now):
        """Return the assignments of one activation, in order."""
        if self.active(now):
            if self.packed and len(self.values) == 2:
                return [self.values]
            return [{name: value} for name, value in self.values.items()]
        values = {name: bool(NEXT[self.next[name]](now)) for name in self.names
                  if self.levels.get(name, self.level) == self.level}
        if self.packed:
            return [values] * bool(values)
        result = []
        for name, value in values.items():
            if name in self.defaults:
                result.append({name: self.defaults[name]})
                if value == self.defaults[name]:
                    continue
            result.append({name: value})
        return result

    def text(self, rng, wires, vector):
        def target(name):
            return f"v[{int(name == 'b')}]" if vector and name in "ab" else name
        lines = []
        for name, expr in self.next.items():
            if name in self.defaults:
                value = self.defaults[name]
                lines.append(f"{target(name)} <= 1'b{value:d}; if ({'!' * value}({expr})) "
                             f"{target(name)} <= 1'b{not value:d};")
            else:
                lines.append(f"{target(name)} <= {expr};")
        if self.packed:
            lines = [f"v <= {{{self.next['b']}, {self.next['a']}}};"]
        for i, name in enumerate(list(self.next)[:len(lines)]):
            if name in self.levels:
                test = rng.choice([self.signal, f"{self.signal} == 1"] if self.levels[name] else
                                  [f"!{self.signal}", f"{self.signal} == 0"])
                lines[i] = f"if ({test}) begin {lines[i]} end"
        body = " ".join(lines)
        if not self.sources:
            return f"always_ff @({self.event}) begin {body} end"
        signal, high, test = self.reset(rng, wires, target)
        events = [self.event, f"{'posedge' if high else 'negedge'} {signal}"]
        if rng.random() < 0.3:
            events.reverse()
        clear = " ".join(f"{target(name)} <= 1'b{value:d};" for name, value in self.values.items())
        if self.packed and len(self.values) == 2:
            clear = f"v <= 2'b{self.values['b']:d}{self.values['a']:d};"
        return (f"always_ff @({' or '.join(events)})\n"
                f"    if ({test}) begin {clear} end else begin {body} end")

    def reset(self, rng, wires, target):
        """Write the reset active high or low, directly or through a wire."""
        high = rng.random() < 0.5
        terms = [(target(name) if rng.random() < 0.5 else name) if level == high else
                 f"{rng.choice('!~')}{name}" for name, level in self.sources]
        signal = rng.choice([" || ", " | "] if high else [" && ", " & "]).join(terms)
        if len(terms) > 1 or not terms[0].isidentifier() or rng.random() < 0.5:
            if not terms[0].startswith("v[") or len(terms) > 1:
                wire = f"k{len(wires)}"
                wires.append(rng.choice([f"wire {wire} = {signal};",
                                         f"wire {wire}; assign {wire} = {signal};"]))
                signal = wire
        test = rng.choice([signal, f"{signal} == 1'b1"] if high else [f"!{signal}", f"~{signal}"])
        return signal, high, test


class Machine:
    def __init__(self, rng, blocks, initial):
        self.rng, self.blocks, self.initial = rng, blocks, initial
        # A reset that a declaration makes active may run its process at time zero or
        # not. Registers without a value may therefore take any value there.
        self.declared = [b for b in blocks if b.begins(initial)]
        self.moves = {}

    def settle(self, now, queue, seen, waiting=()):
        """Apply assignments one at a time, then run the processes they started."""
        while queue:
            fired = []
            for change in queue:
                idle = [b for b in self.blocks if not b.active(now)]
                now.update(change)
                seen.append(dict(now))
                fired += [b for b in idle if b.active(now) and b not in (*fired, *waiting)]
            queue = []
            for block in self.rng.sample(fired, len(fired)):
                check(block.active(now), ("a pulse ended before its process ran", now))
                queue += block.run(now)

    def gap(self, before, inputs, pulses):
        """Change the inputs in some order. Return the values and all those on the way."""
        now, seen, start = dict(before), [], "r" not in before
        if start:
            # At time zero only declared values are known. An unknown one is not active.
            now = {name: before[name] if self.initial[name] is not None else None
                   for name in STATES} | dict.fromkeys(INPUTS)
        waiting = self.declared if start else ()
        for name in self.rng.sample(INPUTS, len(INPUTS)):
            self.settle(now, [{name: inputs[name]}], seen, waiting)
        for name in pulses:
            for value in (not inputs[name], inputs[name]):
                self.settle(now, [{name: value}], seen, waiting)
        # Each register that nothing has set then takes its arbitrary value. One that
        # drives the reset of another comes first, so only final values act.
        for name in STATES:
            if now[name] is None:
                self.settle(now, [{name: before[name]}], seen, waiting)
        return now, seen + [dict(now)]

    def edge(self, frame):
        now, seen = dict(frame), []
        order = self.rng.sample(self.blocks, len(self.blocks))
        self.settle(now, [change for block in order for change in block.run(frame)], seen)
        return now, seen

    def move(self, before, inputs, pulses):
        """Return the sample, the values on the way to it, those at its edge and the last."""
        key = tuple(before.items()), tuple(inputs.values()), pulses
        if key not in self.moves:
            frame, way = self.gap(before, inputs, pulses)
            after, during = self.edge(frame)
            self.moves[key] = frame, way, during, after
        return self.moves[key]


def observe(goals, pending, move):
    """Advance every pending check and start new ones. Return events and what remains."""
    frame, way, during, after = move
    events, rest = set(), set()
    for key, age, broken in pending | {(key, 0, False) for key in goals}:
        kind, cancel, lhs, rhs = goals[key]
        trigger = lhs[-1][0] if lhs else 0
        # A check starts after the edge at its first sample.
        if any(map(cancel, [*way, *during, after] if age else [after])):
            continue
        if not all(ATOMS[atom](frame) for offset, atom in lhs if offset == age):
            continue
        if not broken and not all(ATOMS[a](frame) for offset, a in rhs if trigger + offset == age):
            broken = True
            if kind == "assert":
                events.add(key)
        if age < trigger + rhs[-1][0]:
            rest.add((key, age + 1, broken))
        elif kind == "cover" and not broken:
            events.add(key)
        elif lhs:
            events.add(key + " trigger")
    return events, frozenset(rest)


class Design:
    # True if a reset that starts active requires an initial value of each register.
    needs_values = False
    # True to give an initial value to each register that drives a reset.
    known_sources = False

    def choose_clocks(self):
        """several_clocks.py gives each block and each goal a clock of its own."""

    machine_type = Machine

    def choose_blocks(self, rng):
        """Return the processes and whether a and b share the first one."""
        together = rng.random() < 0.5
        inputs = [("r", 1), ("s", 0)]
        first = rng.choice([[], [inputs[0]], [inputs[1]]])
        # b may be reset by a, and c by either of them. d shares a process with c or has none.
        if together:
            blocks = [Block(rng, ["a", "b"], first)]
        else:
            blocks = [Block(rng, ["a"], first),
                      Block(rng, ["b"], rng.choice([[], first, *[[("a", rng.randrange(2))]] * 2]))]
        sources = [(rng.choice("ab"), rng.randrange(2))]
        if rng.random() < 0.4:
            sources.append(rng.choice([*inputs, *((n, v) for n in "ab" for v in (0, 1)
                                                  if n != sources[0][0])]))
        joined = rng.random() < 0.5
        blocks.append(Block(rng, ["c", "d"] if joined else ["c"], sorted(sources)))
        if not joined:
            blocks.append(Block(rng, ["d"], rng.choice([[], [("c", rng.randrange(2))]])))
        return blocks, together

    def __init__(self, rng, simple):
        self.rng = rng
        self.blocks, together = self.choose_blocks(rng)
        blocks = self.blocks
        self.vector = together and rng.random() < 0.6
        blocks[0].packed = self.vector and rng.random() < 0.6
        self.goals, lines = {}, []
        choices = [*ACROSS, *(["v == 2'd2"] if blocks[0].packed else [])]
        used = [(n, v) for block in blocks for n, v in block.sources]

        def condition(duration):
            text = rng.choice([None, *choices, *(WITHIN if duration == 0 else ())])
            if text in ACROSS and duration:
                used.append(ACROSS[text])
            return (f"disable iff ({text}) " if text else ""), VALUE[text or "1'b0"]

        for key, kind in (("p", "assert"), ("w", "assert"), ("k", "cover")):
            if simple:
                kind = "assert"
                a, b = rng.choice(list(ATOMS)), rng.choice(list(ATOMS))
                text, lhs, rhs = rng.choice([(a, [], [(0, a)]),
                                             (f"{a} |-> {b}", [(0, a)], [(0, b)]),
                                             (f"{a} |=> {b}", [(0, a)], [(1, b)])])
            else:
                a, lhs = sequence(rng, 0, ATOMS)
                overlap = rng.random() < 0.5
                b, rhs = sequence(rng, 0 if overlap else 1, ATOMS)
                text = f"{a} {'|->' if overlap else '|=>'} {b}"
                if kind == "cover" or rng.random() < 0.2:
                    lhs, rhs, text = [], lhs, a
            clause, cancel = condition((lhs[-1][0] if lhs else 0) + rhs[-1][0])
            lines.append(f"{key}: {kind} property (@(posedge clk) {clause}{text});")
            self.goals[key] = kind, cancel, lhs, rhs
        env = "!r && s" if rng.random() < 0.3 else rng.choice(list(LEGAL))
        release = rng.choice([None, "r", *ACROSS, *WITHIN]) if rng.random() < 0.6 else None
        clause = f"disable iff ({release}) " if release else ""
        lines.append(f"env: assume property (@(posedge clk) {clause}{env});")
        self.legal = lambda move: LEGAL[env](move[0]) or VALUE[release or "1'b0"](move[3])

        # A default before the final value is harmless if no use of the register
        # is active at the default alone.
        for block in blocks:
            for name in block.names:
                values = [v for v in (False, True) if not block.packed and (name, v) not in used]
                if values and rng.random() < 0.4:
                    block.defaults[name] = rng.choice(values)

        self.initial = {name: rng.choice([None, False, True]) for name in STATES}
        if self.known_sources:
            for name in sorted({n for block in blocks for n, _ in block.sources if n in STATES} |
                               ({"a", "b"} if self.vector else set())):
                self.initial[name] = bool(self.initial[name])
        if self.vector and (self.initial["a"] is None or self.initial["b"] is None):
            self.initial["a"] = self.initial["b"] = None
        for block in blocks:
            if block.begins(self.initial):
                for name, value in block.values.items():
                    if self.initial[name] is not None or self.needs_values:
                        self.initial[name] = value
        self.pulsing = sorted({n for b in blocks for n, _ in b.sources if n in INPUTS})
        # The search visits sets, so its order must not change the next design.
        self.machine = self.machine_type(random.Random(rng.random()), blocks, self.initial)
        self.choose_clocks()
        wires, names = [], [n for n in STATES if not (self.vector and n in "ab")]
        body = [block.text(rng, wires, self.vector) for block in blocks]
        rng.shuffle(body)
        declared = [f"logic {n}{'' if (v := self.initial[n]) is None else f' = {v:d}'};"
                    for n in names]
        if self.vector:
            start = "" if self.initial["a"] is None else \
                f" = 2'b{self.initial['b']:d}{self.initial['a']:d}"
            declared += [f"logic [1:0] v{start};", "wire a = v[0], b = v[1];"]
        self.free = [n for n in names if self.initial[n] is None] + \
            ["v"] * (self.vector and self.initial["a"] is None)
        self.source = "\n  ".join(["module m(input logic clk, r, s, x);", *declared,
                                   "wire wb = b;", *wires, *body, *lines]) + "\nendmodule\n"

    def unreplayable(self, entry):
        """Return whether a trace may need a reset to have made no edge at time zero.

        If only a declaration makes a reset active, simulators differ on that. The
        replay tool also cannot start a vector of which a reset sets one bit."""
        row = self.row(entry["trace"][0])
        first = self.blocks[0]
        if self.vector and "v" in self.free and first.sources and len(first.values) == 1:
            return True
        return any(self.initial[name] is None and row[name] != value
                   for block in self.blocks if block.begins(self.initial)
                   for name, value in block.values.items())

    def starts(self):
        for row in itertools.product((False, True), repeat=len(STATES)):
            state = dict(zip(STATES, row))
            if all(self.initial[n] in (None, v) for n, v in state.items()):
                yield state

    def moves(self, before, pulsing):
        """Yield the moves from a state to every next sample."""
        for row in itertools.product((False, True), repeat=len(INPUTS)):
            for n in range(len(pulsing) + 1):
                for pulses in itertools.combinations(pulsing, n):
                    yield self.machine.move(before, dict(zip(INPUTS, row)), pulses)

    def explore(self, depth=None, pulsing=None):
        """Return the first sample of each event, and whether some path never ends."""
        pulsing = self.pulsing if pulsing is None else pulsing
        first, layer = {}, {(tuple(s.items()), frozenset()) for s in self.starts()}
        seen, following, t = set(layer), {}, 0
        while layer and t != depth:
            fresh = set()
            for node in layer:
                for move in self.moves(dict(node[0]), pulsing):
                    if not self.legal(move):
                        continue
                    events, rest = observe(self.goals, node[1], move)
                    for key in events:
                        first.setdefault(key, t)
                    after = tuple(sorted(move[3].items())), rest
                    fresh.add(after)
                    following.setdefault(node, set()).add(after)
            layer = fresh if depth else fresh - seen
            seen |= fresh
            t += 1
        if depth:
            return first, bool(layer)
        # Drop the nodes without a successor until none is left.
        alive = set(following)
        while dead := {n for n in alive if not following[n] & alive}:
            alive -= dead
        return first, any((tuple(s.items()), frozenset()) in alive for s in self.starts())

    def row(self, row):
        """Split a frame of a report into bits."""
        word = {n: bool(row[n]) for n in (*INPUTS, *STATES) if n in row}
        if self.vector:
            word["b"], word["a"] = (digit == "1" for digit in row["v"])
        return word

    def pulses_of(self, entry):
        return {(one["input"], one["before_sample"]) for one in entry.get("reset_pulses", [])}

    def pulses_at(self, pulses, t, inputs):
        """What the machine needs to know about the pulses before one sample."""
        return tuple(sorted(name for name, sample in pulses if sample == t))

    def follow(self, trace, pulses):
        """Return the events at the end of a trace, or None if it is not a legal run."""
        for state in self.starts():
            pending, events, now = frozenset(), None, state
            for t, row in enumerate(map(self.row, trace)):
                inputs = {name: row[name] for name in INPUTS}
                move = self.machine.move(now, inputs, self.pulses_at(pulses, t, inputs))
                if not self.legal(move) or any(move[0][name] != row[name] for name in STATES):
                    break
                events, pending = observe(self.goals, pending, move)
                now = move[3]
            else:
                return events
        return None


def witness(design, entry, name, trace, first, quiet):
    """Check one hit of a report. Return whether it needs a pulse."""
    sample = len(trace) - 1
    pulses = design.pulses_of(entry)
    check(sample == first[name], (design.source, name, first, entry))
    check(quiet is None or bool(pulses) == (quiet.get(name) != sample),
          (design.source, name, quiet, entry))
    run = design.follow(trace, pulses)
    check(run is not None and name in run, (design.source, name, run, entry))
    for pulse in pulses:
        fewer = design.follow(trace, pulses - {pulse})
        check(fewer is None or name not in fewer, (design.source, name, pulse, entry))
    return bool(pulses)


def bounded(exe, rng, sim, kind=Design):
    design, depth = kind(rng, False), rng.randint(2, 5)
    first, going = design.explore(depth)
    quiet = design.explore(depth, [])[0]
    failed = any(kind == "assert" and key in first for key, (kind, *_) in design.goals.items())
    code = 2 if not going else 1 if failed else 0 if "k" in first else 4
    report = run_case(exe, design.source, depth, code, ("--antecedents", "--details"))
    counts = Counter()
    for p in report["properties"]:
        key = p["id"]
        entries = [(key, p, "FAILED" if p["kind"] == "assert" else "COVERED")]
        if design.goals[key][2]:
            entries.append((key + " trigger", p["antecedent"], "REACHED"))
        for name, entry, hit in entries:
            check((entry["status"] == hit) == (name in first), (design.source, name, first, entry))
            if name not in first:
                continue
            check(entry.get("completion_sample", entry["sample"]) == first[name],
                  (design.source, name, first, entry))
            counts["witnesses"] += 1
            counts["pulses"] += witness(design, entry, name, entry["trace"], first, quiet)
            if sim and entry is p:
                if design.unreplayable(entry):
                    counts["not replayed"] += 1
                else:
                    replay(sim, design.source, report, key, design.free)
                    counts["replayed"] += 1
    return counts


def proved(exe, rng, smt, kind=Design):
    """Compare both unbounded modes with a search of all states."""
    design = kind(rng, True)
    first, endless = design.explore()
    # The first eight samples are searched for a contradiction before anything else.
    early_end = not endless and not design.explore(8)[1]
    counts = Counter()
    with tempfile.TemporaryDirectory() as work:
        sv = Path(work) / "design.sv"
        sv.write_text(design.source)
        for key in design.goals:
            out = Path(work) / key
            r = subprocess.run([exe, "--total-timeout-s", "20", "--find-invariant", key, "m", sv,
                                out], capture_output=True, text=True, timeout=60)
            status = json.loads((out / "invariant.json").read_text())
            wanted = ("INCONSISTENT" if early_end else "FAILED" if key in first else
                      "INVARIANT_FOUND" if endless else "INCONSISTENT")
            check(r.stdout.strip() == wanted, (design.source, key, first, endless, r, status))
            counts[wanted] += 1
            if wanted == "FAILED":
                base = status["targets"][0]["checks"]["base"]
                witness(design, base, key, base["frames"], first, None)
            if smt and wanted == "INVARIANT_FOUND":
                for query in sorted(out.glob("*.smt2")):
                    answer = subprocess.run([smt, query], capture_output=True, text=True,
                                            timeout=60)
                    check(answer.stdout.split() == ["unsat"], (design.source, query, answer))
                    counts["queries"] += 1
            k = rng.randint(1, 3)
            out = Path(work) / (key + "-k")
            r = subprocess.run([exe, "--k-induct", key, "m", str(k), sv, out],
                               capture_output=True, text=True, timeout=60)
            status = r.stdout.strip()
            fails = key in first and first[key] < k + (design.goals[key][3][-1][0] or 0)
            check(status != "ALL_UNSAT" or (key not in first and endless), (design.source, key, r))
            check((status == "BASE_FAILED") == fails or status == "INCONSISTENT",
                  (design.source, key, k, first, r))
            check(status != "INCONSISTENT" or not endless, (design.source, key, r))
            counts[status] += 1
    return counts


SYNC = """module m(input logic clk, rst_n, d);
  logic [1:0] sync;
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) sync <= 0; else sync <= {sync[0], 1'b1};
  wire ready = sync[1];
  logic q, done;
  always_ff @(posedge clk or negedge ready) if (!ready) q <= 0; else q <= d;
  always_ff @(posedge clk) done <= q;
"""


def facts(report):
    return {p["id"]: (p["status"], p.get("sample"), p.get("reset_pulses"))
            for p in report["properties"]}


def directed(exe, sim):
    # A reset synchronizer. Its output clears q as soon as rst_n falls, also for
    # one short pulse. q can first be high four samples after the last reset.
    source = SYNC + """  clear: assert property (@(posedge clk) !ready |-> !q);
      early: cover property (@(posedge clk) !rst_n ##1 rst_n[*3] ##0 q);
      late: cover property (@(posedge clk) !rst_n ##1 rst_n[*3] ##1 q);
      drop: cover property (@(posedge clk) sync == 3 && rst_n ##1 rst_n && !ready);
      rise: assert property (@(posedge clk) disable iff (!ready) d |=> q);
      copy: assert property (@(posedge clk) disable iff (!ready) ready && d |=> q);
      bare: assert property (@(posedge clk) sync == 3 && d |=> q);
      high: cover property (@(posedge clk) disable iff (ready) ready);
      low: cover property (@(posedge clk) disable iff (!ready) !ready);
      still: cover property (@(posedge clk) disable iff (!done) done);
    endmodule"""
    r = run_case(exe, source, 6, 1, ())
    pulse = [{"input": "rst_n", "before_sample": 1}]
    # A check that starts at the edge which raises ready is not canceled, although
    # that edge still resets q.
    check(facts(r) == {"clear": ("BOUNDED_SAFE", None, None), "early": ("NOT_REACHED", None, None),
                       "late": ("COVERED", 4, None), "drop": ("COVERED", 1, pulse),
                       "rise": ("FAILED", 1, None), "copy": ("BOUNDED_SAFE", None, None),
                       "bare": ("FAILED", 1, None), "high": ("COVERED", 0, None),
                       "low": ("COVERED", 0, None), "still": ("COVERED", 0, None)}, r)
    if sim:
        for key in ("late", "drop", "rise", "bare", "high", "low", "still"):
            replay(sim, source, r, key, ["sync", "q", "done"])

    # At one edge a rises and changes b, which resets c. c follows the first value
    # of b as well as the last one.
    for value in (0, 1):
        source = f"""module m(input logic clk, x, y);
      logic a = 0, b = 0, c = 1;
      always_ff @(posedge clk) a <= x;
      always_ff @(posedge clk or posedge a) if (a) b <= {value}; else b <= y;
      always_ff @(posedge clk or posedge b) if (b) c <= 0; else c <= 1;
      brief: cover property (@(posedge clk) x && y ##1 !b && !c);
      now: assert property (@(posedge clk) disable iff (!c) !(!a && x && {'!' * value}y));
      then: assert property (@(posedge clk) disable iff (b) !x ##1 x && y |-> c);
    endmodule"""
        r = run_case(exe, source, 5, 4 if value else 0, ("--details",))
        brief = ("NOT_REACHED", None, None) if value else ("COVERED", 1, None)
        check(facts(r) == {"brief": brief, "now": ("BOUNDED_SAFE", None, None),
                           "then": ("BOUNDED_SAFE", None, None)}, r)
        if sim and not value:
            replay(sim, source, r, "brief")

    # Constant conditions select the reset values. The skipped branch assigns nothing.
    for value in (0, 1):
        r = run_case(exe, f"""module m #(parameter SET = {value}) (input logic clk, rst, d);
          logic q; logic [1:0] n;
          always_ff @(posedge clk or posedge rst)
            if (rst) begin
              if (SET) q <= 1; else q <= 0;
              case (SET) 0: n <= 2; default: n <= 1; endcase
            end else begin q <= d; n <= n + 1; end
          p: assert property (@(posedge clk) rst |-> q == SET && n == {2 - value});
          c: cover property (@(posedge clk) rst);
        endmodule""", 4, 0, ())
        check(facts(r)["p"][0] == "BOUNDED_SAFE", r)

    # An unused source of a reset, wide registers and a reset through ports.
    r = run_case(exe, """module unit #(parameter USE = 0, parameter logic [79:0] INIT = 0)
        (input logic clk, rst_n, wipe, d, output logic [79:0] q);
      wire clear_n = rst_n && !(USE && wipe);
      always_ff @(posedge clk or negedge clear_n) if (!clear_n) q <= INIT; else q <= {q[78:0], d};
    endmodule
    module m(input logic clk, rst_n, d);
      logic [2:0] n = 0; logic wipe = 1; logic [79:0] a, b;
      always_ff @(posedge clk) begin n <= n + 1; wipe <= 0; if (n == 2) wipe <= 1; end
      unit u(.clk(clk), .rst_n(rst_n), .wipe(wipe), .d(d), .q(a));
      unit #(.USE(1), .INIT(80'hff)) w(.clk(clk), .rst_n(rst_n), .wipe(wipe), .d(d), .q(b));
      default disable iff (!rst_n);
      off: assert property (@(posedge clk) n == 3 |-> wipe && b == 80'hff);
      on: assert property (@(posedge clk) n == 3 |-> a == 0);
      first: assert property (@(posedge clk) n == 0 |-> b == 80'hff);
    endmodule""", 5, 1, ())
    check(facts(r) == {"off": ("BOUNDED_SAFE", None, None), "on": ("FAILED", 3, None),
                       "first": ("FAILED", 0, None)}, r)


    # After the last edge q can hold a value read outside the memory. The witness
    # lists it only if no other path exists.
    for far in (True, False):
        r = run_case(exe, f"""module m(input logic clk, w, x, input logic [1:0] i);
          logic mem [0:2]; logic q;
          always_ff @(posedge clk) begin q <= mem[i]; if (w) mem[i] <= x; end
          far: assume property (@(posedge clk) i == 3 || {not far:d});
          p: assert property (@(posedge clk) disable iff (q) x);
          c: cover property (@(posedge clk) disable iff (!q) x ##1 x);
        endmodule""", 4, 1, ())
        found = [(p["sample"], [read["sample"] for read in p.get("unknown_reads", [])])
                 for p in r["properties"]]
        check(found == ([(0, [0]), (1, [0, 1])] if far else [(0, []), (1, [])]), r)


def late(exe, rng):
    """Compare a counter with a search over its values beyond 32 samples."""
    depth, limit = rng.randint(32, 40), rng.randint(9, 31)
    start, bad = rng.randrange(limit), rng.randrange(1, limit + 1)
    source = f"""module m(input logic clk, x);
      logic [4:0] n = {start}; logic full = 0;
      always_ff @(posedge clk) full <= n == {limit};
      always_ff @(posedge clk or posedge full) if (full) n <= {start}; else n <= n + 5'(x);
      p: assert property (@(posedge clk) disable iff (full) n == {bad} |=> n == {bad});
      c: cover property (@(posedge clk) disable iff (!full) n == {bad});
      never: assert property (@(posedge clk) full |-> n == {start});
    endmodule"""
    first, layer = {}, {(start, False)}
    for t in range(depth):
        following = set()
        for n, full in layer:
            for x in (0, 1):
                rises = n == limit
                after = start if rises or full else n + x
                if rises and n == bad:
                    first.setdefault("c", t)
                # The next edge must not raise full either.
                if n == bad and not rises and after not in (bad, limit) and t + 1 < depth:
                    first.setdefault("p", t + 1)
                following.add((after, rises))
        layer = following
    report = run_case(exe, source, depth, 1 if "p" in first else 0 if "c" in first else 4, ())
    found = {p["id"]: p["sample"] for p in report["properties"] if "sample" in p}
    check(found == first, (source, first, found))
    return max(first.values(), default=0) >= 8


def rejections(exe):
    head = "module m(input logic clk, rst, d, input logic [1:0] two);\n"
    goal = "\n p: assert property (@(posedge clk) q |-> q);\nendmodule\n"
    form = "asynchronous reset must combine bits of inputs and registers with and, or, not"
    pair = "an asynchronous reset cannot need two levels of registers at once: b0, b1"
    twice = "two assignments at one edge could pulse the asynchronous reset from b"
    cycle = "an asynchronous reset cannot depend on a register that it resets"
    start = "an asynchronous reset that starts active requires equal initial and reset values of q"

    def with_reset(lines, signal="b", clear="q <= 0", declare="logic q;"):
        return (f"{head} {declare} {lines}\n always_ff @(posedge clk or posedge {signal}) "
                f"if ({signal}) {clear}; else q <= d;{goal}")
    clocked = "always_ff @(posedge clk)"
    for lines, reason in (
            (f"logic b; {clocked} begin b <= 1; if (d) b <= 0; end", twice),
            (f"logic b; {clocked} begin b <= d; if (rst) b <= 0; end", twice),
            (f"logic b; {clocked} begin if (d) b <= rst; b <= 0; end", twice),
            (f"logic b; {clocked} begin case (two) 0: b <= 1; endcase b <= d; end", twice),
            # Another reset before it, which has one assignment.
            (f"logic a, b, o; {clocked} a <= d; always_ff @(posedge clk or posedge a) "
             f"if (a) o <= 0; else o <= d; {clocked} begin b <= 1; if (d) b <= 0; end", twice),
            (f"logic b = 1; {clocked} b <= d; ", None),
            (f"logic b0, b1; wire b = b0 && b1; {clocked} begin b0 <= d; b1 <= b0; end", pair),
            (f"logic b0, b1; wire b = b0 ^ b1; {clocked} begin b0 <= d; b1 <= b0; end", form),
            (f"logic [1:0] n; wire b = n == 2; {clocked} n <= n + 1;",
             "an asynchronous reset cannot need two levels of registers at once: n[0], n[1]"),
            (f"logic [1:0] n; wire b = n + 1; {clocked} n <= n + 1;", form),
            ("wire b = 1'b0;", form),
            ("logic b = 0;", "expected an assignment to a signal of an asynchronous reset: b"),
            ("logic k = 1; wire b = rst & k;",
             "expected an assignment to a signal of an asynchronous reset: k"),
            (f"logic b0; wire b = b0 || 1'b1; {clocked} b0 <= d;",
             "an asynchronous reset must be able to change"),
            (f"logic b0, b; always_comb b = b0; {clocked} b0 <= d;",
             "asynchronous reset cannot come from always_comb logic")):
        if reason:
            rejected(exe, ["m", "4"], with_reset(lines), reason)
        else:
            run_case(exe, with_reset(lines), 4, 0, ())
    # The process that drives its own reset, and two that reset each other.
    rejected(exe, ["m", "4"], with_reset("wire b = q;"), cycle)
    rejected(exe, ["m", "4"], with_reset(
        "logic b; always_ff @(posedge clk or posedge q) if (q) b <= 0; else b <= d;"), cycle)
    run_case(exe, with_reset(
        "logic b; always_ff @(posedge clk or posedge rst) if (rst) b <= 0; else b <= d;"), 4, 0, ())
    # A source that is active from its declaration on makes no edge.
    source = f"logic b = 1; {clocked} b <= d;"
    rejected(exe, ["m", "4"], with_reset(source, declare="logic q = 1;"), start)
    run_case(exe, with_reset(source, declare="logic q = 0;"), 4, 0, ())
    # Several assignments are fine if the reset value comes last or they exclude each other.
    for body in ("b <= 0; if (d) b <= 1;", "if (d) b <= 1; else b <= rst;", "b <= d; b <= 1;",
                 "case (two) 0: b <= 1; 1: b <= d; default: b <= 0; endcase"):
        run_case(exe, with_reset(f"logic b; {clocked} begin {body} end"), 4, 0, ())

    across = "disable iff across samples requires an OR of terms"
    memory = "disable iff cannot read with an index that may lie"
    design = head + """ logic a, b, e; logic [1:0] n; logic [1:0] mem [0:2];
      wire w = a && b; wire l = a; logic z; always_comb z = a;
      always_ff @(posedge clk) begin a <= d; b <= rst; n <= n + 1; if (rst) n <= 0;
        e <= 1; if (d) e <= 0; mem[two] <= n; end
    """
    # With several signals or a block an assertion can be canceled by a moment between two values,
    # and an assumption released.
    for condition in ("a && b", "w", "l != a", "n == 0", "e", "a != rst", "z"):
        rejected(exe, ["m", "4"], f"{design} e1: assume property (@(posedge clk) disable iff "
                 f"({condition}) d |=> d);\n g: cover property (@(posedge clk) d);\nendmodule\n",
                 across)
    for condition, body, result in (
            ("a && b", "d |=> d", 1), ("w", "d |=> d", 1), ("l != a", "d |=> d", 1),
            ("n == 0", "d |=> d", 1), ("e", "d |=> d", 0), ("a != rst", "d |=> d", 0),
            ("z", "d |=> d", 0),
            ("mem[two] == 0", "d", memory), ("$past(a)", "d", ""),
            ("!e", "d |=> d", 0), ("n == 0 && w || z", "d", 1), ("mem[1] == 0", "d", 1),
            ("!(l || rst)", "d", 1)):
        source = (f"{design} p: assert property (@(posedge clk) disable iff ({condition}) "
                  f"{body});\n g: cover property (@(posedge clk) d);\nendmodule\n")
        if isinstance(result, int):
            run_case(exe, source, 4, result, ())
        else:
            rejected(exe, ["m", "4"], source, result)
    # Only the register can release this assumption. It follows d by one sample.
    for condition, code in (("a", 0), ("b && !b", 4)):
        run_case(exe, f"{design} e1: assume property (@(posedge clk) disable iff ({condition}) "
                 "d |=> !d);\n g: cover property (@(posedge clk) d ##1 d);\nendmodule\n",
                 4, code, ())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay each witness with kirimasim")
    parser.add_argument("--smt", help="repeat the queries of each invariant with this solver")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1224)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe, sim)
    rejections(exe)
    rng = random.Random(args.seed)
    counts = sum((bounded(exe, rng, sim) for _ in range(args.count)), Counter())
    counts["late hits"] = sum(late(exe, rng) for _ in range(args.count))
    counts += sum((proved(exe, rng, args.smt) for _ in range(args.count)), Counter())
    # Another seed can miss a rare kind.
    usual = args.count >= 40 and args.seed == parser.get_default("seed")
    check(not usual or all(counts[name] for name in (
        "witnesses", "pulses", "FAILED", "INVARIANT_FOUND", "ALL_UNSAT", "STEP_SAT", "BASE_FAILED",
        "late hits")), counts)
    print(f"{3 * args.count} designs checked: " +
          ", ".join(f"{count} {name}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
