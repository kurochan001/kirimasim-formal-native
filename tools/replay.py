# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Export a native BMC witness or an initialized failure of k-induction or an invariant search.

Optionally replay trusted RTL.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from native_calls import (CLOCK, compile_library, functions_of, is_call, library, missing)
from native_wave import (MARK, Clock, Levels, check_wave, clocks_in, edges_at, has_both, is_same,
                         ports_of, probes, require, witness_vcd)

IDENT = r"[A-Za-z_][A-Za-z_0-9]*"
# An array of instances can have several dimensions.
INDICES = r"(?:\[-?[0-9]+\])"
# Several bits without a driver, such as w[3:2], can be free while others have one.
SLICE = r"(?:\[-?[0-9]+:-?[0-9]+\])"
PATH = rf"(?:{IDENT}{INDICES}*\.)*{IDENT}"


def unique(pairs):
    data = {}
    for key, value in pairs:
        require(key not in data, f"duplicate key {key}")
        data[key] = value
    return data


def failure_of(target, base):
    return dict(id=target, kind="assert", sample=base["sample"], trace=base["frames"],
                unknown_reads=base.get("unknown_reads", []),
                reset_pulses=base.get("reset_pulses", []),
                balanced_clocks=base.get("balanced_clocks", False),
                high_clocks=base.get("high_clocks", []),
                simulation_ends=base.get("simulation_ends"))


def ranges_of(value, name):
    """All indices of an array with several dimensions, such as [1][3], in their order."""
    require(isinstance(value, list) and value and all(
        isinstance(one, list) and len(one) == 2 and all(type(x) is int for x in one)
        and abs(one[0] - one[1]) < 256 for one in value), f"invalid array {name}")
    found = [""]
    for left, right in value:
        found = [f"{one}[{i}]" for one in found
                 for i in range(min(left, right), max(left, right) + 1)]
        require(len(found) <= 256, f"invalid array {name}")
    return found


class Places:
    """Where the testbench finds a signal. The top has the signals of its own, but the interfaces
    at its ports belong to the testbench, which adds "port_" to their names."""

    def __init__(self, report=None):
        self.interfaces = (report or {}).get("interfaces", {})
        require(isinstance(self.interfaces, dict), "invalid interfaces")
        self.paths = set()
        for name, one in self.interfaces.items():
            require(re.fullmatch(IDENT, name) and isinstance(one, dict)
                    and one.keys() - {"ranges"} == {"type", "modport"}
                    and all(re.fullmatch(IDENT, str(one[key])) for key in ("type", "modport")),
                    f"invalid interface {name}")
            self.paths |= {name + index for index in
                           (ranges_of(one["ranges"], name) if "ranges" in one else [""])}

    def owns(self, name):
        path, dot, rest = name.partition(".")
        return bool(dot) and path in self.paths and bool(
            re.fullmatch(PATH + INDICES + "*" + SLICE + "?", rest))

    def __call__(self, name):
        return ("port_" if self.owns(name) else "dut.") + name

    def lines(self):
        for name, one in self.interfaces.items():
            ranges = "".join(f" [{left}:{right}]" for left, right in one.get("ranges", []))
            yield f"  {one['type']} port_{name}{ranges} ();"


def clocks_of(report, places):
    """The entry is missing for the rising edge of a single port with the name clk. The list is
    empty for a design without a clock."""
    clocks = report.get("clocks", [report.get("clock", {"name": "clk", "edge": "posedge"})])
    require(isinstance(clocks, list) and all(
        isinstance(clock, dict) and clock.keys() - {"vector"} == {"name", "edge"}
        and isinstance(clock["name"], str)
        and (re.fullmatch(IDENT + (INDICES + "+") * ("vector" in clock), clock["name"])
             or places.owns(clock["name"]))
        and clock["edge"] in ("posedge", "negedge") for clock in clocks), "invalid clock")
    for clock in clocks:
        vector = clock.get("vector", {"name": clock["name"], "width": 2, "bit": 0})
        require(isinstance(vector, dict) and vector.keys() == {"name", "width", "bit"}
                and re.fullmatch(re.escape(str(vector["name"])) + INDICES + "*", clock["name"])
                and all(type(vector[key]) is int for key in ("width", "bit"))
                and 2 <= vector["width"] <= 65536 and 0 <= vector["bit"] < vector["width"],
                "invalid vector of clocks")
    edges = [(clock["name"], clock["edge"]) for clock in clocks]
    names = [name for name, _ in edges]
    require(len(set(edges)) == len(clocks) and ("clocks" not in report or
                                                (len(clocks) != 1 and "clock" not in report)),
            "invalid clocks")
    result = []
    for clock in clocks:
        name = clock["name"]
        vector = clock.get("vector", {"name": name, "width": 1, "bit": 0})
        # The trace tells the two edges of a clock apart.
        key = f"{clock['edge']} {name}" if names.count(name) > 1 else name
        result.append(Clock(key, clock["edge"] == "posedge", vector["name"], vector["width"],
                            vector["bit"]))
    for port in ports_of(result).values():
        bits = {(one.bit, name) for one, name in zip(result, names) if one in port}
        require(len({one.width for one in port}) == 1
                and len({bit for bit, _ in bits}) == len(bits), "invalid vector of clocks")
    return result


