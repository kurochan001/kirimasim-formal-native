# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Signals inside the design that --stable holds at one value.

The simulator has "force" for this: whatever drives the signal has no influence, and everything
finds the value that it is held at. In random designs a signal is written and read at any place.
The reference writes another signal at these places and reads an input, which --stable holds as
well. All results must be the same. In designs of other tests some of the inputs become signals
that something inside drives, also those that select a clock. For the latter the checker has to
name these signals by itself. With --sim the simulator replays the witnesses with "force".
"""
import argparse
import json
import random
import re
from collections import Counter
from pathlib import Path

import clock_muxes
import disable
from random_diff import check
from several_clocks import facts, for_simulator, recorded, run
from top_interfaces import HEAD, ports_of

SELECTS = re.compile(r"; --stable can hold what selects it: (.*?) \(")


def held(names):
    return [f"--stable={name}" for name in names]


def is_clean(report, names, source):
    """The report has the signals and nothing of what drives them."""
    check(report["stable"] == sorted(names) and "!driver" not in json.dumps(report),
          (source, names, report))
    ports = re.search(r"module m\((.*?)\);", source, re.S)[1]
    ports = re.sub(r"\boutput\b.*?(?=\binput\b|$)", "", ports, flags=re.S)
    for name in names if "signals" in report else ():
        kind = "input" if re.search(rf"\b{re.escape(name)}\b", ports) else "fixed"
        check(report["signals"][name]["kind"] == kind, (source, name, report["signals"]))


def replayed(sim, source, report, goals, registers=()):
    """Replay a witness that needs no open value. The simulator does not have every form."""
    goals = [goal for goal in goals if not goal.get("balanced_clocks") and
             not any("read" in key or key in ("held", "before_start")
                     for one in goal.get("unknown_reads", []) for key in one)]
    for goal in goals[:1] if sim else ():
        try:
            disable.replay(sim, for_simulator(source), report, goal["id"], registers)
        except RuntimeError as error:
            check("(not implemented yet)" in str(error) or
                  "the simulator cannot hold" in str(error) or
                  "outside a declared range" in str(error), str(error))
            return Counter({"not replayed": 1})
        return Counter({"replayed": 1})
    return Counter()


class Written:
    """A random design in which something drives the signal k and something reads it.

    "W" stands for a place that writes it and "R" for one that reads it."""

    def __init__(self, rng):
        self.rng = rng
        self.lines = []
        self.has_start = False
        self.modules = ""
        drive = rng.choice([self.clocked, self.clocked, self.clocked, self.block, self.block,
                            self.assign, self.mixed, self.latch, self.child, self.task,
                            self.nothing, self.pieces])
        drive()
        self.use()

    def term(self, write=False):
        """Three bits."""
        rng = self.rng
        one = rng.choice(["R", "R", "d", "q", "p", "~R", "{x, R[2:1]}", "{R[0], d[1:0]}", "3'd5",
                          "{3{R[1]}}", "3'(R + d)", "(x ? R : d)", "f(R)", "f(d)"])
        return f"({one} {rng.choice('&|^+-')} {self.term()})" if rng.random() < .4 else one

    def bit(self):
        rng = self.rng
        return rng.choice(["x", "!x", "R[0]", "R[2]", "^R", f"R == {rng.randrange(8)}", "|q",
                           f"{self.term()} < 3'd{rng.randrange(1, 8)}", "R[d[1:0]]", "d[R[1:0]]"])

    def write(self, op, depth=0):
        """A statement that writes the signal, with = or <=."""
        rng = self.rng
        forms = [f"W {op} {self.term()};", f"W[{rng.randrange(3)}] {op} {self.bit()};",
                 f"W[2:1] {op} 2'({self.term()});", f"W[R[1:0]] {op} {self.bit()};",
                 f"W[d[0] +: 2] {op} 2'({self.term()});",
                 f"for (int i = 0; i < 3; i++) W[i] {op} R[2 - i] ^ d[i];",
                 f"{{W[0], W[2]}} {op} 2'({self.term()});"]
        if op == "=":
            forms += [f"W += {self.term()};", "W++;", f"W[1:0] ^= 2'({self.term()});"] * 2
        if depth < 2:
            inner = " ".join(self.write(op, depth + 1) for _ in range(rng.randint(1, 2)))
            forms += [f"if ({self.bit()}) begin {inner} end",
                      f"case (R) 3'd1, 3'd4: begin {inner} end default: W {op} d; endcase"]
        return rng.choice(forms)

    def writes(self, op):
        return " ".join(self.write(op) for _ in range(self.rng.randint(1, 3)))

    def declare(self, start=""):
        self.lines.append(f"logic [2:0] W{start};")

    def clocked(self):
        rng = self.rng
        kind = rng.randrange(5)
        if kind == 0:
            # Sampled functions find this value before the first sample.
            self.has_start = True
            self.declare(f" = {rng.randrange(8)}")
        else:
            self.declare()
        if kind == 1:
            self.lines.append(f"initial W = {rng.randrange(8)};")
            self.lines.append(f"always @(posedge clk) begin {self.writes('<=')} end")
        elif kind < 4:
            self.lines.append(f"always_ff @(posedge clk or posedge rst) if (rst) W <= "
                              f"{rng.randrange(8)}; else begin {self.writes('<=')} end")
        else:
            self.lines.append(f"always_ff @(posedge clk) begin {self.writes('<=')} end")

    def block(self):
        self.declare()
        self.lines.append(f"always_comb begin W = {self.term()}; {self.writes('=')} "
                          f"y = {self.term()}; end")

    def assign(self):
        self.lines.append(self.rng.choice([
            f"wire [2:0] W = {self.term()};", f"wire [2:0] W; assign W = {self.term()};",
            f"logic [2:0] W; assign W[2] = {self.bit()}; assign W[1:0] = 2'({self.term()});"]))

    def mixed(self):
        self.declare()
        self.lines += [f"assign W[1] = {self.bit()};",
                       f"always_ff @(posedge clk) begin W[0] <= {self.bit()}; "
                       f"if ({self.bit()}) W[2] <= {self.bit()}; end"]

    def latch(self):
        self.declare()
        self.lines.append(self.rng.choice([
            f"always_latch if ({self.bit()}) W = {self.term()};",
            f"always_comb if ({self.bit()}) W = {self.term()};",
            f"always_latch if (!clk) W = {self.term()};"]))

    def child(self):
        self.modules = ("module sub(input logic clk, input logic [2:0] a, output logic [2:0] o); "
                        + self.rng.choice(["assign o = ~a;", "always_ff @(posedge clk) o <= a;"])
                        + " endmodule\n")
        self.lines.append(f"{self.rng.choice(['wire', 'logic'])} [2:0] W; "
                          f"sub u(.clk, .a({self.term()}), .o(W));")

    def task(self):
        self.declare()
        self.lines += ["task automatic t(input logic [2:0] v, output logic [2:0] o); "
                       "o = v + 1; endtask",
                       f"always_comb begin t({self.term()}, W); y = {self.term()}; end"]

    def nothing(self):
        self.declare()

    def pieces(self):
        """One assignment also has a part that something else reads."""
        self.declare()
        self.lines.append(f"always_ff @(posedge clk) {{p[0], W, p[2:1]}} <= {{{self.term()}, "
                          f"{self.term()}}};")

    def use(self):
        rng = self.rng
        text = "".join(self.lines)
        if "{p[0]" not in text:
            self.lines.append(f"always_ff @(posedge clk) p <= {self.term()};")
        if " y = " not in text:
            self.lines.append(f"assign y = {self.term()};")
        form = rng.randrange(4)
        event = ["posedge clk", "posedge clk or posedge rst", "posedge clk or posedge R[1]",
                 "posedge clk"][form]
        reset = ["", "if (rst) q <= 0; else ", "if (R[1]) q <= 1; else ", ""][form]
        self.lines.append(f"always_ff @({event}) {reset}if ({self.bit()}) q <= {self.term()}; "
                          f"else q[{'R[1:0]' if form == 3 else '1'}] <= {self.bit()};")
        if rng.random() < .3:
            self.lines += ["logic [2:0] mem [8]; always_ff @(posedge clk) mem[R] <= d;",
                           "k9: cover property (@(posedge clk) mem[d] == R && d != R);"]
        for i in range(rng.randint(2, 4)):
            stop = rng.choice(["", "", "", "disable iff (R[0]) ", "disable iff (rst) "])
            now = [self.bit(), f"q == {self.term()}", f"y != R + {rng.randrange(8)}",
                   f"p != {rng.randrange(8)}"]
            if not self.has_start:
                now += ["$past(R) == q", "$changed(R)", "$stable(R)", "$rose(R[1])"]
            left, right = rng.choice(now), rng.choice(now)
            kind = rng.choice(["assert", "cover", "assert", "cover", "assume"]) if i > 1 else \
                ["assert", "cover"][i]
            join = " ##1 " if kind == "cover" else rng.choice([" |=> ", " |-> ", " |-> ##2 "])
            self.lines.append(f"k{i}: {kind} property (@(posedge clk) {stop}{left}{join}{right});")
        if rng.random() < .3:
            self.lines.append(f"always_ff @(posedge clk)\n    i: assert (y != {self.term()} || x);")

    def source(self, write, read):
        ports = "input logic clk, rst, x, input logic [2:0] d"
        if read != write:
            ports += f", input logic [2:0] {read}"
        body = "\n  ".join(["logic [2:0] q, p, y;", "function automatic logic [2:0] "
                            "f(input logic [2:0] v); return {v[0], v[2:1]}; endfunction",
                            *self.lines])
        if read != write:
            # These read the value that they change.
            place = r"\bW((?:\[[^]]*\])?)"
            body = re.sub(rf"{place} (\+|\^)= ([^;]*);", r"W\1 = R\1 \2 (\3);", body)
            body = re.sub(rf"{place}\+\+;", r"W\1 = R\1 + 1;", body)
        body = re.sub(r"\bR\b", read, re.sub(r"\bW\b", write, body))
        return f"{self.modules}module m({ports}, output logic [2:0] o);\n  {body}\n" \
               "  assign o = q;\nendmodule\n"


def written(args, rng):
    design = Written(rng)
    source, other = design.source("k", "k"), design.source("w", "k")
    checks = re.findall(r"(k\d): assert", source)
    options = rng.choice([["--details"], ["--details"], ["--details", "--antecedents"],
                          ["--k-induct", checks[0]], ["--find-invariant", checks[0]]])
    tail = ["m", str(rng.randint(3, 6))] if options[0] == "--details" else \
        ["m", str(rng.randint(1, 3))] if options[0] == "--k-induct" else ["m"]
    line, report = run(args.native, source, [*held("k"), *options, *tail])
    wanted, reference = run(args.native, other, [*held("k"), *options, *tail])
    if not reference or not report:
        # Both have the same reason, but in another place.
        reason = [re.sub(r" \(design.sv:.*", "", one).replace("w", "k") for one in (line, wanted)]
        check(not report and not reference and reason[0] == reason[1], (source, line, wanted))
        return Counter({"rejected": 1})
    check(line == wanted and facts(report) == facts(reference), (source, options, line, wanted))
    is_clean(report, ["k"], source)
    counts = Counter({options[0][2:]: 1, line: 1})
    if "properties" not in report or options[0] != "--details":
        return counts
    known = {name: meta["kind"] for name, meta in reference["signals"].items()
             if not re.fullmatch(r"w(\[.*\])?", name)}
    known["k"] = "fixed"
    # The register of the child no longer shares its value with the signal in the parent.
    own = {name: meta["kind"] for name, meta in report["signals"].items() if name != "u.o"}
    check(known == own, (source, known, own))
    goals = [p for p in report["properties"] if "trace" in p]
    for goal in goals:
        check(len({row["k"] for row in goal["trace"]}) == 1, (source, goal))
    # The simulator has no drivers of two kinds for one variable and no other writer for a memory.
    if "assign k[1] =" not in source and "mem" not in source:
        rng.shuffle(goals)
        counts += replayed(args.sim, source, report, goals,
                           [name for name, meta in report["signals"].items()
                            if meta["kind"] == "state"])
    return counts


class Inside:
    """A design in which something inside drives some of the inputs."""

    def __init__(self, rng, source, only=(), edges=("posedge clk",)):
        self.text, self.names = None, {}
        head = HEAD.search(source)
        ports = head and ports_of(head[1])
        if not ports:
            return
        clocks = {edge.split()[-1] for edge in edges}
        kept, chosen, lines, modules = [], [], [], []
        for direction, kind, name, array in ports:
            free = direction == "input" and not array and name not in clocks
            if free and (name in only if only else rng.random() < .5):
                chosen.append((" ".join(re.sub(r"\b(wire|reg|logic)\b", "", kind).split()), name))
            else:
                kept.append((" ".join((direction, kind, name, array)).strip(), name,
                             free and re.sub(r"\b(wire|logic)\b", "", kind).strip() == ""))
        data = [name for _, name, single in kept if single]
        for i, (kind, name) in enumerate(chosen):
            kind = kind if kind.startswith("bit") else f"logic {kind}".strip()
            value = rng.choice([f"~{name}", f"{name} + 1'b1", *data, *data])
            when = rng.choice(data or ["1'b1"])
            edge = rng.choice(edges)
            forms = [f"{kind} {name}; always_ff @({edge}) {name} <= {value};",
                     f"{kind} {name}; always_ff @({edge}) if ({when}) {name} <= {value};",
                     f"{kind} {name}; always_comb begin {name} = {value}; if ({when}) "
                     f"{name} = ~{name}; end", f"{kind} {name}; assign {name} = {value};",
                     f"{kind} {name}; always_latch if ({when}) {name} = {value};",
                     f"{kind} {name};"]
            if when in data:
                forms.append(f"{kind} {name}; always_ff @({edge} or posedge {when}) if ({when}) "
                             f"{name} <= 0; else {name} <= {value};")
            path, form = name, rng.randrange(len(forms) + 3)
            if form < len(forms):
                lines.append(forms[form])
            else:
                form -= len(forms)
                inner = rng.choice([f"always_ff @({edge.split()[0]} c) o <= ~o;",
                                    "assign o = {$bits(o){i}};"])
                modules.append(f"module kf_{i}(input logic c, i, output {kind} o); {inner} "
                               "endmodule")
                call = f"kf_{i} kf_u{i}(.c({edge.split()[1]}), .i({when}), .o("
                if form == 0:
                    lines.append(f"{kind} {name}; {call}{name}));")
                else:
                    # The signal is an output that connects to something or to nothing.
                    path = f"kf_u{i}.o"
                    other = f"kf_o{i}" if form == 1 else ""
                    lines.append((f"{kind} {other}; " if other else "") + f"{call}{other})); "
                                 f"wire {kind} {name} = {path};")
            self.names[path] = name
        if not chosen:
            return
        self.text = "\n".join([*modules, source[:head.start()]]) + "module m(" + \
            ", ".join(one for one, _, _ in kept) + ");\n  " + "\n  ".join(lines) + \
            source[head.end():]


def compared(args, rng):
    counts = Counter()
    for source, options, _, _ in recorded(args, rng):
        edges = [f"{edge} clk" for edge in ("posedge", "negedge") if f"{edge} clk" in source]
        # The predicate of --induct names the inputs.
        if len(edges) != 1 or "--induct" in options:
            continue
        design = Inside(rng, source, edges=edges)
        if not design.text:
            continue
        wanted, reference = run(args.native, source, [*held(design.names.values()), *options])
        line, report = run(args.native, design.text, [*held(design.names), *options])
        if not reference:
            check(not report, (source, design.text, wanted, line))
            counts["rejected"] += 1
            continue
        check(report and facts(report) == facts(reference),
              (design.text, options, wanted, line, report and facts(report), facts(reference)))
        is_clean(report, design.names, design.text)
        counts["same"] += 1
        counts["signals"] += len(design.names)
    return counts


def selected(args, rng):
    """The checker names what selects a clock, and with that every result is the same."""
    muxed, source, _, counts = clock_muxes.generated(rng, args.native)
    edges = re.findall(r"e\d+: cover property \(@\((\w+ \w+)\)", source)
    design = Inside(rng, source, ("s", "m"), edges)
    paths = {name: path for path, name in design.names.items()}
    names = [paths["s"], paths["m"]]
    depth = str(rng.choice((3, 4, 5)))
    wanted = run(args.native, source, [*clock_muxes.STABLE, "--details", "m", depth])
    line, report = run(args.native, design.text, [*held(names), "--details", "m", depth])
    check(line == wanted[0] and facts(report) == facts(wanted[1]),
          (design.text, line, facts(wanted[1])))
    is_clean(report, names, design.text)
    counts["same"] += 1
    goals = [goal for goal in report["properties"] if "trace" in goal]
    text = {name: next(one for one in source.splitlines() if f"{name}: " in one)
            for name in (goal["id"] for goal in goals)}
    goals = [goal for goal in goals if not re.search(
        r"negedge|\bedge |cover \(", text[goal["id"]].split("property")[-1])]
    rng.shuffle(goals)
    counts += replayed(args.sim, design.text, report, goals,
                       [name for name, meta in report["signals"].items()
                        if name.startswith("kf_") and meta["kind"] == "state"])

    # Now without telling the checker what to hold.
    given = []
    while True:
        line, report = run(args.native, design.text, [*held(given), "--details", "m", depth])
        found = SELECTS.search(line)
        if report or not found:
            break
        found = found[1].split(", ")
        check(not {*found} & {*given}, (design.text, given, line))
        given += found
    if report:
        counts["found alone"] += 1
        is_clean(report, given, design.text) if given else None
    else:
        # Such a signal can also be one that only --stable makes possible, such as a reset from a
        # block or a value that depends on itself.
        counts["not found"] += 1
        check(line.startswith("invalid or unsupported: "), (design.text, line))
    return counts


START = """module m(input logic clk, half, x, y, more, input logic [1:0] d, output logic [1:0] q);
  logic s; always_ff @(posedge clk) s <= x;
  logic [1:0] c = 2; always_ff @(posedge half) c <= d;
