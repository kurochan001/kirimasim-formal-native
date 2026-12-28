# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Compare clocked immediate checks with pre-update evaluation over all inputs."""
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from combinational import test
from random_diff import check


def generated(exe, rng):
    initial, trigger, mask, other, value, increment = [rng.randrange(4) for _ in range(6)]
    block = rng.choice(["always", "always_ff"])
    source = f"""module m(input logic clk, input logic [1:0] x);
  logic [1:0] q = 2'd{initial};
  {block} @(posedge clk) begin : checks
    q <= x + 2'd{increment};
    if (q == 2'd{trigger}) begin
      legal: assume ((x & 2'd{mask}) == 0);
      ap: assert (x != 2'd{value}) else $error("bad");
      cp: cover (x == 2'd{other});
    end else begin
      case (q)
        2'd{other}: alt: cover (x);
        default: rest: assert (q != x);
      endcase
    end
  end
  pre: cover property (@(posedge clk) q == 2'd{trigger});
endmodule"""

    def events(q, x):
        if q == trigger:
            if x & mask:
                return None
            return {"checks.ap": x == value, "checks.cp": x == other, "pre": True}
        if q == other:
            return {"checks.alt": bool(x)}
        return {"checks.rest": q == x}

    first = {}
    states = {initial}
    for t in range(3):
        following = set()
        for q in states:
            for x in range(4):
                hit = events(q, x)
                if hit is None:
                    continue
                following.add((x + increment) % 4)
                for key, occurred in hit.items():
                    if occurred:
                        first.setdefault(key, t)
        states = following
    assertions = {"checks.ap", "checks.rest"}
    covers = {"pre", "checks.cp", "checks.alt"}
    failed = bool(assertions & first.keys())
    code = 1 if failed else (0 if covers <= first.keys() else 4)
    data = test(exe, source, code)
    check(data["assumptions"] == ["checks.legal"], data)
    actual = {p["id"]: p for p in data["properties"]}
    check(actual.keys() == assertions | covers, data)
    for key, prop in actual.items():
        is_assert = key in assertions
        check(prop["kind"] == ("assert" if is_assert else "cover"), prop)
        if key not in first:
            check("trace" not in prop and "sample" not in prop and
                  prop["status"] == ("BOUNDED_SAFE" if is_assert else "NOT_REACHED"), prop)
            continue
        check(prop["sample"] == first[key] == len(prop["trace"]) - 1, (key, first, data))
        check(prop["status"] == ("FAILED" if is_assert else "COVERED"), prop)
        q = initial
        for t, row in enumerate(prop["trace"]):
            x = int(row["x"], 2)
            hit = events(q, x)
            check(row["q"] == f"{q:02b}" and hit is not None, (source, row))
            check(bool(hit.get(key)) == (t == first[key]), (source, prop))
            q = (x + increment) % 4


TESTS = [("x[i]", lambda i, q, x: x >> i & 1), ("q == i", lambda i, q, x: q == i),
         ("x == i", lambda i, q, x: x == i), ("x != 3'(i + 1)", lambda i, q, x: x != i + 1),
         ("i < q", lambda i, q, x: i < q), ("x[i] == q[0]", lambda i, q, x: x >> i & 1 == q & 1),
         ("x[i +: 1] || q[1]", lambda i, q, x: x >> i & 1 | q >> 1),
         ("x != 0", lambda i, q, x: x), ("i != 1", lambda i, q, x: i != 1)]


def looped(exe, rng):
    """The checks of all passes of a loop share one name. Each pass counts."""
    start, step, passes = rng.randrange(4), rng.randrange(4), rng.randint(2, 3)
    lines, items, counts = [], [], {"assert": 0, "assume": 0, "cover": 0}
    for number in range(rng.randint(2, 5)):
        guard, condition = rng.choice(TESTS), rng.choice(TESTS)
        when = f"if ({guard[0]}) " if (guarded := rng.random() < 0.6) else ""
        if guarded and guard != TESTS[-1] and rng.random() < 0.4:
            # The report lacks a check that no pass can reach.
            word = rng.choice(["break", "continue"])
            lines.append(f"      {when}{word};")
            items.append((word, None, guard[1], None))
            continue
        kind = rng.choice(["assert", "assert", "cover", "cover", "assume"])
        # An assumption that no input can satisfy would end the search.
        condition = TESTS[0] if kind == "assume" else condition
        if rng.random() < 0.5:
            counts[kind] += 1
            label, name = "", f"_{kind}_{counts[kind]}"
        else:
            label, name = f"p{number}: ", f"p{number}"
        lines.append(f"      {when}{label}{kind} ({condition[0]});")
        items.append((kind, name, guard[1] if guarded else None, condition[1]))
    if not any(kind in ("assert", "cover") for kind, *_ in items):
        return
    source = "\n".join([
        "module m(input logic clk, input logic [2:0] x);", f"  logic [1:0] q = 2'd{start};",
        "  always @(posedge clk) begin", f"    q <= x[1:0] + 2'd{step};",
        f"    for (int i = 0; i < {passes}; i++) begin", *lines, "    end", "  end", "endmodule"])

    def events(q, x):
        result, legal = set(), True
        for i in range(passes):
            for kind, name, guard, condition in items:
                if guard and not guard(i, q, x):
                    continue
                if kind == "break":
                    return result if legal else None
                if kind == "continue":
                    break
                holds = bool(condition(i, q, x))
                legal = legal and (kind != "assume" or holds)
                if holds == (kind == "cover") and kind != "assume":
                    result.add(name)
        return result if legal else None

    first, states, reached = {}, {start}, 0
    for t in range(3):
        steps = [(x, events(q, x)) for q in states for x in range(8)]
        steps = [(x, found) for x, found in steps if found is not None]
        reached += bool(steps)
        for _, found in steps:
            for name in found:
                first.setdefault(name, t)
        states = {(x + step) % 4 for x, _ in steps}
    if reached < 3:
        return
    kinds = {name: kind for kind, name, *_ in items if kind in ("assert", "cover")}
    failed = any(kinds[name] == "assert" for name in first)
    missed = any(kind == "cover" and name not in first for name, kind in kinds.items())
    data = test(exe, source, 1 if failed else 4 if missed else 0)
    found = {p["id"]: (p["kind"], p.get("sample")) for p in data["properties"]}
    check(found == {name: (kind, first.get(name)) for name, kind in kinds.items()}, (source, data))
    for p in data["properties"]:
        q = start
        for t, row in enumerate(p.get("trace", [])):
            x = int(row["x"], 2)
            hit = events(q, x)
            check(hit is not None and (p["id"] in hit) == (t == p["sample"]), (source, p))
            q = (x + step) % 4


