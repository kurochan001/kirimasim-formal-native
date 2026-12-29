# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check per-goal solver counters and ensure profiling preserves bounded results."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check

EXE = Path(sys.argv[1]).resolve()
CONTRACTS = Path(__file__).resolve().parents[1] / "examples/contracts.sv"


def run(folder, name, args, expected, source=CONTRACTS, depth=5):
    def invoke(suffix, *extra):
        out = folder / (name + suffix)
        proc = subprocess.run([EXE, *args, *extra, "contracts", str(depth), source, out],
                              text=True, capture_output=True, timeout=30)
        check(proc.returncode == expected, proc)
        return json.loads((out / "report.json").read_text())

    plain = invoke("-plain", "--details")
    measured = invoke("-measured", "--profile")
    profile = measured.pop("profile")
    check(plain == measured and "profile" not in plain, (plain, measured))
    ids = {p["id"] for p in plain["properties"]}
    check(profile.keys() == ({"properties", "antecedents"} if "--antecedents" in args
                             else {"properties"}), profile)
    for mode, section in profile.items():
        if mode == "antecedents":
            ids = {p["id"] for p in plain["properties"] if "antecedent" in p}
        check(section["goals"].keys() == ids, section)
        for metrics in [section["shared"], *section["goals"].values()]:
            check(all(type(x) is int and x >= 0 for x in metrics.values()), metrics)
            check(metrics["elapsed_us"] >= metrics["solver_us"], metrics)
            check(metrics["attempts"] >= metrics["queries"], metrics)
            if "slowest_sample" in metrics:
                check(metrics["slowest_sample"] < depth and
                      metrics["longest_us"] <= metrics["elapsed_us"], metrics)
    return profile


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    both = run(root, "both", ["--antecedents", "--check-assumptions-below-top"], 1)
    goals = both["properties"]["goals"]
    check(both["properties"]["shared"]["queries"] == 5, both)
    check(goals["u.has_word"]["slowest_sample"] == 0, both)
    check(goals["u.empty_after_read"]["queries"] == 4, both)
    check(goals["u.empty_after_read"]["rlimit_count"] > 0, both)
    check(set(both["antecedents"]["goals"]) == {"u.has_word", "u.empty_after_read"}, both)
    only = run(root, "cover", ["--goals", "cover", "--skip", "u.empty_after_read"], 0)
    check(set(only["properties"]["goals"]) == {"can_read"}, only)

    source = root / "early.sv"
    source.write_text("""module contracts(input logic clk, x);
      env: assume property (@(posedge clk) 1'b0);
      missed: assert property (@(posedge clk) x);
    endmodule
""")
    early = run(root, "early", ["--antecedents"], 2, source)
    check(early["properties"]["shared"]["queries"] == 1, early)
    missed = early["properties"]["goals"]["missed"]
    check(not any(missed.values()) and "slowest_sample" not in missed, early)
    check(early["antecedents"]["goals"] == {}, early)
    # The benchmark must retain one complete run per executable, even for repeats.
    bench = Path(__file__).with_name("bench.py")
    for mode, repeat in ((["--quick"], 1), (["--repeat", "2"], 2)):
        output = root / f"bench-{repeat}.json"
        proc = subprocess.run([sys.executable, "-B", bench, EXE, "--against", EXE,
                               "--profile", "--only", "^toggle", *mode, "--out", output],
                              text=True, capture_output=True, timeout=60)
        check(proc.returncode == 0 and "heaviest goal" in proc.stdout, proc)
        stats = json.loads(output.read_text())
        check(stats["repeat"] == repeat and len(stats["cases"]) == 1, stats)
        rows = stats["cases"]["toggle @256"]
        check(len(rows) == 2, rows)
        for row in rows:
            saved = row["profile"]
            check(saved["shared"]["queries"] > 0 and set(saved["goals"]) ==
                  {"ap_flip", "ap_pause", "cp_high"}, saved)

    for args in (["--profile"], ["--induct", "a"], ["--k-induct", "a"],
                 ["--find-invariant", "a"]):
        out = root / "bad"
        pos = ["contracts", "5"] if "--induct" not in args and "--find-invariant" not in args else ["contracts"]
        proc = subprocess.run([EXE, "--profile", *args, *pos, source, out], text=True,
                              capture_output=True, timeout=10)
        check(proc.returncode == 2 and "--profile" in proc.stderr and not out.exists(), proc)
print("checked solver counters, passes, skipped and unvisited goals, and identical verdicts and traces")
