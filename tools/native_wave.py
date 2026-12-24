# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Export sampled evidence and check the digital VCD emitted by kirimasim."""
import re
from collections import namedtuple

# A clock of the top module and the edge at which the design samples. It is a port, or one bit
# of a port, counted from the right.
Clock = namedtuple("Clock", "name rising port width bit", defaults=("clk", True, None, 1, 0))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def clocks_in(clock):
    """One clock, or a list of several."""
    return [clock] if isinstance(clock, Clock) else list(clock)


def ports_of(clocks):
    """The clocks of each port, by its name."""
    ports = {}
    for one in clocks:
        ports.setdefault(one.port or one.name, []).append(one)
    return ports


def levels_of(clocks, active=()):
    """The value of a port. The active clocks have the level after their edge."""
    bits = ["0"] * clocks[0].width
    for one in clocks:
        bits[-1 - one.bit] = str(int(one.rising == (one in active)))
    return "".join(bits)


def edges_at(clocks, row):
    """The clocks with an edge at a sample. Only a report about several clocks names them."""
    return [clock for clock in clocks if len(clocks) == 1 or row[clock.name]]


def witness_vcd(top, signals, rows, clock=Clock()):
    """Change data at the start of a cycle, five ns before its sampling edge."""
    clocks = clocks_in(clock)
    edge = " or ".join(dict.fromkeys("posedge" if one.rising else "negedge" for one in clocks))
    ports = ports_of(clocks)
    keys = {name: f"c{i or ''}" for i, name in enumerate(ports)}

    def levels(ones, active):
        for name, port in ports.items():
            if any(one in ones for one in port):
                value = levels_of(port, ones if active else ())
                yield f"{value}{keys[name]}" if len(value) == 1 else f"b{value} {keys[name]}"

    lines = [f"$comment Native two-state witness, sampled before {edge} $end",
             "$timescale 1 ns $end", f"$scope module {top} $end",
             *(f"$var wire {ports[name][0].width} {key} {name}"
               f"{f' [{ports[name][0].width - 1}:0]' if ports[name][0].width > 1 else ''} $end"
               for name, key in keys.items())]
    names = {one.name for one in clocks}
    signals = {name: meta for name, meta in signals.items() if name not in names}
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
    return {f"word_{i}": name for i, (name, meta) in enumerate(signals.items())
            if name.endswith("]") and meta["kind"] != "clock"}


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
            width = clocks[name][0].width if name in clocks else signals[name]["width"]
            require(name not in codes and int(fields[2]) == width, f"invalid VCD signal {name}")
            codes[name] = fields[3]
    require(not scope, "unterminated VCD scope")
    names = {one.name for port in clocks.values() for one in port}
    missing = (signals.keys() - names | clocks.keys()) - codes.keys()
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
    ports = ports_of(clocks)
    units, codes = declarations(header, root, signals, ports)
    selected = set(codes.values())
    ticks = {codes.pop(name): port for name, port in ports.items()}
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
        for one in ticks.get(code, ()):
            digit, earlier, present = (value and value.zfill(one.width)[-1 - one.bit] for value in
                                       (bits, before.get(code), values.get(code)))
            # Another bit of the port has changed.
            if digit == present and one.width > 1:
                continue
            if digit == str(int(one.rising)):
                idle = str(int(not one.rising))
                require(earlier == idle and now == (10 * sample + 5) * units
                        and sample < len(rows) and one not in active,
                        f"unexpected sampling edge at tick {now}")
                active.append(one)
                for name, key in codes.items() if len(active) == 1 else ():
                    width = signals[name]["width"]
                    actual = before.get(key)
                    want = str(rows[sample][name])
                    require(actual and actual.zfill(width) == want,
                            f"sample {sample} {name} expected {want}, got {actual}")
            else:
                require(digit in ("0", "1") and now == 10 * sample * units,
                        f"unexpected clock value at tick {now}")
        values[code] = bits
    finish()
    require(sample == len(rows), f"expected {len(rows)} edges, got {sample}")
