# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Compare loops, part-selects and guarded $past with circuits expanded by hand."""
import argparse
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from combinational import test
from random_diff import check

ROOT = Path(__file__).resolve().parents[1]


def select(name, base, width, up, ascending):
    """Spell a constant indexed part-select with explicit bounds."""
    low, high = (base, base + width - 1) if up else (base - width + 1, base)
    return f"{name}[{low}:{high}]" if ascending else f"{name}[{high}:{low}]"


def generated(exe, rng, sim):
    lanes, width = rng.randint(2, 4), rng.randint(1, 3)
    total = lanes * width
    ascending, up, clocked = (rng.random() < 0.5 for _ in range(3))
    bounds = f"[0:{total - 1}]" if ascending else f"[{total - 1}:0]"
    # Visit the lanes in a random direction, sometimes with a stride of two.
    step = rng.choice([1, 1, 2])
    start, compare, stop = rng.choice([(0, "<", lanes), (lanes - 1, ">=", 0)])
    sign = "+" if compare == "<" else "-"
    visited = list(range(start, stop, step) if sign == "+" else range(start, stop - 1, -step))
    base = "i * W" if up else "i * W + W - 1"
    op = "+:" if up else "-:"
    shift = rng.randrange(lanes)
    invert = rng.choice(["", "~"])
    guard = rng.choice(["en[i]", "i != 1 || en[0]", "en > i", "j == 0 || en[i]"])
    inner = rng.randint(1, 2)
    assign = "<=" if clocked else "="
    local = rng.random() < 0.5 and clocked
    head = (f"for (int i = {start}; i {compare} {stop}; i {sign}= {step})" if local else
            f"for (i = {start}; i {compare} {stop}; i = i {sign} {step})")

    def lane(i):
        return select("d", i * width + (0 if up else width - 1), width, up, ascending)

    def body(i, j, dest):
        test_ = guard.replace("en[i]", f"en[{i}]").replace("i != 1", str(int(i != 1)))
        test_ = test_.replace("en > i", f"en > {i}").replace("j == 0", str(int(j == 0)))
        return f"if ({test_}) {dest}"

    if clocked:
        target = f"q[{base} {op} W] <= {invert}d[((i + {shift}) % N) * W" \
                 + ("" if up else " + W - 1") + f" {op} W];"
        # A stride can skip lanes, so give each bit a driver.
        loop = f"always @(posedge clk) begin q <= q; {head} " \
               f"for (j = 0; j < {inner}; j = j + 1) if ({guard}) {target} end"
        expanded = ["always @(posedge clk) begin r <= r;"]
        for i in visited:
            for j in range(inner):
                dest = select("r", i * width + (0 if up else width - 1), width, up, ascending)
                expanded.append(body(i, j, f"{dest} <= {invert}{lane((i + shift) % lanes)};"))
        expanded.append("end")
        initial = f" = {{N{{{width}'d1}}}}"
    else:
        # A whole word accumulates, as in a priority search with blocking assignments.
        loop = f"always @* begin q = '0; {head} for (j = 0; j < {inner}; j = j + 1) " \
               f"if ({guard}) q = q + {{{{(N-1)*W{{1'b0}}}}, d[{base} {op} W]}}; end"
        expanded = ["always @* begin r = '0;"]
        for i in visited:
            for j in range(inner):
                pad = f"{(lanes - 1) * width}'d0"
                expanded.append(body(i, j, f"r = r + {{{pad}, {lane(i)}}};"))
        expanded.append("end")
        initial = ""
    source = f"""module m #(parameter N = {lanes}, W = {width}) (input logic clk,
    input logic {bounds} d, input logic [{lanes - 1}:0] en);
  integer {"j" if local else "i, j"};
  logic {bounds} q{initial}, r{initial};
  {loop}
  {" ".join(expanded)}
  same: assert property (@(posedge clk) q == r);
  moves: cover property (@(posedge clk) q != {{N{{{width}'d1}}}} && q != 0);
endmodule"""
    report = test(exe, source)
    check(all(name not in report["signals"] for name in ("i", "j")), report["signals"])
    # Change the last statement of the expansion. The comparison must notice.
    old, new = ("r = r +", "r = r -") if not clocked else ("<= ~", "<= ") if invert else ("<= ", "<= ~")
    head_, tail_ = expanded[-2].rsplit(old, 1)
    broken = source.replace(expanded[-2], head_ + new + tail_)
    if inner == 1:
        run(exe, broken, sim, "same", code=1)
    return clocked


