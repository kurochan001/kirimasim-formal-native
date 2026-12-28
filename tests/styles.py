# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Forms of older and of large designs: event lists, streams, arrays as inputs and others.

A block with an event list must agree with always_comb if the list has every bit that the
block reads, and must be rejected as soon as one of them is missing. The test knows these
bits because it builds the expressions. In the same way it knows which bits of a vector
have a driver and which ones the design reads. Arrays among the inputs are compared with
the same words in one vector, and streams with a list of single bits.
"""
import argparse
import itertools
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from combinational import test
from random_diff import check

TOOL = Path(__file__).resolve().parents[1] / "tools" / "replay.py"
SAFE, FAILED, REJECTED = 0, 1, 2


def rejection(exe, source, message, *args):
    """The design must be rejected for this reason."""
    with tempfile.TemporaryDirectory() as tmp:
        path, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        path.write_text(source)
        r = subprocess.run([exe, *(args or ("m", "3")), path, out], capture_output=True, text=True,
                           timeout=60)
        check(r.returncode == REJECTED and message in r.stderr and not out.exists(),
              (source, message, r))


# Signals for event lists, by their bits from the right. "p" is a packed array of rows.
SIGNALS = {"a": 4, "p": 6, "i": 2, "w": 3}
DECLARED = ("module m(input logic clk, input logic [3:0] a, input logic [1:0][2:0] p, "
            "input logic [2:1] i, input logic [2:0] d);\n"
            "  struct packed {{ logic f; logic [1:0] g; }} w; assign w = d;\n{}endmodule")
PIECES = {
    "a": [("a", 0, 4), *((f"a[{n}]", n, 1) for n in range(4)), ("a[2:1]", 1, 2),
          ("a[1 +: 3]", 1, 3), ("a[2 -: 2]", 1, 2)],
    "p": [("p", 0, 6), ("p[1]", 3, 3), ("p[0]", 0, 3), ("p[1][2:1]", 4, 2), ("p[0][1]", 1, 1)],
    "i": [("i", 0, 2), ("i[1]", 0, 1), ("i[2]", 1, 1)],
    "w": [("w", 0, 3), ("w.f", 2, 1), ("w.g", 0, 2), ("w.g[1]", 1, 1),
          ("w.g[0]", 0, 1)],
}


class Block:
    """Statements of a combinational block with the set of bits that they read."""

    def __init__(self, rng):
        self.rng, self.reads = rng, set()

    def read(self, name, first, count):
        self.reads |= {(name, bit) for bit in range(first, first + count)}

    def term(self, depth=2):
        rng = self.rng
        kind = rng.randrange(8 if depth else 2)
        if kind < 2:
            name = rng.choice(list(PIECES))
            text, first, count = rng.choice(PIECES[name])
            self.read(name, first, count)
            return f"{rng.choice(['^', '|', '&', '~^'])}{text}"
        if kind == 2:  # The whole vector counts, and the index as well.
            self.read("a", 0, 4)
            self.read("i", 0, 2)
            return rng.choice(["a[i]", "a[i -: 1]"])
        if kind == 3:  # Only one row can be selected.
            row = rng.randrange(2)
            self.read("p", 3 * row, 3)
            self.read("i", 0, 1)
            return f"p[{row}][i[1]]"
        if kind == 4:
            return f"({self.term(depth - 1)} ? {self.term(depth - 1)} : {self.term(depth - 1)})"
        if kind == 5:
            return f"f({self.term(depth - 1)}, {self.term(depth - 1)})"
        return f"({self.term(depth - 1)} {rng.choice('&|^')} {self.term(depth - 1)})"

    def statement(self, depth=2):
        rng = self.rng
        kind = rng.randrange(6 if depth else 2)
        if kind < 2:
            return f"{{0}}[{rng.randrange(4)}] {rng.choice(['', '^', '|'])}= {self.term()};"
        if kind == 2:  # The index of the target is read too.
            self.read("i", 0, 2)
            return f"{{0}}[i] = {self.term()};"
        if kind == 3:
            return (f"if ({self.term()}) begin {self.statement(depth - 1)} end "
                    f"else {self.statement(depth - 1)}")
        if kind == 4:
            self.read("i", 0, 2)
            return (f"case (i) 1: {self.statement(depth - 1)} 2: {self.statement(depth - 1)} "
                    f"default: ; endcase")
        self.read("a", 0, 4)
        return "for (int k = 0; k < 4; k++) begin if (a[k]) {0}[k] = " + self.term() + "; end"


def listed(rng, bits):
    """An event list with exactly these bits."""
    entries, left = [], set(bits)
    while left:
        name, bit = rng.choice(sorted(left))
        fits = [(text, first, count) for text, first, count in PIECES[name]
                if first <= bit < first + count
                and all((name, b) in bits for b in range(first, first + count))]
        if not fits:  # No piece ends here, so name the single bit.
            fits = [({"p": f"p[{bit // 3}][{bit % 3}]"}[name], bit, 1)]
        text, first, count = rng.choice(fits)
        entries.append(text)
        left -= {(name, b) for b in range(first, first + count)}
    rng.shuffle(entries)
    return rng.choice([" or ", ", "]).join(entries)


def differs(sim, rng, design):
    """Change single inputs in the simulator. Whether the two blocks ever disagree."""
    bits = [*(f"a[{n}]" for n in range(4)), *(f"p[{n // 3}][{n % 3}]" for n in range(6)),
            "i[1]", "i[2]", *(f"d[{n}]" for n in range(3))]
    steps = [f"    #1 {rng.choice(bits)} ^= 1; "
             "#1 if (dut.y !== dut.z) $display(\"DIFFERENT\");" for _ in range(150)]
    bench = "\n".join(["", "module tb; logic clk = 0; logic [3:0] a; logic [1:0][2:0] p; "
                       "logic [2:1] i; logic [2:0] d;", "  m dut(.*);", "  initial begin",
                       "    {a, p, i, d} = 0; #1 {a, p, i, d} = '1; #1 {a, p, i, d} = 15'd"
                       f"{rng.getrandbits(15)};", *steps, '    $display("DONE");', "  end",
                       "endmodule", ""])
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "tb.sv").write_text(design + bench)
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb", "tb.sv"],
                           cwd=tmp, capture_output=True, text=True, timeout=60)
    check(r.returncode == 0 and "DONE" in r.stdout, (design + bench, r))
    return "DIFFERENT" in r.stdout


def event_lists(exe, rng, count, sim):
    different = 0
    function = "  function logic f(input logic a, input logic b); return a & ~b; endfunction\n"
    for _ in range(count):
        block = Block(rng)
        body = " ".join(["{0} = 0;", *(block.statement() for _ in range(rng.randint(1, 3)))])
        same = ("  logic [3:0] y, z;\n  always @({}) begin " + body.format("y") + " end\n"
                "  always_comb begin " + body.format("z") + " end\n"
                "  same: assert property (@(posedge clk) y == z);\n"
                "  hit: cover property (@(posedge clk) y == z);\n")
        if not block.reads:
            continue
        design = DECLARED.format(function + same.format(listed(rng, block.reads)))
        test(exe, design, SAFE)
        if sim:
            check(not differs(sim, rng, design), design)
        gone = rng.choice(sorted(block.reads))
        rest = block.reads - {gone}
        if rest:
            broken = DECLARED.format(function + same.format(listed(rng, rest)))
            rejection(exe, broken, f"the event list of the block lacks {gone[0]}")
            different += bool(sim) and differs(sim, rng, broken)
    if sim:
        print(f"{count} blocks agree with always_comb in the simulator, "
              f"{different} do not without one bit of their event list")


def event_list_forms(exe):
    head = "module m(input logic clk, a, input logic [3:0] d, input logic [1:0] i); logic y;\n"
    tail = "\np: assert property (@(posedge clk) {}); endmodule"

    def safe(body, claim):
        test(exe, head + body + tail.format(claim), SAFE)

    def fails(body, message):
        rejection(exe, head + body + tail.format("a == a"), message)
    safe("always @(a) y = !a;", "y == !a")
    safe("always @(a, d) begin y = 0; if (a) y = ^d; end", "y == (a && ^d)")
    # A block may read what it has assigned before, and its own variables.
    safe("logic t; always @(a or d[2]) begin t = a ^ d[2]; y = !t; end", "y == (a ~^ d[2])")
    safe("always @(d) begin : own integer k; y = 0; for (k = 0; k < 4; k = k + 1) y = y ^ d[k]; "
         "end", "y == ^d")
    safe("localparam N = 2; always @(d[N]) y = d[N];", "y == d[2]")
    safe("logic q; always_ff @(posedge clk) q <= a; always @(q or a) y = q & a;", "y == (q & a)")
    # A change of another element would not start the block.
    fails("always @(d[i] or i) y = d[i];", "expected signals in an event list")
    fails("always @(^d) y = ^d;", "expected signals in an event list")
    fails("always @(d[1:0]) y = ^d;", "the event list of the block lacks d")
    fails("always @(a) begin y = 0; if (a) y = d[0]; end", "the event list of the block lacks d")
    fails("always @(a) begin y = 0; case (i) 1: y = a; default: ; endcase end",
          "the event list of the block lacks i")
    fails("logic t, u; assign u = d[0]; always @(a) begin t = a; y = t ^ u; end",
          "the event list of the block lacks u")
    fails("always @(a or posedge a) y = a;", "expected posedge or negedge of a clock")
    fails("always @(a iff d[0]) y = a;", "only @(posedge clk) is supported")
    # Without a value on every path the block holds the old one, which can be anything.
    latch = "always @(a or d) if (a) y = d[0];"
    safe(latch, "!a || y == d[0]")
    test(exe, head + latch + tail.format("a || !y"), FAILED)
    # A check in the block counts at every sample. What only it reads has to be in the list too.
    test(exe, head + "always @(a or d) if (a) begin y = d[0]; k: assert (d[1] || a); end" +
         tail.format("1"), SAFE)
    fails("always @(a or d[0]) if (a) begin y = d[0]; k: assert (d[1]); end",
          "the event list of the block lacks d")
    fails("always @(a) if (a) y = d[0];", "the event list of the block lacks d")
    fails("function logic f(input logic v); return v ^ d[0]; endfunction always @(a) y = f(a);",
          "a function may use only its arguments and its own variables: d")
    words = "logic q [2]; always_ff @(posedge clk) begin q[0] <= a; q[1] <= a; end "
    fails(words + "always @(q[0]) y = q[0];", "expected signals in an event list")
    fails(words + "always @(a) y = q[a];", "for a block that reads a memory")


# What a block can read, whether that changes at time 0, and whether it has a value before.
STARTS = """module child(input logic clk, output logic q);
  logic n = 0; initial q = 0;
  always @(posedge clk) begin q <= !q; n <= q; end
