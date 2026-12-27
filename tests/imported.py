# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""C functions that a design calls through DPI. Their results can be anything.

A second version of each random design has free inputs in place of the results, so both must give
the same verdicts and samples, also in proofs. An evaluator that shares no code with the checker
follows each witness with the results that the report has, and any others where it has none. With
--sim it also follows runs of the simulator with C functions that return random numbers, in which
every property must match as often as the evaluator says."""
import argparse
import itertools
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from combinational import test
from random_diff import check
from x_literals import HEAD, INPUTS, STATES, Design, Node, run

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from native_calls import compile_library  # noqa: E402
from native_wave import check_wave  # noqa: E402
from replay import Clock, bench  # noqa: E402

TYPES = dict(bit="unsigned char", byte="signed char", shortint="short", int="int",
             longint="long long")
SAMPLES = 60


class Calls(Design):
    """The designs of x_literals.py with calls in place of the X literals. The last argument of
    each function tells apart the calls of one evaluation."""
    # Whether properties use === where no register starts with an X.
    exact = True

    def __init__(self, rng):
        # For each function its name in C, type and width, and the bits of u for each call.
        self.functions, self.sites = [], {}
        self.clocking, self.starts, self.simulates = False, {}, True
        super().__init__(rng)

    def source(self, twin):
        source = super().source(twin)
        if twin or not self.exact or self.first is None or "r" not in self.starts:
            return source
        # These mean the same as == and != here.
        return re.sub(r"(?<= )([=!]=)(?= )", r"\1=", source)

    def imported(self, width, calls=1, output=False, start=False):
        rng, k = self.rng, len(self.functions)
        kind = rng.choice(["byte", "shortint", "int", "longint"] + ["bit"] * 3 * (width == 1))
        link = rng.choice([f"get{k}", f"c_name_{k}"])
        rename = f"{link} = " if link != f"get{k}" or rng.randrange(2) else ""
        head = (f'  import "DPI-C" {rename}function {"void" if output else kind} '
                f"get{k}(input int unsigned x, input int n"
                f"{f', output bit [{width - 1}:0] v' if output else ''});")
        self.functions.append((link, None if output else kind, width))
        first = self.free
        if not start:
            self.free += width * calls
            for n in range(calls):
                self.sites[k, n] = first + n * width, width, self.clocking
        if rng.randrange(2):
            self.package.append(head)
            return f"pk::get{k}", first
        self.constants.append(head)
        return f"get{k}", first

    def reads(self):
        """A block that reads no signal would call the function only once."""
        return self.rng.choice(list(self.widths))

    def literal(self, width, place=None):
        name, first = self.imported(width)
        # A cast to another width keeps the sign, but a concatenation has none.
        return Node(width, f"{{{width}'({name}({self.reads()}, 0))}}",
                    f"u[{first + width - 1}:{first}]", lambda env: env["u"] >> first)

    def block(self):
        """The default of a case is the result itself or an output of the function."""
        if self.rng.randrange(2):
            return super().block()
        items = {i: self.expr(3, 1) for i in self.rng.sample(range(4), self.rng.randint(1, 3))}
        name, first = self.imported(3, output=True)

        def lines(key, other):
            rows = "".join(f"      2'd{i}: y = {getattr(e, key)};\n" for i, e in items.items())
            return (f"  always_comb begin\n    case (s)\n{rows}      default: {other};\n"
                    "    endcase\n  end")
        text = lines("text", f"{name}({self.reads()}, 0, y)")
        self.add("y", 3, text, lines("twin", f"y = u[{first + 2}:{first}]"), lambda env: env.update(
            y=items[env["s"]].value(env) if env["s"] in items else env["u"] >> first & 7))

    def function(self):
        """Each call of the function around it has its own results."""
        rng = self.rng
        known, when = rng.randrange(8), rng.randrange(4)
        (one, low), (two, high) = self.imported(2, 2), self.imported(3, 2)
        text = ("  function automatic logic [2:0] f(logic [1:0] v, int n);\n"
                f"    if (v == 2'd{when}) return 3'd{known};\n"
                f"    if (v[1]) return {{1'b1, 2'({one}(v, n))}};\n    return 3'({two}(v, n));\n"
                "  endfunction\n  assign f1 = {f(s, 0), f({d[0], a}, 1)};")
        twin = ("  function automatic logic [2:0] f(logic [1:0] v, logic [1:0] o, logic [2:0] t);\n"
                f"    if (v == 2'd{when}) return 3'd{known};\n"
                "    return v[1] ? {1'b1, o} : t;\n  endfunction\n"
                f"  assign f1 = {{f(s, u[{low} +: 2], u[{high} +: 3]), "
                f"f({{d[0], a}}, u[{low + 2} +: 2], u[{high + 3} +: 3])}};")

        def call(v, u, n):
            return known if v == when else 4 | u >> low + 2 * n & 3 if v & 2 else \
                u >> high + 3 * n & 7
        self.add("f1", 6, text, twin, lambda env: env.update(
            f1=call(env["s"], env["u"], 0) << 3 |
            call((env["d"] & 1) << 1 | env["a"], env["u"], 1)))

    def loop(self):
        name, start = self.imported(1, 3)
        text = "  always_comb for (int i = 0; i < 3; i++) l[i] = d[i] ? {} : (a ^ (i == 1));"
        self.add("l", 3, text.format(f"1'({name}(d, i))"), text.format(f"u[{start} + i]"),
                 lambda env: env.update(l=sum(
                     (env["u"] >> start + i & 1 if env["d"] >> i & 1 else env["a"] ^ (i == 1)) << i
                     for i in range(3))))

    def clocked(self):
        self.clocking = True
        super().clocked()
        self.clocking = False
        (text, twin), (process, other) = self.declared.pop(), self.lines.pop()
        lines = []
        for name, width in STATES.items():
            if name == "q" and self.first != "x" or name == "r" and self.rng.randrange(2):
                continue
            output = self.rng.randrange(3) == 0
            function, _ = self.imported(width, output=output, start=True)
            self.starts[name] = len(self.functions) - 1
            if not output and self.rng.randrange(6) == 0:
                # The simulator does not read these in properties yet.
                self.simulates = False
                text = re.sub(rf"\b{name}\b( = 'x)?;", f"{name} = {width}'({function}(0, 0));",
                              text)
            else:
                lines.append(f"  initial {function}(0, 0, {name});" if output else
                             f"  initial {name} = {width}'({function}(0, 0));")
        self.declared.append((text.replace(" = 'x", ""), twin))
        self.lines.append(("\n".join([*lines, process.replace("always_ff", "always")]), other))

    def around(self, t, trace, reads, rng):
        """The values at one sample for each way in which the results can belong to the calls.
        Two calls of a function that need the same result have one entry."""
        row = {name: int(trace[t][name], 2) if isinstance(trace[t][name], str) else trace[t][name]
               for name in (*INPUTS, *STATES, "rst")}
        found = {}
        for read in reads:
            if read["sample"] == t:
                found.setdefault(read["function"], []).append(int(read["value"], 2))
        calls = Counter(k for k, _ in self.sites)
        places = [(first, width, [None] * (calls[k] > 1) + found[self.functions[k][0]])
                  for (k, _), (first, width, _) in self.sites.items()
                  if self.functions[k][0] in found]
        for way in itertools.product(*(values for _, _, values in places)):
            env = {**row, "u": rng.getrandbits(max(self.free, 1))}
            for (first, width, _), value in zip(places, way):
                if value is not None:
                    mask = (1 << width) - 1
                    env["u"] = env["u"] & ~(mask << first) | (value & mask) << first
            for step in self.steps:
                step(env)
            yield env

    def follows(self, trace, hit, rng, reads=()):
        """Whether the trace and its end agree with these results, whatever the others are."""
        samples = [list(self.around(t, trace, reads, rng)) for t in range(len(trace))]
        for now, after in itertools.pairwise(samples):
            now[:] = [env for env in now if self.next(env) == {n: after[0][n] for n in STATES}]
        # A goal looks at the last two samples only.
        return all(samples) and any(hit(run) for run in itertools.product(*samples[-2:]))

    def code(self, seed, starts):
        """C functions with random results, which write each of them to a file."""
        lines = ["#include <stdio.h>", "static FILE *results;",
                 f"static unsigned long long state = {seed}ull;",
                 "static void note(const char *text, int k, int n, unsigned long long value) {",
                 '    if (!results) results = fopen("results.log", "w");',
                 '    fprintf(results, "%s %d %d %llu\\n", text, k, n, value);',
                 "    fflush(results);", "}",
                 "static unsigned long long draw(int k, int n) {",
                 "    state ^= state << 13; state ^= state >> 7; state ^= state << 17;",
                 '    note("call", k, n, state >> 20);', "    return state >> 20;", "}",
                 'void kf_sample(int now) { note("edge", now, 0, 0); }']
        fixed = {k: starts[name] for name, k in self.starts.items()}
        for k, (link, kind, width) in enumerate(self.functions):
            value = f"{fixed[k]}ull" if k in fixed else f"draw({k}, n)"
            head = f"{TYPES.get(kind, 'void')} {link}(unsigned x, int n"
            if kind:
                mask = " & 1" if kind == "bit" else ""
                lines.append(f"{head}) {{ return ({TYPES[kind]})({value}{mask}); }}")
            else:
                lines.append(f"{head}, unsigned *v) {{ *v = {value} & {(1 << width) - 1}; }}")
        return "\n".join(lines) + "\n"


def simulated(sim, design, source, signals, tmp, rng):
    """Whatever the simulator does with random results is a path of the model."""
    folder = Path(tmp) / "random"
    folder.mkdir()
    starts = {name: rng.randrange(1 << width) for name, width in STATES.items()}
    if isinstance(design.first, int):
        starts["q"] = design.first
    rows = [{**{name: rng.randrange(1 << width) for name, width in INPUTS.items()},
             "rst": int(rng.randrange(6) == 0)} for _ in range(SAMPLES)]

    def shown(row):
        return {name: row[name] if meta["width"] == 1 else f"{row[name]:0{meta['width']}b}"
                for name, meta in signals.items()}
    (folder / "design.sv").write_text(source)
    (folder / "imported.c").write_text(design.code(rng.getrandbits(62) | 1, starts))
    deposits = [name for name in STATES if name in signals and name not in design.starts]
    (folder / "stimulus.sv").write_text(bench(
        "m", signals, [shown({**row, **starts}) for row in rows], deposits, calls=True))
    r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=kf_tb",
                        "-Wno-unconnected-output-port", "--wave=run.vcd",
                        "--coverage=coverage.json", "design.sv", "stimulus.sv",
                        *compile_library(folder)], cwd=folder, capture_output=True, text=True,
                       timeout=60)
    check(r.returncode in (0, 1) and (folder / "run.vcd").exists(), (source, r))
    # A result counts for a sample if a process calls the function at its edge. Logic calls it
    # before, and keeps the last result until a signal changes that it reads.
    log = (folder / "results.log").read_text().split("\n")
    calls, edge = {}, -1
    for line in log[:-1]:
        text, k, n, value = line.split()
        if text == "edge":
            check(int(k) == edge + 1, log)
            edge += 1
            continue
        site = int(k), int(n)
        clocked = design.sites[site][2]
        if clocked:
            calls.setdefault((edge, site), int(value))
        else:
            calls[edge + 1, site] = int(value)
    env, history, found = dict(starts), [], Counter()
    goals = {f"g{i}": hit for i, (_, hit) in enumerate(design.goals)}
    for t, row in enumerate(rows):
        env = {**env, **row, "u": rng.getrandbits(max(design.free, 1))}
        for site, (first, width, clocked) in design.sites.items():
            if not clocked and (t, site) not in calls and (t - 1, site) in calls:
                calls[t, site] = calls[t - 1, site]
            if (t, site) in calls:
                mask = (1 << width) - 1
                env["u"] = env["u"] & ~(mask << first) | (calls[t, site] & mask) << first
        for step in design.steps:
            step(env)
        history.append(env)
        found.update(name for name, hit in goals.items() if hit(history))
        env = design.next(env)
    check_wave((folder / "run.vcd").read_text(), signals, [shown(one) for one in history],
               ["kf_tb", "dut"], Clock())
    seen = Counter({p["name"].rpartition(".")[2]: p["successes"] for p in
                    json.loads((folder / "coverage.json").read_text())["directives"]})
    lines = source.splitlines()
    for line in re.findall(r"design\.sv:(\d+):.* Assertion failed", r.stderr):
        seen[re.match(r"  (g\d+): assert", lines[int(line) - 1])[1]] += 1
    check(+seen == +found, (source, seen, found, r))
    return sum(found.values())


def generated(exe, rng, sim, count, prove=False):
    design = Calls(rng)
    source, twin = design.source(False), design.source(True)
    with tempfile.TemporaryDirectory() as tmp:
        report, other = run(exe, source, tmp, "x"), run(exe, twin, tmp, "twin")
        found = [[(p["id"], p["status"], p.get("sample")) for p in r["properties"]]
                 for r in (report, other)]
        check(found[0] == found[1], (source, twin, found))
        used = {link for link, _, _ in design.functions}
        check(report.get("imported", {}).keys() == used, (source, report.get("imported")))
        signals = report["signals"]
        starts = {name: meta["started_by"] for name, meta in signals.items()
                  if "started_by" in meta}
        check(starts == {name: design.functions[k][0] for name, k in design.starts.items()},
              (source, signals))
        goals = {f"g{i}": hit for i, (_, hit) in enumerate(design.goals)}
        for p in report["properties"]:
            count[p["status"]] += 1
            if "trace" not in p:
                continue
            reads = p.get("unknown_reads", [])
            for read in reads:
                path, line, column = read["call"].rsplit(":", 2)
                text = source.splitlines()[int(line) - 1][int(column) - 1:]
                name = re.match(r"(?:pk::)?get(\d+)\(", text)
                link, kind, width = design.functions[int(name[1])]
                clocked = design.sites[int(name[1]), 0][2]
                wide = {"bit": 1, "byte": 8, "shortint": 16, "int": 32, "longint": 64}
                check(path == str(Path(tmp) / "x.sv") and read["function"] == link
                      and read.get("argument") == (None if kind else "v")
                      and len(read["value"]) == wide.get(kind, width)
                      and ("combinational" in read) == (not clocked)
                      and 0 <= read["sample"] <= p["sample"], (source, read))
            check(all(design.follows(p["trace"], goals[p["id"]], rng, reads) for _ in range(12)),
                  (source, p))
            count["needs a result" if reads else "any results"] += 1
            if sim and design.simulates:
                states = [arg for name in STATES if name in signals for arg in ("--deposit", name)]
                r = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                                    Path(tmp) / "x/report.json", p["id"], Path(tmp) / p["id"],
                                    "--sim", sim, "--source", Path(tmp) / "x.sv", *states],
                                   capture_output=True, text=True, timeout=60)
                reason = "replayed" if r.returncode == 0 else next(
                    (one for one in ("need different results", "did not call") if one in r.stderr),
                    None)
                check(reason, (source, p, r))
                count[reason] += 1
        if sim and design.simulates:
            count["random runs"] += 1
            count["matches in random runs"] += simulated(sim, design, source, signals, tmp, rng)
        if prove:
            goal = next((f"g{i}" for i, (text, _) in enumerate(design.goals)
                         if text.startswith("assert")), None)
            for mode in (["--k-induct", goal, "m", "2"], ["--find-invariant", goal, "m"]):
                if not goal:
                    break
                results = []
                for name in ("x", "twin"):
                    out = Path(tmp) / f"{name}{len(mode)}"
                    r = subprocess.run([exe, *mode, Path(tmp) / f"{name}.sv", out],
                                       capture_output=True, text=True, timeout=60)
                    check(r.returncode in (0, 1, 4), (source, r))
                    results.append((r.returncode, r.stdout))
                check(results[0] == results[1], (source, mode, results))
                count[f"{mode[0]} {results[0][1].split()[0]}"] += 1


HEAD = """import "DPI-C" function int get(input int i);
import "DPI-C" function bit flag();
import "DPI-C" function logic four(input int i);
import "DPI-C" c_words = function void words(
  input string s, output logic [69:0] v, output bit [2:0][3:0] w, output byte b);
