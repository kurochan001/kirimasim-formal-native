# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Export sampled evidence and check the digital VCD emitted by kirimasim."""
import re
from collections import namedtuple

# The clock port of the top module and the edge at which the design samples.
Clock = namedtuple("Clock", "name rising", defaults=("clk", True))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def clocks_in(clock):
    """One clock, or a list of several."""
    return [clock] if isinstance(clock, Clock) else list(clock)


def edges_at(clocks, row):
    """The clocks with an edge at a sample. Only a report about several clocks names them."""
    return [clock for clock in clocks if len(clocks) == 1 or row[clock.name]]


def witness_vcd(top, signals, rows, clock=Clock()):
    """Change data at the start of a cycle, five ns before its sampling edge."""
    clocks = clocks_in(clock)
    edge = " or ".join(dict.fromkeys("posedge" if one.rising else "negedge" for one in clocks))
    keys = {one.name: f"c{i or ''}" for i, one in enumerate(clocks)}

    def levels(ones, active):
        return [f"{int(one.rising == active)}{keys[one.name]}" for one in ones]

    lines = [f"$comment Native two-state witness, sampled before {edge} $end",
             "$timescale 1 ns $end", f"$scope module {top} $end",
             *(f"$var wire 1 {key} {name} $end" for name, key in keys.items())]
    signals = {name: meta for name, meta in signals.items() if name not in keys}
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
    lines += ["$enddefinitions $end", "#0", "$dumpvars", *levels(clocks, False)]
    for t, row in enumerate(rows):
        if t:
            lines += [f"#{10*t}", *levels(edges_at(clocks, rows[t - 1]), False)]
        for name, code in codes.items():
            value = row[name]
            lines.append(f"{value}{code}" if type(value) is int else f"b{value} {code}")
        if not t:
            lines.append("$end")
        lines += [f"#{10*t+5}", *levels(edges_at(clocks, row), True)]
    lines += [f"#{10*len(rows)}", *levels(edges_at(clocks, rows[-1]), False)]
    return "\n".join(lines) + "\n"


def probes(signals):
    # Unpacked arrays are absent from the kirimasim DUT dump. The bench
    # connects each constant-index word to a dedicated observable wire.
    return {f"word_{i}": name for i, name in enumerate(signals) if name.endswith("]")}


def declarations(header, root, signals, clocks):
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
            if name not in clocks and name not in signals:
                continue
            width = 1 if name in clocks else signals[name]["width"]
            require(name not in codes and int(fields[2]) == width, f"invalid VCD signal {name}")
            codes[name] = fields[3]
    require(not scope, "unterminated VCD scope")
    missing = (signals.keys() | clocks) - codes.keys()
    require(not missing, f"missing VCD signals {sorted(missing)}")
    return units, codes


def check_wave(text, signals, rows, root, clock=Clock()):
    """Compare DUT ports and registers immediately before each sampling edge.

    No assumption about the order of NBA updates within the edge's timestamp.
    The first change of time saves a snapshot before applying any such updates.
    """
    header, sep, body = text.partition("$enddefinitions $end")
    require(sep, "incomplete VCD")
    clocks = clocks_in(clock)
    units, codes = declarations(header, root, signals, {one.name for one in clocks})
    selected = set(codes.values())
    ticks = {codes.pop(one.name): one for one in clocks}
    values, before = {}, {}
    sample, now = 0, -1
    # The clocks that had an edge at the present time.
    active = []

    def finish():
        nonlocal sample
        if active:
            wanted = {one.name for one in edges_at(clocks, rows[sample])}
            require({one.name for one in active} == wanted,
                    f"expected edges of {sorted(wanted)} at sample {sample}")
            sample += 1
            active.clear()

    for raw in body.splitlines():
        line = raw.strip()
        if not line or line in ("$dumpvars", "$end"):
            continue
        if line.startswith("#"):
            tick = int(line[1:])
            require(tick >= now, "VCD time went backwards")
            if tick != now:
                finish()
                before = values.copy()
                now = tick
            continue
        match = re.fullmatch(r"(?:[bB]([01xXzZ]+)\s+|([01xXzZ]))(\S+)", line)
        require(match and now >= 0, f"unknown VCD record {line}")
        bits, code = match[1] or match[2], match[3]
        if code not in selected:
            continue
        if code in ticks:
            expected = (10 * sample + 5) * units
            if bits == str(int(ticks[code].rising)):
                idle = str(int(not ticks[code].rising))
                require(before.get(code) == idle and now == expected and sample < len(rows)
                        and ticks[code] not in active, f"unexpected sampling edge at tick {now}")
                active.append(ticks[code])
                for name, key in codes.items() if len(active) == 1 else ():
                    width = signals[name]["width"]
                    actual = before.get(key)
                    want = str(rows[sample][name])
                    require(actual and actual.zfill(width) == want,
                            f"sample {sample} {name} expected {want}, got {actual}")
            else:
                require(bits in ("0", "1") and now == 10 * sample * units,
                        f"unexpected clock value at tick {now}")
        values[code] = bits
    finish()
    require(sample == len(rows), f"expected {len(rows)} edges, got {sample}")
