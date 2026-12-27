# SPDX-License-Identifier: Apache-2.0 WITH LLVM-exception
"""C functions that return the results of a witness."""
import os
import re
import shutil
import subprocess
import sys

from native_wave import require

IDENT = r"[A-Za-z_][A-Za-z_0-9]*"
SCALARS = {"void": "void", "bit": "unsigned char", "logic": "unsigned char", "byte": "signed char",
           "shortint": "short", "int": "int", "longint": "long long", "real": "double",
           "shortreal": "float", "string": "const char *", "chandle": "void *"}
INTEGERS = ("bit", "logic", "byte", "shortint", "int", "longint")
# The testbench calls this function before each edge.
CLOCK = "kf_sample"
# What the simulator has called, with the edge before.
LOG = "calls.log"


class Function:
    """A declaration of the report, such as "int c_name(input bit[7:0] a, output int b)"."""

    def __init__(self, name, text):
        match = re.fullmatch(rf"(.+?) ({IDENT})\((.*)\)", text) if isinstance(text, str) else None
        require(match and match[2] == name != CLOCK, f"invalid C function {name}")
        self.name = name
        self.result = match[1].partition(" ")[0]
        require(self.result in SCALARS, f"invalid result of {name}")
        self.arguments = {}
        for one in match[3].split(", ") if match[3] else ():
            part = re.fullmatch(rf"(input|output|inout) (.+) ({IDENT})", one)
            require(part and part[3] not in self.arguments, f"invalid argument of {name}")
            self.arguments[part[3]] = part[1], part[2]

    def kind(self, argument):
        """The type without its sign, for example bit[7:0]."""
        kind = self.arguments[argument][1] if argument else self.result
        return re.sub(r" (?:un)?signed$", "", kind)

    def store(self, argument, digits):
        """Statements that give an output, or else the result, this value."""
        kind = self.kind(argument)
        require(set(digits) <= {"0", "1"} and digits, f"invalid result of {self.name}")
        if kind in INTEGERS:
            require(len(digits) <= 64, f"invalid result of {self.name}")
            target = f"*({SCALARS[kind]} *){argument}" if argument else "result"
            return f"{target} = ({SCALARS[kind]})0x{int(digits, 2):x}ull;"
        vector = re.fullmatch(r"(bit|logic)\[(\d+):0\]", kind)
        require(argument and vector and int(vector[2]) + 1 == len(digits),
                f"unsupported type of a result of {self.name}: {kind}")
        # A word of a vector with four states has a second one that tells which bits are X or Z.
        step, value = 2 if vector[1] == "logic" else 1, int(digits, 2)
        words = range((len(digits) + 31) // 32)
        return " ".join(
            f"((unsigned *){argument})[{i * step}] = 0x{value >> 32 * i & 0xffffffff:x}u;"
            + (f" ((unsigned *){argument})[{i * step + 1}] = 0;" if step == 2 else "")
            for i in words)

    def zero(self, argument):
        kind = self.kind(argument)
        vector = re.fullmatch(r"(?:bit|logic)\[(\d+):0\]", kind)
        width = int(vector[1]) + 1 if vector else 1
        # Leave alone what this cannot write. The simulator then keeps its own first value.
        known = vector or kind in INTEGERS
        return [self.store(argument, "0" * width)] if known else []

    def code(self, results):
        """The digits for an argument, or for the result itself, from an edge to the next one."""
        parameters = []
        for name, (way, _) in self.arguments.items():
            kind = self.kind(name)
            isValue = way == "input" and kind in SCALARS
            parameters.append(f"{SCALARS[kind] if isValue else 'void *'} {name}")
        lines = [f"{SCALARS[self.result]} {self.name}({', '.join(parameters) or 'void'}) {{"]
        if self.result != "void":
            lines.append(f"    {SCALARS[self.result]} result = 0;")
        for name, (way, _) in self.arguments.items():
            lines += ["    " + one for one in (self.zero(name) if way == "output" else [])]
        for (argument, edge), digits in results.items():
            lines += [f"    if (edge == {edge}) {{", f"        {self.store(argument, digits)}",
                      f'        called("{self.name}", {edge});', "    }"]
        return "\n".join(lines + ["    return result;"] * (self.result != "void") + ["}"])


def functions_of(report):
    imported = report.get("imported", {})
    require(isinstance(imported, dict), "invalid C functions")
    return {name: Function(name, text) for name, text in imported.items()}


def is_call(read, rows):
    """Whether the entry of unknown_reads is the result of a C function."""
    return (isinstance(read, dict) and "call" in read
            and read.keys() - {"argument", "combinational"} ==
            {"call", "function", "value", "sample"}
            and all(isinstance(read[key], str) and read[key]
                    for key in read.keys() - {"sample", "combinational"})
            and read.get("combinational", True) is True
            and type(read["sample"]) is int and 0 <= read["sample"] < rows)


def library(functions, reads, signals, row):
    """The source of functions with the results that the witness needs, 0 for all others.

    A function does not know who calls it. So all calls from one edge to the next get the same
    result. A clocked process calls it at the edge of its sample. A block of combinational logic
    runs after the edge before, and an initial block before the first one.
    """
    results = {name: {} for name in functions}
    for read in reads:
        function, argument = read["function"], read.get("argument", "")
        require(function in functions and argument in {"", *functions[function].arguments},
                "invalid call of a C function")
        after = argument, read["sample"] - (1 if "combinational" in read else 0)
        require(results[function].setdefault(after, read["value"]) == read["value"],
                f"calls of {function} need different results at sample {read['sample']}")
    starts = {}
    for name, meta in signals.items():
        if "started_by" in meta:
            starts.setdefault(meta["started_by"], set()).add(str(row[name]))
    for function, values in starts.items():
        require(function in functions, "invalid start of a register")
        # The testbench sets the registers that this does not give the right value.
        if len(values) == 1 and functions[function].kind("") in INTEGERS:
            results[function].setdefault(("", -1), values.pop())
    return "\n\n".join([
        "/* The results of the C functions in one witness. */\n#include <stdio.h>\n\n"
        "static int edge = -1;",
        f"void {CLOCK}(int sample) {{ edge = sample; }}",
        "static void called(const char *name, int after) {\n"
        f'    FILE *log = fopen("{LOG}", "a");\n'
        '    if (log) { fprintf(log, "%s %d\\n", name, after); fclose(log); }\n}',
        *(functions[name].code(found) for name, found in results.items())]) + "\n"


def missing(reads, folder):
    """The results of the witness that the simulator has not asked for. A block of combinational
    logic runs again only if a signal changes that it reads."""
    log = folder / LOG
    calls = set(log.read_text().splitlines()) if log.exists() else set()
    return [f"{read['function']} for sample {read['sample']}" for read in reads
            if f"{read['function']} {read['sample'] - ('combinational' in read)}" not in calls]


def compile_library(folder):
    """Build the library beside its source and return the options of the simulator."""
    compiler = shutil.which(os.environ.get("CC", "cc"))
    require(compiler, "a C compiler is needed for the C functions of the design")
    name = "imported.dylib" if sys.platform == "darwin" else "imported.so"
    built = subprocess.run([compiler, "-shared", "-fPIC", "-o", name, "imported.c"], cwd=folder,
                           text=True, capture_output=True, timeout=60)
    require(built.returncode == 0, f"cannot compile {folder}/imported.c: {built.stderr[-300:]}")
    return ["-sv_lib", "imported"]
