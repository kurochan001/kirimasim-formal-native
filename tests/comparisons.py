# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check ===, !== and $isunknown where an X can reach them.

Random small designs start with registers that have no value. Two references search all their
states. The first one simulates with X as the standard says. Whatever fails there must also fail
in the checker, no later. The second one has known values and marks what can be X, and leaves the
result of a comparison with something marked open. The checker must give exactly its samples.
With --sim the simulator repeats each witness that needs no open result.

The proofs get designs with assumptions and with assertions over two samples. The second reference
finds all states that can be reached, so it knows which assertions hold forever. Each of these must
get an invariant, which is then read back as assertions.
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
    # The number of registers that can have two bits.
    wide = 2

    def __init__(self, rng):
        self.rng = rng
        self.width = {"a": 1, "b": 2}
        self.registers = {}
        for i in range(3):
            width = 1 if i >= self.wide else rng.choice([1, 2])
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
        # The condition reads the registers after the edge, where a result can differ.
        self.disable = [(self.comparison(1) if rng.random() < 0.6 else self.expression(1, 1))
                        if rng.random() < 0.3 else None for _ in self.goals]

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

    def cancel(self, i):
        return "" if self.disable[i] is None else f"disable iff ({text(self.disable[i])}) "

    def checks(self):
        return [f"g{i}: assert property (@(posedge clk) {self.cancel(i)}n >= {since} |-> {text(goal)});"
                for i, (goal, since) in enumerate(zip(self.goals, self.since))]

    def source(self, more=()):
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
        return "\n".join([*lines, *("  " + one for one in (*self.checks(), *more)), "endmodule"]) + "\n"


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

    def violated(self, i, env, rst, a, b):
        """The goal can fail in this frame, and nothing has to cancel it after the edge."""
        if not self.fails(self.design.goals[i], env):
            return False
        cancel = self.design.disable[i]
        return cancel is None or any(self.fails(cancel, late) for state in self.next_states(env, rst)
                                     for late in self.frames(state, rst, a, b, 0))

    def first(self):
        """The first sample at which each goal can fail."""
        found, states = {}, set(self.start())
        for t in range(DEPTH):
            following = set()
            for state, rst, a, b, pulse in itertools.product(states, (0, 1), (0, 1), range(4), (0, 1)):
                for env in self.frames(state, rst, a, b, pulse):
                    for i, since in enumerate(self.design.since):
                        if i not in found and t >= since and self.violated(i, env, rst, a, b):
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

    def holds(self, goal, env):
        return any(value for value, _ in self.each(lambda env: self.eval(goal, env), env))

    def certain(self, i, trace, pulses):
        """The path and its failure are the same for all results of the comparisons."""
        registers = self.design.registers
        states = {tuple((int(str(trace[0][name]), 2), int(one["first"] is None))
                        for name, one in registers.items())}
        for t, row in enumerate(trace):
            rst, a, b = row["rst"], row["a"], int(row["b"], 2)
            following = set()
            for state in states:
                for env in self.frames(state, rst, a, b, t in pulses):
                    if any(env[name][0] != int(str(row[name]), 2) for name in registers):
                        return False
                    if t + 1 < len(trace):
                        following.update(self.next_states(env, rst))
                    elif self.holds(self.design.goals[i], env) or self.design.disable[i] and any(
                            self.holds(self.design.disable[i], late)
                            for after in self.next_states(env, rst)
                            for late in self.frames(after, rst, a, b, 0)):
                        return False
            states = following
        return True


