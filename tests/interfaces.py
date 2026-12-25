# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Interfaces, modports and the signals that several modules share through them.

Random designs have an interface with combinational signals, registers and a memory. Two
modules, the interface itself and the top each drive some of them, alone or for every element
of an array. The top repeats the same logic with plain signals of its own, and each signal of
an interface must always agree with its copy.
"""
import argparse
import json
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from loops import run as run_replay
from random_diff import check

REJECTED = 2


class Signal:
    def __init__(self, name, width, kind, driver, text, address=None):
        self.name, self.width, self.kind, self.driver = name, width, kind, driver
        # The next value, with {name} for each signal that it reads.
        self.text, self.address = text, address

    def declaration(self, prefix=""):
        bits = f"logic [{self.width - 1}:0] {prefix}{self.name}"
        if self.kind == "memory":
            return bits + " [0:3] = '{default: 0};"
        return bits + (" = 0;" if self.kind == "register" else ";")

    def assignment(self, names):
        target, value = names[self.name], self.text.format_map(names)
        if self.kind == "memory":
            target += f"[{self.address.format_map(names)}]"
        return target, value


def expression(rng, width, known):
    """A value of this width that reads some of the signals so far."""
    def leaf():
        signal = rng.choice(known)
        text = "{" + signal.name + "}"
        if signal.kind == "memory":
            text += f"[2'({leaf()})]" if rng.random() < 0.3 else f"[{rng.randrange(4)}]"
        elif signal.width > 1 and rng.random() < 0.3:
            text += f"[{rng.randrange(signal.width)}]"
        return f"{width}'({text})"
    text = leaf()
    for _ in range(rng.randint(0, 2)):
        text = f"({text} {rng.choice('+-&|^')} {leaf()})"
    return f"~{text}" if rng.random() < 0.3 else text


def logic(rng, signals, names, clock):
    """The statements that drive some signals, in one block or in several."""
    lines, wires = [], [s for s in signals if s.kind == "wire"]
    if wires and rng.random() < 0.5:
        body = " ".join("{} = {};".format(*s.assignment(names)) for s in wires)
        lines.append(f"  always_comb begin {body} end")
    else:
        for signal in wires:
            target, value = signal.assignment(names)
            if signal.width > 1 and rng.random() < 0.3:
                # Each part of a vector may have a driver of its own.
                lines.append(f"  assign {target}[0] = 1'({value});")
                lines.append(f"  assign {target}[{signal.width - 1}:1] = "
                             f"{signal.width - 1}'(({value}) >> 1);")
            else:
                lines.append(f"  assign {target} = {value};")
    for signal in signals:
        if signal.kind != "wire":
            # The replay sets the first words, which an always_ff does not allow.
            block = "always" if signal.kind == "memory" else "always_ff"
            lines.append("  {} @(posedge {}) {} <= {};".format(
                block, clock, *signal.assignment(names)))
    return lines


def generated(exe, rng, sim):
    drivers = ["part0", "part1", "link", "top"]
    data = Signal("data", 2, "input", None, None)
    signals = []
    kinds = {f"s{i}": rng.choice(["wire", "wire", "register", "memory"]) for i in range(6)}
    registers = [Signal(name, rng.randint(1, 3), kind, None, None)
                 for name, kind in kinds.items() if kind != "wire"]
    for name, kind in kinds.items():
        # A wire reads only wires before it, a register any other one.
        width = next((r.width for r in registers if r.name == name), rng.randint(1, 3))
        known = [data, *registers, *(s for s in signals if s.kind == "wire")]
        signals.append(Signal(name, width, kind, rng.choice(drivers), expression(rng, width, known),
                              expression(rng, 2, known) if kind == "memory" else None))
    everything = [data, *signals]

    count = rng.randint(1, 3)
    low = rng.randint(-1, 2)
    single = count == 1 and rng.random() < 0.7
    left, right = rng.choice([(low, low + count - 1), (low + count - 1, low)])
    order = [left + i * (1 if right >= left else -1) for i in range(count)]
    elements = ["bus"] if single else [f"bus[{i}]" for i in order]

    form = {name: rng.choice(["modport", "modport", "interface", "generic"])
            for name in ("part0", "part1")}
    clock = rng.choice(["clk", "aclk"])
    own = {s.name: s.name for s in everything}
    lines = [f"interface link(input logic {clock}, input logic [1:0] data);"]
    lines += ["  " + s.declaration() for s in signals]
    lines += logic(rng, [s for s in signals if s.driver == "link"], own, clock)
    for part in form:
        driven = [s.name for s in signals if s.driver == part]
        others = [clock, *(s.name for s in everything if s.name not in driven)]
        lines.append(f"  modport {part}(input {', '.join(others)}"
                     + (f", output {', '.join(driven)}" if driven else "") + ");")
    if rng.random() < 0.3:
        lines.append(f"  clocking cb @(posedge {clock}); input data; endclocking")
    lines.append("endinterface")
    for part, kind in form.items():
        port = {"modport": f"link.{part}", "interface": "link", "generic": "interface"}[kind]
        names = {s.name: f"port.{s.name}" for s in everything}
        lines += [f"module {part}({port} port);",
                  *logic(rng, [s for s in signals if s.driver == part], names,
                         f"port.{clock}"), "endmodule"]

    size = f" [{left}:{right}]" if not single else ""
    lines += [f"module m(input logic clk, input logic [{2 * count - 1}:0] x);",
              f"  link bus{size}(.{clock}(clk), .data(x));"]
    for part in form:
        style = rng.choice(["one", "loop", "array"])
        if single:
            lines.append(f"  {part} u_{part}(bus);")
        elif style == "array":
            lines.append(f"  {part} u_{part} [{count}] (bus);")
        elif style == "loop":
            # A port with a modport can also get it with the connection.
            suffix = f".{part}" if form[part] != "modport" and rng.random() < 0.5 else ""
            lines.append(f"  for (genvar i = {min(order)}; i <= {max(order)}; i++) begin : g_{part}"
                         f" {part} u(.port(bus[i]{suffix})); end")
        else:
            lines += [f"  {part} u_{part}_{k}({element});" for k, element in enumerate(elements)]
    goals = {}
    for k, element in enumerate(elements):
        # The leftmost element has the highest bits.
        copies = {s.name: f"{s.name}_{k}" for s in signals}
        copies["data"] = f"data_{k}"
        lines.append(f"  wire [1:0] data_{k} = x[{2 * (count - 1 - k)} +: 2];")
        for s in signals:
            lines.append("  " + s.declaration().replace(f" {s.name}", f" {s.name}_{k}", 1))
        lines += logic(rng, signals, copies, "clk")
        names = {s.name: f"{element}.{s.name}" for s in everything}
        lines += logic(rng, [s for s in signals if s.driver == "top"], names, "clk")
        for s in everything:
            for word in (f"[{i}]" for i in range(4)) if s.kind == "memory" else [""]:
                goal = f"{s.name}_{k}_{word.strip('[]')}"
                one, copy = f"{names[s.name]}{word}", f"{copies[s.name]}{word}"
                if sim and word:
                    # The simulator reads no word of an array in an assertion.
                    lines.append(f"  wire w_{goal} = {one} == {copy};")
                    one, copy = f"w_{goal}", "1"
                goals[goal] = one, copy
    lines += [f"  a_{goal}: assert property (@(posedge clk) {one} == {copy});"
              for goal, (one, copy) in goals.items()]
    # The same comparison the other way round fails at once.
    opposite = rng.choice(list(goals))
    one, copy = goals[opposite]
    lines.append(f"  opposite: assert property (@(posedge clk) {one} != {copy});")
    # A witness must name the registers so that the simulator finds them.
    signal = rng.choice(signals)
    one = f"{rng.choice(elements)}.{signal.name}" + ("[1]" if signal.kind == "memory" else "")
    lines += [f"  wire high = {one} != 0;",
              "  seen: cover property (@(posedge clk) 1 ##1 high);", "endmodule"]
    source = "\n".join(lines)
    depth = rng.randint(2, 4)
    report = test(exe, source, 1, depth=depth)
    found = {p["id"]: p for p in report["properties"]}
    check(found.pop("opposite").get("sample") == 0, (source, report))
    seen = found.pop("seen")
    check(found.keys() == {f"a_{goal}" for goal in goals} and
          all(p["status"] == "BOUNDED_SAFE" for p in found.values()), (source, found))
    kept = {f"{element}.{s.name}" + word for element in elements for s in signals
            if s.kind != "wire"
            for word in ([f"[{i}]" for i in range(4)] if s.kind == "memory" else [""])}
    kept |= {f"{s.name}_{k}" + word for k in range(count) for s in signals if s.kind != "wire"
             for word in ([f"[{i}]" for i in range(4)] if s.kind == "memory" else [""])}
    states = {name for name, meta in report["signals"].items() if meta["kind"] == "state"}
    check(states == kept, (source, states ^ kept))
    if sim and seen["status"] == "COVERED":
        run_replay(exe, source, sim, "seen", 1, depth)
    return seen["status"] == "COVERED"


BUS = """interface bus(input logic clk, rst_n);
  logic valid, ready; logic [1:0] data;
  wire fire = valid && ready;
  function automatic logic two(input logic on, input logic [1:0] value);
    return on && value == 2;
  endfunction
  modport source(input clk, rst_n, ready, fire, output valid, data);
  modport sink(input clk, rst_n, valid, data, fire, import two, output ready);
  hold: assert property (@(posedge clk) disable iff (!rst_n)
                         valid && !ready |=> valid && $stable(data));