endmodule
module m(input logic clk, a);
  logic q = 0, s, r, c, o, other; wire w = q; logic memory [2] = '{0, 1};
  initial s = 0;
  always @(posedge clk) begin q <= a; s <= a; r <= a; memory[a] <= q; end
  always_comb c = q;
  child u(.clk, .q(o)), v(.clk, .q(other));
"""
SOURCES = {"a": (True, True), "w": (True, True), "c": (True, True), "o": (True, True),
           "q": (False, True), "s": (False, True), "v.n": (False, True),
           "memory[1]": (False, True), "r": (False, False)}


def starts(exe, sim):
    """A block with events must run at time 0, unless all that it reads is unknown there."""
    blocks, lines = [], []
    for names in [(), *itertools.combinations(SOURCES, 1), *itertools.combinations(SOURCES, 2)]:
        value = f"^{{1'b1{''.join(', ' + name for name in names)}}}"
        runs = any(SOURCES[name][0] for name in names)
        known = any(SOURCES[name][1] for name in names)
        lists = ["always @*"]
        if names and "memory[1]" not in names:
            lists.append(f"always @({' or '.join(names)})")
        for events in lists:
            design = (f"{STARTS}  logic y; {events} y = {value};\n"
                      f"  p: assert property (@(posedge clk) y == {value});\nendmodule\n")
            if runs or (names and not known):
                test(exe, design, SAFE)
            else:
                rejection(exe, design, "expected always_comb for a block that nothing starts at "
                                       "time 0")
            # The order of an initial block and the others is open. Nothing is known about r.
            if "s" not in names and "r" not in names:
                lines.append(f"  logic y{len(blocks)}; {events} y{len(blocks)} = {value};")
                blocks.append((events, names, runs))
            test(exe, design.replace(events, "always_comb"), SAFE)
    # Another process drives the bit that the block reads, or nothing drives the bit beside it.
    # A port changes like a wire, and a list can have more signals than the block reads.
    head = "module m(input logic clk, a); logic q = 0; always_ff @(posedge clk) q <= a; "
    for body in ("logic y; always @(q or a) y = q; p: assert property (@(posedge clk) y == q); "
                 "endmodule",
                 "logic [1:0] v; logic y; assign v[0] = q; always @* y = v[0] ^ q; "
                 "p: assert property (@(posedge clk) !y); endmodule",
                 "logic [1:0] y; assign y[0] = q; always @* y[1] = y[0]; p: assert property "
                 "(@(posedge clk) y[1] == q); endmodule",
                 "logic y; pass u(.d(q), .z(y)); p: assert property (@(posedge clk) y == q); "
                 "endmodule module pass(input var logic d, output logic z); always @* z = d; "
                 "endmodule"):
        test(exe, head + body, SAFE)
    # Its own results do not start a block.
    rejection(exe, head + "logic v, y; always @* begin v = q; y = v; end p: assert property "
              "(@(posedge clk) y == q); endmodule", "a block that nothing starts at time 0")
    if not sim:
        return
    bench = "\n".join(["endmodule", "module tb; logic clk = 0, a = 0; m dut(.*); initial begin #1;",
                       *(f'  $display("%b", dut.y{n});' for n in range(len(blocks))), "end",
                       "endmodule", ""])
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "tb.sv").write_text("\n".join([STARTS, *lines, bench]))
        r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb", "tb.sv"],
                           cwd=tmp, capture_output=True, text=True, timeout=60)
    values = [line for line in r.stdout.splitlines() if line in ("0", "1", "x")]
    check(len(values) == len(blocks), r)
    for value, (events, names, runs) in zip(values, blocks):
        check((value != "x") == runs, (events, names, runs, value))


def streams(exe, rng, count):
    """Compare each stream with the bits that it should have, written one by one."""
    names = [("a", 5), ("b", 3), ("c", 8)]
    lines = []
    for number in range(count):
        parts = [rng.choice(names) for _ in range(rng.randint(1, 3))]
        bits = [f"{name}[{n}]" for name, width in parts for n in reversed(range(width))]
        size = rng.choice([1, 2, 3, 4, 7, 8, 9, 30])
        if rng.random() < 0.7:
            cut = [bits[max(0, end - size):end] for end in range(len(bits), 0, -size)]
            wanted, operator = [bit for group in cut for bit in group], "<<"
        else:
            wanted, operator = bits, ">>"
        slice_size = "byte" if size == 8 and rng.random() < 0.5 else str(size)
        width = len(bits) + rng.choice([0, 0, 1, 5])
        sign = rng.choice(["", "signed "])
        wanted += ["1'b0"] * (width - len(bits))
        text = f"{{{operator}{slice_size}{{{', '.join(name for name, _ in parts)}}}}}"
        lines += [f"  logic {sign}[{width - 1}:0] s{number}; assign s{number} = {text};",
                  f"  p{number}: assert property (@(posedge clk) s{number} == "
                  f"{{{', '.join(wanted)}}});"]
    head = ("module m(input logic clk, input logic [4:0] a, input logic [2:0] b, "
            "input logic [7:0] c);")
    test(exe, "\n".join([head, *lines, "endmodule"]), SAFE)
    # A wrong order must show.
    test(exe, head + " wire [4:0] y = {<<{a}}; p: assert property (@(posedge clk) y == a); "
                     "endmodule", FAILED)
    rejection(exe, head + " logic [4:0] y; always_comb {<<{y}} = a; "
                          "p: assert property (@(posedge clk) y == 0); endmodule", "")


def undriven(exe, rng, count):
    """Bits without a driver are allowed until something reads one of them."""
    for _ in range(count):
        width, clocked = rng.randint(2, 5), rng.random() < 0.4
        driven = set(rng.sample(range(width), rng.randint(1, width - 1)))
        missing = rng.choice(sorted(set(range(width)) - driven))
        name = "w"
        if clocked:  # Words of a memory
            lines = [f"  logic w [{width}];"] + [
                f"  always_ff @(posedge clk) w[{n}] <= x[{n % 2}];" for n in sorted(driven)]
            claims = [f"1 |=> w[{n}] == $past(x[{n % 2}])" for n in sorted(driven)]
            message = f"undriven signal: w[{missing}]"
        else:
            kind = rng.choice(["vector", "array", "struct"])
            if kind == "vector":
                lines = [f"  logic [{width - 1}:0] w;"]
                # Neighbors without a driver have one name.
                low = high = missing
                while high + 1 < width and high + 1 not in driven:
                    high += 1
                while low and low - 1 not in driven:
                    low -= 1
            elif kind == "array":
                lines = [f"  logic w [{width}];"]
            else:
                fields = " ".join(f"logic b{n};" for n in reversed(range(width)))
                lines, name = [f"  struct packed {{ {fields} }} w;"], "w.b"
            at = (lambda n: f"w.b{n}") if name == "w.b" else (lambda n: f"w[{n}]")
            lines += [rng.choice(["  assign {0} = {1};", "  always_comb {0} = {1};"]).format(
                at(n), f"x[{n % 2}]") for n in sorted(driven)]
            claims = [f"{at(n)} == x[{n % 2}]" for n in sorted(driven)]
            message = "undriven signal: " + (
                f"w[{high}:{low}]" if kind == "vector" and high > low else at(missing))
        design = "\n".join(["module m(input logic clk, input logic [1:0] x);", *lines, *(
            f"  p{n}: assert property (@(posedge clk) {claim});"
            for n, claim in enumerate(claims))])
        report = test(exe, design + "\nendmodule", SAFE)
        shown = {f"w[{n}]" for n in driven} if clocked else set()
        check(set(report["signals"]) == {"x"} | shown, (design, report["signals"]))
        bit = f"w.b{missing}" if name == "w.b" else f"w[{missing}]"
        # A wire that nothing reads may have such a bit.
        check(test(exe, f"{design}\n  wire r = {bit};\nendmodule", SAFE) == report, design)
        for read in (f"  wire r = {bit}; c: cover property (@(posedge clk) r);",
                     f"  c: cover property (@(posedge clk) {bit});"):
            rejection(exe, f"{design}\n{read}\nendmodule", message)
        if name == "w" and width <= 4:  # The index can select every bit.
            rejection(exe, design + "\n  wire r = w[x];\n  c: cover property (@(posedge clk) r);\n"
                      "endmodule", message.partition("[")[0])


def input_arrays(exe, rng, count, sim):
    """Read an array and the same words in a vector, and compare."""
    for _ in range(count):
        width = rng.randint(1, 3)
        ranges = []
        for size in rng.choice([(2,), (4,), (3,), (2, 2), (4, 2)]):
            low = rng.choice([0, 0, 1, -1])
            ranges.append(rng.choice([(low, low + size - 1), (low + size - 1, low)]))
        places = [()]
        for left, right in ranges:
            places = [p + (n,) for p in places for n in range(min(left, right),
                                                              max(left, right) + 1)]
        bounds = "".join(f" [{left}:{right}]" for left, right in ranges)

        def at(place):
            return "d" + "".join(f"[{n}]" for n in place)
        bits = 2 * len(ranges)
        total = width * len(places)
        words = ", ".join(at(place) for place in reversed(places))
        # The value of an index as the design sees it.
        select = "".join(f"[int'(i[{2 * k + 1}:{2 * k}]) + ({min(r)})]"
                         for k, r in enumerate(ranges))
        cases = []
        for number, place in enumerate(places):
            index = sum((n - min(r)) << 2 * k for k, (n, r) in enumerate(zip(place, ranges)))
            cases.append(f"{bits}'d{index}: begin known = 1; want = flat[{number * width} +: "
                         f"{width}]; end")
        child = ("module part(input logic [{0}:0] d{1}, input logic [{2}:0] i, "
                 "output logic [{0}:0] y); assign y = d{3}; endmodule\n").format(
                     width - 1, bounds, bits - 1, select)
        through = rng.choice([f"assign y = d{select};", "part u(.*);",
                              f"logic [{width - 1}:0] c{bounds}; assign c = d; "
                              f"assign y = c{select};"])
        design = child + "\n".join([
            f"module m(input logic clk, input logic [{width - 1}:0] d{bounds}, "
            f"input logic [{bits - 1}:0] i, input logic [{width - 1}:0] seen);",
            f"  logic [{total - 1}:0] flat; assign flat = {{{words}}};",
            f"  logic [{width - 1}:0] y, want, q = 0; logic known;",
            f"  {through}",
            f"  always_comb begin known = 0; want = 0; case (i) {' '.join(cases)} default: ; "
            "endcase end",
            f"  always_ff @(posedge clk) q <= d{select};",
            f"  logic was = 0; logic [{width - 1}:0] last = 0;",
            "  always_ff @(posedge clk) begin was <= known; last <= want; end",
            "  same: assert property (@(posedge clk) known |-> y == want);",
            "  next: assert property (@(posedge clk) was |-> q == last);",
            "  bad: assert property (@(posedge clk) !(was && known && y != last && y == seen));",
            "endmodule"])
        report = test(exe, design, FAILED, depth=4, options=("--details",))
        status = {goal["id"]: goal["status"] for goal in report["properties"]}
        check(status == {"same": "BOUNDED_SAFE", "next": "BOUNDED_SAFE", "bad": "FAILED"},
              (design, status))
        check(report["arrays"] == {"d": [list(r) for r in ranges]}, (design, report["arrays"]))
        check({n for n, meta in report["signals"].items() if meta["kind"] == "input"}
              == {"i", "seen", *map(at, places)}, (design, report["signals"]))
        replay(design, report, "bad", sim)


def replay(design, report, label, sim, broken=None):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "design.sv").write_text(design)
        (root / "report.json").write_text(json.dumps(report))
        command = [sys.executable, "-B", TOOL, root / "report.json", label, root / "wave"]
        if sim:
            command += ["--sim", sim, "--source", root / "design.sv"]
        r = subprocess.run(command, capture_output=True, text=True, timeout=120)
        if broken:
            check(r.returncode != 0 and broken in r.stderr, (broken, r))
        else:
            check(r.returncode == 0, (design, r))


def input_array_forms(exe, sim):
    pair = "module m(input logic clk, x, input logic rst [2:1], input logic [1:0] d [2]);\n"
    design = pair + """  logic q = 0;
  always_ff @(posedge clk or negedge rst[1]) if (!rst[1]) q <= 0; else q <= x;
  // Without a pulse between the edges, q is 1 here.
  logic was = 0; always_ff @(posedge clk) was <= x && rst[1];
  logic [1:0] sum; always_comb begin sum = 0; foreach (d[k]) sum += d[k]; end
  // The simulator has no elements of arrays in properties.
  wire bad = was && !q && rst[1], same = sum == 2'(d[0] + d[1]);
  a: assert property (@(posedge clk) !bad);
  b: assert property (@(posedge clk) same);
