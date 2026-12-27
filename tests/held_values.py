# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Blocks of combinational logic that do not assign a signal on every path, as a latch does.

The signal then holds its value. The checker leaves it open, so it must reach everything that a
model of the latch can reach, in which inputs change one at a time between two samples, and
never later. Where the report names no held value, the path must exist in the model as well. A
second version of each design assigns a free input first and must give the same results in all
modes. With --sim the model has to agree with the simulator, which also runs the witnesses.

An always_comb promises a value on every path. The report has to list each signal that some input
leaves without one, and no signal that every path through the text assigns."""
import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from combinational import test
from disable import replay
from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
DEPTH = 6
INPUTS = dict(a=1, s=2, d=2)
# The signals that a block can hold, and the register that reads them.
HELD = dict(y=3, z=1)
WORDS = [dict(a=n & 1, s=n >> 1 & 3, d=n >> 3) for n in range(32)]


class Leave(Exception):
    pass


class Some:
    """A random statement as a text and as a function that runs one path with numbers. "always" has
    the bits that every path through the text assigns, whatever the conditions are."""

    def __init__(self, text, run, always=(), leaves=False):
        self.text, self.run, self.always, self.leaves = text, run, set(always), leaves


class Block:
    """Random statements for one block."""

    def __init__(self, rng, state):
        self.rng, self.state = rng, state
        self.reads, self.count = set(), 0
        self.driven = set()  # The bits of y that some path assigns.

    def expr(self, width, depth=1):
        rng = self.rng
        if depth and rng.randrange(3) == 0:
            left, right = self.expr(width, depth - 1), self.expr(width, depth - 1)
            op, run = rng.choice([("&", lambda p, q: p & q), ("|", lambda p, q: p | q),
                                  ("^", lambda p, q: p ^ q)])
            return f"({left[0]} {op} {right[0]})", lambda env: run(left[1](env), right[1](env))
        names = {**INPUTS, **(dict(q=3) if self.state else {})}
        name = rng.choice([n for n, w in names.items() if w >= width] + [""])
        if not name:
            value = rng.randrange(1 << width)
            return f"{width}'d{value}", lambda env: value
        self.reads.add(name)
        if names[name] == 1:
            return name, lambda env: env[name]
        low = rng.randint(0, names[name] - width)
        text = f"{name}[{low + width - 1}:{low}]" if width > 1 else f"{name}[{low}]"
        return text, lambda env: env[name] >> low & (1 << width) - 1

    def assign(self):
        rng = self.rng
        name = rng.choice("yyyz")
        if name == "z":
            value = self.expr(1)
            return Some(f"z @ {value[0]};",
                        lambda env, out: out["z"].__setitem__(0, value[1](env)), {("z", 0)})
        form = rng.randrange(4)
        if form == 0:  # The index 3 selects nothing, and 2 only one bit of two.
            count = rng.randint(1, 2)
            value = self.expr(count)
            self.reads.add("s")
            self.driven |= {0, 1, 2}

            def one(env, out):
                for bit in range(min(count, 3 - env["s"])):
                    out["y"][env["s"] + bit] = value[1](env) >> bit & 1
            return Some(f"y[s{' +: 2' if count > 1 else ''}] @ {value[0]};", one)
        width = rng.randint(1, 2) if form < 3 else 3
        low = rng.randint(0, 3 - width)
        self.driven |= set(range(low, low + width))
        value = self.expr(1) if width == 3 else self.expr(width)
        part = "y" if width == 3 else f"y[{low + width - 1}:{low}]"
        text = f"{{3{{{value[0]}}}}}" if width == 3 else value[0]

        def some(env, out):
            word = 7 * value[1](env) if width == 3 else value[1](env)
            for bit in range(width):
                out["y"][low + bit] = word >> bit & 1
        return Some(f"{part} @ {text};", some, {("y", low + bit) for bit in range(width)})

    def rest(self):
        """Assign the other bits as well, because nothing may read a bit without a driver."""
        when = self.expr(1)
        values = {bit: self.expr(1) for bit in sorted({0, 1, 2} - self.driven)}

        def run(env, out):
            for bit, value in values.items():
                if when[1](env):
                    out["y"][bit] = value[1](env)
        return Some(f"if ({when[0]}) begin " + " ".join(
            f"y[{bit}] @ {value[0]};" for bit, value in values.items()) + " end", run)

    def several(self, depth, inside):
        items = [self.statement(depth, inside) for _ in range(self.rng.randint(1, 2))]

        def run(env, out):
            for one in items:
                one.run(env, out)
        return Some("begin " + " ".join(one.text for one in items) + " end", run, *follow(items))

    def statement(self, depth=2, inside=False):
        rng = self.rng
        kind = rng.randrange(8) if depth else 0
        if kind < 2:
            return self.assign()
        if kind < 5:
            test_, yes = self.expr(1), self.several(depth - 1, inside)
            no = self.several(depth - 1, inside) if rng.randrange(3) == 0 else None
            paths = [yes, no or Some("", None)]

            def branch(env, out):
                if test_[1](env):
                    yes.run(env, out)
                elif no:
                    no.run(env, out)
            return Some(f"if ({test_[0]}) {yes.text}" + (f" else {no.text}" if no else ""), branch,
                        *meet(paths))
        if kind == 5:
            self.reads.add("s")
            arms = {n: self.several(depth - 1, inside)
                    for n in rng.sample(range(4), rng.randint(1, 4))}
            other = self.several(depth - 1, inside) if rng.randrange(4) == 0 else None

            def choose(env, out):
                arm = arms.get(env["s"], other)
                if arm:
                    arm.run(env, out)
            paths = [*arms.values()] + ([other or Some("", None)] if len(arms) < 4 else [])
            return Some("case (s) " + " ".join(f"{n}: {arm.text}" for n, arm in arms.items()) +
                        (f" default: {other.text}" if other else " default: ;") + " endcase",
                        choose, *meet(paths))
        if kind == 6 and inside:
            test_ = self.expr(1)

            def leave(env, out):
                if test_[1](env):
                    raise Leave
            return Some(f"if ({test_[0]}) break;", leave, (), True)
        i, self.count = f"i{self.count}", self.count + 1
        value, body = self.expr(1), self.statement(0)
        stop = self.statement(1, True) if rng.randrange(2) else Some("", lambda env, out: None)
        self.reads.add("d")
        self.driven |= {1, 2}

        def loop(env, out):
            try:
                for n in range(2):
                    if env["d"] >> n & 1:
                        out["y"][n + 1] = value[1](env)
                    stop.run(env, out)
            except Leave:
                pass
            body.run(env, out)
        return Some(f"for (int {i} = 0; {i} < 2; {i}++) begin if (d[{i}]) y[{i} + 1] @ {value[0]}; "
                    f"{stop.text} end {body.text}", loop, stop.always | body.always)


def follow(items):
    """What several statements in a row always assign, and whether a path can leave them."""
    always = set()
    for one in items:
        always |= one.always
        if one.leaves:
            return always, True
    return always, False


def meet(paths):
    return set.intersection(*(one.always for one in paths)), any(one.leaves for one in paths)


class Design:
    def __init__(self, rng):
        self.rng = rng
        self.block = Block(rng, rng.randrange(2))
        # The first statement is a branch, so that some path can miss each bit.
        items = [self.block.statement() for _ in range(rng.randint(1, 3))]
        if 0 < len(self.block.driven) < 3:
            items.append(self.block.rest())
        self.items = items
        reads = sorted(self.block.reads)
        self.head = rng.choice(["always @*", "always_latch", "always_comb", "always_comb"] + (
            [f"always @({rng.choice([' or ', ', ']).join(rng.sample(reads, len(reads)))})"] * 2
            if reads else []))
        # Without a signal to start it, only these two run at time 0.
        if (not reads or reads == ["q"]) and self.head != "always_comb":
            self.head = "always_latch"
        # Nothing in the block reads what it assigns, so both kinds do the same.
        self.assigns = "<=" if self.head == "always_latch" and rng.randrange(2) else "="
        self.guard = Block(rng, False).expr(1)
        self.goals = [self.goal() for _ in range(5)]
        # Whatever stands behind the block takes part as well.
        self.behind = rng.randrange(2)

    def run(self, env, held):
        out = {name: [held[name] >> bit & 1 for bit in range(width)]
               for name, width in HELD.items()}
        for one in self.items:
            one.run(env, out)
        return {name: sum(bit << n for n, bit in enumerate(bits)) for name, bits in out.items()}

    def next(self, env, now):
        """The register after an edge."""
        return now["y"] ^ 4 * now["z"] if self.guard[1](env) else env["q"]

    def goal(self):
        """One sample at a time. The register brings in the samples before."""
        rng = self.rng
        name, width = rng.choice([("y", 3), ("y", 3), ("q", 3), ("z", 1)])
        mask = rng.randrange(1, 1 << width)
        value = rng.randrange(1 << width) & mask
        when = Block(rng, True).expr(1)
        if rng.randrange(3):  # With all inputs open, another one could make up for a wrong bit.
            word = rng.randrange(32)
            when = f"{{d, s, a}} == 5'd{word}", lambda env: {**env, **WORDS[word]} == env
        cover = rng.randrange(3) == 0
        text = f"({name} & {width}'d{mask}) == {width}'d{value}"
        if cover:
            return (f"cover property (@(posedge clk) {when[0]} && {text})",
                    lambda env, now: when[1](env) and ({**env, **now}[name] & mask) == value)
        return (f"assert property (@(posedge clk) {when[0]} |-> !({text}))",
                lambda env, now: when[1](env) and ({**env, **now}[name] & mask) == value)

    def source(self, twin=False):
        body = "\n    ".join(one.text for one in self.items)
        driven = [name for name in HELD if f"{name} @" in body or f"{name}[" in body]
        head, first = ("always_comb", " ".join(f"{n} = u{n};" for n in driven)) if twin else \
            (self.head, "")
        body = body.replace("@", "=" if twin else self.assigns)
        rest = "".join(f"  assign {name} = 0;\n" for name in HELD if name not in driven)
        extra = "".join(f", input logic [{HELD[n] - 1}:0] u{n}" for n in driven) if twin else ""
        wires = "  logic [2:0] w; assign w = y ^ {z, 2'b0};\n" if self.behind else ""
        return (f"module m(input logic clk, a, input logic [1:0] s, d{extra});\n"
                "  logic [2:0] y, q = 0; logic [0:0] z;\n"
                f"  {head} begin {first}\n    {body}\n  end\n{rest}{wires}"
                f"  always_ff @(posedge clk) if ({self.guard[0]}) "
                f"q <= {'w' if self.behind else 'y ^ {z, 2' + chr(39) + 'b0}'};\n" +
                "".join(f"  g{i}: {text};\n" for i, (text, _) in enumerate(self.goals)) +
                "endmodule\n")

    def incomplete(self):
        """The signals that some input leaves without a value, and those that a path in the text
        does not assign."""
        if self.head != "always_comb":
            return set(), set()
        always, _ = follow(self.items)
        words = [{**word, "q": q} for word in WORDS for q in range(8)]
        zeros, ones = dict.fromkeys(HELD, 0), {name: (1 << w) - 1 for name, w in HELD.items()}
        never = self.never()
        return ({name for name in HELD if name not in never and any(
                     self.run(env, zeros)[name] != self.run(env, ones)[name] for env in words)},
                {name for name, width in HELD.items() if name not in never and
                 not always >= {(name, bit) for bit in range(width)}})

    # The model. Bits that no statement can assign are 0.
    def never(self):
        body = " ".join(one.text for one in self.items)
        return [name for name in HELD if f"{name} @" not in body and f"{name}[" not in body]

    def fills(self):
        gone = self.never()
        return [dict(y=0 if "y" in gone else n & 7, z=0 if "z" in gone else n >> 3)
                for n in range(16) if not ("y" in gone and n & 7 or "z" in gone and n >> 3)]

    def first_hits(self, latch):
        """The first sample of each goal, with any value in place of a held one or with a latch."""
        found, fills = {}, self.fills()
        results = {}

        def settle(q, x, held):
            key = q, x, held["y"], held["z"]
            if key not in results:
                results[key] = self.run({**WORDS[x], "q": q}, held)
            return results[key]
        # Each input bit can change at any moment.
        moves = [[x ^ 1 << bit for bit in range(5)] for x in range(32)]
        now = {(0, x, held["y"], held["z"]) for x in range(32) for held in fills}
        seen = set()
        for t in range(DEPTH):
            states = set()
            for q, x, y, z in now:
                after = settle(q, x, dict(y=y, z=z))
                states.add((q, x, after["y"], after["z"]))
            starts = set()
            for q, x, y, z in states:
                env, values = {**WORDS[x], "q": q}, dict(y=y, z=z)
                for i, (_, hit) in enumerate(self.goals):
                    if i not in found and hit(env, values):
                        found[i] = t
                starts.add((self.next(env, values), x, y, z))
            if not latch:
                registers = {q for q, *_ in starts}
                now = {(q, x, held["y"], held["z"])
                       for q in registers for x in range(32) for held in fills}
            else:
                todo, reached = list(starts), set(starts)
                for q, x, y, z in todo:
                    after = settle(q, x, dict(y=y, z=z))
                    for other in moves[x]:
                        state = q, other, after["y"], after["z"]
                        if state not in reached:
                            reached.add(state)
                            todo.append(state)
                now = reached
            if now <= seen:
                break
            seen |= now
        return found


def report_of(exe, source, *mode):
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(source)
        r = subprocess.run([exe, *mode, sv, out], capture_output=True, text=True, timeout=60)
        check(r.returncode in (0, 1, 4), (source, mode, r))
        reports = [json.loads(path.read_text()) for path in out.glob("*.json")]
        return r.stdout.strip(), reports[0]


def follows(design, goal, trace):
    """Whether a path is the same for every value that the block holds."""
    for t, row in enumerate(trace):
        env = {name: int(str(row[name]), 2) for name in (*INPUTS, "q")}
        after = [design.run(env, held) for held in design.fills()]
        if t + 1 < len(trace):
            want = int(str(trace[t + 1]["q"]), 2)
            if any(design.next(env, one) != want for one in after):
                return False
        elif not all(goal(env, one) for one in after):
            return False
    return True


def table(exe, design, counts):
    """Which values each bit can have for every input, all at the first sample."""
    plain = "\n".join(line for line in design.source().splitlines()[:-1]
                      if not line.startswith("  g"))
    goals, fills = {}, design.fills()
    for x, word in enumerate(WORDS):
        found = [design.run({**word, "q": 0}, held) for held in fills]
        for name, width in HELD.items():
            for bit in range(width):
                values = {one[name] >> bit & 1 for one in found}
                for value in range(2):
                    goals[f"c{x}_{name}{bit}_{value}"] = value in values, (
                        f"{{d, s, a}} == 5'd{x} && {name}[{bit}] == {value}")
    covers = "".join(f"  {key}: cover property (@(posedge clk) {text});\n"
                     for key, (_, text) in goals.items())
    _, report = report_of(exe, f"{plain}\n{covers}endmodule\n", "m", "2")
    for p in report["properties"]:
        check((p.get("sample") == 0) == goals[p["id"]][0], (plain, p, goals[p["id"]]))
    counts["values of bits"] += len(goals)


def generated(exe, rng, sim, counts):
    design = Design(rng)
    source, twin = design.source(), design.source(True)
    _, report = report_of(exe, source, "--details", "m", str(DEPTH))
    _, other = report_of(exe, twin, "--details", "m", str(DEPTH))
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {p["id"]: (p["status"], p.get("sample")) for p in other["properties"]},
          (source, twin, found, other["properties"]))
    least, most = design.incomplete()
    listed = report.get("incomplete", {})
    check(least <= listed.keys() <= most and "incomplete" not in other and
          all(re.fullmatch(r"(.*/)?design\.sv:3:3", place) for place in listed.values()),
          (source, listed, least, most))
    counts["always_comb with a gap" if listed else "always_comb without a gap"] += \
        design.head == "always_comb"
    counts["gaps without an input"] += len(listed.keys() - least)
    any_, real = design.first_hits(False), design.first_hits(True)
    replayed = False
    for i, p in enumerate(report["properties"]):
        check(p["id"] == f"g{i}" and p.get("sample") == any_.get(i), (source, p, any_))
        # The latch can do nothing that the checker misses.
        check(i not in real or any_[i] <= real[i], (source, i, any_, real))
        counts["hits" if i in any_ else "misses"] += 1
        counts["later in a latch"] += real.get(i) != any_.get(i)
        reads = p.get("unknown_reads", [])
        check(all(read.keys() == {"held", "sample"} and read["held"] in HELD and
                  0 <= read["sample"] <= p["sample"] for read in reads), (source, p))
        if "trace" in p and not reads:
            check(follows(design, design.goals[i][1], p["trace"]) and real[i] == any_[i],
                  (source, p))
            counts["any held value"] += 1
            if sim and not replayed:
                replayed = replay_known(sim, source, report, p["id"], counts)
    table(exe, design, counts)
    # The proofs know the same values.
    key = f"g{rng.randrange(5)}"
    if " cover " not in f" {design.goals[int(key[1])][0]} ":
        for mode in (["--find-invariant", key, "m"], ["--k-induct", key, "m", "2"]):
            line, proof = report_of(exe, source, *mode)
            same, _ = report_of(exe, twin, *mode)
            check(line == same, (source, twin, mode, line, same))
            check(line != "INVARIANT_FOUND" or int(key[1]) not in any_, (source, key))
            counts[line] += 1
    if sim:
        simulated(sim, rng, design, source, counts)
        included(exe, sim, rng, counts)


def lists(exe, rng, counts):
    """Many blocks in one design, some of which start with a value for everything."""
    designs = [Design(rng) for _ in range(20)]
    for design in designs:
        design.head, design.assigns = "always_comb", "="
        if rng.randrange(2):
            name = rng.choice(["y", "z", "y[1:0]"])
            if "y" in design.never() and name != "z":
                name = "y"  # Otherwise nothing would drive the last bit.
            low = dict(y=3, z=1).get(name, 2)

            def clear(env, out, name=name[0], count=low):
                out[name][:count] = [0] * count
            design.items.insert(rng.randint(0, len(design.items)), Some(
                f"{name} @ 0;", clear, {(name[0], bit) for bit in range(low)}))
    source = "".join("\n".join(line for line in design.source().splitlines()
                               if not line.startswith("  g")).replace(
        "module m(", f"module m{k}(") + "\n" for k, design in enumerate(designs))
    source += ("module top(input logic clk, a, input logic [1:0] s, d);\n  " + " ".join(
        f"m{k} u{k}(.*);" for k in range(len(designs))) +
        "\n  p: assert property (@(posedge clk) 1);\nendmodule\n")
    _, report = report_of(exe, source, "top", "2")
    listed = report.get("incomplete", {})
    for k, design in enumerate(designs):
        least, most = design.incomplete()
        found = {name.split(".")[1] for name in listed if name.split(".")[0] == f"u{k}"}
        check(least <= found <= most, (design.source(), found, least, most))
        counts["blocks with a gap" if found else "blocks without a gap"] += 1
        counts["gaps without an input"] += len(found - least)


def replay_known(sim, source, report, key, counts):
    """Simulation can have an X although no value changes the result."""
    try:
        replay(sim, source, report, key, ["q"])
    except RuntimeError:
        counts["X in simulation"] += 1
        return False
    counts["replayed"] += 1
    return True


def simulated(sim, rng, design, source, counts):
    """The simulator must follow the model of the latch after each change of one input."""
    lines, expected = [], []
    env, x = {"q": 0}, rng.randrange(32)
    known = dict(y=[None] * 3, z=[None])
    for name in design.never():
        known[name] = [0] * HELD[name]

    def settle():
        word = {**WORDS[x], "q": env["q"]}
        ones = design.run(word, dict(y=7, z=1))
        zeros = design.run(word, dict(y=0, z=0))
        for name, bits in known.items():
            for bit in range(len(bits)):
                one, zero = ones[name] >> bit & 1, zeros[name] >> bit & 1
                if one == zero:
                    bits[bit] = one

    def show():
        expected.append("".join("x" if bit is None else str(bit)
                                for name in "yz" for bit in reversed(known[name])))
        lines.append('$display("%b%b", dut.y, dut.z);')

    def drive():
        word = WORDS[x]
        lines.append(f"#1 {{d, s, a}} = {{2'd{word['d']}, 2'd{word['s']}, 1'd{word['a']}}}; #1;")
    # Every block has to start once.
    x ^= 31
    drive()
    x ^= 31
    settle()
    drive()
    settle()
    show()
    for _ in range(60):
        bits = [bit for bits in known.values() for bit in bits]
        if None not in bits and rng.randrange(4) == 0:
            now = {name: sum(bit << n for n, bit in enumerate(bits))
                   for name, bits in known.items()}
            env["q"] = design.next({**WORDS[x], "q": env["q"]}, now)
            lines.append("#1 clk = 1; #1 clk = 0;")
        else:
            x ^= 1 << rng.randrange(5)
            drive()
        settle()
        show()
    # The properties of the design may fail here.
    plain = "\n".join(line for line in source.splitlines() if not line.startswith("  g"))
    bench = (plain + "\nmodule tb; logic clk = 0, a; logic [1:0] s, d; m dut(.*);\n"
             "  initial begin\n    " + "\n    ".join(lines) + "\n  end\nendmodule\n")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "tb.sv").write_text(bench)
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb", "tb.sv"],
                           cwd=tmp, capture_output=True, text=True, timeout=60)
    rows = [line for line in r.stdout.splitlines() if line.strip("01x") == "" and len(line) == 4]
    check(r.returncode == 0 and len(rows) == len(expected), (bench, r))
    for row, want in zip(rows, expected):
        # The model does not follow an X that a register or a condition has.
        check(all(b == "x" or a == b for a, b in zip(row, want)), (bench, rows, expected))
    counts["simulated"] += 1


def included(exe, sim, rng, counts):
    """What the simulator does with clocks from registers must be a path of the checker."""
    design, samples = Design(rng), 8
    design.assigns = "="
    body = "\n".join(line for line in design.source().splitlines()[:-1]
                     if not line.startswith("  g"))
    one, two = (rng.choice(["posedge", "negedge"]) for _ in range(2))
    side = rng.choice(["y", "w", "{z, y[1:0]}"]) if design.behind else "y"
    body += (f"\n  logic c = 0, e = 0; logic [2:0] r = 0, t = 0; wire [2:0] v = {side};\n"
             f"  always_ff @(posedge clk) c <= c ^ {rng.choice(['1', 'a', 's[0]'])};\n"
             f"  always_ff @({one} c) begin e <= !e; r <= {rng.choice([side, 'v'])}; end\n"
             f"  always_ff @({two} e) t <= {rng.choice([side, 'v'])};\nendmodule\n")
    lines = []
    for x in [*rng.sample(range(32), 32), *rng.sample(range(32), 32)]:
        word = WORDS[x]
        lines.append(f"#1 {{a, s, d}} = {{1'd{word['a']}, 2'd{word['s']}, 2'd{word['d']}}};")
    for _ in range(samples):
        for _ in range(rng.randint(0, 3)):
            lines.append(f"#1 {rng.choice(['a', 's[0]', 's[1]', 'd[0]', 'd[1]'])} ^= 1;")
        lines += ['#1 $display("%b", {a, s, d, dut.q, dut.c, dut.e, dut.r, dut.t}); clk = 1;',
                  "#1 clk = 0;"]
    bench = (body + "module tb; logic clk = 0, a; logic [1:0] s, d; m dut(.*);\n  initial begin\n"
             "    " + "\n    ".join(lines) + "\n  end\nendmodule\n")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "tb.sv").write_text(bench)
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb", "tb.sv"],
                           cwd=tmp, capture_output=True, text=True, timeout=60)
    rows = [line for line in r.stdout.splitlines() if line.strip("01x") == "" and len(line) == 16]
    check(r.returncode == 0 and len(rows) == samples, (bench, r))
    if "x" in "".join(rows):  # A condition that is X takes a branch that no value may take.
        counts["X at the start"] += 1
        return
    table = " ".join(f"{t}: row = 16'b{row};" for t, row in enumerate(rows))
    source = body + (
        "module top(input logic clk, a, input logic [1:0] s, d); m dut(.*);\n"
        "  logic [3:0] n = 0; logic same = 1; logic [15:0] row;\n"
        f"  always_comb case (n) {table} default: row = 0; endcase\n"
        "  wire now = same && row[10:0] == {dut.q, dut.c, dut.e, dut.r, dut.t};\n"
        "  always_ff @(posedge clk) begin n <= n + 1; same <= now; end\n"
        "  env: assume property (@(posedge clk) {a, s, d} == row[15:11]);\n"
        f"  c: cover property (@(posedge clk) n == {samples - 1} && now);\nendmodule\n")
    line, _ = report_of(exe, source, "top", str(samples))
    check(line == "COVERED", (source, rows, line))
    counts["paths of the simulator"] += 1


HEAD = ("module m(input logic clk, en, input logic [3:0] d, input logic [1:0] i, "
        "output logic [3:0] y);\n")


def goals(exe, body, code=0, options=()):
    report = test(exe, HEAD + body + "\nendmodule\n", code, options)
    return {p["id"]: p for p in report["properties"]}


def directed(exe, sim):
    follow = "p: assert property (@(posedge clk) en |-> y == d);\n"
    keeps = "h: assert property (@(posedge clk) !en ##1 !en |-> y == $past(y));\n"
    # All ways to write a latch that data opens.
    for block in ("always @* if (en) y = d;", "always @(en or d) if (en) y = d;",
                  "always @(en, d) if (en) y <= d;", "always_latch if (en) y = d;",
                  "always_latch if (en) y <= d;",
                  "always_latch begin if (en) begin y <= d; end end",
                  "always_comb if (en) y = d;", "always_comb begin if (en) y <= d; end",
                  "always @* case (en) 1: y = d; endcase",
                  "always @* begin : own logic [3:0] t; t = ~d; if (en) y = ~t; end",
                  "always @* begin if (en) y[1:0] = d[1:0]; if (en) y[3:2] = d[3:2]; end",
                  "always @* for (int k = 0; k < 4; k++) if (en) y[k] = d[k];",
                  "task t(input logic e, input logic [3:0] v); if (e) y = v; endtask\n"
                  "always @* t(en, d);"):
        found = goals(exe, f"{block}\n{follow}{keeps}", 1)
        check(found["p"]["status"] == "BOUNDED_SAFE" and found["h"]["status"] == "FAILED" and
              {read["held"] for read in found["h"]["unknown_reads"]} == {"y"}, (block, found))
    promises(exe)
    # Where the paths together assign every bit, nothing is open, however the source says it.
    for block in ("always @* begin if (en) y = d; if (!en) y = 1; end",
                  "always @* begin if (en) y = d; else if (d[0]) y = 1; if (!en) y = 1; end",
                  "always @* begin if (!en) y = 5; y = en ? d : 4'd1; end"):
        found = goals(exe, block + "\np: assert property (@(posedge clk) y == (en ? d : 4'd1));")
        check(found["p"]["status"] == "BOUNDED_SAFE", (block, found))
    # An index adds to what is assigned before, and two branches can share a condition.
    found = goals(exe, "always @* begin if (en) y = d; y[i] = d[0]; end\n"
                  "p: assert property (@(posedge clk) y[i] == d[0] && "
                  "(!en || y[3] == d[3] || i == 3));")
    check(found["p"]["status"] == "BOUNDED_SAFE", found)
    found = goals(exe, "always @* if (d[0]) begin if (en) y = 1; end "
                  "else begin if (en) y = 2; end\n"
                  "p: assert property (@(posedge clk) en |-> y == (d[0] ? 1 : 2));\n"
                  "q: assert property (@(posedge clk) y == (d[0] ? 1 : 2));\n", 1)
    check(found["p"]["status"] == "BOUNDED_SAFE" and found["q"]["unknown_reads"] ==
          [{"held": "y", "sample": 0}], found)
    # Only the bits that an index can miss.
    found = goals(exe, "always @* y[i] = d[0];\n"
                  "p: assert property (@(posedge clk) y[i] == d[0]);\n"
                  "q: assert property (@(posedge clk) i == 2 |-> y[1] == d[0]);\n", 1)
    check(found["p"]["status"] == "BOUNDED_SAFE" and found["q"]["unknown_reads"] ==
          [{"held": "y", "sample": 0}], found)
    # A witness that no held value can change is one of the design, so the simulator has it too.
    source = (HEAD + "logic [1:0] n = 0; always @* if (en) y = d;\n"
              "always_ff @(posedge clk) if (en) n <= n + y[0];\n"
              "c: cover property (@(posedge clk) n == 3 && en && y == 9);\nendmodule\n")
    report = test(exe, source, 0, depth=6)
    check(report["properties"][0]["sample"] == 3 and
          "unknown_reads" not in report["properties"][0], report)
    if sim:
        replay(sim, source, report, "c", ["n"])
    # The usual read port of a bus. Simulation shows another value than the witness needs.
    port = """module read_port(input logic clk, sel, write, addr, input logic [7:0] ctrl, count,
                 output logic [7:0] rdata);
      always @(sel or write or addr or ctrl or count)
        if (sel && !write)
          case (addr)
            1'b0: rdata = ctrl;
            1'b1: rdata = count;
          endcase
      ap_read: assert property (@(posedge clk) sel && !write && !addr |-> rdata == ctrl);
      ap_idle: assert property (@(posedge clk) !sel |-> rdata == 0);
    endmodule"""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "read_port.sv", Path(tmp) / "out"
        sv.write_text(port)
        r = subprocess.run([exe, "read_port", "5", sv, out], capture_output=True, text=True)
        read, idle = json.loads((out / "report.json").read_text())["properties"]
        check(r.returncode == 1 and read["status"] == "BOUNDED_SAFE" and
              (idle["status"], idle["sample"], idle["unknown_reads"]) ==
              ("FAILED", 0, [{"held": "rdata", "sample": 0}]), (read, idle))
        r = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py", out / "report.json",
                            "ap_idle", Path(tmp) / "replay"], capture_output=True, text=True)
        check(r.returncode and "the witness needs a certain value that a latch holds: rdata at "
              "sample 0" in r.stderr, r)
    # The name in an instance, in a structure and in an unpacked array.
    text = """module leaf(input logic e, input logic [1:0] d, output logic [1:0] o);
      always @* if (e) o = d;
    endmodule
    module m(input logic clk, e, input logic [1:0] d);
      typedef struct packed {logic [1:0] f; logic g;} s_t; s_t s;
      logic [1:0] w [0:1]; logic [1:0] o;
      leaf u(.*);
      always_latch if (e) s.f = d;
      always_comb s.g = e;
      always @* if (e) w[d[0]] = d;
      a: assert property (@(posedge clk) e || o == 1);
      b: assert property (@(posedge clk) e || s.f == 1);
      c: assert property (@(posedge clk) e || w[1] == 1);
      f: assert property (@(posedge clk) s.g == e && (!e || (o == d && s.f == d && w[d[0]] == d)));
    endmodule"""
    found = {p["id"]: p for p in test(exe, text, 1)["properties"]}
    names = {key: {read["held"] for read in p.get("unknown_reads", [])}
             for key, p in found.items()}
    check(found["f"]["status"] == "BOUNDED_SAFE" and
          names == {"a": {"o"}, "b": {"s"}, "c": {"w"}, "f": set()}, (names, found))
    # A register behind the latch, in a proof.
    body = ("logic [3:0] n = 0; always @* if (en) y = d; always_ff @(posedge clk) n <= y & 7;\n"
            "p: assert property (@(posedge clk) n < 8);\n"
            "q: assert property (@(posedge clk) en |=> n == $past(d) % 8);\n")
    for key in "pq":
        line, _ = report_of(exe, HEAD + body + "endmodule\n", "--find-invariant", key, "m")
        check(line == "INVARIANT_FOUND", (key, line))
    # An X can stay in a latch, so a comparison with X is open unless the latch is.
    found = goals(exe, "always @* if (en) y = d;\n"
                  "p: assert property (@(posedge clk) en |-> !$isunknown(y));\n"
                  "q: assert property (@(posedge clk) y !== 4'bx);\n", 1)
    check(found["p"]["status"] == "BOUNDED_SAFE" and found["q"]["status"] == "FAILED" and
          "comparison" in found["q"]["unknown_reads"][0], found)
    # Bits that nothing drives do not matter as long as nothing reads them.
    for block in ("always_comb if (en) y[1:0] = d[1:0]; else y[1:0] = 2;",
                  "always @* if (en) y[1:0] = d[1:0];",
                  "always_comb begin y[2:0] = 1; if (en) y[1:0] = d[1:0]; end"):
        found = goals(exe, block + "\np: assert property (@(posedge clk) en |-> y[1:0] == d[1:0]);")
        check(found["p"]["status"] == "BOUNDED_SAFE", (block, found))


def promises(exe):
    """All ways in which an always_comb can miss a signal, with what the report has to list."""
    def listed(body, options=(), code=0):
        report = test(exe, HEAD + body + "\nendmodule\n", code, options)
        return {name: place.rsplit("design.sv:", 1)[1]
                for name, place in report.get("incomplete", {}).items()}
    # A condition, an index, a loop that ends early or has no pass, items that do not cover every
    # value of the type, a task, and a branch that never runs.
    for block, held in (
            ("always_comb y[i] = d[0];", "en |-> y[i] == d[0]"),
            ("always_comb begin y[2:0] = 3'd0; y[i] = en; end", "i == 0 || y[0] == 0"),
            ("always_comb begin y[3:1] = 0; if (en) y[0] = d[0]; end", "y[3:1] == 0"),
            ("always_comb begin y[3:1] = 0; if (en) y[1] = 1; else y[0] = 1; end", "y[1] == en"),
            ("always_comb case (i) 0: y = 1; 1: y = 2; endcase", "i > 1 || y == i + 1"),
            ("always_comb unique case (i) 0: y = 1; 1: y = 2; 2: y = 3; endcase",
             "i > 2 || y == i + 1"),
            ("typedef enum logic [1:0] {A, B, C} t;\nalways_comb case (t'(i)) A: y = 1; B: y = 2; "
             "C: y = 3; endcase", "i > 2 || y == i + 1"),
            ("always_comb casez (d) 4'b1???: y = 1; 4'b0??1: y = 0; endcase", "!d[3] || y == 1"),
            ("always_comb case ({en, i, en}) 0: y = 1; 1: y = 0; endcase",
             "en || i != 0 || y == 1"),
            ("always_comb case (1'b1) d[0]: y = 1; !d[0]: y = 0; endcase", "y == d[0]"),
            ("always_comb for (int k = 0; k < 4; k++) begin if (d[k]) break; y[k] = 1; end",
             "d[0] || y[0]"),
            ("always_comb for (int k = 0; k < 3; k++) y[k] = d[k];", "y[2:0] == d[2:0]"),
            ("always_comb for (int k = 0; k < 4; k++) y[k] = d[k];", None),
            ("localparam int N = 0;\nlogic [3:0] y0;\nassign y = {4{en}};\n"
             "always_comb for (int k = 0; k < N; k++) y0[k] = d[k];", "y == {4{en}}"),
            ("task t(input logic v); if (v) y = 1; endtask\nalways_comb t(en);", "!en || y == 1"),
            ("always_comb begin if (en) y = d; if (!en) y = 1; end", "y == (en ? d : 4'd1)"),
            ("always_comb begin : own logic [3:0] t; t = d; if (en) y = t; end", "!en || y == d"),
            ("always_comb if (1) y = d;", None), ("always_comb if (0) y = d; else y = 1;", None),
            ("always_comb begin if (en) y = d; y = 1; end", None),
            # A path that only an X can take does not count, whatever it has assigned before.
            ("always_comb begin if (en) y = d; case (i[0]) 0: y = 1; 1: y = 2; endcase end", None),
            ("always_comb begin if (en) y = d; case (i[0]) 0: y = 1; 1: y = 2; default: ; endcase "
             "end\nc: cover property (@(posedge clk) disable iff (y[0]) d[0]);", None),
            ("always_comb begin if (en) y = d; case (i[0]) 0: y = 1; 1: if (en) y = 2; endcase end",
             "i[0] || y == 1"),
            ("always_comb case (i[0]) 0: begin if (en) y = d; end 1: y = 2; endcase",
             "!i[0] || y == 2"),
            ("always_comb case (en) 0: y = 1; 1: y = 2; default: ; endcase", None),
            ("always_comb case (i) 0, 1: y = 1; 2: y = 2; default: y = 3; endcase", None)):
        name = "y0" if "y0" in block else "y"
        line = 2 + block[:block.index("always_comb")].count("\n")
        found = listed(f"{block}\np: assert property (@(posedge clk) {held or 1});")
        check(found == ({name: f"{line}:1"} if held else {}), (block, found))
    # Every mode has the list, also for a latch that a clock opens and one that nothing reads.
    several = ("logic l, u, w; always_comb if (!clk) l = en; always_comb if (en) u = clk;\n"
               "always_comb if (en) y = d; always_comb w = en;\n"
               "p: assert property (@(posedge clk) en |-> y == d && l && w);\n")
    want = {"l": "2:16", "u": "2:46", "y": "3:1"}
    check(listed(several) == want, listed(several))
    for mode in (["--k-induct", "p", "m", "2"], ["--find-invariant", "p", "m"]):
        _, report = report_of(exe, HEAD + several + "endmodule\n", *mode)
        check({name: place.rsplit("design.sv:", 1)[1]
               for name, place in report["incomplete"].items()} == want, (mode, report))
    # The other kinds of blocks promise nothing.
    for head in ("always @*", "always_latch", "always @(en or d)"):
        for block in ("y = d", "u = clk"):
            check(listed(f"logic u; {head.replace('d)', 'd or clk)')} if (en) {block};\n"
                         "p: assert property (@(posedge clk) 1);") == {}, (head, block))


def rejected(exe):
    safe = "p: assert property (@(posedge clk) en |-> y == d);\n"
    latch = "always @* if (en) y = d;\n"

    def fails(body, message, options=()):
        test(exe, HEAD + body + "\nendmodule\n", 2, options, message)
    # A latch that a clock opens has to follow its inputs until then.
    fails("always_comb if (!clk) if (en) y = d;\n" + safe,
          "incomplete combinational assignment to y")
    # Nothing in the block reads what it holds.
    early = "read before blocking assignment: y"
    fails("always @* if (en) y = y + 1;\n" + safe, early)
    fails("logic z; always @* begin if (en) y = d; z = y[0]; end\n" + safe, early)
    fails("always_comb if (en) y = y + 1;\n" + safe, early)
    fails("always @(en) if (en) y = d;\n" + safe, "the event list of the block lacks d")
    fails("always @* if (en) y = {3'b0, clk};\n" + safe,
          "incomplete combinational assignment to y")
    fails("logic [3:0] a; always @* if (en) y = a; always @* if (!en) a = y;\n" + safe,
          "combinational cycle")
    fails("always @* if (en) y[1:0] = d[1:0];\np: assert property (@(posedge clk) y[2]);",
          "undriven signal: y[3:2], needed by property p")
    # These look at the design between two samples as well.
    fails(latch + "p: assert property (@(posedge clk) disable iff (y[0]) en |=> 1);",
          "disable iff cannot read with an index that may lie outside the declared range, or "
          "an X literal, or a value that a latch holds, or a net that can be Z, or a result of a "
          "C function")
    fails(latch + "logic q; always_ff @(posedge clk or posedge y[0]) if (y[0]) q <= 0; "
          "else q <= 1;\n" + safe, "asynchronous reset must combine bits of")
    fails(latch + "logic q = 0; wire g = clk & y[0]; always_ff @(posedge g) q <= 1;\n" + safe,
          "expected a latch that holds the enable of the gated clock g")
    # The signal would change after everything else at a clock from a register.
    late = latch.replace("=", "<=") + "logic q = 0; always_ff @(posedge clk) q <= y[0];\n"
    test(exe, HEAD + late + safe + "endmodule\n")
    fails(late + "logic r; always_ff @(posedge q) r <= en;\n" + safe,
          "with a clock from a register, expected blocking assignments in a latch that data opens")
    # A candidate has to hold for a state, and an open value is in none.
    with tempfile.TemporaryDirectory() as tmp:
        sv = Path(tmp) / "design.sv"
        sv.write_text(HEAD + latch + safe + "endmodule\n")
        r = subprocess.run([exe, "--induct", "p", "m", sv, Path(tmp) / "out"],
                           capture_output=True, text=True)
        check(r.returncode == 2 and "induction requires" in r.stderr, r)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="compare the model with kirimasim, and replay")
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe, sim)
    rejected(exe)
    rng, counts = random.Random(args.seed), Counter()
    for _ in range(args.count):
        generated(exe, rng, sim, counts)
        lists(exe, rng, counts)
    print(f"{args.count} blocks that hold values:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
