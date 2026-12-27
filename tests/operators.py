# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Compare nested expressions with an evaluator that follows the rules of the standard.

Each node of a random expression knows its own width and sign. The evaluator passes the
width and sign of the context down as the standard describes and computes with Python
integers. It shares no code with the checker. Each design is checked for every input.
With --sim the same designs also run in kirimasim, with the inputs in random order.
"""
import argparse
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from partial import simulate
from random_diff import check

MATH = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
        "&": lambda a, b: a & b, "|": lambda a, b: a | b, "^": lambda a, b: a ^ b,
        "~^": lambda a, b: ~(a ^ b)}
COMPARE = {"<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b,
           ">=": lambda a, b: a >= b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b}
LOGIC = {"&&": lambda a, b: a and b, "||": lambda a, b: a or b,
         "->": lambda a, b: not a or b, "<->": lambda a, b: bool(a) == bool(b)}
SHIFTS = ("<<", "<<<", ">>", ">>>")


def value(raw, width, signed):
    raw %= 1 << width
    return raw - (1 << width) if signed and raw >> (width - 1) else raw


class Node:
    """An expression with its own width and sign.

    The function takes the environment and, for operands that adapt to their context, the
    width and sign of the context. It returns a number whose lowest bits are the result."""

    def __init__(self, text, width, signed, fn, adapts=False):
        self.text, self.width, self.signed, self.fn = text, width, signed, fn
        self.adapts = adapts

    def alone(self, env):
        """The value where only the operand itself decides its width and sign."""
        return self.within(env, self.width, self.signed)

    def within(self, env, width, signed):
        if self.adapts:
            return value(self.fn(env, width, signed), width, signed)
        # An operand is extended by the sign of the context. A context is signed only if
        # all of its operands are.
        return value(value(self.fn(env), self.width, signed), width, signed)


class Expressions:
    def __init__(self, rng, signals):
        self.rng, self.signals = rng, signals

    def leaf(self):
        rng = self.rng
        if rng.random() < 0.75:
            name, width, signed = rng.choice(self.signals)
            return Node(name, width, signed, lambda env: env[name])
        width, signed = rng.randint(1, 4), rng.random() < 0.4
        number = rng.getrandbits(width)
        return Node(f"{width}'{'s' if signed else ''}d{number}", width, signed, lambda env: number)

    def common(self, *nodes):
        return max(n.width for n in nodes), all(n.signed for n in nodes)

    def expr(self, depth=3):
        rng = self.rng
        if depth == 0 or rng.random() < 0.1:
            return self.leaf()
        kind = rng.choice(["math", "math", "divide", "shift", "shift", "compare", "logic", "unary",
                           "reduce", "count", "inside", "wild", "mux", "concat", "cast", "power"])
        a = self.expr(depth - 1)
        if kind == "math":
            return self.math(a, self.expr(depth - 1))
        if kind == "divide":
            return self.divide(a)
        if kind == "power":
            return self.power(a)
        if kind == "shift":
            op = rng.choice(SHIFTS)
            if rng.random() < 0.4:
                number = rng.choice([0, 1, 1, 2, 3, 5, 9])
                b = Node(str(number), 32, True, lambda env: number)
            else:
                b = self.expr(depth - 1)

            def move(env, w, s):
                # The amount is unsigned whatever its type is.
                amount = value(b.alone(env), b.width, False)
                # The context extends the operand first. Only >>> then copies the sign.
                left = a.within(env, w, s)
                if op != ">>>":
                    left = value(left, w, False)
                return left << min(amount, 99) if op[0] == "<" else left >> min(amount, 99)
            return Node(f"({a.text} {op} {b.text})", a.width, a.signed, move, True)
        if kind == "compare":
            b, op = self.expr(depth - 1), rng.choice(list(COMPARE))
            w, s = self.common(a, b)
            return Node(f"({a.text} {op} {b.text})", 1, False, lambda env:
                        int(COMPARE[op](a.within(env, w, s), b.within(env, w, s))))
        if kind == "logic":
            b, op = self.expr(depth - 1), rng.choice(list(LOGIC))
            return Node(f"({a.text} {op} {b.text})", 1, False,
                        lambda env: int(bool(LOGIC[op](a.alone(env), b.alone(env)))))
        if kind == "unary":
            op = rng.choice("-~+")
            fn = {"-": lambda v: -v, "~": lambda v: ~v, "+": lambda v: v}[op]
            return Node(f"({op}{a.text})", a.width, a.signed,
                        lambda env, w, s: fn(a.within(env, w, s)), True)
        if kind in ("reduce", "count"):
            def ones(env):
                return value(a.alone(env), a.width, False).bit_count()
            if kind == "count" and rng.random() < 0.5:
                return Node(f"$countones({a.text})", 32, True, ones)
            forms = {"$onehot({})": lambda n: n == 1, "$onehot0({})": lambda n: n <= 1,
                     "(!{})": lambda n: n == 0, "(&{})": lambda n: n == a.width,
                     "(|{})": lambda n: n > 0, "(^{})": lambda n: n % 2 == 1}
            text = rng.choice(list(forms)[:2] if kind == "count" else list(forms)[2:])
            return Node(text.format(a.text), 1, False, lambda env: int(forms[text](ones(env))))
        if kind == "inside":
            return self.inside(a, depth)
        if kind == "wild":
            # In a constant expression the digits x and z are rejected.
            name, width, signed = rng.choice(self.signals)
            read = Node(name, width, signed, lambda env: env[name])
            a = self.math(read, a) if rng.random() < 0.5 else read
            pattern, fits = self.pattern(a.width)
            op = rng.choice(["==?", "!=?"])
            # The pattern has no sign, so the other operand has none either.
            return Node(f"({a.text} {op} {a.width}'b{pattern})", 1, False,
                        lambda env: int(fits(a.within(env, a.width, False)) == (op == "==?")))
        if kind == "mux":
            c, b = self.expr(depth - 1), self.expr(depth - 1)
            width, signed = self.common(a, b)
            return Node(f"({c.text} ? {a.text} : {b.text})", width, signed, lambda env, w, s:
                        (a if c.alone(env) else b).within(env, w, s), True)
        if kind == "concat":
            b = self.expr(depth - 1)
            if a.width + b.width > 24:
                return a
            return Node(f"{{{a.text}, {b.text}}}", a.width + b.width, False, lambda env:
                        value(a.alone(env), a.width, False) << b.width |
                        value(b.alone(env), b.width, False))
        width = rng.randint(1, 6)
        form = rng.choice(["$signed", "$unsigned", f"{width}'"])
        size = width if form[0] != "$" else a.width
        signed = a.signed if form[0] != "$" else form == "$signed"
        return Node(f"{form}({a.text})", size, signed, lambda env: self.resize(a, env, size))

    def math(self, a, b):
        op = self.rng.choice(list(MATH))
        width, signed = self.common(a, b)
        return Node(f"({a.text} {op} {b.text})", width, signed, lambda env, w, s:
                    MATH[op](a.within(env, w, s), b.within(env, w, s)), True)

    @staticmethod
    def resize(a, env, size):
        # A cast evaluates like an assignment to its type.
        return a.within(env, max(size, a.width), a.signed)

    def divide(self, a):
        """Truncate towards 0. The remainder has the sign of the dividend."""
        rng, op = self.rng, self.rng.choice("/%")
        width, signed = rng.randint(1, 4), rng.random() < 0.5
        number = rng.randrange(1, 1 << width)
        b = Node(f"{width}'{'s' if signed else ''}d{number}", width, signed, lambda env: number)

        def run(env, w, s):
            left, right = a.within(env, w, s), b.within(env, w, s)
            quotient = abs(left) // abs(right)
            if (left < 0) != (right < 0):
                quotient = -quotient
            return quotient if op == "/" else left - quotient * right
        size, sign = self.common(a, b)
        return Node(f"({a.text} {op} {b.text})", size, sign, run, True)

    def power(self, a):
        """The width comes from the base only. A negative exponent gives 0 for a base above 1."""
        rng = self.rng
        if rng.random() < 0.4:
            number = rng.choice([0, 1, 2, 2, 3, 4, 5, 7])
            return Node(f"({a.text} ** {number})", a.width, a.signed,
                        lambda env, w, s: a.within(env, w, s) ** number, True)
        step = rng.randint(1, 3)
        width, signed = step + rng.randint(2, 5), rng.random() < 0.5
        base = f"{width}'{'s' if signed else ''}d{1 << step}"
        return Node(f"({base} ** {a.text})", width, signed, lambda env, w, s:
                    0 if (n := value(a.alone(env), a.width, a.signed)) < 0 else 1 << step * n, True)

    def pattern(self, width):
        digits = [self.rng.choice("01?zx" if self.rng.random() < 0.7 else "01")
                  for _ in range(width)]
        return "".join(digits), lambda v: all(d in "?zx" or int(d) == v >> i & 1
                                              for i, d in enumerate(reversed(digits)))

    def inside(self, a, depth):
        rng, items = self.rng, []
        for _ in range(rng.randint(1, 3)):
            r = rng.random()
            if r < 0.4:
                low, high = self.leaf(), self.leaf()
                items.append((f"[{low.text}:{high.text}]", [low, high], "range"))
            elif r < 0.5:
                low = self.leaf()
                items.append((f"[{low.text}:$]", [low], "from"))
            else:
                item = self.expr(depth - 1) if r < 0.7 else self.leaf()
                items.append((item.text, [item], "value"))
        w, s = self.common(a, *(n for _, nodes, _ in items for n in nodes))

        def run(env):
            left = a.within(env, w, s)

            def holds(nodes, kind):
                sides = [n.within(env, w, s) for n in nodes]
                if kind == "value":
                    return left == sides[0]
                return sides[0] <= left and (kind == "from" or left <= sides[1])
            return int(any(holds(nodes, kind) for _, nodes, kind in items))
        return Node(f"({a.text} inside {{{', '.join(t for t, _, _ in items)}}})", 1, False, run)


def cases(exe, rng):
    """The first matching item wins, whatever qualifier and kind of case it is."""
    kind = rng.choice(["case", "casez", "casex", "inside"])
    digits = {"case": "01", "casez": "01?z", "casex": "01?zx", "inside": "01?zx"}[kind]
    items = []
    for number in range(rng.randint(1, 6)):
        tests = []
        for _ in range(rng.randint(1, 2)):
            if kind == "inside" and rng.random() < 0.4:
                low, high = rng.randrange(16), rng.randrange(16)
                tests.append((f"[4'd{low}:4'd{high}]", lambda v, a=low, b=high: a <= v <= b))
                continue
            text = "".join(rng.choice(digits) for _ in range(4))
            tests.append((f"4'b{text}", lambda v, t=text: all(
                d in "?zx" or int(d) == v >> i & 1 for i, d in enumerate(reversed(t)))))
        items.append((tests, number + 1))
    default = rng.randrange(8)
    qualifier = rng.choice(["", "", "unique ", "unique0 ", "priority "])
    clocked = rng.random() < 0.5
    sign = "<=" if clocked else "="
    lines = [f"{', '.join(t for t, _ in tests)}: r {sign} {number};" for tests, number in items]
    lines.insert(rng.randint(0, len(lines)), f"default: r {sign} {default};")
    block = "always_ff @(posedge clk)" if clocked else "always_comb"
    word = "case" if kind == "inside" else kind
    checks = []
    for x in range(16):
        number = next((n for tests, n in items if any(fits(x) for _, fits in tests)), default)
        checks.append(f"p{x}: assert property (@(posedge clk) x == {x} "
                      f"{'|=>' if clocked else '|->'} r == {number});")
    report = test(exe, f"module m(input logic clk, input logic [3:0] x); logic [2:0] r; {block} "
                       f"{qualifier}{word} (x) {'inside' if kind == 'inside' else ''} "
                       f"{' '.join(lines)} endcase {' '.join(checks)} endmodule")
    check(len(report["properties"]) == 16, report)


def directed(exe):
    ports = "input logic clk, input logic [3:0] a, input logic signed [3:0] s, input logic b"

    def safe(body, claim, options=()):
        return test(exe, f"module m({ports}); {body} p: assert property (@(posedge clk) {claim}); "
                         "endmodule", 0, options)

    # Every operator that has an assignment form, and the four statements for one step.
    for op in ("+", "-", "*", "&", "|", "^", "<<", ">>", "<<<", ">>>"):
        safe(f"logic [3:0] y; always_comb begin y = a; y {op}= 4'(b) + 1; end",
             f"y == 4'(a {op} (4'(b) + 1))")
        safe(f"logic signed [5:0] y; always_comb begin y = s; y {op}= 2; end",
             f"y == 6'(6'(s) {op} 2)")
    for op in "/%":
        safe(f"logic signed [3:0] y; always_comb begin y = s; y {op}= 3; end", f"y == s {op} 3")
    safe("logic [3:0] y, z; always_comb begin y = a; z = a; y++; ++y; z--; --z; end",
         "y == a + 4'd2 && z == a - 4'd2")
    # Parts, a variable index and a concatenation as the target, and a sum over a loop.
    safe("logic [3:0] y; always_comb begin y = a; y[3:2] += 1; y[0] ^= b; end",
         "y == {a[3:2] + 2'd1, a[1], a[0] ^ b}")
    safe("logic [3:0] y; always_comb begin y = 0; y[a[1:0]] |= b; y[a[1:0]] ^= 1'b1; end",
         "y == 4'(!b) << a[1:0]")
    safe("logic [1:0] y; logic c; always_comb begin {c, y} = a[2:0]; {c, y} += 3'd3; end",
         "{c, y} == a[2:0] + 3'd3")
    safe("logic [2:0] n; always_comb begin n = 0; for (int i = 0; i < 4; i++) n += a[i]; end",
         "n == $countones(a) && $onehot(a) == (n == 1) && $onehot0(a) == (n < 2)")
    safe("logic [3:0] y; always_comb begin y = 0; for (int i = 0; i < 4; i++) "
         "y |= 4'(a[i]) << (3 - i); end", "y == {a[0], a[1], a[2], a[3]}")
    # Shift amounts beyond the width, and amounts that are wider than the value.
    # A concatenation has no sign, so it may not stand beside the shift itself.
    safe("wire [7:0] n = {a, a}; wire [3:0] t = s >>> n;", "(b << n) == (b && n == 0) && t == "
         "(n > 2 ? {4{s[3]}} : n == 0 ? s : n == 1 ? {s[3], s[3:1]} : {{2{s[3]}}, s[3:2]})")
    safe("wire [3:0] t = s >>> 9;",
         "(a << -1) == 0 && (a >> 4) == 0 && t == {4{s[3]}} && (a << 0) == a")
    # The other operand decides about the sign, and an integer also widens the value.
    safe("", "((s >>> 4) == {4{s[3]}}) == !s[3] && ((s >> 4) < 4'd1) && "
         "((s >> 4) < 1) == !s[3] && ((s >>> 9) < 0) == s[3]")
    safe("wire signed [3:0] t = a >>> 1; wire [3:0] u = s >>> 1;",
         "t == {1'b0, a[3:1]} && u == {s[3], s[3:1]}")
    # A constant amount is unsigned as well. The sign stays when every bit moves out.
    safe("", "(a << 2'sb11) == {a[0], 3'b0} && (a >> 2'sb10) == a[3:2]")
    safe("", "(s <= (s <<< 4)) == (s[3] || s == 0) && (s < (s >> 7)) == s[3]")
    # Quotients are truncated towards 0, and a remainder has the sign of the dividend.
    safe("", "(s == -7 -> s / 3 == -2 && s % 3 == -1 && s / -3 == 2 && s % -3 == -1)"
         " && (s == 7 -> s / -3 == -2 && s % -3 == 1) && (a == 9 -> a / 4'd2 == 4 && a % 4 == 1)")
    # Constants that the operators and functions give.
    safe("localparam int N = $bits(a) * 3 / 4 % 5; logic [N-1:0] w; assign w = '1;",
         "$bits(w) == 3 && $size(w) == 3 && $left(a) == 3 && $clog2(9) == 4 && &w && N == 3")
    # A pattern keeps its meaning in a constant expression and in an operand that nobody reads.
    safe("localparam bit A = 4'd9 ==? 4'b1??1, B = 4'd9 inside {4'b0???, (4'b?x11)}; "
         "wire [1:0] w = 2'd1 << (1'b0 -> a ==? 4'b1xz?);", "A && !B && w == 2")
    safe("logic [1:0] y; always_comb casez (a) {2'b1?, 2'b00}: y = 1; (4'b?1??), 4'b??z1: y = 2; "
         "default: y = 3; endcase", "y == (a[3] && a[1:0] == 0 ? 1 : a[2] || a[0] ? 2 : 3)")
    # Sampled values, disable conditions and guards may use the operators too.
    safe("logic [3:0] q = 1; always_ff @(posedge clk) if (b) q <= {q[2:0], q[3]}; "
         "c: assert property (@(posedge clk) 1'b1 |=> q == ($past(b) ? 4'($past(q) << 1 | "
         "$past(q) >> 3) : $past(q))); d: assert property (@(posedge clk) disable iff "
         "(a inside {[4'd9:$]}) b -> $countones(q) == 1);", "$onehot(q)")
    test(exe, f"module m({ports}); wire [3:0] w = a << b; q: assert property (@(posedge clk) "
              "w != 4'd14); endmodule", 1)


def proofs(exe):
    """The operators in the step of k-induction and in the search for an invariant."""
    ring = """module m(input logic clk, en); logic [7:0] q = 8'd1; logic [2:0] n = 0;
      always_ff @(posedge clk) if (en) begin q <= q << 1 | q >> 7; n <= n + 1; end
      one: assert property (@(posedge clk) $onehot(q));
      at: assert property (@(posedge clk) q == 8'd1 << n);
      third: assert property (@(posedge clk) n % 3 == 2 |-> q inside {8'b100, 8'b100000});
    endmodule"""
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "m.sv"
        source.write_text(ring)
        for name, args in (("k", ["--k-induct", "one", "m", "1"]),
                           ("at", ["--k-induct", "at", "m", "1"]),
                           ("third", ["--k-induct", "third", "--k-induct", "at", "m", "1"]),
                           ("find", ["--find-invariant", "one", "m"])):
            r = subprocess.run([exe, *args, source, Path(tmp) / name], capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == 0, (args, r))


def rejected(exe):
    def fails(body, message, candidate=None):
        test(exe, "module m(input logic clk, input logic [3:0] a, b); logic [3:0] y; "
                  f"{body} p: assert property (@(posedge clk) a == a); endmodule", 2,
             message=message, candidate=candidate)

    fails("assign y = a / b;", "expected a constant divisor other than 0")
    fails("assign y = a % (b - b);", "expected a constant divisor other than 0")
    fails("assign y = a / 4'd0;", "expected a constant divisor other than 0")
    fails("assign y = 4'd7 / 4'd0;", "expected a constant divisor other than 0")
    power = "expected a power of a constant such as 2 or with a constant exponent"
    fails("assign y = a ** b;", power)
    fails("assign y = 3 ** b;", power)
    fails("assign y = 1 ** b;", power)
    fails("assign y = 4'sb1000 ** b;", power)
    fails("assign y = a ** -1;", "expected an exponent from 0 to 64")
    fails("assign y = a ** 65;", "expected an exponent from 0 to 64")
    fails("assign y = a ** 2'bx1;", power)
    fails("logic q; always_ff @(posedge clk) q <= a[0]; assign y = q === b; "
          "c: cover property (@(posedge clk) y[0]);",
          "the result of === depends on an X: q has no first value", "p")
    fails("assign y = a << 2'b1z;", "X/Z bits in a constant")
    fails("assign y = a == 4'b1?00;", "X/Z bits in a constant")
    fails("assign y = 4'b1?00 ==? a;", "X/Z bits in a constant")
    fails("assign y = a ==? (b | 4'b1x00);", "X bits in a pattern that is not constant")
    fails("assign y = $countbits(a, 1'b1);", "unsupported call of $countbits")
    fails("assign y = $past(a);", "sampled functions are only supported in assertions")
    fails("always_comb case (a) 4'b1?00: y = 1; default: y = 0; endcase",
          "X/Z bits in an item of case")
    fails("always_comb casez (a) 4'b1x00: y = 1; default: y = 0; endcase",
          "X bits in an item of casez")
    fails("always_comb casez (a) 4'b1?00: y = 1; endcase", "incomplete combinational assignment")
    # A pattern is no licence for the same digits elsewhere.
    fails("localparam bit A = 4'b1?0? ==? 4'b1000; assign y = A;",
          "X/Z bits in a two-state constant: A")
    fails("localparam bit A = 4'b1?0? ==? 4'b1000;", "explicit X/Z literal")
    fails("localparam bit A = 4'd8 ==? (4'b1x00 & 4'b1000); assign y = A;", "explicit X/Z literal")
    fails("localparam bit A = 4'd8 inside {[4'b1?0?:4'd9]}; assign y = A;",
          "X/Z bits in a two-state constant: A")
    fails("always_comb casex (a) 4'b1?00: y = a << (1'bz & 1'b0); default: y = 0; endcase",
          "X/Z bits in a constant")
    fails("always_comb casez (a) 4'b1?00: y = 4'bz; default: y = 0; endcase", "X/Z bits")
    fails("localparam logic [3:0] K = 4'b1x00; always_comb casez (a) K: y = 1; default: y = 0; "
          "endcase", "X bits in an item of casez")
    fails("always_comb y++;", "read before blocking assignment: y")
    fails("always_ff @(posedge clk) y++;", "expected nonblocking assignment")
    fails("always_ff @(posedge clk) y += a;", "expected nonblocking assignment")


def generated(exe, rng, sim):
    signals = [("x", 3, rng.random() < 0.5), ("y", 2, rng.random() < 0.5)]
    make = Expressions(rng, signals)
    lines, parts = [], []
    ports = ", ".join(f"input logic {'signed ' if s else ''}[{w - 1}:0] {n}"
                      for n, w, s in signals)
    while len(parts) < 12:
        node, width = make.expr(), rng.randint(1, 9)
        if len(node.text) > 300:
            continue
        name = f"r{len(parts)}"
        signed = "signed " if rng.random() < 0.5 else ""
        if rng.random() < 0.3:
            lines.append(f"logic {signed}[{width - 1}:0] {name}; always_comb {name} = {node.text};")
        else:
            lines.append(f"wire {signed}[{width - 1}:0] {name} = {node.text};")
        # The target decides the width together with the expression, the sign comes from
        # the expression alone.
        parts.append((name, width, lambda env, n=node, w=width: value(
            n.within(env, max(w, n.width), n.signed), w, False)))
    table = {}
    for x in range(8):
        for y in range(4):
            total = 0
            for _, width, fn in parts:
                total = total << width | fn({"x": x, "y": y})
            table[x, y] = total
    size = sum(width for _, width, _ in parts)
    source = "\n  ".join([f"module m(input logic clk, {ports}, output logic [{size - 1}:0] all);",
                          *lines, f"assign all = {{{', '.join(n for n, _, _ in parts)}}};"])
    checks = [f"  p{x}_{y}: assert property (@(posedge clk) x == 3'd{x} && y == 2'd{y} "
              f"|-> all == {size}'d{total});" for (x, y), total in table.items()]
    (x, y), total = rng.choice(list(table.items()))
    checks.append(f"  bad: assert property (@(posedge clk) x == 3'd{x} && y == 2'd{y} "
                  f"|-> all == {size}'d{total ^ 1 << rng.randrange(size)});")
    report = test(exe, "\n".join([source, *checks, "endmodule"]), 1)
    status = {p["id"]: p["status"] for p in report["properties"]}
    wrong = [name for name, state in status.items() if (state == "FAILED") != (name == "bad")]
    if wrong:
        # Name the expression, not only the design.
        x, y = map(int, next(n for n in wrong if n != "bad")[1:].split("_"))
        for (name, width, fn), line in zip(parts, lines):
            expected = fn({"x": x, "y": y})
            text = (f"module m(input logic clk, {ports}); {line} "
                    f"p: assert property (@(posedge clk) x == 3'd{x} && y == 2'd{y} |-> "
                    f"{name} == {width}'d{expected}); endmodule")
            test(exe, text)
    check(not wrong and len(status) == 33, (source, wrong))
    if sim:
        simulate(sim, rng, source, size, table)
    return len(parts)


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
    proofs(exe)
    rejected(exe)
    for _ in range(args.count):
        cases(exe, rng)
    count = sum(generated(exe, rng, sim) for _ in range(args.count))
    print(f"{count} expressions in {args.count} designs, all 32 inputs each, checked"
          + (" and simulated" if sim else "") + f", and {args.count} case statements")


if __name__ == "__main__":
    main()
