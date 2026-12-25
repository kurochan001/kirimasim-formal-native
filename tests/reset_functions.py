# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check asynchronous resets that need several levels at once, such as a scan multiplexer.

The reference is the event simulator of register_resets.py. Between two samples the inputs can
take any values in any order there, and any of them can change together. The search follows
these walks until nothing new appears, so it also checks how many changes the checker allows.
"""
import argparse
import itertools
import random
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from antecedents import run_case
from disable import rejected, replay
from random_diff import check
from register_resets import ATOMS, INPUTS, NEXT, STATES, Block, Design, Machine, bounded, facts, \
    proved, witness

NEXT.update((name, lambda f, name=name: f[name]) for name in "bcd")
VECTORS = [dict(zip(INPUTS, row))
           for row in itertools.product((False, True), repeat=len(INPUTS))]


def tree(rng, depth, registers, wild=False):
    """A random function that needs at most one of the registers at once unless it is wild."""
    kind = rng.choice(["and", "or", "mux", "mux", "leaf"]) if depth else "leaf"
    if kind == "leaf":
        name = rng.choice(registers) if registers and rng.random() < 0.6 else rng.choice(INPUTS)
        return "leaf", name, rng.random() < 0.5
    first = registers if wild else ()
    if kind == "mux":
        return (kind, tree(rng, rng.randrange(2), first, wild),
                *(tree(rng, depth - 1, registers, wild) for _ in range(2)))
    return (kind, tree(rng, depth - 1, first if kind == "and" else registers, wild),
            tree(rng, depth - 1, registers, wild))


def leaves(node):
    return [node] if node[0] == "leaf" else [one for part in node[1:] for one in leaves(part)]


def written(rng, node, positive):
    """The gates for a function or its complement, in one of many ways."""
    kind, *parts = node
    if rng.random() < 0.2:
        return "not", written(rng, node, not positive)
    if kind == "leaf":
        return ("leaf", parts[0], True) if parts[1] == positive else \
            ("not", ("leaf", parts[0], True))
    if kind != "mux":
        rng.shuffle(parts)
        return ("and" if (kind == "and") == positive else "or",
                *(written(rng, part, positive) for part in parts))
    choice, yes, no = parts
    turned = rng.random() < 0.5
    parts = [written(rng, part, positive) for part in ((no, yes) if turned else (yes, no))]
    test = written(rng, choice, not turned)
    if rng.random() < 0.6:
        return "mux", test, *parts
    return "or", ("and", test, parts[0]), ("and", written(rng, choice, turned), parts[1])


def text(rng, node, names=str):
    kind, *parts = node
    if kind == "leaf":
        return names(parts[0])
    parts = [text(rng, part, names) if part[0] == "leaf" else f"({text(rng, part, names)})"
             for part in parts]
    if kind == "not":
        return rng.choice("!~") + parts[0]
    if kind == "mux":
        return f"{parts[0]} ? {parts[1]} : {parts[2]}"
    return f" {rng.choice(['&', '&&'] if kind == 'and' else ['|', '||'])} ".join(parts)


def value(node, now):
    """The value of gates. None is unknown, as in a simulator with four states."""
    kind, *parts = node
    if kind == "leaf":
        return None if now[parts[0]] is None else now[parts[0]] == parts[1]
    values = [value(part, now) for part in parts]
    if kind == "not":
        return None if values[0] is None else not values[0]
    if kind == "mux":
        choice, yes, no = values
        return yes if choice or (choice is None and yes == no) else None if choice is None else no
    decides = kind == "or"
    return decides if decides in values else None if None in values else not decides


def late(node, before, after, delayed):
    """The value while the leaves with these numbers still have their old level."""
    number = itertools.count()

    def visit(node):
        if node[0] == "leaf":
            return (before if next(number) in delayed else after)[node[1]]
        parts = [visit(part) for part in node[1:]]
        return not parts[0] if node[0] == "not" else any(parts) if node[0] == "or" else \
            all(parts) if node[0] == "and" else parts[1] if parts[0] else parts[2]
    return visit(node)


def fits(gates, level):
    """Whether no delay of a gate gives the signal this level when nothing else can.

    A constant is None. Without an edge a reset has no effect."""
    used = leaves(gates)
    names = sorted({name for _, name, _ in used if name in STATES})
    rows = [dict(zip(names, row)) for row in itertools.product((False, True), repeat=len(names))]
    delays = [set(some) for n in range(len(used) + 1)
              for some in itertools.combinations(range(len(used)), n)]
    active = {(i, j): value(gates, row | inputs) == level
              for i, row in enumerate(rows) for j, inputs in enumerate(VECTORS)}
    if len(set(active.values())) == 1:
        return None
    for i, row in enumerate(rows):
        if not any(active[i, j] for j in range(len(VECTORS))) and any(
                late(gates, row | a, row | b, some) == level
                for some in delays for a in VECTORS for b in VECTORS):
            return False
        # The registers change with the same inputs.
        for k, other in enumerate(rows):
            for j, inputs in enumerate(VECTORS):
                if not active[i, j] and not active[k, j] and any(
                        late(gates, row | inputs, other | inputs, some) == level
                        for some in delays):
                    return False
    return True


class Function(Block):
    """A process whose reset is a function of inputs and registers."""
    # Whether the first branch can test it in other words than the event.
    in_other_words = True

    def __init__(self, rng, names, registers):
        while True:
            self.function = tree(rng, rng.randint(1, 2), registers)
            self.high = rng.random() < 0.5
            self.gates = written(rng, self.function, self.high)
            if len(leaves(self.gates)) <= 7 and fits(self.gates, self.high):
                break
        super().__init__(rng, names, sorted({(name, level)
                                             for _, name, level in leaves(self.function)}))

    def active(self, now):
        """An unknown register does not matter if the reset is active with both of its values."""
        free = sorted({name for _, name, _ in leaves(self.function) if now[name] is None})
        return all(value(self.function, now | dict(zip(free, row)))
                   for row in itertools.product((False, True), repeat=len(free)))

    def flickers(self, before, after):
        """Whether a gate that sees some input late can make the reset active for a moment."""
        used = range(len(leaves(self.gates)))
        names = sorted({name for _, name, _ in leaves(self.gates) if name in STATES})
        return any(late(self.gates, before | states, after | states, some) == self.high and
                   not any(value(self.function, inputs | states) for inputs in (before, after))
                   for row in itertools.product((False, True), repeat=len(names))
                   for states in [dict(zip(names, row))]
                   for n in used for some in map(set, itertools.combinations(used, n)))

    def begins(self, initial):
        free = [name for name in (*INPUTS, *STATES) if initial.get(name) is None]
        return all(value(self.function, initial | dict(zip(free, row)))
                   for row in itertools.product((False, True), repeat=len(free)))

    def reset(self, rng, wires, target):
        high = self.high
        signal = text(rng, self.gates, target)
        if rng.random() < 0.7:
            wire = f"k{len(wires)}"
            wires.append(f"wire {wire} = {signal};")
            signal = wire
        if rng.random() < 0.5 or not self.in_other_words:
            test = signal if high else f"!({signal})"
        else:
            test = text(rng, written(rng, self.function, True), target)
        return f"({signal})", high, test


class Walks(Machine):
    """Between two samples the inputs take a list of values, the last one at the sample."""
    goals = {}

    def gap(self, before, inputs, pulses):
        now, seen, begins = dict(before), [], "r" not in before
        if begins:
            now = {name: before[name] if self.initial[name] is not None else None
                   for name in STATES} | dict.fromkeys(INPUTS)
        waiting = self.declared if begins else ()
        for step in (*pulses, tuple(inputs.values())):
            self.step(now, dict(zip(INPUTS, step)), seen, waiting)
        for name in STATES:
            if now[name] is None:
                self.settle(now, [{name: before[name]}], seen, waiting)
        return now, seen + [dict(now)]

    def step(self, now, inputs, seen, waiting):
        """Several inputs change together."""
        self.settle(now, [inputs], seen, waiting)

    def outcomes(self, before):
        """Return one walk to each state and each set of canceled goals, without the last step."""
        begins = "r" not in before
        first = {name: before[name] if not begins or self.initial[name] is not None else None
                 for name in STATES} | {name: before.get(name) for name in INPUTS}
        waiting = self.declared if begins else ()
        found = {(tuple(first.items()), frozenset()): ()}
        result, layer = {}, list(found)
        while layer:
            fresh = []
            for node in layer:
                for inputs in VECTORS:
                    now, seen = dict(node[0]), []
                    self.step(now, inputs, seen, waiting)
                    canceled = node[1] if begins else node[1] | {
                        key for key, (_, cancel, _, _) in self.goals.items()
                        if key not in node[1] and any(map(cancel, seen))}
                    after = tuple(now.items()), canceled
                    result.setdefault(after, found[node])
                    if after not in found:
                        found[after] = *found[node], tuple(inputs.values())
                        fresh.append(after)
            layer = fresh
        return [((walk, dict(state)), canceled) for (state, canceled), walk in result.items()]

    def walks(self, before):
        return [one for one, _ in self.outcomes(before)]


class Functions(Design):
    needs_values = False
    machine_type = Walks

    def choose_blocks(self, rng):
        joined = rng.choice([("ab", "c", "d"), ("a", "b", "cd"), ("a", "b", "c", "d")])
        while True:
            blocks = []
            for i, names in enumerate(joined):
                free = [name for name in "abcd" if name < names[0]]
                kind = rng.random()
                if kind < 0.6:
                    blocks.append(Function(rng, [*names], free))
                    continue
                choices = [*((name, level) for name in (*"rs", *free) for level in (0, 1))]
                some = rng.sample(choices, rng.choice([0, 1, 1, 2]))
                if len({name for name, _ in some}) == len(some):
                    blocks.append(Block(rng, [*names], sorted(some)))
                else:
                    blocks.append(Block(rng, [*names], some[:1]))
            if any(isinstance(block, Function) for block in blocks):
                return blocks, joined[0] == "ab"

    def moves(self, before, pulsing):
        # Without pulses all inputs change once and together.
        self.machine.goals = self.goals
        if not pulsing:
            for inputs in VECTORS:
                yield self.machine.move(before, inputs, ())
            return
        key = tuple(before.items())
        if key not in self.known:
            self.known[key] = self.machine.walks(before)
        for walk, frame in self.known[key]:
            yield self.machine.move(before, {name: frame[name] for name in INPUTS}, walk)

    def __init__(self, rng, simple):
        self.known = {}
        super().__init__(rng, simple)
        self.pulsing = self.pulsing or ["r"]

    def pulses_of(self, entry):
        # Without a reset that needs several levels the order does not matter.
        return {(one["input"], one["before_sample"], one.get("moment", 0))
                for one in entry.get("reset_pulses", [])}

    def unreplayable(self, entry):
        """The simulator starts a process if its reset turns from 0 to X. It can also see one of
        two inputs that change together before the other one."""
        functions = [block for block in self.blocks if isinstance(block, Function)]
        if super().unreplayable(entry) or any(
                name in STATES and self.initial[name] is None
                for block in functions for name, _ in block.sources):
            return True
        pulses, before = self.pulses_of(entry), None
        for t, row in enumerate(map(self.row, entry["trace"])):
            inputs = {name: row[name] for name in INPUTS}
            for step in (*self.pulses_at(pulses, t, inputs), tuple(inputs.values())):
                after = dict(zip(INPUTS, step))
                if before and any(block.flickers(before, after) for block in functions):
                    return True
                before = after
        return False

    def pulses_at(self, pulses, t, inputs):
        # A moment without a pulse has the values of the sample.
        steps = range(max([moment + 1 for _, sample, moment in pulses if sample == t], default=0))
        return tuple(tuple(inputs[name] != ((name, t, moment) in pulses) for name in INPUTS)
                     for moment in steps)


class Gaps(Functions):
    """The registers hold their values at the edges, so only the resets between them act."""
    CONDITIONS = {None: lambda f: False, "r": lambda f: f["r"], "!s": lambda f: not f["s"],
                  "r || x": lambda f: f["r"] or f["x"], "a": lambda f: f["a"],
                  "!c || s": lambda f: not f["c"] or f["s"]}

    def choose_blocks(self, rng):
        blocks, together = super().choose_blocks(rng)
        for block in blocks:
            block.next = {name: name for name in block.names}
        return blocks, together

    def __init__(self, rng):
        super().__init__(rng, False)
        lines = [line for line in self.source.splitlines()
                 if line.split(":")[0].strip() not in (*self.goals, "env", "endmodule")]
        self.goals, self.legal, self.known, self.machine.moves = {}, lambda move: True, {}, {}
        self.atoms = {}
        names = (*STATES, *INPUTS)

        def atom(frame):
            row = tuple(frame[name] for name in names)
            text = f"{{{', '.join(names)}}} == 7'b{''.join(str(int(bit)) for bit in row)}"
            self.atoms[text] = lambda f: tuple(f[name] for name in names) == row
            return text
        starts = list(self.starts())
        assigned = {name for block in self.blocks for name in block.defaults}
        for number in range(8):
            condition = rng.choice(list(self.CONDITIONS))
            if condition and condition.strip("!")[0] in assigned:
                condition = None
            self.goals[f"g{number}"] = goal = ["cover", self.CONDITIONS[condition], [], None]
            self.machine.goals = {"one": goal}
            choices = []
            for _ in range(4):
                before = rng.choice(self.machine.walks(rng.choice(starts)))[1]
                before = {name: rng.random() < 0.5 if bit is None else bit
                          for name, bit in before.items()}
                walks = [walk for walk, canceled in self.machine.outcomes(before) if not canceled]
                rng.shuffle(walks)
                choices += [(len(walk), before, state) for walk, state in walks]
            # Prefer what needs many changes of the inputs, or what no change can reach.
            if choices:
                _, before, after = max(choices, key=lambda one: one[0])
            if rng.random() < 0.3 or not choices:
                after = {name: rng.random() < 0.5 for name in names}
            goal[3] = [(0, atom(before)), (1, atom(after))]
            clause = f"disable iff ({condition}) " if condition else ""
            lines.append(f"  g{number}: cover property (@(posedge clk) {clause}"
                         f"{goal[3][0][1]} ##1 {goal[3][1][1]});")
        self.source = "\n".join([*lines, "endmodule", ""])


def gaps(exe, rng):
    design = Gaps(rng)
    with patch.dict(ATOMS, design.atoms):
        return compared(exe, design)


def compared(exe, design):
    first = design.explore(2)[0]
    report = run_case(exe, design.source, 2, 0 if len(first) == len(design.goals) else 4,
                      ("--details",))
    counts = Counter()
    for p in report["properties"]:
        key = p["id"]
        check((p["status"] == "COVERED") == (key in first), (design.source, key, first, p))
        counts["gaps"] += 1
        if key in first:
            witness(design, p, key, p["trace"], first, None)
            moments = {one["moment"] for one in p.get("reset_pulses", []) if "moment" in one}
            counts[f"gaps with {len(moments)} moments"] += 1
    return counts


def acceptance(exe, rng, count):
    """Accept only functions that no delay of a gate can turn into something else."""
    counts = Counter()
    while sum(counts.values()) < count:
        wild = rng.random() < 0.3
        gates = written(rng, tree(rng, rng.randint(1, 3), "ab", wild), high := rng.random() < 0.5)
        if not 2 <= len(leaves(gates)) <= 8:
            continue
        source = f"""module m(input logic clk, r, s, x);
          logic a, b, c;
          always_ff @(posedge clk) begin a <= x; b <= s; end
          wire k = {text(rng, gates)};
          always_ff @(posedge clk or {'pos' if high else 'neg'}edge k)
            if ({'' if high else '!'}k) c <= 0; else c <= x;
          p: assert property (@(posedge clk) k == 1'b{high:d} |-> !c);
        endmodule"""
        with tempfile.TemporaryDirectory() as work:
            sv = Path(work) / "design.sv"
            sv.write_text(source)
            r = subprocess.run([exe, "m", "3", sv, Path(work) / "out"], text=True,
                               capture_output=True, timeout=60)
        if (expected := fits(gates, high)) is None:
            check(r.returncode in (0, 2), (source, r))
            counts["constant"] += 1
        elif expected:
            # The checker does not see that a register always decides alone in "a & b | a & !b".
            # It also lets a register change together with an input, which could reset it.
            twice = Counter(name for _, name, _ in leaves(gates) if name in STATES)
            careful = wild and ("two levels of registers" in r.stderr or
                                "while an input changes" in r.stderr and
                                max(twice.values(), default=0) > 1)
            check(careful or r.stdout.strip() == "BOUNDED_SAFE", (source, r))
            counts["accepted" if not careful else "rejected with care"] += 1
        else:
            check(r.returncode == 2 and any(reason in r.stderr for reason in (
                "two levels of registers",
                "could be active for a moment while an input changes")), (source, r))
            counts["rejected"] += 1
    return counts


SCAN = """module m(input logic clk, rst_n, scan, scan_rst_n, d);
  logic [1:0] sync; logic q;
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) sync <= 0; else sync <= {sync[0], 1'b1};
  wire ready = scan ? scan_rst_n : sync[1];
  always_ff @(posedge clk or negedge ready) if (!ready) q <= 0; else q <= d;
"""


def directed(exe, sim):
    # A reset synchronizer that a scan mode can bypass.
    source = SCAN + """  clear: assert property (@(posedge clk) !ready |-> !q);
      mode: assert property (@(posedge clk) !scan && !sync[1] |-> !q);
      bypass: assert property (@(posedge clk) !sync[1] |-> !q);
      drop: cover property (@(posedge clk) d && ready ##1 !q && rst_n && ready);
      quiet: cover property (@(posedge clk) d && ready ##1 !q && rst_n && ready && !scan);
    endmodule"""
    r = run_case(exe, source, 5, 1, ("--details",))
    found = {name: one[:2] for name, one in facts(r).items()}
    check(found == {"clear": ("BOUNDED_SAFE", None), "mode": ("BOUNDED_SAFE", None),
                    "bypass": ("FAILED", 0), "drop": ("COVERED", 1), "quiet": ("COVERED", 1)}, r)
    # The input changes for a moment to the scan mode, whose reset is active.
    pulses = facts(r)["quiet"][2]
    check({p["input"] for p in pulses} in ({"scan"}, {"scan", "scan_rst_n"}) and
          {p["before_sample"] for p in pulses} == {1} and
          len({p["moment"] for p in pulses}) == 1, r)
    if sim:
        for key in ("bypass", "drop", "quiet"):
            replay(sim, source, r, key, ["sync", "q"])

    # The first change resets a, and only then the second one can reset q.
    source = """module m(input logic clk, r, s, t);
      logic a, q;
      always_ff @(posedge clk or posedge r) if (r) a <= 0; else a <= 1;
      wire k = s & (t | !a);
      always_ff @(posedge clk or posedge k) if (k) q <= 0; else q <= 1;
      one: cover property (@(posedge clk) a && q ##1 !q && a && !k);
      two: cover property (@(posedge clk) a && q ##1 !q && !a && !k && !r);
      never: assert property (@(posedge clk) !a && s |-> !q);
      stay: assert property (@(posedge clk) disable iff (t) a && q ##1 !q |-> !a || s);
    endmodule"""
    r = run_case(exe, source, 5, 0, ("--details",))
    check(facts(r)["one"][2] and facts(r)["two"][2], r)
    if sim:
        for key in ("one", "two"):
            replay(sim, source, r, key, ["a", "q"])

    # Only five changes one after another reset all registers but g. Each of the four products
    # forbids to have two of them at once or in another order. The inputs reach a, b and c
    # directly or through one more register.
    for chain in (False, True):
        resets = "\n".join(
            f"""logic {n}0 = 1; always_ff @(posedge clk or posedge {r}) if ({r}) {n}0 <= 0;
                else {n}0 <= 1;
                always_ff @(posedge clk or negedge {n}0) if (!{n}0) {n} <= 0; else {n} <= 1;"""
            if chain else
            f"always_ff @(posedge clk or posedge {r}) if ({r}) {n} <= 0; else {n} <= 1;"
            for r, n in (("r1", "a"), ("r2", "b"), ("r3", "c")))
        source = f"""module m(input logic clk, r1, r2, r3, s1, s2);
          logic a = 1, b = 1, c = 1, f1 = 1, f2 = 1, g = 1;
          {resets}
          always_ff @(posedge clk or posedge s1) if (s1) f1 <= 0; else f1 <= 1;
          always_ff @(posedge clk or posedge s2) if (s2) f2 <= 0; else f2 <= 1;
          wire k = s1 & a | s1 & !b | s2 & b | s2 & !c;
          always_ff @(posedge clk or posedge k) if (k) g <= 0; else g <= 1;
          five: cover property (@(posedge clk) {{a, b, c, f1, f2, g}} == 6'b111111 ##1
                                {{a, b, c, f1, f2, g, r1, r2, r3, s1, s2}} == 11'b000001_00000);
        endmodule"""
        r = run_case(exe, source, 3, 0, ("--details",))
        pulses = sorted((p["moment"], p["input"]) for p in facts(r)["five"][2])
        check([name for _, name in pulses] == ["r1", "s1", "r2", "s2", "r3"] and
              [moment for moment, _ in pulses] == [0, 1, 2, 3, 4], r)
        if sim:
            replay(sim, source, r, "five")

    # The inputs first take the values of the sample, and then r changes for a moment.
    source = """module m(input logic clk, r, v);
      logic b = 1, p = 1;
      always_ff @(posedge clk or posedge r) if (r) b <= 0; else b <= 1;
      wire k = v & b & !r;
      always_ff @(posedge clk or posedge k) if (k) p <= 0; else p <= 1;
      late: cover property (@(posedge clk) b && p && !v ##1 !b && !p && v && !r);
    endmodule"""
    r = run_case(exe, source, 3, 0, ("--details",))
    check(facts(r)["late"][2] == [{"input": "r", "before_sample": 1, "moment": 1}], r)
    if sim:
        replay(sim, source, r, "late")

    # Before sample 0 a register without a first value has none that could activate a reset,
    # unless both values do or another reset has given it one.
    source = """module m(input logic clk, a, b, r, x);
      logic q, u, f = 1, g = 1, h = 1, l = 1, n = 1, o = 1, p = 1;
      always_ff @(posedge clk) u <= x;
      always_ff @(posedge clk) g <= x;
      always_ff @(posedge clk or posedge r) if (r) q <= 0; else q <= x;
      always_ff @(posedge clk or posedge b) if (b) f <= 0; else f <= 1;
      wire k = u ? a : b, j = q & a, i = !q & a, y = g & a;
      always_ff @(posedge clk or posedge k) if (k) p <= 0; else p <= 1;
      always_ff @(posedge clk or posedge j) if (j) o <= 0; else o <= 1;
      always_ff @(posedge clk or posedge q) if (q) n <= 0; else n <= 1;
      always_ff @(posedge clk or posedge i) if (i) l <= 0; else l <= 1;
      always_ff @(posedge clk or posedge y) if (y) h <= 0; else h <= 1;
      both: cover property (@(posedge clk) !p && !a && !b);
      half: cover property (@(posedge clk) !p && !a && !b && f);
      one: cover property (@(posedge clk) !o && !a);
      alone: cover property (@(posedge clk) !n && !q);
      other: cover property (@(posedge clk) !l && !a && !r);
      first: cover property (@(posedge clk) !h && !a);
    endmodule"""
    r = run_case(exe, source, 4, 0, ("--details",))
    check([(key, one[0], one[1]) for key, one in facts(r).items()] ==
          [(key, "COVERED", sample) for key, sample in (
              ("both", 0), ("half", 1), ("one", 1), ("alone", 1), ("other", 0), ("first", 0))], r)
    if sim:
        for key in facts(r):
            replay(sim, source, r, key, ["q", "u"])

    # One change releases the assumption, and another one without s resets q.
    source = """module m(input logic clk, s, t, x);
      logic q;
      wire k = t & !s;
      always_ff @(posedge clk or posedge k) if (k) q <= 0; else q <= 1;
      env: assume property (@(posedge clk) disable iff (s) x |=> x);
      both: cover property (@(posedge clk) x && !t && !s ##1 !x && !q && !t && !s);
    endmodule"""
    r = run_case(exe, source, 3, 0, ("--details",))
    check(len({p["moment"] for p in facts(r)["both"][2]}) == 2, r)
    if sim:
        replay(sim, source, r, "both", ["q"])

    # At one edge a rises, and b, which rises too, resets a at once. Both levels of a count.
    for level, start in ((1, 0), (0, 1)):
        source = f"""module m(input logic clk, s, x);
          logic a = {start}, b = 0, q = 1;
          always_ff @(posedge clk) b <= x;
          always_ff @(posedge clk or posedge b) if (b) a <= 0; else a <= 1;
          wire k = s & (a == 1'b{level});
          always_ff @(posedge clk or posedge k) if (k) q <= 0; else q <= 1;
          first: assert property (@(posedge clk) s && x && !b |=> !q);
          seen: cover property (@(posedge clk) s && x && !b ##1 !a && b && !q);
        endmodule"""
        r = run_case(exe, source, 5, 0, ("--details",))
        check(facts(r)["first"][0] == "BOUNDED_SAFE" and facts(r)["seen"][1] == 1, r)
        if sim:
            replay(sim, source, r, "seen")


def rejections(exe):
    head = "module m(input logic clk, r, s, d, input logic [1:0] two);\n logic q, a, b;\n" \
           " always_ff @(posedge clk) begin a <= d; b <= a; end\n"
    form = "asynchronous reset must combine bits of inputs and registers with and, or, not"
    pair = "an asynchronous reset cannot need two levels of registers at once: a, b"
    moment = "an asynchronous reset could be active for a moment while an input changes: r"
    level = "the first branch must test the active level of the asynchronous reset"
    for signal, test, reason in (
            ("r ^ s", None, form), ("two + 1", None, form), ("two * two == 1", None, form),
            ("r & two[0]", None, None), ("two == 2", None, None), ("two == 2", "two > 1", level),
            ("two == 2", "two[1] & !two[0]", None), ("two == 2", "two[1]", level),
            ("&two", "two == 3", None), ("|two", "!(~two[0] & !two[1])", None),
            ("|two", "two != 0", None), ("~|two", "!two", None), ("^two", None, form),
            ("a & b", None, pair), ("a & b & r", None, pair), ("r ? a & b : s", None, pair),
            ("a ? b : r", None, pair), ("r & !r", None, "must be able to change"),
            ("r & !r | a", None, moment), ("(r | a) & (!r | s)", None, None),
            ("(r | a) & (!r | b)", None, moment), ("r ? b : a", None, None),
            ("s & a | r & !r & a & !a", None, moment), ("r ? 1'b1 : a", None, None),
            ("r ? a : 1'b1", None, None), ("(s | 1'b1) & (r ? a : s & 1'b0)", None, None),
            ("r & (s ? !a : !b) | r & !a & !b", None, None),
            ("r ? s : a", "s ? r : a", level), ("r ? s : a", "r & s | a", level),
            ("r ? s : a", "r & s | !r & a | s & a & d", level),
            ("r ? s : a", "r & s | !r & a | s & a", None),
            ("r ? s : a", "(!r | s) & (r | a)", None), ("r ? s : a", "k == 1", None),
            ("(r ? s : a) != 0", "0 != {1'b0, k}", None), ("(r ? s : a) == 1", "!k == 0", None),
            ("r ? s : a", "k == 2", level), ("r ? s : a", "k == 0", level)):
        source = (f"{head} wire k = {signal};\n always_ff @(posedge clk or posedge k) "
                  f"if ({test or 'k'}) q <= 0; else q <= d;\n"
                  " p: assert property (@(posedge clk) k |-> !q);\nendmodule\n")
        if reason:
            rejected(exe, ["m", "4"], source, reason)
        else:
            run_case(exe, source, 4, 0, ())
    # The first values make this one active, whatever the inputs are.
    for first in (0, 1):
        source = f"""module m(input logic clk, s, d);
          logic a = 0, b = 0, q = {first};
          always_ff @(posedge clk) begin a <= d; b <= a; end
          wire k = s ? !a : !b;
          always_ff @(posedge clk or posedge k) if (k) q <= 0; else q <= d;
          p: assert property (@(posedge clk) k |-> !q);
        endmodule"""
        if first:
            rejected(exe, ["m", "4"], source, "an asynchronous reset that starts active requires "
                     "equal initial and reset values of q")
        else:
            run_case(exe, source, 4, 0, ())
    many = " | ".join(f"(e[{i}] & r)" for i in range(12))
    rejected(exe, ["m", "4"], f"""module m(input logic clk, r, d);
      logic [11:0] e; logic q; always_ff @(posedge clk) e <= {{e[10:0], d}};
      wire k = {many};
      always_ff @(posedge clk or posedge k) if (k) q <= 0; else q <= d;
      p: assert property (@(posedge clk) k |-> !q);
    endmodule""", "an asynchronous reset can read at most 12 signals")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay each witness with kirimasim")
    parser.add_argument("--smt", help="repeat the queries of each invariant with this solver")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1225)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe, sim)
    rejections(exe)
    rng = random.Random(args.seed)
    counts = acceptance(exe, rng, 2 * args.count)
    counts += sum((bounded(exe, rng, sim, Functions) for _ in range(args.count)), Counter())
    counts += sum((proved(exe, rng, args.smt, Functions) for _ in range(args.count // 2)),
                  Counter())
    counts += sum((gaps(exe, rng) for _ in range(args.count)), Counter())
    # Another seed can miss a rare kind.
    usual = args.count >= 40 and args.seed == parser.get_default("seed")
    check(not usual or all(counts[name] for name in (
        "accepted", "rejected", "witnesses", "pulses", "FAILED", "INVARIANT_FOUND", "ALL_UNSAT",
        "BASE_FAILED", "gaps with 2 moments")), counts)
    print(f"{2 * args.count + args.count // 2} designs checked: " +
          ", ".join(f"{count} {name}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