def arrays_of(report, signals, places):
    """The elements of each array among the inputs, by their names, with the declared ranges."""
    arrays = report.get("arrays", {})
    require(isinstance(arrays, dict), "invalid arrays")
    elements = {}
    for name, ranges in arrays.items():
        require(re.fullmatch(IDENT, name) or places.owns(name), f"invalid array {name}")
        found = [name + index for index in ranges_of(ranges, name)]
        types = {tuple(signals[one][key] for key in ("kind", "width", "signed", "left", "right"))
                 for one in found if one in signals}
        require(all(one in signals for one in found) and len(types) == 1
                and next(iter(types))[0] == "input", f"invalid elements of {name}")
        elements |= dict.fromkeys(found, name)
    return elements


def select_goal(report, target):
    require(report["backend"] == "native" and re.fullmatch(PATH, target),
            "expected a native report and a valid label")
    if report["schema"] == "kirimasim-formal/k-induction/1":
        # Only the initialized base starts at a legal initial state. A SAT
        # step may be unreachable, even if the base also has a witness.
        # Several labels checked together have results of their own.
        checked = [t for t in report.get("targets", [{"id": report.get("target"), **report}])
                   if t["id"] == target]
        require(len(checked) == 1 and report["status"] == "BASE_FAILED"
                and checked[0]["checks"]["base"]["status"] == "SAT",
                "expected a failing initialized base for this label")
        base = checked[0]["checks"]["base"]
        first, k = report["first_sample"], report["k"]
        # With several labels first_sample is the latest first check among them.
        earliest = 0 if "targets" in report else first
        sample, checked = base["sample"], base["checked_samples"]
        require(type(first) is int and first in (0, 1) and type(k) is int and 1 <= k <= 255
                and type(sample) is int and earliest <= sample < first + k
                and type(checked) is int and checked == sample + 1, "invalid base sample")
        return failure_of(target, base)

    if report["schema"] == "kirimasim-formal/invariant/1":
        checked = [t["checks"]["base"] for t in report["targets"] if t["id"] == target]
        require(len(checked) == 1 and report["status"] == "FAILED"
                and checked[0]["status"] == "SAT", "expected a failure of this label")
        base, depth = checked[0], report["depth"]
        require(type(depth) is int and type(base["sample"]) is int
                and 0 <= base["sample"] < depth and type(base["checked_samples"]) is int
                and base["checked_samples"] == base["sample"] + 1, "invalid base sample")
        return failure_of(target, base)

    require(report["schema"] == "kirimasim-formal/1", "unsupported report schema")
    depth = report["depth"]
    require(type(depth) is int and 2 <= depth <= 256, "invalid depth")
    goals = [p for p in report["properties"] if p["id"] == target]
    require(len(goals) == 1, "expected one matching label")
    goal = goals[0]
    require((goal["kind"], goal["status"]) in (("assert", "FAILED"), ("cover", "COVERED")),
            "the selected label has no witness")
    require(type(goal["sample"]) is int and 0 <= goal["sample"] < depth, "invalid sample")
    return goal


def places_in_source(report):
    """The line and the column of each assertion without a label."""
    unlabelled, result = report.get("unlabelled", {}), {}
    require(isinstance(unlabelled, dict), "invalid places of assertions")
    for name, place in unlabelled.items():
        match = re.fullmatch(r".*:([1-9][0-9]*):([1-9][0-9]*)", place, re.S)
        require(match, f"invalid place of {name}")
        result[name] = int(match[1]), int(match[2])
    return result


