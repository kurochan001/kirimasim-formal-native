# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Mix continuous and blocking assignments, then permute their source order."""
import itertools
import json
import operator
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check


def test(exe, source, code=0, options=(), message="", depth=3, prove=None, candidate=None):
    """Check the design, or prove one assertion of it, in one step for a candidate."""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(source)
        mode = ["--k-induct", prove, "m", "2"] if prove else \
            ["--induct", candidate, "m"] if candidate else ["m", str(depth)]
        p = subprocess.run([exe, *mode, sv, out, *options], capture_output=True, text=True,
                           timeout=60)
        check(p.returncode in ((0, 1, 4) if code is None else (code,)), (source, p))
        if code == 2:
            check(not out.exists() and p.stderr.rstrip().splitlines()[-1].startswith(
                f"invalid or unsupported: {message}"), (source, message, p))
            return
        return json.loads((out / "report.json").read_text())


def generated(rng):
    header = ["module m(input logic clk, input logic [1:0] x, y);", "logic [1:0] q;"]
    bodies = []
    table = {(x, y): dict(x=x, y=y) for x, y in itertools.product(range(4), repeat=2)}
    names = ["x", "y"]
    ops = {"+": operator.add, "-": operator.sub, "^": operator.xor,
           "&": operator.and_, "|": operator.or_}
    for n in range(7):
        name = f"t{n}"
        op = rng.choice(list(ops))
        left, right = names[-1], rng.choice(names)
        form = rng.choice(["assign", "wire", "always_comb", "always @*"])
        expr = f"{left} {op} {right}"
        if form == "wire":
            header.append(f"wire [1:0] {name} = {expr};")
        else:
            header.append(f"logic [1:0] {name};")
            if form == "assign":
                bodies.append(f"assign {name} = {expr};")
            else:
                bodies.append(f"{form} begin {name} = {expr}; "
                              f"if (x[0]) {name} = {name} ^ y; "
                              f"else if (y[0]) {name} = ~{name}; end")
        for (x, y), row in table.items():
            value = ops[op](row[left], row[right])
            if form.startswith("always"):
                if x & 1:
                    value ^= y
                elif y & 1:
                    value = ~value
            row[name] = value & 3
        names.append(name)
    bodies.append("always_ff @(posedge clk) q <= t6;")
    checks = ["past_value: assert property (@(posedge clk) 1'b1 |=> q == $past(t6));"]
    for (x, y), row in table.items():
        checks.append(f"p{x}_{y}: assert property (@(posedge clk) "
                      f"x == 2'd{x} && y == 2'd{y} |=> q == 2'd{row['t6']});")
    checks += ["observe: cover property (@(posedge clk) x == 2'd0 && y == 2'd0);", "endmodule"]
    rng.shuffle(bodies)
    return ["\n".join(header + order + checks) for order in (bodies, bodies[::-1])]


def main():
    exe = Path(sys.argv[1]).resolve()
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    rng = random.Random(int(sys.argv[3]) if len(sys.argv) > 3 else 1)
    for i in range(count):
        for source in generated(rng):
            result = test(exe, source)
            check(set(result["signals"]) == {"x", "y", "q"}, result)
            check(all(p["status"] == "BOUNDED_SAFE" for p in result["properties"][:-1]), result)
            hit = result["properties"][-1]
            check(hit["sample"] == 0 and set(hit["trace"][0]) == {"x", "y", "q"}, result)

    test(exe, """module m(input wire clk, input logic [1:0] d, output wire [1:0] y);
      logic [1:0] q;
      assign y = ~q;
      always_ff @(posedge clk) q <= d;
      p: assert property (@(posedge clk) 1'b1 |=> y == ~$past(d));
    endmodule""")
    # A chain of shared expressions must not be expanded as a binary tree.
    chain = ["module m(input logic clk, x);", "wire w0 = x;"]
    chain += [f"wire w{i+1} = w{i} && w{i};" for i in range(48)]
    chain += ["p: assert property (@(posedge clk) w48 == x);", "endmodule"]
    test(exe, "\n".join(chain))
    for snippet in [
        "wire a; wire b = a; c: cover property (@(posedge clk) b);",
        "logic a; c: cover property (@(posedge clk) a);",
        "wire a = !a;",
        "wire a,b; assign a = b; assign b = a;",
        "logic a, b; always_comb a = b; assign b = x ? a : x;",
        "logic a; always_comb if (x) a = !a;",
        "logic a; always @* a = !a;",
        "logic a, b; always_comb begin b = a; a = x; end",
        "logic a; always_comb begin a = x; a <= !x; end",
        "logic a; always @(clk) a = x;",
        "logic a; always_comb a = x; always @(posedge clk) a <= x;",
        "logic a; always_comb a = x; always_comb a = !x;",
        "logic a = 1'b1; assign a = x;",
        "wire a; assign (strong0, weak1) a = x;",
        "wire a = x; assign a = !x;",
        "wire [1:0] a; assign a[0] = x; c: cover property (@(posedge clk) a[1]);",
    ]:
        test(exe, f"module m(input logic clk,x); {snippet} "
                  "p: assert property (@(posedge clk) x); endmodule", 2)
    print(f"{count} combinational designs in both orders, all 16 input pairs and rejection checks passed")


if __name__ == "__main__":
    main()
