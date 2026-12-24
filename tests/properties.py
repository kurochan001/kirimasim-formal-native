# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Operators on properties: not, and, or, implies, iff, if, case, implications inside others,
#-#, #=#, nexttime, always and eventually with a range, strong and weak.

The expected result comes from all input histories up to the bound. For each start of an attempt
the test works out whether the property holds, has failed or is still open, with the rules of
the standard for each operator. An attempt fails at the first sample at which this is certain.
"""
import argparse
import random
import subprocess
import tempfile
from pathlib import Path

from combinational import test
from loops import run as run_replay
from random_diff import check
from ranges import leaf, lengths, sequence

REJECTED = 2


class Prop:
    """A property with its text, the last sample it can read and its result: True, False or
    None while it is open."""

    def __init__(self, text, longest, result):
        self.text, self.longest, self.result = text, longest, result


def negation(value):
    return None if value is None else not value


def every(values):
    values = list(values)
    return False if False in values else None if None in values else True


def some(values):
    return negation(every(negation(value) for value in values))


def small(rng, position):
    """A sequence without an empty match."""
    while True:
        node = sequence(rng, position, rng.choice([0, 0, 1]))
        if min(lengths(node)) >= 0 and max(lengths(node)) <= 3 and node.ways <= 6:
            return node


def plain(rng, position):
    node = small(rng, position)

    def result(h, s, now):
        ends = node.ends(h, s, now)
        return False if not ends else True if min(ends) <= now else None
    text = node.text
    # An expression alone is not a sequence here, but strong and weak need one.
    if rng.random() < 0.2:
        text = f"{rng.choice(['strong', 'weak'])}({text})"
    return Prop(text, max(lengths(node)), result)


def after(rng, position, deep):
    """s |-> p, s |=> p and their duals s #-# p and s #=# p."""
    node, delay, dual = small(rng, position), rng.randrange(2), rng.random() < 0.3
    body = prop(rng, position + node.shortest + delay, deep - 1)

    def result(h, s, now):
        found = [body.result(h, e + delay, now) if e <= now else None
                 for e in node.ends(h, s, now)]
        if dual:
            return some(v if e <= now else None if v is None else v for v, e in
                        zip(found, node.ends(h, s, now)))
        return every(found)
    sign = (("#-#", "#=#") if dual else ("|->", "|=>"))[delay]
    return Prop(f"({node.text} {sign} {body.text})",
                max(lengths(node)) + delay + body.longest, result)


def moved(rng, position, deep):
    """nexttime, and always or eventually with a range."""
    kind = rng.choice(["next", "all", "some"])
    first = rng.randint(0, 2)
    last = first if kind == "next" else rng.randint(first, 2)
    body = prop(rng, position + first, deep - 1)
    strong = rng.random() < 0.5
    name = {"next": ("nexttime", "s_nexttime"), "all": ("always", "s_always"),
            "some": ("eventually", "s_eventually")}[kind][strong]
    span = f"[{first}]" if kind == "next" else f"[{first}:{last}]"
    if kind == "next" and first == 1 and rng.random() < 0.5:
        span = ""

    def result(h, s, now):
        values = (body.result(h, s + i, now) for i in range(first, last + 1))
        return some(values) if kind == "some" else every(values)
    return Prop(f"({name} {span} {body.text})", last + body.longest, result)


def choice(rng, position, deep):
    one, two = prop(rng, position, deep - 1), prop(rng, position, deep - 1)
    longest = max(one.longest, two.longest)
    if rng.random() < 0.5:
        text, holds = leaf(rng, position)
        other = rng.random() < 0.7

        def result(h, s, now):
            if s > now:
                return None
            return one.result(h, s, now) if holds(h, s) else \
                two.result(h, s, now) if other else True
        # The else belongs to the nearest if, so the text needs its parentheses.
        return Prop(f"(if ({text}) {one.text}{f' else {two.text}' if other else ''})", longest,
                    result)
    values = rng.sample(range(4), rng.randint(1, 3))
    split = rng.randint(1, len(values))
    first, second = values[:split], values[split:]
    default = prop(rng, position, deep - 1) if rng.random() < 0.6 else None

    def selected(h, s, now):
        if s > now:
            return None
        value = 2 * h[s]["x"] + h[s]["y"]
        body = one if value in first else two if value in second else default
        return body.result(h, s, now) if body else True
    items = "".join(f"{', '.join(map(str, group))}: {body.text}; "
                    for group, body in ((first, one), (second, two)) if group)
    if default:
        items += f"default: {default.text}; "
        longest = max(longest, default.longest)
    return Prop(f"(case ({{x, y}}) {items}endcase)", longest, selected)


