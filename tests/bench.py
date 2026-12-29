# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Measure run time and peak memory on circuits of several sizes and depths.

Every run also compares its verdicts with the expected ones, so a faster checker
that is wrong does not pass. With --against, two executables take turns, and the
last column is the cost of the first divided by that of the second.

The cost is the number of instructions on macOS with Python 3.13 or later and the
CPU time elsewhere. On a busy machine the CPU time of equal runs can differ by half,
for example because some cores are slower, while the instructions differ by about
1 % at most in all but the shortest runs. The tables show the smallest value of all
repeats. "spread" is the largest cost divided by the smallest.

Use --profile for bounded cases only. The last column names the goal that did
the most solver work in the cheapest run of the first executable. With --out,
each executable also records that run's complete profile in the JSON table.
"""
import argparse
import ctypes
import json
import os
import platform
import re
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections import namedtuple
from pathlib import Path

from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
# The instructions can only be read between the end of a process and the wait for it.
COUNTS = sys.platform == "darwin" and hasattr(os, "waitid")
COST = "instructions" if COUNTS else "cpu_s"

# args stand before the source. expected maps each label to its verdict and sample, or
# is the status of a proof. quick marks the cases that CTest runs.
Case = namedtuple("Case", "name source args expected quick", defaults=(False,))


def fifo(words, width):
    """A circular buffer against a shift register. The memory makes the check hard."""
    a = words.bit_length() - 1
    return f"""module fifo(input logic clk, push, pop, input logic [{width - 1}:0] d);
  logic [{width - 1}:0] mem [0:{words - 1}];
  logic [{width - 1}:0] line [0:{words - 1}];
  logic [{a}:0] wr = 0, rd = 0, n = 0;
  logic do_push, do_pop;
  always_comb do_push = push && n != {words};
  always_comb do_pop = pop && n != 0;
  always_ff @(posedge clk) begin
    if (do_push) begin
      mem[wr[{a - 1}:0]] <= d;
      wr <= wr + 1;
    end
    if (do_pop) begin
      rd <= rd + 1;
      for (int i = 0; i < {words - 1}; i++) line[i] <= line[i + 1];
    end
    if (do_push) begin
      if (do_pop) line[n[{a - 1}:0] - {a}'d1] <= d;
      else line[n[{a - 1}:0]] <= d;
    end
    n <= n + {a + 1}'(do_push) - {a + 1}'(do_pop);
  end
  same: assert property (@(posedge clk) n != 0 |-> mem[rd[{a - 1}:0]] == line[0]);
  count: assert property (@(posedge clk) n == wr - rd);
  limit: assert property (@(posedge clk) n <= {words});
  full: cover property (@(posedge clk) n == {words});
  wrap: cover property (@(posedge clk) rd == {words} && n != 0);
endmodule
"""


def arbiter(n):
    """A round-robin arbiter: wide control logic and a cover that needs eight grants."""
    return f"""module arbiter(input logic clk, input logic [{n - 1}:0] req);
  logic [{n - 1}:0] grant = 0, mask = 0, served = 0;
  logic [{n - 1}:0] high, pick;
  always_comb high = req & mask;
  always_comb pick = high != 0 ? high & (~high + 1'b1) : req & (~req + 1'b1);
  always_ff @(posedge clk) begin
    grant <= pick;
    served <= served | pick;
    if (pick != 0) mask <= ~(pick | (pick - 1'b1));
  end
  one: assert property (@(posedge clk) (grant & (grant - 1'b1)) == 0);
  asked: assert property (@(posedge clk) 1'b1 |=> (grant & ~$past(req)) == 0);
  busy: assert property (@(posedge clk) req != 0 |=> grant != 0);
  eight: cover property (@(posedge clk) &served[7:0]);
endmodule
"""


def target(i):
    return 5 * i % 4 + 1


def lanes(n):
    """Independent counters with goals of their own. No goal needs more than one lane."""
    text = [f"module lanes(input logic clk, input logic [{n - 1}:0] en, up);"]
    for i in range(n):
        top = 9 + i % 6
        text.append(f"""  logic [3:0] a{i} = 0;
  always_ff @(posedge clk)
    if (en[{i}]) begin
      if (up[{i}]) a{i} <= a{i} == {top} ? 0 : a{i} + 1;
      else a{i} <= a{i} == 0 ? {top} : a{i} - 1;
    end
  low{i}: assert property (@(posedge clk) a{i} <= {top});
  hit{i}: cover property (@(posedge clk) a{i} == {target(i)});""")
    return "\n".join(text) + "\nendmodule\n"


def deep(n, width):
    """The only failure needs n steps, so the search has to go that deep."""
    return f"""module deep(input logic clk, en, input logic [{width - 1}:0] d);
  logic [15:0] n = 0;
  logic [{width - 1}:0] sum = 0;
  always_ff @(posedge clk) if (en) begin n <= n + 1; sum <= sum + d; end
  late: assert property (@(posedge clk) !(n == {n} && sum == {width}'d77));
endmodule
"""


def pipeline(stages, width):
    """Data that passes through several stages and is checked after a fixed delay."""
    w, last = width - 1, stages - 1
    return f"""module pipeline(input logic clk, input logic [{w}:0] a, b);
  logic [{w}:0] x [0:{last}];
  logic [{w}:0] y [0:{last}];
  logic [{w}:0] z [0:{last}];
  always_ff @(posedge clk) begin
    x[0] <= a + b;
    y[0] <= a;
    z[0] <= b;
    for (int i = 1; i < {stages}; i++) begin
      x[i] <= x[i - 1] + {width}'(i);
      y[i] <= y[i - 1];
      z[i] <= z[i - 1] + {width}'(i);
    end
  end
  sum: assert property (@(posedge clk) 1'b1 |-> ##{stages} x[{last}] == y[{last}] + z[{last}]);
  kept: assert property (@(posedge clk) a == 5 |-> ##{stages} y[{last}] == 5);
endmodule
"""


def timers(n, width):
    """Counters with an asynchronous reset and checks that it cancels."""
    text = [f"module timers(input logic clk, rst_n, input logic [{n - 1}:0] load,",
            f"              input logic [{width - 1}:0] v);"]
    for i in range(n):
        text.append(f"""  logic [{width - 1}:0] left{i} = 0;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) left{i} <= 0;
    else if (load[{i}]) left{i} <= v;
    else if (left{i} != 0) left{i} <= left{i} - 1;
  start{i}: assert property (@(posedge clk) disable iff (!rst_n)
    load[{i}] |=> left{i} == $past(v));
  stop{i}: assert property (@(posedge clk) disable iff (!rst_n)
    left{i} == 1 && !load[{i}] |=> left{i} == 0);""")
    return "\n".join(text) + "\nendmodule\n"


def queues(n):
    """Several queues with their own goals. A reset, a stall and the data connect them."""
    text = [f"""module queues(input logic clk, rst, stall, input logic [{n - 1}:0] req, pop,
              input logic [7:0] d);
  logic [{n - 1}:0] grant = 0, mask = 0;
  logic [{n - 1}:0] high, pick;
  always_comb high = req & mask;
  always_comb pick = high != 0 ? high & (~high + 1'b1) : req & (~req + 1'b1);
  always_ff @(posedge clk or posedge rst)
    if (rst) begin
      grant <= 0;
      mask <= 0;
    end else if (!stall) begin
      grant <= pick;
      if (pick != 0) mask <= ~(pick | (pick - 1'b1));
    end
  one: assert property (@(posedge clk) (grant & (grant - 1'b1)) == 0);"""]
    for i in range(n):
        text.append(f"""  logic [7:0] mem{i} [0:3];
  logic [2:0] wr{i} = 0, rd{i} = 0, n{i} = 0;
  logic [3:0] age{i} = 0;
  wire push{i} = req[{i}] && n{i} != 4 && !stall;
  wire pop{i} = pop[{i}] && n{i} != 0;
  always_ff @(posedge clk) if (push{i}) mem{i}[wr{i}[1:0]] <= d;
  always_ff @(posedge clk or posedge rst)
    if (rst) begin
      wr{i} <= 0;
      rd{i} <= 0;
      n{i} <= 0;
      age{i} <= 0;
    end else begin
      if (push{i}) wr{i} <= wr{i} + 1;
      if (pop{i}) rd{i} <= rd{i} + 1;
      n{i} <= n{i} + 3'(push{i}) - 3'(pop{i});
      age{i} <= n{i} == 0 ? 0 : age{i} == 15 ? 15 : age{i} + 1;
    end
  count{i}: assert property (@(posedge clk) n{i} == 3'(wr{i} - rd{i}));
  limit{i}: assert property (@(posedge clk) n{i} <= 4);
  young{i}: assert property (@(posedge clk) disable iff (rst) n{i} == 0 |=> age{i} <= 1);
  data{i}: assert property (@(posedge clk) disable iff (rst)
    push{i} && n{i} == 0 |=> mem{i}[rd{i}[1:0]] == $past(d));
  full{i}: cover property (@(posedge clk) n{i} == 4);""")
    return "\n".join(text) + "\nendmodule\n"


def buffer(words):
    """A large memory beside the logic that most of the goals are about."""
    return f"""module buffer(input logic clk, push, input logic [31:0] d,
              input logic [{words.bit_length() - 2}:0] to, from);
  logic [31:0] mem [{words}], q;
  logic [3:0] n = 0;
  always_ff @(posedge clk) begin
    if (push) mem[to] <= d;
    if (push && n != 9) n <= n + 1;
    q <= mem[from];
  end
  limit: assert property (@(posedge clk) n <= 9);
  five: cover property (@(posedge clk) n == 5);
  eight: cover property (@(posedge clk) n == 8 && !push);
  keeps: assert property (@(posedge clk) !push |=> $stable(mem[0]));
endmodule
"""


def ram(words):
    """What is read is what was written last, for any address."""
    index = f"logic [{words.bit_length() - 2}:0]"
    return f"""module ram(input logic clk, we, input {index} a, b, input logic [31:0] d);
  logic [31:0] mem [{words}], q, last;
  {index} at;
  logic seen = 0;
  always_ff @(posedge clk) begin
    if (we) mem[a] <= d;
    q <= mem[b];
    if (we) begin
      last <= d;
      at <= a;
      seen <= 1;
    end
  end
  keeps: assert property (@(posedge clk) seen && b == at |=> q == $past(last));
  two: cover property (@(posedge clk) we && d == 7 ##1 we && a != at && d == 9
    ##1 !we && b == $past(a, 2) ##1 q == 7);
endmodule
"""


def decoder(rows):
    """A table with thousands of values, which is easy for a SAT solver only."""
    items = "\n".join(f"      16'd{i * 7}: y = 8'd{i * 37 % 200};" for i in range(rows))
    return f"""module decoder(input logic clk, input logic [15:0] a);
  logic [7:0] y, q = 0;
  always_comb
    case (a ^ {{q, q}})
{items}
      default: y = 0;
    endcase
  always_ff @(posedge clk) q <= y;
  low: assert property (@(posedge clk) q < 200);
  top: cover property (@(posedge clk) q == 199);
endmodule
"""


def bounded(name, source, top, depth, hits=(), quick=False):
    """All goals are safe or covered except those in hits."""
    labels = re.findall(r"^  (\w+): (assert|cover) property", source, re.M)
    hits = dict(hits)
    check(hits.keys() == {label for label, kind in labels if kind == "cover"} |
          ({"late"} & hits.keys()), hits)
    expected = {label: ("BOUNDED_SAFE", None) if label not in hits else
                ("COVERED" if kind == "cover" else "FAILED", hits[label])
                for label, kind in labels}
    return Case(f"{name} @{depth}", source, [top, str(depth)], expected, quick)


def k_induct(name, source, top, k, labels, quick=False):
    args = [part for label in labels for part in ("--k-induct", label)]
    return Case(f"{name} k={k}", source, [*args, top, str(k)], "ALL_UNSAT", quick)


def invariant(name, source, top, label, quick=False):
    return Case(f"{name} {label}", source, ["--find-invariant", label, top], "INVARIANT_FOUND",
                quick)


def cases():
    toggle = (ROOT / "examples/toggle.sv").read_text()
    yield Case("toggle @256", toggle, ["toggle", "256"], {
        "ap_flip": ("BOUNDED_SAFE", None), "ap_pause": ("BOUNDED_SAFE", None),
        "cp_high": ("COVERED", 0)}, True)
    for words, width, depth in ((4, 8, 8), (4, 8, 10), (4, 8, 12), (4, 32, 10), (8, 8, 10)):
        yield bounded(f"fifo {words}x{width}", fifo(words, width), "fifo", depth,
                      {"full": words, "wrap": words + 1}, depth == 8)
    for n in (8, 16, 32):
        yield bounded(f"arbiter {n}", arbiter(n), "arbiter", 12, {"eight": 8}, n == 8)
    for n, depth in ((8, 12), (32, 8), (64, 8), (128, 6), (16, 64)):
        yield bounded(f"lanes {n}", lanes(n), "lanes", depth,
                      {f"hit{i}": target(i) for i in range(n)}, n == 8)
    for n, width in ((20, 8), (40, 8), (40, 32), (60, 8)):
        yield bounded(f"deep {n}x{width}", deep(n, width), "deep", n + 4, {"late": n}, n == 20)
    for stages, width, depth in ((4, 8, 12), (8, 8, 12), (8, 8, 16), (8, 16, 12)):
        yield bounded(f"pipeline {stages}x{width}", pipeline(stages, width), "pipeline", depth,
                      quick=stages == 4)
    for n, depth in ((2, 12), (32, 12), (32, 24)):
        yield bounded(f"timers {n}x8", timers(n, 8), "timers", depth, quick=n == 2)
    for n, depth in ((4, 10), (16, 8)):
        yield bounded(f"queues {n}", queues(n), "queues", depth,
                      {f"full{i}": 4 for i in range(n)})
    for words in (256, 4096):
        yield bounded(f"buffer {words}", buffer(words), "buffer", 12, {"five": 5, "eight": 8},
                      words == 256)
    for words in (16, 1024):
        yield bounded(f"ram {words}", ram(words), "ram", 12, {"two": 3}, words == 16)
    for rows in (200, 1600):
        yield bounded(f"decoder {rows}", decoder(rows), "decoder", 8, {"top": 1}, rows == 200)
    for n, k in ((8, 2), (32, 2), (32, 8)):
        yield k_induct(f"arbiter {n}", arbiter(n), "arbiter", k, ["one", "asked", "busy"], n == 8)
    # Many assertions that hold together, each about a small part of the design.
    yield k_induct("lanes 64", lanes(64), "lanes", 8, [f"low{i}" for i in range(64)])
    for n in (4, 16):
        yield k_induct(f"queues {n}", queues(n), "queues", 2,
                       [f"{goal}{i}" for i in range(n) for goal in ("count", "limit")], n == 4)
    yield k_induct("decoder 1600", decoder(1600), "decoder", 2, ["low"])
    yield invariant("decoder 800", decoder(800), "decoder", "low")
    for words, width in ((4, 8), (16, 8)):
        yield invariant(f"fifo {words}x{width}", fifo(words, width), "fifo", "count", words == 4)
    yield invariant("arbiter 16", arbiter(16), "arbiter", "one")
    yield invariant("lanes 32", lanes(32), "lanes", "low3")
    for goal in ("count3", "one"):
        yield invariant("queues 16", queues(16), "queues", goal)


def instructions(pid):
    """Count the instructions of a process that has ended but was not waited for."""
    # struct rusage_info_v4 of <sys/resource.h> as 64-bit words. Word 31 is ri_instructions.
    words = (ctypes.c_uint64 * 64)()
    check(ctypes.CDLL(None).proc_pid_rusage(pid, 4, words) == 0, "proc_pid_rusage")
    return words[31]


def measure(exe, case, timeout, profile=False):
    """Run once. Return the measured values and the report."""
    with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as log:
        sv, out = Path(tmp) / "dut.sv", Path(tmp) / "out"
        sv.write_text(case.source)
        # A slow machine should take longer, not give up. Older versions know this option.
        command = [exe, "--query-timeout-ms", str(1000 * timeout), *case.args, sv, out]
        if profile:
            command.insert(1, "--profile")
        start = time.monotonic()
        proc = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=log)
        timer = threading.Timer(timeout, proc.kill)
        timer.start()
        count = {}
        if COUNTS:
            os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)
            count["instructions"] = instructions(proc.pid)
        # Only wait4 tells the use of this process alone.
        _, status, usage = os.wait4(proc.pid, 0)
        elapsed = time.monotonic() - start
        timer.cancel()
        proc.returncode = os.waitstatus_to_exitcode(status)
        log.seek(0)
        check(elapsed < timeout, f"{case.name}: no result after {timeout} s")
        check(proc.returncode in (0, 1), (case.name, proc.returncode, elapsed, log.read().decode()))
        report, = [json.loads(path.read_text()) for path in out.glob("*.json")]
        # Linux counts in units of 1024 bytes, macOS in bytes.
        memory = usage.ru_maxrss / (2**20 if sys.platform == "darwin" else 2**10)
        values = {"cpu_s": usage.ru_utime + usage.ru_stime, "elapsed_s": elapsed,
                  "memory_mib": memory}
        return values | count, report


def verify(case, report):
    if isinstance(case.expected, str):
        check(report["status"] == case.expected, (case.name, report))
        return
    found = {p["id"]: (p["status"], p.get("sample")) for p in report["properties"]}
    check(found == case.expected, (case.name, found, case.expected))


def compare(exes, selected, repeat, timeout, profile=False):
    """Yield for each case and executable the smallest values and the spread."""
    for case in selected:
        runs = [[] for _ in exes]
        for turn in range(repeat):
            # Change the order, so that a slow moment does not always hit the same one.
            for i in range(len(exes))[::-1 if turn % 2 else 1]:
                values, report = measure(exes[i], case, timeout, profile)
                verify(case, report)
                if profile:
                    metrics = report["profile"]["properties"]
                    check(metrics["goals"].keys() == case.expected.keys(), case.name)
                    values["profile"] = metrics
                runs[i].append(values)
        rows = []
        for values in runs:
            row = {key: min(value[key] for value in values) for key in values[0] if key != "profile"}
            if profile:
                # Keep the counters of one real run together.
                row["profile"] = min(values, key=lambda v: v[COST])["profile"]
            cost = [value[COST] for value in values]
            rows.append(row | {"spread": max(cost) / min(cost)})
        yield case, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--against", type=Path, help="another version to compare with")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="regular expression for the names")
    parser.add_argument("--quick", action="store_true", help="run the small cases once")
    parser.add_argument("--timeout", type=int, default=120, help="seconds for one run")
    parser.add_argument("--profile", action="store_true", help="measure per-goal work on bounded cases only")
    parser.add_argument("--out", type=Path, help="write the results as JSON")
    args = parser.parse_args()
    exes = [exe.resolve() for exe in (args.exe, args.against) if exe]
    selected = [case for case in cases()
                if re.search(args.only, case.name) and (case.quick or not args.quick)
                and not (args.profile and isinstance(case.expected, str))]
    check(selected and args.repeat > 0, "nothing to measure")

    print(f"{'case':<20}{'CPU s':>8}{'10^9 instr':>12}{'spread':>8}{'MiB':>6}" +
          "   ratio" * bool(args.against) + "   heaviest goal (rlimit)" * args.profile)
    results, ratios = {}, []
    repeat = 1 if args.quick else args.repeat
    for case, rows in compare(exes, selected, repeat, args.timeout, args.profile):
        row = rows[0]
        count = f"{row['instructions'] / 1e9:.3f}" if "instructions" in row else "-"
        line = (f"{case.name:<20}{row['cpu_s']:8.3f}{count:>12}{row['spread']:8.3f}"
                f"{row['memory_mib']:6.0f}")
        if args.against:
            ratios.append(row[COST] / rows[1][COST])
            line += f"{ratios[-1]:8.3f}"
        if args.profile:
            goals = row["profile"]["goals"]
            name = max(goals, key=lambda label: goals[label]["rlimit_count"])
            line += f"   {name} ({goals[name]['rlimit_count']})"
        print(line, flush=True)
        results[case.name] = rows
    total = sum(rows[0]["cpu_s"] for rows in results.values())
    print(f"{len(results)} cases with the expected verdicts, {total:.1f} s of CPU time" +
          (f", ratio {statistics.geometric_mean(ratios):.3f} (geometric mean)" if ratios else ""))
    if args.out:
        versions = [subprocess.run([exe, "--version"], capture_output=True, text=True,
                                   check=True).stdout.strip() for exe in exes]
        args.out.write_text(json.dumps({"versions": versions, "machine": platform.platform(),
                                        "repeat": repeat, "cases": results}, indent=2) + "\n")


if __name__ == "__main__":
    main()
