# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Clocks that inputs select, such as a clock for a test mode.

The option --stable names inputs that keep one value for the whole run. For each value the
reference is the same design with constants in their place, in which every clock has only one
source and no multiplexer is left. Together these designs must give the results of the original
one, with bounded checks and with proofs.
"""
import argparse
import random
import re
from collections import Counter
from pathlib import Path

from random_diff import check
from several_clocks import facts, recorded, replay, results, run

LIMITS = ("a process at a clock behind several registers reads a register that another one resets",
          "the first value could make an edge at the start")


class Muxed:
    """A random design. Each clock has its text for the original and for every value."""

    def __init__(self, rng):
        self.rng = rng
        self.values = [{"s": s, "m": m} for s in range(2) for m in range(4)]
        self.wide = rng.random() < .5
        if not self.wide:
            self.values = self.values[::4]
        self.lines, self.plain = [], [[] for _ in self.values]
        self.both(f"logic q = 0, r = {rng.randrange(2)}; logic [1:0] t = {rng.randrange(4)};")
        # A clock with a gate behind it is only good for its rising edge.
        self.clocks = {"a": True, "b": True}
        # For which values it has edges at all.
        self.runs = {name: [True] * len(self.values) for name in self.clocks}
        for i in range(rng.randint(1, 4)):
            last = f"c{i - 1}"
            # A stopped clock often has more than one gate behind it.
            if i and False in self.runs[last] and rng.random() < .5:
                self.node(f"c{i}", rng.choice(("gate", "gate", "mux")), last)
            else:
                kinds = ("mux", "mux", "div", "gate", "not") if i else ("mux",)
                self.node(f"c{i}", rng.choice(kinds))
        self.body, self.checks = [], []
        self.fill()

    def select(self):
        """A condition on the inputs that select, and its value for each of them."""
        choices = [("s", lambda v: v["s"]), ("!s", lambda v: not v["s"])]
        if self.wide:
            k = self.rng.randrange(3)
            choices = [("m[0]", lambda v: v["m"] & 1), (f"m == {k}", lambda v: v["m"] == k),
                       ("(m[1] ^ s)", lambda v: v["m"] >> 1 != v["s"]), ("|m", lambda v: v["m"]),
                       (f"pick(m, 2'd{k})", lambda v: v["m"] > k),
                       ("(m[1] && !s)", lambda v: v["m"] > 1 and not v["s"]), *choices]
        text, value = self.rng.choice(choices)
        return text, [bool(value(v)) for v in self.values]

    def both(self, line):
        self.lines.append(line)
        for one in self.plain:
            one.append(line)

    def node(self, name, kind, one=None):
        rng = self.rng
        clean = [c for c, both in self.clocks.items() if both]
        one = one or rng.choice(list(self.clocks))
        if kind == "mux":
            others = [c for c in self.clocks if c != one]
            other = rng.choice(others)
            text, taken = self.select()
            form = rng.randrange(9)
            if form == 0 and one in clean:
                # The input selects the edge.
                self.lines.append(f"wire {name} = {one} ^ ({text});")
                sources, other = [f"!{one}" if on else one for on in taken], one
            elif form < 3:
                # A clock that some values stop. In the reference its gate never opens.
                self.lines.append(f"wire {name} = {one} & ({text});" if form == 1 else
                                  f"wire {name} = {one} | !({text});")
                sources = [one if on else "a & never" for on in taken]
                clean, other = [], None
            else:
                self.lines += {
                    7: [f"wire {name} = ({text} & {one}) | (~({text}) & {other});"],
                    3: [f"wire {name} = (!({text}) | {one}) & ({text} | {other});"],
                    4: [f"logic {name}_on; assign {name}_on = {text}; wire {name};",
                        f"mux u_{name}(.a({one}), .b({other}), .s({name}_on), .o({name}));"],
                    5: [f"wire [1:0] {name}_all = {{{one}, {other}}}; "
                        f"wire {name} = {name}_all[{text}];"],
                    6: [f"wire {name}; assign {name} = !({text} ? !{one} : !{other});"],
                }.get(form, [f"wire {name} = {text} ? {one} : {other};"])
                sources = [one if on else other for on in taken]
                clean = clean if other in clean else []
            for lines, source in zip(self.plain, sources):
                lines.append(f"wire {name} = {source};")
            self.runs[name] = [self.runs[one if on else other][i] if on or other else False
                               for i, on in enumerate(taken)]
        elif kind == "div":
            clock = rng.choice(["posedge", "negedge"] if one in clean else ["posedge"])
            self.both(f"logic {name} = 0; always_ff @({clock} {one}) {name} <= !{name};")
            self.runs[name] = self.runs[one]
            one, clean = name, [name]
        elif kind == "gate":
            self.both(f"logic {name}_on; always_latch if (!{one}) {name}_on = "
                      f"{rng.choice(['x', 'y', 'x | y', 'q', 'x & t[0]'])}; wire {name} = {one} & {name}_on;")
            clean = []
        else:
            one = rng.choice(clean)
            self.both(f"wire {name} = !{one};")
        self.clocks[name] = one in clean
        self.runs.setdefault(name, self.runs[one])

    def reset(self):
        """The wire r_n, for which the inputs can select a pin or registers."""
        text, taken = self.select()
        while "pick" in text or "^" in text:
            text, taken = self.select()
        for name in ("g", "h"):
            self.both(f"logic {name} = 1; always_ff {self.edge()} {name} <= {self.term(['x', 'y', name])};")
        # The reference needs a signal that could change, but never does.
        whole, on, off = self.rng.choice((
            (text, "one", "rst_n & !one"), (text, "one", "rst_n & !one"),
            (f"{text} ? rst_n : g", "rst_n", "g"), (f"{text} ? g : h", "g", "h"),
            (f"rst_n & ({text} | g)", "rst_n", "rst_n & g"),
            (f"!(({text}) & !rst_n | ~({text}) & !h)", "rst_n", "h")))
        self.lines.append(f"wire r_n = {whole};")
        for one, first in zip(self.plain, taken):
            if "one" in on:
                one.append("logic one = 1; always_ff @(posedge a) one <= 1;")
            one.append(f"wire r_n = {on if first else off};")

    def edge(self):
        clock = self.rng.choice(list(self.clocks))
        edge = self.rng.choice(["posedge", "negedge", "edge"])
        if edge == "edge" and self.rng.random() < .5:
            return f"@(posedge {clock} or negedge {clock})"
        return f"@({edge} {clock})"

    def term(self, names):
        rng = self.rng
        return f"{rng.choice(('', '!'))}{rng.choice(names)} {rng.choice('&|^')} " \
               f"{rng.choice(('', '!'))}{rng.choice(names)}"

    def fill(self):
        rng = self.rng
        states = ["q", "r", "t[0]", "t[1]"]
        names = ["x", "y", "s", *(("m[0]", "m[1]") if self.wide else ()), *states]
        pin = "rst_n" if rng.random() < .5 else "r_n"
        reset = "" if rng.random() < .5 else f" or negedge {pin}"
        if reset and pin == "r_n":
            self.reset()
        for i, target in enumerate(("q", "r", "t")):
            value = f"{{{self.term(names)}, {self.term(names)}}}" if target == "t" \
                else self.term(names)
            guard = f"if ({self.term(names)}) " if rng.random() < .5 else ""
            if reset and rng.random() < .6:
                guard = f"if (!{pin}) {target} <= 0; else {guard}"
                if any("wire r_n = rst_n & !one;" in one for one in self.plain):
                    # In the reference a register is active from the start, so it needs this.
                    for one in (self.lines, *self.plain):
                        one[0] = re.sub(rf"\b{target} = \d", f"{target} = 0", one[0])
                event = self.edge()[:-1] + reset + ")"
            else:
                event = self.edge()
            check_ = ""
            if rng.random() < .3 and "r_n" not in guard and "rst_n" not in guard:
                kind = rng.choice(("assert", "cover"))
                check_ = f"\n    i{i}: {kind} ({self.term(names)});\n "
            self.body.append(f"always_ff {event} begin {guard}{target} <= {value};{check_} end")
        for i in range(rng.randint(2, 4)):
            kind = rng.choice(("assert", "cover"))
            body = rng.choice((f"{self.term(names)} {'|=>' if kind == 'assert' else '##1'} "
                               f"{self.term(names)}", self.term(states),
                               f"$changed({rng.choice(states)}) {rng.choice('&|')} "
                               f"{rng.choice(names)}"))
            stop = f"disable iff (!{pin}) " if reset and rng.random() < .4 else ""
            self.checks.append(f"k{i}: {kind} property ({self.edge()} {stop}{body});")
        # An assumption about the mode leaves some of the values out.
        if rng.random() < .2:
            self.checks.append(f"only: assume property (@(posedge a) {rng.choice(('s', '!s', 'x'))});")

    def source(self, value=None, edges=()):
        """The original, or the design for one value. All have the same edges of the inputs."""
        lines = self.lines if value is None else self.plain[value]
        text = "\n  ".join([*lines, *self.body, *self.checks,
                            *(f"e{i}: cover property (@({edge}) 1'b1);"
                              for i, edge in enumerate(edges))])
        inside = ""
        if value is not None:
            inside = "logic never = 0; always_ff @(negedge a) never <= 0;\n  " \
                     f"wire s = 1'd{self.values[value]['s']}; " \
                     f"wire [1:0] m = 2'd{self.values[value]['m']};\n  "
            # A step of a proof must not start with 1 there, or the clock would have an edge.
            if own := [edge for edge in edges if edge.endswith(" a")]:
                text += f"\n  still: assume property (@({' or '.join(own)}) !never);"
        names = ("s", "m") if value is None else ("s_unused", "m_unused")
        return f"""module mux(input logic a, b, s, output logic o); assign o = s ? a : b; endmodule
