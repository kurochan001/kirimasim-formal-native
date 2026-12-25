# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check memories with too many words for a register each.

The random designs use a few words of a small memory. The same design with these words spread over
a large memory must give the same results. The words in a witness are given to the small design,
which must reach the goal at the same sample."""
import argparse
import json
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import accesses
from combinational import test
from random_diff import check
from several_clocks import replay

LIMIT = 16384


class Small(accesses.Design):
    """A design whose memory has the same first value in all words."""
    uniform = True


class Large(Small):
    """The same design with a place far away for each index."""

    def __init__(self, rng, other):
        self.other = other
        self.places = []
        super().__init__(rng)

    def declared(self, dimension):
        """The range of a dimension, also with some words after the last used one."""
        # The first dimension alone has more words than the limit.
        if dimension == len(self.places):
            step = self.other.randint(1, 3) if dimension else self.other.randint(LIMIT, 40000)
            self.places.append((self.other.choice([0, 0, 7, -5000]), step,
                                self.other.choice([0, self.other.randrange(step)])))
        start, step, rest = self.places[dimension]
        left, right = self.ranges[dimension]
        last = start + abs(left - right) * step + rest
        return (start, last) if left < right else (last, start)

    def at(self, indices):
        parts = []
        for index, span, (start, step, _) in zip(indices, self.ranges, self.places):
            parts.append(str(start + (index - min(span)) * step) if isinstance(index, int) else
                         f"{start} + (int'({index}) - {min(span)}) * {step}")
        return super().at(parts)

    def original(self, word):
        """The word of the small memory for the name of a used word."""
        indices = []
        for index, span, (start, step, _) in zip(map(int, re.findall(r"\[(-?\d+)\]", word)),
                                                 self.ranges, self.places):
            check((index - start) % step == 0, (word, self.places))
            indices.append((index - start) // step + min(span))
        return Small.at(self, indices)


def bits(value):
    return f"{len(value)}'b{value}" if isinstance(value, str) else f"1'b{value}"


def pinned(design, large, goal):
    """The small design with the inputs, registers and used words of a witness."""
    lines = ["  logic [5:0] step = 0; always_ff @(posedge clk) step <= step + 6'(1);"]
    for t, row in enumerate(goal["trace"]):
        same = " && ".join(f"{large.original(name) if name.startswith('mem') else name} == "
                           f"{bits(value)}" for name, value in row.items())
        lines.append(f"  pin{t}: assume property (@(posedge clk) step == {t} |-> {same});")
    return design.source(False).replace("endmodule", "\n".join([*lines, "endmodule"]))


def compare(exe, seed, counts):
    small = Small(random.Random(seed))
    large = Large(random.Random(seed), random.Random(seed + 1))
    depth = 3 + seed % 3
    source = large.source(False)
    expected = accesses.run(exe, small.source(False), depth)
    if expected is None:
        return False
    report = accesses.run(exe, source, depth)
    check(report and accesses.results(report) == accesses.results(expected),
          (small.source(False), source, accesses.results(expected),
           report and accesses.results(report)))
    ranges = [sorted(large.declared(i)) for i in range(len(large.ranges))]
    check(report["large_memories"] == {"mem": ranges}, (source, report["large_memories"]))
    hits = [p for p in report["properties"] if "trace" in p]
    others = {name for name in expected["signals"] if not name.startswith("mem")}
    used = set()
    for goal in hits:
        names = goal["trace"][0].keys()
        check(all(row.keys() == names for row in goal["trace"]), (source, goal))
        check({name for name in names if not name.startswith("mem[")} == others, (source, goal))
        used |= names
    check(used == report["signals"].keys() or not hits, (source, used))
    if hits:
        goal = random.Random(seed).choice(hits)
        again = accesses.run(exe, pinned(small, large, goal), max(goal["sample"] + 1, 2))
        found, = [p for p in again["properties"] if p["id"] == goal["id"]]
        check((found["status"], found.get("sample")) == (goal["status"], goal["sample"]),
              (source, goal, pinned(small, large, goal), found))
        counts["witnesses in the small design"] += 1
    for p in report["properties"]:
        counts[p["status"]] += 1
    return True


RAM = """module ram #(parameter int A = 20, W = 32, type word = logic [W-1:0])(
    input logic clk, we, input logic [A-1:0] a, b, input logic [W/8-1:0] be, input word d,
    output word q);
  word mem [2**A];
  always_ff @(posedge clk) begin
    for (int i = 0; i < W/8; i++) if (we && be[i]) mem[a][8 * i +: 8] <= d[8 * i +: 8];
    q <= mem[b];
  end