def directed(exe):
    source = """module m(input logic clk, x);
      logic q = 0;
      always @(posedge clk) begin
        q <= 1;
        if (!q) begin
          req: assume(x);
          safe: assert(x);
          hit: cover(x);
        end
        if (q) begin
          stop: assume(1'b0);
          missed: cover(1'b1);
        end
      end
    endmodule"""
    with tempfile.TemporaryDirectory() as tmp:
        sv, dest = Path(tmp) / "source.sv", Path(tmp) / "result"
        sv.write_text(source)
        run = subprocess.run([exe, "m", "40", sv, dest], text=True, capture_output=True, timeout=20)
        check(run.returncode == 2 and run.stdout.strip() == "INCONSISTENT", run)
        data = json.loads((dest / "report.json").read_text())
        check(data["first_illegal"] == 1 and data["assumptions"] == ["req", "stop"], data)
        props = {p["id"]: p for p in data["properties"]}
        check(props["hit"]["sample"] == 0 and props["missed"]["status"] == "INCONCLUSIVE", data)
    data = test(exe, """module child(input logic clk, x);
      always @(posedge clk) begin : group1 a: assert(x); end
      always @(posedge clk) begin : group2 a: cover(!x); end
    endmodule
    module m(input logic clk, x);
      child left(clk, x);
      child right(clk, !x);
    endmodule""", 1)
    check({p["id"] for p in data["properties"]} ==
          {f"{inst}.{group}.a" for inst in ("left", "right") for group in ("group1", "group2")}, data)


def main():
    exe = Path(sys.argv[1]).resolve()
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    rng = random.Random(int(sys.argv[3]) if len(sys.argv) > 3 else 1)
    for _ in range(count):
        generated(exe, rng)
        looped(exe, rng)
    directed(exe)
    # The sampling edge finds the same values with a deferred assertion.
    for body in [
        "assert(x);", "begin : block assert(x); end", "p: assert #0 (x);", "p: assert final (x);",
        "p: assert #0 (x) else $error(\"x\");",
    ]:
        test(exe, "module m(input logic clk, x); always @(posedge clk) begin " + body +
             " end other: cover property (@(posedge clk) x); endmodule", 1)
    for body in [
        "p: assert (x) $finish;", "p: assert(x) else q = 1;", "p: assert final (x) $finish;",
        "p: cover(x) begin q = x; end", "p: assert($past(x));",
        "p: assert property (@(posedge clk) x);", "_assert_0: assert(x);",
        "if (1'b0) begin p: assert(x) $finish; end",
    ]:
        test(exe, "module m(input logic clk, x); logic q; always @(posedge clk) begin " + body +
             " end other: cover property (@(posedge clk) x); endmodule", 2)
    # With $past in every pass the check starts at sample 1.
    past = "module m(input logic clk, input logic [1:0] x); logic valid = 0; " \
        "always @(posedge clk) begin valid <= 1; if (valid) for (int i = 0; i < 2; i++) " \
        "p: assert({}); end endmodule"
    data = test(exe, past.format("x[i] || !$past(x[i])"), 1)
    check(data["properties"][0]["sample"] == 1, data)
    trace = [int(row["x"], 2) for row in data["properties"][0]["trace"]]
    check(trace[0] & ~trace[1], data)
    test(exe, past.format("x[i] || (i == 0 ? x[1] : $past(x[0]))"), 2)
    # Two different assertions can have one label in blocks without a name.
    for body in ("begin p: assert (x); end begin p: assert (!x); end",
                 "if (x) begin automatic logic t = x; p: assert (t); end else begin automatic "
                 "logic t = x; p: assert (!t); end",
                 "for (int i = 0; i < 2; i++) p: cover (x); for (int i = 0; i < 2; i++) "
                 "p: cover (!x);"):
        test(exe, f"module m(input logic clk, x); always @(posedge clk) begin {body} end other: "
             "cover property (@(posedge clk) x); endmodule", 2)
    for process, code in (("always_comb", 1), ("always @*", 1), ("initial", 2)):
        test(exe, f"module m(input logic clk, x); {process} begin p: assert(x); end "
             "other: cover property (@(posedge clk) x); endmodule", code)
    test(exe, "module m(input logic clk, x); always @(posedge clk) begin a: assume(x); end "
         "endmodule", 2)
    print(f"{count} generated guarded checks, assumptions, witnesses and rejection cases passed")


if __name__ == "__main__":
    main()