endmodule"""
    report = test(exe, design, FAILED, depth=4, options=("--details",))
    status = {goal["id"]: goal["status"] for goal in report["properties"]}
    check(status == {"a": "FAILED", "b": "BOUNDED_SAFE"}, report)
    pulses = [p["input"] for g in report["properties"] for p in g.get("reset_pulses", [])]
    check(set(pulses) == {"rst[1]"}, report)
    replay(design, report, "a", sim)
    # Evidence that does not fit is rejected.
    for change, message in ((lambda r: r.pop("arrays"), "missing array"),
                            (lambda r: r["arrays"].update(d=[[0, 2]]), "invalid elements of d"),
                            (lambda r: r["arrays"].update(d=[[0, 0]]), "missing array"),
                            (lambda r: r["arrays"].update(d=[[0, 9999]]), "invalid array d"),
                            (lambda r: r["arrays"].update({"d;": [[0, 1]]}), "invalid array"),
                            (lambda r: r["signals"]["d[1]"].update(signed=True),
                             "invalid elements of d")):
        broken = json.loads(json.dumps(report))
        change(broken)
        replay(design, broken, "a", None, message)
    # The proofs read arrays as well.
    ring = pair + """  logic [1:0] q = 0; always_ff @(posedge clk)
    if (d[x] == 0) q <= q == 2 ? 0 : q + 1; else if (d[0] == d[1]) q <= 0;
  a: assert property (@(posedge clk) d[1] != d[0] || q != 3);