class Machine(Design):
    """A smaller design with an assumption and assertions over one or two samples."""
    wide = 1

    def __init__(self, rng):
        super().__init__(rng)
        self.width["n"] = 2
        kind = rng.random()
        started = ("name", "n"), ("name", "rst")
        self.assumed = ("||", *started) if kind < 0.6 else \
            ("||", self.comparison(1), self.expression(1, 1)) if kind < 0.8 else ("const", 1, 1)
        # The assumption can also depend on the sample before.
        self.told = self.comparison(1) if kind > 0.9 else None
        # A condition for the sample before, or nothing.
        self.before = [self.expression(1, 1) if rng.random() < 0.3 else None for _ in self.goals]
        self.before[0] = self.comparison(1)
        self.disable = [None if before else one for before, one in zip(self.before, self.disable)]
        for name, one in self.registers.items():
            # A reset at the start is the usual way to a design without an X.
            if one["reset"] is None and rng.random() < 0.6:
                one["reset"] = rng.randrange(1 << self.width[name])
            if one["reset"] is not None and rng.random() < 0.6:
                one["first"] = None
        self.goals[1] = "!", ("$isunknown", self.compared + 1, ("name", rng.choice(
            [*self.registers, *self.wires])))
        self.compared += 1

    def checks(self):
        left = "1 |->" if self.told is None else f"{text(self.told)} |=>"
        lines = [f"legal: assume property (@(posedge clk) {left} {text(self.assumed)});"]
        for i, (goal, since, before) in enumerate(zip(self.goals, self.since, self.before)):
            left = f"n >= {since} |->" if before is None else f"n >= {since} && {text(before)} |=>"
            lines.append(f"g{i}: assert property (@(posedge clk) {self.cancel(i)}{left} {text(goal)});")
        return lines


class States:
    """Every state of a machine with all its ways to go on.

    A state starts with n and with whether the assumption has to hold."""
    def __init__(self, design):
        self.design, self.marked, self.known = design, Marked(design), {}
        self.pairs = [i for i, one in enumerate(design.before) if one is not None]
        # The registers that the design can give an X.
        lost = {name for name, one in design.registers.items() if one["first"] is None}
        while True:
            more = {name for name, one in design.registers.items()
                    if any(self.reads(e, lost) for e in (one["next"], one["guard"]) if e)}
            if more <= lost:
                break
            lost |= more
        self.lost = lost
        self.all = [(n, *rest) for n in range(4) for rest in itertools.product(
            (0, 1) if design.told else (1,),
            *([(v, m) for v in range(1 << design.width[name]) for m in range(1 + (name in lost))]
              for name in design.registers))]

    def reads(self, e, names):
        if e[0] in ("===", "!==", "$isunknown", "const", "x"):
            return False
        if e[0] == "name":
            return e[1] in names or any(self.reads(part, names)
                                        for part in self.design.wires.get(e[1], ()) if part)
        return any(self.reads(part, names) for part in e[1:])

    def can(self, e, env, wanted):
        return any(bool(value) == wanted
                   for value, _ in self.marked.each(lambda env: self.marked.eval(e, env), env))

    def ways(self, state):
        """For all inputs the frames that differ only in the results of comparisons.

        A frame has its values, the goals that can fail now, those that can fail now if the
        sample before had their condition, the conditions of the next sample, and the next states."""
        if state in self.known:
            return self.known[state]
        design, result = self.design, []
        for rst, a, b, pulse in itertools.product((0, 1), (0, 1), range(4), (0, 1)):
            if rst and pulse:
                continue
            group = []
            for env in self.marked.frames(state[2:], rst, a, b, pulse):
                env["n"] = state[0], 0
                if state[1] and not self.can(design.assumed, env, True):
                    continue
                told = [i for i in (0, 1) if self.can(design.told, env, bool(i))] \
                    if design.told else [1]
                late = [state[0] >= since for since in design.since]
                fails = [self.can(goal, env, False) for goal in design.goals]
                now = {i for i, one in enumerate(design.before) if one is None and late[i]
                       and self.marked.violated(i, env, rst, a, b)}
                then = {i for i in self.pairs if fails[i]}
                starts = frozenset(i for i in self.pairs
                                   if late[i] and self.can(design.before[i], env, True))
                group.append((env, now, then, starts,
                              {(min(state[0] + 1, 3), due, *one) for due in told
                               for one in self.marked.next_states(env, rst)}))
            if group:
                result.append(group)
        return self.known.setdefault(state, result)

    def explore(self):
        """The first failure of each goal, and the sample that no legal path reaches."""
        found, seen = {}, set()
        level = {((0, int(not self.design.told), *state), frozenset())
                 for state in self.marked.start()}
        for t in itertools.count():
            following = set()
            any_legal = False
            for state, open_ in level:
                for env, now, then, starts, after in itertools.chain(*self.ways(state)):
                    any_legal = True
                    for i in now | (then & open_):
                        found.setdefault(i, t)
                    following.update((one, starts) for one in after)
            if not any_legal:
                return found, t
            # The same states again show nothing new.
            if following <= seen:
                return found, None
            seen |= following
            level = following

    def step(self, k, goals):
        """The goals that can fail after k samples at which all of them hold for each result."""
        first = int(any(i in self.pairs for i in goals))
        level = {(state, frozenset()) for state in self.all}
        for t in range(first + k + 1):
            following, failed = set(), set()
            for state, open_ in level:
                for group in self.ways(state):
                    bad = {i for _, now, then, _, _ in group for i in now | (then & open_)} & goals
                    failed |= bad
                    if t < first or not bad:
                        for _, _, _, starts, after in group:
                            following.update((one, starts & goals) for one in after)
            level = following
        return failed

    def walk(self, frames, goal, goals):
        """Whether the machine can take this path to a failure of the goal."""
        def fits(env, frame):
            return all(int(str(frame[name]), 2) == env[name][0] for name in env
                       if name in frame) and all(
                env[name][1] == frame[key] for name in self.design.registers
                if (key := f"$isunknown({name})") in frame)
        first = int(any(i in self.pairs for i in goals))
        level = {(state, frozenset()) for state in self.all}
        for t, frame in enumerate(frames):
            last = t == len(frames) - 1
            following = set()
            for state, open_ in level:
                for group in self.ways(state):
                    if not any(fits(one[0], frame) for one in group):
                        continue
                    bad = {i for _, now, then, _, _ in group for i in now | (then & open_)} & goals
                    if not last and t >= first and bad:
                        continue
                    for env, now, then, starts, after in group:
                        if last and fits(env, frame) and goal in now | (then & open_):
                            return True
                        if fits(env, frame):
                            following.update((one, starts & goals) for one in after)
            level = following
        return False