module m(input logic a, b, x, y, rst_n, {names[0]}, input logic [1:0] {names[1]});
  function automatic logic pick(logic [1:0] v, k); return v > k; endfunction
  {inside}{text}
endmodule
"""


STABLE = ["--stable", "s", "--stable", "m"]


def edges_of(report):
    """Every edge of an input that counts in the design."""
    clocks = report.get("clocks") or [report.get("clock") or {"name": "clk", "edge": "posedge"}]
    return [f"{one['edge']} {one['name']}" for one in clocks]


def generated(rng, exe):
    """A design that the checker accepts, with all edges in its text, and its parts."""
    counts = Counter()
    while True:
        design = Muxed(rng)
        line, report = run(exe, design.source(), [*STABLE, "--details", "m", "2"])
        if report:
            found = [run(exe, design.source(i), ["--details", "m", "2"], None)
                     for i in range(len(design.values))]
            parts = [part for _, part in found]
            if not all(parts):
                # The parts have one more register for their reset, which can meet this limit.
                check(all(part or LIMITS[0] in line for line, part in found),
                      (design.source(), found))
                counts["rejected"] += 1
                continue
            edges = sorted({edge for one in [report, *parts] for edge in edges_of(one)})
            return design, design.source(None, edges), \
                [design.source(i, edges) for i in range(len(design.values))], counts
        never = [name for name, runs in design.runs.items() if not any(runs)]
        check(any(limit in line for limit in LIMITS) or
              any(f"as a clock: {name} (" in line for name in never), (design.source(), line))
        counts["rejected"] += 1


def joined(reports, key):
    """The results of all parts together. The first hit counts."""
    found = {}
    for report in reports:
        for goal in report[key]:
            old = found.setdefault(goal["id"], [])
            old.append((goal["status"], goal.get("sample")))
    result = {}
    for name, goals in found.items():
        hits = [goal for goal in goals if goal[1] is not None]
        states = {state for state, _ in goals}
        check(hits or len(states) == 1, (name, goals))
        result[name] = min(hits, key=lambda goal: goal[1]) if hits else goals[0]
    return result


def bounded(exe, rng, sim):
    design, source, parts, counts = generated(rng, exe)
    depth = str(rng.choice((4, 5, 6)))
    line, report = run(exe, source, [*STABLE, "--details", "m", depth])
    reports = [run(exe, part, ["m", depth])[1] for part in parts]
    check(report and all(reports), (source, line))
    legal = [one for one in reports if one["status"] != "INCONSISTENT"]
    if not legal:
        check(line == "INCONSISTENT", (source, line))
        return counts + Counter({"inconsistent": 1})
    # An assumption can end all paths for one value, but a hit before that still counts.
    before = [{"properties": [goal for goal in one["properties"] if "sample" in goal]}
              for one in reports if one["status"] == "INCONSISTENT"]
    wanted = joined([*legal, *before], "properties")
    found = joined([report], "properties")
    check(found == wanted, (source, depth, found, wanted))
    counts[line] += 1
    for goal in report["properties"]:
        counts["witnesses"] += "sample" in goal
        if "sample" in goal and not goal.get("balanced_clocks") and not any(
                "read" in key or key == "held" for one in goal.get("unknown_reads", []) for key in one):
            held, = {(row["s"], int(row["m"], 2)) for row in goal["trace"]}
            # The design for these values has the same hit.
            same, = [part for value, part in zip(design.values, reports)
                     if value["s"] == held[0] and (not design.wide or value["m"] == held[1])]
            check((goal["status"], goal["sample"]) in
                  [(one["status"], one.get("sample")) for one in same["properties"]
                   if one["id"] == goal["id"]], (source, goal))
            # The simulator has no property at a falling edge or at both edges, and no result for
            # a cover here.
            line, = [one for one in source.splitlines() if f"{goal['id']}: " in one]
            can = not re.search(r"negedge|\bedge ", line.split("property")[-1]) and \
                "cover (" not in line
            replay(sim if can else None, source, report, goal["id"])
            counts["replayed" if sim and can else "exported"] += 1
    return counts


def failed_before(reports):
    """The first failure for each value. An assumption can also end all paths after it."""
    checks = [report.get("checks") or report["targets"][0]["checks"] for _, report in reports]
    return [one["base"]["sample"] for one in checks if one.get("base", {}).get("status") == "SAT"]


def proved(exe, rng):
    design, source, parts, counts = generated(rng, exe)
    goals = [text.split(":")[0] for text in design.checks if ": assert" in text]
    if not goals:
        return counts
    goal = rng.choice(goals)
    k = str(rng.choice((1, 2, 3)))
    line, report = run(exe, source, [*STABLE, "--k-induct", goal, "m", k])
    lines = [run(exe, part, ["--k-induct", goal, "m", k]) for part in parts]
    kinds = {one for one, _ in lines}
    if kinds != {"INCONSISTENT"} and failed_before(lines):
        kinds.add("BASE_FAILED")
    for state in ("BASE_FAILED", "STEP_SAT", "ALL_UNSAT", "INCONSISTENT"):
        if state in kinds:
            break
    # A step of the reference can start with another value in the register that stands for a
    # fixed reset, so it can fail where the design itself has a proof.
    weaker = state == "STEP_SAT" and any(" one <= 1;" in part for part in parts)
    if line == "STEP_SAT" and state == "ALL_UNSAT":
        # A register that matters only for other values makes more states look different here.
        counts["open steps"] += 1
    else:
        check(line == state or (weaker and line == "ALL_UNSAT"), (source, goal, k, line, kinds))
    counts[line] += 1
    if line == "BASE_FAILED":
        check(report["checks"]["base"]["sample"] == min(failed_before(lines)), (source, goal, k))
    line, _ = run(exe, source, [*STABLE, "--find-invariant", goal, "m"])
    lines = [run(exe, part, ["--find-invariant", goal, "m"]) for part in parts]
    kinds = {one for one, _ in lines}
    if kinds != {"INCONSISTENT"} and failed_before(lines):
        kinds.add("FAILED")
    for state in ("FAILED", "INVARIANT_FOUND", "INCONSISTENT"):
        if state in kinds:
            break
    check(line == state, (source, goal, line, kinds))
    counts[line] += 1
    return counts


# Other clocks in place of "clk", which may not change any result. The inputs come first.
BEHIND = {
    "tied": ("logic kf_no, kf_ck", "wire kf_s = 1'b1; wire clk = kf_s ? kf_ck : kf_no;", []),
    "same": ("logic kf_s, kf_ck", "wire clk = (kf_ck & kf_s) | (~kf_s & kf_ck);", ["kf_s"]),
    "bits": ("logic [1:3] kf_s, input logic [1:0] kf_ck, input logic kf_unused",
             "wire clk = kf_ck[kf_s[2] & !kf_s[2]];", ["kf_s"]),
    "two": ("logic kf_s, kf_ck, kf_other", "wire clk = kf_s ? kf_ck : !(!kf_other);", ["kf_s"]),
}
OTHER_LIMITS = ("with several clocks an index with $past must lie in the declared range",
                "with several clocks only a concurrent property can use sampled functions")


def behind(source, kind):
    start = source.index("module m(")
    end = source.index(");", start)
    ports, logic, _ = BEHIND[kind]
    head, count = re.subn(r"input logic clk\b", f"input {ports}", source[start:end])
    return source[:start] + head + ");\n  " + logic + source[end + 2:] if count == 1 else None


def kept(exe, rng, source, options):
    """An input that never changes against an assumption that says so at every sample."""
    start = source.index("module m(")
    end = source.index(");", start)
    names = [re.findall(r"\w+", port)[-1] for port in
             source[start + 9:end].partition("output")[0].split(",") if port.strip()]
    names = [name for name in names if name not in ("clk", "input", "logic")]
    if not names or "--induct" in options:
        return None
    name, body = rng.choice(names), source[end:]
    stop = source.index("endmodule", end)
    edge = "negedge clk" if "@(negedge clk" in body else "posedge clk"
    same = f"\n  kf_same: assume property (@({edge}) 1 |=> $stable({name}));\n"
    found = [facts(report) if report else None for _, report in (
        run(exe, source, ["--stable", name, *options], None),
        run(exe, source[:stop] + same + source[stop:], options, None))]
    if re.search(rf"edge {name}\b|disable iff", body) and all(found):
        # Only the assumption leaves room for a pulse between two samples.
        held, assumed = ([p[2] if p[1] in ("FAILED", "COVERED") else 256 for p in goals]
                         for _, _, goals in found)
        check(all(a >= b for a, b in zip(held, assumed, strict=True)), (source, name, options, found))
    else:
        check(found[0] == found[1], (source, name, options, found))
    return "kept" if found[0] else None


def compared(args, rng):
    """Designs of other tests with a clock that an input selects."""
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        if "module m(" not in source:
            continue
        if kind := kept(args.native, rng, source, options):
            counts[kind] += 1
        if "negedge clk" in source:
            continue
        for kind, (_, _, held) in BEHIND.items():
            design = behind(source, kind)
            # With two clocks a step of k-induction counts the samples of both, and one of them
            # goes on after the assumptions have ended all paths of the other.
            if not design or (kind == "two" and ({"--k-induct", "--induct"} & {*options} or
                                                 wanted and wanted[0] == "INCONSISTENT")):
                continue
            used = [option for option in options if kind != "two" or option != "--antecedents"]
            line, report = run(args.native, design,
                               [*(arg for name in held for arg in ("--stable", name)), *used])
            if any(limit in line for limit in OTHER_LIMITS):
                check(kind == "two", (design, line))
                counts["limits"] += 1
                continue
            found = [*facts(report)] if report else None
            check(found == (wanted and [wanted[0], wanted[1], [*map(tuple, wanted[2])]]),
                  (design, used, wanted, found, line))
            counts["rejected" if code == 2 and not wanted else kind] += 1
    return counts


PORTS = "module m(input logic a, b, x, s, rst_n, input logic [1:0] m, output logic q);\n"


def directed(exe, sim):
    # Every way to write the same choice, in the order of the clocks for s = 0 and s = 1.
    both = [{"name": "a", "edge": "posedge"}, {"name": "b", "edge": "posedge"}]
    use = " always_ff @(posedge g) q <= x; k: cover property (@(posedge g) q ##1 !q); endmodule"
    cell = """module cell2(input logic i, j, k, output logic o); assign o = (i & k) | (j & ~k);
