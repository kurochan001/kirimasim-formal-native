# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check the initialized base and the arbitrary-state simple path independently."""
import argparse
import itertools
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check


def invoke(exe, text, k, status, *, top="m", label="p", extra=()):
    codes = {"ALL_UNSAT": 0, "BASE_FAILED": 1, "INCONSISTENT": 2, "STEP_SAT": 4, None: 2}
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "dut.sv", Path(tmp) / "proof"
        sv.write_text(text)
        proc = subprocess.run([exe, "--k-induct", label, top, str(k), sv, out, *extra],
                              capture_output=True, text=True, timeout=30)
        check(proc.returncode == codes[status], (proc, text, k, status))
        if status is None:
            check(not out.exists() and proc.stderr.rstrip().splitlines()[-1].startswith(
                "invalid or unsupported: "), proc)
            return
        check(proc.stdout.strip() == status and not (out / "report.json").exists(), proc)
        r = json.loads((out / "k-induction.json").read_text())
        check(r["schema"] == "kirimasim-formal/k-induction/1" and r["status"] == status
              and r["k"] == k and r["target"] == label and r["top"] == top
              and r["simple_path"] is True and r["backend"] == "native", r)
        return r


def generated(exe, rng):
    k = rng.randint(1, 5)
    skip = rng.randrange(2)
    init, bad = rng.randrange(4), rng.randrange(4)
    graph = [[rng.randrange(4), rng.randrange(4)] for _ in range(4)]
    # Every state admits at least one input. Some goals further depend on the input.
    blocked = rng.randrange(4)
    needs_x = rng.randrange(2)
    terms = "\n".join(f"2'd{q}: q <= x ? 2'd{b} : 2'd{a};" for q, (a, b) in enumerate(graph))
    delay = "1'b1 |=> " if skip else ""
    goal = f"q != 2'd{bad}" + (" || !x" if needs_x else "")
    sv = f"""module m(input logic clk, x);
      logic [1:0] q = 2'd{init};
      always_ff @(posedge clk) case(q)
        {terms}
      endcase
      a: assume property (@(posedge clk) !x || q != 2'd{blocked});
      p: assert property (@(posedge clk) {delay}({goal}));
      other: assert property (@(posedge clk) 1'b0);
    endmodule"""

    def fail(q, x):
        return q == bad and (x or not needs_x)

    def paths(length, start, distinct):
        for q0 in start:
            for xs in itertools.product(range(2), repeat=length):
                rows = []
                q = q0
                for x in xs:
                    if (q == blocked and x) or (distinct and any(old == q for old, _ in rows)):
                        break
                    rows.append((q, x))
                    q = graph[q][x]
                else:
                    yield tuple(rows)

    base = set()
    for length in range(1 + skip, k + skip + 1):
        base = {path for path in paths(length, [init], False) if fail(*path[-1])}
        if base:
            break
    step = {path for path in paths(k + 1, range(4), True) if fail(*path[-1]) and
            not any(fail(*row) for row in path[:-1])}
    status = "BASE_FAILED" if base else "STEP_SAT" if step else "ALL_UNSAT"
    r = invoke(exe, sv, k, status)
    check(r["first_sample"] == skip and r["assumptions"] == ["a"], r)
    for name, expected in (("base", base), ("step", step)):
        result = r["checks"][name]
        if not expected:
            check(result["status"] == "UNSAT" and "frames" not in result, (sv, r))
            continue
        check(result["status"] == "SAT", (sv, r))
        got = tuple((int(f["q"], 2), f["x"]) for f in result["frames"])
        check(got in expected, (sv, got, expected))
        if name == "base":
            check(result["sample"] == len(got) - 1, result)
    return status


def directed(exe):
    simple = """module m(input logic clk, x);
      logic q = 0;
      always_ff @(posedge clk) q <= q;
      p: assert property (@(posedge clk) !q);
    endmodule"""
    # A repeated register state cannot be made distinct by toggling its input.
    for k in (1, 2, 255):
        r = invoke(exe, simple.replace("!q", "!q || x"), k, "ALL_UNSAT")
        check(r["checks"]["step"]["status"] == "UNSAT", r)
    invoke(exe, """module m(input logic clk, x);
        p: assert property (@(posedge clk) x || !x);
    endmodule""", 1, "ALL_UNSAT")
    broken = simple.replace("q <= q", "q <= 1'b1")
    check(invoke(exe, broken, 1, "STEP_SAT")["checks"]["base"]["status"] == "UNSAT", broken)
    check(invoke(exe, broken, 2, "BASE_FAILED")["checks"]["base"]["sample"] == 1, broken)
    contradiction = broken.replace("endmodule", """
      gate: assume property (@(posedge clk) !q);
      endmodule""")
    r = invoke(exe, contradiction.replace("clk) !q);", "clk) q);", 1), 2, "INCONSISTENT")
    check(r["first_illegal"] == 1 and r["checks"]["base"]["sample"] == 0, r)
    r = invoke(exe, contradiction, 2, "INCONSISTENT")
    check(r["first_illegal"] == 1 and r["checks"]["base"]["status"] == "INCONCLUSIVE", r)
    for extra in (["--invariant", "q"], ["--antecedents"], ["--induct", "p"],
                  ["--k-induct", "p"]):
        invoke(exe, simple, 1, None, extra=extra)
    for k in (0, -1, 256, "1x"):
        invoke(exe, simple, k, None)
    for text in (simple.replace("!q", "x |=> q"), simple.replace("!q", "1'b1 |=> $past(q)"),
                 simple.replace("!q", "1'b1 |=> (!q || $rose(x))"),
                 simple.replace("!q", "1'b1 ##1 !q"), simple.replace("assert", "cover"),
                 simple.replace("endmodule",
                                "a: assume property (@(posedge clk) x |=> q); endmodule")):
        invoke(exe, text, 2, None)
    invoke(exe, simple, 1, None, label="unknown")


def shared_guard(exe, root):
    sys.path.insert(0, str(root.resolve()))
    import induction
    import run

    for mutant in (False, True):
        graph = induction.graph(mutant)
        source = run.source_for("guard", ("ESCAPE",) if mutant else ())
        for k in (1, 2, 3):
            failure = graph["first_bad"]
            steps = graph.get(f"step{k}_failures", [])
            status = ("BASE_FAILED" if failure is not None and failure <= k else
                      "STEP_SAT" if steps else "ALL_UNSAT")
            r = invoke(exe, source, k, status, top="guard", label="ap_safe")
            check(r["first_sample"] == 1, r)
            if status == "STEP_SAT":
                frames = r["checks"]["step"]["frames"]
                check([2*f["hi"] + f["lo"] for f in frames] in steps, (graph, r))
            if status == "BASE_FAILED":
                base = r["checks"]["base"]
                check(base["sample"] == failure and base["frames"][0]["rst_n"] == 0, r)
                check([2*f["hi"] + f["lo"] for f in base["frames"][1:]] == [0, 1, 3], r)
            print("escape" if mutant else "control", k, status)


def main():
    from collections import Counter
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--shared", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=505)
    args = parser.parse_args()
    if args.shared:
        shared_guard(args.native, args.shared)
        return
    directed(args.native)
    rng = random.Random(args.seed)
    counts = Counter(generated(args.native, rng) for _ in range(args.count))
    print(args.count, "k-induction designs and all satisfying traces checked", dict(counts))


if __name__ == "__main__":
    main()
