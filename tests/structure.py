# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check constants, enum states, first-match case semantics and assertion actions."""
import random
import sys
from pathlib import Path

from combinational import test
from random_diff import check


def generate(rng, sequential):
    # Item lists can overlap. Compute the winning row for every selector before
    # writing assertions, independently of the order of the default item.
    choices = []
    for _ in range(rng.randint(1, 6)):
        keys = rng.sample(range(8), rng.randint(1, 3))
        choices.append((keys, rng.randrange(4)))
    default = rng.randrange(4)
    expected = [next((v for keys, v in choices if x in keys), default) for x in range(8)]
    header = """module m #(parameter int N=8) (input logic clk, input logic [$clog2(N)-1:0] x);
  localparam int W = $clog2(N) - 1;
  logic [W-1:0] q;
"""
    assign = "q <=" if sequential else "d ="
    header += ("  always_ff @(posedge clk) case (x)\n" if sequential else
               "  logic [W-1:0] d;\n  always_ff @(posedge clk) q <= d;\n  always_comb case (x)\n")
    arms = [", ".join(f"3'd{x}" for x in keys) + f": {assign} W'({v});" for keys, v in choices]
    arms.insert(rng.randrange(len(arms)+1), f"default: {assign} W'({default});")
    checks = [f"  p{x}: assert property (@(posedge clk) x == 3'd{x} |=> q == 2'd{value}) "
              'else $error("unexpected state");' for x, value in enumerate(expected)]
    return header + "\n".join(arms + ["endcase"] + checks + ["endmodule"])


def main():
    exe = Path(sys.argv[1]).resolve()
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 50
    rng = random.Random(int(sys.argv[3]) if len(sys.argv) > 3 else 1)
    for n in range(count):
        r = test(exe, generate(rng, n % 2), options=("--details",))
        check(len(r["properties"]) == 8 and r["signals"]["q"]["width"] == 2, r)
        check(all(prop["status"] == "BOUNDED_SAFE" for prop in r["properties"]), r)
    ring = """module m #(parameter int COUNT = 3) (input logic clk);
      typedef enum logic [1:0] {A, B, C} phase_t;
      phase_t phase = A;
      always_ff @(posedge clk) case (phase)
        A: phase <= B;
        B: phase <= C;
        default: phase <= A;
      endcase
      width_ok: assert property (@(posedge clk) $clog2(COUNT) == 2);
      hit: cover property (@(posedge clk) phase == C);
      fail: assert property (@(posedge clk) phase != C) else $error("reached");
    endmodule"""
    r = test(exe, ring, 1)
    check(r["properties"][0]["status"] == "BOUNDED_SAFE", r)
    for prop in r["properties"][1:]:
        check(prop["sample"] == 2 and [t["phase"] for t in prop["trace"]] == ["00", "01", "10"], r)
    for snippet in [
        "always_ff @(posedge clk) casez(x) 0:q<=x; default:q<=!x; endcase",
        "always_ff @(posedge clk) casex(x) 1:q<=x; default:q<=!x; endcase",
        "always_ff @(posedge clk) unique case(x) 1:q<=x; default:q<=!x; endcase",
        "always_comb case(x) 1:q=x; endcase",
        "parameter real A = 0.5; always_ff @(posedge clk) q<=x;",
        "always_ff @(posedge clk) q <= $clog2(x);",
        "always_ff @(posedge clk) q <= x; a: assert property (@(posedge clk) x) else $fatal;",
        'always_ff @(posedge clk) q <= x; a: assert property (@(posedge clk) x) else $error("%b", x);',
    ]:
        test(exe, f"module m(input logic clk,x); logic q; {snippet} "
                  "p: assert property (@(posedge clk) x); endmodule", 2)
    print(f"{count} case designs, enum transitions, constants, actions and rejection checks passed")


if __name__ == "__main__":
    main()
