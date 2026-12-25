# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check ===, !== and $isunknown where an X can reach them.

Random small designs start with registers that have no value. Two references search all their
states. The first one simulates with X as the standard says. Whatever fails there must also fail
in the checker, no later. The second one has known values and marks what can be X, and leaves the
result of a comparison with something marked open. The checker must give exactly its samples.
With --sim the simulator repeats each witness that needs no open result.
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

from random_diff import check

DEPTH = 4
REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
X = None


class Design:
    def __init__(self, rng):
        self.rng = rng
        self.width = {"a": 1, "b": 2}
        self.registers = {}
        for i in range(3):
            width = 1 if i == 2 else rng.choice([1, 2])
            self.width[f"r{i}"] = width
            self.registers[f"r{i}"] = {
                "first": rng.randrange(1 << width) if rng.random() < 0.3 else None,
                "reset": rng.randrange(1 << width) if rng.random() < 0.5 else None}
        self.wires, self.compared = {}, 0
        for i in range(rng.randint(1, 3)):
            width = rng.choice([1, 2])
            value = self.expression(width, 2)
            # An always_comb block with an if takes the else branch at an X.
            guard = self.expression(1, 1) if rng.random() < 0.4 else None
            self.wires[f"w{i}"] = (value, guard, guard and self.expression(width, 1))
            self.width[f"w{i}"] = width
        for name, one in self.registers.items():
            one["guard"] = self.expression(1, 1) if rng.random() < 0.5 else None
            one["next"] = self.expression(self.width[name], 2)
            # Only one bit of the two. The reset has to assign the other one.
            one["bit"] = rng.randrange(2) if (self.width[name] == 2 and one["reset"] is not None
                                              and rng.random() < 0.4) else None
            if one["bit"] is not None:
                one["next"] = self.expression(1, 2)
        self.goals = [self.comparison(1) for _ in range(3)]
        self.goals += [("||", self.comparison(1), self.expression(1, 1)),
                       ("||", ("!", ("name", "rst")), self.comparison(1)),
                       ("||", ("!", ("name", "rst")), ("!==", 0, ("name", rng.choice(
                           [n for n in self.width if n[0] != "b"])), ("x", "x")))]
        # The first sample of each goal, because most of them would fail at the start.
        self.since = [rng.choice([0, 1, 1, 2]) for _ in self.goals]

    def expression(self, width, depth):
        """A tree with the operator first. A comparison has a number of its own."""
        rng = self.rng
        names = [n for n, w in self.width.items() if w == width]
        if not depth or rng.random() < 0.2:
            return ("name", rng.choice(names)) if names and rng.random() < 0.9 else \
                ("const", width, rng.randrange(1 << width))
        if width == 1 and rng.random() < 0.3 and self.compared < 3:
            return self.comparison(depth - 1)
        if width == 1 and rng.random() < 0.6:
            form = rng.choice(["==", "!=", "&&", "||", "!", "^1"])
            wide = rng.choice([1, 2])
            if form in ("!", "^1"):
                return form, self.expression(wide, depth - 1)
            return form, self.expression(wide, depth - 1), self.expression(wide, depth - 1)
        form = rng.choice(["&", "|", "^", "~", "?"])
        if form == "~":
            return form, self.expression(width, depth - 1)
        if form == "?":
            return (form, self.expression(1, depth - 1), self.expression(width, depth - 1),
                    self.expression(width, depth - 1))
        return form, self.expression(width, depth - 1), self.expression(width, depth - 1)

    def comparison(self, depth):
        rng = self.rng
        self.compared += 1
        width = rng.choice([1, 2])
        left = self.expression(width, depth)
        form = rng.choice(["===", "!==", "$isunknown"])
        if form == "$isunknown":
            return form, self.compared, left
        if rng.random() < 0.3:
            return form, self.compared, left, ("x", rng.choice(["x", "xx", "1x", "x0"][:1] if width == 1
                                                               else ["xx", "1x", "x0"]))
        return form, self.compared, left, self.expression(width, depth)

    def source(self):
        lines = ["module m(input logic clk, rst, a, input logic [1:0] b);",
                 "  logic [1:0] n = 0; always_ff @(posedge clk) if (n != 3) n <= n + 1;"]
        for name, one in self.registers.items():
            first = "" if one["first"] is None else f" = {one['first']}"
            lines.append(f"  logic {'[1:0] ' if self.width[name] == 2 else ''}{name}{first};")
        for name, (value, guard, other) in self.wires.items():
            kind = f"logic {'[1:0] ' if self.width[name] == 2 else ''}{name};"
            lines.append(f"  {kind} always_comb begin {name} = {text(value)};" +
                         (f" if ({text(guard)}) {name} = {text(other)};" if guard else "") + " end")
        for name, one in self.registers.items():
            place = name if one["bit"] is None else f"{name}[{one['bit']}]"
            body = f"{place} <= {text(one['next'])};"
            if one["guard"]:
                body = f"if ({text(one['guard'])}) {body}"
            if one["reset"] is None:
                lines.append(f"  always_ff @(posedge clk) {body}")
            else:
                lines.append(f"  always_ff @(posedge clk or posedge rst) if (rst) {name} <= "
                             f"{one['reset']}; else {body}")
        for i, (goal, since) in enumerate(zip(self.goals, self.since)):
            lines.append(f"  g{i}: assert property (@(posedge clk) n >= {since} |-> {text(goal)});")
        return "\n".join([*lines, "endmodule"]) + "\n"


