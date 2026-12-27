# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Less common ways to write and to use gated clocks.

The random designs are those of gated_clocks.py with both edges of the inputs, and processes and
checks can also use the edge at which a pulse of a gate ends. In the reference each gated clock
has a level, which only the edges of its source change. The latches compare their clock with a
constant, and an enable can go through a block that assigns it without blocking.

Such blocks also run beside the same ones with blocking assignments, and a case with every value
of its selector and a default beside a table. If a bit of the selector is X, no value matches, so
comparisons with X have to see what the default does or that there is none.
"""
import argparse
import itertools
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from both_edges import BothGated
from combinational import test
from gated_clocks import Gates
from random_diff import check
from several_clocks import bounded, proved, replay, results, run, wire
from styles import DECLARED, FAILED, SAFE, Block, differs, listed

OTHER = {"posedge": "negedge", "negedge": "posedge"}


class Pulses(Gates):
    """A gated clock goes back when its source does, if it was at the level after its edge."""
    ends, edges = {}, {}

    def isHigh(self, tick):
        return self.edges[tick] == "posedge"

    def edge(self, frame):
        for name, back in self.ends.items():
            if back in self.ticks and frame[wire(name)] == self.isHigh(name):
                self.ticks |= {f"end {name}"}
        return super().edge(frame)

    def levels(self):
        return super().levels() | {wire(tick): self.isHigh(tick) for tick in self.ticks
                                   if tick in self.ends or tick.startswith("end ")}


def restyled(rng, lines):
    """Write the same latches and enables in other ways."""
    def compared(found):
        inverse, clock = found.groups()
        same = rng.choice(["{} == {}", "{} != {}"])
        level = (not inverse) == ("==" in same)
        pair = [clock, rng.choice([f"1'b{level:d}", f"{level:d}"])]
        return f"if ({same.format(*rng.sample(pair, 2))})"

    text = "\n".join(re.sub(r"if \(([!~]?)(\w+(?:\[\d\])?)\)", compared, line)
                     if rng.random() < 0.5 else line for line in lines)
    for held in re.findall(r"logic (g\w*_\d|held);", text):
        if rng.random() < 0.6:
            continue
        # The latch assigns the first name, and the gate reads the second one.
        at = text.index(f"logic {held};")
        head, latch, rest = text[:at], *text[at:].partition("\n")[::2]
        event = rng.choice([f"always @({held})", "always @*", "always_comb"])
        copy = f"logic {held}_n; {event} {held}_n <= {held};"
        end = rest.find("endmodule") if held == "held" else len(rest)
        text = f"{head}{latch}\n  {copy}\n" + \
            re.sub(rf"\b{held}\b", f"{held}_n", rest[:end]) + rest[end:]
    return text


class Ended(BothGated):
    both, share, only = 1, 0.7, None

    def gated(self):
        behind = super().gated()
        # An edge at which a pulse ends is no edge for latches that close when it begins. And a
        # process has to read its clock under the name that it has in the event.
        self.lines = [line for line in self.lines
                      if not line.startswith("logic x_") and "pass_on" not in line]
        self.latched, self.ends = {}, {}
        for name, (source, _) in self.gates.items():
            edge, space, signal = source.partition(" ")
            if not space and source not in self.ends:
                continue
            back = f"end {source}" if source in self.ends else f"{OTHER[edge]} {signal}"
            root = back
            while root.startswith("end "):
                root = self.ends[root.removeprefix("end ")]
            self.ends[name] = back
            end = f"end {name}"
            self.edges |= {end: OTHER[self.edges[name]], f"edge {name}": "edge"}
            if self.rng_.random() < self.share:
                behind[root] += [end] * 2
                behind[root].append(f"edge {name}")
        return behind

    def __init__(self, rng, simple, count):
        super().__init__(rng, simple, count)
        self.machine = Pulses(self.machine.rng, self.blocks, self.initial)
        self.machine.gates, self.machine.ends = self.gates, self.ends
        self.machine.edges = self.edges
        used = [*self.clocks.values(), *(block.clock for block in self.blocks)]
        self.hidden = any(one.startswith(("end ", "edge g")) for one in used)
        self.source = self.source.replace("\n".join(f"  {line}" for line in self.lines), restyled(
            self.rng_, [f"  {line}" for line in self.lines]))
        for cell in self.cells:
            self.source = self.source.replace(cell, restyled(self.rng_, cell.split("\n")))

    def shown(self, name):
        gate = name.removeprefix("end ").removeprefix("edge ")
        if gate not in self.ends:
            return super().shown(name)
        shown, ends = super().shown(gate), set()
        if self.first(gate) in self.names:
            if not name.startswith("edge "):
                while name.startswith("end "):
                    name = self.ends[name.removeprefix("end ")]
                return name if name in self.names else shown
            # Both edges of an inverter have its name.
            before = {one: self.copied(one) for one in self.gates}
            return wire(shown) if before[gate] in self.names else min(
                one for one in self.gates if before[one] == before[gate])
        # A gate has an entry for the end of its pulses only if something uses it.
        for one in [*self.clocks.values(), *(block.clock for block in self.blocks)]:
            at = one.removeprefix("end ").removeprefix("edge ")
            while at != one and at in self.ends:
                ends.add(self.first(at))
                one, at = "", self.gates[at][0]
        if self.first(gate) not in ends or name.startswith("edge "):
            return shown
        return f"{self.edges[name]} {shown}"

    def copied(self, name):
        while name in self.copies:
            name = self.gates[name][0]
        return name

    def follow(self, trace, pulses):
        """The trace does not tell which gates are high at the start."""
        runs = []
        for self.only in [*self.starts()]:
            runs.append(super().follow(trace, pulses))
        self.only = None
        found = [events for events in runs if events is not None]
        return set().union(*found) if found else None

    def starts(self):
        if self.only:
            yield self.only
            return
        for state in super().starts():
            for row in itertools.product((False, True), repeat=len(self.ends)):
                levels, active = {}, {}
                for name, on in zip(self.ends, row):
                    source, enables = self.gates[name]
                    up = self.edges[name] == "posedge"
                    before = active[source] if source in active else \
                        state[wire(source)] == source.startswith("posedge ")
                    active[name] = on
                    levels[name] = on == up
                    if on != before and (on or not enables):
                        break
                else:
                    yield state | levels


def postponed(exe, rng, count, sim):
    """Blocks with nonblocking assignments, each behind the one before."""
    function = "  function logic f(input logic a, input logic b); return a & ~b; endfunction\n"
    for _ in range(count):
        lines, claims = [], []
        for name in ("s", "t", "y"):
            block = Block(rng)
            body = " ".join(["{0} = 0;", *(block.statement() for _ in range(rng.randint(1, 3)))])
            body = re.sub(r"[\^|]= ", "= ", body)
            before = claims[-1] if claims and rng.random() < 0.7 else None
            if before:
                body += f" {{0}}[{rng.randrange(4)}] = ^{before}{{1}};"
            if not block.reads:
                continue
            event = rng.choice(["always_comb", "always @*"])
            if not before and rng.random() < 0.5:
                event = f"always @({listed(rng, block.reads)})"
            late = re.sub(r"(\{0\}(?:\[\w\])?) = ", r"\1 <= ", body)
            lines += [f"  logic [3:0] {name}, {name}_z;",
                      f"  {event} begin {late.format(name, '')} end",
                      f"  always_comb begin {body.format(name + '_z', '_z')} end",
                      f"  same_{name}: assert property (@(posedge clk) {name} == {name}_z);"]
            claims.append(name)
        if not claims:
            continue
        design = DECLARED.format(function + "\n".join(lines) + "\n")
        test(exe, design, SAFE)
        if sim:
            # The bench compares y with z.
            last = claims[-1]
            named = re.sub(rf"\b{last}\b", "y", re.sub(rf"\b{last}_z\b", "z", design))
            check(not differs(sim, rng, named), named)


def cases(exe, rng, count):
    """A case with or without all values and with or without a default."""
    complete = 0
    for _ in range(count):
        values = rng.sample(range(4), rng.choice([3, 4, 4, 4]))
        table, items = {}, []
        while values:
            some = [values.pop() for _ in range(min(len(values), rng.choice([1, 1, 2])))]
            table |= dict.fromkeys(some, result := rng.randrange(4))
            items.append((", ".join(f"2'd{value}" for value in some), result))
        default = rng.choice([None, "", rng.randrange(4)])
        lines = [f"{label}: y = {result};" for label, result in items]
        if default is not None:
            lines.append("default: " + ("" if default == "" else f"y = {default}") + ";")
        rng.shuffle(lines)
        kind = rng.choice(["case", "casez", "unique case", "priority case"])
        body = f"{kind} (i) {' '.join(lines)} endcase"
        table = [table.get(value, default) for value in range(4)]
        design = ("module m(input logic clk, input logic [1:0] i); logic [1:0] y; "
                  f"always_comb {body} same: assert property (@(posedge clk) y == {{}}); endmodule")
        missing = [value for value, result in enumerate(table) if result in (None, "")]
        if missing:
            # Without an item y holds a value, which can be any.
            design = design.replace("same:", " ".join(
                f"o{value}{y}: cover property (@(posedge clk) i == {value} && y == {y});"
                for value in missing for y in range(4)) + " same:")
            table = [0 if value in missing else result for value, result in enumerate(table)]
            known = " || ".join(["1'b0"] + [f"i == {value}" for value in missing])
            words = ", ".join(f"2'd{value}" for value in reversed(table))
            report = test(exe, design.format(f"(({known}) ? y : 2'({{{{{words}}}}} >> "
                                             "(4'd2 * i)))"), SAFE)
            check(list(report["incomplete"]) == ["y"] and
                  all(p["status"] in ("COVERED", "BOUNDED_SAFE") for p in report["properties"]) and
                  len(report["properties"]) == 1 + 4 * len(missing), (design, report))
            continue
        complete += 1
        words = ", ".join(f"2'd{value}" for value in reversed(table))
        report = test(exe, design.format(f"2'({{{{{words}}}}} >> (4'd2 * i))"), SAFE)
        check("incomplete" not in report, (design, report))
        wrong = [*reversed(table)]
        wrong[rng.randrange(4)] ^= 1
        words = ", ".join(f"2'd{value}" for value in wrong)
        test(exe, design.format(f"2'({{{{{words}}}}} >> (4'd2 * i))"), FAILED)
    return complete


def unknown_cases(exe, rng, count, sim):
    """The same with bits of the selector that come from a register without a first value."""
    seen = Counter()
    while seen["cases with X"] < count:
        kind = rng.choice(["case", "casez", "inside"])
        labels = ["00", "01", "10", "11"]
        rng.shuffle(labels)
        if kind != "case" and rng.random() < 0.6:
            labels = rng.choice([["0?", "1?"], ["?0", "?1"], ["1?", "00", "01"], ["?1", "?0"]])
        if rng.random() < 0.15:
            labels.pop()
        items = []
        while labels:
            some = [labels.pop() for _ in range(min(len(labels), rng.choice([1, 2, 4])))]
            items.append((some, rng.randrange(4)))
        default, start = rng.choice([None, "", rng.randrange(4)]), rng.randrange(4)
        style = rng.choice(["plain", "before", "function"])
        give = "return" if style == "function" else "y ="
        body = " ".join([f"{', '.join(f"2'b{label}" for label in some)}: {give} {result};"
                         for some, result in items] + ([] if default is None else
                        ["default: ;" if default == "" else f"default: {give} {default};"]))
        body = f"{kind.replace('inside', 'case')} (s) {'inside ' * (kind == 'inside')}{body} endcase"
        bits = [rng.choice("ri") for _ in range(2)]
        source = ("module m(input logic clk, input logic [1:0] i); logic [1:0] r, y, s; "
                  "always_ff @(posedge clk) r <= r; "
                  f"assign s = {{{bits[0]}[1], {bits[1]}[0]}};\n" + {
                      "plain": f"always_comb {body}",
                      "before": f"always_comb begin y = {start}; {body} end",
                      "function": "function automatic logic [1:0] f(input logic [1:0] s); "
                                  f"{body} return {start}; endfunction assign y = f(s);"}[style])

        def result(selector):
            for some, value in items:
                if any(all(a in ("?", b) for a, b in zip(label, selector)) for label in some):
                    return value
            return default if default not in (None, "") else None if style == "plain" else start

        table = [result("".join("x" if bit == "r" else digit for bit, digit in
                                zip(bits, f"{value:02b}"))) for value in range(4)]
        goals = [(f"k{value}{other}{same}", value, other, same)
                 for value in range(4) for other in range(4) for same in (0, 1)]
        design = source + "".join(
            f"\n{key}: cover property (@(posedge clk) i == {value} && "
            f"y {'===' if same else '!=='} {other});" for key, value, other, same in goals)
        _, report = run(exe, design + " endmodule", ["m", "2"])
        # An X does not count as a path, because the block has an item for each value.
        misses = any(result(f"{value:02b}") is None for value in range(4))
        check(("incomplete" in report) == misses, (design, report))
        seen["cases that miss a value"] += misses
        found = {p["id"]: p["status"] for p in report["properties"]}
        for key, value, other, same in goals:
            hit = found[key] == "COVERED"
            # Without a value both results are possible.
            possible = table[value] is None or (table[value] == other) == bool(same)
            check(hit or not possible, (design, key, table, found))
            check("r" in bits or hit == possible, (design, key, table, found))
        seen["cases with X" if "r" in bits else "cases without X"] += 1
        if sim:
            text = source + """ endmodule
              module tb; logic clk = 0; logic [1:0] i = 0; m dut(.*); initial begin
              for (int n = 0; n < 4; n++) begin i = 2'(n); #5 $display("y %b", dut.y); end
              $finish; end endmodule"""
            with tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / "t.sv").write_text(text)
                r = subprocess.run([sim, "--timescale=1ns/1ps", "--top=tb", "t.sv"], cwd=tmp,
                                   text=True, capture_output=True, timeout=60)
            shown = re.findall(r"^y ([01xz]+)$", r.stdout, re.M)
            # Without a value a latch can have an old one.
            check(len(shown) == 4 and all(value is None or f"{value:02b}" == text for value, text in
                                          zip(table, shown)), (text, table, r))
    return seen


HEAD = """module m(input logic clk, en, x, rst); logic l, g; logic [1:0] n = 0, k = 0;
"""
LATCH = "always_latch if (!clk) l = en; assign g = clk & l; "
# The enable comes from a register that changes when the clock goes back.
REGISTER = "logic e = 0; always_ff @(negedge clk) e <= en; assign g = clk & e; "
CLEARED = ("logic e = 0; always_ff @(negedge clk or posedge rst) if (rst) e <= 0; else e <= en; "
           "assign g = clk & e; ")


def directed(exe, sim):
    # The end of a pulse, against a register that remembers whether the gate was open.
    source = HEAD + REGISTER + """logic on = 0; always_ff @(posedge clk) on <= e;
      always_ff @(negedge g) n <= n + 1;
      always_ff @(negedge clk) if (on) k <= k + 1;
      same: assert property (@(posedge clk) n == k);
      open: assert property (@(negedge g) on);
      two: cover property (@(posedge clk) n == 2); endmodule"""
    found, report = results(exe, source, 6, 0)
    check(found == {"same": ("BOUNDED_SAFE", None), "two": ("COVERED", 5),
                    "open": ("BOUNDED_SAFE", None)}, found)
    replay(sim, source, report, "two")
    for args, wanted in ((["--k-induct", "same", "m", "2"], None),
                         (["--find-invariant", "same", "m"], "INVARIANT_FOUND"),
                         (["--find-invariant", "open", "m"], "INVARIANT_FOUND")):
        line, _ = run(exe, source, args)
        check(line == wanted if wanted else line in ("ALL_UNSAT", "STEP_SAT"), (args, line))
    # A latch can be closed from the start, and only this value is unknown.
    source = HEAD + LATCH + """always_ff @(negedge g) n <= n + 1;
      two: cover property (@(posedge clk) n == 2); endmodule"""
    _, report = results(exe, source, 6, 0)
    two, = report["properties"]
    check((two["sample"], two["unknown_reads"]) == (3, [{"held": "l", "sample": 0}]), two)
    # Both edges, with the level in a process, and an inverter behind the gate.
    source = HEAD + REGISTER + """wire h = ~g; always_ff @(edge g) if (g) n <= n + 1;
      else k <= k + 1;
      logic up = 0; always_ff @(posedge h or negedge h) up <= !up;
      ahead: assert property (@(negedge clk) n == k || n == 2'(k + 1));
      last: assert property (@(posedge h) n == 2'(k + 1) && up);
      done: cover property (@(posedge clk) k == 1); endmodule"""
    found, report = results(exe, source, 6, 0)
    check({key: status for key, (status, _) in found.items()} ==
          {"ahead": "BOUNDED_SAFE", "last": "BOUNDED_SAFE", "done": "COVERED"}, found)
    replay(sim, source, report, "done")
    # A reset that ends a pulse does nothing to a process that has the same reset.
    source = HEAD + CLEARED + """always_ff @(negedge g or posedge rst) if (rst) n <= 0;
      else n <= n + 1; one: cover property (@(posedge clk) n == 1); endmodule"""
    results(exe, source, 6, 0)
    # An enable without blocking also behind a clock that logic joins from two ones, as long as it
    # belongs to a single one.
    joined = ("module m(input logic a, b, en, x); logic l0, l1, e0, q = 0, e = 0, f = 1; wire g; "
              "always_ff @(negedge a) e <= en; always_ff @(negedge b) f <= !en; "
              "always_latch if (!g) l0 = en; {} wire h = g & e0; assign g = (a & e) | (b & f); "
              "always_ff @(posedge h) q <= x; k: cover property (@(posedge a) q); endmodule")
    for kind in ("=", "<="):
        line, _ = run(exe, joined.format(f"always_comb e0 {kind} l0;"), ["m", "4"])
        check(line == "COVERED" if kind == "=" else "expected blocking assignments to e0" in line,
              line)
    # An input that keeps its value selects one of two gates at the same clock.
    source = HEAD.replace("rst", "sel") + """logic e = 0, f = 0;
      always_ff @(negedge clk) begin e <= en; f <= x; end
      assign g = sel ? clk & e : clk & f;
      logic on = 0; always_ff @(posedge clk) on <= sel ? e : f;
      always_ff @(negedge g) n <= n + 1; always_ff @(negedge clk) if (on) k <= k + 1;
      same: assert property (@(posedge clk) n == k);
      left: cover property (@(posedge clk) sel && n == 2);
      right: cover property (@(posedge clk) !sel && n == 2); endmodule"""
    found, _ = results(exe, source, 6, 0, ["--stable", "sel"])
    check(found == {"same": ("BOUNDED_SAFE", None), "left": ("COVERED", 5),
                    "right": ("COVERED", 5)}, found)
    # For one value the clock stays high, and its gate never ends a pulse.
    source = HEAD.replace("rst", "sel") + """wire c = sel ? clk : 1'b1; always_latch if (!c) l = en;
      assign g = c & l; always_ff @(negedge g) n <= n + 1;
      stops: assert property (@(posedge clk) !sel |-> n == 0);
      runs: cover property (@(posedge clk) sel && n == 2); endmodule"""
    found, _ = results(exe, source, 6, 0, ["--stable", "sel"])
    check(found == {"stops": ("BOUNDED_SAFE", None), "runs": ("COVERED", 3)}, found)
    # Nothing uses the output of this gate, so what its cell has inside does not matter either.
    cell = """always_ff @(posedge clk) n <= n + 1; gate u(.ck(clk), .en, .out(g));
      one: cover property (@(posedge clk) n == 1); endmodule
      module gate(input logic ck, en, output logic out); logic held, on;
      always @(ck or en) if (!ck) held <= en;"""
    for copy in ("always @(held) on <= held;", "always_comb begin on = held; end",
                 "assign on = held;"):
        results(exe, f"{HEAD}{cell} {copy} assign out = ck & on; endmodule", 4, 0)
    # Different signals of one latch can have different kinds of assignments.
    results(exe, HEAD + """logic o; always_latch if (clk == 1'b0) begin l <= en; o = x; end
      assign g = clk & l; always_ff @(posedge g) begin n <= n + 1; k <= {o, l}; end
      one: cover property (@(posedge clk) n == 1 && k == 3); endmodule""", 4, 0)


def rejected(exe):
    def fails(body, message, *args):
        line, _ = run(exe, HEAD + body + " endmodule", args or ["m", "4"], 2)
        check(message in line, (body, message, line))

    use = "always_ff @(negedge g) n <= n + 1; k0: cover property (@(posedge clk) n);"
    edge = "a reset makes an edge between two samples"
    fails(CLEARED + use, edge + ", and not all processes at @(negedge g) have the same reset")
    fails(CLEARED + "always_ff @(posedge clk) n <= n + 1; two: cover property (@(negedge g) n == 2 "
          "##1 1);", edge + ": negedge g, in property two")
    # The enable has to hold until the pulse ends.
    fails("assign g = clk & en; " + use, "expected a latch that holds the enable of the gated")
    fails("logic e = 0; always_ff @(posedge clk) e <= en; assign g = clk & e; " + use,
          "expected a latch that holds the enable of the gated")
    fails(LATCH + "always_ff @(negedge g) n <= n + g; k0: cover property (@(posedge clk) n);",
          "unknown signal or clock used as data: g")
    fails(LATCH + "always_ff @(negedge g) n <= {l, l}; k0: cover property (@(posedge clk) n);",
          "expected reads of a latch only at the edges of its clock: l")
    fails(LATCH + use, "--antecedents requires a single clock with one edge and without a gate",
          "--antecedents", "m", "4")
    # A clock that stays high does not make up for the latch.
    fails("logic s = 0; always_ff @(posedge clk) s <= rst; wire c = x ? clk : 1'b1; "
          "assign g = c & en; " + use, "expected a latch that holds the enable of the gated",
          "--stable", "x", "m", "4")
    # Comparisons that do not leave a single level of the clock.
    for test in ("clk == en", "clk != 1'bx", "{clk, en} == 2'b00", "clk == 2"):
        fails(f"always_latch if ({test}) l = en; assign g = clk & l; " + use, "")
    # Only the default of such a case leaves nothing open.
    full = ("logic y, z; always_comb begin case (x) 1'b0: y = 1; 1'b1: y = en; default: ; endcase "
            "{} end k0: cover property (@(posedge clk) y && z);")
    for text, name in (
            (full.format("z = y;"), None), (full.format("if (en) z = y;"), "z"),
            (full.format("if (!en) begin end else z = 1;"), "z"),
            (full.format("case (en) 1'b0: z = 1; default: ; endcase"), "z"),
            (full.format("z = 1;").replace("1'b1: y = en;", "1'b1: if (en) y = 1;"), "y"),
            (full.format("").replace("default: ;", "default: z = 1;"), "z")):
        _, report = results(exe, HEAD + text + " endmodule", 4, 0)
        check([*report.get("incomplete", {})] == ([name] if name else []), (text, report))
    fails(full.format("z = z;"), "read before blocking assignment: z")
    # The default is still read, also if only it assigns a register or has a check.
    found, _ = results(exe, HEAD + """logic only; always_ff @(posedge clk) case (x)
      1'b0: n <= 1; 1'b1: n <= 2; default: begin only <= 1; never: assert (0); end endcase
      one: cover property (@(posedge clk) only && n == 2); endmodule""", 4, 0)
    check(found == {"never": ("BOUNDED_SAFE", None), "one": ("COVERED", 1)}, found)
    # A block that copies a clock gives no value.
    clock = "unknown signal or clock used as data: "
    count = "always_ff @(posedge clk) n <= n + 1; "
    for copies, name in (("always_comb g = clk;", "g"), ("always @* {g, l} <= {clk, x};", "l"),
                         ("always_comb g = clk; always_comb l = g;", "l"),
                         ("always_comb g = clk; always_comb g = x;", "g")):
        fails(f"{count}{copies} k0: cover property (@(posedge clk) {name});", clock + name)
    fails(count + "always_comb begin g = clk; l = x; end k0: cover property (@(posedge clk) l);",
          clock + "clk")
    # Blocks without blocking.
    own = "expected blocking assignments in a block that reads its own result: "
    comb = "logic [1:0] y; always_comb begin {} end k0: cover property (@(posedge clk) y);"
    fails(comb.format("y <= 0; y[0] <= y[1];"), own + "y")
    fails(comb.format("y <= 0; if (y[1]) y[0] <= x;"), own + "y")
    fails(comb.format("y = 0; y[0] <= x;"), "expected one kind of assignment to y")
    fails("task t; g = x; endtask " + comb.format("y <= 0; g <= en; t();"),
          "expected one kind of assignment to g")
    fails(comb.format("y <= #1 {x, x};").replace("always_comb", "always @*"),
          "expected a blocking assignment without delay")
    # They are late for the processes at a clock that a register makes.
    late = ("logic d = 0, r = 0, y, q; always_ff @(posedge clk) begin d <= !d; r <= {}; end "
            "always_comb y <= {}; always_ff @(posedge d) q <= y; "
            "k0: cover property (@(posedge clk) q);")
    fails(late.format("x", "r"), "a process at a clock from a register reads a signal that "
          "combinational logic assigns without blocking: y")
    fails(late.format("x", "r").replace("y, q", "q; logic [1:0] y; assign y[1] = x").replace(
        "always_comb y", "always_comb y[0]").replace("q <= y", "q <= y[0]"),
          "combinational logic assigns without blocking: y[0]")
    line, _ = run(exe, HEAD + late.format("x", "x") + " endmodule", ["m", "4"], 0)
    check(line == "COVERED", line)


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
    rejected(args.native)
    rng, counts = random.Random(args.seed), Counter()
    postponed(args.native, rng, args.count * 2, sim)
    complete = cases(args.native, rng, args.count * 2)
    print(f"{args.count * 2} groups of blocks without blocking, {complete} complete cases")
    seen = unknown_cases(args.native, rng, args.count, sim)
    print("With X:", ", ".join(f"{n} {name}" for name, n in sorted(seen.items())))
    for _ in range(args.count):
        counts += bounded(args.native, rng, sim, Ended, rng.choice([1, 1, 2]))
        counts += proved(args.native, rng, Ended, 1)
    print("Ends of pulses:", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