def run(exe, source, mode, labels, *numbers):
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "m.sv").write_text(source)
        p = subprocess.run([exe, *(arg for label in labels for arg in (mode, label)),
                            "--query-timeout-ms", "20000", "m", *map(str, numbers), "m.sv", "out"],
                           cwd=tmp, capture_output=True, text=True, timeout=300)
        check(p.returncode in (0, 1, 2, 4) and not p.stderr, (source, mode, labels, p))
        report, = Path(tmp, "out").glob("*.json")
        return json.loads(report.read_text())


def proved(exe, rng, counts):
    design = Machine(rng)
    states, source = States(design), design.source()
    failures, end = states.explore()
    counts["machines"] += 1
    if end is not None:
        report = run(exe, source, "--find-invariant", ["g0"])
        check(report["status"] == "FAILED" or report["first_illegal"] == end, (source, end, report))
        counts["without a legal path"] += 1
        return
    safe = [i for i in range(len(design.goals)) if i not in failures]
    if failures:
        goal, sample = rng.choice(sorted(failures.items()))
        report = run(exe, source, "--find-invariant", [f"g{goal}"])
        base = report["targets"][0]["checks"]["base"]
        check(report["status"] == "FAILED" and base["sample"] == sample,
              (source, goal, sample, report))
        counts["failures of proofs"] += 1
    if not safe:
        return
    report = run(exe, source, "--find-invariant", [f"g{i}" for i in safe])
    check(report["status"] == "INVARIANT_FOUND", (source, safe, report))
    counts["invariants"] += 1
    counts["with $isunknown"] += any("$isunknown" in one for one in report["invariant"])
    # An invariant with these texts is inductive, so one sample is enough for them and the goals.
    clauses = [f"c{i}: assert property (@(posedge clk) {one});"
               for i, one in enumerate(report["invariant"])]
    labels = [f"g{i}" for i in safe] + [f"c{i}" for i in range(len(clauses))]
    again = run(exe, design.source(clauses), "--k-induct", labels, 1)
    check(again["status"] == "ALL_UNSAT", (design.source(clauses), again))

    goals = set(rng.sample(safe, rng.randint(1, len(safe)))) | \
        (set(rng.sample(sorted(failures), 1)) if failures and rng.random() < 0.2 else set())
    k = rng.choice([1, 1, 2, 3])
    report = run(exe, source, "--k-induct", [f"g{i}" for i in sorted(goals)], k)
    results = [report] if "checks" in report else report["targets"]
    late = int(any(i in states.pairs for i in goals))
    for i, one in zip(sorted(goals), results):
        base, step = one["checks"]["base"], one["checks"]["step"]
        fails = failures.get(i, k + late) < k + late
        check((base["status"] == "SAT") == fails and (not fails or base["sample"] == failures[i]),
              (source, i, failures, report))
        counts[f"steps {step['status']}"] += 1
        if step["status"] == "SAT":
            check(len(step["frames"]) == late + k + 1 and states.walk(step["frames"], i, goals),
                  (source, i, goals, step))
    possible = states.step(k, goals)
    for i, one in zip(sorted(goals), results):
        # No state may repeat in the checker, so it can prove more.
        check(i in possible or one["checks"]["step"]["status"] == "UNSAT",
              (source, i, goals, k, one))
        counts["steps that need no simple path"] += i not in possible
    counts[report["status"]] += 1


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
    # The report names a comparison exactly if another result would change something.
    for goal in report["properties"]:
        if "trace" in goal:
            pulses = {one["before_sample"] for one in goal.get("reset_pulses", ())}
            certain = Marked(design).certain(int(goal["id"][1:]), goal["trace"], pulses)
            check(certain != ("unknown_reads" in goal), (source, goal, certain))
            counts["hits whose results matter"] += not certain
    # An X in goal 3 can make the whole goal X, which has no counterpart in the checker. The same
    # holds for a condition that is no comparison.
    sure = [i for i, one in enumerate(design.disable) if i != 3 and (not one or len(one) > 2 and
                                                                   one[0] in ("===", "!==", "$isunknown"))]
    check(all(i in found and found[i] <= t for i, t in simulated.items() if i in sure),
          (source, found, simulated))
    counts["designs"] += 1
    counts["failures"] += len(found)
    counts["canceled by a condition"] += sum(one is not None for one in design.disable)
    counts["at the same sample in simulation"] += sum(simulated.get(i) == t for i, t in found.items())
    counts["safe"] += len(design.goals) - len(found)
    counts["with an open result"] += sum("unknown_reads" in g for g in report["properties"])