def text(e):
    if e[0] == "name":
        return e[1]
    if e[0] == "const":
        return f"{e[1]}'d{e[2]}"
    if e[0] == "x":
        return f"{len(e[1])}'b{e[1]}"
    if e[0] == "$isunknown":
        return f"$isunknown({text(e[2])})"
    if e[0] in ("===", "!=="):
        return f"({text(e[2])} {e[0]} {text(e[3])})"
    if e[0] == "?":
        return f"({text(e[1])} ? {text(e[2])} : {text(e[3])})"
    if len(e) == 2:
        return f"({e[0][0]}{text(e[1])})"
    return f"({text(e[1])} {e[0]} {text(e[2])})"


def bits(value, width):
    return tuple(value >> i & 1 for i in range(width))


class Four:
    """The values of simulation. Each bit is 0, 1 or X, the lowest first."""
    def __init__(self, design):
        self.design = design

    def start(self):
        return [tuple((X,) * self.design.width[n] if one["first"] is None else
                      bits(one["first"], self.design.width[n])
                      for n, one in self.design.registers.items())]

    @staticmethod
    def true(value):
        return 1 if 1 in value else X if X in value else 0

    def eval(self, e, env):
        form = e[0]
        if form == "name":
            return env[e[1]]
        if form == "const":
            return bits(e[2], e[1])
        if form == "x":
            return tuple(X if c == "x" else int(c) for c in reversed(e[1]))
        if form in ("===", "!=="):
            return (int((self.eval(e[2], env) == self.eval(e[3], env)) == (form == "===")),)
        if form == "$isunknown":
            return (int(X in self.eval(e[2], env)),)
        args = [self.eval(one, env) for one in e[1:]]
        if form == "?":
            pick = self.true(args[0])
            return tuple(p if p == q else X for p, q in zip(*args[1:])) if pick is X else \
                args[1] if pick else args[2]
        if form in ("==", "!="):
            if any(X not in pair and pair[0] != pair[1] for pair in zip(*args)):
                same = 0
            else:
                same = X if X in args[0] + args[1] else 1
            return (same if form == "==" or same is X else 1 - same,)
        if form in ("&&", "||", "&", "|"):
            pairs = [tuple(map(self.true, args))] if len(form) == 2 else zip(*args)
            strong = int("|" in form)
            return tuple(strong if strong in pair else X if X in pair else 1 - strong
                         for pair in pairs)
        if form == "^":
            return tuple(X if X in pair else pair[0] ^ pair[1] for pair in zip(*args))
        if form == "^1":
            return (X if X in args[0] else sum(args[0]) % 2,)
        value = args[0] if form == "~" else (self.true(args[0]),)
        return tuple(X if v is X else 1 - v for v in value)

    def branch(self, condition, env):
        """Whether an if goes into its branch, for each way that is possible."""
        return self.true(self.eval(condition, env)) == 1

    def frames(self, state, rst, a, b, pulse):
        design = self.design
        env = {"a": (a,), "b": bits(b, 2), "rst": (rst,)}
        for (name, one), value in zip(design.registers.items(), state):
            reset = one["reset"] is not None and (rst or pulse)
            env[name] = bits(one["reset"], design.width[name]) if reset else value
        for name, (value, guard, other) in design.wires.items():
            env[name] = self.eval(value, env)
            if guard and self.branch(guard, env):
                env[name] = self.eval(other, env)
        yield env

    def after(self, env, rst):
        result = []
        for name, one in self.design.registers.items():
            old = env[name]
            if one["reset"] is not None and rst:
                new = bits(one["reset"], self.design.width[name])
            elif one["guard"] and not self.branch(one["guard"], env):
                new = old
            else:
                new = self.eval(one["next"], env)
                if one["bit"] is not None:
                    new = (new[0], old[1]) if one["bit"] == 0 else (old[0], new[0])
            result.append(new)
        return tuple(result)

    def next_states(self, env, rst):
        return [self.after(env, rst)]

    def fails(self, goal, env):
        return self.true(self.eval(goal, env)) != 1

    def first(self):
        """The first sample at which each goal can fail."""
        found, states = {}, set(self.start())
        for t in range(DEPTH):
            following = set()
            for state, rst, a, b, pulse in itertools.product(states, (0, 1), (0, 1), range(4), (0, 1)):
                for env in self.frames(state, rst, a, b, pulse):
                    for i, goal in enumerate(self.design.goals):
                        if i not in found and t >= self.design.since[i] and self.fails(goal, env):
                            found[i] = t
                    following.update(self.next_states(env, rst))
            states = following
        return found