endinterface
module source(bus.source b, input logic go);
  always_ff @(posedge b.clk or negedge b.rst_n)
    if (!b.rst_n) begin b.valid <= 0; b.data <= 0; end
    else if (b.fire || !b.valid) begin b.valid <= go; b.data <= b.data + 2'(b.fire); end
endmodule
module sink(bus.sink b, input logic stall, output logic third);
  assign b.ready = !stall;
  assign third = b.two(b.valid, b.data);
endmodule
module m(input logic clk, rst_n, go, stall, output logic third);
  bus b(.*);
  source s(.b, .go);
  sink t(.b, .stall, .third);
  GOALS
endmodule
"""


def handshake(exe, sim):
    """A small bus with a reset in all modes."""
    goals = ("c: cover property (@(posedge clk) disable iff (!rst_n) b.data == 0 ##[1:$] third);\n"
             "last: assert property (@(posedge clk) disable iff (!rst_n) b.fire |=> b.data != 3);")
    source = BUS.replace("GOALS", goals)
    found = {p["id"]: p for p in test(exe, source, 1, depth=8)["properties"]}
    check([found[name].get("sample") for name in ("b.hold", "last")] == [None, 1], found)
    # From reset the third value takes two transfers.
    start = "logic past = 0; always_ff @(posedge clk) past <= 1; r: assume property " \
            "(@(posedge clk) past == rst_n);\n"
    source = BUS.replace("GOALS", start + goals)
    found = {p["id"]: p for p in test(exe, source, 1, depth=8)["properties"]}
    check([found[name].get("sample") for name in ("b.hold", "c", "last")] == [None, 4, 5], found)
    if sim:
        for name in ("c", "last"):
            run_replay(exe, source, sim, name, 1, 8)
    with tempfile.TemporaryDirectory() as tmp:
        sv = Path(tmp) / "design.sv"
        sv.write_text(BUS.replace("GOALS", "p: assert property (@(posedge clk) !b.rst_n |-> "
                                           "!b.valid && b.data == 0);"))
        for number, args in enumerate((("--k-induct", "b.hold", "m", "1"),
                                       ("--find-invariant", "b.hold", "m"),
                                       ("--k-induct", "p", "m", "1"),
                                       ("--find-invariant", "p", "m"))):
            r = subprocess.run([exe, *args, sv, Path(tmp) / str(number)], capture_output=True,
                               text=True, timeout=60)
            check((r.returncode, r.stdout) == (0, "ALL_UNSAT\n" if number % 2 == 0
                                               else "INVARIANT_FOUND\n"), (args, r))
    # The clauses of an invariant name the registers in the interface.
    source = ("interface pair(input logic clk); logic [2:0] a = 0, b = 0; endinterface\n"
              "module count(pair p, input logic x); always_ff @(posedge p.clk) if (x) begin "
              "p.a <= p.a + 1; p.b <= p.b + 1; end endmodule\n"
              "module m(input logic clk, x); pair w[1:0](.clk); count u[1:0](w, x); "
              "same: assert property (@(posedge clk) w[1].a[2] == w[1].b[2]); {} endmodule")
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
        sv.write_text(source.format(""))
        r = subprocess.run([exe, "--find-invariant", "same", "m", sv, out], capture_output=True,
                           text=True, timeout=60)
        check((r.returncode, r.stdout) == (0, "INVARIANT_FOUND\n"), r)
        report = json.loads((out / "invariant.json").read_text())
        clauses = report["invariant"]
        check("w[1]." in json.dumps(clauses), report)
    return clauses


def directed(exe):
    def safe(source, code=0, depth=4):
        return {p["id"]: p for p in test(exe, source, code, depth=depth)["properties"]}
    # An interface inside another one, and one that is a port of another one.
    safe("interface inner; logic e; endinterface interface outer(inner i); inner j(); logic d; "
         "assign d = i.e ^ j.e; endinterface module c(outer o, input logic x); assign o.j.e = x; "
         "assign o.i.e = !x; endmodule module m(input logic clk, x); inner a(); outer b(a); "
         "c u(b, x); p: assert property (@(posedge clk) b.d && a.e == !x); endmodule")
    # Packed structures, parameters and constants of the interface.
    safe("package types; typedef struct packed { logic v; logic [1:0] a; } req; endpackage "
         "interface i #(parameter int W = 3); types::req q; logic [W-1:0] n; localparam int T = "
         "2 * W; endinterface module c(i b, input logic [2:0] x); always_comb begin b.q = '0; "
         "b.q.v = x[0]; b.q.a = x[2:1]; b.n = x + b.T; end endmodule module m(input logic clk, "
         "input logic [2:0] x); i b(); c u(b, x); p: assert property (@(posedge clk) "
         "b.q.a == x[2:1] && b.q.v == x[0] && b.n == 3'(x + 6)); endmodule")
    # A connection of an ordinary port with a signal of an interface.
    safe("interface i; logic [1:0] d; logic signed [1:0] e; logic [2:0] f; endinterface "
         "module c(input logic [1:0] a, output logic [1:0] o, p, output logic q); assign o = a + 1;"
         " assign p = a; assign q = a[1]; endmodule module m(input logic clk, input logic [1:0] x);"
         " i b(); assign b.d = x; c u(.a(b.d), .o(b.e), .p(b.f[1:0]), .q(b.f[2])); p: assert "
         "property (@(posedge clk) 2'(b.e) == 2'(x + 1) && b.f == {x[1], x}); endmodule")
    # Assertions inside a module that sees the interface through a port.
    found = safe("interface i(input logic clk); logic [1:0] n = 2; endinterface module c(i b); "
                 "always_ff @(posedge b.clk) begin b.n <= b.n + 1; if (b.n == 3) k: assert "
                 "(b.n[0] == 0); end q: assert property (@(posedge b.clk) b.n == 3 |=> "
                 "$past(b.n) == 3 && b.n == 0); endmodule module m(input logic clk); i b(.clk); "
                 "c u(b); p: assert property (@(posedge clk) b.n != 1); endmodule", 1)
    check([found[name].get("sample") for name in ("u.k", "u.q", "p")] == [1, None, 3], found)
    # The clock of a child can have any name.
    found = safe("module c(input logic aclk, d, output logic q); logic r = 0; always_ff "
                 "@(posedge aclk) r <= d; assign q = r; own: assert property (@(posedge aclk) "
                 "d |=> q); endmodule module b(input logic ck, d, output logic q); c u(ck, d, q); "
                 "endmodule module m(input logic clk, x, output logic q); b u(clk, x, q); "
                 "p: assert property (@(posedge clk) x |=> q); endmodule")
    check(found.keys() == {"u.u.own", "p"}, found)
    # A clocking block does nothing unless something uses it.
    safe("interface i(input logic clk); logic d; clocking cb @(posedge clk); input d; "
         "endclocking clocking back @(negedge clk); output d; endclocking endinterface "
         "module m(input logic clk, x); i b(.clk); assign b.d = x; default clocking cb "
         "@(posedge clk); input x; endclocking p: assert property (b.d == x); endmodule")
    # Signals in a generate block of an interface.
    safe("interface i #(parameter int W = 2); if (W > 1) begin : wide for (genvar k = 0; k < 2; "
         "k++) begin : g logic e; end end endinterface module c(i b, input logic x); "
         "assign b.wide.g[0].e = x; assign b.wide.g[1].e = !b.wide.g[0].e; endmodule "
         "module m(input logic clk, x); i b(); c u(b, x); p: assert property (@(posedge clk) "
         "b.wide.g[1].e == !x); endmodule")
    # One bit may depend on another one, also if they have different drivers.
    safe("interface i; logic [2:0] v; modport t(output v); "
         "endinterface module c(i.t b, input logic x); assign b.v[0] = x; assign b.v[2] = b.v[1]; "
         "endmodule module d(i.t b); always_comb b.v[1] = !b.v[0]; endmodule module m(input logic "
         "clk, x); i b(); c u(b, x); d w(b); p: assert property (@(posedge clk) b.v == "
         "{!x, !x, x}); endmodule")
    # An interface that nothing uses is no second top.
    safe("interface i; logic d; endinterface module m(input logic clk, x); "
         "p: assert property (@(posedge clk) x == x); endmodule")


def rejected(exe):
    clocked = "interface i(input logic clk); logic d; logic [3:0] v; {} endinterface "
    for source, message in (
            (clocked + "module m(input logic clk, x); i b(.clk); assign b.v = 0; "
             "p: assert property (@(posedge clk) b.d == x); endmodule", "undriven signal: b.d"),
            (clocked + "module c(i b, input logic x); assign b.d = x; assign b.v = 0; endmodule "
             "module m(input logic clk, x); i b(.clk); c u(b, x); c w(b, x); "
             "p: assert property (@(posedge clk) b.d == x); endmodule",
             "multiple combinational drivers for b."),
            ("module c(input logic x); logic d; endmodule module m(input logic clk, x); c u(x); "
             "assign u.d = x; p: assert property (@(posedge clk) u.d == x); endmodule",
             "assignment to a signal of another module"),
            (clocked.format("modport s(output .low(v[1:0]), output d); assign v[3:2] = 0;") +
             "module c(i.s b, input logic [1:0] x); assign b.low = x; assign b.d = 0; endmodule "
             "module m(input logic clk, input logic [1:0] x); i b(.clk); c u(b, x); "
             "p: assert property (@(posedge clk) b.v == x); endmodule",
             "expected a modport that lists signals by name: low"),
            (clocked.format("clocking cb @(posedge clk); input d; endclocking") +
             "module m(input logic clk, x); i b(.clk); assign b.d = x; assign b.v = 0; "
             "p: assert property (@(posedge clk) b.cb.d == x); endmodule",
             "expected a signal in the top module or its instances: d"),
            (clocked + "module m(input logic clk, x); i b(.clk); assign b.d = x; assign b.v = 0; "
             "virtual i w = b; p: assert property (@(posedge clk) b.d); endmodule",
             "expected a packed type"),
            (clocked + "module m(input logic clk, i b); p: assert property (@(posedge clk) b.d); "
             "endmodule", "expected a modport for the interface at the top: b"),
            ("interface i(input logic d); endinterface module c(i b, input logic x); "
             "assign b.d = x; endmodule module m(input logic clk, x); i b(.d(x)); c u(b, x); "
             "p: assert property (@(posedge clk) b.d == x); endmodule",
             "assignment to a connected port"),
            ("module c(input logic clk, d, output logic q); always_ff @(posedge clk) q <= d; "
             "endmodule module b(input logic ck, d, output logic q); logic clk; assign clk = d; "
             "c u(clk, d, q); endmodule module m(input logic clk, x, output logic q); "
             "b u(clk, x, q); p: assert property (@(posedge clk) q == q); endmodule",
             "unknown signal or clock used as data: x"),
            ("module c(input logic ck, d, output logic q); always_ff @(posedge ck) q <= d; "
             "endmodule module m(input logic clk, x, output logic q); c u(x, x, q); "
             "p: assert property (@(posedge clk) q == q); endmodule",
             "unknown signal or clock used as data: x"),
            ("module c(input logic clk, output logic q); assign q = clk; endmodule module m("
             "input logic clk, output logic q); c u(clk, q); p: assert property (@(posedge clk) "
             "q == q); endmodule", "")):
        test(exe, source.replace("{}", ""), REJECTED, message=message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay the witnesses")
    args = parser.parse_args()
    exe, rng = args.exe.resolve(), random.Random(args.seed)
    directed(exe)
    rejected(exe)
    clauses = handshake(exe, args.sim)
    seen = sum(generated(exe, rng, args.sim) for _ in range(args.count))
    print(f"{args.count} designs with interfaces agree with their copies, {seen} covers reached; "
          f"an invariant with {len(clauses)} clauses")


if __name__ == "__main__":
    main()
