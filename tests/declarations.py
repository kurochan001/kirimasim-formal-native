# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Named sequences and properties, default clocking, $past(x, n) and first values.

Random named sequences with arguments use each other. The expected result comes from all
input histories up to the bound, with an own expansion of the names. Random initial blocks
are compared with an interpreter. With --sim the first values are also replayed in kirimasim.
"""
import argparse
import itertools
import random
from pathlib import Path

from combinational import test
from loops import run as run_replay
from random_diff import check

REJECTED = 2


class Sequences:
    """Sequences as text and as a list of samples with the test that must hold there."""

    def __init__(self, rng):
        self.rng, self.named, self.texts = rng, [], []

    def leaf(self, names, position):
        """A test that may look back as far as the sequence has surely come."""
        a, b = self.rng.choice(names), self.rng.choice(names)
        kind = self.rng.randrange(6 if position else 4)
        if kind == 0:
            return a, lambda env, t: env[a](t)
        if kind == 1:
            return f"!{a}", lambda env, t: 1 - env[a](t)
        if kind == 2:
            return f"({a} || {b})", lambda env, t: env[a](t) | env[b](t)
        if kind == 3:
            return f"({a} == {b})", lambda env, t: 1 - (env[a](t) ^ env[b](t))
        back = self.rng.randint(1, position)
        text = f"$past({a}, {back})" if back > 1 or kind == 4 else f"$past({a})"
        return f"({text} == {b})", lambda env, t: 1 - (env[a](t - back) ^ env[b](t))

    def item(self, names, position, deep):
        """Return text and a function from an environment to samples and tests."""
        if self.named and self.rng.random() < 0.4:
            name, count, body = self.rng.choice(self.named)
            actuals = [(self.rng.choice(names), self.rng.random() < 0.3) for _ in range(count)]
            listed = ", ".join("!" * negated + actual for actual, negated in actuals)
            text = f"{name}({listed})" if count else name

            def expand(env):
                inner = {f"v{i}": (lambda t, f=env[actual], n=negated: f(t) ^ n)
                         for i, (actual, negated) in enumerate(actuals)}
                return body(inner)
            simple = False
        elif deep and self.rng.random() < 0.3:
            text, expand = self.chain(names, position, False)
            text, simple = f"({text})", False
        else:
            leaf, value = self.leaf(names, position)
            text, simple = leaf, True

            def expand(env):
                return [(0, lambda t: value(env, t))]
        if self.rng.random() < 0.3:
            times = self.rng.randint(1, 3 if simple else 2)
            text = f"{text}[*{times}]"

            def repeated(env, once=expand):
                result, start = [], 0
                for _ in range(times):
                    part = once(env)
                    result += [(start + offset, value) for offset, value in part]
                    start = result[-1][0] + 1
                return result
            return text, repeated
        return text, expand

    def chain(self, names, position, deep=True):
        """Items with fixed delays between them, sometimes with one before the first."""
        first = self.rng.randrange(3) if self.rng.random() < 0.2 else None
        texts = [] if first is None else [f"##{first}"]
        parts, sure = [(first or 0, None)], position + (first or 0)
        for i in range(self.rng.randint(1, 2)):
            delay = self.rng.randrange(3) if i else 0
            sure += delay
            text, expand = self.item(names, sure, deep)
            texts += [f"##{delay}", text] if i else [text]
            parts.append((delay, expand))

        def whole(env):
            result, at = [], 0
            for delay, expand in parts:
                at += delay
                if expand:
                    result += [(at + offset, value) for offset, value in expand(env)]
                    at = result[-1][0]
            return result
        return " ".join(texts), whole

    def declare(self):
        count = self.rng.randint(0, 2)
        names = [f"v{i}" for i in range(count)]
        name = f"s{len(self.named)}"
        # Without arguments the body reads the signals of the module.
        text, expand = self.chain(names or ["x", "y"], 0)
        body = expand if count else (lambda env, signals=expand: signals(self.signals))
        clock = "@(posedge clk) " if self.rng.random() < 0.3 else ""
        formals = f"({', '.join(names)})" if count else ""
        self.texts.append(f"  sequence {name}{formals}; {clock}{text}; endsequence")
        self.named.append((name, count, body))


def generated(exe, rng):
    default, cancel = rng.random() < 0.5, rng.random() < 0.3
    depth = 5 if cancel else 6
    while True:
        build = Sequences(rng)
        signals = build.signals = {"x": lambda t: 0, "y": lambda t: 0}
        for _ in range(rng.randint(1, 3)):
            build.declare()
        lhs, before = build.chain(["x", "y"], 0)
        length = before(signals)[-1][0]
        overlap = rng.random() < 0.5
        rhs, after = build.chain(["x", "y"], length + (not overlap))
        seen, hit = build.chain(["x", "y"], 0)
        # A sequence that ends after the bound would show nothing.
        if (length + (not overlap) + after(signals)[-1][0] < depth
                and hit(signals)[-1][0] < depth):
            break
    clock = "" if default else "@(posedge clk) "
    # A named property may have the clock and the condition.
    inside = rng.random() < 0.5
    condition = "disable iff (r) " if cancel else ""
    implication = f"{lhs} {'|->' if overlap else '|=>'} {rhs}"
    lines = ["  default clocking @(posedge clk); endclocking"] if default else []
    lines += build.texts
    if inside:
        lines += [f"  property whole(a); {clock}{condition.replace('r', 'a')}{implication}; "
                  "endproperty", "  p: assert property (whole(r));"]
    else:
        lines += [f"  p: assert property ({clock}{condition}{implication});"]
    lines += [f"  c: cover property ({clock}{seen});"]
    source = "\n".join(["module m(input logic clk, x, y, r);", *lines, "endmodule"])

    def value(history, bit):
        return lambda t: history[t][bit]

    def results(history):
        signals.update(x=value(history, 0), y=value(history, 1))
        size, found = len(history), set()
        first, last, goal = before(signals), after(signals), hit(signals)
        for start in range(size):
            if start + goal[-1][0] == size - 1 and all(f(start + o) for o, f in goal):
                found.add("c")
            end = start + first[-1][0]
            if end >= size or not all(f(start + o) for o, f in first):
                continue
            due = [(end + (not overlap) + o, f) for o, f in last]
            if any(t == size - 1 and not f(t) for t, f in due):
                if all(f(t) for t, f in due if t < size - 1):
                    if not cancel or not any(history[t][2] for t in range(start, size)):
                        found.add("p")
        return found

    earliest = {}
    for n in range(1, depth + 1):
        choices = [(x, y, r) for x in (0, 1) for y in (0, 1) for r in (0, 1)]
        if not cancel:
            choices = [one for one in choices if one[2] == 0]
        elif n == depth:
            choices = [one for one in choices if one[2] == 0 or one[:2] == (0, 0)]
        for history in itertools.product(choices, repeat=n):
            for label in results(history) - earliest.keys():
                earliest[label] = n - 1
        if len(earliest) == 2:
            break
    data = test(exe, source, 1 if "p" in earliest else 0 if "c" in earliest else 4, depth=depth)
    for goal in data["properties"]:
        label = goal["id"]
        check(goal.get("sample") == earliest.get(label), (source, earliest, goal))
        if "trace" in goal:
            history = [(row["x"], row["y"], row["r"]) for row in goal["trace"]]
            check(label in results(history), (source, goal))
    return len(earliest)


def initial(exe, rng, sim):
    """Random first values from initial blocks and initializers."""
    registers = {f"q{i}": rng.randint(1, 6) for i in range(3)}
    words, size = rng.randint(2, 5), rng.randint(1, 5)
    up = rng.random() < 0.5
    values, declarations, blocks = {}, [], []
    kind = rng.randrange(3)
    given = [rng.randrange(1 << size) for _ in range(words)]
    span = f"[0:{words - 1}]" if up else f"[{words - 1}:0]"
    text = f"  logic [{size - 1}:0] mem {span}"
    if kind == 0:
        text += " = '{" + ", ".join(f"{size}'d{v}" for v in given) + "}"
        values |= {f"mem[{i if up else words - 1 - i}]": v for i, v in enumerate(given)}
    elif kind == 1:
        text += f" = '{{default: {size}'d{given[0]}}}"
        values |= {f"mem[{i}]": given[0] for i in range(words)}
    else:
        step, base = rng.randint(0, 5), rng.randrange(9)
        skip = rng.randrange(words)
        blocks.append(f"  initial for (int i = 0; i < {words}; i++) if (i == {skip}) "
                      f"mem[i] = {size}'d{given[0]}; else mem[i] = {size}'(i * {step} + {base});")
        values |= {f"mem[{i}]": given[0] if i == skip else (i * step + base) % (1 << size)
                   for i in range(words)}
    declarations.append(text + ";")
    lines, done = [], []
    for name, width in registers.items():
        old = rng.randrange(1 << width)
        start = f" = {old}" if rng.random() < 0.3 else ""
        declarations.append(f"  logic [{width - 1}:0] {name}{start};")
        form = rng.randrange(4)
        new = rng.randrange(1 << width)
        if form == 0 and done:
            other = rng.choice(done)
            lines.append(f"{name} = {other};")
            new = values[other] % (1 << width)
        elif form == 1 and width > 1:
            cut = rng.randrange(1, width)
            lines += [f"{name}[{width - 1}:{cut}] = {new >> cut};",
                      f"{name}[{cut - 1}:0] = {cut}'d{new % (1 << cut)};"]
        elif form == 2:
            lines += [f"{name} = '1;", f"for (int i = 0; i < {width}; i++) "
                      f"{name}[i] = {width}'d{new} >> i;"]
        elif form == 3 and start:
            values[name] = old
            continue
        else:
            lines.append(f"{name} = {width}'d{new};")
        values[name] = new
        done.append(name)
    if lines:
        blocks.append("  initial begin " + " ".join(lines) + " $display(\"started\"); end")
    rng.shuffle(blocks)
    same = " && ".join(f"{name} == {value}" for name, value in values.items())
    source = "\n".join([
        "module m(input logic clk, a, input logic [2:0] n);", *declarations, *blocks,
        "  logic first = 1;", "  always_ff @(posedge clk) first <= 0;",
        "  always @(posedge clk) begin",
        *(f"    {name} <= {name} + a;" for name in registers),
        f"    if (n < {words}) mem[n] <= mem[n] ^ a;", "  end",
        # kirimasim cannot sample a word of a memory in a property.
        f"  wire unchanged = {same};",
        "  same: assert property (@(posedge clk) first |-> unchanged);",
        "  moved: cover property (@(posedge clk) !first && !unchanged);",
        "endmodule"])
    data = test(exe, source, 0, depth=3)
    check([p["status"] for p in data["properties"]] == ["BOUNDED_SAFE", "COVERED"], source)
    if sim:
        run_replay(exe, source, sim, "moved", 0)


def safe(exe, body, code=0, depth=4):
    return test(exe, f"module m(input logic clk, a, b, input logic [3:0] d); logic q = 0; "
                     f"logic [3:0] r = 0; always_ff @(posedge clk) begin q <= a; r <= d; end "
                     f"{body} endmodule", code, depth=depth)


def directed(exe):
    # A clock and a condition in the property, with and without arguments.
    safe(exe, "property pp; @(posedge clk) disable iff (b) a |=> q; endproperty "
              "p: assert property (pp);")
    safe(exe, "property pp(v, w); v |=> w; endproperty p: assert property (@(posedge clk) "
              "pp(a, q)); n: assert property (@(posedge clk) pp(!a, !q));")
    safe(exe, "property inner(v); @(posedge clk) v; endproperty property outer(v); "
              "inner(v == $past(d)); endproperty default clocking @(posedge clk); endclocking "
              "p: assert property (1 |=> r == $past(d));")
    # The default clock of a scope counts for assertions in it, also in a child.
    safe(exe, "default clocking cb @(posedge clk); endclocking p: assert property (a |=> q);")
    data = test(exe, "module c(input logic clk, v, w); default clocking @(posedge clk); "
                     "endclocking sequence s; v ##1 w; endsequence k: cover property (s); "
                     "endmodule module m(input logic clk, a, b); c u(.clk, .v(a), .w(b)); "
                     "default clocking @(posedge clk); endclocking k: cover property (u.k); "
                     "endmodule".replace(" k: cover property (u.k);",
                                         " k: cover property (a && b);"), 0, depth=3)
    check([(p["id"], p["sample"]) for p in data["properties"]] == [("k", 0), ("u.k", 1)]
          or [(p["id"], p["sample"]) for p in data["properties"]] == [("u.k", 1), ("k", 0)], data)
    # The default condition holds unless the property has its own.
    data = safe(exe, "default disable iff (a); property own; @(posedge clk) disable iff (b) "
                     "!(a && !b); endproperty property none; @(posedge clk) !a; endproperty "
                     "p: assert property (own); n: assert property (none);", 1)
    check([p["status"] for p in data["properties"]] == ["FAILED", "BOUNDED_SAFE"], data)
    # Several samples back, also through memories, definitions and $stable of a register.
    safe(exe, "p: assert property (@(posedge clk) 1 ##2 1 |-> $past(r, 1) == $past(d, 2)); "
              "n: assert property (@(posedge clk) 1 ##3 1 |-> $past(d, 3) == $past(r, 2));",
         depth=6)
    data = safe(exe, "p: assert property (@(posedge clk) 1 ##2 1 |-> $past(d, 2) == d);", 1)
    check(data["properties"][0]["sample"] == 2, data)
    safe(exe, "logic [3:0] mem [0:2]; always_ff @(posedge clk) begin mem[0] <= d; mem[1] <= d; "
              "mem[2] <= d; end wire [1:0] i = d[1:0]; p: assert property (@(posedge clk) "
              "1 ##3 $past(i, 2) < 3 |-> $past(mem[i], 2) == $past(d, 3)); "
              "n: assert property (@(posedge clk) 1 ##3 $past(i, 2) < 3 |-> "
              "mem[$past(i, 2)] == $past(d));", depth=6)
    # Before the first sample $past has any value, unless the declaration gives one.
    for text, samples in (("1 |=> $past(d, 2) == d", 1), ("1 ##2 1 |-> $past(d, 3) == d", 2),
                          ("1 |=> $past(r, 2) == 0", 3), ("d == 1 |-> $past(r) == 0", 2)):
        data = safe(exe, f"p: assert property (@(posedge clk) {text});", 1)
        got = data["properties"][0]
        check(got["sample"] == samples and bool(got.get("unknown_reads")) == ("== d" in text), data)
    data = safe(exe, "logic v = 0; always_ff @(posedge clk) begin v <= 1; if (v) p: assert "
                     "($past(a, 2) == a); end", 1)
    check(data["properties"][0]["sample"] == 1, data)
    # Local names of a loop and of a function in an initial block.
    safe(exe, "function logic [3:0] f(input logic [3:0] v); return v + 1; endfunction "
              "logic [3:0] t; initial begin : start t = f(2); t = {t[0], t[3:1]}; end "
              "always @(posedge clk) t <= t; p: assert property (@(posedge clk) t == 9);")
    # The base and the step of a proof use the first values.
    safe(exe, "logic t; initial t = 1; always @(posedge clk) t <= t | a; "
              "p: assert property (@(posedge clk) t);")


def rejected(exe):
    def fails(body, message, *extra):
        test(exe, f"module m(input logic clk, a, b, input logic [3:0] d); logic q = 0; "
                  f"always_ff @(posedge clk) q <= a; {body} endmodule", REJECTED, message=message)
    goal = " p: assert property (@(posedge clk) q == q);"
    fails("property pp; logic v; @(posedge clk) (a, v = b) |=> q == v; endproperty "
          "p: assert property (pp);",
          "a named property or sequence cannot have variables or use itself: pp")
    fails("property pp; @(posedge clk) a |=> pp; endproperty p: assert property (pp);",
          "a named property or sequence cannot have variables or use itself: pp")
    fails("property pp; @(posedge clk iff b) a; endproperty p: assert property (pp);",
          "only @(posedge clk) is supported")
    fails("sequence s; @(posedge clk iff b) a; endsequence p: cover property (s);",
          "only @(posedge clk) is supported")
    fails("sequence s; @(posedge a) b; endsequence "
          "p: assert property (@(posedge clk) a |=> s);",
          "unknown signal or clock used as data: a")
    fails("p: assert property (a |=> q);", "explicit property clock required")
    fails("default clocking cb @(posedge clk iff b); endclocking p: assert property (a |=> q);",
          "only @(posedge clk) is supported")
    fails("default clocking cb @(posedge clk); input a; endclocking p: assert property (cb.a);",
          "expected a signal in the top module or its instances: a")
    fails("sequence s; a ##[1:300] b; endsequence p: cover property (@(posedge clk) s);",
          "expected a delay or repetition count with an upper bound")
    fails("p: assert property (@(posedge clk) 1 |=> $past(d, , a) == d);",
          "unsupported arguments of $past")
    # First values
    fails("initial q = 1;" + goal, "an always_ff block must be the only one that assigns q")
    tail = " always @(posedge clk) t <= d;" + goal
    fails("logic [3:0] t; initial t = d;" + tail, "an initial block can only assign constants: t")
    fails("logic [3:0] t; initial begin t = 3; if (t[0]) t = 1; end" + tail,
          "an initial block can only assign constants: t")
    fails("logic [3:0] t; initial t[1:0] = 0;" + tail,
          "an initial block must assign every bit of t")
    # On the other paths t keeps the value of its declaration, or gets that of another block.
    for body in ("logic [3:0] t = 0; initial if (d[0]) t = 1;",
                 "logic [3:0] t; initial case (d) 1: t = 1; endcase initial t = 0;",
                 "logic [3:0] t = 0; initial if (d[0]) t[1] = 1;",
                 "logic [3:0] t = 0; initial for (int i = 0; i < 4; i++) begin "
                 "if (i == d) break; t = 2; end"):
        fails(body + tail, "an initial block must assign on every path or on none: t")
    fails("logic [3:0] t; initial t = 0; initial t = 1;" + tail, "several initial blocks assign t")
    fails("logic [3:0] t [2]; initial t[d[0]] = 0; always @(posedge clk) t[a] <= d;" + goal,
          "expected a constant index in an initial block")
    fails("logic [3:0] t; initial #1 t = 0;" + tail, "unsupported statement in an initial block")
    fails("logic [3:0] t; initial t <= 0;" + tail, "expected a blocking assignment without delay")
    fails("logic [3:0] t, u; initial begin t = u; end always @(posedge clk) u <= d;" + tail,
          "read before blocking assignment: u")
    fails("logic [3:0] t; initial t = 4'bz;" + tail, "X/Z")
    fails("logic [3:0] t; initial t = 4'b1x00;" + tail,
          "an initial block can only assign constants: t")
    fails("bit [3:0] t; initial t = 4'bx;" + tail, "an initial block can only assign constants: t")
    fails("logic t; initial t = 0; always_comb t = a;" + goal,
          "expected an uninitialized combinational destination: t")
    fails("logic [1:0] t; always_ff @(posedge clk) t[0] <= a;" + goal, "undriven state bit: t")
    fails("logic [3:0] t; integer i = 0; initial begin $display(\"%d\", i++); t = 0; end" + tail,
          "unsupported call of $display")
    fails("logic t; always_comb begin t = a; $finish; end" + goal, "unsupported call of $finish")
    fails("logic t [2] = '{1'b0, 1'bx}; always_ff @(posedge clk) t[a] <= b;" + goal,
          "constant initializer required")
    fails("bit t = 1'bx; always_ff @(posedge clk) t <= b;" + goal, "constant initializer required")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay first values")
    args = parser.parse_args()
    exe, rng = args.exe.resolve(), random.Random(args.seed)
    directed(exe)
    rejected(exe)
    found = sum(generated(exe, rng) for _ in range(args.count))
    for _ in range(args.count):
        initial(exe, rng, args.sim)
    print(f"{args.count} designs with named sequences ({found} goals reached) and {args.count} "
          "with first values checked" + (" and replayed" if args.sim else ""))


if __name__ == "__main__":
    main()
