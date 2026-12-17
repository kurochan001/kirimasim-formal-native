# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Enumerate packed bit reads and pairs of nonblocking updates in source order."""
import argparse
import itertools
import random
from pathlib import Path

from antecedents import run_case
from random_diff import check


def generated(exe, rng):
    bits = rng.randint(1, 3)
    signed = rng.choice([True, False])
    count = 1 << bits
    lo = -count // 2 if signed else 0
    hi = lo + count - 1
    left, right = lo - rng.randrange(3), hi + rng.randrange(3)
    if rng.randrange(2):
        left, right = right, left
    width = abs(left - right) + 1
    initial = rng.randrange(1 << width)
    original = f"{initial:0{width}b}"
    at = rng.randint(lo, hi)
    idx = f"logic {'signed ' if signed else ''}[{bits-1}:0]"
    source = f"""module m(input logic clk, d, input {idx} i, j);
      logic [{left}:{right}] q = {width}'d{initial};
      logic r = 0;
      always_ff @(posedge clk) begin
        q <= q;
        q[i] <= d;
        if (!d) q[{at}] <= 1'b1;
        q[j] <= q[i];
        r <= q[j];
      end
      copy: assert property (@(posedge clk) 1'b1 |=> q[$past(j)] == $past(q[i]));
      read: assert property (@(posedge clk) 1'b1 |=> r == $past(q[j]));
    """
    # Each cover forces one exact first input and a successor. Compute its expected
    # declaration-order bits using string positions rather than solver shifts.
    cases = {}
    for i, j, d in itertools.product(range(lo, hi + 1), range(lo, hi + 1), range(2)):
        name = f"c{len(cases)}"
        source += (f"{name}: cover property (@(posedge clk) "
                   f"(i == {i} && j == {j} && d == {d}) ##1 1'b1);\n")
        q = list(original)
        q[abs(i - left)] = str(d)
        if not d:
            q[abs(at - left)] = "1"
        q[abs(j - left)] = original[abs(i - left)]
        cases[name] = (i % count, j % count, d, "".join(q), int(original[abs(j - left)]))
    data = run_case(exe, source + "endmodule", 2, 0, options=())
    copy, read, *hits = data["properties"]
    check(copy["status"] == read["status"] == "BOUNDED_SAFE", (source, copy, read))
    for p in hits:
        check(p["status"] == "COVERED" and p["sample"] == 1, p)
        now, nxt = p["trace"]
        got = (int(str(now["i"]), 2), int(str(now["j"]), 2), now["d"], nxt["q"], nxt["r"])
        check(now["q"] == original and cases.pop(p["id"]) == got, (source, p))
    check(not cases, cases)
    return len(hits)


def directed(exe):
    # A narrow index touches just two of the four bits. The other clocked
    # process is allowed to own exactly the remaining bits.
    split = """module m(input logic clk, x, y);
      logic [0:3] q;
      always @(posedge clk) q[x] <= y;
      always @(posedge clk) q[2:3] <= 2'b10;
      ok: assert property (@(posedge clk) 1'b1 |=>
          q[$past(x)] == $past(y) && q[2:3] == 2'b10);
    endmodule"""
    run_case(exe, split, 5, 0)
    run_case(exe, split.replace("q[2:3] <=", "q[1:3] <="), 2, 2, reject=True)
    run_case(exe, """module m(input logic clk, x, y, d);
      logic [1:0] mem[2];
      always @(posedge clk) mem[x][y] <= d;
      ok: assert property (@(posedge clk) 1'b1 |=> mem[$past(x)][$past(y)] == $past(d));
    endmodule""", 4, 0)
    run_case(exe, """module m(input logic clk, input logic [11:0] i);
      logic [4095:0] q = '0;
      always_ff @(posedge clk) q[i] <= 1'b1;
      last: cover property (@(posedge clk) q[4095]);
      first: cover property (@(posedge clk) q[0]);
    endmodule""", 2, 0)
    for body in (
        "logic [1:0] q; always @(posedge clk) q <= q[idx];",
        "logic [1:0] q; always @(posedge clk) q[idx] <= x;",
        "logic [1:0] q; always @(posedge clk) q <= q[$signed(x)];",
        "logic [2:1] q; always @(posedge clk) q[x] <= x;",
        "logic [2:0] q; always @(posedge clk) q[x] <= x;",
        "logic [3:0] q; always @(posedge clk) q <= q[x +: 2];",
        "wire loop = idx[loop];",
    ):
        run_case(exe, "module m(input logic clk, x, input logic [1:0] idx); " + body +
                 " p: assert property (@(posedge clk) x); endmodule", 2, 2, reject=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--seed", type=int, default=190)
    args = parser.parse_args()
    directed(args.native)
    rng = random.Random(args.seed)
    samples = sum(generated(args.native, rng) for _ in range(args.count))
    print(f"{args.count} designs, {samples} packed writes with readback and collision checks")


if __name__ == "__main__":
    main()