def prop(rng, position, deep):
    """A random property. Every attempt has at least "position" samples before it."""
    if deep <= 0 or rng.random() < 0.15:
        return plain(rng, position)
    kind = rng.choice(["not", "and", "or", "implies", "iff", "after", "after", "after", "moved",
                       "choice"])
    if kind == "after":
        return after(rng, position, deep)
    if kind == "moved":
        return moved(rng, position, deep)
    if kind == "choice":
        return choice(rng, position, deep)
    one = prop(rng, position, deep - 1)
    if kind == "not":
        return Prop(f"(not {one.text})", one.longest,
                    lambda h, s, now: negation(one.result(h, s, now)))
    two = prop(rng, position, deep - 1)
    rules = {"and": lambda a, b: every([a, b]), "or": lambda a, b: some([a, b]),
             "implies": lambda a, b: some([negation(a), b]),
             "iff": lambda a, b: every([some([negation(a), b]), some([negation(b), a])])}
    return Prop(f"({one.text} {kind} {two.text})", max(one.longest, two.longest),
                lambda h, s, now: rules[kind](one.result(h, s, now), two.result(h, s, now)))


def fails(body, h, canceled):
    now = len(h) - 1
    return any(body.result(h, s, now) is False and not any(canceled(row) for row in h[s:])
               for s in range(now + 1))


def generated(exe, rng, sim, skipped):
    depth, cancel = 6, rng.random() < 0.3
    never = lambda row: False
    text, canceled = rng.choice([("x", lambda row: row["x"]), ("!y", lambda row: not row["y"])]) \
        if cancel else ("", never)
    iff = f"disable iff ({text}) " if cancel else ""
    while True:
        goals = [prop(rng, 0, 2) for _ in range(3)]
        rule = prop(rng, 0, 1) if not cancel and rng.random() < 0.4 else None
        if all(one.longest < depth for one in goals + [rule] * bool(rule)):
            break
    lines = [f"  rule: assume property (@(posedge clk) {rule.text});"] if rule else []
    lines += [f"  p{i}: assert property (@(posedge clk) {iff}{one.text});"
              for i, one in enumerate(goals)]
    # An assertion that holds everywhere could also mean that nothing was checked.
    lines += [f"  n{i}: assert property (@(posedge clk) {iff}not {one.text});"
              for i, one in enumerate(goals)]
    source = "\n".join(["module m(input logic clk, x, y);", "  wire w = x;", *lines, "endmodule"])
    bodies = {f"p{i}": one for i, one in enumerate(goals)}
    bodies |= {f"n{i}": Prop("", one.longest, lambda h, s, now, one=one:
                             negation(one.result(h, s, now))) for i, one in enumerate(goals)}

    rows = [{"x": x, "y": y} for x in (0, 1) for y in (0, 1)]
    earliest, histories = {}, [[]]
    for n in range(1, depth + 1):
        histories = [h + [row] for h in histories for row in rows]
        if rule:
            histories = [h for h in histories if not fails(rule, h, never)]
        if not histories:
            return generated(exe, rng, sim, skipped)
        for h in histories:
            for label in bodies.keys() - earliest.keys():
                if fails(bodies[label], h, canceled):
                    earliest[label] = n - 1
        if len(earliest) == len(bodies):
            break
    with tempfile.TemporaryDirectory() as tmp:
        sv = Path(tmp) / "design.sv"
        sv.write_text(source)
        r = subprocess.run([exe, "m", str(depth), sv, Path(tmp) / "out"], capture_output=True,
                           text=True, timeout=60)
    if r.returncode == REJECTED and "more than 256" in r.stderr:
        skipped.append(source)
        return generated(exe, rng, sim, skipped)
    data = test(exe, source, 1 if earliest else 0, depth=depth)
    for goal in data["properties"]:
        label = goal["id"]
        check(goal.get("sample") == earliest.get(label), (source, earliest, goal))
        if "trace" in goal:
            h = [{name: row[name] for name in "xy"} for row in goal["trace"]]
            check(fails(bodies[label], h, canceled), (source, goal))
            check(not rule or not any(fails(rule, h[:n + 1], never) for n in range(len(h))),
                  (source, goal))
    if sim and earliest and not cancel and "$past" not in source:
        run_replay(exe, source.replace("m(input logic clk, x, y);",
                                       "m(input logic clk, x, y); logic q = 0; "
                                       "always_ff @(posedge clk) q <= x;"), sim,
                   rng.choice(sorted(earliest)), 1, depth)
    return len(earliest)


def goals(exe, body, code, depth=6, options=()):
    data = test(exe, "module m(input logic clk, a, b, c, input logic [1:0] d); logic q = 0, s = 0;"
                     " always_ff @(posedge clk) begin q <= a; s <= q; end "
                     f"{body} endmodule", code, options, depth=depth)
    return {p["id"]: p for p in data["properties"]}


