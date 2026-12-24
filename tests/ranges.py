# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Sequences that can match in several ways: ##[1:3], [*0:3], or, and, intersect, throughout,
within, first_match, and "not" of a sequence.

The expected result comes from all input histories up to the bound. For each start the test
keeps the set of samples at which a match can still end. An attempt has failed once this set is
empty, and a match is complete if it holds the present sample. An empty match from sample s
ends at s - 1.
"""
import argparse
import itertools
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from loops import run as run_replay
from random_diff import check

REJECTED = 2


def leaf(rng, position):
    """A test of the present inputs or of one that every attempt has behind it."""
    name, other = rng.sample("xy", 2)
    kind = rng.randrange(5 if position > 0 else 4)
    if kind == 0:
        return name, lambda h, t: h[t][name]
    if kind == 1:
        return f"!{name}", lambda h, t: not h[t][name]
    if kind == 2:
        return "(x || y)", lambda h, t: h[t]["x"] or h[t]["y"]
    if kind == 3:
        return "(x == y)", lambda h, t: h[t]["x"] == h[t]["y"]
    # "w" is a wire with the value of x. Terms that read wires are kept for some samples, and the
    # last operand that is read decides which ones.
    back = rng.randint(max(1, position - 1), position)
    past = f"$past({'w' if name == 'x' else name}, {back})"
    text = f"{past} == {other}" if rng.random() < 0.5 else f"{other} == {past}"
    return f"({text})", lambda h, t: h[t - back][name] == h[t][other]


class Node:
    """A sequence with its text, its longest match and the ends that are still possible.

    The number of ways to match is an upper bound. The checker takes at most 256."""

    def __init__(self, text, shortest, longest, ends, ways=1):
        self.text, self.shortest, self.longest, self.ends = text, shortest, longest, ends
        self.ways = ways


def span(low, high):
    return f"{low}" if low == high else f"[{low}:{high}]"


def limits(rng, low, high):
    first = rng.randint(low, high)
    return first, rng.randint(first, high) if rng.random() < 0.6 else first


def condition(rng, position):
    text, holds = leaf(rng, position)
    return Node(text, 0, 0, lambda h, s, now: {s} if s > now or holds(h, s) else set())


def repeated(rng, body):
    low, high = limits(rng, 0, 3 if body.longest <= 0 else 2)

    def ends(h, s, now):
        result, last = {s - 1} if low == 0 else set(), body.ends(h, s, now)
        for count in range(1, high + 1):
            if count > 1:
                last = {e for one in last for e in body.ends(h, one + 1, now)}
            if count >= low:
                result |= last
        return result
    return Node(f"{body.text}[*{span(low, high).strip('[]')}]", (body.shortest + 1) * low - 1,
                (body.longest + 1) * high - 1, ends,
                1 + sum(body.ways ** count for count in range(1, high + 1)))


def first(body):
    def ends(h, s, now):
        found = body.ends(h, s, now)
        # An empty match needs no sample.
        sure = [e for e in found if e <= now or e < s]
        return {e for e in found if not sure or e <= min(sure)}
    return Node(f"(first_match({body.text}))", body.shortest, body.longest, ends, body.ways)


def joined(rng, first, position, deep):
    low, high = limits(rng, 0, 2)
    second = sequence(rng, position + first.shortest + low, deep - 1)

    def ends(h, s, now):
        # Nothing can overlap with an empty match.
        return {e for one in first.ends(h, s, now) for wait in range(low, high + 1)
                if wait or one >= s
                for e in second.ends(h, one + wait, now) if wait or e >= one}
    return Node(f"({first.text} ##{span(low, high)} {second.text})",
                first.shortest + low + second.shortest, first.longest + high + second.longest,
                ends, first.ways * second.ways * (high - low + 1))


def combined(rng, position, deep):
    one, two = sequence(rng, position, deep - 1), sequence(rng, position, deep - 1)
    kind = rng.choice(["or", "or", "and", "intersect", "throughout", "within"])
    longest = max(one.longest, two.longest)
    if kind == "or":
        def ends(h, s, now):
            return one.ends(h, s, now) | two.ends(h, s, now)
        shortest = min(one.shortest, two.shortest)
    elif kind == "and":
        def ends(h, s, now):
            return {max(a, b) for a in one.ends(h, s, now) for b in two.ends(h, s, now)}
        shortest = max(one.shortest, two.shortest)
    elif kind == "intersect":
        def ends(h, s, now):
            return one.ends(h, s, now) & two.ends(h, s, now)
        shortest, longest = max(one.shortest, two.shortest), min(one.longest, two.longest)
    elif kind == "throughout":
        text, holds = leaf(rng, position)
        one = Node(text, 0, 0, None)

        def ends(h, s, now):
            return {e for e in two.ends(h, s, now)
                    if all(holds(h, t) for t in range(s, min(e, now) + 1))}
        shortest, longest = two.shortest, two.longest
    else:
        def ends(h, s, now):
            return {e for e in two.ends(h, s, now)
                    if any(a <= e for shift in range(e - s + 2)
                           for a in one.ends(h, s + shift, now))}
        # The inner sequence may also begin later, never earlier.
        shortest, longest = max(one.shortest, two.shortest), two.longest
    ways = one.ways + two.ways + one.ways * two.ways * (two.longest + 1)
    result = Node(f"({one.text} {kind} {two.text})", shortest, longest, ends, ways)
    # The lengths may never fit.
    return result if lengths(result) else combined(rng, position, deep)


def lengths(node):
    """All ends of a match from sample 0, before any condition is known."""
    return node.ends([], 0, -1)


def sequence(rng, position, deep):
    """A random sequence. Every attempt has at least "position" samples before it."""
    if deep <= 0 or rng.random() < 0.25:
        result = condition(rng, position)
    elif rng.random() < 0.6:
        result = joined(rng, sequence(rng, position, deep - 1), position, deep)
    else:
        result = combined(rng, position, deep)
    if rng.random() < 0.1:
        result = first(result)
    result = repeated(rng, result) if rng.random() < 0.25 else result
    return result if lengths(result) else sequence(rng, position, deep)


def generated(exe, rng, sim):
    depth = 6
    cancel = rng.random() < 0.3
    restrict = not cancel and rng.random() < 0.3
    while True:
        lhs, delay = sequence(rng, 0, 2), rng.randrange(2)
        rhs = sequence(rng, lhs.shortest + delay, 2)
        seen, never = sequence(rng, 0, 3), sequence(rng, 0, 2)
        first, second = sequence(rng, 0, 1), sequence(rng, 0, 1)
        nodes = [lhs, rhs, seen, never, first, second]
        if any(max(lengths(node)) >= depth - 1 or min(lengths(node)) < 0 or node.ways > 256
               for node in nodes):
            continue
        if lhs.longest + delay + rhs.longest < depth - 1:
            break
    # The antecedent counts as reached once every check of the attempt is due.
    last = delay + max(lengths(rhs))
    # Conditions that other terms read too, so that some matches are always canceled.
    off, canceled = rng.choice([("x", lambda row: row["x"]), ("!y", lambda row: not row["y"]),
                                ("x || !y", lambda row: row["x"] or not row["y"])])
    iff = f"disable iff ({off}) " if cancel else ""
    lines = [f"  rule: assume property (@(posedge clk) {first.text} |-> {second.text});"
             ] * restrict + [
        f"  p: assert property (@(posedge clk) {iff}{lhs.text} {'|=>' if delay else '|->'} "
        f"{rhs.text});",
        f"  c: cover property (@(posedge clk) {iff}{seen.text});",
        f"  n: assert property (@(posedge clk) {iff}not {never.text});"]
    source = "\n".join(["module m(input logic clk, x, y);", "  wire w = x;", *lines, "endmodule"])

    def fails(h, now, before, after, wait):
        for start in range(now + 1):
            if cancel and any(canceled(row) for row in h[start:]):
                continue
            for end in before.ends(h, start, now):
                if end <= now and not after.ends(h, end + wait, now):
                    return True
        return False

    def results(h):
        now, found = len(h) - 1, set()
        if fails(h, now, lhs, rhs, delay):
            found.add("p")
        for start in range(now + 1):
            if cancel and any(canceled(row) for row in h[start:]):
                continue
            if now in seen.ends(h, start, now):
                found.add("c")
            if now in never.ends(h, start, now):
                found.add("n")
            if now - last in lhs.ends(h, start, now):
                found.add("trigger")
        return found

    def legal(h):
        return not restrict or not fails(h, len(h) - 1, first, second, 0)

    rows = [{"x": x, "y": y} for x in (0, 1) for y in (0, 1)]
    earliest, histories = {}, [[]]
    for n in range(1, depth + 1):
        histories = [h + [row] for h in histories for row in rows]
        histories = [h for h in histories if legal(h)]
        if not histories:
            return generated(exe, rng, sim)
        for h in histories:
            for label in results(h) - earliest.keys():
                earliest[label] = n - 1
        if len(earliest) == 4:
            break
    code = 1 if earliest.keys() & {"p", "n"} else 0 if "c" in earliest else 4
    data = test(exe, source, code, ("--antecedents",), depth=depth)
    for goal in data["properties"]:
        label = goal["id"]
        check(goal.get("sample") == earliest.get(label), (source, earliest, goal))
        if "trace" in goal:
            h = [{name: row[name] for name in "xy"} for row in goal["trace"]]
            check(label in results(h) and all(legal(h[:n + 1]) for n in range(len(h))),
                  (source, goal))
    trigger = data["properties"][0]["antecedent"]
    check("antecedent" not in data["properties"][2], source)
    # After an empty repetition a consequent can end without a check at its last sample.
    if "[*0" not in rhs.text:
        check(trigger.get("completion_sample") == earliest.get("trigger"),
              (source, earliest, trigger))
    if "trace" in trigger and "[*0" not in rhs.text:
        h = [{name: row[name] for name in "xy"} for row in trigger["trace"]]
        check("trigger" in results(h) and trigger["sample"] == earliest["trigger"] - last,
              (source, trigger))
    if sim and "p" in earliest and not cancel and "$past" not in source:
        run_replay(exe, source.replace("m(input logic clk, x, y);",
                                       "m(input logic clk, x, y); logic q = 0; "
                                       "always_ff @(posedge clk) q <= x;"), sim, "p", 1, depth)
    return len(earliest.keys() - {"trigger"})


def shared(exe, rng):
    """Conditions that reach far back, repeated in several ways. The checker keeps terms that
    several of them share. Each cover needs a match in which one repetition was false, which
    registers with the earlier values show, so it can never be reached."""
    covers = []
    for number in range(4):
        first = rng.randint(2, 4)
        back, low = rng.randint(2, first), rng.randint(1, 3)
        high = low + rng.randint(0, 2)
        ways = [f"(1 ##{first + count - 1} " + (
                    "0)" if rng.random() < 0.3 else
                    f"y{(ago := rng.randrange(count))} != x{back + ago})")
                for count in range(low, high + 1)]
        rng.shuffle(ways)
        past = f"$past(w, {back})"
        term = f"{past} == y" if rng.random() < 0.3 else f"y == {past}"
        covers.append(f"  c{number}: cover property (@(posedge clk) ({' or '.join(ways)}) "
                      f"intersect (1 ##{first} ({term})[*{low}:{high}]));")
    names = [f"{name}{i}" for name in "xy" for i in range(9)]
    body = ["wire w = x, x0 = x, y0 = y;",
            f"logic {', '.join(name for name in names if name[1] != '0')};",
            "always_ff @(posedge clk) begin", *(f"{name[0]}{int(name[1]) + 1} <= {name};"
                                                for name in names if name[1] != "8"), "end"]
    source = "\n".join(["module m(input logic clk, x, y);", " ".join(body), *covers, "endmodule"])
    data = test(exe, source, 4, depth=9)
    check(all(p["status"] == "NOT_REACHED" for p in data["properties"]), (source, data))


def goals(exe, body, code, depth=6, options=()):
    data = test(exe, "module m(input logic clk, a, b, input logic [1:0] d); logic q = 0, s = 0; "
                     "always_ff @(posedge clk) begin q <= a; s <= q; end "
                     f"{body} endmodule", code, options, depth=depth)
    return {p["id"]: p.get("sample") for p in data["properties"]}


def directed(exe):
    # The last chance decides, and each way to match the antecedent asks for its own check.
    check(goals(exe, "p: assert property (@(posedge clk) a |-> ##[1:3] b);", 1) == {"p": 3}, "p")
    check(goals(exe, "p: assert property (@(posedge clk) a |-> ##[1:2] (a ##1 b));", 1)
          == {"p": 2}, "both ways end early")
    check(goals(exe, "p: assert property (@(posedge clk) a ##[1:3] a |=> b);", 1) == {"p": 2}, "p")
    check(goals(exe, "p: assert property (@(posedge clk) a |=> ##[0:1] q || s);", 0)
          == {"p": None}, "p")
    check(goals(exe, "c: cover property (@(posedge clk) a[*2:4] ##[1:2] b);", 0) == {"c": 2}, "c")
    # A condition of several bits counts as true if one of them is set.
    check(goals(exe, "p: assert property (@(posedge clk) 1 |-> (d & 2) or (d & 2) == 0);", 0)
          == {"p": None}, "bits")
    # The condition cancels every way to match.
    check(goals(exe, "c: cover property (@(posedge clk) disable iff (b) (a && b) or (a ##1 b)"
                     " or (a ##3 a));", 0) == {"c": 3}, "disable")
    # The inner sequence must end in time, and here only its longer way can match.
    check(goals(exe, "c: cover property (@(posedge clk) ((!q && !s) ##[1:2] s) within (1 ##1 1));",
                4) == {"c": None}, "within")
    check(goals(exe, "c: cover property (@(posedge clk) q within (1 ##1 1));", 0) == {"c": 1},
          "within, later start")
    # A shared condition from three samples back, read in the second way after the first one. The
    # condition at the end of the longer way can never hold with it.
    for wire in ("wire w = a;", "logic w; always_comb w = a;"):
        check(goals(exe, f"{wire} logic e1, e2, w1, w2, w3, w4, w5; "
                         "always_ff @(posedge clk) begin e1 <= b; e2 <= e1; w1 <= a; w2 <= w1; "
                         "w3 <= w2; w4 <= w3; w5 <= w4; end c: cover property (@(posedge clk) "
                         "((1 ##4 0) or (1 ##5 e2 != w5)) intersect "
                         "(1 ##3 (b == $past(w, 3))[*1:3]));", 4, depth=8) == {"c": None}, wire)
    # The second way of an assumption is due first.
    check(goals(exe, "r: assume property (@(posedge clk) (1 ##1 0) or a |-> 0); "
                     "c: cover property (@(posedge clk) a);", 4) == {"c": None}, "assumption")
    # Only the second way reads the register. The other goal has a solver of its own.
    check(goals(exe, "logic z = 0; always_ff @(posedge clk) z <= b; "
                     "c: cover property (@(posedge clk) (a && !a) or (q ##1 q)); "
                     "k: cover property (@(posedge clk) z);", 0) == {"c": 2, "k": 1}, "cone")
    # Without a fixed end there are none of these in a proof, except one sample ahead.
    for term in ("a |-> ##[0:1] q", "not (q && !q)", "a |=> q or b"):
        for options in (["--k-induct", "p", "m", "1"], ["--find-invariant", "p", "m"]):
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "design.sv"
                source.write_text("module m(input logic clk, a, b); logic q = 0; always_ff "
                                  "@(posedge clk) q <= a; p: assert property (@(posedge clk) "
                                  f"{term}); endmodule")
                r = subprocess.run([exe, *options, source, Path(tmp) / "out"],
                                   capture_output=True, text=True, timeout=60)
                check(r.returncode == 0, (term, options, r))
    # Values read outside a memory. The report names those that a witness needs, whichever way
    # it takes.
    free = "".join(f"free{i}: cover property (@(posedge clk) (a && !a) or "
                   f"((d == 3 || d == {i}) && mem[d] == 0)); " for i in range(3))
    data = test(exe, "module m(input logic clk, a, input logic [1:0] d); "
                     "logic [1:0] mem [0:2] = '{default: 0}; "
                     f"always_ff @(posedge clk) if (d < 3) mem[d] <= 1; {free}"
                     "read: cover property (@(posedge clk) (a && !a) or (d == 3 && mem[d] == 2)); "
                     "endmodule", 0)
    reads = [p.get("unknown_reads") for p in data["properties"]]
    check(reads == [None, None, None, [{"memory": "mem", "sample": 0}]], data)
    data = test(exe, "module m(input logic clk, a, input logic [1:0] d); "
                     "logic [1:0] mem [0:2] = '{default: 0}; "
                     "always_ff @(posedge clk) if (d < 3) mem[d] <= 1; "
                     "r: assume property (@(posedge clk) (a && !a) or a |-> mem[d] == 2); "
                     "c: cover property (@(posedge clk) a); endmodule", 0)
    check(data["properties"][0].get("unknown_reads") == [{"memory": "mem", "sample": 0}], data)


def rejected(exe):
    def fails(term, message):
        test(exe, "module m(input logic clk, a, b); logic q = 0; always_ff @(posedge clk) q <= a; "
                  f"p: {term}; endmodule", REJECTED, message=message)
    bound = "expected a delay or repetition count with an upper bound up to 256"
    fails("assert property (@(posedge clk) a |-> ##[1:$] b)", bound)
    fails("cover property (@(posedge clk) a[*1:$] ##1 b)", bound)
    fails("cover property (@(posedge clk) a ##257 b)", bound)
    fails("assert property (@(posedge clk) a[*0:2] |=> b)",
          "|=> and #=# after a sequence with an empty match")
    fails("cover property (@(posedge clk) a[->1:2] ##1 b)", "expected a consecutive repetition")
    fails("cover property (@(posedge clk) a ##200 b ##[50:60] a)",
          "sequence exceeds 256 samples or terms")
    fails("cover property (@(posedge clk) a ##[0:20] b ##[0:20] a)",
          "sequence has more than 256 alternatives")
    fails("cover property (@(posedge clk) (a ##1 b) intersect (a ##2 b))",
          "the lengths of the two sequences never fit")
    fails("cover property (@(posedge clk) a ##[1:2] ($past(b, 2) == b))",
          "$past requires 2 previous samples, but only 1 is certain here")
    fails("cover property (@(posedge clk) disable iff (a && b) a or (a ##1 b))",
          "disable iff across samples requires an OR of terms")
    fails("assert property (@(posedge clk) a ##[1:2] a |-> $past(b, 2) == b)",
          "$past requires 2 previous samples, but only 1 is certain here")
    for term in ("a ##[1:2] b |-> q", "a |-> ##[1:2] b", "(a or b) |-> q"):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "design.sv"
            source.write_text("module m(input logic clk, a, b); logic q = 0; always_ff "
                              "@(posedge clk) q <= a; p: assert property (@(posedge clk) "
                              f"{term}); endmodule")
            r = subprocess.run([exe, "--k-induct", "p", "m", "1", source, Path(tmp) / "out"],
                               capture_output=True, text=True, timeout=60)
            check(r.returncode == REJECTED and "expected all assertion clauses due together at "
                  "sample 0 or 1" in r.stderr, (term, r))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay failures")
    args = parser.parse_args()
    exe, rng = args.exe.resolve(), random.Random(args.seed)
    directed(exe)
    rejected(exe)
    found = sum(generated(exe, rng, args.sim) for _ in range(args.count))
    for _ in range(args.count):
        shared(exe, rng)
    print(f"{args.count} designs with sequences of several lengths checked, "
          f"{found} of {3 * args.count} goals reached")


if __name__ == "__main__":
    main()
