# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Signals without a driver that --free gives any value.

Designs of other tests lose some of their input ports. The same names are then signals without a
driver, in the top or in instances, as variables, nets, elements of arrays or outputs of children,
or bits of a signal whose other bits have a driver. The checker rejects such a design and names
the signal or the bits. With --free for each signal that it names
every result must be the same as with the ports. With --sim the simulator replays the witnesses,
for which the testbench has to drive signals inside the design.
"""
import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

from disable import rejected, replay
from random_diff import check
from several_clocks import facts, recorded, run
from top_interfaces import HEAD, ports_of

ONLY = "--free expects a signal without a driver, not "
UNDRIVEN = re.compile(r"invalid or unsupported: undriven signal: (\S+?)(?:, (?:in|needed by) "
                      r"property \S+)? \(\S+:\d+:\d+\)")


class Open:
    """A design without some of its input ports."""

    def __init__(self, rng, source):
        self.text = None
        head = HEAD.search(source)
        ports = head and ports_of(head[1])
        if not ports:
            return
        kept, body, modules, self.names, self.inside = [], [], [], {}, {}
        self.arrays = set()
        for i, (direction, kind, name, array) in enumerate(ports):
            if direction == "output" or array or name == "clk" or rng.random() < 0.4:
                kept.append(" ".join((direction, kind, name, array)).strip())
                continue
            kind = " ".join(re.sub(r"\b(wire|reg|logic)\b", "", kind).split())
            two = kind.startswith("bit")
            kind = kind if two else f"logic {kind}".strip()
            form = rng.randrange(12)
            if form >= 6 and self.partly(rng, i, kind, name, body, modules, source):
                continue
            form %= 6
            if form == 0 or form == 1 and two:
                body.append(f"  {kind} {name};")
                self.names[name] = name
            elif form == 1:
                body.append(f"  wire {kind} {name};")
                self.names[name] = name
            elif form == 2:
                body.append(f"  {kind} kf_{i} [1:3]; wire {kind} {name} = kf_{i}[2];")
                self.names[f"kf_{i}"] = name
                self.arrays.add(f"kf_{i}")
            elif form == 3:
                # The output has the name of the signal that it is connected to.
                modules.append(f"module kf_{i}(output {kind} x); endmodule")
                body.append(f"  wire {kind} {name}; kf_{i} kf_u{i}(.x({name}));")
                self.names[name], self.inside[name] = name, f"kf_u{i}.x"
            elif form == 4:
                modules.append(f"module kf_{i}; {kind} x; endmodule")
                body.append(f"  kf_{i} kf_u{i} [1:0] (); wire {kind} {name} = kf_u{i}[1].x;")
                self.names[f"kf_u{i}[1].x"] = name
            else:
                body.append(f"  if (1) begin : kf_{i} {kind} x; end wire {kind} {name} = kf_{i}.x;")
                self.names[f"kf_{i}.x"] = name
        if not self.names:
            return
        self.text = "\n".join([*modules, source[:head.start()]]) + \
            f"module m({', '.join(kept)});\n" + "\n".join(body) + source[head.end():]

    def partly(self, rng, i, kind, name, body, modules, source):
        """Take the bits from a signal that has a driver for the bits beside them."""
        plain = re.fullmatch(r"(?:logic|bit)( signed)?(?: \[(-?\d+):(-?\d+)\])?", kind)
        if not plain:
            return False
        width = abs(int(plain[2]) - int(plain[3])) + 1 if plain[2] else 1
        signal, assign = f"kf_{i}", rng.choice(["assign {};", "always_comb {};"])
        value = f"{rng.getrandbits(8)}"
        form = rng.choice(["vector", "output", "member", "element", "row", "word"])
        if form in ("vector", "output"):
            low, high = rng.randint(0, 2), rng.randint(0, 2)
            low += not low + high
            size, end = low + width + high, rng.choice([0, 0, 1, rng.randint(-3, 5)])
            up = rng.random() < 0.3
            place = (lambda n: end + size - 1 - n) if up else (lambda n: end + n)
            some = lambda first, count: f"[{place(first + count - 1)}:{place(first)}]" \
                if count > 1 else f"[{place(first)}]"
            bits = f"logic [{place(size - 1)}:{place(0)}]"
            drive = " ".join(assign.format(f"{signal}{some(first, count)} = {count}'({value})")
                             for first, count in ((0, low), (low + width, high)) if count)
            free = signal + some(low, width)
            if form == "output":
                modules.append(f"module kf_m{i}(output {bits} x); {drive.replace(signal, 'x')} "
                               "endmodule")
                body.append(f"  wire {bits} {signal}; kf_m{i} kf_u{i}(.x({signal}));")
                self.inside[free] = f"kf_u{i}.x" + some(low, width)
            else:
                body.append(f"  {bits} {signal}; {drive}")
        elif form == "member":
            free = signal + ".x"
            body.append(f"  struct packed {{ logic a; {kind} x; logic [2:1] b; }} {signal}; " +
                        assign.format(f"{signal}.a = 1'({value})") + " " +
                        assign.format(f"{signal}.b[2] = 1'({value})"))
        elif form == "row":
            free = signal + "[1]"
            body.append(f"  logic [0:2][{width - 1}:0] {signal}; " +
                        assign.format(f"{signal}[0] = {width}'({value})") + " " +
                        assign.format(f"{signal}[2] = {width}'({value})"))
        elif form == "element":
            free = signal + "[1]"
            body.append(f"  {kind} {signal} [1:2]; " +
                        assign.format(f"{signal}[2] = {width}'({value})"))
        else:
            # A word of a memory. The added register may not change when samples are taken.
            if "@(posedge clk" not in source or re.search(r"(?:negedge|edge) clk|clk[_2-9]", source):
                return False
            free = signal + "[1]"
            body.append(f"  {kind} {signal} [1:2]; always_ff @(posedge clk) "
                        f"{signal}[2] <= {width}'({value});")
        body.append(f"  wire {kind} {name} = {free};")
        self.names[free] = name
        return True


def follow(exe, text, names, options):
    """Give a value to each signal that a message names, or to all of them.

    A reset that needs several signals is rejected before the checker knows their drivers."""
    given = []
    while True:
        line, report = run(exe, text, [*options, *(f"--free={name}" for name in given)])
        found = UNDRIVEN.fullmatch(line)
        if not found and not report and "reset" in line and len(given) < len(names):
            given = list(names)
            continue
        # A word of a memory that no write reaches has no driver either, but it is part of an array.
        if not found or found[1] not in names:
            return given, line, report
        check(not report and found[1] not in given, (text, given, line))
        given.append(found[1])


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        design = Open(rng, source)
        if not design.text:
            counts["left out"] += 1
            continue
        given, line, report = follow(args.native, design.text, design.names, options)
        found = json.loads(json.dumps(facts(report))) if report else None
        check(found == wanted and set(given) <= design.names.keys(),
              (design.text, options, given, wanted, found, line))
        if code == 2 and not wanted:
            counts["rejected as before"] += 1
            continue
        check(report.get("free", []) == sorted(given), (design.text, given, report))
        counts["same"] += 1
        counts["signals"] += len(given)
        if "signals" not in report:
            continue
        kinds = {array if (array := name.partition("[")[0]) in design.arrays else name:
                 meta["kind"] for name, meta in report["signals"].items()}
        check({name for name, kind in kinds.items() if kind == "free"} == set(given) and
              not any(name.startswith("kf_") for name in report.get("arrays", {})),
              (design.text, given, kinds))
        # The simulator has to assign the signal in the child.
        check(all(report["signals"][name].get("storage") == design.inside[name]
                  for name in design.inside.keys() & set(given)), (design.text, report["signals"]))
        if args.sim and simulated(args.sim, rng, design, report):
            counts["replayed"] += 1
    return counts


def meets(design):
    """Whether a reset reads several of the signals.

    Some pass through a port and arrive later, so the reset can get a pulse for no time. The
    witness shows the order of the changes that gives none."""
    wires = dict(re.findall(r"(?:wire|assign) (?:logic )?(\w+) = ([^;]*);", design.text))
    for event in re.findall(r"@\(posedge clk or (.*)", design.text):
        found, left = set(), [event]
        while left:
            for name in set(re.findall(r"\w+", left.pop())) - found:
                found.add(name)
                left.append(wires.get(name, ""))
        if len(found & set(design.names.values())) > 1:
            return True
    return False


def simulated(sim, rng, design, report):
    """Replay one of the witnesses, if the simulator can."""
    goals = [p for p in report.get("properties", []) if "trace" in p and not p.get("unknown_reads")]
    if not goals or re.search(r"\$past|within|##0|\[i\]", design.text) or meets(design):
        return False
    # The simulator accepts no named sequence with a clock inside a property with one.
    if re.search(r"\bsequence \w+[^;]*; @", design.text):
        return False
    states = [name for name, meta in report["signals"].items() if meta["kind"] == "state"]
    if any(name.endswith("]") for name in states):
        return False
    goal = rng.choice(goals)
    # Each property needs a line of its own.
    if len(re.findall(r"\b(?:assert|assume|cover)\b", next(
            line for line in design.text.splitlines()
            if re.search(rf"\b{goal['id'].rpartition('.')[2]}\s*:", line)))) != 1:
        return False
    replay(sim, design.text, report, goal["id"], states)
    return True


# Bound checks often follow any one entry of a memory in this way.
TABLE = """module table_check(input logic clk, we,
                   input logic [1:0] wa, ra, input logic [2:0] d, q);
  logic [1:0] pick; logic [2:0] last = 0;
  same: assume property (@(posedge clk) ##1 $stable(pick));
  always_ff @(posedge clk) if (we && wa == pick) last <= d;
  read: assert property (@(posedge clk) ra == pick |-> q == last);
  hit: cover property (@(posedge clk) pick == 2 && last == 5 ##1 pick == 2 && last == 3);
endmodule
module m(input logic clk, we, input logic [1:0] wa, ra, input logic [2:0] d, output logic [2:0] q);
  logic [2:0] t [4] = '{default: 0}; always_ff @(posedge clk) if (GUARD) t[wa] <= d;
  assign q = t[ra];
  table_check c(.*);
endmodule
"""


def directed(exe, sim):
    pick = ["--free", "c.pick"]
    good, bad = TABLE.replace("GUARD", "we"), TABLE.replace("GUARD", "we && !(wa == 3 && d == 6)")
    _, report = run(exe, good, ["--details", "m", "6", *pick], 0)
    check([(p["id"], p["status"], p.get("sample")) for p in report["properties"]] ==
          [("c.read", "BOUNDED_SAFE", None), ("c.hit", "COVERED", 2)]
          and report["free"] == ["c.pick"]
          and report["signals"]["c.pick"]["kind"] == "free", report)
    # The assumption holds, so the value never changes.
    check(len({row["c.pick"] for row in report["properties"][1]["trace"]}) == 1, report)
    _, report = run(exe, bad, ["--details", "m", "6", *pick], 1)
    read, = [p for p in report["properties"] if p["id"] == "c.read"]
    check(read["sample"] == 1 and read["trace"][0]["c.pick"] == "11", read)
    if sim:
        replay(sim, bad, report, "c.read")
    # Without the assumption the signal can be another one at each sample.
    lines = bad.splitlines()
    free = "\n".join(line for line in lines if "same:" not in line)
    _, report = run(exe, free.replace("we && !(wa == 3 && d == 6)", "we"), ["m", "6", *pick], 1)
    # Proofs have the same list. Each word of the table is a register there.
    for options, wanted in ((["--k-induct", "c.read", "m", "2"], "STEP_SAT"),
                            (["--find-invariant", "c.read", "m"], None)):
        line, report = run(exe, good, [*options, *pick])
        check(report["free"] == ["c.pick"] and (wanted is None or line == wanted), (line, report))
    line, report = run(exe, "module m(input logic clk); logic f; logic q = 0; always_ff @(posedge "
                       "clk) q <= q && f; p: assert property (@(posedge clk) !q); endmodule",
                       ["--induct", "p", "m", "--free", "f"], 0)
    check(report["free"] == ["f"], report)

    # A free signal can reset registers between two samples, also as a bit of a vector.
    source = """module m(input logic clk, a); logic r; wire [2:1] v; logic q = 0, p = 0;
      always_ff @(posedge clk or posedge r) if (r) q <= 0; else q <= 1;
      always_ff @(posedge clk or negedge v[2]) if (!v[2]) p <= 0; else p <= 1;
      wire still = r;  wire high = v[2];
      one: cover property (@(posedge clk) !still && a ##1 !still && !q);
      two: cover property (@(posedge clk) high ##1 high && !p);
    endmodule"""
    _, report = run(exe, source, ["--details", "m", "4", "--free", "r", "--free", "v"], 0)
    pulses = {p["id"]: p["reset_pulses"] for p in report["properties"]}
    check(pulses == {"one": [{"input": "r", "before_sample": 1}],
                     "two": [{"input": "v", "bit": 1, "before_sample": 1}]}, pulses)
    if sim:
        for goal in pulses:
            replay(sim, source, report, goal)

    # Structures, enumerations and signs. An array of instances has one signal for each.
    source = """package pk; typedef enum logic [1:0] {A, B, C} e; typedef struct packed {
      logic v; logic signed [2:0] n; } s; endpackage
    module part(input logic clk, output logic hit); pk::e k; pk::s s; logic signed [3:0] n;
      assign hit = k == pk::C && s.v && s.n == -2 && n < -3;
    endmodule
    module m(input logic clk); wire [1:0] hit; part u [1:0] (.clk, .hit);
      c: cover property (@(posedge clk) hit == 2 ##1 hit == 1); endmodule"""
    names = [f"u[{i}].{name}" for i in range(2) for name in ("k", "s", "n")]
    _, report = run(exe, source, ["--details", "m", "4", *(f"--free={name}" for name in names)], 0)
    check(report["free"] == sorted(names) and report["signals"]["u[1].n"]["signed"], report)
    if sim:
        replay(sim, source, report, "c")
    # An array at an output of a child has the name of the signal in the parent.
    source = "module part(output logic [1:0] o [2]); endmodule module m(input logic clk); " \
             "logic [1:0] x [2]; part u(.o(x)); wire [1:0] y = x[1]; " \
             "c: cover property (@(posedge clk) y == 2 ##1 y == 1); endmodule"
    rejected(exe, ["m", "3"], source, "undriven signal: x, needed by property c")
    _, report = run(exe, source, ["--details", "m", "3", "--free", "x"], 0)
    check(report["free"] == ["x"] and "arrays" not in report, report)
    if sim:
        replay(sim, source, report, "c")
    # Signals that nothing reads may be on the list as well. An X is no value of a free signal.
    source = "module m(input logic clk, output logic o); logic x, y; assign o = x; " \
             "p: assert property (@(posedge clk) x !== 1'bx && (y === 0 || y === 1)); endmodule"
    line, report = run(exe, source, ["--k-induct", "p", "m", "1", "--free", "x", "--free", "y"], 0)
    check(line == "ALL_UNSAT" and report["free"] == ["x", "y"], (line, report))


def rejections(exe):
    head = "module part(input logic i, output logic o); assign o = i; endmodule\n" \
           "module m(input logic clk, a, input logic [1:0] v, input logic arr [2]);\n"
    tail = "\n  p: assert property (@(posedge clk) a |-> a);\nendmodule\n"
    # The place is that of the signal or of a driver, or of the module if there is no such signal.
    lines = {"u.i": 1, "clk": 2, "a": 2, "v": 2, "arr": 2, "nope": 2, "p": 2, "m": 2,
             "K": 2}
    for name, body in (
            ("a", ""), ("v", ""), ("arr", ""), ("clk", ""), ("nope", ""), ("p", ""), ("m", ""),
            ("x", "logic x = 0;"), ("x", "wire x = a;"),
            ("x", "logic x; assign x = a;"), ("x", "logic [1:0] x; assign x[0] = a;"),
            ("x", "logic x; always_comb x = a;"),
            ("x", "logic x; always_ff @(posedge clk) x <= a;"),
            ("x", "logic x; initial x = 0;"), ("x", "logic [1:0] x; part u(.i(a), .o(x[1]));"),
            ("x", "logic x; part u(.i(a), .o(x));"), ("u.i", "part u(.i(a), .o());"),
            ("x", "logic x [2]; assign x = arr;"), ("x", "logic x [2]; assign x[1] = a;"),
            ("x", "logic x [2]; always_ff @(posedge clk) x[v] <= a;"),
            ("x", "logic x [2] = '{0, 1};"), ("x", "logic [3:0] x, y; assign {x, y} = {4{v}};"),
            ("x", "logic x; task t(); x = a; endtask always_comb t();"),
            ("x", "logic x; task t(output logic y); y = a; endtask always_comb t(x);"),
            ("x", "logic x; always_latch if (!clk) x = a;"),
            ("x", "logic x; always_ff @(posedge clk) x <= !x;"),
            ("K", "localparam K = 1;"), ("x", "wire x; assign x = clk;"),
            ("b.x", "if (1) begin : b logic x; assign x = a; end")):
        line, report = run(exe, head + "  " + body + tail, ["--free", name, "m", "3"], 2)
        # A child has the driver of its output, and a copy of the clock is no signal of the model.
        at = 1 if ".o(x))" in body else 2 if "= clk;" in body else lines.get(name, 3)
        wanted = f"invalid or unsupported: {ONLY}{name} (design.sv:{at}:"
        check(not report and line.startswith(wanted), (name, body, line))
    # A message lists the names that the bits without a driver have.
    for body, name, names in (
            ("logic [1:0] x;", "x[0]", ""), ("logic [1:0] x; assign x[0] = a;", "x[0]", "x[1]"),
            ("logic [4:1] x; assign x[2] = a;", "x[3]", "x[1] or x[4:3]"),
            ("logic [0:3] x; assign x[2] = a;", "x[3:3]", "x[3] or x[0:1]"),
            ("logic [0:3] x; assign x[2] = a;", "x[1:0]", "x[3] or x[0:1]"),
            ("logic [9:0] x; assign {x[0], x[2], x[4], x[6], x[8]} = {5{a}};", "x[9:1]",
             "x[1] or x[3] or x[5] or others"),
            ("struct packed { logic a; logic [1:0] b; } x; assign x.b = v;", "x.b", "x.a"),
            ("logic x [2]; assign x[1] = a;", "x[1]", "x[0]"),
            ("logic x [2]; assign x[1] = a;", "x[0:1]", "x[0]"),
            ("logic x [2]; always_ff @(posedge clk) x[1] <= a;", "x[1]", ""),
            ("logic x [2]; always_ff @(posedge clk) x[v] <= a;", "x[0]", ""),
            ("logic x [2] = '{0, 1}; always_ff @(posedge clk) x[1] <= a;", "x[0]", ""),
            ("logic x [2]; assign x = arr;", "x[0]", ""),
            ("logic x [2]; initial x[0] = 0;", "x[0]", "")):
        rejected(exe, ["--free", name, "m", "3"], head + "  " + body + tail,
                 f"{ONLY}{name}{'; expected ' * bool(names)}{names} (")
    rejected(exe, ["--free", "x", "m", "3"], head + "  logic x [257];" + tail,
             "--free allows at most 256 words in an array: x")
    # A clock has to be an input.
    source = head + "  logic ck, q = 0; always_ff @(posedge ck) q <= a; " \
                    "c: cover property (@(posedge clk) q);" + tail
    _, without = run(exe, source, ["m", "3"], 2)
    _, report = run(exe, source, ["--free", "ck", "m", "3"], 2)
    check(not without and not report, source)
    # The message gives the name that the option needs, also for one element of an array.
    source = head + "  logic x [2]; wire w = x[1]; q: assert property (@(posedge clk) w);" + tail
    rejected(exe, ["m", "3"], source, "undriven signal: x, needed by property q")
    source = source.replace("wire w", "always_ff @(posedge clk) x[0] <= a; wire w")
    rejected(exe, ["m", "3"], source, "undriven signal: x[1], needed by property q")
    for names in (["x", "x"], [""]):
        rejected(exe, [*(f"--free={name}" for name in names), "m", "3"], source,
                 "invalid or repeated signal for --free")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay the witnesses")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    args.sim = args.sim.resolve(strict=True) if args.sim else None
    directed(args.native, args.sim)
    rejections(args.native)
    counts = compared(args, random.Random(args.seed))
    print("Signals without a driver:", ", ".join(f"{n} {name}" for name, n in counts.items()))


if __name__ == "__main__":
    main()