class Open(Exception):
    """A comparison whose result is open. The number tells which one."""


class Marked(Four):
    """Values without an X and a mark for what can be one. A value is a pair of both."""
    @staticmethod
    def each(work, env):
        """The results of the work for all values of the open comparisons in it."""
        ways = [{}]
        while ways:
            way = ways.pop()
            try:
                yield work({**env, "open": way})
            except Open as e:
                ways += [{**way, e.args[0]: 0}, {**way, e.args[0]: 1}]

    def start(self):
        choices = [[((v, 1)) for v in range(1 << self.design.width[n])] if one["first"] is None
                   else [(one["first"], 0)] for n, one in self.design.registers.items()]
        return list(itertools.product(*choices))

    def eval(self, e, env):
        form = e[0]
        if form == "name":
            return env[e[1]]
        if form == "const":
            return e[2], 0
        if form in ("===", "!==", "$isunknown"):
            left, mark = self.eval(e[2], env)
            if form == "$isunknown" or e[3][0] == "x":
                same = 0
            else:
                right, other = self.eval(e[3], env)
                same, mark = int(left == right), mark | other
            if mark and e[1] not in env["open"]:
                raise Open(e[1])
            return env["open"][e[1]] if mark else 1 - same if form == "!==" else same, 0
        args = [self.eval(one, env) for one in e[1:]]
        (left, mark), (right, other) = args[0], args[1] if len(args) > 1 else (0, 0)
        if form == "?":
            value, chosen = args[1] if left else args[2]
            return value, mark | chosen
        if form in ("&&", "||") or (form in ("&", "|") and self.wide(e[1]) == 1):
            strong = "|" in form
            value = (left and right) if not strong else (left or right)
            # One side that is known can decide.
            decided = [not m and bool(v) == strong for v, m in args]
            return int(bool(value)), int((mark or other) and not any(decided))
        mark |= other
        if form == "^1":
            return bin(left).count("1") % 2, mark
        if form == "!":
            return int(not left), mark
        if form == "~":
            return left ^ ((1 << self.wide(e[1])) - 1), mark
        return {"&": left & right, "|": left | right, "^": left ^ right,
                "==": int(left == right), "!=": int(left != right)}[form], mark

    def wide(self, e):
        if e[0] == "name":
            return self.design.width[e[1]]
        if e[0] == "const":
            return e[1]
        return self.wide(e[-1]) if e[0] in ("&", "|", "^", "~", "?") else 1

    def frames(self, state, rst, a, b, pulse):
        design = self.design
        env = {"a": (a, 0), "b": (b, 0), "rst": (rst, 0)}
        for (name, one), value in zip(design.registers.items(), state):
            reset = one["reset"] is not None and (rst or pulse)
            env[name] = (one["reset"], 0) if reset else value

        def settle(env):
            for name, (value, guard, other) in design.wires.items():
                env[name] = self.eval(value, env)
                if guard:
                    taken, mark = self.eval(guard, env)
                    chosen = self.eval(other, env) if taken else env[name]
                    env[name] = chosen[0], chosen[1] | mark
            return env
        yield from self.each(settle, env)

    def next_states(self, env, rst):
        return self.each(lambda env: self.after(env, rst), env)

    def after(self, env, rst):
        result = []
        for name, one in self.design.registers.items():
            old, was = env[name]
            taken, unsure = self.eval(one["guard"], env) if one["guard"] else (1, 0)
            if one["reset"] is not None and rst:
                new = one["reset"], 0
            else:
                value, mark = self.eval(one["next"], env)
                if one["bit"] is not None:
                    value, mark = old & ~(1 << one["bit"]) | value << one["bit"], mark | was
                new = (value, mark) if taken else (old, was)
                new = new[0], int(bool(new[1] or unsure))
            result.append(new)
        return tuple(result)

    def fails(self, goal, env):
        return any(not value for value, _ in self.each(lambda env: self.eval(goal, env), env))


