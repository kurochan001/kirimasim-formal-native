# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""Check that a rejection names the place in the source that causes it.

The comment /*^*/ stands right before the expected place. It is part of the design that
the checker reads.
"""
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from random_diff import check

MARK = "/*^*/"
HEAD = "module m(input logic clk, input logic a, b, input logic [1:0] x);\n"
CANDIDATE = ("--induct", "p", "m", "m.sv", "out")
TAIL = "\n  p: assert property (@(posedge clk) a == a);\nendmodule\n"


def place(text):
    check(text.count(MARK) == 1, text)
    before = text[:text.index(MARK) + len(MARK)]
    return before.count("\n") + 1, len(before) - before.rfind("\n")


def rejection(exe, files, *args, main="m.sv"):
    with tempfile.TemporaryDirectory() as tmp:
        for name, text in files.items():
            (Path(tmp) / name).write_text(text)
        r = subprocess.run([exe, *(args or ("m", "3", main, "out"))], cwd=tmp,
                           capture_output=True, text=True, timeout=20)
        check(r.returncode == 2 and not r.stdout and not (Path(tmp) / "out").exists(), (files, r))
        return r.stderr


def design(exe, body, message, *args, tail=TAIL):
    text = HEAD + body + tail
    line, column = place(text)
    # Other tools expect exactly one line that starts with these words.
    got = rejection(exe, {"m.sv": text}, *args)
    found = re.fullmatch(re.escape(f"invalid or unsupported: {message}") +
                         r"(?:, (in|needed by) property (\w+))?" +
                         re.escape(f" (m.sv:{line}:{column})\n"), got)
    check(found, (text, message, got))
    # The property that has the place in its text, or any if only a signal in it is the problem.
    properties = {p[1]: p.span() for p in re.finditer(
        r"(?:/\*\^\*/)?\b(\w+)\s*:\s*(?:assert|assume|cover)\b[^;]*;", text)}
    around = [name for name, (start, end) in properties.items() if start <= text.index(MARK) < end]
    check(found[2] is None or found[2] in properties, (text, got))
    # --skip cannot leave out a check in an initial or final block, so its label would not help.
    if around and "  initial" not in text and "  final" not in text:
        check([found[2]] == around and found[1] == "in", (text, around, got))


def main():
    exe = Path(sys.argv[1]).resolve()
    vector = "  logic [3:0] q;\n"
    for body, message, *mode in (
            # While an expression or a statement is read, the smallest part counts.
            ("  wire w = a & (b\n    ^ (/*^*/x ** x) != 0);",
             "expected a power of a constant such as 2 or with a constant exponent"),
            # What a register can hold is known only once everything has been read.
            (vector + "  wire w = a & (b\n    ^ (/*^*/q[1:0] === x) != 0);\n  always_ff @(posedge "
             "clk) q <= {q[1:0], x};\n  c: cover property (@(posedge clk) w);",
             "the result of === depends on an X: q has no first value", *CANDIDATE),
            ("  wire [1:0] w = x / (/*^*/x + x);", "expected a constant divisor other than 0"),
            ("  wire w = /*^*/$countbits(x, 1'b1);", "unsupported call of $countbits"),
            ("  wire w = a\n    && /*^*/$rose(b);",
             "sampled functions are only supported in assertions"),
            (vector + "  always_comb begin\n    q = 0;\n    for (int i = 0; i < 2; i++)\n"
             "      if (a) /*^*/q[i + 3 +: 2] = x;\n  end", "selection outside declared range"),
            (vector + "  assign {/*^*/q[3:1], q[1:0]} = 5'd0;",
             "a concatenation may assign one bit twice: q"),
            (vector + "  always_comb begin\n    q = 0;\n    {q[0], /*^*/q[q[1:0]]} = x;\n  end",
             "a concatenation cannot assign what an index in it reads"),
            (vector + "  always_comb begin\n    q[3:1] = 0;\n    q[0] = ^/*^*/q;\n  end",
             "read before blocking assignment: q"),
            (vector + "  always_ff @(posedge clk) begin\n    q <= 0;\n    /*^*/q += 1;\n  end",
             "expected nonblocking assignment"),
            ("  logic q;\n  always_ff @(/*^*/posedge clk iff a) q <= a;",
             "only @(posedge clk) is supported"),
            ("  logic q;\n  always_ff @(posedge clk)\n    casez (x)\n      /*^*/2'b1x: q <= a;\n"
             "    endcase", "X bits in an item of casez"),
            ("  logic q;\n  always_ff @(posedge clk) q <= /*^*/1'bz;", "X/Z bits in a constant"),
            ("  logic q;\n  always_ff @(posedge clk)\n    case (x)\n      /*^*/2'b1x: q <= a;\n"
             "    endcase", "X/Z bits in an item of case"),
            ("  function logic f(logic v);\n    return v ? 1'b1 : 1'bx;\n  endfunction\n"
             "  localparam bit P = /*^*/f(1'b0);", "a constant cannot call a function with an X/Z "
             "literal: f"),
            ("  localparam logic [1:0] P = 1 ? 2'b01 : 2'b /*^*/0z;", "explicit X/Z literal"),
            ("  localparam logic [1:0] P = 2'b0z;\n  wire [1:0] y = x & /*^*/P;",
             "X/Z bits in a constant"),
            ("  localparam logic [1:0] /*^*/P = 2'(1) / 2'(0);",
             "expected a known integral parameter"),
            ("  p1: assert property (@(posedge clk) a ##1 b |-> /*^*/a [->2]);",
             "no number of samples can break this property, so it needs an upper bound"),
            ("  p1: assert property (@(posedge clk)\n    b and (a or /*^*/(a s_until b)));",
             "only a path without an end can break this property, so it needs an upper bound"),
            ("  p1: assert property (@(posedge clk) a |->\n"
             "    /*^*/(a[*1:2] ##1 b[*1:120]) or always b);",
             "a sequence without an upper bound needs more than 256 states"),
            ("  p1: assert property (@(posedge clk) a |->\n    x[0] until_with /*^*/(a |=> b));",
             "expected a condition after until"),
            ("  logic [2:0] v;\n  assign v = {x, a};\n"
             "  p1: cover property (@(posedge clk) a ##1 /*^*/v[x][->1]);",
             "a repetition [->n] or [=n] cannot read with an index that may lie outside the "
             "declared range, or an X literal, or a value that a latch holds, or a net that can "
             "be Z, or a result of a C function"),
            ("  logic r = 0;\n  always_ff @(posedge clk) r <= !r;\n"
             "  p1: assume property (@(posedge clk) disable iff (/*^*/r && a) b |=> b);",
             "disable iff across samples requires an OR of terms that each follow one input or "
             "one register assigned at most once per edge"),
            ("  logic q;\n  always_ff @(posedge /*^*/x[a]) q <= a;", "expected a signal"),
            ("  p1: assert property (@(/*^*/posedge clk iff a) a);",
             "only @(posedge clk) is supported"),
            ("  p1: assert property (@(posedge clk) a)\n    /*^*/$finish;",
             "the action of a property can only print messages"),
            ("  initial begin\n    /*^*/c: assert (0);\n  end",
             "a check in an initial block fails"),
            (vector + "  assign q[3:1] = 0;\n  assign (strong0, weak1) /*^*/q[0] = a;",
             "expected a continuous assignment without strength"),
            (vector + "  assign q[3:1] = 0;\n  assign /*^*/q[4] = a;",
             "selection outside declared range"),
            (vector + "  always_comb begin\n    q = 0;\n    for (int i = /*^*/x; i < 4; i++) "
             "q[i] = a;\n  end", "expected a constant loop start"),
            (vector + "  always_comb begin\n    q = 0;\n    /*^*/for (int i = 0; i != x + 8; i++) "
             "q[i & 3] = a;\n  end", "loops need more than 65536 iterations"),
            (vector + "  always_comb begin\n    q = 0;\n    if (a)\n      /*^*/q[0] <= b;\n  end",
             "expected one kind of assignment to q"),
            (vector + "  logic r;\n  always_comb begin\n    q <= a;\n    r = /*^*/q[1];\n  end",
             "expected blocking assignments in a block that reads its own result: q"),
            (vector + "  always_comb begin\n    q = 0;\n    casez (x)\n      /*^*/2'bx0: q = 1;\n"
             "      default: q = 2;\n    endcase\n  end", "X bits in an item of casez"),
            ("  logic r = 0;\n  always_ff @(posedge clk) begin\n    r <= a;\n"
             "    if (!r) /*^*/i: assert ($past(a) == a);\n  end",
             "sampled functions require a guard that is false at sample 0"),
            # Asynchronous resets.
            ("  logic q;\n  always_ff @/*^*/(posedge clk or posedge a or posedge b) q <= 0;",
             "expected a clock and one asynchronous reset"),
            ("  logic q;\n  always_ff @(posedge clk or /*^*/posedge (a ^ x[0]))\n"
             "    if (a ^ x[0]) q <= 0; else q <= 1;",
             "asynchronous reset must combine bits of inputs and registers "
             "with and, or, not and ?:"),
            ("  logic q;\n  always_ff @(posedge clk or posedge a) begin\n    /*^*/q <= b;\n  end",
             "expected one if statement on the asynchronous reset"),
            ("  logic q, r;\n  always_ff @(posedge clk or posedge a)\n    if (a) begin\n"
             "      q <= 0;\n      /*^*/r <= b;\n    end else begin q <= b; r <= q; end",
             "asynchronous reset values must be constant"),
            ("  logic q;\n  always_ff @(posedge clk or posedge a)\n    if (a) begin\n"
             "      q <= 0;\n      /*^*/i: assert (b);\n    end else q <= b;",
             "assertions in an asynchronous reset branch are not supported"),
            ("  logic r = 1, /*^*/q = 1;\n  always_ff @(posedge clk) r <= a;\n"
             "  always_ff @(posedge clk or posedge r) if (r) q <= 0; else q <= b;",
             "an asynchronous reset that starts active requires equal initial and reset values "
             "of q"),
            # A declaration or another member of the module.
            ("  struct { logic x; } /*^*/q;", "expected a packed type"),
            ("  final begin\n    /*^*/c: assert (a);\n  end", "unsupported check in a final block"),
            ("  always_comb\n    if (a) /*^*/$finish;",
             "unsupported call of $finish outside a clocked process"),
            ("  logic q;\n  always @(posedge clk or posedge a)\n    if (a) begin\n      q <= 0;\n"
             "      /*^*/$finish;\n    end else q <= b;",
             "unsupported call of $finish in an asynchronous reset branch"),
            # Initial blocks and named properties. The place is inside the declaration.
            ("  logic q;\n  initial begin\n    /*^*/#1 q = 0;\n  end\n"
             "  always @(posedge clk) q <= a;", "unsupported statement in an initial block"),
            ("  logic q;\n  initial /*^*/q = 0;\n  always_ff @(posedge clk) q <= a;",
             "an always_ff block must be the only one that assigns q; use an initializer"),
            ("  sequence s(v);\n    v ##1 $past(/*^*/a ** b);\n  endsequence\n"
             "  c: cover property (@(posedge clk) s(b));", "expected a power of a constant such as 2 or with a constant exponent"),
            ("  default clocking cb @(posedge clk);\n    input a;\n  endclocking\n"
             "  p1: assert property (/*^*/cb.a);",
             "expected a signal in the top module or its instances: a"),
            ("  int /*^*/i;\n" + vector + "  always_comb begin\n    q = 0;\n"
             "    for (i = 0; i < 4; i++) q[i] = a;\n  end\n"
             "  always_ff @(posedge clk) i <= 0;", "assignment to a loop variable: i"),
            ("  int /*^*/i;\n" + vector + "  always_comb begin\n    q = 0;\n"
             "    for (i = 0; i < 4; i++) q[i] = a;\n  end\n"
             "  wire w = i == 4;", "loop variable read outside: i"),
            # Problems that only show after everything has been read.
            ("  wire /*^*/w;\n  wire v = w;\n  c: cover property (@(posedge clk) v);",
             "undriven signal: w"),
            ("  logic [1:0] /*^*/q;\n  always_ff @(posedge clk) q[1] <= a;",
             "undriven state bit: q"),
            ("  logic [1:0] /*^*/q [0:1];\n  always_ff @(posedge clk) q[1] <= x;\n"
             "  wire w = q[0][1];\n  c: cover property (@(posedge clk) w);",
             "undriven signal: q[0]"),
            ("  logic [1:0] q;\n  assign q[1] = a;\n"
             "  always @(posedge clk) begin q[0] <= a; /*^*/q[1] <= a; end",
             "combinational and clocked logic assign the same bits of q"),
            ("  logic [1:0] /*^*/q;\n  assign q[1] = a;\n  wire w = q[0];\n"
             "  c: cover property (@(posedge clk) w);", "undriven signal: q[0]"),
            ("  logic [1:0] q;\n  assign q = x;\n  assign /*^*/q[0] = a;",
             "multiple combinational drivers for q"),
            ("  logic q;\n  always_ff @(posedge clk) q <= a;\n"
             "  always_ff @(posedge clk)\n    if (b) /*^*/q <= b;", "multiple drivers for q"),
            ("  logic q;\n  always_comb if (!clk) /*^*/if (a) q = b;",
             "incomplete combinational assignment to q"),
            ("  wire v = a;\n  wire /*^*/w = !w;", "combinational cycle through w"),
            # Functions and variables of a block. The place is inside, not at the call.
            ("  function logic f(input logic v);\n    return v ^ /*^*/b;\n  endfunction\n"
             "  wire w = f(a);",
             "a function may use only its arguments and its own variables: b"),
            ("  function logic /*^*/f(input logic v);\n    if (v) return 1;\n  endfunction\n"
             "  wire w = f(a);", "a path of the function gives no value: f"),
            ("  logic q;\n  always_ff @(posedge clk) begin\n    logic t;\n    if (a) t = b;\n"
             "    q <= /*^*/t;\n  end", "read before blocking assignment: t"),
            ("  logic q;\n  always_ff @(posedge clk) begin\n    static logic /*^*/t = 0;\n"
             "    q <= t;\n  end", "expected an automatic variable with an initializer"),
            ("  wire [2:0] c;\n  assign c[0] = a;\n  assign /*^*/c[1] = c[2];\n"
             "  assign c[2] = c[1] ^ c[0];", "combinational cycle through c[1]"),
            # The reader handles the address of this memory before it knows of the cycle.
            ("  logic [1:0] mem [0:2];\n  wire [1:0] /*^*/i, j, q;\n  assign i = j;\n"
             "  assign j = i;\n  assign q = mem[i];\n  always_ff @(posedge clk) begin\n"
             "    mem[0] <= q; mem[1] <= q; mem[2] <= q;\n  end",
             "combinational cycle through i[0]"),
            ("  logic /*^*/r, q;\n  wire reset = r;\n  always_ff @(posedge clk) begin r <= a; "
             "r <= b; end\n  always_ff @(posedge clk or posedge reset) if (reset) q <= 0; "
             "else q <= a;",
             "two assignments at one edge could pulse the asynchronous reset from r"),
            ("  logic /*^*/r;\n  always_ff @(posedge clk or posedge r) if (r) r <= 0; "
             "else r <= a;",
             "an asynchronous reset cannot depend on a register that it resets")):
        design(exe, body, message, *mode)
    text = "module m(input logic clk, a, inout wire /*^*/q [2]);" + TAIL
    line, column = place(text)
    got = rejection(exe, {"m.sv": text})
    check(got == "invalid or unsupported: expected a simple wire without unpacked dimensions as an "
          f"inout port (m.sv:{line}:{column})\n", got)
    # The design as a whole counts at the name of the module.
    text = "module /*^*/m(input logic clk, a);\nendmodule\n"
    check(rejection(exe, {"m.sv": text}) ==
          "invalid or unsupported: no assertions or cover goals (m.sv:1:13)\n", text)

    # Included text, macros and `line name the place that slang names in its own messages.
    body = "  logic q;\n  always_comb q = /*^*/a ** a;\n"
    line, column = place(body)
    message = ("invalid or unsupported: expected a power of a constant such as 2 or with a "
               "constant exponent")
    got = rejection(exe, {"m.sv": HEAD + '`include "part.svh"\n' + TAIL, "part.svh": body})
    check(got == f"{message} (part.svh:{line}:{column})\n", got)
    text = "`define SET(t) t = a ** a;\n" + HEAD + "  logic q;\n  always_comb /*^*/`SET(q)" + TAIL
    line, column = place(text)
    got = rejection(exe, {"m.sv": text})
    check(got == f"{message} (m.sv:{line}:{column})\n", got)
    text = HEAD + '`line 100 "real.sv" 0\n  logic q;\n  always_comb q = /*^*/a ** a;' + TAIL
    got = rejection(exe, {"m.sv": text})
    check(got == f"{message} (real.sv:101:{place(text)[1]})\n", got)
    # The main file keeps the name from the command line.
    text = HEAD + "  wire w; c: cover property (@(posedge clk) w);" + TAIL
    got = rejection(exe, {"m.sv": text}, main="./m.sv")
    check(got == "invalid or unsupported: undriven signal: w, needed by property c (./m.sv:2:8)\n", got)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp).resolve() / "deep.sv"
        path.write_text(text)
        got = rejection(exe, {}, "m", "3", path, "out")
        check(got == f"invalid or unsupported: undriven signal: w, needed by property c ({path}:2:8)\n", got)

    # A child instance counts where its module is written, a port where it is connected.
    child = "module c(input logic clk, d, output logic q);\n  assign q = {body};\nendmodule\n"
    use = "module m(input logic clk, a);\n  wire w;\n  c u(.clk, .d({d}), .q({q}));" + TAIL
    for text, message in (
            (child.format(body="/*^*/d ** d") + use.format(d="a", q="w"),
             "expected a power of a constant such as 2 or with a constant exponent"),
            (child.format(body="d") + use.format(d="a", q="{w, /*^*/a}"),
             "invalid combinational assignment target"),
            (child.format(body="d") + use.format(d="", q="w").replace("c u", "c /*^*/u"),
             "unconnected input: d")):
        line, column = place(text)
        got = rejection(exe, {"m.sv": text})
        check(got == f"invalid or unsupported: {message} (m.sv:{line}:{column})\n", (text, got))

    # The proofs reject properties that a bounded check accepts.
    late = HEAD + "  p: assert property (@(posedge clk) a |-> b);\n  {0}\nendmodule\n"
    same = "induction requires same-cycle assumptions"
    delayed = "/*^*/n: assume property (@(posedge clk) a |=> b);"
    sampled = ("logic r = 0; always_ff @(posedge clk) begin r <= 1; "
               "if (r) /*^*/i: cover ($past(a) == a); end")
    cancelled = "/*^*/c: cover property (@(posedge clk) disable iff (a) b);"
    far = "/*^*/f: assert property (@(posedge clk) a |-> ##2 b);"
    hidden = "/*^*/h: assume property (@(posedge clk) disable iff ({a, 1'b0} + 2'd1 == 3) b |=> b);"
    between = "a proof cannot follow the inputs of this disable iff between samples"
    for args, body, message in (
            (("--induct", "p", "m", "m.sv", "out"), delayed, same),
            (("--induct", "p", "m", "m.sv", "out"), cancelled,
             "induction does not support disable iff"),
            (("--induct", "f", "m", "m.sv", "out"), far,
             "induction requires a simple assertion or cover"),
            (("--induct", "i", "m", "m.sv", "out"), sampled,
             "induction requires a simple assertion or cover"),
            (("--k-induct", "p", "m", "2", "m.sv", "out"), hidden, between),
            (("--find-invariant", "p", "m", "m.sv", "out"), hidden, between)):
        text = late.format(body)
        line, column = place(text)
        got = rejection(exe, {"m.sv": text}, *args)
        check(got == f"invalid or unsupported: {message} (m.sv:{line}:{column})\n", (args, got))
    # A wrong argument has no place in the source.
    for args, message in ((("--induct", "q", "m", "m.sv", "out"),
                           "expected an assert or cover label"),
                          (("n", "3", "m.sv", "out"), "expected a module with the name n")):
        got = rejection(exe, {"m.sv": HEAD + TAIL}, *args)
        check(got == f"invalid or unsupported: {message}\n", got)
    print("places of rejections in expressions, statements, declarations, properties, "
          "instances, included files and macros passed")


if __name__ == "__main__":
    main()