endmodule\n"""
    for text in ("wire g = s ? b : a;", "wire g = (s & b) | (~s & a);", "wire g = (s | a) & (!s | b);",
                 "wire g = ~(s ? !b : ~a);", "wire g = m[1] == m[0] ? a : b;",
                 "wire [1:0] all = {b, a}; wire g = all[s];", "wire g = m >= 2 ? a : b;",
                 "wire g = (a & {m} == 0) | (b & |m);",
                 "wire t = s ^ m[1]; wire n = !t; logic g; assign g = n ? a : b;",
                 "wire g = (s ? m[0] : m[1]) ? a : b;",
                 "wire w, n; cell2 u(.i(!b), .j(!a), .k(s), .o(w)); wire g = !w;",
                 "wire g = s ? b : m == 1 ? b : a;"):
        source = cell + PORTS + text + use
        line, report = run(exe, source, [*STABLE, "m", "4"], 0)
        check(report["clocks"] == both and report["stable"] == ["m", "s"], (text, line, report))
        goal, = report["properties"]
        check(goal["sample"] == 1 and len({row["s"] for row in goal["trace"]}) == 1, (text, goal))
        replay(sim, source, report, "k", ["q"])
    # The value that selects a clock is the one that everything else reads.
    for text in ("m == 1", "m == 2", "m[1] && !s", "m[0]", "!m[1] & s", "{s, m} == 3", "m > {1{s}}"):
        run(exe, PORTS + f"""wire g = {text} ? a : b; always_ff @(posedge g) q <= x;
          with_a: assert property (@(posedge a) ({text}) |=> q == $past(x));
          with_b: assert property (@(posedge b) !({text}) |=> q == $past(x)); endmodule""",
            [*STABLE, "m", "4"], 0)
    # A constant needs no option, also from a port, a parameter or the package of a design.
    for text in ("wire g = 1'b1 ? a : b;", "wire t = 1'b1, g = t ? a : b;",
                 "wire g; cell2 u(.i(a), .j(b), .k(1'b1), .o(g));",
                 "parameter P = 3; wire g = P > 2 ? a : b;",
                 "wire [1:0] all = {a, b}; localparam int K = 1; wire g = all[K];",
                 "wire t = m[0] | 1'b1; wire g = t ? a : b;", "wire g = a & 1'b1 | b & 1'b0;"):
        report = run(exe, cell + PORTS + text + use, ["--details", "m", "4"], 0)[1]
        check(report["clock"]["name"] == "a" and not {"clocks", "stable"} & {*report} and
              report["signals"]["b"]["kind"] == "input", (text, report))
    # The value never changes, but it can be any. This holds for data, resets and assumptions.
    source = PORTS + """logic r = 0; logic [1:0] n = 0; assign q = r;
      always_ff @(posedge a or negedge rst_n) if (!rst_n) r <= 0; else r <= x;
      always_ff @(posedge a) if (n != 3) n <= n + 1;
      keep: assert property (@(posedge a) 1 |=> $stable({s, m, rst_n}));
      zero: cover property (@(posedge a) m == 0 && !s);
      last: cover property (@(posedge a) m == 3 && s && r);
      swap: cover property (@(posedge a) s ##[1:3] !s);
      down: assert property (@(posedge a) r |-> rst_n);
      take: assert property (@(posedge a) rst_n |=> r == $past(x));
      off: assert property (@(posedge a) disable iff (!rst_n) n == 1 |=> rst_n && n == 2);
    endmodule"""
    options = ["--stable", "s", "--stable", "m", "--stable", "rst_n"]
    report = run(exe, source, [*options, "--details", "m", "5"], 4)[1]
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"keep": ("BOUNDED_SAFE", None), "zero": ("COVERED", 0), "last": ("COVERED", 1),
                    "swap": ("NOT_REACHED", None), "down": ("BOUNDED_SAFE", None),
                    "take": ("BOUNDED_SAFE", None),
                    "off": ("BOUNDED_SAFE", None)}, found)
    # A reset that never changes has no pulses, and the report calls all of them inputs.
    check(not any("reset_pulses" in p for p in report["properties"]) and
          all(report["signals"][name]["kind"] == "input" for name in ("s", "m", "rst_n")), report)
    replay(sim, source, report, "last")
    for goal in ("keep", "down", "take", "off"):
        run(exe, source, [*options, "--k-induct", goal, "m", "2"], 0)
        run(exe, source, [*options, "--find-invariant", goal, "m"], 0)
    # A candidate can read the input, because its value belongs to the state.
    line, report = run(exe, """module m(input logic clk, s, output logic q = 0);
      always_ff @(posedge clk) q <= s; k: assert property (@(posedge clk) q |-> s); endmodule""",
                       ["--stable", "s", "--induct", "k", "--invariant", "s || !q", "m"], 0)
    check(line == "ALL_UNSAT", (line, report))
    report = run(exe, source, [*options, "--antecedents", "m", "4"], 4)[1]
    check([p["antecedent"]["sample"] for p in report["properties"] if "antecedent" in p] ==
          [0, 1, 0, 1], report)
    found = results(exe, source, 5, 1)[0]
    check(found["keep"] == ("FAILED", 1) and found["swap"] == ("COVERED", 1), found)
    # Properties at one edge and at both edges of a selected clock. Each has its own samples.
    source = PORTS + """wire g = s ? a : b; logic up = 0, t = 0;
      always_ff @(edge g) begin t <= !t; if (g) up <= 1; else up <= 0; end
      two: assert property (@(edge g) 1 |=> t != $past(t));
      same: assert property (@(posedge g) 1 |=> t == $past(t));
      rise: assert property (@(posedge g) 1 |=> !up);
      fall: assert property (@(negedge g) 1 |=> up);
      runs: cover property (@(posedge g or negedge g) up ##1 !up ##1 up); endmodule"""
    report = run(exe, source, ["--stable", "s", "--details", "m", "6"], 0)[1]
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"two": ("BOUNDED_SAFE", None), "same": ("BOUNDED_SAFE", None),
                    "rise": ("BOUNDED_SAFE", None), "fall": ("BOUNDED_SAFE", None),
                    "runs": ("COVERED", 3)}, found)
    for goal in ("two", "same", "rise", "fall"):
        run(exe, source, ["--stable", "s", "--find-invariant", goal, "m"], 0)
    # A divided clock that a test mode replaces, with a counter in the domain of the result.
    source = """module m(input logic clk, test, output logic [1:0] n = 0);
      logic half = 0; always_ff @(posedge clk) half <= !half;
      wire g = test ? clk : half;
      always_ff @(posedge g) n <= n + 1;
      fast: cover property (@(posedge clk) n == 3);
      slow: cover property (@(posedge clk) n == 2 && !test);
      done: assert property (@(posedge clk) n == 1 && !test |=> n < 3);
    endmodule"""
    report = run(exe, source, ["--stable", "test", "--details", "m", "8"], 0)[1]
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"fast": ("COVERED", 3), "slow": ("COVERED", 3),
                    "done": ("BOUNDED_SAFE", None)}, found)
    for goal in ("fast", "slow"):
        replay(sim, source, report, goal)
    # What a process at a divided clock reads depends on the clock of the other process, which
    # the input selects. A path with old values needs a balanced clock tree.
    for fast, sides in (("s", "a : d"), ("!s", "d : a")):
        source = f"""module m(input logic a, s); logic d = 0; logic [2:0] n = 0, q = 0;
          always_ff @(posedge a) d <= !d;
          wire g = s ? {sides}; always_ff @(posedge g) n <= n + 1;
          always_ff @(posedge d) q <= n;
          fresh: assert property (@(posedge d) {fast} |=> q == 3'($past(n) + 1));
          old: assert property (@(posedge d) {fast} |=> q == $past(n));
          same: assert property (@(posedge d) !({fast}) |=> q == $past(n));
        endmodule"""
        found, report = results(exe, source, 7, 1, ["--stable", "s"])
        check(found == {"fresh": ("FAILED", 2), "old": ("FAILED", 2),
                        "same": ("BOUNDED_SAFE", None)}, (sides, found))
        check([p.get("balanced_clocks") for p in report["properties"]] == [True, None, None],
              (sides, report))
        replay(sim, source, report, "old")
        run(exe, source, ["--stable", "s", "--find-invariant", "same", "m"], 0)
    # A clock that stays at 1 for one value still goes through a gate, also with other enables.
    source = PORTS + """logic l; wire c = s ? a : 1'b1; always_latch if (!c) l = x;
      wire g = c & m[0] & l; always_ff @(posedge g) q <= !q;
      runs: cover property (@(posedge a) $changed(q));
      only: assert property (@(posedge a) $changed(q) |-> s && m[0]);
      gate: assert property (@(posedge a) s && m[0] && x |=> $changed(q));
    endmodule"""
    found = results(exe, source.replace("logic q)", "logic q = 0)"), 5, 0, STABLE)[0]
    check(found == {"runs": ("COVERED", 1), "only": ("BOUNDED_SAFE", None),
                    "gate": ("BOUNDED_SAFE", None)}, found)
    # The latch of a gate behind both can take the new value of a register while it closes.
    source = """module m(input logic a, s, x); logic d = 0, r = 0, n = 0, l;
      always_ff @(posedge a) begin d <= !d; r <= x; end
      wire c = s ? a : d; always_latch if (!c) l = r;
      wire g = c & l; always_ff @(posedge g) n <= !n;
      slow: cover property (@(posedge a) !s && n);
      fast: cover property (@(posedge a) s && n);
      both: cover property (@(posedge a) !s && !r && !n ##1 !r && n);
    endmodule"""
    found, report = results(exe, source, 6, 4, ["--stable", "s"])
    check(found == {"slow": ("COVERED", 1), "fast": ("COVERED", 2), "both": ("NOT_REACHED", None)},
          found)
    check([p.get("unknown_reads") for p in report["properties"]] ==
          [[{"read_after_change": "l", "sample": 0}], None, None], report)
    replay(sim, source, report, "fast")
    # A reset that is active from the start replaces the first value, but the sampled functions
    # still compare with the one from the declaration. Another process sees both edges.
    source = PORTS + """logic r = 1, u; logic [1:0] n = 2; assign q = r;
      always_ff @(posedge a or negedge rst_n) if (!rst_n) r <= 0; else r <= x;
      always_ff @(posedge b or negedge rst_n) if (!rst_n) u <= 0; else u <= x;
      always_ff @(negedge b) n <= n + 1;
      zero: cover property (@(posedge a) !r);
      open: cover property (@(posedge b) !rst_n && !u && n == 2);
      down: cover property (@(posedge a) $fell(r));
      on: cover property (@(posedge a) rst_n && r && s);
      off: assert property (@(posedge b) !rst_n |-> !u && !r);
    endmodule"""
    report = run(exe, source, [*options, "--details", "m", "4"], 0)[1]
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {**dict.fromkeys(("zero", "open", "down", "on"), ("COVERED", 0)),
                    "off": ("BOUNDED_SAFE", None)}, found)
    for goal in ("zero", "open", "down", "on"):
        replay(sim, source, report, goal, ["u"] if goal == "on" else [])
    # Terms that need both levels of such an input never hold, in the event and in the branch.
    for text in ("s ? s : !s", "(s | rst_n) & (!s | rst_n)", "s & !s | rst_n",
                 "(m[0] ? m[0] : !m[0]) & (rst_n | s)"):
        source = PORTS + f"""wire r_n = {text}; always_ff @(posedge a or negedge r_n)
            if (!({text})) q <= 0; else q <= x;
          low: assert property (@(posedge a) !r_n |-> !q);
          high: assert property (@(posedge a) r_n && s && m[0] ##1 r_n |-> q == $past(x));
        endmodule"""
        line, report = run(exe, source, [*STABLE, "m", "4"], None)
        if text == "s ? s : !s":
            check("an asynchronous reset must be able to change" in line, line)
            continue
        # Only an input that can change has pulses that the last assertion does not see.
        check([p["status"] for p in report["properties"]] ==
              ["BOUNDED_SAFE", "BOUNDED_SAFE" if "| s" in text else "FAILED"], (text, report))
    # Written with gates, the choice of a reset has a term with both levels of the input. Such a
    # term could act for a moment only if the input changed.
    source = PORTS + """logic g = 1, h = 1;
      always_ff @(posedge a) begin g <= x; h <= !x; end
      wire r_n = s & h | !s & g; always_ff @(posedge a or negedge r_n)
        if (!r_n) q <= 0; else q <= 1;
      low: assert property (@(posedge a) !(s ? h : g) |-> !q);
      high: cover property (@(posedge a) q && !s && !h);
    endmodule"""
    check(results(exe, source, 5, 0, STABLE)[0] ==
          {"low": ("BOUNDED_SAFE", None), "high": ("COVERED", 1)}, source)
    line, _ = run(exe, source, ["m", "4"], None)
    check("while an input changes: s" in line, line)
    # Both edges of a divided clock whose own clock the input selects, with a gate behind it.
    source = PORTS + """logic d = 0; wire c = s ? a : b; always_ff @(posedge c) d <= !d;
      logic [1:0] up = 0, down = 0, n = 0; assign q = up[0];
      always_ff @(posedge d) up <= up + 1;
      always_ff @(negedge d) down <= down + 1;
      logic l; always_latch if (!d) l = x; wire g = d & l; always_ff @(posedge g) n <= n + 1;
      turns: assert property (@(posedge c) up == 2'(down + d));
      fast: cover property (@(posedge a) s && n == 1 && d);
      slow: cover property (@(posedge b) !s && n == 1 && !d);
      stops: assert property (@(posedge a) !s && d |=> d);
    endmodule"""
    found, report = results(exe, source, 6, 1, STABLE)
    check(found == {"turns": ("BOUNDED_SAFE", None), "fast": ("COVERED", 1),
                    "slow": ("COVERED", 2), "stops": ("FAILED", 2)}, found)
    replay(sim, source, report, "fast")
    replay(sim, source, report, "slow")
    # A test mode takes the pin in place of the synchronizer, or switches a reset off.
    source = """module m(input logic clk, rst_n, test_n, test, d, output logic q = 0, p = 0);
      logic [1:0] sync = 0;
      always_ff @(posedge clk or negedge rst_n)
        if (!rst_n) sync <= 0; else sync <= {sync[0], 1'b1};
      wire r_n = test ? test_n : sync[1], off_n = rst_n | test;
      always_ff @(posedge clk or negedge r_n) if (!r_n) q <= 0; else q <= d;
      always_ff @(posedge clk or negedge off_n) if (!off_n) p <= 0; else p <= d;
      early: cover property (@(posedge clk) q && test);
      later: cover property (@(posedge clk) q && !test);
      clear: assert property (@(posedge clk) !r_n |-> !q);
      stays: assert property (@(posedge clk) !rst_n |-> !p);
      right: assert property (@(posedge clk) !rst_n && !test |-> !p);
    endmodule"""
    report = run(exe, source, ["--stable", "test", "--details", "m", "6"], 1)[1]
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"early": ("COVERED", 1), "later": ("COVERED", 3),
                    "clear": ("BOUNDED_SAFE", None), "stays": ("FAILED", 1),
                    "right": ("BOUNDED_SAFE", None)}, found)
    for goal in ("early", "later"):
        replay(sim, source, report, goal)
    for goal in ("clear", "right"):
        run(exe, source, ["--stable", "test", "--k-induct", goal, "m", "2"], 0)
        run(exe, source, ["--stable", "test", "--find-invariant", goal, "m"], 0)
    # Several processes, a memory and immediate checks at one clock with two sources.
    source = """module m(input logic a, b, s, we, input logic [1:0] at, d);
      wire g = s ? b : a; logic [1:0] mem [0:3] = '{default: 0}, seen = 0; logic was = 0;
      always_ff @(posedge g) begin if (we) mem[at] <= d; low: assert (seen != 3); end
      always_ff @(posedge g) begin seen <= mem[at]; was <= we; hit: cover (seen == 2 && was); end
      four: cover property (@(posedge b) seen == 1 && !s);
      five: cover property (@(posedge g) seen == 1 && s);
    endmodule"""
    report = run(exe, source, ["--stable", "s", "--details", "m", "6"], 1)[1]
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == {"low": ("FAILED", 2), "hit": ("COVERED", 2), "four": ("COVERED", 2),
                    "five": ("COVERED", 2)}, found)
    for goal in ("low", "four", "five"):
        replay(sim, source.replace("; low:", ";\n low:").replace("!= 3);", "!= 3);\n"), report, goal)
    # Checks in a process hold at the edges of every source, and each report names the first.
    source = PORTS + """wire g = s ? b : a; assign q = 0;
      always_ff @(posedge g) begin
        never: assert (!x);
        here: assert (!(x && s));
        there: assert (!(x && !s));
        both: cover (s && x);
      end
      with_b: cover property (@(posedge b) s ##1 !x);
    endmodule"""
    report = run(exe, source, ["--stable", "s", "--details", "m", "3"], 1)[1]
    found = {p["id"]: (p["status"], p["sample"], p["trace"][0]["s"], p["trace"][0]["a"],
                       p["trace"][0]["b"]) for p in report["properties"]}
    check(found["here"][:3] == ("FAILED", 0, 1) and found["here"][4] and
          found["there"][:4] == ("FAILED", 0, 0, 1) and found["both"][:3] == ("COVERED", 0, 1) and
          found["never"][:2] == ("FAILED", 0), found)
    for goal in ("never", "here", "there"):
        replay(sim, source, report, goal)
    # An input that inverts a clock selects between its edges.
    for text, first in (("a ^ s", 0), ("s ^ a", 0), ("a ~^ s", 1), ("a == s", 1), ("s != a", 0),
                        ("s ? a : !a", 1), ("!(a ^ s)", 1)):
        source = PORTS + f"""wire g = {text}; logic r = 0; assign q = r;
          always_ff @(posedge g) r <= 1;
          rise: cover property (@(posedge a) !r ##1 r && s == {first});
          fall: cover property (@(posedge a) s != {first} && r);
          late: assert property (@(posedge a) s == {first} |=> r);
        endmodule"""
        report = run(exe, source, ["--stable", "s", "--details", "m", "5"], 0)[1]
        found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
        check(found == {"rise": ("COVERED", 2), "fall": ("COVERED", 1),
                        "late": ("BOUNDED_SAFE", None)}, (text, found))
        for goal in ("rise", "fall"):
            replay(sim, source, report, goal)
    # The input can also hold the clock at 1. The simulator then starts with an edge at time 0.
    source = PORTS + """wire g = s | a; logic r = 0, p = 0; assign q = p;
      always_ff @(posedge g) r <= !r;
      always_ff @(posedge b) p <= x;
      still: cover property (@(posedge b) s && !r && p);
      moves: cover property (@(posedge b) !s && r);
      holds: assert property (@(posedge a) s |=> !r);
      fails: assert property (@(posedge b) s |-> r);
    endmodule"""
    found, report = results(exe, source, 4, 1, ["--stable", "s"])
    check(found == {"still": ("COVERED", 1), "moves": ("COVERED", 1),
                    "holds": ("BOUNDED_SAFE", None), "fails": ("FAILED", 0)}, found)
    for goal in ("still", "moves", "fails"):
        replay(sim, source, report, goal)
    # A held clock never has an edge. The other one still has.
    report = run(exe, PORTS + "wire g = s ? a : b;" + use,
                 ["--stable", "s", "--stable", "a", "--details", "m", "4"], 0)[1]
    check(report["clock"]["name"] == "b" and all(
        row["s"] == 0 for row in report["properties"][0]["trace"]), report)
    # Structures and interfaces, whole or through a modport.
    for head, held in (("typedef struct packed {logic t; logic [2:0] u;} c_t; "
                        "module m(input logic a, b, x, input c_t c, output logic q); "
                        "wire g = c.t ? a : b;", "c"),
                       ("typedef enum logic [1:0] {A, B, C} c_t; "
                        "module m(input logic a, b, x, input c_t c, output logic q); "
                        "wire g = c == B ? a : b;", "c"),
                       ("interface pins; logic t; modport use_(input t); endinterface "
                        "module m(input logic a, b, x, pins.use_ c, output logic q); "
                        "wire g = c.t ? a : b;", "c.t")):
        report = run(exe, head + use, ["--stable", held, "--details", "m", "4"], 0)[1]
        check(report["clocks"] == both and report["stable"] == [held], report)
        replay(sim, head + use, report, "k", ["q"])


