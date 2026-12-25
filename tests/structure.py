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


def packages(exe):
    """Types and constants of packages, by name and by import. Signals stay out."""
    package = """package p;
      typedef logic [3:0] word_t;
      typedef enum logic [1:0] {IDLE, RUN = 2'd2, STOP} mode_t;
      localparam int N = 3;
      parameter word_t START = 4'd9;
      logic hidden = 1'b1;
    endpackage
    package other; localparam word_t N = 4'd5; endpackage
    """.replace("word_t N", "logic [3:0] N")
    body = """
      word_t q = {0}START;
      mode_t mode = {0}IDLE;
      always_ff @(posedge clk) begin
        mode <= mode == {0}RUN ? {0}STOP : {0}RUN;
        if (mode == {0}RUN) q <= q + word_t'({0}N);
      end
      start: assert property (@(posedge clk) mode == {0}IDLE |-> q == 4'd9);
      next: assert property (@(posedge clk) mode == 2'd2 |=> mode == 2'd3 && q == $past(q) + 4'd3);
      never: assert property (@(posedge clk) mode != 2'd1);
      bad: assert property (@(posedge clk) mode != {0}STOP || q == {0}START);
    """
    typed = body.replace("word_t", "p::word_t").replace("mode_t", "p::mode_t").format("p::")
    head = "module m{0}(input logic clk); {1}"
    for text in (package + head.format(" import p::*; ", body.format("")),
                 package + head.format("", "import p::*;" + body.format("")),
                 package + "import p::*; " + head.format("", body.format("")),
                 package + head.format("", "import p::word_t, p::mode_t, p::START, p::N; "
                                           "import p::IDLE, p::RUN, p::STOP;" + body.format("")),
                 package + head.format("", typed),
                 # The definitions may also stand in the module or before it.
                 package[len("package p;"):package.index("logic hidden")] +
                 head.format("", body.format("")),
                 head.format("", package[len("package p;"):package.index("logic hidden")] +
                             body.format(""))):
        r = test(exe, text + " endmodule", 1)
        status = {p["id"]: (p["status"], p.get("sample")) for p in r["properties"]}
        check(status.pop("bad") == ("FAILED", 2) and len(status) == 3 and
              all(s == "BOUNDED_SAFE" for s, _ in status.values()), (text, r))
    # The nearest declaration counts, and an unused import changes nothing.
    test(exe, package + head.format(" import p::*, other::*; ", "localparam N = 7; "
         "a: assert property (@(posedge clk) N == 7 && p::N == 3 && other::N == 5);") +
         " endmodule")
    signal = "expected a signal in the top module or its instances: hidden"
    for text, message in (
            (head.format(" import p::*; ", "a: assert property (@(posedge clk) hidden);"), signal),
            (head.format("", "import p::hidden; a: assert property (@(posedge clk) hidden);"),
             signal),
            (head.format("", "logic hidden = 0; always_ff @(posedge clk) hidden <= 0; "
                             "a: assert property (@(posedge clk) p::hidden != hidden);"), signal),
            (head.format("", "typedef struct {logic a, b;} s_t; s_t s; always_ff @(posedge clk) "
                             "s.a <= 0; a: assert property (@(posedge clk) s.a == 0);"),
             "expected a packed type")):
        test(exe, package + text + " endmodule", 2, message=message)
    # The value of a constant must be known, also in a package that is only used by name.
    pattern = "a constant with X/Z bits can only be a value or a pattern: X"
    for value, message in (("2'b1x", pattern),
                           ("bit'(1'bx)", "X/Z bits in a two-state constant: X")):
        test(exe, f"package p; localparam logic [1:0] X = {value}; endpackage " + head.format(
            "", "a: assert property (@(posedge clk) p::X == 2'd2); endmodule"), 2, message=message)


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
    packages(exe)
    for snippet in [
        "always_ff @(posedge clk) case(x) 1'b?:q<=x; default:q<=!x; endcase",
        "always_ff @(posedge clk) casez(x) 1'bx:q<=x; default:q<=!x; endcase",
        "always_comb unique case(x) 1:q=x; endcase",
        "always_comb case(x) 1:q=x; endcase",
        "parameter real A = 0.5; always_ff @(posedge clk) q <= x && A > 0;",
        "always_ff @(posedge clk) q <= $clog2(x);",
        "always_ff @(posedge clk) q <= x; a: assert property (@(posedge clk) x) else $fatal;",
        'always_ff @(posedge clk) q <= x; a: assert property (@(posedge clk) x) else $error("%b", x);',
    ]:
        test(exe, f"module m(input logic clk,x); logic q; {snippet} "
                  "p: assert property (@(posedge clk) x); endmodule", 2)
    print(f"{count} case designs, enum transitions, constants, actions and rejection checks passed")


if __name__ == "__main__":
    main()