"""
NO_CLOCK = "expected an input of the top module as a clock: g"
NO_LATCH = "expected a latch that holds the enable of the gated clock g"
SELECTIONS = (
    # What makes the clock g, and what the checker asks for until it accepts the design.
    ("wire g = s ? clk : half;", "s"),
    ("wire g = clk ^ s;", "s"),
    ("wire g = s ? clk : !clk;", "s"),
    ("wire g = c == 2 ? clk : half;", "c"),
    ("wire [1:0] both = {half, clk}; wire g = both[!s];", "s"),
    ("wire h = s ? clk : half; wire g = !h;", "s"),
    ("wire h = s ? clk : half; wire g = c[0] ? h : clk;", "c, s"),
    ("wire g = s ? 1'b0 : c[0] ? clk : half;", "c, s"),
    ("logic l; always_latch if (!clk) l = s; wire g = l ? clk : half;", "l"),
    ("logic [7:0] w; always_ff @(posedge clk) w <= {8{x}}; wire g = ^w ? clk : half;", "w"),
    ("wire t; assign t = s | c[1]; wire g = t ? clk : half;", "t"),
    ("struct packed {logic e; logic [1:0] f;} t; always_ff @(posedge clk) t <= {3{x}};"
     " wire g = t.f[1] ? clk : half;", "t"),
    # Inputs of the top that alone decide the selection.
    ("wire g = x ? clk : half;", "x"),
    ("wire t = x & y; wire g = t ? clk : half;", "x, y"),
    ("wire g = (x & s) ? clk : half;", "s, x"),
    ("wire g = x ? (y ? clk : half) : (s ? clk : half);", "s, x, y"),
    # A clock from a register is one of the sources, and enables that follow the selected clock.
    ("logic h = 0; always_ff @(posedge clk) h <= !h; wire g = s ? clk : h;", "s"),
    ("wire h = s ? clk : half; logic k, l; always_ff @(negedge clk) k <= x; "
     "always_ff @(negedge half) l <= x; wire g = h & (s ? k : l);", "s"),
    # Both halves of this one could be clocks.
    ("wire g = (s | clk) & (!s | half);", "s"),
    ("wire h = s | clk; wire i = !s | half; wire g = h & i;", "s"),
    ("logic t; always @* if (x) t = y; wire g = (t | clk) & (!t | half);", "t"),
    # Too many inputs decide this one, so the message has the signal itself.
    ("wire t = x ^ y ^ d[0] ^ more; wire g = t ? clk : half;", "t"),
    # The checker cannot say what to hold.
    ("logic a [2]; always_ff @(posedge clk) a[0] <= x; wire g = a[0] ? clk : half;", None),
    ("logic g; always_comb case (c) 0: g = clk; 1: g = half; default: g = 0; endcase", ""),
)

CHILD = """module k(input logic clk, x, output logic [1:0] q);
  always_ff @(posedge clk) q <= q + 2'(x);
  p: assert property (@(posedge clk) ##1 $stable(q));
endmodule
in the top:
logic [1:0] n; k u(clk, x, n);
b: assert property (@(posedge clk) ##1 $stable(n));"""
FORMS = (
    # The body of the module, what --stable holds, samples of the covers and assertions.
    ("wire one = 1; wire h = clk & one; logic r; always_ff @(posedge h) r <= x;\n"
     "a: assert property (@(posedge clk) one);\n"
     "b: assert property (@(posedge h) one);\n"
     "e: cover property (@(posedge clk) !one ##1 $changed(r));\n"
     "f: cover property (@(posedge clk) one ##1 one ##1 $changed(r));",
     ["one"], {"a": 0, "b": None, "e": None, "f": 2}),
    # Before the first edge a sampled function reads the value from the declaration.
    ("e: cover property (@(posedge half) $changed(c));\n"
     "f: cover property (@(posedge half) $changed(c) ##1 $changed(c));\n"
     "a: assert property (@(posedge half) $stable(c) || c != 2);\n"
     "b: assert property (@(posedge half) $past(c) == 2);\n",
     ["c"], {"e": 0, "f": None, "a": None, "b": 1}),
    # A block finds the held value also after it has assigned the signal.
    ("logic [1:0] n, v; always_comb begin n = d; v = d + n; end always_ff @(posedge clk) q <= v;\n"
     "a: assert property (@(posedge clk) v == 2'(d + n));\n"
     "b: assert property (@(posedge clk) v == 2'(d + d));",
     ["n"], {"a": None, "b": 0}),
    ("logic [1:0] n = 0; always_ff @(posedge clk) begin n <= n + 1; q <= n; end\n"
     "a: assert property (@(posedge clk) 1 |=> q == n);\n"
     "e: cover property (@(posedge clk) ##1 q == 3);", ["n"], {"a": None, "e": 1}),
    # A signal without a driver, one that registers and wires share, an output.
    ("logic [1:0] n; always_ff @(posedge clk) q <= n;\n"
     "a: assert property (@(posedge clk) 1 |=> q == n);", ["n"], {"a": None}),
    ("logic [1:0] n; assign n[0] = x; always_ff @(posedge clk) n[1] <= y;\n"
     "e: cover property (@(posedge clk) n[0] != x);\n"
     "a: assert property (@(posedge clk) $stable(n) || $past(n) !== n);", ["n"], {"e": 0}),
    ("always_ff @(posedge clk) q <= d;\n"
     "a: assert property (@(posedge clk) 1 |=> q == $past(q));\n"
     "b: assert property (@(posedge clk) 1 |=> q == $past(d));", ["q"], {"a": None, "b": 1}),
    # A proof names single bits as the source does.
    ("logic [1:0][1:0] n; always_ff @(posedge clk) n <= {d, d};\n"
     "logic r = 0, t = 0; always_ff @(posedge clk) begin r <= n[1][0]; t <= r; end\n"
     "a: assert property (@(posedge clk) !t || n[1][0]);", ["n"], {"a": None}),
    # A reset that never changes has no pulse.
    ("logic r; always_ff @(posedge clk) r <= x;\n"
     "logic [1:0] n = 0; always_ff @(posedge clk or posedge r) if (r) n <= 0; else n <= n + 1;\n"
     "a: assert property (@(posedge clk) r ##1 1 |-> n == 0);\n"
     "b: assert property (@(posedge clk) !r |=> n == 2'($past(n) + 1));", ["r"],
     {"a": None, "b": None}),
    # An output of a child and the signal at it can differ if one of them is held.
    (CHILD, ["n"], {"u.p": 1, "b": None}),
    (CHILD, ["u.q"], {"u.p": None, "b": None}),
    ("interface i; logic v; logic [1:0] n; modport t(input v, output n); endinterface\n"
     "module k(input logic clk, i.t o); always_ff @(posedge clk) o.n <= {o.v, o.v}; endmodule\n"
     "in the top:\ni o(); assign o.v = x; k u(clk, o);\n"
     "a: assert property (@(posedge clk) ##1 $stable(o.n));\n"
     "b: assert property (@(posedge clk) o.v == x);", ["o.n"], {"a": None, "b": None}),
    # The interface at a port of the top has registers of its own.
    ("interface i(input logic clk); logic v, w; always_ff @(posedge clk) w <= v;\n"
     "modport t(input clk, v, w); endinterface\n"
     "module m(i.t p); a: assert property (@(posedge p.clk) ##1 $stable(p.w));\n"
     "b: assert property (@(posedge p.clk) ##1 $stable(p.v)); endmodule", ["p.w"],
     {"a": None, "b": 1}),
    # A held signal starts no block after the beginning, so an event list need not have it.
    ("logic [1:0] n, v; always_ff @(posedge clk) n <= d; always @(d) v = d ^ n;\n"
     "a: assert property (@(posedge clk) v == (d ^ n));\n"
     "b: assert property (@(posedge clk) ##1 $stable(v));", ["n"], {"a": None, "b": 1}),
    ("logic [1:0] n, v; always_ff @(posedge clk) n <= n + 1; always @* v = n;\n"
     "a: assert property (@(posedge clk) v == n);", ["n"], {"a": None}),
    ("logic [1:0] n, v, w = 1; always_ff @(posedge clk) begin n <= n + 1; w <= d; end\n"
     "always @* v = n ^ w; a: assert property (@(posedge clk) v == (n ^ w));", ["n"],
     {"a": None}),
    # Without the option nothing could read this one, because a clock drives it.
    ("wire n = clk; always_ff @(posedge clk) q <= {n, !n};\n"
     "a: assert property (@(posedge clk) ##1 q[1] == n);\n"
     "b: assert property (@(posedge clk) ##1 q == 1);", ["n"], {"a": None, "b": 1}),
    ("logic n; always_latch if (clk) n = x; wire p = n; always_comb q = {p, !p};\n"
     "a: assert property (@(posedge clk) q[1] == n);\n"
     "b: assert property (@(posedge clk) q == 1);", ["n"], {"a": None, "b": 0}),
    # Nothing about what drives a held signal is left in the report or in the way: paths without
    # a value, bits without a driver, a first value from a C function, bits of both kinds.
    ("logic n; always_comb if (x) n = d[0];\n"
     "a: assert property (@(posedge clk) ##1 $stable(n));", ["n"], {"a": None}),
    ("logic [1:0] n; assign n[0] = x; always_ff @(posedge clk) q <= n;\n"
     "a: assert property (@(posedge clk) ##2 $stable(q));\n"
     "b: assert property (@(posedge clk) !n[1]);", ["n"], {"a": None, "b": 0}),
    ('import "DPI-C" function int f();\n'
     "int n = f(); always_ff @(posedge clk) n <= n + 1; always_ff @(posedge clk) q <= n[1:0];\n"
     "a: assert property (@(posedge clk) ##2 $stable(q));", ["n"], {"a": None}),
    ("logic [1:0] n; always_ff @(posedge clk) n[0] <= x; assign n[1] = d[0];\n"
     "a: assert property (@(posedge clk) ##1 $stable(n));\n"
     "b: assert property (@(posedge clk) n == 2);", ["n"], {"a": None, "b": 0}),
    ("logic n; always @(x or y) n = x & y;\n"
     "a: assert property (@(posedge clk) disable iff (n & y) ##1 !y);", ["n"], {"a": 1}),
    # What drives a held signal has no influence, so a cycle through it is none.
    ("logic [1:0] n, v; assign n = v + 1; assign v = n ^ d;\n"
     "a: assert property (@(posedge clk) (v ^ n) == d);", ["n"], {"a": None}),
)

SHARED = "--stable cannot hold a net that can be Z or has several drivers: "
PADS = """module k(input logic x, inout wire p, output logic z); assign z = !p; endmodule
module l(input logic x, inout wire p); assign p = x; endmodule
in the top:
wire b, z; k u(x, b, z); l v(x, b);"""
REJECTED = (
    # A message names the signal and not what drives it.
    ("logic n; assign n = x; assign n = y;", ["n"], "multiple combinational drivers for n ("),
    ("logic n; always_ff @(posedge clk) n <= x; always_ff @(posedge half) n <= y;", ["n"],
     "multiple drivers for n ("),
    ("", ["none"], "--stable expects a signal of the design, not none"),
    ("", ["c[0]"], "--stable expects a signal of the design, not c[0]"),
    ("", ["clk"], "--stable cannot hold the clock clk"),
    ("wire g = clk; always_ff @(posedge g) q <= d;", ["g"], "--stable cannot hold the clock g"),
    ("logic a [2]; always_ff @(posedge clk) a[0] <= x;", ["a"],
     "--stable cannot hold an unpacked array: a"),
    ("wire b; assign b = x ? y : 1'bz; assign b = x ? 1'bz : y;", ["b"], SHARED + "b"),
    ("wire b; assign b = x ? y : 1'bz;", ["b"], SHARED + "b"),
    # The value from the declaration can be the same, and then nothing starts the block.
    ("logic [1:0] n = 1, v; always_ff @(posedge clk) n <= n + 1; always @* v = n;\n"
     "a: assert property (@(posedge clk) v == n);", ["n"],
     "expected always_comb for a block that nothing starts at time 0"),
    ("module m(input logic clk, x, inout wire b); assign b = x;\n"
     "a: assert property (@(posedge clk) b == x); endmodule", ["b"], SHARED + "b"),
    (PADS, ["b"], SHARED + "b"),
    (PADS, ["u.p"], SHARED + "u.p"),
    (PADS, ["v.p"], SHARED + "v.p"),
    ("logic n; always_ff @(posedge clk) q <= {2{n}};", ["n", "--free=n"],
     "--stable gives a signal without a driver any value as well, so leave out --free n"),
    ("logic [8:0] n; always_ff @(posedge clk) n <= {9{x}}; wire g = ^n ? clk : half;"
     " always_ff @(posedge g) q <= d;", ["n"],
     "at most 8 bits of the signals of --stable can select clocks"),
    ("wire g = clk & s; always_ff @(posedge g) q <= d;", [],
     "expected a latch that holds the enable of the gated clock"),
)


def lines_of(body):
    if "module m(" in body:
        return body + "\n"
    before, _, body = body.rpartition("in the top:\n")
    return before + START + "\n".join("  " + line for line in body.splitlines()) + "\nendmodule\n"


def directed(args):
    """Messages, reports and forms that the random designs do not have."""
    for body, wanted in SELECTIONS:
        source = lines_of(body + "\nalways_ff @(posedge g) q <= d;\n"
                          "e: cover property (@(posedge clk) q == 1 && $past(q) == 2);")
        line, _ = run(args.native, source, ["--details", "m", "6"])
        ending = ("; --stable can hold signals that select it" if wanted is None else
                  "; --stable can hold what selects it: " + wanted if wanted else "")
        check(line.startswith(tuple(f"invalid or unsupported: {reason}{ending} ("
                                    for reason in (NO_CLOCK, NO_LATCH))), (body, line))
        if wanted:
            names = wanted.split(", ")
            line, report = run(args.native, source, [*held(names), "--details", "m", "6"])
            check(line == "COVERED", (body, line))
            is_clean(report, names, source)

    counts = Counter()
    for body, names, wanted in FORMS:
        source = lines_of(body)
        line, report = run(args.native, source, [*held(names), "--details", "m", "5"])
        check(report, (source, line))
        is_clean(report, names, source)
        goals = {goal["id"]: goal for goal in report["properties"]}
        for name, sample in wanted.items():
            check(goals[name].get("sample") == sample, (source, name, goals[name]))
            if sample is not None:
                counts += replayed(args.sim, source, report, [goals[name]],
                                   [n for n, meta in report["signals"].items()
                                    if meta["kind"] == "state"])
        # The proofs agree with the bounded checks.
        for name in (name for name in wanted if name in "ab"):
            line, report = run(args.native, source, [*held(names), "--find-invariant", name, "m"])
            check(line == ("INVARIANT_FOUND" if wanted[name] is None else "FAILED"),
                  (source, name, line))
            check("[1:0][1:0] n;" not in source or "n[1][0]" in json.dumps(report["invariant"]),
                  report)

    for body, names, wanted in REJECTED:
        options = [name if name.startswith("--") else f"--stable={name}" for name in names]
        line, _ = run(args.native, lines_of(body), [*options, "--details", "m", "4"])
        check(line.startswith(f"invalid or unsupported: {wanted}"), (body, line))
    print(f"Fixed signals: {len(SELECTIONS)} selections, {len(FORMS)} forms and {len(REJECTED)}"
          " rejections as expected",
          "".join(f", {n} {what}" for what, n in sorted(counts.items())), sep="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    args.sim = args.sim.resolve(strict=True) if args.sim else None
    rng = random.Random(args.seed)
    directed(args)
    for name, one, count in (("written", written, args.count),
                             ("selecting a clock", selected, args.count // 6)):
        counts = sum((one(args, rng) for _ in range(count)), Counter())
        print(f"Fixed signals, {name}:",
              ", ".join(f"{n} {what}" for what, n in sorted(counts.items())))
    args.count = max(args.count // 60, 1)
    counts = compared(args, rng)
    print("Fixed signals in place of inputs:",
          ", ".join(f"{n} {what}" for what, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
