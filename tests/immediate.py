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
    directed(exe)
    for body in [
        "assert(x);", "begin : block assert(x); end", "p: assert #0 (x);",
        "p: assert final (x);", "p: assert (x) $display(x);",
        'p: assert(x) else $fatal(1, "error");', "p: assume(x) else $error(x);",
        'p: cover(x) $display("hit");', "p: assert($past(x));",
        "p: assert property (@(posedge clk) x);", "_assert_0: assert(x);",
        "if (1'b0) begin p: assert(x) $display(x); end",
    ]:
        test(exe, "module m(input logic clk, x); always @(posedge clk) begin " + body +
             " end other: cover property (@(posedge clk) x); endmodule", 2)
    for process in ("always_comb", "always @*", "initial", "always @(posedge clk or negedge clk)"):
        test(exe, f"module m(input logic clk, x); {process} begin p: assert(x); end "
             "other: cover property (@(posedge clk) x); endmodule", 2)
    test(exe, "module m(input logic clk, x); always @(posedge clk) begin a: assume(x); end "
         "endmodule", 2)
    print(f"{count} generated guarded checks, assumptions, witnesses and rejection cases passed")


if __name__ == "__main__":
    main()
