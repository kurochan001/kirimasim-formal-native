# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Enumerate two consecutive selector values independently for sample comparisons."""
import argparse
import itertools
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from combinational import test
from random_diff import check


def expected(old, new):
    return {"$rose": (old & 1) < (new & 1), "$fell": (old & 1) > (new & 1),
            "$stable": old == new, "$changed": old != new}


def generated(exe, rng, width):
    choices = [rng.randrange(1 << width) for _ in range(4)]
    # Guarantee both bit transitions, and a change that leaves the LSB alone.
    choices[0] &= ~1
    choices[1] = choices[0] | 1
    choices[2] = choices[0] ^ (2 if width > 1 else 0)
    left, right = rng.choice([(0, width - 1), (width + 1, 2)])
    signed = rng.choice(["signed", "unsigned"])
    field = f"logic {signed} [{left}:{right}]" if width > 1 else "logic"
    lines = ["module m(input logic clk, input logic [1:0] x);", f"  {field} data;",
             "  always_comb case (x)"]
    for i, value in enumerate(choices):
        key = "default" if i == 3 else f"2'd{i}"
        lines.append(f"    {key}: data = {width}'h{value:x};")
    lines.append("  endcase")
    for i, j in itertools.product(range(4), repeat=2):
        tests = [f"({op}(data) == 1'b{int(result)})"
                 for op, result in expected(choices[i], choices[j]).items()]
        lines.append(f"  ok_{i}_{j}: assert property (@(posedge clk) x == 2'd{i} |=> "
                     f"x != 2'd{j} || ({' && '.join(tests)}));")
    for op in expected(0, 0):
        lines.append(f"  hit_{op[1:]}: assert property (@(posedge clk) 1'b1 |=> !{op}(data));")
    lines.append("endmodule")
    report = test(exe, "\n".join(lines), 1)
    check(len(report["properties"]) == 20, report)
    for prop in report["properties"]:
        if prop["id"].startswith("ok_"):
            check(prop["status"] == "BOUNDED_SAFE", (choices, prop))
        else:
            check(prop.get("sample") == 1, prop)
            values = [choices[int(row["x"], 2)] for row in prop["trace"]]
            check(expected(*values)["$" + prop["id"][4:]], (choices, prop))


def compare_sim(exe, sim):
    tool = Path(__file__).resolve().parents[1] / "tools/replay.py"
    samples = 0
    for first, last in itertools.product(range(4), repeat=2):
        values = expected(first, last)
        lines = ["module m(input logic clk);", f"  logic [0:1] x = 2'd{first};",
                 f"  always_ff @(posedge clk) x <= 2'd{last};"]
        lines += [f"  p_{op[1:]}: assert property (@(posedge clk) 1'b1 |=> {op}(x));"
                  for op in values]
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            source, out = folder / "design.sv", folder / "out"
            source.write_text("\n".join([*lines, "endmodule", ""]))
            result = subprocess.run([exe, "--details", "m", "2", source, out],
                                    capture_output=True, text=True, timeout=30)
            check(result.returncode == 1, result)
            report = out / "report.json"
            data = json.loads(report.read_text())
            for prop in data["properties"]:
                label = prop["id"]
                ok = values["$" + label[2:]]
                check(prop["status"] == ("BOUNDED_SAFE" if ok else "FAILED"), prop)
                if ok:
                    continue
                dest = folder / label
                r = subprocess.run([sys.executable, "-B", tool, report, label, dest,
                                    "--sim", sim, "--source", source],
                                   text=True, capture_output=True, timeout=90)
                log = (dest / "sim.log").read_text()
                check(r.returncode == 0 and log.count("Assertion failed") ==
                      sum(not v for v in values.values()), (first, last, label, log, r.stderr))
                samples += 1
    print(f"verified {samples} assertion failure traces on all 16 transitions")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("count", type=int, nargs="?", default=25)
    parser.add_argument("seed", type=int, nargs="?", default=11)
    parser.add_argument("--sim", type=Path)
    options = parser.parse_args()
    exe, count = options.native.resolve(), options.count
    rng = random.Random(options.seed)
    if options.sim:
        compare_sim(exe, options.sim)
    for _ in range(count):
        generated(exe, rng, rng.choice([1, 2, 3, 4, 8, 33, 65]))
    # The LSB alone determines a rise. A change in a higher bit is allowed.
    data = test(exe, """module m(input logic clk, input logic [0:1] x);
        sticky: assume property (@(posedge clk) 1'b1 |=> !$rose(x) && !$fell(x));
        low: assert property (@(posedge clk) 1'b1 |=> $stable(x[1]));
        any_change: assert property (@(posedge clk) 1'b1 |=> !$changed(x));
        nested: assert property (@(posedge clk) 1'b1 |=> $stable({x[1],!x[1]}));
    endmodule""", 1)
    low, change, nested = data["properties"]
    check(low["status"] == nested["status"] == "BOUNDED_SAFE", data)
    a, b = change["trace"]
    check(change["sample"] == 1 and a["x"][1] == b["x"][1] and a["x"][0] != b["x"][0], data)
    for expr in ("$rose(x)", "$stable(x) |=> x", "x |-> $fell(x)",
                 "x |=> $changed(x, @(posedge clk))", "x |=> $past($rose(x))",
                 "x |=> $fell($past(x))", "x |=> $stable($changed(x))"):
        test(exe, f"module m(input logic clk, x); p: assert property (@(posedge clk) {expr}); "
             "endmodule", 2)
    print(f"{count} designs, {count*16} ordered pairs, sampled functions and rejection cases passed")


if __name__ == "__main__":
    main()