def read_witness(path, target, deposits):
    report = json.loads(path.read_text(), object_pairs_hook=unique)
    goal = select_goal(report, target)
    checked = report.get("checked_assumptions", [])
    require(isinstance(checked, list) and all(isinstance(name, str) and re.fullmatch(PATH, name)
                                             for name in checked)
            and (target not in checked or goal["kind"] == "assert"),
            "invalid checked assumptions")
    goal["source_kind"] = "assume" if target in checked else "assert"
    places = goal["places"] = Places(report)
    unlabelled = places_in_source(report)
    goal["place"] = unlabelled.get(target)
    # The simulator prints only the line of a failure, and a macro can make several assertions.
    path = target.rpartition(".")[0]
    goal["shares_line"] = target in unlabelled and any(
        name != target and place[0] == goal["place"][0] and not re.search(r"_cover_[0-9]+$", name)
        and (not path or name.startswith(path + ".")) for name, place in unlabelled.items())
    goal["unlabelled_lines"] = {line for line, _ in unlabelled.values()}
    # For a $finish it prints no scope either. The report of a proof does not have all labels.
    label = target.rpartition(".")[2]
    others = [p["id"] for p in report.get("properties", [])] + report.get("skipped", [])
    goal["is_only"] = sum(name.rpartition(".")[2] == label for name in others) == 1
    settled = report.get("combinational", [])
    require(isinstance(settled, list) and all(isinstance(name, str) for name in settled),
            "invalid checks in combinational logic")
    goal["is_combinational"], goal["has_combinational"] = target in settled, bool(settled)
    clocks = goal["clocks"] = clocks_of(report, places)
    names = {clock.name for clock in clocks}
    top = report["top"]
    require(re.fullmatch(IDENT, top), "invalid top")
    signals = report.get("signals")
    require(isinstance(signals, dict), "need a signal table, run the checker with --details")
    register = PATH + INDICES + "*"
    for name, meta in signals.items():
        kind = meta["kind"]
        pattern = (IDENT + (INDICES + "*") * (kind == "input") if kind in ("input", "inout") else
                   register + SLICE + "?")
        # The value of a clock tells whether it has an edge at the sample.
        require(kind in ("input", "inout", "free", "fixed", "state") and name not in names
                and (re.fullmatch(pattern, name) or places.owns(name))
                or kind == "clock" and len(names) > 1 and name in names and meta["width"] == 1,
                f"invalid signal {name}")
        if "storage" in meta:
            require(kind in ("free", "state") and re.fullmatch(pattern, meta["storage"]),
                    f"invalid register path for {name}")
        if "started_by" in meta:
            require(kind == "state" and isinstance(meta["started_by"], str),
                    f"invalid start {name}")
        if "part_of" in meta:
            require(kind == "state" and re.fullmatch(register, meta["part_of"])
                    and name.startswith(meta["part_of"]), f"invalid part {name}")
        width, left, right = meta["width"], meta["left"], meta["right"]
        require(type(meta["signed"]) is bool and all(type(x) is int for x in (width, left, right))
                and 1 <= width <= 65536 and width == abs(left - right) + 1
                and all(-(2**31) <= x < 2**31 for x in (left, right)), f"invalid type of {name}")
    require(len(names) < 2 or names <= signals.keys(), "missing clock")
    elements = arrays_of(report, signals, places)
    require(all(name in elements for name, meta in signals.items()
                if meta["kind"] == "input" and name.endswith("]")), "missing array")
    goal["arrays"] = report.get("arrays", {})
    require(report.get("delays", "ignored") == "ignored", "invalid delays")
    # The checker takes every delay to be over before anything else happens.
    goal["unit"] = 1000 if "delays" in report else 1
    # The trace has only the words of a large memory that this witness uses.
    large = report.get("large_memories", {})
    require(isinstance(large, dict) and all(re.fullmatch(register, name) for name in large),
            "invalid large memories")
    used = goal["trace"][0].keys() if goal["trace"] else ()
    signals = {name: meta for name, meta in signals.items() if name in used or not any(
        re.fullmatch(re.escape(memory) + INDICES + "+", name) for memory in large)}
    # The name of a memory stands for all of its words.
    deposits = [name for given in deposits for name in ([given] if given in signals else [
        word for word in signals if re.fullmatch(re.escape(given) + INDICES + "+", word)
        and signals[word]["kind"] != "free"
    ] or [given] * (given not in large))]
    require(len(set(deposits)) == len(deposits) and
            all(name in signals and signals[name]["kind"] == "state" for name in deposits),
            "each --deposit must name a distinct state signal or a memory")
    goal["deposits"] = deposits
    rows = goal["trace"]
    require(isinstance(rows, list) and len(rows) == goal["sample"] + 1, "invalid trace length")
    stable = goal["stable"] = report.get("stable", [])
    require(isinstance(stable, list) and all(
        name in signals and signals[name]["kind"] in ("input", "inout", "fixed") and
        len({row[name] for row in rows if name in row}) == 1 for name in stable) and all(
        name in stable for name, meta in signals.items() if meta["kind"] == "fixed"),
        "a signal in \"stable\" must keep its value")
    for t, row in enumerate(rows):
        require(isinstance(row, dict) and row.keys() == signals.keys(), f"invalid frame {t}")
        for name, value in row.items():
            width = signals[name]["width"]
            # The design drives the bits of an inout port with a z.
            digits = {"0", "1"} | ({"z"} if signals[name]["kind"] == "inout" else set())
            valid = (type(value) is int and value in (0, 1) or value == "z" in digits
                     if width == 1 else
                     isinstance(value, str) and len(value) == width and set(value) <= digits)
            require(valid, f"invalid {name} at sample {t}")
        require(not clocks or edges_at(clocks, row), f"no clock has an edge at sample {t}")
    # Without an edge in the trace only this list tells that a clock is high.
    high = goal.get("high_clocks", [])
    quiet = {one.name.partition(" ")[2] for one in clocks if has_both(one, clocks)
             and not any(row[two.name] for row in rows for two in clocks if is_same(one, two))}
    require(isinstance(high, list) and all(isinstance(name, str) for name in high)
            and set(high) <= quiet, "invalid high clocks")
    goal["clocks"] = [one._replace(high=one.name.partition(" ")[2] in high or next(
        (not two.rising for row in rows for two in edges_at(clocks, row) if is_same(one, two)),
        False)) for one in clocks]
    # Simulation reads X where the two-state model chose a value for the witness.
    unknown = goal.get("unknown_reads", [])
    require(isinstance(unknown, list), "invalid unknown reads")
    goal["functions"] = functions_of(report)
    goal["calls"] = [read for read in unknown if is_call(read, len(rows))]
    unknown = [read for read in unknown if not is_call(read, len(rows))]
    require(all(
        isinstance(read, dict) and read.keys() - {"sample"} in (
            {"memory"}, {"literal"}, {"last_writer"}, {"before_start"}, {"comparison"},
            {"read_before_change"}, {"read_after_change"}, {"held"}, {"glitch"},
            {"no_glitch"}, {"floating"}, {"conflict"}) and "sample" in read
        and all(isinstance(read[key], str) and read[key] for key in read if key != "sample")
        and re.fullmatch(PATH, read.get("memory", "m"))
        and type(read["sample"]) is int and 0 <= read["sample"] < len(rows)
        for read in unknown), "invalid unknown reads")
    needs = [f"{what}: " + ", ".join(f"{read[key]} at sample {read['sample']}"
                                     for read in unknown if key in read)
             for key, what in (("memory", "a value from outside a declared range"),
                               ("literal", "a value for an X literal"),
                               ("last_writer", "a certain process to assign last"),
                               ("before_start", "a value from before the first sample"),
                               ("comparison", "a certain result of a comparison with X"),
                               ("read_before_change", "a late change of a wire"),
                               ("read_after_change", "an early change of a wire"),
                               ("held", "a certain value that a latch holds"),
                               ("glitch", "an edge between two pulses of different clocks"),
                               ("no_glitch", "no edge between two pulses of different clocks"),
                               ("floating", "a value of a net that nothing drives"),
                               ("conflict", "a value of a net with two different drivers"))
             if any(key in read for read in unknown)]
    require(not unknown, "the witness needs " + " and ".join(needs))
    # The model goes on after a call that ends the simulation.
    ends = goal.setdefault("simulation_ends", None)
    require(ends is None or isinstance(ends, dict) and ends.keys() == {"call", "place", "sample"}
            and ends["call"] in ("$finish", "$fatal") and isinstance(ends["place"], str)
            and type(ends["sample"]) is int and 0 <= ends["sample"] < len(rows),
            "invalid end of the simulation")
    require(goal.get("balanced_clocks") is not True,
            "the witness needs a balanced clock tree, which no simulator has (balanced_clocks)")
    pulses = goal.setdefault("reset_pulses", [])
    require(isinstance(pulses, list), "invalid reset pulses")
    for pulse in pulses:
        require(isinstance(pulse, dict)
                and pulse.keys() - {"moment", "bit"} == {"input", "before_sample"}
                and type(pulse["before_sample"]) is int and 0 <= pulse["before_sample"] < len(rows)
                and type(pulse.get("moment", 0)) is int and 0 <= pulse.get("moment", 0) < 1000
                and signals.get(pulse["input"], {}).get("kind") in ("input", "inout", "free")
                and type(pulse.get("bit", 0)) is int
                and 0 <= pulse.get("bit", 0) < signals[pulse["input"]]["width"]
                and ("bit" in pulse) == (signals[pulse["input"]]["width"] > 1),
                "invalid reset pulse")
    if goal["functions"]:
        library(goal["functions"], goal["calls"], signals, rows[0])
    return top, signals, goal