endmodule
"""
BYTES = """module m(input logic clk, we, input logic [19:0] a, b, input logic [3:0] be,
    input logic [31:0] d);
  logic [31:0] q, unused, last; logic [19:0] at; logic seen = 0;
  ram u[1:0](.clk, .we, .a, .b, .be, .d, .q({q, unused}));
  always_ff @(posedge clk) if (we) begin last <= d; at <= a; seen <= be == 15; end
  keeps: assert property (@(posedge clk) seen && b == at |=> q == $past(last));
  parts: assert property (@(posedge clk) we && be == 1 ##1 !we && b == $past(a) |=>
    q[7:0] == $past(d[7:0], 2));
  wire [31:0] third = u[1].mem[3];
  other: assert property (@(posedge clk) we && be != 0 && a != 3 |=> $stable(third));
  wrong: assert property (@(posedge clk) we && be == 1 && b == a ##1 b == $past(b) && !we |=>
    q[15:8] == $past(d[15:8], 2));
  two: cover property (@(posedge clk) we && be == 15 && d == 7 ##1 we && a != at && d == 9
    ##1 !we && b == $past(a, 2) ##1 q == 7);
endmodule"""
# Every design gives the status and the sample for each of its goals.
DESIGNS = {
    "bytes": (RAM + BYTES, {"keeps": None, "parts": None, "other": None, "wrong": 2, "two": 3}),
    "first values": ("""module m(input logic clk, we, input logic [14:0] a, input logic [2:0] d);
      logic [2:0] one [17000] = '{default: 5}, two [0:16999], q, r;
      initial for (int i = 0; i < 17000; i++) two[i] = 3'd6;
      always @(posedge clk) if (a < 17000) begin
        q <= one[a];
        r <= two[a];
        if (we) begin one[a] <= d; two[a] <= d; end
      end
      same: assert property (@(posedge clk) a < 9 |=> q == 5 && r == 6 || q == r);
      ones: assert property (@(posedge clk) a < 9 |=> q == 5);
      seen: cover property (@(posedge clk) a == 3 ##1 r == 6);
    endmodule""", {"same": None, "ones": 2, "seen": 1}),
    "two processes": ("""module m(input logic clk, input logic [16:0] a, b, c, input logic d, e);
      logic mem [131072], q;
      always @(posedge clk) mem[a] <= d;
      always @(posedge clk) mem[b] <= e;
      always @(posedge clk) q <= mem[c];
      wire both = a == b && b == c && d != e;
      one: assert property (@(posedge clk) a != b && c == a ##1 c == $past(c) && a != c && b != c
                            |=> q == $past(d, 2));
      first: cover property (@(posedge clk) both ##1 c == $past(c) ##1 q == $past(d, 2));
      second: cover property (@(posedge clk) both ##1 c == $past(c) ##1 q == $past(e, 2));
    endmodule""", {"one": None, "first": 2, "second": 2}),
    "two clocks": ("""module m(input logic ca, cb, we, input logic [14:0] a, b,
        input logic [3:0] d);
      logic [3:0] mem [32768], q, last; logic [14:0] at; logic seen = 0;
      always_ff @(posedge ca) if (we) begin mem[a] <= d; at <= a; last <= d; seen <= 1; end
      always_ff @(posedge cb) q <= mem[b];
      logic [3:0] was; logic old = 0;
      always_ff @(posedge cb) begin was <= last; old <= seen && b == at; end
      right: assert property (@(posedge cb) old |-> q == was);
      change: cover property (@(posedge cb) old && q == 3 ##1 old && q == 4);
    endmodule""", {"right": None, "change": 3}),
    "many words": ("""module m(input logic clk, we, input logic signed [28:0] a,
        input logic [1:0] row, input logic [3:0] d);
      typedef struct packed { logic [2:0] value; logic flag; } word;
      word mem [-(2**28):2**28-1][4], q; logic signed [28:0] at; logic [1:0] in;
      always_ff @(posedge clk) begin
        if (we) begin mem[a][row].value <= d[3:1]; at <= a; in <= row; end
        if (we && row == 1) mem[a][1].flag <= d[0];
        q <= mem[at][in];
      end
      low: cover property (@(posedge clk) we && a < -250000000 && d == 14 ##1 !we ##1 q == 14);
      flag: assert property (@(posedge clk) we ##1 we ##1 we |=> $stable(q.flag));
    endmodule""", {"low": 2, "flag": 3}),
    "pointer": ("""module m(input logic clk, we, input logic [7:0] d);
      logic [7:0] mem [2**15], q = 0; logic [14:0] at = 0;
      initial for (int i = 0; i < 2**15; i++) mem[i] = 0;
      always @(posedge clk) begin
        if (we) begin mem[at] <= d; at <= at + 15'(3); end
        q <= mem[9];
      end
      full: cover property (@(posedge clk) q == 2);
      wire [7:0] ten = mem[10];
      other: assert property (@(posedge clk) 1 |=> $stable(ten));
    endmodule""", {"full": 5, "other": None}),
    "long": ("""module m(input logic clk, we, input logic [17:0] a, input logic [7:0] d);
      logic [7:0] mem [2**18]; logic [7:0] q, last; logic [17:0] at; logic seen = 0;
      always_ff @(posedge clk) begin
        if (we && !seen) begin mem[a] <= d; at <= a; last <= d; seen <= 1; end
        q <= mem[at];
      end
      logic old = 0; always_ff @(posedge clk) old <= seen;
      keeps: assert property (@(posedge clk) old |-> q == last);
    endmodule""", {"keeps": None}),
}
DEPTHS = {"long": 40, "two clocks": 7}
LATE = """module m(input logic clk, input logic [5:0] a, input logic x);
  logic [1:0] mem [2**20] = '{default: 0}, q = 0; logic [5:0] step = 0;
  always @(posedge clk) begin
    step <= step + 6'(1);
    if (step == 10 && a[0]) mem[a] <= 1;
    if (step == 30) q <= mem[a];
  end
"""
UNKNOWN = """module m(input logic clk, we, sel, input logic [16:0] a);
  logic [2:0] mem [2**17], zero [2**17] = '{default: 0}, q, r;
  wire [16:0] at = sel ? 'x : a;
  always @(posedge clk) begin
    if (we) begin mem[a] <= 1; zero[at] <= 5; end
    else q <= mem[at];
    r <= zero[3];
  end
"""


def directed(exe, sim):
    witnesses = 0
    for name, (source, expected) in DESIGNS.items():
        kinds = dict(re.findall(r"(\w+): (assert|cover)", source))
        code = 1 if any(kinds[key] == "assert" and sample is not None
                        for key, sample in expected.items()) else 0
        report = test(exe, source, code, ["--details", "--query-timeout-ms", "60000"],
                      depth=DEPTHS.get(name, 6))
        found = {p["id"]: p.get("sample") for p in report["properties"]}
        check(found == expected and report["status"] != "INCONCLUSIVE", (name, found))
        for p in report["properties"]:
            if "trace" in p:
                words = {key: value["width"] for key, value in report["signals"].items()
                         if key.endswith("]") and key in p["trace"][0]}
                check(0 < len(words) < 12, (name, p["id"], words))
                if p.get("unknown_reads"):
                    check(name == "two processes", (name, p))
                    continue
                # The simulator only sets the words of a memory without an always_ff. It need not
                # hold a billion of them.
                replay(None if name == "many words" else sim,
                       source.replace("always_ff", "always"), report, p["id"], [
                    key for key, value in report["signals"].items() if value["kind"] == "state"
                    and key in p["trace"][0]])
                witnesses += 1
    # Some goals change long after the last write. The first value then does not count.
    options = ["--details", "--query-timeout-ms", "60000"]
    report = test(exe, LATE + "same: assert property (@(posedge clk) q == 0);\nendmodule", 1,
                  options, depth=40)
    check(report["properties"][0]["sample"] == 31, report)
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(LATE + "one: assume property (@(posedge clk) a == 7);\n"
                      "stop: assume property (@(posedge clk) step != 34 || mem[7] == 0);\n"
                      "same: assert property (@(posedge clk) x == x);\nendmodule")
        p = subprocess.run([exe, "m", "40", sv, out], capture_output=True, text=True, timeout=60)
        check(p.returncode == 2 and p.stdout == "INCONSISTENT\n", p)
        check(json.loads((out / "report.json").read_text())["first_illegal"] == 34, p)
    # The words of a trace are those that the path uses, and unused values stay out of it.
    report = test(exe, UNKNOWN + """
      read: cover property (@(posedge clk) sel && !we ##1 q == 5);
      known: cover property (@(posedge clk) !sel ##1 q == 5);
      write: cover property (@(posedge clk) sel && we ##1 !sel ##1 !sel && r == 5);
      same: cover property (@(posedge clk) !sel && !we ##1 sel && zero[at] == 0);
      past: cover property (@(posedge clk) 1 ##1 mem[$past(a)] == 6 ##1 mem[a] == 4);
    endmodule""", 0, options, depth=5)
    needs = {p["id"]: [read.get("literal", "").rpartition("design.sv:")[2]
                       for read in p.get("unknown_reads", ())] for p in report["properties"]}
    check(needs == {"read": ["3:26"], "known": [], "write": ["3:26"], "same": [], "past": []},
          needs)
    past = report["properties"][-1]
    rows = past["trace"]
    places = [int(rows[t]["a"], 2) for t in (0, 1, 2)]
    check(rows[1][f"mem[{places[0]}]"] == "110" and rows[2][f"mem[{places[2]}]"] == "100", past)
    report = test(exe, "module m(input logic clk, input logic [15:0] a, input logic [2:0] d);\n"
                  "logic [2:0] mem [17000]; always_ff @(posedge clk) if (d != 7) mem[a] <= d;\n"
                  "outside: cover property (@(posedge clk) 1 ##2 mem[$past(a, 2)] == 7);\n"
                  "last: cover property (@(posedge clk) 1 ##2 mem[$past(a, 2)] == 6 &&"
                  " $past(a, 2) == 16999); endmodule", 0, options, depth=5)
    check([p["sample"] for p in report["properties"]] == [2, 2]
          and "unknown_reads" not in report["properties"][1], report)
    # The name is that of the parent, and the replay needs the place of the registers.
    report = test(exe, """module store(input logic clk, input logic [14:0] a,
        output logic [2:0] w [17000]);
      always_ff @(posedge clk) if (a < 9) w[a] <= 1;
    endmodule
    module m(input logic clk, input logic [14:0] a); logic [2:0] mem [17000];
      store u(.clk, .a, .w(mem)); one: cover property (@(posedge clk) a == 2 ##1 mem[a] == 1);
    endmodule""", 0, options)
    words = {name: value["storage"] for name, value in report["signals"].items()
             if name.startswith("mem")}
    check("mem[2]" in words and all(place == "u.w" + name[3:] for name, place in words.items()),
          report["signals"])
    report = test(exe, RAM + BYTES, 1, ["--details", "--antecedents"], depth=4)
    check(report["large_memories"] == {f"u[{i}].mem": [[0, 2**20 - 1]] for i in (0, 1)},
          report["large_memories"])
    check(all(p["antecedent"]["status"] == "REACHED" for p in report["properties"]
              if p["kind"] == "assert"), report["properties"])
    # The words belong to the goals of this report only.
    names = {name for p in report["properties"] for one in (p, p.get("antecedent", {}))
             for row in one.get("trace", ()) for name in row}
    check(names == report["signals"].keys(), (names, report["signals"].keys()))
    return witnesses


HEAD = "module m(input logic clk, rst, x, input logic [16:0] a); logic [1:0] mem [2**17], q;\n"
WRITE = "always_ff @(posedge clk) if (x) mem[a] <= 1;\n"
READ = "p: cover property (@(posedge clk) mem[a] == 1); endmodule"
WORDS = "expected accesses to single words of a memory with more than 16384 words: mem"
FIRST = "expected the same first value in all words of a memory with more than 16384 words: mem"
REJECTED = [
    ("always_ff @(posedge clk or posedge rst) if (rst) mem[0] <= 0; else mem[a] <= 1;\n" + READ,
     "asynchronous reset of a memory with more than 16384 words: mem"),
    (WRITE + "p: assert property (@(posedge clk) disable iff (mem[a] == 1) x); endmodule",
     "a disable condition cannot read a memory with more than 16384 words: mem"),
    ("always_ff @(posedge clk) mem <= '{default: 0};\n" + READ, WORDS),
    (WRITE + "logic [1:0] copy [2**17]; always_ff @(posedge clk) copy <= mem;\n" + READ, WORDS),
    ("always_ff @(posedge clk) mem[0:1] <= mem[2:3];\n" + READ, WORDS),
    (READ, "undriven signal: mem"),
    (WRITE.replace("_ff", "").replace("[a]", "[0]").replace("(x)", "(0)") +
     "logic [1:0] y; always @* y = mem[1];\np: cover property (@(posedge clk) y == 1); endmodule",
     "expected always_comb for a block that nothing starts at time 0"),
    (WRITE.replace("[a]", "[131072]") + READ, "selection outside memory: mem"),
    (WRITE + "always_ff @(posedge clk) mem[3] <= 0;\n" + READ, "multiple drivers for mem"),
    (WRITE.replace("_ff", "") + "initial for (int i = 0; i < 2**17; i++) mem[i] = 0;\n" + READ,
     "an initial block cannot assign a memory with more than 65536 words: mem"),
    (WRITE.replace("_ff", "") + "initial mem[5] = 0;\n" + READ,
     "an initial block cannot assign a memory with more than 65536 words: mem"),
]


def rejections(exe):
    for body, message in REJECTED:
        head = HEAD.replace("]," , "] = '{default: 0},") if "always @*" in body else HEAD
        test(exe, head + body, 2, message=message)
    small = HEAD.replace("2**17", "20000")
    for loop in ("i < 19999", "i < 20000 && i != 7"):
        test(exe, small + WRITE.replace("_ff", "").replace("[a]", "[a[13:0]]") +
             f"initial for (int i = 0; {loop}; i++) mem[i] = 0;\n" + READ, 2, message=FIRST)
    test(exe, small + WRITE.replace("_ff", "") +
         "initial for (int i = 0; i < 20000; i++) mem[i] = 2'(i);\n" + READ, 2, message=FIRST)
    test(exe, HEAD.replace("[2**17]", "[2**17 + 1:2**17 + 20000]") + WRITE + READ, 2,
         message="no address selects a word of memory: mem")
    # A proof needs a register for each word.
    with tempfile.TemporaryDirectory() as tmp:
        sv = Path(tmp) / "design.sv"
        sv.write_text(HEAD + WRITE + "p: assert property (@(posedge clk) mem[a] != 2); endmodule")
        for command in (["--k-induct", "p", "m", "1", sv], ["--find-invariant", "p", "m", sv],
                        ["--induct", "p", "--invariant", "1'b1", "m", sv]):
            p = subprocess.run([exe, *command, Path(tmp) / "out"], capture_output=True, text=True,
                               timeout=60)
            check(p.returncode == 2 and "at most 16384 memory words" in p.stderr, (command, p))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="run the witnesses in kirimasim")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    rejections(exe)
    witnesses = directed(exe, sim)
    counts = Counter()
    done = sum(compare(exe, 1000 * args.seed + i, counts) for i in range(args.count))
    listed = ", ".join(f"{count} {name}" for name, count in sorted(counts.items()))
    print(f"{done} designs with a large memory compared with a small one: {listed}, "
          f"{args.count - done} rejected, {witnesses} witnesses of other designs")


if __name__ == "__main__":
    main()