def helpers(exe, head):
    """Registers for assumptions about earlier samples. Their texts must mean the same."""
    source = head + """logic s; always_ff @(posedge clk) if (rst) s <= 0; else if (a) s <= q;
      told: assume property (@(posedge clk) on ##1 1 |-> ($past(s) === 1'b1) == b[0]);
      some: assume property (@(posedge clk) on && $isunknown({s, b}) |=> b[1]);
      other: assume property (@(posedge clk) on && s !== 1'b1 |=> !b[1]);
      goal: assert property (@(posedge clk) on && s |=> b[0]);
      also: assert property (@(posedge clk) on && !s |=> b == 0);
    """
    report = run(exe, source + "endmodule\n", "--find-invariant", ["goal", "also"])
    check(report["status"] == "INVARIANT_FOUND", report)
    added = {one["name"]: one for one in report["helpers"]}
    texts = {one.get("next") for one in added.values()}
    check({"$isunknown(s)", "(on && $isunknown({s, b}))", "(on && (s !== 1'b1))"} <= texts, report)
    # The registers run beside the design, and there every clause holds as an assertion.
    flag = next(name for name, one in added.items() if one["next"] == "$isunknown(s)")
    lines = [f"logic {name} = 0; always_ff @(posedge clk) {name} <= {one['next']};"
             for name, one in added.items()]
    lines += [f"c{i}: assert property (@(posedge clk) {clause});"
              for i, clause in enumerate(report["invariant"])]
    lines.append(f"seen: cover property (@(posedge clk) {flag});")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "m.sv").write_text("\n".join([source, *lines, "endmodule\n"]))
        p = subprocess.run([exe, "m", "7", "m.sv", "out"], cwd=tmp, capture_output=True, text=True,
                           timeout=60)
    check((p.returncode, p.stdout) == (0, "BOUNDED_SAFE\n"), (lines, p))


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
        report = run(exe, f"{head}{body}\nendmodule\n", "--find-invariant", ["p"])
        base = report["targets"][0]["checks"]["base"]
        check((report["status"], base.get("sample")) ==
              ("INVARIANT_FOUND" if wanted is None else "FAILED", wanted), (body, report))
    # What one assertion says about each result of a comparison helps to prove the next sample.
    start = "logic on = 0; always_ff @(posedge clk) on <= 1; first: assume property " \
            "(@(posedge clk) on || rst);\n"
    keep = "logic r = 1; always_ff @(posedge clk) r <= r; logic s; always_ff @(posedge clk) s <= s;"
    two = "logic u, v; always_ff @(posedge clk or posedge rst) if (rst) {u, v} <= 2; " \
          "else {u, v} <= {u, v}; logic t; always_ff @(posedge clk) t <= a;"
    for body, labels, wanted in (
            ("p: assert property (@(posedge clk) !$isunknown(q));", "p", "ALL_UNSAT"),
            ("p: assert property (@(posedge clk) 1'b1 !== $isunknown(q));", "p", "ALL_UNSAT"),
            # The step does not know that q has a value unless another assertion says so.
            ("p: assert property (@(posedge clk) q === q);", "p", "ALL_UNSAT"),
            ("logic t; always_ff @(posedge clk or posedge rst) if (rst) t <= 0; "
             "else if (q === 1'bx) t <= 1; p: assert property (@(posedge clk) t == 0);",
             "p", "STEP_SAT"),
            ("logic t; always_ff @(posedge clk or posedge rst) if (rst) t <= 0; "
             "else if (q === 1'bx) t <= 1; p: assert property (@(posedge clk) t == 0);"
             "k: assert property (@(posedge clk) !$isunknown({q, t}));", "pk", "ALL_UNSAT"),
            # The comparison of the sample before can have either result.
            (keep + "p: assert property (@(posedge clk) $isunknown(s) |=> r);", "p", "ALL_UNSAT"),
            # Only one choice of the results can be wrong: both, none, one of them, or two of four.
            *((keep + "logic t, v, w, x; always_ff @(posedge clk) begin t <= a; v <= v; w <= w; "
               f"x <= x; end p: assert property (@(posedge clk) {one} || (t ? r : r));", "p",
               "ALL_UNSAT") for one in (
                   "{1'b0, $isunknown(s)} + {1'b0, $isunknown(v)} != 2",
                   "{1'b0, $isunknown(s)} + {1'b0, $isunknown(v)} != 0",
                   "{1'b0, $isunknown(s)} + {1'b0, $isunknown(v)} != 1",
                   "$isunknown(s) || $isunknown(v) || !$isunknown(w) || !$isunknown(x)")),
            # Here a register keeps it, so only one of them is possible.
            (keep + "wire x = $isunknown(s); logic z = 0; always_ff @(posedge clk) z <= x;"
             "p: assert property (@(posedge clk) x |=> z && r);", "p", "STEP_SAT"),
            # The assumption forbids one of the results, so the assertion says nothing about it.
            (keep + "wire x = $isunknown(s); logic [1:0] c = 0; always_ff @(posedge clk) c <= c + 1;"
             "stays: assume property (@(posedge clk) x);"
             "p: assert property (@(posedge clk) x && c != 3);", "p", "FAILED"),
            # The same one sample earlier.
            (keep + "wire x = $isunknown(s); logic [1:0] c = 0; always_ff @(posedge clk) c <= c + 1;"
             "stays: assume property (@(posedge clk) x);"
             "p: assert property (@(posedge clk) 1 |=> $past(x) && c != 3);", "p", "FAILED"),
            # Each comparison has its own worst result, and here they differ. The state has to
            # change, because no state may repeat.
            (two + "p: assert property (@(posedge clk) on |-> t || !t && (u === 1'b1 || "
             "!$isunknown(v)));", "p", "STEP_SAT"),
            (two + "p: assert property (@(posedge clk) on |-> (t || !t) && (u === 1'b1 || "
             "!$isunknown(v)));", "p", "ALL_UNSAT"),
            # The worst result depends on c.
            (two + "logic c = 1; always_ff @(posedge clk or posedge rst) if (rst) c <= 1; "
             "else c <= c; p: assert property (@(posedge clk) on |-> (t || !t) && "
             "(u === 1'b1) == c);",
             "p", "ALL_UNSAT"),
            # A register with a result is 0 or 1 itself.
            (keep + "logic z = 0, y = 1; always_ff @(posedge clk) begin z <= s === a; "
             "y <= z !== 1'bx; end p: assert property (@(posedge clk) y);", "p", "ALL_UNSAT"),
            (keep + "logic z = 0, y = 1, t = 0; always_ff @(posedge clk) begin z <= s === a; "
             "t <= a; if (z === 1'bx) y <= 0; end p: assert property (@(posedge clk) y || t && !t);",
             "p", "ALL_UNSAT")):
        source = f"{head}{start}{body}\nendmodule\n"
        report = run(exe, source, "--k-induct", labels, 1)
        late = wanted == "FAILED"
        check(report["status"] == ("STEP_SAT" if late else wanted), (body, report))
        frames = report.get("checks", {}).get("step", {}).get("frames", [])
        check(not frames or any(name.startswith("$isunknown") for name in frames[0]), (body, report))
        check(run(exe, source, "--find-invariant", labels)["status"] ==
              (wanted if late else "INVARIANT_FOUND"), body)
    # The check of a candidate does not follow an X.
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "m.sv").write_text(
            f"{head}{start}p: assert property (@(posedge clk) q !== 1'bx);\nendmodule\n")
        p = subprocess.run([exe, "--induct", "p", "--invariant", "1'b1", "m", "m.sv", "out"], cwd=tmp,
                           capture_output=True, text=True, timeout=60)
    check(p.returncode == 2 and p.stderr.count("\n") == 1 and
          "the result of !== depends on an X: q has no first value" in p.stderr, p)
    helpers(exe, head + start)
    # A disable iff looks again after the edge, and q can have another value there. The simulator
    # finds the failure of p, too.
    twice = "logic x, r; always_ff @(posedge clk) x <= x; always_ff @(posedge clk) r <= x ? a : a; " \
            "wire w = r === 1'b1;"
    open_ = "logic r, z = 0; always_ff @(posedge clk) begin z <= 1; if (rst) r <= 0; end "
    for body, goal, sample, places in (
            (twice + "p: assert property (@(posedge clk) disable iff (w) !w);", "p", 0, [0]),
            (twice + "p: assert property (@(posedge clk) disable iff (w || !w) !w);", "p", None, []),
            # Only the results at sample 1 matter.
            (twice + "logic z = 0; always_ff @(posedge clk) z <= 1;"
             "p: assert property (@(posedge clk) disable iff (w) !z);", "p", 1, [1]),
            # The edge at sample 1 sets z to 0, and then rr resets it to 1. Each value needs
            # another result.
            (twice + "logic n = 0, rr = 0, z = 0; always_ff @(posedge clk) {rr, n} <= {n, 1'b1};"
             "always_ff @(posedge clk or posedge rr) if (rr) z <= 1; else z <= 0;"
             "p: assert property (@(posedge clk) disable iff (w ? z : !z) 1 |=> 0);", "p", 1, [0, 1]),
            # The edge gives q a value, so it is too late for an X to cancel anything.
            ("e: assume property (@(posedge clk) disable iff ($isunknown(q)) !a);"
             "p: cover property (@(posedge clk) a);", "p", None, []),
            # An X is the only reason why the assumption does not hold here.
            (open_ + "e: assume property (@(posedge clk) disable iff ($isunknown(r)) !a);"
             "p: cover property (@(posedge clk) a);", "p", 0, [0]),
            # At sample 0 the result does not matter.
            (open_ + "e: assume property (@(posedge clk) disable iff ($isunknown(r)) z |-> !a);"
             "p: cover property (@(posedge clk) z && a);", "p", 1, [1]),
            (open_ + "e: assume property (@(posedge clk) disable iff ($isunknown(r)) a |=> b == 1);"
             "p: cover property (@(posedge clk) a && !rst ##1 b == 2);", "p", 1, [1]),
            (open_ + "e: assume property (@(posedge clk) disable iff ($isunknown(r)) a |=> b == 1);"
             "p: cover property (@(posedge clk) rst ##1 a ##1 b == 2);", "p", None, []),
            # The checker finds the path on which a reset comes first.
            (open_ + "p: cover property (@(posedge clk) disable iff ($isunknown(r)) z);", "p", 1, []),
            (open_ + "p: cover property (@(posedge clk) disable iff ($isunknown(r)) !z && !rst);",
             "p", 0, [0])):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "m.sv").write_text(f"{head}{body}\nendmodule\n")
            p = subprocess.run([exe, "--details", "m", "5", "m.sv", "out"], cwd=tmp,
                               capture_output=True, text=True, timeout=60)
            check(p.returncode in (0, 1, 4), (body, p))
            one, = (one for one in json.loads((Path(tmp) / "out/report.json").read_text())["properties"]
                    if one["id"] == goal)
        check((one.get("sample"), [read["sample"] for read in one.get("unknown_reads", [])]) ==
              (sample, places), (body, one))
    # The result can change for a moment, and then the attempt would be canceled.
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "m.sv").write_text(
            f"{head}{twice}e: assume property (@(posedge clk) a); p: assert property (@(posedge clk) "
            "disable iff (a && w) 1 |=> 0);\nendmodule\n")
        p = subprocess.run([exe, "m", "3", "m.sv", "out"], cwd=tmp, capture_output=True, text=True,
                           timeout=60)
        check(p.returncode == 1, p)
        one, = json.loads((Path(tmp) / "out/report.json").read_text())["properties"]
    check(one.get("may_be_canceled") is True and one["unknown_reads"], one)
    # The levels of a reset are found as if q had a value. While it is X, no level makes this one
    # active, but any value of q would.
    for reset in ("rst && (q === 1'b0 || q === 1'b1)", "q === 1'b1", "a && q !== 1'b1"):
        for test, more in (("r", ""), ("r", " else z <= 0;"), (reset, "")):
            text = "module m(input logic clk, rst, a); logic q, z = 0; always_ff @(posedge clk) " \
                   f"if (a) q <= a; wire r = {reset}; always_ff @(posedge clk or posedge r) " \
                   f"if ({test}) z <= 1;{more} " \
                   "p: assert property (@(posedge clk) rst |-> z); endmodule\n"
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "m.sv").write_text(text)
                for i, mode in enumerate((["m", "5"], ["--k-induct", "p", "m", "1"])):
                    p = subprocess.run([exe, *mode, "m.sv", f"out{i}"], cwd=tmp, capture_output=True,
                                       text=True, timeout=60)
                    check(p.returncode == 2 and " depends on an X: q has no first value" in p.stderr,
                          (text, p))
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
    for _ in range(args.count // 4):
        proved(exe, rng, counts)
    print(", ".join(f"{n} {name}" for name, n in counts.items()))


if __name__ == "__main__":
    main()
