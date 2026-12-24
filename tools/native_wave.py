# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Export sampled evidence and check the digital VCD emitted by kirimasim."""
import re
from collections import namedtuple

# The clock port of the top module and the edge at which the design samples.
Clock = namedtuple("Clock", "name rising", defaults=("clk", True))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def witness_vcd(top, signals, rows, clock=Clock()):
    """Change data at the start of a cycle, five ns before its sampling edge."""
    edge = "posedge" if clock.rising else "negedge"
    before, after = ("0c", "1c") if clock.rising else ("1c", "0c")
    lines = [f"$comment Native two-state witness, sampled before {edge} $end",
             "$timescale 1 ns $end", f"$scope module {top} $end",
             f"$var wire 1 c {clock.name} $end"]
    codes = {}
    active = []
    for name in sorted(signals, key=lambda key: key.split(".")):
        meta = signals[name]
        *path, leaf = name.split(".")
        while active != path[:len(active)]:
            active.pop()
            lines.append("$upscope $end")
        for part in path[len(active):]:
            lines.append(f"$scope module {part} $end")
            active.append(part)
        code = codes[name] = f"s{len(codes)}"
        indices = f" [{meta['left']}:{meta['right']}]" if meta["width"] > 1 else ""
        lines.append(f"$var wire {meta['width']} {code} {leaf}{indices} $end")
    lines.extend(["$upscope $end"] * (len(active) + 1))
    lines += ["$enddefinitions $end", "#0", "$dumpvars", before]
    for t, row in enumerate(rows):
        if t:
            lines += [f"#{10*t}", before]
        for name, code in codes.items():
            value = row[name]
            lines.append(f"{value}{code}" if type(value) is int else f"b{value} {code}")
        if not t:
            lines.append("$end")
        lines += [f"#{10*t+5}", after]
    lines += [f"#{10*len(rows)}", before]
    return "\n".join(lines) + "\n"


def probes(signals):
    # Unpacked arrays are absent from the kirimasim DUT dump. The bench
    # connects each constant-index word to a dedicated observable wire.
    return {f"word_{i}": name for i, name in enumerate(signals) if name.endswith("]")}


def declarations(header, root, signals, clock):
    scale = re.search(r"\$timescale\s+1\s*(ns|ps|fs)\s+\$end", header)
    require(scale, "unsupported or missing timescale")
    units = {"ns": 1, "ps": 1000, "fs": 1000000}[scale[1]]
    scope, codes = [], {}
    aliases = probes(signals) if root == ["kf_tb", "dut"] else {}
    for line in header.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "$scope":
            require(len(fields) == 4, "invalid VCD scope")
            scope.append(fields[2])
        elif fields[0] == "$upscope":
            require(scope, "extra VCD upscope")
            scope.pop()
        elif fields[0] == "$var":
            require(len(fields) >= 6, "invalid VCD variable")
            if scope == ["kf_tb"] and fields[4] in aliases:
                name = aliases[fields[4]]
            elif scope[:len(root)] == root:
                name = ".".join([*scope[len(root):], fields[4]])
            else:
                continue
            if name != clock and name not in signals:
                continue
            width = 1 if name == clock else signals[name]["width"]
            require(name not in codes and int(fields[2]) == width, f"invalid VCD signal {name}")
            codes[name] = fields[3]
    require(not scope, "unterminated VCD scope")
    missing = (signals.keys() | {clock}) - codes.keys()
    require(not missing, f"missing VCD signals {sorted(missing)}")
    return units, codes


def check_wave(text, signals, rows, root, clock=Clock()):
    """Compare DUT ports and registers immediately before each sampling edge.

    No assumption about the order of NBA updates within the edge's timestamp.
    The first change of time saves a snapshot before applying any such updates.
    """
    header, sep, body = text.partition("$enddefinitions $end")
    require(sep, "incomplete VCD")
    units, codes = declarations(header, root, signals, clock.name)
    selected = set(codes.values())
    ticks = codes.pop(clock.name)
    active, idle = "10" if clock.rising else "01"
    values, before = {}, {}
    sample, now = 0, -1
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line in ("$dumpvars", "$end"):
            continue
        if line.startswith("#"):
            tick = int(line[1:])
            require(tick >= now, "VCD time went backwards")
            if tick != now:
                before = values.copy()
                now = tick
            continue
        match = re.fullmatch(r"(?:[bB]([01xXzZ]+)\s+|([01xXzZ]))(\S+)", line)
        require(match and now >= 0, f"unknown VCD record {line}")
        bits, code = match[1] or match[2], match[3]
        if code not in selected:
            continue
        if code == ticks:
            expected = (10 * sample + 5) * units
            if bits == active:
                require(before.get(ticks) == idle and now == expected and sample < len(rows),
                        f"unexpected sampling edge at tick {now}")
                for name, key in codes.items():
                    width = signals[name]["width"]
                    actual = before.get(key)
                    want = str(rows[sample][name])
                    require(actual and actual.zfill(width) == want,
                            f"sample {sample} {name} expected {want}, got {actual}")
                sample += 1
            else:
                require(bits == idle and now == 10 * sample * units,
                        f"unexpected clock value at tick {now}")
        values[code] = bits
    require(sample == len(rows), f"expected {len(rows)} edges, got {sample}")
