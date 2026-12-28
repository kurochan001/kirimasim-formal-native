# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Export sampled evidence and check the digital VCD emitted by kirimasim."""
import re
from collections import namedtuple

# An edge of a clock at which the design samples. The clock is a port of the top module, or one
# bit of a port, counted from the right. The name is that in the trace. A design that uses both
# edges has two of these. "high" tells its level if some samples have none of its edges.
Clock = namedtuple("Clock", "name rising port width bit high",
                   defaults=("clk", True, None, 1, 0, False))

# A design without a clock has none of these. Its testbench then marks each sample with an edge of a
# variable of its own.
MARK, MARK_NAME = "sample_now", "!sample"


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


def is_same(one, two):
    """Whether two edges are those of one clock."""
    return (one.port or one.name, one.bit) == (two.port or two.name, two.bit)


def has_both(clock, clocks):
    """Whether the design also samples at the other edge, so that the level stays until then."""
    return any(is_same(clock, one) and one.rising != clock.rising for one in clocks)


def edges_at(clocks, row):
    """The clocks with an edge at a sample. Only a report about several clocks names them."""
    return [clock for clock in clocks if len(clocks) == 1 or row[clock.name]]


class Levels:
    """The values of the ports with clocks. A clock with one edge is idle between its edges."""

    def __init__(self, clocks, rows):
        self.clocks, self.ports = clocks, ports_of(clocks)
        self.bits = {name: ["0"] * port[0].width for name, port in self.ports.items()}
        # The first edge of a clock tells its level at the start.
        for one in clocks:
            first = next((two for row in rows for two in edges_at(clocks, row)
                          if is_same(one, two)), None)
            self.put(one, not first.rising if first else
                     one.high if has_both(one, clocks) else not one.rising)

    def put(self, clock, level):
        self.bits[clock.port or clock.name][-1 - clock.bit] = str(int(level))

    def value(self, port):
        return "".join(self.bits[port])

    def start(self, row):
        """Let the clocks of a sample have their edges. Return the ports that change."""
        return self.change([(one, one.rising) for one in edges_at(self.clocks, row)])

    def end(self, row):
        """Return to the idle levels, which a clock with both edges does not have."""
        return self.change([(one, not one.rising) for one in edges_at(self.clocks, row)
                            if not has_both(one, self.clocks)])

    def change(self, levels):
        for one, level in levels:
            self.put(one, level)
        changed = {one.port or one.name for one, _ in levels}
        return [name for name in self.ports if name in changed]


def witness_vcd(top, signals, rows, clock=Clock()):
    """Change data at the start of a cycle, five ns before its sampling edge."""
    clocks = clocks_in(clock)
    edge = " or ".join(dict.fromkeys("posedge" if one.rising else "negedge" for one in clocks))
    ports = ports_of(clocks)
    keys = {name: f"c{i or ''}" for i, name in enumerate(ports)}

    levels = Levels(clocks, rows)

    def values(names):
        for name in names:
            value = levels.value(name)
            yield f"{value}{keys[name]}" if len(value) == 1 else f"b{value} {keys[name]}"

    lines = [f"$comment Native two-state witness{', sampled before ' * bool(edge)}{edge} $end",
             "$timescale 1 ns $end", f"$scope module {top} $end"]
    names = {one.name for one in clocks}
    signals = {name: meta for name, meta in signals.items() if name not in names}
    codes = {}
    active = []
    everything = signals | {name: {"width": bits[0].width, "left": bits[0].width - 1, "right": 0}
                            for name, bits in ports.items()}
    # The clocks come first, unless they belong to an interface.
    for name in sorted(everything, key=lambda key: (key not in keys or "." in key,
                                                    key.split("."))):
        meta = everything[name]
        *path, leaf = name.split(".")
        while active != path[:len(active)]:
            active.pop()
            lines.append("$upscope $end")
        for part in path[len(active):]:
            lines.append(f"$scope module {part} $end")
            active.append(part)
        code = keys.get(name) or codes.setdefault(name, f"s{len(codes)}")
        indices = f" [{meta['left']}:{meta['right']}]" if meta["width"] > 1 else ""
        lines.append(f"$var wire {meta['width']} {code} {leaf}{indices} $end")
    lines.extend(["$upscope $end"] * (len(active) + 1))
    lines += ["$enddefinitions $end", "#0", "$dumpvars", *values(ports)]
    for t, row in enumerate(rows):
        if t:
            lines += [f"#{10*t}", *values(levels.end(rows[t - 1]))]
        for name, code in codes.items():
            value = row[name]
            lines.append(f"{value}{code}" if len(str(value)) == 1 else f"b{value} {code}")
        if not t:
            lines.append("$end")
        lines += [f"#{10*t+5}", *values(levels.start(row))]
    lines += [f"#{10*len(rows)}", *values(levels.end(rows[-1]))]
    return "\n".join(lines) + "\n"


def probes(signals):
    # Unpacked arrays are absent from the kirimasim DUT dump. The bench
    # connects each constant-index word to a dedicated observable wire. A free
    # signal or a register can also be some bits of a vector or a member of a structure.
    return {f"word_{i}": name for i, (name, meta) in enumerate(signals.items())
            if name.endswith("]") and meta["kind"] != "clock" or meta["kind"] == "free"
            or "part_of" in meta}


def full(bits, width):
    """All digits of a value. A VCD can leave out equal ones on the left, except for a 1."""
    return bits.rjust(width, bits[0] if bits[0] in "xXzZ" else "0")


def declarations(header, root, signals, clocks):
    scale = re.search(r"\$timescale\s+1\s*(ns|ps|fs)\s+\$end", header)
    require(scale, "unsupported or missing timescale")
    units = {"ns": 1, "ps": 1000, "fs": 1000000}[scale[1]]
    scope, codes = [], {}
    aliases = probes(signals) | {MARK: MARK_NAME} if root == ["kf_tb", "dut"] else {}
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
                if name in aliases.values():
                    continue
            elif root == ["kf_tb", "dut"] and len(scope) > 1 and scope[1].startswith("port_"):
                name = ".".join([scope[1].removeprefix("port_"), *scope[2:], fields[4]])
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


def check_wave(text, signals, rows, root, clock=Clock(), unit=1, stopped=False):
    """Compare DUT ports and registers immediately before each sampling edge.

    No assumption about the order of NBA updates within the edge's timestamp.
    The first change of time saves a snapshot before applying any such updates. A simulation that
    has "stopped" ends before the last edge.
    """
    header, sep, body = text.partition("$enddefinitions $end")
    require(sep, "incomplete VCD")
    clocks = clocks_in(clock) or [Clock(MARK_NAME)]
    ports = ports_of(clocks)
    units, codes = declarations(header, root, signals, ports)
    units *= unit
    selected = set(codes.values())
    ticks = {codes.pop(name): port for name, port in ports.items()}
    both = {one: has_both(one, clocks) for one in clocks}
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
            if both[one] and (present is None or digit != str(int(one.rising))):
                # The first value, or an edge of the other entry of this clock.
                require(digit in ("0", "1"), f"unexpected clock value at tick {now}")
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
                    # The design has a value of its own where the testbench drives z.
                    require(actual and len(full(actual, width)) == width and all(
                        digit in (other, "z") for digit, other in zip(want, full(actual, width))),
                            f"sample {sample} {name} expected {want}, got {actual}")
            else:
                require(digit in ("0", "1") and now == 10 * sample * units,
                        f"unexpected clock value at tick {now}")
        values[code] = bits
    finish()
    wanted = len(rows) - stopped
    require(sample == wanted, f"expected {wanted} edges, got {sample}")
