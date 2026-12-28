# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Signals of which loops assign some parts.

Several blocks may assign different bits of one signal, also in loops, whose variables select the
bits. Random blocks write parts of a vector, a structure or an array. The test runs the same
statements on its own and keeps for each bit its value and the condition under which it has one.
The checker must accept a design exactly if no two blocks assign the same bit, and every bit must
have the value that the test expects, for all inputs and in all modes. Bits that the text of a
block names but no pass of its loops assigns can have any value. With --sim the simulator replays
the witnesses.
"""
import argparse
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from random_diff import check
from skip import run

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
KINDS = ("vector", "struct", "packed", "array", "struct array", "member")


class Signal:
    """A signal "r" with elements low to high. Each has the same bits, numbered from the right."""

    def __init__(self, rng):
        self.kind = rng.choice(KINDS)
        self.low, self.size = rng.choice([0, 0, 0, 1, 2]), rng.randint(2, 6)
        self.high = self.low + self.size - 1
        self.up = rng.random() < 0.3
        span = f"[{self.low}:{self.high}]" if self.up else f"[{self.high}:{self.low}]"
        members = "struct packed {logic [1:0] y; logic x;}"
        self.fields = [""]
        # What can be selected in an element: the text and the numbers of the bits from the left.
        # The variable j selects one of the last bits.
        self.first = 1 if "struct" in self.kind else 0
        if self.kind in ("vector", "member"):
            self.bits, self.parts = [""], [("", [0])]
        elif "struct" in self.kind:
            self.bits = [".x", ".y[0]", ".y[1]"]
            self.parts = [(".x", [0]), (".y", [2, 1]), (".y[1]", [2]), (".y[{j}]", "j")]
        else:
            self.bits = ["[0]", "[1]", "[2]"]
            self.parts = [("", [2, 1, 0]), ("[1]", [1]), ("[2:1]", [2, 1]), ("[{j}]", "j")]
        if self.kind == "member":
            self.fields = [".p", ".q"]
            self.text = f"struct packed {{logic {span} p; logic {span} q;}} r;"
        else:
            self.text = {"vector": f"logic {span} r;", "struct": f"{members} {span} r;",
                         "packed": f"logic {span}[2:0] r;", "array": f"logic [2:0] r {span};",
                         "struct array": f"{members} r {span};"}[self.kind]
        if "struct" in self.text:
            # An array of packed structures needs a name for the type.
            kind, _, rest = self.text.partition("} ")
            self.text = f"typedef {kind}}} r_t; r_t {rest}"

    def name(self, slot):
        field, element, bit = slot
        return f"r{field}[{element}]{self.bits[bit]}"

    def slots(self):
        return [(field, i, bit) for field in self.fields for i in range(self.low, self.high + 1)
                for bit in range(len(self.bits))]


class Number:
    """An expression of loop variables that is constant in each pass."""

    def __init__(self, text, value):
        self.text, self.value = text, value


class Rejected(Exception):
    """The statement would read a bit without a value or select one outside the range."""


class Block:
    """The statements of one block and what they do, without any loop."""

    def __init__(self, design, clocked):
        self.design, self.rng, self.clocked = design, design.rng, clocked
        # The value of each bit and the condition under which it has one, both as texts.
        self.values, self.named, self.lines = {}, set(), []
        # Each block has its own kind of parts most of the time, so that several find a place.
        self.part = self.rng.choice(design.signal.parts)
        self.field = self.rng.choice(design.signal.fields)

    def number(self, names):
        """An index of the signal."""
        signal, rng = self.design.signal, self.rng
        name = rng.choice(names) if names else None
        if name is None:
            value = rng.randint(signal.low, signal.high)
            return Number(str(value), lambda env: value)
        form = rng.randrange(8)
        if form == 0:
            total = signal.low + signal.high
            return Number(f"{total} - {name}", lambda env: total - env[name])
        if form == 1:
            return Number(f"2 * {name}", lambda env: 2 * env[name])
        if form == 2:
            return Number(f"{name} + 1", lambda env: env[name] + 1)
        return Number(name, lambda env: env[name])

    def bit(self, names):
        """A bit of a value, as a text and as a function of the variables and the state."""
        rng, signal = self.rng, self.design.signal
        source, factor, more = rng.choice("ab"), rng.randint(0, 3), rng.randrange(8)
        name = rng.choice(names) if names else None
        inner = f"({factor} * {name} + {more}) % 8" if name else str(more)
        invert = rng.choice(["", "!"])

        def plain(env, state):
            return f"{invert}{source}[{(factor * env[name] + more) % 8 if name else more}]"
        text = f"{invert}{source}[{inner}]"
        if rng.random() > 0.35:
            return text, plain
        # Something that the signal has already, from this block or from an earlier one.
        at, field = self.number(names), rng.choice(signal.fields)
        bit = rng.randrange(len(signal.bits))

        def reads(env, state):
            slot = field, at.value(env), bit
            return f"({plain(env, state)} ^ {self.read(slot, state)})"
        return f"({text} ^ r{field}[{at.text}]{signal.bits[bit]})", reads

    def read(self, slot, state):
        design = self.design
        if slot not in design.slots:
            raise Rejected
        if self.clocked and design.owner.get(slot, self) is self:
            # The value from before the edge. The registers get their places at the end.
            design.registers_read.add(slot)
            return design.signal.name(slot)
        if slot in state:
            value, condition = state[slot]
            if condition != "1":
                raise Rejected
            return value
        owner = design.owner.get(slot)
        if owner in (None, self) or not owner.clocked and owner.values[slot][1] != "1":
            raise Rejected
        return design.signal.name(slot)

    def assignment(self, names, inner):
        """One assignment, as a line and as a function that changes the state."""
        rng, signal, sign = self.rng, self.design.signal, "<=" if self.clocked else "="
        field = self.field if rng.random() < 0.8 else rng.choice(signal.fields)
        pick, part = self.part if rng.random() < 0.8 else rng.choice(signal.parts)
        moving = rng.random() < 0.12
        at = Number("s", None) if moving else self.number(names)
        wide = signal.kind == "vector" and not moving and rng.random() < 0.15
        if part == "j":
            j = "j" if inner else str(rng.randrange(len(signal.bits) - signal.first))
            pick, chosen = pick.format(j=j), None
        else:
            j, chosen = None, part
        if wide:
            pick, chosen = "", [0, 0]
        values = [self.bit(names) for _ in chosen or [0]]
        index = f"[{at.text} +: 2]" if wide else f"[{at.text}]"
        right = "{" + ", ".join(text for text, _ in values) + "}" if len(values) > 1 else (
            values[0][0])
        line = f"r{field}{index}{pick} {sign} {right};"
        # All that the text names if nobody follows the loops.
        elements = range(signal.low, signal.high + 1)
        static = elements if moving or names else [at.value({})]
        if wide and not names:
            static = [at.value({}), at.value({}) + 1]
        for i in static:
            for bit in (range(signal.first, len(signal.bits)) if j == "j" else
                        [signal.first + int(j)] if j else chosen):
                self.named.add((field, i, bit))

        def runs(env, state, condition):
            bits = chosen or [signal.first + (env["j"] if j == "j" else int(j))]
            new = [value(env, state) for _, value in values]
            if moving:
                places = [(i, both(condition, f"s == {i}")) for i in elements]
            else:
                places = [(at.value(env), condition)]
            for element, when in places:
                # The left bit of two elements is the higher one unless the range goes up.
                target = ([(element + n, 0) for n in ((0, 1) if signal.up else (1, 0))] if wide
                          else [(element, bit) for bit in bits])
                for (i, bit), value in zip(target, new):
                    slot = field, i, bit
                    if slot not in self.design.slots:
                        raise Rejected
                    old, had = state.get(slot, ("1'b0", "0"))
                    state[slot] = ((value, "1") if when == "1" else
                                   (f"({when} ? {value} : {old})",
                                    "1" if had == "1" else either(had, when)))
        return line, runs

    def body(self, names):
        """What a loop does in each pass, or one statement outside of any loop."""
        rng, signal = self.rng, self.design.signal
        inner = bool(names) and self.part[1] == "j"
        line, runs = self.assignment(names, inner)
        if inner:
            count, first = rng.randint(1, len(signal.bits) - signal.first), line
            line = f"for (int j = 0; j < {count}; j++) {first}"
            every = runs

            def runs(env, state, condition):
                for j in range(count):
                    every({**env, "j": j}, state, condition)
        kind = rng.randrange(8)
        name, number = rng.choice(names) if names else None, rng.randint(signal.low, signal.high)
        some = runs
        if kind == 0:
            return line, runs
        if kind == 1:
            place = rng.randrange(8)

            def runs(env, state, condition):
                some(env, state, both(condition, f"a[{place}]"))
            return f"if (a[{place}]) {line}", runs
        if not name:
            return line, runs
        if kind == 2:
            rest = rng.randrange(2)

            def runs(env, state, condition):
                if env[name] % 2 == rest:
                    some(env, state, condition)
            return f"if ({name} % 2 == {rest}) {line}", runs
        if kind == 3:
            def runs(env, state, condition):
                if env[name] <= signal.high:
                    some(env, state, condition)
            return f"if ({name} <= {signal.high}) {line}", runs
        if kind == 4:
            other, others = self.assignment(names, False)
            line = line if line.startswith("r") else f"begin {line} end"

            def runs(env, state, condition):
                (others if env[name] == number else some)(env, state, condition)
            return f"if ({name} != {number}) {line} else {other}", runs
        if kind == 5:
            other, others = self.assignment(names, False)

            def runs(env, state, condition):
                if env[name] == number:
                    some(env, state, condition)
                elif env[name] == number + 1:
                    others(env, state, condition)
            return (f"case ({name}) {number}: begin {line} end {number + 1}: {other} "
                    "default:; endcase"), runs
        return line, runs

    def statement(self):
        """A loop or one statement outside of any loop."""
        rng, signal = self.rng, self.design.signal
        form = rng.randrange(7)
        if form == 0:
            line, runs = self.body([])
            return line, lambda state: runs({}, state, "1")
        line, runs = self.body(["i"])
        start, step = rng.randint(signal.low, signal.high), rng.choice([1, 1, 1, 2])
        end = rng.randint(start, signal.high + (rng.random() < 0.2))
        if rng.random() < 0.5:
            start, end = signal.low, signal.high
        passes, when = range(start, end + 1, step), "1"
        if form == 1 and signal.kind != "member":
            head = "foreach (r[i])"
            passes = range(signal.low, signal.high + 1)
            passes = passes if signal.up else reversed(passes)
        elif form == 2:
            head, passes = f"for (int i = {end}; i >= {start}; i -= {step})", range(end, start - 1,
                                                                                   -step)
        elif form == 3:
            # The loop ends early for some inputs.
            place = rng.randrange(8)
            head, when = f"for (int i = {start}; i <= {end} && b[{place}]; i += {step})", (
                f"b[{place}]")
        elif form == 4:
            head = f"for (int i = {start}; i < LAST + {end + 1 - signal.high}; i += {step})"
        else:
            head = f"for (int i = {start}; i <= {end}; i += {step})"
        passes = list(passes)

        def every(state):
            for i in passes:
                runs({"i": i}, state, when)
        return f"{head} {line}", every

    def fill(self, slot):
        place = self.rng.randrange(8)
        self.design.owner[slot] = self
        self.values[slot] = f"a[{place}]", "1"
        self.lines.append(f"{self.design.signal.name(slot)} <= a[{place}];")

    def add(self):
        """Add a statement unless it reads something without a value or selects no bit."""
        design, before = self.design, set(self.named)
        line, runs = self.statement()
        state = dict(self.values)
        read, design.registers_read = design.registers_read, set(design.registers_read)
        try:
            runs(state)
        except Rejected:
            self.named, design.registers_read = before, read
            return
        taken = [slot for slot in state if design.owner.get(slot, self) is not self]
        if taken and (design.overlaps or self.rng.random() > 0.05):
            self.named, design.registers_read = before, read
            return
        design.overlaps = design.overlaps or bool(taken)
        for slot in state:
            design.owner.setdefault(slot, self)
        self.values = state
        self.lines.append(line)


def both(a, b):
    return b if a == "1" else a if b == "1" else f"({a} && {b})"


def either(a, b):
    return b if a == "0" else f"({a} || {b})"


class Design:
    def __init__(self, rng, plain):
        self.rng, self.signal = rng, Signal(rng)
        self.slots, self.owner = set(self.signal.slots()), {}
        self.overlaps, self.registers_read = False, set()
        self.blocks = [Block(self, clocked) for clocked in
                       [False] * rng.randint(1, 3) + [True] * (rng.random() < 0.4)]
        rng.shuffle(self.blocks)
        for block in self.blocks:
            for _ in range(rng.randint(1, 5)):
                block.add()
        # A register needs all of its bits, so assign those that nothing has.
        for block in self.blocks:
            if block.clocked and block.lines:
                for slot in sorted(self.slots - self.owner.keys()):
                    block.fill(slot)
        self.blocks = [block for block in self.blocks if block.lines]
        # kirimasim 0.7.1 ends with an internal error if two always_comb blocks write parts of a
        # variable in loops.
        self.heads = ["always @(posedge clk)" if plain and block.clocked else
                      "always_ff @(posedge clk)" if block.clocked else
                      "always @*" if plain else
                      rng.choice(["always_comb", "always_comb", "always @*"])
                      for block in self.blocks]
        # An index of a register that something reads may belong to no block or to another one.
        self.sound = all(getattr(self.owner.get(slot), "clocked", False)
                         for slot in self.registers_read)
        # Bits that no pass assigns, with the block that keeps them.
        self.rest = {}
        for i, block in enumerate(self.blocks):
            if not block.clocked and not any(one.clocked for one in self.blocks):
                for slot in sorted(block.named - self.owner.keys()):
                    self.rest.setdefault(slot, i)

    def source(self):
        name, lines = self.signal.name, []
        for head, block in zip(self.heads, self.blocks):
            lines += [f"  {head} begin", *(f"    {line}" for line in block.lines), "  end"]
        wires = [(slot, *block.values[slot]) for block in self.blocks if not block.clocked
                 for slot in block.values]
        states = [(slot, *block.values[slot]) for block in self.blocks if block.clocked
                  for slot in block.values]
        for i, (slot, value, condition) in enumerate(wires):
            lines.append(f"  assign w[{i}] = !({condition}) || {name(slot)} == {value};")
        lines.append(f"  assign w[{len(wires)}] = 1;")
        lines.append("  e: assert property (@(posedge clk) &w);")
        for i, (slot, value, condition) in enumerate(states):
            lines.append(f"  assign n[{i}] = {condition} ? {value} : {name(slot)};")
            lines.append(f"  assign o[{i}] = {name(slot)};")
        if states:
            lines.append("  f: assert property (@(posedge clk) 1 |=> o == $past(n));")
        # Bits without a value on some path, and those that no pass assigns, can be anything.
        self.any = [(slot, f"!({condition})") for slot, _, condition in wires if condition != "1"]
        self.any += [(slot, "1") for slot in self.rest]
        self.rng.shuffle(self.any)
        self.any = self.any[:2]
        for i, (slot, condition) in enumerate(self.any):
            for value in "", name(slot), "!" + name(slot):
                kind = "x" if not value else "zero" if value[0] == "!" else "one"
                goal = f"{condition} && {value}" if value else condition
                lines.append(f"  {kind}{i}: cover property (@(posedge clk) {goal});")
        slots = wires + states
        for i, (slot, *_) in enumerate(self.rng.sample(slots, min(2, len(slots)))):
            lines.append(f"  c{i}: cover property (@(posedge clk) ##1 {name(slot)} && a[{i}]);")
        width = max(len(states), 1)
        return "\n".join([
            "module m(input logic clk, input logic [7:0] a, b, input logic [2:0] s);",
            f"  localparam int LAST = {self.signal.high};", f"  {self.signal.text}",
            f"  logic [{len(wires)}:0] w; logic [{width - 1}:0] n, o;", *lines, "endmodule", ""])


def replayed(sim, folder, source, report, goal):
    """Replay a witness that needs no open value."""
    if any("held" in one for one in goal.get("unknown_reads", [])):
        return "witnesses with held values"
    out = folder / f"replay_{goal['id']}"
    # Several elements of an unpacked array have no common value that the tool could compare.
    unpacked = re.search(r"\br \[", source)
    states = [word for name, one in report["signals"].items()
              if one["kind"] == "state" and not (unpacked and one["width"] > 3)
              for word in ("--deposit", name)]
    r = subprocess.run([sys.executable, "-B", REPLAY, folder / "m0/report.json", goal["id"], out,
                        "--source", folder / "m0.sv", "--sim", sim, *states],
                       capture_output=True, text=True, timeout=120)
    log = (out / "sim.log").read_text() if (out / "sim.log").exists() else ""
    if r.returncode and "not implemented yet" in log:
        return "left out by the simulator"
    check(r.returncode == 0, (source, goal, r, log))
    return "replays"


def generated(exe, rng, sim, counts):
    design = Design(rng, sim is not None)
    if not design.sound or not design.owner:
        return
    source = design.source()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, tmp, "m0", source, "--details", "m", "3")
        if design.overlaps:
            reasons = ["error:", "multiple combinational drivers for r",
                       "read before blocking assignment: r"]
            if any(block.clocked for block in design.blocks):
                reasons += ["assignment to non-state signal",
                            "combinational and clocked logic assign the same bits of r"]
            check(p.returncode == 2 and any(one in p.stderr for one in reasons), (source, p))
            counts["overlaps"] += 1
            return
        if not report and " s == " in f" {source}" and "error:" in p.stderr:
            # For a variable index slang can count the whole signal.
            counts["rejected by slang"] += 1
            return
        check(report, (source, p))
        counts["designs"] += 1
        goals = {one["id"]: one for one in report["properties"]}
        for name, goal in goals.items():
            if name in "ef":
                check(goal["status"] == "BOUNDED_SAFE", (source, goal))
        for i in range(len(design.any)):
            found = {goals[f"{kind}{i}"]["status"] for kind in ("x", "zero", "one")}
            check(len(found) == 1, (source, design.any[i], goals))
            counts["open bits"] += found == {"COVERED"}
        # The report lists the signal if an always_comb leaves some bit without a value.
        gaps = {design.owner.get(slot) or design.blocks[design.rest[slot]]
                for i, (slot, _) in enumerate(design.any) if goals[f"x{i}"]["status"] == "COVERED"}
        heads = dict(zip(design.blocks, design.heads))
        if any(heads[block] == "always_comb" for block in gaps):
            check("r" in report["incomplete"], (source, report.get("incomplete")))
            counts["listed"] += 1
        if not design.rest and all(value[1] == "1" for block in design.blocks
                                   if not block.clocked for value in block.values.values()):
            check("incomplete" not in report, (source, report.get("incomplete")))
        hits = [one for one in goals.values() if one["status"] == "COVERED"]
        for goal in rng.sample(hits, min(1, len(hits))) if sim else ():
            counts[replayed(sim, tmp, source, report, goal)] += 1
        p, _ = run(exe, tmp, "m1", source, "--k-induct", "e", "m", "1")
        check(p.stdout == "ALL_UNSAT\n", (source, p))


COMMON = """module m(input logic clk, input logic [3:0] a, b, input logic [1:0] s,
         output logic [7:0] q);
  typedef struct packed {logic x; logic y;} t; t [3:0] r; logic [3:0] v;
