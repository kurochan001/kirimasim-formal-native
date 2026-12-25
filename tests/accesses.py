# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Compare the search that follows the accesses to a memory with one over all of its words.

The checker uses a register for each word if a disable iff reads the memory. An assertion that
always holds, but has such a condition, must therefore not change any other result."""
import argparse
import json
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from random_diff import check

# A few random designs assign no value to some word.
REASONS = ("undriven signal", "undriven state bit", "no address selects a word")
WORDS = "  words: assert property (@(posedge clk) disable iff (^{word}) 1'b1);\n"


class Design:
    """Random writes and reads of one memory with up to three dimensions."""
    # Whether all words have the same first value.
    uniform = False

    def __init__(self, rng):
        self.rng = rng
        self.width = rng.randint(1, 5)
        self.ranges = [self.span() for _ in range(rng.choice([1, 1, 2, 3]))]
        self.values = ["d", "e"]
        rows = "".join("[{}:{}]".format(*self.declared(i)) for i in range(len(self.ranges)))
        kind = "logic" + (f" [{self.width - 1}:0]" if self.width > 1 else "")
        count = abs(self.ranges[0][0] - self.ranges[0][1]) + 1
        first = rng.choice(["", "", f" = '{{default: {rng.randrange(1 << self.width)}}}",
                            f" = '{{{', '.join(str(i % 2) for i in range(count))}}}"])
        if len(self.ranges) > 1 or self.uniform and "default" not in first:
            first = ""
        lines = [f"  {kind} mem {rows}{first};",
                 f"  {kind} r0{rng.choice(['', ' = 0'])}, r1, last; logic [2:0] p = 0;",
                 f"  wire {kind[5:]} now = {self.word()};"]
        self.values += ["r0", "now"]
        # The first write can reach every word.
        every = self.at(['x' if min(span) < 0 else rng.choice(['x', "4'(a) + b"])
                         for span in self.ranges])
        self.writes = [(self.guard(), f"{every} <= {self.value()};")]
        self.writes += [(self.guard(), self.target()) for _ in range(rng.randint(0, 2))]
        rng.shuffle(self.writes)
        self.reads = [("1", self.word()), (self.guard(), self.word())]
        body = [f"if ({guard}) {target}" for guard, target in self.writes]
        body += [f"if ({guard}) r{i} <= {word};" for i, (guard, word) in enumerate(self.reads)]
        body += [f"if (we) last <= {rng.choice(self.values)};", "p <= p + 3'(v);"]
        lines += ["  always_ff @(posedge clk) begin", *("    " + line for line in body), "  end"]
        if rng.randrange(3) == 0:
            lines.append("  logic s; always_ff @(posedge clk or posedge rst) "
                         f"if (rst) s <= 0; else s <= {self.guard()};")
            self.reset = "disable iff (rst) "
        else:
            lines.append("  wire s = v;")
            self.reset = rng.choice(["", "", "disable iff (rst) "])
        self.goals = [self.goal(i) for i in range(4)]
        # These always hold.
        for i, (guard, word) in enumerate(self.reads):
            self.goals.append(f"  read{i}: assert property (@(posedge clk) {guard} |=> "
                              f"r{i} == $past({word}));")
        idle = " && ".join(f"!({guard})" for guard, _ in self.writes)
        self.goals.append(f"  idle: assert property (@(posedge clk) {idle} |=> "
                          f"$stable({self.fixed()}));")
        if rng.randrange(3) == 0:
            self.goals.append(f"  legal: assume property (@(posedge clk) {self.condition()});")
        self.lines = lines

    def span(self):
        low = self.rng.choice([0, 0, 0, 1, -2])
        high = low + self.rng.choice([1, 2, 3, 3, 4, 7])
        return self.rng.choice([(low, high), (high, low)])

    def declared(self, dimension):
        return self.ranges[dimension]

    def at(self, indices):
        return "mem" + "".join(f"[{index}]" for index in indices)

    def index(self, left, right):
        """An address that may be constant and may select no word."""
        low, high = sorted((left, right))
        form = self.rng.randrange(8)
        if form == 0:
            return str(self.rng.randint(low, high))
        if form == 1:
            return self.rng.choice(["p", "p + 1", "4'(a) + b"])
        if low < 0:
            return self.rng.choice(["$signed(a)", "$signed({1'b0, b}) - 2", "x"])
        return self.rng.choice(["a", "b", "a", "b", "a[1:0]", "a ^ b", "x", "$signed(b)"])

    def fixed(self):
        return self.at([self.rng.randint(*sorted(span)) for span in self.ranges])

    def word(self):
        return self.at([self.index(*span) for span in self.ranges])

    def value(self):
        value = self.rng.choice([*self.values, self.word()])
        return self.rng.choice([value, value, f"~{value}", f"{value} + 1'b1"])

    def guard(self):
        return self.rng.choice(["we", "we", "v", "we && v", "1", "p[0]", f"{self.word()} == d"])

    def target(self):
        word, width = self.word(), self.width
        form = self.rng.randrange(6)
        if width > 1 and form == 0:
            return f"{word}[{self.rng.randrange(width)}] <= {self.value()} >> 1;"
        if width > 2 and form == 1:
            return f"{word}[{width - 1}:1] <= {self.value()};"
        if width == 4 and form < 4:
            return f"{word}[b[1:0]] <= v;"
        return f"{word} <= {self.value()};"

    def condition(self):
        number = self.rng.randrange(1 << self.width)
        return self.rng.choice([f"now != {number}", f"!we || d != {number}", "a != b",
                                f"r0 != {number} || v", "!(we && v)", f"{self.word()} != d"])

    def goal(self, i):
        number = self.rng.randrange(1 << self.width)
        body = self.rng.choice([
            f"r0 == {number}", f"r1 == {number} && now == {self.rng.randrange(1 << self.width)}",
            f"now == {number} ##1 now != $past(now) ##1 r0 == last", f"{self.word()} == last",
            f"we && a == b ##1 !we && {self.word()} == {number} ##1 r0 != r1",
            f"we |=> {self.word()} == $past(d)", f"!we |=> $stable({self.word()})",
            f"s && p == {self.rng.randrange(6)} ##[0:2] {self.word()} == {number}",
            f"we && a == 1 |=> ##1 r0 == {number} || {self.condition()}"])
        kind = "assert" if "|=>" in body or "||" in body or self.rng.random() < .2 else "cover"
        return f"  g{i}: {kind} property (@(posedge clk) {self.reset}{body});"

    def source(self, words):
        kind = f"logic [{self.width - 1}:0]" if self.width > 1 else "logic"
        return "\n".join([
            f"module m(input logic clk, rst, we, v, input logic [2:0] a, b, input logic signed "
            f"[3:0] x, input {kind} d, e);", *self.lines, *self.goals,
            WORDS.format(word=self.fixed()) if words else "", "endmodule"])


def results(report):
    # Whether a witness needs an unknown value can depend on the path that was found first.
    goals = {p["id"]: (p["status"], p.get("sample"))
             for p in report["properties"] if p["id"] != "words"}
    return goals, report.get("first_illegal")


def run(exe, source, depth):
    """Return the report, or nothing if the design is rejected for a known reason."""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(source)
        p = subprocess.run([exe, "--details", "--query-timeout-ms", "60000", "m", str(depth), sv,
                            out], capture_output=True, text=True, timeout=120)
        if p.returncode == 2 and not out.exists():
            check(any(reason in p.stderr for reason in REASONS), (source, p.stderr))
            return None
        check(p.returncode in (0, 1, 2, 4), (source, p))
        return json.loads((out / "report.json").read_text())


def compare(exe, rng, depth, counts):
    design = Design(rng)
    seen = []
    for words in (False, True):
        source = design.source(words)
        report = run(exe, source, depth)
        if report is None:
            return False
        seen.append(results(report))
        for p in report["properties"]:
            size = len(report["signals"])
            check(all(len(row) == size for row in p.get("trace", ())), (source, p))
    check(seen[0] == seen[1], (design.source(False), seen))
    for status, _ in seen[0][0].values():
        counts[status] = counts.get(status, 0) + 1
    return True


def directed(exe):
    """Goals about written data for which a search over the words would take minutes."""
    head = """module m(input logic clk, we, input logic [9:0] a, b, input logic [3:0] be,
        input logic [31:0] d);
      logic [31:0] mem [1024], q; logic [31:0] last; logic [9:0] at; logic seen = 0;
      always_ff @(posedge clk) begin
        for (int i = 0; i < 4; i++) if (we && be[i]) mem[a][8 * i +: 8] <= d[8 * i +: 8];
        q <= mem[b];
        if (we) begin last <= d; at <= a; seen <= be == 15; end
      end
    """
    report = test(exe, head + """
      keeps: assert property (@(posedge clk) seen && b == at |=> q == $past(last));
      parts: assert property (@(posedge clk) we && be == 1 ##1 !we && b == $past(a) |=>
        q[7:0] == $past(d[7:0], 2));
      other: assert property (@(posedge clk) we && be != 0 && a != 3 |=> $stable(mem[3]));
      wrong: assert property (@(posedge clk) we && be == 1 && b == a ##1 b == $past(b) && !we |=>
        q[15:8] == $past(d[15:8], 2));
      two: cover property (@(posedge clk) we && be == 15 && d == 7 ##1 we && a != at && d == 9
        ##1 !we && b == $past(a, 2) ##1 q == 7);
    endmodule""", 1, ["--details", "--query-timeout-ms", "60000"], depth=8)
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"keeps": ("BOUNDED_SAFE", None), "parts": ("BOUNDED_SAFE", None),
                    "other": ("BOUNDED_SAFE", None), "wrong": ("FAILED", 2),
                    "two": ("COVERED", 3)}, found)


def special(exe):
    """Cases in which the checker cannot follow the accesses, or not all of them."""
    # The word 0 and a register with the same value must act alike between two samples.
    head = """module m(input logic clk, a, x);
      logic mem [2] = '{0, 0}; logic q = 0;
      always @(posedge clk) begin mem[a] <= x; if (!a) q <= x; end
    """
    test(exe, head + """logic r, s;
      always @(posedge clk or posedge q) if (q) r <= 0; else r <= 1;
      always @(posedge clk or posedge mem[0]) if (mem[0]) s <= 0; else s <= 1;
      same: assert property (@(posedge clk) 1 |=> r == s && mem[0] == q);
    endmodule""", depth=5)
    for kind, body, result in (
            ("cover", "1 ##2 x && !a", ("NOT_REACHED", None)),
            ("cover", "1 ##[1:$] x && !a", ("NOT_REACHED", None)),
            ("cover", "x && !a ##1 !x", ("NOT_REACHED", None)),
            ("assert", "x && !a |=> 0", ("BOUNDED_SAFE", None)),
            ("assert", "!x |=> !x || a", ("BOUNDED_SAFE", None)),
            ("assert", "!x |=> !x", ("FAILED", 1))):
        code = {"NOT_REACHED": 4, "BOUNDED_SAFE": 0, "FAILED": 1}[result[0]]
        for condition in ("q", "mem[0]"):
            report = test(exe, head + f"""
              g: {kind} property (@(posedge clk) disable iff ({condition}) {body});
            endmodule""", code, depth=5)
            goal = report["properties"][0]
            check((goal["status"], goal.get("sample")) == result, (body, condition, goal))
    # The design uses only one of the words.
    for first in ("", " = '{1, 1, 1}"):
        test(exe, f"""module m(input logic clk, x);
          logic mem [3]{first}; always @(posedge clk) mem[1] <= x;
          one: assert property (@(posedge clk) 1 |=> mem[1] == $past(x));
        endmodule""")
    # No value of this index selects a word.
    report = test(exe, """module m(input logic clk, x, input logic [1:0] i);
      logic mem [-1:0]; logic q; wire w = mem[i + 3'd1];
      always @(posedge clk) begin mem[$signed({1'b0, i}) - 1] <= x; q <= mem[i + 3'd1]; end
      any: cover property (@(posedge clk) mem[0] ##1 q);
      none: cover property (@(posedge clk) w && !w);
    endmodule""", 4)
    found = [(p["status"], "unknown_reads" in p) for p in report["properties"]]
    check(found == [("COVERED", True), ("NOT_REACHED", False)], report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=46)
    args = parser.parse_args()
    directed(args.native)
    special(args.native)
    rng, counts, rejected = random.Random(args.seed), {}, 0
    for i in range(args.count):
        rejected += not compare(args.native, rng, 4 + i % 3, counts)
    listed = ", ".join(f"{n} {status}" for status, n in sorted(counts.items()))
    print(f"{args.count - rejected} designs compared with a search over the words: {listed}, "
          f"{rejected} rejected")


if __name__ == "__main__":
    main()