def run(exe, source, sim=None, label=None, code=None, depth=3):
    """Check the design and replay the failure of one label if a simulator is given."""
    with tempfile.TemporaryDirectory() as tmp:
        sv, out = Path(tmp) / "design.sv", Path(tmp) / "run"
        sv.write_text(source)
        p = subprocess.run([exe, "--details", "m", str(depth), sv, out], capture_output=True,
                           text=True, timeout=60)
        check(p.returncode in ((0, 1, 4) if code is None else (code,)), (source, p))
        report = json.loads((out / "report.json").read_text())
        goal, = [item for item in report["properties"] if item["id"] == label]
        if sim and "trace" in goal:
            args = [arg for name, meta in report["signals"].items() if meta["kind"] == "state"
                    for arg in ("--deposit", name)]
            p = subprocess.run([sys.executable, "-B", ROOT / "tools/replay.py",
                                out / "report.json", label, Path(tmp) / "wave", "--sim", sim,
                                "--source", sv, *args], capture_output=True, text=True, timeout=60)
            check(p.returncode == 0, (source, p.stderr))
        return report


def sampled(exe, rng, sim):
    """A guard that is false at sample 0 must give the result of a |=> property."""
    init, step, offset = (rng.randrange(4) for _ in range(3))
    guard, setup = rng.choice([
        ("valid", "reg valid = 0; always @(posedge clk) valid <= 1;"),
        ("cycle != 0", "integer cycle = 0; always @(posedge clk) if (cycle < 9) cycle <= cycle + 1;"),
        ("on && !x[0] || on", "reg valid = 0; wire on = valid; always @(posedge clk) valid <= 1;"),
    ])
    past = rng.choice(["$past(q)", "$past(q ^ x)", "($stable(q) ? x : $past(x))"])
    when = rng.choice(["$past(x[0])", "!$past(q[1])", "x[0]", "$rose(x[1])"])
    source = f"""module m(input logic clk, input logic [1:0] x);
  logic [1:0] q = {init};
  {setup}
  always @(posedge clk) begin
    q <= q + x + {step};
    if ({guard}) begin
      if ({when})
        now: assert (q != {past} + {offset});
      else
        hit: cover (q == {past});
    end
  end
  now2: assert property (@(posedge clk) 1'b1 |=> !({when}) || q != {past} + {offset});
  hit2: cover property (@(posedge clk) 1'b1 ##1 !({when}) && q == {past});
endmodule"""
    report = run(exe, source, label="now")
    if sim:
        # kirimasim rejects negated sampled calls in a consequent, so replay the
        # immediate checks alone.
        run(exe, "".join(line for line in source.splitlines(True)
                         if not line.startswith(("  now2:", "  hit2:"))), sim, "now")
    p = {item["id"]: item for item in report["properties"]}
    for a, b in (("now", "now2"), ("hit", "hit2")):
        check((p[a]["status"], p[a].get("sample")) == (p[b]["status"], p[b].get("sample")),
              (source, p[a], p[b]))
        check(p[a].get("sample") != 0, p[a])
    return "trace" in p["now"]