import "DPI-C" function void note(input string s, input int i);
import "DPI-C" function longint start();
import "DPI-C" context function int around(input int i);
import "DPI-C" pure function int same(input int i);
import "DPI-C" task pause(input int i);
import "DPI-C" function void both(inout int i);
""" + HEAD


def goals(exe, body, code=0, options=()):
    report = test(exe, f"{HEAD}{body}\nendmodule\n", code, ("--details", *options))
    return report, {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}


def directed(exe):
    # The result of a first value is one constant, whichever way the design writes it, and no X.
    for form in ("logic [63:0] v; initial v = start();", "logic [63:0] v = start();",
                 "wire [63:0] v; assign v = start();", "wire [63:0] v = start();",
                 "logic [63:0] v; initial begin longint t; t = start(); v = t; end",
                 "longint v; initial v = start();",
                 "logic [63:0] v; initial {v[7:0], v[63:8]} = start();"):
        report, found = goals(exe, f"""{form}
          c: cover property (@(posedge clk) v == 77);
          e: cover property (@(posedge clk) &v);
          k: assert property (@(posedge clk) 1 |=> $stable(v));
          x: assert property (@(posedge clk) !$isunknown(v));""")
        check(found == dict(c=("COVERED", 0), e=("COVERED", 0), k=("BOUNDED_SAFE", None),
                            x=("BOUNDED_SAFE", None)), (form, found))
        check(report["imported"] == {"start": "longint start()"} and
              [meta.get("started_by") for name, meta in report["signals"].items()
               if name.startswith("v")] == ["start"], (form, report))
    # A result of a type with four states can start as an X, any other one cannot.
    report, found = goals(exe, """localparam int N = 3; logic v = four(1), w = flag(); logic q;
      wire [31:0] y = get(N); always @(posedge clk) q <= a;
      c: cover property (@(posedge clk) v);
      e: cover property (@(posedge clk) v === 1'bx);
      f: cover property (@(posedge clk) q === 1'bx);
      p: assert property (@(posedge clk) w !== 1'bx);
      k: assert property (@(posedge clk) 1 |=> $stable(y));""")
    check(found == dict(c=("COVERED", 0), e=("COVERED", 0), f=("COVERED", 0),
                        p=("BOUNDED_SAFE", None), k=("BOUNDED_SAFE", None)), found)
    # An initial block replaces the declaration. Registers can share a signal with a wire.
    report, found = goals(exe, """logic r = flag(); initial r = 1; always @(posedge clk) r <= r;
      logic [31:0] v = get(1); always_comb v[0] = a; always @(posedge clk) v[31:1] <= v[31:1];
      logic [31:0] w; initial begin bit [7:0] t; {w, t} = {get(2), 8'd5}; end
      p: assert property (@(posedge clk) r);
      c: cover property (@(posedge clk) v == 6 && w == 7);""")
    check(found == dict(p=("BOUNDED_SAFE", None), c=("COVERED", 0)), found)
    check({name: one.get("started_by") for name, one in report["signals"].items()
           if one["kind"] == "state"} == {"r": None, "v[31:1]": "get", "w": "get"}, report)
    # Two calls have two results, and copies of one result are equal.
    _, found = goals(exe, """logic [31:0] p, q; logic [15:0] h, l; logic [31:0] m [0:1];
      initial begin p = get(1); q = get(1); end
      initial begin int t; t = get(2); {h, l} = t; end
      initial for (int i = 0; i < 2; i++) m[i] = get(i);
      always @(posedge clk) begin p <= p + 1; q <= q + 1; h <= h; l <= l; m[a] <= m[a]; end
      c: cover property (@(posedge clk) p == 3 && q == 4 && h == 5 && l == 6);
      e: cover property (@(posedge clk) p == 4 ##1 p == 5);
      n: cover property (@(posedge clk) p == 4 ##1 p == 6);
      f: cover property (@(posedge clk) m[0] == 4 && m[1] == 6);""", None)
    check(found == dict(c=("COVERED", 0), e=("COVERED", 1), n=("NOT_REACHED", None),
                        f=("COVERED", 0)), found)
    # The entries of the report. The names and types are those of C.
    report, found = goals(exe, """logic [69:0] v, r; bit [2:0][3:0] w; byte b;
      always_comb begin words(a ? "x" : "y", v, w, b); note("now", d); end
      always_ff @(posedge clk) begin r <= v; note("edge", r[3:0]); end
      c: cover property (@(posedge clk) v == 70'h2a_0000_0000_0000_0007 && w[1] == 9 && b == -3);
      p: assert property (@(posedge clk) 1 |-> r != 1 || 1) else note("bad", 1);""")
    reads = {read["argument"]: read for read in report["properties"][0]["unknown_reads"]}
    check(found == dict(c=("COVERED", 0), p=("BOUNDED_SAFE", None)) and
          report["imported"] == {
              "c_words": "void c_words(input string s, output logic[69:0] v, "
              "output bit[11:0] w, output byte b)",
              "note": "void note(input string s, input int i)"}
          and reads.keys() == {"v", "w", "b"} and reads["b"]["value"] == f"{256 - 3:08b}" and
          reads["w"]["value"][4:8] == "1001" and int(reads["v"]["value"], 2) == 0x2a << 64 | 7 and
          all(read["function"] == "c_words" and read["combinational"] is True and
              read["sample"] == 0 for read in reads.values()), report)
    # The last clocked call belongs to the sample of its edge.
    report, found = goals(exe, """logic [31:0] r; always_ff @(posedge clk) if (a) r <= get(s) + 1;
      c: cover property (@(posedge clk) 1 ##1 r == 4 ##1 r == 9);
      p: assert property (@(posedge clk) !a |=> $stable(r));""")
    reads = report["properties"][0]["unknown_reads"]
    check(found == dict(c=("COVERED", 2), p=("BOUNDED_SAFE", None)) and
          [(read["sample"], int(read["value"], 2)) for read in reads if read["sample"]] == [(1, 8)]
          and not any("combinational" in read for read in reads), report)
    # Only a result with four states can be an X.
    for name, unknown in (("get(d)", False), ("four(d)", True)):
        _, found = goals(exe, f"""logic q; always_ff @(posedge clk) q <= {name};
          p: assert property (@(posedge clk) 1 |=> !$isunknown(q));""", int(unknown))
        check(found["p"][0] == ("FAILED" if unknown else "BOUNDED_SAFE"), (name, found))
    # All copies of one replicated result are equal, and a call in a process happens once.
    report, found = goals(exe, """logic [3:0] w = 0; logic v = 1, u; logic div = 0;
      always_ff @(posedge clk) begin
        int t; t = get(d); w <= {4{flag()}}; v <= t == t; div <= !div; end
      always_ff @(posedge div) begin int t; t = get(d); u <= {v, t} == {v, t}; end
      p: assert property (@(posedge clk) w == 0 || w == 15);
      q: assert property (@(posedge clk) v && ($past(div, 1) || 1));
      r: assert property (@(posedge clk) ##3 u);
      c: cover property (@(posedge clk) w == 15);""")
    check([one[0] for one in found.values()] == ["BOUNDED_SAFE"] * 3 + ["COVERED"], found)
    # A clocked process can call it through a function, also in a check or for nothing.
    report, found = goals(exe, """typedef enum int {A, B} kind; typedef enum bit [2:0] {C, D} part;
      import "DPI-C" function void tell(input kind k, output part q, output shortint s);
      function int next(input int i); return get(i) + 1; endfunction
      logic [31:0] r; part q; always_comb begin shortint s; tell(B, q, s); if (a) q = D; end
      always @(posedge clk) begin
        r <= next(d); void'(get(1)); p: assert (next(a) != 7) else get(3); end
      c: cover property (@(posedge clk) 1 ##1 r == 5 && q == 7);""", None)
    reads = [read for one in report["properties"] for read in one["unknown_reads"]]
    check(found == dict(p=("FAILED", 0), c=("COVERED", 1)) and
          {read["function"]: read.get("combinational") for read in reads} ==
          {"get": None, "tell": True} and
          [int(read["value"], 2) for read in reads if read["function"] == "get"] == [6, 4] and
          report["imported"]["tell"] ==
          "void tell(input int k, output bit[2:0] q, output shortint s)", report)
    # A latch calls the function while it is open.
    report, found = goals(exe, """logic l; always_latch if (!clk) l = get(d);
      wire g = clk & l; logic [3:0] n = 0; always_ff @(posedge g) n <= n + 1;
      p: assert property (@(posedge clk) ##2 n != 3);
      c: cover property (@(posedge clk) ##1 n == 0 ##1 n == 1);
      e: cover property (@(posedge clk) ##1 n == 1 ##1 n == 1);""")
    check(found == {"p": ("BOUNDED_SAFE", None), "c": ("COVERED", 2), "e": ("COVERED", 2)}, found)
    # A result can lead back to the argument, and other bits of a signal need no driver. At a
    # clock from a register only a call that the register does not start again has one result.
    for body in ("int y, z; assign y = get(z); assign z = y + d;",
                 "int y; wire [3:0] w; assign w[1:0] = s; assign y = get(w[1:0]);",
                 "struct packed {logic [31:0] x; logic v;} p; struct packed {logic [3:0] a; "
                 "logic r;} q; int y; assign y = p.x; assign p.v = a; assign p.x = get(q.a); "
                 "assign q = {d, p.v};",
                 "logic div = 0; logic [1:0] r = 0; int y, z, t = 0, u = 0; "
                 "always_ff @(posedge clk) begin div <= !div; r <= r + 1; end "
                 "always_comb y = get(d); always_comb z = r; "
                 "always_ff @(posedge div) begin t <= y + z; u <= y + z; end "
                 "e: assert property (@(posedge clk) t == u);"):
        report, found = goals(exe, body + "c: cover property (@(posedge clk) y == 5 ##1 y == 6);")
        check(found.pop("c") == ("COVERED", 1) and
              found in ({}, {"e": ("BOUNDED_SAFE", None)}), (body, found))
    # A constant argument of an instance gives one result, like any assignment without signals.
    report, found = goals(exe, """part one(.clk, .x(get(1)), .y(get(d))); endmodule
      module part(input logic clk, input int x, y);
      p: assert property (@(posedge clk) 1 |=> $stable(x));
      c: cover property (@(posedge clk) x == 3 && y == 4 ##1 x == 3 && y == 5);""")
    check(found == {"one.p": ("BOUNDED_SAFE", None), "one.c": ("COVERED", 1)}, found)
    # Functions that nothing calls are not in the report, nor those without an instance.
    report, _ = goals(exe, """if (0) begin wire [31:0] v = around(a); end
      wire y = a; c: cover property (@(posedge clk) y);""")
    check("imported" not in report, report)
    # A property that --skip leaves out does not need its function, but the simulator does.
    body = """p: assert property (@(posedge clk) a) else note("bad", 1);
      q: cover property (@(posedge clk) get(d) == 1); c: cover property (@(posedge clk) a);"""
    report, found = goals(exe, body, options=["--skip", "p", "--skip", "q"])
    check(found == {"c": ("COVERED", 0)} and report["imported"].keys() == {"note", "get"}, report)
    # Proofs, in which the first values and all results are open.
    source = HEAD + """logic [3:0] q = 0, n; initial n = start(); wire [3:0] m = get(d);
      always_ff @(posedge clk) if (q < 5) q <= q + flag(); logic seen = 0;
      always @(posedge clk) begin seen <= 1; if (seen && m[0]) n <= n | 1; end
      p: assert property (@(posedge clk) q <= 5);
      f: assert property (@(posedge clk) q != 3);
endmodule
"""
    for mode, word in ("--k-induct", "ALL_UNSAT"), ("--find-invariant", "INVARIANT_FOUND"):
        for goal, code, verdict in ("p", 0, word), ("f", 1, None):
            with tempfile.TemporaryDirectory() as tmp:
                sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
                sv.write_text(source)
                r = subprocess.run([exe, mode, goal, "m", *["5"] * (mode == "--k-induct"), sv, out],
                                   capture_output=True, text=True, timeout=60)
                check(r.returncode == code and (not verdict or verdict in r.stdout), r)
                files = [json.loads(one.read_text()) for one in out.glob("*.json")]
                check(files and any(one.get("imported", {}).keys() == {"start", "get", "flag"}
                                    for one in files), files)


def rejected(exe):
    def fails(body, message, goal="p: assert property (@(posedge clk) a);"):
        test(exe, f"{HEAD}{body}\n{goal}\nendmodule\n", 2, message=message)

    clocked = "logic [31:0] r; always_ff @(posedge clk) r <= {};"
    fails(clocked.format("around(a)"), "unsupported C function with context: around")
    fails(clocked.format("same(a)"), "unsupported pure C function: same")
    fails("always @(posedge clk) pause(1);", "unsupported task: pause")
    fails("", "unsupported C function in a property: get, in property p",
          "p: assert property (@(posedge clk) get(a) == 1);")
    fails("", "unsupported C function in a property: flag, in property p",
          "p: assert property (@(posedge clk) disable iff (flag()) a);")
    # A block without inputs runs once, but it looks as if it ran at each sample.
    fails("int r; always_comb r = get(3);", "a block that reads no signal runs only once, so call "
          "the C function in an initial block")
    # Simulation calls a function again when a signal changes that starts its block.
    fails("int y; always @(a) y = get(d);", "the event list of the block lacks d")
    fails("int y; always_comb y = get(clk);", "unknown signal or clock used as data: y",
          "p: assert property (@(posedge clk) y != 1);")
    fails("wire g = clk & (get(d) == 1); logic r; always_ff @(posedge g) r <= a;",
          "expected a latch that holds the enable of the gated clock g")
    divided = """logic [1:0] r = 0; logic div = 0; int y, z, q;
      always_ff @(posedge clk) begin r <= r + 1; div <= !div; end
      always_ff @(posedge div) q <= y; """
    for block in ("always_comb y = get(r);", "always_comb begin y = get(d); z = r; end",
                  "assign z = r; assign y = get(z);", "assign {y, z} = {get(d), 30'd0, r};",
                  "function int f(input int i); return i + r; endfunction "
                  "always_comb y = get(f(d));", "assign y = get(z); assign z = y + r;",
                  "assign y = get(z); assign z = get(r);",
                  "wire [3:0] w; assign w[1:0] = r; assign y = get(w[1:0]);"):
        fails(divided + block, "a process at a clock from a register reads a result after another "
              "call of the C function: get")
    # What is not a whole result needs a value that the checker cannot give.
    whole = "a C function has to give the whole first value of "
    fails("int r; initial r = flag();", whole + "r")
    fails("int r, q; initial begin r = get(1); q = r; end", whole)
    fails("logic [31:0] r; initial r = get(1) + 1;", whole + "r")
    fails("logic [31:0] r; assign r = {get(1) >> 1};", whole + "r")
    fails("logic [63:0] r = get(1);", whole + "r")
    fails("logic [63:0] r = {2{get(1)}};", whole + "r")
    fails("bit [1:0] r = {1'bx, flag()};", whole + "r")
    partly = "an initial block must assign on every path or on none: r"
    for size, start in (4, "r[1] = 3;"), (4, "r = '{default: 3};"), (20000, "r[1] = 3;"):
        fails(f"logic [3:0] r [{size}] = '{{default: 0}}; initial if (flag()) {start} "
              "always @(posedge clk) r[d] <= d;", partly)
    fails("logic r = 0; initial if (flag()) r = 1;", partly)
    fails("int r; initial if (flag()) r = 1; initial r = get(1);", partly)
    # What simulation reads at the first sample is not this value.
    fails("logic [63:0] v = start();",
          "a sampled function reads a first value from a C function: v",
          "p: assert property (@(posedge clk) $stable(v));")
    # Resets need values and signals that are known.
    reset = ("logic [31:0] r; "
             "always_ff @(posedge clk or posedge {0}) if ({0}) r <= {1}; else r <= 1;")
    fails(reset.format("a", "get(1)"), "asynchronous reset values must be constant")
    fails("logic q; initial q = flag(); " + reset.format("q", "0"),
          "the first value of a signal of an asynchronous reset cannot come from a C function: q")
    fails("wire q = get(d); " + reset.format("q", "0"), "asynchronous reset must combine")
    fails("logic q; assign q = get(d);", "disable iff cannot read",
          "p: assert property (@(posedge clk) disable iff (q) a);")
    fails("int r; always @(posedge clk) words(\"x\", , , r);", "slang rejected source")
    fails("logic [69:0] v; bit [11:0] w; byte b; always @(posedge clk) words(\"x\", v, w, b);",
          "in a clocked process a task can only return variables of the block: words")
    fails("int y; always_comb begin int i; i = d; y = get(i++) + i; end", "unsupported unary")
    fails("wire [3:0] y = {4{1'bx & flag()}};", "unsupported C function beside an X literal")
    fails("logic [3:0] w; always @(posedge clk) w <= '{4{flag()}};",
          "unsupported C function in a repeated assignment pattern")
    fails("logic v = 0; always @(posedge clk) begin v <= 1; if (v) q: assert ($past(get(a)) != 1); "
          "end", "a sampled function cannot read the result of a C function: get, in property q")
    # The clock starts this block at the edge at which other processes read y.
    for other in "z = clk | a;", "z = a; if (N > 1) z = clk;":
        fails(f"localparam N = 1; logic y, z; always_comb begin y = flag(); {other} end",
              "unknown signal or clock used as data: clk",
              "c: cover property (@(posedge clk) y);")
    fails("logic c = flag(); logic q; always @(posedge clk) c <= !c; always @(posedge c) q <= a;",
          "the first value could make an edge at the start: posedge c")
    # Two declarations of one name, which slang alone only warns about.
    goal = "p: assert property (@(posedge clk) 1);"
    for body, name in (("logic [7:0] a;", "a"), ("wire y = a; wire y = !a;", "y"),
                       ("endmodule module part; endmodule module part;", "part"),
                       ("child #(.N(1)) u(); endmodule module child #(int M = 1);", "N")):
        fails(goal + body, "slang rejected source", "")
        other = "M" if name == "N" else "other"
        goals(exe, goal + re.sub(rf"\b{name}\b", other, body, count=1))


def replays(exe, sim):
    """Directed replays, and what the tool says if one is not possible."""
    def replay(body, goal, message="", env=None, depth=4, imports="", deposit=True, wrong=None):
        with tempfile.TemporaryDirectory() as tmp:
            sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
            sv.write_text(f"{imports}{HEAD}{body}\nendmodule\n")
            r = subprocess.run([exe, "--details", "m", str(depth), sv, out], capture_output=True,
                               text=True, timeout=60)
            check(r.returncode in (0, 1), r)
            report = json.loads((out / "report.json").read_text())
            states = [arg for name, meta in report["signals"].items()
                      if meta["kind"] == "state" and deposit for arg in ("--deposit", name)]
            if wrong:
                wrong(report)
                (out / "report.json").write_text(json.dumps(report))
            r = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                                out / "report.json", goal, Path(tmp) / "wave", "--source", sv,
                                "--sim", sim, *states], capture_output=True, text=True, timeout=60,
                               env={**os.environ, **(env or {})})
            check(r.returncode == 0 if not message else r.returncode and message in r.stderr,
                  (body, goal, r))

    first = "logic [31:0] p, q; initial begin p = get(1); q = get(2); end "
    replay(first + "always @(posedge clk) begin p <= q; q <= p + get(a); end\n"
           "c: cover property (@(posedge clk) p == 5 && q == 7 ##1 q == 9 ##1 q == 1);", "c")
    replay("logic [69:0] v, r; bit [2:0][3:0] w; byte b;\n"
           "always_comb words(a ? \"x\" : \"y\", v, w, b);\n"
           "always_ff @(posedge clk) r <= v ^ {b, w};\n"
           "c: cover property (@(posedge clk) a ##1 !a && w[2] == 5\n"
           "&& r == 70'h2a_1234_5678_9abc_def7);", "c")
    # Every type of a result and of an output, and packed arguments. Nothing else sets the bits.
    parts = "logic [39:0] {0}x; logic [32:0] {0}y; shortint {0}z; longint {0}l; bit {0}f, {0}g;\n"
    replay(parts.format("") + "byte b;\nalways_ff @(posedge clk) begin\n" + parts.format("n") +
           "mix({s, 38'b0}, d, nx, ny, nz, nl, nf, ng); b <= tiny(d);\n"
           "{x, y, z, l, f, g} <= {nx, ny, nz, nl, nf, ng}; end\n"
           "c: cover property (@(posedge clk) 1 ##1 x == 40'h9a_8765_4321 && y == 33'h1_fedc_ba98\n"
           "&& z == -2 && l == 64'h8123_4567_89ab_cdef && b == -3 && f && g);", "c", imports=
           'import "DPI-C" function void mix(input bit [39:0] a, input logic [3:0] n, output bit '
           "[39:0] x, output logic [32:0] y, output shortint unsigned z, output longint l, "
           'output bit f, output logic g);\n'
           'import "DPI-C" c_tiny = function byte tiny(input logic [3:0] n);\n')
    # The initial block and the wire call the same function before the first edge.
    replay("logic [63:0] v = start(), r; logic [63:0] w; initial w = start();\n"
           "always_ff @(posedge clk) r <= v - w;\n"
           "c: cover property (@(posedge clk) 1 ##1 r == 64'h7000_0000_0000_0001);", "c")
    # The testbench cannot set a net, so here only the function can give the value.
    replay("wire [63:0] v = start();\n"
           "c: cover property (@(posedge clk) v == 64'h8123_4567_89ab_cdef);", "c")
    replay("wire [63:0] v = start(), w = start();\n"
           "c: cover property (@(posedge clk) v == 1 && w == 2);", "c", "sample 0 v expected")
    replay("always_ff @(posedge clk) begin\nc: assert (get(a) != 4) else $error(\"four\");\n"
           "note(\"x\", 1); end", "c")
    replay("logic l; always_latch if (!clk) l = get(d); wire g = clk & l; logic [1:0] r;\n"
           "always_ff @(posedge g) r <= s;\nc: cover property (@(posedge clk) r == 1 ##1 r == 2);",
           "c")
    replay("logic [31:0] r = 0; wire [31:0] y = get(r); always_ff @(posedge clk) r <= get(d);\n"
           "c: cover property (@(posedge clk) 1 ##1 y == 5 && r == 5);\n"
           "e: cover property (@(posedge clk) 1 ##1 y == 5 && r == 6);", "c")
    replay("wire [31:0] y = get(a), z = get(!a);\n"
           "c: cover property (@(posedge clk) y == 5 && z == 6);", "c",
           "calls of get need different results at sample 0")
    replay("wire [31:0] y = get(1 | a);\n"
           "c: cover property (@(posedge clk) a && y == 5 ##1 a && y == 6);", "c",
           "the simulator did not call get for sample 1")
    # The replay sets these registers even if nobody asks for it.
    replay("logic [63:0] v, w; initial begin v = start(); w = start(); end\n"
           "c: cover property (@(posedge clk) v == 1 && w == 2);", "c", deposit=False)
    one = ("wire [31:0] y = get(a);\nlogic r; initial r = flag();\n"
           "c: cover property (@(posedge clk) y == 5 && r);")
    replay(one, "c")
    replay(one, "c", "a C compiler is needed", {"CC": "no-such-compiler"})
    for wrong, message in (
            (lambda report: report["imported"].pop("get"), "invalid call of a C function"),
            (lambda report: report["imported"].pop("flag"), "invalid start of a register"),
            (lambda report: report["imported"].update(get="int other(input int i)"),
             "invalid C function get"),
            (lambda report: report["imported"].update(get="tree get(input int i)"),
             "invalid result of get"),
            (lambda report: report["imported"].update(get="int get(input int i, input int i)"),
             "invalid argument of get"),
            (lambda report: report.update(imported=["get"]), "invalid C functions"),
            (lambda report: report["signals"]["a"].update(started_by="flag"), "invalid start a"),
            *((lambda report, change=change: next(
                p for p in report["properties"] if p["id"] == "c")["unknown_reads"][0].update(
                    change), message) for change, message in (
                ({"sample": 1}, "invalid unknown reads"), ({"value": 5}, "invalid unknown reads"),
                ({"more": "x"}, "invalid unknown reads"), ({"argument": "j"}, "invalid call"),
                ({"combinational": False}, "invalid unknown reads"),
                ({"value": "012"}, "invalid result of get")))):
        replay(one, "c", message, wrong=wrong)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, count = args.exe.resolve(), random.Random(args.seed), Counter()
    directed(exe)
    rejected(exe)
    if args.sim:
        replays(exe, args.sim)
    for i in range(args.count):
        generated(exe, rng, args.sim, count, prove=i % 4 == 0)
    print(f"{args.count} designs with C functions compared with free inputs: "
          f"{json.dumps(dict(sorted(count.items())))}")


if __name__ == "__main__":
    main()
