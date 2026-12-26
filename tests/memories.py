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


def partial(exe, rng):
    """Some addresses select no word: ignore the write and read any value."""
    signed, width = rng.random() < 0.5, rng.choice([1, 1, 2])
    count = 3 if width == 1 else 2
    low = rng.choice([-2, -1, 0] if signed else [0, 1])
    ascending = rng.random() < 0.5
    indices = list(range(low, low + count))
    form = rng.choice(["wa", "wa - (we ? 1 : 0)", "wa + 3'd1"])
    if indices[-1] < 0:  # An unsigned address would select none of the words.
        form = "wa"
    target, value, limit = rng.randrange(1 << width), rng.randrange(1 << width), rng.randrange(4)
    lo, hi = indices[0], indices[-1]
    circuit = f"""module m(input logic clk, input logic {"signed" if signed else ""} [1:0] wa, ra,
        input logic we, input logic [{width - 1}:0] d);
      logic [{width - 1}:0] ram [{f"{lo}:{hi}" if ascending else f"{hi}:{lo}"}];
      logic [{width - 1}:0] rd = 0;
      always @(posedge clk) begin
        {" ".join(f"ram[{i}] <= ram[{i}];" for i in indices)}
        if (we || d == 0) ram[{form}] <= d;
        if (we) rd <= ram[ra];
      end
      late: cover property (@(posedge clk) rd == {target} && $unsigned(ra) == {limit});
      now: assert property (@(posedge clk) ram[ra] != {value} || !we || rd != {target});
      after: assert property (@(posedge clk) $unsigned(ra) == {limit} |=> !we || rd != {value});
    endmodule"""

    def number(raw):
        return raw - 4 if signed and raw >= 2 else raw

    def address(wa, we):
        if form == "wa":
            return number(wa)
        if form == "wa + 3'd1":  # Unsigned, because one operand is. slang extends with zeros.
            return (wa + 1) % 8
        return number(wa) - we if signed else (wa - we) % 2**32

    def reads(state, ra):
        """Pairs of a value and whether it came from a word of the memory."""
        if number(ra) in indices:
            return [(state[indices.index(number(ra))], True)]
        return [(v, False) for v in range(1 << width)]

    def step(state, inputs):
        wa, ra, we, d = inputs
        words, at = list(state[:count]), address(wa, we)
        if (we or d == 0) and at in indices:
            words[indices.index(at)] = d
        for v, known in reads(state, ra) if we else [(state[count], True)]:
            yield (*words, v), known

    def hits(state, inputs, prior):
        """Goals that hold for some value of the combinational read, and if it was known."""
        wa, ra, we, d = inputs
        del wa, d
        rd = state[count]
        if rd == target and ra == limit:
            yield "late", True
        if we and rd == target:
            yield from (("now", known) for v, known in reads(state, ra) if v == value)
        if prior == limit and we and rd == value:
            yield "after", True

    # Track whether a state depends on an unknown value along the path that led to it.
    space = list(itertools.product(range(4), range(4), range(2), range(1 << width)))
    states = {((*words, 0), None): True
              for words in itertools.product(range(1 << width), repeat=count)}
    first = {}
    for t in range(3):
        following = {}
        for (state, prior), clean in states.items():
            for inputs in space:
                for label, known in hits(state, inputs, prior):
                    if first.setdefault(label, [t, False])[0] == t:
                        first[label][1] |= clean and known
                for new, known in step(state, inputs):
                    key = new, inputs[1]
                    following[key] = following.get(key, False) or (clean and known)
        states = following
    report = test(exe, circuit, 1 if {"now", "after"} & first.keys() else 0 if "late" in first else 4,
                  options=("--details",))
    names = [f"ram[{i}]" for i in indices] + ["rd"]
    unknown = 0
    for p in report["properties"]:
        if p["id"] not in first:
            check("trace" not in p, (circuit, p))
            continue
        sample, clean = first[p["id"]]
        check(p["sample"] == sample, (circuit, p, first))
        reported = p.get("unknown_reads", [])
        # Prefer a witness without unknown values, and admit it when there is none.
        check(bool(reported) == (not clean), (circuit, p, first))
        unknown += bool(reported)
        frames = [[int(str(row[n]), 2) for n in names] for row in p["trace"]]
        inputs = [tuple(int(str(row[n]), 2) for n in ("wa", "ra", "we", "d")) for row in p["trace"]]
        listed = {item["sample"] for item in reported}
        check(all(item["memory"] == "ram" for item in reported), p)
        # Any value of an unlisted read must lead to the same states and the same goal.
        for t, (state, inp) in enumerate(zip(frames, inputs)):
            outcomes = list(step(tuple(state), inp))
            if t + 1 < len(frames):
                check(any(list(new) == frames[t + 1] for new, _ in outcomes), (circuit, p, t))
                if t not in listed:
                    check(len({new for new, _ in outcomes}) == 1, (circuit, p, t))
            prior = inputs[t - 1][1] if t else None
            goal = {k for k, _ in hits(tuple(state), inp, prior)}
            check((p["id"] in goal) == (t == sample), (circuit, p, t))
        # A listed read must change a state or the goal for some other value.
        for t in listed:
            matters = t < sample and len(list(step(tuple(frames[t]), inputs[t]))) > 1
            check(matters or (t == sample and p["id"] == "now" and
                              number(inputs[t][1]) not in indices), (circuit, p, t))
        if sample not in listed and p["id"] == "now":
            check(number(inputs[-1][1]) in indices, (circuit, p))
    return unknown