def replay(sim, folder, design, goal, counts):
    """Without an open result the witness is right for these first values, whatever they are."""
    states = [word for name in design.registers for word in ("--deposit", name)]
    p = subprocess.run([sys.executable, "-B", REPLAY, folder / "out/report.json", goal["id"],
                        folder / goal["id"], "--sim", sim, "--source", folder / "m.sv", *states],
                       capture_output=True, text=True, timeout=90)
    if "unknown_reads" in goal:
        check(p.returncode and "a certain result of a comparison with X" in p.stderr, p)
    else:
        check(p.returncode == 0, (design.source(), goal, p))
        counts["replayed"] += 1


def generated(exe, rng, sim, counts):
    design = Design(rng)
    source = design.source()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "m.sv").write_text(source)
        p = subprocess.run([exe, "--details", "m", str(DEPTH), "m.sv", "out"], cwd=tmp,
                           capture_output=True, text=True, timeout=120)
        check(p.returncode in (0, 1), (source, p))
        report = json.loads((tmp / "out/report.json").read_text())
        for goal in report["properties"]:
            if sim and "trace" in goal:
                replay(sim, tmp, design, goal, counts)
    # Nothing shows the registers that the checker adds.
    names = {"rst", "a", "b", "n", *design.registers}
    check(report["signals"].keys() == names, report["signals"])
    lines = source.split("\n")
    for goal in report["properties"]:
        check(all(row.keys() == names for row in goal.get("trace", [])), goal)
        for read in goal.get("unknown_reads", []):
            check(read.keys() == {"comparison", "sample"} and read["sample"] <= goal["sample"], goal)
            _, line, column = read["comparison"].split(":")
            rest = lines[int(line) - 1][int(column) - 1:]
            check(any(form in rest for form in ("===", "!==", "$isunknown")), (source, goal))
    found = {int(g["id"][1:]): g.get("sample") for g in report["properties"] if "sample" in g}
    exact, simulated = Marked(design).first(), Four(design).first()
    check(found == exact, (source, found, exact, simulated))
    # An X in goal 3 can make the whole goal X, which has no counterpart in the checker.
    check(all(i in found and found[i] <= t for i, t in simulated.items() if i != 3),
          (source, found, simulated))
    counts["designs"] += 1
    counts["failures"] += len(found)
    counts["at the same sample in simulation"] += sum(simulated.get(i) == t for i, t in found.items())
    counts["safe"] += len(design.goals) - len(found)
    counts["with an open result"] += sum("unknown_reads" in g for g in report["properties"])


