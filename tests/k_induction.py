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


def invoke(exe, text, k, status, *, top="m", label="p", extra=(), sim=None):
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
        if sim and status == "BASE_FAILED":
            tool = Path(__file__).resolve().parents[1] / "tools/replay.py"
            command = [sys.executable, "-B", tool, out / "k-induction.json", label, out / "replay",
                       "--sim", sim, "--source", sv]
            for name, meta in r["signals"].items():
                if meta["kind"] == "state":
                    command.extend(["--deposit", name])
            replay = subprocess.run(command, text=True, capture_output=True, timeout=75)
            check(replay.returncode == 0, (replay, text, r))
        return r


def generated(exe, rng, history=False):
    k = rng.randint(1, 5)
    skip = 1 if history else rng.randrange(2)
    init, bad = rng.randrange(4), rng.randrange(4)
    graph = [[rng.randrange(4), rng.randrange(4)] for _ in range(4)]
    # Every state admits at least one input. Some goals further depend on the input.
    blocked = rng.randrange(4)
    needs_x = rng.randrange(2)
    terms = "\n".join(f"2'd{q}: q <= x ? 2'd{b} : 2'd{a};" for q, (a, b) in enumerate(graph))
    delay = "1'b1 |=> " if skip else ""
    goal = f"q != 2'd{bad}" + (" || !x" if needs_x else "")
    if history:
        delay, triggered = rng.choice([
            ("x |=> ", lambda q, x, nxt, y: x),
            ("1'b1 |=> !$changed(q) || ", lambda q, x, nxt, y: q != nxt),
            ("x ##1 !x |-> ", lambda q, x, nxt, y: x and not y),
            ("1'b1 |=> $past(x) || ", lambda q, x, nxt, y: not x),
            ("q[0] |=> !$rose(x) || ", lambda q, x, nxt, y: q & 1 and not x and y),
        ])
    sv = f"""module m(input logic clk, x);
      logic [1:0] q = 2'd{init};
      always_ff @(posedge clk) case(q)
        {terms}
      endcase
      a: assume property (@(posedge clk) !x || q != 2'd{blocked});
      p: assert property (@(posedge clk) {delay}({goal}));
      other: assert property (@(posedge clk) 1'b0);
    endmodule"""

    def fail(path, t):
        q, x = path[t]
        return (q == bad and (x or not needs_x) and
                (not history or triggered(*path[t-1], q, x)))

    def paths(length, start, distinct):
        for q0 in start:
            for xs in itertools.product(range(2), repeat=length):
                rows = []
                visited = set()
                q = q0
                for x in xs:
                    if q == blocked and x:
                        break
                    # Only the frames before those of the failing check have to differ.
                    if distinct and len(rows) <= k:
                        if q in visited:
                            break
                        visited.add(q)
                    rows.append((q, x))
                    q = graph[q][x]
                else:
                    yield tuple(rows)

    base = set()
    for length in range(1 + skip, k + skip + 1):
        base = {path for path in paths(length, [init], False) if fail(path, length-1)}
        if base:
            break
    end = k + int(history)
    step = {path for path in paths(end + 1, range(4), True) if fail(path, end) and
            not any(fail(path, t) for t in range(int(history), end))}
    status = "BASE_FAILED" if base else "STEP_SAT" if step else "ALL_UNSAT"
    r = invoke(exe, sv, k, status)
    # Cross-check safety without the step's distinct-state rule or any
    # depth limit. Inspect every legal outgoing edge, including back edges.
    if status == "ALL_UNSAT":
        def choices(q):
            return {(q, x) for x in (0, 1) if not (q == blocked and x)}

        seen = set()
        todo = choices(init)
        if not skip:
            check(not any(fail([row], 0) for row in todo), (r, sv))
        while todo:
            row = todo.pop()
            q, x = row
            seen.add(row)
            for nxt in choices(graph[q][x]):
                check(not fail([row, nxt], 1), (r, sv, row, nxt))
                if nxt not in seen:
                    todo.add(nxt)
    check(r["first_sample"] == skip and r["assumptions"] == ["a"], r)
    check(r.get("step_history_samples", 0) == int(history), r)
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
    # At the two observation points q is 1 both times. Requiring the last frame
    # to differ as well would give an unsound ALL_UNSAT at K=1.
    delayed = broken.replace("clk, x", "clk").replace("!q", "q |=> !q")
    r = invoke(exe, delayed, 1, "STEP_SAT")
    check([f["q"] for f in r["checks"]["step"]["frames"]] == [0, 1, 1], r)
    check(invoke(exe, delayed, 2, "BASE_FAILED")["checks"]["base"]["sample"] == 2, delayed)
    # Without registers every path to a failure has a shortest form in the base.
    inputs = """module m(input logic clk, x);
      p: assert property (@(posedge clk) x |=> !x);
    endmodule"""
    for k in (1, 2):
        r = invoke(exe, inputs, k, "BASE_FAILED")
        check(r["checks"]["step"]["status"] == "UNSAT", r)
    # Changing only the inputs does not make a repeated register state distinct.
    for prop in ("x |=> !q", "1'b1 |=> (!$past(q) || $rose(x))", "x ##1 x |-> !q"):
        invoke(exe, simple.replace("!q", prop), 1, "ALL_UNSAT")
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
    for prop, status in (("x |=> ##1 q", "BASE_FAILED"), ("q[*2]", "BASE_FAILED"),
                         ("x |=> ##1 !q", "ALL_UNSAT"), ("1'b1 ##1 !q", "ALL_UNSAT")):
        invoke(exe, simple.replace("!q", prop), 1, status)
    for text in (simple.replace("!q", "!q until x"), simple.replace("assert", "cover"),
                 simple.replace("endmodule",
                                "a: assume property (@(posedge clk) x |=> q); endmodule")):
        invoke(exe, text, 2, None)
    invoke(exe, simple, 1, None, label="unknown")


def shared_guard(exe, root, sim):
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
            r = invoke(exe, source, k, status, top="guard", label="ap_safe", sim=sim)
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
    parser.add_argument("--sim", type=Path, help="replay shared base failures with kirimasim")
    parser.add_argument("--count", type=int, default=60, help="designs per group, with and without history")
    parser.add_argument("--seed", type=int, default=505)
    args = parser.parse_args()
    if args.shared:
        shared_guard(args.native, args.shared, args.sim)
        return
    if args.sim:
        parser.error("--sim requires --shared")
    directed(args.native)
    rng = random.Random(args.seed)
    counts = Counter(generated(args.native, rng) for _ in range(args.count))
    print(args.count, "k-induction designs and all satisfying traces checked", dict(counts))
    counts = Counter(generated(args.native, rng, history=True) for _ in range(args.count))
    print(args.count, "one-sample history designs and all satisfying traces checked", dict(counts))


if __name__ == "__main__":
    main()
