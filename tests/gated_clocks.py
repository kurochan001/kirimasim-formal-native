# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Clocks that a gate with a latch or an inverter makes from another clock.

The random designs are those of several_clocks.py with gates between the inputs and the
processes. In the reference a gated clock has an edge at those of its source at which the input
of the latch is true. Designs of other tests also run behind a gate that is always open and
behind two inverters. Their results must stay the same.
"""
import argparse
import random
import re
import sys
from collections import Counter
from pathlib import Path

from random_diff import check
from register_resets import ATOMS
from several_clocks import (Clocks, Several, bounded, facts, proved, recorded, replay, results, run,
                            wire)


class Gates(Clocks):
    """An edge of the source passes a gate if its enable is true just before the edge."""
    gates = {}

    def edge(self, frame):
        for name, (source, enables) in self.gates.items():
            if source in self.ticks and all(ATOMS[atom](frame) for atom in enables):
                self.ticks |= {name}
        return super().edge(frame)


CELL = """
module cell_{name}(input logic ck, en, test, output logic out);
  logic held; {latch}
  assign out = {logic};
endmodule"""


# Three gated clocks as one signal. The second index of the array counts from the left.
GATED = ("wire [2:0] {}", "logic [0:2] {}", "logic {} [0:2]", "wire {} [2:0]")


def plain(name):
    return re.sub(r"\W", "", name)


class Gated(Several):
    def gated(self):
        rng, self.gates, self.lines, self.cells = self.rng_, {}, [], []
        self.latched, self.copies = {}, set()
        behind = {name: [name] for name in self.names}
        # The gated clocks can be bits of a vector or elements of an array. Parts of the design
        # can use them behind the ports of a child.
        vector, bits = rng.choice(["", "", *GATED]), rng.sample(range(3), 3)
        if vector:
            self.lines.append(f"{vector.format('gv')};")
        for i in range(rng.randint(1, 3)):
            root = rng.choice(self.names)
            source = rng.choice(behind[root])
            name = f"gv[{bits[i]}]" if vector else f"g{i}"
            enables = rng.choices(list(ATOMS), k=rng.choice([0, 1, 1, 1, 2]))
            self.edges[name] = rng.choice(["posedge", "posedge", "negedge"])
            self.write(name, source, root, enables)
            self.gates[name] = source, enables
            behind[root].append(name)
        # Registers and checks behind an input can also read x through a latch.
        for root in self.names:
            if rng.random() < 0.5:
                name = self.latched[root] = f"x_{plain(root)}"
                self.lines.append(f"logic {name}; " + self.latch(root, name, "x"))
        if vector and rng.random() < 0.5:
            self.lines.append(f"{vector.format('pv')}; pass_on u_pass(.i(gv), .o(pv));")
            self.cells.append(f"module pass_on(input {vector.format('i')}, output "
                              f"{vector.format('o')}); assign o = i; endmodule")
        self.joined()
        return behind

    def joined(self):
        """Some of the assignments to bits of the vector can be one to a concatenation."""
        found = [line for line in self.lines if line.startswith("assign gv[")]
        if len(found) < 2 or self.rng_.random() < 0.5:
            return
        left, right = zip(*(line.removeprefix("assign ").rstrip(";").split(" = ", 1)
                            for line in found))
        self.lines = [line for line in self.lines if line not in found]
        self.lines.append(f"assign {{{', '.join(left)}}} = {{{', '.join(right)}}};")

    def first(self, name):
        """The same clock before any wire that only passes it on.

        Nothing ever stops an inverted input, so it is the input itself."""
        if name in self.names:
            return name
        source, enables = self.gates[name]
        first = self.first(source)
        return first if name in self.copies or (not enables and first in self.names) else name

    def shown(self, name):
        if name.startswith("edge "):
            return wire(name)
        first = self.first(name)
        return first if first in self.names else min(
            other for other in self.gates if self.first(other) == first)

    def latch(self, clock, name, value):
        rng = self.rng_
        test = "" if self.edges[clock] == "negedge" else rng.choice("!~")
        clock = wire(clock)
        test += clock
        event = rng.choice(["always_latch", "always @*", f"always @({clock}, {value})",
                            f"always @({value} or {clock})"] if value.isidentifier() else
                           ["always_latch", "always @*"])
        body = f"if ({test}) {name} {rng.choice(['=', '=', '<='])} {value};"
        return f"{event} {rng.choice([body, f'begin {body} end'])}"

    def write(self, name, source, root, enables):
        """The level after an edge of the source must let the gated clock take its own."""
        rng = self.rng_
        high, up = self.edges[source] == "posedge", self.edges[name] == "posedge"
        # The latch can also use any clock from which the source comes.
        above = [source]
        while above[-1] in self.gates:
            above.append(self.gates[above[-1]][0])
        if len(enables) == 1 and rng.random() < 0.4:
            # A cell in a module of its own, whose clock has the name of a port.
            self.edges["ck"] = self.edges[source]
            latch = self.latch("ck", "held", "en")
            if rng.random() < 0.5:
                latch = latch.replace("en;", "en | test;").replace("en)", "en, test)")
                latch = latch.replace("(en ", "(en or test ")
            text = f"{'' if high else '!'}ck & held"
            cell = plain(name)
            self.cells.append(CELL.format(name=cell, latch=latch,
                                          logic=text if up else f"~({text})"))
            declared = "" if "[" in name else f"wire {name}; "
            self.lines.append(f"{declared}cell_{cell} u_{cell}(.ck({wire(source)}), "
                              f".en({enables[0]}), .test(1'b0), .out({name}));")
            return
        terms = [("" if high == up else rng.choice("!~")) + wire(source)]
        for i, atom in enumerate(enables):
            held, inverse = f"{plain(name)}_{i}", rng.random() < 0.5
            value = f"!({atom})" if inverse else atom
            self.lines.append(f"logic {held}; " + self.latch(rng.choice(above), held, value))
            terms.append(held if inverse != up else f"!{held}")
        rng.shuffle(terms)
        text = rng.choice([" & ", " && "] if up else [" | ", " || "]).join(terms)
        if len(terms) > 1 and rng.random() < 0.3:
            # By De Morgan, the same gate with an inverter behind it.
            text = "!(" + (" | " if up else " & ").join(f"!({term})" for term in terms) + ")"
        if text == wire(source):
            self.copies.add(name)
        self.lines.append(f"assign {name} = {text};" if "[" in name else
                          rng.choice([f"wire {name} = {text};",
                                      f"wire {name}; assign {name} = {text};"]))

    def __init__(self, rng, simple, count):
        self.rng_ = rng
        super().__init__(rng, simple, count)
        self.machine = Gates(self.machine.rng, self.blocks, self.initial)
        self.machine.gates = self.gates
        lines = self.source.rstrip().split("\n")
        for root, name in self.latched.items():
            family = {root}
            for gate, (source, _) in self.gates.items():
                family |= {gate} if source in family else set()
            for i, line in enumerate(lines):
                edges = re.findall(r"((?:pos|neg)edge) (\w+(?:\[\d\])?)", line)
                clocks = {name for edge, clock in edges for name in (clock, f"{edge} {clock}")
                          if name in self.every}
                if clocks and clocks <= family and "disable" not in line:
                    # The body of a process with a reset is in the next line.
                    last = i + 1 if "always_ff" in line and " or " in line else i
                    for j in range(i, last + 1):
                        lines[j] = re.sub(r"\bx\b", name, lines[j])
        at = lines.index("  wire wb = b;")
        if any("pass_on" in line for line in self.lines):
            lines = [line.replace("edge gv[", "edge pv[") if rng.random() < 0.5 else line
                     for line in lines]
        lines[at:at] = [f"  {line}" for line in self.lines]
        self.source = "\n".join([*lines, *self.cells]) + "\n"


# The clock of a design of another test behind a gate or behind inverters. None of them may change
# a result. A free gate adds samples without an edge, like a second clock.
BEHIND = {
    "open": ("logic kf_on, kf_ck", "logic kf_q; always_latch if (!kf_ck) kf_q = kf_on; "
             "wire clk = kf_ck & kf_q; kf_a: assume property (@(posedge kf_ck) kf_on);"),
    "free": ("logic kf_on, kf_ck", "logic kf_q; always @* if (~kf_ck) kf_q <= !kf_on; "
             "wire clk = !(!kf_ck || kf_q);"),
    "inverted": ("logic kf_ck", "wire kf_n = ~kf_ck; wire clk; assign clk = !kf_n;"),
    "bit": ("logic [0:2] kf_ck, input logic kf_unused",
            "wire [1:0] kf_n = {~kf_ck[1], 1'b0}; wire clk = !kf_n[1];"),
}
SAME = ("inverted", "bit")
LIMITS = ("with a gated clock an index with $past must lie in the declared range",
          "with a gated clock only a concurrent property can use sampled functions",
          "with a gated clock an asynchronous reset that starts active requires an initial value")


def behind(source, kind):
    start = source.index("module m(")
    end = source.index(");", start)
    ports, logic = BEHIND[kind]
    head, count = re.subn(r"input logic clk\b", f"input {ports}", source[start:end])
    return source[:start] + head + ");\n  " + logic + source[end + 2:] if count == 1 else None


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        if "module m(" not in source or "negedge clk" in source:
            continue
        for kind in BEHIND:
            design = behind(source, kind)
            # Behind a gate a step of k-induction counts samples instead of edges.
            if not design or (kind not in SAME and {"--k-induct", "--induct"} & {*options}) or \
                    (kind == "free" and wanted and wanted[0] == "INCONSISTENT"):
                continue
            used = [option for option in options if kind in SAME or option != "--antecedents"]
            line, report = run(args.native, design, used)
            if any(limit in line for limit in LIMITS):
                check(kind not in SAME, (design, line))
                counts["limits"] += 1
                continue
            found = [*facts(report)] if report else None
            check(found == (wanted and [wanted[0], wanted[1], [*map(tuple, wanted[2])]]),
                  (design, used, wanted, found, line))
            counts["rejected" if code == 2 and not wanted else kind] += 1
    return counts


GATE = """module gate(input logic clk_i, en_i, test_i, output logic clk_o);
  logic held;
  always_latch if (!clk_i) held = en_i | test_i;
  assign clk_o = held & clk_i;