"""
FORMS = (
    # Two blocks, an assertion that holds and one that fails.
    ("task automatic set(input int i, input logic c); r[i].x = c; endtask\n"
     "  always_comb for (int i = 0; i < 4; i++) set(i, a[i]);\n"
     "  always_comb for (int i = 0; i < 4; i++) r[i].y = b[i];",
     "r == {a[3], b[3], a[2], b[2], a[1], b[1], a[0], b[0]}", "r[2].x == r[1].y"),
    ("integer i, j;\n  always @* for (i = 0; i < 2; i = i + 1) v[i] = a[i];\n"
     "  always @* for (j = 2; j < 4; j = j + 1) v[j] = b[j];",
     "v == {b[3:2], a[1:0]}", "v[3:2] == a[3:2]"),
    # Each bit reads the one before, which the other block assigns.
    ("always_comb begin v[0] = a[0]; for (int i = 2; i < 4; i += 2) v[i] = v[i - 1] ^ a[i]; end\n"
     "  always_comb for (int i = 1; i < 4; i += 2) v[i] = v[i - 1] ^ a[i];",
     "v == {^a, ^a[2:0], ^a[1:0], a[0]}", "v[3] == ^a[2:0]"),
    ("always_comb begin\n    for (int i = 0; i < 4; i++) r[i].x = 0;\n    r[s].x = 1;\n  end\n"
     "  assign {r[3].y, r[2].y, r[1].y, r[0].y} = a;",
     "{r[3].x, r[2].x, r[1].x, r[0].x} == 1 << s", "r[s].x == r[s].y"),
    ("always_latch if (!clk) for (int i = 0; i < 2; i++) v[i] = a[i];\n"
     "  always_comb for (int i = 2; i < 4; i++) v[i] = b[i];",
     "v == {b[3:2], a[1:0]}", "v[1] == b[1]"),
    # A constant decides which block assigns the bits.
    ("localparam bit P = 1;\n  always_comb if (P) v[1:0] = a[1:0]; else v[3:2] = a[3:2];\n"
     "  always_comb if (!P) v[1:0] = b[1:0]; else v[3:2] = b[3:2];",
     "v == {b[3:2], a[1:0]}", "v == a"),
    # The number of passes depends on an input, also beside constants.
    ("always_comb begin v = 0; for (int i = 0; i < s; i++) v[i] = a[i]; end",
     "v == (a & ~(4'hf << s))", "v == a"),
    ("always_comb begin\n    v[1:0] = 0;\n"
     "    for (int i = 0; i < 4 && !a[0] && i < 2; i++) v[i] = b[i];\n  end\n"
     "  assign v[3:2] = a[3:2];", "v == {a[3:2], a[0] ? 2'b0 : b[1:0]}", "v == a"),
    ("always_comb begin\n    v[2:0] = 0;\n"
     "    for (int i = 0; (i < 2 || a[0]) && i < 3; i++) v[i] = b[i];\n  end\n"
     "  assign v[3] = a[3];", "v == {a[3], a[0] && b[2], b[1:0]}", "v == b"),
    # The constant part of the condition allows more passes than v has bits.
    ("always_comb begin v = 0; for (int i = 0; i < 8 && i <= s; i++) v[i] = a[i]; end",
     "v == (a & ~(4'hf << (3'(s) + 1)))", "v == a"),
    ("always_comb begin\n    v[3:2] = 0;\n"
     "    for (int i = 2; i < 8 && i <= 2 + s[0]; i++) v[i] = b[i];\n  end\n"
     "  assign v[1:0] = a[1:0];", "v == {s[0] && b[3], b[2], a[1:0]}", "v == a"),
    # The last pass would select no bit, but a constant excludes it.
    ("always_comb begin v = 0; for (int i = 0; i < 5; i++) if (i < 4 && a[0]) v[i] = b[i]; end",
     "v == (a[0] ? b : 0)", "v == b"),
    # Only a branch that a constant excludes assigns w, so w has any value.
    ("localparam P = 1; logic [3:0] w; assign r = w;\n"
     "  always_comb case (P) 0: w = b; default: v = a; endcase", "v == a", "r == 0"),
    ("localparam P = 1; logic [3:0] w; assign r = w;\n"
     "  always_comb if (P) v = a; else w = b;", "v == a", "r == 0"),
    # The limit counts the passes for reading alone.
    ("always_comb begin v = a; for (int i = 0; i < 40000; i++) if (i > 39998) v[1] = b[0]; end",
     "v == {a[3:2], b[0], a[0]}", "v == a"),
)
REJECTED = (
    ("always_comb for (int i = 0; i < 5; i++) v[i] = b[i];", "selection outside declared range"),
    ("always_comb for (int i = 0; i < 4; i += 0) v[i] = b[i];",
     "loops need more than 65536 iterations"),
)
OVERLAPS = (
    # Constants do not tell the last pass.
    "always_comb for (int i = 0; (i < 2 || a[0]) && i < 3; i++) v[i] = b[i];\n"
    "  assign v[3:2] = a[3:2];",
    "always_comb for (int i = 0; i < s; i++) v[i] = a[i];\n  assign v[3] = b[3];",
    "integer i, j; always @* for (i = 0; i < 3; i = i + 1) v[i] = a[i];\n"
    "  always @* for (j = 2; j < 4; j = j + 1) v[j] = b[j];",
    "integer i; always @* for (i = 0; i < 3; i = i + 1) v[i] = a[i];\n"
    "  always @* v[s] = b[0];",
)


def directed(exe):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for i, (body, holds, fails) in enumerate(FORMS):
            source = (f"{COMMON}  {body}\n  h: assert property (@(posedge clk) {holds});\n"
                      f"  f: assert property (@(posedge clk) {fails});\nendmodule\n")
            p, report = run(exe, tmp, f"form{i}", source, "m", "3")
            check(report, (source, p))
            check([one["status"] for one in report["properties"]] == ["BOUNDED_SAFE", "FAILED"],
                  (source, report))
            p, _ = run(exe, tmp, f"proof{i}", source, "--find-invariant", "h", "m")
            check(p.stdout == "INVARIANT_FOUND\n", (source, p))
        for i, body in enumerate(OVERLAPS):
            source = f"{COMMON}  {body}\n  c: cover property (@(posedge clk) v == 5);\nendmodule\n"
            p, _ = run(exe, tmp, f"overlap{i}", source, "m", "3")
            check("invalid or unsupported: multiple combinational drivers for v" in p.stderr,
                  (source, p))
        for i, (body, reason) in enumerate(REJECTED):
            source = f"{COMMON}  {body}\n  c: cover property (@(posedge clk) v == 5);\nendmodule\n"
            p, _ = run(exe, tmp, f"rejected{i}", source, "m", "3")
            check(f"invalid or unsupported: {reason}" in p.stderr, (source, p))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, counts = args.native.resolve(), random.Random(args.seed), Counter()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    for _ in range(args.count):
        generated(exe, rng, sim, counts)
    print(", ".join(f"{count} {name}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
