# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check small forms that designs contain beside their logic.

Random designs with registers and resets are written a second time with forms that must not change
anything: reset values from constant wires, branches that a parameter excludes and that have
statements which the checker could not read, nets that get the same constant several times, and
variables whose first value is an expression but that nothing reads. All modes must give the same
report as for the plain design. With --sim the witnesses are replayed.
"""
import argparse
import random
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

from mixed_drivers import results
from moments import Design
from random_diff import check
from skip import run

REPLAY = Path(__file__).resolve().parents[1] / "tools/replay.py"
# None of these can be read if the branch counts.
JUNK = ["{r} <= wide[P + 9];", "{r} <= a / b;", "{r} <= $random;", "gone_{r} <= wide[7];",
        "gone_{r} <= {r}; {r} <= ~gone_{r};", "for (int i = 0; i < b; i++) {r} <= a;",
        "{r} <= #3 a; {r} <= #1 b;", "$finish;"]


def excluded(rng, name, body, junk):
    """The statement body in the branch that the parameter P = 1 selects."""
    junk = rng.choice(junk).replace("{r}", name)
    return rng.choice([
        f"if (P == 1) begin {body} end else begin {junk} end",
        f"if (P != 1 && a) begin {junk} end else begin {body} end",
        f"case (P) 0, 2: begin {junk} end 1: begin {body} end default: ; endcase",
        f"case (P) 1: begin {body} end default: begin {junk} end endcase",
        f"case (1'b1) P == 0: begin {junk} end default: begin {body} end endcase",
        f"if (P > 0) begin if (P > 1) begin {junk} end else begin {body} end end"])


def second(rng, text, plain):
    """The same design with the forms."""
    lines, used, junk = [], Counter(), JUNK[:1] + JUNK[3:5] if plain else JUNK
    written = set()
    for line in text.splitlines():
        match = re.fullmatch(r"( *always_ff @\(.*?\)) (.*)", line)
        if match:
            head, body = match.groups()
            name = re.search(r"(\w+) <=", body)[1]
            written.add(name)
            reset = re.fullmatch(r"if \((\w+)\) (\w+) <= ([01]); else begin (.*) end", body)
            if reset:
                signal, name, value, body = reset.groups()
                if rng.random() < 0.7:
                    wire, used["reset values"] = f"start_{name}", used["reset values"] + 1
                    lines += rng.choice([
                        [f"  wire {wire} = {value};"],
                        [f"  logic {wire}; always_comb {wire} = P == {value};"],
                        [f"  wire [1:0] both_{name} = 2'd{int(value) * 2};",
                         f"  wire {wire}; assign {wire} = both_{name}[P];"],
                        [f"  logic {wire}; always_comb if (P == 1) {wire} = {value}; "
                         f"else {wire} = a;"]])
                    value = wire
                body = body if rng.random() < 0.3 else excluded(rng, name, body, junk)
                line = f"{head} if ({signal}) {name} <= {value}; else begin {body} end"
            else:
                line = f"{head} begin {excluded(rng, name, body, junk)} end"
            used["branches"] += body in line
        match = re.fullmatch(r"( *)assign (\w+) = (.*);", line)
        if match and rng.random() < 0.6:
            # The unused operand cannot be read either.
            line = f"{match[1]}assign {match[2]} = P == 1 ? {match[3]} : wide[P + 8];"
            used["branches"] += 1
        lines.append(line)
    more = ["  localparam P = 1;", "  logic [3:0] wide; assign wide = {4{a}};",
            *(f"  logic gone_{name};" for name in sorted(written))]
    if rng.random() < 0.6:
        value, times = rng.getrandbits(3), rng.randint(2, 4)
        more += ["  wire [2:0] tied;",
                 f"  for (genvar i = 0; i < {times}; i++) assign tied = 3'd{value};"]
        if rng.random() < 0.5:
            more[-1] = (f"  for (genvar i = 0; i < 3; i++) assign tied[i] = 1'(3'd{value} >> i);\n"
                        f"  assign tied[1] = 1'd{value >> 1 & 1};")
        lines = [re.sub(r"\ba\b", f"(a ^ tied[{value ^ value}] ^ 1'd{value & 1})", line)
                 if line.lstrip().startswith("always_ff") and "if (P" not in line else line
                 for line in lines]
        used["constants"] += 1
    if rng.random() < 0.6 and not plain:
        more.append(rng.choice(["  logic unused = a & b;", "  logic [1:0] unused = {rst, a};",
                                "  wire copy = a; logic unused = !copy;"]))
        used["first values"] += 1
    return "\n".join([lines[0], *more, *lines[1:], ""]), used


def generated(exe, rng, sim, counts):
    design = Design(rng)
    first = design.source()
    text, used = second(rng, first, sim is not None)
    asserted = [g["label"] for g in design.goals if g["text"].startswith("assert")]
    modes = [["m", "4"]]
    if asserted:
        one = rng.choice(asserted)
        modes += [["--k-induct", one, "m", "2"], ["--find-invariant", one, "m"]]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for number, options in enumerate(modes):
            p, before = run(exe, tmp, f"first{number}", first, "--details", *options)
            q, after = run(exe, tmp, f"second{number}", text, "--details", *options)
            check((p.returncode, p.stdout) == (q.returncode, q.stdout), (first, text, p, q))
            if not before:
                # The generator can give a design that is rejected in one mode.
                counts["rejected"] += 1
                continue
            check(results(before) == results(after), (first, text, options, before, after))
            # A register that only the excluded branch assigns is a register without a first value.
            gone = [name for name in after["signals"] if name.startswith("gone_")]
            deposits = [word for name in gone for word in ("--deposit", name)]
            for name in gone:
                del after["signals"][name]
            check(before["signals"] == after["signals"], (first, text, before, after))
            counts["runs"] += 1
            if number or not sim:
                continue
            for goal in after["properties"]:
                if goal["status"] not in ("FAILED", "COVERED"):
                    continue
                out = tmp / f"replay_{goal['id']}"
                name = tmp / f"second{number}"
                r = subprocess.run([sys.executable, "-B", REPLAY, name / "report.json", goal["id"],
                                    out, "--source", f"{name}.sv", "--sim", sim, *deposits],
                                   capture_output=True, text=True, timeout=120)
                check(r.returncode == 0 or goal.get("may_be_canceled"), (text, goal, r))
                counts["replays"] += r.returncode == 0
    counts.update(used)


def directed(exe):
    head = "module m #(parameter P = 1) (input logic clk, rst, a, b, input logic [1:0] x); " \
        "c: cover property (@(posedge clk) a); "

    def one(body, code, message="", *options):
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, Path(tmp), "m", head + body + " endmodule", *options, "m", "4")
            check(p.returncode == code and message in p.stdout + p.stderr, (body, p))
            return report and results(report)

    # A check in an excluded branch stays in the report. It never runs.
    found = one("always_ff @(posedge clk) if (P == 0) begin z: assert (a); y: cover (a); end", 4)
    check(found == {"c": ("COVERED", 0), "z": ("BOUNDED_SAFE", None), "y": ("NOT_REACHED", None)},
          found)
    for items in ("1: q <= a; default: z: assert (a);", "1: q <= a; 0: z: assert (a);",
                  "0: z: assert (a); default: q <= a;"):
        found = one(f"logic q; always_ff @(posedge clk) case (P) {items} endcase", 0)
        check(found == {"c": ("COVERED", 0), "z": ("BOUNDED_SAFE", None)}, (items, found))
    # A register that only such a branch assigns never changes, but it is still a register.
    for first, status in (("", ("FAILED", 0)), (" = 1", ("BOUNDED_SAFE", None))):
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, Path(tmp), "m", f"{head} logic q{first}; always_ff @(posedge clk) "
                            "if (P == 0) q <= a; p: assert property (@(posedge clk) q); endmodule",
                            "--details", "m", "4")
            check(report and results(report)["p"] == status
                  and report["signals"]["q"]["kind"] == "state", (first, p, report))
    # The first sample has the values from the declaration, also beside a driver of other bits.
    for kind in ("bit", "logic"):
        found = one(f"{kind} [1:0] v = 2'b01; always_comb v[0] = a; "
                    "d: cover property (@(posedge clk) $past(v) == 1 && !a); "
                    "e: cover property (@(posedge clk) $past(v) == 0 && !a); "
                    "f: cover property (@(posedge clk) $changed(v[0]) && !a); "
                    "g: assert property (@(posedge clk) !v[1]);", 0)
        check([found[name] for name in "defg"] ==
              [("COVERED", 0), ("COVERED", 1), ("COVERED", 0), ("BOUNDED_SAFE", None)], found)
    # The first value of a register beside a combinational bit.
    found = one("logic [2:0] v = 3'b100; always_comb v[0] = a; always @(posedge clk) v[2:1] <= x; "
                "d: assert property (@(posedge clk) $past(v[2:1]) == 2 || $past(1'b1));", 0)
    check(found["d"][0] == "BOUNDED_SAFE", found)

    uses = "p: assert property (@(posedge clk) q == q);"
    reset = "logic q; always_ff @(posedge clk or posedge rst) if (rst) q <= first; else q <= a; "
    for body, message in (
            ("wire first = a; " + reset, "asynchronous reset values must be constant"),
            ("wire first = P ? b : 1'b0; " + reset, "asynchronous reset values must be constant"),
            ("wire first = 1'bx; " + reset, "asynchronous reset values must be constant"),
            ("wire first; " + reset, "asynchronous reset values must be constant"),
            ("logic first = 0; always_ff @(posedge clk) first <= 0; " + reset,
             "asynchronous reset values must be constant"),
            # The same bit with two values, or with one that is no constant.
            ("wire q; for (genvar i = 0; i < 2; i++) assign q = i;",
             "multiple combinational drivers for q"),
            ("wire q; assign q = 0; assign q = a;", "multiple combinational drivers for q"),
            ("wire q; assign q = a; assign q = a;", "multiple combinational drivers for q"),
            ("wire [1:0] q; assign q = 2'd1; assign q[1] = 1;",
             "multiple combinational drivers for q"),
            ("logic q; always_comb q = 0; assign q = 0;", "multiple combinational drivers for q"),
            ("wire q; assign q = 1'bx; assign q = 0;", "multiple combinational drivers for q"),
            ("wire q; assign q = 0; assign q = 1'bz;", "multiple combinational drivers for q"),
            ("wire q; assign q = 1'bx; assign q = 1'bx;", "multiple combinational drivers for q"),
            # Something reads the variable after all.
            ("logic q = a;", "constant initializer required"),
            ("logic n = a; wire q = n;", "constant initializer required"),
            ("logic n = a; logic q; always_ff @(posedge clk) if (n) q <= b;",
             "constant initializer required"),
            ("logic q = a; always_ff @(posedge clk) q <= b;", "constant initializer required"),
            ("logic q = a; always_comb q = b;", "constant initializer required"),
            # A call can change another signal, even if nothing reads its result.
            ("logic q = 0; function automatic logic f(); q = 1; return a; endfunction "
             "logic n = f(); always_ff @(posedge clk) q <= b;", "constant initializer required"),
            ("int q = 0; logic n = $value$plusargs(\"q=%d\", q);", "constant initializer required"),
            # The excluded branch excuses only the signals that it would assign.
            ("logic n; logic [1:0] q; always_ff @(posedge clk) begin if (P == 0) n <= a; "
             "q[0] <= b; end", "undriven state bit: q"),
            # A branch that an input or a register selects always counts.
            ("logic q; always_ff @(posedge clk) if (P == 1 && a) q <= $random; else q <= b;",
             "unsupported"),
            ("logic q; always_ff @(posedge clk) case (x) 0: q <= a; default: q <= x[P + 1]; "
             "endcase",
             "selection outside declared range")):
        one(body + " " + uses, 2, message)
    # The value of a wire can come from the parameters of the design.
    found = one("wire first = P == 1; " + reset +
                "p: assert property (@(posedge clk) rst |-> q);", 0)
    check(found["p"][0] == "BOUNDED_SAFE", found)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, counts = args.native.resolve(), random.Random(args.seed), Counter()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    for _ in range(args.count):
        generated(exe, rng, sim, counts)
    print(", ".join(f"{count} {name}" for name, count in sorted(counts.items())))


if __name__ == "__main__":
    main()
