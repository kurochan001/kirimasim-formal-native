# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check assumptions as goals and compare with the same checks written as assertions."""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check

ROOT = Path(__file__).resolve().parents[1]
BELOW = "--check-assumptions-below-top"
CHECK = "--check-assumption"
KEEP = "--keep-assumption"


def run(exe, source, *args, reject=False, sim=None):
    with tempfile.TemporaryDirectory() as work:
        src, out = Path(work) / "design.sv", Path(work) / "out"
        src.write_text(source)
        p = subprocess.run([exe, *args, src, out], capture_output=True, text=True, timeout=60)
        if reject:
            check(p.returncode == 2 and "invalid or unsupported:" in p.stderr
                  and not out.exists(), p)
            return
        check(p.returncode in (0, 1) and out.exists(), (p, source))
        path, = out.glob("*.json")
        data = json.loads(path.read_text())
        check(data["status"] == p.stdout.strip(), (p, data))
        if sim:
            result = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py", path,
                                     "u.has_word", out / "replay", "--sim", sim, "--source", src],
                                    text=True, capture_output=True, timeout=60)
            check(result.returncode == 0 and "u.has_word at sample 0" in result.stdout, result)
        return data


def buffer(exe, sim):
    source = (ROOT / "examples/contracts.sv").read_text()
    label = "u.has_word"
    named = [CHECK, label]
    normal = run(exe, source, "contracts", "5")
    check(normal["assumptions"] == [label] and normal["status"] == "BOUNDED_SAFE"
          and "checked_assumptions" not in normal, normal)
    for fixed in (False, True):
        design = source.replace("= request;", "= request && full;") if fixed else source
        for mode, expected in (
                (["--antecedents", "contracts", "5"], "BOUNDED_SAFE" if fixed else "FAILED"),
                (["--k-induct", "u.empty_after_read", "contracts", "2"],
                 "ALL_UNSAT" if fixed else "BASE_FAILED"),
                (["--find-invariant", "u.empty_after_read", "contracts"],
                 "INVARIANT_FOUND" if fixed else "FAILED")):
            bounded = mode[0] == "--antecedents"
            manual = run(exe, design.replace("assume property", "assert property"),
                         *([] if bounded else [mode[0], label]), *mode)
            for opts in (named, [BELOW]):
                data = run(exe, design, *opts, *mode, sim=sim if not fixed else None)
                check(data["status"] == manual["status"] == expected
                      and data["checked_assumptions"] == [label] and not data["assumptions"], data)
                if bounded:
                    props = {p["id"]: p for p in data["properties"]}
                    check(data["properties"] == manual["properties"] and
                          props[label]["kind"] == "assert", data)
                    if not fixed:
                        check(props[label]["sample"] == props[label]["antecedent"]["sample"] == 0
                              and props["can_read"]["sample"] == 0, data)
                else:
                    check({p["id"] for p in data["targets"]} == {label, "u.empty_after_read"}, data)
    single = run(exe, source, *named, "--k-induct", label, "contracts", "2")
    check(single["target"] == label and single["status"] == "BASE_FAILED", single)


def nested(exe):
    # A dot in the label alone cannot distinguish a block from an instance.
    source = """module part(input logic clk, a);
  env: assume property (@(posedge clk) a);
  assume property (@(posedge clk) a |=> a);
  must: restrict property (@(posedge clk) 1);
  always @(posedge clk) begin : monitor
    guard: assume (a);
  end
endmodule
module wrapper(input logic clk, a);
  part u[2] (.*);
endmodule
module m(input logic clk, a);
  logic started = 0;
  always_ff @(posedge clk) started <= 1;
  if (1) begin : g
    start: assume property (@(posedge clk) !started |-> a);
    wrapper w (.*);
  end
  always @(posedge clk) begin : top_block
    env: assume (started || a);
  end
  same: assert property (@(posedge clk) a);
  seen: cover property (@(posedge clk) !a);
endmodule
"""
    prefix = "g.w.u"
    child = [f"{prefix}[{i}].{name}" for i in range(2)
             for name in ("env", "_assume_1", "monitor.guard")]
    always = ["g.start", "top_block.env", *(f"{prefix}[{i}].must" for i in range(2))]
    data = run(exe, source, BELOW, "m", "4")
    check(sorted(data["assumptions"]) == sorted(always)
          and data["checked_assumptions"] == sorted(child), data)
    props = {p["id"]: p for p in data["properties"]}
    check(all(props[label]["sample"] == 1 for label in [*child, "same", "seen"]), data)
    kept = run(exe, source, BELOW, KEEP, child[0], KEEP + "=" + child[1],
               "--goals=assert", "m", "4")
    check(kept["checked_assumptions"] == sorted(child[2:])
          and sorted(kept["assumptions"]) == sorted(always + child[:2])
          and kept["skipped"] == ["seen"] and kept["status"] == "BOUNDED_SAFE", kept)
    explicit = run(exe, source, CHECK, child[0], CHECK + "=g.start", "--goals=assert", "m", "4")
    check(explicit["checked_assumptions"] == sorted([child[0], "g.start"]) and
          explicit["status"] == "BOUNDED_SAFE", explicit)
    for args in ([CHECK, ""], [CHECK, "same"], [CHECK, "seen"], [CHECK, "missing"],
                 [CHECK, always[-1]], [CHECK, child[0], CHECK, child[0]], [BELOW, BELOW],
                 [KEEP, child[0]], [BELOW, KEEP, "g.start"], [BELOW, KEEP, "other"],
                 [BELOW, KEEP, child[0], CHECK, child[0]], [BELOW, "--skip", child[0]],
                 [BELOW, "--goals", "cover"], [CHECK, child[0], "--goals=cover"]):
        run(exe, source, *args, "m", "4", reject=True)


def first_sample(exe):
    # The parent must meet the child's data contract after reset. Only the environment
    # can guarantee the reset at startup, so keep that constraint on the first sample.
    source = """module sub(input logic clk, reset, send, ready);
  logic started = 0;
  always_ff @(posedge clk) started <= 1;
  power_on: assume property (@(posedge clk) !started |-> reset);
  valid: assume property (@(posedge clk) disable iff (reset) send |-> ready);
endmodule
module m(input logic clk, reset, request, ready);
  wire send = request;
  sub u (.*);
endmodule
"""
    args = (BELOW, KEEP, "u.power_on", "m", "4")
    data = run(exe, source, *args)
    goal, = data["properties"]
    check(data["assumptions"] == ["u.power_on"] and data["checked_assumptions"] == ["u.valid"]
          and goal["sample"] == 1 and goal["trace"][0]["reset"] == 1
          and goal["trace"][1] == {"ready": 0, "request": 1, "reset": 0, "u.started": 1},
          data)
    good = run(exe, source.replace("= request;", "= request && ready;"), *args)
    check(good["status"] == "BOUNDED_SAFE", good)


def scalar(exe):
    source = """module m(input logic clk);
  logic q = 0;
  always_ff @(posedge clk) q <= q;
  a: assume property (@(posedge clk) !q);
  p: assert property (@(posedge clk) !q);
endmodule
"""
    data = run(exe, source, CHECK, "a", "--induct", "a", "m")
    check(data["status"] == "ALL_UNSAT" and data["checked_assumptions"] == ["a"], data)
    run(exe, source, CHECK, "a", "--induct", "p", "m", reject=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--sim", type=Path)
    options = parser.parse_args()
    buffer(options.exe, options.sim)
    nested(options.exe)
    first_sample(options.exe)
    scalar(options.exe)
    print("Checked assumption selection, hierarchy, witnesses, proof targets and invalid options")
