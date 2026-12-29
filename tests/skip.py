# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check --skip and --goals, which select assertions and covers.

Random designs lose some of their goals, first by the option and then by removing the lines. Both
must give the same report, apart from the list of what is missing. Goals that the checker does not
support stand among them. Without the option they must keep the design out. The message names the
goal in the way, so leaving out what it names again and again must lead to the rest.
"""
import argparse
import json
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from moments import Design, reference
from random_diff import check

# With the start of the reason. The signals are those of the random designs.
UNSUPPORTED = (
    ("assert property (@(posedge clk) a |-> s_eventually b);", "only a path without an end"),
    ("assert property (@(posedge clk) a ** b == 1);", "expected a power of a constant"),
    ("cover property (@(posedge clk) $countbits({a, b}, '1) == 1);", "unsupported call"),
    ("assert property (@(posedge clk) a |-> b) $finish;", "the action of a property"),
    ("assert property (@(posedge clk) a |-> none);", "undriven signal: none"),
)


def run(exe, folder, name, source, *options):
    path, out = folder / f"{name}.sv", folder / name
    path.write_text(source)
    p = subprocess.run([exe, *options, path, out], capture_output=True, text=True, timeout=120)
    files = sorted(out.glob("*.json")) if out.exists() else []
    check(p.returncode == 2 or files, (source, options, p))
    return p, json.loads(files[0].read_text()) if files else None


def brief(report):
    """The report without what depends on the place in the file or on time."""
    report = dict(report)
    for key in ("skipped", "budget", "versions", "elapsed_ms"):
        report.pop(key, None)
    return report


def without(source, labels):
    return "\n".join(line for line in source.splitlines()
                     if line.strip().partition(":")[0] not in labels) + "\n"


def named(message):
    """The property that a rejection names, or None."""
    found = re.search(r", (?:in|needed by) property (\S+) \(\S+:\d+:\d+\)$", message.strip())
    return found and found[1]


def follow(exe, folder, source, *mode):
    """Leave out what the messages name until the design is accepted, and return the labels."""
    left = []
    while True:
        p, report = run(exe, folder, f"follow{len(left)}", source,
                        *(f"--skip={one}" for one in left), *mode)
        if report:
            return left, report
        label = named(p.stderr)
        check(label and label not in left, (source, left, p))
        left.append(label)


def generated(exe, rng, counts):
    design = Design(rng)
    if reference(design) is None:
        return
    more = "  logic none;\n"
    bad = rng.sample(UNSUPPORTED, rng.randint(0, 2))
    more += "".join(f"  bad{i}: {text}\n" for i, (text, _) in enumerate(bad))
    source = design.source(more=more)
    names = [g["label"] for g in design.goals]
    left = rng.sample(names, rng.randint(0 if bad else 1, 3)) + [f"bad{i}" for i in range(len(bad))]
    rng.shuffle(left)
    skip = [word for label in left for word in ("--skip", label)]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        if bad:
            p, _ = run(exe, tmp, "whole", source, "m", "4")
            check(p.returncode == 2 and any(reason in p.stderr for _, reason in bad), (source, p))
            found, _ = follow(exe, tmp, source, "m", "4")
            check(sorted(found) == [f"bad{i}" for i in range(len(bad))], (source, found))
            counts["rejected without the option"] += 1
        modes = [("report", ("m", "4"))]
        rest = [g["label"] for g in design.goals if g["label"] not in left and g["kind"] != "cover"]
        if rest:
            modes += [("k", ("--k-induct", rest[0], "m", "2")), ("i", ("--find-invariant", rest[0], "m"))]
        for name, mode in modes:
            p, report = run(exe, tmp, name, source, "--details", *skip, *mode)
            q, other = run(exe, tmp, name + "_less", without(source, left), "--details", *mode)
            check((p.returncode, p.stdout) == (q.returncode, q.stdout), (source, left, mode, p, q))
            if report is None:
                check(p.stderr.partition(" (")[0] == q.stderr.partition(" (")[0], (source, p, q))
                counts["proofs of an unsupported form"] += 1
                continue
            check(report["skipped"] == sorted(left) and "skipped" not in other, (left, report))
            check(brief(report) == brief(other), (source, left, mode, report, other))
            counts[{"report": "bounded checks", "k": "k-induction", "i": "searches"}[name]] += 1


def directed(exe):
    source = """module sub(input logic clk, a);
  logic [1:0] q = 0;
  always_ff @(posedge clk) begin
    q <= {q[0], a};
    if (a) now: assert ($countbits(q, '1) == 1);
  end
  late: assert property (@(posedge clk) a |-> s_eventually q[1]);
endmodule
module m(input logic clk, a);
  for (genvar i = 0; i < 2; i++) begin : g
    sub u (.*);
  end
  sub v [2] (.*);
  env: assume property (@(posedge clk) 1);
  p: assert property (@(posedge clk) a |=> v[0].q[0]);
  initial start: assert (1);
endmodule
"""
    all_of = ["g[0].u.late", "g[0].u.now", "g[1].u.late", "g[1].u.now",
              "v[0].late", "v[0].now", "v[1].late", "v[1].now"]
    label = "--skip expects the label of an assertion or a cover, not "
    for labels, reason in (
            (all_of, None), (all_of[:-1], "unsupported call of $countbits"),
            (all_of[1:], "only a path without an end"), ([*all_of, "p"], "no assertions or cover goals"),
            ([*all_of, "env"], "--skip cannot leave out an assumption: env"),
            ([*all_of, "late"], label + "late"), ([*all_of, "start"], label + "start"),
            ([*all_of, "p", "p"], "invalid or repeated label for --skip"),
            ([*all_of, ""], "invalid or repeated label for --skip")):
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, Path(tmp), "m", source, *(f"--skip={one}" for one in labels), "m", "4")
        if reason:
            check(p.returncode == 2 and reason in p.stderr, (labels, p))
        else:
            check(report["skipped"] == labels and p.stdout == "BOUNDED_SAFE\n", (report, p))
    for options in (["--k-induct", "p", "m", "2"], ["--find-invariant", "p", "m"], ["--induct", "p", "m"]):
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, Path(tmp), "m", source, *(f"--skip={one}" for one in [*all_of, "p"]),
                            *options)
        check(p.returncode == 2, (options, p))
    one = "module m(input logic clk, a); logic q = 0, s = 0; always_ff @(posedge clk) begin q <= a; " \
          "s <= q && s; end p: assert property (@(posedge clk) !s); r: assert property (@(posedge clk) a |-> " \
          "s_eventually q); endmodule\n"
    with tempfile.TemporaryDirectory() as tmp:
        p, report = run(exe, Path(tmp), "m", one, "--skip", "r", "--induct", "p", "m")
        check(p.returncode == 0 and report["skipped"] == ["r"], (p, report))
        p, _ = run(exe, Path(tmp), "n", one, "--skip", "r", "--k-induct", "r", "m", "2")
        check(p.returncode == 2 and "r" in p.stderr, p)
        p = subprocess.run([exe, "m", "4", Path(tmp) / "m.sv", Path(tmp) / "o", "--skip"],
                           capture_output=True, text=True, timeout=60)
        check(p.returncode == 2 and "missing value for --skip" in p.stderr, p)


def kinds(exe):
    source = """module child(input logic clk, a);
  p: assert property (@(posedge clk) !a);
  always @(posedge clk) assert (a);
  c: cover property (@(posedge clk) a);
endmodule
module m(input logic clk, a);
  child u[2] (.*);
  env: assume property (@(posedge clk) a);
  hold: restrict property (@(posedge clk) a);
  cover property (@(posedge clk) !a);
endmodule
"""
    assertions = sorted(f"u[{i}].{p}" for i in range(2) for p in ("p", "_assert_1"))
    covers = ["_cover_1", "u[0].c", "u[1].c"]
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        for kind, left, args, status in (
                ("cover", assertions, ["--goals", "cover"], "INCONCLUSIVE"),
                ("assert", covers, ["--goals=assert"], "FAILED"),
                ("some", ["_cover_1", *assertions], ["--skip=_cover_1", "--goals=cover"], "COVERED")):
            p, report = run(exe, tmp, kind, source, "m", "4", *args)
            # Reuse the source path so the locations of unlabelled checks also match.
            (tmp / kind).rename(tmp / (kind + "_by_kind"))
            q, explicit = run(exe, tmp, kind, source, "m", "4",
                              *(f"--skip={label}" for label in left))
            check(p.stdout.strip() == status and p.returncode == q.returncode, (p, q))
            check(report["skipped"] == explicit["skipped"] == sorted(left)
                  and sorted(report["assumptions"]) == ["env", "hold"]
                  and brief(report) == brief(explicit), (report, explicit))
        # The unwanted assertion is never lowered or queried.
        p, report = run(exe, tmp, "open", source.replace("!a);", "s_eventually a);", 1),
                        "m", "4", "--goals=cover", "--skip=_cover_1")
        check(p.stdout == "COVERED\n" and len(report["properties"]) == 2, (p, report))
        for i, args in enumerate((
                ["--goals="], ["--goals=other"], ["--goals=cover", "--goals=assert"],
                ["--goals=cover", "--skip=env"], ["--goals=cover", "--antecedents"],
                ["--goals=cover", *[f"--skip={label}" for label in covers]],
                ["--goals=assert", "--k-induct=u[0].p"])):
            p, _ = run(exe, tmp, f"bad{i}", source, "m", "4", *args)
            check(p.returncode == 2 and not (tmp / f"bad{i}").exists(), p)
        changes = source.replace("p: assert", "int n; p: assert").replace("!a);", "!a) else n++;", 1)
        p, _ = run(exe, tmp, "change", changes, "m", "4", "--goals=cover")
        check(p.returncode == 2 and "cannot leave out what can change" in p.stderr, p)


def messages(exe):
    """What a rejection says about the property, also if only a wire in it is the problem."""
    source = """module sub(input logic clk, a);
  logic s, k, l;
  wire w = k, x = s === 1'b1, y = l;
  logic q = 0;
  always_ff @(posedge clk) begin
    s <= a;
    q <= a @@;
    if (a) begin : inner
      now: assert ($countbits(a, '1) == 1);
    end
  end
  end_: assert property (@(posedge clk) a |-> s_eventually !a);
  wire_: assert property (@(posedge clk) a |-> w);
  cmp: assert property (@(posedge clk) a |-> x);
  isx: cover property (@(posedge clk) $isunknown(s));
  own: assert property (@(posedge clk) a |-> s === 1);
  reg_: assert property (@(posedge clk) a |-> ##1 q || y);
endmodule
module m(input logic clk, a);
  sub u [1:0] (.*);
  p: assert property (@(posedge clk) a |-> a);
endmodule
"""
    labels = ["inner.now", "end_", "wire_", "cmp", "isx", "own", "reg_"]
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        # Only the check of a candidate rejects comparisons with an X.
        mode = ("--induct", "p", "--invariant", "1'b1", "m")
        found, report = follow(exe, tmp, source.replace("@@", ""), *mode)
        check(sorted(found) == sorted(f"u[{i}].{one}" for i in (0, 1) for one in labels), found)
        check(report["skipped"] == sorted(found), report)
        # Nothing helps if a register reads the wire as well.
        for wire, goal, reason in (("w", "wire_", "undriven signal: u[0].k"),
                                   ("x", "cmp", "the result of === depends")):
            for left in (found, [one for one in found if not one.endswith(goal)]):
                p, _ = run(exe, tmp, f"register_{wire}{len(left)}", source.replace("@@", f"&& {wire}"),
                           *(f"--skip={one}" for one in left), *mode)
                check(reason in p.stderr and not named(p.stderr), p)
        # Neither the statement after a check nor a block without a label counts as the check.
        for i, body in enumerate(("one: assert (a); q <= #a b;", "begin : one assert (a); end")):
            p, _ = run(exe, tmp, f"block{i}", "module m(input logic clk, a, b); logic q; always_ff "
                       f"@(posedge clk) begin {body} end p: assert property (@(posedge clk) a); "
                       "endmodule\n", "m", "4")
            check(not named(p.stderr), p)
        p, _ = run(exe, tmp, "env", "module m(input logic clk, a); e: assume property (@(posedge "
                   "clk) a |-> s_eventually !a); p: assert property (@(posedge clk) a); endmodule\n",
                   "m", "4")
        check(named(p.stderr) == "e", p)


def changes(exe):
    """What changes the design cannot be left out, because it would then be missing."""
    design = """module m(input logic clk, a, b);
  logic q = 0;
  int n = 0;
  logic [1:0] mem [2];
  enum logic {IDLE, BUSY} state = IDLE;
  function automatic logic twice(logic v);
    logic t = v;
    for (int i = 0; i < 2; i++) t ^= v;
    return t;
  endfunction
  function automatic logic count(logic v); n++; return v; endfunction
  function automatic logic outer(logic v); return count(v); endfunction
  function automatic void set(); n = 1; endfunction
  function automatic logic copy(input logic v, output logic w); w = v; return v; endfunction
  function automatic logic inner(input logic v); logic w; return copy(v, w); endfunction
  property own; int v; @(posedge clk) (a, v = n) |-> ##1 v == n; endproperty
  always_ff @(posedge clk) begin
    q <= a;
    @@
  end
  ##
  p: assert property (@(posedge clk) a |=> q);
endmodule
"""
    immediate = {
        "assert (a) else q <= 0;": False, "assert (a) else n++;": False,
        "cover (a) n += 2;": False, "assert (a) else set();": False,
        "assert (count(a));": False, "assert (outer(a));": False, "assert (copy(a, q));": False,
        "assert (n++ > 0);": False, "assert ($cast(n, a));": False,
        "assert (a) else mem.reverse();": False, "assert (std::randomize(n));": False,
        "assert (a) else $readmemh(\"f\", mem);": False,
        "assert (a) else begin if (b) n = 2; end": False,
        "assert (a) else $finish;": True, "assert (a) else begin $display(q); $stop; end": True,
        "assert (a) else if (b) $error(\"no\");": True, "assert (twice(a));": True,
        "assert (a) else $error(\"%s\", state.name());": True,
        "assert (inner(a));": True, "assert ($sformatf(\"%0d\", a) == \"1\");": True}
    concurrent = {
        "assert property (@(posedge clk) a |-> b) else n++;": False,
        "cover property (@(posedge clk) a) n++;": False,
        "assert property (@(posedge clk) (a, set()) |-> b);": False,
        "assert property (@(posedge clk) count(a) |-> b);": False,
        "assert property (@(posedge clk) (a, $display(b)) |-> b);": True,
        "assert property (@(posedge clk) twice(a) |-> b);": True, "assert property (own);": True}
    blocking = "always @(posedge clk) begin x: assert (a) else #1 $display(q); end"
    cases = [("x: " + one, "", good) for one, good in immediate.items()]
    cases += [("", "x: " + one, good) for one, good in concurrent.items()]
    # A label in a loop stands for the checks of all passes.
    cases += [("for (int i = 0; i < 3; i++) x: assert (n < i);", "", True),
              ("for (int i = 0; i < 3; i++) begin x: assert (a) else break; q <= b; end", "", False),
              ("", blocking, False)]
    for inside, outside, good in cases:
        source = design.replace("@@", inside).replace("##\n", outside + "\n")
        with tempfile.TemporaryDirectory() as tmp:
            p, report = run(exe, Path(tmp), "m", source, "--skip", "x", "m", "4")
        if good:
            check(p.stdout == "BOUNDED_SAFE\n" and report["skipped"] == ["x"], (source, p))
        else:
            reason = "--skip cannot leave out what can change the design: x (m.sv:"
            check(reason in p.stderr.replace(tmp + "/", ""), (inside, outside, p))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    exe, rng, counts = args.exe.resolve(), random.Random(args.seed), Counter()
    kinds(exe)
    directed(exe)
    messages(exe)
    changes(exe)
    for _ in range(args.count):
        generated(exe, rng, counts)
    print(", ".join(f"{n} {name}" for name, n in sorted(counts.items())))


if __name__ == "__main__":
    main()