endmodule
"""


def directed(exe, sim):
    # Two counters, one behind a cell and one with an enable. All modes agree.
    source = GATE + """module m(input logic clk, en, stop); logic g; logic [1:0] n = 0, k = 0;
      gate u(.clk_i(clk), .en_i(en), .test_i(1'b0), .clk_o(g));
      always_ff @(posedge g) n <= n + 1;
      always_ff @(posedge clk) if (en) k <= k + 1;
      same: assert property (@(posedge clk) n == k);
      hold: assert property (@(posedge clk) !en |=> $stable(n));
      three: cover property (@(posedge clk) n == 3);"""
    found, report = results(exe, source + " endmodule", 6, 0)
    check(found == {"same": ("BOUNDED_SAFE", None), "hold": ("BOUNDED_SAFE", None),
                    "three": ("COVERED", 3)}, found)
    # The input is still the only clock, so the report has no entry for clocks.
    check(not {"clock", "clocks"} & {*report} and "clk" not in report["signals"], report)
    replay(sim, source + " endmodule", report, "three")
    line, report = run(exe, source + " endmodule", ["--antecedents", "m", "4"], 0)
    check([p["id"] for p in report["properties"] if p.get("antecedent", {}).get("sample") == 0] ==
          ["hold"], report)
    for args in (["--k-induct", "hold", "m", "1"], ["--find-invariant", "same", "m"]):
        run(exe, source + " endmodule", args, 0)
    run(exe, GATE + """module m(input logic clk, en); logic g, n = 0, k = 0;
      gate u(.clk_i(clk), .en_i(en), .test_i(1'b0), .clk_o(g));
      always_ff @(posedge g) n <= !n; always_ff @(posedge clk) if (en) k <= !k;
      same: assert property (@(posedge clk) n == k); endmodule""",
        ["--induct", "same", "--invariant", "n == k", "m"], 0)
    # A property of the gated clock sees only its edges, but a disable condition always counts.
    source += """
      next: assert property (@(posedge g) n == 1 |=> n == 2);
      past: assert property (@(posedge g) 1 |=> n == 2'($past(n) + 1));
      late: assert property (@(posedge g) n == 1 |=> k != 2);
      calm: assert property (@(posedge g) disable iff (stop) n == 1 |=> k != 2);
      free: cover property (@(posedge g) disable iff (stop) n == 1 ##1 1);
      e: assume property (@(posedge clk) !en |-> stop); endmodule"""
    found, report = results(exe, source, 6, 1)
    check(found == {"same": ("BOUNDED_SAFE", None), "hold": ("BOUNDED_SAFE", None),
                    "three": ("COVERED", 3), "next": ("BOUNDED_SAFE", None),
                    "past": ("BOUNDED_SAFE", None), "late": ("FAILED", 2), "calm": ("FAILED", 2),
                    "free": ("COVERED", 2)}, found)
    for key in ("late", "calm", "free"):
        replay(sim, source, report, key)
    for key, wanted in (("next", "ALL_UNSAT"), ("late", "BASE_FAILED")):
        line, _ = run(exe, source, ["--k-induct", key, "m", "3"])
        check(line == wanted, (key, line))
    line, report = run(exe, source, ["--find-invariant", "past", "m"], 0)
    check(line == "INVARIANT_FOUND" and {h["clock"] for h in report["helpers"]} == {"g"}, report)

    # The clock of a cell can come from another cell, and nothing may use the last clock.
    source = """module icg(input logic SE, EN, CK, output logic Q); logic en_ff, enable;
      assign enable = EN | SE; always @(CK, enable) begin if (!CK) en_ff = enable; end
      assign Q = CK & en_ff; endmodule
module wide(input logic ck, output logic [1:0] two); assign two = {2{!ck}}; endmodule
module m(input logic clk, a, b, rst_n, output logic left, open); logic g, h, i;
      logic late, early; assign late = !early; assign early = !left;
      logic [2:0] trio; wide six(.ck(h), .two(trio));
      logic [1:0] q = 0, r = 0;
      icg one(.SE(1'b0), .EN(a), .CK(clk), .Q(g)), two(.SE(1'b0), .EN(b), .CK(g), .Q(h)),
          three(.SE(1'b0), .EN(q[0]), .CK(h), .Q(i)), four(.SE(b), .EN(a), .CK(i), .Q(left)),
          five(.SE(b), .EN(a), .CK(b), .Q(open));
      always_ff @(posedge g or negedge rst_n) if (!rst_n) q <= 0; else q <= q + 1;
      always_ff @(posedge h or negedge rst_n) if (!rst_n) r <= 0; else r <= r + 1;
      most: assert property (@(posedge clk) disable iff (!rst_n) q == 3 |-> r != 0);
      some: cover property (@(posedge clk) q == 2 && r == 1);
      last: cover property (@(posedge h) r == 1 ##1 q == 3); endmodule"""
    found, report = results(exe, source, 6, 1)
    check(found == {"most": ("FAILED", 3), "some": ("COVERED", 2), "last": ("COVERED", 3)}, found)
    for key in found:
        replay(sim, source, report, key)

    # A latch can have any width, a part, a condition or several signals. Everything at an edge of
    # its clock reads the value of its input.
    found, report = results(exe, """module m(input logic clk, s, input logic [3:0] d, e);
      logic [3:0] q, w, r = 0, t = 0; logic z;
      always_latch if (!clk) begin z = s; if (s) q = d; else q = e; end
      always_latch if (!clk) w[1:0] <= d[3:2];
      always_comb w[3:2] = e[1:0];
      always_ff @(posedge clk) begin r <= q; t <= w; if (z) now: assert (q == d); end
      one: assert property (@(posedge clk) s |=> r == $past(d));
      two: assert property (@(posedge clk) !s |=> r == $past(e));
      mix: assert property (@(posedge clk) 1 |=> t == $past({e[1:0], d[3:2]}));
      direct: assert property (@(posedge clk) q == (z ? d : e)); endmodule""", 4, 0)
    check({status for status, _ in found.values()} == {"BOUNDED_SAFE"} and len(found) == 5, found)

    # Immediate checks run only at the edges of a gated process. In one without a gate they can
    # still use sampled functions.
    found, _ = results(exe, GATE + """module m(input logic clk, en, x); logic g, q = 0;
      gate u(.clk_i(clk), .en_i(en), .test_i(x), .clk_o(g));
      always_ff @(posedge g) begin q <= x; on: assert (en || x); seen: cover (!en); end
      logic ran = 0; always_ff @(posedge clk) begin ran <= 1;
        if (ran && $past(en) && $past(x)) was: assert (q); end endmodule""", 4, 0)
    check(found == {"on": ("BOUNDED_SAFE", None), "seen": ("COVERED", 0),
                    "was": ("BOUNDED_SAFE", None)}, found)

    # Behind an inverter the input is the clock, with its other edge.
    found, report = results(exe, """module m(input logic clk, x); logic q = 0; wire n = ~clk;
      always_ff @(posedge n) q <= x; a: assert property (@(posedge n) x |=> q);
      b: assert property (@(negedge clk) !q); endmodule""", 3, 1)
    check(found == {"a": ("BOUNDED_SAFE", None), "b": ("FAILED", 1)} and
          report["clock"] == {"name": "clk", "edge": "negedge"}, report)

    # Gates behind two clocks, in an array of cells and in an interface.
    found, report = results(exe, GATE + """interface link(input logic ck); logic v = 0; endinterface
module part(link bus, input logic x); always_ff @(posedge bus.ck) bus.v <= x; endmodule
module m(input logic a, b, x, input logic [1:0] en); wire [1:0] raw = {b, a}; logic g, h;
      gate u(.clk_i(a), .en_i(en[0]), .test_i(1'b0), .clk_o(g)),
           v(.clk_i(b), .en_i(en[1]), .test_i(1'b0), .clk_o(h));
      link l(.ck(g)); part p(.bus(l), .x); logic q = 0; always_ff @(posedge h) q <= l.v;
      default clocking @(posedge h); endclocking
      seen: cover property (q ##1 !q);
      own: assert property (@(posedge g) x |=> l.v);
      other: assert property (@(posedge b) !en[1] |=> $stable(q)); endmodule""".replace(
          " wire [1:0] raw = {b, a};", ""), 6, 0)
    check(found == {"seen": ("COVERED", 3), "own": ("BOUNDED_SAFE", None),
                    "other": ("BOUNDED_SAFE", None)} and
          [clock["name"] for clock in report["clocks"]] == ["a", "b"], (found, report))


# Declarations of six bits, and how to select each of them from the leftmost on.
SHAPES = {
    "wire [5:0] {}": [f"[{i}]" for i in range(5, -1, -1)],
    "logic [-1:4] {}": [f"[{i}]" for i in range(-1, 5)],
    "wire [1:0][0:2] {}": [f"[{i}][{j}]" for i in (1, 0) for j in range(3)],
    "logic {} [0:5]": [f"[{i}]" for i in range(6)],
    "wire {} [6:1]": [f"[{i}]" for i in range(6, 0, -1)],
    "logic [2:1] {} [1:3]": [f"[{i}][{j}]" for i in (1, 2, 3) for j in (2, 1)],
    "wire {} [2:0][0:1]": [f"[{i}][{j}]" for i in (2, 1, 0) for j in (0, 1)],
}


def vectors(exe, rng, sim):
    """Six gates as bits of one signal, which goes on through signals of the same shape."""
    for shape, places in SHAPES.items():
        packed = not shape.split("{}")[1]
        ways = ["".join(f" assign v{place} = clk & h[{i}];" for i, place in enumerate(places))]
        if packed:
            ways += [" assign v = {6{clk}} & {h[0], h[1:3], h[4], h[5]};",
                     " assign {%s} = {clk & h[0], ~({5{!clk}} | ~h[1:5])};" % ", ".join(
                         f"v{place}" for place in places)]
        way = rng.choice(ways)
        # An array has the same order from the left, whatever its ranges are.
        other = {"wire {} [6:1]": "logic {} [0:5]", "logic {} [0:5]": "wire {} [6:1]"}.get(
            shape, shape)
        source = f"""module on(input {shape.format('i')}, output {other.format('o')});
      assign o = i; endmodule
module m(input logic clk, input logic [0:5] en, d); logic [0:5] h, q = 0, r = 0;
      always_latch if (!clk) h = en;
      {shape.format('v')};{way} {other.format('w')}; on u(.i(v), .o(w));
      always_ff @(posedge clk) r <= en & d | ~en & r;
"""
        for i, place in enumerate(places):
            name = rng.choice([f"v{place}", f"w{SHAPES[other][i]}"])
            source += f"      always_ff @(posedge {name}) q[{i}] <= d[{i}];\n"
        source += "      same: assert property (@(posedge clk) q == r);\n"
        i = rng.randrange(6)
        # Only the edges at which this gate is open count.
        goal = (f"      seen: cover property (@(posedge v{places[i]}) q == 6'h2a ##1 1);\n"
                f"      own: assert property (@(posedge v{places[i]}) en[{i}]); endmodule\n")
        found, report = results(exe, source + goal, 5, 0)
        check(found == {"same": ("BOUNDED_SAFE", None), "own": ("BOUNDED_SAFE", None),
                        "seen": ("COVERED", 2)}, (source + goal, found))
        replay(sim, source + goal, report, "seen")
        # The name of the clock is that of the first signal.
        for name in (f"v{places[i]}", f"w{SHAPES[other][i]}"):
            line, _ = run(exe, source + f" k: cover property (@(negedge {name}) q); endmodule\n",
                          ["m", "3"], 2)
            check(f"only @(posedge v{places[i]}) is supported" in line, (source, name, line))

    # Clocks in a structure, and those of a bus in an interface.
    source = """typedef struct packed {logic io; logic [1:0] slow;} clocks_t;
interface link(input logic [1:0] ck); logic v; modport user(input ck, output v); endinterface
module part(link.user bus, input logic x); always_ff @(posedge bus.ck[1]) bus.v <= x; endmodule
module m(input clocks_t ck, input logic x, output logic [2:0] q); link l(.ck(ck.slow));
      part p(.bus(l), .x); always_ff @(posedge ck.io) q[2] <= x;
      always_ff @(posedge ck.slow[1]) q[1] <= x; always_ff @(posedge ck.slow[0]) q[0] <= x;
      a: assert property (@(posedge ck.io) x |=> q[2]);
      b: assert property (@(posedge l.ck[1]) 1 |=> l.v == q[1]); endmodule"""
    found, report = results(exe, source, 4, 0)
    check({status for status, _ in found.values()} == {"BOUNDED_SAFE"} and report["clocks"] == [
        {"name": f"ck[{i}]", "edge": "posedge", "vector": {"name": "ck", "width": 3, "bit": i}}
        for i in range(3)], (found, report))

    # A cell for vectors, an array of cells, and enables of which only one bit has a latch.
    found, _ = results(exe, GATE + """module wide #(parameter N = 1) (input logic ck,
      input logic [N-1:0] on, output logic [N-1:0] out); logic [N-1:0] h;
      always_latch if (!ck) h = on; assign out = {N{ck}} & h; endmodule
module m(input logic clk, x, input logic [1:0] en); logic [1:0] g, h, i, j, q = 0, r = 0, s = 0;
      logic t = 0; wide #(2) w(.ck(clk), .on(en), .out(g));
      gate c[1:0](.clk_i(clk), .en_i(en), .test_i(1'b0), .clk_o(h));
      always_latch if (!clk) j[0] = en[0]; assign j[1] = en[1]; assign i = {2{clk}} & j;
      for (genvar k = 0; k < 2; k++) begin : bits
        always_ff @(posedge g[k]) q[k] <= x; always_ff @(posedge h[k]) r[k] <= x;
        always_ff @(posedge clk) if (en[k]) s[k] <= x; end
      always_ff @(posedge i[0]) t <= x;
      a: assert property (@(posedge clk) q == s && r == s && t == s[0]); endmodule""", 5, 0)
    check(found == {"a": ("BOUNDED_SAFE", None)}, found)

    # The first part of a concatenation is the left one, also in copies of it and at an output.
    found, _ = results(exe, """module two(input logic ck, input logic [1:0] on,
      output logic [1:0] out); logic [1:0] h; always_latch if (!ck) h = on;
      assign out = {2{ck}} & h; endmodule
module m(input logic a, b, x, input logic [1:0] en); logic q, r, s, t; wire [3:0] g = {2{b, a}};
      wire u, v; two w(.ck(a), .on(en), .out({u, v}));
      always_ff @(posedge g[2]) q <= x; always_ff @(posedge g[3]) r <= x;
      always_ff @(posedge u) s <= x; always_ff @(posedge v) t <= x;
      qa: assert property (@(posedge a) x |=> q); qb: assert property (@(posedge b) x |=> q);
      ra: assert property (@(posedge a) x |=> r); rb: assert property (@(posedge b) x |=> r);
      s1: assert property (@(posedge a) x && en[1] |=> s);
      s0: assert property (@(posedge a) x && en[0] |=> s);
      t1: assert property (@(posedge a) x && en[1] |=> t);
      t0: assert property (@(posedge a) x && en[0] |=> t); endmodule""", 5, 1)
    check({name: status for name, (status, _) in found.items()} == {
        name: "BOUNDED_SAFE" if name in ("qa", "rb", "s1", "t0") else "FAILED"
        for name in ("qa", "qb", "ra", "rb", "s1", "s0", "t1", "t0")}, found)

    # Other bits can stay without a use, also those of a cell and of an input.
    source = GATE + """module m(input logic [0:3] ck, input logic [2:0] en, input logic x);
      logic [2:0] g; logic q; logic more [0:1]; assign more[1] = !ck[2];
      logic [2:0] seen; assign seen[2] = x; assign seen[1] = g[0]; assign seen[0] = en[0];
      for (genvar i = 0; i < 3; i++) begin : cells
        gate u(.clk_i(ck[1]), .en_i(en[i]), .test_i(1'b0), .clk_o(g[i])); end
      always_ff @(posedge g[1]) q <= x;
      a: assert property (@(posedge ck[1]) en[1] |=> q == $past(x));
      c: cover property (@(posedge ck[1]) en == 2 && x ##1 q); endmodule"""
    found, report = results(exe, source, 3, 0)
    check(found == {"a": ("BOUNDED_SAFE", None), "c": ("COVERED", 1)} and report["clock"] == {
        "name": "ck[1]", "edge": "posedge", "vector": {"name": "ck", "width": 4, "bit": 2}},
          (found, report))
    replay(sim, source, report, "c", ["q"])


def rejected(exe):
    head = "module m(input logic a, b, en, rst, x, output logic q, p);\n"
    one = "always_ff @(posedge a) q <= x; "
    use = "always_ff @(posedge g) p <= x; k: cover property (@(posedge a) q); endmodule"
    good = "logic l; always_latch if (!a) l = en; wire g = a & l; "

    def fails(body, message, *args):
        line, report = run(exe, head + body, args or ("m", "4"), 2)
        check(not report and message in line, (body, message, line))
    latch = "expected a latch that holds the enable of the gated clock g (design.sv:2:"
    clock = "expected an input of the top module as a clock: g (design.sv:2:"
    late = "expected a latch that is open until the edge of a clock (design.sv:2:"
    # The enable could change while the clock is high, and that would be an edge too.
    fails(one + "wire g = a & en; " + use, latch + "41)")
    fails(one + "wire g = a & q; " + use, latch + "41)")
    fails(one + "wire w = en ^ x; wire g = a & w; " + use, latch)
    fails(good.replace("a & l", "a & l & (x || l)") + one + use, latch)
    fails(good.replace("a & l", "a & (l ? 1'b1 : 1'bx)") + one + use, latch)
    # A latch of another clock, or of one that has edges only behind this gate.
    fails(good.replace("!a", "!b") + one + "always_ff @(posedge b) p <= x; "
          "always_ff @(posedge g) q <= x; k: cover property (@(posedge a) q); endmodule", latch)
    fails(good + "logic o; always_latch if (!g) o = x; wire h = a & o; always_ff @(posedge h) "
          "q <= x; " + use, latch.replace("clock g", "clock h"))
    # A latch that is open while the clock is high changes with it.
    fails(good.replace("!a", "a") + one + use, late)
    fails(good.replace("always_latch if (!a)", "always @* if (a)") + one + use, late)
    fails(good.replace("l = en;", "l = en; else l = x;") + one + use, late)
    fails(good.replace("!a", "x") + one + use, latch)
    fails(good.replace("always_latch if (!a)", "always @* if (x)") + one + use, latch)
    fails(good.replace("l = en", "if (x) l = en") + one + use,
          "incomplete combinational assignment to l")
    fails(good.replace("always_latch if (!a)", "always @(en) if (!a)") + one + use,
          "the event list of the block lacks a")
    fails(good.replace("l = en", "l = en ^ l") + one + use, "read before blocking assignment: l")
    fails(good.replace("l = en;", "begin l <= en; o <= l; end").replace("logic l", "logic l, o") +
          one + use, "expected blocking assignments in a latch that reads its own result")
    fails(good.replace("l = en;", "begin l <= en; o = x; end").replace("logic l", "logic l, o") +
          one + use, "expected one kind of assignment in a latch")
    # One that nothing reads can stay, but only if it does nothing else. A clock opens this one.
    other = "logic o; always_latch if (a) begin o = en; {} end "
    report = run(exe, head + other.format("") + good + one + use, ["m", "4"], 0)[1]
    check(report["status"] == "COVERED", report)
    # One that reads it has no value either, also if it comes first.
    chain = ("logic n, o; always_latch if (x) n = o; " + other.format("")[len("logic o; "):] +
             good + one)
    report = run(exe, head + chain + use, ["m", "4"], 0)[1]
    check(report["status"] == "COVERED", report)
    fails(chain + "always_ff @(posedge a) p <= n; k: cover property (@(posedge a) p); endmodule",
          late)
    for more in ("c: assert (en);", "f(o);", "o++;"):
        fails("function void f(input logic v); c: assert (v); endfunction " + other.format(more) +
              good + one + use, late)
    # Data opens this one, so it is like other logic.
    other = other.replace("(a)", "(x)")
    for more in ("", "o++;", "o = o ^ x;"):
        report = run(exe, head + other.format(more) + good + one + use, ["m", "4"], 0)[1]
        check(report["status"] == "COVERED", report)
    fails(other.format("c: assert (en);") + good + one + use, "unsupported combinational statement")
    # Other logic with clocks.
    fails(one + "wire g = x ? a : b; " + use, clock.replace(" (", "; --stable can hold inputs "
          "that select it ("))
    fails(one + "wire g = a ^ x; " + use, clock.replace(" (", "; --stable can hold inputs that "
          "select it ("))
    fails(one + "wire g = a | x; " + use, "only @(negedge g) is supported (design.sv:2:")
    fails(good + "always_ff @(negedge g) q <= x; " + use, "only @(posedge g) is supported")
    fails(good + one.replace("x;", "g;") + use, "unknown signal or clock used as data: g")
    fails(good.replace("wire g = a & l", "wire g; assign g = a & l; assign g = x") + one + use,
          "expected one driver of the clock g")
    # A vector with a clock has no value, and each of its clocks has one driver.
    bit = "always_ff @(posedge g[1]) p <= x; k: cover property (@(posedge a) q); endmodule"
    two = good.replace("wire g = a & l;", "wire [1:0] g = {a & l, x};") + one
    run(exe, head + two + bit, ["m", "4"], 0)
    fails(two.replace("q <= x", "q <= g[0]") + bit, "unknown signal or clock used as data: g")
    fails(two + "wire v = |g; " + bit.replace(") q)", ") v)"),
          "unknown signal or clock used as data: v")
    fails(two.replace("a & l, x", "x, a & l") + bit, "unknown signal or clock used as data: x")
    fails(two.replace("a & l, x", "a ^ x, x") + bit,
          "expected an input of the top module as a clock: g[1]")
    fails(two.replace("x};", "x}; assign g = {b, 1'b0};") + bit,
          "expected one driver of the clock g[1]")
    fails(two.replace("wire [1:0]", "logic [1:0]").replace("= {a & l, x}", "; assign g[1] = a & l; "
          "always_comb g[0] = x") + bit, "invalid combinational assignment target")
    fails(two.replace("a & l", "a & en") + bit, latch.replace("clock g", "clock g[1]"))
    fails(good.replace("wire g = a & l;", "logic [1:0] m; assign m[0] = l; assign m[1] = en; "
                       "wire [1:0] g = {2{a}} & m;") + one + bit,
          latch.replace("clock g", "clock g[1]"))
    # A bit beyond a narrow value is 0, and a condition on a whole vector is none on its bits.
    clock1 = clock.partition(" (")[0]
    fails(one + "wire [1:0] g = a; " + bit, clock1 + "[1]")
    fails(good.replace("wire g = a & l;", "wire [1:0] g; pass i(a & l, g);") + one +
          bit.replace("endmodule", "endmodule module pass(input logic i, output logic o); "
                      "assign o = i; endmodule"), clock1 + "[1]")
    wide = ("module m(input logic [1:0] ck, input logic en, x, output logic q); logic l; "
            "always_latch if (!ck[0]) l = en; wire g = ck[0] & l; "
            "always_ff @(posedge g) q <= x; k: cover property (@(posedge ck[0]) q); endmodule")
    for old, new, message in (
            ("", "", None), ("g = ck[0] & l", "g = ck && l", clock1),
            ("g = ck[0] & l", "g = !ck", clock1), ("if (!ck[0])", "if (!ck)", late),
            ("if (!ck[0])", "if (ck)", late)):
        line, _ = run(exe, wide.replace(old, new), ["m", "4"], 2 if message else 0)
        check(message is None or message.partition(" (")[0] in line, (new, line))
    wide = wide.replace("!ck", "ck").replace("&", "|").replace("posedge g", "negedge g").replace(
        "posedge ck", "negedge ck")
    for old, new, message in (("", "", None), ("if (ck[0])", "if (ck)", late)):
        line, _ = run(exe, wide.replace(old, new), ["m", "4"], 2 if message else 0)
        check(message is None or message.partition(" (")[0] in line, (new, line))
    fails("logic y; wire g; assign {g, y} = {a, x}; always_ff @(posedge g) p <= y; k: cover "
          "property (@(posedge a) p); endmodule", "unknown signal or clock used as data: y")
    # Nets that do not simply have the value of their driver.
    fails(one + "wire #1 g = a; " + use, clock)
    fails(one + "part u(a, x, p); k: cover property (@(posedge a) q); endmodule module part(input "
          "supply0 c, input logic x, output logic p); always_ff @(posedge c) p <= x; endmodule",
          clock1.replace(": g", ": u.c"))
    # Outputs count as drivers, and so does what drives an input of the top from outside.
    cell = " module pass(input logic i, output wire o); assign o = i; endmodule"
    for more in ("pass i(a, g), j(b, g);", "pass i(a, g); assign g = b;"):
        fails(one + "wire g; " + more + use + cell, "expected one driver of the clock g")
    for more in ("assign a = x;", "pass i(x, a);"):
        line, _ = run(exe, "module m(input wire a, input logic x, y, output logic q); " + more +
                      "always_ff @(posedge a) q <= y; k: cover property (@(posedge a) q); "
                      "endmodule" + cell, ["m", "4"], 2)
        check("expected one driver of the clock a (design.sv:1:" in line, (more, line))
    line, _ = run(exe, "module m(input wire [1:0] a, input logic x, output logic q); assign a[1] = "
                  "x; " + one.replace("a)", "a[1])") + "k: cover property (@(posedge a[1]) 1); "
                  "endmodule", ["m", "4"], 2)
    check("expected one driver of the clock a[1] (design.sv:1:" in line, line)
    fails(two + bit.replace("g[1]", "g[x]"), "expected a signal")
    fails(two + bit.replace("g[1]", "g"), "expected a signal")
    line, _ = run(exe, "module m(input logic a [1:0], input logic x, output logic q); " + one +
                  "k: cover property (@(posedge a[1]) q); endmodule", ["m", "4"], 2)
    check("slang rejected source" in line, line)
    line, _ = run(exe, "module m(input logic a [1:0], input logic x, output logic q); " +
                  one.replace("a)", "a[1])") + "k: cover property (@(posedge a[1]) q); endmodule",
                  ["m", "4"], 2)
    check("expected a packed vector of clocks: a (design.sv:1:" in line, line)
    # What reads a latch when it can be closed.
    fails(good + one + "always_ff @(posedge b) p <= l; k: cover property (@(posedge g) q); "
          "endmodule", "expected reads of a latch only at the edges of its clock: l (design.sv:2:")
    reads = "expected reads of a latch only at the edges of its clock: "
    fails(good + one + "k: cover property (@(posedge b) l); j: cover property (@(posedge g) q); "
          "endmodule", reads + "l")
    end = "k: cover property (@(posedge g) q); endmodule"
    for other in ("if (l) p <= x;", "v[l] <= x;", "mem[l] <= x;", "mem[0] <= l;", "if (l) mem[0] "
                  "<= x;", "p <= w;"):
        fails(good + one + "logic [1:0] v; logic mem [0:1]; wire w = !l; always_ff @(posedge b) "
              + other + end, reads + "l")
    fails(good + one + "logic o; always_latch if (!b) o = l; always_ff @(posedge b) p <= o; " + end,
          reads + "l")
    fails(good + one + "logic o; always_latch if (!b) o = l; wire h = b & o; "
          "j: cover property (@(posedge h) q); " + end, reads + "l")
    fails(good + one + "logic [2:0] o; always_latch if (!a) o[1:0] = {x, en}; always_comb o[2] = x;"
          " always_ff @(posedge b) p <= o[1]; " + end, reads + "o[1:0]")
    fails(good + one + "k: cover property (@(posedge g) disable iff (l) q); endmodule",
          "expected reads of a latch only at the edges of its clock: l")
    fails(good + one + "k: cover property (@(posedge g) disable iff (l) q ##1 q); endmodule",
          "expected reads of a latch only at the edges of its clock: l")
    fails(good + "always_ff @(posedge a or posedge l) if (l) q <= 0; else q <= x; " + use,
          "asynchronous reset")
    # What needs an edge at every sample.
    fails(good + one + "logic r = 1; always_ff @(posedge a) r <= 0; always_ff @(posedge g or "
          "posedge r) if (r) p <= 0; else p <= x; k: cover property (@(posedge a) p); endmodule",
          LIMITS[2] + " of p")
    fails(good + one + "always_ff @(posedge g) k: assert ($past(x)); endmodule", LIMITS[1])
    fails(good + one + "logic mem [0:2]; always_ff @(posedge a) mem[0] <= x; k: assert property "
          "(@(posedge g) 1 |=> mem[$past({x, q})]); endmodule", LIMITS[0])
    fails(good + one + "k: assert property (@(posedge g) q); endmodule",
          "--antecedents requires a single clock with one edge", "--antecedents", "m", "4")
    fails(good + one + "k: assert property (@(posedge g) q); endmodule",
          "induction requires a single clock with one edge", "--induct", "k", "--invariant",
          "1'b1", "m")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=12)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(args.native, sim)
    rng = random.Random(args.seed)
    vectors(args.native, rng, sim)
    rejected(args.native)
    counts = Counter()
    for _ in range(args.count):
        counts += bounded(args.native, rng, sim, Gated, rng.choice([1, 1, 2]))
        counts += proved(args.native, rng, Gated, rng.choice([1, 1, 2]))
    print("Gated clocks:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    args.count = max(args.count // 4, 1)
    counts = compared(args, rng)
    print("Same results behind a gate:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