def directed(exe):
    """Forms that the random designs do not have, with the first failure of each assertion."""
    head = "module m(input logic clk, other, rst, a, input logic [1:0] b);\n  logic q; " \
           "always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else q <= a;\n"
    for body, wanted in (
            # The model never enters the branch, but simulation cannot tell.
            ("logic r = 0; always_ff @(posedge clk) if (q ^ q) r <= 1;"
             "p: assert property (@(posedge clk) r !== 1'bx);", 1),
            ("logic r = 0; always_ff @(posedge clk) if (a) r <= 1;"
             "p: assert property (@(posedge clk) r !== 1'bx);", None),
            # One edge gives the register a value.
            ("logic r; always_ff @(posedge clk) r <= a;"
             "p: assert property (@(posedge clk) 1 |=> r !== 1'bx);", None),
            ("logic r; always_ff @(posedge clk) r <= a;"
             "p: assert property (@(posedge clk) ##1 $past(r) !== 1'bx);", 1),
            ("logic r; always_ff @(posedge clk) r <= a;"
             "p: assert property (@(posedge clk) ##2 $past(r) !== 1'bx);", None),
            ("p: assert property (@(posedge clk) rst |=> q !== 1'bx);", None),
            ("p: assert property (@(posedge clk) disable iff (q === 1'bx) a |-> q || !q);", None),
            # Every word has an X of its own.
            ("logic [1:0] t [4]; always_ff @(posedge clk) if (a) t[b] <= b;"
             "p: assert property (@(posedge clk) a |=> t[$past(b)] === $past(b));", None),
            ("logic [1:0] t [4]; always_ff @(posedge clk) if (a) t[b] <= b;"
             "p: assert property (@(posedge clk) a |=> !$isunknown(t[b]));", 1),
            ("logic [1:0] t [3]; always_ff @(posedge clk) t <= '{default: 0};"
             "p: assert property (@(posedge clk) ##1 !$isunknown(t[b]));", 1),
            ("logic [1:0] t [3]; always_ff @(posedge clk) t <= '{default: 0};"
             "p: assert property (@(posedge clk) ##1 b == 3 || !$isunknown(t[b]));", None),
            # The edges of the other clock are at any sample.
            ("logic r; always_ff @(posedge other) r <= a;"
             "p: assert property (@(posedge clk) ##2 r !== 1'bx);", 2)):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "m.sv").write_text(f"{head}{body}\nendmodule\n")
            p = subprocess.run([exe, "m", "5", "m.sv", "out"], cwd=tmp, capture_output=True, text=True,
                               timeout=60)
            check(p.returncode in (0, 1), (body, p))
            goal, = json.loads((Path(tmp) / "out/report.json").read_text())["properties"]
        check(goal.get("sample") == wanted, (body, goal))
    big = "logic [1:0] t [100000]; always_ff @(posedge clk) t[b] <= b;" \
          "p: assert property (@(posedge clk) t[b] !== 2'bxx);"
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "m.sv").write_text(f"{head}{big}\nendmodule\n")
        p = subprocess.run([exe, "m", "5", "m.sv", "out"], cwd=tmp, capture_output=True, text=True,
                           timeout=60)
    check(p.returncode == 2 and "the result of !== depends on an X" in p.stderr, p)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--sim", type=Path, help="replay the witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe, rng, counts = args.exe.resolve(), random.Random(args.seed), Counter()
    directed(exe)
    for _ in range(args.count):
        generated(exe, rng, args.sim, counts)
    print(", ".join(f"{n} {name}" for name, n in counts.items()))


if __name__ == "__main__":
    main()
