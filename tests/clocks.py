# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Clocks with any name and either edge.

Other tests generate random designs and know their results. Here a small program stands in for
the checker. It gives the clock another name, or uses the falling edge, before it runs the
checker, and every result must stay the same. Fixed designs cover how the checker finds the
clock among the inputs of the top module.
"""
import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
import traceback
from collections import Counter
from pathlib import Path

from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from native_wave import Clock, check_wave  # noqa: E402

NAMES = [("clk", True), ("clk_i", False), ("aclk", False), ("clk", False)]


# A signal that only passes the clock on, declared before or after it is used.
WIRES = {
    "none": "",
    "wire": "wire kf_tick = {0};",
    "assign": "logic kf_tick; assign kf_tick = {0};",
    "chain": "wire kf_next, kf_tick; assign kf_tick = kf_next; assign kf_next = {0};",
    "cell": "wire kf_tick; kf_buffer kf_cell(.i({0}), .o(kf_tick));",
}
BUFFER = """
module kf_buffer(input logic i, output logic o); wire w = i; assign o = w; endmodule
"""


def translated(source, name, everywhere, edge, wire="none"):
    """Rename the clock in all modules or only in the top module, which must be the last one."""
    start = 0 if everywhere else source.rindex("\nmodule ") if "\nmodule " in source else 0
    head, top = source[:start], source[start:]
    # A bind after the top module uses the names of the module it attaches to.
    top, bind, attached = top.partition("\nbind ")
    if everywhere:
        top, attached = (re.sub(r"\bclk\b", name, text) for text in (top, attached))
    elif name != "clk":
        # A child may keep a port with the name clk.
        top = re.sub(r"\.clk\b(?!\s*\()", ".clk(clk)", top)
        top = re.sub(r"\.\*", ".*, .clk(clk)", top)
        top = re.sub(r"(?<!\.)\bclk\b", name, top)
    text = head + top + bind + attached
    if wire != "none":
        start = text.index(";", re.search(r"^module m\b", text, flags=re.M).start()) + 1
        end = text.index("endmodule", start)
        body = [line if line.startswith("bind ") else
                re.sub(rf"(?<!\.)\b{name}\b", "kf_tick",
                       re.sub(rf"\.{name}\b(?!\s*\()", f".{name}({name})", line))
                for line in text[start:end].split("\n")]
        text = (text[:start] + " " + WIRES[wire].format(name) + "\n".join(body) + text[end:]
                + BUFFER)
    # The clock ports of children have names such as aclk.
    return re.sub(r"\bposedge(\s+(?:\w+\.)*(?:\w*clk\w*|kf_tick)\b)", rf"{edge}\1", text)


def stand_in(exe, name, everywhere, edge, wire, *args):
    """Run the checker on the changed source and compare the entry for the clock."""
    with tempfile.TemporaryDirectory() as tmp:
        at, = [i for i, arg in enumerate(args) if arg.endswith(".sv")]
        source = Path(tmp) / Path(args[at]).name
        source.write_text(
            translated(Path(args[at]).read_text(), name, everywhere == "1", edge, wire))
        code = subprocess.run([exe, *args[:at], source, *args[at + 1:]]).returncode
        wanted = None if (name, edge) == ("clk", "posedge") else {"name": name, "edge": edge}
        for path in Path(args[at + 1]).glob("*.json") if Path(args[at + 1]).is_dir() else []:
            report = json.loads(path.read_text())
            found = report.pop("clock", None)
            if "signals" in report and found != wanted:
                print("unexpected clock", found, "in", path, source.read_text(), file=sys.stderr)
                return 99
            path.write_text(json.dumps(report))
        return code


def random_designs(args, rng):
    import async_reset
    import cones
    import helpers
    import instances
    import interfaces
    import k_resets
    import reset_functions
    import scopes
    makers = {
        "async_reset": lambda exe: async_reset.generated(exe, rng, None),
        "cones": lambda exe: cones.generated(exe, rng, None),
        "helpers": lambda exe: helpers.generated(
            argparse.Namespace(native=exe, sim=None, smt=None), rng, Counter()),
        "instances": lambda exe: instances.generated(exe, rng),
        "interfaces": lambda exe: interfaces.generated(exe, rng, None),
        "k_resets": lambda exe: k_resets.generated(exe, rng, Counter(), None, None),
        "reset_functions": lambda exe: reset_functions.bounded(exe, rng, None,
                                                               reset_functions.Functions),
        "scopes": lambda exe: scopes.generated(exe, rng, None),
    }
    with tempfile.TemporaryDirectory() as tmp:
        for i in range(args.count):
            name, everywhere = NAMES[i % len(NAMES)]
            wire = list(WIRES)[i % len(WIRES)]
            edge = rng.choice(["negedge", "posedge"])
            exe = Path(tmp) / f"checker{i}"
            exe.write_text(f"#!/bin/sh\nexec '{sys.executable}' -B '{Path(__file__).resolve()}' "
                           f"--as '{args.exe}' {name} {int(everywhere)} {edge} {wire} \"$@\"\n")
            exe.chmod(0o755)
            for make in makers.values():
                make(exe)
    return args.count * len(makers)


def run(exe, source, depth=4, *options):
    """Return the exit code, the last line of the output and the reports."""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(source)
        size = [] if options[:1] in (("--find-invariant",), ("--induct",)) else [str(depth)]
        r = subprocess.run([exe, *options, "m", *size, sv, out], capture_output=True, text=True,
                           timeout=60)
        reports = [json.loads(path.read_text()) for path in out.glob("*.json")]
        lines = (r.stdout + r.stderr).strip().splitlines()
        check(bool(reports) == (r.returncode != 2), (source, r))
        return r.returncode, lines[-1].replace(str(sv), "design.sv"), reports[0] if reports else {}


def directed(exe):
    goal = "p: assert property (@({}) d |=> q); c: cover property (@({}) q ##1 !q);"
    process = "always_ff @({}) q <= d;"
    head = "module m(input logic {}, d, output logic q);\n"

    def clock_of(source, *options):
        code, last, report = run(exe, source, 4, "--details", *options)
        check(code == 0, (source, last))
        clock = report.get("clock", {"name": "clk", "edge": "posedge"})
        check(clock["name"] not in report["signals"], report)
        return f"{clock['edge']} {clock['name']}", report["signals"]

    # The processes and the properties together decide. The name alone decides nothing.
    for name in ("clk", "clk_i", "CK", "core_clock"):
        for edge in ("posedge", "negedge"):
            event = f"{edge} {name}"
            text = head.format(name) + process.format(event) + goal.format(event, event)
            check(clock_of(text + "endmodule")[0] == event, text)
    # An input with the name clk can be data if every event uses another one.
    event = "posedge fast"
    text = head.format("clk, fast") + process.format(event).replace("d;", "d && clk;") + \
        goal.format(event, event).replace("d |=>", "d && clk |=>") + "endmodule"
    clock, signals = clock_of(text)
    check(clock == event and signals["clk"]["kind"] == "input", signals)
    # The same holds for a port of a child.
    inner = ("module part(input logic clk, ck, d, output logic q); "
             "always_ff @(posedge ck) q <= d && clk; endmodule\n")
    for value in ("d", "1'b1", "!q"):
        text = (inner + head.format("fast") + f"part u(.clk({value}), .ck(fast), .d, .q); "
                "c: cover property (@(posedge fast) d); endmodule")
        check(clock_of(text)[0] == event, text)
    # Only the read of the reset tells the two apart, also through ports.
    for edges in ("posedge ck or negedge rn", "negedge rn or posedge ck"):
        inner = (f"module part(input logic ck, rn, d, output logic q); always_ff @({edges}) "
                 "if (!rn) q <= 0; else begin q <= d; p: assert (rn); c: cover (q); end "
                 "endmodule\n")
        for use in ("part u(.ck(tick), .rn(reset), .d, .q);",
                    "wire [1:0] two; part u[1:0](.ck(tick), .rn(reset), .d, .q(two)); "
                    "assign q = two[0];"):
            text = inner + head.format("reset, tick") + use + " endmodule"
            clock, signals = clock_of(text)
            check(clock == "posedge tick" and signals["reset"]["kind"] == "input", signals)
    # Events in an interface, a default clock, a named property and a block of properties.
    text = """interface link(input logic ck); logic v; endinterface
