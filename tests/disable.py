# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check disable iff by stepping every attempt through all input histories.

Inputs hold their sampled value until the design has settled after the edge and
change once before the next edge, in any order. A supported condition therefore
cancels an attempt when it is true at any sample from the first through the last.

The inputs that release the environment from an assumption over several samples can also
leave their value for a moment and return to it before the edge. This cancels the attempts
of every property with such a condition.
"""
import argparse
import collections
import itertools
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from antecedents import run_case
from random_diff import check

ATOMS = {"x": lambda f: f["x"], "!x": lambda f: not f["x"],
         "q": lambda f: f["q"], "!q": lambda f: not f["q"], "1'b1": lambda f: True}
# Across samples a condition must be an OR of terms that read one input each.
ORDERLESS = {"rst": lambda f: f["rst"], "!rst": lambda f: not f["rst"], "off": lambda f: f["rst"],
             "rst || !x": lambda f: f["rst"] or not f["x"], "off | !nx": lambda f: f["rst"] or f["x"],
             "!(rst && ~x)": lambda f: not f["rst"] or f["x"], "1'b0": lambda f: False}
CONDITIONS = {**ORDERLESS, "rst && x": lambda f: f["rst"] and f["x"],
              "{rst, x} == 2'b10": lambda f: f["rst"] and not f["x"]}


def between(cancel):
    """The same condition for frames with a set of inputs that had a pulse before them."""
    def result(frame, first=False):
        return cancel(frame) or not first and any(
            cancel({**frame, name: not frame[name]}) for name in frame.get("pulses", ()))
    return result


def holds(atom, frame):
    return atom(frame) if callable(atom) else ATOMS[atom](frame)


def outcome(frames, start, cancel, lhs, rhs):
    """Step one attempt. Return (event, sample), or None if it is still pending."""
    before = {}
    for offset, atom in lhs:
        before.setdefault(start + offset, []).append(atom)
    trigger = start + (lhs[-1][0] if lhs else 0)
    after = {trigger + offset: atom for offset, atom in rhs}
    last = max(after)
    for t in range(start, len(frames)):
        # A reset in the same time step prevails over a success or a failure.
        if between(cancel)(frames[t], t == start):
            return "disabled", t
        if not all(holds(a, frames[t]) for a in before.get(t, [])):
            return "vacuous", t
        if t in after and not holds(after[t], frames[t]):
            return "failed", t
        if t == last:
            return "passed", t
    return None


def triggered(frames, start, cancel, lhs, rhs):
    """Return whether an attempt matches lhs and stays enabled to its last sample."""
    end = start + lhs[-1][0] + rhs[-1][0]
    return (end == len(frames) - 1 and all(holds(a, frames[start + i]) for i, a in lhs)
            and not any(between(cancel)(f, i == 0) for i, f in enumerate(frames[start:])))


def sequence(rng, delay, choices=ATOMS):
    """Return SVA text and offset/atom pairs, with an optional second term."""
    atoms = [rng.choice(list(choices)) for _ in range(rng.randint(1, 2))]
    offsets = [delay]
    text = f"({atoms[0]})"
    if len(atoms) == 2:
        gap = rng.randint(1, 2)
        offsets.append(delay + gap)
        text += f" ##{gap} ({atoms[1]})"
    return text, list(zip(offsets, atoms))


def simulate(rows):
    """Extend input rows with the register, reset synchronously by rst."""
    q, frames = False, []
    for rst, x, *pulses in rows:
        frames.append(dict(rst=bool(rst), x=bool(x), q=q))
        if pulses:
            frames[-1]["pulses"] = pulses[0]
        q = bool(x) and not rst
    return frames


def generated(exe, rng, sim, counts):
    depth = rng.randint(2, 6)
    default = rng.choice([None, *ORDERLESS])
    lines, goals = [], {}
    if default:
        lines.append(f"  default disable iff ({default});")

    def condition(lhs, rhs):
        single = (lhs[-1][0] if lhs else 0) + rhs[-1][0] == 0
        own = rng.choice([None, None, *(CONDITIONS if single else ORDERLESS)])
        return f"disable iff ({own}) " if own else "", CONDITIONS[own or default or "1'b0"]

    for i in range(3):
        a, lhs = sequence(rng, 0)
        overlap = rng.choice([True, False])
        b, rhs = sequence(rng, 0 if overlap else 1)
        if rng.random() < 0.25:
            lhs, b, rhs = [], a, lhs
            body = b
        else:
            body = f"{a} {'|->' if overlap else '|=>'} {b}"
        clause, cancel = condition(lhs, rhs)
        lines.append(f"  p{i}: assert property (@(posedge clk) {clause}{body});")
        goals[f"p{i}"] = ("assert", cancel, lhs, rhs)
    a, seq = sequence(rng, 0)
    clause, cancel = condition([], seq)
    lines.append(f"  c: cover property (@(posedge clk) {clause}{a});")
    goals["c"] = ("cover", cancel, [], seq)
    release, env, inputs = None, [], ()
    kind = rng.random()
    if kind < 0.3:
        release, atom = rng.choice(list(CONDITIONS)), rng.choice(["x", "!x"])
        lines.append(f"  env: assume property (@(posedge clk) disable iff ({release}) {atom});")
    elif kind < 0.7:
        # This one lasts for several samples, so the inputs of its condition can have pulses.
        depth = min(depth, 4)
        release = rng.choice([name for name in ORDERLESS if name != "1'b0"])
        inputs = [name for name in ("rst", "x") if any(
            ORDERLESS[release](f) != ORDERLESS[release]({**f, name: not f[name]})
            for f in (dict(rst=a, x=b) for a in (False, True) for b in (False, True)))]
        a, lhs = sequence(rng, 0)
        b, rhs = sequence(rng, delay := rng.randint(0, 1))
        while lhs[-1][0] + rhs[-1][0] == 0:
            b, rhs = sequence(rng, delay)
        env = [(ORDERLESS[release], lhs, rhs)]
        lines.append(f"  env: assume property (@(posedge clk) disable iff ({release}) "
                     f"{a} {('|->', '|=>')[delay]} {b});")
        # The first check fails although no sample shows a release. Only a pulse allows this.
        due, texts = lhs[-1][0] + rhs[0][0], []
        terms = [[(a, False) for at, a in lhs if at == t] + [(rhs[0][1], True)] * (t == due)
                 for t in range(due + 1)]
        for some in terms:
            texts.append(" && ".join([f"!({release})"] + [("!" if no else "") + f"({a})"
                                                          for a, no in some]))
        lines.append(f"  v: cover property (@(posedge clk) disable iff (1'b0) "
                     f"{' ##1 '.join(texts)});")
        goals["v"] = ("cover", ORDERLESS["1'b0"], [], [
            (t, lambda f, some=some: not ORDERLESS[release](f) and all(ATOMS[a](f) != no
                                                                       for a, no in some))
            for t, some in enumerate(terms)])
    rng.shuffle(lines)
    source = "\n".join(["module m(input logic clk, rst, x);", "  logic q = 0; wire off = rst; wire nx = !x;",
                        "  always_ff @(posedge clk) if (rst) q <= 0; else q <= x;",
                        *lines, "endmodule", ""])

    def legal(frames):
        if env:
            return not any(outcome(frames[:now + 1], start, *one) == ("failed", now) for one in env
                           for now in range(len(frames)) for start in range(now + 1))
        return release is None or all(CONDITIONS[release](f) or ATOMS[atom](f) for f in frames)

    def events(frames):
        found = set()
        for key, (kind, cancel, lhs, rhs) in goals.items():
            wanted = "failed" if kind == "assert" else "passed"
            for start in range(len(frames)):
                if outcome(frames, start, cancel, lhs, rhs) == (wanted, len(frames) - 1):
                    found.add(key)
                if lhs and triggered(frames, start, cancel, lhs, rhs):
                    found.add(key + " trigger")
        return found

    choices = [(rst, x, set(some)) for rst in (0, 1) for x in (0, 1)
               for r in range(len(inputs) + 1) for some in itertools.combinations(inputs, r)]
    first, dead = {}, None
    for n in range(1, depth + 1):
        histories = [f for rows in itertools.product(choices, repeat=n)
                     if legal(f := simulate(rows))]
        if not histories:
            dead = n - 1
            break
        for frames in histories:
            for key in events(frames):
                first.setdefault(key, n - 1)
    failed = any(kind == "assert" and key in first for key, (kind, *_) in goals.items())
    covered = all(key in first for key, (kind, *_) in goals.items() if kind == "cover")
    code = 2 if dead is not None else 1 if failed else 0 if covered else 4
    report = run_case(exe, source, depth, code, ("--antecedents", "--details"))
    checked = 0
    for p in report["properties"]:
        key, (kind, cancel, lhs, rhs) = p["id"], goals[p["id"]]
        entries = [(key, p, {"assert": "FAILED", "cover": "COVERED"}[kind])]
        check(("antecedent" in p) == bool(lhs), (source, p))
        if lhs:
            entries.append((key + " trigger", p["antecedent"], "REACHED"))
        for name, entry, hit in entries:
            check((entry["status"] == hit) == (name in first), (source, name, first, entry))
            if name not in first:
                continue
            sample = entry.get("completion_sample", entry["sample"])
            check(sample == first[name] and len(entry["trace"]) == sample + 1, (source, first, entry))
            pulses = [(p["input"], p["before_sample"]) for p in entry.get("reset_pulses", [])]

            def path(pulses):
                return simulate([(row["rst"], row["x"], {i for i, at in pulses if at == t})
                                 for t, row in enumerate(entry["trace"])])
            frames = path(pulses)
            check([int(f["q"]) for f in frames] == [row["q"] for row in entry["trace"]]
                  and legal(frames) and name in events(frames), (source, name, entry))
            check({i for i, _ in pulses} <= set(inputs) and not any(
                legal(f := path([p for p in pulses if p != one])) and name in events(f)
                for one in pulses), (source, name, entry))
            counts["witnesses with a pulse"] += bool(pulses)
            checked += 1
            if sim and entry is p:
                replay(sim, source, report, key)
    return checked


def replay(sim, source, report, key, deposits=()):
    tool = Path(__file__).resolve().parents[1] / "tools/replay.py"
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        (folder / "design.sv").write_text(source)
        (folder / "report.json").write_text(json.dumps(report))
        r = subprocess.run([sys.executable, "-B", tool, folder / "report.json", key, folder / "out",
                            "--sim", sim, "--source", folder / "design.sv",
                            *(word for name in deposits for word in ("--deposit", name))],
                           text=True, capture_output=True, timeout=90)
        log = folder / "out/sim.log"
        check(r.returncode == 0, (source, key, r.stderr, log.exists() and log.read_text()))


def late(exe, rng):
    """Search frame pairs of a resettable counter beyond the long-bound shortcut."""
    depth, limit = rng.randint(32, 48), rng.randint(9, 31)
    trigger, bad = rng.randrange(32), rng.randrange(32)
    name, same = rng.choice(list(ORDERLESS)), rng.choice(list(CONDITIONS))
    cancel, cancel_now = ORDERLESS[name], CONDITIONS[same]
    source = f"""module m(input logic clk, rst, x);
      logic [4:0] n = 0; wire off = rst; wire nx = !x;
      always_ff @(posedge clk) if (rst) n <= 0; else if (n != {limit}) n <= n + 5'(x);
      p: assert property (@(posedge clk) disable iff ({name}) n == {trigger} |=> n != {bad});
      now: assert property (@(posedge clk) disable iff ({same}) n != {bad});
      c: cover property (@(posedge clk) disable iff ({name}) n == {trigger} ##1 n == {bad});
    endmodule"""
    inputs = [dict(rst=bool(r), x=bool(x)) for r, x in itertools.product((0, 1), repeat=2)]

    def after(n, f):
        return 0 if f["rst"] else n + f["x"] if n != limit else n

    first, layer = {}, {0}
    previous = set()
    for t in range(depth):
        if any(n == bad and not cancel_now(f) for n in layer for f in inputs):
            first.setdefault("now", t)
        for n in previous:
            for f in inputs:
                if n == trigger and not cancel(f) and after(n, f) == bad and \
                        not all(map(cancel, inputs)):
                    first.setdefault("p", t)
                    first.setdefault("c", t)
        previous, layer = layer, {after(n, f) for n in layer for f in inputs}
    code = 1 if {"p", "now"} & first.keys() else 0 if "c" in first else 4
    report = run_case(exe, source, depth, code)
    check({p["id"]: p["sample"] for p in report["properties"] if "sample" in p} == first,
          (source, first, report))
    return max(first.values(), default=0) >= 8


def directed(exe):
    # Request at sample 0 without a response at sample 1. Reset at either end cancels it.
    text = """module m(input logic clk, rst, req, ack);
      logic [1:0] t = 0;
      always_ff @(posedge clk) if (t != 3) t <= t + 1;
      p: assert property (@(posedge clk) disable iff (rst) req |=> ack);
      only: assume property (@(posedge clk) rst == (t == WHEN));
      shape: assume property (@(posedge clk) req == (t == 0) && !ack);
    endmodule"""
    for when, sample in (("0", None), ("1", None), ("2", 1), ("3", 1)):
        r = run_case(exe, text.replace("WHEN", when), 5, 0 if sample is None else 1)
        p = r["properties"][0]
        check(p.get("sample") == sample, (when, p))
        check(p["antecedent"]["status"] == ("NOT_REACHED" if sample is None else "REACHED"), p)

    # A reset during a two-sample trigger cancels before the implication is due.
    r = run_case(exe, """module m(input logic clk, rst, x);
      env: assume property (@(posedge clk) rst || !x);
      p: assert property (@(posedge clk) disable iff (rst) x ##2 !x |-> 1'b0);
      q: assert property (@(posedge clk) x ##2 !x |-> 1'b0);
      s: assert property (@(posedge clk) disable iff (rst) !x ##1 !x |-> ##2 x);
    endmodule""", 6, 1)
    check([(p["status"], p.get("sample")) for p in r["properties"]] ==
          [("BOUNDED_SAFE", None), ("FAILED", 2), ("FAILED", 3)], r)

    # The default belongs to its own module. An explicit condition replaces it,
    # and an immediate assertion ignores it.
    r = run_case(exe, """module child(input logic clk, off, x);
      p: assert property (@(posedge clk) !x);
      if (1) begin : g
        default disable iff (off);
        p: assert property (@(posedge clk) !x);
      end
    endmodule
    module m(input logic clk, rst, x);
      default disable iff (rst);
      held: assume property (@(posedge clk) disable iff (1'b0) rst);
      again: assume property (@(posedge clk) disable iff (1'b0) x |=> x);
      p: assert property (@(posedge clk) !x);
      own: assert property (@(posedge clk) disable iff (!rst) !x);
      always @(posedge clk) begin now: assert (!x); end
      c: cover property (@(posedge clk) x);
      child u(.clk(clk), .off(rst), .x(x));
    endmodule""", 40, 1)
    check({p["id"]: p["status"] for p in r["properties"]} ==
          {"p": "BOUNDED_SAFE", "own": "FAILED", "now": "FAILED", "c": "NOT_REACHED",
           "u.p": "FAILED", "u.g.p": "BOUNDED_SAFE"}, r)

    head = """module m(input logic clk, rst, x);
      logic q = 0; wire w = q || rst;
      always_ff @(posedge clk) q <= rst;\n"""
    one_each = "disable iff across samples requires an OR of terms that each follow one input"
    for body, reason in (
            ("p: assert property (@(posedge clk) disable iff (q && rst) x |=> x);", one_each),
            ("p: assert property (@(posedge clk) disable iff (!w) x |=> x);", one_each),
            ("p: assert property (@(posedge clk) disable iff (rst && x) x |=> x);", one_each),
            ("p: assert property (@(posedge clk) disable iff (!(rst || x)) x |=> x);", one_each),
            ("c: cover property (@(posedge clk) disable iff (rst ^ x) x ##1 x);", one_each),
            ("wire k = rst & x; default disable iff (k); p: assert property (@(posedge clk) x |=> x);",
             one_each),
            ("wire n = !rst; p: assert property (@(posedge clk) disable iff (rst && n) x |=> x);",
             one_each),
            ("wire k = rst; wire l = k; p: assert property (@(posedge clk) disable iff (k ^ l) x |=> x);",
             one_each),
            ("logic k; always_comb k = rst; p: assert property (@(posedge clk) disable iff (k) x |=> x);",
             "disable iff across samples cannot read always_comb logic"),
            ("p: assert property (@(posedge clk) disable iff ($past(rst)) x);", ""),
            ("p: assert property (@(posedge clk) disable iff ($rose(rst)) x);", ""),
            ("p: assert property (@(posedge clk) disable iff (clk) x);", ""),
            ("p: assert property (@(posedge clk) disable iff (rst === 1'bx) x);",
             "outside the declared range, or an X literal"),
            ("wire k = rst ? 1'b1 : 1'bx; p: assert property (@(posedge clk) disable iff (k) x);",
             "outside the declared range, or an X literal"),
            ("p: assert property (@(posedge clk) disable iff (rst) disable iff (x) x);", ""),
            ("a: assume property (@(posedge clk) disable iff (rst && x) x |=> x);", one_each),
            ("wire k = rst & x; default disable iff (k); "
             "a: assume property (@(posedge clk) x ##1 x);", one_each),
            ("p: assert property (@(posedge clk) accept_on (rst) x);", "")):
        rejected(exe, ["m", "4"], head + body + "\ng: assert property (@(posedge clk) x);\nendmodule\n",
                 reason)
    rejected(exe, ["m", "4"], "module m(input logic clk, x, input logic [1:0] v);\n"
             "p: assert property (@(posedge clk) disable iff (v == 2) x |=> x);\n"
             "a: assume property (@(posedge clk) disable iff (v[0]) x |=> x);\nendmodule\n",
             "disable iff across samples requires an OR of terms")
    source = head + "p: assert property (@(posedge clk) disable iff (rst) 1'b1 |=> !q);\nendmodule\n"
    rejected(exe, ["--induct", "p", "--invariant", "1'b1", "m"], source,
             "induction does not support disable iff")


def rejected(exe, args, source, reason):
    with tempfile.TemporaryDirectory() as work:
        sv, out = Path(work) / "design.sv", Path(work) / "out"
        sv.write_text(source)
        r = subprocess.run([exe, *args, sv, out], text=True, capture_output=True, timeout=20)
        last = (r.stderr.strip().splitlines() or [""])[-1]
        check(r.returncode == 2 and not out.exists() and reason in r.stderr
              and last.startswith("invalid or unsupported: "), (source, r))


def timing(sim):
    """Observe the simulator when the reset changes away from the sampled values."""
    # Edges at 5 and 15 ns. The request at 5 ns has no response at 15 ns.
    cases = {"": True, "rst = 1; #10 rst = 0;": False, "#10 rst = 1;": False,
             "#7 rst = 1; #2 rst = 0;": False,       # invisible at both edges
             "rst = 1; @(posedge clk) rst <= 0;": True,  # sampled high, already low when observed
             "#16 rst = 1;": True}
    # The last condition is never true once settled, but n lags behind rst.
    runs = [("rst", drive, fails) for drive, fails in cases.items()]
    runs += [("rst && !rst", "#7 rst = 1;", True), ("rst && n", "#7 rst = 1;", False)]
    for condition, drive, fails in runs:
        with tempfile.TemporaryDirectory() as work:
            (Path(work) / "tb.sv").write_text(f"""module tb;
              logic clk = 0, req = 1, rst = 0; wire n; assign n = !rst;
              always #5 clk = ~clk;
              p: assert property (@(posedge clk) disable iff ({condition}) req |=> 1'b0);
              initial #10 req = 0;
              initial begin {drive} end
              initial #18 $finish;
            endmodule\n""")
            r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb", "tb.sv"],
                               cwd=work, text=True, capture_output=True, timeout=60)
            times = re.findall(r"Assertion failed \[tb @ (\d+)ps\]", r.stderr)
            check(times == (["15000"] if fails else []), (condition, drive, r))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay each witness with kirimasim")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1222)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    if sim:
        timing(sim)
    rng = random.Random(args.seed)
    counts = collections.Counter()
    witnesses = sum(generated(exe, rng, sim, counts) for _ in range(args.count))
    deep = sum(late(exe, rng) for _ in range(args.count))
    pulses = counts["witnesses with a pulse"]
    check(args.count < 40 or (witnesses and deep and pulses), "no useful cases")
    print(f"{args.count} designs, {witnesses} witnesses ({pulses} with a pulse) and {args.count} "
          f"counters ({deep} late hits) checked" + (" and replayed" if sim else ""))


if __name__ == "__main__":
    main()
