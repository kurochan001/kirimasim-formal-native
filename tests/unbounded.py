# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Sequences without an upper bound, such as ##[1:$], [*0:$], [->2] and [=2], and properties that
go on, such as until and always.

Two methods give the expected result. The first one works out for all input histories up to a
small bound at which samples a sequence can end and when a property has certainly failed. The
second one replaces each $ by a number beyond the depth, which must not change any result. It
also covers resets, conditions that read registers and reads outside a vector.
"""
import argparse
import json
import random
import subprocess
import tempfile
import time
from pathlib import Path

from combinational import test
from loops import run as run_replay
from random_diff import check
from ranges import leaf

REJECTED = 2
DEPTH = 5
# Beyond the last sample every condition is open. Each sequence here can end that far away.
LIMIT = DEPTH + 16


class History:
    def __init__(self, rows):
        self.rows, self.now, self.cache = rows, len(rows) - 1, {}


class Seq:
    """A sequence with the ends of its matches from a sample. An empty match from s ends at s - 1.
    "maybe" says whether conditions beyond the last known sample hold."""

    def __init__(self, text, shortest, compute, unbounded=False):
        self.text, self.shortest, self.compute = text, shortest, compute
        self.unbounded = unbounded

    def ends(self, h, s, maybe=True):
        key = id(self), s, maybe
        if key not in h.cache:
            h.cache[key] = {e for e in self.compute(h, s, maybe) if e <= LIMIT} if s <= LIMIT \
                else set()
        return h.cache[key]


def holds(test, h, t, maybe):
    return test(h.rows, t) if t <= h.now else maybe


def count(rng, low, high):
    """A range as text with its two ends. Without an upper one the second is None."""
    first = rng.randint(low, high)
    if rng.random() < 0.5:
        return f"[{first}:$]", first, None
    last = rng.randint(first, high)
    return (f"{first}" if first == last else f"[{first}:{last}]"), first, last


def condition(rng, position):
    text, test = leaf(rng, position)
    return Seq(text, 0, lambda h, s, maybe: {s} if holds(test, h, s, maybe) else set())


def repeated(rng, body):
    text, low, high = count(rng, 0, 2)

    def compute(h, s, maybe):
        result, last, n = set(), {s - 1}, 0
        seen = set()
        while last and (high is None or n <= high):
            if n >= low:
                result |= last
                if high is None and last <= seen:
                    break
                seen |= last
            last = {e for one in last for e in body.ends(h, one + 1, maybe)}
            n += 1
        return result
    return Seq(f"({body.text}[*{text.strip('[]')}])", (body.shortest + 1) * low - 1, compute,
               high is None or body.unbounded)


def counted(rng, position):
    """b[->n] ends at the n-th b, and b[=n] at any sample with n of them behind."""
    word, test = leaf(rng, position)
    goto = rng.random() < 0.6
    text, low, high = count(rng, 0 if rng.random() < 0.2 else 1, 2)

    def compute(h, s, maybe):
        result = {s - 1} if low == 0 else set()
        # The numbers that are possible so far.
        numbers = {0}
        for t in range(s, LIMIT + 1):
            known = t <= h.now
            hit = holds(test, h, t, maybe)
            missed = not hit if known else maybe
            after = {n + 1 for n in numbers if hit} | {n for n in numbers if missed}
            good = {n + 1 for n in numbers if hit} if goto else after
            if any(n >= low and (high is None or n <= high) for n in good):
                result.add(t)
            numbers = after
        return result
    return Seq(f"({word}[{'->' if goto else '='}{text.strip('[]')}])", low - 1, compute, True)


def joined(rng, first, position, deep):
    text, low, high = count(rng, 0, 2)
    second = sequence(rng, position + max(first.shortest + low, 0), deep - 1)

    def compute(h, s, maybe):
        result = set()
        for one in first.ends(h, s, maybe):
            for wait in range(low, (LIMIT if high is None else high) + 1):
                if one + wait > LIMIT or (wait == 0 and one < s):
                    continue
                result |= {e for e in second.ends(h, one + wait, maybe) if wait or e >= one}
        return result
    return Seq(f"({first.text} ##{text} {second.text})", first.shortest + low + second.shortest,
               compute, high is None or first.unbounded or second.unbounded)


def delayed(rng, position):
    """A delay counts from the start if nothing comes before it."""
    text, low, high = count(rng, 0, 2)
    body = condition(rng, position + low)

    def compute(h, s, maybe):
        last = LIMIT if high is None else s + high
        return {e for t in range(s + low, last + 1) for e in body.ends(h, t, maybe)}
    return Seq(f"(##{text} {body.text})", low, compute, high is None)


def first_of(body):
    def compute(h, s, maybe):
        sure = body.ends(h, s, False)
        if not maybe:
            some = body.ends(h, s, True)
            return {e for e in sure if e == min(sure) and e <= min(some)}
        return {e for e in body.ends(h, s, True) if not sure or e <= min(sure)}
    return Seq(f"(first_match({body.text}))", body.shortest, compute, body.unbounded)


# Texts of parts that can never match, such as "x intersect y[->2]". The simulator rejects them
# even if the whole sequence can match without them.
hopeless = set()


def combined(rng, position, deep):
    one, two = sequence(rng, position, deep - 1), sequence(rng, position, deep - 1)
    kind = rng.choice(["or", "or", "and", "intersect", "throughout", "within"])
    shortest = max(one.shortest, two.shortest)
    if kind == "or":
        shortest = min(one.shortest, two.shortest)

        def compute(h, s, maybe):
            return one.ends(h, s, maybe) | two.ends(h, s, maybe)
    elif kind == "and":
        def compute(h, s, maybe):
            return {max(a, b) for a in one.ends(h, s, maybe) for b in two.ends(h, s, maybe)}
    elif kind == "intersect":
        def compute(h, s, maybe):
            return one.ends(h, s, maybe) & two.ends(h, s, maybe)
    elif kind == "throughout":
        text, test = leaf(rng, position)
        one, shortest = Seq(text, 0, None), two.shortest

        def compute(h, s, maybe):
            return {e for e in two.ends(h, s, maybe)
                    if all(holds(test, h, t, maybe) for t in range(s, e + 1))}
    else:
        def compute(h, s, maybe):
            return {e for e in two.ends(h, s, maybe)
                    if any(a <= e for start in range(s, e + 2)
                           for a in one.ends(h, start, maybe))}
    result = Seq(f"({one.text} {kind} {two.text})", shortest, compute,
                 one.unbounded or two.unbounded)
    if not possible(result):
        hopeless.add(result.text)
    return result


def possible(node):
    return node.ends(History([]), 0)


def sequence(rng, position, deep):
    """A random sequence. Every attempt has at least "position" samples before it."""
    if deep <= 0 or rng.random() < 0.2:
        result = counted(rng, position) if rng.random() < 0.3 else condition(rng, position)
    elif rng.random() < 0.65:
        result = joined(rng, sequence(rng, position, deep - 1), position, deep)
    else:
        result = combined(rng, position, deep)
    if rng.random() < 0.08:
        result = first_of(result)
    if rng.random() < 0.08:
        result = delayed(rng, position)
    result = repeated(rng, result) if rng.random() < 0.25 else result
    return result if possible(result) else sequence(rng, position, deep)


def visible(rng, position, deep, unbounded=None):
    """One without an empty match, which can end within the depth."""
    while True:
        node = sequence(rng, position, deep)
        ends = possible(node)
        if 0 <= min(ends) < DEPTH - 1 and unbounded in (None, node.unbounded):
            return node


class Prop:
    """A property with the question whether an attempt from a sample has failed so far."""

    def __init__(self, text, failed):
        self.text, self.failed = text, failed


def plain(rng, position):
    node = visible(rng, position, rng.choice([0, 1, 1]))
    if rng.random() < 0.25:
        return Prop(f"(not {node.text})",
                    lambda h, s: any(e <= h.now for e in node.ends(h, s)))
    return Prop(node.text, lambda h, s: s <= h.now and not node.ends(h, s))


def prop(rng, position, deep):
    if deep <= 0 or rng.random() < 0.15:
        return plain(rng, position)
    kind = rng.choice(["after", "after", "until", "until", "always", "next", "and", "or", "if"])
    if kind == "after":
        node, delay = visible(rng, position, 1), rng.randrange(2)
        body = prop(rng, position + node.shortest + delay, deep - 1)
        return Prop(f"({node.text} {('|->', '|=>')[delay]} {body.text})",
                    lambda h, s: any(e <= h.now and body.failed(h, e + delay)
                                     for e in node.ends(h, s)))
    if kind == "until":
        body, (text, test) = prop(rng, position, deep - 1), leaf(rng, position)
        extra = rng.random() < 0.5

        def failed(h, s):
            for t in range(s, h.now + 1):
                end = test(h.rows, t)
                if (extra or not end) and body.failed(h, t):
                    return True
                if end:
                    return False
            return False
        return Prop(f"({body.text} until{'_with' * extra} {text})", failed)
    if kind == "always":
        start = rng.choice([None, 0, 1, 2])
        body = prop(rng, position + (start or 0), deep - 1)
        return Prop(f"(always {'' if start is None else f'[{start}:$] '}{body.text})",
                    lambda h, s: any(body.failed(h, t)
                                     for t in range(s + (start or 0), h.now + 1)))
    if kind == "next":
        body = prop(rng, position + 1, deep - 1)
        return Prop(f"(nexttime {body.text})", lambda h, s: body.failed(h, s + 1))
    one, two = prop(rng, position, deep - 1), prop(rng, position, deep - 1)
    if kind == "if":
        text, test = leaf(rng, position)
        return Prop(f"(if ({text}) {one.text} else {two.text})",
                    lambda h, s: s <= h.now and (one if test(h.rows, s) else two).failed(h, s))
    if kind == "and":
        return Prop(f"({one.text} and {two.text})",
                    lambda h, s: one.failed(h, s) or two.failed(h, s))
    return Prop(f"({one.text} or {two.text})", lambda h, s: one.failed(h, s) and two.failed(h, s))


def happens(node, h, canceled):
    """Whether an attempt that is not canceled fails or, for a sequence, ends now."""
    def event(s):
        return node.failed(h, s) if isinstance(node, Prop) else h.now in node.ends(h, s)
    return any(event(s) and not any(canceled(row) for row in h.rows[s:])
               for s in range(h.now + 1))


def generated(exe, rng, sim, skipped):
    cancel = rng.random() < 0.3
    text, canceled = rng.choice([("x", lambda row: row["x"]), ("!y", lambda row: not row["y"])]) \
        if cancel else ("", lambda row: False)
    iff = f"disable iff ({text}) " if cancel else ""
    goals = {f"p{i}": prop(rng, 0, 2) for i in range(3)}
    # Only an antecedent, a cover and "not" ask for the ends of the whole sequence.
    long = visible(rng, 0, 2, True)
    form = rng.choice(("not {}", "not {}", "not strong({})", "not weak({})"))
    goals["n"] = Prop(form.format(long.text), lambda h, s: h.now in long.ends(h, s))
    delay = rng.randrange(2)
    after = leaf(rng, long.shortest + delay)
    goals["i"] = Prop(f"{long.text} {('|->', '|=>')[delay]} {after[0]}",
                      lambda h, s: h.now - delay in long.ends(h, s)
                      and not after[1](h.rows, h.now))
    covers = {f"c{i}": visible(rng, 0, 2, True) for i in range(3)}
    rule = prop(rng, 0, 1) if not cancel and rng.random() < 0.4 else None

    def source(names, rule=rule):
        lines = [f"  rule: assume property (@(posedge clk) {rule.text});"] if rule else []
        lines += [f"  {name}: assert property (@(posedge clk) {iff}{one.text});"
                  for name, one in goals.items() if name in names]
        lines += [f"  {name}: cover property (@(posedge clk) {iff}{one.text});"
                  for name, one in covers.items() if name in names]
        return "\n".join(["module m(input logic clk, x, y);", "  wire w = x;", *lines, "endmodule"])

    # A part that nothing can break, or one with too many cases, is rejected. Drop these.
    def rejects(text):
        with tempfile.TemporaryDirectory() as tmp:
            sv = Path(tmp) / "design.sv"
            sv.write_text(text)
            r = subprocess.run([exe, "m", "2", sv, Path(tmp) / "out"], capture_output=True,
                               text=True, timeout=60)
        # Assumptions that contradict each other have the same exit code.
        if r.returncode != REJECTED or r.stdout == "INCONSISTENT\n":
            return False
        reasons = ("no number of samples can break", "only a path without an end can break",
                   "needs more than 256 states", "too many parts of a sequence",
                   "property has more than 256 cases", "sequence has more than 256 alternatives",
                   "the sequence never matches")
        check(any(reason in r.stderr for reason in reasons), (text, r.stderr))
        skipped.append(text)
        return True
    if rule and rejects(source(["c0"])):
        rule = None
    names = [name for name in (*goals, *covers) if not rejects(source([name], None))]
    everything = goals | covers
    rows = [{"x": x, "y": y} for x in (0, 1) for y in (0, 1)]
    earliest, histories = {}, [[]]
    for n in range(DEPTH):
        histories = [h + [row] for h in histories for row in rows]
        if rule:
            histories = [h for h in histories if not happens(rule, History(h), lambda row: False)]
        if not histories:
            return generated(exe, rng, sim, skipped)
        for h in map(History, histories):
            for name in names:
                if name not in earliest and happens(everything[name], h, canceled):
                    earliest[name] = n
        if len(earliest) == len(names):
            break
    text = source(names, rule)
    if not names:
        return 0, 0
    failed = any(name in goals for name in earliest)
    missed = any(name in covers and name not in earliest for name in names)
    data = test(exe, text, 1 if failed else 4 if missed else 0, depth=DEPTH)
    for goal in data["properties"]:
        name = goal["id"]
        check(goal.get("sample") == earliest.get(name), (text, earliest, goal))
        if "trace" in goal:
            h = [{name: row[name] for name in "xy"} for row in goal["trace"]]
            check(happens(everything[name], History(h), canceled), (text, goal))
            check(not rule or not any(happens(rule, History(h[:n + 1]), lambda row: False)
                                      for n in range(len(h))), (text, goal))
    # The simulator lacks $past of a wire and rejects sequences whose lengths cannot fit.
    replayed = [name for name in sorted(earliest)
                if not any(word in source([name], rule) for word in ("$past", "within", *hopeless))]
    if sim and replayed:
        name = rng.choice(replayed)
        run_replay(exe, source([name], rule).replace(
            "m(input logic clk, x, y);", "m(input logic clk, x, y); logic q = 0; "
            "always_ff @(posedge clk) q <= x;"), sim, name, None, DEPTH)
    return len(names), len(earliest)


# The same property without an upper bound and with one that the depth never reaches.
FORMS = [
    ("assert", "{a} ##[1:$] {b} |-> {c}", "{a} ##[1:9] {b} |-> {c}"),
    ("assert", "{a} ##1 {b}[*1:$] ##1 {c} |=> {d}", "{a} ##1 {b}[*1:9] ##1 {c} |=> {d}"),
    ("assert", "{a} |-> {b} until {c}", "{a} |-> (!{c})[*1:9] |-> {b}"),
    ("assert", "{a} |=> {b} until_with {c}",
     "{a} |=> {b} and ((!{c})[*1:9] |=> {b})"),
    ("assert", "{a} |-> ({b} ##1 {c}) until {d}", "{a} |-> (!{d})[*1:9] |-> {b} ##1 {c}"),
    ("assert", "{a} |-> always ({b} || {c})", "{a} |-> always [0:9] ({b} || {c})"),
    ("assert", "{a} |-> {b}[*1:$] ##1 {c}", "{a} |-> {b}[*1:9] ##1 {c}"),
    ("assert", "{a} |=> {b} throughout {c}[->1]", "{a} |=> {b} throughout (!{c})[*0:9] ##1 {c}"),
    ("assert", "{a} |-> {b}[*0:$] ##1 {c} ##1 {d}", "{a} |-> {b}[*0:9] ##1 {c} ##1 {d}"),
    ("assert", "not ({a} ##1 {b}[->2] ##1 {c})",
     "not ({a} ##1 (!{b})[*0:7] ##1 {b} ##1 (!{b})[*0:7] ##1 {b} ##1 {c})"),
    ("assert", "first_match({a} ##[1:$] {b}) |-> {c}", "first_match({a} ##[1:9] {b}) |-> {c}"),
    ("cover", "{a} ##[1:$] {b} ##1 {c}", "{a} ##[1:9] {b} ##1 {c}"),
    ("cover", "{a} ##1 {b}[=1] ##1 {c}",
     "{a} ##1 (!{b})[*0:7] ##1 {b} ##1 (!{b})[*0:7] ##1 {c}"),
    ("cover", "({a} ##1 {b})[*1:$] ##1 {c}", "({a} ##1 {b})[*1:5] ##1 {c}"),
    ("cover", "({a} ##[1:$] {b}) and ({c} ##[2:$] {d})",
     "({a} ##[1:9] {b}) and ({c} ##[2:9] {d})"),
    ("cover", "({a} ##[1:$] {b}) intersect ({c}[*1:$] ##1 {d})",
     "({a} ##[1:7] {b}) intersect ({c}[*1:7] ##1 {d})"),
]
RULES = [("", "")] * 3 + [("x |=> y",) * 2, ("!ready |-> !x",) * 2,
                          ("x |-> rst_n until y", "x |-> (!y)[*1:9] |-> rst_n")]


def limited(rng, exe, sim):
    """Every $ stands for more samples than the bound has, so a large number says the same."""
    depth = 7
    words = ["x", "y", "!y", "n[0]", "n == 2", "ready", "!ready", "vec[i]", "x || ready", "!x && y"]
    terms = {name: f"({rng.choice(words)})" for name in "abcd"}
    kind, *forms = rng.choice(FORMS)
    off = rng.choice(["", "", "!rst_n", "!ready", "!rst_n || !ready", "x", "n[1]"])
    iff = f"disable iff ({off}) " if off else ""
    rules = rng.choice(RULES)
    reset = rng.choice(["posedge clk or negedge rst_n", "posedge clk"])
    results, designs = [], []
    for form, rule in zip(forms, rules):
        text = "\n".join([
            "module m(input logic clk, rst_n, x, y, input logic [1:0] i, input logic [2:0] vec);",
            f"  logic [1:0] n; always_ff @({reset}) if (!rst_n) n <= 0; else if (x) n <= n + 1;",
            "  logic ready = 0; always_ff @(posedge clk) ready <= y;",
            f"  r: assume property (@(posedge clk) {rule});" if rule else "",
            f"  p: {kind} property (@(posedge clk) {iff}{form.format(**terms)});", "endmodule"])
        designs.append(text)
        with tempfile.TemporaryDirectory() as tmp:
            sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
            sv.write_text(text)
            r = subprocess.run([exe, "m", str(depth), sv, out], capture_output=True, text=True,
                               timeout=60)
            # In simulation X is neither b nor !b, and one value for both would hide that.
            if r.returncode == REJECTED and "cannot read with an index" in r.stderr:
                check("vec[i])[" in text and ("[->" in text or "[=" in text), (text, r))
                return None
            check(r.returncode in (0, 1, 2, 4) and out.exists(), (text, r))
            data = json.loads((out / "report.json").read_text())
        goal, = data["properties"]
        results.append((data["status"], data.get("first_illegal"), goal["status"],
                        goal.get("sample"), "unknown_reads" in goal, "reset_pulses" in goal))
    check(results[0] == results[1], (*designs, results))
    if sim and results[0][3] is not None and "vec" not in designs[0].split("\n", 1)[1]:
        run_replay(exe, designs[0], sim, "p", None, depth)
    return results[0][3]


def goals(exe, body, code, depth=6, options=()):
    data = test(exe, "module m(input logic clk, a, b, c, input logic [1:0] d); logic q = 0, s = 0;"
                     " always_ff @(posedge clk) begin q <= a; s <= s | a; end "
                     f"{body} endmodule", code, options, depth=depth)
    return {p["id"]: p for p in data["properties"]}


def directed(exe):
    def sample(text, expected, kind="assert property"):
        code = (1 if expected is not None else 0) if kind[0] == "a" else \
            (0 if expected is not None else 4)
        found = goals(exe, f"p: {kind} (@(posedge clk) {text});", code)["p"]
        check(found.get("sample") == expected, (text, found))
    # The register s remembers whether a was ever high.
    sample("a ##[1:$] 1 |-> s", None)
    sample("a |=> always s", None)
    sample("!s |-> !s until a", None)
    sample("!s |-> !s until_with a", None)
    sample("!s |=> !s until_with a", 1)
    sample("not (a ##[1:$] !s)", None)
    sample("not strong(a ##[1:$] !s)", None)
    sample("a |-> not strong(##[1:$] b)", 1)
    sample("a |-> not not (1 ##1 b[*2:$] ##1 c)", 1)
    # Only a sequence that must match needs to follow all states of one attempt at once.
    sample("not (a ##[1:$] b[*20] ##1 c[=5] ##1 !s)", None)
    sample("(!s && !a) |=> (!s throughout a[->1])", None)
    sample("a |-> always [2:$] $past(s)", None)
    sample("a |-> always [1:$] b", 1)
    # An attempt fails at the first sample at which nothing can match any more.
    sample("a |-> b[*2:$] ##1 c", 0)
    sample("a |-> 1 ##1 b[*2:$] ##1 c", 1)
    sample("a |-> (b until c) or nexttime[2] b", 2)
    sample("a |-> nexttime[2] (b[*1:$] ##1 c)", 2)
    # Nothing can break this one, but the checker does not compare b with !b.
    sample("a |-> ##1 b[*0:$] ##1 !b", None)
    # Short forms of ##[1:$], ##[0:$], [*1:$] and [*0:$].
    sample("a ##[+] b |-> s", None)
    sample("a ##[*] b |-> s", 0)
    sample("a ##1 b[+] ##1 c", 2, "cover property")
    sample("a ##1 b[*] ##1 c", 1, "cover property")
    sample("a[->3]", 2, "cover property")
    sample("a[=3] ##1 c", 3, "cover property")
    # b[->1] ends at the first b, and b[=1] can go on after it.
    sample("a[->1] |-> a", None)
    sample("a[=1] |-> a", 1)
    sample("a ##1 !a[*3:$] ##1 c", 4, "cover property")
    sample("(a ##[1:$] b) #=# c", 2, "cover property")
    sample("a ##[2:$] (q && !$past(a))", None, "cover property")
    # The inner one can start with the outer one and end before it, or the other way round.
    sample("!s within (1 ##1 s[*2:$])", 2, "cover property")
    sample("s[*2] within (!s ##1 1[*1:$])", 2, "cover property")
    sample("1 ##1 (a && $past(!s)) ##[1:$] !s", None, "cover property")
    # An empty repetition is shorter than any other sequence.
    sample("(a intersect b[*0:$]) |-> b", None)
    # An implication inside others fails only where its antecedent holds.
    sample("(a |-> b) or always c", 0)
    sample("(q |-> b) or always c", 1)
    sample("1 ##1 q |-> (s |-> a || q) until c", 2)
    # A later match of first_match depends on conditions from samples before.
    for rule, text in (
            ("##1 !b ##1 (b && c)", "(first_match(##[1:2] b) ##0 c) or always 0"),
            # Here such a condition reads a and b at different distances from two starts.
            ("##1 (!a && !b) ##1 (b && !d[0]) ##1 !d[0] ##1 (c && d[0])",
             "(##[0:1] (first_match((a ##[1:2] b) or (1 ##3 c)) ##0 d[0])) until_with 1"),
            ("(!b && !c) ##1 (!a && b && !c) ##1 (!a && c && d[0])",
             "(first_match((a ##1 b) or (1 ##2 c)) ##0 a) or "
             "(first_match((b ##1 a) or (1 ##2 c)) ##0 d[0]) or always 0")):
        found = goals(exe, f"r: assume property (@(posedge clk) !s && a |-> {rule}); "
                           f"p: assert property (@(posedge clk) !s && a |-> {text}); "
                           f"see: cover property (@(posedge clk) !s && a ##0 ({rule}));", 0)
        check(found["p"].get("sample") is None and found["see"]["sample"] >= 2, (text, found))
    # A named sequence, a clock inside and an antecedent that is never complete.
    found = goals(exe, "sequence open(x, y); @(posedge clk) x ##1 (!y)[*0:$]; endsequence "
                       "p: assert property (@(posedge clk) open(a, b) ##0 c |-> s || a); "
                       "f: assert property (@(posedge clk) open(a, b) ##1 b |-> c);"
                       "v: assert property (@(posedge clk) (a && !a) ##[1:$] b |-> c);", 1,
                  options=("--antecedents",))
    check([found[name].get("sample") for name in "pfv"] == [None, 1, None], found)
    check([found[name]["antecedent"]["status"] for name in "pfv"] ==
          ["REACHED", "REACHED", "NOT_REACHED"], found)
    # The antecedent of a consequent without an upper bound counts at once.
    found = goals(exe, "p: assert property (@(posedge clk) a |=> s until 0);", 0,
                  options=("--antecedents",))["p"]["antecedent"]
    check((found["status"], found["sample"]) == ("REACHED", 0), found)
    # An assumption that goes on, and one that leaves no path.
    found = goals(exe, "r: assume property (@(posedge clk) a |=> !a until b);"
                       "p: assert property (@(posedge clk) a |=> !a || $past(b, 1) || b);"
                       "f: assert property (@(posedge clk) a |=> !a);", 1)
    check((found["p"].get("sample"), found["f"].get("sample")) == (None, 1), found)
    for bits, last, depth in ((3, 5, 8), (6, 40, 64)):
        with tempfile.TemporaryDirectory() as tmp:
            sv, out = Path(tmp) / "design.sv", Path(tmp) / "out"
            sv.write_text(f"module m(input logic clk, a); logic [{bits - 1}:0] n = 0; "
                          "always_ff @(posedge clk) n <= n + 1; "
                          f"r: assume property (@(posedge clk) n == 2 |-> always n < {last}); "
                          "p: assert property (@(posedge clk) a == a); endmodule")
            r = subprocess.run([exe, "m", str(depth), sv, out], capture_output=True, text=True,
                               timeout=60)
            check(r.returncode == 2 and r.stdout == "INCONSISTENT\n", r)
            check(json.loads((out / "report.json").read_text())["first_illegal"] == last, r)


def unknown(exe):
    """The witness says that it needs a value read outside a vector, also if only an earlier
    sample or the disable condition reads it."""
    for text in ("!v[i] ##1 y{} ##1 x |-> 0", "x ##1 y{} ##1 !v[i] |-> 0"):
        for off in ("", "disable iff (r) "):
            found = []
            for times in ("[*1:$]", "[*1:4]"):
                data = test(exe, "module m(input logic clk, x, y, input logic [1:0] i, input logic "
                                 "[2:0] v); logic r = 0; always_ff @(posedge clk) r <= v[i]; "
                                 "a: assume property (@(posedge clk) v == 7); p: assert property "
                                 f"(@(posedge clk) {off}{text.format(times)}); endmodule", 1,
                            depth=5)
                goal, = data["properties"]
                found.append((goal["sample"], len(goal["unknown_reads"])))
            # Without the condition one read is enough, with it one before each later sample too.
            check(found[0] == found[1] == (2, 3 if off else 1), (text, off, found))
    # Here only the condition depends on such a value.
    data = test(exe, "module m(input logic clk, x, input logic [1:0] i, input logic [2:0] v); "
                     "logic r = 0; always_ff @(posedge clk) r <= v[i]; a: assume property "
                     "(@(posedge clk) v == 7); p: assert property (@(posedge clk) disable iff (r) "
                     "not (x ##[1:$] x)); endmodule", 1)
    goal, = data["properties"]
    check((goal["sample"], len(goal["unknown_reads"])) == (1, 2), goal)
    # The same, but the register can take such a value at the first sample alone.
    data = test(exe, "module m(input logic clk, x, input logic [1:0] i, input logic [2:0] v); "
                     "logic r = 0, f = 1; always_ff @(posedge clk) begin f <= 0; r <= f && v[i]; "
                     "end a: assume property (@(posedge clk) v == 7); p: assert property "
                     "(@(posedge clk) disable iff (r) not (x ##[1:$] x)); endmodule", 1)
    goal, = data["properties"]
    check((goal["sample"], [read["sample"] for read in goal["unknown_reads"]]) == (1, [0]), goal)


def deep(exe):
    """Each sample adds a term of the same size, so a long bound stays cheap."""
    source = """module m(input logic clk, req, ack, input logic [7:0] d);
  logic busy = 0; logic [7:0] held;
  always_ff @(posedge clk) begin
    if (req && !busy) begin busy <= 1; held <= d; end else if (ack) busy <= 0;
  end
  hold: assert property (@(posedge clk) req && !busy |=> busy until_with ack);
  once: assert property (@(posedge clk) (req && !busy) ##1 (!ack)[*1:$] |-> busy);
  late: assert property (@(posedge clk) (req && !busy) ##1 ack[->2] |-> !busy || req);
  see: cover property (@(posedge clk) (req && !busy) ##1 (!ack)[*20:$] ##1 ack);
endmodule"""
    start = time.monotonic()
    data = test(exe, source, 1, depth=120)
    found = {p["id"]: p.get("sample") for p in data["properties"]}
    check((found["hold"], found["once"], found["see"]) == (None, None, 21), found)
    return time.monotonic() - start


def rejected(exe):
    def fails(term, message):
        test(exe, "module m(input logic clk, a, b); logic q = 0; always_ff @(posedge clk) q <= a; "
                  f"{'' if term.startswith('logic') else 'p: '}{term}; endmodule", REJECTED,
             message=message)
    endless = "only a path without an end can break this property, so it needs an upper bound"
    never = "no number of samples can break this property, so it needs an upper bound"
    for text in ("##[1:$] q", "q[->1]", "b[=2]", "a or ##[1:$] q",
                 "weak(##[1:$] q)", "(b |-> a) and ##[1:$] q", "first_match(##[1:$] q)"):
        fails(f"assert property (@(posedge clk) a |-> {text})", never)
    fails("assume property (@(posedge clk) a |-> ##[1:$] b)", never)
    fails("assert property (@(posedge clk) b[*0:$] |=> a)",
          "|=> and #=# after a sequence with an empty match")
    for text in ("s_eventually q", "b s_until q", "b s_until_with q", "strong(##[1:$] q)",
                 "not not strong(b[*1:$] ##1 q)", "not (b until q)", "not always q",
                 "(b until a) implies q"):
        fails(f"assert property (@(posedge clk) a |-> {text})", endless)
    fails("assert property (@(posedge clk) a until (b ##1 a))", "expected a condition after until")
    fails("cover property (@(posedge clk) a until b)", "a cover needs a sequence")
    fails("cover property (@(posedge clk) a |-> ##[1:$] b)", "a cover needs a sequence")
    fails("logic [2:0] v; assign v = {a, b, q}; p2: assert property (@(posedge clk) "
          "v[{a, b}][=1] |-> q)", "a repetition [->n] or [=n] cannot read with an index")
    fails("assert property (@(posedge clk) (a ##1 b[->300]) |-> q)",
          "expected a delay or repetition count up to 256")
    fails("assert property (@(posedge clk) (a ##1 b[->200]) |-> q)",
          "a sequence without an upper bound needs more than 256 states")
    fails("assert property (@(posedge clk) a |=> ($past(b, 2) == b) until q)",
          "$past requires 2 previous samples, but only 1 is certain here")
    fails("assume property (@(posedge clk) disable iff (b) a |-> q until b)",
          "disable iff requires a same-cycle assumption")
    fails("assert property (@(posedge clk) disable iff (a && b) a |-> q until b)",
          "disable iff across samples requires")
    # The proofs cannot remember yet what an attempt has seen before their first sample.
    for text in ("a |=> q until b", "a ##[1:$] b |-> q", "not (a ##[1:$] !q)"):
        for options, message in ((["--k-induct", "p", "m", "1"],
                                  "a proof requires assertions with an upper bound"),
                                 (["--find-invariant", "p", "m"],
                                  "a proof requires assertions with an upper bound")):
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "design.sv"
                source.write_text("module m(input logic clk, a, b); logic q = 0; always_ff "
                                  "@(posedge clk) q <= a; p: assert property (@(posedge clk) "
                                  f"{text}); endmodule")
                r = subprocess.run([exe, *options, source, Path(tmp) / "out"],
                                   capture_output=True, text=True, timeout=60)
                check(r.returncode == REJECTED and message in r.stderr, (text, options, r))
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "design.sv"
        source.write_text("module m(input logic clk, a, b); logic q = 0; always_ff @(posedge clk) "
                          "q <= a; r: assume property (@(posedge clk) a |-> always b); "
                          "p: assert property (@(posedge clk) a |=> q); endmodule")
        for options in (["--k-induct", "p", "m", "1"], ["--find-invariant", "p", "m"]):
            r = subprocess.run([exe, *options, source, Path(tmp) / "out"], capture_output=True,
                               text=True, timeout=60)
            check(r.returncode == REJECTED and "induction requires same-cycle assumptions"
                  in r.stderr, (options, r))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay witnesses")
    args = parser.parse_args()
    exe, rng, skipped = args.exe.resolve(), random.Random(args.seed), []
    directed(exe)
    rejected(exe)
    unknown(exe)
    if args.sim:
        # Two attempts match at the same sample.
        for text in ("x ##[1:$] y", "x ##[1:2] y"):
            run_replay(exe, "module m(input logic clk, x, y); logic [1:0] n = 0; "
                            "always_ff @(posedge clk) if (n != 3) n <= n + 1; "
                            "r: assume property (@(posedge clk) x == (n < 2) && y == (n >= 2)); "
                            f"p: cover property (@(posedge clk) {text}); endmodule",
                       args.sim, "p", 0, 4)
    seconds = deep(exe)
    found = [generated(exe, rng, args.sim, skipped) for _ in range(args.count)]
    total, hits = map(sum, zip(*found)) if found else (0, 0)
    same = [limited(rng, exe, args.sim) for _ in range(args.count * 2)]
    print(f"{args.count} designs with {total} goals without an upper bound checked, {hits} hit, "
          f"{len(skipped)} others rejected; {len(same)} more agree with a large bound, "
          f"{sum(s is not None for s in same)} hit; 120 samples in {seconds:.1f} s")


if __name__ == "__main__":
    main()