module user(link bus, input logic en); logic s = 0;
  always_ff @(negedge bus.ck) s <= en; assign bus.v = s; endmodule
module props(input logic k, v); s: cover property (@(negedge k) v ##1 !v); endmodule
module m(input logic main, d, output logic q);
  link l(.ck(main)); user u(.bus(l), .en(d)); assign q = l.v;
  bind user props b(.k(bus.ck), .v(bus.v));
  default clocking cb @(negedge main); endclocking
  property later; @(negedge main) d |=> q; endproperty
  p: assert property (later); r: assert property (d |=> $past(d));
endmodule"""
    check(clock_of(text)[0] == "negedge main", text)

    # Only the branch that is taken counts, and an event can hide in a named property.
    text = head.format("ck, other") + """if (0) begin always_ff @(posedge other) q <= d; end
  else begin always_ff @(posedge ck) q <= d && other; end c: cover property (@(posedge ck) q);
endmodule"""
    check(clock_of(text)[0] == "posedge ck", text)
    text = "module m(input logic ck, d); property l; @(negedge ck) d; endproperty " \
           "c: cover property (l); endmodule"
    check(clock_of(text)[0] == "negedge ck", text)

    text = "module m(input logic ck, d); default clocking @(negedge ck); endclocking " \
           "c: cover property (d); endmodule"
    check(clock_of(text)[0] == "negedge ck", text)

    # The proofs report the clock as well.
    text = head.format("ck") + """logic s = 0; assign q = s;
  always_ff @(negedge ck) s <= s && d; p: assert property (@(negedge ck) !s); endmodule"""
    for options in (("--k-induct", "p"), ("--find-invariant", "p"), ("--induct", "p")):
        code, last, report = run(exe, text, 2, *options)
        check(code == 0 and report["clock"] == {"name": "ck", "edge": "negedge"}, (last, report))

    def fails(source, message):
        code, last, _ = run(exe, source)
        check(code == 2 and last.startswith("invalid or unsupported: ") and message in last,
              (source, last))

    one = "expected one input as the clock of all processes and properties"
    no = "expected an input of the top module as a clock: "
    latch = "expected a latch that holds the enable of the gated clock "
    q = head.format("a, b")
    fails(q + "always_ff @(posedge a or posedge b) q <= d; endmodule", one)
    fails(q + "wire g = a ^ b; always_ff @(posedge g) q <= d; endmodule", no + "g")
    fails(q + "wire g = a && b; always_ff @(posedge g) q <= d; endmodule", latch + "g")
    # A design without a clock needs checks in combinational blocks.
    fails(q + "assign q = d; endmodule", "no assertions or cover goals")
    fails("module m; endmodule", "no assertions or cover goals")
    fails(q + process.format("posedge a") + goal.format("posedge a", "posedge a iff b") +
          "endmodule", "only @(posedge a) is supported, in property c (design.sv:2:95)")
    # A signal that nothing reads may still be assigned from the clock.
    for unused in ("wire n = !a;", "logic n; assign n = ^{a, b};", "wire n; assign n = a;",
                   "logic [1:0] n; logic k; assign {n[1], {k, n[0]}} = {d, b, !a};",
                   "logic n, k, l; assign {n, k} = {l, b}; assign l = a;",
                   "wire n; buffer w(.i(a), .o(n));", "logic n, k; assign k = !a, n = k && b;",
                   "logic n; assign n = a; always @(posedge a) $display(\"%b\", a);"):
        text = q + f"{unused} always_ff @(posedge a or posedge b) if (b) q <= 0; else q <= d; "
        both = "module buffer(input logic i, output logic o); assign o = i; endmodule\n" + text
        clock, _ = clock_of(both + "c: cover property (@(posedge a) q); endmodule")
        check(clock == "posedge a", text)
        fails(both + "c: cover property (@(posedge a) n); endmodule",
              "unknown signal or clock used as data: ")
    # Both signals are in every event. Only the reset is read by a process with both.
    text = q + ("initial $display(\"%b\", a); always_ff @(posedge a or posedge b) if (b) q <= 0; "
                "else begin q <= d; c: assert (!q || d || !d); end endmodule")
    check(clock_of(text)[0] == "posedge a", text)
    for wrong, message in (
            ("wire g = a; assign g = d;", "expected one driver of the clock g"),
            ("logic g; assign g = a; always_ff @(posedge a) g <= d;", "assignment to non-state"),
            ("wire g = a && b;", latch + "g"),
            ("wire g = a ^ b;", no),
            ("wire g, h; assign g = h, h = g;", no), ("wire g; assign #1 g = a;", no),
            ("supply0 g; assign g = a;", no),
            ("wire (highz1, strong0) g = a;", no), ("wand g; buffer w(.i(a), .o(g));", no),
            ("wire [1:0] g; assign g[0] = a;", no + "g[1]"),
            ("wire [1:0] g = {2{a}}; assign g[1] = b;", "expected one driver of the clock g[1]")):
        event = "posedge g[1]" if "[1:0]" in wrong else "posedge g"
        fails("module buffer(input logic i, output logic o); assign o = i; endmodule\n" + q
              + wrong + process.format("posedge a")
              + f"c: cover property (@({event}) q); endmodule", message)
    child = ("module part(input logic clk, output logic q); always_ff @(posedge clk) q <= 1; "
             "endmodule\n")
    fails(child + q + "wire g; assign g = b; " + process.format("posedge a") +
          goal.format("posedge a", "posedge a") + "part u(.clk(g && a), .q()); endmodule",
          latch + "u.clk")


def replayed(exe, sim):
    """Export the witnesses of a design with a reset for each edge and confirm them.

    kirimasim 0.7.1 has no concurrent properties on the falling edge and does not count
    immediate covers, so there it replays only the immediate assertion.
    """
    count = 0
    for name, edge in (("clk_i", "posedge"), ("clk_i", "negedge"), ("clk", "negedge")):
        event = f"{edge} {name}"
        source = f"""module part(input logic ck, rn, d, output logic q);
  always_ff @({edge} ck or negedge rn) if (!rn) q <= 0; else q <= d;
endmodule
module m(input logic {name}, rst_ni, d, output logic [1:0] q);
  part u(.ck({name}), .rn(rst_ni), .d, .q(q[0]));
  part v(.ck({name}), .rn(rst_ni), .d(q[0]), .q(q[1]));
  logic [1:0] was = 0;
  always @({event}) begin
    was <= q;
    late: assert (!(was == 3 && q == 0 && rst_ni));
  end
  // properties
endmodule
"""
        labels = ["late"]
        if edge == "posedge" or not sim:
            labels += ["both", "drop"]
            source = source.replace("// properties", f"""
  both: cover property (@({event}) q == 0 ##1 q == 1 ##1 q == 3);
  drop: cover property (@({event}) q == 3 && rst_ni ##1 q == 0 && rst_ni);""")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "design.sv").write_text(source)
            r = subprocess.run([exe, "m", "6", root / "design.sv", root / "out", "--details"],
                               capture_output=True, text=True, timeout=60)
            check(r.returncode == 1, (source, r))
            report = json.loads((root / "out/report.json").read_text())
            states = [f"--deposit={state}" for state, meta in report["signals"].items()
                      if meta["kind"] == "state"]
            goals = {p["id"]: p for p in report["properties"]}
            check(all(goals[label]["trace"] for label in labels), goals)
            check(goals["late"]["reset_pulses"], goals)
            for label in labels:
                command = [sys.executable, "-B", ROOT / "tools/replay.py",
                           root / "out/report.json", label, root / label, *states]
                if sim:
                    command += ["--sim", sim, "--source", root / "design.sv"]
                r = subprocess.run(command, capture_output=True, text=True, timeout=60)
                check(r.returncode == 0, (source, label, r))
                wave = (root / label / "witness.vcd").read_text()
                clock = Clock(name, edge == "posedge")
                rows = goals[label]["trace"]
                check_wave(wave, report["signals"], rows, ["m"], clock)
                # The other edge and another name do not fit the same wave.
                for wrong in (Clock(name, edge != "posedge"), Clock("ck", clock.rising)):
                    try:
                        check_wave(wave, report["signals"], rows, ["m"], wrong)
                    except ValueError:
                        continue
                    check(False, (wrong, wave))
                count += 1
    return count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    args.exe, rng = args.exe.resolve(), random.Random(args.seed)
    directed(args.exe)
    print(replayed(args.exe, args.sim and args.sim.resolve()), "witnesses",
          "replayed" if args.sim else "exported", "with another clock")
    print(random_designs(args, rng), "random designs keep their results with another clock")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--as"]:
        try:
            sys.exit(stand_in(*sys.argv[2:]))
        except Exception:  # The usual exit code 1 would mean a failed assertion.
            traceback.print_exc()
            sys.exit(99)
    main()
