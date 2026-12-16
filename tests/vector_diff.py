# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Generate packed-register designs and check every input pair against integer arithmetic."""
import itertools
import json
import operator
import random
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from random_diff import check

BINARY = {
    "+": operator.add, "-": operator.sub, "&": operator.and_, "|": operator.or_,
    "^": operator.xor, "~^": lambda a, b: ~(a ^ b), "<": operator.lt, "<=": operator.le,
    ">": operator.gt, ">=": operator.ge, "==": operator.eq, "!=": operator.ne,
    "&&": lambda a, b: int(bool(a and b)), "||": lambda a, b: int(bool(a or b)),
}
UNARY = ("-", "+", "~", "!", "&", "|", "^", "~&", "~|", "~^")


@dataclass(frozen=True)
class Word:
    width: int
    signed: bool
    right: int = 0
    direction: int = 1

    def index(self, offset):
        return self.right + self.direction * offset

    def declaration(self):
        sign = " signed" if self.signed else ""
        dims = f" [{self.index(self.width-1)}:{self.right}]" if self.width > 1 else ""
        return f"logic{sign}{dims}"

    def metadata(self, kind):
        return dict(kind=kind, width=self.width, signed=self.signed,
                    left=self.index(self.width-1), right=self.right)

    def encode(self, number):
        return number if self.width == 1 else format(number, f"0{self.width}b")

    def literal(self, number):
        return f"{self.width}'d{number}"


def signed_value(number, width):
    return number - (1 << width) if number >> (width - 1) else number


def operation(rng, x, y, q, choice):
    # Both operands are extended as unsigned when either operand is unsigned.
    def extend(a, b):
        if x.signed and y.signed:
            return signed_value(a, x.width), signed_value(b, y.width)
        return a, b

    def single(a):
        return signed_value(a, x.width) if x.signed else a

    def unary(a):
        parity = a.bit_count() % 2
        full = a == (1 << x.width) - 1
        return {"-": -single(a), "+": single(a), "~": ~single(a), "!": int(not a),
                "&": full, "|": bool(a), "^": parity, "~&": not full,
                "~|": not a, "~^": 1 - parity}[op]

    if choice in BINARY:
        expr = f"x {choice} y"
        fn = lambda a, b: BINARY[choice](*extend(a, b))
    elif choice.startswith("unary"):
        op = choice[5:]
        expr = f"{op}x"
        fn = lambda a, b: unary(a)
    elif choice == "ternary":
        expr = "x ? x : y"
        fn = lambda a, b: extend(a, b)[0 if a else 1]
    elif choice == "concat":
        expr = "{x, y}"
        fn = lambda a, b: (a << y.width) | b
    elif choice == "repeat":
        expr = "{2{x}}"
        fn = lambda a, b: (a << x.width) | a
    elif choice == "signed":
        expr = "$signed(x)"
        fn = lambda a, b: signed_value(a, x.width)
    elif choice == "unsigned":
        expr = "$unsigned(x)"
        fn = lambda a, b: a
    elif choice == "unsized":
        expr = "x - 1"
        fn = lambda a, b: single(a) - 1
    elif choice == "cast":
        expr = "2'(x)"
        fn = lambda a, b: signed_value(single(a) & 3, 2) if x.signed else a & 3
    elif choice == "copy":
        expr = "x"
        fn = lambda a, b: single(a)
    elif choice == "slice":
        lo = rng.randrange(x.width)
        hi = rng.randrange(lo, x.width)
        expr = f"x[{x.index(hi)}:{x.index(lo)}]"
        fn = lambda a, b: (a >> lo) & ((1 << (hi-lo+1)) - 1)
    else:
        lo = rng.randrange(q.width)
        hi = rng.randrange(lo, q.width)
        mask = ((1 << (hi-lo+1)) - 1) << lo
        expr = f"x; if (x) q[{q.index(hi)}:{q.index(lo)}] <= y"

        def fn(a, b):
            value = signed_value(b, y.width) if y.signed else b
            return (single(a) & ~mask) | ((value << lo) & mask) if a else single(a)

    return expr, fn


def run(exe, work, rng, case, x, y, q, op):
    expr, fn = operation(rng, x, y, q, op)
    lines = [f"module m(input logic clk, input {x.declaration()} x, input {y.declaration()} y,",
             f"         output {q.declaration()} q);",
             f"  always_ff @(posedge clk) begin q <= {expr}; end"]
    expected = {}
    for a, b in itertools.product(range(1 << x.width), range(1 << y.width)):
        value = int(fn(a, b)) % (1 << q.width)
        expected[a, b] = value
        pre = f"x == {x.literal(a)} && y == {y.literal(b)}"
        lines.append(f"  p{a}_{b}: assert property (@(posedge clk) {pre} |=> q == {q.literal(value)});")
    # In addition to the full truth table, force an actual two-frame witness.
    a, b = rng.choice(list(expected))
    pre = f"x == {x.literal(a)} && y == {y.literal(b)}"
    lines.append(f"  bad: assert property (@(posedge clk) {pre} |=> q != {q.literal(expected[a, b])});")
    lines.append("endmodule")
    sv = work / "input.sv"
    out = work / str(case)
    sv.write_text("\n".join(lines) + "\n")
    p = subprocess.run([exe, "m", "2", sv, out, "--details"], text=True,
                       capture_output=True, timeout=30)
    try:
        check(p.returncode == 1, p)
        report = json.loads((out / "report.json").read_text())
        check(report["status"] == "FAILED", report)
        check(report["signals"] == {"x": x.metadata("input"), "y": y.metadata("input"),
                                   "q": q.metadata("state")}, report["signals"])
        props = {prop["id"]: prop for prop in report["properties"]}
        check(len(props) == len(expected) + 1, props)
        for i, j in expected:
            prop = props[f"p{i}_{j}"]
            check(prop["status"] == "BOUNDED_SAFE" and prop["checked_samples"] == 2, prop)
        bad = props["bad"]
        check(bad["status"] == "FAILED" and bad["sample"] == 1, bad)
        before, after = bad["trace"]
        check((before["x"], before["y"], after["q"]) ==
              (x.encode(a), y.encode(b), q.encode(expected[a, b])), bad)
        return len(expected)
    except Exception:
        print(f"case {case} ({op})\n{sv.read_text()}", file=sys.stderr)
        raise


def main():
    exe = Path(sys.argv[1]).resolve()
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 100
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    rng = random.Random(seed)
    choices = [*BINARY, *("unary" + op for op in UNARY), "ternary", "concat", "repeat",
               "signed", "unsigned", "unsized", "cast", "copy", "slice", "patch"]

    def word(low, high):
        size = rng.randint(low, high)
        return Word(size, bool(rng.getrandbits(1)), rng.randint(-3, 3) if size > 1 else 0,
                    rng.choice([-1, 1]))

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        pairs = 0
        for case in range(count):
            if case % len(choices) == 0:
                rng.shuffle(choices)
            op = choices[case % len(choices)]
            x = word(2 if op == "slice" else 1, 3)
            y = word(1, 3)
            q = word(2 if op == "patch" else 1, 6)
            pairs += run(exe, work, rng, case, x, y, q, op)
    print(f"{count} designs, {pairs} input pairs, {count} failure traces (seed {seed})")


if __name__ == "__main__":
    main()