def directed(exe):
    # A write outside the range changes nothing. Such a read has any value.
    report = test(exe, """module m(input logic clk, x, input logic [1:0] a);
      logic q [0:2], r;
      always @(posedge clk) begin q[a] <= x; r <= q[a]; end
      hold: assert property (@(posedge clk) a == 3 |=> q[1] == $past(q[1]));
      wrote: assert property (@(posedge clk) a != 3 |=> q[$past(a)] == $past(x));
      same: assert property (@(posedge clk) a == 3 |=> r == $past(q[2]));
    endmodule""", 1)
    p = {item["id"]: item for item in report["properties"]}
    check(p["hold"]["status"] == p["wrote"]["status"] == "BOUNDED_SAFE", p)
    check(p["same"]["unknown_reads"] == [{"memory": "q", "sample": 0}], p)
    # Neither goal reads r. The first needs a later sample, where r would be X in
    # simulation, so the report still names the read. The second ends before that.
    report = test(exe, """module child(input logic clk, input logic [1:0] a, output logic r);
      logic q [0:2]; always @(posedge clk) begin q[a] <= 1; r <= q[a]; end
    endmodule
    module m(input logic clk, x, input logic [1:0] a);
      wire r; child u(clk, a, r);
      seen: cover property (@(posedge clk) a == 3 ##1 x);
      free: cover property (@(posedge clk) a == 3);
    endmodule""")
    p = {item["id"]: item for item in report["properties"]}
    check(p["seen"]["unknown_reads"] == [{"memory": "u.q", "sample": 0}], p)
    check("unknown_reads" not in p["free"], p)
    # Only a path on which the cover is canceled could do without the unknown value.
    report = test(exe, """module m(input logic clk, dis, x, input logic [1:0] a);
      logic q [0:2]; always @(posedge clk) q[a] <= x;
      out: assume property (@(posedge clk) dis || a == 3);
      met: cover property (@(posedge clk) disable iff (dis) q[a]);
    endmodule""", options=("--details",))
    p = report["properties"][0]
    check(p["sample"] == 0 and p["trace"][0]["dis"] == 0 and
          p["unknown_reads"] == [{"memory": "q", "sample": 0}], p)
    # Addresses of 32 and 40 bits, and one that is never negative as an unsigned value.
    report = test(exe, """module m(input logic clk, x, input logic [39:0] a, input logic signed [32:0] b);
      logic [1:0] q [0:3], r [-1:1];
      always @(posedge clk) begin q[a - 1] <= 2; r[b] <= 1; end
      high: assert property (@(posedge clk) a == 40'h8000000001 |=> q[0] == $past(q[0]));
      low: assert property (@(posedge clk) a == 4 |=> q[3] == 2);
      minus: assert property (@(posedge clk) b == -1 |=> r[-1] == 1);
      other: assert property (@(posedge clk) b == 33'h0ffffffff |=> r[-1] == $past(r[-1]));
      c: cover property (@(posedge clk) a == 0);
    endmodule""")
    check(all("trace" not in p for p in report["properties"][:4]), report)
    for mode, label in (("--induct", "p"), ("--k-induct", "1")):
        source = "module m(input logic clk, input logic a); logic q [0:0]; " \
                 "always @(posedge clk) q[a] <= 1; p: assert property (@(posedge clk) 1'b1); " \
                 "c: cover property (@(posedge clk) q[a]); endmodule"
        test(exe, source, 2, options=(mode, label, *(("p",) if mode == "--k-induct" else ())))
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
    # Nothing has to search for the words that a witness does not need.
    report = test(exe, """module m(input logic clk, we, input logic [11:0] wa, ra,
                               input logic [31:0] d);
      logic [31:0] mem [4096], q; logic [1:0] n = 0;
      always_ff @(posedge clk) begin
        if (we) begin mem[wa] <= d; n <= n + 1; end
        q <= mem[ra];
      end
      third: cover property (@(posedge clk) n == 3);
      stored: cover property (@(posedge clk) we ##1 mem[7] == 32'd77);
      kept: assert property (@(posedge clk) !we |=> $stable(mem[4095]));
      written: assert property (@(posedge clk) we && wa == 4095 |=> mem[4095] == $past(d));
    endmodule""", options=("--details",), depth=4)
    goals = {p["id"]: p for p in report["properties"]}
    check([p["status"] for p in goals.values()] == ["COVERED"] * 2 + ["BOUNDED_SAFE"] * 2 and
          goals["third"]["sample"] == 3 and len(report["signals"]) == 4102, goals.keys())
    for row in goals["third"]["trace"]:
        check(all(int(row[name]) == 0 for name in ("wa", "ra", "d", "mem[0]", "mem[4095]")),
              (row["wa"], row["ra"], row["d"]))
    for body in [
        "logic q [0:1]; always @(posedge clk) q[2] <= x;",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[64'h100000000];",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[clk];",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[-1];",
        "logic q [0:1]; always @(posedge clk) q[0] <= x; wire r = q[x]; "
        "c: cover property (@(posedge clk) r);",
        "logic q [0:1]; always @(posedge clk) q[0] <= x; wire r = q[1]; "
        "c: cover property (@(posedge clk) r);",
        "logic q [0:1]; always @(posedge clk) q[x] <= x; always_ff @(posedge clk) q[0] <= x;",
        "logic q [0:1]; always_comb q[x] = x;",
        "logic q [0:1] = '{0,1'bx}; always @(posedge clk) q[x] <= x;",
        "logic q [0:1] = '{0,x}; always @(posedge clk) q[x] <= x;",
        "logic q []; always @(posedge clk) q[x] <= x;",
        "logic q [0:1]; always @(posedge clk) q[x] <= q[1'bz];",
        "logic q [2:3]; always_ff @(posedge clk) q[x] <= 1; always @(posedge clk) q[2] <= 1;",
        "logic q [2:3]; always @(posedge clk) begin q[3] <= 1; q[2] <= q[x]; end",
        "wire q [0:1]; assign q[1] = x; c: cover property (@(posedge clk) q[x]);",
        "logic q [2:3]; always @(posedge clk) begin q[2] <= 1; q[3] <= 1; q[x] <= 1; end",
    ]:
        test(exe, "module m(input logic clk, x, input logic [1:0] a); " + body +
             " p: cover property (@(posedge clk) x); endmodule", 2)
    test(exe, "module m(input logic clk, input logic a [0:256]); "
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
    unknown = sum(partial(args.native, rng) for _ in range(args.count))
    print(f"{args.count} generated memories and {args.count} with missing words checked, "
          f"{unknown} witnesses need an unknown value")


if __name__ == "__main__":
    main()
