# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Compare fixed SVA sequences with all binary input histories at a small bound."""
import argparse
import itertools
import random
import subprocess
import tempfile
from pathlib import Path

from antecedents import run_case
from random_diff import check


def term(rng):
    value = rng.randrange(2)
    length = rng.randint(1, 3)
    text = "(x)" if value else "(!x)"
    if length != 1:
        text += f"[*{length}]"
    return text, [value] * length


def generated(exe, rng):
    depth = rng.randint(2, 8)
    a, pre = term(rng)
    b, middle = term(rng)
    c, end = term(rng)
    d1, d2, wait = rng.randrange(4), rng.randrange(3), rng.randrange(3)
    overlap = rng.choice([True, False])
    delay = wait + int(not overlap)
    forced = rng.randrange(1, 4)
    forced_value = rng.randrange(2)
    op = "|->" if overlap else "|=>"
    source = f"""module m(input logic clk, x);
      rule: assume property (@(posedge clk) x |-> ##{forced} (x == 1'b{forced_value}));
      assertion1: assert property (@(posedge clk) {a} ##{d1} {b} {op} ##{wait} {c});
      assertion2: assert property (@(posedge clk) {a} ##{d2} {c});
      cov: cover property (@(posedge clk) {a} ##{d1} {b} ##{d2} {c});
    endmodule"""

    def legal(xs):
        return all(not x or xs[t + forced] == forced_value for t, x in enumerate(xs[:-forced]))

    def hits(xs):
        # Enumerate all possible starts. Observe failures as soon as a
        # required bit is wrong, even on a partial match at the bound.
        result = set()
        for start in range(len(xs)):
            if any(xs[start + i] != bit for i, bit in enumerate(pre) if start + i < len(xs)):
                result.add("assertion2")
                continue
            last_a = start + len(pre) - 1
            if last_a >= len(xs):
                continue
            if any(xs[last_a + d2 + i] != bit for i, bit in enumerate(end)
                   if last_a + d2 + i < len(xs)):
                result.add("assertion2")
            pos = last_a + d1
            if xs[pos:pos + len(middle)] != middle:
                continue
            last_b = pos + len(middle) - 1
            if xs[last_b + d2:last_b + d2 + len(end)] == end:
                result.add("cov")
            if last_b + delay + len(end) <= len(xs):
                result.add("trigger")
            if any(xs[last_b + delay + i] != bit for i, bit in enumerate(end)
                   if last_b + delay + i < len(xs)):
                result.add("assertion1")
        return result

    first = {}
    for n in range(1, depth + 1):
        for inputs in itertools.product((0, 1), repeat=n):
            if legal(inputs):
                for label in hits(list(inputs)):
                    first.setdefault(label, n - 1)
    # Both possible values of the very first bit are legal. One violates assertion2.
    data = run_case(exe, source, depth, 1)
    props = {p["id"]: p for p in data["properties"]}
    check(props.keys() == {"assertion1", "assertion2", "cov"}, data)
    props["trigger"] = props["assertion1"]["antecedent"]
    for key, p in props.items():
        if key not in first:
            check(p["status"] == ("BOUNDED_SAFE" if key.startswith("assertion") else "NOT_REACHED")
                  and "trace" not in p, (source, first, p))
            continue
        check(p["status"] == {"trigger": "REACHED", "cov": "COVERED"}.get(key, "FAILED"), p)
        sample = first[key]
        if key == "trigger":
            check(p["completion_sample"] == sample and p["sample"] == sample - delay - len(end) + 1,
                  (source, first, p))
        else:
            check(p["sample"] == sample, (source, first, p))
        inputs = [row["x"] for row in p["trace"]]
        check(len(inputs) == sample + 1 and legal(inputs) and key in hits(inputs), (source, p))


def directed(exe):
    source = """module m(input logic clk, x);
      localparam int D = 18;
      logic initial_edge = 1;
      always_ff @(posedge clk) initial_edge <= 0;
      never: assert property (@(posedge clk) initial_edge |=> ##D 1'b0);
      observed: cover property (@(posedge clk) initial_edge ##D 1'b1);
      repeated: cover property (@(posedge clk) x[*3] ##2 (!x)[*2]);
      prev: assert property (@(posedge clk) initial_edge |-> ##D (x == $past(x)));
    endmodule"""
    r = run_case(exe, source, 18, 4)
    check([p["status"] for p in r["properties"]] ==
          ["BOUNDED_SAFE", "NOT_REACHED", "COVERED", "BOUNDED_SAFE"], r)
    r = run_case(exe, source, 40, 1)
    bad, hit, repeated, prev = r["properties"]
    check([p["sample"] for p in (bad, hit, repeated, prev)] == [19, 18, 5, 18], r)
    check(bad["antecedent"]["sample"] == 0 and bad["antecedent"]["completion_sample"] == 19, bad)
    check(prev["trace"][-1]["x"] != prev["trace"][-2]["x"], prev)

    r = run_case(exe, """module m(input logic clk);
      delayed: cover property (@(posedge clk) 1'b1 ##255 1'b1);
      repeated: cover property (@(posedge clk) (1'b1)[*256]);
    endmodule""", 256, 0)
    check([p["sample"] for p in r["properties"]] == [255, 255], r)

    r = run_case(exe, """module m(input logic clk, x);
      first: assume property (@(posedge clk) 1'b1 |-> ##3 x[*2]);
      second: assume property (@(posedge clk) 1'b1 |-> ##4 !x);
      failed: assert property (@(posedge clk) 1'b1 |-> ##3 (!x)[*3]);
    endmodule""", 40, 2)
    check(r["first_illegal"] == 4 and r["properties"][0]["sample"] == 3, r)
    for term in ("x ##[1:257] x", "x ##[1:$] x", "x[*0]", "x[*0:2]", "x[->2]", "x[=2]",
                 "x[*257]", "x ##256 x", "x ##200 x ##56 x", "x |=> ##255 x",
                 "$rose(x) ##1 x", "first_match(x ##1 x)", "x ##1 $past(x, 2)"):
        run_case(exe, f"module m(input logic clk, x); goal: assert property (@(posedge clk) "
                 f"{term}); endmodule", 3, 2, reject=True)
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "d.sv", Path(tmp) / "out"
        sv.write_text(source)
        p = subprocess.run([exe, "--induct", "never", "--invariant", "1'b1", "m", sv, out],
                           timeout=20, capture_output=True, text=True)
        check(p.returncode == 2 and not out.exists() and "invalid or unsupported:" in p.stderr, p)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=500)
    args = parser.parse_args()
    directed(args.native)
    rng = random.Random(args.seed)
    for _ in range(args.count):
        generated(args.native, rng)
    print(f"{args.count} designs checked against all input prefixes, delay boundaries and rejections")


if __name__ == "__main__":
    main()
