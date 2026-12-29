# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check native witness export, VCD sampling, argument validation and optional replay."""
import argparse
import copy
import importlib.util
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "replay.py"
sys.path.insert(0, str(TOOL.parent))
from native_wave import check_wave, witness_vcd


def failure_scopes():
    """A matching time and line alone cannot identify a concurrent failure."""
    # This test file and the tool are both named replay.py.
    spec = importlib.util.spec_from_file_location("replay_tool", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    target = dict(id="u[1].ap", place=None, is_combinational=False, sample=0, unit=1)
    old = "kf_tb.dut.u[1]"
    new = old + ".ap"
    assertion = "ap: assert property (@(posedge clk) a)"
    for version, expected, other in (("0.7.4", old, new), ("0.7.5", new, old),
                                     ("0.7.10", new, old)):
        for statement, scope, time, ok in (
                (assertion + ";", expected, 5000, True),
                (assertion + ";", other, 5000, False),
                (assertion + ";", expected, 15000, False),
                (assertion + ";", new + ".child", 5000, False),
                (assertion + " assume (x);", expected, 5000, False),
                (assertion + " assert (x);", expected, 5000, False),
                ("ap: assert (a);", new, 5000, True),
                ("ap: assert (a);", old, 5000, False)):
            line = f"design.sv:1: error: Assertion failed [{scope} @ {time}ps]"
            for kind in ("assert", "assume"):
                source = statement.replace("assert", kind, 1)
                for original in ("assert", "assume"):
                    expected_hit = ok and original == kind
                    try:
                        tool.check_failure(line, source, dict(target, source_kind=original), [],
                                           version=version)
                    except ValueError as exc:
                        check(not expected_hit and "requested edge" in str(exc),
                              (version, source, original, line, exc))
                    else:
                        check(expected_hit, (version, source, original, line))


def invoke(*args, code=0):
    result = subprocess.run([sys.executable, "-B", TOOL, *args], timeout=30,
                            capture_output=True, text=True)
    check(result.returncode == code and "Traceback" not in result.stderr, result)
    return result


def compiles(native, source, dest):
    """Let slang check the design together with its testbench. The checker rejects the
    testbench later, for its delays."""
    both = dest / "both.sv"
    # The testbench comes first because its `timescale has to apply to the design too.
    both.write_text((dest / "stimulus.sv").read_text() + Path(source).read_text())
    result = subprocess.run([native, "kf_tb", "2", both, dest / "absent"], timeout=15,
                            capture_output=True, text=True)
    both.unlink()
    check(result.returncode == 2 and "invalid or unsupported: " in result.stderr and
          "slang rejected source" not in result.stderr, result)


def reject_wave(text, signals, rows):
    try:
        check_wave(text, signals, rows, ["m"])
    except ValueError:
        return
    raise RuntimeError("induced waveform error was missed")


def generated_waveforms(count):
    rng = random.Random(125)
    for _ in range(count):
        signals = {}
        for name in ("lane[0].q", "lane[1].q", "data", "en"):
            width = rng.choice([1, 2, 4, 9, 65, 128]) if name != "en" else 1
            left, right = rng.choice([(0, width - 1), (width - 1, 0)])
            signals[name] = dict(width=width, left=left, right=right)
        rows = []
        for _ in range(rng.randint(1, 12)):
            row = {}
            for name, meta in signals.items():
                w = meta["width"]
                bits = rng.getrandbits(w)
                row[name] = bits if w == 1 else format(bits, f"0{w}b")
            rows.append(row)
        text = witness_vcd("m", signals, rows)
        check("$scope module lane[0] $end" in text and "$scope module lane[1] $end" in text, text)
        check_wave(text, signals, rows, ["m"])
        reject_wave(text.replace("#5\n", "#6\n", 1), signals, rows)
        reject_wave(text.replace("1c\n", "", 1), signals, rows)
        rows[rng.randrange(len(rows))]["en"] ^= 1
        reject_wave(text, signals, rows)

    # A DUT register can change in the same timestamp as the rising edge,
    # even before the clock record. Only its value before that slot is observed.
    signals = {"q": dict(width=2, left=1, right=0)}
    rows = [{"q": "00"}, {"q": "01"}]
    text = witness_vcd("m", signals, rows).replace("b01 s0\n", "")
    text = text.replace("#5\n", "#5\nb1 s0\n").replace("#15\n", "#15\nb10 s0\n")
    check_wave(text, signals, rows, ["m"])
    for old, new in [("b00", "bx"), ("b1 ", "bz "), ("2 s0", "1 s0"),
                     ("s0 q", "s0 r"), ("#15", "#5"), ("$enddefinitions", "")]:
        reject_wave(text.replace(old, new), signals, rows)


def bad_reports(tmp, original):
    report, dest = tmp / "bad.json", tmp / "absent"
    for path, value in [
        (["top"], "shift;"), (["depth"], False), (["schema"], "kirimasim-formal/induction/1"),
        (["properties", 2, "trace", 0, "d"], True), (["properties", 2, "sample"], 0),
        (["properties", 2, "trace", 0, "history"], "1"),
        (["properties", 2, "trace", 0, "history"], "xxxz"),
        (["properties", 2, "trace", 0], {}), (["properties", 2, "status"], "NOT_REACHED"),
        (["signals", "history", "storage"], "x;"),
        (["signals", "history", "width"], 5), (["signals", "history", "left"], True),
        (["signals", "history", "kind"], "reg"), (["signals"], None),
        (["properties"], original["properties"] * 2),
    ]:
        data = copy.deepcopy(original)
        current = data
        for key in path[:-1]:
            current = current[key]
        current[path[-1]] = value
        report.write_text(json.dumps(data))
        invoke(report, "cp_pattern", dest, code=2)
        check(not dest.exists(), path)
    # One bit of an input as the clock. Only the first of these entries is right.
    entry = {"name": "ck[1]", "edge": "posedge", "vector": {"name": "ck", "width": 4, "bit": 1}}
    for number, (changes, vector) in enumerate([
        ({}, {}), ({}, {"bit": 4}), ({}, {"bit": -1}), ({}, {"bit": True}), ({}, {"width": 1}),
        ({}, {"width": "4"}), ({}, {"name": "ks"}), ({}, {"left": 3}), ({"name": "ck"}, {}),
        ({"name": "ck[x]"}, {}), ({"vector": None}, {}), ({"bit": 1}, {}),
    ]):
        clock = {**entry, "vector": {**entry["vector"], **vector}, **changes}
        report.write_text(json.dumps({**original, "clock": clock}))
        target = tmp / f"clock-{number}"
        invoke(report, "cp_pattern", target, code=2 if number else 0)
        check(target.exists() == (not number), clock)
    # Two clocks that are the same bit, and two widths for one input.
    other = {**entry, "name": "ck[0]", "vector": {**entry["vector"], "bit": 0}}
    for vector in ({"bit": 1}, {"width": 5}):
        clocks = [entry, {**other, "vector": {**other["vector"], **vector}}]
        report.write_text(json.dumps({**original, "clocks": clocks}))
        r = invoke(report, "cp_pattern", dest, code=2)
        check("invalid vector of clocks" in r.stderr and not dest.exists(), (clocks, r))
    report.write_text('{"depth":7,' + json.dumps(original)[1:])
    invoke(report, "cp_pattern", dest, code=2)
    report.write_text(json.dumps(original))
    invoke(report, "cp_pattern", dest, "--deposit", "en", code=2)
    invoke(report, "ap_shift", dest, code=2)
    check(not dest.exists(), dest)


def induction_replay(args, tmp):
    source = tmp / "edges.sv"
    source.write_text("""module edges(input logic clk, x);
  logic q = 0;
  always_ff @(posedge clk) q <= 1'b1;
  immediate_fail: assert property (@(posedge clk) q);
  repeated: assert property (@(posedge clk) x |=> !x || !q);
  later: assert property (@(posedge clk) q |=> !q);
endmodule
""")
    for label, sample in (("immediate_fail", 0), ("repeated", 1), ("later", None)):
        folder = tmp / label
        result = subprocess.run([args.native, "--k-induct", label, "edges", "1", source, folder],
                                text=True, capture_output=True, timeout=15)
        check(result.returncode == (4 if sample is None else 1), result)
        report = folder / "k-induction.json"
        data = json.loads(report.read_text())
        dest = folder / "export"
        if sample is None:
            check(data["status"] == "STEP_SAT", data)
            invoke(report, label, dest, code=2)
            check(not dest.exists(), dest)
            continue
        base = data["checks"]["base"]
        check(base["sample"] == sample, base)
        if label == "repeated":
            # Both checks have frames. Only the shorter initialized trace is valid here.
            check(data["checks"]["step"]["status"] == "SAT", data)
        invoke(report, label, dest)
        check_wave((dest / "witness.vcd").read_text(), data["signals"], base["frames"], ["edges"])
        if args.sim:
            invoke(report, label, folder / "simulation", "--sim", args.sim, "--source", source)
        absent = folder / "absent"
        invoke(report, "other", absent, code=2)
        for key, value in (("status", "STEP_SAT"), ("first_sample", True), ("k", 0),
                           ("checks", {"base": dict(base, checked_samples=0)}),
                           ("checks", {"base": dict(base, status="UNSAT")}),
                           ("checks", {"base": dict(base, frames=[])})):
            edited = folder / "edited.json"
            edited.write_text(json.dumps({**data, key: value}))
            invoke(edited, label, absent, code=2)
        check(not absent.exists(), absent)


def invariant_replay(args, tmp):
    source = tmp / "late.sv"
    source.write_text("""module late(input logic clk, x);
  logic [3:0] n = 0;
  always_ff @(posedge clk) if (x) n <= n + 1;
  early: assert property (@(posedge clk) x |=> n != 4'd2);
  deep: assert property (@(posedge clk) n != 4'd9);
  never: assert property (@(posedge clk) x || !x);
endmodule
""")
    for label, sample in (("early", 2), ("deep", 9), ("never", None)):
        folder = tmp / label
        result = subprocess.run([args.native, "--find-invariant", label, "late", source, folder],
                                text=True, capture_output=True, timeout=15)
        check(result.returncode == (0 if sample is None else 1), result)
        report, dest, absent = folder / "invariant.json", folder / "export", folder / "absent"
        data = json.loads(report.read_text())
        if sample is None:
            invoke(report, label, absent, code=2)
            check(not absent.exists(), absent)
            continue
        base = data["targets"][0]["checks"]["base"]
        check(base["sample"] == sample, base)
        invoke(report, label, dest)
        check_wave((dest / "witness.vcd").read_text(), data["signals"], base["frames"], ["late"])
        if args.sim:
            invoke(report, label, folder / "simulation", "--sim", args.sim, "--source", source)
        invoke(report, "other", absent, code=2)
        for change in ({"status": "INVARIANT_FOUND"}, {"depth": sample}, {"depth": True},
                       {"targets": data["targets"] * 2},
                       *({"targets": [{"id": label, "checks": {"base": {**base, **edit}}}]}
                         for edit in ({"status": "UNSAT"}, {"checked_samples": sample},
                                      {"frames": base["frames"][:-1]}))):
            edited = folder / "edited.json"
            edited.write_text(json.dumps({**data, **change}))
            invoke(edited, label, absent, code=2)
        check(not absent.exists(), absent)


def deposit_types(args, tmp):
    """Deposit into a register of each kind, which starts with any value."""
    source = tmp / "kinds.sv"
    source.write_text("""typedef enum logic [2:0] {LOW = 3'd1, HIGH = 3'd6} level_t;
module part(input logic clk, output level_t level);
  always_ff @(posedge clk) if (level == 3'd1) level <= level_t'(3'd6);
endmodule
module split(input logic clk, go, output logic [1:0] pair);
  always_ff @(posedge clk) if (go) pair <= ~pair;
endmodule
module kinds(input logic clk, go);
  typedef enum logic [1:0] {IDLE, RUN, WAIT} state_t;
  typedef enum logic {OFF, ON} flag_t;
  state_t state;
  flag_t flag;
  state_t queue [0:1];
  level_t level;
  logic signed [4:0] number;
  logic [2:5] rising;
  integer count;
  logic single;
  // kirimasim cannot sample a word of a memory in an assertion.
  wire [1:0] first = queue[0], last = queue[1];
  part u(.clk, .level);
  wire high, low;
  split v(.clk, .go, .pair({high, low}));
  for (genvar i = 0; i < 2; i++) begin : lane
    state_t own;
    always_ff @(posedge clk) if (go) own <= RUN;
  end
  always_ff @(posedge clk) if (go) begin
    state <= RUN; flag <= ON; number <= number + 1; rising <= {rising[3:5], single};
    count <= count - 1; single <= !single;
  end
  always @(posedge clk) if (go) queue[1] <= queue[0];
  always @(posedge clk) if (go) queue[0] <= WAIT;
  seen: cover property (@(posedge clk) go && state == WAIT && flag == OFF && first == RUN &&
    last == IDLE && level == 3'd1 && number == -5'sd3 && rising == 4'b1010 && count == -7 &&
    !single && high && !low ##1 1'b1);
endmodule
""")
    result = subprocess.run([args.native, "--details", "kinds", "3", source, tmp / "kinds"],
                            text=True, capture_output=True, timeout=15)
    check(result.returncode == 0, result)
    report, dest = tmp / "kinds" / "report.json", tmp / "kinds" / "export"
    signals = json.loads(report.read_text())["signals"]
    states = [name for name, meta in signals.items() if meta["kind"] == "state"]
    # An output that is split keeps the name of the port.
    check(len(states) == 12 and signals["level"]["storage"] == "u.level" and
          "storage" not in signals["v.pair"], signals)
    deposit = [arg for name in states for arg in ("--deposit", name)]
    invoke(report, "seen", dest, *deposit)
    compiles(args.native, source, dest)
    if args.sim:
        sim = ["--sim", args.sim, "--source", source]
        invoke(report, "seen", tmp / "kinds" / "simulation", *sim, *deposit)
        for name in states:
            others = [arg for other in states if other != name for arg in ("--deposit", other)]
            error = invoke(report, "seen", tmp / "kinds" / f"without-{name}", *sim, *others, code=1)
            check(f"sample 0 {name} " in error.stderr, error)


def input_types(args, tmp):
    """Drive an input port of each kind. Some types have no name outside of the module."""
    source = tmp / "ports.sv"
    source.write_text("""package types;
  typedef enum logic [1:0] {IDLE, RUN = 2, WAIT} state_t;
  typedef struct packed { state_t state; logic [1:0] n; } item_t;
endpackage
module ports import types::*; #(parameter type T = enum logic [2:0] {LOW, HIGH = 5}) (
    input logic clk, input state_t state, input enum logic {OFF, ON} flag, input T level,
    input item_t item, input item_t [1:0] items, input wire signed [4:0] number,
    input bit [2:5] rising, input int count, input logic single, rst_n);
  logic up = 1; always_ff @(posedge clk or negedge rst_n) if (!rst_n) up <= 0; else up <= 1;
  seen: cover property (@(posedge clk) up && rst_n && state == RUN && flag == ON &&
    level == HIGH && item == 4'b1101 && items[1].state == RUN && items[0].n == 2 &&
    number == -5'sd3 && rising == 4'b1010 && count == -7 && single
    ##1 !up && rst_n && int'(state) == 1 && flag == OFF && !single);
endmodule
""")
    result = subprocess.run([args.native, "--details", "ports", "3", source, tmp / "ports"],
                            text=True, capture_output=True, timeout=15)
    check(result.returncode == 0, result)
    report, dest = tmp / "ports" / "report.json", tmp / "ports" / "export"
    goal, = json.loads(report.read_text())["properties"]
    check([p["input"] for p in goal["reset_pulses"]] == ["rst_n"], goal)
    invoke(report, "seen", dest)
    compiles(args.native, source, dest)
    if args.sim:
        invoke(report, "seen", tmp / "ports" / "simulation", "--sim", args.sim, "--source", source)


def tables(args, tmp):
    """Memories with two and three dimensions in an instance, with the paths of their words."""
    source = tmp / "tables.sv"
    source.write_text("""module table_of(input logic clk, input logic [1:0] i, input logic [2:0] j,
                input logic go, input logic [3:0] d, output logic [3:0] o);
  logic [3:0] mem [0:2][5:1];
  logic [0:1] bits [-1:0][2][1];
  wire [3:0] one = mem[2][5]; wire [1:0] two = bits[-1][0][0];
  always @(posedge clk) begin
    if (go) mem[i][j] <= d;
    if (!go) mem[0][3:2] <= '{d, 4'd1};
    mem[1] <= mem[0];
    bits[-1] <= bits[0]; bits[0][i[0]][0] <= d[1:0];
    o <= mem[i][2];
  end
endmodule
module tables(input logic clk, input logic [1:0] i, input logic [2:0] j, input logic go,
              input logic [3:0] d, output logic [3:0] o);
  table_of u(.*);
  wire [3:0] one = u.one; wire [1:0] two = u.two;
  seen: cover property (@(posedge clk) one == 9 && two == 1 && o == 4 && go
    ##1 one == 6 && two == 2 && o == 7 ##1 two == 2 && o == 11 && !go ##1 1 ##1 o == 1);
endmodule
""")
    result = subprocess.run([args.native, "--details", "tables", "6", source, tmp / "tables"],
                            text=True, capture_output=True, timeout=30)
    check(result.returncode == 0, result)
    report = tmp / "tables" / "report.json"
    signals = json.loads(report.read_text())["signals"]
    words = [name for name, meta in signals.items() if meta["kind"] == "state" and "[" in name]
    check(len(words) == 19 and {"u.mem[0][1]", "u.mem[2][5]", "u.bits[-1][1][0]"} <= set(words),
          signals)
    deposit = [arg for name in [*words, "o"] for arg in ("--deposit", name)]
    invoke(report, "seen", tmp / "tables" / "export", *deposit)
    compiles(args.native, source, tmp / "tables" / "export")
    # The name of a memory stands for its words, but not for anything else.
    together = ["--deposit", "u.mem", "--deposit", "u.bits", "--deposit", "o"]
    invoke(report, "seen", tmp / "tables" / "together", *together)
    first, second = (sorted((tmp / "tables" / name / "stimulus.sv").read_text().splitlines())
                     for name in ("export", "together"))
    check(first == second, (first, second))
    for wrong in ("u", "u.me", "u.mem[0]", "i", "o"):
        invoke(report, "seen", tmp / "tables" / "wrong", *together, "--deposit", wrong, code=2)
    if args.sim:
        sim = ["--sim", args.sim, "--source", source]
        invoke(report, "seen", tmp / "tables" / "simulation", *sim, *together)
        others = [arg for name in [*words, "o"] if name != "u.mem[2][5]"
                  for arg in ("--deposit", name)]
        error = invoke(report, "seen", tmp / "tables" / "without", *sim, *others, code=1)
        check("sample 0 u.mem[2][5] " in error.stderr, error)


def packed_types(args, tmp):
    """Structures, unions and arrays of several dimensions as ports and registers.

    The report and the testbench number their bits as [width - 1:0]."""
    source = tmp / "packed.sv"
    source.write_text("""package types;
  typedef enum logic [1:0] {IDLE, RUN, WAIT} state_t;
  typedef struct packed { logic v; state_t s; logic [2:0] n; } item_t;
  typedef union packed { item_t item; logic [5:0] raw; } view_t;
endpackage
module packs import types::*; (input logic clk, input item_t in, input logic [1:0][2:0] m,
                               output item_t out);
  item_t [1:0] q;
  logic [0:2][1:0] k;
  state_t [1:0] e;
  view_t u;
  assign out = q[1];
  always_ff @(posedge clk) begin
    q <= {q[0], in}; e <= {e[0], in.s}; u.raw <= u.raw + 1;
    k[1] <= m[0][1:0]; k[0] <= k[1]; k[2] <= k[0];
  end
  seen: cover property (@(posedge clk) q[1].s == WAIT && q[0].n == 5 && k[2] == 3 && e[1] == RUN
    && u.item.n == 2 && in.v && m[1] == 6
    ##1 q[0].n == 3 && k[1] == 2 && e[1] == IDLE && in.s == RUN && out.n == 5);
endmodule
""")
    result = subprocess.run([args.native, "packs", "4", source, tmp / "packs"], text=True,
                            capture_output=True, timeout=15)
    check(result.returncode == 0, result)
    report = tmp / "packs" / "report.json"
    signals = json.loads(report.read_text())["signals"]
    check(all((meta["left"], meta["right"]) == (meta["width"] - 1, 0)
              for meta in signals.values()), signals)
    states = [name for name, meta in signals.items() if meta["kind"] == "state"]
    check(sorted(states) == ["e", "k", "q", "u"], states)
    deposit = [arg for name in states for arg in ("--deposit", name)]
    invoke(report, "seen", tmp / "packs" / "export", *deposit)
    compiles(args.native, source, tmp / "packs" / "export")
    if args.sim:
        invoke(report, "seen", tmp / "packs" / "simulation", "--sim", args.sim, "--source", source,
               *deposit)


def child_memory(args, tmp):
    """The words of a memory in a child, which the parent reads through an array port."""
    source = tmp / "words.sv"
    source.write_text("""module store(input logic clk, input logic [2:0] d,
             input logic [2:0] in [2:0], output logic [2:0] q [1:3]);
  always @(posedge clk) begin q <= in; if (d == 6) q[2] <= d; end
endmodule
module words(input logic clk, input logic [2:0] d);
  logic [2:0] in [3], q [1:3], other [-1:1], w;
  store u(.clk, .d, .in, .q);
  store v(.clk, .d, .in, .q(other));
  always_comb begin w = 0; foreach (q[i]) begin in[3 - i] = q[i] ^ d; w ^= q[i]; end end
  wire [2:0] a = q[1], b = q[2], c = q[3], e = other[-1];
  seen: cover property (@(posedge clk) a == 3 && b == 5 && c == 1 && d == 2 && w == 7
                        && e == 0 ##1 a == 3 && b == 7 && c == 1 && d == 6 && e == 3
                        ##1 a == 7 && b == 6 && c == 5);
endmodule
""")
    result = subprocess.run([args.native, "--details", "words", "4", source, tmp / "words"],
                            text=True, capture_output=True, timeout=15)
    check(result.returncode == 0, result)
    report = tmp / "words" / "report.json"
    signals = json.loads(report.read_text())["signals"]
    states = {name: meta.get("storage") for name, meta in signals.items()
              if meta["kind"] == "state"}
    # Both sides share the words only if they declare the same range.
    check(states == {f"q[{i}]": f"u.q[{i}]" for i in range(1, 4)} |
          {f"v.q[{i}]": None for i in range(1, 4)}, states)
    deposit = [arg for name in states for arg in ("--deposit", name)]
    invoke(report, "seen", tmp / "words" / "export", *deposit)
    compiles(args.native, source, tmp / "words" / "export")
    if args.sim:
        invoke(report, "seen", tmp / "words" / "simulation", "--sim", args.sim, "--source", source,
               *deposit)


def instance_array(args, tmp):
    """Registers in an array of instances with two dimensions and in modules bound to it."""
    source = tmp / "cells.sv"
    source.write_text("""module cell_(input logic clk, d, output logic q);
  always_ff @(posedge clk) q <= d;
endmodule
module last(input logic clk, d);
  logic was; always_ff @(posedge clk) was <= d;
endmodule
module cells(input logic clk, input logic [3:0] d);
  wire [3:0] q;
  cell_ u[1:0][-1:0](.clk, .d(d), .q(q));
  seen: cover property (@(posedge clk) q == 5 ##1 u[1][0].q && !u[0][-1].q && u[0][0].l.was);
endmodule
bind cell_ last l(.clk, .d(q));
""")
    result = subprocess.run([args.native, "--details", "cells", "4", source, tmp / "cells"],
                            text=True, capture_output=True, timeout=15)
    check(result.returncode == 0, result)
    report = tmp / "cells" / "report.json"
    signals = json.loads(report.read_text())["signals"]
    states = [name for name, meta in signals.items() if meta["kind"] == "state"]
    paths = [f"u[{i}][{j}]" for i in (0, 1) for j in (-1, 0)]
    check(sorted(states) == sorted(f"{path}.{name}" for path in paths for name in ("q", "l.was")),
          states)
    deposit = [arg for name in states for arg in ("--deposit", name)]
    invoke(report, "seen", tmp / "cells" / "export", *deposit)
    compiles(args.native, source, tmp / "cells" / "export")
    if args.sim:
        invoke(report, "seen", tmp / "cells" / "simulation", "--sim", args.sim, "--source", source,
               *deposit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path)
    parser.add_argument("--count", type=int, default=40)
    args = parser.parse_args()
    failure_scopes()
    generated_waveforms(args.count)
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        induction_replay(args, tmp)
        invariant_replay(args, tmp)
        deposit_types(args, tmp)
        input_types(args, tmp)
        packed_types(args, tmp)
        tables(args, tmp)
        child_memory(args, tmp)
        instance_array(args, tmp)
        child = tmp / "child.sv"
        child.write_text("""module branch(input logic clk, x, output logic q);
  always_ff @(posedge clk) q <= !x;
  ap_copy: assert property (@(posedge clk) 1'b1 |=> q == $past(x));
endmodule
module outer(input logic clk, x);
  wire observed;
  branch u(clk, x, observed);
endmodule
""")
        immediate = tmp / "immediate.sv"
        immediate.write_text("""module sampled(input logic clk, x);
  logic q = 0;
  always @(posedge clk) begin : monitor
    q <= x;
    before_write: assert (!q);
    seen: cover (q);
  end
endmodule
""")
        for name, sv, label in [
            ("shift", ROOT / "examples/shift.sv", "cp_pattern"),
            ("toggle", ROOT / "examples/toggle.sv", "cp_high"),
            ("ram", ROOT / "examples/ram.sv", "cp_read"),
            ("outer", child, "u.ap_copy"),
            ("sampled", immediate, "monitor.before_write"),
        ]:
            folder = tmp / name
            r = subprocess.run([args.native, "--details", name, "7", sv, folder],
                               capture_output=True, timeout=15)
            check(r.returncode == int(name in ("outer", "sampled")), r)
            report = folder / "report.json"
            data = json.loads(report.read_text())
            goal, = [p for p in data["properties"] if p["id"] == label]
            dest = folder / "export"
            deposit = {"toggle": ["--deposit", "q"], "outer": ["--deposit", "observed"]}.get(name, [])
            if name == "ram":
                deposit = ["--deposit", "mem"]
            invoke(report, label, dest, *deposit)
            wave = (dest / "witness.vcd").read_text()
            check_wave(wave, data["signals"], goal["trace"], [name])
            bench = (dest / "stimulus.sv").read_text()
            check(("force {dut.q} " in bench) == (name == "toggle"), bench)
            check(("force {dut.u.q} " in bench) == (name == "outer"), bench)
            compiles(args.native, sv, dest)
            if name == "ram":
                check(bench.count(" = dut.mem[") == 4 and bench.count("  {dut.mem[") == 4 and
                      "force" not in bench, bench)
                check(goal["sample"] == 1 and goal["trace"][0]["we"] == 1, goal)
            invoke(report, label, dest, code=2)
            check((dest / "stimulus.sv").read_text() == bench, "overwrote existing output")
            if name == "shift":
                check("b1011 s2\n#45\n1c" in wave and "#50\n0c" in wave, wave)
                bad_reports(tmp, data)
            if args.sim:
                sim = ["--sim", args.sim, "--source", sv]
                invoke(report, label, folder / "simulation", *sim, *deposit)
                if name == "toggle":
                    invoke(report, label, folder / "unknown", *sim, code=1)
                if name == "shift":
                    goal["trace"][2]["history"] = "1111"
                    edited = folder / "edited.json"
                    edited.write_text(json.dumps(data))
                    error = invoke(edited, label, folder / "mismatch", *sim, code=1)
                    check("sample 2 history" in error.stderr, error)
                if name == "outer":
                    # Same failing line and timestamp, different label.
                    child.write_text(child.read_text().replace("ap_copy", "ap_other"))
                    invoke(report, label, folder / "other", *sim, code=1)
    print("checked five BMC exports, two base failures, two failures of an invariant search, "
          f"{args.count} generated waves and negative cases" + (" with simulation" if args.sim else ""))


if __name__ == "__main__":
    main()