def pause(time):
    return f"    #{time:.10g};"


def undo_time_0(signals, unit, places, row=None, given=()):
    """Take back what the start of the clocks does.

    At time 0 each clock goes from X to its level. For a clock with both edges this is an edge
    that some process or property waits for, but it belongs to no sample. Keep the first values
    of the registers and return to them. All of them stay fixed until this has settled, because
    it can be an edge of a reset. The inputs are X until then, so no memory is written.

    Those in "given" have no first value. They get theirs first, because it can let a clock
    through that is high. An input that never changes has its value already. Both can be a reset
    that acts at time 0. With the first sample in row, a register that has its value there keeps
    it.
    """
    registers = {meta.get("storage", name): meta["width"] for name, meta in signals.items()
                 if meta["kind"] == "state"}
    registers = {f"first_{i}": one for i, one in enumerate(registers.items())
                 if not one[0].endswith("]")}
    kept = {meta.get("storage", name): row[name] for name, meta in signals.items()} if row else {}
    return ([f"  logic [{width - 1}:0] {first};" for first, (_, width) in registers.items()],
            ["    $assertoff(0, dut);", "    #0;",
             *(f"    {first} = {places(name)};" for first, (name, _) in registers.items()),
             *(f"    if ({first} === 'x) begin {first} = {width}'b{given[name]}; "
               f"force {{{places(name)}}} = {first}; end"
               for first, (name, width) in registers.items() if name in given),
             pause(unit / 2),
             *(f"    if ({places(name)} === {width}'b{kept[name]}) {first} = {width}'b{kept[name]};"
               for first, (name, width) in registers.items() if kept),
             *(f"    force {{{places(name)}}} = {first};"
               for first, (name, _) in registers.items()),
             pause(unit / 2), "    $asserton(0, dut);",
             *(f"    release {{{places(name)}}};" for name, _ in registers.values())])