def directed(exe):
    head = "module m(input logic clk, x, rst, input logic [1:0] a);"
    tail = " other: cover property (@(posedge clk) x); endmodule"

    def result(body, code=0):
        return test(exe, head + body + tail, code)

    # A loop without iterations, a loop over a parameterized count and a genvar in a bound.
    result("""integer i; logic [2:0] q; always @(posedge clk) begin q <= '1;
      for (i = 0; i < 0; i = i + 1) q[i] <= 0; end
      p: assert property (@(posedge clk) 1'b1 |=> q == 7);""")
    result("""for (genvar g = 1; g < 3; g++) begin : lane
        logic [2:0] q; always_ff @(posedge clk) begin q <= 0;
          for (int i = 0, k = 2; i < g; i++, k--) q[k] <= 1; end
        p: assert property (@(posedge clk) 1'b1 |=> q == (g == 1 ? 3'b100 : 3'b110));
      end""")
    # Constant operands of && and || remove the other operand, including its X bits.
    unknown = """logic q; integer i; always @(posedge clk) for (i = 0; i < LAST; i = i + 1)
        if (i < 2 || (^a) === 1'bx) q <= x;
      p: assert property (@(posedge clk) 1'b1 |=> q == $past(x));"""
    result(unknown.replace("LAST", "2"))
    result(unknown.replace("LAST", "3"), 2)
    # Folding the index would erase its X bits in an instance that evaluates it.
    child = """module child #(parameter M = 0) (input logic clk, d, output logic q);
      wire [1:0] e = {d, 1'b1};
      always @(posedge clk) if (M != 3 || e[1'bx === 1'bx]) q <= d; endmodule\n"""
    for modes, code in (((0, 1), 0), ((0, 3), 2), ((3, 0), 2)):
        body = "".join(f" wire q{i}; child #({mode}) u{i}(clk, x, q{i});"
                       for i, mode in enumerate(modes))
        test(exe, child + head + body + " p: assert property (@(posedge clk) 1'b1 |=> q0 == "
             "$past(x));" + tail, code)
    # Constants may use any operator. An initial value may be negative or replicated.
    result("""localparam N = 3; logic signed [3:0] q = -3; logic [5:0] r = {N{2'b10}};
      always @(posedge clk) begin q <= 7 / 2 - 2 * N; r <= 6'd1 << N; end
      p: assert property (@(posedge clk) 1'b1 |=> q == -3 && r == 8);
      s: cover property (@(posedge clk) q == -3 && r == 42);""")
    # A reset that writes the initial value again keeps the guard false at sample 0.
    guarded = """logic v = 0, q; always @(posedge clk or posedge rst) if (rst) v <= INIT; else v <= 1;
      always @(posedge clk) begin q <= x; if (v) p: assert (q == $past(x)); end"""
    result(guarded.replace("INIT", "0"))
    result(guarded.replace("INIT", "1"), 2)
    sampled_check = "always @(posedge clk) if (GUARD) p: assert ($past(x) || 1'b1);"
    for body in [
        "logic v = 1; always @(posedge clk) v <= 0; " + sampled_check.replace("GUARD", "v"),
        "logic v; always @(posedge clk) v <= 1; " + sampled_check.replace("GUARD", "v"),
        sampled_check.replace("GUARD", "x"),
        sampled_check.replace("GUARD", "$past(x)"),
        "logic v = 0; always @(posedge clk) v <= 1; " + sampled_check.replace("GUARD", "v || x"),
        "logic v = 0, q; always @(posedge clk) begin v <= 1; if (v && $past(x)) q <= x; end",
        "logic v = 0, q; always @(posedge clk) begin v <= 1; if (v) q <= $past(x); end",
        """logic v = 0; always @(posedge clk or posedge rst) if (rst) v <= 0; else begin
           v <= 1; if (v) p: assert ($past(x) || 1'b1); end""",
        "logic [1:0] q; integer i; always @(posedge clk) for (i = 0; i < a; i = i + 1) q[i] <= x;",
        "logic [1:0] q; integer i; always @(posedge clk) for (i = a; i < 2; i = i + 1) q[i] <= x;",
        "logic [1:0] q; integer i; always @(posedge clk) for (i = 0; i < 2; i = i + a) q[i] <= x;",
        "logic [1:0] q; integer i; always @(posedge clk) for (i = 0; i < 2; i = i) q[i] <= x;",
        "logic [1:0] q; integer i; always @(posedge clk) for (i = 0; i < 3; i = i + 1) q[i] <= x;",
        "logic [1:0] q; integer i; always @(posedge clk) for (i = 0; i < 2; i = i + 1) "
        "for (i = 0; i < 2; i = i + 1) q[i] <= x;",
        "logic [1:0] q; integer i; always @(posedge clk) begin for (i = 0; i < 2; i = i + 1) "
        "q[i] <= x; if (i == 2) q[0] <= 1; end",
        "logic [1:0] q; integer i = 0; always @(posedge clk) for (i = 0; i < 2; i = i + 1) q[i] <= x;",
        "logic [1:0] q; integer i; always @(posedge clk) begin i <= 0; "
        "for (i = 0; i < 2; i = i + 1) q[i] <= x; end",
        "logic q; integer i; always @* begin q = 0; for (i = 0; i < 2; i = i + 1) begin "
        "q = q ^ x; i = i; end end",
        "logic q; integer i; always @* begin q = 0; for (i = 0; i < 2; i = i + 1) q = x; i = 1; end",
        "logic q; integer i; always @* for (i = 0; i < 0; i = i + 1) q = x;",
        "logic [1:0] q; always @(posedge clk) for (int i = 0; i < 2; i++) begin "
        "if (i == 1) break; q[i] <= x; end",
        "always @(posedge clk) for (int i = 0; i < 2; i++) begin p: assert (x || i == 0); end",
        "logic [3:0] q; always @(posedge clk) q <= {2'd0, a[x +: 2]};",
        "logic [1:0] q; always @(posedge clk) q <= a[1 +: 2];",
        "logic [1:0] q; always @(posedge clk) q <= a % a;",
        "localparam P = 1 || 1'bx; logic q; always @(posedge clk) q <= P;",
        "logic q; always @(posedge clk) if (x || 1'bx) q <= x;",
        "logic q; always @(posedge clk) if (1'b0 || 1'bx) q <= x;",
        "logic q; always @(posedge clk) if (1'bx || 1'b1) q <= x;",
        "logic [1:0] q = 1 / 0; always @(posedge clk) q <= a;",
        "logic q = x; always @(posedge clk) q <= x;",
    ]:
        result(body, 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("native", type=Path)
    parser.add_argument("--count", type=int, default=40)
    parser.add_argument("--seed", type=int, default=1224)
    parser.add_argument("--sim", type=Path, help="kirimasim executable to replay failures")
    args = parser.parse_args()
    exe = args.native.resolve()
    directed(exe)
    rng = random.Random(args.seed)
    clocked = sum(generated(exe, rng, args.sim) for _ in range(args.count))
    failed = sum(sampled(exe, rng, args.sim) for _ in range(args.count))
    print(json.dumps(dict(loops=args.count, clocked=clocked, sampled=args.count, failed=failed)))


if __name__ == "__main__":
    main()