endmodule"""
    for args in (("--k-induct", "a", "m", "2"), ("--find-invariant", "a", "m")):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "design.sv").write_text(ring)
            r = subprocess.run([exe, *args, "design.sv", "out"], cwd=tmp, capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == SAFE, (ring, r))
    goal = "p: cover property (@(posedge clk) x); endmodule"
    rejection(exe, pair + "assign d[0] = x; " + goal, "")
    rejection(exe, pair.replace("[2]", "[2][129]") + goal, "at most 256 words in an input")
    rejection(exe, pair + "wire v; assign v = d[0][3:2]; " + goal, "")


def port_values(exe, rng, count, sim):
    """Outputs with a first value, inputs with a default, wires that nothing declares and copies
    of something 0 times. The top has the same registers as variables of its own."""
    for _ in range(count):
        width, bits = rng.randint(3, 6), rng.randint(1, 3)
        first = {"q": rng.randrange(1 << width), "one": rng.randrange(2)}
        default = {"en": rng.randrange(2), "k": rng.randrange(1 << bits)}
        words = [rng.randrange(4), rng.randrange(4)]
        zero = rng.randint(0, 2)
        # The parameter Z tells how often to copy a bit. Without any copy the rest remains.
        value = rng.choice([f"{{{{Z{{k[0]}}}}, d[{width - 1}:Z]}}", "{d, {Z{1'b0}}}",
                            f"{width}'({{{{Z{{d[0]}}}}, k, {{Z{{en}}}}}}) + d", "d ^ q"])
        body = (f"if (en) q <= {value}; one <= ^{{{{Z{{one}}}}, d}}; mem[d[0]] <= d[1:0];")
        old = rng.random() < 0.4
        ports = {"clk": "input logic clk", "en": f"input logic en = {default['en']}",
                 "k": f"input logic [{bits - 1}:0] k = {default['k']}",
                 "d": f"input logic [{width - 1}:0] d",
                 "q": f"output logic [{width - 1}:0] q = {first['q']}",
                 "one": f"output logic one = 1'b{first['one']}",
                 "mem": f"output logic [1:0] mem [0:1] = '{{{words[0]}, {words[1]}}}"}
        names = rng.sample(sorted(ports), len(ports))
        if old:
            # A header of the older style has no defaults for inputs.
            used = names
            part = "\n  ".join([f"module part #(parameter Z = 1)({', '.join(names)});",
                                *(ports[name].partition(" = ")[0] + ";"
                                  if name in default else ports[name] + ";" for name in names)])
        else:
            used = [name for name in names if name not in default or rng.random() < 0.5]
            part = (f"module part #(parameter Z = 1)({', '.join(ports[name] for name in names)});")
        connected = [name for name in used if name not in ("q", "one", "mem") or
                     rng.random() < 0.8]
        # Nothing declares "one_bit".
        wires = {"one": "one_bit", "q": "u_q", "mem": "u_mem"}
        links = ", ".join(f".{name}({wires.get(name, name)})" for name in connected)
        given = "\n".join("  " + (f"wire [{bits - 1}:0] {name}_ = " if name == "k" else
                                  f"wire {name}_ = ") + (name if name in used else str(value)) + ";"
                          for name, value in default.items())
        copy = re.sub(r"\bZ\b", str(zero), re.sub(r"\b(en|k)\b", r"\1_", body))
        source = f"""{part}
  always @(posedge clk) begin {body} end