def place_of(meta, bit):
    """The index of a bit that is counted from the right, or nothing for the whole input."""
    if bit is None:
        return ""
    return f"[{meta['right'] + (bit if meta['left'] > meta['right'] else -bit)}]"


def bench(top, signals, rows, deposits, pulses=(), clock=Clock(), arrays=(), unit=1,
          places=Places(), stable=(), undo=False, calls=False, settled=False):
    clocks = clocks_in(clock)
    if settled:
        # Checks in combinational logic run at time 0 as well, so no input may be X then.
        stable = [name for name, meta in signals.items() if meta["kind"] in ("input", "inout")]
    vectors = ports_of(clocks)
    inputs = [name for name, meta in signals.items() if meta["kind"] in ("input", "inout", "free")]
    lines, ports, ticks = ["`timescale 1ns/1ps", "module kf_tb;"], [], {}
    if calls:
        lines.append(f'  import "DPI-C" function void {CLOCK}(input int now);')
    # The C function has already given these a value, which can be another one.
    started = [name for name, meta in signals.items() if "started_by" in meta]
    deposits = [name for name in deposits or () if name not in started] + started
    ports += [f".{name}(port_{name})" for name in places.interfaces]
    lines += places.lines()
    levels = Levels(clocks, rows)
    # Such a stream also fits an enumeration, whose name the report does not have. An interface
    # can take its own inputs in this way as well.
    connect = {True: lambda name, value: lines.append(f"  assign {places(name)} = {value};"),
               False: lambda name, value: ports.append(f".{name}({value})")}
    for i, (name, bits) in enumerate(vectors.items()):
        variable, width = f"clock_{i}" if len(vectors) > 1 else "clock", bits[0].width
        for one in bits:
            ticks[one] = f"{variable}[{one.bit}]" if width > 1 else variable
        if width > 1:
            lines.append(f"  logic [{width - 1}:0] {variable} = {width}'b{levels.value(name)};")
            connect[places.owns(name)](name, f"{{>>{{{variable}}}}}")
        else:
            lines.append(f"  logic {variable} = {levels.value(name)};")
            connect[places.owns(name)](name, variable)
    if not clocks:
        lines.append(f"  logic {MARK} = 0;")
    drives = {}
    for i, name in enumerate(inputs):
        meta = signals[name]
        signed = " signed" if meta["signed"] else ""
        if meta["kind"] == "free":
            # Nothing in the design drives this signal, so the testbench can.
            drives[name] = f"drive_{i}"
            lines.append(f"  logic{signed} [{meta['left']}:{meta['right']}] drive_{i};")
            connect[True](meta.get("storage", name), f"{{>>{{drive_{i}}}}}")
            continue
        if meta["kind"] == "inout":
            # Only a net can have a driver on both sides. Where the design drives it, this is z.
            drives[name] = f"drive_{i}"
            value = f" = {meta['width']}'b{rows[0][name]}" if name in stable else ""
            lines += [f"  logic{signed} [{meta['left']}:{meta['right']}] drive_{i}{value};",
                      f"  wire{signed} [{meta['left']}:{meta['right']}] port_{name} = drive_{i};"]
            ports.append(f".{name}(port_{name})")
            continue
        array, bracket, place = (name, "", "") if places.owns(name) else name.partition("[")
        variable = f"array_{sorted(arrays).index(array)}" if bracket else f"drive_{i}"
        drives[name] = variable + bracket + place
        if f".{array}({variable})" in ports:
            continue
        ranges = "".join(f" [{left}:{right}]" for left, right in arrays[array]) if bracket else ""
        # An input that selects a clock could make an edge if it got its value only later.
        value = f" = {meta['width']}'b{rows[0][name]}" if name in stable else ""
        lines.append(f"  logic{signed} [{meta['left']}:{meta['right']}] {variable}{ranges}{value};")
        connect[places.owns(name)](array, variable if bracket else f"{{>>{{{variable}}}}}")
    lines.append(f"  {top} dut({', '.join(ports)});")
    for probe, name in probes(signals).items():
        lines.append(f"  wire [{signals[name]['width'] - 1}:0] {probe} = {places(name)};")
    early = undo or any(has_both(one, clocks) for one in clocks)
    given = {signals[name].get("storage", name): rows[0][name] for name in deposits}
    declared, first = undo_time_0(signals, unit, places, (stable or given) and rows[0],
                                  given) if early else ([], [])
    lines += [*declared, "  initial begin"]
    # Something in the design drives these, but the checker has left that out.
    lines += [f"    force {{{places(name)}}} = {meta['width']}'b{rows[0][name]};"
              for name, meta in signals.items() if meta["kind"] == "fixed"]
    lines += first
    for t, row in enumerate(rows):
        here = [p for p in pulses if p["before_sample"] == t]
        # If a reset needs several levels at once, the inputs go through the moments in order.
        # A moment without a pulse has the values of the sample.
        steps = range(max([p["moment"] + 1 for p in here if "moment" in p], default=0))
        step_time = 0.001 if unit == 1 else 3 / max(len(steps), 1)
        for step in steps:
            left = {(p["input"], p.get("bit", 0)) for p in here if p["moment"] == step}
            for name in inputs:
                digits = str(row[name])
                value = "".join(str(1 - int(digit)) if (name, len(digits) - 1 - i) in left
                                else digit for i, digit in enumerate(digits))
                lines.append(f"    {drives[name]} = {signals[name]['width']}'b{value};")
            lines.append(pause(step_time * unit))
        for name in inputs:
            lines.append(f"    {drives[name]} = {signals[name]['width']}'b{row[name]};")
        # A pulse leaves the sampled level and returns to it before the clock edge.
        flips = [] if steps else [drives[p["input"]] + place_of(signals[p["input"]], p.get("bit"))
                                  for p in here]
        if flips:
            flip = " ".join(f"{name} = ~{name};" for name in flips)
            lines.append(f"{pause(unit)} {flip}{pause(unit)[3:]} {flip}")
        wait = (3 if flips else 5) - (early and not t) - len(steps) * step_time
        if not t and deposits:
            lines.append(pause(unit))
            for name in deposits:
                value = f"{signals[name]['width']}'b{row[name]}"
                reg = signals[name].get("storage", name)
                # The report does not say whether a register is an enumeration, which
                # accepts no plain vector. A concatenation as the target accepts one.
                state = f"{{{places(reg)}}}"
                lines.append(f"    if ({places(reg)} !== {value}) begin" if name in started else
                             f"    if ({places(reg)} === 'x) begin")
                if reg.endswith("]") or "part_of" in signals[name]:
                    # force/release cannot target an unpacked word or a part of a variable.
                    # This requires a DUT that permits another procedural writer.
                    lines.append(f"      {state} = {value};")
                else:
                    lines += [f"      force {state} = {value};", f"      release {state};"]
                lines.append("    end")
            lines.append(pause((wait - 1) * unit))
        else:
            lines.append(pause(wait * unit))
        if calls:
            lines.append(f"    {CLOCK}({t});")
        edges = edges_at(clocks, row)
        rise = " ".join(f"{ticks[one]} = {int(one.rising)};" for one in edges)
        # A clock with both edges keeps its level until the other one.
        fall = " ".join(f"{ticks[one]} = {int(not one.rising)};" for one in edges
                        if not has_both(one, clocks))
        if not clocks:
            rise, fall = f"{MARK} = 1;", f"{MARK} = 0;"
        lines.append(f"    {rise}{pause(5 * unit)[3:]} {fall}")
    lines += ["    #1; $finish;", "  end", "endmodule"]
    return "\n".join(lines) + "\n"


