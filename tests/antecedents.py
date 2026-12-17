# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check earliest activation of implications and guarded procedural assertions."""
import argparse
import json
import subprocess
import tempfile
import sys
from pathlib import Path

import random_diff as rd
from random_diff import check


def run_case(exe, source, depth, code, options=("--antecedents",), *, reject=False):
    with tempfile.TemporaryDirectory() as work:
        sv, out = Path(work) / "design.sv", Path(work) / "out"
        sv.write_text(source)
        res = subprocess.run([exe, *options, "m", str(depth), sv, out],
                             capture_output=True, text=True, timeout=30)
        check(res.returncode == code, (source, res))
        if reject:
            check(not out.exists() and res.stderr.rstrip().splitlines()[-1].startswith(
                "invalid or unsupported: "), res)
            return
        report = json.loads((out / "report.json").read_text())
        check(res.stdout.strip() == report["status"], report)
        return report


def generated(exe, depth):
    states, init, blocks, goals = rd.make_case()
    # An implication with a false consequence fails exactly on activation.
    # For a delayed implication the next sample must be legal as well.
    triggers = [(key, kind, lhs, ("lit", 0), delay)
                for key, kind, lhs, _, delay in goals if kind == "assert" and lhs is not None]
    if not triggers:
        return False
    original = rd.source(states, init, blocks, goals)
    regular, code, stop, props = rd.reference(states, init, blocks, goals, depth)
    cases = [g for g in goals if g[1] == "assume"] + triggers
    expected = rd.reference(states, init, blocks, cases, depth)[3]
    data = run_case(exe, original, depth, code)
    check(data["status"] == regular and data.get("first_illegal", -1) == stop, data)
    for p in data["properties"]:
        key = p["id"]
        check((p["status"], p.get("sample")) == props[key], data)
        if key not in expected:
            check("antecedent" not in p, p)
            continue
        a = p["antecedent"]
        status, t = expected[key]
        check(a["status"] == {"BOUNDED_SAFE": "NOT_REACHED", "INCONCLUSIVE": "INCONCLUSIVE",
                               "FAILED": "REACHED"}[status], (original, p, expected))
        if t is not None:
            delay = next(g[-1] for g in triggers if g[0] == key)
            check(a["sample"] == t - delay and a["completion_sample"] == t and
                  a["checked_samples"] == t + 1 and a["reason"] == "witness", a)
            rd.replay(states, init, blocks, cases, key, t, a["trace"])
        else:
            check(not {"sample", "completion_sample", "trace"}.intersection(a), a)
            check(a["checked_samples"] == (stop if stop >= 0 else depth), a)
    return True


def directed(exe):
    source = """module m(input logic clk, x);
      logic q = 0;
      always @(posedge clk) begin
        q <= 1;
        if (q) begin
          guarded: assert(x || !x);
        end
      end
      live: assert property (@(posedge clk) q |-> 1'b1);
      late: assert property (@(posedge clk) q |=> 1'b1);
      early: assert property (@(posedge clk) !q |=> 1'b0);
      plain_check: assert property (@(posedge clk) x || !x);
      c: cover property (@(posedge clk) x);
    endmodule"""
    for options in (("--antecedents", "--antecedents"), ("--antecedents=1",)):
        run_case(exe, source, 3, 2, options, reject=True)
    for depth in (2, 3, 40):
        primary = run_case(exe, source, depth, 1, ("--details",))
        extra = run_case(exe, source, depth, 1)
        by_id = {p["id"]: p.pop("antecedent") for p in extra["properties"] if "antecedent" in p}
        check(primary == extra, (primary, extra))
        check(set(by_id) == {"guarded", "live", "late", "early"}, by_id)
        for key in ("guarded", "live"):
            check(by_id[key]["sample"] == by_id[key]["completion_sample"] == 1, by_id)
        check(by_id["early"]["sample"] == 0 and by_id["early"]["completion_sample"] == 1, by_id)
        if depth == 2:
            check(by_id["late"] == dict(status="NOT_REACHED", reason="bound_exhausted",
                                         checked_samples=2), by_id)
        else:
            check(by_id["late"]["sample"] == 1 and by_id["late"]["completion_sample"] == 2, by_id)
    dead = source.replace("endmodule", "ok: assume property (@(posedge clk) !q); endmodule")
    report = run_case(exe, dead, 40, 2)
    check(report["first_illegal"] == 1, report)
    for p in report["properties"]:
        if "antecedent" in p:
            check(p["antecedent"] == dict(status="INCONCLUSIVE", reason="inconsistent",
                                           checked_samples=1), p)
    # The only states with active antecedents have no legal successors.
    source = """module m(input logic clk, x);
      logic q = 0;
      always_ff @(posedge clk) q <= x;
      legal: assume property (@(posedge clk) !q);
      now_check: assert property (@(posedge clk) x |-> x);
      next_check: assert property (@(posedge clk) x |=> q);
    endmodule"""
    data = run_case(exe, source, 40, 0)
    now, later = data["properties"]
    check(now["antecedent"]["sample"] == 0 and later["antecedent"]["status"] == "NOT_REACHED", data)


def shared(exe, path):
    sys.path.insert(0, str(path.resolve()))
    import run
    import vacuity

    reached = missed = 0
    for name, (top, flags) in vacuity.CASES.items():
        depth = vacuity.DEPTH
        status, first = run.reference(top, flags, depth)
        with tempfile.TemporaryDirectory() as work:
            sv, out = Path(work) / "design.sv", Path(work) / "out"
            sv.write_text(run.source_for(top, flags))
            res = subprocess.run([exe, "--antecedents", top, str(depth), sv, out],
                                 capture_output=True, text=True, timeout=45)
            check(res.returncode == run.RC[status], (name, res))
            run.inspect(out, "native", top, flags, depth, status, first)
            data = json.loads((out / "report.json").read_text())
        vacuous = vacuity.vacuous_labels(top, flags)
        for p in data["properties"]:
            if p["kind"] != "assert":
                check("antecedent" not in p, p)
                continue
            a = p["antecedent"]
            if p["id"] in vacuous:
                check(a == dict(status="NOT_REACHED", checked_samples=depth,
                                reason="bound_exhausted"), (name, p))
                missed += 1
            else:
                rows = a["trace"]
                check(a["status"] == "REACHED" and a["completion_sample"] == a["sample"] + 1
                      and a["completion_sample"] == len(rows) - 1, (name, p))
                run.checked_frames(top, flags, rows, len(rows))
                check(p["id"] in vacuity.triggers(top, flags, rows[-2]), (name, p))
                reached += 1
    check((reached, missed) == (52, 44), (reached, missed))
    print(f"shared depth {depth}, {reached} reached, {missed} missed within the bound")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=185)
    parser.add_argument("--shared", type=Path)
    options = parser.parse_args()
    if options.shared:
        shared(options.native, options.shared)
    else:
        directed(options.native)
        rd.rng.seed(options.seed)
        count = 0
        while count < options.count:
            count += generated(options.native, rd.rng.choice([2, 3, 5, 6, 40]))
        print(f"{count} generated antecedent checks (seed {options.seed})")


if __name__ == "__main__":
    main()
