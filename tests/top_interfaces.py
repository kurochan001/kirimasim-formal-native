# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Interfaces at the ports of the top module.

Designs of other tests get some or all of their ports through interfaces instead, also through
an array of them. Every result must stay the same. The inputs of the design are then inputs of
an interface or signals that its modport lists as inputs. With --sim the simulator replays the
witnesses, for which the testbench has to drive the interfaces.
"""
import argparse
import json
import random
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from disable import rejected, replay
from random_diff import check
from several_clocks import facts, recorded, run

HEAD = re.compile(r"\bmodule m\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\);")
PORT = re.compile(r"(?:(input|output)\s+)?((?:(?:logic|bit|wire|reg|signed)\s*)*(?:\[[^]]*\]\s*)*)"
                  r"(\w+)\s*((?:\[[^]]*\]\s*)*)")


# The events of a process with a reset and its first condition, with parentheses inside.
RESET = re.compile(r"((?:\bor|,)\s*(?:pos|neg)edge\b[^;]*?\bif\s*)"
                   r"(\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*\))")


def ports_of(text):
    """The direction, type, name and array of each port, or nothing for any other header."""
    direction, kind, found = None, "", []
    for part in re.sub(r"//[^\n]*", "", text).split(","):
        port = PORT.fullmatch(part.strip())
        if not port:
            return None
        if port[1]:
            direction, kind = port[1], port[2].strip()
        elif port[2].strip():
            kind = port[2].strip()
        if not direction:
            return None
        found.append((direction, " ".join(kind.split()), port[3], port[4].strip()))
    return found


class Links:
    """A design with some ports in interfaces."""

    def __init__(self, rng, source):
        self.text = None
        head = HEAD.search(source)
        ports = head and ports_of(head[1])
        if not ports or any(name in ("kf_a", "kf_b") for *_, name, _ in ports):
            return
        places = rng.choice([["kf_a"], ["kf_a", "kf_b"], ["kf_a[1]", "kf_a[2]"],
                             ["kf_a[0]"], ["kf_a", ""], ["kf_a", "kf_b", ""]])
        # Elements of an array have the same interface.
        self.names, own, inside, aliases = {}, [], {}, []
        for port in ports:
            direction, kind, name, array = port
            place = rng.choice(places)
            if not place:
                own.append(" ".join(port).strip())
                continue
            self.names[name] = f"{place}.{name}"
            kind = re.sub(r"\bwire\b", "logic", kind)
            kind = kind if kind[:1] and kind[0] != "[" else f"logic {kind}".strip()
            inside.setdefault(place.partition("[")[0], {})[name] = (
                direction, kind, array, rng.random() < 0.4)
            # An event can name the signal of the interface itself.
            left, right = (name, self.names[name])
            if direction == "output":
                left, right = right, left
            aliases.append(f"  {kind} {name}{array}; assign {left} = {right};")
        lines = []
        for place, signals in inside.items():
            header, body, lists = [], [], {"input": [], "output": []}
            for name, (direction, kind, array, isPort) in signals.items():
                # Only an input can come through a port of the interface.
                if isPort and direction == "input":
                    header.append(f"input {kind} {name} {array}".strip())
                else:
                    body.append(f"  {kind} {name} {array};")
                lists[direction].append(name)
            lists["output"].append("kf_spare")
            lines += [f"interface {place}_t" + (f"({', '.join(header)});" if header else ";"),
                      *body, "  logic kf_spare;", "  modport top(" + ", ".join(
                          f"{way} {', '.join(some)}" for way, some in lists.items() if some) + ");",
                      "endinterface"]
        several = [place for place in places if place.startswith("kf_a[")]
        for place in inside:
            size = f" [{several[0][5:-1]}:{several[-1][5:-1]}]" if several else ""
            own.append(f"{place}_t.top {place}{size}")
        rng.shuffle(own)
        # Every port in the list needs its own type then.
        body = source[head.end():]
        self.inline = rng.random() < 0.5
        if self.inline:
            def full(text):
                return re.sub(r"(?<![.\w$'])\w+\b", lambda m: self.names.get(m[0], m[0]), text)
            body = re.sub(r"(\b(?:pos|neg)edge\s+)(\w+)\b", lambda m: m[1] + full(m[2]), body)
            # A reset must not test a wire behind the signal of its event.
            body = RESET.sub(lambda m: m[1] + full(m[2]), body)
        # The other elements of an array have inputs that nothing reads.
        self.text = "\n".join([*lines, source[:head.start()]]) + \
            f"module m({', '.join(own)});\n" + "\n".join(aliases) + body


def compared(args, rng):
    counts = Counter()
    for source, options, code, wanted in recorded(args, rng):
        for _ in range(2):
            design = Links(rng, source)
            if not design.text:
                counts["left out"] += 1
                continue
            line, report = run(args.native, design.text, options)
            found = json.loads(json.dumps(facts(report))) if report else None
            check(found == wanted, (design.text, options, wanted, found, line))
            counts["rejected as before" if code == 2 and not wanted else "same"] += 1
            if not report or "signals" not in report:
                continue
            clocks = [one["name"] for one in report.get("clocks", [report.get("clock")]) if one]
            names = {re.sub(r"(\w)(?:\[-?\d+\])+$", r"\1", name) for name, meta in
                     report["signals"].items() if meta["kind"] == "input"} | set(clocks)
            inputs = {full for name, full in design.names.items()
                      if re.search(rf"\b{name}\b", source[HEAD.search(source).end():])}
            check(inputs <= names | set(design.names.values()) and all(
                "." not in name or name in design.names.values() or "kf_a[" in name
                for name in names), (design.text, names))
            check(report["interfaces"].keys() == {name.partition(".")[0].partition("[")[0]
                                                  for name in design.names.values()}
                  if design.names else "interfaces" not in report, (design.text, report))
            if args.sim and simulated(args.sim, rng, design, report):
                counts["replayed"] += 1
    return counts


def simulated(sim, rng, design, report):
    """Replay one of the witnesses, if the simulator can."""
    goals = [p for p in report.get("properties", []) if "trace" in p and not p.get("unknown_reads")]
    if not goals or re.search(r"\$past|negedge kf|within|##0|\[i\]", design.text):
        return False
    # The simulator accepts no named sequence with a clock inside a property with one.
    if re.search(r"\bsequence \w+[^;]*; @", design.text):
        return False
    states = [name for name, meta in report["signals"].items() if meta["kind"] == "state"]
    if any(name.endswith("]") for name in states):
        return False
    goal = rng.choice(goals)
    # Each property needs a line of its own.
    if len(re.findall(r"\b(?:assert|assume|cover)\b", next(
            line for line in design.text.splitlines()
            if re.search(rf"\b{goal['id'].rpartition('.')[2]}\s*:", line)))) != 1:
        return False
    replay(sim, design.text, report, goal["id"], states)
    return True


BUS = """interface bus #(parameter int W = 4)(input logic clk, rst_n);
  typedef enum logic [1:0] {IDLE, GET, PUT} kind_t;
  logic valid, ready, fire; logic [W-1:0] data; logic [1:0] tag [2];
  kind_t kind; logic [1:0] count = 0;
  assign fire = valid && ready;
  always_ff @(posedge clk) if (fire) count <= count + 1;
  modport sink(input clk, rst_n, valid, data, tag, fire, kind, count, output ready);
  modport source(input ready, output valid, data);