def simulate(sim, folder, target):
    cmd = [sim, "--timescale=1ns/1ps", "--state=4", "--top=kf_tb", "--fail-on-error",
           "-Wno-unconnected-output-port", "--wave=replay.vcd", "--coverage=coverage.json",
           "--result=result.json", "design.sv", "stimulus.sv"]
    if re.search(r"\bgenblk[0-9]", (folder / "stimulus.sv").read_text()):
        # The testbench reads registers in a generate block without a name.
        cmd.insert(1, "--compat=all")
    if "$stop" in (folder / "design.sv").read_text():
        # The design goes on after it, as in an interactive simulator.
        cmd.insert(1, "--stop=ignore")
    if (folder / "imported.c").exists():
        cmd += compile_library(folder)
    run = subprocess.run(cmd, cwd=folder, text=True, capture_output=True, timeout=60)
    (folder / "sim.log").write_text(run.stdout + run.stderr)
    require("force of a net connected through a port" not in run.stderr,
            "the simulator cannot hold a net at a port, so hold the variable behind it instead")
    require("cannot force or release variable" not in run.stderr,
            "the simulator cannot hold a signal with both registers and combinational bits")
    require(run.returncode in (0, 1), f"simulation failed, see {folder}/sim.log")
    result = json.loads((folder / "result.json").read_text())
    reports = result["reports"]
    design = (folder / "design.sv").read_text()
    # An assertion with "else $error(...)" prints only that message. $fatal ends the simulation.
    actions = action_reports(run.stderr, design, target["unlabelled_lines"])
    errors = reports["error"] + reports["fatal"]
    require(result["end"]["reason"] == ("fatal" if reports["fatal"] else "finish")
            and errors == reports["assertion_failures"] + len(actions)
            and run.returncode == int(bool(errors)), "unexpected simulator errors")
    end = int(result["end"]["time"]["steps"])
    # A check in combinational logic fails before the edge, so its action can end the run there.
    target["stopped"] = target["is_combinational"] and end < edge_of(target)
    if target["kind"] == "assert":
        ended = finished_by(run.stderr, design, target["unlabelled_lines"], target["source_kind"])
        name = target["id"].rpartition(".")[2] if target["is_only"] else target["id"]
        check_failure(run.stderr, design, target, actions,
                      [end for _ in ended if ended[0] == (target["place"] or [name])[0]],
                      version=result["tool"]["version"])
    else:
        coverage = json.loads((folder / "coverage.json").read_text())
        name = "kf_tb.dut." + target["id"]
        if target["place"]:
            # The simulator has names of its own for these.
            matches = [p for p in coverage["directives"] if p["kind"] == "cover-property"
                       and p["name"].rpartition(".")[0] == name.rpartition(".")[0]
                       and tuple(p["source"][1:]) == target["place"]
                       and coverage["sources"][p["source"][0]] == "design.sv"]
        else:
            matches = [p for p in coverage["directives"] if p["kind"] == "cover-property"
                       and p["name"] == name]
        require(len(matches) == 1, "missing or ambiguous cover directive")
        return matches[0]["successes"]


