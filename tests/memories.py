# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Independently enumerate a small memory with colliding writes and a registered read."""
import argparse
import itertools
import random
from pathlib import Path

from combinational import test
from random_diff import check


def generated(exe, rng):
    signed = rng.choice([True, False])
    reverse = rng.choice([True, False])
    ascending = rng.choice([True, False])
    add, target, patch, replace = [rng.randrange(4) for _ in range(4)]
    offset = rng.randrange(2)
    indices = [0, -1 if signed else 1]
    lo, hi = indices[::-1] if reverse else indices
    address = "logic signed" if signed else "logic"
    bits = "[0:1]" if ascending else "[1:0]"
    selected = 1 - offset if ascending else offset
    word = [f"ram[{i}]" for i in indices]
    circuit = f"""module m(input logic clk, input {address} wa, ra, input logic [1:0] d);
      logic {bits} ram [{lo}:{hi}];
      logic [1:0] rd = 0;
      always_ff @(posedge clk) begin
        ram[wa] <= d + 2'd{add};
        if (d[0]) ram[ra][{selected}] <= 1'b{patch & 1};
        if (&d) ram[0] <= 2'd{replace};
        rd <= ram[ra];
      end
      wire [1:0] value = ram[ra];
      old_read: assert property (@(posedge clk) 1'b1 |=> rd == $past(ram[ra]));
      alias_check: assert property (@(posedge clk) value == (ra ? {word[1]} : {word[0]}));
      probe: assert property (@(posedge clk) wa == ra |=> value == rd);
      found: cover property (@(posedge clk) rd == 2'd{target} && value == 2'd{replace});
    endmodule"""

    def update(state, inputs):
        wa, ra, d = inputs
        nxt = list(state)
        nxt[wa] = (d + add) % 4
        if d & 1:
            nxt[ra] = (nxt[ra] & ~(1 << offset)) | ((patch & 1) << offset)
        if d == 3:
            nxt[0] = replace
        nxt[2] = state[ra]
        return tuple(nxt)

    def events(state, inputs, same):
        val = state[inputs[1]]
        return {"found": state[2] == target and val == replace,
                "probe": same and val != state[2]}

    states = {((a, b, 0), False) for a, b in itertools.product(range(4), repeat=2)}
    first = {}
    for t in range(3):
        subsequent = set()
        for state, same in states:
            for inp in itertools.product(range(2), range(2), range(4)):
                for label, hit in events(state, inp, same).items():
                    if hit:
                        first.setdefault(label, t)
                subsequent.add((update(state, inp), inp[0] == inp[1]))
        states = subsequent
    report = test(exe, circuit, 1)
    check(set(report["signals"]) == {*word, "wa", "ra", "d", "rd"}, report)
    for name in word:
        check(report["signals"][name] == {"kind": "state", "width": 2, "left": int(not ascending),
                                         "right": int(ascending), "signed": False}, report)
    for p in report["properties"]:
        label = p["id"]
        if label not in first:
            check(p["status"] == ("BOUNDED_SAFE" if p["kind"] == "assert" else "NOT_REACHED"), p)
            continue
        check(p["sample"] == first[label] == len(p["trace"]) - 1, (circuit, p, first))
        previous = None
        same = False
        for t, frame in enumerate(p["trace"]):
            state = tuple(int(frame[name], 2) for name in (*word, "rd"))
            inputs = frame["wa"], frame["ra"], int(frame["d"], 2)
            check(state[2] == 0 if previous is None else state == previous, (circuit, p, t))
            check(events(state, inputs, same)[label] == (t == first[label]), (circuit, p))
            previous, same = update(state, inputs), inputs[0] == inputs[1]


def directed(exe):
    report = test(exe, """module m(input logic clk, input logic [1:0] a, input logic [7:0] d);
      logic [7:0] mem [0:3];
      always @(posedge clk) mem[a] <= d;
      written: assert property (@(posedge clk) 1'b1 |=> mem[$past(a)] == $past(d));
      hold: assert property (@(posedge clk) a != 2 |=> mem[2] == $past(mem[2]));
      hit: cover property (@(posedge clk) mem[a] == 8'hfe);
    endmodule""")
    check([p["status"] for p in report["properties"]] ==
          ["BOUNDED_SAFE", "BOUNDED_SAFE", "COVERED"], report)
    report = test(exe, """module m(input logic clk, x);
      logic mem [6:5];
      always_ff @(posedge clk) mem[5] <= x;
      always_ff @(posedge clk) mem[6] <= mem[5];
      copy: assert property (@(posedge clk) 1'b1 |=> mem[6] == $past(mem[5]));
    endmodule""", options=("--details",))
    check(report["properties"][0]["status"] == "BOUNDED_SAFE", report)
    # Signed 2-bit addresses must decode -2, -1, 0 and 1 by bit pattern.
    report = test(exe, """module m(input logic clk, input logic signed [1:0] idx);
      logic [1:0] m2 [1:-2];
      always @(posedge clk) m2[idx] <= idx;
      neg: assert property (@(posedge clk) idx == -1 |=> m2[-1] == 3);
      min: assert property (@(posedge clk) idx == -2 |=> m2[-2] == 2);
      pos: assert property (@(posedge clk) idx == 1 |=> m2[1] == 1);
      alias_check: assert property (@(posedge clk) idx == -2 |-> m2[idx] == m2[-2]);
    endmodule""")
    check(all(p["status"] == "BOUNDED_SAFE" for p in report["properties"]), report)
    report = test(exe, """module m(input logic clk, input logic [7:0] a);
      logic mem [255:0];
      always @(posedge clk) mem[a] <= 1;
      last: assert property (@(posedge clk) a == 255 |=> mem[255]);
      cp: cover property (@(posedge clk) mem[a]);
    endmodule""", options=("--details",))
    check(len(report["signals"]) == 257 and report["properties"][1]["sample"] == 0, report)
    for body in [
        "logic q [0:1]; always @(posedge clk) q[2] <= x;",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[64'h100000000];",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[clk];",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[-1];",
        "logic q [0:2]; always @(posedge clk) q[a] <= x;",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[a];",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[$signed(x)];",
        "logic q [0:1]; always @(posedge clk) q[0] <= x;",
        "logic q [0:1]; always @(posedge clk) q[x] <= x; always @(posedge clk) q[0] <= x;",
        "logic q [0:1]; always @(posedge clk) q <= '{x,x};",
        "logic q [0:1]; always_comb q[x] = x;",
        "logic q [0:1][0:1]; always @(posedge clk) q[x][x] <= x;",
        "logic q [0:1] = '{0,1}; always @(posedge clk) q[x] <= x;",
        "logic q []; always @(posedge clk) q[x] <= x;",
        "logic q [256:0]; always @(posedge clk) q[x] <= x;",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[1'bx];",
        "wire q [0:1]; assign q[0] = x; assign q[1] = x;",
    ]:
        test(exe, "module m(input logic clk, x, input logic [1:0] a); " + body +
             " p: cover property (@(posedge clk) x); endmodule", 2)
    test(exe, "module m(input logic clk, input logic a [0:1]); "
         "p: cover property (@(posedge clk) a[0]); endmodule", 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--seed", type=int, default=312)
    args = parser.parse_args()
    directed(args.native)
    rng = random.Random(args.seed)
    for _ in range(args.count):
        generated(args.native, rng)
    print(f"{args.count} generated memories, ordered writes, reads and bad addresses checked")


if __name__ == "__main__":
    main()
