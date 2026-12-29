# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check asynchronous reset by running the events between clock edges in order.

All inputs change once after an edge. Each reset may then visit its other level
and return before the next edge. The reference runs reset edges, samples, clocked
blocks and pending checks one at a time, and searches all inputs layer by layer.
"""
import argparse
import itertools
import random
import re
import subprocess
import tempfile
from pathlib import Path

from antecedents import run_case
from disable import rejected, replay, sequence
from random_diff import check

INPUTS, STATES = ("r", "s", "x"), ("q", "u", "v")
NEXT = {"x": lambda f: f["x"], "!q": lambda f: not f["q"], "q ^ x": lambda f: f["q"] != f["x"],
        "u": lambda f: f["u"], "q && !x": lambda f: f["q"] and not f["x"],
        "v || x": lambda f: f["v"] or f["x"], "r": lambda f: f["r"], "1'b1": lambda f: True}
ATOMS = {"q": lambda f: f["q"], "!q": lambda f: not f["q"], "u": lambda f: f["u"],
         "!v": lambda f: not f["v"], "x": lambda f: f["x"], "r": lambda f: f["r"],
         "!s": lambda f: not f["s"], "q == u": lambda f: f["q"] == f["u"]}
CANCEL = {"r": lambda f: f["r"], "!s": lambda f: not f["s"], "r || !s": lambda f: f["r"] or not f["s"],
          "x": lambda f: f["x"], "!r": lambda f: not f["r"], "1'b0": lambda f: False}
LEGAL = {"1'b1": lambda f: True, "!r": lambda f: not f["r"], "s": lambda f: f["s"],
         "!r && s": lambda f: not f["r"] and f["s"]}


class Block:
    """A clocked process. Its reset is r (active high) or s (active low)."""

    def __init__(self, rng, names, needs_reset=False):
        self.next = {name: rng.choice(list(NEXT)) for name in names}
        self.input = rng.choice(["r", "r", "s"] + [None] * (not needs_reset))
        # A register without a reset value holds while the reset is active.
        self.values = {name: rng.random() < 0.5 for name in names if rng.random() < 0.85}

    def text(self, rng):
        body = " ".join(f"{name} <= {expr};" for name, expr in self.next.items())
        if not self.input:
            return f"always_ff @(posedge clk) begin {body} end"
        signal, edge = rng.choice([("r", "posedge"), ("nr", "negedge")] if self.input == "r" else
                                  [("s", "negedge"), ("ns", "posedge")])
        test = rng.choice([signal, f"{signal} == 1'b1", f"{signal} != 0"] if edge == "posedge" else
                          [f"!{signal}", f"~{signal}", f"{signal} == 1'b0"])
        events = ["posedge clk", f"{edge} {signal}"]
        if rng.random() < 0.3:
            events.reverse()
        clear = " ".join(f"{name} <= 1'b{value:d};" for name, value in self.values.items())
        return (f"always_ff @({rng.choice([' or ', ', ']).join(events)}) begin\n"
                f"    if ({test}) begin {clear} end else begin {body} end\n  end")

    def active(self, inputs):
        return self.input is not None and inputs[self.input] == (self.input == "r")


def enter(blocks, state, inputs, pulsed):
    """Run one gap. Return the sampled frame with every input value seen on the way."""
    state, seen = dict(state), [inputs]
    for name in pulsed:
        seen += [{**inputs, name: not inputs[name]}, inputs]
    for now in seen:
        for block in blocks:
            if block.active(now):
                state.update(block.values)
    return {**state, **inputs, "seen": seen}


def step(blocks, frame):
    state = {name: frame[name] for name in STATES}
    for block in blocks:
        state.update(block.values if block.active(frame) else
                     {name: bool(NEXT[expr](frame)) for name, expr in block.next.items()})
    return state


def observe(goals, pending, frame, atoms=ATOMS):
    """Advance every pending check and start new ones. Return events and what remains."""
    events, rest = set(), set()
    for key, age, broken in pending | {(key, 0, False) for key in goals}:
        kind, cancel, lhs, rhs = goals[key]
        trigger = lhs[-1][0] if lhs else 0
        # A new check starts at this edge, after the gap.
        if any(cancel({**frame, **now}) for now in (frame["seen"] if age else [frame])):
            continue
        if not all(atoms[atom](frame) for offset, atom in lhs if offset == age):
            continue
        if not broken and not all(atoms[a](frame) for offset, a in rhs if trigger + offset == age):
            broken = True
            if kind == "assert":
                events.add(key)
        if age < trigger + rhs[-1][0]:
            rest.add((key, age + 1, broken))
        elif kind == "cover" and not broken:
            events.add(key)
        elif lhs:
            events.add(key + " trigger")
    return events, frozenset(rest)


def explore(blocks, starts, goals, legal, depth, pulsing):
    """Return the first sample of each event over all inputs and pulses."""
    choices = [(dict(zip(INPUTS, map(bool, row))), pulses)
               for row in itertools.product((0, 1), repeat=3)
               for n in range(len(pulsing) + 1) for pulses in itertools.combinations(pulsing, n)]
    first, layer = {}, {(tuple(s.values()), frozenset()) for s in starts}
    for t in range(depth):
        following = set()
        for values, pending in layer:
            for inputs, pulses in choices:
                frame = enter(blocks, dict(zip(STATES, values)), inputs, pulses)
                if legal(frame):
                    events, rest = observe(goals, pending, frame)
                    for key in events:
                        first.setdefault(key, t)
                    following.add((tuple(step(blocks, frame)[n] for n in STATES), rest))
        layer = following
    return first


def follow(blocks, starts, goals, legal, trace, pulses):
    """Return the events at the end of a trace, or None if it is not a legal run."""
    for state in starts:
        pending, events = frozenset(), None
        for t, row in enumerate(trace):
            inputs = {name: bool(row[name]) for name in INPUTS}
            frame = enter(blocks, state, inputs, sorted(name for name, at in pulses if at == t))
            if not legal(frame) or any(frame[name] != bool(row[name]) for name in STATES):
                break
            events, pending = observe(goals, pending, frame)
            state = step(blocks, frame)
        else:
            return events
    return None


def generated(exe, rng, sim):
    names = rng.sample(STATES, 3)
    blocks = [Block(rng, names[:2], True), Block(rng, names[2:])]
    pulsing = sorted({b.input for b in blocks if b.input})
    depth = rng.randint(2, 5)
    initial = {name: rng.choice([None, 0, 1]) for name in STATES}
    lines = [f"  logic {n}{'' if v is None else f' = {v}'};" for n, v in initial.items()]
    lines += ["  wire nr = !r;", "  wire ns; assign ns = ~s;"] + ["  " + b.text(rng) for b in blocks]
    goals = {}
    for key, kind in (("p", "assert"), ("w", "assert"), ("c", "cover")):
        a, lhs = sequence(rng, 0, ATOMS)
        overlap = rng.random() < 0.5
        b, rhs = sequence(rng, 0 if overlap else 1, ATOMS)
        body = f"{a} {'|->' if overlap else '|=>'} {b}"
        if kind == "cover" or rng.random() < 0.2:
            lhs, rhs, body = [], lhs, a
        clause = rng.choice([None, *CANCEL])
        disable = f"disable iff ({clause}) " if clause else ""
        lines.append(f"  {key}: {kind} property (@(posedge clk) {disable}{body});")
        goals[key] = kind, CANCEL[clause or "1'b0"], lhs, rhs
    env = rng.choice(["1'b1", *LEGAL])
    legal = LEGAL[env]
    lines.append(f"  env: assume property (@(posedge clk) {env});")
    source = "\n".join(["module m(input logic clk, r, s, x);", *lines, "endmodule", ""])

    starts = [dict(zip(STATES, row)) for row in itertools.product((False, True), repeat=3)
              if all(initial[n] in (None, v) for n, v in zip(STATES, row))]
    first = explore(blocks, starts, goals, legal, depth, pulsing)
    quiet = explore(blocks, starts, goals, legal, depth, [])
    failed = any(kind == "assert" and key in first for key, (kind, *_) in goals.items())
    report = run_case(exe, source, depth, 1 if failed else 0 if "c" in first else 4,
                      ("--antecedents", "--details"))
    witnesses = pulsed = 0
    for p in report["properties"]:
        key = p["id"]
        entries = [(key, p, "FAILED" if p["kind"] == "assert" else "COVERED")]
        if goals[key][2]:
            entries.append((key + " trigger", p["antecedent"], "REACHED"))
        for name, entry, hit in entries:
            check((entry["status"] == hit) == (name in first), (source, name, first, entry))
            if name not in first:
                continue
            sample, trace = entry.get("completion_sample", entry["sample"]), entry["trace"]
            check(sample == first[name] and len(trace) == sample + 1, (source, name, first, entry))
            pulses = {(i["input"], i["before_sample"]) for i in entry.get("reset_pulses", [])}
            # Pulses appear only if the goal is out of reach this early without them.
            check(bool(pulses) == (quiet.get(name) != sample), (source, name, quiet, entry))
            run = follow(blocks, starts, goals, legal, trace, pulses)
            check(run is not None and name in run, (source, name, run, entry))
            for pulse in pulses:
                fewer = follow(blocks, starts, goals, legal, trace, pulses - {pulse})
                check(fewer is None or name not in fewer, (source, name, pulse, entry))
            witnesses += 1
            pulsed += bool(pulses)
            if sim and entry is p:
                replay(sim, source, report, key, [n for n, v in initial.items() if v is None])
    return witnesses, pulsed


def deep(exe, rng):
    """Compare a saturating counter with a search over its values beyond 32 samples."""
    depth, limit = rng.randint(32, 40), rng.randint(9, 31)
    value, bad = rng.randrange(limit), rng.randrange(1, limit + 1)
    guarded = rng.random() < 0.5
    guard = "disable iff (!s) " if guarded else ""
    source = f"""module m(input logic clk, s, x);
      logic [4:0] n = {value};
      always_ff @(posedge clk or negedge s) if (!s) n <= {value}; else if (n < {limit}) n <= n + 5'(x);
      p: assert property (@(posedge clk) {guard}n == {bad} |=> n != {value});
      c: cover property (@(posedge clk) {guard}n == {bad});
    endmodule"""
    first, layer, prior = {}, {value}, set()
    for t in range(depth):
        if bad in layer:
            first.setdefault("c", t)
        # Any reset in the gap returns n to its initial value, and disable iff
        # excuses exactly those cases. Otherwise n never decreases.
        if bad in prior and (not guarded or bad == value):
            first.setdefault("p", t)
        prior, layer = layer, {value} | {min(n + x, limit) for n in layer for x in (0, 1)}
    report = run_case(exe, source, depth, 1 if "p" in first else 0 if "c" in first else 4)
    found = {p["id"]: p["sample"] for p in report["properties"] if "sample" in p}
    check(found == first, (source, first, found))
    return max(first.values(), default=0) >= 8


def directed(exe):
    # The count starts at 2. Reset clears it at once, also for one short pulse.
    counter = """module m(input logic clk, rst);
      logic [1:0] n = 2;
      always_ff @(posedge clk or posedge rst) if (rst) n <= 0; else n <= n + 1;
      now: assert property (@(posedge clk) rst |-> n == 0);
      low: assume property (@(posedge clk) !rst);
      up: assert property (@(posedge clk) n == 2 |=> n == 3);
      safe: assert property (@(posedge clk) disable iff (rst) n == 2 |=> n == 3);
      zero: cover property (@(posedge clk) n == 0);
      wrap: cover property (@(posedge clk) disable iff (rst) n == 2 ##2 n == 0);
    endmodule"""
    r = run_case(exe, counter, 5, 1, ())
    facts = {p["id"]: (p["status"], p.get("sample"), p.get("reset_pulses")) for p in r["properties"]}
    check(facts == {"now": ("BOUNDED_SAFE", None, None),
                    "up": ("FAILED", 1, [{"input": "rst", "before_sample": 1}]),
                    "safe": ("BOUNDED_SAFE", None, None),
                    "zero": ("COVERED", 0, [{"input": "rst", "before_sample": 0}]),
                    "wrap": ("COVERED", 2, None)}, r)

    # Child ports, parameters, vectors, enums and one memory word.
    r = run_case(exe, """module shift #(parameter logic [2:0] INIT = 5)
        (input logic clk, arst_n, d, output logic [2:0] q);
      always @(posedge clk, negedge arst_n) begin
        if (~arst_n) begin q[2:1] <= INIT[2:1]; q[0] <= 1'b0; end
        else begin q <= {q[1:0], d}; seen: cover (d); end
      end
    endmodule
    module m(input logic clk, rst, d);
      typedef enum logic [1:0] {IDLE, RUN, DONE} state_t;
      state_t st; logic [2:0] a, b; logic [1:0] mem [0:1];
      shift u(.clk(clk), .arst_n(!rst), .d(d), .q(a));
      shift #(.INIT(3)) w(.clk(clk), .arst_n(!rst), .d(d), .q(b));
      always_ff @(posedge rst or posedge clk)
        if (rst) begin st <= RUN; mem[1] <= 2; end else begin st <= DONE; mem[0] <= mem[1]; end
      ap: assert property (@(posedge clk) rst |-> a == 4 && b == 2 && st == RUN && mem[1] == 2);
      copy: assert property (@(posedge clk) rst ##1 !rst |=> rst || mem[0] == 2);
      idle: cover property (@(posedge clk) rst ##1 st == DONE);
    endmodule""", 5, 4, ())
    facts = {p["id"]: (p["status"], p.get("sample")) for p in r["properties"]}
    check(facts == {"ap": ("BOUNDED_SAFE", None), "copy": ("BOUNDED_SAFE", None),
                    "idle": ("NOT_REACHED", None), "u.seen": ("COVERED", 0),
                    "w.seen": ("COVERED", 0)}, r)


def rejections(exe):
    head = "module m(input logic clk, rst, en, d, input logic [1:0] two);\n logic q;\n"
    goal = "\n p: assert property (@(posedge clk) q |-> q);\nendmodule\n"
    good = "if (rst) q <= 0; else q <= d;"
    source_input = "asynchronous reset must combine bits of inputs and registers with and, or"
    level = "the first branch must test the active level of the asynchronous reset"
    single = "expected one if statement on the asynchronous reset"
    constant = "asynchronous reset values must be constant"
    pair = "expected a clock and one asynchronous reset"
    for events, body, reason in (
            ("posedge clk or posedge rst", "if (!rst) q <= 0; else q <= d;", level),
            ("posedge clk or negedge rst", good, level),
            ("posedge clk or posedge rst", "if (en) q <= 0; else q <= d;", level),
            ("posedge clk or posedge rst", "if (rst || en) q <= 0; else q <= d;", level),
            ("posedge clk or posedge rst", "q <= d;", single),
            ("posedge clk or posedge rst", "begin " + good + " q <= d; end", single),
            ("posedge clk or posedge rst", "case (rst) 1: q <= 0; default: q <= d; endcase", single),
            ("posedge clk or posedge rst", "if (rst) q <= d; else q <= !d;", constant),
            ("posedge clk or posedge rst", "if (rst) begin if (en) q <= 0; end else q <= d;", constant),
            ("posedge clk or posedge rst", "if (rst) q <= q; else q <= d;", constant),
            ("posedge clk or posedge rst", "if (rst) begin q <= 0; a: assert (en); end else q <= d;",
             "assertions in an asynchronous reset branch are not supported"),
            ("posedge clk or posedge two", "if (two) q <= 0; else q <= d;", source_input),
            ("posedge clk or posedge clk", "if (clk) q <= 0; else q <= d;", ""),
            ("posedge clk or rst", good, "expected posedge or negedge of an asynchronous reset"),
            ("posedge clk or posedge rst iff en", good, "expected posedge or negedge"),
            ("posedge clk or posedge rst or posedge en", good, pair),
            ("posedge clk or posedge rst or posedge en",
             "if (rst) q <= 0; else if (en) q <= 1; else q <= d;", pair),
            ("posedge rst or posedge en or posedge d", good, "expected a clock and one"),
            ("posedge clk iff en or posedge rst", good, "only @(posedge clk) is supported")):
        rejected(exe, ["m", "4"], f"{head} always_ff @({events}) {body}{goal}", reason)
    for wire, reason in (("wire k = rst && two + 1;", source_input),
                         ("wire k = ^two;", source_input),
                         ("wire k = rst ^ en;", source_input),
                         ("logic k; always_comb k = rst;",
                          "asynchronous reset cannot come from always_comb logic")):
        rejected(exe, ["m", "4"], f"{head} {wire}\n always_ff @(posedge clk or posedge k) "
                 f"if (k) q <= 0; else q <= d;{goal}", reason)
    # The process may run before a wire that follows its event. What the event follows is settled.
    for before, event, test, late in (
            ("wire w = rst;", "rst", "w", "w"), ("wire w = rst, v = rst;", "w", "v", "v"),
            ("logic w; always_comb w = rst;", "rst", "w", "w"),
            ("wire w = !rst; wire v = !w;", "w == 0", "v", "v"),
            ("wire [1:0] w; assign w[0] = rst; assign w[1] = w[0];", "w[0]", "w[1]", "w[1]"),
            ("logic w; always_ff @(posedge clk) w <= d; wire v = w;", "w", "v", "v"),
            ("late u(.clk, .rst, .d);", "rst", "rst", "u.w"),
            ("wire w = rst;", "w", "rst", None), ("wire w = rst; wire v = w;", "v", "w", None),
            ("wire [1:0] w; assign w[0] = rst; assign w[1] = w[0];", "w[1]", "w[0]", None),
            ("wire w = rst; localparam ON = 1;", "rst", "rst || !ON && w", None)):
        source = (f"module late(input logic clk, rst, d); logic q; wire w = rst;\n"
                  f" always_ff @(posedge clk or posedge rst) if (w) q <= 0; else q <= d;\nendmodule\n"
                  f"{head} {before}\n always_ff @(posedge clk or posedge {event}) "
                  f"if ({test}) q <= 0; else q <= d;{goal}")
        if late:
            rejected(exe, ["m", "4"], source,
                     f"the first branch can run before {late} follows the asynchronous reset")
        else:
            run_case(exe, source, 4, 0, ())
    source = f"{head} always_ff @(posedge clk or posedge rst) {good}{goal}"
    rejected(exe, ["--induct", "p", "--invariant", "1'b1", "m"], source,
             "induction does not support asynchronous reset")


def timing(sim):
    """Check the simulator against the assumed order of reset and clock events."""
    # Values of q just before the edges at 5, 15 and 25 ns with d high. The
    # first value of an input port also arrives as a change.
    for declare, drive, values in (
            ("rst;", "rst = 0;", "x11"), ("rst;", "rst = 1; #12 rst = 0;", "001"),
            ("rst = 1;", "#12 rst = 0;", "001"), ("rst = 0;", "#12 rst = 1;", "x00"),
            ("rst = 0;", "#17 rst = 1; #2 rst = 0;", "x10"),
            ("rst = 0;", "@(posedge clk) rst <= 1; @(posedge clk) rst <= 0;", "x00")):
        with tempfile.TemporaryDirectory() as work:
            (Path(work) / "tb.sv").write_text(f"""module m(input logic clk, rst, d, output logic q);
              always_ff @(posedge clk or posedge rst) if (rst) q <= 0; else q <= d;
            endmodule
            module tb;
              logic clk = 0, d = 1, q; logic {declare}
              m dut(.*);
              always #5 clk = ~clk;
              initial begin {drive} end
              initial begin #4 $display("q=%b", q); repeat (2) #10 $display("q=%b", q); $finish; end
            endmodule\n""")
            r = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb", "tb.sv"],
                               cwd=work, text=True, capture_output=True, timeout=60)
            found = "".join(re.findall(r"^q=(.)$", r.stdout + r.stderr, re.M))
            check(r.returncode == 0 and found == values, (declare, drive, r))


def reset_order(sim):
    """Identical sampled inputs, different stored values. Keep the order visible."""
    # Each interval starts with an edge that loads q. The last clock edge
    # then shows when q finally responds to the levels of the other inputs.
    for body, first, second, expected in (
            ("""always_ff @(posedge clk or posedge r or posedge s)
                  if (r) q <= 0; else if (s) q <= 1; else q <= 0;""",
             "#1 r = 1; #1 s = 1; #1 r = 0;", "#1 r = 1; #1 r = 0; #1 s = 1;",
             ("010", "011", "011", "011")),
            ("""logic a = 0, b = 1;
                always_ff @(posedge s) a <= 1;
                always_ff @(posedge r) b <= 0;
                wire active = a && b;
                always_ff @(posedge clk or posedge active)
                  if (active) q <= 0; else q <= 1;""",
             "#1 s = 1; #1 r = 1; #1;", "#1 r = 1; #1 s = 1; #1;",
             ("110", "111", "111", "111"))):
        samples = []
        for drive in (first, second):
            with tempfile.TemporaryDirectory() as work:
                (Path(work) / "tb.sv").write_text(f"""module m(input logic clk, r, s, output logic q);
                  {body}
                endmodule
                module tb;
                  logic clk = 0, r = 0, s = 0, q;
                  m dut(.*);
                  initial begin
                    #1 clk = 1; #1 clk = 0;
                    {drive}
                    #1 $display("before=%b%b%b", r, s, q);
                    #1 clk = 1;
                    #1 $display("after=%b%b%b", r, s, q);
                    $finish;
                  end
                endmodule
                """)
                result = subprocess.run([sim, "--timescale=1ns/1ps", "--state=4", "--top=tb",
                                         "tb.sv"], cwd=work, text=True, capture_output=True, timeout=60)
                found = re.findall(r"^(before|after)=([01xz]{3})$", result.stdout + result.stderr, re.M)
                check(result.returncode == 0 and [key for key, _ in found] == ["before", "after"], result)
                samples.extend(bits for _, bits in found)
        check(tuple(samples) == expected, (body, samples, expected))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="replay each witness with kirimasim")
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1223)
    args = parser.parse_args()
    exe = args.native.resolve()
    sim = args.sim.resolve(strict=True) if args.sim else None
    directed(exe)
    rejections(exe)
    if sim:
        timing(sim)
        reset_order(sim)
    rng = random.Random(args.seed)
    totals = [sum(column) for column in zip(*(generated(exe, rng, sim) for _ in range(args.count)))]
    late = sum(deep(exe, rng) for _ in range(args.count))
    check(args.count < 40 or (all(totals) and late), "no useful cases")
    print(f"{args.count} designs, {totals[0]} witnesses ({totals[1]} with pulses) and {args.count} "
          f"counters ({late} late hits) checked" + (" and replayed" if sim else ""))


if __name__ == "__main__":
    main()