CHECK = r"\b(?:assert|assume)\b"


def action_reports(stderr, design, known=()):
    """The label or line, scope and time of each error that the action of an assertion prints."""
    source, result = design.splitlines(), []
    # The message can have several lines. The scope and the time come after it.
    for match in re.finditer(r"^(?:.*/)?design\.sv:(\d+):(?:\d+:)? (?:error|fatal): (.*?) ?"
                             r"\[(\S+) @ (\d+)ps\]$", stderr, re.M | re.S):
        line = int(match[1])
        if match[2] == "Assertion failed" or not 1 <= line <= len(source):
            continue
        if line in known:
            # Also if a macro makes the assertion.
            result.append((line, match[3], int(match[4])))
            continue
        # The action can start on a later line than its assertion.
        for start in range(line - 1, -1, -1):
            if re.search(CHECK, source[start]):
                break
        statement = "\n".join(source[start:line])
        label = re.match(r"\s*(\w+)\s*:\s*" + CHECK, statement)
        if len(re.findall(CHECK, statement)) == 1:
            result.append((label[1] if label else start + 1, match[3], int(match[4])))
    return result


def finished_by(stderr, design, known=(), kind="assert"):
    """The label or line of the assertion whose action has ended the simulation with $finish.

    That is a list with one entry, or an empty one. The simulator prints only the line.
    """
    match = re.findall(r"^(?:.*/)?design\.sv:(\d+): \$finish at ", stderr, re.M)
    source = design.splitlines()
    line = int(match[-1]) if match else 0
    if not 1 <= line <= len(source):
        return []
    for start in range(line - 1, -1, -1):
        if re.search(CHECK, source[start]):
            break
    statement = "\n".join(source[start:line])
    # Other statements of a process can follow the assertion.
    action = (r"\belse\s*(?:begin\b(?:\s*:\s*\w+)?(?:\s*\$\w+\s*(?:\([^;]*\))?\s*;)*\s*)?"
              r"\$finish\b")
    found = re.search(action, statement)
    if re.findall(CHECK, statement) != [kind] or not found \
            or "$finish" in statement[found.end():]:
        return []
    label = re.match(r"\s*(\w+)\s*:\s*" + CHECK, statement)
    return [label[1] if label else start + 1] if label or start + 1 in known else []


def edge_of(target):
    """The time of the edge at the last sample, in picoseconds."""
    return (target["sample"] * 10000 + 5000) * target["unit"]