def directed(exe):
    def sample(text, expected, kind="assert property"):
        code = 1 if kind[0] == "a" and expected is not None else 0
        found = goals(exe, f"p: {kind} (@(posedge clk) {text});", code)["p"]
        check(found.get("sample") == expected, (text, found))
    # always without a range asks for the same at every sample as the attempts do.
    sample("always (a |=> q)", None)
    sample("always (a |=> b)", 1)
    sample("a |-> nexttime q", None)
    sample("a |-> nexttime[2] s", None)
    sample("a |-> s_eventually [1:2] q", None)
    sample("a |-> if (b) ##1 q else c", 0)
    sample("a |-> not (b ##1 !q)", None)
    sample("a |-> b |=> q", None)
    sample("(a |=> q) and (q |=> s)", None)
    sample("(a |=> b) or (b |-> ##2 c)", 2)
    # The first way to match decides about the consequent.
    sample("first_match(a ##[1:3] b) |-> $past(a) || !$past(b)", None)
    sample("a ##[1:3] b |-> $past(a) || !$past(b)", 2)
    sample("a |-> first_match(##[1:3] b) ##0 b", 3)
    sample("a |-> first_match(##[1:3] b) ##0 c", 1)
    sample("a |-> ##[1:3] b ##0 c", 3)
    # An empty repetition takes no sample.
    sample("a ##1 b[*0:2] ##1 c", 1, "cover property")
    sample("a ##1 b[*0] ##2 c", 2, "cover property")
    sample("(!a && !b && !q)[*0:3] ##1 s", 2, "cover property")
    sample("a[*0:1] |-> b", 0)
    sample("a #=# b", 1, "cover property")
    sample("a ##1 b #-# q ##1 s", 2, "cover property")
    sample("strong(a ##1 b)", 1, "cover property")
    sample("a ##1 q", 1, "cover sequence")
    # restrict is an assumption in a proof.
    found = goals(exe, "r: restrict property (@(posedge clk) !a); "
                       "p: assert property (@(posedge clk) !q);", 0)
    check(found["p"]["status"] == "BOUNDED_SAFE", found)
    # The antecedent of the outer implication is the one that the report counts.
    found = goals(exe, "p: assert property (@(posedge clk) a |-> if (b) ##1 q else nexttime q);",
                  0, options=("--antecedents",))["p"]["antecedent"]
    check((found["status"], found["sample"], found["completion_sample"]) == ("REACHED", 0, 1),
          found)
    # Named properties with operators, and one inside the other.
    found = goals(exe, "property held(x, y); x |=> y; endproperty "
                       "property both(x); held(x, q) and not (x ##1 !q); endproperty "
                       "p: assert property (@(posedge clk) c |-> both(a)); "
                       "f: assert property (@(posedge clk) c |-> held(a, b));", 1)
    check((found["p"].get("sample"), found["f"]["sample"]) == (None, 1), found)
    # Without a longer history the proofs take them as well.
    for text in ("a |=> if (q) 1 else 0", "a |-> nexttime q", "(a |=> q) and (!a |=> !q)",
                 "a |-> not ##1 !q", "a implies nexttime q", "always (a |=> q)",
                 "a iff nexttime q"):
        for options in (["--k-induct", "p", "m", "1"], ["--find-invariant", "p", "m"]):
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "design.sv"
                source.write_text("module m(input logic clk, a, b); logic q = 0; always_ff "
                                  "@(posedge clk) q <= a; p: assert property (@(posedge clk) "
                                  f"{text}); endmodule")
                r = subprocess.run([exe, *options, source, Path(tmp) / "out"],
                                   capture_output=True, text=True, timeout=60)
                check(r.returncode == 0, (text, options, r))


def rejected(exe):
    def fails(term, message):
        test(exe, "module m(input logic clk, a, b); logic q = 0; always_ff @(posedge clk) q <= a; "
                  f"p: {term}; endmodule", REJECTED, message=message)
    ranged = "expected a range with an upper bound up to 256"
    fails("assert property (@(posedge clk) a |-> always q)", ranged)
    fails("assert property (@(posedge clk) a |-> s_eventually q)", ranged)
    fails("assert property (@(posedge clk) a |-> always [1:$] q)", ranged)
    for word in ("until", "s_until", "until_with", "s_until_with"):
        fails(f"assert property (@(posedge clk) a {word} b)", "unsupported temporal operator")
    fails("assert property (@(posedge clk) accept_on (b) a |=> q)",
          "unsupported property expression")
    for text in ("not a", "a |-> b", "a |=> b", "(a |-> b) and q", "nexttime a", "always a",
                 "a #-# not b"):
        fails(f"cover property (@(posedge clk) {text})", "a cover needs a sequence")
    fails("assert property (@(posedge clk) nexttime[200] (a |-> nexttime[60] b))",
          "property spans more than 256 samples")
    fails("assert property (@(posedge clk) (a ##[0:20] b |-> q) or (b ##[0:20] a |-> q))",
          "property has more than 256 cases")
    fails("assert property (@(posedge clk) a |-> nexttime ($past(b, 2) == b))",
          "$past requires 2 previous samples, but only 1 is certain here")
    fails("assert property (@(posedge clk) a |-> @(negedge clk) b)",
          "only @(posedge clk) is supported")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=60)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay failures")
    args = parser.parse_args()
    exe, rng, skipped = args.exe.resolve(), random.Random(args.seed), []
    directed(exe)
    rejected(exe)
    found = sum(generated(exe, rng, args.sim, skipped) for _ in range(args.count))
    check(len(skipped) <= args.count // 4 + 2, skipped)
    print(f"{args.count} designs with operators on properties checked, {found} of "
          f"{6 * args.count} assertions fail, {len(skipped)} others had too many cases")


if __name__ == "__main__":
    main()