def rejected(exe):
    use = " always_ff @(posedge g) q <= x; k: cover property (@(posedge g) q); endmodule"

    def fails(body, message, *held, ports=PORTS, use=use):
        line, report = run(exe, ports + body + use,
                           [*(arg for name in held for arg in ("--stable", name)), "m", "4"], 2)
        check(not report and message in line, (body, message, line))
    clock = "expected an input of the top module as a clock: g"
    def needs(*names):
        return clock + "; --stable can hold what selects it: " + ", ".join(names) + " (design.sv:2:"
    # Something that can change selects the clock, which could make an edge of its own.
    fails("wire g = s ? a : b;", needs("s"))
    fails("wire g = s ? a : b;", needs("s"), "m")
    fails("wire g = s & x ? a : b;", needs("x"), "s")
    fails("logic r; always_ff @(posedge a) r <= s; wire g = r ? a : b;", needs("r"), "s")
    fails("logic r; always_latch if (!a) r = s; wire g = r ? a : b;", needs("r"), "s")
    fails("wire g = s ^ m[1] ? a : b;", needs("m"), "s")
    fails("wire g = a ^ x;", clock + "; --stable can hold signals that select it (", "s")
    fails("logic r, z; always_ff @(posedge a) r <= s; always_ff @(posedge b) z <= x; "
          "wire g = b ^ r;", needs("r"))
    fails("logic g; always_comb g = s ? a : b;", clock + " (design.sv:2:", "s")
    fails("wire g = s & !s & a;", clock + " (design.sv:2:", "s")
    fails("wire g = m > 1 ? a : 1'bx;", clock, "s")
    # This clock stays at 1 for both values, so the gate behind it never opens.
    fails("logic l; wire c = a | s | !s; always_latch if (!c) l = x; wire g = c & l;", clock, "s")
    fails("logic l; always_latch if (!a) l = x; wire g = s & l;", clock, "s")
    # The latch of a gate has to follow the same clock.
    latch = "expected a latch that holds the enable of the gated clock g (design.sv:2:"
    fails("wire c = s ? a : b; logic l; always_latch if (!a) l = x; wire g = c & l;", latch, "s")
    fails("wire g = a & (s | x);", latch, "s")
    # The same if the input holds the clock at 1, so that only the enable is left.
    fails("wire c = s ? 1'b1 : a; logic l; always_latch if (!a) l = x; wire g = c & l;", latch, "s")
    fails("wire c = s | a; wire g = c & x;", latch, "s")
    gate = "wire c = s | a; logic l; always_latch if (!c) l = x; wire g = c & l;"
    run(exe, PORTS + gate + use, ["--stable", "s", "m", "4"], 0)
    # The same behind another gate, where the level of a stopped clock is not known.
    gate = gate.replace("g =", "d =") + " logic n; always_latch if "
    for closed, enable, message in (
            ("!a", "n", latch), ("!d", "n & rst_n", latch), ("!d", "x", latch),
            ("d", "n", "expected a latch that is open until the edge of a clock")):
        fails(f"{gate}({closed}) n = m[0]; wire g = d & {enable};", message, "s")
    third = " wire e = d & n; logic o; always_latch if (!e) o = m[1]; wire g = e & o;"
    for closed, last in (("!d", " wire g = d & n;"), ("!c", " wire g = d & n;"), ("!d", third)):
        text = f"{PORTS}{gate}({closed}) n = m[0];{last}"
        run(exe, text + use, ["--stable", "s", "m", "4"], 0)
        # For one value it never has an edge. For the other one a pulse can end at sample 0.
        found = results(exe, text + """ logic r = 0; always_ff @(negedge g) r <= 1;
          with_s: cover property (@(posedge b) r && s);
          without: cover property (@(posedge b) r && !s); endmodule""", 5, 4,
                        ["--stable", "s"])[0]
        check(found == {"with_s": ("NOT_REACHED", None), "without": ("COVERED", 1)}, found)
    late = "expected reads of a latch only at the edges of its clock: l"
    wire = "wire g = s ? a : b; logic l; always_latch if (!a) l = x; logic r; "
    fails(wire + "always_ff @(posedge g) r <= l;", late, "s")
    fails(wire + "always_ff @(posedge g) if (l) r <= x;", late, "s")
    fails(wire + "c: cover property (@(posedge g) l);", late, "s")
    fails(wire + "always_ff @(posedge g) c: assert (l);", late, "s")
    fails(wire + "logic o; always_latch if (!g) o = l; always_ff @(posedge g) r <= o;", late, "s")
    # A reset that clears a divider makes an edge between two samples, also in one mode only.
    edge = "a reset makes an edge between two samples"
    for sides in ("a : d", "d : a"):
        wire = "logic d = 1, r = 0; always_ff @(posedge a or negedge rst_n) if (!rst_n) d <= 0; " \
               f"else d <= !d; wire g = s ? {sides}; "
        other = " k: cover property (@(posedge a) r); endmodule"
        fails(wire + "j: cover property (@(negedge g) x);", edge + ": negedge ", "s", use=other)
        fails(wire + "always_ff @(negedge g) r <= x;", edge + ", and not all processes at ", "s",
              use=other)
        fails(wire + "always_ff @(negedge g or posedge x) if (x) r <= 0; else r <= 1;",
              edge + ", and not all processes at ", "s", use=other)
        # A divider that has no clock itself in the mode that takes it still has its reset.
        stop = wire.replace("posedge a or", "posedge c or").replace("logic d", "wire c = a & " + (
            "s" if sides[0] == "a" else "!s") + "; logic d")
        fails(stop + "always_ff @(negedge g) r <= x;", edge + ", and not all processes at ", "s",
              use=other)
        # The same reset has already given the register its value.
        run(exe, PORTS + wire + "always_ff @(negedge g or negedge rst_n) if (!rst_n) r <= 0; "
            "else r <= x;" + other, ["--stable", "s", "m", "4"], 0)
    # The same for its first value, and nothing else has an edge.
    wire = "wire c = a & s; logic d = 0; always_ff @(posedge c) d <= !d; wire g = s ? a : d; "
    fails(wire + "logic r; always_ff @(negedge g) r <= x;",
          "the first value could make an edge at the start: negedge ", "s")
    fails("wire c = a & s & !s; logic g = 0; always_ff @(posedge c) g <= !g;",
          clock[:-1] + "c (", "s")
    # Names that the option cannot hold.
    name = "--stable expects a signal of the design, not "
    for held in ("zz", "m[0]", "m.s"):
        fails("wire g = a;", name + held, held)
    for held in ("a", "g"):
        fails("wire g = a;", "--stable cannot hold the clock " + held, held)
    fails("wire g = a;", "invalid or repeated signal for --stable", "s", "s")
    fails("wire g = a;", "invalid or repeated signal for --stable", "")
    fails("wire g = a;", "--stable cannot hold an unpacked array: v", "v",
          ports=PORTS.replace("x,", "x, input logic v[2], input logic", 1))
    # Limits.
    many = "module m(input logic [31:0] a, input logic x, input logic [8:0] s, output logic q);\n"
    fails("wire g = ^s ? a[0] : a[1];", "at most 8 bits of the signals of --stable can select "
          "clocks", "s", ports=many)
    fails("wire g = a[s[4:0]];", "the signals of --stable select between more than 16 clock trees",
          "s", ports=many)
    line = run(exe, PORTS + "wire g = s ? a : b;" + use, ["--stable", "s", "--induct", "k", "m"],
               2)[0]
    check("induction requires a single clock with one edge and without a gate" in line, line)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    rng = random.Random(args.seed)
    directed(args.native, sim)
    rejected(args.native)
    counts = sum((bounded(args.native, rng, sim) for _ in range(args.count)), Counter())
    counts += sum((proved(args.native, rng) for _ in range(args.count)), Counter())
    check(counts["open steps"] <= 1 + args.count // 20, counts)
    print("Clocks that inputs select:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))
    args.count = max(args.count // 24, 1)
    counts = compared(args, rng)
    print("Same results with a selected clock:",
          ", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