def check_failure(stderr, design, target, actions, ended=(), *, version):
    # kirimasim identifies a failing assertion by source line, scope and time.
    # Be conservative where there is no unambiguous same-line label.
    path, _, label = target["id"].rpartition(".")
    instance = "kf_tb.dut" + ("." + path if path else "")
    # Before 0.7.5 a scope ending in the label could be a different instance.
    release = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[-+].*)?", version)
    require(release, "unknown kirimasim version")
    labelled = f"{instance}.{label}"
    concurrent_scope = labelled if tuple(map(int, release.groups())) >= (0, 7, 5) else instance
    source = design.splitlines()
    line_of = target["place"] and target["place"][0]
    require(not line_of or not target["shares_line"] and 1 <= line_of <= len(source)
            and len(re.findall(CHECK, source[line_of - 1])) <= 1,
            "several assertions on one line, use labels to replay them")

    def is_here(scope):
        # A check without a label can stand in blocks with a name.
        return scope == instance or scope.startswith(instance + ".") if line_of else \
            scope in (instance, labelled)
    times = [time for name, scope, time in actions if name == (line_of or label) and is_here(scope)]
    times += ended
    for line in stderr.splitlines():
        match = re.fullmatch(r"(?:.*/)?design\.sv:(\d+):(?:\d+:)? error: Assertion failed "
                             r"\[(\S+) @ (\d+)ps\]", line)
        if not match or not 1 <= int(match[1]) <= len(source):
            continue
        statement = source[int(match[1]) - 1]
        if line_of:
            if int(match[1]) == line_of and is_here(match[2]):
                times.append(int(match[3]))
            continue
        # An immediate assume in the pass action can fail at this same scope and time.
        if len(re.findall(CHECK, statement)) != 1:
            continue
        head = rf"\s*{label}\s*:\s*" + target["source_kind"]
        concurrent = match[2] == concurrent_scope and re.match(head + r"\s+property\b", statement)
        immediate = match[2] == labelled and re.match(
            head + r"(?:\s*#0|\s+final)?\s*\(", statement)
        if concurrent or immediate:
            times.append(int(match[3]))
    edge = edge_of(target)
    if target["is_combinational"]:
        # It fails once all values are there, which can be right after the edge before. It can also
        # have failed earlier for a moment, while signals were changing.
        require(any(edge - 10000 * target["unit"] <= time < edge for time in times),
                "could not confirm the labeled assertion at the requested sample")
        return
    # Overlapping attempts of one sequence can fail together at this edge.
    require(set(times) == {edge}, "could not confirm the labeled assertion at the requested edge")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("label")
    parser.add_argument("new_dir", type=Path)
    parser.add_argument("--deposit", action="append", default=[], metavar="STATE",
                        help="initialize this all-X state, or all words of this memory, from "
                             "sample zero before the first edge")
    parser.add_argument("--source", type=Path, help="trusted, self-contained SystemVerilog source")
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay and verify")
    args = parser.parse_args()
    root = args.new_dir
    try:
        top, signals, goal = read_witness(args.report, args.label, args.deposit)
        rows, deposits = goal["trace"], goal["deposits"]
        require(bool(args.source) == bool(args.sim), "provide both --source and --sim to replay")
        if args.sim:
            sim = args.sim.resolve(strict=True)
            require(sim.is_file(), "missing simulator")
            if ends := goal["simulation_ends"]:
                raise ValueError(f"{ends['call']} at {ends['place']} ends the simulation at sample "
                                 f"{ends['sample']}, before it shows the witness "
                                 "(simulation_ends)")
            source = args.source.read_bytes()
        pulses, clocks = goal["reset_pulses"], goal["clocks"]
        wave = witness_vcd(top, signals, rows, clocks)

        def stimulus(count, undo):
            return bench(top, signals, rows[:count], deposits, pulses, clocks, goal["arrays"],
                         goal["unit"], goal["places"], goal["stable"], undo,
                         bool(goal["functions"]), goal["has_combinational"])

        def export(folder, count, undo):
            (folder / "stimulus.sv").write_text(stimulus(count, undo))
            if goal["functions"]:
                (folder / "imported.c").write_text(
                    library(goal["functions"], goal["calls"], signals, rows[0]))
        stimulus(len(rows), False)
        root.mkdir()
        (root / "witness.vcd").write_text(wave)
        export(root, len(rows), False)
    except (OSError, KeyError, TypeError, ValueError, RecursionError) as exc:
        parser.error(str(exc))
    if not args.sim:
        print(f"Exported {args.label} through sample {goal['sample']}")
        return 0

    def verify(folder, undo):
        (folder / "design.sv").write_bytes(source)
        export(folder, len(rows), undo)
        hits = simulate(sim, folder, goal)
        check_wave((folder / "replay.vcd").read_text(), signals, rows, ["kf_tb", "dut"], clocks,
                   goal["unit"], goal["stopped"])
        if goal["kind"] == "cover":
            # Attempts that began at different samples can match together at the last one. The
            # shorter prefix below shows that none matched before.
            require(hits >= 1, "expected a cover hit")
            if len(rows) > 1:
                # Coverage is cumulative. Check the shorter prefix independently.
                prefix = folder / "prefix"
                prefix.mkdir()
                (prefix / "design.sv").write_bytes(source)
                export(prefix, len(rows) - 1, undo)
                require(simulate(sim, prefix, goal) == 0, "cover already hit on the prefix")
    try:
        try:
            verify(root, False)
        except ValueError:
            # An input that never changes can hold a selected clock at 1. This clock then has an
            # edge at time 0, which belongs to no sample.
            if not goal["stable"]:
                raise
            again = root / "without_time_0"
            again.mkdir()
            verify(again, True)
    except (OSError, KeyError, TypeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"replay not verified: {exc}", file=sys.stderr)
        if late := missing(goal["calls"], root):
            print("the simulator did not call " + ", ".join(late), file=sys.stderr)
        if goal.get("may_be_canceled"):
            print("the report says that an order of changes can cancel this check "
                  "(may_be_canceled)", file=sys.stderr)
        return 1
    print(f"Verified {len(rows)} samples and {args.label} at sample {goal['sample']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