endmodule
module m(input logic clk, en, input logic [{bits - 1}:0] k, input logic [{width - 1}:0] d);
  wire [{width - 1}:0] u_q; wire [1:0] u_mem [0:1];
  part #({zero}) u({links});
{given}
  logic [{width - 1}:0] q = {first['q']}; logic one = {first['one']};
  logic [1:0] mem [0:1] = '{{{words[0]}, {words[1]}}};
  always @(posedge clk) begin {copy} end
"""
        same = {"q": "u_q == q", "one": "one_bit == one",
                "mem": "u_mem[0] == mem[0] && u_mem[1] == mem[1]"}
        both = " && ".join(same[name] for name in same if name in connected) or "1"
        source += (f"  wire both = {both}, start = q == {first['q']} && one == {first['one']};\n"
                   "  a: assert property (@(posedge clk) both);\n"
                   "  c: cover property (@(posedge clk) start && both ##1 q != d);\nendmodule\n")
        report = test(exe, source, SAFE, depth=4, options=("--details",))
        found = {p["id"]: p for p in report["properties"]}
        check(found["a"]["status"] == "BOUNDED_SAFE" and found["c"]["sample"] == 1, (source, found))
        row = found["c"]["trace"][0]
        check(row["u_q" if "q" in connected else "u.q"] == format(first["q"], f"0{width}b"),
              (source, row))
        if sim:
            replay(source, report, "c", sim)


def port_forms(exe):
    head = "module m(input logic clk, input logic [1:0] a, {}\n{}\n" \
           "  p: assert property (@(posedge clk) {}); endmodule"
    for ports, body, goal in (
            # Every value is possible at an input of the top, whatever its default is.
            ("input logic b = 1);", "c: cover property (@(posedge clk) !b);", "1"),
            ("output logic q = 1'bx);", "always_ff @(posedge clk) q <= 0;", "1 |=> !q"),
            # A wire without a declaration has one bit.
            ("output logic q);", "assign w = a; assign q = w;", "q == a[0]"),
            ("output logic [2:0] q);", "assign q = {a, {0{1'bx}}, a[0]};", "q == {a, a[0]}")):
        report = test(exe, head.format(ports, body, goal), SAFE)
        check(all(p["status"] in ("BOUNDED_SAFE", "COVERED") for p in report["properties"]), report)
    for ports, body, message in (
            ("output logic q = 0);", "assign q = a[0];",
             "expected an uninitialized combinational destination: q"),
            ("output logic q = 0);", "sub u(a[0], q); ", "invalid child output destination"),
            ("output logic q = a[0]);", "always_ff @(posedge clk) q <= 0;", ""),
            ("output logic q);", "assign q = {0{a[0]}};", "slang rejected source"),
            ("output logic q);", "assign readi = a[0]; assign q = ready;", "slang rejected source"),
            ("output logic q);", "sub u(a[0], other); assign q = othr;", "slang rejected source"),
            ("output logic [65536:0] q);", "assign q = a;", "expected an integral width in 1..65536")):
        rejection(exe, "module sub(input logic i, output logic o); assign o = i; endmodule\n"
                  + head.format(ports, body, "1"), message)
    # The widest vector that every tool has to support.
    wide = """module m(input logic clk, input logic [65535:0] d);
  logic [65535:0] q = '0; always_ff @(posedge clk) q <= d;
  a: assert property (@(posedge clk) 1 |=> q == $past(d));
  c: cover property (@(posedge clk) q[65535] && !q[65534] ##1 q[40000 +: 16] == 16'hbeef);
endmodule"""
    # A build with sanitizers on a busy computer can need more than the usual 3 s for one query.
    report = test(exe, wide, SAFE, ("--query-timeout-ms", "30000"), depth=3)
    check([p["status"] for p in report["properties"]] == ["BOUNDED_SAFE", "COVERED"], report)
    check(len(report["properties"][1]["trace"][0]["q"]) == 65536, report["signals"])


def modules(exe):
    """Several modules in one file, headers of an older style, parameters and checks."""
    part = "module part(input logic clk, x, output logic y); assign y = !x; {}endmodule\n"
    goal = "c: assert property (@(posedge clk) y == !x); "
    whole = part.format(goal) + ("module m(input logic clk, x, output logic y); part u(.*); "
                                 "endmodule\n")
    other = ("module bench; logic clk = 0, x, y; m dut(.*); initial forever #5 clk = !clk; "
             "endmodule\n")
    test(exe, whole + other, SAFE)
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "design.sv").write_text(whole + other)
        for top, code in (("part", SAFE), ("m", SAFE), ("bench", REJECTED), ("none", REJECTED)):
            r = subprocess.run([exe, top, "3", "design.sv", top], cwd=tmp, capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == code, (top, r))
            if top == "none":
                check("expected a module with the name none" in r.stderr, r)
            elif not code:
                name, = [g["id"] for g in json.loads(
                    (Path(tmp) / top / "report.json").read_text())["properties"]]
                check(name == ("c" if top == "part" else "u.c"), (top, name))

    old = """module cell_(q, d, clk, rst);
  parameter W = 2;
  output [W-1:0] q; input [W-1:0] d; input clk, rst;
  reg [W-1:0] q; wire [W-1:0] d;
  always @(posedge clk or posedge rst) if (rst) q <= 0; else q <= d;
endmodule
module m(clk, rst, d, y);
  input clk, rst; input [2:0] d; output [2:0] y; wire [2:0] y; reg start;
  initial start = 1'b1;
  always @(posedge clk) start <= 1'b0;
  cell_ #(3) u(.clk(clk), .rst(rst), .d(d), .q(y));
  a: assert property (@(posedge clk) disable iff (rst) 1 |=> y == $past(d) && !start);
  b: assert property (@(posedge clk) rst |-> y == 0);
  c: cover property (@(posedge clk) y == 5);
endmodule"""
    test(exe, old, SAFE)
    test(exe, old.replace("q <= d;", "q <= ~d;"), FAILED, depth=4)
    for header, message in (("clk, {a, b}); input clk, a, b;", ""),
                            ("clk, .a(b)); input clk, b;", "only simple input, output and inout"),
                            ("clk, .a(b[0])); input clk; input [1:0] b;",
                             "only simple input, output and inout ports"),
                            ("clk, a); input clk; ref logic a;", "")):
        rejection(exe, f"module m({header} p: assert property (@(posedge clk) 1); endmodule",
                  message)

    head = ("module m #(parameter type T = logic [1:0], parameter string NAME = \"x\", "
            "parameter real R = 0.5, parameter int W = $bits(T)) (input logic clk, input T x);\n")
    kept = " T y; assign y = x; p: assert property (@(posedge clk) x == y); endmodule"
    for body in ("initial assert (W == 2);",
                 "initial begin assert (W == 2) else $fatal(1, \"W\"); end",
                 "if (W != 2) $error(\"W\");", "initial begin : check if (W > 2) $fatal(1); end",
                 "initial begin if (W == 2) $display(\"%s\", NAME); else $finish; end",
                 "initial $display(\"%f\", R);", "initial assume (W == 2);"):
        test(exe, head + body + kept, SAFE)
    for body, message in (
            ("initial assert (W == 3);", "a check in an initial block fails"),
            ("initial begin assert (W > 1); if (W == 2) assert (W == 1) else $fatal(1); end",
             "a check in an initial block fails"),
            ("initial assume (W == 3);", "a check in an initial block fails"),
            ("initial assert (x == 0);", ""), ("initial cover (W == 2);", ""),
            ("initial if (W == 2) $fatal(1);", "unsupported call of $fatal"),
            ("initial if (W == 2) $finish;", "unsupported call of $finish"),
            ("if (W == 2) $error(\"W\");", "slang rejected source"),
            ("wire z = R > 0.1;", "")):
        rejection(exe, head + body + kept, message)


def long_paths(exe):
    """Expressions with thousands of levels, which need more stack than most programs have."""
    n, head = 20000, "module m(input logic clk, input logic [7:0] a, s, output logic [7:0] y);\n"
    chain = (f"wire [{n}:0] c; assign c[0] = a[0]; assign y = c[{n}];\n"
             f"for (genvar i = 0; i < {n}; i++) ")
    # Each design with a value of y that never occurs, and one that does.
    designs = [
        (chain + "assign c[i + 1] = c[i] & a[i % 8];", "a != 255 && y[0]", "y[0]"),
        (chain + "assign c[i + 1] = s[i % 8] ? c[i] : a[i % 7];", "&a && !y[0]", "!y[0]"),
        ("wire [7:0] c0 = a;\n" + "".join(f"wire [7:0] c{i + 1} = ~c{i};\n" for i in range(n)) +
         f"assign y = c{n};", "y != a", "y == 77"),
        (f"always_comb begin y = a; for (int i = 0; i < {n}; i++) y = y | s; end",
         "s[3] && !y[3]", "y == 5"),
        ("assign y = " + "(~" * 5000 + "a" + ")" * 5000 + ";", "y != a", "y == 9"),
    ]
    levels = "".join(f"else if (a[2:0] == {i % 8}) y = {i % 5};\n" for i in range(1, 5000))
    designs.append((f"always_comb if (a[2:0] == 0) y = 0;\n{levels}else y = 9;", "y > 4", "y == 3"))
    for body, never, sometimes in designs:
        report = test(exe, f"{head}{body}\n  p: assert property (@(posedge clk) !({never}));\n"
                           f"  r: cover property (@(posedge clk) {sometimes});\nendmodule\n", SAFE)
        check(report["properties"][1]["status"] == "COVERED", (body[:200], report))
    levels = "".join(f"else if (a == {i}) y = 0;\n" for i in range(25000))
    rejection(exe, f"{head}always_comb if (s == 0) y = 0;\n{levels}else y = 9;\nendmodule\n",
              "slang rejected source")
    rejection(exe, "module n(input logic clk); endmodule\n", "expected a module with the name m")


def tables(exe, rng):
    """Tables with many rows, for which the checker has to change to another solver."""
    more = ("--query-timeout-ms", "30000")
    for style in "case", "unique", "else":
        keys = rng.sample(range(1 << 16), 900)
        rows = {key: rng.randrange(200) for key in keys}
        odd, value = keys[rng.randrange(900)], rng.randrange(200, 256)
        items = [f"a == {key}) y = {entry};" for key, entry in rows.items()]
        text = "if (" + "\nelse if (".join(items) + "\nelse y = 0;" if style == "else" else \
            f"{'unique ' if style == 'unique' else ''}case (a)\n" + \
            "\n".join(f"{key}: y = {entry};" for key, entry in rows.items()) + \
            "\ndefault: y = 0; endcase"
        for wrong in False, True:
            source = ("module m(input logic clk, input logic [15:0] a);\nlogic [7:0] y, q = 0;\n"
                      f"always_comb {text}\nalways_ff @(posedge clk) q <= y;\n"
                      "p: assert property (@(posedge clk) q < 200);\n"
                      f"r: cover property (@(posedge clk) q == {rows[odd]} ##1 q == 0);\n"
                      "endmodule\n")
            if wrong:
                old = f"a == {odd}) y = " if style == "else" else f"\n{odd}: y = "
                check(source.count(old) == 1, (odd, source[:200]))
                source = re.sub(re.escape(old) + r"\d+", f"{old}{value}", source)
            report = test(exe, source, FAILED if wrong else SAFE, more, depth=5)
            p, r = report["properties"]
            check((p["status"], p.get("sample")) ==
                  (("FAILED", 1) if wrong else ("BOUNDED_SAFE", None)), p)
            if wrong:
                check(int(p["trace"][0]["a"], 2) == odd and int(p["trace"][1]["q"], 2) == value,
                      (odd, value, p))
            entries = rows | ({odd: value} if wrong else {})
            if rows[odd] in entries.values():
                check(r["status"] == "COVERED" and r["sample"] in (1, 2), r)
                values = [int(frame["q"], 2) for frame in r["trace"]]
                read = [entries.get(int(frame["a"], 2), 0) for frame in r["trace"]]
                check(values == [0, *read[:-1]] and values[-2:] == [rows[odd], 0], (values, read))
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "m.sv"
                path.write_text(source)
                out = Path(tmp) / "out"
                r = subprocess.run([exe, "--k-induct", "p", "m", "2", path, out, *more],
                                   capture_output=True, text=True, timeout=60)
                check(r.stdout.strip() == ("BASE_FAILED" if wrong else "ALL_UNSAT"), r)


def members(exe):
    """Processes that drive different members or elements, also by a variable index."""
    head = ("module m(input logic clk, input logic [1:0] x, i); "
            "typedef struct packed { logic [3:0] a, b; logic c; } t; t s; logic [1:0][3:0] v;\n")
    goal = " p: assert property (@(posedge clk) {}); endmodule"
    test(exe, head + "always_ff @(posedge clk) s.a[i] <= x[0]; always_ff @(posedge clk) begin "
                     "s.b <= x; s.c <= 0; end"
         + goal.format("1 |=> s.a[$past(i)] == $past(x[0]) && s.b == $past(x)"), SAFE)
    test(exe, head + "always_ff @(posedge clk) v[0][i] <= x[0]; "
                     "always_ff @(posedge clk) v[1] <= x;"
         + goal.format("1 |=> v[0][$past(i)] == $past(x[0]) && v[1] == $past(x)"), SAFE)
    test(exe, head + "always_comb begin s.a = 0; s.a[i] = x[0]; end always_comb begin s.b = x; "
                     "s.c = s.a[0]; end" + goal.format("s.a == x[0] << i && s.b == x"), SAFE)
    rejection(exe, head + "always_comb begin s.a = 0; s.a[i] = x[0]; end assign s.a[3] = 0;"
              + goal.format("x == x"), "multiple combinational drivers for s")
    for body in ("always_ff @(posedge clk) s.a[i] <= x[0]; always_ff @(posedge clk) begin "
                 "s.a[3] <= 0; s.b <= x; s.c <= 0; end",
                 "always_ff @(posedge clk) s <= x; always_ff @(posedge clk) s.c <= 0;"):
        rejection(exe, head + body + goal.format("s == s"), "multiple drivers for s")
    rejection(exe, head + "always_ff @(posedge clk) v[i[0]][1] <= x[0]; "
                          "always_ff @(posedge clk) v[1][1] <= 1;" + goal.format("v == v"),
              "multiple drivers for v")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=25)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, sim, rng = args.exe.resolve(), args.sim and args.sim.resolve(), random.Random(args.seed)
    modules(exe)
    members(exe)
    long_paths(exe)
    tables(exe, rng)
    event_list_forms(exe)
    starts(exe, sim)
    input_array_forms(exe, sim)
    event_lists(exe, rng, args.count, sim)
    streams(exe, rng, args.count)
    undriven(exe, rng, args.count)
    input_arrays(exe, rng, args.count, sim)
    port_forms(exe)
    port_values(exe, rng, args.count, sim)
    print(f"{args.count} random designs each with event lists, streams, bits without a driver, "
          f"arrays as inputs and first values of ports passed, witnesses {'replayed' if sim else 'exported'}")


if __name__ == "__main__":
    main()
