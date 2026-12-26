# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Resets and disable conditions that follow single bits of vectors.

In designs of other tests some inputs with one bit become bits of a vector, which can have any
range and more bits. Every result must stay the same, also if the bits come from wires that
collect them again. The report shows the vector as one input and names the bit of each pulse.
Conditions on whole vectors, such as "|rst", are compared with the same condition on single
inputs. With --sim the simulator replays witnesses.
"""
import argparse
import itertools
import json
import random
import re
from collections import Counter
from pathlib import Path

from disable import rejected, replay
from random_diff import check
from several_clocks import facts, recorded, run
from top_interfaces import HEAD, ports_of


def ranges(rng, width):
    right = rng.randint(-2, 4)
    left = right + width - 1
    return (left, right) if rng.random() < 0.6 else (right, left)


def index(left, right, place):
    return right + place if left >= right else right - place


class Bundle:
    """A design with some inputs in vectors."""

    def __init__(self, rng, source):
        self.text = None
        head = HEAD.search(source)
        ports = head and ports_of(head[1])
        if not ports or "kf_" in source:
            return
        clocks = set(re.findall(r"@\(posedge (\w+)", source))
        single = [name for direction, kind, name, array in ports if direction == "input"
                  and not array and kind in ("logic", "bit", "") and name not in clocks]
        # An event may only name a reset next to the clock.
        single = [name for name in single if name != "clk"]
        if not single:
            return
        chosen = rng.sample(single, rng.randint(1, len(single)))
        # Two vectors sometimes.
        cut = rng.randint(1, len(chosen)) if rng.random() < 0.3 else len(chosen)
        self.places, own, wires = {}, [], []
        for number, group in enumerate(filter(None, (chosen[:cut], chosen[cut:]))):
            width = max(2, len(group) + rng.randint(0, 2))
            left, right = ranges(rng, width)
            for name, place in zip(group, rng.sample(range(width), len(group))):
                self.places[name] = f"kf_{number}", place, index(left, right, place)
            own.append(f"input logic [{left}:{right}] kf_{number}")
        # The bits can pass through another vector or come straight from the input.
        shuffled = rng.sample(sorted(self.places), len(self.places))
        self.style = rng.choice(["wire", "inline", "again"])
        body = source[head.end():]
        if self.style == "again":
            parts = ", ".join(self.bit(name) for name in shuffled)
            wires.append(f"  wire [{len(shuffled) - 1}:0] kf_all = {{{parts}}};")
            again = {name: f"kf_all[{len(shuffled) - 1 - i}]" for i, name in enumerate(shuffled)}
        else:
            again = {name: self.bit(name) for name in shuffled}
        wires += [f"  wire {name} = {again[name]};" for name in shuffled]
        if self.style != "wire":
            # Everywhere, because no process may read a wire behind the signal of its event.
            body = re.sub(r"(?<![.\w$'])(\w+)\b(?!\s*:\s*(?:assert|assume|cover))",
                          lambda m: again.get(m[1], m[1]), body)
        own += [" ".join(port).strip() for port in ports if port[2] not in self.places]
        rng.shuffle(own)
        self.text = (source[:head.start()] + f"module m({', '.join(own)});\n" + "\n".join(wires)
                     + body)

    def bit(self, name):
        vector, _, place = self.places[name]
        return f"{vector}[{place}]"


def pulses_of(report):
    return [pulse for goal in report.get("properties", []) for pulse in goal.get("reset_pulses", [])]


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        for _ in range(2):
            design = Bundle(rng, source)
            if not design.text:
                counts["left out"] += 1
                continue
            line, report = run(args.native, design.text, options)
            found = json.loads(json.dumps(facts(report))) if report else None
            check(found == wanted, (design.text, options, wanted, found, line))
            counts["rejected as before" if code == 2 and not wanted else "same"] += 1
            if not report or "signals" not in report:
                continue
            # The vectors look as if nothing had split them.
            inputs = {name: meta for name, meta in report["signals"].items()
                      if meta["kind"] == "input"}
            check(not any("[" in name and name.startswith("kf_") for name in inputs), inputs)
            for goal in report.get("properties", []):
                for row in goal.get("trace", []):
                    check(row.keys() <= report["signals"].keys() and all(
                        len(str(row[name])) == inputs[name]["width"] for name in inputs), goal)
            # Only bits with a name in the original design can have pulses.
            named = {(vector, place) for vector, place, _ in design.places.values()}
            pulses = [pulse for pulse in pulses_of(report) if pulse["input"].startswith("kf_")]
            check(all((pulse["input"], pulse["bit"]) in named for pulse in pulses),
                  (design.text, pulses))
            counts["with pulses"] += bool(pulses)
            if args.sim and simulated(args.sim, rng, design, report):
                counts["replayed"] += 1
    return counts


def simulated(sim, rng, design, report):
    """Replay one of the witnesses, if the simulator can."""
    goals = [p for p in report.get("properties", []) if "trace" in p and not p.get("unknown_reads")]
    if not goals or re.search(r"\$past|within|##0|\[i\]", design.text):
        return False
    # Simulation gives X for 3'b00x < 6, although no value changes the result.
    if re.search(r"'[bh]?[01]*x", design.text):
        return False
    # The simulator rejects a sequence that never matches, also if nothing repeats it.
    if "[*0]" in design.text:
        return False
    # Nor does it accept a named sequence with a clock inside a property with one.
    if re.search(r"\bsequence \w+[^;]*; @", design.text):
        return False
    states = [name for name, meta in report["signals"].items() if meta["kind"] == "state"]
    if any(name.endswith("]") for name in states):
        return False
    goal = rng.choice([p for p in goals if p.get("reset_pulses")] or goals)
    # Several pulses at once can meet in one gate, whose output the simulator updates only once.
    if any(count > 1 for count in Counter(
            (p["before_sample"], p.get("moment", 0)) for p in goal.get("reset_pulses", [])).values()):
        return False
    # Each property needs a line of its own.
    if len(re.findall(r"\b(?:assert|assume|cover)\b", next(
            line for line in design.text.splitlines()
            if re.search(rf"\b{goal['id'].rpartition('.')[2]}\s*:", line)))) != 1:
        return False
    replay(sim, design.text, report, goal["id"], states)
    return True


# Conditions on a vector of three bits, and the same for single inputs v0, v1 and v2.
CONDITIONS = [("|v", "v0 | v1 | v2"), ("v != 0", "v0 || v1 || v2"), ("!v", "!(v0 | v1 | v2)"),
              ("&v", "v0 & v1 & v2"), ("v != 7", "!(v0 && v1 && v2)"), ("~&v", "!v0 | !v1 | !v2"),
              ("v == 5", "v0 && !v1 && v2"), ("~v[2:1] == 2'b00", "v1 & v2"), ("v[LOW]", "v0"),
              ("v[HIGH] || v[LOW]", "v0 | v2"), ("v[2:1] != 2'b00", "v1 | v2"),
              ("v[1:0] != 2'b10", "v0 | !v1"), ("{v[LOW], 1'b0} != 0", "v0"),
              ("v[HIGH] ? v[LOW] : !v[LOW]", "v2 ? v0 : !v0"), ("v && 1", "v0 | v1 | v2"),
              ("((v ^ 3'd0) == 3'd1) && 0 || v[LOW]", "v0"), ("(v & 3'b101) != 0", "v0 | v2"),
              ("(v | 3'b010) != 7", "!(v0 & v2)"), ("$signed(v[1:0]) != 3'sb111", "!(v0 & v1)"),
              ("$signed(v[1:0]) != 3'sb001", "v1 | !v0"), ("{1'b0, v[LOW]} && v[HIGH]", "v0 & v2"),
              ("(v[LOW] || 2'b10) && v[HIGH]", "v2")]


def whole(exe, rng, sim):
    """Conditions on the whole vector as a reset and as a disable condition."""
    counts = Counter()
    for vector, single in CONDITIONS:
        ascending = rng.random() < 0.5
        low, high, first = (3, 1, "1:3") if ascending else (4, 6, "6:4")
        # A part select counts from the left as the declaration does.
        text = re.sub(r"\[(\d):(\d)\]", lambda m: "[" + ":".join(
            str(low + (-int(n) if ascending else int(n))) for n in m.groups()) + "]", vector)
        text = text.replace("LOW", str(low)).replace("HIGH", str(high))
        kind = rng.choice(["posedge", "negedge"])
        edge = "" if kind == "posedge" else "!"
        depth = rng.randint(3, 5)
        body = """  wire on = {edge}({condition});
  logic q = 0; logic [1:0] n;
  always_ff @(posedge clk or {kind} on) if ({edge}on) q <= 0; else q <= d;
  always_ff @(posedge clk) n <= {{n[0], q}};
  assume_d: assume property (@(posedge clk) disable iff ({edge}on) d |=> {{d, q}} != 1);
  a: assert property (@(posedge clk) d |=> q);
  b: assert property (@(posedge clk) disable iff ({edge}on) d |=> q);
  c: cover property (@(posedge clk) d ##1 !q ##1 n == 2);
  e: cover property (@(posedge clk) disable iff ({edge}on) d ##1 !d ##1 n == 1 && d);
"""
        # What each value can leave behind after a change for a moment.
        for number in range(8):
            for name, goal in (("stay", "d ##1 q"), ("gone", "!({edge}on) && d ##1 !q"),
                               ("kept", "disable iff ({edge}on) d ##1 1")):
                body += (f"  {name}{number}: cover property (@(posedge clk) {goal} && "
                         f"VALUE == {number});\n")
        body += "endmodule"
        parts = dict(edge=edge, kind=kind)
        # An assumption over several samples needs an OR of terms.
        if re.search(r"^!\(.*\||\?|^[^(]*&", single) or "2'b10)" in vector:
            body = body.replace("  assume_d: assume property (@(posedge clk) disable iff ({edge}on) ",
                                "  assume_d: assume property (@(posedge clk) ")
            body = re.sub(r"  (?:[be]|kept\d): .*\n", "", body)
        proof = "b" if "  b:" in body else "a"
        for options in (["m", str(depth)], ["--k-induct", proof, "m", "1"]):
            results = []
            for head, condition, value in ((f"input logic [{first}] v", text, "v"),
                                           ("input logic v2, v1, v0", single, "{v2, v1, v0}")):
                source = f"module m(input logic clk, d, {head});\n" + body.format(
                    condition=condition, **parts).replace("VALUE", value)
                line, report = run(exe, source, options)
                check(report, (source, line))
                results.append((source, facts(report), report))
            check(results[0][1] == results[1][1], results)
            counts[results[0][1][0]] += 1
            if sim and options[0] == "m":
                source, _, report = results[0]
                for goal in report["properties"]:
                    if "trace" in goal and len(goal.get("reset_pulses", [])) < 2:
                        states = [name for name, meta in report["signals"].items()
                                  if meta["kind"] == "state"]
                        replay(sim, source, report, goal["id"], states)
                        counts["replayed"] += 1
    return counts


def reachable(exe, rng):
    """Two registers with resets from bits of one vector: every pair of values that a gap can
    leave must be reachable and no other one, for any function of three bits."""
    names = ["v[2]", "v[3]", "v[4]"]
    choices = [f"{'!' if rng.random() < 0.5 else ''}{name}" for name in names]
    first = rng.choice([choices[0], f"{choices[0]} | {choices[1]}", f"{choices[0]} & {choices[1]}",
                        f"{names[2]} ? {names[0]} : {names[1]}"])
    second = rng.choice([choices[1], choices[2], f"{choices[1]} & {choices[2]}",
                         f"{choices[1]} | {choices[2]}"])
    outcome = {}
    python = {}
    for text in (first, second):
        words = re.sub(r"v\[(\d)\]", lambda m: f"x[{int(m[1]) - 2}]", text).replace("!", " 1 ^ ")
        choose = re.fullmatch(r"(\S+) \? (\S+) : (\S+)", words)
        python[text] = f"{choose[2]} if {choose[1]} else {choose[3]}" if choose else re.sub(
            r"1 \^ (x\[\d\])", r"(1 ^ \1)", words)

    def active(text, x):
        return bool(eval(python[text], {"x": x}))
    values = list(itertools.product((0, 1), repeat=3))
    # What all values that come up between two edges reset together, for any set of them.
    marks = {(active(first, x), active(second, x)) for x in values}
    together = {(False, False)}
    for _ in range(2):
        together |= {(a or c, b or d) for a, b in together for c, d in marks}
    for after in values:
        a, b = active(first, after), active(second, after)
        for hit in itertools.product((False, True), repeat=2):
            outcome[after, hit] = hit in {(a or c, b or d) for c, d in together}
    lines = [f"module m(input logic clk, input logic [4:2] v);",
             f"  wire r = {first}, s = {second}; logic a = 0, b = 0;",
             "  always_ff @(posedge clk or posedge r) if (r) a <= 0; else a <= 1;",
             "  always_ff @(posedge clk or posedge s) if (s) b <= 0; else b <= 1;"]
    goals = {}
    for after in values:
        for hit in itertools.product((False, True), repeat=2):
            name = f"g{len(goals)}"
            number = sum(bit << i for i, bit in enumerate(after))
            goals[name] = outcome[after, hit]
            lines.append(f"  {name}: cover property (@(posedge clk) v == {number} && "
                         f"a == {int(not hit[0])} && b == {int(not hit[1])});")
    source = "\n".join([*lines, "endmodule"])
    _, report = run(exe, source, ["m", "2"])
    # At sample 0 both registers are still 0, so only sample 1 shows anything else.
    found = {p["id"]: p["status"] == "COVERED" for p in report["properties"]}
    check(found == goals, (source, goals, found))


def directed(exe, sim):
    # One reset for each element, from an input with any range, through ports.
    source = """module bank(input logic clk, rst_n, d, output logic q);
      always_ff @(posedge clk or negedge rst_n) if (!rst_n) q <= 0; else q <= d;
    endmodule
    module m(input logic clk, input logic signed [0:3] rst_n, input logic [1:0] d);
      wire [1:0] q;
      for (genvar i = 0; i < 2; i++) begin : g
        bank u(.clk, .rst_n(rst_n[i + 1]), .d(d[i]), .q(q[i]));
      end
      one: assert property (@(posedge clk) d[0] |=> q[0]);
      two: assert property (@(posedge clk) disable iff (!rst_n[1]) d[0] |=> q[0]);
      odd: cover property (@(posedge clk) rst_n == -4'sd8 && d == 3 ##1 q == 2 && rst_n == -1);
      low: cover property (@(posedge clk) &rst_n[1:2] && d == 3 ##1 q == 1 && rst_n == 4'sd7);
    endmodule"""
    line, report = run(exe, source, ["--details", "m", "4"], 1)
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"one": ("FAILED", 1), "two": ("BOUNDED_SAFE", None), "odd": ("NOT_REACHED", None),
                    "low": ("COVERED", 1)}, report)
    check(report["signals"]["rst_n"] == {"kind": "input", "width": 4, "signed": True, "left": 0,
                                         "right": 3}, report)
    low, = [p for p in report["properties"] if p["id"] == "low"]
    check(low["reset_pulses"] == [{"input": "rst_n", "bit": 1, "before_sample": 1}]
          and low["trace"][1]["rst_n"] == "0111", low)
    if sim:
        for goal in ("one", "low"):
            replay(sim, source, report, goal, [name for name, meta in report["signals"].items()
                                               if meta["kind"] == "state"])
    # Structures, arrays and interfaces. Other bits can go into data.
    source = """package p; typedef struct packed { logic [3:0] data; logic [1:0] rst; } pins_t;
    endpackage
    interface bus(input logic clk); logic [2:1] rst_n; modport top(input clk, rst_n); endinterface
    module m(input p::pins_t pins, input logic [1:0] off [2], bus.top b);
      logic [3:0] q; logic r, s;
      always_ff @(posedge b.clk or posedge pins.rst[1])
        if (pins.rst[1]) q <= 0; else q <= pins.data;
      always_ff @(posedge b.clk or posedge off[1][0]) if (off[1][0]) r <= 0; else r <= 1;
      always_ff @(posedge b.clk or negedge b.rst_n[2]) if (!b.rst_n[2]) s <= 0; else s <= 1;
      wire [2:1] rst_n = b.rst_n;
      a: cover property (@(posedge b.clk) q == 5 && rst_n == 2 && off[1] == 0 && pins == 6'h3c
        ##1 off[1] == 2 && rst_n == 2 && q == 15 && !r && !s);
      b1: assert property (@(posedge b.clk) disable iff (pins.rst != 0) pins.data == 3 |=> q == 3);
      b2: assert property (@(posedge b.clk) disable iff (pins.rst[0]) pins.data == 3 |=> q == 3);
    endmodule"""
    line, report = run(exe, source, ["--details", "m", "4"], 1)
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"a": ("COVERED", 1), "b1": ("BOUNDED_SAFE", None), "b2": ("FAILED", 1)}, report)
    names = {name: meta["width"] for name, meta in report["signals"].items()
             if meta["kind"] == "input"}
    check(names == {"pins": 6, "off[0]": 2, "off[1]": 2, "b.rst_n": 2}, names)
    goal, = [p for p in report["properties"] if p["id"] == "a"]
    check({(p["input"], p["bit"]) for p in goal["reset_pulses"]}
          == {("off[1]", 0), ("b.rst_n", 1)}, goal)
    # Proofs name the vector again.
    source = """module m(input logic clk, input logic [2:0] rst, input logic d);
      logic [2:0] n = 0;
      always_ff @(posedge clk or posedge rst[1]) if (rst[1]) n <= 0; else if (n != 5) n <= n + d;
      a: assert property (@(posedge clk) n <= 5);
      b: assert property (@(posedge clk) disable iff (rst[1]) d && n == 2 |=> n == 3);
      c: assert property (@(posedge clk) n != 5);
    endmodule"""
    for options, status in ((["--k-induct", "a", "--k-induct", "b", "m", "2"], "ALL_UNSAT"),
                            (["--k-induct", "b", "m", "2"], "ALL_UNSAT"),
                            (["--k-induct", "c", "m", "2"], "STEP_SAT"),
                            (["--find-invariant", "a", "m"], "INVARIANT_FOUND"),
                            (["--find-invariant", "b", "m"], "INVARIANT_FOUND"),
                            (["--find-invariant", "c", "m"], "FAILED")):
        line, report = run(exe, source, options)
        check(line == status and "rst[" not in json.dumps(report), (options, line, report))


def conditions(exe):
    """Conditions on two bits of one wire must be the same in a proof as on two inputs."""
    either = [f"disable iff ({sign}{bit})" for sign in ("", "!") for bit in ("w[0]", "w[1]")] + [""]
    for one, other in itertools.product(either, either):
        body = f"""
          logic [1:0] q = 2;
          always_ff @(posedge clk) q <= {{q[0], w[0]}};
          e: assume property (@(posedge clk) {one} (q != 1) ##[1:$] w[0] |-> q[0]);
          p: assert property (@(posedge clk) {other} (q != 1) ##[1:$] w[0] |-> q[0]);
        endmodule"""
        vector = "input logic [2:0] u, input logic [3:2] v);\n wire [1:0] w = {u[1], v[2]};"
        for mode in (["--k-induct", "p", "m", "4"], ["--find-invariant", "p", "m"]):
            lines = []
            for ports, text in ((vector, body), ("r, d);", body.replace("w[1]", "r").replace("w[0]", "d"))):
                lines.append(run(exe, f"module m(input logic clk, {ports}{text}", mode)[0])
            check(lines[0] == lines[1] and lines[0] != "", (one, other, mode, lines))


def rejections(exe):
    head = "module m(input logic clk, d, input logic [2:0] v);\n logic q;\n"
    tail = "\n p: assert property (@(posedge clk) d |-> d);\nendmodule\n"
    form = "asynchronous reset must combine bits of inputs and registers with and, or, not"
    for condition, reason in (("v + 1 == 3", form), ("^v", form), ("v < 3", form),
                              ("v[d]", form), ("v[2] & !v[2]", "must be able to change"),
                              ("v[0] & 1'b0", form)):
        rejected(exe, ["m", "3"], f"{head} wire k = {condition}; always_ff @(posedge clk or posedge k)"
                 f" if (k) q <= 0; else q <= d;{tail}", reason)
    # The first branch must test the same bit.
    for test in ("v[0]", "v", "!v[1]", "v[1] | v[0]"):
        rejected(exe, ["m", "3"], f"{head} always_ff @(posedge clk or posedge v[1])"
                 f" if ({test}) q <= 0; else q <= d;{tail}", "the first branch must test")
    # As one input the vector would be fine here, but with bits of its own an AND of two could be
    # true for a moment.
    rejected(exe, ["m", "3"], f"""{head} always_ff @(posedge clk or posedge v[1])
        if (v[1]) q <= 0; else q <= d;
      a: assume property (@(posedge clk) disable iff (v == 1) d |=> q);{tail}""",
             "disable iff across samples requires an OR of terms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay the witnesses")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    args.sim = args.sim.resolve(strict=True) if args.sim else None
    rng = random.Random(args.seed)
    directed(args.native, args.sim)
    rejections(args.native)
    conditions(args.native)
    vectors = whole(args.native, rng, args.sim)
    for _ in range(4 * args.count):
        reachable(args.native, rng)
    counts = compared(args, rng)
    print("Inputs in vectors:", ", ".join(f"{n} {name}" for name, n in counts.items()))
    print("Conditions on vectors:", ", ".join(f"{n} {name}" for name, n in vectors.items()))


if __name__ == "__main__":
    main()
