# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check designs with logic that no register, no output of a check and no clock depends on.

The model cannot say what an undriven signal or bit is, and "===" can tell an X from other values.
Both are fine in wires that nothing reads, since no result can show their values. Random designs have
such expressions at random places. The test follows the names itself. The checker must reject a
design exactly if one of them can matter, and otherwise give the same report as for the design
without the logic that nothing reads.
"""
import argparse
import json
import random
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from random_diff import check

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"


GAP, UNKNOWN = "undriven signal: gap", " has no first value"


class Item:
    """What gives a signal its value. "problems" has the start of each message for what the model
    cannot tell. Items with the same block share one always_comb."""
    def __init__(self, name, text, reads, problems=(), block=None):
        self.name, self.text, self.reads = name, text, set(reads)
        self.problems, self.block = problems, block


def term(rng, names):
    """An expression, what it reads, and why the checker would reject it."""
    some = [rng.choice(names) for _ in range(rng.randint(1, 3))]
    text = some[0]
    for n in some[1:]:
        text = f"({text} {rng.choice(['&', '|', '^'])} {n})"
    kind = rng.random()
    if kind < 0.07:
        # Only two of the bits of "gaps" have a driver. An index can select any bit.
        gap = rng.choice(["gap", "gaps[2]", "gaps[b]", "(^gaps[2:1])"])
        return f"({text} ^ {gap})", some, (GAP, UNKNOWN)
    if kind < 0.09:
        return f"({text} ^ {rng.choice(['gaps[1]', '(^gaps[1:0])'])})", some, ()
    if kind < 0.14:
        # The register s has no first value.
        return rng.choice(["(s === {})", "({} !== s)", "known(s, {})"]).format(some[0]), \
            [some[0], "s"], (UNKNOWN,)
    return text, some, ()


def generated(rng):
    names, items = ["a", "b", "q", "r", "s"], []
    wires = [f"w{i}" for i in range(rng.randint(4, 9))]
    while wires:
        kind, n = rng.random(), wires.pop(0)
        text, reads, problems = term(rng, names)
        if kind < 0.5:
            items.append(Item(n, f"assign {n} = {text};", reads, problems))
        elif kind < 0.7:
            items.append(Item(n, f"child u_{n} (.x({text}), .y({n}), .z());", reads, problems))
        else:
            # Each signal of a block depends only on what gives it a value.
            own = [n, *(wires.pop(0) for _ in range(rng.randint(0, min(2, len(wires)))))]
            for k, m in enumerate(own):
                if k:
                    text, reads, problems = term(rng, names)
                body = f"{m} = {text};"
                if rng.random() < 0.5:
                    when, more, second = term(rng, names)
                    body += f" if ({when}) {m} = !{m};"
                    reads, problems = [*reads, *more], problems + second
                items.append(Item(m, body, reads, problems, n))
            names += own[1:]
        names.append(n)
    for n in "qr":
        text, reads, problems = term(rng, names) if rng.random() < 0.3 else (None, None, ())
        if not text:
            text = rng.choice(names)
            reads = [text]
        items.append(Item(n, f"always_ff @(posedge clk) {n} <= {text};", reads, problems))
    items.append(Item("s", "always_ff @(posedge clk) s <= a;", ["a"]))
    goals = [(rng.choice(names), rng.choice(names)) for _ in range(2)]
    return items, goals, rng.choice(names)


def needed(items, goals):
    """The signals that a register or a goal depends on."""
    of = {item.name: item for item in items}
    todo, seen = [*"qrs", *(n for goal in goals for n in goal)], set()
    while todo:
        n = todo.pop()
        if n in of and n not in seen:
            seen.add(n)
            todo += of[n].reads
    return seen


HEAD = """module child(input logic x, output logic y, z);
  wire inner = x === 1'b1;
  assign y = !x, z = inner;
endmodule
module m(input logic clk, a, b, output logic out);
  logic q = 0, r = 1, s, gap;
  logic [3:0] gaps; assign gaps[1:0] = {a, b};
  function automatic logic known(logic v, w); known = v === w; endfunction