endinterface
module m(bus.sink b, bus.source o [2], input logic go);
  logic [3:0] last = 0; logic [2:0] n = 0;
  assign b.ready = go && n < 5;
  always_ff @(posedge b.clk or negedge b.rst_n)
    if (!b.rst_n) begin n <= 0; last <= 0; end
    else if (b.fire) begin n <= n + 1; last <= b.data; end
  assign o[0].valid = n[0], o[1].valid = n[1], o[0].data = last, o[1].data = b.data;
  wire [1:0] tag = b.tag[1], kind = b.kind, count = b.count; wire free = o[1].ready;
  few: assert property (@(posedge b.clk) n < 4);
  hit: cover property (@(posedge b.clk) tag == 2 && n == 1 && last == 7 && free && kind == 2);
  two: cover property (@(posedge b.clk) count == 2 && n == 1);
  GOAL
endmodule
"""


def directed(exe, sim):
    source = BUS.replace("GOAL", "")
    line, report = run(exe, source, ["--details", "m", "6"], 1)
    found = {p["id"]: p.get("sample") for p in report["properties"]}
    check(found == {"few": 4, "hit": 1, "two": 2}, report)
    check(report["interfaces"] == {"b": {"type": "bus", "modport": "sink"},
                                   "o": {"type": "bus", "modport": "source", "ranges": [[0, 1]]}}
          and [clock["name"] for clock in report["clocks"]] == ["b.clk", "o[0].clk", "o[1].clk"]
          and report["arrays"] == {"b.tag": [[0, 1]]}, report)
    kinds = {name: meta["kind"] for name, meta in report["signals"].items()}
    # The interface itself drives b.fire. Each one has its own clock and its own register.
    check(kinds == dict.fromkeys(["b.valid", "b.data", "b.tag[0]", "b.tag[1]", "b.kind", "b.rst_n",
                                  "go", "o[0].ready", "o[1].ready", "o[0].rst_n",
                                  "o[1].rst_n"], "input")
          | dict.fromkeys(["b.clk", "o[0].clk", "o[1].clk"], "clock")
          | dict.fromkeys(["b.count", "o[0].count", "o[1].count", "last", "n"], "state"), kinds)
    if sim:
        for goal in found:
            replay(sim, source, report, goal)
    # Proofs, with an invariant that names registers of the interface.
    source = BUS.replace("GOAL", "low: assert property (@(posedge b.clk) n <= 5);\n"
                         "same: assert property (@(posedge b.clk) disable iff (!b.rst_n) "
                         "b.fire |=> last == $past(b.data));")
    for options, status in ((["--k-induct", "low", "--k-induct", "same", "m", "1"], "ALL_UNSAT"),
                            (["--find-invariant", "low", "m"], "INVARIANT_FOUND"),
                            (["--find-invariant", "few", "m"], "FAILED")):
        check(run(exe, source, options)[0] == status, (options, status))

    # Elements of an array have clocks of their own, and a child can get the whole array.
    source = """interface bus(input logic clk); logic valid, ready;
      modport sink(input clk, valid, output ready); endinterface
    module part(bus.sink s, output logic seen);
      logic q = 0; assign seen = q; assign s.ready = !q;
      always_ff @(posedge s.clk) q <= s.valid;
    endmodule
    module m(bus.sink b [1:2], input logic ck);
      wire [1:2] seen; part u [1:2] (.s(b), .seen);
      wire free = b[2].ready, valid = b[2].valid;
      one: cover property (@(posedge b[1].clk) seen[1] && free);
      two: cover property (@(posedge b[2].clk) seen[2] && !seen[1]);
      own: cover property (@(posedge ck) valid && !seen[1] && seen[2]);
    endmodule"""
    line, report = run(exe, source, ["--details", "m", "4"], 0)
    check([clock["name"] for clock in report["clocks"]] == ["b[1].clk", "b[2].clk", "ck"], report)
    if sim:
        for goal in ("one", "two", "own"):
            replay(sim, source, report, goal)

    # A net of the interface with a value of its own.
    source = """interface bus(input logic clk); logic valid; wire off = !valid;
      modport top(input clk, valid, off); endinterface
    module m(bus.top b); p: assert property (@(posedge b.clk) b.off != b.valid); endmodule"""
    line, report = run(exe, source, ["--details", "m", "3"], 0)
    check(report["signals"].keys() == {"b.valid"}, report)

    # A clock that is one bit of a vector in an interface.
    source = """interface pins(input logic d); logic [2:1] ck;
      modport top(input ck, d); endinterface
    module m(pins.top p); logic q = 0; wire d = p.d;
      always_ff @(posedge p.ck[2]) q <= d;
      wire tick = p.ck[2];
      c: cover property (@(posedge tick) q && !d);
    endmodule"""
    line, report = run(exe, source, ["--details", "m", "3"], 0)
    check(report["clock"] == {"name": "p.ck[2]", "edge": "posedge", "vector":
                              {"name": "p.ck", "width": 2, "bit": 1}}, report)
    if sim:
        replay(sim, source, report, "c")


def rejections(exe):
    for (old, new), reason in (
            (("bus.sink b", "bus b"), "expected a modport for the interface at the top: b"),
            (("bus.sink b", "interface b"), "expected a modport for the interface at the top: b"),
            (("input ready,", "ref ready, input"), "slang rejected source"),
            (("input ready,", "input .ready(ready && 1'b1),"),
             "expected a modport that lists signals by name: ready"),
            (("logic valid, ready, fire;", "logic valid = 1, ready, fire;"), "input initializer"),
            (("assign fire = valid && ready;", "assign fire = valid && clk;"),
             "unknown signal or clock used as data: b.fire"),
            # Nothing drives a signal that the modport does not have.
            (("input clk, rst_n, valid,", "input clk, rst_n,"), "undriven signal: b.valid"),
            (("logic valid, ready, fire;", "logic valid, ready, fire; string text;"),
             "expected a packed type")):
        source = BUS.replace("GOAL", "")
        check(source.count(old) >= 1, old)
        rejected(exe, ["m", "3"], source.replace(old, new, 1), reason)
    # A design without a clock needs a check in a combinational block.
    rejected(exe, ["m", "3"], """interface i(input logic clk); logic d; modport t(input clk, d);
      endinterface module m(i.t p, output logic q); assign q = p.d; endmodule""",
             "no assertions or cover goals")
    # The modport says what comes from outside. This one leaves a signal without a value.
    rejected(exe, ["m", "3"], """interface i(input logic clk); logic a, b, c; assign c = a && b;
      modport t(input clk, a, c); endinterface
    module m(i.t p); x: cover property (@(posedge p.clk) p.c); endmodule""", "undriven signal: p.b")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay the witnesses")
    parser.add_argument("--count", type=int, default=3)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    args.native = args.native.resolve()
    args.sim = args.sim.resolve(strict=True) if args.sim else None
    directed(args.native, args.sim)
    rejections(args.native)
    counts = compared(args, random.Random(args.seed))
    print("Ports in interfaces:", ", ".join(f"{n} {name}" for name, n in counts.items()))


if __name__ == "__main__":
    main()
