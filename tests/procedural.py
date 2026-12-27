# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Compare random blocks, functions and tasks with an interpreter that runs them.

The programs declare variables, call functions, and leave loops and functions early. The
interpreter executes one path with numbers, while the checker reads all paths at once. A
variable is read only where every path has assigned it, so the checker must accept each
program. A task stands for some of the statements, which must not change what they do. slang
evaluates some calls as constants, with code that the checker does not use.
With --sim the programs also run in kirimasim, the clocked ones up to a failure.
"""
import argparse
import random
import re
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from loops import run as run_replay
from operators import Expressions, Node, value
from partial import simulate
from random_diff import check

SAFE, FAILED, REJECTED = 0, 1, 2


class Leave(Exception):
    def __init__(self, kind, result=None):
        super().__init__(kind)
        self.kind, self.result = kind, result


class Program:
    """The body of a block or a function. Each statement is a text and a Python function."""

    def __init__(self, rng, inputs, functions=(), prefix="v"):
        self.rng, self.functions, self.prefix = rng, functions, prefix
        self.widths = {name: (width, signed) for name, width, signed in inputs}
        self.ready = set(self.widths)
        self.fixed = set(self.widths)
        self.vectors = set(self.widths)
        self.count, self.loops, self.result = 0, 0, None
        self.writes = []
        # The text of each task, or nothing if the program is a function. A task passes the
        # variables that its statements use, but it can use some signals directly.
        self.tasks, self.direct = None, set()
        self.inside, self.returns, self.stored = False, [], set()
        self.nesting, self.head = 0, ""
        # In always_comb a task cannot read signals. The names of the inputs.
        self.hidden, self.apart = set(), False

    def expr(self, depth=2):
        signals = [(name, *self.widths[name]) for name in sorted(self.ready)]
        make = Expressions(self.rng, signals)
        node = make.expr(depth)
        functions = [one for one in self.functions if one[-1] or not self.apart]
        if functions and self.rng.random() < 0.25:
            name, arguments, (width, signed), run, _ = self.rng.choice(functions)
            parts = [make.expr(1) for _ in arguments]
            text = f"{name}({', '.join(part.text for part in parts)})"
            call = Node(text, width, signed, lambda env: run(
                [value(part.within(env, max(w, part.width), part.signed), w, False)
                 for part, (_, w, _) in zip(parts, arguments)], env))
            node = call if self.rng.random() < 0.5 else make.math(call, node)
        return node if len(node.text) < 160 else make.leaf()

    def assigned(self, node, width):
        return lambda env: value(node.within(env, max(width, node.width), node.signed), width,
                                 False)

    def declaration(self, name):
        width, signed = self.widths[name]
        return f"logic {'signed ' if signed else ''}[{width - 1}:0] {name}"

    def fresh(self):
        name = f"{self.prefix}{self.count}"
        self.count += 1
        self.widths[name] = self.rng.randint(1, 5), self.rng.random() < 0.4
        return name

    def store(self, name, node):
        fn = self.assigned(node, self.widths[name][0])

        def run(env):
            env[name] = fn(env)
        return run

    @staticmethod
    def join(items):
        def run(env):
            for _, fn in items:
                fn(env)
        return "begin " + " ".join(text for text, _ in items) + " end", run

    def alternatives(self, bodies):
        """Read several bodies from the same start. Return whether no path goes on."""
        start, results, live = set(self.ready), [], []
        for body in bodies:
            self.ready = set(start)
            item, ended = body()
            results.append(item)
            if not ended:
                live.append(self.ready)
        self.ready = set.intersection(*live) if live else start
        return results, not live

    def define(self, name, depth=2):
        """Give a variable a value on every path."""
        rng, r = self.rng, self.rng.random()
        width, _ = self.widths[name]
        self.stored.add(name)
        if depth and self.tasks is not None and rng.random() < 0.1:
            return self.call(lambda: (self.define(name, depth - 1), False))
        if depth and r < 0.2:
            c = self.expr()
            (yes, no), _ = self.alternatives([lambda: (self.define(name, depth - 1), False)] * 2)
            self.ready.add(name)
            return f"if ({c.text}) {yes[0]} else {no[0]}", lambda env: (
                yes if c.alone(env) else no)[1](env)
        if depth and r < 0.4:
            item = self.choose(lambda: (self.define(name, depth - 1), False))[0]
            self.ready.add(name)
            return item
        if r < 0.55:
            return self.ripple(name)
        node = self.expr()
        self.ready.add(name)
        return f"{name} = {node.text};", self.store(name, node)

    def ripple(self, name):
        """Assign bit by bit. The first index has no neighbor to read."""
        width, _ = self.widths[name]
        self.ready.discard(name)
        first, step = self.expr(1), self.expr(1)
        up = self.rng.random() < 0.5
        order = range(width) if up else range(width - 1, -1, -1)
        edge, near = (0, "i - 1") if up else (width - 1, "i + 1")
        head = (f"for (int i = 0; i < {width}; i++)" if up else
                f"for (int i = {width - 1}; i >= 0; i--)")
        self.ready.add(name)

        def run(env):
            env[name], last = 0, None
            for i in order:
                bit = (first.alone(env) if last is None else last ^ step.alone(env)) & 1
                env[name] |= bit << i
                last = bit
        # A part select needs a signal, so the expressions become one bit in a sum.
        one, two = (f"1'({node.text})" for node in (first, step))
        if self.rng.random() < 0.5:
            return (f"{head} if (i == {edge}) {name}[i] = {one}; "
                    f"else {name}[i] = {name}[{near}] ^ {two};", run)
        return f"{head} {name}[i] = i != {edge} ? {name}[{near}] ^ {two} : {one};", run

    def choose(self, body):
        """A case statement whose items cover every value, or with a default."""
        rng = self.rng
        width = rng.randint(1, 3)
        selector = self.expr()
        select = self.assigned(selector, width)
        values = list(range(1 << width))
        rng.shuffle(values)
        groups = []
        while values:
            groups.append([values.pop() for _ in range(rng.randint(1, 3)) if values])
        default = rng.random() < 0.5
        items, ended = self.alternatives([body] * len(groups))
        kind = rng.choice(["case", "case", "unique case", "casez"])
        lines = [f"{', '.join(f'''{width}'d{v}''' for v in group)}: {text}"
                 for group, (text, _) in zip(groups, items)]
        if default:
            lines[-1] = f"default: {items[-1][0]}"

        def run(env):
            chosen = select(env)
            next(fn for group, (_, fn) in zip(groups, items) if chosen in group)(env)
        return (f"{kind} ({width}'({selector.text})) {' '.join(lines)} endcase", run), ended

    def block(self, depth, count=2):
        """A block with statements and possibly a variable of its own."""
        items, own, ended = [], [], False
        if self.rng.random() < 0.5:
            node, name = self.expr(), self.fresh()
            items.append((f"automatic {self.declaration(name)} = {node.text};",
                          self.store(name, node)))
            self.ready.add(name)
            own.append(name)
        if self.rng.random() < 0.3:
            name = self.fresh()
            items.append((f"{self.declaration(name)};", lambda env: None))
            items.append(self.define(name))
            own.append(name)
            # Declarations come first.
            items.sort(key=lambda item: not item[0].startswith(("logic", "automatic")))
        for _ in range(self.rng.randint(1, count)):
            item, ended = self.statement(depth)
            items.append(item)
            if ended:
                break
        self.ready -= set(own)
        return self.join(items), ended

    def call(self, make):
        """Move statements to a task."""
        rng = self.rng
        before, known, number = set(self.ready), set(self.widths), len(self.tasks)
        self.tasks.append("")
        # A function cannot call a task.
        caller, head = self.head, rng.choice(["task", "function"])
        self.head = head = caller if caller == "function" else head
        apart, self.apart = self.apart, self.apart or bool(self.hidden) and head == "task"
        direct = self.direct - (self.hidden if self.apart else set())
        outer = self.loops, self.inside, self.returns, self.stored
        self.loops, self.inside, self.returns, self.stored = 0, True, [], set()
        (text, fn), ended = make()
        self.head, self.apart = caller, apart
        ends = self.returns + ([] if ended else [self.ready])
        self.ready = set.intersection(*ends) & known
        assigned = self.stored & known
        self.loops, self.inside, self.returns, self.stored = outer
        self.stored = self.stored | assigned
        # Loops inside have their own variables.
        used = {name for name in re.findall(r"\b[a-z]+\d*\b", text) if name in known and not (
            name[0] == "i" and int(name[1:]) >= self.nesting)} - direct
        used = sorted(used)
        rng.shuffle(used)
        kinds = {name: "input" if name not in assigned else "inout" if name in before else "output"
                 for name in used}
        formals = ", ".join(f"{kinds[name]} " + (f"int {name}" if name[0] == "i" else
                                                 self.declaration(name)) for name in used)
        void = " void" if head == "function" else ""
        self.tasks[number] = (f"{head} {'' if self.static and rng.random() < 0.3 else 'automatic'}"
                              f"{void} t{number}({formals}); {text} end{head}")

        def run(env):
            try:
                fn(env)
            except Leave as leave:
                if leave.kind != "task":
                    raise
        return f"t{number}({', '.join(used)});", run

    def leave(self):
        kinds = (["break", "continue"] if self.loops else []) + ["return"] * bool(self.result)
        kinds += ["task"] * self.inside
        kind = self.rng.choice(kinds)
        if kind == "task":
            self.returns.append(set(self.ready))

            def finish(env):
                raise Leave("task")
            return "return;", finish
        if kind != "return":
            def jump(env):
                raise Leave(kind)
            return f"{kind};", jump
        node = self.expr()
        fn = self.assigned(node, self.result)

        def back(env):
            raise Leave("return", fn(env))
        return f"return {node.text};", back

    def statement(self, depth):
        rng, r = self.rng, self.rng.random()
        if (self.loops or self.result or self.inside) and r < 0.12:
            return self.leave(), True
        if depth and self.tasks is not None and rng.random() < 0.15:
            return self.call(lambda: self.block(depth - 1, 3)), False
        if depth and r < 0.35:
            c = self.expr()
            if rng.random() < 0.4:
                start = set(self.ready)
                (text, fn), _ = self.block(depth - 1)
                self.ready = start
                return (f"if ({c.text}) {text}",
                        lambda env: fn(env) if c.alone(env) else None), False
            (yes, no), ended = self.alternatives([lambda: self.block(depth - 1)] * 2)
            return (f"if ({c.text}) {yes[0]} else {no[0]}",
                    lambda env: (yes if c.alone(env) else no)[1](env)), ended
        if depth and r < 0.5:
            return self.choose(lambda: self.block(depth - 1, 1))
        if depth and r < 0.68:
            return self.loop(depth), False
        targets = sorted(self.ready - self.fixed)
        if self.writes and (r < 0.8 or not targets):
            return self.write(), False
        if not targets:
            return (";", lambda env: None), False
        name = rng.choice(targets)
        self.stored.add(name)
        width, _ = self.widths[name]
        node = self.expr()
        if rng.random() < 0.3:
            op = rng.choice(["+", "-", "^", "|"])
            whole = Expressions(rng, [(name, *self.widths[name])])
            total = whole.math(whole.leaf(), node)
            while total.text != f"({name} {op} {node.text})":
                total = whole.math(Node(name, *self.widths[name], lambda env: env[name]), node)
            return (f"{name} {op}= {node.text};", self.store(name, total)), False
        if rng.random() < 0.3:
            at = rng.randrange(width)

            def bit(env):
                env[name] = env[name] & ~(1 << at) | (node.alone(env) & 1) << at
            return (f"{name}[{at}] = 1'({node.text});", bit), False
        return (f"{name} = {node.text};", self.store(name, node)), False

    def loop(self, depth):
        rng, name, goes = self.rng, f"i{self.nesting}", None
        start = set(self.ready)
        first, count, step = rng.randrange(3), rng.randint(1, 4), rng.choice([1, 1, 2])
        kind = rng.choice(["for", "for", "repeat", "foreach"])
        if kind == "repeat":
            first, step = 0, 1
            head = f"repeat ({count})"
        elif kind == "foreach":
            # The loop follows the declared range, here of an input or of a register.
            signal = rng.choice(sorted(self.vectors))
            first, count, step = self.widths[signal][0] - 1, self.widths[signal][0], -1
            head = f"foreach ({signal}[{name}])"
        else:
            more = f"{name} < {first + count * step}"
            if rng.random() < 0.4:
                # What earlier passes left behind can end the loop as well.
                goes = self.expr()
                sides = [more, f"({goes.text})"]
                rng.shuffle(sides)
                more = " && ".join(sides)
            head = f"for (int {name} = {first}; {more}; {name} += {step})"
        if kind != "repeat":
            self.widths[name] = 32, True
            self.ready.add(name)
            self.fixed.add(name)
        self.loops += 1
        self.nesting += 1
        (text, body), _ = self.block(depth - 1, 3)
        self.loops -= 1
        self.nesting -= 1
        self.fixed.discard(name)
        self.ready = start

        def run(env):
            for i in range(first, first + count * step, step):
                env[name] = i
                if goes and not goes.alone(env):
                    break
                try:
                    body(env)
                except Leave as leave:
                    if leave.kind == "break":
                        break
                    if leave.kind != "continue":
                        raise
        return f"{head} {text}", run

    def write(self):
        """Assign a register or one bit of it. The last assignment wins."""
        name = self.rng.choice(self.writes)
        width, _ = self.widths[name]
        node = self.expr()
        if self.rng.random() < 0.5:
            fn = self.assigned(node, width)

            def whole(env):
                env["next"][name] = fn(env)
            return f"{name} <= {node.text};", whole
        at = self.rng.randrange(width)

        def bit(env):
            env["next"][name] = env["next"][name] & ~(1 << at) | (node.alone(env) & 1) << at
        return f"{name}[{at}] <= 1'({node.text});", bit


def function(rng, name, others, static, signals):
    arguments = [(f"a{i}", rng.randint(1, 4), rng.random() < 0.4)
                 for i in range(rng.randint(1, 2))]
    result = rng.randint(1, 5), rng.random() < 0.4
    body = Program(rng, arguments + signals, others, "t")
    body.result = result[0]
    items, ended = [], False
    for _ in range(rng.randint(0, 2)):
        local = body.fresh()
        items.append((f"{body.declaration(local)};", lambda env: None))
        items.append(body.define(local))
    items.sort(key=lambda item: not item[0].startswith("logic"))
    for _ in range(rng.randint(1, 3)):
        item, ended = body.statement(2)
        items.append(item)
        if ended:
            break
    if not ended:
        node = body.expr()
        fn = body.assigned(node, result[0])

        def last(env):
            raise Leave("return", fn(env))
        named = rng.random() < 0.4
        items.append((f"{name} = {node.text};" if named else f"return {node.text};", last))
    signs = {True: "signed ", False: ""}
    ports = ", ".join(f"input logic {signs[s]}[{w - 1}:0] {n}" for n, w, s in arguments)
    text = (f"function {'' if static else 'automatic '}logic {signs[result[1]]}"
            f"[{result[0] - 1}:0] {name}({ports}); {' '.join(t for t, _ in items)} endfunction")

    def run(values, outer):
        env = outer | dict(zip((n for n, _, _ in arguments), values))
        try:
            for _, fn in items:
                fn(env)
        except Leave as leave:
            return leave.result
        raise AssertionError(name)
    pure = not signals and all(other[-1] for other in others)
    return (name, arguments, result, run, pure), text


INPUTS = [("x", 3, False), ("y", 2, False)]


def generated(exe, rng, clocked, sim):
    inputs = [(name, width, rng.random() < 0.5) for name, width, _ in INPUTS]
    functions, texts = [], []
    registers = [(f"q{i}", rng.randint(1, 5), rng.random() < 0.4)
                 for i in range(2)] if clocked else []
    for i in range(rng.randint(0, 2)):
        # A function can read signals here. kirimasim takes a static variable for a second
        # driver if always_comb calls it.
        signals = rng.sample(inputs + registers, 1) if rng.random() < 0.3 else []
        one, text = function(rng, f"f{i}", list(functions), not sim and rng.random() < 0.5,
                             signals)
        functions.append(one)
        texts.append(text)
    constants = []
    for name, arguments, (width, _), run, pure in functions:
        for _ in range(3 * pure):
            numbers = [rng.randrange(1 << w) for _, w, _ in arguments]
            call = ", ".join(f"{w}'d{v}" for v, (_, w, _) in zip(numbers, arguments))
            texts.append(f"localparam logic [{width - 1}:0] K{len(constants)} = {name}({call});")
            constants.append(f"K{len(constants)} == {width}'d{run(numbers, {})}")
    body = Program(rng, inputs + registers, functions)
    body.tasks, body.static = [], not sim
    body.writes = [name for name, _, _ in registers]
    outputs = body.writes or ["r0", "r1"]
    # A clocked process cannot assign a register through an argument.
    body.direct = set(body.writes) | {name for name in ("x", "y", "r0", "r1")
                                      if rng.random() < 0.5}
    items = []
    if not clocked:
        body.hidden = {"x", "y"}
    if clocked:
        first = {name: rng.randrange(1 << width) for name, width, _ in registers}
        lines = [f"{body.declaration(name)} = {first[name]};" for name in outputs]
    else:
        for name in outputs:
            body.widths[name] = rng.randint(1, 6), rng.random() < 0.4
        lines = [f"{body.declaration(name)};" for name in outputs]
        items = [body.define(name) for name in outputs]
    for _ in range(rng.randint(1, 3)):
        items.append(body.block(3)[0])
    if clocked:
        items += [body.write() for _ in range(0 if rng.random() < 0.7 else 1)]
        # Every bit needs a driver, also if the statements above left some out.
        items = [(f"{name} <= {name};", lambda env: None) for name in outputs] + items
    text, run = body.join(items)
    table = {}
    for x in range(8):
        for y in range(4):
            env = {"x": x, "y": y}
            if clocked:
                env |= first | {"next": dict(first)}
            run(env)
            values = env["next"] if clocked else env
            total = 0
            for name in outputs:
                total = total << body.widths[name][0] | values[name]
            table[x, y] = total
    size = sum(body.widths[name][0] for name in outputs)
    ports = ", ".join(f"input logic {'signed ' if s else ''}[{w - 1}:0] {n}"
                      for n, w, s in inputs)
    process = "always_ff @(posedge clk)" if clocked else "always_comb"
    source = "\n  ".join([f"module m(input logic clk, {ports}, output logic [{size - 1}:0] all);",
                          *lines, *texts, *body.tasks, f"{process} {text}",
                          f"assign all = {{{', '.join(outputs)}}};"])
    start = ""
    if clocked:
        start = " && ".join(f"{{{n}}} == {body.widths[n][0]}'d{first[n]}" for n in outputs) + " && "
    arrow = "|=>" if clocked else "|->"
    checks = [f"  p{x}_{y}: assert property (@(posedge clk) {start}{{x}} == 3'd{x} && {{y}} == "
              f"2'd{y} {arrow} all == {size}'d{total});" for (x, y), total in table.items()]
    checks.append(f"  constant: assert property (@(posedge clk) {' && '.join(constants) or 1});")
    (x, y), total = rng.choice(list(table.items()))
    checks.append(f"  bad: assert property (@(posedge clk) {start}{{x}} == 3'd{x} && {{y}} == "
                  f"2'd{y} {arrow} all == {size}'d{total ^ 1 << rng.randrange(size)});")
    try:
        report = test(exe, "\n".join([source, *checks, "endmodule"]), FAILED)
    except RuntimeError as e:
        # A few designs call functions with nested loops very often.
        check("loops need more than 65536 iterations" in str(e), e)
        return generated(exe, rng, clocked, sim)
    status = {p["id"]: p["status"] for p in report["properties"]}
    wrong = [name for name, state in status.items() if (state == "FAILED") != (name == "bad")]
    check(not wrong and len(status) == 34, (source, wrong))
    if sim and clocked:
        # The failure starts from the initial values, so the simulator must reproduce it.
        run_replay(exe, "\n".join([source, checks[-1], "endmodule"]), sim, "bad", 1)
    elif sim:
        simulate(sim, rng, source, size, table)
    words = ("break;", "continue;", "return ", "automatic logic", "f0(", "f1(", "repeat (",
             "foreach (")
    words += (" t0(", "return;", "inout ", "output ", "function automatic void ")
    whole = [text, *texts, *body.tasks]
    return {word: any(word in one for one in whole) for word in words}


PORTS = "input logic clk, input logic [3:0] a, b, input logic en"


def safe(exe, body, claim="", expected=SAFE):
    claim = f"p: assert property (@(posedge clk) {claim});" if claim else ""
    return test(exe, f"module m({PORTS}); {body} {claim} endmodule", expected)


def directed(exe):
    # A priority encoder with break, with continue and with return.
    first = "y == (a[0] ? 0 : a[1] ? 1 : a[2] ? 2 : a[3] ? 3 : 4)"
    safe(exe, "logic [2:0] y; always_comb begin y = 4; for (int i = 0; i < 4; i++) if (a[i]) "
              "begin y = 3'(i); break; end end", first)
    safe(exe, "logic [2:0] y; always_comb begin y = 4; for (int i = 3; i >= 0; i--) begin "
              "if (!a[i]) continue; y = 3'(i); end end", first)
    safe(exe, "function logic [2:0] f(input logic [3:0] v); for (int i = 0; i < 4; i++) "
              "if (v[i]) return 3'(i); return 4; endfunction wire [2:0] y = f(a);", first)
    # The data ends the loop, before a pass or behind a return. What follows sees every path.
    for more in ("i < 4 && !a[i]", "!(a >> i & 1) && i < 4"):
        safe(exe, f"logic [2:0] y; always_comb begin y = 0; for (int i = 0; {more}; i++) "
                  "y = 3'(i + 1); end", first)
        safe(exe, f"function logic [2:0] f(input logic [3:0] v); f = 0; for (int i = 0; "
                  f"{more.replace('a', 'v')}; i++) if (i == 3) return 4; else f = 3'(i + 1); "
                  "endfunction wire [2:0] y = f(a);", first)
    # A signal is the bound, so its width decides how many passes there are at most.
    for more, passes in (("i <= a[1:0]", "a[1:0] + 1"), ("!(a[1:0] < i)", "a[1:0] + 1"),
                         ("i < a[1:0]", "a[1:0]"), ("a[1:0] >= i", "a[1:0] + 1"),
                         ("!(i >= a[1:0])", "a[1:0]"), ("a[1:0] > i && en", "en ? a[1:0] : 0"),
                         ("!(i > a[1:0] || !en)", "en ? a[1:0] + 1 : 0"),
                         ("i <= $signed(b[1:0])", "b[1] ? 0 : b[0] + 1")):
        safe(exe, f"logic [2:0] y; always_comb begin y = 0; for (int i = 0; {more}; i++) y++; end",
             f"y == ({passes})")
        safe(exe, f"logic [2:0] y; always_comb begin y = 0; for (int i = 0; {more}; i++) y++; end",
             f"y != 3'({passes}) || !en", 1)
    # Only slang evaluates this call. The digits are still a pattern.
    safe(exe, "function logic f(input logic [1:0] v); case (v) inside 2'b1x: return 1; default: "
              "return 0; endcase endfunction localparam K = f(2) && !f(1); wire y = K;", "y == 1")
    # Several items go on after one has returned, and a loop returns before what follows it.
    safe(exe, "function logic [3:0] f(input logic [3:0] v); logic [3:0] t; t = 0; case (v[1:0]) "
              "0: return 9; 1: t = 1; 2: t = 2; default: t = 3; endcase for (int i = 0; i < 2; "
              "i++) if (v[i + 2]) return t + 4; if (t == 3) return 0; return t; endfunction "
              "wire [3:0] y = f(a);",
         "y == (a[1:0] == 0 ? 9 : a[3:2] != 0 ? a[1:0] + 4'd4 : a[1:0] == 3 ? 0 : a[1:0])")
    # A break of the outer loop next to one of the inner loop.
    safe(exe, "logic [2:0] n; always_comb begin n = 0; for (int i = 0; i < 4; i++) begin if (a[i]) "
              "break; for (int j = 0; j < 2; j++) if (b[j]) break; else n++; if (n > 3) break; "
              "end end", "n == (b[0] ? 0 : a[0] ? 0 : a[1] ? (b[1] ? 1 : 2) : b[1] ? "
              "(a[2] ? 2 : a[3] ? 3 : 4) : 4)")
    # A break leaves the inner loop only.
    safe(exe, "logic [3:0] n; always_comb begin n = 0; for (int i = 0; i < 3; i++) for (int j = 0; "
              "j < 4; j++) begin if (j > i) break; if (a[j]) continue; n++; end end",
         "n == 3 * 4'(!a[0]) + 2 * 4'(!a[1]) + 4'(!a[2])")
    # Every item of an enumeration or every value makes a default unnecessary.
    safe(exe, "typedef enum logic [1:0] {A, B, C, D} t; logic y; always_comb case (t'(a[1:0])) "
              "A: y = 1; C, D: y = b[0]; B: y = en; endcase",
         "y == (a[1] ? b[0] : a[0] ? en : 1)")
    safe(exe, "logic y; always_comb casez (a) 4'b1???: y = 1; 4'b01??: y = 0; 4'b00?1: y = 1; "
              "4'b00?0: y = en; endcase", "y == (a[3] || a[3:2] == 0 && (a[0] || en))")
    safe(exe, "logic y; always_comb case (a) inside [0:7]: y = 1; [4'd8:$]: y = 0; endcase",
         "y == !a[3]")
    safe(exe, "logic y; logic signed [1:0] s; assign s = a[1:0]; always_comb case (s) -2: y = 1; "
              "-1: y = 0; 0: y = 1; 1: y = en; endcase", "y == (a[0] ? !a[1] && en : 1)")
    # Loop variables decide which index is read or written.
    safe(exe, "localparam N = 4; logic [N-1:0] y; always_comb begin y = 0; for (int i = 0; i < 8; "
              "i++) if (i < N) y[i] = a[N - 1 - i]; end", "y == {a[0], a[1], a[2], a[3]}")
    safe(exe, "logic [3:0] y; always_comb for (int i = 0; i < 4; i++) case (i) 0: y[i] = en; "
              "3: y[i] = 0; default: y[i] = y[i-1] & a[i]; endcase",
         "y == {1'b0, en & a[1] & a[2], en & a[1], en}")
    # Nested and repeated calls, names that hide a signal, functions of a package and a child.
    safe(exe, "function logic [3:0] inc(input logic [3:0] a); logic [3:0] b; b = a; inc = b + 1; "
              "endfunction wire [3:0] y = inc(inc(a)) + inc(b);", "y == 4'(a + b + 3)")
    test(exe, "package p; localparam K = 3; function automatic logic [3:0] f(input logic [3:0] v, "
              "input logic up = 1); return up ? v + K : v - K; endfunction endpackage "
              "module u(input logic [3:0] d, output logic [3:0] q); import p::*; "
              "always_comb begin automatic logic [3:0] t = f(d); q = f(t, 0); end endmodule "
              f"module m({PORTS}); logic [3:0] q; u u(.d(a), .q); "
              "p: assert property (@(posedge clk) q == a && p::f(a) == a + 4'd3); endmodule", SAFE)
    # Constants from functions, also with patterns inside.
    safe(exe, "function int f(input logic [3:0] v); casex (v) 4'b1x0?: return 5; default: "
              "return 2; endcase endfunction localparam N = f(4'd9); logic [N-1:0] y; "
              "assign y = '1;", "$bits(y) == 5 && f(4'd8) == 5 && f(a) == (a[3] && !a[1] ? 5 : 2)")
    # A loop variable of a function that is declared outside the loop.
    safe(exe, "function [2:0] ones; input [3:0] v; integer i; begin ones = 0; for (i = 0; i < 4; "
              "i = i + 1) ones = ones + v[i]; end endfunction wire [2:0] y = ones(a);",
         "y == $countones(a)")
    # Two variables with one name, and a block inside a loop that starts anew each time.
    safe(exe, "logic [3:0] y; always_comb begin y = 0; for (int i = 0; i < 4; i++) begin "
              "logic t; t = a[i]; if (en) begin logic t; t = b[i]; y[i] = t; end else y[i] = t; "
              "end end", "y == (en ? b : a)")
    # Functions in assertions, assumptions, conditions and sampled values.
    safe(exe, "function logic odd(input logic [3:0] v); return ^v; endfunction logic [3:0] q = 0; "
              "always_ff @(posedge clk) q <= a; "
              "c: assert property (@(posedge clk) disable iff (odd({3'b0, en})) 1 |=> "
              "odd(q) == $past(odd(a)));", "!odd(q) || q != 0")


def tasks(exe):
    copy = "logic [3:0] y; "
    # What a void function reads starts always_comb again, so it needs no arguments.
    safe(exe, copy + "function void set(); y = a ^ b; endfunction always_comb set();",
         "y == (a ^ b)")
    # A task can read what its block has assigned before.
    safe(exe, copy + "task inc; y = y + 1; endtask always_comb begin y = a; inc(); inc(); end",
         "y == a + 4'd2")
    # So can a function, also in always @*, which does not wait for y.
    for block in ("always_comb", "always @*"):
        safe(exe, copy + "function logic [3:0] next(); return y + 1; endfunction "
             f"{block} begin y = a; y = next(); end", "y == a + 4'd1")
    # Outputs go back at the end, also after a return, and each gets the type of its target.
    safe(exe, copy + "logic c; task automatic add(input logic [3:0] v, w, output logic [4:0] s); "
         "s = v + w; if (v == 3) return; s = s + 1; endtask always_comb add(a, b, {c, y});",
         "{c, y} == 5'(a) + 5'(b) + 5'(a != 3)")
    safe(exe, "logic signed [3:0] y; logic [1:0] z; task t(input logic [3:0] v, output logic "
              "signed [1:0] s, output logic [3:0] u); s = v[1:0]; u = v; endtask "
              "always_comb t(a, y, z);", "y == 4'($signed(a[1:0])) && z == a[1:0]")
    # The body sees the value from before the call in the variable, not in the argument.
    safe(exe, copy + "function void f(inout logic [3:0] v); v = v + 1; y = y + v; v = v + y; "
         "endfunction always_comb begin y = a; f(y); end", "y == 4'(a + 1 + a + a + 1)")
    safe(exe, "logic signed [1:0] y; task automatic sign(inout logic signed [3:0] v); "
              "v = v < 0 ? 1 : 0; endtask always_comb begin y = a[1:0]; sign(y); end", "y == a[1]")
    # A path that returned before another call keeps its values.
    safe(exe, copy + "function automatic void inc(inout logic [3:0] v); v = v + 1; endfunction "
         "function automatic void f(inout logic [3:0] v); if (en) begin v = 7; return; end inc(v); "
         "if (v == 3) return; inc(v); endfunction always_comb begin y = a; f(y); end",
         "y == (en ? 7 : a == 2 ? 3 : 4'(a + 2))")
    safe(exe, copy + "typedef struct packed {logic [1:0] h, l;} s_t; s_t s; task two(output logic "
         "[1:0] v, w); v = 2; w = 1; endtask always_comb begin two(s.h, s.l); y = s; end", "y == 9")
    safe(exe, copy + "task automatic pick(input logic i, input logic [3:0] v, w, output logic "
         "[3:0] u); logic [3:0] t [2]; t[0] = v; t[1] = w; t[i][0] = 0; u = t[i]; endtask "
         "always_comb pick(en, a, b, y);", "y == (en ? b & ~4'd1 : a & ~4'd1)")
    safe(exe, "logic [3:0] m [2], n [2]; task automatic swap(input logic [3:0] v [2], output "
              "logic [3:0] w [2]); w = '{v[1], v[0]}; endtask always_comb begin m = '{a, b}; "
              "swap(m, n); end", "n[0] == b && n[1] == a")
    # Known arguments decide indices, branches and loops, and each call has its own.
    safe(exe, copy + "function void set(input int i, input logic v); y[i] = v; endfunction "
         "always_comb for (int i = 0; i < 4; i++) set(3 - i, a[i]);",
         "y == {a[0], a[1], a[2], a[3]}")
    safe(exe, copy + "function void half(input logic hi, input logic [1:0] v); if (hi) y[3:2] = v; "
         "else y[1:0] = v; endfunction always_comb begin half(0, a[1:0]); half(1, b[1:0]); end",
         "y == {b[1:0], a[1:0]}")
    safe(exe, "function logic [2:0] ones(input logic [3:0] v, input int n); ones = 0; "
              "for (int i = 0; i < n; i++) ones += v[i]; endfunction wire [2:0] y = ones(a, 3), "
              "z = ones(a, 4);", "y == $countones(a[2:0]) && z == $countones(a)")
    safe(exe, "function logic [3:0] f(input logic [3:0] n); if (n > 4'd7) n = n - 8; return n; "
              "endfunction wire [3:0] y = f(-4'sd1);", "y == 7")
    safe(exe, "function logic [3:0] f(input logic [3:0] n); if (n > 4'd7) n--; return n; "
              "endfunction wire [3:0] y = f(9);", "y == 8")
    # A call without a use of its value does nothing.
    safe(exe, copy + "function logic odd(input logic [3:0] v); return ^v; endfunction "
         "always_comb begin y = a; void'(odd(b)); end", "y == a")
    # Registers get the values from before the edge, also from a task that reads them.
    safe(exe, "logic [3:0] q = 0; task automatic step(input logic [3:0] by, output logic zero); "
              "zero = q == 0; if (by == 0) return; q <= q + by; endtask logic z = 1; "
              "always_ff @(posedge clk) begin logic t; if (en) step(a, t); else begin step(1, t); "
              "if (b == 3) q <= 0; end z <= t; end s: assert property (@(posedge clk) 1 |=> "
              "q == ($past(en) ? 4'($past(q) + $past(a)) : $past(b == 3) ? 4'd0 : "
              "4'($past(q) + 1)) && z == ($past(q) == 0));")
    # Reset values from a task, and a memory that a task writes and a function reads.
    safe(exe, "logic [3:0] q; task init; q <= 5; endtask task load(input logic [3:0] v); "
              "q <= v; endtask always_ff @(posedge clk or posedge en) if (en) init(); "
              "else load(a); s: assert property (@(posedge clk) disable iff (en) 1 |=> "
              "q == $past(a)); r: assert property (@(posedge clk) en |-> q == 5);")
    safe(exe, "logic [3:0] mem [4], y; task put(input logic [1:0] i, input logic [3:0] v); "
              "mem[i] <= v; endtask function logic [3:0] get(input logic [1:0] i); return mem[i]; "
              "endfunction always_comb y = get(b[1:0]); always_ff @(posedge clk) if (en) "
              "put(a[1:0], b); s: assert property (@(posedge clk) y == mem[b[1:0]]); "
              "w: assert property (@(posedge clk) en |=> mem[$past(a[1:0])] == $past(b));")
    safe(exe, "logic [3:0] q, r; task init(output logic [3:0] v, input logic [3:0] w); v = w; "
              "endtask initial begin init(q, 3); init(r, 4); end always @(posedge clk) begin "
              "q <= q; r <= r; end", "q == 3 && r == 4")
    # Tasks of a package, of a child and of an interface.
    test(exe, "package p; task automatic inc(input logic [3:0] v, output logic [3:0] w); "
              "w = v + 1; endtask endpackage interface bus(input logic clk); logic [3:0] d; "
              "logic v; task put(input logic [3:0] x); d <= x; v <= 1; endtask function automatic "
              "logic full(); return v; endfunction modport out(import put); "
              "modport in(import full); endinterface module u(input logic clk, bus.out o, "
              "input logic [3:0] d, input logic en); logic [3:0] q; task keep(input logic [3:0] "
              "v); q <= v; endtask always_ff @(posedge clk) if (en) o.put(d); endmodule "
              "module r(bus.in i, output logic full); "
              f"always_comb full = i.full(); endmodule module m({PORTS}); logic [3:0] y; logic f; "
              "bus i[2](clk); u u(clk, i[0], a, en); r r(i[0], f); always_comb p::inc(a, y); "
              "always_ff @(posedge clk) begin u.keep(b); i[1].put(a); end "
              "p: assert property (@(posedge clk) y == a + 4'd1 && f == i[0].v); "
              "s: assert property (@(posedge clk) 1 |=> u.q == $past(b) && i[1].d == $past(a)); "
              "e: assert property (@(posedge clk) en |=> i[0].d == $past(a) && f); endmodule", SAFE)


def clocked(exe):
    safe(exe, "logic [3:0] q = 0; ; always_ff @(posedge clk) begin ; case (a) 1: q <= b; "
              "default: ; endcase end s: assert property (@(posedge clk) a != 1 |=> "
              "q == $past(q));")
    # A variable of the block holds a value of this edge, a register the one before.
    safe(exe, "logic [3:0] q = 0, r = 0; always_ff @(posedge clk) begin logic [3:0] t; t = q + 1; "
              "if (en) t = t + 1; q <= t; r <= q; t = 0; end "
              "s: assert property (@(posedge clk) 1 |=> q == r + 4'd1 + $past(en));")
    # A break guards the assignments after it, in this iteration and in later ones.
    safe(exe, "logic [3:0] q = 0; always_ff @(posedge clk) for (int i = 0; i < 4; i++) begin "
              "if (a[i]) break; q[i] <= en; end "
              "s: assert property (@(posedge clk) 1 |=> q[0] == ($past(a[0]) ? $past(q[0]) : "
              "$past(en)) && q[2] == ($past(a[2:0] != 0) ? $past(q[2]) : $past(en)));")
    safe(exe, "logic [3:0] q = 0; always_ff @(posedge clk) for (int i = 0; i < 4; i++) begin "
              "if (en) begin if (a[i]) break; end q[i] <= 1; end "
              "s: assert property (@(posedge clk) 1 |=> q[1] == ($past(q[1]) || !$past(en) || "
              "$past(a[1:0]) == 0));")
    # A constant condition without a loop variable leaves the register a driver.
    safe(exe, "localparam W = 0; logic [3:0] q = 5; always_ff @(posedge clk) for (int i = 0; "
              "i < 4; i++) if (W != 0) q[i] <= a[i];", "q == 5")
    # A shift register as a loop, in two forms.
    for body in ("if (i == 0) q[i] <= en; else q[i] <= q[i-1];",
                 "q[i] <= i == 0 ? en : q[i-1];"):
        safe(exe, f"logic [3:0] q = 0; always_ff @(posedge clk) for (int i = 0; i < 4; i++) {body} "
                  "s: assert property (@(posedge clk) 1 |=> q == {$past(q[2:0]), $past(en)});")
    # Immediate checks see the variables and the paths that are left.
    body = ("logic [3:0] q = 0; always_ff @(posedge clk) begin logic [3:0] t; t = q ^ a; q <= t; "
            "for (int i = 0; i < 4; i++) begin if (t[i]) break; if (i == 3) {} end end")
    safe(exe, body.format("s: assert (t == 0 && q == a);"))
    report = safe(exe, body.format("s: assert (q != 9);"), expected=FAILED)
    check([p["status"] for p in report["properties"]] == ["FAILED"], report)
    report = safe(exe, body.format("s: cover (t == 0 && q == 5);"), expected=SAFE)
    check([(p["status"], p["sample"]) for p in report["properties"]] == [("COVERED", 1)], report)
    # A variable next to an asynchronous reset, which must stay a single if.
    safe(exe, "logic [3:0] q; always_ff @(posedge clk or posedge en) if (en) q <= 0; else begin "
              "automatic logic [3:0] t = q | a; q <= t & ~4'd8; end "
              "s: assert property (@(posedge clk) disable iff (en) 1 |=> !q[3]);")
    # A register keeps its value on a path that assigns only a variable.
    safe(exe, "logic [3:0] q = 0; always_ff @(posedge clk) begin logic t; t = 0; if (a == 3) "
              "t = 1; if (t) q <= q + 1; end "
              "s: assert property (@(posedge clk) 1 |=> q == $past(q) + 4'($past(a == 3)));")
    proof = f"""module m({PORTS});
      function automatic logic [2:0] next(input logic [2:0] v);
        if (v == 5) return 0;
        return v + 1;
      endfunction
      logic [2:0] q = 0;
      task go(input logic [2:0] v); if (en) q <= v; endtask
      always_ff @(posedge clk) begin logic [2:0] t; t = next(q); go(t); end
      s: assert property (@(posedge clk) q != 7);
    endmodule"""
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "m.sv"
        source.write_text(proof)
        for mode in (["--k-induct", "s", "m", "2"], ["--find-invariant", "s", "m"]):
            r = subprocess.run([exe, *mode, source, Path(tmp) / mode[0]], capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == 0, (mode, r))


def rejected(exe):
    def fails(body, message):
        source = (f"module m({PORTS}); logic [3:0] y; {body} "
                  "p: assert property (@(posedge clk) a == a); endmodule")
        test(exe, source, REJECTED, message=message)

    # A variable that some path leaves without a value.
    early = "read before blocking assignment: t"
    fails("always_comb begin logic t; y = t; end", early)
    fails("always_comb begin logic t; if (en) t = 1; y = t; end", early)
    fails("always_ff @(posedge clk) begin logic t; if (en) t = 1; y <= t; end", early)
    fails("always_comb begin y = 0; for (int i = 0; i < 2; i++) begin logic t; if (i == 1) y = t; "
          "t = 1; end end", early)
    fails("always_comb begin logic t; for (int i = 0; i < 2; i++) begin if (a[i]) break; t = 1; "
          "end y = t; end", early)
    fails("always_comb begin integer i; for (i = 0; i < 2; i++) y[i] = 0; y = i; end",
          "read before blocking assignment: i")
    fails("always_comb begin integer i; i = 7; for (i = 0; i < 4; i++) y[i] = 0; y = i; end",
          "read before blocking assignment: i")
    fails("always_comb begin static logic t = 0; y = t; t = 1; end",
          "expected an automatic variable with an initializer")
    fails("always_comb begin logic t [2]; t[0] = 1; y = t[1]; end",
          "read before blocking assignment: t")
    # Outputs of the block still need a value on every path.
    fails("typedef enum logic [1:0] {A, B, C} t; always_comb case (t'(a[1:0])) A: y = 1; B: y = 2; "
          "C: y = 3; endcase", "incomplete combinational assignment to y")
    fails("always_comb casez (a) 4'b1???: y = 1; 4'b0??1: y = 0; endcase",
          "incomplete combinational assignment to y")
    fails("always_comb case ({a, b, a}) 0: y = 1; 1: y = 0; endcase",
          "incomplete combinational assignment to y")
    fails("always_comb case (1'b1) a[0]: y = 1; !a[0]: y = 0; endcase",
          "incomplete combinational assignment to y")
    fails("always_comb for (int i = 0; i < 4; i++) begin if (a[i]) break; y[i] = 1; end",
          "incomplete combinational assignment to y")
    # Registers and variables need different assignments.
    fails("always_ff @(posedge clk) y = a;", "expected nonblocking assignment")
    fails("always_ff @(posedge clk) begin logic t; {t, y} = a; y <= t; end",
          "expected nonblocking assignment")
    fails("always_ff @(posedge clk) begin logic t; t <= en; y <= t; end",
          "expected a blocking assignment without delay")
    fails("always_ff @(posedge clk) begin logic t; if ($past(en)) t = 1; else t = 0; y <= t; end",
          "sampled functions cannot control an assignment")
    fails("always_ff @(posedge clk) begin logic t; t = $past(en); y <= t; end",
          "sampled functions are only supported in assertions")
    fails("logic v = 0; always_ff @(posedge clk) begin logic t; t = en; v <= 1; y <= t; if (v) "
          "s: assert ($past(t) == t); end",
          "sampled functions cannot read a variable of a block: t")
    # The bounds of a loop stay constant, and its variable is not assigned.
    fails("always_comb begin y = 0; for (int i = 0; i < 4; i++) begin y[i] = 1; i = i + 1; end end",
          "expected a signal in the top module or its instances: i")
    fails("always_comb begin integer i; y = 0; for (i = 0; i < 4; i++) begin y[i] = 1; i = 4; "
          "end end", "invalid combinational assignment target")
    # Without a bound that the checker sees, the loop never ends.
    fails("always_comb begin int n; n = {8{a}}; y = 0; for (int i = 0; i < n; i++) y++; end",
          "loops need more than 65536 iterations")
    fails("always_comb begin y = 0; for (int i = 0; i < a; i++) y[i] = 1; end",
          "selection outside declared range")
    fails("always_comb begin y = 0; for (int i = 0; y < 3; ) y++; end", "")
    fails("always_comb begin y = 0; while (y < 3) y++; end", "unsupported combinational statement")
    # A selection outside the range is skipped only if the loop variable rules it out.
    fails("always_comb begin y = 0; for (int i = 0; i < 8; i++) if (i < 5) y[i] = 1; end",
          "selection outside declared range")
    fails("always_comb begin y = 0; for (int i = 0; i < 8; i++) if (i < a) y[i] = 1; end",
          "selection outside declared range")

    def function(body, use="assign y = f(a);", head="input logic [3:0] v"):
        return f"function logic [3:0] f({head}); {body} endfunction {use}"
    fails(function("return v + b;"),
          "a function may use only its arguments and its own variables: b")
    fails(function("y = v; return v;", "assign y = 0; wire [3:0] z = f(a);"),
          "a function may use only its arguments and its own variables: y")
    fails(function("if (v == 0) return 0; return f(v - 1) + 1;"), "recursive function: f")
    fails(function("if (v == 0) return 0;"), "a path of the function gives no value: f")
    fails(function("f[1:0] = v[1:0];"), "a path of the function gives no value: f")
    fails(function("logic t; return t;"), early)
    fails(function("w = v; return v;", "always_comb begin logic [3:0] w; y = f(a, w); end",
                   "input logic [3:0] v, output logic [3:0] w"), "unsupported function: f")
    fails(function("return $past(v);", "assign y = 0; s: assert property (@(posedge clk) 1 |=> "
                   "f(a) == 0);"), "sampled functions are only supported in assertions")
    fails(function("case (v) 4'b1?00: return 1; default: return 0; endcase",
                   "localparam logic [3:0] K = f(4'd8); assign y = K;"), "explicit X/Z literal")
    fails(function("case (v) inside 4'b1x00: return 1; default: return 1'bx & 1'b0; endcase",
                   "localparam logic [3:0] K = f(4'd8); assign y = K;"),
          "a constant cannot call a function with an X/Z literal: f")

    # In combinational logic a task is no reason to run a block again, and neither is the
    # body of a function in always @*.
    task = "a task in combinational logic may read only its arguments and its own variables: "
    fails("task t; y = a; endtask always_comb t();", task + "a")
    fails("task t; y = f(); endtask function logic [3:0] f(); return b; endfunction "
          "always_comb t();", "a function may use only its arguments and its own variables: b")
    fails("logic [1:0] z; assign y[3:2] = a[1:0]; task t; z = y[3:2]; endtask always_comb begin "
          "y[1:0] = b[1:0]; t(); end", task + "y")
    fails("function void t(); y = a; endfunction always @* t();",
          "a function may use only its arguments and its own variables: a")
    fails("function logic [3:0] f(); return b; endfunction always_comb y = a; "
          "s: assert property (@(posedge clk) f() == b);",
          "a function may use only its arguments and its own variables: b")
    fails("function logic f(input logic [3:0] v); return ^v ^ en; endfunction logic q = 0; "
          "always_ff @(posedge clk) begin y <= a; q <= 1; if (q) s: assert ($past(f(a))); end",
          "a function may use only its arguments and its own variables: en")
    fails("task t(input logic v, output logic [3:0] q); if (v) q = 1; endtask "
          "always_comb t(en, y);", "a path of the task gives no value: q")
    fails("task t(input logic v); if (v) y = 1; endtask always_comb t(en);",
          "incomplete combinational assignment to y")
    fails("task t(output logic [3:0] q); if (q == 0) q = 1; endtask always_comb t(y);",
          "read before blocking assignment: q")
    fails("task t(output logic [3:0] p, q); p = 1; q = 2; endtask always_comb t(y, y);",
          "the outputs of t may assign one bit twice: y")
    fails("task t(output logic p); p = 1; endtask always_comb begin y = 0; t(y[a[1:0]]); end",
          "expected a constant index at an output of t")
    fails("task t(output logic [3:0] q); q = 1; endtask always_ff @(posedge clk) t(y);",
          "in a clocked process a task can only return variables of the block: t")
    fails("task t; y <= 1; endtask always_ff @(posedge clk) t(); always_ff @(posedge clk) t();",
          "multiple drivers for y")
    fails("function void t(); y = 1; endfunction always_comb t(); always_comb t();",
          "multiple combinational drivers for y")
    fails("task automatic t(input int n); y <= 1; if (n > 0) t(n - 1); endtask "
          "always_ff @(posedge clk) t(2);", "recursive task: t")
    fails("task t; #1 y <= 1; endtask always_ff @(posedge clk) t();",
          "unsupported statement in a task")
    fails("task t; y <= 1; s: assert (en); endtask always_ff @(posedge clk) t();",
          "unsupported statement in a task")
    fails("function automatic void t(ref logic [3:0] v); v = 1; endfunction always_comb t(y);",
          "unsupported ref argument: t")
    fails("logic v = 0; task t(output logic w); w = 1; endtask always_ff @(posedge clk) begin "
          "logic w; w = 0; v <= 1; if (v && $past(en)) t(w); y <= w; end",
          "sampled functions cannot control an assignment")
    fails("task t; if ($past(en)) y <= 1; endtask always_ff @(posedge clk) t();",
          "sampled functions are only supported in assertions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to run the same designs")
    args = parser.parse_args()
    exe, rng = args.native.resolve(), random.Random(args.seed)
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    tasks(exe)
    clocked(exe)
    rejected(exe)
    seen = {}
    for i in range(args.count):
        for word, used in generated(exe, rng, i % 2 == 1, sim).items():
            seen[word] = seen.get(word, 0) + used
    check(args.count < 40 or all(seen.values()), seen)
    print(f"{args.count} programs, half of them clocked, all 32 inputs each, checked"
          + (" and simulated" if sim else ""))


if __name__ == "__main__":
    main()