"""


def source(items, goals, out):
    lines = [f"  logic {item.name};" for item in items if item.name.startswith("w")]
    blocks = {}
    for item in items:
        if item.block:
            blocks.setdefault(item.block, []).append(item.text)
        else:
            lines.append(f"  {item.text}")
    lines += [f"  always_comb begin {' '.join(body)} end" for body in blocks.values()]
    lines.append(f"  assign out = {out};")
    for i, (x, y) in enumerate(goals):
        lines += [f"  c{i}: cover property (@(posedge clk) {x} ##1 !{x} && {y});",
                  f"  p{i}: assert property (@(posedge clk) {x} |=> {y});"]
    return HEAD + "\n".join([*lines, "endmodule", ""])


def run(exe, text, folder, name, *proof):
    path = folder / f"{name}.sv"
    path.write_text(text)
    out = folder / name
    p = subprocess.run([exe, "--details", *(proof or ("m", "5")), path, out], capture_output=True,
                       text=True, timeout=60)
    return p, json.loads((out / "report.json").read_text()) if out.exists() and not proof else None


def compare(exe, rng, sim, counts):
    items, goals, out = generated(rng)
    alive = needed(items, goals)
    problems = {one for i in items if i.name in alive for one in i.problems}
    text = source(items, goals, out)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        p, report = run(exe, text, tmp, "m")
        if problems == {UNKNOWN}:
            # The checker follows the X, but not when it checks a candidate.
            check(p.returncode in (0, 1, 4), (text, problems, p))
            p, _ = run(exe, text, tmp, "proof", "--k-induct", "p0", "m", "1")
            check(p.returncode in (0, 1, 4), (text, problems, p))
            p, _ = run(exe, text, tmp, "candidate", "--induct", "p0", "m")
        if problems:
            check(p.returncode == 2 and any(one in p.stderr for one in problems), (text, problems, p))
            counts["rejected"] += 1
            return
        check(p.returncode in (0, 1, 4), (text, p))
        counts["accepted, with a problem that nothing reads" if any(i.problems for i in items)
               else "accepted, without a problem"] += 1
        rest = [i if i.name in alive else Item(i.name, f"assign {i.name} = 0;", []) for i in items]
        _, small = run(exe, source(rest, goals, "0"), tmp, "small")
        brief = [(g["id"], g["status"], g.get("sample")) for g in report["properties"]]
        check(brief == [(g["id"], g["status"], g.get("sample")) for g in small["properties"]],
              (text, brief, small))
        for goal in report["properties"]:
            if sim and "trace" in goal:
                again = subprocess.run([sys.executable, "-B", REPLAY, tmp / "m/report.json", goal["id"],
                                        tmp / goal["id"], "--sim", sim, "--source", tmp / "m.sv",
                                        "--deposit", "s"], text=True, capture_output=True, timeout=90)
                check(again.returncode == 0, (text, goal, again.stderr))
                counts["replayed"] += 1


def directed(exe):
    head = "module m(input logic clk, a, output logic o); logic q = 0, s, gap; " \
           "always_ff @(posedge clk) begin s <= a; end "
    for body, message in (
            ("always_ff @(posedge clk or posedge gap) if (gap) q <= 0; else q <= a;",
             "undriven signal: gap"),
            # Without the clocked part only the reset reads the signal.
            ("always_ff @(posedge clk or posedge gap) if (gap) q <= 0;", "undriven signal: gap"),
            ("always_ff @(posedge clk) if (gap) q <= a;", "undriven signal: gap"),
            ("logic [1:0] t; always_ff @(posedge clk) t[s === a] <= a;", "depends on an X"),
            ("logic [3:0] mem [4]; always_ff @(posedge clk) mem[{s === a, a}] <= 1;",
             "depends on an X"),
            ("logic [3:0] big [100000]; always_ff @(posedge clk) big[{s === a, a}] <= 1;", None),
            ("logic l; wire g = clk & l; always_latch if (!clk) l = gap; "
             "always_ff @(posedge g) q <= a;", "undriven signal: gap"),
            ("logic l; wire g = clk & l; always_latch if (!clk) l = gap; "
             "e: cover property (@(posedge g) a);", "undriven signal: gap"),
            ("e: assume property (@(posedge clk) gap);", "undriven signal: gap"),
            ("e: assert property (@(posedge clk) s === a |-> a);", "depends on an X"),
            ("e: assert property (@(posedge clk) a |=> s === a);", "depends on an X"),
            ("e: cover property (@(posedge clk) disable iff (gap) a ##1 a);", "undriven signal: gap"),
            ("e: cover property (@(posedge clk) a ##[1:$] (s === a));", "depends on an X"),
            ("always_ff @(posedge clk) e: assert (s === a);", "depends on an X"),
            ("assign o = $isunknown(s);", None),
            ("wire w = $isunknown(s); e: assert property (@(posedge clk) w);", "depends on an X"),
            ("assign o = gap; wire w = s === o;", None),
            ("logic l; wire g = clk & l; always_latch if (!clk) l = gap;", None),
            ("function automatic logic bad(logic v); logic known = 0; "
             "for (int i = 0; i < 2; i++) known |= v === i[0]; return !known; endfunction "
             "assign o = bad(s);", None)):
        # Only the check of a candidate rejects these.
        proof = ("--induct", "p", "m") if message and "X" in message else ()
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, f"{head} {body} c: cover property (@(posedge clk) a); "
                            "p: assert property (@(posedge clk) 1); endmodule\n", Path(tmp), "m", *proof)
        check(message in p.stderr and p.returncode == 2 if message else p.returncode == 0,
              (body, message, p))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--sim", type=Path, help="replay the witnesses with kirimasim")
    parser.add_argument("--count", type=int, default=150)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe, rng, counts = args.exe.resolve(), random.Random(args.seed), Counter()
    directed(exe)
    for _ in range(args.count):
        compare(exe, rng, args.sim, counts)
    print(", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
